"""Forms of the online payments pages; the service validates again and has the last word."""

from __future__ import annotations

from typing import Any

from django import forms
from django.utils.translation import gettext_lazy

from .models import PaymentLink


class SetupForm(forms.Form):
    provider = forms.ChoiceField(
        label=gettext_lazy("Provedor"),
        choices=(("mercadopago", "Mercado Pago"), ("asaas", "Asaas")),
        initial="mercadopago",
        widget=forms.RadioSelect,
        help_text=gettext_lazy(
            "A conta da própria clínica. O Asaas cobra o Pix por tarifa fixa e não tem maquininha nem parcelamento aqui."
        ),
    )
    writer_groups = forms.MultipleChoiceField(
        label=gettext_lazy("Quem gera e cancela os links de pagamento"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text=gettext_lazy("Cada pessoa vê só os links das contas do caixa que ela lê."),
    )

    def __init__(self, *args: Any, groups: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["writer_groups"].choices = [(str(group.sysid), group.name) for group in groups]


class AccountForm(forms.Form):
    link_hours = forms.IntegerField(
        label=gettext_lazy("Validade do link, em horas"),
        min_value=1,
        max_value=720,
        help_text=gettext_lazy("De 1 a 720 horas (30 dias). Vale para os links gerados daqui em diante."),
    )
    max_installments = forms.IntegerField(
        label=gettext_lazy("Parcelas no cartão de crédito"),
        min_value=1,
        max_value=12,
        help_text=gettext_lazy("1 para só à vista. A tarifa do parcelamento é a da conta da clínica no Mercado Pago."),
    )


class PrepaymentForm(forms.Form):
    """The prepayment of the online booking (#49): the schedules that ask it and the hours to pay."""

    schedules = forms.MultipleChoiceField(
        label=gettext_lazy("Agendas com pagamento antecipado"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text=gettext_lazy(
            "A consulta particular marcada no portal nessas agendas só é confirmada depois do pagamento pelo link."
        ),
    )
    prepay_hours = forms.IntegerField(
        label=gettext_lazy("Prazo para pagar, em horas"),
        min_value=1,
        max_value=168,
        help_text=gettext_lazy(
            "De 1 a 168 horas, nunca depois do horário da consulta. Sem pagamento, ela é cancelada."
        ),
    )

    def __init__(self, *args: Any, schedules: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["schedules"].choices = [(str(item.sysid), item.name) for item in schedules]


class LinkForm(forms.Form):
    methods = forms.ChoiceField(
        label=gettext_lazy("Formas de pagamento"), choices=PaymentLink.Methods.choices, initial=PaymentLink.Methods.ALL
    )


class StatementForm(forms.Form):
    """The OFX of the bank (#116): read, never kept; the service has the last word on what it holds."""

    file = forms.FileField(
        label=gettext_lazy("Extrato em OFX"),
        help_text=gettext_lazy("Exporte no internet banking o extrato da conta em OFX (Money). Até 2 MB."),
        widget=forms.ClearableFileInput(attrs={"accept": ".ofx,application/x-ofx"}),
    )


class TerminalsForm(forms.Form):
    """The clinic's Point terminals (#115), one per line: the provider's id, a space and the name."""

    terminals = forms.CharField(
        label=gettext_lazy("Maquininhas Point"),
        required=False,
        widget=forms.Textarea(attrs={"rows": 4, "spellcheck": "false"}),
        help_text=gettext_lazy(
            "Uma por linha: o id da maquininha no Mercado Pago e o nome que a recepção vê, como "
            "NEWLAND_N950__A1B2C3D4 Recepção. A maquininha precisa estar no modo PDV."
        ),
    )

    def parsed(self) -> list[tuple[str, str]]:
        rows = []
        for line in (self.cleaned_data.get("terminals") or "").splitlines():
            if line.strip():
                ident, _sep, name = line.strip().partition(" ")
                rows.append((ident.strip(), name.strip()))
        return rows


class DunningForm(forms.Form):
    """The dunning scale (#130): up to three days after the due date, separated by commas."""

    days = forms.CharField(
        label=gettext_lazy("Régua de cobrança"),
        required=False,
        max_length=20,
        help_text=gettext_lazy(
            "Dias depois do vencimento em que a conta em aberto recebe o link de pagamento, como 1, 7, 15. "
            "Até três avisos; vazio desliga. O texto de cada aviso fica em Mensagens › Modelos."
        ),
    )

    def clean_days(self) -> tuple[int, ...]:
        text = self.cleaned_data.get("days") or ""
        try:
            return tuple(int(part) for part in text.replace(";", ",").split(",") if part.strip())
        except ValueError:
            raise forms.ValidationError(gettext_lazy("Use números separados por vírgula.")) from None

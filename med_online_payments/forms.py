"""Forms of the online payments pages; the service validates again and has the last word."""

from __future__ import annotations

from typing import Any

from django import forms
from django.utils.translation import gettext_lazy

from skeleton.web.form_widgets import ChoiceCards

from .dunning import MAX_DAYS, MAX_STEPS
from .models import PaymentLink


class SetupForm(forms.Form):
    sections = (
        (gettext_lazy("Provedor"), ("provider",)),
        (gettext_lazy("Acesso"), ("writer_groups",)),
    )
    provider = forms.ChoiceField(
        label=gettext_lazy("Provedor"),
        choices=(("mercadopago", "Mercado Pago"), ("asaas", "Asaas")),
        initial="mercadopago",
        widget=ChoiceCards(
            descriptions={
                "mercadopago": gettext_lazy("Pix e cartão, com maquininha."),
                "asaas": gettext_lazy("Pix por tarifa fixa, sem maquininha."),
            }
        ),
        help_text=gettext_lazy("A conta é da própria clínica. O provedor não muda depois."),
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


class SettingsForm(forms.Form):
    """The whole of the settings, saved with one button: links, prepayment (#49) and dunning (#130)."""

    link_hours = forms.IntegerField(
        label=gettext_lazy("O link vale por (horas)"),
        min_value=1,
        max_value=720,
        help_text=gettext_lazy("De 1 a 720 horas. Vale para os próximos links."),
    )
    max_installments = forms.IntegerField(
        label=gettext_lazy("Parcelas no cartão"),
        min_value=1,
        max_value=12,
        help_text=gettext_lazy("1 para só à vista."),
    )
    schedules = forms.MultipleChoiceField(
        label=gettext_lazy("Agendas com pagamento antecipado"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text=gettext_lazy("A consulta particular marcada pela internet só é confirmada depois do pagamento."),
    )
    prepay_hours = forms.IntegerField(
        label=gettext_lazy("Prazo para pagar (horas)"),
        min_value=1,
        max_value=168,
        help_text=gettext_lazy("Depois, a consulta é cancelada."),
    )

    sections = (
        (gettext_lazy("Links de pagamento"), (("link_hours", 4), ("max_installments", 4))),
        (gettext_lazy("Pagamento ao agendar pela internet"), ("schedules", ("prepay_hours", 4))),
        (
            gettext_lazy("Cobrança automática"),
            tuple((f"dunning_{step}", 4) for step in range(1, MAX_STEPS + 1)),
        ),
    )

    def __init__(self, *args: Any, schedules: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["schedules"].choices = [(str(item.sysid), item.name) for item in schedules]
        labels = (
            gettext_lazy("Primeiro aviso (dias)"),
            gettext_lazy("Segundo aviso (dias)"),
            gettext_lazy("Terceiro aviso (dias)"),
        )
        for step, label in enumerate(labels[:MAX_STEPS], start=1):
            self.fields[f"dunning_{step}"] = forms.IntegerField(
                label=label,
                required=False,
                min_value=1,
                max_value=MAX_DAYS,
                help_text=gettext_lazy("Depois do vencimento."),
            )

    def dunning_days(self) -> tuple[int, ...]:
        """The days filled in, in the order of the notices; the service checks that they increase."""
        values = (self.cleaned_data.get(f"dunning_{step}") for step in range(1, MAX_STEPS + 1))
        return tuple(value for value in values if value)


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


class TerminalForm(forms.Form):
    """One Point terminal of the clinic (#115), a row of the table: the name and the provider's id; empty, it goes."""

    name = forms.CharField(
        label=gettext_lazy("Nome"),
        required=False,
        max_length=60,
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )
    code = forms.CharField(
        label=gettext_lazy("Código no Mercado Pago"),
        required=False,
        max_length=64,
        widget=forms.TextInput(
            attrs={"autocomplete": "off", "spellcheck": "false", "placeholder": "NEWLAND_N950__A1B2C3D4"}
        ),
    )

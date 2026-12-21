"""Forms of the online payments pages; the service validates again and has the last word."""

from __future__ import annotations

from typing import Any

from django import forms
from django.utils.translation import gettext_lazy

from .models import PaymentLink


class SetupForm(forms.Form):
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

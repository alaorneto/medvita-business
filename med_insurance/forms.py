"""Forms of the Convênios pages: they turn what a person types into the service's arguments.

Amounts are typed in reais ("1.234,56"); the service takes centavos.
"""

from __future__ import annotations

import re
from typing import Any

from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy

from skeleton.common.money import parse

# "1.234,56", "1234,56", "1234" and, pasted, "1234.56".
GROUPED = re.compile(r"^[0-9]{1,3}(\.[0-9]{3})+(,[0-9]{1,2})?$")
PLAIN = re.compile(r"^[0-9]+(,[0-9]{1,2})?$")
DOTTED = re.compile(r"^[0-9]+\.[0-9]{1,2}$")


def to_cents(text: str) -> int:
    """Centavos of reais typed the Brazilian way; ``ValidationError`` for anything else."""
    value = text.strip().replace(" ", "").removeprefix("R$")
    if GROUPED.match(value) or PLAIN.match(value):
        value = value.replace(".", "").replace(",", ".")
    elif not DOTTED.match(value):
        raise ValidationError("format")
    return parse(value, "BRL")


class MoneyField(forms.CharField):
    """Reais typed as text, cleaned to centavos."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        # The length is checked on the text (the cleaned value is an int): only the widget gets it.
        super().__init__(*args, **kwargs)
        self.widget.attrs["maxlength"] = "20"
        self.widget.attrs.setdefault("inputmode", "decimal")
        self.widget.attrs.setdefault("placeholder", "0,00")

    def to_python(self, value: Any) -> int | None:
        text = super().to_python(value)
        if not text:
            return None
        try:
            cents = to_cents(text)
        except ValidationError:
            raise forms.ValidationError(gettext_lazy("Use um valor como 1.234,56.")) from None
        if cents <= 0:
            raise forms.ValidationError(gettext_lazy("Use um valor maior que zero."))
        return cents


class SetupForm(forms.Form):
    writer_groups = forms.MultipleChoiceField(
        label=gettext_lazy("Quem fatura os convênios"), required=False, widget=forms.CheckboxSelectMultiple
    )
    reader_groups = forms.MultipleChoiceField(
        label=gettext_lazy("Quem só consulta"), required=False, widget=forms.CheckboxSelectMultiple
    )

    def __init__(self, *args: Any, groups: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        choices = [(str(item.sysid), item.name) for item in groups]
        self.fields["writer_groups"].choices = choices
        self.fields["reader_groups"].choices = choices


class OperatorForm(forms.Form):
    name = forms.CharField(label=gettext_lazy("Nome da operadora"), max_length=120)
    ans_code = forms.CharField(
        label=gettext_lazy("Registro ANS"),
        max_length=6,
        min_length=6,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "placeholder": "000000", "autocomplete": "off"}),
    )
    cnpj = forms.CharField(
        label=gettext_lazy("CNPJ"),
        max_length=18,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "off"}),
    )
    payment_days = forms.IntegerField(
        label=gettext_lazy("Prazo de pagamento (dias)"),
        min_value=0,
        max_value=180,
        initial=30,
        help_text=gettext_lazy("O vencimento da conta de cada guia, a partir da emissão."),
    )


class OperatorEditForm(OperatorForm):
    is_active = forms.BooleanField(label=gettext_lazy("Ativa"), required=False)


class TableForm(forms.Form):
    name = forms.CharField(label=gettext_lazy("Nome da tabela"), max_length=120)
    plan_name = forms.CharField(
        label=gettext_lazy("Plano"),
        max_length=120,
        required=False,
        help_text=gettext_lazy("Como a carteirinha do paciente escreve o plano. Vazio: vale para todos os planos."),
    )


class PriceForm(forms.Form):
    code = forms.CharField(
        label=gettext_lazy("Código TUSS"),
        max_length=8,
        min_length=8,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "placeholder": "10101012", "autocomplete": "off"}),
    )
    amount = MoneyField(label=gettext_lazy("Valor (R$)"))


class AmountForm(forms.Form):
    amount = MoneyField(label=gettext_lazy("Novo valor (R$)"))

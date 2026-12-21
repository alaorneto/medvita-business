"""Forms of the Pacotes pages: they turn what a person types into the service's arguments.

Amounts are typed in reais ("1.234,56"); the service takes centavos.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from django import forms
from django.utils.translation import gettext_lazy

from .models import Product

QUOTE_ROWS = 6


def to_cents(value: str) -> int | None:
    text = (value or "").strip().replace(".", "").replace(",", ".")
    if not text:
        return None
    try:
        number = Decimal(text)
    except InvalidOperation:
        raise forms.ValidationError(gettext_lazy("Use um valor como 1.234,56.")) from None
    if number < 0:
        raise forms.ValidationError(gettext_lazy("Use um valor positivo."))
    return int((number * 100).quantize(Decimal("1")))


class MoneyField(forms.CharField):
    """Reais typed as text, cleaned to centavos; the length is checked on the text."""

    def __init__(self, *args: Any, max_length: int = 20, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.widget.attrs["maxlength"] = str(max_length)
        self.widget.attrs.setdefault("inputmode", "decimal")

    def to_python(self, value: Any) -> int | None:
        return to_cents(super().to_python(value))


def _date_field(label: Any, *, required: bool = True) -> forms.DateField:
    return forms.DateField(label=label, required=required, widget=forms.DateInput(attrs={"type": "date"}))


class SetupForm(forms.Form):
    writer_groups = forms.MultipleChoiceField(
        label=gettext_lazy("Quem vende e cuida dos pacotes"), required=False, widget=forms.CheckboxSelectMultiple
    )
    reader_groups = forms.MultipleChoiceField(
        label=gettext_lazy("Quem só consulta"), required=False, widget=forms.CheckboxSelectMultiple
    )

    def __init__(self, *args: Any, groups: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        choices = [(str(item.sysid), item.name) for item in groups]
        self.fields["writer_groups"].choices = choices
        self.fields["reader_groups"].choices = choices


class ProductForm(forms.Form):
    kind = forms.ChoiceField(label=gettext_lazy("Tipo"), choices=Product.Kind.choices)
    name = forms.CharField(label=gettext_lazy("Nome"), max_length=120)
    code = forms.CharField(label=gettext_lazy("Código na conta"), max_length=40, required=False)
    amount = MoneyField(label=gettext_lazy("Valor (pacote) ou mensalidade (plano)"), max_length=20)
    sessions = forms.IntegerField(label=gettext_lazy("Sessões do pacote"), min_value=1, max_value=200, required=False)
    validity_days = forms.IntegerField(
        label=gettext_lazy("Validade do pacote (dias)"),
        min_value=0,
        max_value=1095,
        required=False,
        help_text=gettext_lazy("Vazio ou zero: sem validade."),
    )
    appointment_type = forms.ChoiceField(label=gettext_lazy("Só para o tipo de consulta"), required=False)
    interval_months = forms.IntegerField(
        label=gettext_lazy("Ciclo do plano (meses)"), min_value=1, max_value=12, required=False
    )

    def __init__(self, *args: Any, kinds: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["appointment_type"].choices = [("", gettext_lazy("Qualquer"))] + [
            (str(item.sysid), item.name) for item in kinds
        ]


class SellForm(forms.Form):
    product = forms.ChoiceField(label=gettext_lazy("Pacote"))

    def __init__(self, *args: Any, products: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["product"].choices = [(str(item.sysid), item.name) for item in products]


class JoinForm(forms.Form):
    product = forms.ChoiceField(label=gettext_lazy("Plano"))
    starts_on = _date_field(gettext_lazy("Início"))

    def __init__(self, *args: Any, products: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["product"].choices = [(str(item.sysid), item.name) for item in products]


class QuoteForm(forms.Form):
    valid_until = _date_field(gettext_lazy("Válido até"))
    note = forms.CharField(label=gettext_lazy("Observação"), max_length=300, required=False)

    def __init__(self, *args: Any, prices: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        choices = [("", "—")] + [(str(item.sysid), f"{item.code} · {item.description}") for item in prices]
        for index in range(QUOTE_ROWS):
            self.fields[f"price_{index}"] = forms.ChoiceField(
                label=gettext_lazy("Item da tabela"), choices=choices, required=False
            )
            self.fields[f"description_{index}"] = forms.CharField(
                label=gettext_lazy("Ou descrição livre"), max_length=200, required=False
            )
            self.fields[f"unit_{index}"] = MoneyField(label=gettext_lazy("Valor livre"), max_length=20, required=False)
            self.fields[f"quantity_{index}"] = forms.IntegerField(
                label=gettext_lazy("Quantidade"), min_value=1, max_value=999, required=False
            )
            self.fields[f"discount_{index}"] = MoneyField(label=gettext_lazy("Desconto"), max_length=20, required=False)

    def lines(self) -> list[dict[str, Any]]:
        found = []
        for index in range(QUOTE_ROWS):
            price = self.cleaned_data.get(f"price_{index}")
            description = self.cleaned_data.get(f"description_{index}")
            if not price and not description:
                continue
            found.append(
                {
                    "price": price,
                    "description": description or "",
                    "unit": self.cleaned_data.get(f"unit_{index}"),
                    "quantity": self.cleaned_data.get(f"quantity_{index}") or 1,
                    "discount": self.cleaned_data.get(f"discount_{index}") or 0,
                }
            )
        return found


class ApproveForm(forms.Form):
    approval_via = forms.CharField(
        label=gettext_lazy("Como o paciente aprovou"),
        max_length=120,
        help_text=gettext_lazy("Por exemplo: presencialmente na recepção, por telefone, por mensagem."),
    )

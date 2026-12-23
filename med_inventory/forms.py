"""Forms of the Estoque pages: they turn what a person types into the service's arguments.

Amounts are typed in reais ("1.234,56"); the service takes centavos. Quantities take a comma or a
dot ("0,5").
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from django import forms
from django.utils.translation import gettext_lazy

from skeleton.web.form_widgets import MissingPrerequisite, require_prerequisite, show_when

from .models import Item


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

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.widget.attrs.update({"maxlength": "20", "inputmode": "decimal"})

    def to_python(self, value: Any) -> int | None:
        return to_cents(super().to_python(value))


class QuantityField(forms.CharField):
    """A quantity typed with a comma or a dot; the service checks the places and the range."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.widget.attrs.update({"maxlength": "12", "inputmode": "decimal"})

    def to_python(self, value: Any) -> str:
        return (super().to_python(value) or "").strip().replace(",", ".")


def _date_field(label: Any, *, required: bool = True) -> forms.DateField:
    return forms.DateField(
        label=label, required=required, widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"})
    )


def _choices(rows: Any, attribute: str = "name") -> list[tuple[str, str]]:
    return [(str(row.sysid), getattr(row, attribute)) for row in rows]


def _for_lots(form: forms.Form, items: Any, *names: str) -> None:
    """Show the lot's fields only for an item that keeps lots."""
    tracked = [str(row.sysid) for row in items if row.tracks_lots]
    for name in names:
        if tracked:
            show_when(form.fields[name], "item", *tracked)
        else:
            form.fields[name].widget = form.fields[name].hidden_widget()


class SetupForm(forms.Form):
    writer_groups = forms.MultipleChoiceField(
        label=gettext_lazy("Quem registra as entradas, os ajustes e os inventários"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )
    reader_groups = forms.MultipleChoiceField(
        label=gettext_lazy("Quem consulta e registra o consumo (opcional)"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )

    def __init__(self, *args: Any, groups: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["writer_groups"].choices = _choices(groups)
        self.fields["reader_groups"].choices = _choices(groups)


class ItemForm(forms.Form):
    name = forms.CharField(label=gettext_lazy("Nome"), max_length=120)
    kind = forms.ChoiceField(label=gettext_lazy("Tipo"), choices=Item.Kind.choices)
    unit = forms.CharField(
        label=gettext_lazy("Unidade"), max_length=20, help_text=gettext_lazy("Por exemplo: un, ml, frasco.")
    )
    tracks_lots = forms.BooleanField(label=gettext_lazy("Controla lote e validade"), required=False)

    sections = (("", (("name", 6), ("kind", 3), ("unit", 3), ("tracks_lots", 12))),)


class LocationForm(forms.Form):
    name = forms.CharField(label=gettext_lazy("Nome do local"), max_length=120)

    sections = (("", (("name", 6),)),)


class MinimumForm(forms.Form):
    item = forms.ChoiceField(label=gettext_lazy("Item"))
    location = forms.ChoiceField(label=gettext_lazy("Local"))
    quantity = QuantityField(label=gettext_lazy("Mínimo"), help_text=gettext_lazy("Zero tira o alerta."))

    sections = (("", (("item", 5), ("location", 4), ("quantity", 3))),)

    def __init__(self, *args: Any, items: Any = (), locations: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["item"].choices = _choices(items)
        self.fields["location"].choices = _choices(locations)


class PurchaseForm(forms.Form):
    item = forms.ChoiceField(label=gettext_lazy("Item"))
    location = forms.ChoiceField(label=gettext_lazy("Local"))
    quantity = QuantityField(label=gettext_lazy("Quantidade"))
    lot_number = forms.CharField(
        label=gettext_lazy("Lote"), max_length=40, required=False, help_text=gettext_lazy("Só nos itens com lote.")
    )
    expires_on = _date_field(gettext_lazy("Validade do lote"), required=False)
    occurred_on = _date_field(gettext_lazy("Data da entrada"))
    supplier = forms.ChoiceField(
        label=gettext_lazy("Fornecedor"), help_text=gettext_lazy("A entrada cria a conta a pagar dele.")
    )
    amount = MoneyField(label=gettext_lazy("Valor total"))
    category = forms.ChoiceField(label=gettext_lazy("Categoria da despesa"))
    due_date = _date_field(gettext_lazy("Vencimento da conta"))

    sections = (
        (
            gettext_lazy("O que chegou"),
            (("item", 5), ("location", 4), ("quantity", 3), ("lot_number", 4), ("expires_on", 4), ("occurred_on", 4)),
        ),
        (gettext_lazy("Compra"), (("supplier", 6), ("amount", 6), ("category", 6), ("due_date", 6))),
    )

    def __init__(
        self,
        *args: Any,
        items: Any = (),
        locations: Any = (),
        suppliers: Any = (),
        categories: Any = (),
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.fields["item"].choices = _choices(items)
        self.fields["location"].choices = _choices(locations)
        self.fields["supplier"].choices = _choices(suppliers)
        if not self.fields["supplier"].choices:
            require_prerequisite(
                self.fields["supplier"],
                MissingPrerequisite(
                    gettext_lazy("Nenhum fornecedor ativo que você lê."),
                    ask=gettext_lazy("Peça a quem cuida do financeiro para cadastrar o fornecedor."),
                ),
            )
        _for_lots(self, items, "lot_number", "expires_on")
        self.fields["category"].choices = [(row.code, row.label) for row in categories]


class AdjustmentForm(forms.Form):
    item = forms.ChoiceField(label=gettext_lazy("Item"))
    location = forms.ChoiceField(label=gettext_lazy("Local"))
    lot = forms.ChoiceField(label=gettext_lazy("Lote"), required=False)
    quantity = QuantityField(
        label=gettext_lazy("Quantidade"), help_text=gettext_lazy("Negativa para perda ou quebra, positiva para sobra.")
    )
    reason = forms.CharField(label=gettext_lazy("Motivo"), max_length=200)
    occurred_on = _date_field(gettext_lazy("Data"))

    sections = (("", (("item", 5), ("location", 4), ("quantity", 3), ("lot", 5), ("reason", 7), ("occurred_on", 4))),)

    def __init__(self, *args: Any, items: Any = (), locations: Any = (), lots: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["item"].choices = _choices(items)
        self.fields["location"].choices = _choices(locations)
        _for_lots(self, items, "lot")
        self.fields["lot"].choices = [("", gettext_lazy("Sem lote"))] + [
            (str(row.sysid), f"{row.item_label} · {row.number}") for row in lots
        ]


class OpenCountForm(forms.Form):
    location = forms.ChoiceField(label=gettext_lazy("Local"))

    sections = (("", (("location", 6),)),)

    def __init__(self, *args: Any, locations: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["location"].choices = _choices(locations)

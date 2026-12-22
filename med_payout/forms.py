"""Forms of the Repasse e rateio pages: they turn what a person types into the service's arguments.

Amounts are typed in reais ("1.234,56") and percentages in percent ("12,5"); the service takes
centavos and basis points. A choice offers only what the actor reads (members, groups, categories).
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from django import forms
from django.utils.translation import gettext_lazy

from .models import ExpenseRule, RevenueRule, RevenueShare

REVENUE_ROWS = 10
EXPENSE_ROWS = 5


def _decimal(value: str) -> Decimal | None:
    text = value.strip().replace(".", "").replace(",", ".")
    if not text:
        return None
    try:
        number = Decimal(text)
    except InvalidOperation:
        raise forms.ValidationError(gettext_lazy("Use um número como 1.234,56.")) from None
    if number < 0:
        raise forms.ValidationError(gettext_lazy("Use um valor positivo."))
    return number


def to_cents(value: str) -> int | None:
    number = _decimal(value)
    return None if number is None else int((number * 100).quantize(Decimal("1")))


def to_points(value: str) -> int | None:
    """ "12,5" (percent) -> 1250 basis points."""
    number = _decimal(value)
    return None if number is None else int((number * 100).quantize(Decimal("1")))


def _date_field(label: Any, *, required: bool = True) -> forms.DateField:
    return forms.DateField(
        label=label, required=required, widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"})
    )


class SetupForm(forms.Form):
    writer_groups = forms.MultipleChoiceField(
        label=gettext_lazy("Quem cuida do repasse"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text=gettext_lazy("Cadastram as regras, fecham os períodos e veem o repasse de todos."),
    )

    sections = (("", ("writer_groups",)),)

    def __init__(self, *args: Any, groups: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["writer_groups"].choices = [(str(item.sysid), item.name) for item in groups]


class MemberForm(forms.Form):
    professional = forms.ChoiceField(label=gettext_lazy("Profissional"))
    supplier = forms.ChoiceField(
        label=gettext_lazy("Fornecedor que recebe"),
        help_text=gettext_lazy("O cadastro dele nas contas a pagar, para a conta do repasse."),
    )

    sections = (("", (("professional", 6), ("supplier", 6))),)

    def __init__(self, *args: Any, professionals: Any = (), suppliers: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["professional"].choices = [(str(item.sysid), item.display_name) for item in professionals]
        self.fields["supplier"].choices = [(str(item.sysid), item.name) for item in suppliers]


class GroupForm(forms.Form):
    name = forms.CharField(label=gettext_lazy("Nome do grupo"), max_length=120)
    members = forms.MultipleChoiceField(label=gettext_lazy("Profissionais"), widget=forms.CheckboxSelectMultiple)

    sections = (("", ("name", "members")),)

    def __init__(self, *args: Any, members: Any = (), names: Any = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["members"].choices = [
            (str(item.sysid), item.professional_name) for item in members if item.is_active
        ]


class _RuleBase(forms.Form):
    starts_on = _date_field(gettext_lazy("Vale desde"))
    ends_on = _date_field(gettext_lazy("Até"), required=False)
    equipment = forms.ChoiceField(label=gettext_lazy("Equipamento"), required=False)

    def __init__(self, *args: Any, equipment: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if equipment:
            self.fields["equipment"].choices = [("", gettext_lazy("Qualquer"))] + [
                (str(item.equipment_id), item.label) for item in equipment
            ]
        else:
            del self.fields["equipment"]


class RevenueRuleForm(_RuleBase):
    professional = forms.ChoiceField(label=gettext_lazy("Quem atende"))
    item_code = forms.CharField(
        label=gettext_lazy("Código do item"),
        max_length=40,
        required=False,
        help_text=gettext_lazy("Vazio: todos os itens. Um código vence a regra geral."),
    )
    basis = forms.ChoiceField(
        label=gettext_lazy("Calculado sobre"),
        choices=[
            (RevenueRule.Basis.GROSS, gettext_lazy("Valor pago")),
            (RevenueRule.Basis.NET, gettext_lazy("Líquido de taxas")),
        ],
    )

    def __init__(self, *args: Any, professionals: Any = (), members: Any = (), rows: int = 1, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.rows = rows
        self.fields["professional"].choices = [(str(item.sysid), item.display_name) for item in professionals]
        choices = [(str(item.sysid), item.professional_name) for item in members if item.is_active]
        for index in range(rows):
            first = index == 0
            self.fields[f"member_{index}"] = forms.ChoiceField(
                label=gettext_lazy("Quem recebe") if first else gettext_lazy("Quem recebe também"),
                choices=choices if first else [("", "—"), *choices],
                required=first,
            )
            self.fields[f"kind_{index}"] = forms.ChoiceField(
                label=gettext_lazy("Como"),
                choices=[
                    (RevenueShare.Kind.PERCENT, gettext_lazy("% do valor")),
                    (RevenueShare.Kind.FIXED, gettext_lazy("R$ por item")),
                ],
                required=False,
            )
            self.fields[f"value_{index}"] = forms.CharField(
                label=gettext_lazy("Quanto"),
                max_length=20,
                required=first,
                widget=forms.TextInput(attrs={"inputmode": "decimal", "autocomplete": "off"}),
            )
        equipment = [("equipment", 6), ("basis", 6)] if "equipment" in self.fields else []
        head = [("professional", 6), ("item_code", 6), *equipment]
        shares = [
            pair
            for index in range(rows)
            for pair in ((f"member_{index}", 6), (f"value_{index}", 3), (f"kind_{index}", 3))
        ]
        tail = [("starts_on", 6), ("ends_on", 6)] if equipment else [("basis", 4), ("starts_on", 4), ("ends_on", 4)]
        self.sections = (("", tuple(head + shares + tail)),)

    def not_checked(self) -> None:
        """Show what was typed without its errors: the person only asked for one more row."""
        self._errors = forms.utils.ErrorDict()
        self.cleaned_data = {}

    def clean(self) -> dict[str, Any]:
        data = super().clean()
        for index in range(self.rows):
            name = f"value_{index}"
            if not data.get(f"member_{index}") or name in self.errors:
                continue
            read = to_points if (data.get(f"kind_{index}") or "percent") == "percent" else to_cents
            try:
                data[name] = read(data.get(name) or "")
            except forms.ValidationError as error:
                self.add_error(name, error)
                continue
            if not data[name]:
                self.add_error(name, gettext_lazy("Informe quanto ele recebe."))
        return data

    def shares(self) -> list[tuple[str, str, int]]:
        return [
            (member, self.cleaned_data.get(f"kind_{index}") or "percent", self.cleaned_data[f"value_{index}"])
            for index in range(self.rows)
            if (member := self.cleaned_data.get(f"member_{index}"))
        ]


class ExpenseRuleForm(_RuleBase):
    category = forms.ChoiceField(label=gettext_lazy("Categoria"))
    group = forms.ChoiceField(label=gettext_lazy("Grupo que divide"))
    method = forms.ChoiceField(
        label=gettext_lazy("Divisão"), choices=ExpenseRule.Method.choices, initial=ExpenseRule.Method.EQUAL
    )

    def __init__(self, *args: Any, categories: Any = (), groups: Any = (), members: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["category"].choices = [(item.code, item.label) for item in categories]
        self.fields["group"].choices = [(str(item.sysid), item.name) for item in groups if item.is_active]
        choices = [("", "—")] + [(str(item.sysid), item.professional_name) for item in members if item.is_active]
        for index in range(EXPENSE_ROWS):
            self.fields[f"member_{index}"] = forms.ChoiceField(
                label=gettext_lazy("Profissional"), choices=choices, required=False
            )
            self.fields[f"percent_{index}"] = forms.CharField(
                label=gettext_lazy("Percentual (%)"),
                max_length=10,
                required=False,
                widget=forms.TextInput(attrs={"inputmode": "decimal", "autocomplete": "off"}),
            )
        equipment = [("equipment", 6)] if "equipment" in self.fields else []
        shares = [pair for index in range(EXPENSE_ROWS) for pair in ((f"member_{index}", 8), (f"percent_{index}", 4))]
        self.sections = (
            (
                "",
                (
                    ("category", 6),
                    *equipment,
                    ("group", 6),
                    ("method", 6 if equipment else 12),
                    ("starts_on", 6),
                    ("ends_on", 6),
                ),
            ),
            (
                gettext_lazy("Percentual de cada um"),
                tuple(shares),
                {"show_when": f"method={ExpenseRule.Method.PERCENT.value}"},
            ),
        )

    def percents(self) -> list[tuple[str, int]]:
        if self.cleaned_data.get("method") != ExpenseRule.Method.PERCENT:
            return []
        rows = []
        for index in range(EXPENSE_ROWS):
            member = self.cleaned_data.get(f"member_{index}")
            if not member:
                continue
            try:
                value = to_points(self.cleaned_data.get(f"percent_{index}") or "")
            except forms.ValidationError:
                value = None
            rows.append((member, value or 0))
        return rows


class DueForm(forms.Form):
    due_date = _date_field(gettext_lazy("Vencimento das contas"))


class CloseForm(forms.Form):
    start = _date_field(gettext_lazy("De"))
    end = _date_field(gettext_lazy("Até"))
    due_date = _date_field(gettext_lazy("Vencimento das contas"))

    sections = (("", (("start", 4), ("end", 4), ("due_date", 4))),)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["end"].help_text = gettext_lazy("Até ontem")

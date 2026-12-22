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

REVENUE_ROWS = 3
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

    def __init__(self, *args: Any, groups: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["writer_groups"].choices = [(str(item.sysid), item.name) for item in groups]


class MemberForm(forms.Form):
    professional = forms.ChoiceField(label=gettext_lazy("Profissional"))
    supplier = forms.ChoiceField(
        label=gettext_lazy("Fornecedor que recebe"),
        help_text=gettext_lazy("O cadastro do profissional nas contas a pagar, para a conta do repasse."),
    )

    def __init__(self, *args: Any, professionals: Any = (), suppliers: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["professional"].choices = [(str(item.sysid), item.display_name) for item in professionals]
        self.fields["supplier"].choices = [(str(item.sysid), item.name) for item in suppliers]


class GroupForm(forms.Form):
    name = forms.CharField(label=gettext_lazy("Nome do grupo"), max_length=120)
    members = forms.MultipleChoiceField(label=gettext_lazy("Profissionais"), widget=forms.CheckboxSelectMultiple)

    def __init__(self, *args: Any, members: Any = (), names: Any = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["members"].choices = [
            (str(item.sysid), item.professional_name) for item in members if item.is_active
        ]


class _RuleBase(forms.Form):
    starts_on = _date_field(gettext_lazy("Início da vigência"))
    ends_on = _date_field(gettext_lazy("Fim da vigência"), required=False)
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
    professional = forms.ChoiceField(label=gettext_lazy("Profissional que executa"))
    item_code = forms.CharField(
        label=gettext_lazy("Código do item ou do tipo de consulta"),
        max_length=40,
        required=False,
        help_text=gettext_lazy("Vazio vale para todos os itens do profissional; um código vence a regra geral."),
    )
    basis = forms.ChoiceField(label=gettext_lazy("Base"), choices=RevenueRule.Basis.choices)
    field_order = ("professional", "item_code", "equipment", "basis", "starts_on", "ends_on")

    def __init__(self, *args: Any, professionals: Any = (), members: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["professional"].choices = [(str(item.sysid), item.display_name) for item in professionals]
        choices = [("", "—")] + [(str(item.sysid), item.professional_name) for item in members if item.is_active]
        for index in range(REVENUE_ROWS):
            self.fields[f"member_{index}"] = forms.ChoiceField(
                label=gettext_lazy("Beneficiário %(n)s") % {"n": index + 1}, choices=choices, required=index == 0
            )
            self.fields[f"kind_{index}"] = forms.ChoiceField(
                label=gettext_lazy("Tipo"), choices=RevenueShare.Kind.choices, required=False
            )
            self.fields[f"value_{index}"] = forms.CharField(
                label=gettext_lazy("Percentual (%) ou valor (R$)"), max_length=20, required=False
            )

    def shares(self) -> list[tuple[str, str, int]]:
        rows = []
        for index in range(REVENUE_ROWS):
            member = self.cleaned_data.get(f"member_{index}")
            if not member:
                continue
            kind = self.cleaned_data.get(f"kind_{index}") or "percent"
            raw = self.cleaned_data.get(f"value_{index}") or ""
            try:
                value = to_points(raw) if kind == "percent" else to_cents(raw)
            except forms.ValidationError:
                value = None
            rows.append((member, kind, value or 0))
        return rows


class ExpenseRuleForm(_RuleBase):
    category = forms.ChoiceField(label=gettext_lazy("Categoria de despesa"))
    group = forms.ChoiceField(label=gettext_lazy("Grupo de partilha"))
    method = forms.ChoiceField(label=gettext_lazy("Forma do rateio"), choices=ExpenseRule.Method.choices)
    field_order = ("category", "equipment", "group", "method", "starts_on", "ends_on")

    def __init__(self, *args: Any, categories: Any = (), groups: Any = (), members: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["category"].choices = [(item.code, item.label) for item in categories]
        self.fields["group"].choices = [(str(item.sysid), item.name) for item in groups if item.is_active]
        choices = [("", "—")] + [(str(item.sysid), item.professional_name) for item in members if item.is_active]
        for index in range(EXPENSE_ROWS):
            self.fields[f"member_{index}"] = forms.ChoiceField(
                label=gettext_lazy("Profissional %(n)s") % {"n": index + 1}, choices=choices, required=False
            )
            self.fields[f"percent_{index}"] = forms.CharField(
                label=gettext_lazy("Percentual (%)"), max_length=10, required=False
            )

    def percents(self) -> list[tuple[str, int]]:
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


class CloseForm(forms.Form):
    start = _date_field(gettext_lazy("De"))
    end = _date_field(gettext_lazy("Até"))
    due_date = _date_field(gettext_lazy("Vencimento das contas do repasse"))

"""Forms of the Equipamentos pages; the service validates again and has the last word."""

from __future__ import annotations

import re
from typing import Any

from django import forms
from django.utils.translation import gettext_lazy

from skeleton.web.form_widgets import show_when

from .models import Cost, Equipment, MaintenancePlan, ServiceOrder

__all__ = ["Cost", "Equipment", "MaintenancePlan", "ServiceOrder"]


class MoneyField(forms.CharField):
    """Reais as typed in Brazil ("1.234,56" or "1234.56"); cleans to centavos, or ``None`` when empty."""

    default_error_messages = {"invalid": gettext_lazy("Informe um valor em reais, como 1.234,56.")}

    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault("max_length", 20)
        kwargs.setdefault("widget", forms.TextInput(attrs={"inputmode": "decimal", "autocomplete": "off"}))
        super().__init__(**kwargs)

    def clean(self, value: Any) -> int | None:
        text = (super().clean(value) or "").strip().replace("R$", "").replace(" ", "")
        if not text:
            return None
        if "," in text:
            text = text.replace(".", "").replace(",", ".")
        if not re.fullmatch(r"\d{1,10}(\.\d{1,2})?", text):
            raise forms.ValidationError(self.error_messages["invalid"], code="invalid")
        whole, _, part = text.partition(".")
        return int(whole) * 100 + int((part + "00")[:2])


class SetupForm(forms.Form):
    writer_groups = forms.MultipleChoiceField(
        label=gettext_lazy("Quem cadastra os equipamentos e abre as ordens de serviço"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )
    reader_groups = forms.MultipleChoiceField(
        label=gettext_lazy("Quem só consulta (e registra o uso no atendimento)"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )

    def __init__(self, *args: Any, groups: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        choices = [(str(group.sysid), group.name) for group in groups]
        self.fields["writer_groups"].choices = choices
        self.fields["reader_groups"].choices = choices


class EquipmentForm(forms.Form):
    name = forms.CharField(label=gettext_lazy("Nome"), max_length=120)
    kind = forms.CharField(
        label=gettext_lazy("Tipo"), max_length=80, help_text=gettext_lazy("Ultrassom, autoclave, eletrocardiógrafo…")
    )
    manufacturer = forms.CharField(label=gettext_lazy("Fabricante"), max_length=120, required=False)
    model = forms.CharField(label=gettext_lazy("Modelo"), max_length=120, required=False)
    serial_number = forms.CharField(label=gettext_lazy("Número de série"), max_length=80, required=False)
    anvisa_registration = forms.CharField(
        label=gettext_lazy("Registro na Anvisa"),
        max_length=11,
        required=False,
        help_text=gettext_lazy("Os 11 dígitos do registro ou da notificação; vazio quando dispensado."),
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "off"}),
    )
    risk_class = forms.ChoiceField(
        label=gettext_lazy("Classe de risco"),
        required=False,
        choices=[("", gettext_lazy("Não informada")), *Equipment.RiskClass.choices],
    )
    location = forms.CharField(label=gettext_lazy("Local"), max_length=120, required=False)
    responsible = forms.ChoiceField(label=gettext_lazy("Responsável"), required=False)
    supplier = forms.ChoiceField(label=gettext_lazy("Fornecedor"), required=False)
    room = forms.ChoiceField(
        label=gettext_lazy("Equipamento na agenda"),
        required=False,
        help_text=gettext_lazy("O recurso da agenda que este aparelho é: fica bloqueado durante a manutenção."),
    )
    acquired_on = forms.DateField(
        label=gettext_lazy("Data de aquisição"),
        required=False,
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
    )
    warranty_until = forms.DateField(
        label=gettext_lazy("Fim da garantia"),
        required=False,
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
    )
    acquisition_value = MoneyField(label=gettext_lazy("Valor de aquisição (R$)"), required=False)
    useful_life_months = forms.IntegerField(
        label=gettext_lazy("Vida útil (meses)"), required=False, min_value=1, max_value=600
    )
    residual_value = MoneyField(label=gettext_lazy("Valor residual (R$)"), required=False)
    notes = forms.CharField(label=gettext_lazy("Observações"), max_length=2000, required=False, widget=forms.Textarea)

    sections = (
        (
            gettext_lazy("Identificação"),
            (
                ("name", 6),
                ("kind", 6),
                ("manufacturer", 6),
                ("model", 6),
                ("serial_number", 4),
                ("anvisa_registration", 4),
                ("risk_class", 4),
            ),
        ),
        (gettext_lazy("Uso na clínica"), (("location", 6), ("responsible", 6), ("room", 12))),
        (
            gettext_lazy("Aquisição e garantia"),
            (
                ("supplier", 6),
                ("acquired_on", 3),
                ("warranty_until", 3),
                ("acquisition_value", 4),
                ("residual_value", 4),
                ("useful_life_months", 4),
                ("notes", 12),
            ),
        ),
    )

    def __init__(
        self, *args: Any, professionals: Any = (), suppliers: Any = (), rooms: Any = (), **kwargs: Any
    ) -> None:
        super().__init__(*args, **kwargs)
        none = [("", gettext_lazy("Nenhum"))]
        self.fields["responsible"].choices = none + [(str(item.sysid), item.display_name) for item in professionals]
        self.fields["supplier"].choices = none + [(str(item.sysid), item.name) for item in suppliers]
        self.fields["room"].choices = none + [(str(item.sysid), item.name) for item in rooms]


class StatusForm(forms.Form):
    status = forms.ChoiceField(label=gettext_lazy("Nova situação"), choices=Equipment.Status.choices)
    occurred_on = forms.DateField(
        label=gettext_lazy("Data"), widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"})
    )
    reason = forms.CharField(label=gettext_lazy("Motivo"), max_length=200, required=False)

    sections = (("", (("status", 6), ("occurred_on", 6), ("reason", 12))),)

    def __init__(self, *args: Any, statuses: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["status"].choices = list(statuses)


class PlanForm(forms.Form):
    kind = forms.ChoiceField(label=gettext_lazy("Tipo"), choices=MaintenancePlan.Kind.choices)
    description = forms.CharField(label=gettext_lazy("Descrição"), max_length=200, required=False)
    interval = forms.IntegerField(label=gettext_lazy("A cada"), min_value=1, max_value=100000)
    unit = forms.ChoiceField(label=gettext_lazy("Unidade"), choices=MaintenancePlan.Unit.choices)
    starts_on = forms.DateField(
        label=gettext_lazy("Contar a partir de"),
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
        help_text=gettext_lazy("A data da última execução antes do cadastro, ou de hoje."),
    )
    notice = forms.IntegerField(
        label=gettext_lazy("Avisar com antecedência de"),
        min_value=0,
        max_value=10000,
        initial=30,
        help_text=gettext_lazy("Em dias no plano por tempo; em usos no plano por uso."),
    )
    executor = forms.ChoiceField(label=gettext_lazy("Quem executa"), choices=MaintenancePlan.Executor.choices)
    supplier = show_when(
        forms.ChoiceField(label=gettext_lazy("Fornecedor"), required=False),
        "executor",
        MaintenancePlan.Executor.SUPPLIER.value,
    )

    sections = (
        (
            "",
            (
                ("kind", 6),
                ("description", 6),
                ("interval", 3),
                ("unit", 3),
                ("starts_on", 6),
                ("notice", 6),
                ("executor", 6),
                ("supplier", 12),
            ),
        ),
    )

    def __init__(self, *args: Any, suppliers: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["supplier"].choices = [("", gettext_lazy("Nenhum"))] + [
            (str(item.sysid), item.name) for item in suppliers
        ]


class OrderForm(forms.Form):
    kind = forms.ChoiceField(label=gettext_lazy("Tipo"), choices=ServiceOrder.Kind.choices)
    executor = forms.ChoiceField(label=gettext_lazy("Quem executa"), choices=MaintenancePlan.Executor.choices)
    plan = show_when(
        forms.ChoiceField(label=gettext_lazy("Plano"), required=False),
        "kind",
        *(value for value in ServiceOrder.Kind.values if value != ServiceOrder.Kind.CORRECTIVE),
    )
    supplier = show_when(
        forms.ChoiceField(label=gettext_lazy("Fornecedor"), required=False),
        "executor",
        MaintenancePlan.Executor.SUPPLIER.value,
    )
    problem = forms.CharField(
        label=gettext_lazy("Problema"),
        max_length=2000,
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text=gettext_lazy("Obrigatório na ordem corretiva. Não escreva dados de pacientes."),
    )

    sections = (("", (("kind", 6), ("executor", 6), ("plan", 6), ("supplier", 6), ("problem", 12))),)

    def __init__(self, *args: Any, plans: Any = (), suppliers: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        kinds = dict(MaintenancePlan.Kind.choices)
        self.fields["plan"].choices = [("", gettext_lazy("Avulsa"))] + [
            (str(item.sysid), item.description or kinds[item.kind]) for item in plans if item.is_active
        ]
        self.fields["supplier"].choices = [("", gettext_lazy("Nenhum"))] + [
            (str(item.sysid), item.name) for item in suppliers
        ]


class CloseForm(forms.Form):
    performed_on = forms.DateField(
        label=gettext_lazy("Data da execução"), widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"})
    )
    result = forms.ChoiceField(label=gettext_lazy("Resultado"), choices=ServiceOrder.Result.choices)
    restriction = show_when(
        forms.CharField(label=gettext_lazy("Restrição"), max_length=500, required=False),
        "result",
        ServiceOrder.Result.RESTRICTED.value,
    )
    report = forms.CharField(label=gettext_lazy("Laudo"), max_length=4000, required=False, widget=forms.Textarea)
    parts_cost = MoneyField(label=gettext_lazy("Peças (R$)"), required=False)
    service_cost = MoneyField(label=gettext_lazy("Serviço (R$)"), required=False)
    category = forms.ChoiceField(
        label=gettext_lazy("Categoria da conta a pagar"),
        required=False,
        help_text=gettext_lazy("Com uma categoria e um custo, a conta vai para o financeiro."),
    )
    due_date = forms.DateField(
        label=gettext_lazy("Vencimento da conta"),
        required=False,
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
    )

    sections = (
        ("", (("performed_on", 6), ("result", 6), ("restriction", 12), ("report", 12))),
        (
            gettext_lazy("Custo"),
            (("parts_cost", 6), ("service_cost", 6), ("category", 6), ("due_date", 6)),
        ),
    )

    def __init__(self, *args: Any, categories: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["category"].choices = [("", gettext_lazy("Não lançar"))] + [
            (item.code, item.label) for item in categories
        ]

    def clean(self) -> dict[str, Any]:
        data = super().clean()
        if data.get("category") and not data.get("due_date"):
            self.add_error("due_date", gettext_lazy("Informe o vencimento da conta."))
        return data


class AcquisitionForm(forms.Form):
    category = forms.ChoiceField(label=gettext_lazy("Categoria"))
    due_date = forms.DateField(
        label=gettext_lazy("Vencimento"), widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"})
    )

    sections = (("", (("category", 6), ("due_date", 6))),)

    def __init__(self, *args: Any, categories: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["category"].choices = [(item.code, item.label) for item in categories]


class PeriodForm(forms.Form):
    start = forms.DateField(label=gettext_lazy("De"), widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))
    end = forms.DateField(label=gettext_lazy("Até"), widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))

    sections = (("", (("start", 6), ("end", 6))),)

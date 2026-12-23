"""Forms of the Indicadores pages."""

from __future__ import annotations

from typing import Any

from django import forms
from django.utils.translation import gettext_lazy

from .models import Goal


class SetupForm(forms.Form):
    writer_groups = forms.MultipleChoiceField(
        label=gettext_lazy("Quem cuida dos indicadores"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text=gettext_lazy("Veem os indicadores, cadastram as metas e importam o histórico."),
    )
    reader_groups = forms.MultipleChoiceField(
        label=gettext_lazy("Quem só consulta"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text=gettext_lazy(
            "Veem os indicadores das agendas que leem. Os valores em dinheiro só aparecem para quem "
            "também lê o financeiro."
        ),
    )

    def __init__(self, *args: Any, groups: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        for name in ("writer_groups", "reader_groups"):
            self.fields[name].choices = [(str(item.sysid), item.name) for item in groups]


class FilterForm(forms.Form):
    start = forms.DateField(label=gettext_lazy("De"), widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))
    end = forms.DateField(label=gettext_lazy("Até"), widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))
    schedule = forms.ChoiceField(label=gettext_lazy("Agenda"), required=False)
    professional = forms.ChoiceField(label=gettext_lazy("Profissional"), required=False)

    def __init__(self, *args: Any, schedules: Any = (), professionals: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["schedule"].choices = [("", gettext_lazy("Todas"))] + [
            (str(item.sysid), item.name) for item in schedules
        ]
        self.fields["professional"].choices = [("", gettext_lazy("Todos"))] + [
            (str(key), name) for key, name in professionals
        ]


class ImportForm(forms.Form):
    start = forms.DateField(label=gettext_lazy("De"), widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))
    end = forms.DateField(label=gettext_lazy("Até"), widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))

    sections = (("", (("start", 6), ("end", 6))),)


class GoalForm(forms.Form):
    professional = forms.ChoiceField(label=gettext_lazy("Profissional"))
    metric = forms.ChoiceField(label=gettext_lazy("Medida"), choices=Goal.Metric.choices)
    target = forms.CharField(
        label=gettext_lazy("Alvo"),
        max_length=20,
        help_text=gettext_lazy("Na receita, o valor em reais (como 15000,00); nas consultas, quantas."),
    )

    sections = (("", (("professional", 4), ("metric", 4), ("target", 4))),)

    def __init__(self, *args: Any, professionals: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["professional"].choices = [(str(key), name) for key, name in professionals]

    def clean(self) -> dict[str, Any]:
        data = super().clean()
        text = str(data.get("target", "")).strip()
        if not text:
            return data
        if data.get("metric") == Goal.Metric.REVENUE:
            amount = to_centavos(text)
            if amount is None or amount <= 0:
                self.add_error("target", gettext_lazy("Informe o valor em reais, maior que zero."))
            else:
                data["target"] = amount
        elif text.isdigit() and int(text) > 0:
            data["target"] = int(text)
        else:
            self.add_error("target", gettext_lazy("Informe quantas consultas, maior que zero."))
        return data


def to_centavos(text: str) -> int | None:
    """ "15.000,50" or "15000,5" or "15000" -> centavos; ``None`` when it is not an amount."""
    cleaned = text.replace("R$", "").replace(" ", "").replace(".", "")
    whole, _, cents = cleaned.partition(",")
    if not whole.isdigit() or (cents and (not cents.isdigit() or len(cents) > 2)):
        return None
    return int(whole) * 100 + int(cents.ljust(2, "0") or 0)

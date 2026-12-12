"""Forms of the Messages pages; the service validates again and has the last word."""

from __future__ import annotations

from typing import Any

from django import forms
from django.utils.translation import gettext_lazy


class SetupForm(forms.Form):
    reader_groups = forms.MultipleChoiceField(
        label=gettext_lazy("Quem vê as mensagens enviadas aos pacientes"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text=gettext_lazy("O histórico mostra o tipo, o canal e a situação de cada mensagem, nunca o contato."),
    )

    def __init__(self, *args: Any, groups: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["reader_groups"].choices = [(str(group.sysid), group.name) for group in groups]


class WhatsAppForm(forms.Form):
    phone_number_id = forms.CharField(
        label=gettext_lazy("Identificador do número"),
        required=False,
        max_length=30,
        help_text=gettext_lazy("O “Phone number ID” do número da clínica no WhatsApp Manager da Meta."),
        widget=forms.TextInput(attrs={"autocomplete": "off", "inputmode": "numeric"}),
    )
    business_account_id = forms.CharField(
        label=gettext_lazy("Identificador da conta"),
        required=False,
        max_length=30,
        help_text=gettext_lazy("O “WhatsApp Business Account ID” da clínica."),
        widget=forms.TextInput(attrs={"autocomplete": "off", "inputmode": "numeric"}),
    )


class TemplateForm(forms.Form):
    kind = forms.ChoiceField(label=gettext_lazy("Tipo de mensagem"))
    name = forms.CharField(
        label=gettext_lazy("Nome"), max_length=120, widget=forms.TextInput(attrs={"autocomplete": "off"})
    )
    body = forms.CharField(
        label=gettext_lazy("Texto"),
        max_length=1000,
        widget=forms.Textarea(attrs={"rows": 4}),
        help_text=gettext_lazy(
            "Use só os marcadores {data}, {hora}, {local}, {profissional} e {link}. Nunca escreva o tipo de atendimento, "
            "procedimento ou diagnóstico."
        ),
    )
    whatsapp_template = forms.CharField(
        label=gettext_lazy("Modelo aprovado no WhatsApp"),
        max_length=120,
        help_text=gettext_lazy(
            "Nome do modelo de utilidade aprovado na Meta, com as variáveis na ordem dos marcadores do texto."
        ),
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )

    def __init__(self, *args: Any, kinds: Any = (), editing: bool = False, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["kind"].choices = [(code, label) for code, label in kinds]
        if editing:
            del self.fields["kind"]


class RuleForm(forms.Form):
    schedule = forms.ChoiceField(label=gettext_lazy("Agenda"))
    hours_before = forms.IntegerField(
        label=gettext_lazy("Horas antes da consulta"),
        min_value=1,
        max_value=168,
        help_text=gettext_lazy("De 1 a 168 horas (uma semana)."),
    )
    template = forms.ChoiceField(label=gettext_lazy("Modelo"))

    def __init__(self, *args: Any, schedules: Any = (), templates: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["schedule"].choices = [(str(row.sysid), row.name) for row in schedules]
        self.fields["template"].choices = [(str(row.sysid), row.name) for row in templates]


class SurveyRuleForm(forms.Form):
    schedule = forms.ChoiceField(label=gettext_lazy("Agenda"))
    hours_after = forms.IntegerField(
        label=gettext_lazy("Horas depois da consulta"),
        min_value=1,
        max_value=72,
        initial=2,
        help_text=gettext_lazy("De 1 a 72 horas depois de a consulta ser concluída."),
    )
    template = forms.ChoiceField(label=gettext_lazy("Modelo"))

    def __init__(self, *args: Any, schedules: Any = (), templates: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["schedule"].choices = [(str(row.sysid), row.name) for row in schedules]
        self.fields["template"].choices = [(str(row.sysid), row.name) for row in templates]


class MonthForm(forms.Form):
    """The month of the usage page (#92), as the browser's month field sends it (``2026-12``)."""

    month = forms.DateField(
        label=gettext_lazy("Mês"),
        input_formats=("%Y-%m",),
        widget=forms.DateInput(attrs={"type": "month"}, format="%Y-%m"),
    )


class PeriodForm(forms.Form):
    date_from = forms.DateField(label=gettext_lazy("De"), widget=forms.DateInput(attrs={"type": "date"}))
    date_to = forms.DateField(label=gettext_lazy("Até"), widget=forms.DateInput(attrs={"type": "date"}))

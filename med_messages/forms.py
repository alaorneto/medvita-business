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
        help_text=gettext_lazy(
            "Cada mensagem sai pelo canal preferido do cadastro e só com consentimento. O histórico mostra o tipo, o "
            "canal e a situação de cada uma, nunca o contato."
        ),
    )

    def __init__(self, *args: Any, groups: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["reader_groups"].choices = [(str(group.sysid), group.name) for group in groups]


class WhatsAppForm(forms.Form):
    phone_number_id = forms.CharField(
        label=gettext_lazy("Identificador do número"),
        required=False,
        max_length=30,
        help_text=gettext_lazy("No WhatsApp Manager, em Números de telefone."),
        widget=forms.TextInput(attrs={"autocomplete": "off", "inputmode": "numeric"}),
    )
    business_account_id = forms.CharField(
        label=gettext_lazy("Identificador da conta"),
        required=False,
        max_length=30,
        help_text=gettext_lazy("É o WhatsApp Business Account ID."),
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
            "Use só os marcadores {data}, {hora}, {local}, {profissional}, {telefone} e {link}; numa campanha, só "
            "{descadastro}, que é obrigatório. Nunca escreva o tipo de atendimento, procedimento ou diagnóstico."
        ),
    )
    whatsapp_template = forms.CharField(
        label=gettext_lazy("Modelo aprovado no WhatsApp"),
        max_length=120,
        help_text=gettext_lazy(
            "Nome do modelo aprovado na Meta (de utilidade; de marketing, numa campanha), com as variáveis na ordem "
            "dos marcadores do texto."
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
    date_from = forms.DateField(
        label=gettext_lazy("De"), widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
    )
    date_to = forms.DateField(
        label=gettext_lazy("Até"), widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
    )


class CampaignForm(forms.Form):
    """A new campaign (#129): the segment is read on the send's day; only who consented receives it."""

    request_key = forms.UUIDField(widget=forms.HiddenInput)
    name = forms.CharField(
        label=gettext_lazy("Nome"),
        max_length=120,
        help_text=gettext_lazy("Só a clínica vê o nome. Por exemplo: “Aniversariantes de março”."),
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )
    segment = forms.ChoiceField(label=gettext_lazy("Para quem"), widget=forms.RadioSelect)
    inactive_months = forms.IntegerField(
        label=gettext_lazy("Meses sem consulta"),
        required=False,
        min_value=1,
        max_value=36,
        initial=12,
        help_text=gettext_lazy(
            "Só para “Inativos há N meses”: a última consulta realizada foi antes disso e não há outra marcada."
        ),
    )
    template = forms.ChoiceField(label=gettext_lazy("Modelo"))
    send_date = forms.DateField(
        label=gettext_lazy("Dia do envio"), widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
    )
    send_time = forms.TimeField(
        label=gettext_lazy("Hora do envio"), initial="09:00", widget=forms.TimeInput(attrs={"type": "time"})
    )

    def __init__(self, *args: Any, templates: Any = (), **kwargs: Any) -> None:
        from uuid import uuid4

        from django.utils import timezone

        from . import services

        kwargs.setdefault("initial", {})
        kwargs["initial"].setdefault("request_key", uuid4())
        kwargs["initial"].setdefault("send_date", timezone.localdate())
        super().__init__(*args, **kwargs)
        self.fields["segment"].choices = list(services.SEGMENTS.items())
        self.fields["template"].choices = [(str(row.sysid), row.name) for row in templates]

    def clean(self) -> dict[str, Any]:
        from datetime import datetime

        from django.utils import timezone

        values = super().clean()
        if values.get("segment") == "inactive" and values.get("inactive_months") is None:
            self.add_error("inactive_months", gettext_lazy("Informe quantos meses sem consulta."))
        if values.get("send_date") and values.get("send_time"):
            values["send_at"] = datetime.combine(
                values["send_date"], values["send_time"], tzinfo=timezone.get_current_timezone()
            )
        return values


class InboxSetupForm(forms.Form):
    writer_groups = forms.MultipleChoiceField(
        label=gettext_lazy("Quem atende as conversas dos pacientes"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text=gettext_lazy("Só os grupos escolhidos leem as conversas do WhatsApp da clínica."),
    )

    def __init__(self, *args: Any, groups: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["writer_groups"].choices = [(str(row.sysid), row.name) for row in groups]


class ReplyForm(forms.Form):
    text = forms.CharField(
        label=gettext_lazy("Resposta"),
        max_length=4096,
        widget=forms.Textarea(attrs={"rows": 3}),
    )
    idempotency_key = forms.CharField(widget=forms.HiddenInput, max_length=200)


class QuickReplyForm(forms.Form):
    title = forms.CharField(label=gettext_lazy("Título"), max_length=60)
    text = forms.CharField(label=gettext_lazy("Texto"), max_length=1000, widget=forms.Textarea(attrs={"rows": 3}))
    idempotency_key = forms.CharField(widget=forms.HiddenInput, max_length=200)


class InboxSettingsForm(forms.Form):
    booking_assistant = forms.BooleanField(
        label=gettext_lazy("Assistente de marcação"),
        required=False,
        help_text=gettext_lazy(
            "Responde a quem escreve com as opções de marcar ou remarcar nos horários publicados para a "
            "marcação online, até alguém assumir a conversa."
        ),
    )
    reopen_template = forms.CharField(
        label=gettext_lazy("Modelo para retomar a conversa"),
        max_length=120,
        required=False,
        help_text=gettext_lazy(
            "Nome de um modelo de utilidade aprovado na Meta, sem variáveis. Passadas 24 horas da última "
            "mensagem do paciente, só um modelo aprovado pode ser enviado."
        ),
    )
    expected_revision = forms.IntegerField(widget=forms.HiddenInput)


class ForwardForm(forms.Form):
    """To whom a conversation goes (#228): a professional of the agenda, or back to the reception."""

    RECEPTION = "reception"

    to = forms.ChoiceField(label=gettext_lazy("Para quem"), widget=forms.RadioSelect)
    note = forms.CharField(
        label=gettext_lazy("Recado para quem recebe"),
        required=False,
        max_length=500,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text=gettext_lazy("O paciente não vê este recado."),
    )
    expected_revision = forms.IntegerField(widget=forms.HiddenInput)

    def __init__(self, *args: Any, choices: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["to"].choices = list(choices)

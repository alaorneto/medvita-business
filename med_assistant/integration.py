"""What the Assistente app plugs into the core and Medvita Core, called in ``ready()``.

The actions of the encounter draft's bar ("Gravar a consulta" and "Resumir o histórico", only for
the draft's author), the consent purpose of the recording, the section that records the AI's
support in the encounter, the clinic setup step (the terms of use), the jobs, the usage meters and
the vocabularies of the situations.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from django.utils.translation import gettext, gettext_lazy

APP_LABEL = "med_assistant"
SETUP_STEP = "med_assistant.terms"
RECORDING_DOMAIN = "med_assistant.recording"
DRAFT_DOMAIN = "med_assistant.draft"
SUMMARY_DOMAIN = "med_assistant.summary"
RECORDING_STATES = {
    "queued": (gettext_lazy("Na fila"), "neutral"),
    "transcribing": (gettext_lazy("Transcrevendo"), "warning"),
    "drafting": (gettext_lazy("Preparando os rascunhos"), "warning"),
    "drafted": (gettext_lazy("Rascunhos para revisar"), "brand"),
    "failed": (gettext_lazy("Falhou"), "danger"),
    "closed": (gettext_lazy("Concluída"), "success"),
}
DRAFT_STATES = {
    "proposed": (gettext_lazy("Para revisar"), "brand"),
    "accepted": (gettext_lazy("Aceito"), "success"),
    "discarded": (gettext_lazy("Descartado"), "neutral"),
    "expired": (gettext_lazy("Expirado"), "neutral"),
}
SUMMARY_STATES = {
    "queued": (gettext_lazy("Preparando"), "warning"),
    "ready": (gettext_lazy("Pronto"), "brand"),
    "shown": (gettext_lazy("Mostrado"), "success"),
    "failed": (gettext_lazy("Falhou"), "danger"),
    "expired": (gettext_lazy("Expirado"), "neutral"),
}


def setup_done(*, actor: Any) -> bool:
    from .service_api import AssistantService

    return AssistantService().is_set_up(actor=actor)


def draft_visible(*, actor: Any, patient_id: UUID, chart_id: UUID, encounter_id: UUID) -> bool:
    """``visible`` of the draft's actions: the assistant read by the actor (the editor shows them only to the author).

    Without the assistant (not set up, or not given to the actor) the actions are hidden; with terms
    to accept again, they are shown disabled.
    """
    from .service_api import TERMS_VERSION, AssistantService

    return AssistantService().assistant(actor=actor).terms_version == TERMS_VERSION


def contributions() -> tuple[Any, ...]:
    from skeleton.system.slots import SlotContribution

    return (
        SlotContribution(
            slot="med_records.encounter_draft_actions",
            name="med_assistant.record",
            owner_app=APP_LABEL,
            label=gettext_lazy("Gravar a consulta"),
            visible=draft_visible,
            url_name="med_assistant:encounter",
            method="get",
            order=50,
        ),
        SlotContribution(
            slot="med_records.encounter_draft_actions",
            name="med_assistant.summary",
            owner_app=APP_LABEL,
            label=gettext_lazy("Resumir o histórico"),
            visible=draft_visible,
            url_name="med_assistant:encounter_summary",
            method="get",
            order=52,
        ),
    )


def register_all() -> None:
    """Called in ``ready()``: the slots, the purpose, the section, the step, the jobs and the vocabularies."""
    from applications.med_patients.service_api import (
        ConsentPurpose,
        SetupStep,
        register_consent_purpose,
        register_setup_step,
    )
    from applications.med_records.service_api import SectionType, register_section_type
    from skeleton.system.slots import contribute
    from skeleton.web.vocabulary import register_status

    from . import jobs
    from .service_api import AI_SECTION, PURPOSE

    for item in contributions():
        contribute(item)
    register_status(RECORDING_DOMAIN, RECORDING_STATES)
    register_status(DRAFT_DOMAIN, DRAFT_STATES)
    register_status(SUMMARY_DOMAIN, SUMMARY_STATES)
    register_consent_purpose(
        ConsentPurpose(
            PURPOSE,
            gettext_lazy("Gravação da consulta pelo assistente de IA"),
            gettext_lazy(
                "O áudio da consulta é gravado e transcrito no Brasil (Amazon Transcribe, em São Paulo) e "
                "apagado logo depois. O texto da transcrição vai ao modelo de inteligência artificial Claude, "
                "no Amazon Bedrock, que pode processá-lo fora do Brasil, só para propor ao médico o rascunho "
                "do atendimento, sem guardá-lo nem usá-lo para treino. A transcrição e o rascunho ficam no "
                "sistema até o médico revisar, por no máximo 7 dias. O médico revisa e assina o prontuário; "
                "o paciente pode recusar ou revogar a qualquer momento, sem prejuízo do atendimento."
            ),
        )
    )
    register_section_type(
        SectionType(
            AI_SECTION,
            gettext_lazy("Apoio de inteligência artificial"),
        )
    )
    register_setup_step(
        SetupStep(
            SETUP_STEP,
            gettext("Assistente de IA"),
            "med_assistant:setup",
            setup_done,
            66,
            description=gettext_lazy(
                "Grava a consulta com o consentimento do paciente e sugere o texto, que o médico revisa."
            ),
        )
    )
    jobs.register()

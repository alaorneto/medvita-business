"""Service API of the reference app (tests only): it uses Medvita Core only through its service APIs."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from applications.med_patients.service_api import PatientInput, PatientService
from skeleton.service_api import ServiceAPI, service_method

APP_LABEL = "med_business_example"

__all__ = ["ReferencePatient", "ReferenceService"]


@dataclass(frozen=True, slots=True)
class ReferencePatient:
    sysid: UUID
    full_name: str


class ReferenceService(ServiceAPI):
    """Registers and reads patients through ``PatientService``, as every Business app must."""

    app_label = APP_LABEL

    @service_method(read_only=False, since="0.1.0")
    def register_patient(self, *, actor: Any, full_name: str, idempotency_key: str) -> ReferencePatient:
        """Register a patient in the organization's default registry.

        Autorização: a de ``PatientService.create`` (alteração no cadastro).
        Erros: os de ``PatientService.create``.
        Efeitos: os de ``PatientService.create``; a mesma chave do mesmo ator devolve o mesmo paciente.
        """
        info = PatientService().create(
            actor=actor, data=PatientInput(full_name=full_name), idempotency_key=f"{APP_LABEL}:{idempotency_key}"
        )
        return ReferencePatient(info.sysid, info.full_name)

    @service_method(read_only=True, since="0.1.0")
    def patient(self, *, actor: Any, patient_id: UUID) -> ReferencePatient:
        """Read a patient.

        Autorização: a de ``PatientService.get`` (leitura do cadastro).
        Erros: NotFound para paciente de outra organização ou ilegível.
        Efeitos: nenhum.
        """
        info = PatientService().get(actor=actor, patient_id=patient_id)
        return ReferencePatient(info.sysid, info.full_name)

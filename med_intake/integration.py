"""What the Pré-consulta app plugs into Medvita Core, called in ``ready()``: the clinic setup step."""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext

SETUP_STEP = "med_intake.center"


def setup_done(*, actor: Any) -> bool:
    from .service_api import IntakeService

    return IntakeService().is_set_up(actor=actor)


def register_all() -> None:
    from applications.med_patients.service_api import SetupStep, register_setup_step

    register_setup_step(SetupStep(SETUP_STEP, gettext("Pré-consulta"), "med_intake:setup", setup_done, 70))

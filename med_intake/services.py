"""What the Pré-consulta service builds on the models: the default form of the setup.

The default form ("Anamnese geral") is built with the same functions the pages use, so it obeys the
same rules as a form the clinic writes; the clinic edits it and publishes its own versions.
"""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext

from . import definition as spec


def _question(kind: str, label: str, **values: Any) -> dict[str, Any]:
    return {"type": kind, "label": label, **values}


def default_definition() -> dict[str, Any]:
    """The definition of "Anamnese geral": the complaint, history, habits and the four ready-made blocks."""
    draft = spec.empty()
    draft, complaint = spec.add_section(draft, title=gettext("Motivo da consulta"))
    draft, _ = spec.add_question(
        draft, complaint, _question("long_text", gettext("O que traz você à consulta?"), required=True)
    )
    draft, _ = spec.add_question(
        draft,
        complaint,
        _question("short_text", gettext("Há quanto tempo?"), help=gettext("Por exemplo: duas semanas.")),
    )
    draft, history = spec.add_section(draft, title=gettext("Doenças e cirurgias"))
    draft, illness = spec.add_question(draft, history, _question("yes_no", gettext("Tem alguma doença crônica?")))
    draft, _ = spec.add_question(
        draft,
        history,
        _question(
            "long_text",
            gettext("Quais doenças?"),
            help=gettext("Por exemplo: diabetes, pressão alta, asma."),
            condition_question=illness,
            condition_value="yes",
        ),
    )
    draft, surgery = spec.add_question(draft, history, _question("yes_no", gettext("Já fez alguma cirurgia?")))
    draft, _ = spec.add_question(
        draft,
        history,
        _question(
            "long_text", gettext("Quais cirurgias, e em que ano?"), condition_question=surgery, condition_value="yes"
        ),
    )
    draft, _ = spec.add_section(draft, block="allergies")
    draft, _ = spec.add_section(draft, block="medications")
    draft, habits = spec.add_section(draft, title=gettext("Hábitos"))
    draft, _ = spec.add_question(
        draft,
        habits,
        _question(
            "single_choice",
            gettext("Você fuma?"),
            choices=[gettext("Nunca fumei"), gettext("Fumo"), gettext("Parei de fumar")],
        ),
    )
    draft, _ = spec.add_question(
        draft,
        habits,
        _question(
            "single_choice",
            gettext("Com que frequência bebe álcool?"),
            choices=[gettext("Não bebo"), gettext("Socialmente"), gettext("Toda semana"), gettext("Todo dia")],
        ),
    )
    draft, _ = spec.add_question(
        draft,
        habits,
        _question(
            "single_choice",
            gettext("Pratica atividade física?"),
            choices=[gettext("Não pratico"), gettext("1 ou 2 vezes por semana"), gettext("3 vezes ou mais por semana")],
        ),
    )
    draft, family = spec.add_section(draft, title=gettext("Histórico familiar"))
    draft, _ = spec.add_question(
        draft,
        family,
        _question(
            "long_text",
            gettext("Alguém da família tem ou teve doenças como diabetes, pressão alta, câncer ou doenças do coração?"),
            help=gettext("Diga quem e qual doença."),
        ),
    )
    draft, _ = spec.add_section(draft, block="contact")
    draft, _ = spec.add_section(draft, block="coverage")
    return draft

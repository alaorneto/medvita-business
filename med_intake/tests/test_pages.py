"""Configurações › Pré-consulta (#172), through the pages: the administration builds and publishes a form.

The pages only call the services; anyone who does not change the center gets the 404 of a missing page.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from django.test import Client
from django.urls import reverse

from applications.med_scheduling.service_api import SchedulingService

from ..service_api import IntakeService

APP_DIR = Path(__file__).resolve().parents[1]
INLINE_SCRIPT = re.compile(r"<script(?![^>]*\bsrc=)", re.IGNORECASE)
UNSAFE = re.compile(r"\sstyle=|\son[a-z]+=", re.IGNORECASE)


@pytest.fixture
def ready(clinic):
    clinic.activate("med_intake")
    groups = clinic.a.groups
    with clinic.as_user(clinic.a.admin) as admin:
        SchedulingService().setup(
            actor=admin,
            practice_name="Consultório Central",
            reader_group_ids=tuple(groups.values()),
            manager_group_ids=(groups["reception"],),
            idempotency_key="practice",
        )
        SchedulingService().add_appointment_type(actor=admin, code="consulta", name="Consulta", idempotency_key="kind")
        IntakeService().setup(
            actor=admin, reader_group_ids=(groups["reception"], groups["professionals"]), idempotency_key="intake"
        )
    return clinic


def client_for(user):
    client = Client()
    client.force_login(user)
    return client


def url(clinic, name, *args):
    return reverse(f"med_intake:{name}", args=(clinic.org_a.pk, *args))


def form_of(clinic, name):
    with clinic.as_user(clinic.a.admin) as admin:
        service = IntakeService()
        row = next(item for item in service.forms(actor=admin) if item.name == name)
        return service.form(actor=admin, form_id=row.sysid)


def test_pages_use_only_the_services_and_no_inline_code():
    source = (APP_DIR / "views.py").read_text(encoding="utf-8")
    assert ".objects" not in source and "authorized_queryset" not in source and "models" not in source
    for template in (APP_DIR / "templates").rglob("*.html"):
        text = template.read_text(encoding="utf-8")
        assert not INLINE_SCRIPT.search(text), template.name
        assert not UNSAFE.search(text), template.name


def test_the_administration_builds_and_publishes_a_form(ready):
    client = client_for(ready.a.admin)
    screen = client.get(url(ready, "settings"))
    assert screen.status_code == 302 and screen["Location"] == url(ready, "settings_forms")
    page = client.get(url(ready, "settings_forms"))
    assert page.status_code == 200
    assert "Anamnese geral" in page.content.decode() and "Envio por tipo de consulta" in page.content.decode()
    page = client.get(url(ready, "form_new"))
    token = re.search(r'name="token" value="([0-9a-f-]{36})"', page.content.decode()).group(1)
    created = client.post(url(ready, "form_new"), {"name": "Retorno", "description": "", "token": token})
    assert created.status_code == 302
    again = client.post(url(ready, "form_new"), {"name": "Retorno", "description": "", "token": token})
    assert again.status_code == 302 and again["Location"] == created["Location"]  # a second submit, the same form
    detail = form_of(ready, "Retorno")
    form_id = detail.form.sysid
    change = url(ready, "form_change", form_id)
    assert (
        client.post(
            change, {"op": "add_section", "title": "Como está", "expected_revision": detail.form.revision}
        ).status_code
        == 302
    )
    detail = form_of(ready, "Retorno")
    section = detail.sections[0].key
    new_question = url(ready, "question_new", form_id, section)
    blank = client.get(new_question)
    assert blank.status_code == 200
    # The options and "Quando mostrar" are not "(opcional)": the options are required when they show.
    html = blank.content.decode()
    for label in ("Opções", "Quando mostrar"):
        assert f'<span class="field-label">{label}</span></label>' in html, label
    assert '<span class="field-label">Unidade</span> <span class="optional">' in html
    assert not re.search(r'name="choices"[^>]* required', html)
    posted = client.post(
        new_question,
        {
            "label": "Teve febre?",
            "type": "yes_no",
            "required": "on",
            "condition": "",
            "expected_revision": detail.form.revision,
        },
    )
    assert posted.status_code == 302
    detail = form_of(ready, "Retorno")
    fever = detail.sections[0].questions[0].key
    page = client.get(new_question)
    assert f'value="{fever}=yes"' in page.content.decode()  # the earlier yes/no can condition the new one
    posted = client.post(
        new_question,
        {
            "label": "Qual a temperatura?",
            "type": "number",
            "unit": "°C",
            "min_value": "34",
            "max_value": "43",
            "condition": f"{fever}=yes",
            "expected_revision": detail.form.revision,
        },
    )
    assert posted.status_code == 302
    detail = form_of(ready, "Retorno")
    assert detail.sections[0].questions[1].condition_question == fever
    page = client.get(url(ready, "form", form_id))
    text = page.content.decode()
    assert page.status_code == 200 and "Publicar a versão 1" in text and "Se “Teve febre?” é Sim" in text
    published = client.post(change, {"op": "publish", "expected_revision": detail.form.revision})
    assert published.status_code == 302
    detail = form_of(ready, "Retorno")
    assert detail.form.published_version == 1
    version = client.get(url(ready, "version", form_id, detail.versions[0].sysid))
    assert version.status_code == 200 and "Qual a temperatura?" in version.content.decode()
    # A stale page is told so, and nothing changes.
    stale = client.post(change, {"op": "add_section", "title": "Outra", "expected_revision": 0}, follow=True)
    assert "mudou desde que a página abriu" in stale.content.decode()
    assert len(form_of(ready, "Retorno").sections) == 1


def test_an_invalid_question_comes_back_with_the_error_on_its_field(ready):
    client = client_for(ready.a.admin)
    detail = form_of(ready, "Anamnese geral")
    free = next(section for section in detail.sections if not section.block)
    page = client.post(
        url(ready, "question_new", detail.form.sysid, free.key),
        {"label": "Cor?", "type": "single_choice", "choices": "Azul", "expected_revision": detail.form.revision},
    )
    assert page.status_code == 400
    assert "Escreva de 2 a 20 opções" in page.content.decode()
    block = next(section for section in detail.sections if section.block)
    assert client.get(url(ready, "question_new", detail.form.sysid, block.key)).status_code == 404
    assert client.get(url(ready, "question", detail.form.sysid, block.questions[0].key)).status_code == 404


def test_an_appointment_type_is_linked_from_the_settings(ready):
    client = client_for(ready.a.admin)
    with ready.as_user(ready.a.admin) as admin:
        kind = SchedulingService().appointment_types(actor=admin)[0]
    form_id = form_of(ready, "Anamnese geral").form.sysid
    html = client.get(url(ready, "settings_types")).content.decode()
    assert url(ready, "type_link_add") in html and "Nenhum tipo de consulta recebe" in html
    assert "Ligar tipo de consulta" in client.get(url(ready, "type_link_add")).content.decode()
    posted = client.post(
        url(ready, "type_link_add"), {"appointment_type": str(kind.sysid), "form": str(form_id), "days_before": "3"}
    )
    assert posted.status_code == 302
    page = client.get(url(ready, "settings_types")).content.decode()
    assert "Consulta" in page and "Nenhum tipo de consulta recebe" not in page
    # With every type linked, the page to link one goes back to the list.
    assert client.get(url(ready, "type_link_add"))["Location"] == url(ready, "settings_types")


def test_the_situation_of_each_form_says_what_is_not_published(ready):
    client = client_for(ready.a.admin)
    with ready.as_user(ready.a.admin) as admin:
        IntakeService().create_form(actor=admin, name="Retorno", idempotency_key="return")
        detail = next(row for row in IntakeService().forms(actor=admin) if row.name == "Anamnese geral")
    html = client.get(url(ready, "settings_forms")).content.decode()
    assert "Ativo" in html and "Não publicado" in html and "Mudanças não publicadas" not in html
    with ready.as_user(ready.a.admin) as admin:
        IntakeService().add_section(actor=admin, form_id=detail.sysid, title="Sono", expected_revision=detail.revision)
    assert "Mudanças não publicadas" in client.get(url(ready, "settings_forms")).content.decode()


def test_who_does_not_change_the_center_never_gets_the_pages(ready):
    detail = form_of(ready, "Anamnese geral")
    for user in (ready.a.reception, ready.a.finance, ready.b.admin):
        client = client_for(user)
        for address in (
            url(ready, "settings_forms"),
            url(ready, "settings_types"),
            url(ready, "type_link_add"),
            url(ready, "form", detail.form.sysid),
            url(ready, "version", detail.form.sysid, detail.versions[0].sysid),
        ):
            assert client.get(address).status_code in (403, 404), (user, address)
        posted = client.post(
            url(ready, "form_change", detail.form.sysid), {"op": "publish", "expected_revision": detail.form.revision}
        )
        assert posted.status_code in (403, 404)


def test_the_setup_step_creates_the_center(clinic):
    clinic.activate("med_intake")
    client = client_for(clinic.a.admin)
    page = client.get(url(clinic, "settings_forms"))
    assert page.status_code == 200 and "Criar formulários" in page.content.decode()
    step = client.get(url(clinic, "setup"))
    assert step.status_code == 200 and "Não é preciso para começar a atender" in step.content.decode()
    assert "Agora não" in step.content.decode()
    with clinic.as_user(clinic.a.admin) as admin:
        reception = str(clinic.a.groups["reception"])
        assert not IntakeService().is_set_up(actor=admin)
    posted = client.post(url(clinic, "setup"), {"reader_groups": [reception]})
    assert posted.status_code == 302
    with clinic.as_user(clinic.a.reception) as actor:
        assert [form.name for form in IntakeService().forms(actor=actor)] == ["Anamnese geral"]

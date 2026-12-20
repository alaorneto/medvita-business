"""The form builder through the service (#172): setup, drafts, versions, appointment types and access.

Organization A sets the app up (the administrator, with reception and professionals reading the
center); B has the app active and its own center, and never sees A's forms.
"""

from __future__ import annotations

import pytest

from applications.med_scheduling.service_api import SchedulingService
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound, Unavailable

from ..service_api import IntakeService, QuestionInput


@pytest.fixture
def ready(clinic):
    clinic.activate("med_intake")
    for side in (clinic.a, clinic.b):
        groups = side.groups
        with clinic.as_user(side.admin, side.organization) as admin:
            SchedulingService().setup(
                actor=admin,
                practice_name="Consultório Central",
                reader_group_ids=tuple(groups.values()),
                manager_group_ids=(groups["reception"],),
                idempotency_key="practice",
            )
            IntakeService().setup(
                actor=admin,
                reader_group_ids=(groups["reception"], groups["professionals"]),
                idempotency_key="intake",
            )
    return clinic


def admin_of(clinic, side=None):
    side = side or clinic.a
    return clinic.as_user(side.admin, side.organization)


def new_form(actor, name="Retorno"):
    return IntakeService().create_form(actor=actor, name=name, idempotency_key=f"form-{name}")


def test_setup_creates_the_center_with_the_default_form_published(ready):
    service = IntakeService()
    with admin_of(ready) as admin:
        center = service.center(actor=admin)
        forms = service.forms(actor=admin)
        again = service.setup(actor=admin, idempotency_key="intake")
        detail = service.form(actor=admin, form_id=forms[0].sysid)
        with pytest.raises(Conflict) as excinfo:
            service.setup(actor=admin, idempotency_key="other")
    assert center.writable and again.sysid == center.sysid
    assert excinfo.value.code == "already_set_up"
    assert [form.name for form in forms] == ["Anamnese geral"]
    assert forms[0].published_version == 1 and not forms[0].draft_changed
    assert [version.number for version in detail.versions] == [1]
    assert {section.block for section in detail.sections} >= {"contact", "coverage", "allergies", "medications"}
    with ready.as_user(ready.a.reception) as reception:
        assert service.is_set_up(actor=reception)
        assert not service.center(actor=reception).writable


def test_a_form_is_built_published_and_its_old_version_stays_readable(ready):
    service = IntakeService()
    with admin_of(ready) as admin:
        form = new_form(admin)
        assert new_form(admin).sysid == form.sysid  # the same key gives the same form
        form = service.add_section(actor=admin, form_id=form.sysid, title="Como está", expected_revision=form.revision)
        section = service.form(actor=admin, form_id=form.sysid).sections[0].key
        form = service.add_question(
            actor=admin,
            form_id=form.sysid,
            section_key=section,
            question=QuestionInput("yes_no", "Teve febre?", required=True),
            expected_revision=form.revision,
        )
        fever = service.form(actor=admin, form_id=form.sysid).sections[0].questions[0].key
        form = service.add_question(
            actor=admin,
            form_id=form.sysid,
            section_key=section,
            question=QuestionInput(
                "number", "Qual a temperatura mais alta?", unit="°C", condition_question=fever, condition_value="yes"
            ),
            expected_revision=form.revision,
        )
        first = service.publish_form(actor=admin, form_id=form.sysid, expected_revision=form.revision)
        form = service.form(actor=admin, form_id=form.sysid).form
        with pytest.raises(Conflict) as excinfo:
            service.publish_form(actor=admin, form_id=form.sysid, expected_revision=form.revision)
        assert excinfo.value.code == "nothing_to_publish"
        form = service.add_block(actor=admin, form_id=form.sysid, block="allergies", expected_revision=form.revision)
        second = service.publish_form(actor=admin, form_id=form.sysid, expected_revision=form.revision)
        old = service.form_version(actor=admin, version_id=first.sysid)
        new = service.form_version(actor=admin, version_id=second.sysid)
    assert (first.number, second.number) == (1, 2)
    assert first.question_count == 2 and second.question_count == 3
    assert [s.block for s in old.sections] == [""] and [s.block for s in new.sections] == ["", "allergies"]
    question = old.sections[0].questions[1]
    assert (question.condition_question, question.condition_value, question.unit) == (fever, "yes", "°C")


def test_an_invalid_question_is_refused_on_its_field(ready):
    service = IntakeService()
    with admin_of(ready) as admin:
        form = new_form(admin)
        form = service.add_section(actor=admin, form_id=form.sysid, title="Seção", expected_revision=form.revision)
        section = service.form(actor=admin, form_id=form.sysid).sections[0].key
        cases = (
            (QuestionInput("rating", "Nota"), "type"),
            (QuestionInput("short_text", "Depois", condition_question="q999", condition_value="yes"), "condition"),
            (QuestionInput("single_choice", "Só uma", choices=("A",)), "choices"),
        )
        for question, field in cases:
            with pytest.raises(InvalidInput) as excinfo:
                service.add_question(
                    actor=admin,
                    form_id=form.sysid,
                    section_key=section,
                    question=question,
                    expected_revision=form.revision,
                )
            assert field in excinfo.value.errors
        with pytest.raises(InvalidInput):  # an empty draft is not published
            service.publish_form(actor=admin, form_id=form.sysid, expected_revision=form.revision)
        with pytest.raises(NotFound):
            service.add_question(
                actor=admin,
                form_id=form.sysid,
                section_key="s999",
                question=QuestionInput("short_text", "Onde?"),
                expected_revision=form.revision,
            )
        assert service.form(actor=admin, form_id=form.sysid).form.revision == form.revision


def test_a_stale_revision_is_refused_and_a_name_is_used_once(ready):
    service = IntakeService()
    with admin_of(ready) as admin:
        form = new_form(admin)
        service.add_section(actor=admin, form_id=form.sysid, title="Uma", expected_revision=form.revision)
        with pytest.raises(Conflict) as excinfo:
            service.add_section(actor=admin, form_id=form.sysid, title="Outra", expected_revision=form.revision)
        assert excinfo.value.code == "stale_revision"
        with pytest.raises(Conflict) as excinfo:
            service.create_form(actor=admin, name="Anamnese geral", idempotency_key="copy")
        assert excinfo.value.code == "form_exists"


def test_deactivating_keeps_the_form_and_its_versions(ready):
    service = IntakeService()
    with admin_of(ready) as admin:
        form = service.forms(actor=admin)[0]
        off = service.set_form_active(actor=admin, form_id=form.sysid, is_active=False, expected_revision=form.revision)
        assert service.forms(actor=admin, active_only=True) == ()
        assert [item.sysid for item in service.forms(actor=admin)] == [form.sysid]
        assert service.form(actor=admin, form_id=form.sysid).versions[0].number == 1
        service.set_form_active(actor=admin, form_id=form.sysid, is_active=True, expected_revision=off.revision)
        assert service.forms(actor=admin, active_only=True)[0].is_active


def test_an_appointment_type_gets_one_published_form(ready):
    service = IntakeService()
    with admin_of(ready) as admin:
        kind = SchedulingService().add_appointment_type(
            actor=admin, code="consulta", name="Consulta", idempotency_key="kind"
        )
        anamnesis = service.forms(actor=admin)[0]
        draft = new_form(admin)
        with pytest.raises(InvalidInput) as excinfo:  # never published
            service.link_appointment_type(
                actor=admin, appointment_type_id=kind.sysid, form_id=draft.sysid, days_before=2, idempotency_key="t1"
            )
        assert "form_id" in excinfo.value.errors
        for days in (0, 31):
            with pytest.raises(InvalidInput) as excinfo:
                service.link_appointment_type(
                    actor=admin,
                    appointment_type_id=kind.sysid,
                    form_id=anamnesis.sysid,
                    days_before=days,
                    idempotency_key="t1",
                )
            assert "days_before" in excinfo.value.errors
        link = service.link_appointment_type(
            actor=admin, appointment_type_id=kind.sysid, form_id=anamnesis.sysid, days_before=2, idempotency_key="t1"
        )
        assert (
            service.link_appointment_type(
                actor=admin,
                appointment_type_id=kind.sysid,
                form_id=anamnesis.sysid,
                days_before=2,
                idempotency_key="t1",
            )
            == link
        )
        with pytest.raises(Conflict) as excinfo:
            service.link_appointment_type(
                actor=admin,
                appointment_type_id=kind.sysid,
                form_id=anamnesis.sysid,
                days_before=3,
                idempotency_key="t2",
            )
        assert excinfo.value.code == "type_linked"
        off = service.update_appointment_type_form(
            actor=admin,
            link_id=link.sysid,
            form_id=anamnesis.sysid,
            days_before=5,
            is_active=False,
            expected_revision=link.revision,
        )
        assert (off.days_before, off.is_active) == (5, False)
        assert service.appointment_type_forms(actor=admin) == (off,)
    with admin_of(ready, ready.b) as other:
        foreign = SchedulingService().add_appointment_type(actor=other, code="b", name="De B", idempotency_key="kind")
    with admin_of(ready) as admin:
        with pytest.raises(InvalidInput) as excinfo:  # a type of another organization does not exist here
            service.link_appointment_type(
                actor=admin,
                appointment_type_id=foreign.sysid,
                form_id=anamnesis.sysid,
                days_before=2,
                idempotency_key="t3",
            )
        assert "appointment_type_id" in excinfo.value.errors


def test_only_the_administration_changes_and_only_readers_see(ready):
    service = IntakeService()
    with admin_of(ready) as admin:
        form = service.forms(actor=admin)[0]
    with ready.as_user(ready.a.reception) as reception:
        assert [item.sysid for item in service.forms(actor=reception)] == [form.sysid]
        assert service.form(actor=reception, form_id=form.sysid).writable is False
        with pytest.raises(Forbidden):
            service.create_form(actor=reception, name="Da recepção", idempotency_key="r")
        with pytest.raises(Forbidden):
            service.add_section(actor=reception, form_id=form.sysid, title="X", expected_revision=form.revision)
        with pytest.raises(Forbidden):
            service.publish_form(actor=reception, form_id=form.sysid, expected_revision=form.revision)
    with ready.as_user(ready.a.finance) as finance:
        with pytest.raises(NotFound):
            service.forms(actor=finance)
        with pytest.raises(NotFound):
            service.form(actor=finance, form_id=form.sysid)
        assert service.is_set_up(actor=finance)


def test_another_organization_never_sees_the_forms(ready):
    service = IntakeService()
    with admin_of(ready) as admin:
        form = service.forms(actor=admin)[0]
        version = service.form(actor=admin, form_id=form.sysid).versions[0]
    with admin_of(ready, ready.b) as other:
        assert form.sysid not in {item.sysid for item in service.forms(actor=other)}
        with pytest.raises(NotFound):
            service.form(actor=other, form_id=form.sysid)
        with pytest.raises(NotFound):
            service.form_version(actor=other, version_id=version.sysid)
        with pytest.raises(NotFound):
            service.add_section(actor=other, form_id=form.sysid, title="X", expected_revision=form.revision)


def test_the_app_turned_off_refuses_everything(ready):
    service = IntakeService()
    ready.deactivate("med_intake", ready.org_a)
    with admin_of(ready) as admin:
        with pytest.raises(Unavailable):
            service.forms(actor=admin)
        with pytest.raises(Unavailable):
            service.create_form(actor=admin, name="Nova", idempotency_key="n")


def test_a_published_version_never_changes(ready):
    from ..models import IntakeFormVersion

    service = IntakeService()
    with admin_of(ready) as admin:
        form = service.forms(actor=admin)[0]
        version = service.form(actor=admin, form_id=form.sysid).versions[0]
        row = IntakeFormVersion.objects.get(pk=version.sysid)
        row.definition = {"next": 1, "sections": []}
        with pytest.raises(Exception, match="cannot be changed"):
            row.save()
        # Nor in bulk.
        with pytest.raises(Exception, match="cannot be updated in bulk"):
            IntakeFormVersion.objects.filter(pk=version.sysid).update(definition={"next": 1, "sections": []})
        assert IntakeFormVersion.objects.get(pk=version.sysid).definition["sections"]

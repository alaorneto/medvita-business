"""The structured prescription (#100): the catalog, the items, the review and who reaches them.

Everything outside the app through the Medvita Core's services; the clinic of ``scenario.ready`` has
the doctor in the physicians' group (who prescribes) and in the professionals' (who writes the charts).
The issuance, which needs the doctor's professional record, is in ``tests/integration/test_prescriptions.py``.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from django.core.management import CommandError, call_command
from django.test import Client
from django.urls import reverse

from applications.med_records.service_api import RecordsService
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound

from .. import services
from ..models import MedicationProduct
from ..reference_data import CATALOG_VERSION
from ..service_api import PrescriptionService
from . import scenario

ready = scenario.ready

AMOXICILLIN = {
    "medication": "Amoxicilina",
    "presentation": "500 mg, cápsula",
    "quantity": "21 cápsulas",
    "route": "oral",
    "dosage": "Tomar 1 cápsula de 8 em 8 horas por 7 dias.",
}
CREAM = {
    "medication": "Creme de ureia 10%",
    "quantity": "1 bisnaga",
    "route": "tópico",
    "dosage": "Aplicar nas mãos à noite.",
}


def client_for(user):
    client = Client()
    client.force_login(user)
    return client


def catalog_option(ready, query: str):
    with ready.doctor() as doctor:
        return PrescriptionService().search_medications(actor=doctor, query=query)


# ---------------------------------------------------------------------------------- pure rules


def test_items_are_cleaned_and_a_blank_row_is_dropped():
    items, errors = services.clean_items([AMOXICILLIN, {"medication": " ", "dosage": ""}, {"quantity": "2"}])
    assert len(items) == 2
    assert items[0]["presentation"] == "500 mg, cápsula" and items[0]["product_ref"] == ""
    assert set(errors) == {"items.2.medication", "items.2.dosage"}


def test_too_many_items_and_long_fields_are_refused():
    assert "items" in services.clean_items([AMOXICILLIN] * (services.MAX_ITEMS + 1))[1]
    _, errors = services.clean_items([{**AMOXICILLIN, "dosage": "x" * 501}])
    assert set(errors) == {"items.1.dosage"}


def test_body_groups_by_route_and_numbers_the_items():
    text = services.body(
        [*services.clean_items([AMOXICILLIN, CREAM, {**AMOXICILLIN, "medication": "Dipirona", "presentation": ""}])[0]]
    )
    assert text.startswith("Paciente: {{patient_name}}\n")
    assert "Uso oral\n\n1. Amoxicilina, 500 mg, cápsula — 21 cápsulas\nTomar 1 cápsula" in text
    assert "2. Dipirona — 21 cápsulas" in text
    assert "Uso tópico\n\n3. Creme de ureia 10% — 1 bisnaga\nAplicar nas mãos à noite." in text


# ------------------------------------------------------------------------------------- catalog


def test_the_anvisa_catalog_is_loaded_after_migrate_and_searched_without_accents(ready):
    with ready.clinic.as_system():
        assert MedicationProduct.objects.filter(version=CATALOG_VERSION, listed=True).count() > 8000
    found = catalog_option(ready, "amoxi")
    assert any(option.product == "AMOXICILINA" and option.active_ingredient == "amoxicilina" for option in found)
    valproate = catalog_option(ready, "acido valproico")
    assert any(option.product == "ÁCIDO VALPRÓICO" for option in valproate)
    with ready.doctor() as doctor:
        assert PrescriptionService().catalog_version(actor=doctor) == CATALOG_VERSION
        with pytest.raises(InvalidInput):
            PrescriptionService().search_medications(actor=doctor, query="a")


def test_a_new_load_lists_the_file_and_keeps_what_left_it(ready, tmp_path: Path):
    path = tmp_path / "catalog.csv"
    path.write_text(
        "product;active_ingredient;registration;category;therapeutic_class;forms;restriction;hospital_only\n"
        "AMOXICILINA;amoxicilina;103700504;Genérico;PENICILINA;Cápsula dura;;0\n"
        "REMÉDIO NOVO;substância nova;;Novo;;Comprimido;Venda sob prescrição médica;0\n",
        encoding="utf-8",
    )
    call_command("load_medications", str(path), "--version", "2027-01")  # only validates
    with ready.clinic.as_system():
        assert not MedicationProduct.objects.filter(version="2027-01").exists()
    call_command("load_medications", str(path), "--version", "2027-01", "--confirm")
    with ready.clinic.as_system():
        assert MedicationProduct.objects.filter(listed=True).count() == 2
        assert MedicationProduct.objects.filter(listed=False).count() > 8000
    assert [option.product for option in catalog_option(ready, "remedio novo")] == ["REMÉDIO NOVO"]
    assert catalog_option(ready, "dipirona") == ()


def test_a_bad_catalog_file_is_refused_whole(ready, tmp_path: Path):
    path = tmp_path / "catalog.csv"
    path.write_text("product;active_ingredient\nX;y\n", encoding="utf-8")
    with pytest.raises(CommandError, match="header"):
        call_command("load_medications", str(path), "--version", "2027-01", "--confirm")
    with pytest.raises(CommandError, match="AAAA-MM"):
        call_command("load_medications", str(path), "--version", "jan")


# -------------------------------------------------------------------------------- prescription


def test_a_prescription_without_items_is_refused(ready):
    info = ready.start()
    service = PrescriptionService()
    with ready.doctor() as doctor:
        with pytest.raises(InvalidInput) as error:
            service.review_prescription(
                actor=doctor, prescription_id=info.header.sysid, expected_revision=info.revision
            )
        assert "items" in error.value.errors
        with pytest.raises(InvalidInput):
            service.issue_prescription(actor=doctor, prescription_id=info.header.sysid, expected_revision=info.revision)
        with pytest.raises(InvalidInput) as error:
            service.update_prescription(
                actor=doctor,
                prescription_id=info.header.sysid,
                items=({"medication": "Dipirona"}, {"medication": "X", "dosage": "1x", "product_ref": "nope"}),
                expected_revision=info.revision,
            )
        assert set(error.value.errors) == {"items.1.dosage", "items.2.product_ref"}


def test_stale_revision_and_idempotent_start(ready):
    info = ready.start()
    assert ready.start().header.sysid == info.header.sysid
    ready.fill(info, AMOXICILLIN)
    with pytest.raises(Conflict) as error:
        ready.fill(info, CREAM)
    assert error.value.code == "stale_revision"


def test_only_who_reads_the_pad_and_the_chart_sees_it(ready):
    clinic = ready.clinic
    info = ready.fill(ready.start(), AMOXICILLIN)
    service = PrescriptionService()
    with clinic.as_user(ready.side.reception) as reception:
        with pytest.raises(NotFound):
            service.prescription(actor=reception, prescription_id=info.header.sysid)
        with pytest.raises(NotFound):
            service.start_prescription(actor=reception, chart_id=ready.chart_id, idempotency_key="r")
    # A physician who prescribes but is not a member of the clinical archive.
    outsider = clinic.add_member(ready.side, "paulo-a@clinic.example.test", "physicians")
    with clinic.as_user(outsider) as other:
        with pytest.raises(NotFound):
            service.start_prescription(actor=other, chart_id=ready.chart_id, idempotency_key="o")
        with pytest.raises(NotFound):
            service.prescriptions(actor=other, chart_id=ready.chart_id)
    # A professional who reads the chart and the pad, but does not prescribe and does not see the draft.
    nurse = clinic.add_member(ready.side, "rita-a@clinic.example.test", "professionals")
    with clinic.as_user(nurse) as other:
        with pytest.raises(Forbidden):
            service.start_prescription(actor=other, chart_id=ready.chart_id, idempotency_key="n")
        with pytest.raises(NotFound):
            service.prescription(actor=other, prescription_id=info.header.sysid)
        assert service.prescriptions(actor=other, chart_id=ready.chart_id) == ()
    with clinic.as_user(clinic.b.doctor, clinic.b.organization) as foreign, pytest.raises(NotFound):
        service.prescription(actor=foreign, prescription_id=info.header.sysid)


# ------------------------------------------------------------------------------------- pages


def test_the_new_prescription_is_kept_only_when_something_is_saved(ready):
    """#230: "Nova receita" opens the page; the draft exists from the first save, once, with the token of the page."""
    organization = ready.side.organization.pk
    client = client_for(ready.side.doctor)
    client.handler.enforce_csrf_checks = True
    text = client.get(reverse("med_records:patient_section", args=(organization, ready.patient_id))).content.decode()
    new = reverse("med_prescription:new", args=(organization, ready.patient_id, ready.chart_id))
    assert f'href="{new}"' in text and "Nenhuma receita neste prontuário." in text
    page = client.get(new).content.decode()
    service = PrescriptionService()
    with ready.doctor() as doctor:
        assert service.prescriptions(actor=doctor, chart_id=ready.chart_id) == ()
    form = page[page.index('id="rx-form"') :].split("</form>")[0]
    fields = dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', form))
    fields |= {f"items-0-{key}": value for key, value in AMOXICILLIN.items()}
    saved = client.post(new, {**fields, "kind": "common", "action": "save"})
    assert saved.status_code == 302 and saved["Location"] != new
    client.post(new, {**fields, "kind": "common", "action": "save"})  # The same page sent twice: one draft.
    with ready.doctor() as doctor:
        (header,) = service.prescriptions(actor=doctor, chart_id=ready.chart_id)
    assert header.item_count == 1 and header.encounter_id is None
    del fields["csrfmiddlewaretoken"]
    assert client.post(new, {**fields, "action": "save"}).status_code == 403


def test_a_medicine_is_added_and_taken_out_without_saving_first(ready):
    """#230: "Acrescentar medicamento" keeps what is typed and opens one more; "Retirar" takes out only its own."""
    organization = ready.side.organization.pk
    client = client_for(ready.side.doctor)
    info = ready.start()
    url = reverse("med_prescription:edit", args=(organization, info.header.sysid))
    fields = {f"items-0-{key}": value for key, value in AMOXICILLIN.items()}
    added = client.post(
        url, {"expected_revision": info.revision, "item_count": 1, **fields, "action": "add_row"}
    ).content.decode()
    assert 'value="Amoxicilina"' in added and 'name="items-1-medication"' in added and "autofocus" in added
    with ready.doctor() as doctor:
        info = PrescriptionService().prescription(actor=doctor, prescription_id=info.header.sysid)
    fields |= {f"items-1-{key}": value for key, value in CREAM.items()}
    client.post(url, {"expected_revision": info.revision, "item_count": 2, **fields, "action": "save"})
    with ready.doctor() as doctor:
        info = PrescriptionService().prescription(actor=doctor, prescription_id=info.header.sysid)
    client.post(url, {"expected_revision": info.revision, "item_count": 2, **fields, "action": "remove_row:0"})
    with ready.doctor() as doctor:
        info = PrescriptionService().prescription(actor=doctor, prescription_id=info.header.sysid)
    assert [item.medication for item in info.items] == ["Creme de ureia 10%"]


def encounter_of(ready, key: str = "e1"):
    with ready.doctor() as doctor:
        return RecordsService().start_encounter(actor=doctor, chart_id=ready.chart_id, idempotency_key=key).header


def test_the_prescription_opens_inside_the_encounter_and_returns_to_it(ready):
    """#230: the draft of the encounter, the review before signing and "Meus rascunhos" know the prescription."""
    organization = ready.side.organization.pk
    client = client_for(ready.side.doctor)
    encounter = encounter_of(ready)
    back = reverse("med_records:encounter_edit", args=(organization, encounter.sysid))
    new = reverse(
        "med_prescription:new_in_encounter", args=(organization, ready.patient_id, ready.chart_id, encounter.sysid)
    )
    assert f'href="{new}"' in client.get(back).content.decode()
    page = client.get(new).content.decode()
    assert f'href="{back}"' in page and "Voltar ao atendimento" in page
    form = page[page.index('id="rx-form"') :].split("</form>")[0]
    fields = dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', form))
    fields |= {f"items-0-{key}": value for key, value in AMOXICILLIN.items()}
    assert client.post(new, {**fields, "kind": "common", "action": "save"}).status_code == 302
    with ready.doctor() as doctor:
        (header,) = PrescriptionService().prescriptions(actor=doctor, chart_id=ready.chart_id)
        (draft,) = PrescriptionService().own_drafts(actor=doctor)
    assert header.encounter_id == encounter.sysid
    assert (draft.sysid, draft.item_count, draft.patient_name) == (header.sysid, 1, "Paciente Receita")
    edit = reverse("med_prescription:edit", args=(organization, header.sysid))
    beside = client.get(back).content.decode()
    assert f'href="{edit}"' in beside and "em rascunho" in beside
    drafts = client.get(reverse("med_records:drafts", args=(organization,))).content.decode()
    assert f'href="{edit}"' in drafts and "Receita com 1 medicamento" in drafts and "Amoxicilina" not in drafts


def test_a_prescription_only_enters_an_encounter_of_its_own_chart(ready):
    other_chart, _ = scenario.chart(ready.clinic, ready.side, "Outra Pessoa")
    with ready.doctor() as doctor:
        other = RecordsService().start_encounter(actor=doctor, chart_id=other_chart, idempotency_key="o1").header
        with pytest.raises(InvalidInput):
            PrescriptionService().start_prescription(
                actor=doctor, chart_id=ready.chart_id, encounter_id=other.sysid, idempotency_key="x"
            )
    organization = ready.side.organization.pk
    url = reverse(
        "med_prescription:new_in_encounter", args=(organization, ready.patient_id, ready.chart_id, other.sysid)
    )
    assert client_for(ready.side.doctor).get(url).status_code == 404


def test_the_drafts_are_only_the_authors_and_an_empty_one_does_not_show(ready):
    clinic, service = ready.clinic, PrescriptionService()
    ready.start("empty")
    info = ready.fill(ready.start(), AMOXICILLIN)
    with ready.doctor() as doctor:
        assert [item.sysid for item in service.own_drafts(actor=doctor)] == [info.header.sysid]
    colleague = clinic.add_member(ready.side, "caio-a@clinic.example.test", "physicians")
    with clinic.as_user(colleague) as other:
        assert service.own_drafts(actor=other) == ()
    with clinic.as_user(ready.side.reception) as reception, pytest.raises(NotFound):
        service.own_drafts(actor=reception)
    with clinic.as_user(clinic.b.doctor, clinic.b.organization) as foreign, pytest.raises(NotFound):
        service.own_drafts(actor=foreign)


def test_the_chart_panel_and_the_pages_prescribe_and_review(ready):
    organization = ready.side.organization.pk
    client = client_for(ready.side.doctor)
    chart_page = client.get(reverse("med_records:patient_section", args=(organization, ready.patient_id)))
    assert chart_page.status_code == 200
    assert "Nova receita" in chart_page.content.decode()
    started = client.post(reverse("med_prescription:start", args=(organization, ready.chart_id)))
    assert started.status_code == 302
    edit_url = started["Location"]
    page = client.get(edit_url)
    assert page.status_code == 200 and "Buscar no catálogo da Anvisa" in page.content.decode()
    with ready.doctor() as doctor:
        prescription_id = PrescriptionService().prescriptions(actor=doctor, chart_id=ready.chart_id)[0].sysid
        info = PrescriptionService().prescription(actor=doctor, prescription_id=prescription_id)
    search = client.post(
        edit_url,
        {"expected_revision": info.revision, "item_count": 0, "query": "amoxicilina", "action": "search"},
    )
    assert search.status_code == 200 and "AMOXICILINA" in search.content.decode()
    assert "amoxicilina" not in search.request["PATH_INFO"].lower()
    with ready.doctor() as doctor:
        info = PrescriptionService().prescription(actor=doctor, prescription_id=prescription_id)
    fields = {f"items-0-{key}": value for key, value in AMOXICILLIN.items()}
    review = client.post(edit_url, {"expected_revision": info.revision, "item_count": 1, **fields, "action": "review"})
    assert review.status_code == 200 and "Texto que será emitido" in review.content.decode()
    with ready.doctor() as doctor:
        info = PrescriptionService().prescription(actor=doctor, prescription_id=prescription_id)
    assert info.header.document_id and [item.medication for item in info.items] == ["Amoxicilina"]
    blank = client.post(
        edit_url, {"expected_revision": info.revision, "item_count": 1, "items-0-medication": "X", "action": "save"}
    )
    assert blank.status_code == 400 and "Informe a posologia." in blank.content.decode()


def test_the_reception_does_not_reach_the_pages(ready):
    info = ready.fill(ready.start(), AMOXICILLIN)
    organization = ready.side.organization.pk
    client = client_for(ready.side.reception)
    assert client.get(reverse("med_prescription:edit", args=(organization, info.header.sysid))).status_code == 404
    assert client.post(reverse("med_prescription:start", args=(organization, ready.chart_id))).status_code == 404
    new = reverse("med_prescription:new", args=(organization, ready.patient_id, ready.chart_id))
    assert client.get(new).status_code == 404 and client.post(new, {"action": "save"}).status_code == 404
    assert client.get(reverse("med_prescription:renewals", args=(organization,))).status_code == 404

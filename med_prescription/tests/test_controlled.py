"""The controlled prescription (#101): the lists of RDC 1.036/2026, the kind they ask for and what is refused.

The issuance, which needs the doctor's professional record, is in ``tests/integration/test_prescriptions.py``.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from django.core.management import CommandError, call_command
from django.test import Client
from django.urls import reverse

from applications.med_records.service_api import RecordsService
from skeleton.service_api import Conflict, InvalidInput

from .. import services
from ..models import ControlledSubstance
from ..reference_data import CONTROLLED_VERSION
from ..service_api import PrescriptionService
from . import scenario

ready = scenario.ready

SERTRALINE = {
    "medication": "Cloridrato de sertralina",
    "presentation": "50 mg, comprimido",
    "quantity": "30 (trinta) comprimidos",
    "route": "oral",
    "dosage": "Tomar 1 comprimido pela manhã.",
}
CLONAZEPAM = {"medication": "Clonazepam 2 mg", "quantity": "30 (trinta)", "route": "oral", "dosage": "1 à noite."}
CODEINE = {
    "medication": "Paracetamol + fosfato de codeína",
    "presentation": "500 mg + 30 mg",
    "quantity": "12 (doze) comprimidos",
    "route": "oral",
    "dosage": "1 comprimido de 6 em 6 horas se dor.",
}
DIPYRONE = {"medication": "Dipirona", "quantity": "10 comprimidos", "route": "oral", "dosage": "1 se dor."}


def substance(name, list_code, rule, *aliases, note=""):
    return services.Substance(name, list_code, rule, (services.fold(name), *map(services.fold, aliases)), note)


LISTS = services.compile_substances(
    [
        substance("Sertralina", "C1", "special"),
        substance("Isotretinoína", "C2", "notification"),
        substance("Tretinoína", "C2", "notification"),
        substance("Codeína", "A2", "limit", note="adendo 2"),
        substance("Clonazepam", "B1", "notification"),
        substance("Ftalimidoglutarimida", "C3", "notification", "talidomida"),
    ]
)


# ---------------------------------------------------------------------------------- pure rules


def test_a_substance_is_found_as_a_whole_word_with_its_salt_and_other_names():
    assert [match.substance for match in services.matches("Cloridrato de SERTRALINA 50 mg", "oral", LISTS)] == [
        "Sertralina"
    ]
    assert services.matches("Sertralinax", "oral", LISTS) == ()
    assert [match.list_code for match in services.matches("Talidomida 100 mg", "oral", LISTS)] == ["C3"]
    found = services.matches("Clonazepam + sertralina", "oral", LISTS)
    assert [match.rule for match in found] == ["notification", "special"]
    assert services.strictest(match.rule for match in found) == "notification"


def test_topical_use_of_lists_c2_and_c5_goes_without_retention():
    (cream,) = services.matches("Tretinoína creme 0,05%", "tópico", LISTS)
    assert cream.rule == "common" and "adendo 2" in cream.note
    (capsule,) = services.matches("Isotretinoína 20 mg", "oral", LISTS)
    assert capsule.rule == "notification"


def test_the_kind_the_rules_ask_for_and_the_c1_count():
    assert services.required_kind(["common", "special"]) == "special"
    assert services.required_kind(["common", "limit"]) == "special"
    assert services.required_kind(["common"]) == "common"
    many = [(services.Match(name, "C1", "special", ""),) for name in ("A", "B", "C", "D")]
    assert len(services.c1_substances(many)) == 4
    assert services.c1_substances([(services.Match("A", "C1", "common", ""),)]) == set()


def test_the_quantity_in_figures_and_in_words():
    assert services.quantity_in_words("30 (trinta) comprimidos")
    assert services.quantity_in_words("1 (uma) caixa")
    assert not services.quantity_in_words("30 comprimidos")
    assert not services.quantity_in_words("(trinta) comprimidos")
    assert not services.quantity_in_words("30 (30) comprimidos")


def test_the_special_body_has_the_two_copies_and_the_blocks_of_the_pharmacy():
    items = services.clean_items([SERTRALINE])[0]
    text = services.special_body(items, "Avenida Paulista, 1000 - São Paulo/SP")
    first, second = text.split("2ª via - Orientação ao Paciente")
    assert first.startswith("1ª via - Retenção da Farmácia ou Drogaria\n")
    for copy in (first, second):
        assert "Endereço: Avenida Paulista, 1000 - São Paulo/SP" in copy
        assert "1. Cloridrato de sertralina, 50 mg, comprimido — 30 (trinta) comprimidos" in copy
        assert "Validade: 30 dias" in copy
        assert "Identificação do comprador" in copy and "Identificação do fornecedor" in copy


# ------------------------------------------------------------------------------------- lists


def test_the_lists_of_the_rdc_are_loaded_after_migrate(ready):
    with ready.clinic.as_system():
        rows = ControlledSubstance.objects.filter(version=CONTROLLED_VERSION, listed=True)
        assert rows.count() > 700
        assert rows.get(list_code="C1", substance="Sertralina").rule == "special"
        assert rows.get(list_code="A2", substance="Codeína").rule == "limit"
        assert rows.get(list_code="B1", substance="Fenobarbital").rule == "special"
        assert rows.get(list_code="B1", substance="Carisoprodol").rule == "common"
        assert rows.get(list_code="A3", substance="Cannabis sativa L.").rule == "limit"
        assert rows.get(list_code="F4", substance="Lindano").rule == "proscribed"


def test_a_new_rdc_keeps_what_left_the_lists(ready, tmp_path: Path):
    path = tmp_path / "rdc.csv"
    path.write_text("substance;list;rule;names;note\nSertralina;C1;special;;\n", encoding="utf-8")
    call_command("load_controlled_substances", str(path), "--version", "RDC-9999-2027")  # only validates
    with ready.clinic.as_system():
        assert not ControlledSubstance.objects.filter(version="RDC-9999-2027").exists()
    call_command("load_controlled_substances", str(path), "--version", "RDC-9999-2027", "--confirm")
    with ready.clinic.as_system():
        assert ControlledSubstance.objects.filter(listed=True).count() == 1
        assert ControlledSubstance.objects.filter(listed=False).count() > 700
    info = ready.fill(ready.start(), CLONAZEPAM)
    assert info.controls[0].rule == "common" and info.kind == "common"


def test_a_bad_list_file_is_refused_whole(ready, tmp_path: Path):
    path = tmp_path / "rdc.csv"
    path.write_text("substance;list;rule;names;note\nX;Z9;special;;\n", encoding="utf-8")
    with pytest.raises(CommandError, match="list"):
        call_command("load_controlled_substances", str(path), "--version", "RDC-1-2027", "--confirm")
    with pytest.raises(CommandError, match="RDC"):
        call_command("load_controlled_substances", str(path), "--version", "2027")


# ------------------------------------------------------------------------------- prescription


def review(ready, info):
    with ready.doctor() as doctor:
        return PrescriptionService().review_prescription(
            actor=doctor, prescription_id=info.header.sysid, expected_revision=info.revision
        )


def test_a_controlled_item_forces_the_special_kind_even_when_common_was_chosen(ready):
    info = ready.start()
    with ready.doctor() as doctor:
        info = PrescriptionService().update_prescription(
            actor=doctor,
            prescription_id=info.header.sysid,
            items=(SERTRALINE, DIPYRONE),
            expected_revision=info.revision,
            kind="common",
        )
    assert info.header.kind == "common" and info.kind == "special"
    assert [control.rule for control in info.controls] == ["special", "common"]
    assert info.controls[0].matches[0].list_code == "C1"
    with pytest.raises(InvalidInput) as error:  # Dipirona has no quantity in words.
        review(ready, info)
    assert set(error.value.errors) == {"items.2.quantity"}
    info = ready.fill(info, SERTRALINE, {**DIPYRONE, "quantity": "10 (dez) comprimidos"})
    checked = review(ready, info)
    with ready.doctor() as doctor:
        document = RecordsService().document(actor=doctor, document_id=checked.prescription.header.document_id)
    assert document.header.title == "Receita de controle especial"
    assert document.body.count("Paciente: Paciente Receita") == 2
    assert "1ª via - Retenção da Farmácia ou Drogaria" in document.body
    assert "2ª via - Orientação ao Paciente" in document.body
    assert document.body.count("Endereço: Avenida Paulista, 1000 - Bela Vista - São Paulo/SP - CEP") == 2


def test_the_author_may_choose_the_special_kind(ready):
    info = ready.start()
    with ready.doctor() as doctor:
        info = PrescriptionService().update_prescription(
            actor=doctor,
            prescription_id=info.header.sysid,
            items=({**DIPYRONE, "quantity": "10 (dez) comprimidos"},),
            expected_revision=info.revision,
            kind="special",
        )
        with pytest.raises(InvalidInput) as error:
            PrescriptionService().update_prescription(
                actor=doctor,
                prescription_id=info.header.sysid,
                items=(),
                expected_revision=info.revision,
                kind="other",
            )
    assert "kind" in error.value.errors
    assert info.kind == "special"
    assert review(ready, info).prescription.kind == "special"


def test_a_notification_or_proscribed_substance_is_not_issued_here(ready):
    info = ready.fill(ready.start(), DIPYRONE, CLONAZEPAM)
    with pytest.raises(Conflict) as error:
        review(ready, info)
    assert error.value.code == "notification_required" and "Item 2" in str(error.value)
    assert "lonazepam" not in str(error.value)
    info = ready.fill(info, {"medication": "Loção de lindano 1%", "route": "tópico", "dosage": "Aplicar."})
    with pytest.raises(Conflict) as error:
        review(ready, info)
    assert error.value.code == "proscribed"
    assert info.header.document_id is None


def test_more_than_three_c1_substances_need_the_justification_of_art_60(ready):
    items = [
        {**SERTRALINE, "medication": name} for name in ("Sertralina", "Fluoxetina", "Amitriptilina", "Ácido valproico")
    ]
    info = ready.fill(ready.start(), *items)
    assert [control.rule for control in info.controls] == ["special"] * 4
    with pytest.raises(InvalidInput) as error:
        review(ready, info)
    assert "art. 60" in str(error.value.errors["justification"][0])
    with ready.doctor() as doctor:
        info = PrescriptionService().update_prescription(
            actor=doctor,
            prescription_id=info.header.sysid,
            items=tuple(items),
            expected_revision=info.revision,
            justification="CID F33.2, transtorno depressivo recorrente grave",
        )
    assert info.justification.startswith("CID F33.2")
    checked = review(ready, info)
    with ready.doctor() as doctor:
        document = RecordsService().document(actor=doctor, document_id=checked.prescription.header.document_id)
    assert document.body.count("Justificativa (art. 60): CID F33.2") == 2


def test_the_special_prescription_needs_the_patients_address(ready):
    chart_id, _patient_id = scenario.chart(ready.clinic, ready.side, "Sem Endereço", address=False)
    other = scenario.Rx(clinic=ready.clinic, chart_id=chart_id, patient_id=_patient_id)
    info = other.fill(other.start("no-address"), SERTRALINE)
    with pytest.raises(Conflict) as error:
        review(other, info)
    assert error.value.code == "address_required"


def test_an_adendo_limit_asks_for_the_special_kind(ready):
    info = ready.fill(ready.start(), CODEINE)
    (control,) = info.controls
    assert control.rule == "limit" and control.matches[0].substance == "Codeína"
    assert "100 mg" in control.matches[0].note
    assert info.kind == "special"


def test_the_page_shows_the_controls_and_keeps_the_kind(ready):
    info = ready.fill(ready.start(), SERTRALINE)
    organization = ready.side.organization.pk
    client = Client()
    client.force_login(ready.side.doctor)
    url = reverse("med_prescription:edit", args=(organization, info.header.sysid))
    page = client.get(url).content.decode()
    assert "Sertralina, lista C1" in page and "Controle especial" in page
    fields = {f"items-0-{key}": value for key, value in {**SERTRALINE, "quantity": "30"}.items()}
    response = client.post(
        url, {"expected_revision": info.revision, "item_count": 1, "kind": "special", **fields, "action": "review"}
    )
    assert response.status_code == 400
    assert "Escreva a quantidade em algarismos e por extenso" in response.content.decode()

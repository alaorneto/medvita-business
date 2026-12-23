"""The doctor's favorites and protocols (#134): saved items applied to a draft, the doctor's own only."""

from __future__ import annotations

import pytest
from django.test import Client
from django.urls import reverse

from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound

from .. import favorites
from ..models import PrescriptionFavorite
from ..service_api import PrescriptionService
from . import scenario

ready = scenario.ready

DIPYRONE = {"medication": "Dipirona", "quantity": "10 comprimidos", "route": "oral", "dosage": "1 se dor."}
OMEPRAZOLE = {"medication": "Omeprazol", "quantity": "28 cápsulas", "route": "oral", "dosage": "1 em jejum."}
LORATADINE = {"medication": "Loratadina", "quantity": "12 comprimidos", "route": "oral", "dosage": "1 ao dia."}


def save(ready, name, *items, key="f1"):
    with ready.doctor() as doctor:
        return PrescriptionService().save_favorite(actor=doctor, name=name, items=items, idempotency_key=key)


def test_applying_adds_the_favorites_items_after_the_drafts_without_repeating():
    current = [dict(DIPYRONE, presentation="", product_ref="")]
    favorite = [dict(DIPYRONE, medication="DIPIRONA", presentation="", product_ref=""), dict(OMEPRAZOLE)]
    merged = favorites.applied(current, favorite)
    assert [item["medication"] for item in merged] == ["Dipirona", "Omeprazol"]
    assert favorites.clean_name("  Gastrite   aguda ") == ("Gastrite aguda", [])
    assert favorites.clean_name(" ")[1] and favorites.clean_name("x" * 121)[1]


def test_the_doctor_saves_a_protocol_and_applies_it_to_a_new_prescription(ready):
    protocol = save(ready, "Gastrite", OMEPRAZOLE, DIPYRONE)
    assert save(ready, "Gastrite", OMEPRAZOLE, DIPYRONE) == protocol
    single = save(ready, "Alergia", LORATADINE, key="f2")
    with ready.doctor() as doctor:
        assert [item.name for item in PrescriptionService().favorites(actor=doctor)] == ["Alergia", "Gastrite"]
    with ready.doctor():
        stored = PrescriptionFavorite.objects.get(pk=protocol.sysid)
    assert set(stored.items[0]) == {"medication", "product_ref", "presentation", "quantity", "route", "dosage"}
    assert not {"patient", "chart", "prescription"} & {field.name for field in PrescriptionFavorite._meta.fields}
    info = ready.fill(ready.start(), DIPYRONE)
    service = PrescriptionService()
    with ready.doctor() as doctor:
        info = service.apply_favorite(
            actor=doctor, prescription_id=info.header.sysid, favorite_id=protocol.sysid, expected_revision=info.revision
        )
        assert [item.medication for item in info.items] == ["Dipirona", "Omeprazol"]
        info = service.apply_favorite(
            actor=doctor, prescription_id=info.header.sysid, favorite_id=single.sysid, expected_revision=info.revision
        )
        assert [item.medication for item in info.items] == ["Dipirona", "Omeprazol", "Loratadina"]
        with pytest.raises(Conflict):
            service.apply_favorite(
                actor=doctor, prescription_id=info.header.sysid, favorite_id=single.sysid, expected_revision=1
            )
        retired = service.retire_favorite(actor=doctor, favorite_id=single.sysid, expected_revision=single.revision)
        assert [item.name for item in service.favorites(actor=doctor)] == ["Gastrite"]
        with pytest.raises(NotFound):
            service.apply_favorite(
                actor=doctor,
                prescription_id=info.header.sysid,
                favorite_id=retired.sysid,
                expected_revision=info.revision,
            )
    with ready.doctor():
        assert PrescriptionFavorite.objects.filter(pk=single.sysid, is_active=False).exists()


def test_a_favorite_needs_a_name_and_an_item_and_a_protocol_fits_the_prescription(ready):
    with pytest.raises(InvalidInput) as error:
        save(ready, "", key="empty")
    assert set(error.value.errors) == {"name", "items"}
    with pytest.raises(InvalidInput) as error:
        save(ready, "Sem posologia", {"medication": "Dipirona"}, key="bad")
    assert "items.1.dosage" in error.value.errors
    big = save(ready, "Grande", *({**DIPYRONE, "medication": f"Medicamento {n}"} for n in range(15)), key="big")
    info = ready.fill(ready.start(), *({**OMEPRAZOLE, "medication": f"Outro {n}"} for n in range(10)))
    with ready.doctor() as doctor, pytest.raises(InvalidInput) as error:
        PrescriptionService().apply_favorite(
            actor=doctor, prescription_id=info.header.sysid, favorite_id=big.sysid, expected_revision=info.revision
        )
    assert "items" in error.value.errors


def test_a_doctor_neither_sees_nor_uses_anothers_favorite(ready, clinic):
    mine = save(ready, "Gastrite", OMEPRAZOLE)
    other = clinic.add_member(ready.side, "paulo-a@clinic.example.test", "physicians")
    service = PrescriptionService()
    with clinic.as_user(other) as colleague:
        assert service.favorites(actor=colleague) == ()
        with pytest.raises(NotFound):
            service.retire_favorite(actor=colleague, favorite_id=mine.sysid, expected_revision=mine.revision)
    info = ready.start()
    with clinic.as_user(other) as colleague, pytest.raises(NotFound):
        service.apply_favorite(
            actor=colleague, prescription_id=info.header.sysid, favorite_id=mine.sysid, expected_revision=info.revision
        )
    nurse = clinic.add_member(ready.side, "rita-a@clinic.example.test", "professionals")
    with clinic.as_user(nurse) as professional, pytest.raises(Forbidden):
        service.favorites(actor=professional)
    with clinic.as_user(clinic.b.doctor, clinic.b.organization) as foreign, pytest.raises(NotFound):
        service.favorites(actor=foreign)


def test_the_page_saves_and_applies_a_favorite(ready):
    organization = ready.side.organization.pk
    info = ready.fill(ready.start(), OMEPRAZOLE, DIPYRONE)
    client = Client()
    client.force_login(ready.side.doctor)
    url = reverse("med_prescription:edit", args=(organization, info.header.sysid))
    fields = {
        f"items-{index}-{key}": value
        for index, item in enumerate((OMEPRAZOLE, DIPYRONE))
        for key, value in item.items()
    }
    posted = {"expected_revision": info.revision, "item_count": 2, **fields}
    saved = client.post(url, {**posted, "action": "save_favorite", "favorite_name": "Gastrite"})
    assert saved.status_code == 302
    with ready.doctor() as doctor:
        (favorite,) = PrescriptionService().favorites(actor=doctor)
    assert favorite.name == "Gastrite" and [item.medication for item in favorite.items] == ["Omeprazol", "Dipirona"]
    fresh = ready.start("rx2")
    page = client.get(reverse("med_prescription:edit", args=(organization, fresh.header.sysid)))
    assert f'value="apply_favorite:{favorite.sysid}"' in page.content.decode()
    applied = client.post(
        reverse("med_prescription:edit", args=(organization, fresh.header.sysid)),
        {
            "expected_revision": fresh.revision,
            "item_count": 0,
            "action": "apply_favorite",
            "favorite_id": favorite.sysid,
        },
    )
    assert applied.status_code == 302
    with ready.doctor() as doctor:
        fresh = PrescriptionService().prescription(actor=doctor, prescription_id=fresh.header.sysid)
    assert [item.medication for item in fresh.items] == ["Omeprazol", "Dipirona"]
    listing = client.get(reverse("med_prescription:favorites", args=(organization,)))
    assert listing.status_code == 200 and "Gastrite" in listing.content.decode()
    retired = client.post(
        reverse("med_prescription:favorites", args=(organization,)),
        {"favorite_id": favorite.sysid, "expected_revision": favorite.revision},
    )
    assert retired.status_code == 302
    after = client.get(reverse("med_prescription:favorites", args=(organization,))).content.decode()
    assert "Favorito “Gastrite” arquivado." in after and "Nenhuma receita favorita." in after

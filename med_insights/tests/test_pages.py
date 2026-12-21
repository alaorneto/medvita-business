"""The pages of the Indicadores app (#26, #29, #30): the board, the CSV, the goals and the setup step."""

from __future__ import annotations

from django.test import Client
from django.urls import reverse

from . import scenario

insights = scenario.insights


def client(user):
    found = Client()
    found.force_login(user)
    return found


def test_the_board_shows_the_agenda_and_the_money(insights):
    booked = insights.book("ana")
    insights.done(booked)
    insights.pay(booked, 25000)
    org = insights.clinic.org_a.pk
    day = scenario.next_monday()
    page = client(insights.side.finance).get(
        reverse("med_insights:home", args=(org,)), {"start": day.isoformat(), "end": day.isoformat()}
    )
    text = page.content.decode()
    assert page.status_code == 200 and "Agenda ana" in text and "Agenda bruno" not in text
    assert "Taxa de falta" in text and "Business" not in text
    today_page = client(insights.side.finance).get(reverse("med_insights:home", args=(org,))).content.decode()
    assert "R$ 250,00" in today_page and "Produção por profissional" in today_page
    assert "Importar o histórico" not in today_page  # The finance group only reads.
    assert (
        "Importar o histórico"
        in client(insights.side.admin).get(reverse("med_insights:home", args=(org,))).content.decode()
    )
    wrong = client(insights.side.finance).get(
        reverse("med_insights:home", args=(org,)),
        {"start": day.isoformat(), "end": (day.replace(year=day.year - 2)).isoformat()},
    )
    assert wrong.status_code == 400


def test_the_csv_has_one_line_per_schedule_and_protects_formulas(insights):
    from applications.med_scheduling.service_api import SchedulingService

    with insights.clinic.as_user(insights.side.reception) as actor:
        current = SchedulingService().schedule(actor=actor, schedule_id=insights.schedules["bruno"].sysid)
        SchedulingService().update_schedule(
            actor=actor,
            schedule_id=current.sysid,
            changes=(("name", "=Agenda bruno"),),
            expected_revision=current.revision,
        )
    insights.done(insights.book("ana"))
    day = scenario.next_monday()
    response = client(insights.side.admin).get(
        reverse("med_insights:export", args=(insights.clinic.org_a.pk,)),
        {"start": day.isoformat(), "end": day.isoformat()},
    )
    assert response.status_code == 200 and response["Content-Type"].startswith("text/csv")
    lines = response.content.decode("utf-8-sig").strip().splitlines()
    assert lines[0].startswith("Agenda;Profissional;Consultas")
    assert any(line.startswith("'=Agenda bruno;") for line in lines)
    assert lines[-1].startswith("Todas as agendas;;1;1;0")
    finance = client(insights.side.finance).get(
        reverse("med_insights:export", args=(insights.clinic.org_a.pk,)),
        {"start": day.isoformat(), "end": day.isoformat(), "schedule": str(insights.schedules["bruno"].sysid)},
    )
    assert finance.status_code == 400


def test_the_goals_page(insights):
    org = insights.clinic.org_a.pk
    admin = client(insights.side.admin)
    url = reverse("med_insights:goals", args=(org,))
    made = admin.post(
        url,
        {
            "professional": str(insights.professionals["ana"].sysid),
            "metric": "revenue",
            "target": "15.000,00",
            "idempotency_key": "page-goal",
        },
        follow=True,
    )
    text = made.content.decode()
    assert made.status_code == 200 and "Meta cadastrada." in text and "R$ 15.000,00" in text
    wrong = admin.post(
        url, {"professional": str(insights.professionals["ana"].sysid), "metric": "revenue", "target": "abc"}
    )
    assert wrong.status_code == 400
    assert "Nova meta" not in client(insights.side.finance).get(url).content.decode()


def test_who_does_not_follow_the_indicators_sees_the_empty_page_and_the_setup_step(clinic):
    found = scenario.build(clinic)
    org = found.clinic.org_a.pk
    admin = client(found.side.admin)
    assert "ainda não foram configurados" in admin.get(reverse("med_insights:home", args=(org,))).content.decode()
    setup = reverse("med_insights:setup", args=(org,))
    assert admin.get(setup).status_code == 200
    groups = found.side.groups
    response = admin.post(
        setup, {"writer_groups": [str(groups["clinic_admins"])], "reader_groups": [str(groups["finance"])]}
    )
    assert response.status_code == 302
    assert "Indicadores" in admin.get(reverse("med_insights:home", args=(org,))).content.decode()
    doctor = client(found.side.doctor)
    assert "ainda não foram configurados" in doctor.get(reverse("med_insights:home", args=(org,))).content.decode()

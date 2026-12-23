"""The pages of the Indicadores app (#26, #29, #30): the board, the CSV, the goals and the setup step."""

from __future__ import annotations

from datetime import timedelta

from django.test import Client
from django.urls import reverse

from . import scenario

insights = scenario.insights


def client(user):
    found = Client()
    found.force_login(user)
    return found


def part(user, org, tab: str, start, end, only: str = "all"):
    return client(user).get(
        reverse("med_insights:part", args=(org, tab, start.isoformat(), end.isoformat(), only)),
    )


def test_each_tab_puts_the_period_before_beside_every_number(insights):
    booked = insights.book("ana")
    insights.done(booked)
    insights.pay(booked, 25000)
    org = insights.clinic.org_a.pk
    day = scenario.next_monday()
    finance = client(insights.side.finance)
    page = finance.get(reverse("med_insights:home", args=(org,)))
    text = page.content.decode()
    assert page.status_code == 200 and "data-deferred-url" in text and "Business" not in text
    assert all(name in text for name in ("Este mês", "Mês anterior", "Este ano", "Resumo", "Metas"))
    assert "Importar o histórico" not in text  # The finance group only reads.
    admin = client(insights.side.admin)
    assert "Importar o histórico" in admin.get(reverse("med_insights:home", args=(org,))).content.decode()
    assert admin.get(reverse("med_insights:import", args=(org,))).status_code == 200
    assert finance.get(reverse("med_insights:import", args=(org,))).status_code == 404

    text = part(insights.side.finance, org, "agenda", day, day).content.decode()
    before = (day - timedelta(days=1)).strftime("%d/%m/%Y")
    assert "Agenda ana" in text and "Agenda bruno" not in text and before in text
    assert "Marcadas com antecedência de" in text and "Cancelamentos por motivo" in text
    today = scenario.today()
    text = part(insights.side.finance, org, "finance", today, today).content.decode()
    assert "R$ 250,00" in text and "Por profissional" in text and "Dr. Ana" in text
    text = part(insights.side.finance, org, "summary", today, today).content.decode()
    assert "Valor médio por conta" in text and "Mudança" in text and "Nenhuma meta neste mês." in text
    text = finance.get(reverse("med_insights:months", args=(org,))).content.decode()
    assert "Recebido por mês" in text and "R$ 250,00" in text
    wrong = finance.get(
        reverse("med_insights:home", args=(org,)),
        {"start": day.isoformat(), "end": (day.replace(year=day.year - 2)).isoformat()},
    )
    assert wrong.status_code == 400


def test_the_numbers_stay_with_who_follows_them(insights):
    org, today = insights.clinic.org_a.pk, scenario.today()
    for tab in ("summary", "agenda", "finance"):
        assert part(insights.side.doctor, org, tab, today, today).status_code == 404
        assert part(insights.clinic.b.finance, org, tab, today, today).status_code in (403, 404)
    bruno = str(insights.schedules["bruno"].sysid)
    text = part(insights.side.finance, org, "agenda", today, today, bruno).content.decode()
    assert "Nenhuma agenda que você lê corresponde ao filtro." in text
    assert part(insights.side.finance, org, "other", today, today).status_code == 404
    doctor = client(insights.side.doctor)
    assert doctor.get(reverse("med_insights:agenda", args=(org,))).status_code == 404
    assert "months-heading" not in doctor.get(reverse("med_insights:months", args=(org,))).content.decode()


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
    assert "Falta" in text and "Em andamento" in text
    today = scenario.today()
    text = part(insights.side.admin, org, "summary", today, today).content.decode()
    assert "Metas de" in text and "Em andamento" in text
    wrong = admin.post(
        url, {"professional": str(insights.professionals["ana"].sysid), "metric": "revenue", "target": "abc"}
    )
    assert wrong.status_code == 400
    assert "Nova meta" not in client(insights.side.finance).get(url).content.decode()


def test_who_does_not_follow_the_indicators_sees_the_empty_page_and_the_setup_step(clinic):
    found = scenario.build(clinic)
    org = found.clinic.org_a.pk
    admin = client(found.side.admin)
    assert "ainda não estão configurados" in admin.get(reverse("med_insights:home", args=(org,))).content.decode()
    setup = reverse("med_insights:setup", args=(org,))
    assert "Ligue quando quiser." in admin.get(setup).content.decode()
    groups = found.side.groups
    response = admin.post(
        setup, {"writer_groups": [str(groups["clinic_admins"])], "reader_groups": [str(groups["finance"])]}
    )
    assert response.status_code == 302
    assert "Indicadores" in admin.get(reverse("med_insights:home", args=(org,))).content.decode()
    doctor = client(found.side.doctor)
    assert "ainda não foram configurados" in doctor.get(reverse("med_insights:home", args=(org,))).content.decode()

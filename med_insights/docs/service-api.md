# API de serviço: Indicadores

`applications.med_insights.service_api.InsightsService`, no contrato do núcleo:

- os métodos são keyword-only, com `actor`;
- os DTOs são congelados;
- as alterações levam `expected_revision`;
- as criações levam `idempotency_key`.

A autorização de cada método está na docstring dele.

## Serviços

| Método | Para quê |
|---|---|
| `setup(*, actor, reader_group_ids, writer_group_ids, idempotency_key) -> BoardInfo` | Cria o quadro: os leitores o consultam, os que alteram também cadastram as metas e importam o histórico; a mesma chave devolve o mesmo |
| `board(*, actor) -> BoardInfo` / `is_set_up(*, actor) -> bool` | O quadro e se o ator o altera; se ele existe (passo do assistente) |
| `agenda(*, actor, start, end, schedule_id=None, professional_id=None) -> AgendaReport` | Os indicadores da agenda por agenda e o total, só das agendas que o ator lê |
| `import_history(*, actor, start, end) -> int` | Traz as consultas de até 92 dias passados que nenhum evento contou; só quem altera o quadro |
| `finance(*, actor, start, end, professional_id=None) -> FinanceReport` | O dinheiro do período, dos relatórios do Financeiro lidos como o ator |
| `received_by_month(*, actor, until, months=6) -> tuple[MonthAmount, ...]` | O recebido líquido de cada um dos últimos meses (até 12), o de `until` por último e até esse dia; `NotFound` para quem não lê caixa nenhum (0.6.0) |
| `insurance(*, actor, start, end) -> InsuranceReport \| None` | O faturado, o pago e o glosado das guias do período por operadora; `None` sem o Convênios ativo; `NotFound` para quem não lê caixa nenhum |
| `goals(*, actor, month, active_only=True) -> tuple[GoalInfo, ...]` | As metas do mês com o alcançado |
| `add_goal(*, actor, professional_id, month, metric, target, idempotency_key) -> GoalInfo` | Nova meta; `Conflict("duplicate_goal")` para a mesma medida no mês |
| `set_goal(*, actor, goal_id, target, is_active, expected_revision) -> GoalInfo` | Muda o alvo, tira a meta do mês ou a volta |

## DTOs

`BoardInfo`, `AgendaReport` (as linhas `ScheduleIndicators` e o total, e desde quando os fatos contam), `ScheduleIndicators` (taxas em `Decimal`, `None` sem divisor; `cancellations` em `ReasonCount`), `FinanceReport` (centavos; `by_method` e `by_professional` em `AmountRow`), `MonthAmount` (o mês pelo primeiro dia e o líquido em centavos), `InsuranceReport` (as linhas `OperatorIndicators` e o total, em centavos) e `GoalInfo` (`achieved` `None` sem leitura da fonte), congelados, com datas em UTC.

## Pontos de extensão usados

- **Medvita Core:** os eventos `med_scheduling.appointment_booked`, `_rescheduled`, `_confirmed`, `_arrived`, `_arrival_undone`, `_started`, `_completed`, `_no_show`, `_cancelled` e `_modality_changed`; `SchedulingService.schedules`, `professionals`, `professional`, `day_plan` e `appointments`; `FinanceService.receipts_report` e `receivables`; `clinic_timezone`, `clinic_today`, `setup_flow` e `register_setup_step("med_insights.board", order 70)`.
- **Convênios (opcional):** os eventos `med_insurance.guide_issued` e `guide_reconciled`.
- **Núcleo:** `register_consumer`, `ApplicationService.is_enabled`, `AccessService` e `OrganizationService`.

A app não publica eventos nem oferece registries.

## Histórico de versões

- 0.6.0: o recebido por mês (#232).
- 0.4.0: primeira versão (epic #24), com os convênios (#28).

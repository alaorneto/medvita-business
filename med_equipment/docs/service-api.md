# API de serviço: Equipamentos

`applications.med_equipment.service_api.EquipmentService`, no contrato do núcleo:

- os métodos são keyword-only, com `actor`;
- os DTOs são congelados;
- as alterações levam `expected_revision`;
- as criações levam `idempotency_key`.

A autorização de cada método está na docstring dele e no resumo de [spec.md](spec.md#contract).

## Serviços

| Método | Para quê |
|---|---|
| `setup(*, actor, writer_group_ids, reader_group_ids, idempotency_key) -> BookInfo` | Cria o livro e o compartilha |
| `book(*, actor) -> BookInfo` | O livro e se o ator o altera |
| `is_set_up(*, actor) -> bool` | Se o livro existe (passo do assistente) |
| `register(*, actor, data, idempotency_key) -> EquipmentInfo` | Cadastra o equipamento recebido, com o código patrimonial |
| `update(*, actor, equipment_id, data, expected_revision) -> EquipmentInfo` | Altera a ficha |
| `change_status(*, actor, equipment_id, status, occurred_on, reason, retired_reason, expected_revision) -> EquipmentInfo` | Uma transição do ciclo de vida |
| `list(*, actor, status, kind, location, plan_state) -> tuple[EquipmentInfo, ...]` | A lista filtrada |
| `kinds(*, actor) -> tuple[str, ...]` | Os tipos do livro, para o filtro |
| `board(*, actor, state, kind, query, bookings) -> EquipmentBoard` | Os equipamentos por urgência, os parados e vencidos primeiro, com há quanto tempo, a ordem aberta e as consultas marcadas que usam cada um (0.6.0) |
| `bookings(*, actor, equipment_id, limit) -> EquipmentBookings` | As próximas consultas que usam o equipamento, das agendas que o ator lê, sem o paciente (0.6.0) |
| `detail(*, actor, equipment_id) -> EquipmentDetail` | A ficha com os planos, a linha do tempo, as ordens, os custos e a depreciação |
| `add_plan(*, actor, equipment_id, data, idempotency_key) -> PlanInfo` | Um plano novo |
| `update_plan(*, actor, plan_id, data, expected_revision) -> PlanInfo` | Altera o plano |
| `set_plan_active(*, actor, plan_id, active, expected_revision) -> PlanInfo` | Encerra ou retoma o plano |
| `due_plans(*, actor, limit) -> tuple[DuePlan, ...]` | Os planos vencidos e a vencer (painel) |
| `open_order(*, actor, equipment_id, kind, plan_id, problem, executor, supplier_id, idempotency_key) -> OrderInfo` | Abre a ordem de serviço |
| `close_order(*, actor, order_id, performed_on, result, restriction, report, parts_cost, service_cost, category, due_date, expected_revision) -> OrderInfo` | Fecha e sela a ordem |
| `orders(*, actor, equipment_id, status, start, end) -> tuple[OrderInfo, ...]` | As ordens do livro |
| `order(*, actor, order_id) -> OrderInfo` | Uma ordem |
| `consumable_items(*, actor) -> tuple[ConsumableItem, ...]` | Os equipamentos em uso, para o atendimento |
| `uses(*, actor, equipment_id, start, end) -> UseSummary` | O uso no período, por profissional |
| `record_acquisition(*, actor, equipment_id, category, due_date, idempotency_key) -> CostInfo` | Lança a aquisição nas contas a pagar |
| `retry_bill(*, actor, cost_id, expected_revision) -> CostInfo` | Pede de novo a conta recusada |
| `attach(*, actor, target, record_id, extension, stream)` | Anexa um arquivo à ficha ou à ordem aberta |
| `attachments(*, actor, target, record_id)` | Os arquivos da ficha ou da ordem |
| `attachment_url(*, actor, target, record_id, attachment_id) -> str` | O download autorizado do núcleo |
| `export_inventory(*, actor) -> ExportFile` | O CSV do inventário (auditado) |
| `export_orders(*, actor, start, end) -> ExportFile` | O CSV das ordens do período (auditado) |

## DTOs

Os DTOs são congelados, e as datas e horas estão em UTC:

- `BookInfo`;
- `EquipmentInput`, `EquipmentInfo` e `EquipmentDetail`;
- `PlanInput`, `PlanInfo` e `DuePlan`;
- `EventInfo` e `OrderInfo`;
- `CostInfo` e `DepreciationInfo`;
- `UseSummary` e `ExportFile`;
- `EquipmentBoard` (linhas `BoardRow`) e `EquipmentBookings` (linhas `BookingInfo`).

O dinheiro é sempre em centavos inteiros. Nenhum DTO tem dado de paciente.

## Eventos

| Evento | Tabela | Campos |
|---|---|---|
| `med_equipment.equipment_used` | `med_equipment.equipmentuse` | `equipment`, `encounter`, `professional`, `appointment`, `label`, `quantity`, `used_at` |
| `med_equipment.cost_recorded` | `med_equipment.cost` | `equipment`, `label`, `origin`, `category`, `amount` |

`label` é o nome e o código do equipamento no momento do fato ("Ultrassom (EQ000001)"), para as telas de outra app sem ler esta. O `sysid` do evento é o do uso ou do custo; a conta a pagar do custo tem esse `sysid` como `origin_key`.

## Pontos de extensão usados

- **Prontuário:**
  - `register_consumable_provider("med_equipment.devices", …)`;
  - o consumidor de `med_records.items_consumed`, que lê o item por `RecordsService.consumption_notice`.
- **Agenda médica:** `SchedulingService.block_room`, `release_room_block` e `set_room_active`, chamados do sistema pela tarefa `med_equipment.sync_resource`.
- **Financeiro:** `register_bill_origin` e `FinanceService.create_bill(origin_app="med_equipment", origin_key=<sysid do custo>)`.
- **Pacientes:** `register_setup_step` e `clinic_today`.
- **Núcleo:**
  - `register_dashboard_widget` (o quadro "Manutenção e calibração");
  - as numerações `med_equipment.equipment` e `med_equipment.order`;
  - os anexos;
  - o selo das ordens.

## Histórico de versões

- 0.6.0: a lista por urgência e as consultas marcadas que usam o equipamento (#232).
- 0.4.0: primeira versão (epic #150).

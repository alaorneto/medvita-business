# API de serviço: Estoque

`applications.med_inventory.service_api.InventoryService`, no contrato do núcleo:

- os métodos são keyword-only, com `actor`;
- os DTOs são congelados;
- as alterações levam `expected_revision`;
- as criações levam `idempotency_key`.

As quantidades são decimais de até três casas, como texto, `int` ou `Decimal`. O dinheiro é em centavos inteiros. A autorização de cada método está na docstring dele.

## Serviços

| Método | Para quê |
|---|---|
| `setup(*, actor, writer_group_ids, reader_group_ids, idempotency_key) -> BookInfo` | Cria o livro e o compartilha |
| `book(*, actor) -> BookInfo` | O livro e se o ator o altera |
| `is_set_up(*, actor) -> bool` | Se o livro existe (passo do assistente) |
| `items(*, actor, active_only) -> tuple[ItemInfo, ...]` | Os itens |
| `add_item(*, actor, name, unit, kind, tracks_lots, idempotency_key) -> ItemInfo` | Um item novo |
| `set_item_active(*, actor, item_id, active, expected_revision) -> ItemInfo` | Desativa ou ativa o item |
| `locations(*, actor, active_only) -> tuple[LocationInfo, ...]` | Os locais |
| `add_location(*, actor, name, idempotency_key) -> LocationInfo` | Um local novo |
| `set_location_active(*, actor, location_id, active, expected_revision) -> LocationInfo` | Fecha (sem saldo) ou reabre o local |
| `lots(*, actor, item_id) -> tuple[LotInfo, ...]` | Os lotes do item |
| `stock(*, actor, location_id, item_id, include_zero) -> tuple[BalanceInfo, ...]` | Os saldos, com o mínimo e a situação |
| `set_minimum(*, actor, item_id, location_id, quantity) -> Decimal` | O mínimo do item no local |
| `record_purchase(*, actor, item_id, location_id, quantity, occurred_on, supplier_id, amount, category, due_date, lot_number, expires_on, idempotency_key) -> MovementInfo` | A entrada com a conta a pagar |
| `record_adjustment(*, actor, item_id, location_id, quantity, reason, occurred_on, lot_id, idempotency_key) -> MovementInfo` | O ajuste com motivo |
| `movements(*, actor, item_id, location_id, limit) -> tuple[MovementInfo, ...]` | O extrato |
| `consume(*, actor, item_id, location_id, quantity, origin_app, origin_key, lot_id, occurred_on) -> MovementInfo` | A baixa de outra app, uma vez por origem |
| `consumable_items(*, actor) -> tuple[ConsumableItem, ...]` | O provedor de consumíveis do Prontuário |
| `open_count(*, actor, location_id, idempotency_key) -> CountInfo` | Abre o inventário do local |
| `counts(*, actor, location_id) -> tuple[CountInfo, ...]` | Os inventários |
| `count(*, actor, count_id) -> CountInfo` | O inventário com as linhas |
| `record_counted(*, actor, count_id, counted) -> CountInfo` | O que foi contado em cada linha |
| `close_count(*, actor, count_id, expected_revision) -> CountInfo` | Fecha, lança os ajustes e sela |

## DTOs

Os DTOs são congelados, e as datas e horas estão em UTC:

- `BookInfo`, `ItemInfo`, `LocationInfo` e `LotInfo`;
- `BalanceInfo`, cuja situação é `ok`, `below_minimum`, `expiring`, `expired` ou `negative`;
- `MovementInfo`;
- `CountInfo` e `CountLineInfo`.

## Eventos

A app não publica eventos. Ela consome `med_records.items_consumed`, para baixar o item do local.

## Pontos de extensão usados

- **Prontuário:**
  - `register_consumable_provider`;
  - `RecordsService.consumption_notice`;
  - o evento `items_consumed`.
- **Financeiro:**
  - `register_bill_origin`;
  - `FinanceService.create_bill`, `suppliers` e `expense_categories`.
- **Pacientes:** `register_setup_step`, `clinic_today` e `clinic_timezone`.
- **Núcleo:**
  - as numerações `med_inventory.item` e `med_inventory.count`;
  - a tarefa periódica `med_inventory.sweep`;
  - as notificações `med_inventory.below_minimum` e `med_inventory.lot_expiring`;
  - o selo do inventário.

## Histórico de versões

- 0.4.0: a app nasce, com todos os métodos acima (#31).

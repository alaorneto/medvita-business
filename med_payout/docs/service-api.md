# API de serviço: Repasse e rateio

`applications.med_payout.service_api.PayoutService`, no contrato do núcleo:

- os métodos são keyword-only, com `actor`;
- os DTOs são congelados;
- as alterações levam `expected_revision`;
- as criações levam `idempotency_key`.

A autorização de cada método está na docstring dele e no resumo de [spec.md](spec.md#contract). Dinheiro em centavos inteiros; percentuais em pontos-base (10000 = 100%).

## Serviços

| Método | Para quê |
|---|---|
| `setup(*, actor, writer_group_ids, idempotency_key) -> BookInfo` | Cria o livro e o dá aos grupos dos gestores |
| `book(*, actor) -> BookInfo` | O livro e se o ator o altera |
| `is_set_up(*, actor) -> bool` | Se o livro existe (passo do assistente) |
| `members(*, actor) -> tuple[MemberInfo, ...]` | Os profissionais do repasse, com o fornecedor |
| `add_member(*, actor, professional_id, supplier_id, idempotency_key) -> MemberInfo` | Inclui o profissional, ligado a um fornecedor ativo |
| `update_member(*, actor, member_id, supplier_id, is_active, expected_revision) -> MemberInfo` | Troca o fornecedor ou tira do repasse |
| `groups(*, actor) -> tuple[GroupInfo, ...]` | Os grupos de partilha |
| `save_group(*, actor, name, member_ids, group_id, expected_revision, idempotency_key) -> GroupInfo` | Cria ou altera um grupo |
| `revenue_rules(*, actor) -> tuple[RevenueRuleInfo, ...]` | As regras de receita |
| `add_revenue_rule(*, actor, professional_id, shares, starts_on, ends_on, item_code, equipment_id, basis, idempotency_key) -> RevenueRuleInfo` | Uma regra de receita |
| `expense_rules(*, actor) -> tuple[ExpenseRuleInfo, ...]` | As regras de despesa |
| `add_expense_rule(*, actor, group_id, category, method, starts_on, ends_on, equipment_id, shares, idempotency_key) -> ExpenseRuleInfo` | Uma regra de despesa |
| `end_rule(*, actor, rule_id, ends_on, expected_revision)` | Encerra uma regra numa data, ou a tira |
| `equipment_options(*, actor) -> tuple[EquipmentOption, ...]` | Os equipamentos vistos nos eventos; nenhum com Equipamentos desligado |
| `equipment_enabled(*, actor) -> bool` | Se a dimensão de equipamento aparece |
| `close_period(*, actor, start, end, due_date, idempotency_key) -> ClosingDetail` | Fecha, sela e faz as contas a pagar |
| `closings(*, actor) -> tuple[ClosingInfo, ...]` | Os fechamentos |
| `closing(*, actor, closing_id) -> ClosingDetail` | Um fechamento com os acertos |
| `pending(*, actor) -> int` | Pagamentos e estornos à espera do fechamento |
| `retry_bill(*, actor, settlement_id, due_date, expected_revision) -> SettlementInfo` | Pede de novo a conta recusada |
| `my_statements(*, actor) -> tuple[StatementInfo, ...]` | Os demonstrativos do ator |
| `statement(*, actor, statement_id) -> StatementInfo` | Um demonstrativo do ator |
| `statement_pdf(*, actor, statement_id)` | O documento PDF do demonstrativo (`DocumentInfo`) |
| `charge_split(*, actor, charge_id) -> tuple[SplitLine, ...]` | A divisão de uma conta pelas regras de hoje (painel) |

## DTOs

Os DTOs são congelados, e as datas e horas estão em UTC:

- `BookInfo`, `MemberInfo` e `GroupInfo`;
- `ShareInput`, `ShareInfo`, `RevenueRuleInfo` e `ExpenseRuleInfo`;
- `EquipmentOption`;
- `ClosingInfo`, `ClosingDetail` e `SettlementInfo`;
- `StatementInfo` e `SplitLine`.

As linhas de um acerto e de um demonstrativo são tuplas `(tipo, chave, rótulo, valor)`, de tipo `revenue`, `expense` ou `equipment`. Nenhum DTO tem dado de paciente.

## Eventos

A app não publica eventos. Ela consome:

| Evento | O que guarda |
|---|---|
| `med_finance.payment_registered` | O aviso do pagamento: conta, valor e quando |
| `med_finance.payment_reversed` | O aviso do estorno |
| `med_equipment.equipment_used` | O uso: equipamento, rótulo, agendamento, profissional, quantidade |
| `med_equipment.cost_recorded` | O custo: equipamento, rótulo, categoria, valor |

## Pontos de extensão usados

- **Financeiro:** `FinanceService` (`charge`, `charge_appointment`, `payments`, `bill_payments_report`, `bill`, `supplier`, `suppliers`, `expense_categories`, `create_bill`), `register_bill_origin` e o encaixe `med_finance.charge_panels`.
- **Agenda médica:** `SchedulingService.professional` e `professionals`.
- **Pacientes:** `register_setup_step`, `clinic_today` e `clinic_timezone`.
- **Núcleo:** a numeração `med_payout.closing`, o selo dos fechamentos, os documentos (modelo `io.medvita.payout.demonstrativo`), `ApplicationService.is_enabled` e o acesso por registro.

## Histórico de versões

- 0.4.0: a app nasce, com todos os métodos acima (#54).

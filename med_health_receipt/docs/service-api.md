# API de serviço: Receita Saúde

`applications.med_health_receipt.service_api.HealthReceiptService`, no contrato do núcleo: métodos keyword-only com `actor`, DTOs congelados, `expected_revision` nas alterações e `idempotency_key` no `setup`. A autorização de cada método está na docstring dele e no resumo de [spec.md](spec.md#contract).

## Serviços

| Método | Para quê |
|---|---|
| `setup(*, actor, writer_group_ids, reader_group_ids, idempotency_key) -> BookInfo` | Cria o livro e o compartilha; a mesma chave devolve o mesmo |
| `book(*, actor) -> BookInfo` | O livro e se o ator o altera |
| `is_set_up(*, actor) -> bool` | Se o livro existe (passo do assistente) |
| `issuer_settings(*, actor) -> tuple[IssuerSettingsInfo, ...]` | A configuração de cada profissional |
| `configure(*, actor, professional_id, enabled, mode, starts_on, default_description, occupation, expected_revision) -> IssuerSettingsInfo` | Cria ou altera a configuração de um profissional |
| `notices_to_review(*, actor) -> int` | Quantos pagamentos esperam a conferência |
| `review_payments(*, actor, limit) -> ReviewResult` | Conferência: cria os recibos ou registra o motivo |
| `receipts(*, actor, statuses, professional_id, start, end, limit) -> tuple[ReceiptInfo, ...]` | Os recibos legíveis, filtrados |
| `receipt(*, actor, receipt_id) -> ReceiptInfo` | Um recibo |
| `receipts_for_charge(*, actor, charge_id) -> tuple[ReceiptInfo, ...]` | Os recibos dos pagamentos de uma conta (painel) |
| `approve(*, actor, receipt_id, expected_revision) -> ReceiptInfo` | Em revisão → pendente |
| `register_issuance(*, actor, receipt_id, protocol, expected_revision) -> ReceiptInfo` | Pendente, enviado ou cancelamento pendente → emitido, com o número |
| `register_cancellation(*, actor, receipt_id, expected_revision) -> ReceiptInfo` | Cancelamento pendente → cancelado |
| `export_batch(*, actor, professional_id, year) -> BatchFile` | O CSV do Carnê-Leão Web; os recibos do lote passam a enviado |
| `undo_batch(*, actor, professional_id, batch_key) -> int` | Os recibos ainda enviados do lote voltam a pendente |
| `monthly_report(*, actor, professional_id, year, month) -> MonthlyReport` | Contagem por situação e totais do mês |

## DTOs

`BookInfo`, `IssuerSettingsInfo`, `ReceiptInfo`, `ReviewResult`, `BatchFile` e `MonthlyReport`, congelados, com datas em UTC. `ReceiptInfo` traz nomes e CPFs para as páginas de quem lê o recibo; nenhum deles sai em evento, log, erro, URL ou nome de arquivo.

## Pontos de extensão usados

- **Consumidores:**
  - `med_finance.payment_registered` (`med_health_receipt.notice_on_payment`);
  - `med_finance.payment_reversed` (`med_health_receipt.receipt_on_reversal`).
- **Registries de `med_patients`:**
  - `register_retention_guard("med_health_receipt.fiscal_keeping")`;
  - `register_patient_data_provider("med_health_receipt.receipts")`;
  - `register_setup_step("med_health_receipt.book", order 48)`.
- **Encaixe:** `med_finance.charge_panels` (`med_health_receipt.receipt`).

A app ainda não publica eventos nem oferece registries.

## Histórico de versões

- 0.1.0: primeira versão (epic #75).

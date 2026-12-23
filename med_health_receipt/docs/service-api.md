# API de serviço: Receita Saúde

`applications.med_health_receipt.service_api.HealthReceiptService`, no contrato do núcleo: métodos keyword-only com `actor`, DTOs congelados, `expected_revision` nas alterações e `idempotency_key` no `setup`. A autorização de cada método está na docstring dele e no resumo de [spec.md](spec.md#contract).

## Serviços

| Método | Para quê |
|---|---|
| `setup(*, actor, writer_group_ids, reader_group_ids, idempotency_key) -> BookInfo` | Cria o livro e o compartilha; a mesma chave devolve o mesmo |
| `book(*, actor) -> BookInfo` | O livro e se o ator o altera |
| `is_set_up(*, actor) -> bool` | Se o livro existe (passo do assistente) |
| `issuer_settings(*, actor) -> tuple[IssuerSettingsInfo, ...]` | A configuração de cada profissional |
| `configure(*, actor, professional_id, enabled, mode, starts_on, default_description, occupation, registration, expected_revision) -> IssuerSettingsInfo` | Cria ou altera a configuração de um profissional; `registration` (0.8.0) omitido fica como está |
| `notices_to_review(*, actor) -> int` | Quantos pagamentos esperam a conferência |
| `review_payments(*, actor, limit) -> ReviewResult` | Conferência: cria os recibos ou registra o motivo |
| `receipts(*, actor, statuses, professional_id, start, end, limit) -> tuple[ReceiptInfo, ...]` | Os recibos legíveis, filtrados |
| `receipt_page(*, actor, statuses, professional_id, query, page, page_size) -> ReceiptPage` | Uma página dos recibos, de um profissional ou de todos, com a busca por quem pagou (0.6.0) |
| `pending(*, actor) -> PendingReceipts` | Quantos recibos esperam a revisão, a emissão ou o cancelamento, com o valor (0.6.0) |
| `receipt(*, actor, receipt_id) -> ReceiptInfo` | Um recibo |
| `receipts_for_charge(*, actor, charge_id) -> tuple[ReceiptInfo, ...]` | Os recibos dos pagamentos de uma conta (painel) |
| `approve(*, actor, receipt_id, expected_revision) -> ReceiptInfo` | Em revisão → pendente |
| `register_issuance(*, actor, receipt_id, protocol, expected_revision) -> ReceiptInfo` | Pendente, enviado ou cancelamento pendente → emitido, com o número |
| `register_cancellation(*, actor, receipt_id, expected_revision) -> ReceiptInfo` | Cancelamento pendente → cancelado |
| `export_batch(*, actor, professional_id, year) -> BatchFile` | O CSV do Carnê-Leão Web; os recibos do lote passam a enviado |
| `open_batches(*, actor) -> tuple[BatchInfo, ...]` | Os lotes com recibos ainda sem número, que podem ser desfeitos (0.6.0) |
| `undo_batch(*, actor, professional_id, batch_key) -> int` | Os recibos ainda enviados do lote voltam a pendente |
| `read_return(*, actor, data) -> ReturnReading` | Lê a lista de recibos gerados, sem gravar: o recibo de cada linha, as linhas de fora e os que faltam (0.8.0) |
| `register_return(*, actor, entries) -> int` | Grava os números da lista, todos ou nenhum; os recibos passam a emitido (0.8.0) |
| `monthly_report(*, actor, professional_id, year, month) -> MonthlyReport` | Contagem por situação e totais do mês |
| `month_summary(*, actor, year, month, professional_id) -> MonthSummary` | O mês por profissional, com a soma de todos (0.6.0) |
| `period_receipts(*, actor, start, end) -> PeriodReceipts` | Quantos recibos do período há, por emitir e por cancelar, e os pagamentos sem conferir (0.6.0) |
| `period_receipt_lines(*, actor, start, end) -> tuple[ReceiptInfo, ...]` | Todos os recibos do período, de até 31 dias, com os cancelados e descartados: as linhas do arquivo (0.6.0) |

## DTOs

`BookInfo`, `IssuerSettingsInfo`, `ReceiptInfo`, `ReviewResult`, `BatchFile`, `ReturnReading` (com `ReturnMatch` e `ReturnProblem`), `ReturnEntry` e `MonthlyReport`, congelados, com datas em UTC. `ReceiptInfo` traz nomes e CPFs para as páginas de quem lê o recibo; nenhum deles sai em evento, log, erro, URL ou nome de arquivo.

## Pontos de extensão oferecidos

| Encaixe | Tipo | Sujeito | Limite | Para quê |
|---|---|---|---|---|
| `med_health_receipt.fiscal_tabs` | `tab` | `organization_id` | 2 | Outra aba de "Notas e recibos", ao lado de Receita Saúde |
| `med_health_receipt.report_views` | `tab` | `organization_id` | 2 | Outro relatório do mesmo mês; a página recebe `?month=AAAA-MM` |

## Pontos de extensão usados

- **Consumidores:**
  - `med_finance.payment_registered` (`med_health_receipt.notice_on_payment`);
  - `med_finance.payment_reversed` (`med_health_receipt.receipt_on_reversal`).
- **Registries de `med_patients`:**
  - `register_retention_guard("med_health_receipt.fiscal_keeping")`;
  - `register_patient_data_provider("med_health_receipt.receipts")`;
  - `register_setup_step("med_health_receipt.book", order 48)`.
- **Encaixes:**
  - `med_finance.charge_side_panels` (`med_health_receipt.receipt`);
  - `med_finance.receipt_panels` (`med_health_receipt.payment_receipt`): o Receita Saúde do pagamento que o recibo prova;
  - `med_patients.home_pending` (`med_health_receipt.home_receipts`, ordem 351);
  - `med_nfse.fiscal_tabs` e `med_nfse.report_views`, por nome.
- **Financeiro (Medvita Core 0.32):**
  - `register_payment_consequence("med_health_receipt.receipt")`: o que o estorno faz com o recibo;
  - `register_month_checks("med_health_receipt.month")` e `register_month_files("med_health_receipt.month")`: em Resultado, os recibos por emitir e por cancelar, só em número, e o CSV do relatório para o período.

A app não publica eventos nem oferece registries.

## Histórico de versões

- 0.8.0: a lista de recibos gerados pelo Carnê-Leão Web (`read_return`, `register_return`) e o registro profissional na configuração (#266).
- 0.6.0: a lista de todos os profissionais, os lotes em aberto, o resumo do mês e as abas de "Notas e recibos" (#231); a conferência e o arquivo do período em Resultado.
- 0.1.0: primeira versão (epic #75).

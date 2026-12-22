# API de serviço: NFS-e

`applications.med_nfse.service_api.NfseService`, no contrato do núcleo: métodos keyword-only com `actor`, DTOs congelados, `expected_revision` nas alterações e `idempotency_key` no `setup`. A autorização de cada método está na docstring dele e no resumo de [spec.md](spec.md#contract).

## Serviços

| Método | Para quê |
|---|---|
| `setup(*, actor, writer_group_ids, reader_group_ids, idempotency_key) -> BookInfo` | Cria o livro e o compartilha; a mesma chave devolve o mesmo |
| `book(*, actor) -> BookInfo` | O livro e se o ator o altera |
| `is_set_up(*, actor) -> bool` | Se o livro existe (passo do assistente) |
| `emitter(*, actor) -> EmitterInfo \| None` | O cadastro do emitente |
| `configure_emitter(*, actor, enabled, mode, environment, cnpj, municipality, starts_on, ..., certificate_id, expected_revision) -> EmitterInfo` | Cria ou altera o cadastro do emitente |
| `notices_to_review(*, actor) -> int` | Quantos pagamentos esperam a conferência |
| `review_payments(*, actor, limit) -> ReviewResult` | Conferência: cria as notas ou registra o motivo |
| `invoices(*, actor, status, limit) -> tuple[InvoiceInfo, ...]` | As notas legíveis |
| `invoice(*, actor, invoice_id) -> InvoiceInfo` | Uma nota |
| `invoices_for_charge(*, actor, charge_id) -> tuple[InvoiceInfo, ...]` | As notas dos pagamentos de uma conta (painel) |
| `pending(*, actor) -> PendingInvoices` | O que espera uma pessoa: notas a enviar, recusadas e cancelamentos recusados, com os totais; `ready` conta as que têm tomador (0.6.0) |
| `invoice_page(*, actor, statuses, month, query, page, page_size) -> InvoicePage` | Uma página das notas, do mês e da busca pedidos (0.6.0) |
| `sending_check(*, actor) -> SendingCheck` | A conferência antes do envio, só com o que está guardado: o que vai no lote e o que falta em cada nota que fica (0.6.0) |
| `send_batch(*, actor, items) -> BatchResult` | Põe na fila as notas conferidas, cada uma com a revisão lida, uma tarefa por nota (0.6.0) |
| `correct(*, actor, invoice_id, expected_revision, payer_name, payer_document, description) -> InvoiceInfo` | Corrige a nota em revisão ou recusada e a envia (0.6.0) |
| `emit(*, actor, invoice_id, expected_revision) -> InvoiceInfo` | Em revisão ou recusada → na fila de envio |
| `discard(*, actor, invoice_id, expected_revision) -> InvoiceInfo` | Em revisão ou recusada → descartada |
| `retry_cancellation(*, actor, invoice_id, expected_revision) -> InvoiceInfo` | Cancelamento recusado → cancelando de novo |
| `replace(*, actor, invoice_id, expected_revision, reason, payer_name, payer_document, description, reason_text, idempotency_key) -> InvoiceInfo` | Emitida → nota substituta na fila, com o grupo `subst`; a antiga fica substituída quando a nova sai; a mesma chave devolve a mesma substituta |
| `danfse(*, actor, invoice_id) -> DanfseInfo` | Os campos do DANFSe (NT 008) e o link da consulta pública |
| `month_report(*, actor, year, month, with_file=True) -> MonthReport` | Totais do mês e o ZIP com os XML e o CSV; `with_file=False` só conta |
| `period_invoices(*, actor, start, end) -> PeriodInvoices` | Quantas notas do período estão no arquivo, por enviar e recusadas, e os pagamentos sem conferir (0.6.0) |
| `period_file(*, actor, start, end) -> PeriodFile` | O mesmo ZIP do mês, para um período de até 31 dias (0.6.0) |

## DTOs

`BookInfo`, `EmitterInfo`, `InvoiceInfo`, `ReviewResult`, `DanfseInfo` e `MonthReport`, congelados, com datas em UTC. `InvoiceInfo` traz o nome e o documento do tomador para as páginas de quem lê a nota; nenhum deles sai em evento, log, erro, URL ou nome de arquivo. `EmitterInfo` traz o A1 só pelo `certificate_id`. Na substituição, `InvoiceInfo.replaces_id` é a nota substituída, `replaced_by_id` a que a substituiu e `replace_reason` o `cMotivo`.

`SendingCheck` traz `emitter_problems`, as notas prontas (`ready`, até 100), as que ficam (`held`, cada uma com `problems`), o total e as recusadas. Os códigos do que falta:

| Código | O que falta |
|---|---|
| `emission_off` | O cadastro do emitente, ou a emissão ligada |
| `emitter_cnpj_missing`, `municipality_missing`, `service_code_missing`, `certificate_missing` | O CNPJ, o município, o código do serviço ou o certificado do emitente |
| `payer_document_missing`, `payer_document_invalid`, `payer_name_missing` | O CPF ou CNPJ, ou o nome, de quem pagou |
| `description_missing` | A descrição do serviço |
| `desk_not_writable` | A escrita do caixa do pagamento |

`BatchResult.not_sent` traz a nota e o código: um dos de cima, `already_sent`, `stale_revision` ou `not_found`. Repetir `send_batch` não envia nada duas vezes.

## Pontos de extensão oferecidos

| Encaixe | Tipo | Sujeito | Limite | Para quê |
|---|---|---|---|---|
| `med_nfse.fiscal_tabs` | `tab` | `organization_id` | 2 | Outra aba de "Notas e recibos", ao lado de NFS-e |
| `med_nfse.report_views` | `tab` | `organization_id` | 2 | Outro relatório do mesmo mês; a página recebe `?month=AAAA-MM` |

## Pontos de extensão usados

- **Consumidores:**
  - `med_finance.payment_registered` (`med_nfse.notice_on_payment`);
  - `med_finance.payment_reversed` (`med_nfse.invoice_on_reversal`).
- **Jobs:** `med_nfse.emit` e `med_nfse.cancel` (sistema), `med_nfse.review_scan` (como quem ligou o modo automático).
- **Assinatura digital:** `SignatureService.sign_digests(algorithm="sha1")` e `tls_identity`, do sistema, com `med_nfse` em `A1_APPS`.
- **Núcleo:** `OutboundService.request(client_certificate=...)` (alaorneto/skeleton#1450), para `sefin.nfse.gov.br` e `sefin.producaorestrita.nfse.gov.br`.
- **Registries de `med_patients`:**
  - `register_retention_guard("med_nfse.fiscal_keeping")`;
  - `register_patient_data_provider("med_nfse.invoices")`;
  - `register_setup_step("med_nfse.book", order 49)`.
- **Encaixes:**
  - `med_finance.charge_side_panels` (`med_nfse.invoice`);
  - `med_finance.receipt_panels` (`med_nfse.receipt_invoice`): a nota do pagamento que o recibo prova;
  - `med_patients.home_pending` (`med_nfse.home_invoices`, ordem 350);
  - `med_health_receipt.fiscal_tabs` e `med_health_receipt.report_views`, por nome.
- **Financeiro (Medvita Core 0.32):**
  - `register_payment_consequence("med_nfse.invoice")`: a confirmação do estorno diz o que acontece com a nota;
  - `register_month_checks("med_nfse.month")` e `register_month_files("med_nfse.month")`: em Resultado, as notas por enviar e recusadas e os pagamentos sem nota, só em número, e o ZIP das notas do período.

A app não publica eventos nem oferece registries.

## Histórico de versões

- 0.6.0: a conferência e o envio em lote, a correção da nota recusada, a lista paginada, as abas de "Notas e recibos" e a linha do início (#231); a conferência e o arquivo do período em Resultado.
- 0.4.0: primeira versão (epic #9), com a substituição da nota emitida (#204): `replace`, a situação `replaced` e, em `InvoiceInfo`, `replaces_id`, `replaced_by_id` e `replace_reason`.

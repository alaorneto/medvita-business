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
| `emit(*, actor, invoice_id, expected_revision) -> InvoiceInfo` | Em revisão ou recusada → na fila de envio |
| `discard(*, actor, invoice_id, expected_revision) -> InvoiceInfo` | Em revisão ou recusada → descartada |
| `retry_cancellation(*, actor, invoice_id, expected_revision) -> InvoiceInfo` | Cancelamento recusado → cancelando de novo |
| `replace(*, actor, invoice_id, expected_revision, reason, payer_name, payer_document, description, reason_text, idempotency_key) -> InvoiceInfo` | Emitida → nota substituta na fila, com o grupo `subst`; a antiga fica substituída quando a nova sai; a mesma chave devolve a mesma substituta |
| `danfse(*, actor, invoice_id) -> DanfseInfo` | Os campos do DANFSe (NT 008) e o link da consulta pública |
| `month_report(*, actor, year, month) -> MonthReport` | Totais do mês e o ZIP com os XML e o CSV |

## DTOs

`BookInfo`, `EmitterInfo`, `InvoiceInfo`, `ReviewResult`, `DanfseInfo` e `MonthReport`, congelados, com datas em UTC. `InvoiceInfo` traz o nome e o documento do tomador para as páginas de quem lê a nota; nenhum deles sai em evento, log, erro, URL ou nome de arquivo. `EmitterInfo` traz o A1 só pelo `certificate_id`. Na substituição, `InvoiceInfo.replaces_id` é a nota substituída, `replaced_by_id` a que a substituiu e `replace_reason` o `cMotivo`.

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
- **Encaixe:** `med_finance.charge_panels` (`med_nfse.invoice`).

A app ainda não publica eventos nem oferece registries.

## Histórico de versões

- 0.4.0: primeira versão (epic #9), com a substituição da nota emitida (#204): `replace`, a situação `replaced` e, em `InvoiceInfo`, `replaces_id`, `replaced_by_id` e `replace_reason`.

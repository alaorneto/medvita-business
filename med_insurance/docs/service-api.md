# API de serviço: Convênios

`applications.med_insurance.service_api.InsuranceService`, no contrato do núcleo:

- os métodos são keyword-only, com `actor`;
- os DTOs são congelados;
- as alterações levam `expected_revision`;
- as criações levam `idempotency_key`.

A autorização de cada método está na docstring dele e no resumo de [spec.md](spec.md#contract). Dinheiro em centavos inteiros.

## Serviços

| Método | Para quê |
|---|---|
| `setup(*, actor, writer_group_ids, reader_group_ids, idempotency_key) -> BookInfo` | Cria o livro e o compartilha |
| `book(*, actor) -> BookInfo` | O livro e se o ator o altera |
| `is_set_up(*, actor) -> bool` | Se o livro existe (passo do assistente) |
| `procedures(*, actor, codes) -> tuple[ProcedureInfo, ...]` | Os procedimentos da TUSS carregada, por código |
| `tuss_size(*, actor) -> int` | Quantos procedimentos da TUSS estão carregados |
| `operators(*, actor, active_only) -> tuple[OperatorInfo, ...]` | As operadoras |
| `operator(*, actor, operator_id) -> OperatorInfo` | Uma operadora |
| `add_operator(*, actor, data, idempotency_key) -> OperatorInfo` | Uma operadora nova, pelo registro ANS |
| `update_operator(*, actor, operator_id, data, is_active, expected_revision) -> OperatorInfo` | Muda ou desativa a operadora |
| `price_tables(*, actor, operator_id) -> tuple[PriceTableInfo, ...]` | As tabelas de uma operadora |
| `price_table(*, actor, table_id) -> PriceTableDetail` | Uma tabela com os preços |
| `add_price_table(*, actor, operator_id, name, plan_name, idempotency_key) -> PriceTableInfo` | Uma tabela nova, de um plano ou de todos |
| `set_price_table_active(*, actor, table_id, active, expected_revision) -> PriceTableInfo` | Desativa ou reativa a tabela |
| `add_price(*, actor, table_id, code, amount, idempotency_key) -> PriceItemInfo` | O preço de um código TUSS |
| `update_price(*, actor, item_id, amount, expected_revision) -> PriceItemInfo` | Muda o preço |
| `remove_price(*, actor, item_id, expected_revision) -> None` | Retira o preço (exclusão lógica) |
| `patient_cards(*, actor, patient_id) -> tuple[CardInfo, ...]` | As carteirinhas do paciente no Core e a operadora de cada uma |
| `guides(*, actor, status, limit) -> tuple[GuideInfo, ...]` | As guias, de uma situação ou todas |
| `guide(*, actor, guide_id) -> GuideInfo` | Uma guia |
| `appointment_guide(*, actor, appointment_id) -> GuideInfo \| None` | A guia de uma consulta: operadora, plano e preço |
| `pending_count(*, actor) -> int` | Quantas guias esperam a emissão |
| `issue_guides(*, actor, limit) -> IssueResult` | Tenta de novo as guias pendentes, faz as contas e completa o conselho das emitidas |
| `choose_card(*, actor, guide_id, coverage_id, expected_revision) -> GuideInfo` | Escolhe a carteirinha do paciente para uma guia pendente e a emite |
| `discard_guide(*, actor, guide_id, expected_revision) -> GuideInfo` | Descarta uma guia pendente |
| `update_provider(*, actor, data, expected_revision) -> BookInfo` | O CNPJ, o nome e o CNES da clínica no lote |
| `professional_codes(*, actor) -> tuple[ProfessionalCodeInfo, ...]` | O CBO-S de cada profissional |
| `set_cbos(*, actor, professional_id, cbos, expected_revision) -> ProfessionalCodeInfo` | O CBO-S de um profissional (`None` cria) |
| `build_batch(*, actor, operator_id, kind, period_start, period_end, consultation_type, service_type, idempotency_key) -> BatchInfo` | Monta, valida pelo XSD e fecha um lote TISS |
| `batches(*, actor, limit) -> tuple[BatchInfo, ...]` | Os lotes, os mais novos primeiro |
| `batch(*, actor, batch_id) -> BatchDetail` | Um lote e as guias dele |
| `cancel_batch(*, actor, batch_id, expected_revision) -> BatchInfo` | Cancela o lote e libera as guias |
| `batch_file(*, actor, batch_id) -> BatchFile` | O XML do lote, refeito e conferido pelo SHA-256 |
| `import_statement(*, actor, operator_id, content) -> StatementImport` | Importa o demonstrativo de análise de conta (uma vez por número) |
| `statements(*, actor, limit) -> tuple[StatementInfo, ...]` | Os demonstrativos importados |
| `statement(*, actor, statement_id) -> StatementDetail` | Um demonstrativo, as guias e as glosas |
| `guide_glosses(*, actor, guide_id) -> tuple[GlossInfo, ...]` | As glosas de uma guia em todos os demonstrativos |
| `appeal_gloss(*, actor, gloss_id, text, expected_revision) -> GlossInfo` | Registra o recurso de uma glosa |
| `receipt_lines(*, actor, statement_id) -> tuple[ReceiptLine, ...]` | As guias de um demonstrativo a receber e o valor proposto de cada uma |
| `receive_statement(*, actor, statement_id, amounts, method, idempotency_key) -> ReceiptResult` | Registra no Financeiro o que a operadora depositou por guia, tudo ou nada |
| `accept_gloss(*, actor, statement_id, guide_id, amount, expected_revision) -> ReceiptLine` | Aceita a glosa da guia, ou parte dela: baixa o valor da conta no Financeiro (#254) |
| `reconciliation(*, actor, start, end, operator_id) -> ReconciliationReport` | Faturado, recebido, glosado e pendente por operadora no período |
| `webservice(*, actor, operator_id) -> WebserviceInfo \| None` | O webservice TISS da operadora, sem a senha |
| `configure_webservice(*, actor, operator_id, eligibility_url, login, password, is_active, expected_revision, authorization_url, authorization_status_url) -> WebserviceInfo` | Os endereços (os da autorização, `None` mantém), o login e a senha (cifrada) do webservice |
| `appointment_eligibility(*, actor, appointment_id) -> EligibilityPanel` | A última consulta de elegibilidade da consulta e se outra pode ser pedida |
| `request_eligibility(*, actor, appointment_id, idempotency_key) -> None` | Pede à operadora a elegibilidade da carteirinha da consulta (job de sistema) |
| `appointment_authorization(*, actor, appointment_id) -> AuthorizationPanel` | A autorização prévia da consulta e o que quem pede pode fazer; a indicação clínica só a quem a escreveu |
| `request_authorization(*, actor, appointment_id, idempotency_key, indication) -> None` | Pede à operadora a autorização do procedimento da consulta (job de sistema); `indication` só do profissional da consulta |
| `refresh_authorization(*, actor, appointment_id, idempotency_key) -> None` | Consulta na operadora a situação da autorização ainda não decidida (job de sistema) |

## DTOs

Os DTOs são congelados, e as datas e horas estão em UTC:

- `BookInfo`, `OperatorInput` e `OperatorInfo`;
- `PriceTableInfo`, `PriceItemInfo` e `PriceTableDetail`;
- `ProcedureInfo` e `CardInfo`;
- `GuideInfo` e `IssueResult`;
- `ProviderInput`, `ProfessionalCodeInfo`, `BatchInfo`, `BatchDetail` e `BatchFile`;
- `StatementInfo`, `StatementGuideInfo`, `StatementDetail`, `StatementImport` e `GlossInfo`. `GuideInfo` ganha `analysis`, `released_amount`, `glossed_amount` e `analysed_on`;
- `ReceiptLine`, `ReceiptResult`, `ReconciliationRow` e `ReconciliationReport` (#110). `GuideInfo` ganha `received_amount`;
- `WebserviceInfo`, `EligibilityInfo` e `EligibilityPanel` (#111);
- `AuthorizationInfo` e `AuthorizationPanel` (#241). `WebserviceInfo` ganha `authorization_url` e `authorization_status_url`; `GuideInfo` ganha `authorization_code` (a senha), `authorized_on`, `authorization_valid_until` e `operator_guide_number`.

## Eventos

Publicados na mesma transação da mudança, com `EventService().publish`; o registro é a guia (`med_insurance.guide`). O payload é o estado da guia **depois** da mudança, nunca a diferença:

| Evento | Quando |
|---|---|
| `med_insurance.guide_issued` | A guia é emitida (com a conta no Financeiro), pelo consumidor, por `issue_guides` ou por `choose_card` |
| `med_insurance.guide_reconciled` | Um demonstrativo importado muda a guia, um recebimento é registrado (`receive_statement`) ou o estorno de um recebimento no Financeiro é seguido |

| Campo | Conteúdo |
|---|---|
| `operator` | O `sysid` da operadora |
| `operator_name` | O nome da operadora como estava na emissão (cópia congelada na guia) |
| `performed_on` | O dia da consulta (ISO) |
| `kind` | `consultation` ou `sadt` |
| `status` | A situação da guia (`issued`) |
| `amount` | O valor faturado, em centavos |
| `received_amount` | O recebido da operadora registrado no Financeiro por esta app, menos os estornos |
| `glossed_amount` | O glosado pelo demonstrativo mais recente |

Nunca saem o paciente, a carteirinha, o profissional, o procedimento nem o número da guia. Não há `guide_cancelled`: uma guia emitida não se cancela (só a pendente se descarta, e ela nunca foi publicada).

A app consome:

- `med_scheduling.appointment_completed`: sem ator, lê `SchedulingService.appointment_notice` (forma de pagamento, código de faturamento, profissional e carteirinha) e `PatientService.coverage`, cria a guia e a emite com a conta de `FinanceService.create_charge_by_origin`;
- `med_scheduling.appointment_cancelled` (#241): a consulta remarcada para outra agenda leva para a nova a autorização em aberto;
- `med_finance.payment_reversed` (#110): o pagamento que esta app registrou, achado pelo `sysid` entre os recebimentos dela, sai do `received_amount` da guia; um pagamento que não é dela não muda nada.

## Pontos de extensão usados

- **Financeiro:** `register_charge_origin` (com `third_party`), `FinanceService.create_charge`, `create_charge_by_origin`, `charges_by_id`, `register_payment` (sem recibo) e o evento `payment_reversed`.
- **Agenda médica:** o evento `appointment_completed`, `SchedulingService.appointment_notice`, `appointment` e `professional`.
- **Pacientes:** o painel em `med_patients.summary`, `PatientService.coverages`, `coverage`, `summaries` e `setup_flow`, `register_setup_step`, `register_retention_guard`, `register_patient_data_provider`, `clinic_today` e `clinic_timezone`.
- **Agenda médica (#111, #241):** os painéis `med_insurance.eligibility` e `med_insurance.authorization` em `med_scheduling.appointment_panels`, `SchedulingService.my_professional` e o evento `appointment_cancelled`.
- **Núcleo:** os jobs de sistema `med_insurance.check_eligibility`, `call_eligibility`, `request_authorization`, `refresh_authorization` e `call_authorization`, o `OutboundService` (hosts do manifesto, hoje nenhum), o `AppSecretField` da senha, os eventos `med_insurance.guide_issued` e `guide_reconciled`, as numerações `med_insurance.guide` e `med_insurance.batch` e a tabela global `TussProcedure`.
- **Bibliotecas:** a `lxml` do núcleo, para o XSD do TISS (`tiss/validation.py`).

## Histórico de versões

- 0.5.0: o aceite da glosa (#254): `accept_gloss` e, no fim de `ReceiptLine`, com padrão, `glossed`, `written_off`, `acceptable` e `charge_revision`.
- 0.5.0: a autorização prévia (#241): `appointment_authorization`, `request_authorization` e `refresh_authorization`, os endereços da autorização em `configure_webservice` e os campos da autorização na guia.
- 0.4.0: a app nasce, com todos os métodos e eventos acima (#106–#111).

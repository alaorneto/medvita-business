# API de serviço: Interoperabilidade

`applications.med_interop.service_api.InteropService`, no contrato do núcleo: métodos keyword-only com `actor`, DTOs congelados, `expected_revision` nas alterações e `idempotency_key` nas criações. Todos desde a versão 0.4.0. A autorização de cada método está na docstring dele e no resumo de [spec.md](spec.md#contract).

## Serviços

| Método | Para quê |
|---|---|
| `setup(*, actor, writer_group_ids, reader_group_ids, idempotency_key) -> BookInfo` | Cria o livro e o compartilha; a mesma chave devolve o mesmo |
| `book(*, actor) -> BookInfo` | O livro e se o ator o altera |
| `is_set_up(*, actor) -> bool` | Se o livro existe (passo do assistente) |
| `settings(*, actor) -> SettingsInfo \| None` | O estabelecimento na RNDS |
| `configure(*, actor, cnes, requester_id, environment, uf, certificate_id, expected_revision) -> SettingsInfo` | Cria ou altera a configuração (administração); a produção é recusada nesta versão |
| `vaccines(*, actor, active_only) -> tuple[VaccineInfo, ...]` | As vacinas da clínica |
| `add_vaccine(*, actor, name, immunobiological_code, manufacturer_code, idempotency_key) -> VaccineInfo` | Uma vacina nova, com os códigos das tabelas da RNDS |
| `update_vaccine(*, actor, vaccine_id, name, immunobiological_code, manufacturer_code, active, expected_revision) -> VaccineInfo` | Altera uma vacina |
| `patient_records(*, actor, patient_id) -> tuple[RecordInfo, ...]` | As doses do paciente nos arquivos que o ator lê (vai para a trilha) |
| `records(*, actor, statuses, limit) -> tuple[RecordInfo, ...]` | As doses legíveis, por situação (vai para a trilha) |
| `record(*, actor, record_id) -> RecordInfo` | Uma dose (vai para a trilha) |
| `register_dose(*, actor, patient_id, professional_id, vaccine_id, lot, applied_at, dose, route, site, expiry, strategy, group, maternal, leprosy_contact, idempotency_key) -> RecordInfo` | Registra a dose e, completa, enfileira o envio |
| `send(*, actor, record_id, expected_revision) -> RecordInfo` | Envia de novo uma dose a enviar, recusada ou perdida há um dia |
| `export_chart(*, actor, chart_id) -> ChartExport` | O prontuário em FHIR R4 (`Bundle` `collection`), para a portabilidade; vai para a trilha (`export`) |
| `lab_sources(*, actor) -> tuple[LabSourceInfo, ...]` | Os laboratórios que enviam resultados, sem o segredo; alteração do livro e `access.manage` |
| `add_lab_source(*, actor, name, idempotency_key) -> LabSecret` | Cadastra o laboratório com um segredo novo, mostrado só nesta resposta |
| `rotate_lab_secret(*, actor, source_id, expected_revision) -> LabSecret` | Troca o segredo; o anterior deixa de valer |
| `set_lab_source_active(*, actor, source_id, active, expected_revision) -> LabSourceInfo` | Desliga ou religa o laboratório |
| `received_results(*, actor, waiting=True, limit=100) -> tuple[ReceivedResultInfo, ...]` | Os resultados recebidos que o ator lê (ADR 3), a conferir ou decididos |
| `received_result(*, actor, result_id, chart_id=None) -> ReceivedReview` | Um resultado com o prontuário e o marcador certo de cada valor |
| `received_pdf(*, actor, result_id) -> bytes` | O PDF do laboratório, de um resultado a conferir |
| `link_received_result(*, actor, result_id, patient_id, expected_revision) -> ReceivedResultInfo` | Vincula um resultado de paciente não reconhecido; alteração do livro e leitura do paciente |
| `confirm_received_result(*, actor, result_id, markers, chart_id=None, expected_revision) -> ReceivedResultInfo` | Lança no prontuário, como o ator: PDF, rascunho, resultados e confirmação; idempotente |
| `dismiss_received_result(*, actor, result_id, expected_revision) -> ReceivedResultInfo` | Descarta o resultado e apaga o que veio do laboratório |
| `correct(*, actor, record_id, expected_revision, professional_id, vaccine_id, lot, applied_at, dose, route, site, ..., idempotency_key) -> RecordInfo` | Corrige uma dose enviada com um RIA-R que a substitui |

## DTOs

- `BookInfo(sysid, name, writable, revision)`.
- `SettingsInfo(sysid, cnes, requester_id, environment, uf, certificate_id, complete, revision)`: o A1 só pela referência do cofre.
- `VaccineInfo(sysid, name, immunobiological_code, manufacturer_code, active, revision)`.
- `RecordInfo(sysid, patient_id, chart_id, professional_id, vaccine_id, vaccine_name, lot, expiry, dose, route, site, strategy, group, maternal, leprosy_contact, applied_at, status, missing, code, rnds_id, sent_at, environment, attempts, replaces_id, replaced_by_id, revision)`: dado de saúde. `missing` são códigos (`settings`, `certificate`, `patient_document`, `professional_cns`, `vaccine_codes`); `code` é o código da RNDS ou da app. Nunca o CPF ou o CNS.

- `ChartExport(chart_id, filename, content, resource_count)`: o JSON do `Bundle` e o nome do download (o `sysid` do prontuário). Dado de saúde: só para o ator que pediu, nunca guardado nem registrado.

- `LabSourceInfo(sysid, name, key, active, rotated_at, revision)` e `LabSecret(source, secret)`: o segredo só na resposta que o cria ou troca, e vazio quando a mesma chave se repete.
- `ReceivedResultInfo(sysid, source_name, received_at, status, reasons, patient_id, patient_name, birth_date, order_code, chart_id, collected_on, has_pdf, result_count, result_set_id, revision)`: dado de saúde; o CPF nunca sai da app.
- `ReceivedReview(result, chart_id, charts, lines, markers, writable)`, com `ChartChoice(sysid, archive_name)`, `ReceivedLine(index, loinc, name, value, unit, value_text, marker_ref, problem)` e `MarkerChoice(ref, name, unit)`; `problem` é `unknown_marker`, `unit_differs` ou `many_markers`.

## Erros

- `Conflict`: `stale_revision`, `invalid_transition`, `already_set_up`, `settings_exist`, `certificate_unusable`, `production_unavailable`, `vaccine_exists`, `not_sent`, `no_rnds_id`, `correction_pending`, `source_exists`, `not_waiting`, `patient_unknown`, `already_linked`.
- `InvalidInput` com o nome do campo, nunca com o valor.

## Job, eventos e encaixes

- Job `med_interop.send` (sistema), com `{"record_id": "uuid"}`, idempotente pelo `sysid` e pela tentativa.
- Job `med_interop.receive_lab_result` (sistema), com `{"delivery_id": "uuid"}`, do webhook de entrada `med_interop.lab_results`: um resultado por entrega.
- Job periódico `med_interop.expire_lab_results` (diário): expira e apaga o que ninguém decidiu em 30 dias.
- Consome `med_records.lab_order_issued` (`med_interop.on_lab_order_issued`) para o índice dos pedidos.
- Não publica eventos nem oferece registries.
- Encaixes que usa: aba `med_patients.tabs`, `register_patient_data_provider`, `register_setup_step`, `register_status("med_interop.record", ...)`, `register_status("med_interop.received", ...)`, `register_status("med_interop.lab_source", ...)`, `register_inbound_webhook`.

## Histórico de versões

- 0.4.0: primeira versão (#40), com o envio do RIA-R à RNDS na homologação, a correção (`correct`) e as situações `pending`, `sending`, `sent`, `refused` e `replaced`; a exportação do prontuário em FHIR (`export_chart`, #41); os resultados de exame recebidos dos laboratórios (`lab_sources` a `dismiss_received_result`, #42).

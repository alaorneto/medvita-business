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
| `correct(*, actor, record_id, expected_revision, professional_id, vaccine_id, lot, applied_at, dose, route, site, ..., idempotency_key) -> RecordInfo` | Corrige uma dose enviada com um RIA-R que a substitui |

## DTOs

- `BookInfo(sysid, name, writable, revision)`.
- `SettingsInfo(sysid, cnes, requester_id, environment, uf, certificate_id, complete, revision)`: o A1 só pela referência do cofre.
- `VaccineInfo(sysid, name, immunobiological_code, manufacturer_code, active, revision)`.
- `RecordInfo(sysid, patient_id, chart_id, professional_id, vaccine_id, vaccine_name, lot, expiry, dose, route, site, strategy, group, maternal, leprosy_contact, applied_at, status, missing, code, rnds_id, sent_at, environment, attempts, replaces_id, replaced_by_id, revision)`: dado de saúde. `missing` são códigos (`settings`, `certificate`, `patient_document`, `professional_cns`, `vaccine_codes`); `code` é o código da RNDS ou da app. Nunca o CPF ou o CNS.

- `ChartExport(chart_id, filename, content, resource_count)`: o JSON do `Bundle` e o nome do download (o `sysid` do prontuário). Dado de saúde: só para o ator que pediu, nunca guardado nem registrado.

## Erros

- `Conflict`: `stale_revision`, `invalid_transition`, `already_set_up`, `settings_exist`, `certificate_unusable`, `production_unavailable`, `vaccine_exists`, `not_sent`, `no_rnds_id`, `correction_pending`.
- `InvalidInput` com o nome do campo, nunca com o valor.

## Job, eventos e encaixes

- Job `med_interop.send` (sistema), com `{"record_id": "uuid"}`, idempotente pelo `sysid` e pela tentativa.
- Não publica eventos nem oferece registries.
- Encaixes que usa: aba `med_patients.tabs`, `register_patient_data_provider`, `register_setup_step`, `register_status("med_interop.record", ...)`.

## Histórico de versões

- 0.4.0: primeira versão (#40), com o envio do RIA-R à RNDS na homologação, a correção (`correct`) e as situações `pending`, `sending`, `sent`, `refused` e `replaced`; a exportação do prontuário em FHIR (`export_chart`, #41).

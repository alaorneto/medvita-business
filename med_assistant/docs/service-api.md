# API de serviço: Assistente

`applications.med_assistant.service_api.AssistantService`, no contrato do núcleo:

- os métodos são keyword-only, com `actor`;
- os DTOs são congelados;
- as alterações levam `expected_revision`;
- as criações levam `idempotency_key`.

A autorização de cada método está na docstring dele. Todos são `since="0.4.0"`.

## Serviços

| Método | Para quê |
|---|---|
| `setup(*, actor, technical_director_name, technical_director_council, accepted, idempotency_key) -> AssistantInfo` | Cria o assistente com o termo aceito e o dá ao grupo dos médicos; a mesma chave devolve o mesmo |
| `accept_terms(*, actor, technical_director_name, technical_director_council, accepted, expected_revision) -> AssistantInfo` | Aceita o termo de novo (versão nova ou outro diretor técnico) |
| `assistant(*, actor)` / `is_set_up(*, actor)` | O assistente e o aceite; se ele existe com o termo atual (passo do assistente) |
| `encounter_panel(*, actor, patient_id, chart_id, encounter_id) -> EncounterPanel` | No rascunho do ator: se grava (termo, consentimento, restrição) e as gravações dele |
| `record(*, actor, patient_id, chart_id, encounter_id, filename, stream, idempotency_key) -> RecordingInfo` | Guarda o áudio gravado e enfileira a transcrição |
| `recording(*, actor, recording_id)` / `recordings(*, actor)` | Uma gravação do ator, com os rascunhos; as últimas, sem texto |
| `accept_draft(*, actor, draft_id, text, expected_revision) -> DraftInfo` | Leva o rascunho, como o médico o editou, ao atendimento, com a linha do apoio da IA |
| `discard_draft(*, actor, draft_id, expected_revision) -> DraftInfo` | Descarta o rascunho |
| `request_summary(*, actor, patient_id, idempotency_key) -> SummaryInfo` | Lê o prontuário como o ator (na trilha) e enfileira o resumo |
| `summary(*, actor, summary_id)` / `summaries(*, actor)` | A situação de um resumo do ator, sem o texto; os últimos |
| `show_summary(*, actor, summary_id) -> SummaryInfo` | O texto do resumo, uma vez; depois ele é apagado |

## DTOs

Os DTOs são congelados, com as datas em UTC:

- `AssistantInfo`: o aceite do termo (versão, `current`, classe de risco, diretor técnico, quem e quando), se o ator o altera e se administra o acesso;
- `EncounterPanel`: `terms_current`, `consent`, `restricted`, `can_record` e as gravações do ator no atendimento;
- `RecordingInfo`: a gravação sem a transcrição, com os rascunhos e `working`;
- `DraftInfo`: o campo de destino, o rascunho e a fonte (vazios depois da decisão) e a situação;
- `SummaryInfo`: a situação e quantos atendimentos foram lidos. O `text` só vem na resposta de `show_summary`.

## Pontos de extensão usados

- **Medvita Core:**
  - `RecordsService.encounter`, `charts_for_patient`, `chart_summary`, `encounter_timeline`, `save_section` e `record_read`;
  - `PatientService.header`, `has_consent`, `consents` e `setup_flow`;
  - `register_consent_purpose`, `register_section_type` e `register_setup_step`;
  - o encaixe `med_records.encounter_draft_actions`.
- **Núcleo:**
  - `FileService.attach`, `content` (alaorneto/skeleton#1469) e `remove`;
  - `OutboundService` (corpo de até 16 MiB, alaorneto/skeleton#1469);
  - `AppSecretService`, `JobService` e os jobs periódicos;
  - `BillingService.record_usage` e `void_usage`, e `register_usage_meter`;
  - `AccessService` e `operation_status`.

A app não publica eventos nem oferece registries.

## Histórico de versões

- 0.4.0: primeira versão (epic #50).

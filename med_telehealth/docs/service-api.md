# API de serviço: Telemedicina

`applications.med_telehealth.service_api.TelehealthService`, no contrato do núcleo:

- os métodos são keyword-only, com `actor`;
- os DTOs são congelados;
- as alterações levam `expected_revision`;
- as criações levam `idempotency_key`.

A autorização de cada método está na docstring dele.

## Serviços

| Método | Para quê |
|---|---|
| `setup(*, actor, writer_group_ids, reader_group_ids, idempotency_key) -> TelehealthInfo` | Cria a teleconsulta da organização e a dá aos grupos; a mesma chave devolve a mesma |
| `telehealth(*, actor)` / `is_set_up(*, actor)` | A teleconsulta e se o ator a altera; se ela existe (passo do assistente) |
| `set_link_sending(*, actor, enabled, expected_revision)` | Liga ou desliga o envio do link ao paciente |
| `rooms(*, actor, start, end) -> tuple[RoomInfo, ...]` | As salas das consultas do período, das agendas que o ator lê |
| `room(*, actor, appointment_id) -> RoomInfo` | A sala de uma consulta |
| `can_enter(*, actor, appointment_id) -> bool` | Se o ator entra agora: o profissional da agenda, dentro da janela |
| `attends(*, actor, appointment_id) -> bool` | Se o ator é o profissional da agenda da consulta, a qualquer hora (0.6.0, #230) |
| `enter(*, actor, appointment_id) -> IssuedRoomLink` | O link de 5 minutos que leva o profissional à sala |
| `patient_link(*, actor, appointment_id) -> IssuedRoomLink` | Um link novo do paciente, para a clínica entregar; o anterior para |
| `record(*, actor, appointment_id) -> RoomInfo` | Escreve a seção da teleconsulta no rascunho do profissional |
| `documents(*, actor, appointment_id) -> tuple[DocumentOption, ...]` | Os documentos do paciente emitidos desde a abertura da sala |
| `send_document(*, actor, appointment_id, document_id) -> SentDocumentInfo` | Envia um deles ao paciente |
| `portal_rooms(*, actor) -> tuple[PortalRoom, ...]` | No portal: as teleconsultas não terminadas dos pacientes por quem a pessoa age (escopo `act`, #227) |
| `portal_enter(*, actor, appointment_id) -> IssuedRoomLink` | No portal: o link de 30 minutos para a página da sala |

## DTOs

Os DTOs são congelados, com as datas em UTC:

- `TelehealthInfo`: a teleconsulta, se o ator a altera, e o envio do link;
- `RoomInfo`: a sala sem o nome no provedor, com `opens_at`, `closes_at` e `is_open`;
- `IssuedRoomLink`: o endereço e a validade. A `url` só existe na resposta;
- `DocumentOption`: um documento do paciente, se é receita, e o último envio;
- `SentDocumentInfo`: se foi enviado e por qual canal, ou o motivo e o link para entregar;
- `PortalRoom`: uma teleconsulta no portal, com o profissional e se já se entra.

## Pontos de extensão usados

- **Medvita Core:**
  - os eventos `med_scheduling.appointment_booked`, `_rescheduled`, `_confirmed`, `_cancelled` e `_modality_changed`;
  - `SchedulingService.appointment`, `appointment_notice`, `schedule`, `schedules`, `my_professional`, `check_in_by_patient` e `portal_appointments`;
  - `RecordsService.appointment_drafts`, `charts_for_patient`, `start_encounter`, `encounter`, `allergies`, `save_section`, `documents`, `document_pdfs` e `issue_document_pdf`;
  - `PatientService.header`, `summaries`, `contact_for`, `send_notice`, `grant_consent_by_patient` e `setup_flow`;
  - `register_consent_purpose`, `register_section_type`, `register_document_note` (alaorneto/medvita-core#445), `register_setup_step`;
  - os encaixes `med_scheduling.tabs`, `med_scheduling.appointment_actions` e `med_portal.home_tasks`.
- **Núcleo:** `PublicLinkService` (inclusive no portal, alaorneto/skeleton#1457), `AppSecretService`, `register_consumer`, os jobs periódicos e `AccessService`.
- **Prescrição**, pelo registro de serviços: `prescription_for_document` e `share_prescription`.

A app não publica eventos nem oferece registries.

## Histórico de versões

- 0.4.0: primeira versão (epic #17).
- 0.6.0: `portal_rooms` só para quem age pelo paciente (escopo `act`), nunca o acompanhante (#227). `attends`; a aba "Teleconsultas" da Agenda, no lugar da entrada do menu; as ações da consulta levam à página da sala, em vez de abrir o vídeo na mesma janela (#230).

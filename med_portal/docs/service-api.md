# API de serviço: Portal do paciente

`applications.med_portal.service_api.PortalService`, no contrato do núcleo: métodos keyword-only com `actor`, DTOs congelados, `expected_revision` nas alterações e `idempotency_key` no `setup` e no `invite`. A autorização de cada método está na docstring dele e no resumo de [spec.md](spec.md#contract).

## Serviços

| Método | Para quê |
|---|---|
| `setup(*, actor, writer_group_ids, reader_group_ids, idempotency_key) -> PortalInfo` | Cria o portal e o compartilha; a mesma chave devolve o mesmo |
| `portal(*, actor) -> PortalInfo` | O portal e se o ator o altera |
| `is_set_up(*, actor) -> bool` | Se o portal existe (passo do assistente) |
| `links_for_patient(*, actor, patient_id) -> tuple[LinkInfo, ...]` | As ligações de um paciente (painel) |
| `invite(*, actor, patient_id, recipient, idempotency_key, scopes=()) -> LinkInfo` | Convida o paciente (`"patient"`), um representante legal ou um acompanhante (o `sysid` do responsável) pelo e-mail do cadastro; o acompanhante pede `scopes` de `COMPANION_SCOPES` e paciente maior de idade (#193) |
| `revoke(*, actor, link_id, expected_revision) -> LinkInfo` | Revoga a ligação, o convite aberto e, sem outra ligação ativa, o acesso |
| `my_patients(*, actor) -> tuple[PortalPatient, ...]` | No portal (`allow_external`): os pacientes da pessoa, com os escopos de cada um |
| `portal_companions(*, actor) -> tuple[LinkInfo, ...]` | No portal (`allow_external`): os acompanhantes dos pacientes por quem a pessoa age (escopo `act`), convidados ou com acesso (#193) |
| `revoke_companion(*, actor, link_id) -> LinkInfo` | No portal (`allow_external`): o paciente, ou o representante, retira o acompanhante; `not_live` para ligação já revogada (#193) |
| `terms(*, actor) -> tuple[TermInfo, ...]` | Os termos do portal, com o texto da versão atual (#132) |
| `create_term(*, actor, purpose, title, body, idempotency_key) -> TermInfo` | Um termo para uma finalidade de consentimento; um por finalidade (`term_exists`) |
| `publish_term_version(*, actor, term_id, title, body, expected_revision) -> TermInfo` | Versão nova do texto; o mesmo texto não muda a versão |
| `set_term_active(*, actor, term_id, is_active, expected_revision) -> TermInfo` | Desativa ou reativa o termo |
| `terms_to_accept(*, actor) -> tuple[PendingTerm, ...]` | No portal (`allow_external`): os termos ativos que cada paciente da pessoa não aceitou na versão atual |
| `accept_term(*, actor, term_id, patient_id, version) -> TermAcceptance` | No portal (`allow_external`): aceita a versão lida; grava a evidência e o consentimento; versão mudada é `term_changed` |

## DTOs

`PortalInfo`, `LinkInfo`, `PortalPatient`, `TermInfo`, `PendingTerm` e `TermAcceptance`, congelados, com datas em UTC.

- `LinkInfo.recipient_name` é o nome do cadastro para a página da clínica, e `expired` diz se o convite passou da validade.
- `LinkInfo.scopes`, `authorized_at` e `revoked_in_portal` são do acompanhante (#193): o que ele vê, quando a clínica registrou a autorização do paciente e se foi o paciente quem o retirou.
- `PortalPatient` traz só código, nome de exibição, data de nascimento e `scopes`, os escopos do portal do Medvita Core que a pessoa tem para o paciente: todos para o paciente e o representante, a escolha do paciente para o acompanhante.
- Nenhum DTO traz e-mail.

## Pontos de extensão usados

- **Núcleo:**
  - `ExternalAccessService`: `invite`, `revoke_invitation`, `access_for` e `revoke`, como a própria app;
  - `register_external_admission("med_portal")`;
  - `runtime.portal_urls`;
  - `ExternalAccessService.portal_url` (Skeleton 0.35), o endereço do portal no aviso de novidade (#194).
- **Registries de `med_patients`:**
  - `register_portal_patients("med_portal.links")`;
  - `register_setup_step("med_portal.portal", order 49)`.
- **Encaixe:** `med_patients.summary` (`med_portal.access_panel`).
- **Consentimento:** `PatientService.consent_purposes` e, no portal, `grant_consent_in_portal` (#132).
- **Avisos (#194):** consumidores de `med_finance.receipt_issued` (`med_portal.notice_receipt`, com `FinanceService.receipt_notice`) e de `med_records.document_issued` (`med_portal.notice_document`); `PatientService.send_notice`, em `system_context`.
- **Escopos do portal (Medvita Core 0.24):** o resolver devolve o par (paciente, escopos) para o acompanhante (#193); as leituras daqui pedem o escopo `act`.
- **Medvita Core no portal (`allow_external`):** `SchedulingService.public_schedules`, `public_slots` e `book_external` (#46); `FinanceService.portal_receipts` e `portal_receipt` (#48); `RecordsService.portal_documents` e `portal_document_url` (#198, Medvita Core 0.24); `clinic_timezone` dá as horas no relógio da clínica.

## Encaixe oferecido

| Encaixe | Tipo | Audiência | Sujeito | Limite | Onde aparece |
|---|---|---|---|---|---|
| `med_portal.home_panels` | `panel` | `external` | `organization_id` | 8 | Página inicial do portal, depois dos pacientes, só para quem tem paciente ligado |

Uma app preenche o encaixe pelo nome, sem importar o Portal nem declará-lo em `dependencies` (`contribute(SlotContribution(slot="med_portal.home_panels", ...))`). O `context(*, request, actor, organization_id)` roda no contexto externo e lê só pelo serviço da própria app, com métodos `allow_external` autorizados pela ligação do portal (`PatientService.portal_patients`). `None` esconde o painel. O próprio Portal contribui "Termos para aceitar" (`med_portal.terms`, #132), e a Pré-consulta, "Pré-consultas pendentes" (`med_intake.pending`, #47).

A app ainda não publica eventos nem oferece registries.

## Histórico de versões

- 0.4.0: primeira versão (epic #44): convite e ligação (#45), marcação online (#46), o encaixe `med_portal.home_panels` (#47), a segunda via dos recibos (#48) e os termos aceitos no portal (#132), o acompanhante autorizado (#193) e o aviso de novidade no canal preferido (#194).

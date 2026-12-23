# API de serviço: Pré-consulta

`applications.med_intake.service_api.IntakeService`, no contrato do núcleo: métodos keyword-only com `actor`, DTOs congelados, `idempotency_key` nas criações e `expected_revision` nas mudanças. A autorização de cada método está na docstring dele e no resumo de [spec.md](spec.md#contract).

## Serviços

| Método | Para quê |
|---|---|
| `setup(*, actor, reader_group_ids, idempotency_key) -> CenterInfo` | Cria a central e a "Anamnese geral" publicada e a compartilha; a mesma chave devolve a mesma |
| `center(*, actor) -> CenterInfo` | A central e se o ator a altera |
| `is_set_up(*, actor) -> bool` | Se a central existe (passo do assistente) |
| `forms(*, actor, active_only) -> tuple[FormInfo, ...]` | Os formulários, por nome |
| `form(*, actor, form_id) -> FormDetail` | Um formulário com o rascunho por seção e as versões, a mais recente primeiro |
| `form_version(*, actor, version_id) -> VersionDetail` | Uma versão publicada, como foi publicada |
| `create_form(*, actor, name, description, idempotency_key) -> FormInfo` | Formulário novo, com o rascunho vazio; só quem altera a central |
| `rename_form(*, actor, form_id, name, description, expected_revision) -> FormInfo` | Muda o nome e a descrição |
| `set_form_active(*, actor, form_id, is_active, expected_revision) -> FormInfo` | Desativa (sem apagar) ou reativa |
| `publish_form(*, actor, form_id, expected_revision) -> VersionInfo` | Congela o rascunho na versão seguinte; recusa sem mudança (`nothing_to_publish`) |
| `add_section(*, actor, form_id, title, expected_revision) -> FormInfo` | Seção nova no fim do rascunho |
| `add_block(*, actor, form_id, block, expected_revision) -> FormInfo` | Bloco pronto (`contact`, `coverage`, `allergies`, `medications`), um de cada |
| `edit_section(*, actor, form_id, section_key, title, expected_revision) -> FormInfo` | Muda o título de uma seção |
| `remove_section(*, actor, form_id, section_key, expected_revision) -> FormInfo` | Tira a seção do rascunho; recusa enquanto outra pergunta depende de uma dela |
| `move_section(*, actor, form_id, section_key, offset, expected_revision) -> FormInfo` | Sobe (`-1`) ou desce (`1`) a seção |
| `add_question(*, actor, form_id, section_key, question, expected_revision) -> FormInfo` | Pergunta nova (`QuestionInput`) no fim de uma seção que não é bloco |
| `edit_question(*, actor, form_id, question_key, question, expected_revision) -> FormInfo` | Muda uma pergunta que não é de bloco |
| `remove_question(*, actor, form_id, question_key, expected_revision) -> FormInfo` | Tira a pergunta; recusa enquanto outra depende dela |
| `move_question(*, actor, form_id, question_key, offset, expected_revision) -> FormInfo` | Sobe ou desce a pergunta na seção |
| `appointment_type_forms(*, actor) -> tuple[TypeFormInfo, ...]` | O formulário de cada tipo de consulta |
| `link_appointment_type(*, actor, appointment_type_id, form_id, days_before, idempotency_key) -> TypeFormInfo` | Liga um tipo de consulta a um formulário ativo e publicado, de 1 a 30 dias antes; um por tipo (`type_linked`) |
| `update_appointment_type_form(*, actor, link_id, form_id, days_before, is_active, expected_revision) -> TypeFormInfo` | Troca o formulário ou os dias, ou desliga o envio do tipo |
| `sendable_forms(*, actor) -> tuple[FormInfo, ...]` | Os formulários ativos e publicados, que um pedido pode usar (#173) |
| `appointment_requests(*, actor, appointment_id) -> tuple[RequestInfo, ...]` | Os pedidos de uma consulta, o mais antigo primeiro |
| `patient_requests(*, actor, patient_id) -> tuple[RequestInfo, ...]` | Os pedidos de um paciente, o mais novo primeiro |
| `request_form(*, actor, appointment_id, form_id, idempotency_key) -> IssuedRequest` | Pede o formulário ao paciente da consulta e devolve o link, só aqui |
| `resend(*, actor, request_id, expected_revision) -> IssuedRequest` | Novo link para um pedido aberto: desativa o anterior, reabre o bloqueado e zera as tentativas |
| `portal_requests(*, actor) -> tuple[PortalIntake, ...]` | No portal (`allow_external`, #47): os pedidos pendentes dos pacientes da pessoa, antes do prazo e de consulta ainda por acontecer, o prazo mais perto primeiro, até 20 |
| `submit_in_portal(*, actor, request_id) -> PortalSubmission` | No portal (`allow_external`, #47): envia as respostas de um pedido da lista; sela como pelo link, ou devolve a seção com resposta obrigatória faltando |

Os erros de campo vêm em `InvalidInput` com o nome do campo da tela: `name`, `description`, `title`, `block`, `section`, `question`, `type`, `label`, `help`, `unit`, `min_value`, `max_value`, `choices`, `condition`, `appointment_type_id`, `form_id`, `days_before`. Os conflitos são `stale_revision`, `form_exists`, `nothing_to_publish`, `type_linked`, `already_set_up` e, nos pedidos, `request_exists`, `request_closed`, `appointment_closed`, `no_birth_date` e `patient_unavailable`.

## DTOs

`CenterInfo`, `FormInfo` (com o número da última versão, 0 antes da primeira, se o rascunho mudou desde ela e quantas perguntas tem), `FormDetail` (o formulário, as seções do rascunho, as versões e se o ator altera), `VersionInfo`, `VersionDetail`, `SectionInfo` (com o código do bloco pronto, vazio numa seção livre), `QuestionInfo` (o tipo, o texto, a ajuda, se é obrigatória, unidade e limites, opções, a condição, o destino do bloco e se é fixa), `TypeFormInfo` e a entrada `QuestionInput`, congelados, com datas em UTC. Nenhum traz dado de paciente.

`RequestInfo` (#173): a consulta, o paciente e o formulário pelo `sysid`, o nome e o número da versão, a situação (`expired` para o pedido aberto depois do prazo), o prazo, as tentativas erradas, quantos links saíram e as datas; nunca a resposta, o rascunho ou a data de nascimento. `IssuedRequest`: o pedido, o link (fora do `repr`) e até quando o núcleo o aceita.

`PortalIntake` (#47): o pedido, o paciente (`sysid` e nome de exibição), o nome do formulário, o início e o profissional da consulta, o prazo e se a resposta já começou; nunca a resposta. `PortalSubmission`: se a resposta foi selada e, se não, a seção que falta. As etapas da resposta no portal são a página da própria app (`portal.answer`, autorizada como `portal_requests`); só o envio passa pelo serviço.

## Pontos de extensão usados

- **Medvita Core:**
  - `SchedulingService.appointment_types` (o tipo de consulta de cada vínculo), `appointment` (a consulta do pedido, lida pelo ator), `appointment_notice` (a clínica, a data e a situação na página pública e nos consumidores, sem ator) e `portal_appointments` (a consulta dos pedidos no portal, #47);
  - `PatientService.summary` (a data de nascimento, lida pelo ator que pede) e `portal_patients` (os pacientes da pessoa no portal);
  - `clinic_timezone` (a data e a hora da consulta na página do portal);
  - eventos `med_scheduling.appointment_cancelled` e `appointment_rescheduled` (consumidores `med_intake.cancel_on_cancelled` e `med_intake.deadline_on_rescheduled`);
  - o próprio `med_intake.form_answered` (consumidor `med_intake.revoke_on_answered`: revoga o link do pedido respondido no portal, onde a página não enfileira job);
  - encaixes `med_scheduling.appointment_actions` ("Enviar pré-consulta", `med_intake.send`), `med_scheduling.appointment_panels` ("Pré-consulta", `med_intake.requests`) e `med_scheduling.turn_highlights` ("Pré-consulta", `med_intake.turn_answered`, ordem 30: quando a resposta chegou, só para quem lê o prontuário e nunca uma resposta).
- **Núcleo:**
  - `AccessService` (`capabilities` e `grant_record_access` no `setup`);
  - `PublicLinkService` (escopo `answer`, `register_public_link("med_intake.answer")`), `EventService` e `JobService` (o job `med_intake.revoke_link`, que desativa o link depois de uma resposta ou de um bloqueio: a página não desativa o próprio link enquanto o núcleo conta o uso dele);
  - `register_status("med_intake.request")`, `"med_intake.form"` e `"med_intake.item"`;
  - `runtime.portal_urls` (a página da resposta no portal, `/portal/<organização>/apps/med_intake/<pedido>/`).
- **Encaixe do Portal do paciente:** `med_portal.home_tasks` ("Responder a pré-consulta", `med_intake.pending`), pelo nome, sem depender do Portal.
- **Registries de `med_patients`:** `register_setup_step("med_intake.center", order 70)`, `register_timeline_provider("med_intake.requests")` e `register_patient_data_provider("med_intake.requests")`.

**Evento publicado:** `med_intake.form_answered` (tabela `med_intake.intakerequest`, campos `appointment` e `patient`, os `sysid`).

## Histórico de versões

- 0.1.0: primeira versão (epic #170).
- 0.4.0: a pré-consulta no portal do paciente (#47): `portal_requests`, `submit_in_portal`, `PortalIntake` e `PortalSubmission`, a página da resposta no portal e o consumidor `med_intake.revoke_on_answered`.
- 0.6.0:
  - `PortalIntake.appointment_id`, e a pendência em "O que falta fazer" da página inicial do portal (#227);
  - `patient_answers` (`PatientAnswers`, `AnswerHeader`) e `include_item`; `ClinicalReview.sections` (`ClinicalSection`) e `appointment_at`, `ClinicalItem.kind`; em `PendingReview`, a consulta, o código e o paciente; em `RegistrationReview`, o paciente, a idade, o formulário e a consulta, todos no fim e com padrão; `pending` passa a ordenar pela consulta; o destaque `med_intake.turn_answered` (#229).

## Revisão das respostas

Todos os métodos recebem `actor` por nome. As consultas exigem leitura da central na organização atual.

| Método | Resultado e autorização |
|---|---|
| `pending(patient_id=None)` | Pedidos com dados de cadastro pendentes para quem pode alterar o cadastro, a consulta mais próxima primeiro e as passadas no fim, até 200. |
| `registration(request_id)` | `RegistrationReview` com campos de cadastro, revisão do paciente e identificador de versão do convênio. |
| `review_registration(request_id, expected_revision, coverage_token, selected)` | Aplica os códigos escolhidos pelo serviço de Pacientes. Tupla vazia dispensa. Recusa revisão antiga, restrição e anonimização. |
| `clinical_answers(patient_id, encounter_id=None)` | Respostas clínicas de quem lê o prontuário, com `record_read` por resposta. Se informado, o atendimento precisa ser rascunho próprio do paciente. |
| `patient_answers(patient_id, request_id=None, encounter_id=None)` | `PatientAnswers` de quem lê o prontuário: uma resposta completa (a mais recente ou a pedida), com `record_read` só dela, as outras só pelo nome e pela data, e o rascunho próprio do paciente, se houver. |
| `include_item(patient_id, request_id, key)` | Leva uma alergia ou um medicamento informado para a lista do prontuário, uma vez, de quem altera o arquivo clínico. |
| `import_answer(encounter_id, request_id, selected=())` | Grava a seção `med_intake.answers` uma vez por rascunho e resposta. A tupla indica as chaves dos itens aceitos nas listas clínicas. |

A guarda da resposta e das revisões usa `med_intake.answers` em `register_retention_guard`. A automação consome marcação e remarcação e usa os jobs `med_intake.scan` (ator) e `med_intake.deliver` (sistema). O registro público de serviços permite descobrir Mensagens quando ativa. A declaração `IntakeService.link_messages` oferece o tipo `med_intake.invitation`.

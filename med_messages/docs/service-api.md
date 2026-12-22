# API de serviço: Mensagens

`applications.med_messages.service_api.MessagesService`, no contrato do núcleo: métodos keyword-only com `actor`, DTOs congelados e `idempotency_key` no `setup` e na fila. A autorização de cada método está na docstring dele e no resumo de [spec.md](spec.md#contract).

## Serviços

| Método | Para quê |
|---|---|
| `setup(*, actor, reader_group_ids, idempotency_key) -> CenterInfo` | Cria a central e a compartilha; a mesma chave devolve a mesma |
| `center(*, actor) -> CenterInfo` | A central e se o ator a altera |
| `is_set_up(*, actor) -> bool` | Se a central existe (a tela de configuração) |
| `queue(*, actor, patient_id, kind, idempotency_key, subject_id) -> MessageInfo` | Grava a mensagem, na fila ou "não enviada", pela decisão do Medvita Core; só sistema |
| `recheck(*, actor, message_id) -> MessageInfo` | Decide de novo uma mensagem na fila, logo antes do envio; só sistema |
| `patient_messages(*, actor, patient_id) -> tuple[MessageInfo, ...]` | As últimas 100 mensagens do paciente, para a aba |
| `connect_whatsapp(*, actor, phone_number_id, business_account_id, expected_revision) -> CenterInfo` | Grava os identificadores do número da clínica na Meta; vazios desligam o WhatsApp; desde 0.6.0 pede também a conferência do token |
| `check_whatsapp(*, actor) -> None` | Pede ao job `med_messages.check_whatsapp` que confira se o token está gravado; só quem altera a central (desde 0.6.0, #228) |
| `templates(*, actor) -> tuple[TemplateInfo, ...]` | Os modelos da central |
| `create_template(*, actor, kind, name, body, whatsapp_template, idempotency_key) -> TemplateInfo` | Novo modelo; recusa marcador fora da lista |
| `update_template(*, actor, template_id, name, body, whatsapp_template, expected_revision) -> TemplateInfo` | Altera um modelo |
| `reminder_rules(*, actor) -> tuple[ReminderRuleInfo, ...]` | As regras de lembrete de todas as agendas |
| `add_reminder_rule(*, actor, schedule_id, hours_before, template_id, idempotency_key) -> ReminderRuleInfo` | Lembrete de uma agenda, de 1 a 168 horas antes |
| `set_reminder_rule(*, actor, rule_id, is_active, template_id, expected_revision) -> ReminderRuleInfo` | Liga, desliga ou troca o modelo de uma regra |
| `survey_rules(*, actor) -> tuple[SurveyRuleInfo, ...]` | A pesquisa de satisfação de cada agenda que tem |
| `add_survey_rule(*, actor, schedule_id, hours_after, template_id, idempotency_key) -> SurveyRuleInfo` | Liga a pesquisa numa agenda, de 1 a 72 horas depois da consulta |
| `set_survey_rule(*, actor, rule_id, is_active, expected_revision) -> SurveyRuleInfo` | Liga ou desliga a pesquisa de uma agenda |
| `survey_report(*, actor, date_from, date_to) -> tuple[SurveyReportRow, ...]` | NPS, média e comentários por profissional no período; só quem altera a central |
| `month_usage(*, actor, month) -> tuple[UsageRow, ...]` | As mensagens enviadas no mês por canal e categoria, com entregues, lidas, falhas e o custo estimado do WhatsApp; só quem altera a central |
| `appointment_messages(*, actor, appointment_id) -> tuple[MessageInfo, ...]` | As mensagens de uma consulta, para o painel; leitura da central e da consulta |
| `reminder_states(*, actor, appointment_ids) -> tuple[MessageState, ...]` | O lembrete do horário atual de até 200 consultas, para as listas da agenda; leitura da central e de cada consulta (desde 0.6.0) |
| `offer_states(*, actor, entry_ids) -> tuple[MessageState, ...]` | A última oferta de horário ainda por vir a até 200 entradas da lista de espera; leitura da central e do cadastro do paciente (desde 0.6.0) |
| `campaigns(*, actor) -> tuple[CampaignInfo, ...]` | As campanhas, a de envio mais recente primeiro, com as mensagens contadas por situação; só quem altera a central (#129) |
| `schedule_campaign(*, actor, name, segment, template_id, send_at, idempotency_key, inactive_months) -> CampaignInfo` | Agenda uma campanha a um segmento pronto; só quem altera a central |
| `cancel_campaign(*, actor, campaign_id, expected_revision) -> CampaignInfo` | Cancela a campanha e o que dela está na fila |

## Conversas (desde 0.4.0)

`applications.med_messages.service_api.InboxService`: a caixa de conversas do WhatsApp (#125–#127). Quem altera a caixa (a recepção e a administração da clínica) lê e responde todas; desde 0.6.0 (#228), o profissional lê e responde só as encaminhadas a ele. Os outros recebem `NotFound`.

| Método | Para quê |
|---|---|
| `setup(*, actor, writer_group_ids, idempotency_key) -> InboxInfo` | Cria a caixa e a compartilha com os grupos que respondem; a mesma chave devolve a mesma |
| `inbox(*, actor) -> InboxInfo` / `is_set_up(*, actor) -> bool` | A caixa, e se ela existe (a tela de configuração) |
| `configure(*, actor, booking_assistant, reopen_template, expected_revision) -> InboxInfo` | Liga o assistente de marcação e nomeia o modelo de retomada; só a administração |
| `conversations(*, actor, status="open", mine=False, unassigned=False) -> tuple[ConversationInfo, ...]` | As conversas abertas ou resolvidas, quem espera há mais tempo primeiro; `mine` só as do ator; `unassigned` (desde 0.6.0) só as sem responsável |
| `waiting_count(*, actor) -> int` | Quantos pacientes esperam resposta do ator: a caixa inteira ou só as encaminhadas a ele (desde 0.6.0) |
| `can_receive(*, actor) -> bool` | Se uma conversa pode ser encaminhada ao ator (desde 0.6.0) |
| `forwarded(*, actor, status="waiting") -> tuple[ConversationInfo, ...]` | As conversas encaminhadas ao ator: `waiting`, `answered`, `resolved` ou `all` (desde 0.6.0) |
| `forward_targets(*, actor, conversation_id) -> tuple[ForwardTarget, ...]` | Os profissionais da agenda ligados a uma pessoa, primeiro quem atendeu o paciente (desde 0.6.0) |
| `forward(*, actor, conversation_id, to_user_id, expected_revision, note="") -> ConversationInfo` | Encaminha a um profissional, que é avisado, ou devolve à recepção com `to_user_id=None`; `Conflict` `conversation_resolved`, `not_forwarded` ou `stale_revision` (desde 0.6.0) |
| `forwards(*, actor, conversation_id) -> tuple[ConversationForwardInfo, ...]` | Por quem a conversa passou, com os recados internos (desde 0.6.0) |
| `conversation(*, actor, conversation_id) -> ConversationInfo` / `thread(...) -> tuple[ConversationMessageInfo, ...]` | Uma conversa e as mensagens dela, na ordem em que chegaram |
| `mark_read(*, actor, conversation_id) -> ConversationInfo` | Zera as não lidas |
| `patient_conversations(*, actor, patient_id) -> tuple[ConversationInfo, ...]` | As conversas de um paciente |
| `reply(*, actor, conversation_id, text, idempotency_key) -> ConversationMessageInfo` | Responde com texto livre dentro da janela de 24 horas; fora dela `Conflict("outside_window")`; quem responde assume a conversa sem responsável |
| `reopen(*, actor, conversation_id, idempotency_key) -> ConversationMessageInfo` | Envia o modelo de retomada fora da janela; `Conflict` `no_template`, `window_open` ou `quota_exceeded` |
| `take` / `release(*, actor, conversation_id, expected_revision) -> ConversationInfo` | Assume a conversa ou a devolve sem responsável |
| `set_status(*, actor, conversation_id, status, expected_revision) -> ConversationInfo` | Resolve (sem responsável) ou reabre |
| `quick_replies(*, actor, active_only=True)`, `add_quick_reply(*, actor, title, text, idempotency_key)`, `set_quick_reply(*, actor, reply_id, is_active, expected_revision)` | As respostas prontas; título repetido é `Conflict("duplicate_title")` |

`InboxInfo`, `ConversationInfo` (com `window_open`, `handed_off` e o paciente reconhecido; desde 0.6.0, `waiting_since`, a hora da mensagem mais antiga sem resposta, `last`, a última mensagem nas listas, e `can_reopen`, só em `conversation`), `ConversationForwardInfo` e `ForwardTarget` (desde 0.6.0), `ConversationMessageInfo` (direção, tipo, texto, situação no provedor e autor; desde 0.4.0, #211, `media_status` com o que houve com o arquivo que o paciente mandou e `attachment_id`, o anexo guardado, que se abre pelo `FileService.download_url` do núcleo com a leitura da caixa) e `QuickReplyInfo`, congelados, com datas em UTC.

## DTOs

`CenterInfo`, `CampaignInfo` (sem paciente: só as mensagens contadas por situação), `MessageInfo`, `MessageState` (desde 0.6.0: a linha, a situação, o motivo, a resposta e a hora do envio, sem paciente), `TemplateInfo`, `ReminderRuleInfo`, `SurveyRuleInfo`, `SurveyReportRow` (média em `Decimal`, sem o paciente) e `UsageRow` (custo em `Decimal`, `None` fora do WhatsApp), congelados, com datas em UTC. `MessageInfo` traz o tipo, a finalidade, o canal, a situação, o motivo em código e, no lembrete, a hora de saída, a de envio e a resposta do paciente pelo link (`answer`: `confirmed`, `cancelled`, `rescheduled` (desde 0.6.0), `accepted`, `declined`, `answered` ou `unsubscribed`, e `answered_at`) e o que o provedor disse (`delivered_at`, `read_at`); nunca o contato, o texto nem o token do link. `CenterInfo` traz os identificadores da Meta e, desde 0.6.0, `whatsapp_token_state` (`stored`, `missing` ou vazio, ainda não conferido), nunca o token.

## Pontos de extensão usados

- **Medvita Core:** `PatientService.contact_for` (finalidades `med_patients.contact` e, nas campanhas, `med_messages.marketing`), `register_consent_purpose`, `birthday_patients` e `revoke_consent_by_patient` (#129), `SchedulingService.inactive_patients` e `practice` (#129), `PatientService.recognize_phone` (#125), `SchedulingService.public_schedules`, `public_slots`, `book_by_patient`, `patient_appointments` e `reschedule_by_patient` (o assistente, #127, e a página do link, #228), `PatientService.header`, `SchedulingService.appointment_notice`, `schedule`, `confirm_by_patient`, `cancel_by_patient`, `waitlist_offer_candidates`, `book_from_waitlist_by_patient`, `return_notice` (#128) e `appointment` (o painel da consulta); os eventos `med_scheduling.appointment_booked`, `appointment_rescheduled`, `appointment_cancelled`, `appointment_completed` e `return_requested` (#128).
- **Núcleo:** `PublicLinkService` e `register_public_link` para `med_messages.answer` (#89), `med_messages.offer` (#90), `med_messages.survey` (#91) e `med_messages.unsubscribe` (#129), `JobService` também nos jobs `med_messages.offer_next` e `med_messages.campaign_run`, `JobService` (job `med_messages.send`), `OutboundService` (só `graph.facebook.com`; também as mensagens de sessão da caixa, #126), `AppSecretService` (`whatsapp_token` da organização; `whatsapp_app_secret` e `whatsapp_verify_token` da instância), `register_inbound_webhook` e `InboundWebhookService` (webhook `med_messages.whatsapp` e job `med_messages.whatsapp_status`, #92), `MailService`, `AppSecretField` (o texto do aviso de outra app até o envio, #184) e `BillingService` com os medidores `med_messages.whatsapp_utility`, `med_messages.email` e `med_messages.sms`.
- **Registries de `med_patients`:**
  - `register_notice_sender("whatsapp", notices.queue_notice)` (#184): os avisos que outras apps pedem pelo `PatientService.send_notice`. Devolve `queued` ou `duplicate`; `Conflict("idempotency_mismatch")` para a mesma chave com outro texto; `Unavailable` sem central, sem modelo do tipo `med_messages.notice` ou sem cota; `InvalidInput` para texto vazio ou com mais de 900 caracteres numa linha;
  - a app não tem passo no assistente de configuração (#228): a central e a caixa são ligadas em Configurações › Mensagens e portal;
  - `register_patient_data_provider("med_messages.messages")`.
- **Medvita Core, desde 0.6.0 (#228):** `register_row_marks` da agenda, com `med_messages.reminder` (a situação do lembrete na Recepção de outro dia) e `med_messages.offer` (a oferta já enviada, na lista de espera e na vaga aberta).
- **Encaixes:** `med_patients.tabs` (`med_messages.history_tab`) e, desde 0.6.0, `med_patients.home_pending` (`med_messages.home_waiting`, ordem 220).
- **Núcleo, desde 0.6.0 (#228):** `NotificationService` (o aviso `med_messages.conversation_forwarded`), `register_navigation_visibility` e `register_navigation_count` (a entrada "Mensagens" de cada perfil) e o job diário `med_messages.check_whatsapp`.

## Pontos de extensão oferecidos

- **Encaixe `med_messages.conversation_panels`** (`panel`, assunto `patient_id`, até 4, desde 0.6.0): um cartão ao lado da conversa com um paciente cadastrado, como o plano alimentar vigente. A contribuição autoriza a leitura do paciente pelo próprio serviço; quem não lê o paciente não tem o encaixe.
- `register_link_message`: as mensagens com link de outra app, descritas abaixo.

A app não publica eventos.

## Histórico de versões

- 0.1.0: primeira versão (epic #85).
- 0.6.0: mensagens por perfil (#228): encaminhar uma conversa, a situação do lembrete na Recepção e da oferta na lista de espera, a conferência do token, a remarcação pelo link e o encaixe `med_messages.conversation_panels`.

## Mensagens com link de outra app

Use `register_link_message(LinkMessage(code, label, default_template, purpose))` com o prefixo da própria app e um texto com `{link}`. Para integrações opcionais, a classe publicada no registro de serviços pode declarar `link_messages` como tupla de descrições com os mesmos quatro valores. A Mensagens resolve o registro após a inicialização, por organização. O mesmo código não admite descrições diferentes.

No job de sistema da origem, chame `MessagesService.send_link(actor=None, patient_id=…, kind=…, url=…, expires_at=…, source_ref=…, idempotency_key=…, appointment_id=…)`. O endereço HTTPS válido é usado só durante o envio. A origem é um UUID. Informe a consulta do paciente para modelos com marcadores de agenda. O retorno é `MessageInfo`. O serviço recusa tipo alheio ou inativo, verifica o consentimento da finalidade e contabiliza o canal. Repetir a chave devolve a mesma mensagem. A falha transitória `retry_link` deve propagar para o job de origem, que emite outro link na próxima tentativa.

Para o convite do portal pelo telefone (#191, desde 0.4.0), o canal da app chama `MessagesService.send_access(actor=None, patient_id=…, kind=…, phone=…, expires_at=…, source_ref=…, idempotency_key=…, link=… | code=…)`. O tipo é um `LinkMessage` da app com o marcador `{link}` ou, com `placeholder="codigo"`, só `{codigo}` (o código de 6 dígitos). Vai sempre pelo WhatsApp, para o número em E.164 que a app dá, com o consentimento da finalidade do paciente e o medidor do WhatsApp; o número, o link e o código vivem só na chamada. Uma falha do provedor não é tentada de novo.

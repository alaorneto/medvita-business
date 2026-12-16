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

Os erros de campo vêm em `InvalidInput` com o nome do campo da tela: `name`, `description`, `title`, `block`, `section`, `question`, `type`, `label`, `help`, `unit`, `min_value`, `max_value`, `choices`, `condition`, `appointment_type_id`, `form_id`, `days_before`. Os conflitos são `stale_revision`, `form_exists`, `nothing_to_publish`, `type_linked` e `already_set_up`.

## DTOs

`CenterInfo`, `FormInfo` (com o número da última versão, 0 antes da primeira, se o rascunho mudou desde ela e quantas perguntas tem), `FormDetail` (o formulário, as seções do rascunho, as versões e se o ator altera), `VersionInfo`, `VersionDetail`, `SectionInfo` (com o código do bloco pronto, vazio numa seção livre), `QuestionInfo` (o tipo, o texto, a ajuda, se é obrigatória, unidade e limites, opções, a condição, o destino do bloco e se é fixa), `TypeFormInfo` e a entrada `QuestionInput`, congelados, com datas em UTC. Nenhum traz dado de paciente.

## Pontos de extensão usados

- **Medvita Core:** `SchedulingService.appointment_types` (o tipo de consulta de cada vínculo, lido pelo ator).
- **Núcleo:** `AccessService` (`capabilities` e `grant_record_access` no `setup`).
- **Registries de `med_patients`:** `register_setup_step("med_intake.center", order 70)`.

A app ainda não publica eventos nem oferece registries: o evento `med_intake.form_answered` chega com a #173.

## Histórico de versões

- 0.1.0: primeira versão (epic #170).

# API de serviço: Mensagens

`applications.med_messages.service_api.MessagesService`, no contrato do núcleo: métodos keyword-only com `actor`, DTOs congelados e `idempotency_key` no `setup` e na fila. A autorização de cada método está na docstring dele e no resumo de [spec.md](spec.md#contract).

## Serviços

| Método | Para quê |
|---|---|
| `setup(*, actor, reader_group_ids, idempotency_key) -> CenterInfo` | Cria a central e a compartilha; a mesma chave devolve a mesma |
| `center(*, actor) -> CenterInfo` | A central e se o ator a altera |
| `is_set_up(*, actor) -> bool` | Se a central existe (passo do assistente) |
| `queue(*, actor, patient_id, kind, idempotency_key, subject_id) -> MessageInfo` | Grava a mensagem, na fila ou "não enviada", pela decisão do Medvita Core; só sistema |
| `recheck(*, actor, message_id) -> MessageInfo` | Decide de novo uma mensagem na fila, logo antes do envio; só sistema |
| `patient_messages(*, actor, patient_id) -> tuple[MessageInfo, ...]` | As últimas 100 mensagens do paciente, para a aba |

## DTOs

`CenterInfo` e `MessageInfo`, congelados, com datas em UTC. `MessageInfo` traz o tipo, a finalidade, o canal, a situação e o motivo em código; nunca o contato nem o texto.

## Pontos de extensão usados

- **Medvita Core:** `PatientService.contact_for` (finalidade `med_patients.contact`) e `PatientService.header`.
- **Registries de `med_patients`:**
  - `register_setup_step("med_messages.center", order 60)`;
  - `register_patient_data_provider("med_messages.messages")`.
- **Encaixe:** `med_patients.tabs` (`med_messages.history_tab`).

A app ainda não publica eventos nem oferece registries.

## Histórico de versões

- 0.1.0: primeira versão (epic #85).

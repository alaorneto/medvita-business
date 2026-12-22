# API de serviço: Recepção

`applications.med_reception.service_api.ReceptionService`, no contrato do núcleo:

- os métodos são keyword-only, com `actor`;
- os DTOs são congelados;
- as alterações levam `expected_revision`;
- as criações levam `idempotency_key`.

A autorização de cada método está na docstring dele.

## Serviços

| Método | Para quê |
|---|---|
| `setup(*, actor, writer_group_ids, reader_group_ids, idempotency_key) -> DeskInfo` | Cria a recepção e a compartilha |
| `desk(*, actor) -> DeskInfo` | A recepção, se o ator chama pacientes e se cadastra dispositivos |
| `follows(*, actor) -> bool` | Se o ator lê a recepção, lido uma vez por requisição: decide a aba da Agenda (#229) |
| `is_set_up(*, actor) -> bool` | Se a recepção existe (passo do assistente) |
| `set_link_sending(*, actor, enabled, expected_revision) -> DeskInfo` | Liga ou desliga o link de check-in pela Mensagens |
| `devices(*, actor) -> tuple[DeviceInfo, ...]` | Os painéis, totens e QR codes, os revogados incluídos |
| `add_device(*, actor, kind, name, room_id, idempotency_key) -> IssuedDevice` | Um dispositivo novo, com o endereço uma vez |
| `revoke_device(*, actor, device_id, expected_revision) -> DeviceInfo` | Revoga o dispositivo e o link |
| `call(*, actor, appointment_id) -> CallInfo` | Chama o paciente no painel, ou repete a chamada |
| `calls(*, actor, room_id) -> tuple[CallInfo, ...]` | As chamadas de hoje |
| `appointment_call(*, actor, appointment_id) -> CallInfo \| None` | A chamada da consulta, se houve |
| `check_ins(*, actor) -> tuple[tuple[str, int], ...]` | Quantas chegadas de hoje vieram por cada caminho |

## DTOs

Os DTOs são congelados, e as datas e horas estão em UTC:

- `DeskInfo`, com `writable` (chama pacientes) e `manages` (cadastra dispositivos);
- `DeviceInfo`, sem o endereço;
- `IssuedDevice`, com o endereço, que só existe na resposta do cadastro;
- `CallInfo`, com o rótulo mascarado e a sala.

## Eventos

A app não publica eventos. Ela consome `med_scheduling.appointment_booked` e `appointment_rescheduled`, para o check-in da consulta.

## Pontos de extensão usados

- **Agenda:**
  - `SchedulingService.appointment`, `schedule`, `rooms`, `appointment_notice` e `check_in_by_patient`;
  - os slots `med_scheduling.appointment_actions` ("Chamar no painel", ordem 15) e `med_scheduling.tabs` ("Painel de chamadas").
- **Pacientes:**
  - `PatientService.header`, `summary` (as iniciais na resposta da chegada) e `recognize_patient`;
  - `register_setup_step`, `clinic_timezone`.
- **Mensagens (opcional):** `link_messages` (`med_reception.check_in`) e `MessagesService.send_link`, pelo registro de serviços.
- **Núcleo:**
  - os links públicos `panel`, `kiosk`, `desk_qr` e `check_in`;
  - a tarefa periódica `med_reception.send_links`;
  - o QR code (`skeleton_qr`).

## Histórico de versões

- 0.4.0: a app nasce, com todos os métodos acima menos `follows` (#119).
- 0.6.0: `follows`, a aba "Painel de chamadas" na Agenda, a configuração em Configurações › Agenda e o totem em duas etapas (#229).

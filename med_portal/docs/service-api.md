# API de serviço: Portal do paciente

`applications.med_portal.service_api.PortalService`, no contrato do núcleo: métodos keyword-only com `actor`, DTOs congelados, `expected_revision` nas alterações e `idempotency_key` no `setup` e no `invite`. A autorização de cada método está na docstring dele e no resumo de [spec.md](spec.md#contract).

## Serviços

| Método | Para quê |
|---|---|
| `setup(*, actor, writer_group_ids, reader_group_ids, idempotency_key) -> PortalInfo` | Cria o portal e o compartilha; a mesma chave devolve o mesmo |
| `portal(*, actor) -> PortalInfo` | O portal e se o ator o altera |
| `is_set_up(*, actor) -> bool` | Se o portal existe (passo do assistente) |
| `links_for_patient(*, actor, patient_id) -> tuple[LinkInfo, ...]` | As ligações de um paciente (painel) |
| `invite(*, actor, patient_id, recipient, idempotency_key) -> LinkInfo` | Convida o paciente (`"patient"`) ou um representante legal (o `sysid` dele) pelo e-mail do cadastro |
| `revoke(*, actor, link_id, expected_revision) -> LinkInfo` | Revoga a ligação, o convite aberto e, sem outra ligação ativa, o acesso |
| `my_patients(*, actor) -> tuple[PortalPatient, ...]` | No portal (`allow_external`): os pacientes da pessoa |

## DTOs

`PortalInfo`, `LinkInfo` e `PortalPatient`, congelados, com datas em UTC.

- `LinkInfo.recipient_name` é o nome do cadastro para a página da clínica, e `expired` diz se o convite passou da validade.
- `PortalPatient` traz só código, nome de exibição e data de nascimento.
- Nenhum DTO traz e-mail.

## Pontos de extensão usados

- **Núcleo:**
  - `ExternalAccessService`: `invite`, `revoke_invitation`, `access_for` e `revoke`, como a própria app;
  - `register_external_admission("med_portal")`;
  - `runtime.portal_urls`.
- **Registries de `med_patients`:**
  - `register_portal_patients("med_portal.links")`;
  - `register_setup_step("med_portal.portal", order 49)`.
- **Encaixe:** `med_patients.summary` (`med_portal.access_panel`).

A app ainda não publica eventos nem oferece registries.

## Histórico de versões

- 0.4.0: primeira versão (epic #44).

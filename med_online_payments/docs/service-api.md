# API de serviço: Pagamento online

`applications.med_online_payments.service_api.OnlinePaymentsService`, no contrato do núcleo: métodos keyword-only com `actor`, DTOs congelados, `expected_revision` nas alterações e `idempotency_key` no `setup` e no `create_link`. A autorização de cada método está na docstring dele e no resumo de [spec.md](spec.md#contract).

## Serviços

| Método | Para quê |
|---|---|
| `setup(*, actor, writer_group_ids, reader_group_ids, idempotency_key) -> AccountInfo` | Cria a conta, a compartilha e habilita os caixas; a mesma chave devolve a mesma |
| `account(*, actor) -> AccountInfo` | A conta e se o ator a altera |
| `is_set_up(*, actor) -> bool` | Se a conta existe (passo do assistente) |
| `configure(*, actor, link_hours, max_installments, expected_revision) -> AccountInfo` | A validade dos links e as parcelas do cartão |
| `create_link(*, actor, charge_id, methods, idempotency_key) -> LinkInfo` | O link do saldo de uma conta a receber; um job o cria no Mercado Pago |
| `links_for_charge(*, actor, charge_id) -> tuple[LinkInfo, ...]` | Os links de uma conta a receber (painel) |
| `cancel_link(*, actor, link_id, expected_revision) -> LinkInfo` | Para de oferecer um link vivo |
| `configure_prepayment(*, actor, schedule_ids, prepay_hours, expected_revision) -> AccountInfo` | As agendas com pagamento antecipado do agendamento online e o prazo para pagar (#49) |
| `portal_prepayments(*, actor) -> tuple[PortalPrepayment, ...]` | No portal (`allow_external`, escopo `act`): as consultas aguardando o pagamento antecipado, com a página do Mercado Pago |

## DTOs

`AccountInfo`, `LinkInfo` e `PortalPrepayment`, congelados, com datas em UTC. `AccountInfo.prepaid_schedules` e `prepay_hours` são do pagamento antecipado; `PortalPrepayment` traz o nome de exibição do paciente, o horário, o valor, o prazo e a página. `LinkInfo.expired` diz se um link aberto passou da validade; `url` é a página do Mercado Pago. Nenhum traz credencial ou dado do pagador.

## Pontos de extensão usados

- **Financeiro (Medvita Core 0.22):** `FinanceService.register_online_payment` e `reverse_online_payment`, nos jobs, com `origin="med_online_payments"`; `enable_online_payments` no `setup`; `charge` e `desks` nas páginas.
- **Núcleo:** `register_inbound_webhook("med_online_payments.mercadopago")`, os jobs `med_online_payments.create_link` e `med_online_payments.mercadopago_notice`, `OutboundService` (só `api.mercadopago.com`) e `AppSecretService`.
- **Registries de `med_patients`:** `register_setup_step("med_online_payments.account", order 47)`.
- **Pagamento antecipado (#49, Medvita Core 0.24):** `register_charge_origin("med_online_payments")`, `create_charge_by_origin` e `cancel_charge_by_origin`; `SchedulingService.appointment_notice`, `confirm_by_patient` e `cancel_by_patient` nos consumidores de `med_scheduling.appointment_booked` e `appointment_cancelled` e no job `med_online_payments.prepayment_deadline`; `PatientService.portal_patients(scope="act")`.
- **Encaixes:** `med_finance.charge_panels` (`med_online_payments.link`) e `med_portal.home_panels` (`med_online_payments.prepayments`), por nome.

A app ainda não publica eventos nem oferece registries.

## Histórico de versões

- 0.4.0: primeira versão (epic #112), com o pagamento antecipado do agendamento online (#49).

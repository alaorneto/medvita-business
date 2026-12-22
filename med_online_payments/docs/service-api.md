# API de serviço: Pagamento online

`applications.med_online_payments.service_api.OnlinePaymentsService`, no contrato do núcleo: métodos keyword-only com `actor`, DTOs congelados, `expected_revision` nas alterações e `idempotency_key` no `setup` e no `create_link`. A autorização de cada método está na docstring dele e no resumo de [spec.md](spec.md#contract).

## Serviços

| Método | Para quê |
|---|---|
| `setup(*, actor, writer_group_ids, reader_group_ids, idempotency_key, provider="mercadopago") -> AccountInfo` | Cria a conta no provedor (`mercadopago` ou `asaas`, #188), a compartilha e habilita os caixas; a mesma chave devolve a mesma |
| `account(*, actor) -> AccountInfo` | A conta e se o ator a altera |
| `is_set_up(*, actor) -> bool` | Se a conta existe (passo do assistente) |
| `connection(*, actor) -> ConnectionInfo` | Se o provedor aceita as chaves da clínica, pelos links e cobranças já pedidos, e o último pagamento confirmado; nunca chama o provedor (0.6.0) |
| `configure(*, actor, link_hours, max_installments, expected_revision) -> AccountInfo` | A validade dos links e as parcelas do cartão |
| `create_link(*, actor, charge_id, methods, idempotency_key) -> LinkInfo` | O link do saldo de uma conta a receber; um job o cria no Mercado Pago |
| `links_for_charge(*, actor, charge_id) -> tuple[LinkInfo, ...]` | Os links de uma conta a receber (painel) |
| `live_link(*, actor, charge_id) -> LinkInfo \| None` | O link aberto e dentro da validade de uma conta a receber (0.6.0) |
| `dunning_sent(*, actor, charge_ids) -> tuple[DunningInfo, ...]` | Os passos da régua já enviados de até 50 contas, com o canal e a hora; o que a app Mensagens recusou na hora não aparece (0.6.0) |
| `cancel_link(*, actor, link_id, expected_revision) -> LinkInfo` | Para de oferecer um link vivo |
| `configure_prepayment(*, actor, schedule_ids, prepay_hours, expected_revision) -> AccountInfo` | As agendas com pagamento antecipado do agendamento online e o prazo para pagar (#49) |
| `portal_prepayments(*, actor) -> tuple[PortalPrepayment, ...]` | No portal (`allow_external`, escopo `act`): as consultas aguardando o pagamento antecipado, com a página do Mercado Pago |
| `configure_dunning(*, actor, days, expected_revision) -> AccountInfo` | A régua de cobrança: até três passos, em dias depois do vencimento; vazio desliga (#130) |
| `configure_terminals(*, actor, terminals, expected_revision) -> AccountInfo` | As maquininhas Point da clínica, no modo PDV (#115) |
| `charge_on_terminal(*, actor, charge_id, terminal_id, card_type, installments, idempotency_key) -> TerminalChargeInfo` | Envia o saldo da conta a receber à maquininha; um job cria a order |
| `terminal_charges_for_charge(*, actor, charge_id) -> tuple[TerminalChargeInfo, ...]` | As cobranças na maquininha de uma conta a receber (painel) |
| `cancel_terminal_charge(*, actor, terminal_charge_id, expected_revision) -> TerminalChargeInfo` | Cancela a cobrança antes de a maquininha recebê-la, ou pede o cancelamento ao Mercado Pago |
| `reconciliation_accounts(*, actor) -> tuple[LedgerAccountChoice, ...]` | As contas de ativo do livro que o ator lê, o banco do caixa primeiro (#116) |
| `can_reconcile(*, actor) -> bool` | Se o ator tem o que conciliar: altera a conta e lê o livro (0.6.0) |
| `imported_until(*, actor, ledger_account_id) -> date \| None` | O último dia dos extratos importados de uma conta do livro (0.6.0) |
| `bank_period(*, actor, start, end) -> tuple[BankPeriod, ...]` | As linhas do banco no período, por conta do livro: quantas e quantas sem par; vazia para quem não lê o livro (0.6.0) |
| `bank_period_lines(*, actor, start, end) -> tuple[PeriodLine, ...]` | As linhas do período com o lançamento do par, sem o texto do banco; até 5.000 (0.6.0) |
| `import_statement(*, actor, ledger_account_id, data) -> StatementInfo` | Importa o extrato OFX de uma conta do livro, só os lançamentos novos (#116) |
| `open_bank_lines(*, actor, ledger_account_id) -> tuple[BankLineInfo, ...]` | Os lançamentos a conciliar, com os pares sugeridos no livro |
| `decided_bank_lines(*, actor, ledger_account_id) -> tuple[BankLineInfo, ...]` | Os últimos lançamentos conciliados ou sem par |
| `confirm_bank_pair(*, actor, line_id, ledger_line_id, expected_revision) -> BankLineInfo` | Confirma um dos pares sugeridos |
| `set_bank_line_aside(*, actor, line_id, expected_revision) -> BankLineInfo` | Marca o lançamento sem par no livro |
| `reopen_bank_line(*, actor, line_id, expected_revision) -> BankLineInfo` | Desfaz o par ou a marcação |

## DTOs

`AccountInfo`, `LinkInfo` e `PortalPrepayment`, congelados, com datas em UTC. `AccountInfo.prepaid_schedules` e `prepay_hours` são do pagamento antecipado; `PortalPrepayment` traz o nome de exibição do paciente, o horário, o valor, o prazo, a página (vazia enquanto o Mercado Pago a prepara) e a consulta (#227). `LinkInfo.expired` diz se um link aberto passou da validade; `url` é a página do Mercado Pago. `TerminalInfo` e `TerminalChargeInfo` são da maquininha (#115), sem dado do cartão. `StatementInfo`, `BankLineInfo`, `Suggestion` e `LedgerAccountChoice` são da conciliação (#116); `StatementInfo.again` diz que o arquivo já tinha sido importado. `ConnectionInfo.state` é `untested`, `connected` ou `refused`. Nenhum traz credencial; o texto do banco de `BankLineInfo.description` pode nomear o pagador.

## Pontos de extensão usados

- **Financeiro (Medvita Core 0.22):** `FinanceService.register_online_payment` e `reverse_online_payment`, nos jobs, com `origin="med_online_payments"`; `enable_online_payments` no `setup`; `charge` e `desks` nas páginas.
- **Núcleo:** `register_inbound_webhook("med_online_payments.mercadopago")`, os jobs `med_online_payments.create_link`, `med_online_payments.mercadopago_notice`, `med_online_payments.terminal_order`, `med_online_payments.terminal_cancel`, `med_online_payments.dunning_scan` (como quem salvou a régua) e `med_online_payments.dunning_send`, os consumidores de `med_finance.charge_paid`, `charge_cancelled` e `payment_registered`, os tipos de mensagem com link `med_online_payments.dunning_1` a `_3` (`link_messages`), `OutboundService` (só `api.mercadopago.com`) e `AppSecretService`.
- **Registries de `med_patients`:** `register_setup_step("med_online_payments.account", order 47)`.
- **Pagamento antecipado (#49, Medvita Core 0.24):** `register_charge_origin("med_online_payments")`, `create_charge_by_origin` e `cancel_charge_by_origin`; `SchedulingService.appointment_notice`, `confirm_by_patient` e `cancel_by_patient` nos consumidores de `med_scheduling.appointment_booked` e `appointment_cancelled` e no job `med_online_payments.prepayment_deadline`; `PatientService.portal_patients(scope="act")`.
- **Livro (núcleo 0.35, `org.skeleton.ledger`):** `LedgerService.account_keys`, `accounts` e `account_statement`, com o ator, na conciliação (#116).
- **Financeiro (Medvita Core 0.32):** o encaixe `med_finance.tabs` (`med_online_payments.reconciliation`, a aba Conciliação), `register_payment_link("med_online_payments.link")`, o link no texto de "Cobrar", e `register_charge_notices("med_online_payments.dunning")`, os avisos automáticos no histórico da conta; `register_month_checks("med_online_payments.month")` e `register_month_files("med_online_payments.month")`, em Resultado: as linhas do banco sem par e o CSV da conciliação do período.
- **Encaixes:** `med_finance.charge_panels` (`med_online_payments.link`) e `med_portal.home_tasks` (`med_online_payments.prepayments`), por nome.

A app não publica eventos nem oferece registries.

## Histórico de versões

- 0.6.0: `PortalPrepayment.appointment_id`, e `url` vazia enquanto a página do pagamento é preparada (#227).
- 0.6.0: a situação da conexão, o link vivo de uma conta, os avisos da régua já enviados (`dunning_sent`, com o canal guardado desde esta versão), a aba Conciliação, a conferência e o arquivo do período em Resultado e a configuração em um só formulário (#231).
- 0.4.0: primeira versão (epic #112), com o pagamento antecipado do agendamento online (#49).

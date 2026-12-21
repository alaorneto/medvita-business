# Pagamento online

O link de pagamento de uma conta, por Pix ou cartão, pago na página do Mercado Pago na conta da própria clínica e registrado no caixa quando o Mercado Pago confirma. As decisões de provedor, credenciais e recebimento estão em [adr.md](adr.md); o contrato do serviço em [service-api.md](service-api.md).

## Contract

**Dependências.** Financeiro (a conta a receber, o pagamento online e a conta online do caixa, Medvita Core 0.22; a conta criada e cancelada pela origem, 0.24), Pacientes (o passo do assistente e os pacientes do portal) e Agenda (o aviso da consulta, a confirmação e o cancelamento pelo paciente, 0.24). Todas pelo `service_api` e pelos eventos.

**Tabelas.**

- `PaymentAccount`: contêiner, um por organização, com o provedor, a validade dos links e as parcelas do cartão.
- `PaymentLink`: o link de uma conta a receber, derivado da conta de pagamento. Guarda a conta a receber, o título ("Conta C123"), o valor, as formas, a validade, a situação, o motivo em código e os identificadores do Mercado Pago (a página, o pagamento) e do pagamento registrado.
- `Prepayment` (#49): o pagamento antecipado de uma consulta marcada no portal, derivado da conta de pagamento. Guarda a consulta, o paciente (só o `sysid`), o horário marcado, o prazo, a conta a receber, o link, a situação e o motivo em código.
- Sem dado pessoal: o link nunca guarda o pagador.

**Credenciais.** São segredos de app da organização (`runtime.secret_fields`), gravados em Configurações › Aplicativos e nunca devolvidos à tela:

- `mercadopago_access_token`: o access token de produção da aplicação da clínica no Mercado Pago;
- `mercadopago_webhook_secret`: a assinatura secreta do webhook dessa aplicação.

Só os jobs e o verificador do webhook os leem, em `system_context`. Nenhum aparece em log, evento, erro, URL ou nome de arquivo.

**Acesso.**

- **Conta.** O passo "Pagamento online" do assistente cria a conta e dá leitura e alteração aos grupos escolhidos; vêm marcados os dos perfis Recepção e Financeiro, que o manifesto alcança pela tabela da conta. O mesmo passo habilita os caixas que quem configura escreve (`FinanceService.enable_online_payments`).
- **Ler um link.** Pede a leitura da conta e a da conta a receber (`FinanceService.charge`).
- **Gerar ou cancelar.** Pede alteração na conta e a leitura da conta a receber.
- **Configuração.** A validade (1 a 720 horas) e as parcelas do cartão (1 a 12) pedem alteração na conta.

**Link (#114).**

1. Na página da conta, o painel "Pagamento online" gera o link do saldo, por Pix ou cartão, só Pix ou só cartão. Boleto nunca entra.
2. O link nasce "gerando". Um job cria a preferência do Checkout Pro com o `sysid` do link como referência externa e chave de idempotência, a validade e as formas, e o link fica "aberto" com a página do Mercado Pago. Uma recusa deixa o link "não gerado", com o motivo em código; uma falha de rede tenta de novo.
3. Uma conta a receber tem um só link vivo (gerando ou aberto, dentro da validade). Cancelar um link para de oferecê-lo, mas a página continua no Mercado Pago até vencer.

**Recebimento.**

1. O Mercado Pago chama `POST /hooks/<organização>/med_online_payments/mercadopago/`. O verificador confere o `x-signature` (HMAC-SHA256 de `id`, `request-id` e `ts` com a assinatura secreta da clínica) e responde 401 sem gravar nada quando falta o segredo ou a assinatura não confere. O núcleo grava a entrega uma vez por id da notificação.
2. O job lê só o id do pagamento e consulta o pagamento no Mercado Pago (`GET /v1/payments/<id>`), com o token da clínica. Essa resposta é a única fonte: o corpo do webhook nunca é registrado.
3. **Aprovado:** o pagamento é registrado na conta a receber por `FinanceService.register_online_payment`, em `system_context`, com a forma (Pix, crédito ou débito), o valor, as parcelas, o código de autorização, a hora da aprovação e a tarifa que a clínica paga. A chave é o id do pagamento no Mercado Pago: notificação repetida, atrasada ou fora de ordem não registra duas vezes. Vale também para link cancelado ou vencido: o paciente pagou.
4. **Não registrado:** o link fica "pago" com o motivo, e a recepção resolve à mão:
   - `charge_not_open`: a conta já estava paga ou cancelada;
   - `above_balance`: o valor passa o saldo;
   - `amount_mismatch`: o valor difere do link;
   - `method_not_supported`: forma que o caixa não registra, como saldo do Mercado Pago.
5. **Devolvido** (estorno total, devolução do MED do Pix, contestação do cartão): o pagamento é estornado por `FinanceService.reverse_online_payment`, que reabre a conta e anula o recibo vivo, e o link fica "devolvido". Um estorno parcial no Mercado Pago não muda nada aqui: a recepção o acerta no caixa.
6. Um segundo pagamento pela mesma página não é registrado (`other_payment`): a clínica o devolve.

**Pagamento antecipado do agendamento online (#49).**

1. Em Configurações › Pagamento online, quem altera a conta escolhe as agendas com pagamento antecipado e o prazo para pagar (1 a 168 horas). Só entram as agendas que a pessoa lê.
2. **Na marcação:** o consumidor de `med_scheduling.appointment_booked` lê o aviso da consulta (`appointment_notice`). Para uma consulta marcada no portal (`booked_online`), numa agenda escolhida, particular e ainda "marcada", ele:
   - cria a conta a receber pela origem `med_online_payments` (`FinanceService.create_charge_by_origin`, chave `prepay:<consulta>`), com o código de cobrança do tipo de consulta;
   - abre o link de Pix ou cartão do valor, válido até o prazo: as horas da conta a partir da marcação, nunca depois do horário da consulta;
   - agenda o job do prazo.

   Sem código de cobrança, sem preço ou com o prazo já vencido, o pagamento antecipado fica "não gerado" com o motivo, e a consulta segue como as outras.
3. **No portal**, o painel "Pagamento antecipado" (encaixe `med_portal.home_panels`) mostra a consulta, o valor, o prazo e o botão para a página do Mercado Pago, a quem age pelo paciente (escopo `act`).
4. **Pago:** registrado o pagamento (Recebimento, passo 3), a app confirma a consulta pelo paciente (`SchedulingService.confirm_by_patient`, com o horário marcado). Consulta remarcada ou cancelada nesse meio tempo fica paga com o motivo, e a clínica decide com o paciente.
5. **Prazo vencido sem pagamento:** o job cancela a consulta pelo paciente (`cancel_by_patient`), a conta a receber (`cancel_charge_by_origin`) e o link; o horário volta para a agenda. Um pagamento que o Mercado Pago confirme depois fica no link com `charge_not_open`, para a clínica devolver.
6. **Consulta cancelada antes do pagamento:** o consumidor de `appointment_cancelled` cancela a conta a receber e o link.

**Situações do pagamento antecipado.** Aguardando pagamento, Pago, Prazo vencido, Cancelado e Não gerado, nos cinco tons da base.

**Situações do link.** Gerando, Aberto, Vencido (aberto fora da validade), Pago, Cancelado, Não gerado e Devolvido, nos cinco tons da base. Nada é apagado fisicamente.

## Acceptance

- A app ativa sobre o financeiro, e o assistente cria a conta e habilita os caixas.
- Quem escreve a conta gera o link do saldo de uma conta em aberto, e o job o abre com a página do Mercado Pago; uma recusa do Mercado Pago deixa o link "não gerado" com o motivo.
- Um segundo link vivo para a mesma conta é recusado (`link_exists`).
- Pagar pelo link registra o pagamento na conta, sem caixa aberto, com a tarifa.
- O webhook repetido não registra duas vezes; o webhook com assinatura inválida, sem assinatura ou sem o segredo da clínica é recusado com 401 e não grava nada.
- Um pagamento devolvido no Mercado Pago estorna o pagamento e reabre a conta.
- Quem não lê a conta de pagamento não vê o painel; quem só lê não gera nem cancela.
- A consulta marcada no portal numa agenda com pagamento antecipado só é confirmada depois do pagamento; sem pagamento no prazo, ela, a conta e o link são cancelados; cancelada antes, a conta e o link também.
- O CI nunca chama o Mercado Pago: os testes usam o `outbound_double` do núcleo.

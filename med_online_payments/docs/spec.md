# Pagamento online

O link de pagamento de uma conta, por Pix ou cartão, pago na página do Mercado Pago na conta da própria clínica e registrado no caixa quando o Mercado Pago confirma. As decisões de provedor, credenciais e recebimento estão em [adr.md](adr.md); o contrato do serviço em [service-api.md](service-api.md).

## Contract

**Dependências.** Financeiro (a conta a receber, o pagamento online e a conta online do caixa, Medvita Core 0.22; a conta criada e cancelada pela origem, 0.24), Pacientes (o passo do assistente e os pacientes do portal) e Agenda (o aviso da consulta, a confirmação e o cancelamento pelo paciente, 0.24). Todas pelo `service_api` e pelos eventos. A conciliação (#116) lê o livro da clínica pelo `LedgerService` do livro embutido do núcleo (`org.skeleton.ledger`).

**Tabelas.**

- `PaymentAccount`: contêiner, um por organização, com o provedor, a validade dos links e as parcelas do cartão.
- `PaymentLink`: o link de uma conta a receber, derivado da conta de pagamento. Guarda a conta a receber, o título ("Conta C123"), o valor, as formas, a validade, a situação, o motivo em código e os identificadores do Mercado Pago (a página, o pagamento) e do pagamento registrado.
- `Prepayment` (#49): o pagamento antecipado de uma consulta marcada no portal, derivado da conta de pagamento. Guarda a consulta, o paciente (só o `sysid`), o horário marcado, o prazo, a conta a receber, o link, a situação e o motivo em código.
- `DunningNotice` (#130): cada aviso da régua de cobrança de uma conta vencida, derivado da conta de pagamento: a conta a receber, o `sysid` do paciente, o passo, os dias de atraso, o link, a mensagem pedida ao Mensagens e o canal dela, com a situação (aguardando o link, enviada, não enviada) e o motivo em código. A régua (dias de cada passo) fica na conta de pagamento.
- `TerminalCharge` (#115): a cobrança enviada à maquininha Point, derivada da conta de pagamento. Guarda a conta a receber, a maquininha, o valor, o tipo de cartão, as parcelas, a situação, o motivo em código e os identificadores do Mercado Pago (a order, o pagamento) e do pagamento registrado; nunca dado do cartão.
- `BankStatement` (#116): um extrato OFX importado, derivado da conta de pagamento. Guarda a conta do livro, o SHA-256 do arquivo (nunca o arquivo), o resumo e os 4 últimos dígitos da conta bancária, o período, as contagens e quem importou.
- `BankLine` (#116): um lançamento do extrato, derivado da conta de pagamento. Guarda o `FITID`, a impressão (dia, valor e texto), o dia, o valor com sinal, o texto do banco, a situação e o par no livro (a partida e o lançamento), com quem decidiu e quando.
- Sem dado pessoal no link, que nunca guarda o pagador. O texto do banco de um lançamento pode nomear o pagador: é dado pessoal, visto só por quem concilia.

**Credenciais.** São segredos de app da organização (`runtime.secret_fields`), gravados na configuração do aplicativo e nunca devolvidos à tela:

- `mercadopago_access_token`: o access token de produção da aplicação da clínica no Mercado Pago;
- `mercadopago_webhook_secret`: a assinatura secreta do webhook dessa aplicação;
- `asaas_api_key` e `asaas_webhook_token` (#188): a chave de API de produção da conta da clínica no Asaas e o token que ela escolheu para o webhook.

Só os jobs e o verificador do webhook os leem, em `system_context`. Nenhum aparece em log, evento, erro, URL ou nome de arquivo.

**Configuração (#231).** Em Configurações › Financeiro e notas › Pagamento online:

- **Conta por ligar:** os três passos vêm antes de tudo: criar a aplicação no provedor, gravar as chaves e copiar o endereço dos avisos. "Gravar as chaves" abre a tela das chaves do núcleo.
- **Conta ligada:** os passos saem, e a tela diz quando o último pagamento foi confirmado. A situação vem dos links e das cobranças já pedidos: ligada depois do primeiro aceito, recusada quando o provedor recusa as chaves. A tela nunca chama o provedor.
- **Um formulário:** a validade do link, as parcelas, o pagamento antecipado, a régua (um campo por aviso) e as maquininhas (uma linha por aparelho) têm um só "Salvar", na mesma transação e com a revisão da conta.
- **Só consulta:** quem lê a conta e não a altera vê os valores e o nome de quem pode mudar, sem campos. A entrada do menu de configuração é de quem administra os aplicativos; os outros leitores chegam pela Conciliação ("Configurar pagamento online").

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

1. Na configuração, quem altera a conta escolhe as agendas com pagamento antecipado e o prazo para pagar (1 a 168 horas). Só entram as agendas que a pessoa lê; a já escolhida que ela não lê continua escolhida.
2. **Na marcação:** o consumidor de `med_scheduling.appointment_booked` lê o aviso da consulta (`appointment_notice`). Para uma consulta marcada no portal (`booked_online`), numa agenda escolhida, particular e ainda "marcada", ele:
   - cria a conta a receber pela origem `med_online_payments` (`FinanceService.create_charge_by_origin`, chave `prepay:<consulta>`), com o código de cobrança do tipo de consulta;
   - abre o link de Pix ou cartão do valor, válido até o prazo: as horas da conta a partir da marcação, nunca depois do horário da consulta;
   - agenda o job do prazo.

   Sem código de cobrança, sem preço ou com o prazo já vencido, o pagamento antecipado fica "não gerado" com o motivo, e a consulta segue como as outras.
3. **No portal**, a página inicial (encaixe `med_portal.home_tasks`) diz "Falta pagar para confirmar", com o valor, o prazo, o que acontece sem o pagamento e "Pagar agora" para a página do Mercado Pago (enquanto ela não existe, diz que está sendo preparada), a quem age pelo paciente (escopo `act`).
4. **Pago:** registrado o pagamento (Recebimento, passo 3), a app confirma a consulta pelo paciente (`SchedulingService.confirm_by_patient`, com o horário marcado). Consulta remarcada ou cancelada nesse meio tempo fica paga com o motivo, e a clínica decide com o paciente.
5. **Prazo vencido sem pagamento:** o job cancela a consulta pelo paciente (`cancel_by_patient`), a conta a receber (`cancel_charge_by_origin`) e o link; o horário volta para a agenda. Um pagamento que o Mercado Pago confirme depois fica no link com `charge_not_open`, para a clínica devolver.
6. **Consulta cancelada antes do pagamento:** o consumidor de `appointment_cancelled` cancela a conta a receber e o link.

**Asaas (#188).** O segundo provedor, escolhido no assistente da clínica e fixo depois (`setup(provider="asaas")`), com o mesmo comportamento do link:

1. O link é um link de pagamento do Asaas (`POST /v3/paymentLinks`), à vista, com o `sysid` do link como `externalReference` e o último dia da validade como `endDate`. O Asaas não tem cabeçalho de idempotência: o job procura, pelo nome, o link já criado com essa referência antes de criar outro.
2. O webhook (`/hooks/<organização>/med_online_payments/asaas/`) só traz o token estático da clínica, comparado em tempo constante: token errado ou ausente responde 401 e nada é gravado. O aviso é só gatilho: o job pergunta o pagamento em `GET /v3/payments/<id>` e segue o link que ele nomeia (`paymentLink`).
3. Recebido ou confirmado registra o pagamento (a data do Asaas, ao meio-dia de Brasília, ou agora), com a tarifa (valor menos o líquido); devolvido ou contestado estorna. O Asaas não dá código de autorização.
4. Fora: o parcelamento (o Asaas faz de cada parcela uma cobrança), as subcontas e a maquininha.

**Régua de cobrança (#130).** Na configuração, até três avisos, em dias depois do vencimento (1, 7 e 15, por exemplo); vazio desliga:

1. Um job diário (9h no fuso da clínica) roda como quem salvou a régua e lê as contas em aberto que essa pessoa lê. Cada conta vencida com paciente recebe o passo mais recente que alcançou, se ele e nenhum posterior já foi enviado: nunca dois avisos no mesmo dia nem o mesmo passo de novo.
2. O aviso usa o link vivo da conta ou pede um novo, do saldo; com a página do Mercado Pago pronta, o Mensagens envia o link (`send_link`, tipos `med_online_payments.dunning_1` a `_3`, um modelo por passo, que a clínica edita em Mensagens › Modelos) pelo canal e pelo consentimento de contato do paciente.
3. Um pagamento, a conta paga ou cancelada e o saldo baixado no Financeiro param o aviso que ainda espera o link; como só a conta em aberto é lida, os passos seguintes também param. Link recusado pelo Mercado Pago, sem o Mensagens ou sem a central configurada, o aviso fica como não enviado, com o motivo.
4. O texto não leva valor nem procedimento: só que há uma conta em aberto e o link.

**Maquininha (#115).** A Point do Mercado Pago, no modo PDV, pela Orders API (ADR 1, "Maquininha"):

1. Na configuração, a clínica lista as maquininhas: o id do Mercado Pago (`NEWLAND_N950__<série>`) e o nome que a recepção vê.
2. No painel da conta a receber, quem altera a conta de pagamento escolhe a maquininha e o cartão (o paciente escolhe, débito ou crédito, com as parcelas sem juros até o máximo da conta) e envia o saldo. Um job cria a order (`POST /v1/orders`, a cobrança como referência e chave de idempotência, 15 minutos para pagar), e a maquininha mostra a cobrança.
3. O aviso do tópico `order` chega pelo mesmo webhook assinado da conta e só diz qual order mudou: o job pergunta a order ao Mercado Pago e registra o pagamento na conta a receber (`register_online_payment`, a order como chave, a referência do adquirente como código de autorização). Paga duas vezes no aviso, registra uma; devolvida, estorna.
4. Cartão recusado, ninguém pagando em 15 minutos, ou cancelada (no sistema ou na maquininha) fecham a cobrança com o código do Mercado Pago. Uma só cobrança viva na maquininha por conta a receber.
5. O Mercado Pago não informa a tarifa na order: o pagamento da maquininha entra sem tarifa no livro, e a clínica confere a tarifa na conciliação.

Situações da cobrança na maquininha: Enviando, Na maquininha, Pago, Cancelando, Cancelado, Recusado, Tempo esgotado e Devolvido, nos cinco tons da base.

**Conciliação bancária (#116).** Em **Financeiro › Conciliação**, quem lê o livro da clínica e altera a conta de pagamento:

1. Escolhe a conta do livro (de ativo, sem grupo; o banco do caixa, `med_finance.bank`, primeiro) e importa o extrato em OFX (1.x ou 2.x, até 2 MB e 5.000 lançamentos). O arquivo é lido e descartado.
2. **Sem duplicar:** um lançamento já importado, pelo `FITID` da conta ou pela impressão de dia, valor e texto (para o banco que troca o `FITID` entre exportações), conta como repetido; o mesmo arquivo de novo não muda nada. Dois Pix iguais no mesmo dia do mesmo arquivo são dois lançamentos.
3. **Sugestão:** para cada lançamento a conciliar, as partidas da conta do livro com o mesmo valor do lado certo (entrada é débito no banco), até 3 dias de diferença, a mais próxima primeiro, sem par com outro lançamento. A sugestão nunca concilia sozinha.
4. **Decisão:** quem concilia confirma um dos pares sugeridos (conferido de novo no livro), marca o lançamento "sem par no livro" (uma tarifa ainda não lançada, por exemplo) ou desfaz a decisão. Nada é excluído.

Quem não lê o livro (a recepção, por padrão) não vê os lançamentos. Situações: A conciliar, Conciliada e Sem par no livro, nos cinco tons da base. Open Finance fica fora (ADR 1).

O fechamento do mês, em Financeiro › Resultado, diz quantas linhas do banco do período estão sem par em cada conta, com o link para a conta certa, e leva a conciliação em CSV nos arquivos para a contabilidade (#231): o dia, o valor, a situação e o lançamento do livro. O texto do banco fica fora do arquivo, porque pode nomear quem pagou.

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
- Com o dublê do Asaas, o link paga a conta uma vez; o aviso com token errado e o pagamento ainda pendente na consulta não registram; o estorno no Asaas estorna o pagamento.
- A régua envia o link de cada conta vencida no passo do dia; o pagamento entre dois passos para a régua daquela conta; a conta cancelada não é cobrada.
- Com o dublê, a cobrança aprovada na maquininha registra o pagamento uma vez; o cartão recusado e o tempo esgotado fecham a cobrança sem pagamento; o cancelamento é confirmado pelo Mercado Pago.
- O extrato OFX importado sugere os pares com o livro, e só o par que o gestor confirma fica conciliado; importar de novo não duplica; um arquivo que não é extrato é recusado com o motivo.
- O CI nunca chama o Mercado Pago: os testes usam o `outbound_double` do núcleo.

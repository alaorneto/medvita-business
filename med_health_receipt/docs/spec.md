# Receita Saúde

O recibo do Receita Saúde de cada consulta paga por pessoa física, do pagamento no caixa ao número do recibo emitido. As decisões de desenho e de canal estão em [adr.md](adr.md); o contrato do serviço em [service-api.md](service-api.md).

## Contract

**Dependências.** Financeiro (pagamento, conta, caixa e dados fiscais), Agenda médica (o profissional da consulta) e Pacientes (registries). Todas pelo `service_api`.

**Tabelas.**

- `HealthReceiptBook`: contêiner, um por organização.
- `IssuerSettings`: configuração por profissional.
- `PaymentNotice`: pagamento avisado pelo financeiro.
- `HealthReceipt`: o recibo, com o retrato dos dados fiscais.
- As três últimas derivam do livro. Nomes e CPFs do recibo estão em `personal_fields`.

**Acesso.**

- **Livro.** O passo "Receita Saúde" do assistente de configuração cria o livro e dá leitura e alteração aos grupos escolhidos. Vêm marcados os dos perfis Financeiro, Médico e Profissional de saúde, que o manifesto alcança pela tabela do livro.
- **Ler um recibo.** Pede o livro e, além dele, ler o caixa do pagamento ou ser o profissional do recibo.
- **Alterar.** Configurar um profissional, aprovar, gerar o lote e registrar a emissão ou o cancelamento pedem alteração no livro e ser o próprio profissional ou escrever um caixa.

**Configuração (#78).** Cada profissional tem:

- emissão ligada ou desligada;
- modo: "Com revisão" (o recibo espera aprovação) ou "Automático" (vai direto para o lote);
- data de início;
- descrição padrão;
- ocupação do Carnê-Leão, sugerida pelo conselho;
- registro profissional, só para quem tem mais de um registro ativo (#266).

Sem configuração ligada, nenhum pagamento do profissional gera recibo.

**Elegibilidade (#79).**

- **Aviso.** O consumidor de `med_finance.payment_registered` guarda um aviso por pagamento.
- **Conferência.** "Conferir pagamentos" (`review_payments`) lê os dados fiscais de cada aviso como o ator e cria o recibo: "pendente", ou "em revisão" no modo com revisão. Quando não cria, registra o motivo em código:

  | Código | Quando |
  |---|---|
  | `payment_reversed` | O pagamento foi estornado |
  | `issuer_is_company` | O emitente é CNPJ: o documento é a NFS-e |
  | `no_professional` | A consulta não tem profissional |
  | `issuer_not_professional` | O emitente não é o profissional da consulta |
  | `issuance_off` | A emissão do profissional está desligada |
  | `before_start` | O pagamento é anterior à data de início |
  | `payer_is_company` | O pagador é pessoa jurídica |
  | `payer_without_cpf` | O pagador não tem CPF válido |
  | `no_amount` | O pagamento não tem valor |

- **Caixa de outro.** Um pagamento de caixa que o ator não lê fica para quem o lê.
- **Painel.** O painel "Receita Saúde" na página da conta (`med_finance.charge_side_panels`) mostra a situação do recibo de cada pagamento, e a página do recibo de pagamento (`med_finance.receipt_panels`), a do pagamento dele.

**Telas (#231).** O Receita Saúde é uma aba de "Notas e recibos", ao lado da NFS-e, e tem entrada própria no menu só quando a clínica não usa a NFS-e:

- **Recibos.** A lista abre com todos os profissionais que a pessoa lê, e cada recibo mostra o passo seguinte: aprovar, registrar o número ou registrar o cancelamento. A busca por quem pagou vai por POST, fora do endereço.
- **Lotes.** O arquivo do Carnê-Leão Web, por profissional e ano, e os lotes ainda sem número, que podem ser desfeitos.
- **Relatório do mês.** O mesmo relatório da NFS-e, com a troca entre os dois, por profissional e com a soma de todos.
- **O mês para a contabilidade.** Resultado, no Financeiro, diz quantos recibos do período faltam emitir ou cancelar e quantos pagamentos estão sem conferir. O CSV do relatório entra nos arquivos do período, com a mesma autorização.
- **Configuração.** Em Configurações › Financeiro e notas › Recibos de saúde, um profissional por linha.

**Emissão (#80, #81, #266, ADR 2 e 3).**

- **Lote.** "Gerar o lote" baixa o CSV oficial do Carnê-Leão Web com os recibos pendentes do profissional no ano (até 1.000), e eles passam a "enviado" com a chave do lote. O arquivo leva o nome do lote, nunca o de uma pessoa. A descrição vai sem acentos, ponto e vírgula nem aspas.
- **Resposta.** O Carnê-Leão Web baixa a lista de recibos gerados no fim da importação. "Importar resposta" lê esse CSV, mostra o recibo de cada linha e, confirmado, preenche os números e passa os recibos a "emitido", o que aparece também na conta e no recibo do pagamento. O que não corresponde a um recibo fica de fora, com o motivo. Um recibo que não veio na lista continua à espera do número.
- **Estornado depois do lote.** Recebe o número e continua em "cancelamento pendente".
- **Número.** Sem a lista, o número de cada recibo é registrado à mão e o recibo passa a "emitido", com quem registrou e quando. O mesmo vale para o recibo emitido um a um no app oficial (modo assistido).
- **Lote não importado.** Volta a "pendente" com "Desfazer o lote".
- **Credencial.** Nenhuma credencial do profissional é guardada.

**Estorno (#82).** O consumidor de `med_finance.payment_reversed` age conforme o estado do pagamento:

- aviso não conferido: fica sem recibo;
- recibo em revisão, pendente ou recusado: vira "descartado";
- recibo enviado ou emitido: vira "cancelamento pendente", até o profissional cancelar no app oficial (em até 10 dias da emissão) e registrar o cancelamento.

O evento repetido não muda nada.

**Relatório (#83).** Mostra, por profissional e mês:

- a contagem por situação;
- o total emitido;
- o total recebido de pessoa física (todo recibo que não foi descartado nem cancelado).

O dia, o mês e o ano de um pagamento são os do relógio da clínica, também pela API.

O CSV (`receita-saude-<ano>-<mês>.csv`) traz data, pagador, CPF, valor, situação e número de todos os recibos, também os cancelados e descartados; nunca só uma parte deles.

**Retenção e titular (#84).** A guarda de retenção veta anonimizar o paciente que tem recibo enviado, emitido ou cancelado ainda no prazo fiscal: 5 anos contados do primeiro dia do ano seguinte ao do pagamento (CTN, art. 173). O relatório do titular lista o número e a situação de cada recibo.

**Situações.**

| Situação | Segue para |
|---|---|
| Em revisão | Pendente, Descartado |
| Pendente | Enviado, Emitido, Descartado |
| Enviado | Emitido, Recusado, Pendente, Cancelamento pendente |
| Recusado | Pendente, Descartado |
| Emitido | Cancelamento pendente |
| Cancelamento pendente | Cancelado, Emitido |

Nas telas, a situação aparece no domínio `med_health_receipt.receipt`, pela etiqueta de situação da base, nos cinco tons fixos (v6, #144):

| Código | Etiqueta | Tom |
|---|---|---|
| `in_review` | Em revisão | aviso |
| `pending` | Aguardando emissão | aviso |
| `sent` | No lote | marca |
| `issued` | Recibo emitido | sucesso |
| `rejected` | Recusado pela Receita | perigo |
| `cancel_pending` | Cancelamento pendente | aviso |
| `cancelled` | Cancelado | neutro |
| `discarded` | Descartado | neutro |

O CSV e o relatório do titular continuam com o nome curto da tabela acima.

Nada é apagado fisicamente.

## Acceptance

- A app ativa sobre o financeiro e a agenda, e o assistente de configuração cria o livro.
- Um segundo recibo para o mesmo pagamento é recusado pelo banco, inclusive na corrida.
- **Quem lê.**
  - Quem não lê o livro, ou é de outra organização, não lê nenhum recibo.
  - Quem lê o livro só vê os recibos dos caixas que lê ou os seus, como profissional.
- **Conferência.**
  - Sem configuração ligada, nenhum recibo nasce.
  - No modo com revisão, o recibo nasce "em revisão".
  - Pagador CNPJ fica sem recibo, com `payer_is_company`.
  - O evento entregue duas vezes gera um só aviso.
- **Configuração.** Só o profissional ou quem escreve um caixa altera a configuração; a alteração usa revisão (CAS).
- **Lote.** Sai no formato do manual, e os recibos passam a "enviado".
- **Resposta.**
  - A lista do lote inteiro emite todos os recibos de uma vez, e a mesma lista de novo não muda nada.
  - Outro dia, valor ou pessoa, um número repetido ou dois recibos possíveis deixam a linha de fora.
  - Um recibo que mudou depois da conferência, ou um número já usado, recusa a lista inteira.
  - Um PDF, o próprio lote ou um arquivo sem números é recusado com o motivo.
- **Número.** Registrar o número muda para "emitido" com CAS; revisão desatualizada é recusada.
- **Estorno.** Estorno de pendente descarta o recibo; estorno de emitido leva a "cancelamento pendente".
- **Relatório.** Os totais do mês batem com os recibos.
- **Retenção.** Anonimizar paciente com recibo emitido há 2 anos é vetado com o motivo; fora do prazo, não.

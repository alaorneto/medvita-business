# Repasse e rateio

A app divide a receita e as despesas da clínica entre os profissionais, por regra e por período.

- **Receita:** a parte de cada profissional nos procedimentos que ele executa (#55).
- **Despesas:** o rateio das despesas por um grupo de profissionais (#158), também por equipamento (#159).
- **Fechamento:** fecha cada período num registro selado e faz a conta a pagar do saldo positivo de cada um (#56, #57).
- **Demonstrativo:** cada profissional vê o seu, em tela e em PDF (#58).
- **Painel da conta:** a divisão de uma conta aparece no painel dela no Financeiro (#59).

## Contract

- **Serviço:** `PayoutService` em `service_api.py`, descrito em [service-api.md](service-api.md).
- **Contêiner:** `PayoutBook`, um por organização, dos gestores (grupos do Financeiro e da administração, escolhidos no passo de configuração).
- **Tabelas derivadas do livro:** membros, grupos, regras e percentuais; os avisos de pagamento e os fatos de equipamento; fechamentos e acertos.
- **Demonstrativo:** `Statement` é um `SecuredRecord` privado do usuário do profissional. Os perfis Médico e Profissional de saúde têm a leitura da tabela; o acesso por registro do núcleo faz que cada um leia só o seu. O profissional nunca lê o livro.
- **Autorização:** os métodos dos gestores pedem a leitura ou a alteração do livro. `my_statements`, `statement` e `statement_pdf` pedem a posse do demonstrativo. `charge_split` pede a alteração do livro e a leitura do caixa da conta.
- **Regra de receita:**
  - É de um profissional e tem, opcionalmente, o código do item da conta e o equipamento usado no atendimento.
  - A regra mais específica vence, nesta ordem: item e equipamento, só item, só equipamento, regra geral.
  - A base é o valor bruto ou o líquido da tarifa do pagamento.
  - Os beneficiários são membros do repasse. Cada um leva um percentual (em pontos-base) ou um valor fixo por unidade do item.
  - Os percentuais somam no máximo 100%; o que sobra é da clínica.
  - Duas regras ativas do mesmo profissional, item e equipamento nunca dividem um dia de vigência.
- **Regra de despesa:**
  - É de uma categoria de despesa do Financeiro e, opcionalmente, de um equipamento.
  - Divide pelos membros ativos de um grupo, de uma das formas abaixo.
  - A regra com equipamento vence a da categoria, e duas regras da mesma categoria e equipamento não se sobrepõem.
  - As despesas sem regra ficam com a clínica.

  | Forma | Como divide |
  |---|---|
  | Percentual | Os percentuais somam exatamente 100% |
  | Partes iguais | Igual para todos os membros do grupo |
  | Receita | Na proporção da receita partilhada de cada um no período; partes iguais quando ninguém teve receita |
  | Uso | Na proporção do uso do equipamento por profissional no período; sem uso, a despesa fica com a clínica |

- **Fechamento:**
  - **Receita:** os pagamentos e estornos avisados pelos eventos do Financeiro até o fim do período e ainda não fechados, pelo dia em que aconteceram. Um estorno posterior a um fechamento entra no seguinte como ajuste negativo.
  - **Leitura:** quem fecha lê as contas, os caixas e as agendas pelos serviços do Financeiro e da Agenda médica. A conta cujo caixa ou agenda ele não lê fica com a clínica e é contada em "contas sem leitura".
  - **Divisão da receita:** cada pagamento é dividido pelos itens da conta na proporção do total de cada um, e cada item pela regra em vigor no dia do pagamento.
  - **Despesas:** os pagamentos de contas a pagar do período, pelo dia pago, sem os estornados.
  - **Arredondamento:** toda divisão é em centavos inteiros pelo maior resto, exata e determinística.
  - **Saldo:** receita menos despesas, mais o saldo negativo do fechamento anterior. O positivo vira uma conta a pagar ao fornecedor do profissional (categoria "Serviços", origem `med_payout`). O negativo é levado ao próximo período, sem conta.
  - **Selo:** o fechamento é selado. Um período que começa no fim do último fechamento, ou antes dele, é recusado.
- **Eventos consumidos:**
  - `med_finance.payment_registered` e `med_finance.payment_reversed`.
  - `med_equipment.equipment_used` e `med_equipment.cost_recorded`, por um consumidor de todo evento que aceita só esses dois. A app não importa Equipamentos.
  - O evento repetido é ignorado pelo `sysid` do registro.
- **Equipamentos desligado:** a dimensão de equipamento some das telas, das regras aplicadas e do demonstrativo.
- **Exclusão:** nada é excluído. A regra sai por `is_active` ou pelo fim da vigência; o membro sai por `is_active`.

## Telas (#232)

- **Repasse** (Financeiro): "Fechamentos", com o período a fechar e a situação das contas a pagar, e "Profissionais e regras", uma parte por vez (receita, profissionais, grupos e despesas). Encerrar uma regra pede confirmação.
- **Fechar o período:** a página mostra quanto cada um recebe, as contas a pagar, os saldos e o que fica de fora antes do botão. A confirmação leva o `digest` da prévia: se um valor mudou, nada é fechado e a prévia nova aparece. O mesmo envio repetido devolve o fechamento já feito.
- **Meu repasse** (Meu trabalho): só o do próprio profissional. O período aberto só tem valor para quem lê os caixas de que ele depende; os demais veem que ele ainda não foi fechado.
- **Saldo baixado:** o valor baixado no Financeiro (`written_off`) não foi recebido e não entra no repasse.
- **Início:** a linha "Precisa de você" aparece a quem fecha o repasse, só com contagens.

## Checklist de app nova

| Item | Aqui |
|---|---|
| Perfis de acesso | Financeiro e Administração leem e alteram o livro; Médico e Profissional de saúde leem o próprio demonstrativo |
| Passo de configuração | "Repasse e rateio", ordem 62 |
| Tela de administração | Não se aplica: as regras ficam na página da app |
| Finalidade de consentimento | Não se aplica: nenhum tratamento por consentimento |
| Trava de retenção e dados do titular | Não se aplica: nenhum dado de paciente |
| Leitura na trilha | Não se aplica: nenhum conteúdo clínico |
| Origem de conta | `register_bill_origin` (Repasse e rateio) |
| Encaixes | O painel `med_finance.charge_panels` |
| Consumidores de evento | `med_finance.payment_registered`, `med_finance.payment_reversed`, e os de Equipamentos por `*` |
| Integração externa | Não se aplica |
| Conformidade | Linha em `docs/compliance.md` |

## Acceptance

- A regra do item vence a regra geral do profissional; vigências sobrepostas são recusadas.
- Percentuais acima de 100% são recusados; abaixo, o resto fica com a clínica.
- Profissional sem fornecedor ativo é recusado.
- R$ 10.000,01 em partes iguais entre 3 dá 3.333,34, 3.333,34 e 3.333,33.
- A regra de categoria e equipamento vence a só de categoria.
- Receita de R$ 5.000,00 menos R$ 2.000,00 de despesa dá saldo de R$ 3.000,00 e uma conta a pagar.
- O saldo negativo é levado ao próximo fechamento, sem conta.
- O fechamento selado não muda, e fechar o mesmo período de novo é recusado.
- O estorno depois do fechamento é ajuste do seguinte.
- O profissional não vê o demonstrativo de outro.
- 30 e 10 usos de um equipamento com R$ 4.000,00 de custo dão R$ 3.000,00 e R$ 1.000,00.
- O evento repetido é ignorado, e o de outra organização não chega a esta.
- Com Equipamentos desligado, a dimensão de equipamento some.
- O painel da conta mostra a divisão a quem cuida do repasse e se esconde de quem não cuida.

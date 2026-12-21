# Decisões: Pacotes

## 1. Como os pacotes, os planos e os orçamentos viram contas (#60)

## Context

O Financeiro do Medvita Core cobra consulta a consulta, e o paciente não tem crédito de sessões. A app precisa de três coisas:

- vender um pacote pago de uma vez e usado aos poucos;
- cobrar um plano por ciclo, sem ninguém lançar a conta;
- converter um orçamento aprovado numa conta.

A app só fala com o Financeiro e a Agenda pelos serviços e eventos deles.

## Decision

- **A conta é sempre do Financeiro:**
  - Venda e aprovação: `create_charge`, feita pela pessoa que vende e no caixa dela, com a origem `med_packages`.
  - Ciclo do plano: `create_charge_by_origin`, no sistema, que é o caminho do Financeiro para tarefas. A origem `cycle:<adesão>:<n>` faz a tarefa repetida achar a mesma conta.
  - O recebimento, o estorno e o recibo continuam no caixa.
- **O pacote não muda o preço da consulta:** a consulta do pacote não ganha conta zerada, porque o Financeiro não tem como saber que ela é do pacote. A sessão é usada quando a consulta é realizada, e a recepção não cobra de novo quem tem saldo (a aba mostra o saldo).
- **O tipo de consulta escolhe o pacote:** o evento traz o paciente, o tipo e o início. A sessão sai do pacote do mesmo tipo (ou de qualquer tipo) que vence antes.
- **O ciclo é contado a partir do início:** o ciclo `n` começa no início mais `n − 1` ciclos, com o fim de mês ajustado. A tarefa é pedida para o dia em que o ciclo começa e, ao rodar, faz todos os ciclos já começados, de modo que um atraso do worker não perde um ciclo.
- **O orçamento é impresso pela página:** a versão de impressão do navegador basta. O PDF do núcleo e a assinatura do paciente ficam de fora.

### Fora do escopo

- **Pagamento:** o débito automático e o cartão recorrente (Pagamento online).
- **Consulta do pacote:** a conta zerada ou abatida da consulta do pacote, que pede um ponto de extensão no Financeiro.
- **Orçamento:** a assinatura do paciente.

## Consequences

- O cancelamento do pacote ou do plano não estorna a conta: o reembolso é decisão do caixa.
- A recusa do Financeiro num ciclo (sem caixa padrão, por exemplo) fica no ciclo, e a conta daquele ciclo é feita no caixa.
- O preço do orçamento é o do dia em que ele foi feito, mesmo que a tabela mude até a aprovação.

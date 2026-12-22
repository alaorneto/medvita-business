# Decisões: Indicadores

## 1. A fonte de cada indicador (#25)

Situação: **aceita** em 21/12/2026, na implementação do epic #24.

## Context

Os indicadores não podem ler modelo de outra app nem guardar dado pessoal. Os eventos da agenda (`med_scheduling.appointment_*`) levam a agenda, o tipo, o início, o fim, a situação, o modo e, na versão 2 do cancelamento, o motivo e a origem, nunca o nome. Os eventos do financeiro levam a conta, a forma e o valor, mas não a consulta nem o profissional, e o consumidor roda sem ator: não lê a conta. O Financeiro já oferece o relatório de recebimentos de um período (`receipts_report`), com o líquido por forma e por profissional, e o de vencidos (`receivables`). A Agenda oferece a grade de cada agenda com o que já está tomado (`day_plan`) e a lista das consultas (`appointments`), sem a hora da marcação.

## Decision

- **Agenda pelos eventos.** Um consumidor por evento de consulta grava um fato por consulta (`AppointmentFact`), sem o paciente, e o atualiza a cada evento, só se a revisão da consulta for mais nova que a última aplicada. É a única fonte da hora da marcação (a antecedência) e do motivo do cancelamento.
- **Ocupação pela grade.** Lida na hora do `day_plan` de cada agenda, como o ator, em blocos de 62 dias.
- **Dinheiro pelos relatórios do Financeiro.** Nada desse dinheiro é guardado aqui: a página lê `receipts_report` e `receivables` como quem a abre. O total bate com o Financeiro por construção, o estorno e a conta cancelada já estão descontados, e quem não lê o financeiro não vê o dinheiro.
- **Granularidade.** O fato é por consulta, e o indicador é agregado no pedido, pelo período e pelas agendas que o ator lê. Não há tabela por dia: o volume de uma clínica cabe numa agregação indexada por organização, agenda e início.
- **Reprocessamento.** Os fatos contam da configuração em diante. O gestor importa o histórico de até 92 dias por vez, pelo `appointments` da agenda como ele; o fato importado não tem a hora da marcação nem o motivo, e um evento posterior o completa.
- **Retenção.** O fato não tem dado pessoal e fica enquanto houver o quadro; nada é excluído.
- **Convênios pelos eventos dele (#28).** A app é opcional, então não entra nas dependências nem é importada: um consumidor aceita os eventos `med_insurance.guide_issued` e `guide_reconciled`, que levam a situação da guia (faturado, pago, glosado), e grava um fato por guia (`InsuranceFact`). É o único dinheiro guardado aqui, porque o Financeiro não conhece a glosa. Só o vê quem lê algum caixa, como os outros valores.

## Consequences

- A antecedência e os motivos só valem para o que aconteceu depois da configuração.
- A região dos números (#232) faz, em cada um dos dois períodos, uma leitura da grade por agenda e duas do Financeiro; com muitas agendas e períodos longos, a região demora, e a página abre sem esperar por ela.
- Um registry de indicadores de outras apps não foi preciso: ninguém o pediu.

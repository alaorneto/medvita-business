# Decisões: Repasse e rateio

## 1. Como o repasse lê a receita, as despesas e o uso de equipamento (#54)

## Context

O repasse precisa de quatro coisas de outras apps:

- o que foi pago em cada conta e por quem o atendimento foi feito (Financeiro e Agenda médica);
- as despesas pagas no período (contas a pagar do Financeiro);
- o uso e o custo de cada equipamento (Equipamentos, uma app opcional);
- um lugar para pagar o profissional.

A regra da suíte é que uma app só lê outra pelo `service_api` dela e reage a ela pelos eventos. A app Equipamentos pode nem estar instalada.

## Decision

- **Receita pelos eventos, valores pelo serviço:**
  - Os consumidores de `payment_registered` e `payment_reversed` guardam só o aviso: o pagamento, a conta, o tipo, o valor e quando aconteceu.
  - No fechamento, a pessoa que fecha lê a conta, os itens, a tarifa e o atendimento pelo `FinanceService`.
  - A conta que ela não lê fica com a clínica e é contada em "contas sem leitura", para ser vista.
  - O aviso fechado ganha o fechamento: um estorno tardio é um aviso novo e cai no próximo período.
- **Despesas pelo relatório do Financeiro:**
  - `bill_payments_report` é a fonte, pelo dia pago, sem os pagamentos estornados.
  - Para a regra de equipamento, a conta é lida para saber se a origem é a app Equipamentos; o `origin_key` dela é o `sysid` do custo.
- **Equipamentos só pelos eventos:**
  - Um consumidor de todo evento (`"*"`) aceita só `equipment_used` e `cost_recorded`, para não depender do tipo de evento existir.
  - Os fatos guardam o equipamento, o rótulo, o atendimento, o profissional e a quantidade, sem paciente.
  - Com a app desligada (`ApplicationService.is_enabled`), as regras de equipamento não se aplicam e a dimensão some das telas.
- **Pagamento pelas contas a pagar:**
  - O profissional entra no repasse ligado a um fornecedor ativo, e o saldo positivo vira uma conta dele com a origem `med_payout`.
  - A conta recusada fica no acerto como código e pode ser pedida de novo.
- **Demonstrativo do profissional:**
  - É uma cópia dos números do acerto, privada do usuário do profissional e nunca alterada.
  - O profissional lê o próprio sem ler o livro; o acesso por registro do núcleo separa um do outro.
  - O PDF é um documento do núcleo, com o modelo `demonstrativo`.
- **Arredondamento:** toda divisão é pelo maior resto (`rules.largest_remainder`): exata, determinística, e o centavo do empate vai ao primeiro da ordem.

### Fora do escopo

- **Contábil e fiscal:** o lançamento contábil próprio do repasse (a conta a pagar já faz o título no livro) e a retenção de impostos do profissional.
- **Pagamento:** o pagamento automático da conta (Pix ou TED) e o adiantamento.
- **Regras:** regras por convênio ou plano de saúde (a fase 3 trata dos convênios) e metas de produção.

## Consequences

- O fechamento depende da leitura de quem fecha. Um gestor sem leitura de um caixa vê aquelas contas como "sem leitura", em vez de um número errado em silêncio.
- A dimensão de equipamento existe só com a app Equipamentos ligada, e só para os equipamentos que já tiveram evento.
- O demonstrativo é imutável: corrigir um período é o ajuste do período seguinte, nunca a edição do fechado.
- A regra em vigor é a do dia do pagamento: mudar a regra não muda o que já foi pago.

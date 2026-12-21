# Decisões: Estoque

## 1. Um livro por organização, com o saldo derivado das movimentações (#31)

## Context

A issue #32 pedia um contêiner por local de estoque. Com um contêiner por local:

- o catálogo de itens, que é da clínica toda, teria de morar em outro contêiner;
- o provedor de consumíveis do Prontuário teria de cruzar a leitura de cada local para cada profissional.

As outras apps desta suíte usam um livro por organização, compartilhado com grupos.

## Decision

- **Um contêiner, `StockBook`:** itens, locais, lotes, mínimos, movimentações e inventários derivam dele. O acesso por local fica fora desta versão.
- **O saldo nunca é gravado:**
  - É a soma das movimentações do item no local e no lote.
  - A movimentação não muda depois de gravada, e o erro se corrige com um ajuste.
  - Assim, o extrato explica o saldo, e não há o que dessincronizar.
- **Saldo negativo é aceito e marcado:** o consumo no atendimento aconteceu de fato, e recusá-lo esconderia a falta. A tela marca o saldo negativo.
- **O lote do consumo:** é o informado ou, para item com lote, o que vence antes entre os que têm saldo no local.
- **A referência do consumível leva o local e o item** (`<local>:<item>`): o profissional escolhe de onde sai, e o consumidor baixa sem perguntar.
- **O fechamento do inventário compara com o saldo no fechamento,** não com o da abertura: um consumo durante a contagem não é desfeito pelo ajuste.
- **A conta a pagar da compra é do Financeiro** (`create_bill` de quem registra a entrada, com a origem `med_inventory`). A recusa fica na entrada como código, e o saldo entra mesmo assim.
- **Os alertas são notificações do núcleo** para a organização, reconferidas na entrega contra a leitura do livro, com o item e o local e nunca uma pessoa.

### Fora do escopo

- **Acesso:** o acesso separado por local.
- **Compras:** a transferência entre locais (faz-se com dois ajustes), o pedido de compra e o custo médio.
- **Atendimento:** a cobrança do item consumido.

## Consequences

- Quem lê o livro lê o estoque de todos os locais.
- O desempenho do saldo depende do índice por item, local e lote. Um saldo de fechamento por período fica para quando o volume pedir.

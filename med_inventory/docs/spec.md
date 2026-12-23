# Estoque

A app guarda os materiais, os medicamentos e as vacinas da clínica por local e lote. Ela registra:

- a entrada por compra, com a conta a pagar (#33);
- o ajuste com motivo (#33);
- a baixa pelo atendimento (#34);
- os alertas de mínimo e de validade (#35);
- o inventário periódico (#36).

Os outros aplicativos leem e baixam o estoque pelo serviço (#37).

## Contract

- **Serviço:** `InventoryService` em `service_api.py`, descrito em [service-api.md](service-api.md).
- **Contêiner:** `StockBook`, um por organização.
  - A recepção e o Financeiro alteram o livro.
  - Os profissionais leem e registram o consumo no atendimento.
- **Tabelas derivadas do livro:**
  - itens (`IT000001`), locais, lotes e mínimos;
  - movimentações;
  - inventários (`IN000001`) e as linhas deles.
- **Saldo:** a soma das movimentações do item no local e no lote; nunca é gravado nem editado. A movimentação não muda depois de gravada: o erro se corrige com outra.
- **Lote:**
  - Um item com lote pede o número e a validade na primeira entrada daquele lote.
  - O lote conhecido mantém a validade, e uma validade diferente é recusada.
- **Entrada por compra (#33):**
  - Tem a quantidade, a data (nunca no futuro), o fornecedor, o valor em centavos, a categoria de despesa e o vencimento.
  - Ela pede ao Financeiro a conta a pagar, com a origem `med_inventory`.
  - A recusa do Financeiro fica na entrada como código, e o saldo entra mesmo assim.
- **Ajuste (#33):** quantidade com sinal e motivo obrigatório. Um item com lote pede o lote.
- **Consumo no atendimento (#34):**
  - **Oferta:** o provedor de consumíveis do Prontuário oferece, a quem lê o livro, cada item ativo com saldo em cada local ativo. A referência leva o local e o item.
  - **Baixa:** o consumidor de `med_records.items_consumed` baixa o item do local na data do atendimento. O lote é o informado ou, para item com lote, o que vence antes entre os que têm saldo.
  - **Repetição:** um item consumido baixa uma vez só, por restrição do banco.
- **Alertas (#35):** a tarefa diária `med_inventory.sweep` avisa a quem lê o livro:
  - o item abaixo do mínimo no local, uma vez, e de novo só depois de o saldo voltar ao mínimo;
  - o lote com saldo que vence em até 30 dias, uma vez.

  O aviso leva o código e o nome do item, o local ou o lote, e nunca uma pessoa.
- **Inventário (#36):**
  - **Abertura:** cria uma linha por item e lote com saldo no local, com o saldo do momento. Um local tem um inventário aberto no máximo.
  - **Fechamento:** a diferença entre o contado e o saldo no fechamento vira um ajuste ("Diferença de inventário"). A linha não contada não muda nada. O inventário é selado.
- **Outros aplicativos (#37):** `items`, `lots`, `stock` e `consume`.
  - `consume` baixa com a origem da app (`origin_app` e `origin_key`), uma vez por origem.
  - O lote é o informado ou o que vence antes.
- **Exclusão:** nada é excluído. O item e o local saem por `is_active`, e o local com saldo não fecha.

## Telas (#232)

- **Estoque** (Gestão ou, para quem recebe no balcão, Balcão): os vencidos e os abaixo do mínimo primeiro, cada um com a entrada ou o ajuste já preenchido; a busca vai por `POST`.
- **Movimentos do item:** o saldo depois de cada movimento, num local ou em todos.
- **Itens e locais:** as abas Itens, Locais e Mínimos (`?part=`).
- **Fechar o inventário:** "Revisar contagem" grava e mostra o ajuste de cada linha. A confirmação leva o `digest` da prévia: se a contagem ou o saldo mudou, nada é fechado e as diferenças novas aparecem.
- **Início:** a linha "Precisa de você" aparece a quem registra, só com contagens.

## Checklist de app nova

| Item | Aqui |
|---|---|
| Perfis de acesso | Recepção e Financeiro alteram o livro; médicos e profissionais de saúde leem |
| Passo de configuração | "Estoque", ordem 66 |
| Tela de administração | Não se aplica: os itens e locais ficam na página da app |
| Finalidade de consentimento | Não se aplica: nenhum dado pessoal |
| Trava de retenção e dados do titular | Não se aplica: nenhum dado pessoal; as contas seguem o prazo do Financeiro |
| Leitura na trilha | Não se aplica: nenhum conteúdo clínico |
| Origem de conta a pagar | `register_bill_origin` (Estoque) |
| Provedor de consumíveis | `med_inventory.stock` no Prontuário |
| Consumidores de evento | `med_records.items_consumed` |
| Tarefas | `med_inventory.sweep`, diária |
| Notificações | `med_inventory.below_minimum` e `med_inventory.lot_expiring` |
| Integração externa | Não se aplica |
| Conformidade | Linha em `docs/compliance.md` |

## Acceptance

- O saldo é a soma das movimentações.
- A entrada cria a conta a pagar, e o ajuste sem motivo é recusado.
- Assinar o atendimento baixa o lote, e o evento repetido não baixa duas vezes.
- O saldo abaixo do mínimo avisa uma vez.
- Fechar o inventário lança os ajustes.
- Uma app de teste baixa um lote pelo serviço.

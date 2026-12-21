# Pacotes

A app vende três coisas, e cada uma vira conta no Financeiro do Medvita Core:

- **Pacote de sessões (#61):** pré-pago; cada consulta realizada usa uma sessão.
- **Plano recorrente (#62):** uma conta por ciclo, até o cancelamento.
- **Orçamento de procedimentos (#63):** vira conta quando o paciente aprova.

A aba **Pacotes** da página do paciente mostra o saldo de cada um (#64).

## Contract

- **Serviço:** `PackagesService` em `service_api.py`, descrito em [service-api.md](service-api.md).
- **Contêiner:** `PackageBook`, um por organização. A recepção e o Financeiro leem e alteram; outros grupos podem só ler, escolhidos no passo de configuração.
- **Tabelas derivadas do livro:** produtos, pacotes vendidos e sessões usadas; adesões e ciclos; orçamentos e linhas.
- **Autorização:** os métodos pedem a leitura ou a alteração do livro e a leitura do paciente (`PatientService.header`). A venda do pacote e a aprovação do orçamento pedem também a alteração no caixa padrão, porque fazem a conta pelo `FinanceService.create_charge`.
- **Pacote:**
  - **Produto:** tem o número de sessões (1 a 200), a validade em dias (zero é sem validade), o valor e, opcionalmente, o tipo de consulta a que serve.
  - **Venda:** guarda uma cópia do produto e faz a conta confirmada com a origem `med_packages`.
  - **Consumo:** o consumidor de `med_scheduling.appointment_completed` usa uma sessão do pacote que serve à consulta. O pacote serve quando está ativo, tem sessão, não venceu no dia da consulta e é do tipo dela ou de qualquer tipo. Entre os que servem, vale o que vence antes. Uma consulta usa uma sessão no máximo; o evento repetido não muda nada.
  - **Situação:** ativo, esgotado, vencido ou cancelado. O cancelado não é mais usado, e a conta fica com o Financeiro.
- **Plano recorrente:**
  - O produto tem o valor e o ciclo de 1 a 12 meses.
  - A adesão tem o início, que pode ser até 31 dias antes de hoje; o mesmo paciente não tem duas adesões ativas ao mesmo plano.
  - O ciclo `n` vai do início mais `n − 1` ciclos até o dia anterior ao seguinte; o dia 31 cai no último dia do mês curto.
  - A tarefa `med_packages.cycle` roda no dia em que cada ciclo começa, no sistema. Ela faz a conta de todo ciclo já começado por `FinanceService.create_charge_by_origin`, com a origem `cycle:<adesão>:<n>`, e pede a tarefa do ciclo seguinte.
  - Cada ciclo gera uma conta só, mesmo se a tarefa rodar de novo. A adesão cancelada não gera mais. A recusa do Financeiro fica no ciclo como código.
- **Orçamento:**
  - Tem de 1 a 30 linhas, do item da tabela de preços (com o valor em vigor no dia) ou livres, com quantidade e desconto.
  - Leva o número `OR000001` e a validade de hoje a um ano.
  - Aprovado, grava quem registrou, quando e como o paciente aprovou, e vira uma conta com as mesmas linhas e a origem `med_packages`.
  - O vencido não é aprovado, e o aprovado não é aprovado de novo.
  - A página do orçamento tem a versão para imprimir.
- **Aba do paciente:** o encaixe `med_patients.tabs` aparece para quem lê o livro e o paciente.
- **Exclusão:** nada é excluído. O produto sai por `is_active`; o pacote, a adesão e o orçamento, pela situação.

## Checklist de app nova

| Item | Aqui |
|---|---|
| Perfis de acesso | Recepção e Financeiro leem e alteram o livro |
| Passo de configuração | "Pacotes", ordem 64 |
| Tela de administração | Não se aplica: os produtos ficam na página da app |
| Finalidade de consentimento | Não se aplica: nenhum tratamento por consentimento |
| Trava de retenção e dados do titular | Não se aplica: o contrato e as contas seguem o prazo fiscal do Financeiro |
| Leitura na trilha | Não se aplica: nenhum conteúdo clínico |
| Origem de conta | `register_charge_origin` (Pacotes) |
| Encaixes | A aba `med_patients.tabs` |
| Consumidores de evento | `med_scheduling.appointment_completed` |
| Tarefas | `med_packages.cycle` |
| Integração externa | Não se aplica |
| Conformidade | Linha em `docs/compliance.md` |

## Acceptance

- A consulta realizada usa uma sessão; o pacote esgotado ou vencido não é usado.
- Cada ciclo gera uma conta só, mesmo com a tarefa repetida; o plano cancelado não gera mais.
- O orçamento aprovado vira uma conta com as mesmas linhas; o vencido não é aprovado, e o aprovado não é aprovado de novo.
- A aba do paciente mostra o saldo correto, e quem não lê o livro não a vê.

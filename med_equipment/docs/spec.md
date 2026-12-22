# Equipamentos

O inventário dos aparelhos da clínica, do recebimento à baixa: a ficha, o ciclo de vida, os planos de manutenção e calibração, as ordens de serviço, o uso no atendimento e o custo. Os requisitos, as fontes e o que fica de fora estão em [adr.md](adr.md); o contrato do serviço está em [service-api.md](service-api.md).

## Contract

**Dependências.** Todas pelo `service_api` de cada app:

- **Agenda médica:** o responsável, o recurso da agenda, o bloqueio e o liga-desliga desse recurso;
- **Prontuário:** o item consumível e o aviso do item consumido;
- **Financeiro:** o fornecedor, as categorias de despesa e a conta a pagar;
- **Pacientes:** o passo de configuração e o relógio da clínica.

O bloqueio de sala e o aviso do item consumido pedem o Medvita Core 0.25.

**Tabelas.** Tudo deriva do livro, e nenhuma tabela tem dado de paciente.

| Tabela | O que guarda |
|---|---|
| `EquipmentBook` | O contêiner, um por organização |
| `Equipment` | A ficha |
| `EquipmentEvent` | A linha do tempo |
| `MaintenancePlan` | Os planos |
| `ServiceOrder` | As ordens, seladas ao fechar |
| `EquipmentUse` | O uso por item consumido |
| `Cost` | Os custos enviados às contas a pagar |
| `ExportLog` | As exportações |

**Acesso.**

- **Livro.** O passo "Equipamentos" do assistente de configuração cria o livro. Ele dá leitura e alteração aos grupos que cadastram (vem marcado o do perfil Recepção) e só leitura aos que consultam (vêm marcados Profissional de saúde e Médico).
- **Ler e alterar.** Ler qualquer coisa pede leitura no livro. Cadastrar, mudar o estado, cadastrar plano, abrir e fechar ordem, anexar e lançar custo pedem alteração no livro.
- **Conta a pagar.** Pede também alteração na carteira do fornecedor, no financeiro.
- **Recusa.** Outra organização e quem não está no livro recebem 404.

**Ficha e ciclo de vida (#152).**

- Os campos e os estados são os do ADR.
- O código patrimonial vem da numeração do núcleo (`EQ000001`).
- O número de série é único no livro, e o registro na Anvisa tem 11 dígitos.
- O recurso da agenda precisa ser do tipo `equipment` e de uma só ficha.
- Inativar ou baixar desliga o recurso, e voltar ao uso o religa, por tarefa do sistema.

**Planos (#153).**

- **Tipos:** preventiva, calibração, segurança elétrica e qualificação.
- **Periodicidade:** em dias, meses ou usos, com o executor previsto (equipe interna ou fornecedor) e a antecedência do aviso.
- **Próxima data:** parte da última execução ou, antes dela, da data de início.
- **Situação:** "Em dia", "A vencer" e "Vencido"; "Suspenso" com o equipamento inativo.
- **Onde aparece:** o quadro "Manutenção e calibração" do painel inicial mostra os planos vencidos e a vencer do livro do ator. A ficha mostra a situação do pior plano ativo.

**Ordens de serviço (#154).**

- **Abrir:**
  - a ordem recebe um número do núcleo (`OS000001`);
  - o equipamento passa para manutenção;
  - o recurso fica bloqueado na agenda desde a abertura, e nenhuma consulta é marcada com ele.
- **Fechar:**
  - leva a data da execução, o resultado, o laudo e os custos;
  - sela a ordem;
  - reprograma o plano;
  - libera o bloqueio.
- **Depois do fechamento:** aprovado devolve o equipamento ao uso, e reprovado o deixa inativo.
- **Calibração:** só fecha aprovada com o certificado anexado.

**Uso no atendimento (#155).**

- **Oferta:** os equipamentos em uso aparecem como item consumível do Prontuário, na unidade "uso".
- **Registro:** o consumidor de `med_records.items_consumed` grava um uso por item e soma ao contador do equipamento.
- **Evento:** `med_equipment.equipment_used` leva o equipamento com o nome e o código, o atendimento, a consulta (quando o atendimento veio da agenda), o profissional, a quantidade e a hora. Nunca leva o paciente.

**Custos (#156).**

- A aquisição e cada ordem fechada com custo e categoria geram uma conta a pagar no financeiro, pela origem `med_equipment` e a chave do custo.
- A recusa do financeiro (um fornecedor inativo, por exemplo) fica no custo como código, com "Tentar de novo"; o fechamento da ordem não se perde.
- A depreciação é linear e mensal, pela vida útil e pelo valor residual.
- O evento `med_equipment.cost_recorded` leva o equipamento, a origem, a categoria e o valor.

**Lista e exportação (#157).**

- A lista filtra por situação, tipo, local e situação dos planos.
- Há dois CSV: o do inventário, com a próxima data de cada plano, e o das ordens abertas num período.
- O nome do arquivo traz só a lista e a data.
- Cada exportação grava quem exportou, o período e o número de linhas.

## Telas (#232)

- **Equipamentos** (Gestão): os parados e os vencidos primeiro, com há quantos dias, a ordem aberta e quantas consultas marcadas usam o aparelho; a busca vai por `POST`.
- **Ficha:** as abas Ficha, Planos, Ordens, Custos, Arquivos e Histórico (`?tab=`), uma por vez.
- **Abrir a ordem, fechar a ordem e dar baixa** têm página própria, com o efeito escrito antes do botão. A ordem fechada é selada.
- **Início:** a linha "Precisa de você" aparece a quem cadastra, só com contagens.

## Checklist de app nova

| Item | Aqui |
|---|---|
| Perfis de acesso | Recepção lê e altera o livro; Médico, Profissional de saúde e Financeiro leem |
| Passo de configuração | "Equipamentos", ordem 60 |
| Tela de administração | Não se aplica: a app não tem configuração da organização |
| Finalidade de consentimento | Não se aplica: nenhum tratamento por consentimento |
| Trava de retenção e dados do titular | Não se aplica: nenhum dado de paciente |
| Leitura na trilha | Não se aplica: nenhum conteúdo clínico |
| Origem de conta | `register_bill_origin` (Equipamentos) |
| Encaixes | O quadro do painel inicial e o item consumível do Prontuário |
| Consumidores de evento | `med_records.items_consumed` |
| Integração externa | Não se aplica |
| Conformidade | Linha em `docs/compliance.md` |

## Acceptance

- A app ativa sobre a Agenda médica, o Prontuário, o Financeiro e os Pacientes, e o assistente de configuração cria o livro.
- **Ficha.** O código patrimonial é sequencial. Um número de série repetido no livro é recusado, e um registro na Anvisa fora de 11 dígitos também.
- **Quem lê.** Outra organização recebe 404. Quem só lê vê a ficha sem as ações, e o serviço o recusa ao alterar.
- **Ciclo de vida.** Cada passo fica na linha do tempo. A baixa pede o motivo e é final. Inativar desliga o recurso da agenda.
- **Plano.** Um plano de 6 meses iniciado em 10/01/2026 vence em 10/07/2026. Um plano de 500 usos com 500 usos está vencido. O painel lista os planos vencidos e a vencer.
- **Ordem.** Com a ordem aberta, a agenda recusa a consulta com o equipamento (`room_unavailable`); fechada, aceita de novo.
  - A ordem fechada é selada.
  - A calibração sem certificado não fecha aprovada.
  - Uma ordem reprovada deixa o equipamento inativo.
- **Custo.**
  - Uma ordem de R$ 1.500,00 com fornecedor e categoria gera uma conta a pagar com a origem da app, uma só.
  - Com o fornecedor inativo, a ordem fecha e o custo guarda o erro.
  - R$ 12.000,00 em 60 meses depreciam R$ 200,00 por mês.
- **Uso.** O atendimento assinado com o equipamento como item consumido conta um uso no equipamento, sem o paciente.
- **Exportação.**
  - O CSV do inventário e o das ordens do período têm no nome só a lista e a data.
  - Uma célula que começa por `=`, `+`, `-` ou `@` nunca vira fórmula.
  - Cada exportação fica registrada.

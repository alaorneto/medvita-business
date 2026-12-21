# Convênios

A app fatura as consultas pagas por convênio no padrão TISS da ANS. Nesta etapa (#106, #107):

- **Operadoras e tabelas (#106):** a clínica cadastra as operadoras pelo registro na ANS e a tabela de preço de cada uma, por procedimento TUSS.
- **Carteirinha:** a carteirinha do paciente continua no cadastro do Medvita Core; a app a lê pelo `PatientService` e a liga à operadora do mesmo registro ANS. O painel **Convênios** do Resumo do paciente mostra a carteirinha a quem lê o paciente.
- **Tabela TUSS:** global, como a CID-10 do prontuário, carregada pelo operador da plataforma com o comando `load_insurance_tuss`.
- **Guias (#107):** a consulta de convênio realizada vira uma guia de consulta ou SP/SADT, e cada guia emitida vira uma conta do Financeiro com a origem `med_insurance`.

O lote XML (#108), o demonstrativo e as glosas (#109), a conciliação (#110) e o webservice das operadoras (#111) vêm depois.

## Contract

- **Serviço:** `InsuranceService` em `service_api.py`, descrito em [service-api.md](service-api.md).
- **Contêiner:** `InsuranceBook`, um por organização. O Financeiro lê e altera; a recepção só lê. Outros grupos são escolhidos no passo de configuração.
- **Tabelas derivadas do livro:** operadoras, tabelas de preço, preços e guias.
- **Tabela global:** `TussProcedure` (código de 8 dígitos, termo, versão `AAAAMM`, `listed`).
- **Autorização:** os métodos pedem a leitura ou a alteração do livro. As carteirinhas pedem a leitura do paciente (`PatientService.coverages`). A emissão pede também a leitura da consulta e do paciente e a alteração no caixa padrão, porque faz a conta pelo `FinanceService.create_charge`.
- **Operadora:**
  - Tem o registro ANS (6 dígitos, um por organização), o nome, o CNPJ (com os dígitos verificadores) e o prazo de pagamento em dias (0 a 180, padrão 30).
  - Sai por `is_active`; a desativada não recebe guias novas, e as guias dela ficam.
- **Tabela de preço:**
  - É de uma operadora, para um plano (escrito como na carteirinha) ou, sem plano, para todos.
  - Uma tabela ativa por operadora e plano; o plano é comparado sem acento, maiúsculas nem espaços repetidos.
  - Cada preço é de um código da tabela TUSS carregada, em centavos, um por código. A guia emitida guarda o valor que tinha.
- **Carteirinha (`patient_cards`):** cada convênio do paciente no Medvita Core, com a operadora a que vai: a do mesmo registro ANS e, sem registro na carteirinha, a única do mesmo nome. A operadora só aparece para quem lê o livro.
- **Carga da TUSS (`load_insurance_tuss <arquivo> --version AAAAMM [--confirm]`):**
  - O arquivo é `código;termo` ou `código;termo;início;fim`, com cabeçalho opcional, em UTF-8 ou Windows-1252. O início e o fim da vigência do termo (`DD/MM/AAAA` ou `AAAA-MM-DD`; o fim pode ficar vazio) são os da TUSS: a guia usa o código em vigor no dia do atendimento.
  - O arquivo inteiro é conferido antes de gravar: código de 8 dígitos, termo de 1 a 300 caracteres, datas válidas e o fim depois do início, sem código repetido, até 100 mil linhas e 20 MB. A primeira linha inválida recusa tudo, e a mensagem diz a linha, nunca o conteúdo.
  - Sem `--confirm`, só confere. Com ele, grava numa transação: cria e atualiza; o código que saiu da versão nova fica com `listed` falso.
- **Guia (ADR 1 e 2):**
  - **Pendente:** o consumidor de `med_scheduling.appointment_completed` roda sem ator. Ele lê `SchedulingService.appointment_notice` e, quando a forma de pagamento da consulta é `insurance`, grava a guia "a conferir" com o paciente, a consulta, o profissional, o dia (no relógio da clínica) e o código de faturamento do tipo de consulta. Consulta particular ou cortesia não gera nada. Uma consulta tem uma guia só, e o evento repetido não muda nada.
  - **Emissão (`issue_guides`):** quem fatura confere as guias pendentes, das mais antigas para as mais novas, até 50 por vez. Para cada uma, a app lê, como essa pessoa:
    - a carteirinha pela qual a consulta foi marcada (`coverage_id` da consulta e `PatientService.coverages`);
    - a operadora da carteirinha;
    - o termo TUSS do código de faturamento;
    - o preço da tabela do plano da carteirinha ou, sem ele, da tabela geral da operadora.
  - **Guia emitida:** recebe o número da sequência `med_insurance.guide` (8 dígitos; o `numeroGuiaPrestador` do TISS aceita até 20) e cópias da carteirinha (número de até 20 caracteres, plano e validade; a guia TISS não leva o nome do beneficiário), do procedimento e do profissional (nome, código TISS do conselho, número e UF em letras; a conversão para o código IBGE do `dm_UF` é do lote, #108). A conta é confirmada no caixa padrão, com a operadora como pagadora, o vencimento pelo prazo da operadora e a origem `guide:<sysid>`. Emitir de novo nunca faz outra conta.
  - **Motivos da espera:** a guia que não se completa fica pendente com o motivo: sem carteirinha na consulta, carteirinha vencida no dia, número da carteirinha acima de 20 caracteres, operadora não cadastrada, código fora da TUSS, código fora da vigência no dia, procedimento sem preço ou recusa do Financeiro. A guia de consulta ou paciente que a pessoa não lê fica para quem lê.
  - **Tipo:** guia de consulta para os códigos TUSS 10101012 e 10101020 (consulta eletiva no consultório e no domicílio); guia SP/SADT para qualquer outro (ADR 2).
  - **Situações:** a conferir (`warning`), emitida (`success`) e descartada (`neutral`), por `register_status`. A guia pendente pode ser descartada; a emitida não.
- **Retenção:** a guia emitida nos últimos 5 anos impede anonimizar o paciente (faturamento e demonstrativos, [conformidade](../../docs/compliance.md)).
- **Dados do titular:** o relatório lista cada guia que quem pede lê, com o dia, o número, a situação e a operadora.
- **Exclusão:** nada é excluído. A operadora e a tabela saem por `is_active`, o preço por exclusão lógica, a guia pela situação.

## Checklist de app nova

| Item | Aqui |
|---|---|
| Perfis de acesso | Financeiro lê e altera o livro; Recepção só lê |
| Passo de configuração | "Convênios", ordem 62 |
| Tela de administração | Não se aplica: as operadoras e tabelas ficam na página da app |
| Finalidade de consentimento | Não se aplica: o faturamento é execução de contrato |
| Trava de retenção | `med_insurance.billing_keeping`, 5 anos da guia emitida |
| Dados do titular | `med_insurance.guides` |
| Leitura na trilha | Não se aplica nesta etapa: a guia ainda não leva CID nem conteúdo do prontuário (ADR 1) |
| Origem de conta | `register_charge_origin` (Convênios) |
| Encaixes | O painel `med_insurance.cards` em `med_patients.summary` |
| Consumidores de evento | `med_scheduling.appointment_completed` |
| Integração externa | Não nesta etapa (#111 começa por ADR) |
| Conformidade | Linha em `docs/compliance.md` |

## Acceptance

- O painel Convênios do paciente mostra a carteirinha a quem lê o paciente, e a de outra organização não aparece.
- A carga inválida da TUSS aborta inteira; a válida cria e atualiza, e o código que saiu fica fora da lista.
- Concluir a consulta de convênio gera uma guia, e emiti-la gera uma conta com a origem da app.
- O evento repetido e a emissão repetida não duplicam a guia nem a conta; a consulta particular não gera nada.

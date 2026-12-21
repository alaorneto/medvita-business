# Decisões: Convênios

## 1. A guia nasce na consulta e é emitida por quem fatura (#107)

## Context

O consultório quer que a consulta de convênio realizada vire guia e conta sem ninguém lançar à mão. A guia precisa da carteirinha pela qual a consulta foi marcada: o número, o titular, o plano e a operadora.

O Medvita Core avisa a consulta realizada pelo evento `med_scheduling.appointment_completed`. O consumidor do evento roda em contexto de sistema, sem ator. Ali só valem os métodos `allow_system`:

- `SchedulingService.appointment_notice` dá a forma de pagamento (`payment_kind`), o código de faturamento e o profissional, mas não a carteirinha (`coverage_id`).
- `PatientService.coverages` pede quem lê o paciente.

O caminho do Financeiro para tarefas, `create_charge_by_origin`, não tem pagador. Ele também recusa a conta ligada a uma consulta de convênio.

## Decision

- **Pendente no evento, emitida por quem lê:** é o padrão do Medvita Core para consumidores (`docs/extension-points.md`), como na Receita Saúde e na NFS-e.
  - O consumidor grava a guia "a conferir" só para `payment_kind` igual a `insurance`, com o que o aviso da consulta dá.
  - O botão "Conferir N guias" da página da app chama `issue_guides`. Essa pessoa lê a consulta e a carteirinha pelos serviços do Core, e a app copia os dados para a guia.
- **A conta é do Financeiro:**
  - Ela sai de `create_charge`, feita pela pessoa que emite, no caixa padrão dela.
  - A conta leva a operadora como pagadora (nome e CNPJ), o vencimento pelo prazo da operadora e a origem `guide:<sysid>`. A origem faz a emissão repetida achar a mesma conta.
  - A conta não leva a consulta (`appointment_id`), porque o Financeiro só liga conta a consulta particular.
- **A guia guarda uma cópia:** o número da carteirinha, o titular, o plano, a validade, o termo TUSS, o valor e o profissional são copiados na emissão. A guia é o documento que a operadora recebe: ela não muda quando o cadastro muda depois.
- **Sem CID nesta etapa:** a indicação clínica é opcional na guia de consulta, e o Financeiro, que fatura, não lê o prontuário. Quando a guia levar CID, ela entra na trilha de leitura (`record_read`) e no perfil que lê o prontuário.

### Consequences

- Entre a consulta e a emissão há um passo de quem fatura. Ele também é a conferência que o faturista faz antes do lote.
- A conta de convênio aparece no Financeiro do paciente, com a operadora como pagadora, porque o Core não tem conta a receber de terceiro.

### Fora do escopo

- Emitir no próprio evento: pede ao Medvita Core uma leitura de sistema da carteirinha da consulta.
- Uma conta a receber da operadora fora do saldo do paciente: pede um ponto de extensão no Financeiro.

## 2. Guia de consulta ou SP/SADT (#107)

## Context

O padrão TISS tem a guia de consulta, para a consulta eletiva, e a guia SP/SADT, para os serviços profissionais e de apoio: exames, terapias, pequenos procedimentos e o atendimento de urgência. O tipo de consulta do Core tem um código de faturamento, que a app trata como código TUSS. O Core não tem outro dado que diga a guia.

## Decision

- Os códigos TUSS 10101012 (consulta em consultório) e 10101020 (consulta em domicílio) vão na guia de consulta.
- Qualquer outro código vai na guia SP/SADT, inclusive o 10101039 (consulta em pronto-socorro), que é atendimento de urgência.
- A regra é a constante `CONSULTATION_CODES` de `services.py`. O tipo é decidido de novo na emissão, a partir do código.

## 3. A tabela TUSS é global e carregada pelo operador (#106)

## Context

A TUSS (tabela 22, procedimentos e eventos em saúde) é da ANS e igual para todas as clínicas. O Medvita Core guarda a CID-10 global e só os exames laboratoriais da TUSS (grupo 4.03), para os pedidos de exame. Para faturar, é preciso a tabela inteira.

## Decision

- **Tabela global:** `TussProcedure` é global, só leitura nas organizações, como a CID-10. Ela é gravada só pelo comando `load_insurance_tuss`, que abre o contexto de sistema sem organização que o núcleo aceita para tabela global.
- **Sem arquivo no repositório:** o operador baixa o arquivo da ANS e aponta o comando para ele. O comando recebe a versão `AAAAMM`.
- **Tudo ou nada:** o arquivo inteiro é conferido antes de gravar, numa transação, e a primeira linha inválida recusa tudo.
- **Nada some:** o código que sai de uma versão nova fica com `listed` falso, para os preços e as guias que o usam.
- **Nome do comando:** `load_insurance_tuss`, e não `load_tuss`, que é o comando dos exames do Prontuário.
- **Vigência:** o termo guarda o início e o fim de vigência da TUSS, quando o arquivo os traz. A guia só usa o código em vigor no dia do atendimento, como pede o Componente Organizacional do TISS.
- **Preço só de código carregado:** sem a tabela carregada, nenhum preço entra e nenhuma guia é emitida. As páginas avisam disso.

## 4. O que a guia guarda para o TISS 04.03.00 (#107)

## Context

O lote XML (#108) segue os XSD do TISS 04.03.00. A guia emitida aqui precisa guardar o que o lote vai escrever, nos limites do padrão.

## Decision

- **Limites do padrão:**
  - O número da guia (`numeroGuiaPrestador`) tem 8 dígitos, abaixo do limite de 20.
  - O registro ANS da operadora tem exatamente 6 dígitos.
  - O número da carteirinha (`numeroCarteira`) tem até 20 caracteres; a carteirinha mais longa deixa a guia pendente, com o motivo.
- **Sem o nome do beneficiário:** a guia não leva o nome do beneficiário, e a app não o copia.
- **Profissional:**
  - O conselho é guardado no código do TISS (`conselhoProfissional`: 02 COREN, 04 CRFa, 05 CREFITO, 06 CRM, 07 CRN, 08 CRO, 09 CRP, 10 Outros).
  - O número do conselho é copiado como está.
  - A UF fica em letras, como a tela mostra. A conversão para o código IBGE de `dm_UF` (35 para SP) é do lote.
- **TUSS:** o termo guarda a vigência, e a guia só usa o código em vigor no dia do atendimento (ADR 3).

### Perguntas abertas

- **`tipoAtendimento` 23:** o XSD aceita o valor 23, mas não lhe dá nome. Ele fica fora das escolhas até a ANS o descrever. O 05 (Exames) aparece só nos comentários do XSD e é recusado pela validação.
- **CBO-S:** o `dm_CBOS` é uma lista fechada, e o profissional do Medvita Core não tem o CBO-S, só a especialidade em texto. Ele entra com o lote (#108), por um campo da app ou do Core.
- **Domínios do lote:** `tipoConsulta`, `caraterAtendimento`, `regimeAtendimento`, `indicacaoAcidente` e `codigoTabela` são do lote (#108). A guia de consulta só leva consulta eletiva (ADR 2).
- **Contratado:** o CNES (até 7 dígitos) e o código do prestador na operadora são da clínica e do contrato com cada operadora. Eles entram com o lote.

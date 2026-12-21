# Decisões: Convênios

## 1. A consulta realizada emite a guia e a conta (#107)

## Context

O consultório quer que a consulta de convênio realizada vire guia e conta sem ninguém lançar à mão. A guia precisa da carteirinha pela qual a consulta foi marcada: o número, o plano, a validade e a operadora.

O Medvita Core avisa a consulta realizada pelo evento `med_scheduling.appointment_completed`. O consumidor do evento roda em contexto de sistema, sem ator, e só usa os métodos que aceitam `actor=None`. Desde alaorneto/medvita-core#450, o Core oferece o que falta para emitir ali:

- `SchedulingService.appointment_notice`, com a forma de pagamento, o código de faturamento, o profissional (o id e o nome) e o `coverage_id`;
- `PatientService.coverage(actor=None, coverage_id=...)`, que dá a carteirinha;
- `FinanceService.create_charge_by_origin`, que aceita o pagador;
- a origem de conta com `third_party=True`, que fica fora do saldo do paciente.

O conselho do profissional continua sem leitura de sistema: `SchedulingService.professional` pede um ator.

## Decision

- **Emitida no evento:** o consumidor só trata a consulta com `payment_kind` igual a `insurance`. Ele cria a guia e a emite na hora:
  - lê a carteirinha da consulta;
  - acha a operadora, o termo TUSS em vigor no dia e o preço;
  - copia os dados para a guia, faz a conta e dá o número da guia, pela sequência do núcleo, sem ator.
  - `issued_by` fica vazio, porque não houve pessoa.
- **Um caminho só:** o consumidor e `issue_guides` chamam a mesma função, `complete_guide`.
  - A pessoa que fatura usa `issue_guides` para tentar de novo, depois de corrigir a causa (cadastrar a operadora, renovar a carteirinha, dar o preço).
  - Nos dois caminhos, a origem `guide:<sysid>` garante uma conta por guia: o Financeiro tem a restrição única por origem, e as duas chamadas devolvem a conta que já existe.
- **O que não se completa espera:**
  - A guia fica "a conferir" com o motivo, e o consumidor nunca falha nem é repetido por isso.
  - A recusa do Financeiro roda num savepoint e vira o motivo (`finance_refused` ou `finance:<código>`), sem desfazer a transação do consumidor.
  - O evento repetido só tenta de novo a guia ainda pendente.
- **A fila não trava:**
  - `issue_guides` toma primeiro as guias sem motivo, depois as tentadas há mais tempo (`tried_at`).
  - Ela passa pelas que continuam presas até emitir `limit` guias ou olhar dez vezes `limit` (no máximo 200).
  - Assim, guias presas para sempre (consulta marcada sem carteirinha) não escondem as mais novas.
- **A conta é do Financeiro:**
  - A conta leva a operadora como pagadora (nome e CNPJ), o vencimento pelo prazo da operadora e o item TUSS com o valor da tabela.
  - A origem `med_insurance` é registrada como de terceiro: a conta é recebível da clínica, mas não entra no saldo do paciente.
  - A conta não leva a consulta (`appointment_id`), porque o Financeiro só liga conta a consulta particular.
- **O conselho vem depois:**
  - A guia emitida no evento leva o nome do profissional, do aviso da consulta, mas não o conselho.
  - O conselho é copiado quando uma pessoa chama `issue_guides` ou monta o lote (`fill_councils`), lido como essa pessoa.
  - Só os campos do profissional mudam; o resto da guia emitida fica como estava.
- **A guia guarda uma cópia:** o número da carteirinha, o plano, a validade, o termo TUSS, o valor e o profissional são copiados na emissão. A guia é o documento que a operadora recebe e não muda quando o cadastro muda depois.
- **Sem CID nesta etapa:** a indicação clínica é opcional na guia de consulta, e o Financeiro, que fatura, não lê o prontuário. Quando a guia levar CID, ela entra na trilha de leitura (`record_read`) e no perfil que lê o prontuário.

### Consequences

- A guia e a conta saem sem passo manual. O faturista só cuida das guias que esperam um motivo.
- A guia emitida no evento fica sem conselho até a primeira ação de uma pessoa; o lote (#108) a completa ou a bloqueia com o motivo.
- O app depende do Medvita Core com alaorneto/medvita-core#450 (#454).

### Fora do escopo

- Ler o conselho no evento: pede ao Medvita Core uma leitura de sistema do profissional (ou o conselho no aviso da consulta).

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

## 5. Os XSD do TISS versionados e validados com a lxml do núcleo (#224)

## Context

O lote (#108) e o demonstrativo (#109) seguem os esquemas oficiais do Componente de Comunicação do Padrão TISS 04.03.00. A biblioteca padrão do Python não valida XSD. O responsável autorizou, em 21/12/2026, baixar o pacote da ANS e usar a `lxml`, que já vem com o núcleo (`django-skeleton`, pelo login SAML), como na Assinatura digital.

## Decision

- **Esquemas versionados sem alteração:**
  - Os 7 arquivos 04.03.00 do pacote `PadroTISSComunicao_202511.zip` ficam em `med_insurance/tiss/schemas/`, byte a byte.
  - `SOURCE.md` guarda a fonte, o tamanho e o SHA-256 do pacote, a data e o SHA-256 de cada arquivo.
  - O `.gitattributes` da app os marca `-text`, para o Git guardar o CRLF como veio. Um teste confere o resumo de cada arquivo.
- **`lxml` do núcleo:** a app não declara nem empacota a biblioteca, e um teste falha se o núcleo deixar de instalá-la.
- **Dois analisadores:**
  - O dos esquemas é nosso e confiável. Ele aceita o DOCTYPE com subconjunto interno do `xmldsig-core-schema.xsd`, do W3C, mas não usa rede nem DTD externa, não expande entidades e só abre arquivos da pasta `schemas/`, por um `Resolver` próprio.
  - O da mensagem a validar não é confiável: pode ser o lote que a app escreveu ou um arquivo da operadora. Ele recusa qualquer DOCTYPE ou entidade, primeiro pelos bytes e depois pelo documento lido. Ele também recusa UTF-16 e qualquer mensagem acima de 5 MB, e não usa rede nem DTD.
- **Erro sem valor:** a mensagem de erro diz a linha, o elemento e a regra quebrada (`pattern`, `maxLength`, elemento esperado), no máximo 20 erros. O valor nunca aparece, porque pode ser do paciente.

### Consequences

- Uma versão nova do padrão TISS entra por issue própria, com os arquivos e o registro novos.
- A validação roda sem rede, também no CI.

## 6. O webservice TISS das operadoras (#225)

Situação: **aceita** em 21/12/2026, na implementação do epic #105. As fontes foram lidas em 21/12/2026. O Componente de Segurança e Privacidade só existe em zip e não foi aberto; o que depende dele está em "Perguntas abertas".

## Context

- **Oferta:** a operadora oferece webservice e portal à rede dela, e o prestador escolhe ([RN 501/2022](https://bvsms.saude.gov.br/bvs/saudelegis/ans/2022/res0501_01_04_2022.html), art. 15, §§ 2º e 3º). A elegibilidade e a autorização são **opcionais** ([Componente Organizacional 202611](https://www.gov.br/ans/pt-br/assuntos/prestadores/padrao-para-troca-de-informacao-de-saude-suplementar-2013-tiss/padrao-tiss_componente-organizacional_202611.pdf), itens 34 e 36): há operadora que não tem.
- **Endereço:** cada operadora publica o dela no próprio Portal TISS (RN 501, art. 16). Não foi achado um diretório central.
- **Transporte:** os WSDL oficiais 04.03.00 são SOAP 1.1, `document/literal`, com `soapAction` vazio. O pedido de elegibilidade é `pedidoElegibilidadeWS`, e a recusa vem em `tissFaultWS`.
- **Credencial:** `loginSenhaPrestador`, com login de até 20 caracteres e a senha enviada como resumo MD5 (item 147). A assinatura digital é opcional no esquema.
- **Custo:** não foi achada cobrança pelo webservice. O contrato com a operadora pode prever.

## Decision

- **Operações:** elegibilidade, solicitação de procedimento e situação da autorização. São as três que a recepção usa antes do atendimento.
- **Configuração por operadora:** o administrador informa o endereço de cada operação, o login, a senha e a versão. Sem isso, a operadora é "sem webservice", e a recepção registra à mão a senha de autorização.
- **Credencial:** a senha fica cifrada e só o job de sistema a lê. O MD5 é o que o padrão pede no envio; ele não protege a senha, e quem protege é o TLS. Nem a senha nem o MD5 vão para log, evento, erro ou URL.
- **Chamada externa:** por uma interface de backend (`TissBackend`), em job do núcleo, com idempotência pelo `sysid` do pedido e nova tentativa em falha de rede. A tela mostra "Consultando" até a resposta. Os testes usam um dublê, e o CI nunca chama uma operadora.
- **Hosts:** o núcleo só chama hosts declarados no manifesto. Cada operadora entra na lista por uma issue, depois de conferida na homologação dela.
- **Resposta:** é validada pelo XSD (#224) e guarda só o que a recepção precisa: situação, número da autorização, validade e código da negativa.

### Fora do escopo

- **Envio do lote, demonstrativo e recurso por webservice:** seguem por arquivo, no portal da operadora (#108 e #109).
- **Assinatura digital das mensagens:** opcional no padrão. Entra por issue própria se uma operadora exigir.
- **Comunicação de internação:** o Medvita Business atende consultório e clínica.

### Perguntas abertas (conferidas na homologação de cada operadora)

- Se a operadora pede certificado de cliente e qual versão de TLS aceita.
- O tempo de resposta e o limite de chamadas.
- Em que codificação a operadora calcula o resumo da mensagem. O padrão diz ISO-8859-1, e a app envia só texto ASCII, que dá o mesmo resumo nas duas leituras.

### Consequences

- A clínica ganha a consulta só com as operadoras já declaradas. As demais seguem pelo portal, sem perder o faturamento.
- Uma operadora nova pede uma versão da app, por causa da lista de hosts.

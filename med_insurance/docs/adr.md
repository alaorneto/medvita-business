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
  - Assim, guias presas (consulta marcada sem carteirinha) não escondem as mais novas.
- **A carteirinha escolhida (`choose_card`):**
  - A consulta guarda a carteirinha com que foi marcada e não muda depois. Na consulta marcada sem carteirinha, ou por uma que estava vencida no dia, quem fatura escolhe uma das carteirinhas do paciente.
  - A carteirinha é lida como essa pessoa (`PatientService.coverages`), tem de ser do paciente da guia e tem de valer no dia da consulta.
  - A guia guarda a carteirinha, quem a escolheu e quando (`card_chosen_by`, `card_chosen_at`), e a trilha de auditoria do registro guarda a mudança com o ator.
  - Depois a guia segue por `complete_guide`. A nova tentativa e o evento repetido usam a carteirinha escolhida, e não a da marcação.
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
- **CBO-S:** o `dm_CBOS` é uma lista fechada, e o profissional do Medvita Core não tem o CBO-S, só a especialidade em texto. Resolvido no ADR 7: a app guarda o CBO-S de cada profissional.
- **Domínios do lote:** `tipoConsulta`, `caraterAtendimento`, `regimeAtendimento`, `indicacaoAcidente` e `codigoTabela` são do lote (ADR 7). A guia de consulta só leva consulta eletiva (ADR 2).
- **Contratado:** o CNES (até 7 dígitos) e o código do prestador na operadora são da clínica e do contrato com cada operadora. Resolvido no ADR 7: o CNES fica no livro e o código, na operadora.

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

## 7. O lote XML TISS 04.03.00 (#108)

## Context

A operadora recebe as guias em lote XML na versão vigente do TISS, a 04.03.00, pelo portal dela. O lote precisa de dados que nem a guia nem o Medvita Core têm: o CNES da clínica, o código da clínica em cada operadora e o CBO-S do profissional, uma lista fechada do esquema (`dm_CBOS`). O esquema e o Componente Organizacional também fixam regras do lote.

## Decision

- **Os dados que faltam são da app:**
  - O CNPJ, o nome (até 70 caracteres) e o CNES da clínica ficam no livro, pela tela "Dados do faturamento".
  - O código da clínica na operadora (`codigoPrestadorNaOperadora`, até 14 caracteres) fica na operadora. Sem ele, o lote identifica a clínica pelo CNPJ.
  - O CBO-S fica numa tabela da app, um por profissional, conferido contra `dm_CBOS` lido do próprio XSD.
  - Nada disso é pedido ao Core.
- **Um lote:**
  - É de uma operadora, um tipo de guia (consulta ou SP/SADT) e um período, com até 100 guias emitidas (Componente Organizacional, item 209; `maxOccurs` 100 do esquema).
  - Ele toma as guias mais antigas; as demais vão para o próximo lote.
  - O número (`numeroLote` e `sequencialTransacao`) vem da sequência do núcleo `med_insurance.batch`.
  - Uma guia está em no máximo um lote vivo, por restrição do banco (`BatchGuide.live`). O lote cancelado libera as guias dele e fica no histórico.
- **Conferido antes de fechar:**
  - Os conselhos que o evento não leu (ADR 1) são lidos como a pessoa que monta o lote.
  - Cada guia é conferida: conselho (número de até 15 caracteres), UF, CBO-S, carteirinha e código TUSS. A clínica também: CNES, CNPJ ou código, e o nome no SP/SADT.
  - O que falta bloqueia o lote com um motivo que nomeia a guia e o campo, e o XML montado é validado pelo XSD (ADR 5). Só então o lote fecha.
- **Valores fixos, documentados:**
  - Tabela 22 (TUSS, procedimentos).
  - Não acidente (9), regime ambulatorial (01), caráter eletivo (1), recém-nato "N", quantidade 1 e fator 1,00.
  - O tipo de consulta (1 a 4) e o tipo de atendimento do SP/SADT são escolhidos para o lote inteiro.
  - O tipo de atendimento só oferece os valores que o XSD enumera e nomeia: 01, 02, 03, 04, 08, 09, 10 e 13. O 05 só aparece num comentário e o esquema o recusa; o 23 não tem nome no esquema e fica fora.
- **Arquivo e hash:**
  - O XML é ISO-8859-1, sem recuo e sem comentário, e todo texto é reduzido a ASCII: sem acento; `&` vira "e"; `<` e `>` viram espaço.
  - O hash do epílogo é o MD5, em hexadecimal minúsculo, dos textos dos elementos folha concatenados na ordem do documento, sem o próprio hash.
  - O texto oficial é o Componente Organizacional, item 148, que diz ISO-8859-1. Só uma biblioteca não oficial diz UTF-8. Com texto ASCII, as duas leituras dão o mesmo hash.
- **Refeito, não guardado:**
  - O lote fecha guardando o que o arquivo escreve além das guias: a identificação da clínica, o dia e a hora da transação no relógio da clínica, os tipos e, em cada `BatchGuide`, o CBO-S.
  - A guia emitida já é uma cópia congelada.
  - O lote guarda o SHA-256 do arquivo e o hash TISS. Cada download refaz o XML e confere o SHA-256; se não bater, recusa (`batch_changed`).
  - Não foi usado o `FileService` do núcleo, que guardaria uma segunda cópia do dado de saúde, com o ciclo de vida de anexo (verificação, remoção) que o lote não precisa. O arquivo refeito é idêntico byte a byte, e o resumo gravado prova isso.
- **Download:**
  - Só quem altera o livro baixa o arquivo, autorizado de novo em cada pedido. A recepção vê o lote, mas não o arquivo.
  - O nome do arquivo é `tiss-lote-<número>-ans-<registro>.xml`, sem dado pessoal.
  - A resposta vai como anexo, com `Cache-Control: no-store`.

### Consequences

- O lote não sai sem o CNES, o CBO-S e o conselho. O faturista vê na tela o que falta e em qual guia.
- Uma versão nova do TISS refaz o montador e os esquemas (ADR 5). Os lotes já fechados continuam refeitos pela versão com que fecharam enquanto o montador não mudar; ao mudar, o SHA-256 gravado acusa a diferença.

### Fora do escopo

- O envio por webservice (#111, ADR 6), o demonstrativo e a glosa (#109) e a conciliação (#110).
- O CID e a indicação clínica, a guia de honorários e a de internação.
- O tipo de consulta por guia (primeira ou seguimento): o Core não diz.

### Perguntas abertas

- Se cada operadora aceita o CNES `9999999` de quem não tem estabelecimento cadastrado. A app pede o CNES de 7 dígitos e não o inventa.
- O nome do arquivo que cada portal espera: o padrão não fixa um.

## 8. O demonstrativo de análise de conta e as glosas (#109)

## Context

Depois do lote, a operadora devolve o demonstrativo de análise de conta (`demonstrativoAnaliseConta` do TISS 04.03.00): por protocolo, cada guia com a situação, o valor informado, o processado e o liberado, e as glosas com o motivo da tabela TUSS 38 (`dm_tipoGlosa`). O faturista precisa ver o que foi pago e glosado e recorrer da glosa.

## Decision

- **Importado pelo arquivo:**
  - A pessoa envia o XML que baixou do portal da operadora e escolhe a operadora. O webservice fica para #111.
  - O arquivo passa pelo mesmo leitor do ADR 5 (sem DOCTYPE, entidade ou rede, até 5 MB) e pelo XSD. O erro diz a linha e o elemento, nunca o valor.
  - Só o demonstrativo de análise de conta é aceito. O de pagamento (`demonstrativoPagamento`) entra com a conciliação (#110), se for preciso.
- **De quem é:**
  - O registro ANS do demonstrativo tem de ser o da operadora escolhida.
  - O destino tem de ser a clínica: o CNPJ do livro ou o código da clínica na operadora.
  - Uma guia do arquivo só é ligada se for emitida, desta operadora, com o mesmo número (`numeroGuiaPrestador`) e a mesma carteirinha. As demais só são contadas.
- **Uma vez por número:**
  - O demonstrativo é guardado uma vez por operadora e `numeroDemonstrativo`, com o SHA-256 do seu XML canônico (C14N).
  - Importar de novo o mesmo não muda nada. O mesmo número com outro conteúdo é recusado (`statement_changed`): a operadora que refaz a análise manda outro demonstrativo.
  - O arquivo não é guardado, só o que a app usa: os totais, as guias e as glosas.
- **A análise da guia:**
  - Paga: liberado todo, sem glosa.
  - Glosada em parte: algo liberado e algo glosado.
  - Glosada: nada liberado.
  - Em análise: nada liberado nem glosado, com a situação 1, 2, 5 ou 8 (recebido, em análise, aguardando liberação, aguardando informação).
  - Vale o demonstrativo de emissão mais recente. Um mais antigo, importado depois, fica no histórico, mas não muda a guia.
  - "Paga" é o que a operadora liberou no demonstrativo. A baixa da conta no Financeiro é o recebimento (#110).
- **Glosa por item:** cada `relacaoGlosa` do item vira uma glosa com o valor e o motivo. Cada `motivoGlosaGuia` vira uma glosa da guia inteira, sem valor. O nome do motivo vem do comentário do próprio XSD (769 códigos).
- **Recurso:**
  - A pessoa registra a justificativa de cada glosa (até 500 caracteres, o `st_texto500` do TISS), uma vez, com quem e quando.
  - O recurso vai à operadora pelo portal dela. A resposta chega num demonstrativo novo da guia, que muda a análise.

### Consequences

- O faturista vê, por guia, o que entrou e o que foi glosado, sem reconciliar planilhas.
- A conta da guia no Financeiro continua com o valor cheio. Abater a parte glosada é da conciliação (#110).

### Fora do escopo

- O XML do recurso de glosa (`recursoGlosa`) e o envio por webservice (#111).
- O demonstrativo de pagamento e o odontológico.
- A conferência do hash do epílogo do demonstrativo: o arquivo vem do portal da operadora, e o XSD já o valida.

### Perguntas abertas

- Se as operadoras mandam um demonstrativo novo, com outro número, quando refazem a análise depois do recurso (o que esta decisão supõe), ou se reenviam o mesmo número.

## 9. O recebimento da operadora e a conciliação (#110)

## Context

A operadora deposita, de uma vez, o que liberou nos demonstrativos. A conta de cada guia está no Financeiro, com a operadora como pagadora (ADR 1). O faturista precisa baixar essas contas, ver o que falta receber e o que foi glosado, e os Indicadores precisam saber da guia sem dado pessoal.

## Decision

- **O recebimento é confirmado por uma pessoa:**
  - É confirmado por demonstrativo e guia, na tela do demonstrativo, porque o depósito da operadora não chega à app.
  - O valor proposto é `min(max(liberado - recebido, 0), saldo da conta)`. A pessoa o muda, porque o demonstrativo depois de recurso pode trazer o valor todo ou só a diferença.
- **Pelo Financeiro, como a pessoa:**
  - Cada valor é um `register_payment` da conta da guia, com `issue_receipt=False`: o recibo do caixa é do paciente, e quem paga é a operadora.
  - É preciso o caixa padrão aberto (`no_open_session`), como em qualquer recebimento.
  - A chave é por demonstrativo e guia, e um registro `GuideReceipt` vivo por demonstrativo e guia (restrição do banco) impede o segundo pagamento, mesmo de outra pessoa.
  - O recebimento estornado no Financeiro não conta: a guia pode ser recebida de novo do mesmo demonstrativo (o depósito digitado errado). A chave do pagamento leva quantos recebimentos a guia já teve nesse demonstrativo, para não devolver o estornado.
- **Tudo ou nada:**
  - Os valores são conferidos contra o saldo de cada conta antes de qualquer pagamento, e a recusa diz o número da guia.
  - Tudo roda numa transação com o demonstrativo travado.
- **O estorno é seguido pelo evento:**
  - O payload de `med_finance.payment_reversed` tem a conta, e o registro do evento é o pagamento. O `GuideReceipt` guarda o `sysid` do pagamento: o consumidor o acha, marca `reversed_at` e tira o valor do `received_amount` da guia.
  - Ler o total pago da conta a cada relatório foi descartado: misturaria o que outra pessoa recebeu no caixa com o que veio da operadora, e não daria o evento da guia.
- **A conciliação soma as guias:**
  - Por operadora e período da consulta: faturado, recebido, glosado (do demonstrativo mais recente) e pendente, `max(faturado - recebido - glosado, 0)` por guia.
  - O CSV protege a célula que começaria uma fórmula, como as outras apps.
- **Eventos da guia:**
  - `guide_issued` e `guide_reconciled`, com o estado depois da mudança: operadora, nome da operadora (cópia congelada na emissão), dia, tipo, situação e os valores faturado, recebido e glosado.
  - Nunca saem o paciente, a carteirinha, o profissional, o procedimento nem o número da guia.

### Consequences

- As contas das guias pagas ficam quitadas no Financeiro, e as glosadas em parte ficam parcialmente pagas.
- **A parte glosada fica em aberto no Financeiro** até a clínica aceitar a glosa (ADR 12). A conciliação mostra a glosa.
- O pagamento da operadora chega à NFS-e e à Receita Saúde pelo `payment_registered`, como qualquer pagamento:
  - a NFS-e, quando a clínica emite pelo CNPJ, vai à operadora, que é a pagadora da conta;
  - a Receita Saúde recusa o pagador com CNPJ (`payer_is_company`).
  - Nenhuma das duas vira documento do paciente (teste `tests/integration/test_insurance_deposit.py`).

### Fora do escopo

- O demonstrativo de pagamento (`demonstrativoPagamento`) e a leitura do extrato bancário.
- O abatimento da glosa no Financeiro (depois, no ADR 12).
- A NFS-e por fatura da operadora, em vez de uma por recebimento de guia.

### Perguntas abertas

- Se a clínica prefere uma NFS-e por fatura (lote) à operadora a uma por recebimento de guia. Hoje a NFS-e no modo de conferência mostra cada uma antes do envio.

## 10. A elegibilidade pelo webservice da operadora (#111)

## Context

O ADR 6 decidiu o webservice TISS: configuração por operadora, senha cifrada, chamada em job do núcleo por uma interface de backend, hosts declarados no manifesto. A issue #111 pede que a recepção veja a elegibilidade da carteirinha na consulta. A recepção lê o livro dos Convênios, mas não o altera.

## Decision

- **Só a elegibilidade nesta etapa:**
  - `pedidoElegibilidadeWS` e `respostaElegibilidadeWS`, validados pelo `tissWebServicesV4_03_00.xsd` (#224): o pedido antes de sair, a resposta ao chegar.
  - A solicitação de procedimento e a situação da autorização, também do ADR 6, ficam para uma issue própria. A guia de solicitação leva a indicação clínica, dado de saúde que vai à operadora, e pede a sua própria decisão.
- **O pedido é da pessoa, a consulta é do job:**
  - `request_eligibility` autoriza quem pede pela leitura do livro, da consulta e do paciente. A consulta tem de ser de convênio, com carteirinha do paciente, de operadora cadastrada e com webservice ativo.
  - O job de sistema `med_insurance.check_eligibility` grava a consulta de elegibilidade. A recepção não altera o livro, então o registro nasce no job.
  - O `sysid` da consulta vem da chave do pedido: o mesmo pedido é uma consulta. Ele é também o `sequencialTransacao`.
- **Dois jobs, como na NFS-e:**
  - O núcleo desfaz o job que falha, então a consulta é gravada num job ("Consultando") e a chamada vai noutro, `med_insurance.call_eligibility`, uma vez por consulta (a chave é o `sysid`).
  - O job não transacional do núcleo não serve a uma app: ele roda fora de um contexto de organização, e a app não abre `system_context`.
  - A falha de rede, o HTTP 5xx sem resposta TISS e o `ErroInesperadoServidor` da operadora voltam ao núcleo (`Unavailable`), que tenta de novo até 5 vezes (cerca de 8 minutos).
  - O núcleo não avisa a app quando desiste. A consulta ainda sem resposta depois de 30 minutos aparece como "Sem resposta", e a pessoa pode pedir outra.
  - A recusa da mensagem (`tissFault`, `falhaNegocio` ou `codigoGlosa`) é final, com o código.
- **O que é guardado:**
  - A situação (consultando, elegível, não elegível, sem resposta) e a validade da carteirinha.
  - Os códigos da negativa (`dm_tipoGlosa`, com o nome do XSD) ou da recusa.
  - Nunca o XML nem o nome do beneficiário que a resposta traz.
- **A credencial:**
  - A senha fica num `AppSecretField`, nos `sensitive_fields` da tabela, e só o job a revela.
  - Vai na mensagem como o MD5 que o padrão pede.
  - A tela nunca a mostra, e a senha em branco mantém a atual.
  - O endereço é `https://`, sem usuário nem senha.
- **Hosts:**
  - Nenhum host é declarado agora, como o ADR 6 manda: cada operadora entra por uma issue, depois da homologação. O manifesto fica sem `runtime.outbound_hosts`, porque o núcleo recusa a lista vazia.
  - Até lá, o núcleo recusa a chamada antes do DNS, e a consulta fica "Sem resposta" com o motivo "endereço ainda não liberado".
  - Nenhum host foi inventado.

### Consequences

- A recepção pede e vê a elegibilidade no painel da consulta, sem sair do sistema, quando a operadora estiver declarada.
- Sem webservice, o painel manda conferir no portal da operadora.

### Fora do escopo

- A solicitação de procedimento e a situação da autorização: ADR 11 (#241).
- O `codValidacao` e o `ausenciaCodValidacao` (token do beneficiário), que o XSD tem como opcionais.
- O tempo-limite da chamada: vale o padrão do núcleo. Se uma operadora responder devagar, o `timeout_seconds` do `OutboundService` aumenta a espera.

### Perguntas abertas

- As do ADR 6, conferidas na homologação de cada operadora: o certificado de cliente, o TLS, o tempo de resposta e a codificação do resumo.


## 11. A autorização prévia pelo webservice da operadora (#241)

## Context

O ADR 6 decidiu as quatro operações do webservice TISS, e o ADR 10 fez só a elegibilidade. A solicitação de procedimento (`solicitacaoProcedimentoWS`) tem um campo de texto para a **indicação clínica**, dado de saúde que vai à operadora. No XSD ele é opcional. Quem pede a autorização é, no dia a dia, a recepção, que não lê o prontuário.

## Decision

- **A recepção pede sem dado clínico:**
  - O pedido leva a carteirinha, o procedimento do tipo da consulta, o profissional (nome, conselho, CBO-S) e a clínica. Nada disso é novo para quem lê o livro e a consulta.
  - A indicação clínica fica de fora, porque o XSD a dispensa.
- **A indicação é do profissional da consulta, e só dele:**
  - Só quem é o profissional da consulta (`SchedulingService.my_professional`) pode mandá-la. Outra pessoa que a mande recebe `Forbidden`, mesmo que altere o livro.
  - Ela fica em `ClinicalIndication`, um registro à parte do livro, com visibilidade privada e `admin_reads=False`: nem o faturamento nem o administrador da organização a leem. É o modelo do demonstrativo do Repasse.
  - O painel diz a quem não a escreveu apenas que o pedido foi com indicação.
  - O texto nunca vai para o payload de um job, evento, log nem erro: o job recebe o `sysid` e a lê para a mensagem.
  - **Registro do acesso:** o pedido guarda quem pediu, quando e que indicação foi (`requested_by`, `asked_at`, `indication`). A leitura não entra na trilha, porque só o autor lê o que escreveu.
  - Copiar a indicação da evolução ou do CID do atendimento foi descartado: seria mandar à operadora um dado que o profissional não escolheu mandar.
- **O profissional não precisa ler o livro:** ele chega à autorização da própria consulta, e do livro só saem o nome da operadora e a situação.
- **Só o procedimento da consulta, um por pedido:**
  - É uma guia de solicitação SP/SADT (`solicitacaoSP-SADT`), etapa de autorização prévia, caráter eletivo, quantidade 1.
  - Internação, quimioterapia, radioterapia, prorrogação e odontologia ficam fora.
- **O número da guia nasce no pedido:**
  - `numeroGuiaPrestador` vem da mesma numeração das guias, e a guia da consulta é emitida com ele. É o que liga a autorização ao faturamento na operadora.
  - Um pedido que falhou, ou que ficou sem resposta, deixa o número para o pedido seguinte. Se a operadora recebeu o primeiro e só a resposta se perdeu, ela vê a mesma guia.
- **Os jobs são os da elegibilidade (ADR 10):**
  - `med_insurance.request_authorization` grava o pedido e enfileira `med_insurance.call_authorization`; `med_insurance.refresh_authorization` pede a situação pela mesma chamada.
  - Valem as mesmas novas tentativas e o mesmo prazo de 30 minutos.
  - Uma consulta de situação que falha mantém a situação conhecida e só guarda o motivo.
  - Há uma autorização em aberto por consulta (restrição do banco). A negada, a cancelada e a sem resposta ficam como histórico, e a clínica pode pedir outra.
- **As situações do TISS (`dm_statusSolicitacao`):** autorizada, em análise, negada, aguarda justificativa, aguarda documentos e cancelada. "Autorizado parcialmente" vira autorizada quando o próprio procedimento tem quantidade autorizada; senão, negada.
- **O que é guardado da resposta:**
  - A situação, o número da guia na operadora, a senha com as datas e os códigos da negativa.
  - Nunca o XML, o nome do beneficiário nem o texto livre da operadora (`observacao`), que pode trazer dado clínico.
  - A `senha` do TISS é o código da autorização, que a clínica usa na guia. Não é uma credencial, e a tela a mostra.
- **A autorização na guia e no lote:**
  - A guia emitida leva a senha, as datas e o número na operadora, se a autorização valia no dia da consulta.
  - A aprovação que chega depois da emissão atualiza a guia só se ela nunca entrou num lote: o arquivo do lote é refeito dos dados da guia e conferido pelo SHA-256 (invariante 6).
  - No XML, a guia SP/SADT leva `dadosAutorizacao`; a de consulta só tem lugar para `numeroGuiaOperadora`.
- **A consulta remarcada para outra agenda** é uma consulta nova. A autorização em aberto segue para ela pelo evento `med_scheduling.appointment_cancelled` (`rescheduled_to`).
- **Os endereços são por operação:** o da autorização e o da situação ficam em branco quando a operadora não os oferece, e o painel não aparece. Nenhum host é declarado, como no ADR 10.

### Consequences

- A clínica pede e acompanha a autorização no painel da consulta, e o número e a senha chegam à guia sem digitação.
- Um procedimento que a operadora só autoriza com indicação clínica depende do profissional: a recepção vê a negativa ou o "aguarda justificativa".
- A resposta à justificativa e aos documentos continua no portal da operadora.

### Fora do escopo

- A consulta periódica da situação sem que alguém peça.
- A senha digitada à mão, para a operadora sem webservice, e o cancelamento da guia (`cancelaGuiaWS`).
- Procedimentos além do da consulta (a autorização de um exame pedido na Prescrição, por exemplo).
- O envio de documentos (`envioDocumentoWS`).

### Perguntas abertas

- As do ADR 6 e, na homologação de cada operadora: se ela aceita o pedido sem indicação clínica, se devolve a senha na própria resposta e se aceita de novo o mesmo número de guia.

## 12. A glosa aceita é uma baixa no Financeiro (#254)

## Context

A conta de uma guia glosada ficava em aberto para sempre (ADR 9). O Medvita Core 0.31 tem a baixa do saldo que não será recebido (`write_off_charge`, `alaorneto/medvita-core#468`).

## Decision

- **Uma pessoa aceita, por guia, na tela do demonstrativo.** Importar o demonstrativo não baixa nada: a clínica pode recorrer.
- **O limite é a glosa do demonstrativo mais recente da guia menos o já baixado, até o saldo da conta.** Um demonstrativo antigo aberto na tela não aceita uma glosa que a operadora já reviu.
- **O Convênios não guarda a baixa.** O saldo e o baixado são lidos da conta a cada tela, então o estorno no Financeiro não precisa de consumidor. Uma cópia foi descartada: o evento do estorno identifica a conta, não a baixa, e a cópia poderia divergir.
- **A revisão da conta é o CAS e faz parte da chave da baixa.** Dois cliques, ou duas pessoas, baixam uma vez.
- **O motivo leva só o número do demonstrativo,** sem paciente nem guia.

### Consequences

- A conta da guia recebida em parte com a glosa aceita fica "Encerrada com baixa" no Financeiro.
- O recebido, o repasse, os Indicadores e a conciliação não mudam: a glosa já era mostrada à parte.
- Os caixas antigos precisam da conta de baixas no livro, ativada uma vez em Configurações › Financeiro › Caixas.

### Fora do escopo

- Aceitar item por item: o valor é por guia, e a pessoa o diminui.

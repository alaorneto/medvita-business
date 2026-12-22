# Convênios

A app fatura as consultas pagas por convênio no padrão TISS da ANS. Nesta etapa (#106, #107):

- **Operadoras e tabelas (#106):** a clínica cadastra as operadoras pelo registro na ANS e a tabela de preço de cada uma, por procedimento TUSS.
- **Carteirinha:** a carteirinha do paciente continua no cadastro do Medvita Core; a app a lê pelo `PatientService` e a liga à operadora do mesmo registro ANS. O painel **Convênios** do Resumo do paciente mostra a carteirinha a quem lê o paciente.
- **Tabela TUSS:** global, como a CID-10 do prontuário, carregada pelo operador da plataforma com o comando `load_insurance_tuss`.
- **Guias (#107):** a consulta de convênio realizada vira uma guia de consulta ou SP/SADT, emitida na hora com a conta da operadora no Financeiro (origem `med_insurance`, fora do saldo do paciente).

- **Lote XML (#108):** o faturista monta o lote TISS 04.03.00 por operadora, tipo de guia e período, validado pelo XSD oficial (#224), e baixa o XML.

- **Demonstrativo e glosas (#109):** o faturista importa o demonstrativo de análise de conta que a operadora devolve, vê o que cada guia teve liberado e glosado, com o motivo TISS por item, e registra o recurso de cada glosa.

- **Recebimento e conciliação (#110):** o faturista confirma, por guia de um demonstrativo, o que a operadora depositou; cada valor entra como pagamento da conta da guia no Financeiro. O relatório de conciliação mostra, por operadora e período, o faturado, o recebido, o glosado e o pendente.

- **Elegibilidade (#111):** onde a operadora tem webservice TISS configurado, a recepção consulta, no painel da consulta, se a carteirinha está elegível (ADR 6 e 10).
- **Autorização prévia (#241):** no mesmo painel da consulta, a recepção pede à operadora a autorização do procedimento e consulta a situação; a senha e o número da guia na operadora chegam à guia e ao lote. A indicação clínica, dado de saúde, só vai se o profissional da consulta a escrever (ADR 11).

## Contract

- **Serviço:** `InsuranceService` em `service_api.py`, descrito em [service-api.md](service-api.md).
- **Contêiner:** `InsuranceBook`, um por organização. O Financeiro lê e altera; a recepção só lê. Outros grupos são escolhidos no passo de configuração.
- **Tabelas derivadas do livro:** operadoras, tabelas de preço, preços, guias, CBO-S dos profissionais, lotes e as guias de cada lote, demonstrativos, as guias e as glosas de cada um, os recebimentos das guias, as consultas de elegibilidade e as autorizações prévias; derivado da operadora, o webservice dela.
- **Tabela à parte do livro:** a indicação clínica (`ClinicalIndication`), privada do profissional que a escreveu.
- **Tabela global:** `TussProcedure` (código de 8 dígitos, termo, versão `AAAAMM`, `listed`).
- **Autorização:** os métodos pedem a leitura ou a alteração do livro. As carteirinhas pedem a leitura do paciente (`PatientService.coverages`). A emissão por uma pessoa (`issue_guides`) pede também a leitura da consulta e do paciente e a alteração no caixa padrão, porque faz a conta pelo `FinanceService.create_charge`; a do evento roda sem ator, pelos métodos de sistema do Core.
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
  - **No evento:** o consumidor de `med_scheduling.appointment_completed` roda sem ator. Ele lê `SchedulingService.appointment_notice` e, quando a forma de pagamento da consulta é `insurance`, cria a guia com o paciente, a consulta, o profissional, o dia (no relógio da clínica), o código de faturamento do tipo de consulta e a carteirinha da consulta. Em seguida tenta emiti-la, com:
    - a carteirinha (`PatientService.coverage`, sem ator);
    - a operadora da carteirinha;
    - o termo TUSS do código, em vigor no dia;
    - o preço da tabela do plano da carteirinha ou, sem ele, da tabela geral da operadora.

    Consulta particular ou cortesia não gera nada. Uma consulta tem uma guia só; o evento repetido só tenta de novo a guia ainda pendente.
  - **Guia emitida:** recebe o número da sequência `med_insurance.guide` (8 dígitos; o `numeroGuiaPrestador` do TISS aceita até 20) e cópias da carteirinha (número de até 20 caracteres, plano e validade; a guia TISS não leva o nome do beneficiário), do procedimento e do profissional (nome, código TISS do conselho, número e UF em letras; a conversão para o código IBGE do `dm_UF` é do lote, #108). A conta é confirmada no caixa padrão (`create_charge_by_origin`), com a operadora como pagadora, o vencimento pelo prazo da operadora e a origem `guide:<sysid>`; ela fica fora do saldo do paciente. Emitir de novo nunca faz outra conta.
  - **Conselho:** o evento não lê o conselho do profissional (o Core só o dá a um ator). A guia emitida no evento o recebe quando uma pessoa chama `issue_guides` ou monta o lote.
  - **Nova tentativa (`issue_guides`):** quem fatura tenta de novo as guias pendentes depois de corrigir a causa, até 50 emitidas por vez, pelo mesmo caminho do evento, lendo a consulta e a carteirinha como essa pessoa. Primeiro vêm as guias sem motivo, depois as tentadas há mais tempo; a busca passa pelas que continuam presas até emitir o limite ou olhar dez vezes o limite (no máximo 200).
  - **Carteirinha escolhida (`choose_card`):** na guia pendente por causa da carteirinha (sem carteirinha na consulta, vencida no dia, número longo demais ou operadora não cadastrada), quem fatura escolhe, na tela das guias, uma das carteirinhas do paciente que vale no dia da consulta, e a guia é emitida pelo mesmo caminho. A carteirinha de outro paciente, a vencida no dia, a guia já emitida e a de outra organização são recusadas. A guia guarda quem escolheu e quando, e a auditoria do registro guarda a mudança.
  - **Motivos da espera:** a guia que não se completa fica pendente com o motivo: sem carteirinha na consulta, carteirinha vencida no dia, número da carteirinha acima de 20 caracteres, operadora não cadastrada, código fora da TUSS, código fora da vigência no dia, procedimento sem preço ou recusa do Financeiro (num savepoint: o evento nunca falha por isso). A guia de consulta ou paciente que a pessoa não lê fica para quem lê.
  - **Tipo:** guia de consulta para os códigos TUSS 10101012 e 10101020 (consulta eletiva no consultório e no domicílio); guia SP/SADT para qualquer outro (ADR 2).
  - **Situações:** a conferir (`warning`), emitida (`success`) e descartada (`neutral`), por `register_status`. A guia pendente pode ser descartada; a emitida não.
- **Dados do faturamento (#108):** o livro guarda o CNPJ, o nome (até 70 caracteres) e o CNES (7 dígitos) da clínica; a operadora, o código da clínica nela (até 14 caracteres, opcional); cada profissional da agenda, o CBO-S da lista `dm_CBOS` do XSD. Quem altera o livro os muda; os lotes fechados guardam o que tinham.
- **Lote (`build_batch`, ADR 7):**
  - É de uma operadora, um tipo de guia e um período de até um ano, com até 100 guias emitidas que não estão em lote vivo, das mais antigas para as mais novas.
  - O lote de consulta leva o tipo de consulta (1 a 4) e o de SP/SADT o tipo de atendimento que o XSD enumera e nomeia (01, 02, 03, 04, 08, 09, 10 e 13).
  - Antes de fechar, a app lê como a pessoa os conselhos que faltam, confere cada guia e a clínica e valida o XML pelo XSD. O que falta bloqueia o lote, com o número da guia e o campo; o erro do XSD diz a linha e o elemento, nunca o valor.
  - Fechado, o lote recebe o número da sequência `med_insurance.batch` e guarda o SHA-256 do arquivo e o hash TISS. Uma guia está em um lote vivo só (restrição do banco); cancelar o lote libera as guias.
  - A mesma chave do mesmo ator devolve o lote já fechado.
- **Arquivo (`batch_file`):** ISO-8859-1, sem recuo, com texto ASCII e o hash MD5 das folhas (Componente Organizacional, item 148). É refeito dos dados congelados a cada download e conferido pelo SHA-256 gravado; não há cópia guardada. Só quem altera o livro o baixa, autorizado em cada pedido; o nome é `tiss-lote-<número>-ans-<registro>.xml`, sem dado pessoal, e a resposta vai com `Cache-Control: no-store`.
- **Situações do lote:** fechado (`success`) e cancelado (`neutral`), por `register_status`.
- **Demonstrativo (`import_statement`, ADR 8):**
  - Quem altera o livro envia o XML do demonstrativo de análise de conta (`DEMONSTRATIVO_ANALISE_CONTA`, até 30 demonstrativos por mensagem) e escolhe a operadora.
  - O arquivo é validado pelo XSD (o erro diz a linha e o elemento, nunca o valor), tem de ser da operadora escolhida (registro ANS) e endereçado à clínica (o CNPJ do livro ou o código da clínica na operadora). O arquivo não é guardado.
  - Cada demonstrativo é guardado uma vez por operadora e número: importar de novo o mesmo não muda nada; o mesmo número com outro conteúdo (outro SHA-256 do XML canônico) é recusado (`statement_changed`).
  - Cada guia do demonstrativo é achada pelo número da guia e pela carteirinha entre as guias emitidas da operadora. A de outra operadora, com outra carteirinha ou desconhecida só é contada como não encontrada.
  - A guia achada recebe a situação da operadora (`dm_statusProtocolo`), os valores informado, liberado e glosado e as glosas, por item (com valor) ou da guia inteira (sem valor), cada uma com o motivo TISS (`dm_tipoGlosa`, com o nome do XSD).
  - **Análise da guia:** paga (liberado todo, sem glosa), glosada em parte, glosada (nada liberado) ou em análise (nada liberado nem glosado, situação recebido, em análise, aguardando liberação ou aguardando informação). Vale o demonstrativo mais recente (pela data de emissão); um mais antigo importado depois não a muda.
  - **Situações da análise:** paga (`success`), glosada em parte (`warning`), glosada (`danger`) e em análise (`neutral`), por `register_status`.
- **Recurso (`appeal_gloss`):** quem altera o livro registra, uma vez, a justificativa do recurso de cada glosa (até 500 caracteres, o `st_texto500` do TISS), com quem e quando. O recurso vai à operadora pelo portal dela; a resposta chega num demonstrativo novo da guia, que atualiza a análise.
- **Recebimento (`receive_statement`, ADR 9):**
  - Na tela do demonstrativo, quem altera o livro e o caixa confirma o que a operadora depositou por guia. O valor proposto é o liberado no demonstrativo menos o já recebido da guia, até o saldo da conta: `min(max(liberado - recebido, 0), saldo)`. A pessoa o muda (um demonstrativo depois de recurso pode trazer o valor todo ou só a diferença); 0 pula a guia.
  - Cada valor vai ao Financeiro como a pessoa (`register_payment`, por transferência, Pix ou outro, sem recibo ao paciente), uma vez por demonstrativo e guia (restrição do banco): confirmar de novo não registra nada. O recebimento estornado no Financeiro libera a guia: o valor é proposto de novo e pode ser recebido do mesmo demonstrativo.
  - Tudo ou nada: um valor acima do saldo da conta recusa a confirmação inteira, com o número da guia. Sem caixa aberto, a mensagem pede para abrir o caixa padrão no Financeiro.
  - A guia guarda o `received_amount`, o que esta app registrou. O estorno do pagamento no Financeiro (`payment_reversed`) o tira da guia.
  - **A parte glosada continua em aberto na conta do Financeiro até a clínica aceitar a glosa.** O relatório de conciliação mostra a glosa à parte.
- **Aceite da glosa (`accept_gloss`, ADR 12):** na mesma tela, quem altera o livro e o caixa aceita, por guia, o que a clínica não vai receber. O valor vem com a glosa do demonstrativo mais recente da guia menos o já baixado, até o saldo da conta, e a pessoa o diminui se vai recorrer de uma parte. O Financeiro baixa o saldo (`write_off_charge`), com quem baixou e o motivo "Glosa aceita, demonstrativo <número>"; o recebido da guia e a conciliação não mudam. A tela lê o saldo e o já baixado da conta, sem cópia: a baixa estornada no Financeiro volta a poder ser aceita. Um caixa sem a conta de baixas no livro é recusado, e a mensagem diz onde ativá-la.
  - O pagamento da operadora chega à NFS-e e à Receita Saúde como qualquer outro: a NFS-e, quando a clínica emite, vai à operadora (pagadora da conta, pelo CNPJ); a Receita Saúde, que é do paciente, recusa o pagador com CNPJ.
- **Conciliação (`reconciliation`):** por operadora, as guias emitidas de consultas no período (até um ano): faturado (o valor da guia), recebido, glosado (pelo demonstrativo mais recente) e pendente (`max(faturado - recebido - glosado, 0)` por guia). Os totais somam as guias. O CSV (`;`, CRLF, UTF-8 com BOM) protege a célula que começaria uma fórmula com um apóstrofo; o nome é `convenios-conciliacao-<início>-<fim>.csv`, sem dado pessoal, com `Cache-Control: no-store`.
- **Webservice da operadora (`configure_webservice`, ADR 6 e 10):** quem altera o livro informa, por operadora, o endereço `https://` do pedido de elegibilidade e, se ela os oferece, os do pedido e da situação da autorização (sem usuário nem senha no endereço), o login do prestador (até 20 caracteres) e a senha (cifrada, nunca mostrada; em branco mantém a atual). O host também precisa estar em `runtime.outbound_hosts` do manifesto, por uma issue depois da homologação da operadora. Nenhum está declarado ainda, e até lá a consulta fica "Sem resposta".
- **Elegibilidade (`request_eligibility`, `appointment_eligibility`):**
  - O painel **Elegibilidade do convênio** da consulta aparece a quem lê o livro e a consulta, nas consultas de convênio. Com a carteirinha do paciente, de operadora cadastrada e com webservice ativo, ele tem o botão **Consultar elegibilidade**; sem webservice, manda conferir no portal da operadora.
  - O pedido é autorizado como a pessoa e enfileira o job `med_insurance.check_eligibility`, que grava a consulta (a recepção só lê o livro) e enfileira a chamada à operadora, `med_insurance.call_eligibility`. A mesma chave pede uma vez.
  - **Situações:** consultando (`neutral`), elegível (`success`), não elegível (`danger`) e sem resposta (`warning`), por `register_status`.
  - A falha de rede e o erro da própria operadora são tentados de novo pelo núcleo, até 5 vezes (cerca de 8 minutos); a consulta ainda sem resposta depois de 30 minutos aparece como "Sem resposta". A recusa da mensagem (login, versão, esquema) é final, com o motivo.
  - Guarda a situação, a validade da carteirinha e os códigos da negativa ou da recusa, nunca o XML nem o nome do beneficiário.
- **Autorização prévia (`request_authorization`, `refresh_authorization`, `appointment_authorization`, ADR 11):**
  - O painel **Autorização prévia** da consulta aparece quando a operadora tem o endereço do pedido, a quem lê o livro e a consulta e ao profissional da consulta (que não precisa ler o livro). Ele diz o que falta quando o pedido não pode ser feito: o código TUSS do tipo da consulta, o nome da clínica, o conselho ou o CBO-S do profissional.
  - A recepção pede sem dado clínico. Só o profissional da consulta vê o campo **Indicação clínica** (opcional, até 500 caracteres); o que ele escreve vai à operadora e, na clínica, só ele lê. Aos outros, o painel diz apenas que o pedido foi com indicação.
  - O pedido leva um número de guia da numeração das guias, e a guia da consulta é emitida com ele. Há uma autorização em aberto por consulta; negada, cancelada ou sem resposta, outra pode ser pedida.
  - **Situações:** pedida e em análise (`neutral`), aguarda justificativa e aguarda documentos (`warning`), autorizada (`success`), negada (`danger`), cancelada (`neutral`) e sem resposta (`warning`), por `register_status`. **Consultar a situação** aparece enquanto a operadora não decidiu e se ela tem o endereço da situação.
  - A autorizada mostra a senha, a validade e o número da guia na operadora. A guia emitida os leva se a autorização valia no dia da consulta; a aprovação que chega depois atualiza a guia que nunca entrou num lote.
  - A consulta remarcada para outra agenda leva a autorização em aberto.
  - As falhas seguem as da elegibilidade. Uma consulta de situação que falha mantém a situação conhecida.
- **Eventos:** `med_insurance.guide_issued` e `med_insurance.guide_reconciled`, com o estado da guia depois da mudança e sem dado pessoal ([service-api.md](service-api.md#eventos)).
- **Retenção:** a guia emitida nos últimos 5 anos impede anonimizar o paciente (faturamento e demonstrativos, [conformidade](../../docs/compliance.md)).
- **Dados do titular:** o relatório lista cada guia que quem pede lê, com o dia, o número, a situação e a operadora, as consultas de elegibilidade e as autorizações prévias; a indicação clínica só aparece no relatório de quem a escreveu.
- **Exclusão:** nada é excluído. A operadora e a tabela saem por `is_active`, o preço por exclusão lógica, a guia pela situação.

## Checklist de app nova

| Item | Aqui |
|---|---|
| Perfis de acesso | Financeiro lê e altera o livro; Recepção só lê; Médico e Profissional de saúde leem e criam a própria indicação clínica |
| Passo de configuração | "Convênios", ordem 62 |
| Tela de administração | Não se aplica: as operadoras e tabelas ficam na página da app |
| Finalidade de consentimento | Não se aplica: o faturamento é execução de contrato |
| Trava de retenção | `med_insurance.billing_keeping`, 5 anos da guia emitida |
| Dados do titular | `med_insurance.guides` |
| Leitura na trilha | Não se aplica nesta etapa: a guia ainda não leva CID nem conteúdo do prontuário (ADR 1) |
| Origem de conta | `register_charge_origin` (Convênios), de terceiro (`third_party`): fora do saldo do paciente |
| Encaixes | O painel `med_insurance.cards` em `med_patients.summary` e `med_insurance.eligibility` e `med_insurance.authorization` em `med_scheduling.appointment_panels` |
| Consumidores de evento | `med_scheduling.appointment_completed`, `med_scheduling.appointment_cancelled` e `med_finance.payment_reversed` |
| Eventos publicados | `med_insurance.guide_issued` e `med_insurance.guide_reconciled` (sem dado pessoal) |
| Integração externa | O webservice TISS de cada operadora (ADR 6, 10 e 11): `backends/`, job de sistema, senha cifrada, hosts por issue |
| Conformidade | Linha em `docs/compliance.md` |

## Acceptance

- O painel Convênios do paciente mostra a carteirinha a quem lê o paciente, e a de outra organização não aparece.
- A carga inválida da TUSS aborta inteira; a válida cria e atualiza, e o código que saiu fica fora da lista.
- Concluir a consulta de convênio gera uma guia e uma conta com a origem da app, fora do saldo do paciente.
- A guia que não se completa espera com o motivo e é emitida depois de corrigida a causa; guias presas não travam as mais novas.
- O evento repetido e a emissão repetida não duplicam a guia nem a conta; a consulta particular não gera nada.
- O lote gerado passa no XSD, nas guias de consulta e SP/SADT, com o hash MD5 das folhas; a guia já faturada não entra em outro lote; o lote só é baixado por quem altera o livro, na organização dele.
- Importar o demonstrativo marca as guias pagas e glosadas; importar de novo não duplica; o de outra operadora ou de outro prestador é recusado.
- Registrar o recebimento de um demonstrativo baixa as contas no Financeiro; o relatório soma as guias por operadora e período; o valor maior que o saldo recusa o recebimento inteiro; o estorno no Financeiro volta à guia.
- O pagamento da operadora não vira Receita Saúde nem NFS-e do paciente.
- Com o dublê, a elegibilidade aparece na consulta; a operadora fora do ar fica "Consultando" e, depois das tentativas, "Sem resposta"; a recusa do login é final; o cliente real só chama host declarado.
- Com o dublê, a autorização pedida pela recepção vai sem indicação clínica e, aprovada, chega à guia e ao lote válido pelo XSD; a indicação do profissional vai à operadora e ninguém mais a lê; quem não é o profissional da consulta não a manda; a guia já num lote não muda.

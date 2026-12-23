# NFS-e

A NFS-e nacional de cada pagamento do consultório (CNPJ), do pagamento no caixa à nota autorizada pelo emissor nacional. As decisões de desenho e de canal estão em [adr.md](adr.md); o contrato do serviço em [service-api.md](service-api.md).

## Contract

**Dependências.** Financeiro (pagamento, conta, caixa e dados fiscais), Agenda médica (o fuso do consultório), Pacientes (registries) e Assinatura digital (o A1 da clínica). Todas pelo `service_api`.

**Tabelas.**

- `NfseBook`: contêiner, um por organização.
- `Emitter`: o cadastro do consultório como emitente, um por livro.
- `PaymentNotice`: pagamento avisado pelo financeiro.
- `Invoice`: a nota, com o retrato dos dados fiscais, a DPS assinada e a NFS-e autorizada.
- As três últimas derivam do livro. O tomador e os XML estão em `personal_fields`.

**Acesso.**

- **Livro.** O passo "NFS-e" do assistente de configuração cria o livro e dá leitura e alteração aos grupos escolhidos; vem marcado o do perfil Financeiro, que o manifesto alcança pela tabela do livro.
- **Ler uma nota.** Pede o livro e, além dele, ler o caixa do pagamento.
- **Alterar.** Cadastrar o emitente pede alteração no livro (a tela fica em Configurações › Financeiro e notas › Notas fiscais, do administrador). Conferir pagamentos pede alteração no livro; enviar, descartar, substituir ou pedir de novo o cancelamento pede também escrever o caixa da nota.

**Cadastro do emitente (#11).**

- CNPJ, inscrição municipal (quando o município tem), código IBGE do município e o regime: Simples Nacional (não optante, MEI ou ME/EPP, com o regime de apuração e a alíquota do Simples) e o regime especial.
- O serviço: código de tributação nacional (padrão `040101`, medicina), código municipal, NBS (`123012200`), alíquota do ISS só quando o município não a calcula, e a discriminação padrão.
- O IBS e a CBS: CST (`200`), classificação tributária (`200029`) e o indicador da operação (`030101`, serviço prestado sobre a pessoa).
- A série da DPS, o próximo número (só lido), o ambiente (produção restrita ou produção), o modo ("Com revisão" ou "Automático"), a data de início e o A1 do cofre da Assinatura digital, por referência.
- O modo automático confere os pagamentos de hora em hora como quem o ligou e envia as notas sem revisão.

**Elegibilidade (#12).**

- **Aviso.** O consumidor de `med_finance.payment_registered` guarda um aviso por pagamento.
- **Conferência.** "Conferir pagamentos" (`review_payments`) lê os dados fiscais de cada aviso como o ator e cria a nota: "em revisão", ou "enviando" no modo automático. Quando não cria, registra o motivo em código:

  | Código | Quando |
  |---|---|
  | `emission_off` | Sem cadastro ou com a emissão desligada |
  | `payment_reversed` | O pagamento foi estornado |
  | `issuer_not_cnpj` | O caixa emite pelo profissional (CPF): o documento é o Receita Saúde |
  | `issuer_other_cnpj` | O CNPJ do consultório não é o do cadastro |
  | `before_start` | O pagamento é anterior à data de início |
  | `no_amount` | O pagamento não tem valor |

- **Tomador.** Com CPF ou CNPJ válido, a nota leva o tomador; sem documento válido, sai sem ele.
- **Caixa de outro.** Um pagamento de caixa que o ator não lê fica para quem o lê.
- **Painel.** O painel "NFS-e" na página da conta (`med_finance.charge_side_panels`) mostra a situação da nota de cada pagamento, e a página do recibo de pagamento (`med_finance.receipt_panels`), a da nota dele.

**Telas (#231).** "Notas e recibos", no Financeiro, reúne a NFS-e e o Receita Saúde em abas:

- **A enviar.** A primeira lista traz as notas prontas e as recusadas, cada recusada com o motivo e "Corrigir". "Enviar todas" conta as notas com tomador e abre a confirmação, com a quantidade, o total e o que falta em cada nota que fica de fora.
- **Conferência antes do envio.** Lê só os dados guardados: o cadastro do emitente (CNPJ, município, código do serviço e A1), o documento e o nome de quem pagou e a descrição. O emissor não é chamado. A DPS não leva o endereço do tomador, por isso ele não é conferido.
- **Envio em lote.** Cada nota vai para a fila com a revisão que a pessoa leu, em uma tarefa própria: atualizar a página ou clicar de novo não envia duas vezes, e a recusa de uma não para as outras. A página acompanha o envio e diz quais não foram, por quê e como corrigir.
- **Corrigir.** Numa nota em revisão ou recusada, corrige quem pagou e a descrição e envia na mesma tela, com o motivo da recusa no alto. O cadastro do paciente não muda. A nota emitida nunca é editada: é substituída ou cancelada pelo estorno.
- **Emitidas.** Por mês, com a busca por quem pagou ou pelo número, enviada por POST: o texto da busca não vai para o endereço.

**Emissão (#13, ADR 1).**

- **DPS.** Montada no leiaute nacional v1.02, já na forma canônica, e assinada em XMLDSig RSA-SHA1 pelo A1 da clínica (`SignatureService.sign_digests`, só do sistema). O número é reservado uma vez; a DPS assinada fica guardada e é a mesma em toda nova tentativa.
- **Envio.** Um job envia a DPS ao emissor nacional com o A1 como certificado de cliente (`tls_identity`). Falha de rede ou do emissor é tentada de novo pelo núcleo; uma DPS já recebida (`E0014`) é recuperada pelo `Id`.
- **Recusa.** Fica com o código do emissor; município fora do emissor nacional (`E0039`) vira `municipality_not_adhered`, com a explicação na tela. Corrigida a nota ("Corrigir") ou o cadastro, o novo envio monta e assina outra DPS com o mesmo número.
- **DANFSe.** A página da nota autorizada mostra os campos da NT 008 e o link da consulta pública, para imprimir ou salvar em PDF.

**IBS e CBS (#15).** O grupo `IBSCBS` sai pela competência da nota: a partir de 01/10/2026 para quem não é do Simples, de 01/01/2027 para o Simples. O emitente informa só a classificação; o emissor calcula os valores.

**Estorno (#14).** O consumidor de `med_finance.payment_reversed` age conforme o estado:

- aviso não conferido: fica sem nota;
- nota em revisão, recusada, ou na fila sem DPS assinada: vira "descartada";
- nota na fila com DPS assinada: espera a resposta do emissor e é cancelada quando sai;
- nota emitida: vira "cancelando" e um job registra o evento de cancelamento (`e101101`, motivo 9, "Pagamento estornado no caixa"). A recusa do evento fica com o código ("cancelamento recusado") e pode ser pedida de novo.

Cada nota do pagamento ainda aberta segue o estorno: a emitida e a substituta a caminho. O evento repetido não muda nada.

**Substituição (#204).** "Substituir", na nota emitida, troca uma NFS-e com erro por uma nova:

- **Dados.** O tomador (CPF ou CNPJ e nome; em branco, a nota nova sai sem tomador) e a discriminação vêm da nota antiga e podem ser corrigidos. O pagamento, o valor e a competência são os da antiga.
- **Motivo.** O código do leiaute (`cMotivo`: 01 desenquadramento do Simples, 02 enquadramento, 03 inclusão e 04 exclusão retroativa de imunidade ou isenção, 05 rejeição pelo tomador, 99 outros) e a descrição (`xMotivo`, de 15 a 255 caracteres), obrigatória em "Outros".
- **DPS.** A nota nova reserva série e número como na emissão e leva o grupo `subst` (`chSubstda` com a chave da antiga, `cMotivo` e `xMotivo`), depois de `cLocEmi`. O job a envia como uma emissão.
- **Autorizada.** A Sefin registra na antiga o evento de cancelamento por substituição (`e105102`); a app só anota: a antiga fica "substituída", ligada à nova (`replaced_by`), e a nova liga-se à antiga (`replaces`).
- **Recusada.** As duas ficam como estavam: a antiga emitida e a nova "recusada" com o código do emissor (o prazo do município para substituir, por exemplo), para enviar de novo ou descartar. Enquanto a substituta está na fila ou recusada, outra substituição da mesma nota é recusada (`replacement_pending`).
- **Relatório.** A substituída fica no mês dela, marcada `substituida`, e fora dos totais: o valor conta na nova.
- **Fora.** A substituição por decisão do Fisco e o cancelamento por análise fiscal.

**Relatório (#16).** Por mês da emissão, no fuso do consultório: a contagem e o total das notas emitidas e das canceladas, e um ZIP com o XML autorizado de cada nota e o `totais.csv`. O arquivo se chama `nfse-<CNPJ>-<ano>-<mês>.zip`, nunca com o nome de uma pessoa.

**O mês para a contabilidade (#231).** Resultado, no Financeiro, diz quantas notas do período faltam enviar ou foram recusadas e quantos pagamentos estão sem nota, com o link para resolver. O mesmo ZIP do relatório entra nos arquivos do período, com o nome só do período. Só quem lê o livro e o caixa de cada nota vê a conferência e o arquivo.

**Retenção e titular.** A guarda de retenção veta anonimizar o paciente que tem NFS-e emitida, cancelada ou substituída ainda no prazo fiscal: 5 anos contados do primeiro dia do ano seguinte ao do pagamento (CTN, art. 173). O relatório do titular lista o número e a situação de cada nota.

**Situações.**

| Situação | Segue para |
|---|---|
| Em revisão | Enviando, Descartada |
| Enviando | Emitida, Recusada, Descartada |
| Recusada | Enviando, Descartada |
| Emitida | Cancelando, Substituída |
| Cancelando | Cancelada, Cancelamento recusado, Substituída |
| Cancelamento recusado | Cancelando, Substituída |

Nada é apagado fisicamente.

## Acceptance

- A app ativa sobre o financeiro, a agenda, os pacientes e a Assinatura digital, e o assistente de configuração cria o livro.
- O cadastro do emitente confere cada campo e o A1; a alteração usa revisão (CAS).
- Uma segunda nota para o mesmo pagamento é recusada pelo banco; a substituta é do mesmo pagamento e liga-se à que substitui, uma a caminho por nota.
- **Quem lê.** Quem não lê o livro, ou é de outra organização, não lê nenhuma nota; quem lê o livro só vê as notas dos caixas que lê.
- **Conferência.** Pagamento do CNPJ do cadastro vira nota; de caixa que emite pelo profissional, de outro CNPJ ou antes do início, fica sem nota com o motivo.
- **Lote.** Uma confirmação envia todas as prontas; a repetida não envia de novo, e a recusa de uma não para as outras.
- **Emissão.** A DPS segue o XSD oficial v1.02 e a assinatura confere com o certificado; a nota emitida guarda a chave e o número; uma resposta perdida é recuperada sem segunda nota.
- **Recusa.** Município fora do emissor nacional é explicado; a nota pode ser enviada de novo ou descartada.
- **Estorno.** Em revisão, descarta; emitida, cancela no emissor; enviando, cancela assim que sai; cancelamento recusado pode ser pedido de novo.
- **Substituição.** A nota emitida é substituída com motivo; a DPS da nova leva `subst` com a chave da antiga e segue o XSD v1.02; autorizada, a antiga fica "substituída" e ligada à nova; recusada, as duas ficam como estavam, com o código. Nota não emitida, revisão desatualizada, quem não escreve o caixa e outra organização são recusados.
- **Relatório.** Os totais do mês batem com as notas, e o ZIP traz o XML de cada uma.
- **Credencial.** Ninguém além do sistema alcança o A1 para o TLS ou a assinatura SHA-1.

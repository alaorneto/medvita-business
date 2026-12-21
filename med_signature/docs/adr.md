# Decisões: Assinatura digital

## 1. Certificado em nuvem, custódia do A1, formato e verificação (#94)

Situação: **aceita** pelo responsável pelo produto em 14/12/2026.

## Context

Pesquisa de 14/12/2026, nas fontes oficiais citadas. "Não confirmado" marca o que não tem fonte oficial ou o que não foi possível abrir (o portal do ITI ficou instável durante a pesquisa).

### O que a suíte precisa

- **O profissional assina** o PDF do atendimento, da receita, do atestado, do pedido de exame e do laudo (#96, #160), e a Prescrição (#99) depende disso.
- **A clínica assina** a NFS-e com o A1 do CNPJ (#9), sem ninguém presente: o envio é um job.
- **Qualquer pessoa confere** o documento: a farmácia, o paciente, outro serviço (#98).
- **O cofre serve a outras apps** pelo `service_api` (Prescrição, NFS-e, Interoperabilidade), sem que elas leiam o certificado.

### O que o núcleo e o Medvita Core oferecem (Skeleton v0.27.0, Medvita Core v0.12.0)

- **Núcleo:**
  - `RecordService.seal`: um resumo SHA-256 do registro, dos anexos e de um `extra_digest` da app. O núcleo diz que não assina e entrega esse resumo às apps de assinatura (`docs/service-api.md`).
  - `DocumentService.issue`: o PDF emitido, com `sha256`; o corpo e a chave do armazenamento nunca saem do núcleo.
  - `OutboundService`: HTTP de saída só para os hosts de `runtime.outbound_hosts`, fora de uma requisição, que é por onde a app fala com o PSC.
  - `AppSecretService`: segredos de texto declarados em `runtime.secret_fields`, de escopo `organization` ou `instance`, cifrados com `APP_SECRET_ENCRYPTION_KEYS` e lidos só pela app dona.
  - Jobs com nova tentativa e medidores de uso (`register_usage_meter`, `BillingService.record_usage`).
  - Keyrings Fernet da implantação, com a chave fora do banco, rotação (`rotate_encryption_keys`) e checks `skeleton.E026`/`E027`. O `EncryptedTextField` usa esses keyrings, mas fica em `skeleton.common.crypto`, fora das superfícies públicas para apps: importá-lo gera `skeleton.W019`.
  - `PublicLinkService`: link sem conta, mas com validade de no máximo 90 dias e de 1 a 100 usos.
- **Medvita Core:** os painéis no atendimento e no documento e o tipo do documento emitido (alaorneto/medvita-core#100). O laudo emitido, com evento e encaixe, ainda está aberto (alaorneto/medvita-core#359), e é dele que #160 depende.

### Regras

- **Exclusividade da chave.** A chave privada fica sob "exclusivo controle, uso e conhecimento" do titular ([MP 2.200-2/2001, art. 6º](https://www.planalto.gov.br/ccivil_03/mpv/antigas_2001/2200-2.htm)). Guardar a chave de terceiros para assinar por eles é a atividade do PSC credenciado, em HSM homologado e com acesso de dois fatores ([DOC-ICP-17.01 v3.0, §§ 6.1 e 7.4.1, IN ITI 20/2020](https://www.gov.br/iti/pt-br/assuntos/legislacao/instrucoes-normativas/IN_20_2020_DOC_17.01_assinada.pdf)). Não se achou norma que trate de um SaaS guardar o A1 de pessoa física: não confirmado.
- **Documento médico.** [Resolução CFM 2.299/2021](https://abmes.org.br/public/arquivos/legislacoes/Resolucao-CFM-2299-2021-09-30.pdf):
  - prescrição, atestado, relatório, pedido de exame, laudo e parecer eletrônicos exigem assinatura ICP-Brasil (NGS2), verificável pelo validador do ITI (art. 4º);
  - o documento traz nome, CRM e endereço do médico, RQE quando cita especialidade, nome e documento do paciente, data e hora (art. 2º);
  - a plataforma de prescrição tem registro no CRM e diretor técnico médico (art. 5º) e confere a situação do médico no CFM (art. 8º). Isso é da Prescrição (#99).
- **Receita de controle.** Receita de controle especial e atestado eletrônicos só valem com assinatura qualificada, isto é, ICP-Brasil ([Lei 14.063/2020, art. 13](https://www.planalto.gov.br/ccivil_03/_ato2019-2022/2020/lei/l14063.htm)). Na Portaria 344/98 não há exceção. A receita de antimicrobiano aceita assinatura avançada, gov.br inclusive. A notificação eletrônica é numerada pelo SNCR, e só plataforma integrada a ele emite ([Anvisa, perguntas e respostas da RDC 1.000/2025](https://www.gov.br/anvisa/pt-br/centraisdeconteudo/publicacoes/medicamentos/controlados/perguntas-e-respostas-rdc-1000-2025-1-ed.pdf)). O SNCR é da Prescrição (#99).

### Certificado em nuvem (PSC)

- **API padrão.** O [DOC-ICP-17.01 v3.0, § 6.4](https://www.gov.br/iti/pt-br/assuntos/legislacao/instrucoes-normativas/IN_20_2020_DOC_17.01_assinada.pdf) obriga todo PSC à mesma interface, versão `v0`:
  - OAuth 2.0 com código de autorização e PKCE `S256` obrigatório, e `login_hint` com o CPF ou CNPJ;
  - sem *refresh token*;
  - a aplicação nunca coleta os fatores de autenticação do titular;
  - escopos:
    - `single_signature`: um hash, uso único;
    - `multi_signature`: vários hashes numa chamada, uso único;
    - `signature_session`: várias chamadas até o token vencer, em no máximo 7 dias para pessoa física e 30 para jurídica;
  - `POST /oauth/signature` recebe os hashes (Base64, algoritmo por OID) e devolve a assinatura `RAW` ou um CMS destacado;
  - `certificate-discovery` devolve o certificado;
  - o `client_id` sai de `/oauth/application_cert`, com um JWS assinado por certificado SSL ICP-Brasil da aplicação.
- **Os PSCs que o médico usa:**
  - **VIDaaS (Valid).** O certificado gratuito do CFM para médicos adimplentes é um A3 em nuvem da Valid, no VIDaaS, por um ano e renovável quatro vezes ([CFM](https://certificadodigital.cfm.org.br/perguntas-frequentes/)). A API é a IntegraICP v3 ([documentação](https://developers.integraicp.com.br/api-reference/v3/index.html)). A chave de acesso sai pelo time comercial de Saúde da Valid. Custo e aderência ao padrão do ITI: não confirmados.
  - **BirdID (Soluti).** `POST https://api.birdid.com.br/v0/oauth/signature`, nos campos do padrão ([documentação](https://docs.vaultid.com.br/workspace/cloud/api/uso-de-certificado/assinatura-digital)). A documentação manda o hash em hexadecimal, e o padrão em Base64. Credencial e custo: não confirmados.
  - **NeoID (Serpro).** Segue o § 6.4 ([procedimentos do PSC Serpro](https://repositorio.serpro.gov.br/docs/pcopsc.pdf)). A integração seria gratuita, mas só foi vista no resumo da busca da loja do Serpro: não confirmado.
  - **SafeID (Safeweb).** Cadastro da aplicação gratuito e por conta própria ([documentação](https://pscsafeweb.safewebpss.com.br/Docs/)). Os planos do integrador ([preços](https://www.safeweb.com.br/produtos/safeidintegracao)) são por mês:
    - 50 assinaturas: grátis;
    - 100: R$ 100, mais R$ 0,90 por excedente;
    - 500: R$ 400, mais R$ 0,64 por excedente;
    - 1.000: R$ 640, mais R$ 0,48 por excedente.
  - **RemoteID (Certisign).** A URL `…/api/v0/oauth/authorize` com PKCE e `single_signature` aparece em integrações do gov.br. A documentação pública não foi achada: não confirmado.

### Formato e verificação

- **O que o ITI pede.** O [guia do desenvolvedor do Validar](https://validar.iti.gov.br/guia-desenvolvedor.html) pede:
  - PAdES ICP-Brasil com a política AD-RB ou AD-RT do DOC-ICP-15;
  - o DocMDP; sem ele, o resultado é "Indeterminada";
  - no documento de saúde, os OIDs do CRM (`2.16.76.1.4.2.2.1`), da UF do CRM (`2.16.76.1.4.2.2.2`) e do tipo:
    - receita: `2.16.76.1.12.1.1`;
    - atestado: `…1.2`;
    - pedido de exame: `…1.3`;
    - registro de atendimento: `…1.6`;
    - laudo: `…1.11`.

  Onde esses OIDs ficam no PDF: não confirmado.
- **A política.** Na política PAdES do [DOC-ICP-15.03 v8.0](https://www.gov.br/iti/pt-br/assuntos/legislacao/instrucoes-normativas/IN032021_DOC_15.03_assinada.pdf), `sigPolicyId` é obrigatório e `signingTime` é proibido (tabela A.14). O CMS que o PSC devolve traz `signingTime` e não traz a política, então **não serve** para PAdES ICP-Brasil: a assinatura usa o modo `RAW`, e os atributos assinados são montados pela app. Os OIDs da v9.0 (IN 33/2025) não foram abertos: não confirmado.
- **Validar.** Não tem API pública de validação; recebe o arquivo, a URL ou o QR code e emite o relatório de conformidade. Pelo QR code, o Validar chama a URL do documento com `_format=application/validador-iti+json&_secretCode=<código>`, e espera o JSON com a URL do PDF assinado, 401 para código errado e 404 para documento desconhecido (guia do desenvolvedor).

### Bibliotecas

- [pyHanko](https://pypi.org/project/pyHanko/) (MIT, Python ≥ 3.11) assina PAdES em etapas, como pede o PSC ([assinatura interrompida](https://docs.pyhanko.eu/en/latest/lib-guide/signing.html)):
  1. calcula o hash do documento;
  2. monta os atributos assinados, com a política (`CAdESSignedAttrSpec`);
  3. manda o hash dos atributos ao PSC;
  4. recebe a assinatura e fecha o PDF.

  A biblioteca não interpreta políticas ICP-Brasil: a conformidade é da app, conferida no Validar.
- [cryptography](https://pypi.org/project/cryptography/) (Apache-2.0 ou BSD-3-Clause) lê o PKCS#12. Ela já vem instalada como dependência do núcleo, mas a app não a declara.
- Nenhuma das duas é dependência declarada das apps daqui: cada uma entra por uma issue própria (`AGENTS.md`).

## Decision

### Certificado do profissional: só em nuvem, pelo PSC

- O profissional (pessoa física) **assina só pelo PSC**: a app nunca recebe, guarda nem usa o A1 dele. A regra de exclusividade da chave (MP 2.200-2, art. 6º) e o DOC-ICP-17.01 põem a custódia de terceiros no PSC. O A3 em token ou cartão fica fora, porque exige software na máquina do usuário.
- **Interface:** a API padrão do DOC-ICP-17.01 § 6.4, num cliente único. Cada PSC é um backend que só traz o que diverge: URL base, codificação do hash e o fluxo próprio, quando o PSC não segue o padrão.
- **Ordem dos PSCs:**
  1. **VIDaaS**, porque é o certificado gratuito do CFM e o que a maioria dos médicos terá. Depende do acordo de canal com a Valid.
  2. **SafeID**, que tem cadastro por conta própria e cota gratuita: é o ambiente de desenvolvimento e homologação, e o segundo em produção.
  3. **BirdID** e **NeoID**, depois, pelo mesmo cliente.
- **Autorização:** a cada lote de assinaturas, o profissional autoriza no PSC (código + PKCE, `login_hint` com o CPF dele) com o escopo `signature_session`. O `lifetime` é o menor entre o que ele escolher e o fim do expediente, nunca mais que 12 horas. O token fica cifrado na app, no mesmo campo cifrado do A1, ligado ao profissional e ao certificado, e nunca vai para outra pessoa, log, evento ou URL. Ao vencer, o PSC pede a autorização de novo.
- **Credencial da aplicação:** o `client_id` e o `client_secret` de cada PSC são segredos de app da instância (`"scope": "instance"`), gravados pelo operador da plataforma. O certificado SSL ICP-Brasil da aplicação, que o `application_cert` exige, é da operação.

### A1 do CNPJ: só para a NFS-e, cifrado com chave fora do banco

- O cofre guarda o **A1 de pessoa jurídica** (e-CNPJ) da clínica, só para assinatura automática (NFS-e, #9). O A1 de pessoa física não é aceito.
- **No envio do arquivo:**
  - o titular, ou quem a organização autorizar a cadastrar, envia o `.pfx` e a senha uma vez;
  - a app abre o PKCS#12 e confere a cadeia, o CNPJ e a validade;
  - a chave privada (PKCS#8) e a cadeia são gravadas numa coluna cifrada com um keyring da implantação, com a chave fora do banco, como os demais segredos do núcleo. A app não inventa cifra nem guarda chave: usa o mecanismo do núcleo, com rotação e checks.
- **Pedido ao núcleo:** hoje esse mecanismo não é superfície pública para apps. Antes de #95, uma issue no Skeleton pede um campo cifrado público para apps, com keyring próprio das apps e incluído em `rotate_encryption_keys`. Contornar isso importando `skeleton.common.crypto` está fora (`AGENTS.md`).
- **O que nunca é guardado nem devolvido:** o arquivo `.pfx` e a senha. Nenhuma tela, API ou exportação devolve a chave.
- **Uso:** só no job da app dona, pelo `service_api` do cofre, com auditoria de cada assinatura (quem pediu, certificado, hash, finalidade). A chave decifrada vive só na memória do job.
- **Validade:** certificado vencido ou revogado é recusado. O cofre avisa 30 dias antes do vencimento.
- **O que a NFS-e pede (epic #9):** o leiaute nacional assina a DPS em XMLDSig **RSA-SHA1** e o emissor exige TLS mútuo com o mesmo A1. Por isso o A1, e só ele, assina também resumos SHA-1 (`sign_digests(algorithm="sha1")`) e entrega a cadeia e a chave em memória (`tls_identity`) ao certificado de cliente do núcleo (alaorneto/skeleton#1450). As duas coisas são só do sistema, numa app de `A1_APPS`, e o `repr` da identidade esconde a chave.

### Formato

- **PAdES AD-RB** do DOC-ICP-15.03, com DocMDP e os OIDs de saúde do guia do Validar no documento médico. O AD-RT, com carimbo do tempo de uma ACT, fica para depois.
- A assinatura no PSC usa o modo `RAW`, sobre os atributos assinados que a app monta com o pyHanko.
- O hash do documento é SHA-256.

### Verificação

- A página pública de verificação (#98) mostra o documento assinado, quem assinou, quando e o resultado. Ela atende ao contrato do QR code do Validar: a URL no QR code, o código secreto de até 64 caracteres com o paciente, o JSON para o Validar, 401 e 404.
- O resultado oficial é o do Validar, e a página leva até ele. O selo SHA-256 do núcleo continua existindo, e a assinatura ICP o completa.
- O QR code precisa valer enquanto o documento valer, e o `PublicLinkService` vence em até 90 dias e 100 usos. Como servir uma página pública permanente e sem conta é decidido em #98, com uma issue no núcleo se ele não oferecer o caminho. A decisão está na [seção 3](#3-a-página-de-verificação-do-documento-assinado-98).

### Interface do cofre

O `service_api` da Assinatura digital oferece às outras apps:

| Método | Para quê |
|---|---|
| `certificates(*, actor)` | Os certificados que o ator pode usar: os dele, no PSC, e os da organização que ele opera |
| `authorize_url(*, actor, certificate_id, return_url, lifetime)` | Começa a autorização no PSC, com PKCE; devolve a URL para onde a tela leva o profissional |
| `complete_authorization(*, actor, state, code)` | Fecha a autorização na volta do PSC |
| `sign_digests(*, actor, certificate_id, digests, purpose, idempotency_key)` | Assina hashes SHA-256 (até 50 por chamada). Pela PF, só o titular com sessão viva; pelo A1, só o sistema em job de app autorizada. Grava cada uso na auditoria |
| `certificate_chain(*, actor, certificate_id)` | O certificado e a cadeia, para montar o PAdES |

- O PAdES em si (montar os atributos, embutir a assinatura) fica numa função do `service_api` que usa `sign_digests`. A Prescrição e o laudo chamam essa função, e nenhuma app lê o certificado. Ela é o `sign_document` da decisão 2.
- O backend de cada PSC é um módulo da app (`backends/`), e o teste usa um dublê que assina com uma AC de teste. O CI nunca chama um PSC.

### Fora desta decisão

- A1 de pessoa física e A3 em token ou cartão.
- Carimbo do tempo (AD-RT).
- SNCR e a conferência da situação do médico no CFM, que são da Prescrição (#99).
- Assinatura gov.br (avançada), aceita só em parte das receitas.

## Consequences

- **Do responsável pelo produto:**
  - o acordo de canal com a Valid para o VIDaaS;
  - o cadastro no SafeID;
  - o certificado SSL ICP-Brasil da aplicação;
  - o keyring das apps configurado em produção, com a chave fora do banco.
- **O custo por assinatura** depende do PSC: o VIDaaS do CFM não cobra o médico, e o SafeID cobra o integrador por plano. A app registra cada assinatura num medidor (`med_signature.signature`) para a cobrança decidir.
- **Duas issues de biblioteca** entram antes do código: `cryptography` (cofre, #95) e `pyHanko` (PAdES, #96).
- **Uma issue no Skeleton** entra antes de #95: o campo cifrado público para apps.
- **A conformidade é conferida no Validar**, porque a biblioteca não conhece as políticas ICP-Brasil. Os testes conferem a estrutura: política, ausência de `signingTime` e DocMDP. A homologação confere o resultado no `validar.staging.iti.br`.
- **Ficam abertos:**
  - a versão vigente do DOC-ICP-15.03 (v9.0) e dos OIDs da política;
  - onde os OIDs de saúde ficam no PDF;
  - a aderência do VIDaaS e do RemoteID à API padrão.

  Cada um é conferido na issue que o usa.

## 2. O PDF assinado de um documento do núcleo (#96)

Decisões do responsável em 15/12/2026 (#96) e do levantamento da política, registradas na issue.

### Context

- O núcleo gera o PDF de um documento do registro (`DocumentService`), lido com a leitura do registro. No Medvita Core v0.16, só o laudo tem PDF (`issue_report_pdf`); o atendimento, a receita e o atestado ainda não.
- O PDF assinado é dado de saúde. Guardado num anexo de uma tabela desta app, ele seria lido por quem lê o cofre, e não por quem lê o prontuário.
- A política vigente da LPA PAdES do ITI é a AD-RB v1.3 (`2.16.76.1.7.1.11.1.3`). A v1.2 foi revogada em 23/07/2025, e a lista vale até 01/01/2027.

### Decision

- **O PDF assinado fica no núcleo**, como documento derivado do original: o mesmo registro, a mesma leitura, a etiqueta "Assinado digitalmente" e o link para o original (`DocumentService.derive`, alaorneto/skeleton#1394). O núcleo só aceita uma atualização incremental: o PDF assinado começa com os bytes selados do original.
- **Qualquer documento do núcleo que o profissional lê** pode ser assinado com o certificado dele em nuvem (`sign_document`). O encaixe em cada tela fica para quando houver PDF dela: o laudo é a #160; o atendimento e o documento emitido, a #97, com o PDF do Medvita Core v0.19.0 (alaorneto/medvita-core#402).
- **O registro da assinatura** (`DocumentSignature`) guarda só identificadores, o SHA-256 do selo do original e o do PDF assinado, a situação e o motivo em código. Ele não guarda título, paciente nem conteúdo.
- **A política AD-RB v1.3**, com o SHA-256 do arquivo dela (`23da544a…ace54dd`, igual ao da LPA e ao do arquivo baixado):
  - atributos assinados: só content-type, message-digest, signing-certificate-v2 e signature-policy-identifier. O `signingTime` fica fora, e nenhum atributo não assinado é exigido;
  - dicionário da assinatura: `/Filter /PBAD_PAdES` e `/SubFilter /PBAD.PAdES`, como exige a extensão `br-ext-mandatedPdfSigDicEntries` (`2.16.76.1.8.1`) da política e a tabela A.18 do DOC-ICP-15.03 v8.0. O pyHanko escreve o `/SubFilter`; o `/Filter` é trocado entre a preparação e o resumo, pelas etapas públicas do pyHanko;
  - DocMDP `P=2` na primeira assinatura, pela `/Reference` com `/TransformMethod /DocMDP`, como recomenda o guia do Validar. Uma segunda assinatura sobre o PDF assinado só assina.
- **A assinatura é interrompida, num job que roda como o profissional.** O pyHanko prepara a atualização e os atributos fora do banco, o `sign_digests` assina o resumo no PSC e o pyHanko fecha o CMS. Uma falha definitiva (sessão recusada, certificado vencido, PDF diferente do selo, cota) deixa a assinatura `failed` com o código e desfaz o uso do certificado. Uma falha passageira do PSC desfaz o job inteiro, e o núcleo tenta de novo.

### Fora desta decisão

- Os OIDs de saúde (CRM e tipo de documento, do guia do Validar): nenhuma fonte oficial diz onde ficam no PDF. Ficam para a homologação no Validar.
- Carimbo do tempo e as políticas AD-RT, AD-RC e AD-RA.
- O A1 da clínica, que só assina para a NFS-e.

### Consequences

- O PDF assinado passa no pyHanko com a AC de teste: íntegro, válido, confiável, cobrindo o arquivo inteiro, com a política e os dois nomes de filtro. O resultado no `validar.staging.iti.br` e a leitura do `/Filter /PBAD_PAdES` por leitores comuns (Adobe Reader) só a homologação confere.
- A próxima versão da LPA (depois de 01/01/2027) pode trocar a política: o OID e o hash ficam em `pades.py`, conferidos por teste.

## 3. A página de verificação do documento assinado (#98)

Decisão do responsável em 16/12/2026 (#98): fazer primeiro o caminho no núcleo, usar o `qrcode` que o núcleo já instala e seguir o contrato do Validar da seção 1.

### Context

- O Validar lê o QR code de um documento e chama a URL dele com `_format=application/validador-iti+json&_secretCode=<código>`. Ele espera o JSON com a URL do PDF assinado, 401 para código errado e 404 para documento desconhecido. O guia descreve o JSON da receita (`prescription.signatureFiles`) e não diz como a URL do PDF é protegida.
- No Skeleton v0.32.0 o `PublicLinkService` vence em até 90 dias. O handler não lê a query do GET e não tem ator para ler um documento.
- O documento assinado precisa ser conferido enquanto valer, por quem o recebe impresso ou em PDF, sem conta no Medvita.

### Decision

- **O link permanente do núcleo** (alaorneto/skeleton#1404, Skeleton v0.33.0): o escopo `verify` do manifesto é `permanent`, sem validade nem limite de usos, e declara a query `_format` e `_secretCode`. O link só termina revogado. O PDF assinado é anexado ao link (`attach_document`), e o núcleo o entrega quando o handler responde `PublicLinkDocument`. A app não lê o conteúdo do documento fora da leitura de quem o assinou.
- **A página impressa.** A primeira assinatura de um documento acrescenta uma página ao fim do PDF, do tamanho da última, com o QR code da URL e o texto: quem assinou, quando, o endereço e o código, e o Validar. A página entra na revisão que a assinatura cobre, antes do DocMDP `P=2`. Uma segunda assinatura sobre o PDF assinado é invisível e não cria outro link: o QR code da primeira continua valendo e entrega o PDF que ela assinou.
- **O código.** Dez caracteres sorteados (`secrets`) de um alfabeto sem `0`, `O`, `1` e `I`, 50 bits. Fica impresso na página. A app guarda só o SHA-256 do código com o `sysid` da assinatura, comparado em tempo constante, sem espaços, traços ou caixa. O código nunca vai para log, evento, erro ou nome de arquivo.
- **As respostas.**
  - `_format=application/validador-iti+json`: o JSON com a URL do PDF no mesmo link (`_format=application/pdf` e o código), 401 para código errado e 404 para link sem assinatura feita.
  - `_format=application/pdf` com o código: o PDF assinado, `inline` e sem cache.
  - Para pessoas, sem `_format`: a página pede o código. Com o código certo, mostra quem assinou (o nome do certificado, sem o CPF), quando, o emissor e a validade do certificado, o PDF e o link para o Validar; com o errado, 401.
  - A página não mostra paciente, título nem conteúdo do documento.
- **No mesmo savepoint.** O link é emitido, o PDF é derivado e anexado, e o resumo do código é gravado no job da assinatura. Uma falha desfaz tudo; sem `SKELETON_PUBLIC_URL`, a assinatura sai sem a página.
- **Contra varredura,** o limite do núcleo: 30 visitas por minuto por endereço e por link.

### Fora desta decisão

- O código digitado num campo do Validar: o QR code já leva o Validar até o link, e o código está na página impressa.
- A revogação do link quando o documento é anulado, que depende de um evento do núcleo ou do Medvita Core.
- A assinatura automática na assinatura do atendimento ou na emissão do documento: o autor assina pelo painel (#97).

### Consequences

- Quem tem o PDF ou a folha impressa tem o código: a página não protege o documento de quem o recebeu, só de quem adivinha o link. É o modelo do Validar.
- O JSON segue o formato da receita do guia. Se o Validar recusar outro tipo de documento, a homologação dirá o formato.
- A Assinatura digital passa a exigir o Skeleton v0.33.0.

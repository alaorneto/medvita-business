# Assinatura digital

O cofre de certificados ICP-Brasil da organização: o profissional assina pelo próprio certificado em nuvem, no PSC, e a clínica assina a NFS-e com o A1 do CNPJ, cifrado no cofre. As decisões de certificado, custódia, formato e verificação estão em [adr.md](adr.md); o contrato do serviço em [service-api.md](service-api.md).

## Contract

**Dependências.** Pacientes (o assistente de configuração e a página da clínica) e Prontuário (o laudo, o primeiro documento com PDF no núcleo). Todas pelo `service_api`. Do núcleo, o `DocumentService` (`get`, `content` e `derive`, desde a v0.31.0) para assinar os documentos dele (#96).

**Bibliotecas.** O `cryptography` (Apache-2.0 ou BSD-3-Clause), que lê o PKCS#12, confere a cadeia e assina com o A1, é o que o núcleo instala: o `django-skeleton` exige `cryptography>=51.0.0`. A app não o declara em `python_dependencies` nem traz cópia própria, para não disputar a versão com a do núcleo (#167). Um teste confere que o núcleo ainda o exige e que nenhuma outra app o usa fora dos testes.

O **qrcode** (BSD-3-Clause, Python puro), com que o pyHanko desenha o QR code da verificação (#98), também vem do núcleo: o `django-skeleton` exige `django-allauth[mfa]`, e o extra `mfa` exige `qrcode>=7.0.0,<9`. A app não o declara nem traz a roda (#178). Um teste confere, nos dois Pythons de destino, que o núcleo ainda instala um `qrcode` que o extra `qr` do pyHanko aceita (`>=7.3.1`), e outro, que nenhuma outra app o usa fora dos testes. Se o núcleo deixar de trazê-lo, a app passa a levar a roda.

O **pyHanko** 0.38.2 (MIT), que monta o PAdES (#96), vai no pacote da app, em `python_dependencies` (#168). Junto vão as 13 dependências dele que o núcleo não instala, todas em wheel puro (`py3-none-any`) e fixadas pelo SHA-256 (`tools/app_wheels.py`, veja `docs/development.md`):

- pyhanko-certvalidator 0.33.1, asn1crypto, tzlocal, oscrypto e uritools (MIT);
- o aiohttp (Apache-2.0 e MIT) e as dependências dele: aiohappyeyeballs (PSF-2.0), aiosignal, frozenlist, multidict, propcache e yarl (Apache-2.0) e attrs (MIT).

O pacote instala em qualquer alvo. O `lxml`, o `certifi` e o `idna` que o pyHanko pede vêm do núcleo, como o `cryptography`: o `lxml` pelo login SAML (`django-allauth[saml]`, `python3-saml`, `xmlsec`) e os outros dois pelo `requests`. Os três estão no lock do pacote de release do núcleo; sem eles, o agente recusa o conjunto de wheels antes de instalar. Um teste reprova se o núcleo deixar de trazê-los, se a app declarar um deles, se algum requisito das bibliotecas ficar sem dono (no alvo do núcleo e no Python 3.12) ou se outra app declarar ou importar o pyHanko.

**Tabelas.**

- `SignatureVault`: contêiner, um por organização. Quem o lê liga e usa o próprio certificado em nuvem; quem o altera (o administrador) cadastra o A1 da clínica.
- `Certificate`: um certificado do cofre, derivado dele. Pode ser:
  - `cloud`: a conta de um profissional num PSC, com o titular (`holder_user_id`). Começa `pending`, sem certificado; a primeira autorização traz do PSC o certificado público, o titular, o emissor, a série, a impressão digital e a validade. Uma conta viva por pessoa e PSC;
  - `company`: o A1 de pessoa jurídica da clínica, com a chave privada (PKCS#8) num `AppSecretField` e a cadeia. Um ativo por vez: o novo retira o anterior.

  Nunca guarda o CPF, nem no nome do titular, de onde sai o `:CPF` que a ICP-Brasil escreve no e-CPF; o CNPJ do A1 fica só no nome, como a autoridade o escreve. Guarda o `.pfx` e a senha muito menos.
- `Authorization`: uma autorização do profissional no PSC (`signature_session`). O `state` é guardado só como hash. O verificador PKCE, o endereço do PSC, o código e o token ficam em `AppSecretField`, e cada um é apagado quando deixa de servir. Duração de 5 minutos a 12 horas.
- `SignatureUse`: cada resumo assinado, imutável. Guarda o certificado, a autorização, quem pediu, a app que chamou, a finalidade, a chave de idempotência, a posição, o resumo e a assinatura.
- `DocumentSignature`: a assinatura de um documento do núcleo (#96). Guarda o documento original, o SHA-256 que o selo dele gravou, o certificado, quem pediu, a situação, o motivo de falha em código, o `SignatureUse` e o documento assinado (um documento do núcleo) com o SHA-256 dele. Na primeira assinatura de um documento, guarda também o link público de verificação e o SHA-256 do código (#98), nunca o código. Nunca guarda título, paciente nem conteúdo.

**Autorização no PSC.** Pela API padrão do DOC-ICP-17.01 § 6.4, num cliente único (`backends/standard.py`); cada PSC é um backend (`backends/safeid.py`).

1. O profissional pede, na página dele, a autorização por 1 a 12 horas. `authorize_url` grava a autorização `preparing` e um job.
2. O job (`med_signature.prepare_authorization`, sistema) lê o `client_id` da plataforma, um segredo da instância. Ele gera o `state` e o PKCE `S256` e grava o endereço do PSC cifrado; a autorização passa a `pending`.
3. A página de espera leva o profissional ao PSC, onde ele se autentica com o segundo fator. A app nunca vê a senha nem os fatores.
4. O PSC volta a `psc/return/` da organização com `code` e `state`. `complete_authorization` confere o titular e grava o código cifrado. A autorização passa a `exchanging`, e outro job entra na fila.
5. O job (`med_signature.exchange_authorization`) troca o código pelo token e lê o certificado em `certificate-discovery`, com estas conferências:
   - o PSC diz que autorizou um CPF;
   - o certificado é de pessoa física, do mesmo CPF, e está válido.

   Ele guarda o certificado público e o token cifrado e apaga o código e o verificador. O token dura o menor entre o `expires_in` do PSC e o que o profissional escolheu, e a autorização passa a `active`.

Recusa no PSC, CPF diferente, certificado vencido ou de pessoa jurídica deixam a autorização `failed`, com o motivo em código, e nada é guardado. O `login_hint` não é enviado: ele levaria o CPF numa URL.

**Assinatura.** `sign_digests` assina de 1 a 50 resumos SHA-256 (hexadecimal) e devolve a assinatura `RAW` (PKCS#1 v1.5, Base64) de cada um.

- **Certificado em nuvem:** só o titular, com autorização viva, pelo `POST /signature` do PSC. Um 401 ou 403 do PSC pede nova autorização (`authorization_required`); a nova, ao valer, encerra a anterior e apaga o token dela.
- **A1 da clínica:** só o sistema (`actor=None`), num job de uma app de `A1_APPS` (hoje a NFS-e e a Interoperabilidade, que apresenta o A1 no TLS mútuo da RNDS). A app que chama é lida da pilha de chamadas, nunca de um argumento. A chave é decifrada só na memória do job.
- Toda assinatura é conferida contra o certificado antes de ser devolvida.
- Cada resumo vira uma `SignatureUse`, e cada chamada conta no medidor `med_signature.signature`. A mesma chave com os mesmos resumos devolve as mesmas assinaturas, sem nova chamada ao PSC.

**Assinatura de documento (#96).** O profissional assina com o próprio certificado em nuvem qualquer documento disponível do núcleo que ele lê (`sign_document`):

1. A chamada confere o titular, a leitura do documento (`DocumentService.get`), o documento `available`, o certificado válido e a sessão viva no PSC, grava a `DocumentSignature` pendente com o SHA-256 do selo e põe o job `med_signature.sign_document` na fila.
2. O job roda como o profissional, e o núcleo confere de novo a leitura dele. Ele lê o PDF selado (`DocumentService.content`) e confere o SHA-256 com o do pedido.
3. O pyHanko (`pades.py`) monta a atualização incremental e os atributos assinados, fora do banco. O `sign_digests` assina o resumo no PSC (finalidade `med_signature.document`), e o pyHanko fecha o CMS.
4. O `DocumentService.derive` grava o PDF assinado como documento do núcleo derivado do original: o mesmo registro, a mesma leitura e a etiqueta "Assinado digitalmente". A assinatura passa a `signed`.

O PDF segue a política PAdES AD-RB v1.3 da ICP-Brasil (`2.16.76.1.7.1.11.1.3`, com o hash do arquivo da política):

- os atributos assinados são só os quatro que ela exige, sem `signingTime`;
- o dicionário leva `/Filter /PBAD_PAdES` e `/SubFilter /PBAD.PAdES`;
- a primeira assinatura certifica com DocMDP `P=2`; outra assinatura sobre o PDF assinado só assina.

As decisões estão em [adr.md](adr.md#2-o-pdf-assinado-de-um-documento-do-núcleo-96).

Uma falha definitiva deixa a assinatura `failed` com o código e desfaz o uso do certificado: sessão recusada pelo PSC (`authorization_required`), certificado vencido ou inativo, PDF que não confere mais com o selo (`document_changed`), documento indisponível ou cota esgotada. O PSC fora do ar faz o núcleo tentar o job de novo. A varredura encerra (`timed_out`) a assinatura que passou de uma hora pendente.

**O laudo assinado pelo painel (#160).** Na página do laudo emitido do Prontuário, o painel "Assinatura digital" (encaixe `med_records.report_panels`, sem selo de suíte) deixa o executante assinar o laudo com o próprio certificado em nuvem, pelo caminho da #96 (`sign_report` → `sign_document`):

- O PDF assinado é o mais recente disponível do laudo que ainda não é assinado (`RecordsService.report_pdfs` e `DocumentService.get`). Sem ele, o painel pede "Gere o PDF do laudo para assinar", e a página do laudo tem o botão.
- **Só o autor do laudo assina.** Para ele, o painel diz o que falta, quando falta, com o link para a Assinatura digital: ligar a conta, autorizar uma sessão, ou renovar o certificado vencido (com a data em que venceu). Para quem só lê o laudo, o painel aparece só quando há assinatura a mostrar, e sem o botão.
- O laudo substituído por uma retificação não é mais assinado; as assinaturas que ele já tinha continuam no painel.
- As assinaturas aparecem com a situação nos tons da base (Assinando, Assinado, Não assinado) e o motivo da falha. A assinatura feita leva ao PDF assinado pelo download do próprio Prontuário (`med_records:report_pdf_download`), que registra a impressão na trilha. Depois de uma falha, o autor assina de novo, com outra chave.

**O atendimento e o documento assinados pelo painel (#97).** O atendimento assinado e o documento clínico emitido (receita, atestado, solicitação de exames, declaração, encaminhamento) têm PDF do núcleo desde o Medvita Core v0.19.0 (alaorneto/medvita-core#402). O mesmo painel "Assinatura digital" entra na página de cada um (encaixes `med_records.encounter_panels` e `med_records.document_panels`), com as mesmas regras do laudo (`encounter_signing` e `sign_encounter`, `document_signing` e `sign_clinical_document`):

- O PDF assinado é o mais recente disponível do registro que ainda não é assinado (`RecordsService.encounter_pdfs` e `document_pdfs`). Sem ele, o painel pede "Gere o PDF do atendimento" ou "do documento", e a página tem o botão "Gerar PDF".
- **Só o autor assina**; quem só lê o registro vê o painel quando há assinatura a mostrar, sem o botão. A Recepção não lê o registro, então não vê o painel nem assina.
- O documento substituído não é mais assinado. O atendimento nunca é substituído: a correção é um adendo, um atendimento à parte.
- A assinatura feita leva ao PDF assinado pelo download do Prontuário (`med_records:encounter_pdf_download` e `med_records:document_pdf_download`), que registra a impressão na trilha.
- A assinatura não acontece sozinha na assinatura do atendimento nem na emissão do documento.

**A verificação do documento assinado (#98).** A primeira assinatura de um documento acrescenta uma página ao fim do PDF, antes de assinar. Ela traz o QR code de um link público permanente do núcleo (escopo `verify`), quem assinou, quando, o endereço do link, um código de dez caracteres e o Validar do ITI. A assinatura cobre a página. A hora, na página impressa e na pública, é a do relógio da clínica. Uma segunda assinatura sobre o PDF assinado é invisível e não cria outro link. As decisões estão em [adr.md](adr.md#3-a-página-de-verificação-do-documento-assinado-98).

O link atende ao contrato do QR code do Validar:

| Pedido | Resposta |
|---|---|
| `GET <link>` | A página pede o código |
| `GET <link>?_secretCode=<código>` | Quem assinou (o nome do certificado, sem CPF), quando, o emissor e a validade do certificado, o PDF e o link para o Validar. Código errado: 401 |
| `GET <link>?_format=application/validador-iti+json&_secretCode=<código>` | `{"version":"1.0.0","prescription":{"signatureFiles":[{"url":"<link>?_format=application/pdf&_secretCode=<código>"}]}}`. Código errado: 401. Link sem assinatura feita: 404 |
| `GET <link>?_format=application/pdf&_secretCode=<código>` | O PDF assinado, que o núcleo entrega do documento anexado ao link |

O código é comparado sem espaços, traços ou caixa. A página não mostra paciente, título nem conteúdo. Link desconhecido, alterado ou revogado e POST recebem a recusa neutra do núcleo (404), e o núcleo limita as visitas a 30 por minuto por endereço e por link. Sem `SKELETON_PUBLIC_URL`, a assinatura sai sem a página.

**A1 da clínica.** O administrador envia o `.pfx` e a senha em **Configuração › Prontuário › Assinatura digital** (#230). A app abre o PKCS#12 e confere:

- a chave RSA, que deve ser a do certificado;
- o CNPJ, sem CPF;
- a validade;
- a cadeia, até a autoridade.

A chave é gravada em PKCS#8 no campo cifrado do núcleo. O arquivo e a senha nunca são gravados, e nenhuma tela, API ou exportação devolve a chave.

**Varredura.** O job `med_signature.sweep` roda a cada hora:

- apaga o token das autorizações vencidas;
- encerra as que ficaram esperando mais de uma hora (`timed_out`);
- avisa uma vez, 30 dias antes de vencer, cada certificado em uso: o do profissional ao titular, o da clínica a quem criou o cofre.

**Situações.**

| Situação | Quando |
|---|---|
| Certificado `pending` | Conta ligada, sem a primeira autorização |
| Certificado `active` | Com o certificado lido do PSC, ou o A1 conferido |
| Certificado `retired` | Retirado pelo titular ou trocado por outro A1: a chave é apagada e as autorizações vivas terminam |
| Autorização `preparing` / `pending` / `exchanging` | Enquanto o job prepara, o profissional autoriza e o job troca o código |
| Autorização `active` | Token vivo até `expires_at` |
| Autorização `failed` / `ended` | Recusada ou vencida, com o motivo em código. O token é apagado |

Uma autorização recusada ou vencida deixa sem assinatura o que esperava por ela, e a mensagem diz isso e o que fazer (#230).

Nada é apagado fisicamente.

**Pontos de extensão.**

- `register_setup_step("med_signature.vault", ordem 70)`.
- O encaixe `skeleton.user_menu`, com a "Assinatura digital" no menu da conta para quem lê o cofre. A página fica em Você, no menu da configuração, e a espera da autorização volta sempre a ela (#230).
- Os encaixes `med_records.report_panels`, `med_records.encounter_panels` e `med_records.document_panels`, com o painel "Assinatura digital" do laudo emitido (`med_signature.report`, #160), do atendimento assinado (`med_signature.encounter`, #97) e do documento emitido (`med_signature.document`, #97), e o domínio de situações `med_signature.document_signature` do `status_badge`.
- Os jobs `med_signature.prepare_authorization`, `med_signature.exchange_authorization`, `med_signature.sign_document` (como o profissional) e `med_signature.sweep` (periódico, a cada hora).
- O medidor `med_signature.signature` e o tipo de notificação `med_signature.certificate_expiring`.
- No manifesto: o host `pscsafeweb.safewebpss.com.br`, os segredos da instância `safeid_client_id` e `safeid_client_secret`, a tela de administração "Assinatura digital" e o link público `verify` (permanente, com a query `_format` e `_secretCode`), atendido por `med_signature.verify` (#98).

**Registro no PSC.** O endereço de volta (`redirect_uri`) é `SKELETON_PUBLIC_URL` + `/o/<organização>/apps/med_signature/psc/return/`, um por organização. O operador o cadastra na aplicação da plataforma no PSC (decisão do responsável em 15/12/2026, em #95). Sem `SKELETON_PUBLIC_URL` em `https://`, a autorização é recusada (`Unavailable`).

## Acceptance

- A app ativa sobre os pacientes e o prontuário, e o assistente de configuração cria o cofre, lido pelos grupos escolhidos.
- **Conta e autorização.**
  - O profissional liga a conta no SafeID e autoriza de 5 minutos a 12 horas. Fora disso, a autorização é recusada.
  - A volta do PSC só é aceita do titular, uma vez, com o `state` da autorização. Outra pessoa, `state` desconhecido ou repetido dão 404.
  - Recusa no PSC, certificado de outro CPF, de pessoa jurídica ou vencido deixam a autorização "falhou", e nada é guardado.
  - O token, o código e o verificador nunca aparecem em página, log, evento, erro ou URL, e são apagados ao vencer ou encerrar.
- **Assinatura.**
  - O titular com sessão viva assina até 50 resumos. Sem sessão viva, ou com o token recusado pelo PSC, a chamada pede nova autorização.
  - Outra pessoa não usa o certificado de alguém (404). Uma pessoa não usa o A1 da clínica, nem o sistema chamado de fora de `A1_APPS` (Forbidden).
  - A assinatura confere contra o certificado. A mesma chave devolve as mesmas assinaturas; outra lista de resumos com a mesma chave é recusada.
  - Cada resumo gera uma `SignatureUse` e o consumo do medidor.
- **A1 da clínica.**
  - Um e-CNPJ válido com a senha certa é aceito, com a cadeia. O novo retira o anterior e apaga a chave dele.
  - São recusados com o motivo: senha errada, arquivo inválido, certificado de pessoa física, vencido ou com cadeia quebrada.
  - Nenhuma tela ou API devolve a chave, o arquivo nem a senha. Quem só lê o cofre não vê o A1.
- **Assinatura de documento.**
  - O titular com sessão viva assina o PDF do laudo, e o PDF assinado fica no registro do laudo, com a etiqueta e o link para o original, lido por quem lê o laudo.
  - O PDF assinado começa com os bytes do original, passa no pyHanko com a AC de teste (íntegro, válido, confiável, cobrindo o arquivo) e traz a política, os dois filtros e só os quatro atributos. Um byte alterado depois da assinatura a quebra.
  - Outra pessoa, quem não lê o documento, outra organização e o A1 da clínica não pedem a assinatura. Sem sessão viva, ela é recusada e nada é gravado.
  - O PSC que recusa o token, o PDF que não confere com o selo e a assinatura esquecida deixam `failed` com o código, sem documento derivado nem uso do certificado. O PSC fora do ar é tentado de novo.
  - Uma segunda assinatura sobre o PDF assinado guarda as duas.
- **Verificação (#98).**
  - A primeira assinatura acrescenta a página com o QR code, o endereço, o código e o Validar, e o PDF continua íntegro, válido e cobrindo o arquivo. A segunda é invisível e não cria link.
  - A página pede o código; com o código certo, mostra quem assinou e quando e entrega o PDF assinado, idêntico ao do núcleo. O código errado dá 401, sem o código na resposta.
  - O Validar recebe o JSON com a URL do PDF, 401 para código errado e 404 para link alterado. POST e link desconhecido dão 404, e a 31ª visita no minuto dá 429.
  - Uma assinatura que falha não deixa link. Só o resumo do código é guardado.
- **Laudo pelo painel (#160).**
  - O executante assina pelo painel e baixa o PDF assinado, válido no pyHanko com a AC de teste; pedir de novo enquanto assina devolve a mesma assinatura, e depois de assinado é recusado.
  - Outro profissional vê a assinatura feita, sem o botão, e não assina (404 na ação, `Forbidden` no serviço); a Recepção não vê nem assina.
  - O laudo substituído não oferece assinatura; o certificado vencido é recusado com a mensagem e a data; sem conta, sem sessão ou sem PDF, o painel diz o que fazer.
  - Depois de uma falha, o autor assina de novo.
  - O contrato do encaixe: os passos do `assert_slot_contract` um a um, menos o 4 (alaorneto/skeleton#1402).
- **Atendimento e documento pelo painel (#97).**
  - O autor assina pelo painel e baixa o PDF assinado, válido no pyHanko; pedir de novo enquanto assina devolve a mesma assinatura, e depois de assinado é recusado.
  - Outro profissional vê a assinatura feita, sem o botão, e não assina (404 na ação, `Forbidden` no serviço); a Recepção recebe 404 e `NotFound`.
  - Sem PDF, o painel pede o PDF do atendimento ou do documento; o documento substituído não oferece assinatura; o rascunho é `NotFound`.
- **Varredura.** O token vencido é apagado, a autorização esquecida é encerrada e o aviso de vencimento sai uma vez por certificado.
- O CI nunca chama um PSC: os testes usam um dublê de backend com uma AC de teste e o `outbound_double` do núcleo.

# API de serviço: Assinatura digital

`applications.med_signature.service_api.SignatureService`, no contrato do núcleo: métodos keyword-only com `actor`, DTOs congelados e `idempotency_key` em toda criação. A autorização de cada método está na docstring dele e no resumo de [spec.md](spec.md#contract).

## Serviços

| Método | Para quê |
|---|---|
| `setup(*, actor, reader_group_ids, idempotency_key) -> VaultInfo` | Cria o cofre e o compartilha para leitura. A mesma chave devolve o mesmo cofre |
| `vault(*, actor) -> VaultInfo` | O cofre, e se o ator o altera |
| `is_set_up(*, actor) -> bool` | Se o cofre existe (passo do assistente) |
| `certificates(*, actor) -> tuple[CertificateInfo, ...]` | Os certificados que o ator usa: os dele, em nuvem, e o A1 para quem altera o cofre. O sistema vê só o A1 |
| `link_account(*, actor, provider, idempotency_key) -> CertificateInfo` | Liga a conta do ator num PSC (`safeid`) |
| `register_company_certificate(*, actor, pfx_base64, password, idempotency_key) -> CertificateInfo` | Cadastra o A1 do CNPJ e retira o anterior. Só quem altera o cofre |
| `retire_certificate(*, actor, certificate_id, expected_revision) -> CertificateInfo` | Retira uma conta ou o A1, apaga a chave e termina as autorizações |
| `certificate_chain(*, actor, certificate_id) -> CertificateChain` | O certificado e a cadeia em PEM, para o PAdES (#96) |
| `authorize_url(*, actor, certificate_id, return_url, lifetime) -> AuthorizationInfo` | Começa a autorização no PSC (5 min a 12 h). Volta `preparing`; o endereço do PSC sai em `authorization` |
| `authorization(*, actor, authorization_id) -> AuthorizationInfo` | Uma autorização do titular, com `authorize_url` enquanto ela está `pending` |
| `complete_authorization(*, actor, state, code, error) -> AuthorizationInfo` | A volta do PSC: grava o código e põe a troca na fila, ou encerra com `denied` |
| `end_authorization(*, actor, authorization_id) -> AuthorizationInfo` | Encerra a sessão antes da hora e apaga o token |
| `sign_digests(*, actor, certificate_id, digests, purpose, idempotency_key, algorithm) -> tuple[SignedDigest, ...]` | Assina de 1 a 50 resumos em `RAW`, SHA-256 por padrão. Pelo certificado em nuvem, só o titular com sessão viva; pelo A1, só o sistema, numa app de `A1_APPS`. `algorithm="sha1"` (o XMLDSig da NFS-e) só no A1, pelo sistema. Chame de um job |
| `tls_identity(*, actor, certificate_id) -> TlsIdentity` | A cadeia e a chave do A1 em memória, para o certificado de cliente de uma chamada externa (`OutboundService(client_certificate=...)`). Só o sistema, numa app de `A1_APPS`; nunca gravar nem registrar |
| `sign_document(*, actor, certificate_id, document_id, idempotency_key) -> DocumentSignatureInfo` | Pede a assinatura PAdES AD-RB de um documento do núcleo que o ator lê, com o certificado dele em nuvem e sessão viva (#96). Volta `pending`; um job, como o ator, assina no PSC e grava o PDF assinado como documento derivado do original, no mesmo registro |
| `document_signature(*, actor, signature_id) -> DocumentSignatureInfo` | Uma assinatura que o ator pediu, para acompanhar o job |
| `document_signatures(*, actor, document_id) -> tuple[DocumentSignatureInfo, ...]` | As assinaturas de um documento, original ou assinado, para quem o lê |
| `report_signing(*, actor, report_id) -> RecordSigning` | Onde está a assinatura de um laudo emitido do Prontuário para o ator (#160): se ele assina, por que ainda não, e as assinaturas dos PDFs do laudo |
| `encounter_signing(*, actor, encounter_id) -> RecordSigning` | O mesmo para um atendimento assinado (#97) |
| `document_signing(*, actor, document_id) -> RecordSigning` | O mesmo para um documento clínico emitido (#97) |
| `sign_report(*, actor, report_id) -> DocumentSignatureInfo` | O autor do laudo assina o PDF que `report_signing` aponta (#160), por `sign_document`. Pedir de novo enquanto assina devolve a mesma assinatura |
| `sign_encounter(*, actor, encounter_id) -> DocumentSignatureInfo` | O mesmo para o atendimento assinado, com o PDF que `encounter_signing` aponta (#97) |
| `sign_clinical_document(*, actor, document_id) -> DocumentSignatureInfo` | O mesmo para o documento clínico emitido, com o PDF que `document_signing` aponta (#97). `document_id` é o documento do Prontuário, não um documento do núcleo |

## DTOs

Todos são congelados, com datas em UTC:

- `VaultInfo`;
- `CertificateInfo`: tipo, PSC, situação, titular (usuário), nome do titular, emissor, série, impressão digital, validade, `expired` e `expiring` (30 dias), e `authorized_until` e `authorization_id` da sessão viva;
- `AuthorizationInfo`;
- `SignedDigest`: o resumo e a assinatura em Base64;
- `CertificateChain`;
- `TlsIdentity`: a cadeia e a chave em PEM, com um `repr` que esconde a chave;
- `DocumentSignatureInfo`: o documento original, o certificado, quem pediu, a situação (`pending`, `signed`, `failed`), o motivo em código, o documento assinado (`signed_document_id`, um documento do núcleo) e as datas;
- `RecordSigning`: o registro (`kind` `report`, `encounter` ou `document`, e `record_id`), a situação para o ator (`signable`, `signing`, `signed`, `no_account`, `certificate_inactive`, `certificate_expired`, `certificate_not_yet_valid`, `authorization_required`, `no_pdf`, `replaced` ou `not_author`), se ele é o autor, o código da retificação ou da substituição, o certificado e a validade dele, o PDF a assinar e as assinaturas.

Nenhum traz a chave privada, o token, o código, o verificador, o `.pfx`, a senha nem o CPF. O CNPJ do A1 aparece só no nome do titular, como a autoridade o escreve.

## Erros que pedem ação de quem chama

- `Conflict("authorization_required")`: o titular precisa autorizar no PSC de novo. A tela leva a `authorize_url`.
- `Conflict("certificate_expired")`, `Conflict("certificate_inactive")`: o certificado não serve, por estar vencido, sem a primeira autorização ou retirado.
- `Conflict("idempotency_mismatch")`: a mesma chave veio com outros resumos, ou com outro documento ou certificado.
- `Conflict("document_unavailable")`: o documento do núcleo ainda não está disponível (o PDF não foi gerado).
- Uma assinatura de documento que falha no job fica `failed`, com o código em `error`: `authorization_required`, `certificate_expired`, `certificate_inactive`, `document_changed` (o PDF não confere mais com o selo), `document_unavailable`, `quota_exceeded`, `not_pdf` ou `timed_out` (o job desistiu em uma hora).
- `sign_report`, `sign_encounter` e `sign_clinical_document`: `Forbidden("not_author")` para quem não é o autor do registro; `Conflict` com a situação de `report_signing`, `encounter_signing` ou `document_signing` quando não dá para assinar, ou `already_signed`; `NotFound` para rascunho ou registro ilegível.
- `Unavailable`: o PSC não respondeu ou devolveu uma assinatura que não confere. O job tenta de novo.

## Pontos de extensão usados

- **Núcleo:**
  - `OutboundService`, só para `pscsafeweb.safewebpss.com.br`, num job;
  - `AppSecretService` (`safeid_client_id` e `safeid_client_secret`, da instância) e `AppSecretField` (chave do A1, verificador, endereço do PSC, código e token);
  - `JobService` e `register_periodic` (`med_signature.sweep`), e o job `med_signature.sign_document`, que roda como o ator;
  - `DocumentService.get`, `content` e `derive` (#96): a leitura do PDF selado e o PDF assinado guardado no registro do original;
  - `BillingService.record_usage` (medidor `med_signature.signature`);
  - `NotificationService` (`med_signature.certificate_expiring`);
  - o encaixe `skeleton.user_menu`;
  - `register_status("med_signature.document_signature")`, as situações da assinatura no `status_badge`.
- **Medvita Core:** `register_setup_step("med_signature.vault", order 70)`, `PatientService.setup_flow` e `clinic_page`; os encaixes `med_records.report_panels`, `med_records.encounter_panels` e `med_records.document_panels`; `RecordsService.report`, `report_pdfs`, `encounter`, `encounter_pdfs`, `document` e `document_pdfs` e as rotas de download dos PDFs (#160, #97; Medvita Core v0.19.0).

A app ainda não publica eventos. A página de verificação (#98) chega num próximo item do epic #93.

## Histórico de versões

- 0.1.0: primeira versão (epic #93).
- 0.4.0: `sign_digests(algorithm="sha1")` e `tls_identity` para o A1, usados pela NFS-e (epic #9).
- 0.6.0: sem mudança no contrato; a página do A1 vai para Configuração › Prontuário (#230).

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
| `sign_digests(*, actor, certificate_id, digests, purpose, idempotency_key) -> tuple[SignedDigest, ...]` | Assina de 1 a 50 resumos SHA-256 em `RAW`. Pelo certificado em nuvem, só o titular com sessão viva; pelo A1, só o sistema, numa app de `A1_APPS`. Chame de um job |

## DTOs

Todos são congelados, com datas em UTC:

- `VaultInfo`;
- `CertificateInfo`: tipo, PSC, situação, titular (usuário), nome do titular, emissor, série, impressão digital, validade, `expired` e `expiring` (30 dias), e `authorized_until` e `authorization_id` da sessão viva;
- `AuthorizationInfo`;
- `SignedDigest`: o resumo e a assinatura em Base64;
- `CertificateChain`.

Nenhum traz a chave privada, o token, o código, o verificador, o `.pfx`, a senha nem o CPF. O CNPJ do A1 aparece só no nome do titular, como a autoridade o escreve.

## Erros que pedem ação de quem chama

- `Conflict("authorization_required")`: o titular precisa autorizar no PSC de novo. A tela leva a `authorize_url`.
- `Conflict("certificate_expired")`, `Conflict("certificate_inactive")`: o certificado não serve, por estar vencido, sem a primeira autorização ou retirado.
- `Conflict("idempotency_mismatch")`: a mesma chave veio com outros resumos.
- `Unavailable`: o PSC não respondeu ou devolveu uma assinatura que não confere. O job tenta de novo.

## Pontos de extensão usados

- **Núcleo:**
  - `OutboundService`, só para `pscsafeweb.safewebpss.com.br`, num job;
  - `AppSecretService` (`safeid_client_id` e `safeid_client_secret`, da instância) e `AppSecretField` (chave do A1, verificador, endereço do PSC, código e token);
  - `JobService` e `register_periodic` (`med_signature.sweep`);
  - `BillingService.record_usage` (medidor `med_signature.signature`);
  - `NotificationService` (`med_signature.certificate_expiring`);
  - o encaixe `skeleton.user_menu`.
- **Medvita Core:** `register_setup_step("med_signature.vault", order 70)`, `PatientService.setup_flow` e `clinic_page`.

A app ainda não publica eventos. O PAdES (#96) e a página de verificação (#98) chegam nos próximos itens do epic #93.

## Histórico de versões

- 0.1.0: primeira versão (epic #93).

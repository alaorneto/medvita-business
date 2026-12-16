# med_signature: Assinatura digital

Regras do repositório: [`../AGENTS.md`](../AGENTS.md), e por ele as do núcleo e do Medvita Core. Este arquivo só traz o que é próprio desta app.

## Propósito e limites

O cofre de certificados ICP-Brasil: a conta do profissional no PSC (certificado em nuvem) e o A1 do CNPJ da clínica, para a NFS-e. Assina resumos SHA-256 para as outras apps, pelo `service_api`, e assina em PAdES AD-RB os documentos do núcleo, guardando o PDF assinado no próprio núcleo (#96).

**Não faz:**

- A1 de pessoa física;
- A3 em token ou cartão;
- assinatura gov.br;
- carimbo do tempo;
- SNCR e a situação do médico no CFM (#99).

## Tabelas

- **Contêiner:** `SignatureVault`.
- **Derivadas:**
  - `Certificate`, sem CPF nem CNPJ, com a chave do A1 num `AppSecretField`;
  - `Authorization`, com o `state` só em hash e os segredos cifrados;
  - `SignatureUse`, imutável;
  - `DocumentSignature`, com só identificadores, hashes e códigos.

## Invariantes

1. A chave do profissional nunca entra na app: ele assina só pelo PSC. O A1 aceito é só o de pessoa jurídica (CNPJ, sem CPF).
2. O `.pfx` e a senha nunca são gravados, e a chave, o token, o código, o verificador e o endereço do PSC nunca aparecem em DTO, página, log, evento, erro, URL ou nome de arquivo. Um `PscError` só leva o código.
3. O certificado em nuvem só é usado pelo titular, com uma autorização viva. O A1 só é usado pelo sistema, num job de uma app de `A1_APPS`; a app que chama é lida da pilha de chamadas, nunca de um argumento.
4. Toda assinatura é conferida contra o certificado antes de ser devolvida, e cada resumo assinado é uma `SignatureUse`, mais o consumo do medidor `med_signature.signature`.
5. O PSC só é chamado por um backend de `backends/`, num job, pelo `OutboundService`. Os testes usam `backends.override` ou `outbound_double`, e o CI nunca chama um PSC.
6. O `client_id` e o `client_secret` de cada PSC são segredos da instância, lidos só num job. O `login_hint` não é enviado, para o CPF não ir numa URL.
7. A autorização dura de 5 minutos a 12 horas, e a sua volta só é aceita do titular, uma vez. O token é apagado ao vencer, encerrar, falhar ou retirar a conta.
8. O PDF assinado é um documento do núcleo derivado do original (`DocumentService.derive`), lido com a leitura do registro dele. Nenhuma tabela desta app guarda PDF, título ou dado do paciente.
9. O `pades.py` não toca o banco: as corrotinas do pyHanko rodam fora de qualquer chamada ao ORM. A política (OID e hash do arquivo), os atributos e os filtros são os de `docs/adr.md`, conferidos por teste.
10. A página de verificação (#98) só existe na primeira assinatura de um documento e mostra só o que o certificado e a assinatura dizem: nunca o paciente, o título ou o conteúdo. O código fica impresso no PDF; a app guarda só o SHA-256 dele, e o PDF só sai pelo documento anexado ao link do núcleo.

## Testes e especificação

- Testes: `python -m pytest med_signature/tests -q -n 3` a partir da raiz, com o ambiente de `docs/development.md`.
- Especificação em `docs/spec.md`, decisões em `docs/adr.md` e contrato em `docs/service-api.md`.

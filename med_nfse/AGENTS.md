# med_nfse: NFS-e

Regras do repositório: [`../AGENTS.md`](../AGENTS.md), e por ele as do núcleo e do Medvita Core. Este arquivo só traz o que é próprio desta app.

## Propósito e limites

A NFS-e nacional de cada pagamento do consultório (CNPJ): o cadastro do emitente, o aviso do pagamento, a conferência, a DPS assinada com o A1 da clínica e enviada ao emissor nacional, o DANFSe, o cancelamento depois do estorno e o relatório do mês para a contabilidade.

A nota emitida com erro é substituída por uma nova (grupo `subst` da DPS); a antiga fica "substituída".

**Não faz:** emissor de município fora do padrão nacional, A3 em token ou cartão, substituição por decisão do Fisco, NFS-e de pessoa física (é o Receita Saúde) e apuração de tributos (ADR 1).

## Tabelas

- **Contêiner:** `NfseBook`.
- **Derivadas:** `Emitter`, `PaymentNotice` e `Invoice`.
- **Dados pessoais:** nome e documento do tomador e os XML da DPS e da NFS-e, em `personal_fields`.

## Invariantes

1. Uma nota por pagamento e um número de DPS por série do emitente (restrições do banco).
2. O número da DPS é reservado uma vez e nunca reusado; a DPS assinada fica guardada e é o mesmo documento em toda nova tentativa.
3. A situação só anda pelas transições de `services.TRANSITIONS`.
4. O A1 só é alcançado pelo sistema, em job desta app (`A1_APPS` da Assinatura digital), por referência; a chave nunca é gravada aqui nem sai em log, evento, erro, URL ou nome de arquivo.
5. Nenhum nome ou documento em evento, log, erro, URL ou nome de arquivo; o motivo sem nota e o erro são códigos (os do emissor, nunca o texto dele).
6. O CI nunca chama o emissor: os testes usam o dublê de `backends.override` e o `outbound_double` do núcleo.

## Testes e especificação

- Testes: `python -m pytest med_nfse/tests -q -n auto` a partir da raiz, com o ambiente de `docs/development.md`. O cenário com o cofre real está em `tests/integration/test_nfse_signature.py`.
- Especificação em `docs/spec.md`, decisões em `docs/adr.md` e contrato em `docs/service-api.md`.

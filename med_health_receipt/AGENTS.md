# med_health_receipt: Receita Saúde

Regras do repositório: [`../AGENTS.md`](../AGENTS.md), e por ele as do núcleo e do Medvita Core. Este arquivo só traz o que é próprio desta app.

## Propósito e limites

O recibo do Receita Saúde de cada consulta paga por pessoa física: o aviso do pagamento, a conferência dos dados fiscais, o lote do Carnê-Leão Web, o número do recibo emitido (à mão ou pela lista do Carnê-Leão Web, ADR 3), o cancelamento depois do estorno, o relatório do mês e a guarda fiscal.

**Não faz:** NFS-e (emitente CNPJ), declaração do IR, emissão direta na Receita (não há API oficial; ADR 2) e guarda de credencial do profissional.

## Tabelas

- **Contêiner:** `HealthReceiptBook`.
- **Derivadas:** `IssuerSettings`, `PaymentNotice` e `HealthReceipt`.
- **Dados pessoais:** nomes e CPFs do recibo, em `personal_fields`.

## Invariantes

1. Um recibo vivo por pagamento (restrição do banco).
2. O recibo é o retrato dos dados fiscais da conferência; os campos fiscais não mudam depois.
3. A situação só anda pelas transições de `services.TRANSITIONS`.
4. Nenhum nome ou CPF em evento, log, erro, URL ou nome de arquivo; o motivo sem recibo e o erro são códigos.
5. A app nunca guarda, recebe nem pede a senha gov.br ou outra credencial do profissional.

## Testes e especificação

- Testes: `python -m pytest med_health_receipt/tests -q -n auto` a partir da raiz, com o ambiente de `docs/development.md`.
- Especificação em `docs/spec.md`, decisões em `docs/adr.md` e contrato em `docs/service-api.md`.

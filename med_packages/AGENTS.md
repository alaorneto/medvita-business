# med_packages: Pacotes

Regras do repositório: [`../AGENTS.md`](../AGENTS.md), e por ele as do núcleo e do Medvita Core. Este arquivo só traz o que é próprio desta app.

## Propósito e limites

Pacotes de sessões pré-pagos, planos recorrentes com a conta de cada ciclo e orçamentos de procedimentos convertidos em conta.

**Não faz:** débito automático, conta zerada da consulta do pacote e assinatura do orçamento (ADR).

## Tabelas

- **Contêiner:** `PackageBook`.
- **Derivadas:** `Product`, `PatientPackage`, `SessionUse`, `Membership`, `Cycle`, `Quote` e `QuoteItem`.
- **Dados pessoais:** o paciente por referência; nenhum dado de saúde.

## Invariantes

1. Toda conta é do Financeiro, com a origem `med_packages`: a venda e a aprovação por `create_charge` de quem vende; o ciclo por `create_charge_by_origin` no sistema.
2. Uma consulta usa uma sessão no máximo (restrição do banco).
3. Um ciclo por adesão e número (restrição do banco); a origem do ciclo faz a tarefa repetida achar a mesma conta.
4. Nada é excluído; o produto sai por `is_active`, o resto pela situação.

## Testes e especificação

- Testes: `python -m pytest med_packages/tests -q -n auto` a partir da raiz, com o ambiente de `docs/development.md`.
- Especificação em `docs/spec.md`, decisões em `docs/adr.md` e contrato em `docs/service-api.md`.

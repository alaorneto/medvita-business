# med_payout: Repasse e rateio

Regras do repositório: [`../AGENTS.md`](../AGENTS.md), e por ele as do núcleo e do Medvita Core. Este arquivo só traz o que é próprio desta app.

## Propósito e limites

A divisão da receita e das despesas da clínica entre os profissionais, por regra e por período: o fechamento selado, a conta a pagar do saldo positivo e o demonstrativo de cada profissional.

**Não faz:** lançamento contábil próprio, retenção de impostos, pagamento automático, adiantamento e regras por convênio (ADR).

## Tabelas

- **Contêiner:** `PayoutBook`, dos gestores.
- **Derivadas:** `Member`, `ShareGroup`, `GroupMember`, `RevenueRule`, `RevenueShare`, `ExpenseRule`, `ExpenseShare`, `PaymentNotice`, `UseFact`, `CostFact`, `Closing` (selável) e `Settlement`.
- **Do profissional:** `Statement`, um `SecuredRecord` privado do usuário dele.
- **Dados pessoais:** nenhum dado de paciente; os fatos de equipamento guardam o agendamento e o profissional.

## Invariantes

1. Toda divisão é pelo maior resto de `rules.largest_remainder`: a soma das partes é sempre o total.
2. O aviso de pagamento entra num só fechamento; o fechamento é selado, e o demonstrativo nunca muda.
3. O fechamento lê as contas pelo `FinanceService` como quem fecha, nunca no sistema; a que ele não lê fica com a clínica e é contada.
4. A app nunca importa Equipamentos: só os eventos dela, pelo consumidor `*` com `accepts`.
5. Nada é excluído; a regra e o membro saem por `is_active`.

## Testes e especificação

- Testes: `python -m pytest med_payout/tests -q -n auto` a partir da raiz, com o ambiente de `docs/development.md`. O fechamento com o Financeiro e a Agenda está em `tests/integration/test_payout.py`.
- Especificação em `docs/spec.md`, decisões em `docs/adr.md` e contrato em `docs/service-api.md`.

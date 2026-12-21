# med_inventory: Estoque

Regras do repositório: [`../AGENTS.md`](../AGENTS.md), e por ele as do núcleo e do Medvita Core. Este arquivo só traz o que é próprio desta app.

## Propósito e limites

O estoque de materiais, medicamentos e vacinas por local e lote:

- entrada com a conta a pagar;
- ajuste com motivo;
- baixa pelo atendimento;
- alertas de mínimo e de validade;
- inventário.

**Não faz:** acesso por local, transferência entre locais, pedido de compra, custo médio e cobrança do item consumido (ADR).

## Tabelas

- **Contêiner:** `StockBook`.
- **Derivadas:** `Item`, `Location`, `Lot`, `Minimum`, `Movement`, `Count` e `CountLine`.
- **Dados pessoais:** nenhum. O consumo guarda o item do atendimento e o atendimento por id, nunca o paciente.

## Invariantes

1. O saldo é a soma das movimentações; nenhuma movimentação muda depois de gravada.
2. Um item consumido baixa uma vez (restrição do banco), e uma origem de outra app também.
3. O inventário fechado é selado, e um local tem no máximo um inventário aberto.
4. Nada é excluído.

## Testes e especificação

- Testes:
  - `python -m pytest med_inventory/tests -q -n auto`;
  - `python -m pytest tests/integration/test_inventory_consumption.py -q`.
- Especificação em `docs/spec.md`, decisões em `docs/adr.md` e contrato em `docs/service-api.md`.

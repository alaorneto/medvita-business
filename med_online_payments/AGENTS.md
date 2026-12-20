# med_online_payments: Pagamento online

Regras do repositório: [`../AGENTS.md`](../AGENTS.md), e por ele as do núcleo e do Medvita Core. Este arquivo só traz o que é próprio desta app.

## Propósito e limites

O link de pagamento de uma conta por Pix ou cartão, na conta da própria clínica no Mercado Pago, e o registro no caixa do que o Mercado Pago confirma, com a tarifa e o estorno.

**Não faz:** formulário de cartão próprio (o cartão só passa pela página do provedor), conta ou subconta da Katuá no provedor, split, boleto, maquininha (#115), conciliação do extrato (#116) e cobrança por mensagem (#130).

## Tabelas

- **Contêiner:** `PaymentAccount`.
- **Derivadas:** `PaymentLink`.
- **Dados pessoais:** nenhum. As credenciais são segredos de app, nunca colunas.

## Invariantes

1. O que é registrado vem só da consulta ao provedor (`backend.fetch`), nunca do corpo do webhook.
2. Um pagamento do provedor registra no máximo um pagamento no caixa: a chave é o id dele, e um link guarda um só id (restrição do banco).
3. Toda chamada ao provedor roda num job, pelo `OutboundService`, só para os hosts do manifesto.
4. Token, segredo do webhook, resposta do provedor e dado do pagador nunca vão para log, evento, erro, URL, linha do banco ou nome de arquivo; o motivo é um código.

## Testes e especificação

- Testes: `python -m pytest med_online_payments/tests -q -n auto` a partir da raiz, com o ambiente de `docs/development.md`. O Mercado Pago é o `outbound_double` do núcleo: o CI nunca o chama.
- Especificação em `docs/spec.md`, decisões em `docs/adr.md` e contrato em `docs/service-api.md`.

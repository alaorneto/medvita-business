# Decisões: Pagamento online

## 1. Provedor de Pix e cartão, maquininha e extrato (#113)

Situação: **aceita** pelo responsável pelo produto em 20/12/2026, com o Mercado Pago como primeiro provedor.

## Context

Pesquisa de 20/12/2026, nas fontes oficiais citadas. "Não confirmado" marca o que não tem fonte oficial.

### O que a app precisa

- **Link de pagamento da conta (#114):** Pix com QR dinâmico e cartão, com validade, gerado pela recepção. O pagamento confirmado é registrado na conta do Financeiro do Core, inclusive fora do horário do caixa.
- **Maquininha (#115):** a recepção inicia a cobrança no terminal pelo sistema web, e o pagamento aprovado volta registrado com o código de autorização.
- **Extrato (#116):** o gestor importa o extrato, e o sistema sugere os pares com as baixas do livro.
- **Taxas (#117):** a taxa do provedor vira despesa no livro.
- **Régua de cobrança (#130):** a mensagem leva o link da conta.

O dinheiro é da clínica e cai na conta dela no provedor, nunca numa conta da Katuá. O dado de cartão nunca passa pelo sistema.

### O que o núcleo e o Medvita Core oferecem (Skeleton v0.34.0, Medvita Core v0.21.0)

- **Núcleo:**
  - `register_inbound_webhook`: rota `/hooks/<org>/<app>/<código>/`. Um verificador da app confere a assinatura, a entrega é idempotente pelo id do evento e o corpo fica cifrado por pouco tempo. Um job da app processa a entrega.
  - `OutboundService`: HTTP de saída só para os hosts declarados em `runtime.outbound_hosts`.
  - `AppSecretService` e `AppSecretField`: segredos cifrados da organização e da instância.
  - `JobService`: idempotência e nova tentativa.
  - `PublicLinkService`.
- **Medvita Core:**
  - `FinanceService.register_payment` e `reverse_payment`: pagamento, baixa no livro, estorno e os eventos `payment_registered`, `charge_paid` e `payment_reversed`.
  - `register_charge_panel`: o painel da app na conta.
  - **Não oferece:**
    - **Registrar um pagamento sem pessoa e sem caixa aberto.** `register_payment` exige uma pessoa (`received_by`) e a sessão de caixa aberta do guichê (`Conflict("no_open_session")`). Um webhook do provedor às 23h não registra.
    - **Lançar a taxa do provedor como despesa ligada ao pagamento.**
    - As duas coisas são issues no Medvita Core (ver "Dependências").

### Provedores online

| | Mercado Pago | Asaas | Pagar.me (Stone) | Efí | PagBank | Stripe |
|---|---|---|---|---|---|---|
| Pix dinâmico e cartão | Sim: Pix pela API de pagamentos com `date_of_expiration` (30 min a 30 dias); cartão pelo Checkout Pro com `expiration_date_to` e `external_reference` | Sim: link de pagamento com `billingType` PIX ou cartão, `endDate` e `externalReference` | Sim: `paymentlinks` com `expires_at` e `order_code` | Pix pela API do Bacen (`cob`/`cobv`); cartão pelo link de cobrança | Sim: `checkouts` com `expiration_date` e `reference_id` | Cartão; **Pix proibido para serviços médicos** (MCC 8099) |
| Conta da clínica | A conta da própria clínica, autorizada por OAuth (um token por vendedor) | Subcontas sob uma conta-pai CNPJ, que administra as chaves; aceita CPF | Recebedores CPF ou CNPJ, com KYC por link | Abertura de conta em beta, só com escopos de Pix | OAuth para conta que já existe | Connect, R$ 6 por conta ativa ao mês |
| Webhook | HMAC-SHA256 em `x-signature`, sobre id, request-id e ts; o corpo traz só o id, e o pagamento é consultado na API | Token estático no cabeçalho `asaas-access-token`, sem HMAC; IPs publicados | Sem assinatura documentada na v5 | Pix por mTLS obrigatório | ECDSA em `x-payload-signature`, em transição | HMAC em `Stripe-Signature` |
| Idempotência | Cabeçalho `X-Idempotency-Key` | Não confirmado; só `externalReference` | `order_code` | `txid` repetido devolve 409 | `reference_id` | `Idempotency-Key` |
| Taxa por pagamento na API | `fee_details` e `net_received_amount` | `netValue` | Não confirmado | Não confirmado | Não confirmado | `balance_transaction` |
| Preço publicado (20/12/2026) | Não confirmado: a página oficial recusou o acesso automatizado; o índice de busca mostra Pix 0,99% e crédito 3,98% a 4,98% | Pix R$ 0,79 a R$ 1,59 por transação (a página não diz qual é a promocional); crédito 2,99% + R$ 0,49 | Pix 0,99%; crédito 4,19% | Pix 1,19%; crédito 3,49% | Pix 1,89%; crédito 3,99% a 4,99% + R$ 0,40 | Cartão 3,99% + R$ 0,39 |
| Sandbox | Credenciais e contas de teste | `api-sandbox.asaas.com`, com confirmação manual | Não confirmado | Homologação: Pix de R$ 0,01 a R$ 10 confirma e dispara o webhook | Sim | Sim |
| Maquininha por API na nuvem | **Sim**: Point, pela Orders API | Não: não tem maquininha física | Sim pelo Connect Stone, com programa de parceiros e homologação | Não | Não: o PlugPag é local | Não |

Fontes:
- **Mercado Pago:** [Pix](https://www.mercadopago.com.br/developers/pt/docs/checkout-api-payments/integration-configuration/integrate-pix), [preferências](https://www.mercadopago.com.br/developers/en/reference/preferences/resource/), [webhooks](https://www.mercadopago.com.br/developers/pt/docs/your-integrations/notifications/webhooks), [OAuth e split 1:1](https://www.mercadopago.com.br/developers/pt/docs/split-payments/split-1-1/prerequisites), [estornos](https://www.mercadopago.com.br/developers/en/docs/checkout-pro/additional-settings/refunds-and-cancellations).
- **Asaas:** [link de pagamento](https://docs.asaas.com/reference/criar-um-link-de-pagamentos), [subcontas](https://docs.asaas.com/docs/criacao-de-subcontas), [webhooks](https://docs.asaas.com/docs/sobre-os-webhooks), [preços](https://www.asaas.com/precos-e-taxas), [sandbox](https://docs.asaas.com/docs/sandbox).
- **Pagar.me:** [link](https://docs.pagar.me/reference/criar-link), [webhooks](https://docs.pagar.me/docs/webhooks), [ofertas](https://www.pagar.me/ofertas).
- **Efí:** [cobranças Pix](https://dev.efipay.com.br/docs/api-pix/cobrancas-imediatas), [webhooks Pix](https://dev.efipay.com.br/docs/api-pix/webhooks), [tarifas](https://sejaefi.com.br/tarifas).
- **PagBank:** [checkout](https://developer.pagbank.com.br/reference/criar-checkout), [autenticidade](https://developer.pagbank.com.br/reference/validacao-de-autenticidade).
- **Stripe:** [Pix](https://docs.stripe.com/payments/pix), [preços](https://stripe.com/br/pricing).

### Maquininha

- **Mercado Pago Point, pela Orders API:**
  - `POST /v1/orders` com `type: point`, o terminal em modo PDV e `X-Idempotency-Key`.
  - O resultado chega por webhook assinado do tópico `order` e é conferido por `GET /v1/orders/{id}`.
  - Terminais: Point Smart 1 e 2, Point Pro 2 e 3.
  - O sandbox tem um terminal virtual (`SBX0000001`) e simula os estados por `POST /v1/orders/{id}/events`.
  - A API de *payment intents* agora é "legacy".
  - Onde ficam o código de autorização e o NSU na order: não confirmado.
  - Fontes: [visão geral](https://www.mercadopago.com.br/developers/pt/docs/mp-point/overview), [criação de order](https://www.mercadopago.com.br/developers/pt/docs/mp-point/payment-processing), [testes](https://www.mercadopago.com.br/developers/pt/docs/mp-point/integration-test).
- **Connect Stone:** a API Core v5 do Pagar.me com `poi_payment_settings`, e o webhook `charge.paid` com `authorization_code`. Exige o programa de parceiros e homologação acompanhada pela Stone ([processo](https://connect-stone.stone.com.br/docs/processo-de-integração.md)).
- **Cielo LIO:** Order Manager remoto, mas o resultado só sai por consulta, sem webhook ([manual](https://developercielo.github.io/en/manual/cielo-lio)).
- **PagBank PlugPag, Getnet e TEF clássico (SiTef, PayGo):** precisam de um cliente local ou de um app no terminal, e não servem a um sistema só web.

### Extrato e Open Finance

- **OFX:**
  - A versão 1.x é SGML, com a tag de fechamento opcional; a 2.x é XML ([especificação 2.2](https://financialdataexchange.org/wp-content/uploads/2025/12/OFX-2.2.pdf), §2.8).
  - Data em `YYYYMMDDHHMMSS.XXX[offset:nome]`. Sem fuso, vale GMT, e uma data sem hora pode cair no dia anterior em UTC−3 (§3.2.8).
  - O `FITID` é único só dentro da conta, e as correções chegam por `CORRECTFITID` (§3.2.3).
  - Na prática, os bancos daqui declaram um charset e mandam outro, e às vezes mudam o `FITID` entre exportações. Não há fonte oficial, porque os bancos não publicam o leiaute.
- **Bibliotecas:**
  - `ofxtools` é mantida, mas tem licença GPL-3.0 e é estrita.
  - `ofxparse` tem licença MIT, mas está parada desde 2021 e traz três dependências.
- **Open Finance:**
  - Só instituição autorizada lê dados; um SaaS entra como entidade parceira de uma instituição integradora (Resolução Conjunta nº 1/2020, art. 36, na redação da nº 21/2026, [texto](https://normativos.bcb.gov.br/Lists/Normativos/Attachments/51028/Res_Conj_0001_v10_P.pdf)).
  - Agregador: o plano de dados da Pluggy começa em R$ 2.500 por mês ([preços](https://www.pluggy.ai/en/pricing)).

### Regras do Bacen e PCI

- **Pix Automático** (desde 16/06/2025): só recebe pessoa jurídica com CNPJ ativo há 6 meses ([FAQ](https://www.bcb.gov.br/content/estabilidadefinanceira/pix/pix-automatico-FAQ-participantes.pdf)). Fica para os planos recorrentes (#60).
- **MED:** obrigatório desde 02/02/2026. Um Pix recebido pode ser devolvido depois, e o livro precisa do estorno ([guia](https://www.bcb.gov.br/content/estabilidadefinanceira/pix/Guia_MED.pdf)).
- **PCI:** com o checkout hospedado do provedor e a maquininha dele, o cartão nunca passa pelo sistema. Fica de fora qualquer formulário de cartão nosso, inclusive com tokenização no navegador.

## Decision

### Provedor

- **Primeiro: Mercado Pago**, nos três usos: link (Pix e cartão), maquininha Point e taxa por pagamento.
  - A clínica usa a **própria conta**, ligada por OAuth. A Katuá não abre nem administra contas, não faz KYC e não é conta-pai.
  - O webhook tem **HMAC**, a criação aceita **chave de idempotência** e a taxa vem **por pagamento**.
  - A **maquininha** é do mesmo provedor e funciona pela nuvem, com terminal virtual no sandbox.
- **Segundo: Asaas**, atrás da mesma interface, para a clínica que quer Pix por tarifa fixa.
  - Entra numa issue própria, depois de #114 a #117.
  - O webhook dele só tem token estático. Por isso a app trata o aviso como gatilho e consulta o pagamento na API antes de registrar, o que a interface já faz para todos os provedores.
  - O modelo de subcontas fica de fora: com a conta da própria clínica, a chave de API é dela.
- **Fora:**
  - Stripe: proíbe Pix para serviços médicos.
  - Pagar.me e Connect Stone: o webhook não tem assinatura documentada, e a maquininha exige programa de parceiros.
  - Efí: não tem maquininha, e a abertura de conta é só para Pix.
  - PagBank: Pix mais caro, e a assinatura do webhook está em transição.
  - Iugu: o webhook não tem assinatura.
- **Split no provedor: não.** O repasse entre profissionais (#54) é feito no livro da clínica, e o split do Mercado Pago é só 1:1. O dinheiro inteiro entra na conta da clínica.

### Interface de backend

`med_online_payments/backends/`, com o provedor escolhido por organização e um dublê nos testes (o CI nunca chama o provedor):

- `create_link(charge, amount, expires_at, methods, key) -> Link(provider_id, url, expires_at)`: o `sysid` do pedido da app é a chave de idempotência e a referência externa.
- `cancel_link(provider_id)`.
- `start_terminal(terminal_id, amount, key) -> TerminalOrder(provider_id)` e `cancel_terminal(provider_id)`.
- `fetch(provider_id) -> PaymentStatus(status, method, amount, fee, net, installments, authorization_code, paid_at, refunded_amount)`: é a **única fonte** do que é registrado. O corpo do webhook nunca é.
- `refund(provider_id, amount, key)`.
- `verifier()`: o verificador do webhook do núcleo (HMAC do Mercado Pago, com tolerância de horário). A assinatura inválida é recusada com 401.

### Recebimento

1. O webhook chega à rota da organização, e o núcleo confere a assinatura e grava a entrega uma vez.
2. O job da app consulta o pagamento no provedor (`fetch`) e, se aprovado, o registra na conta, com o `sysid` do pedido como chave.
3. Webhook repetido, fora de ordem ou forjado não registra duas vezes nem registra o que o provedor não confirma.
4. Pagamento devolvido no provedor (estorno, MED, *chargeback*) estorna o pagamento na conta.

### Credenciais

- **Emendado pela decisão 2:** o token e o segredo do webhook são os da aplicação da própria clínica, sem OAuth.
- **Do OAuth da clínica:** o token de acesso e o de renovação ficam num `AppSecretField`, nunca em log, evento, URL ou mensagem de erro.
- **Da instância:** o `client_secret` da aplicação Katuá no Mercado Pago e o segredo do webhook ficam no `AppSecretService`.
- Os hosts de saída são só os da API do provedor (`api.mercadopago.com`).

### Extrato

- **Só OFX, por importação**, com um parser próprio: só leitura e só a lista de transações (`STMTTRN`).
  - Aceita 1.x e 2.x.
  - Lê o charset com reserva em cp1252 e normaliza a data para o fuso da clínica.
  - Deduplica por (conta, `FITID`) e por uma impressão de data, valor e histórico.
  - Usa amostras anonimizadas nos testes.
  - Nenhuma biblioteca nova: `ofxtools` é GPL e estrita, e `ofxparse` está parada.
- **Open Finance fica fora:** exige ser parceira de uma integradora regulada, e o custo do agregador não cabe agora.

### Dependências no Medvita Core

São issues no Medvita Core, antes de #114 e #117:

- **Pagamento recebido fora do caixa:** registrar o pagamento de uma conta por uma app, em `system_context` com `actor=None`, numa conta do livro do provedor (`payment_accounts`), sem sessão de caixa nem pessoa que recebeu. Inclui o estorno pelo mesmo caminho.
- **Taxa do provedor:** lançar a taxa de um pagamento como despesa no livro, ligada a ele.

## Consequences

- **A clínica que quer o link** abre ou usa a conta dela no Mercado Pago e a liga pela tela da app. A tarifa e o prazo de recebimento são os da conta dela, e a app mostra a taxa de cada pagamento.
- **O desenvolvimento** cria uma aplicação Katuá no Mercado Pago (OAuth e webhook). O `client_secret` fica como segredo da instância.
- **A maquininha** (#115, 21/12/2026) usa a Orders API: a order guarda a cobrança como referência, o aviso do tópico `order` chega pelo mesmo webhook, assinado como o dos pagamentos, e a order é pedida ao Mercado Pago antes de registrar. A order não traz o código de autorização com esse nome nem a tarifa: a referência do pagamento (`reference_id`) entra como código de autorização e a tarifa fica para a conciliação. É só a Point do Mercado Pago. Quem tem maquininha de outra marca segue digitando o pagamento no caixa.
- **O registro** sempre passa por consulta ao provedor. Um provedor fora do ar atrasa o registro, mas não o perde: o job tenta de novo.
- **Novas tarefas (#114 a #117):**
  - #114: o link e o recebimento.
  - #115: a Point.
  - #116: o OFX.
  - #117: a taxa, que depende do Medvita Core.
  - O Asaas fica numa issue nova.
  - Feito em #188 (21/12/2026): link de pagamento à vista, aviso pelo token estático tratado como gatilho, pagamento consultado antes de registrar; o parcelamento fica fora, porque o Asaas faz de cada parcela uma cobrança.
- **A rever** quando houver preço oficial do Mercado Pago lido na página, quando o Pix Automático entrar (#60) e se o Open Finance ficar viável.

## 2. Credenciais da própria aplicação da clínica, sem OAuth (#114)

Situação: **aceita** pelo responsável pelo produto em 20/12/2026. Emenda a decisão 1 na parte "Credenciais".

### Context

A decisão 1 liga a conta da clínica por OAuth, com uma aplicação da Katuá no Mercado Pago. Ao implementar #114:

- o OAuth do Mercado Pago exige uma URL de retorno fixa, cadastrada na aplicação, e as rotas de app do núcleo são todas por organização (`/o/<organização>/...`);
- o núcleo não tem cliente OAuth nem rota de retorno compartilhada entre organizações;
- o token do OAuth vence e pede renovação por um job, e a revogação pela clínica só aparece na próxima chamada.

Contornar isso pediria uma rota fora do contrato das apps, o que é proibido; a peça certa é uma issue no núcleo.

### Decision

- **A clínica cria a própria aplicação** no painel do Mercado Pago (Suas integrações, Checkout Pro) e grava como segredos da app na organização (`runtime.secret_fields`, cifrados, nunca devolvidos à tela):
  - `mercadopago_access_token`: o access token de produção da aplicação;
  - `mercadopago_webhook_secret`: a assinatura secreta do webhook dela.
- **O webhook é configurado pela clínica** nessa aplicação, no evento "Pagamentos", com o endereço `/hooks/<organização>/med_online_payments/mercadopago/` que a tela Configurações › Pagamento online mostra. A preferência não leva `notification_url`.
- A Katuá não tem aplicação nem segredo de instância no Mercado Pago; o resto da decisão 1 (conta da própria clínica, sem split, consulta antes de registrar, HMAC, idempotência) fica igual.
- **O OAuth volta** quando o núcleo tiver cliente OAuth com retorno compartilhado (issue a abrir no Skeleton quando a ligação por um clique for prioridade).

### Consequences

- A clínica faz três passos no painel do Mercado Pago, descritos na tela, em vez de um clique. O token de aplicação própria não vence.
- Um token revogado ou errado deixa o link "não gerado" com o motivo `not_connected`, e o aviso da tela manda conferir as credenciais.
- Nenhum segredo da Katuá protege todas as clínicas: o segredo do webhook é de cada uma, e uma clínica não assina o aviso de outra.

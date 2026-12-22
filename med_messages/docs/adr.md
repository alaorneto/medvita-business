# Decisões: Mensagens

## 1. Provedores, custo e recebimento (#86)

Situação: **aceita** pelo responsável pelo produto em 11/12/2026.

## Context

Pesquisa de 09/12/2026, nas fontes oficiais citadas. "Não confirmado" marca o que não tem fonte oficial.

### O que a app precisa

- **Avisar o paciente:** lembrete, confirmação e cancelamento por link, vaga da lista de espera, pesquisa depois da consulta, retorno pedido pelo médico.
- **Campanhas** para quem consentiu com marketing.
- **Receber as respostas** do paciente na central de mensagens (#120).
- **Registrar** a entrega e o custo do mês (#92).

### O que o núcleo e o Medvita Core oferecem (Skeleton v0.22.0, Medvita Core v0.11.0)

- **Núcleo:**
  - `OutboundService`: HTTP de saída só para os hosts de `runtime.outbound_hosts`, fora de uma requisição.
  - `AppSecretService`: segredos da organização, cifrados, só de escrita na tela e lidos em `system_context`.
  - `register_inbound_webhook`: rota `/hooks/<org>/<app>/<código>/`, verificador da app, entrega idempotente e job da app; o `GET` responde ao desafio de confirmação.
  - `PublicLinkService`: link `/l/<org>/<token>/` de uso único, sem conta.
  - `MailService`: e-mail pelo SMTP da instância, num job com nova tentativa.
  - Medidores de uso: `register_usage_meter` e `BillingService.record_usage` / `void_usage` (`docs/billing.md`).
- **Medvita Core:**
  - `PatientService.contact_for`: canal e contato só com o consentimento da finalidade.
  - `SchedulingService.appointment_notice`: rótulo omitido em tipo discreto.
  - `confirm_by_patient` / `cancel_by_patient`.
  - Oferta da lista de espera.
  - `return_notice`.
  - Aniversariantes e inativos.
  - Painel na consulta.

### WhatsApp

- **Preço.** A Meta Cloud API cobra por mensagem entregue, por categoria e país ([preços](https://developers.facebook.com/docs/whatsapp/pricing)). No Brasil, desde 01/10/2026:
  - marketing: R$ 0,3217;
  - utilidade, autenticação e serviço: R$ 0,035;
  - faixa de volume, só em utilidade e autenticação: R$ 0,0333 de 250 mil a 2 milhões por mês, por portfólio.

  A utilidade dentro da janela de 24 h passou a ser cobrada. O serviço tem 1.000 grátis por mês por número ([mensagens fora de modelo](https://developers.facebook.com/documentation/business-messaging/whatsapp/pricing/non-template-messages)).
- **Janela de 24 h.** A mensagem do paciente abre uma janela de 24 h. Fora dela, só sai modelo (template) aprovado.
- **Categorias dos modelos** ([categorização](https://developers.facebook.com/documentation/business-messaging/whatsapp/templates/template-categorization.md)):
  - Utilidade é o que é não promocional e ligado a uma ação ou pedido do usuário.
  - Conteúdo misto ou vago vira marketing, e reengajamento ("volte") é marketing.
  - Pesquisa só é utilidade quando ligada a um atendimento.
  - A Meta recategoriza sozinha e avisa pelo webhook `template_category_update`.
  - O paciente pode bloquear o marketing de uma empresa (webhook `user_preferences`).
- **Consentimento e política.**
  - O opt-in pode ser coletado em qualquer meio, desde que diga a empresa e que a pessoa aceita mensagens ([opt-in](https://developers.facebook.com/documentation/business-messaging/whatsapp/getting-opt-in.md)).
  - A política exige respeitar o descadastro, não enviar informação de saúde onde a lei proíbe e oferecer caminho para atendimento humano ([política](https://whatsappbusiness.com/pt-br/policy/)).
- **Limites.**
  - Destinatários únicos em 24 h, por portfólio: 250 no início, 2.000 com o negócio verificado, depois 10 mil, 100 mil e ilimitado.
  - 80 mensagens por segundo por número.
  - Um número sem nome aprovado envia 5 mensagens em 24 h.
- **Webhook** ([endpoint](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/create-webhook-endpoint.md)):
  - O `GET` de confirmação leva `hub.mode`, `hub.verify_token` e `hub.challenge`.
  - O `POST` leva `X-Hub-Signature-256: sha256=<hex>`, o HMAC-SHA256 do corpo bruto com o *app secret* do app da Meta.
  - Os eventos chegam em lotes de até 1.000, com novas tentativas por até 7 dias e fora de ordem.
- **Várias clínicas sem intermediário.** É o modelo de Tech Provider com Embedded Signup:
  - Cada clínica cria, por um fluxo da Meta, o seu portfólio, a sua conta (WABA) e o seu número, e paga a Meta direto.
  - A plataforma recebe um token de usuário de sistema de integração por cliente.
  - A plataforma precisa ter o negócio verificado, passar pela App Review (com vídeos) e ter acesso avançado.
  - O onboarding é limitado a 10 clientes por 7 dias, depois 200.
  - O host da API é `graph.facebook.com`.
- **Intermediários (BSP).**
  - Zenvia: modelo a R$ 0,47–0,55, ativação de R$ 649 e planos até R$ 3.900.
  - Twilio: US$ 0,005 por mensagem, somados à tarifa da Meta.
- **Dados.** A Meta é operadora. O Local Storage com `data_localization_region=BR` está disponível. O DTA do WhatsApp incorpora as cláusulas-padrão da ANPD (Resolução CD/ANPD 19/2024).

### E-mail

- **Amazon SES** custa US$ 0,10 por 1.000, na região `sa-east-1`. Os eventos de entrega e devolução chegam pelo SNS, que assina as mensagens (validar `SignatureVersion` 2, o certificado e o `TopicArn`). Se o DPA da AWS incorpora as cláusulas da ANPD: não confirmado.
- **Outros provedores comparados:**
  - Postmark: US$ 15 por 10 mil; webhook só com *basic auth*.
  - Mailgun: HMAC de timestamp e token.
  - SendGrid: ECDSA.
  - Resend: Svix.
- **Gmail e Yahoo** exigem SPF, DKIM e DMARC alinhados. No envio em massa exigem também:
  - cancelamento em um clique (RFC 8058);
  - spam abaixo de 0,3%;
  - no Yahoo, atender o descadastro em 2 dias.

### SMS

| Provedor | Preço por SMS | Assinatura do webhook |
|---|---|---|
| Zenvia | R$ 0,07–0,10 (preço da API não confirmado) | cabeçalho fixo definido pelo cliente, sem HMAC |
| AWS End User Messaging | US$ 0,03, mais US$ 330 por mês de código curto (único no Brasil) | eventos assinados pelo SNS |
| Twilio | US$ 0,0599 | `X-Twilio-Signature`; A2P por código curto ou alfanumérico registrado |
| Comtele | R$ 0,067–0,12 | não documentado |

- O Não Me Perturbe cobre só ligações de telemarketing.
- Segundo a imprensa, o Despacho Decisório nº 2/SCD da Anatel, de 03/11/2026, torna o código curto exclusivo de uma pessoa jurídica e exige um diretório público.
- Horário de envio (9h–22h, sem domingo) e as palavras SAIR e PARE: não confirmados, aparecem só em guias de fornecedor.

### LGPD e CFM

- **LGPD.**
  - Dado de saúde é sensível (art. 11).
  - A clínica é a controladora; a plataforma e os provedores são operadores, e o suboperador depende de autorização do controlador (guia da ANPD).
  - O lembrete se apoia na tutela da saúde e na execução do serviço; o marketing, em consentimento. Essa leitura é nossa, não de uma fonte oficial.
- **CFM, Resolução 2.336/2023.**
  - O WhatsApp conta como rede social própria (art. 8º).
  - A peça publicitária leva o nome e o CRM do estabelecimento e do diretor técnico, com CRM e RQE (art. 5º).
  - Desconto é permitido, sem venda casada nem premiação (art. 9º, VIII).
  - Garantir resultado e sensacionalismo são proibidos (art. 11).

## Decision

### Provedor por canal

| Canal | Provedor | Como a clínica entra | Quem paga o provedor |
|---|---|---|---|
| WhatsApp | Meta Cloud API, direto, com a plataforma como Tech Provider (Embedded Signup) | a clínica conecta o próprio número na tela da app | a clínica, direto à Meta |
| E-mail | Amazon SES em `sa-east-1`, como SMTP da instância, usado pelo `MailService` | nada a configurar; sai do domínio da plataforma com o nome da clínica e o `Reply-To` dela | a plataforma |
| SMS | Zenvia, atrás da mesma interface; AWS como alternativa | fora da primeira versão: só reserva, quando o WhatsApp falhar e a clínica ligar a opção | a plataforma |

Ficam recusados:
- um BSP no WhatsApp, porque custa de 13 a 15 vezes a tarifa da Meta e acrescenta um operador;
- SMS como canal principal, pelo custo, pelo código curto e pela regra nova da Anatel.

### Interface de backend

A app fala com cada provedor por um backend com dublê nos testes; o CI nunca chama serviço real.

```python
class MessageBackend(Protocol):
    channel: str  # "whatsapp", "email", "sms"

    def send(self, *, message: OutgoingMessage) -> SendResult:
        """Envia uma mensagem (modelo e variáveis, ou texto dentro da janela); idempotente pelo sysid."""

    def parse_events(self, *, delivery: InboundDelivery) -> list[ProviderEvent]:
        """Lê uma entrega de webhook já verificada: status (enviada, entregue, lida, falhou) e mensagens recebidas."""
```

- **`OutgoingMessage`.** Leva:
  - o `sysid` da mensagem, que é a chave de idempotência;
  - o destino;
  - o código do modelo e as variáveis, ou o texto livre dentro da janela;
  - a categoria.

  Nunca leva nome de especialidade, procedimento ou exame. Tipo discreto sai sem rótulo, pelo `appointment_notice`.
- **`SendResult`.** Leva o id do provedor e a situação inicial, ou o erro em código (`rate_limited`, `invalid_recipient`, `template_rejected`, `outside_window`, `provider_error`).
- **Onde as chamadas rodam.** Toda chamada sai num job do núcleo, com nova tentativa, pelo `OutboundService` (WhatsApp: `graph.facebook.com`) ou pelo `MailService` (e-mail).

### Recebimento

- **Webhook.** O WhatsApp chega pelo webhook de entrada da app (`/hooks/<org>/med_messages/whatsapp/`).
- **O verificador.** Ele:
  - confere `X-Hub-Signature-256` com o *app secret*, por `compare_digest`;
  - responde ao `GET` só quando `hub.verify_token` confere;
  - recusa entrega de um número que não é o da organização.
- **O job da app.**
  - Deduplica pelo id do evento.
  - Guarda só a situação mais avançada de cada mensagem, porque os eventos chegam fora de ordem.
  - Põe a mensagem do paciente na central (#120) e abre a janela de 24 h daquele contato.
  - Trata `user_preferences` (bloqueio de marketing) como revogação do consentimento de marketing, por `revoke_consent_by_patient`.
  - Trata `template_category_update` marcando o modelo como recategorizado e parando o envio dele até alguém revisar.
- **E-mail.** Na primeira versão, a situação é "enviada" quando o SMTP aceita. Devolução e reclamação pelo SNS ficam para uma issue própria.

### Modelos do WhatsApp

- **Modelos de utilidade.** A app traz os seus próprios, um por aviso: lembrete, confirmação, cancelamento, vaga liberada, pesquisa, retorno. O texto é neutro: data, hora, clínica e link, sem dado clínico.
  - A app cria esses modelos na WABA de cada clínica pela API, depois do Embedded Signup.
  - A tela mostra a situação de cada modelo (em análise, aprovado, recusado, recategorizado).
  - Retorno e vaga liberada correm risco de virar marketing; a tela avisa quando isso acontecer.
- **Campanhas** usam modelos de marketing escritos pela clínica.
  - A tela exige os dados do art. 5º do CFM (nome e CRM do estabelecimento e do diretor técnico).
  - Só vão a quem tem o consentimento de marketing (`contact_for` com a finalidade de marketing).
- **Fora da janela de 24 h** só sai modelo. Dentro dela, a central pode responder com texto livre.

### Custo na cobrança

O custo segue os medidores de uso do núcleo (`docs/billing.md`, "Medidores de uso"):

- **Medidores.** A app registra `med_messages.whatsapp_utility`, `med_messages.whatsapp_marketing`, `med_messages.email` e `med_messages.sms`.
- **Quando o consumo entra.** O consumo é gravado com `record_usage` na mesma transação que enfileira o job de envio, com a chave `message:<sysid>`. Uma falha definitiva chama `void_usage`.
- **WhatsApp.** A clínica paga a Meta direto, e os medidores servem ao relatório do mês (#92) e à franquia do pacote. O preço por mensagem fica no `Price.usage` do pacote comercial; o padrão é ilimitado, só relatório.
- **E-mail e SMS.** A plataforma paga o provedor e repassa pelo excedente do medidor, ao preço do pacote.
- **Relatório do mês** (#92). Mostra a quantidade por canal e categoria, e o custo estimado do WhatsApp pela tabela da Meta vigente, guardada na app com a data de vigência.

### Credenciais

- **Por organização** (`secret_fields`, em `AppSecretService`): o token de usuário de sistema da clínica, recebido no Embedded Signup.
- **Configuração, sem ser segredo:** o id do número e o da WABA.
- **Credenciais da plataforma:** o *app secret* do app da Meta, o *verify token* e as credenciais do SES. São da plataforma, não da clínica.
  - Credencial nenhuma aparece em log, evento, erro, URL ou nome de arquivo.
  - A troca do código do Embedded Signup pelo token roda num job, nunca na requisição.

## Consequences

- **Antes do primeiro cliente**, a plataforma precisa:
  - ter o negócio verificado na Meta;
  - passar pela App Review como Tech Provider;
  - assinar os termos de operador com a Meta e a AWS.

  Até lá, o desenvolvimento usa o número de teste da Meta e o dublê.
- **Lacuna no núcleo.** A assinatura do WhatsApp é verificada com o *app secret* da plataforma, que é um só para todas as organizações, mas os segredos de app da v0.22.0 são por organização e gravados pelo administrador da clínica. O recebimento depende de alaorneto/skeleton#1208: segredos de app da instância, gravados pela plataforma e lidos só pela app dona. Até lá, o recebimento fica fora.
- **Quem paga a Meta.** Como a clínica paga a Meta direto, a fatura da plataforma não reflete o custo do WhatsApp. A clínica precisa de um cartão na conta da Meta, e a tela de conexão diz isso.
- **Rampa da Meta.** Os 250 destinatários por dia no início e o limite de 10 clientes por semana no onboarding limitam a rampa de adoção.
- **E-mail.** Sair do domínio da plataforma simplifica o SPF, o DKIM e o DMARC, mas o paciente vê o remetente da plataforma com o nome da clínica.
  - Domínio próprio da clínica fica para depois.
  - O marketing por e-mail sai num fluxo à parte, com cabeçalho de cancelamento em um clique (RFC 8058).
- **Dados de saúde.** Nenhuma mensagem leva dado de saúde: o texto dos modelos é neutro, e o tipo discreto sai sem rótulo. O telefone e o e-mail vão a operadores com contrato. A Meta guarda os dados no Brasil (`data_localization_region=BR`).
- **Revisar este ADR** quando:
  - a Meta mudar a tabela de preços ou as categorias;
  - um BSP oferecer preço próximo ao da Meta;
  - a Anatel publicar a regra do código curto.

## 2. A caixa de conversas (#120)

Situação: **aceita** em 21/12/2026, na implementação do epic #120.

### Context

A recepção precisa ler e responder o que o paciente escreve no WhatsApp da clínica (#125, #126), e o paciente quer marcar e remarcar sem esperar ninguém (#127). A Meta só aceita texto livre até 24 horas depois da última mensagem do paciente; fora disso, só modelo aprovado. As mensagens chegam pelo mesmo webhook das situações, decidido na seção 1.

### Decision

- **Contêiner próprio.** A caixa (`Inbox`) é separada da central: quem lê o histórico de envios (a central é compartilhada com os profissionais) não lê as conversas, que só a recepção e a administração veem.
- **O que fica.** Ao contrário das mensagens da central, a conversa guarda o número, o nome do perfil e o texto, como campos pessoais, porque a recepção precisa deles para responder. O texto é apagado depois de dois anos; o registro de cada mensagem fica.
- **Reconhecimento.** O paciente é reconhecido pelo número só pelo Medvita Core (`recognize_phone`, alaorneto/medvita-core#439), que devolve um paciente só quando há um único cadastro com contato com aquele número. Na dúvida, a conversa fica sem paciente.
- **Mídia guardada (#211).** O arquivo que o paciente manda (imagem, figurinha, áudio, vídeo ou documento) é baixado da Meta pelo job `med_messages.fetch_media`, em contexto de sistema, pelo backend do WhatsApp: `GET /{media-id}` da Graph API com o token da clínica, depois o `url` que ela devolve, só no host `lookaside.fbsbx.com` (declarado em `runtime.outbound_hosts`), com o mesmo token. O arquivo entra pelo `FileService.attach(actor=None)` como anexo da mensagem (desde o Skeleton 0.40.0, alaorneto/skeleton#1463), com as regras de tipo pelo conteúdo, limite, cota e antivírus do núcleo. A mensagem guarda só o id da mídia na Meta, o id do anexo e um código do que houve.
  - **Tipos e limite.** JPEG, PNG, WebP, PDF, áudio OGG/Opus, MP3, AAC, AMR e M4A, vídeo MP4 e 3GP, até 16 MiB (o limite da Meta para áudio e vídeo), ou menos quando o `SKELETON_UPLOAD_MAX_BYTES` da instância é menor (10 MiB por padrão). A extensão vem do `mime_type` da Meta e o nome é gerado (`midia-<código da mensagem>.<extensão>`), nunca o do arquivo do paciente.
  - **Códigos.** `pending` até o job, `stored`, `too_large` (a Meta diz que passa do limite, ou o arquivo chega cortado nele), `unsupported` (tipo fora da lista, ou conteúdo que não é o tipo dito), `quota_exceeded`, `failed` (a Meta recusou ou o token falta) e `removed` depois da retenção. Esses não são tentados de novo; falha de rede, 429 e 5xx da Meta voltam à fila do núcleo, e a mensagem travada no job faz o arquivo entrar uma vez só.
  - **Sem imagem na página.** A bolha escreve o tipo ("Imagem", "Áudio", "Vídeo", "Documento") e um link "Abrir o arquivo" para o download do núcleo, que confere a leitura da mensagem a cada pedido; a imagem não é desenhada na conversa. Com o armazenamento em S3 o download é um redirecionamento para um endereço pré-assinado, que o `img-src 'self'` da página bloqueia, e o anexo guarda o arquivo como veio, com os metadados EXIF (a posição do celular, por exemplo): só as imagens do texto formatado saem na página, sem eles. O download entrega o arquivo como o paciente mandou.
  - **Retenção.** O arquivo segue o texto: o job de retenção que apaga o texto remove o anexo (`FileService.remove(actor=None)`, exclusão lógica), e o `files.purge` do núcleo apaga os bytes depois do prazo de restauração.
- **Janela.** O serviço recusa o texto livre fora da janela (`outside_window`); o modelo de retomada, escolhido pela clínica, conta no medidor de utilidade.
- **Assistente.** Menu de botões e listas da Meta, sem interpretar texto: o que não é escolha vai para a recepção. Ele só usa o `SchedulingService`: os horários publicados para a marcação online, `book_by_patient` e `reschedule_by_patient`, em contexto de sistema, com a chave da mensagem escolhida; nunca lê modelo da agenda.
- **Atribuição.** Assumir e liberar; transferir para outra pessoa fica fora desta versão.

### Consequences

- A clínica escolhe e aprova na Meta o modelo de retomada; sem ele, a conversa fora da janela só é retomada pelo paciente.
- A mídia depende do Skeleton 0.40.0 (anexo e remoção por job de sistema, resposta de até 16 MiB, áudio e vídeo pelo conteúdo). Enviar mídia ao paciente e ler o conteúdo do arquivo (transcrição, OCR) ficam fora.
- A recepção abre o arquivo fora da página (o navegador baixa ou mostra). Levar o arquivo para o cadastro do paciente fica para uma issue própria.
- O assistente segue as regras da marcação online da agenda (antecedência, horizonte, tipos publicados); quem não as tem ligadas não oferece horários e passa a conversa à recepção.

## 3. Mensagens por perfil e a resposta do paciente (#228)

**Situação:** aceita, na 0.6.0.

### Context

A recepção responde e às vezes só o profissional sabe a resposta, e a caixa não podia ser aberta a ele inteira. O paciente que confirmava pelo link não conseguia mais mudar de ideia, porque o link aceitava uma resposta só.

### Decision

- **Encaminhar cria um registro do profissional.** `ConversationForward` herda de `SecuredRecord`, tem o profissional como dono e visibilidade privada. A leitura da conversa por ele vem desse registro vivo, e não de uma concessão na caixa, que abriria todas as conversas.
- **O link de resposta vale até a consulta, com até 100 respostas.** O número é o teto do núcleo. O que protege a consulta não é o uso único e sim a hora que a página mostrou, conferida pela agenda em cada resposta.
- **O nome do profissional aparece na página do link.** A mensagem já podia levá-lo (`{profissional}`). O tipo de atendimento e a especialidade continuam de fora.
- **A semana de horários é uma cópia da do portal.** Uma app não importa módulo da outra (`skeleton.E019`), e a peça ainda não existe no Medvita Core. Um teste da raiz exige que as cópias fiquem iguais.
- **O estado do token é conferido por um job.** O núcleo não diz a uma página se um segredo existe, e uma página não lê segredo.

### Consequences

- O link expira na hora original da consulta: remarcada para depois, a resposta seguinte sai pelo lembrete novo.
- O arquivo que o paciente manda não abre para o profissional que recebeu a conversa, porque o anexo segue a leitura da caixa.

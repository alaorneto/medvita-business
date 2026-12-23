# Mensagens

Mensagens aos pacientes sobre o próprio atendimento: lembrete, confirmação, cancelamento, vaga da lista de espera, pesquisa de satisfação e aviso de retorno; e campanhas de divulgação a segmentos prontos, só a quem consentiu com marketing. As decisões de provedor, custo e recebimento estão em [adr.md](adr.md); o contrato do serviço em [service-api.md](service-api.md).

## Contract

**Dependências.** Pacientes (contato, canal preferido e consentimento) e Agenda médica (as consultas dos avisos, a partir da #88). Todas pelo `service_api`.

**Tabelas.**

- `MessageCenter`: contêiner, um por organização.
- `Message`: uma mensagem a um paciente, derivada da central. Guarda o paciente, o tipo, a finalidade de consentimento lida, o canal, a situação, o motivo em código e o `sysid` do registro de origem (a consulta). No lembrete, guarda também a regra, o modelo, o início da consulta lido, a hora de saída, a hora em que saiu, o id do provedor, as tentativas, o id do link público e a resposta do paciente. Na oferta da lista de espera, guarda a entrada da lista. Nunca guarda telefone, e-mail, nome nem texto.
- `MessageTemplate`: um modelo de texto por tipo de mensagem, com o nome do modelo aprovado no WhatsApp. O `setup` cria o "Lembrete padrão" , a "Vaga liberada padrão" e a "Pesquisa padrão".
- `SurveyRule`: a pesquisa de satisfação de uma agenda, `hours_after` (1 a 72) depois da consulta concluída, com um modelo de pesquisa. Uma por agenda.
- `SurveyResponse`: a resposta de uma pesquisa: nota de 0 a 10, comentário opcional (campo pessoal: pode ter dado de saúde), a agenda e o nome do profissional como estavam. Uma por mensagem.
- `ReminderRule`: o lembrete de uma agenda, `hours_before` (1 a 168) antes do início, com um modelo de lembrete. Uma regra por agenda e horas.
- `Campaign`: uma campanha (#129): nome (só a clínica vê), segmento, meses dos inativos, modelo de campanha, hora do envio, fuso e nome da clínica, situação e até onde a lista do Medvita Core já foi lida. Nunca guarda a lista de pacientes: cada um vira uma `Message` com a campanha.

**Quem decide se a mensagem sai (#87).** Não a app: a cada mensagem, `PatientService.contact_for` com a finalidade `med_patients.contact` do Medvita Core; na campanha (#129), com a finalidade própria `med_messages.marketing`.

- A app não tem canal próprio: o canal é o `contact_preference` do cadastro. A única finalidade própria é a de marketing, das campanhas.
- Sem consentimento vivo, com tratamento restrito, paciente falecido ou anonimizado, menor sem responsável ou sem contato no canal preferido, a mensagem é gravada como "Não enviada", com o motivo em código (`CONTACT_REASONS` do Medvita Core), e nada sai.
- Com tudo certo, a mensagem entra "Na fila" com o canal. O envio (#88) chama `recheck` logo antes do provedor: uma revogação depois da fila também vale.
- O telefone e o e-mail são lidos de novo a cada envio e nunca copiados.

**Lembrete das consultas (#88).**

- **Quando.** Os eventos `appointment_booked` e `appointment_rescheduled` da agenda planejam um lembrete por regra ativa da agenda, para `início − horas`. Hora de saída já passada não gera lembrete. A chave `reminder:<consulta>:<regra>:<início>` torna o evento repetido inofensivo.
- **Remarcação e cancelamento.** Remarcar cancela o lembrete do horário antigo (`cancelled`, `rescheduled`) e planeja o do novo. `appointment_cancelled` cancela os da consulta (`appointment_cancelled`). Na hora do envio, a consulta é lida de novo: horário mudado, consulta fora de marcada ou confirmada, ou regra desligada cancelam a mensagem.
- **O que sai.** Só os marcadores `{data}`, `{hora}`, `{local}`, `{profissional}`, `{telefone}` (o da clínica) e `{link}`, na hora local da clínica; a campanha só tem `{descadastro}` (#129). `{local}` é o nome e o endereço da clínica ou "Teleconsulta". O tipo de atendimento nunca é marcador, nem o rótulo de um tipo discreto. Modelo com outro marcador é recusado.
- **Canal.** WhatsApp pela Cloud API da Meta (modelo de utilidade aprovado, variáveis na ordem dos marcadores) ou e-mail pelo `MailService` do núcleo. Telefone e SMS não têm envio automático: a mensagem fica "Não enviada" com `channel_unavailable`.
- **Envio.** Um job do núcleo (`med_messages.send`) por mensagem, na hora de saída, com idempotência pelo `sysid` da mensagem. Antes do provedor, o consentimento e o contato são lidos de novo (`contact_for`). Erro passageiro (`rate_limited`, `provider_error`, `network_error`) tenta de novo em 5, 15, 60 e 180 minutos, até 5 tentativas. Erro final deixa "Falhou" com o código.
- **Cobrança.** O consumo (`med_messages.whatsapp_utility`, `med_messages.email`) é registrado na transação que enfileira. Cota esgotada deixa "Não enviada" com `quota_exceeded`. Falha final ou cancelamento devolvem o consumo.
- **WhatsApp da clínica.** O administrador grava o identificador do número e o da conta na Meta em Configurações › Mensagens e portal › WhatsApp, e o token em Configurações › Apps › Mensagens (segredo `whatsapp_token`, cifrado, só escrita). A aba mostra o passo que falta (#228): os números, o token ou a conferência dos modelos. Uma página não lê segredo: o job `med_messages.check_whatsapp`, diário e a pedido ("Conferir"), grava só se o token existe. Se a Meta aprovou os modelos, a app não sabe e diz "A conferir". Sem eles, a mensagem falha com `not_connected`. O cadastro do número pela Meta (Embedded Signup) e a criação dos modelos lá ficam fora desta versão.
- **Na Recepção de outro dia (#228).** A linha da consulta mostra a situação do lembrete do horário atual: ainda não saiu, enviado, entregue, lido sem resposta, respondido, não entregue ou não aceita mensagem. O lembrete de um horário de antes da remarcação não aparece.

**Confirmação, remarcação e cancelamento por link (#89, #228).**

- **O link.** Quando o modelo tem `{link}` (o padrão tem), cada envio emite um link público do núcleo (`PublicLinkService`, escopo `answer`) para a mensagem, válido até o início da consulta, com até 100 respostas: o paciente confirma e pode voltar para remarcar ou cancelar. O caminho é `/l/<organização>/<token>/`, sem dado pessoal. A app guarda só o id do link, nunca o token. Uma nova tentativa revoga o link anterior e emite outro. Sem endereço público (`SKELETON_PUBLIC_URL` ou o site da organização), a mensagem falha com `link_unavailable`. Consulta que começou antes do envio fica "Cancelada" com `too_late`.
- **A página.** Sem conta: o dia, a hora, o nome do profissional e o endereço da consulta como ela está agora, com "Confirmar consulta", "Cancelar consulta" e "Remarcar", e o contato da clínica no fim, igual em todas as páginas dos links (`med_scheduling/_clinic_contact.html`, #227). Já confirmada, diz "Você já confirmou." e deixa cancelar e remarcar. Cancelar mostra antes o que acontece. Remarcar mostra a semana de horários livres, igual à do portal, só quando a agenda e o tipo estão publicados na marcação online; sem isso, "Ligar para remarcar". Depois da resposta, a página diz o que mudou, com "Como chegar" (o endereço da clínica num mapa) e, no cancelamento, "Marcar outra consulta" quando o portal tem marcação. O núcleo confere o link, limita a taxa, audita e mostra a mesma página neutra para link desconhecido, alterado, vencido ou esgotado.
- **A resposta.** `confirm_by_patient`, `cancel_by_patient` ou `reschedule_by_patient` da agenda, com o início que a página mostrou; a consulta grava a origem `patient_link`. Se a clínica mudou o horário depois que a página abriu, nada é feito e a página mostra o horário novo. Consulta já começada, com chegada ou encerrada, e horário que acabou de ser ocupado, são recusados sem gastar o link. A mensagem guarda a última resposta e a hora, e a aba do paciente mostra "Confirmou pelo link", "Remarcou pelo link" ou "Cancelou pelo link". O cancelamento e a remarcação publicam o evento da agenda, que refaz os outros lembretes.
- **Fora desta versão.** A resposta pelo próprio WhatsApp depende da caixa de entrada (#120, #125).

**Horário cancelado oferecido à lista de espera (#90).**

- **Quando.** O evento `appointment_cancelled` oferece o horário pelo `waitlist_offer_candidates` da agenda. A lista só vem com a opção da agenda "Oferecer vagas canceladas à lista de espera" ligada (decisão da recepção), com o horário livre e por vir, na ordem do Medvita Core: prioridade alta primeiro, depois a mais antiga.
- **Um de cada vez.** A oferta vai ao primeiro da lista ainda sem oferta, com o modelo "Vaga liberada" e um link (escopo `offer`) válido até o início. Sem resposta em 2 horas, ou com "Não quero", vai ao seguinte. Paciente sem consentimento ou sem canal fica "Não enviada" e é pulado.
- **Aceite.** "Quero este horário" marca pela agenda (`book_from_waitlist_by_patient`). Uma oferta anterior continua valendo até o início: o primeiro aceite fica com o horário e o seguinte vê "Este horário já foi ocupado", sem mudar nada. Na hora do envio, a lista é lida de novo: horário já ocupado ou entrada fora da lista cancela a oferta (`offer_closed`).
- **Na lista de espera e na vaga aberta (#228).** Cada paciente que já recebeu a oferta de um horário ainda por vir mostra quando a recebeu, que não a quis ou que ela não foi entregue (`register_row_marks` da agenda).
- **Fora.** Prioridade clínica e o cadastro da lista de espera são do Medvita Core.

**Pesquisa de satisfação (#91).**

- **Quando.** O evento `appointment_completed` põe na fila uma pesquisa por consulta (`survey:<consulta>`), quando a agenda tem a pesquisa ligada, para `hours_after` depois. No envio, a consulta precisa seguir concluída e a pesquisa ligada (senão `survey_off`), e o consentimento é lido de novo.
- **A página.** O link (escopo `survey`, uso único, 7 dias) mostra a data e o profissional, a pergunta de 0 a 10 e um comentário opcional de até 1000 caracteres, com o aviso para não escrever dado de saúde. Responder de novo é recusado: o link já foi usado e a resposta é única por mensagem.
- **Resultado.** Configurações › Mensagens e portal › Pesquisa (só administrador da organização) mostra, por profissional e período (até um ano), as respostas, o NPS (porcentagem de 9 e 10 menos a de 0 a 6), a média e os comentários, sem o paciente. A resposta do paciente entra no relatório do titular.
- **Fora.** Publicação de avaliações.

**Aviso de retorno (#128).**

- **Quando.** O evento `med_scheduling.return_requested` do Medvita Core põe na fila um aviso por pedido de retorno (`return:<pedido>`), para as 9 h do dia do retorno, no fuso da clínica. Pedido feito no próprio dia sai na hora; dia já passado não gera aviso. Pedido já marcado, dispensado, ou paciente com consulta por vir na mesma agenda não geram aviso.
- **No envio.** O pedido é lido de novo (`SchedulingService.return_notice`, ator de sistema): retorno marcado ou consulta por vir na agenda cancelam o aviso (`already_booked`); pedido dispensado ou que sumiu, também (`return_closed`). O consentimento e o contato são lidos de novo, como no lembrete.
- **O que sai.** O modelo "Retorno padrão": `{profissional}`, `{data}` (o dia do retorno), `{telefone}` (o telefone da clínica) e `{local}`. Nunca o recado à recepção, o tipo do retorno nem nada do prontuário. O aviso não tem `{link}`: até o portal (#131), o paciente marca pela recepção, e o modelo de retorno com `{link}` é recusado.
- **Fora.** Ligar ou desligar o aviso por agenda e a marcação pelo próprio paciente.

**Campanhas (#129).**

- **Base legal.** A finalidade de consentimento `med_messages.marketing` ("Campanhas da clínica"), registrada no Medvita Core e separada da de contato: a recepção a registra na Privacidade do paciente, e sem ela nenhuma campanha sai (`no_consent`), mesmo com o consentimento dos lembretes. Descadastrar-se das campanhas não mexe nos lembretes.
- **Segmentos prontos.** Aniversariantes do dia, aniversariantes do mês (`PatientService.birthday_patients`; quem nasceu em 29 de fevereiro entra no dia 28 de ano comum) e inativos há N meses, de 1 a 36 (`SchedulingService.inactive_patients`: a última consulta realizada antes de N meses atrás e nenhuma por vir). O segmento é lido no dia do envio, no fuso da clínica (`clinic_timezone` do Medvita Core), também quando a campanha é agendada fora de uma página, pela API ou por um job (#179). Só cadastro e agenda; nunca prontuário, diagnóstico ou tipo de atendimento. As listas deixam de fora o anonimizado, o falecido, o inativo e o restrito.
- **Agendamento.** Em Campanhas (de Mensagens, no menu "Mais ações", só quem altera a central), "Nova campanha": nome, segmento, modelo de campanha, dia e hora (de agora até um ano adiante). Na hora, o job `med_messages.campaign_run` lê uma página de 100 por vez; cada paciente recebe uma mensagem (`campaign:<campanha>:<paciente>`), decidida pelo consentimento de marketing, e o envio é o mesmo job dos lembretes, que lê o consentimento de novo. Cancelar a campanha para a leitura e cancela o que está na fila (`campaign_cancelled`), com o consumo devolvido.
- **O texto.** O modelo de campanha só aceita `{descadastro}`, que é obrigatório; nenhum marcador da consulta, nem o nome do paciente. Os outros tipos recusam `{descadastro}`. No WhatsApp, sai como modelo de marketing aprovado na Meta (`medvita_campanha`, o padrão) e conta no medidor `med_messages.whatsapp_marketing`; o uso do mês mostra a categoria Marketing pelo preço de tabela. O e-mail leva no assunto só o nome da clínica.
- **Descadastro em um toque.** `{descadastro}` é um link público do núcleo (escopo `unsubscribe`, uso único, 90 dias). A página mostra só o nome e o contato da clínica e um botão, "Não quero mais receber": abrir o link não muda nada (o WhatsApp abre links para a prévia), e o toque no botão revoga o consentimento de marketing por `revoke_consent_by_patient`. Vale na hora: o que ainda está na fila é bloqueado no envio. A mensagem guarda a resposta ("Descadastrou-se das campanhas").
- **Fora.** Segmentação por dado clínico, campanha recorrente (o aniversário de cada dia é uma campanha por dia), o consentimento pelo próprio paciente por link e a prévia do tamanho do segmento.

**Entrega e uso do mês (#92).**

- **Entrega.** O que a Meta diz de cada mensagem enviada (entregue, lida, falhou) só faz a mensagem avançar: enviada → entregue → lida, guardando a hora da entrega e a da leitura. Os eventos chegam em lote, fora de ordem e repetidos; um evento que não avança nada é ignorado. "Falhou" só vale para mensagem ainda "enviada" (a Meta não falha o que entregou), com o motivo em código, e devolve o consumo. Evento de mensagem desconhecida ou de outro número é ignorado.
- **Onde aparece.** Na aba "Mensagens" do paciente e no painel "Mensagens" da página da consulta (encaixe `med_scheduling.appointment_panels`), para quem lê a central e a consulta, só quando há mensagem da consulta.
- **Uso do mês.** Uso das mensagens, na aba WhatsApp das configurações (só administrador da organização): por canal e categoria, as enviadas no mês (pela hora do envio, no fuso da clínica, #179), as entregues, as lidas e as que falharam. O custo estimado do WhatsApp é o preço de tabela da Meta no Brasil, do dia do envio, vezes as entregues, porque a Meta cobra o entregue direto da conta da clínica. A tabela fica em `services.WHATSAPP_PRICES`, com a data de vigência; a faixa de volume fica fora.
- **Webhook.** A Meta chama `POST /hooks/<org>/med_messages/whatsapp/`, o webhook de entrada da app no núcleo. O verificador (`backends.whatsapp.WebhookVerifier`) recusa com 401, sem gravar nada:
  - chamada sem `X-Hub-Signature-256` do corpo pela chave secreta do app da plataforma na Meta;
  - corpo que não é JSON da conta do WhatsApp;
  - chamada que cita um número que não é o da organização, ou organização sem número.

  A chamada aceita é gravada uma vez (o id do evento é o SHA-256 do corpo, porque a Meta não manda um id por chamada; a mesma chamada repetida não gera outro job), e o job `med_messages.whatsapp_status` aplica as situações. O `GET` de confirmação devolve `hub.challenge` só com o token de verificação certo.
- **Segredos da plataforma.** A chave secreta do app (`whatsapp_app_secret`) e o token de verificação (`whatsapp_verify_token`) são segredos de app da instância (`"scope": "instance"`): o operador da plataforma grava uma vez em Plataforma › Aplicativos › Mensagens › Segredos da instância, e a clínica não vê nem grava. Sem a chave, toda chamada é recusada.
- **Mensagem do paciente.** O corpo de uma chamada com mensagem escrita pelo paciente fica cifrado no núcleo pelo prazo curto dele (72 h) e a app não lê nada além das situações; a caixa de entrada é da #125.
- **Fora.** O faturamento à clínica, que é do núcleo; a devolução e a reclamação de e-mail.

**Acesso.**

- **Central.** Configurações › Mensagens e portal cria a central ("Criar central") e dá leitura aos grupos escolhidos; ela não é passo do assistente de configuração (#228). Vêm marcados os dos perfis Recepção, Médico e Profissional de saúde, que o manifesto alcança pela tabela da central.
- **Histórico.** A aba "Mensagens" da página do paciente pede a leitura da central e do cadastro do paciente. É só leitura.
- **Fila.** `queue` e `recheck` são tarefas do sistema (`actor=None` em `system_context`, num job ou consumidor): uma pessoa é recusada, até o administrador.
- **Configuração.** As abas Lembretes, Pesquisa, Modelos e WhatsApp de Configurações › Mensagens e portal (só administrador da organização) e os métodos de modelo, regra e WhatsApp pedem alteração na central. A regra pede também a leitura da agenda.

**Situações.**

| Situação | Quando |
|---|---|
| Na fila (`queued`) | O Medvita Core deixou a mensagem sair |
| Não enviada (`blocked`) | O Medvita Core recusou; `reason` diz por quê |
| Cancelada (`cancelled`) | A consulta foi remarcada ou cancelada, a regra desligada, o retorno marcado ou dispensado, ou a campanha cancelada, antes do envio |
| Enviada (`sent`) | O provedor aceitou; guarda a hora e o id do provedor |
| Falhou (`failed`) | Erro final do provedor, tentativas esgotadas ou o evento de falha do provedor depois do envio; `reason` diz o código |
| Entregue (`delivered`), Lida (`read`) | O evento do provedor (#92); guarda a hora da entrega e a da leitura |

Nada é apagado fisicamente.

**Avisos de outras apps (#184).** O Medvita Core v0.20.0 deixa uma app avisar o paciente sem conhecer quem entrega (`PatientService.send_notice`, alaorneto/medvita-core#409). A Mensagens se registra como quem entrega pelo WhatsApp (`register_notice_sender("whatsapp", ...)`):

- **O pedido.** O Medvita Core confere o contato e o consentimento da finalidade e chama a Mensagens na transação de quem pede, com o paciente, a finalidade, o texto e uma chave opaca. A Mensagens não sabe que app pediu, e quem pede não sabe da Mensagens.
- **A mensagem.** O aviso vira uma `Message` do tipo "Aviso da clínica" (`med_messages.notice`, utilidade), com o modelo do tipo. O modelo tem só o marcador `{aviso}`, e `{aviso}` não entra em outro tipo. O "Aviso padrão" vai como `medvita_aviso_clinica` no WhatsApp, e a clínica aprova esse modelo na Meta como os outros. Uma central criada antes da #184 cria o modelo em Modelos.
- **O texto.** É a única mensagem que guarda o texto, porque ele é de outra app e pode levar um link de acesso. Ele fica cifrado (`AppSecretField`, com o keyring de segredos das apps da implantação) só até a mensagem sair da fila, enviada, falha ou cancelada, e então é apagado. Ele nunca aparece em página, log, evento ou auditoria. No WhatsApp, as quebras de linha viram espaço, como a Meta exige numa variável, e o texto tem até 900 caracteres.
- **O contato.** O destino que o Medvita Core passa não é guardado: o envio lê o contato de novo, como em toda mensagem.
- **A chave.** A mesma chave com o mesmo texto é `duplicate`. Com outro texto, é `Conflict("idempotency_mismatch")`. O SHA-256 do texto fica na mensagem (`notice_digest`, em `sensitive_fields`) para essa conferência.
- **Sem entrega.** Sem central, sem o modelo do tipo, sem cota no plano ou com o texto longo demais, nada é gravado, e o Medvita Core responde `Unavailable` a quem pediu, que mostra o link. Com a Mensagens desativada, o Medvita Core responde `no_sender`.
- A fila, as novas tentativas, a situação no histórico, a entrega da Meta e o consumo no medidor de utilidade são os das outras mensagens. `queue` recusa o tipo: o aviso só entra pelo `send_notice`.

**Pontos de extensão.**

- Encaixe `med_patients.home_pending`: "Conversas sem resposta" (`med_messages.home_waiting`, ordem 220, #228) no Início de quem lê a caixa, só com a contagem, e nada quando ninguém espera.
- Encaixe `med_patients.tabs`: a aba "Mensagens" (`med_messages.history_tab`, ordem 60, depois das abas do cadastro).
- Encaixe `med_scheduling.appointment_panels`: o painel "Mensagens" da consulta (`med_messages.appointment_panel`, ordem 60, #92).
- `register_notice_sender("whatsapp")` do Medvita Core (#184): os avisos que outras apps pedem pelo `send_notice`.
- Encaixe próprio `med_messages.conversation_panels` (#228): cartões de outras apps ao lado da conversa de um paciente.
- Aviso `med_messages.conversation_forwarded` e a entrada "Mensagens" do menu, em Atendimento para quem lê a caixa e em Meu trabalho para o profissional, com o total que espera (#228).
- `register_patient_data_provider("med_messages.messages")`, com a contagem por situação no relatório do titular.
- Consumidores dos eventos de consulta da agenda, o job `med_messages.send`, os medidores de consumo, os links públicos `med_messages.answer` e `med_messages.offer`, o consumidor `med_messages.offer_on_cancelled`, o job `med_messages.offer_next`, o link `med_messages.survey`, o consumidor `med_messages.survey_on_completed`, o consumidor `med_messages.notice_on_return` (#128), a finalidade de consentimento `med_messages.marketing`, o job `med_messages.campaign_run`, o link `med_messages.unsubscribe` (#129), o webhook `med_messages.whatsapp` e o job `med_messages.whatsapp_status` (#92), o job `med_messages.check_whatsapp` (#228) e, no manifesto, o host `graph.facebook.com`, o segredo `whatsapp_token`, os escopos `answer`, `offer` e `survey` e a tela de administração "Mensagens".

**Conversas (#125, #126, #127).** A caixa de conversas do WhatsApp da clínica, em "Mensagens".

- **Tabelas.** `Inbox`: contêiner, um por organização, criado em Configurações › Mensagens e portal › Conversas ("Criar caixa") e compartilhado com a recepção e a administração da clínica. `Conversation`: uma por número, com o nome do perfil no WhatsApp, o paciente reconhecido, a situação (aberta ou resolvida), o responsável, a hora da última mensagem do paciente (a janela), as não lidas e o passo do assistente. `ConversationMessage`: cada mensagem, recebida ou enviada, com o tipo (texto, mídia, escolha, modelo ou assistente), o texto, a situação no provedor e quem escreveu. `QuickReply`: respostas prontas com título único.
- **Recebimento (#125).** O webhook da Meta (`med_messages.whatsapp`, o mesmo das situações) põe cada mensagem na conversa do número, uma vez pelo id do provedor. O paciente é o único cadastro com contato que tem aquele número (`PatientService.recognize_phone`); sem um só, a conversa fica "Número sem cadastro". Mensagem nova reabre a conversa resolvida e soma às não lidas; abrir a conversa zera as não lidas. A localização e o contato ficam registrados só pelo tipo.
- **Mídia (#211).** A imagem, a figurinha, o áudio, o vídeo e o documento que o paciente manda são baixados da Meta pelo job `med_messages.fetch_media`, uma vez por mensagem, e guardados como anexo da mensagem pelo `FileService` do núcleo, com a legenda no texto. Ficam os tipos JPEG, PNG, WebP, PDF, OGG/Opus, MP3, AAC, AMR, M4A, MP4 e 3GP, até 16 MiB (ou o limite de envio da instância, se menor), provados pelo conteúdo; o nome do arquivo é `midia-<código da mensagem>.<extensão>`. Arquivo grande demais, de outro tipo, sem espaço na cota ou recusado pela Meta fica só com o código na mensagem (`too_large`, `unsupported`, `quota_exceeded`, `failed`), sem arquivo e sem nova tentativa; falha de rede tenta de novo. A bolha escreve o tipo e o link "Abrir o arquivo" para o download do núcleo, que confere a cada pedido se quem abre lê a caixa; a situação que não é "guardado" sai num selo. A imagem não é desenhada na conversa: com o armazenamento em S3 o download redireciona para um endereço que a política de conteúdo da página bloqueia, e o arquivo guarda os metadados com que veio (EXIF); o download entrega o arquivo como o paciente mandou.
- **Respostas (#126).** Quem altera a caixa responde com texto livre dentro de 24 horas da última mensagem do paciente; quem responde assume a conversa sem responsável. Fora da janela, só o modelo aprovado de retomada (Configurações da caixa), que conta no medidor `med_messages.whatsapp_utility`. Cada resposta sai pelo job `med_messages.send_conversation`, com idempotência pela chave do formulário, nova tentativa nos erros passageiros e as situações da Meta (enviada, entregue, lida, falhou). Assumir, liberar, resolver e as respostas prontas pedem a revisão atual.
- **A lista (#228).** Quem espera há mais tempo vem primeiro, com o começo da última mensagem e há quanto tempo o paciente espera (`waiting_since`: a mensagem mais antiga sem resposta de uma pessoa). Os filtros são Abertas, Minhas, Sem responsável e Resolvidas. Conversa recebida antes desta versão, sem a hora da espera, aparece como "Aberta" até a próxima mensagem.
- **Encaminhar (#228).** Quem responde a conversa a passa a um profissional da agenda, com um recado interno que o paciente não vê. O profissional é avisado (o aviso não diz quem é o paciente), vira o responsável e lê e responde só essa conversa, na lista dele: Esperando resposta, Respondidas e Resolvidas. Ele a devolve à recepção pelo mesmo caminho. `ConversationForward` guarda quem passou, para quem, quando e os recados, e a conversa mostra essas passagens à clínica. O arquivo que o paciente mandou continua a abrir só para quem lê a caixa.
- **Ao lado da conversa (#228).** O contato, o responsável, a próxima consulta com "Remarcar" (só para quem altera a agenda), o encaixe das outras apps e, no número sem cadastro, "Cadastrar paciente" e "Marcar consulta". O telefone vai por cópia, nunca pelo endereço da página.
- **Assistente de marcação (#127).** Ligado nas configurações da caixa, responde quem escreve numa conversa sem responsável com o menu "Marcar consulta", "Remarcar consulta" e "Falar com a recepção". Ele oferece as agendas e os tipos publicados para a marcação online, até 10 horários dos próximos 14 dias, e marca (`book_by_patient`) ou remarca (`reschedule_by_patient`) pelo Medvita Core, com a chave da mensagem que escolheu. Número sem cadastro, horário ocupado entre a oferta e a escolha (oferece de novo), texto que ele não entende ou "Falar com a recepção" passam a conversa à recepção ("Pedido de atendente"), e ele se cala até alguém resolvê-la.
- **Retenção.** O job diário `med_messages.conversation_retention` apaga o texto das mensagens com mais de dois anos, com o id da mídia na Meta e o arquivo do paciente (o anexo é excluído logicamente pelo `FileService` e os bytes saem com o expurgo `files.purge` do núcleo), e, da conversa sem mensagem há dois anos, o número, o nome, o paciente e os recados dos encaminhamentos. O registro de cada mensagem (direção, tipo, situação e hora) fica, sem exclusão física.
- **Titular.** O relatório de dados do paciente lista as conversas dele com a clínica e quantas mensagens têm.

## Acceptance

- A app ativa sobre os pacientes e a agenda, e as configurações criam a central.
- **Consentimento.**
  - Sem consentimento de contato, a mensagem fica "Não enviada" com `no_consent` e sem canal.
  - Com consentimento e contato no canal preferido, a mensagem entra na fila com esse canal.
  - Revogado o consentimento, as mensagens seguintes ficam "Não enviada", e a que já estava na fila passa a "Não enviada" no `recheck`.
- **Fila.** Uma pessoa não enfileira nem reconfere; a mesma chave devolve a mesma mensagem, sem decidir de novo.
- **Histórico.** A aba aparece para quem lê a central e o paciente, não mostra telefone nem e-mail, e some para quem não lê a central ou é de outra organização.
- **Lembrete (#88).**
  - Consulta marcada numa agenda com regra de 48 horas recebe um lembrete na fila para 48 horas antes; ele sai na hora, uma vez, pelo canal preferido.
  - Consulta remarcada nunca recebe o lembrete do horário antigo: ele fica "Cancelada" e o novo horário ganha o seu.
  - Consulta cancelada, regra desligada ou consentimento revogado depois da fila: nada sai.
  - Modelo com marcador fora de `{data}`, `{hora}`, `{local}`, `{profissional}`, `{telefone}` e `{link}` é recusado.
  - Nenhuma mensagem leva o tipo de atendimento, mesmo discreto, nem diagnóstico.
  - Erro passageiro do provedor tenta de novo; erro final deixa "Falhou" com o código.
- **Resposta por link (#89).**
  - Confirmar pelo link deixa a consulta confirmada, com a origem `patient_link`; cancelar a cancela.
  - O link alterado, vencido ou de outra organização é recusado com a página neutra do núcleo; reaberto depois de confirmar, diz que já está confirmado (#228).
  - Remarcar pelo link oferece os mesmos horários do portal e muda a mesma consulta (#228).
  - Página aberta antes de a clínica mudar o horário não confirma, cancela nem remarca: mostra o horário novo. Consulta já iniciada não é respondida.
  - A página não mostra o paciente, o tipo de atendimento nem a especialidade.
- **Lista de espera (#90).**
  - Com a opção da agenda ligada, o cancelamento oferece o horário ao primeiro da lista; com ela desligada, nada sai.
  - Sem resposta na janela, ou com recusa, a oferta vai ao seguinte.
  - O aceite marca a consulta pela agenda; um aceite tardio recebe "horário já ocupado".
- **Avisos de outras apps (#184).**
  - Um aviso pedido pelo `send_notice` a um paciente que prefere WhatsApp sai pelo WhatsApp da clínica, uma vez, com o texto numa linha, e o texto some do banco depois do envio.
  - A mesma chave é `duplicate`; com outro texto, `idempotency_mismatch`.
  - Sem o modelo do tipo ou com texto longo demais, nada é gravado, e quem pediu recebe `Unavailable`. Sem consentimento ou com a app desativada, nada sai.
  - Modelo do aviso com outro marcador, ou `{aviso}` em outro tipo, é recusado; `queue` recusa o tipo.
- **Aviso de retorno (#128).**
  - Pedido de retorno sem consulta marcada gera um aviso às 9 h do dia do retorno, uma vez, com o dia, o profissional e o telefone da clínica.
  - Com consulta já marcada na agenda até o envio, o aviso não sai (`already_booked`).
  - Paciente sem consentimento de contato não recebe o aviso.
- **Campanhas (#129).**
  - Segmentos prontos: aniversariantes do dia e do mês e inativos há N meses, lidos no dia do envio.
  - Finalidade de consentimento própria (`med_messages.marketing`), separada do lembrete: sem ela nada sai, e o descadastro não mexe nos lembretes.
  - Toda mensagem de campanha tem o link de descadastro; um toque no botão revoga o consentimento, e o que está na fila não sai mais.
  - O WhatsApp da campanha conta no medidor de marketing.
- **Pesquisa de satisfação (#91).**
  - Pesquisa desligada não é enviada, nem a que já estava na fila.
  - A consulta concluída recebe a pesquisa; a resposta pelo link entra no resultado por profissional.
  - Responder duas vezes é recusado.
- **Entrega e uso do mês (#92).**
  - O total do mês bate com os envios: cada mensagem aceita pelo provedor conta uma vez, no mês do envio.
  - Os eventos do provedor só fazem a mensagem avançar, fora de ordem ou repetidos; falha depois da entrega e evento de outro número são ignorados.
  - O custo estimado conta só as entregues, ao preço da tabela vigente no dia do envio.
  - Chamada do webhook com assinatura inválida, sem assinatura, de outro número ou sem a chave da plataforma é recusada com 401 e não muda nada; a mesma chamada repetida é aplicada uma vez.
  - O `GET` de confirmação só devolve o desafio com o token de verificação da plataforma.
- **Conversas (#125, #126, #127).**
  - A mensagem do paciente entra na conversa do número dele, uma vez; um número sem cadastro fica sem paciente.
  - Só a recepção e a administração leem a caixa; o profissional lê só a conversa encaminhada a ele, enquanto ela está com ele (#228), e outra organização recebe `NotFound`.
  - A resposta dentro da janela sai pelo WhatsApp e segue as situações da Meta; fora dela é recusada (`outside_window`), e só o modelo de retomada sai.
  - Resolvida, a conversa volta aberta com a próxima mensagem do paciente.
  - O assistente marca um horário publicado para o paciente reconhecido; um botão antigo não marca de novo; horário ocupado é oferecido de novo; a remarcação muda a mesma consulta.
  - Número sem cadastro, dúvida e conversa assumida ficam com a recepção, sem resposta do assistente.
  - Depois de dois anos, o texto some e a conversa sem número sai da caixa.
- **Mídia nas conversas (#211).**
  - A imagem que o paciente manda aparece na conversa, uma vez, com o link "Abrir o arquivo", para a recepção; o job de novo não guarda uma segunda cópia.
  - O profissional e outra organização não abrem o arquivo (o download responde 404).
  - Arquivo grande demais ou de tipo que a caixa não guarda fica só com o código, sem arquivo; falha de rede tenta de novo.
  - Depois de dois anos, o arquivo sai com o texto.

## Links de outras apps (#176)

Em Configurações › Mensagens e portal › Modelos, cada tipo de link de app ativa oferece um modelo editável. O marcador `{link}` é obrigatório. Na entrega, a Mensagens verifica o canal e o consentimento do paciente e registra o consumo. O histórico guarda o identificador da origem, a situação e o motivo em código. O endereço e o texto preenchido ficam fora do registro.

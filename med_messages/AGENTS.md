# med_messages: Mensagens

Regras do repositório: [`../AGENTS.md`](../AGENTS.md), e por ele as do núcleo e do Medvita Core. Este arquivo só traz o que é próprio desta app.

## Propósito e limites

Mensagens aos pacientes sobre o próprio atendimento (lembrete, confirmação, cancelamento, lista de espera, pesquisa e retorno), pelo canal e pelo consentimento de contato do cadastro do Medvita Core; e campanhas a segmentos prontos, pelo consentimento de marketing próprio.

**Não faz:** canal próprio, finalidade de consentimento além da de marketing, cópia de telefone ou e-mail, segmento por dado clínico, envio de mídia ao paciente e leitura do conteúdo do arquivo que ele manda (transcrição, OCR).

A caixa de conversas (#125–#127) recebe o que o paciente escreve no WhatsApp da clínica, deixa a recepção responder dentro da janela de 24 horas da Meta e tem um assistente que marca e remarca pela agenda.

## Tabelas

- **Contêiner:** `MessageCenter`.
- **Contêiner da caixa:** `Inbox`, uma por organização, com o assistente e o modelo de retomada.
- **Derivadas da caixa:** `Conversation`, uma por número, com o telefone e o nome do perfil como campos pessoais; `ConversationMessage`, com o texto como campo pessoal; `QuickReply`, as respostas prontas.
- **Derivadas:** `Message`, sem contato nem texto; `MessageTemplate`; `ReminderRule` e `SurveyRule`, por agenda; `SurveyResponse`, com o comentário como campo pessoal; `Campaign`, sem a lista de pacientes.

## Invariantes

1. Toda mensagem é decidida por `PatientService.contact_for` com `med_patients.contact` (na campanha, com `med_messages.marketing`, nunca a de contato); sem `allowed`, ela fica "Não enviada" e nada sai.
2. O envio chama `recheck` logo antes do provedor: a revogação vale para a fila.
3. Telefone, e-mail, nome e texto nunca são gravados na app nem vão para evento, log, erro, URL ou nome de arquivo; o motivo é um código. A única exceção é a caixa de conversas: o número e o nome do perfil de quem escreve e o texto trocado ficam na conversa, como campos pessoais, e o texto é apagado depois de dois anos (`med_messages.conversation_retention`). O arquivo que o paciente manda (#211) fica só como anexo da mensagem no `FileService` do núcleo, com nome gerado, e sai com o texto.
4. `queue` e `recheck` são só do sistema.
5. Um modelo só tem os marcadores `{data}`, `{hora}`, `{local}`, `{profissional}`, `{telefone}` e `{link}` (o de campanha, só `{descadastro}`); o tipo de atendimento nunca sai numa mensagem.
6. Na hora do envio, a consulta e o contato são lidos de novo: remarcada, cancelada, regra desligada ou sem consentimento, nada sai.
7. O link de resposta é do núcleo (`PublicLinkService`): a app guarda só o id, a página mostra só data, hora e local, e a resposta vai por `confirm_by_patient` e `cancel_by_patient` com o início que a mensagem mostrou.
8. O horário cancelado só é oferecido pela lista e pela opção da agenda do Medvita Core (`waitlist_offer_candidates`), um paciente de cada vez; quem marca é `book_from_waitlist_by_patient`, e o primeiro aceite vence.
9. A pesquisa só sai da agenda com a pesquisa ligada e da consulta concluída; cada mensagem aceita uma resposta, e o resultado mostra os comentários sem o paciente, só a quem altera a central.
10. O evento do provedor só faz a mensagem avançar (enviada → entregue → lida; falha só da enviada) e nunca guarda o texto do provedor; o webhook confere a assinatura com a chave secreta da plataforma (segredo da instância, nunca da clínica) e o número da organização antes de qualquer efeito.
11. O aviso de retorno só diz o dia, o profissional, a clínica e o telefone dela, nunca o recado do pedido nem o tipo do retorno, e é lido de novo na hora do envio: retorno marcado não recebe aviso.
12. A campanha só usa segmento de cadastro e agenda (aniversário, última consulta), lido pelas listas do Medvita Core em `system_context`, nunca prontuário; o modelo só tem `{descadastro}`, sempre, e o descadastro revoga o consentimento de marketing no toque do botão, nunca na abertura do link.
13. O provedor só é chamado por um backend de `backends/`, num job; os testes usam `backends.override` ou `outbound_double`. O token da Meta é o segredo `whatsapp_token` e nunca é gravado em modelo, log, erro ou mensagem.
14. Na caixa, só quem altera a caixa (a recepção e a administração da clínica) lê e responde uma conversa; o profissional não a vê. O paciente é reconhecido pelo número só por `PatientService.recognize_phone`, e só quando um único cadastro com contato tem aquele número.
15. Texto livre só sai dentro da janela de 24 horas da última mensagem do paciente; fora dela, só o modelo aprovado de retomada, que conta no medidor de utilidade.
16. O assistente só marca e remarca pelo `SchedulingService` (`book_by_patient` e `reschedule_by_patient`), nos horários publicados para a marcação online, e só para o paciente reconhecido; conversa assumida por alguém, ou resposta que ele não entende, vai para a recepção e ele se cala.

## Testes e especificação

- Testes: `python -m pytest med_messages/tests -q -n auto` a partir da raiz, com o ambiente de `docs/development.md`.
- Especificação em `docs/spec.md`, decisões em `docs/adr.md` e contrato em `docs/service-api.md`.

## Links de apps

O tipo pertence à app que o registra. A origem chama `send_link` dentro do próprio job. A URL nunca entra na fila, na mensagem persistida ou na trilha. Uma falha transitória volta ao job da origem.

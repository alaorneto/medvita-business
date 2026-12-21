# Decisões: Telemedicina

## 1. O provedor de vídeo e a entrada na sala (#18)

Situação: **aceita** em 21/12/2026, na implementação do epic #17. A leitura do art. 17 (sede no Brasil) para um provedor estrangeiro fica para a assessoria jurídica; a decisão abaixo não depende dela.

## Context

A Resolução CFM 2.314/2022 (publicada no DOU de 5/5/2022, em vigor desde a publicação, revoga a 1.643/2002) diz, no que toca à ferramenta:

- **Art. 3º:**
  - o atendimento é registrado em prontuário;
  - o sistema guarda, manuseia e preserva a integridade, a veracidade, a confidencialidade, a privacidade e o sigilo;
  - a LGPD se aplica.
- **Art. 15:** a teleconsulta exige o consentimento livre e esclarecido do paciente, enviado por meio eletrônico ou gravado na leitura do texto. Ele é guardado no prontuário, explícito em cada atendimento, e diz que os dados podem ser compartilhados e que o paciente pode recusar.
- **Art. 4º e art. 6º:** o médico e o paciente podem interromper a teleconsulta e pedir o atendimento presencial.
- **Art. 17:** a empresa que presta o serviço de telemedicina, a plataforma de comunicação e o arquivamento tem sede no Brasil e registro no CRM.

A resolução não exige nem proíbe gravar a chamada e não fala de criptografia nem de servidor.

Fontes:

- a notícia do CFM: <https://portal.cfm.org.br/noticias/apos-amplo-debate-cfm-regulamenta-pratica-da-telemedicina-no-brasil/>;
- o texto no DOU: <https://www.in.gov.br/web/dou/-/resolucao-cfm-n-2.314-de-20-de-abril-de-2022-397602852>;
- a LGPD: <https://www.planalto.gov.br/ccivil_03/_ato2015-2018/2018/lei/l13709.htm>. Dado de saúde é dado sensível (art. 5º, II). A transferência internacional pede país adequado ou as cláusulas-padrão da ANPD (Resolução CD/ANPD 19/2024), e os Estados Unidos não têm decisão de adequação.

O núcleo dá à app:

- links públicos de um registro, com uso contado e validade;
- segredos da app, lidos só em `system_context`;
- o consentimento por finalidade do Medvita Core;
- a seção estruturada do atendimento;
- o aviso ao paciente pelo canal preferido.

Uma requisição comum nunca lê segredo.

Provedores comparados (dezembro de 2026, nas páginas oficiais):

| Provedor | Onde a mídia passa | Credencial de entrada | Custo | Observação |
|---|---|---|---|---|
| Jitsi Meet próprio | Servidor da plataforma, numa região de São Paulo | JWT HS256 do Prosody (`AUTH_TYPE=jwt`), com sala, `nbf` e `exp` | Só a infraestrutura | Interface pronta no navegador do celular, sem instalar app; cifra fim a fim experimental |
| LiveKit próprio | Servidor da plataforma | JWT com a sala e a validade | Só a infraestrutura | Pede uma interface nossa e a biblioteca JS no navegador |
| Daily.co | Região `sa-east-1` | Token por reunião, com `exp` e `is_owner` | US$ 0,004 por participante-minuto, BAA a US$ 500/mês | Empresa estrangeira |
| Twilio Video | Região `br1` | Token de acesso | US$ 0,004 por participante-minuto | Só SDK; o fim anunciado foi revertido em 2024 |
| 8x8 JaaS | Sem região publicada | JWT RS256 | Por usuário ativo no mês | Empresa estrangeira |
| Whereby, Vonage, Agora | Sem credencial por pessoa (Whereby), zona do Brasil paga (Vonage) ou sem zona na América do Sul (Agora) | — | — | Descartados |

## Decision

- **Jitsi Meet no servidor da plataforma.** Ele roda na infraestrutura da plataforma, numa região do Brasil, com `ENABLE_AUTH=1`, `AUTH_TYPE=jwt`, `JWT_APP_ID` e `JWT_APP_SECRET`, sem Jibri.
  - A empresa que opera a plataforma, a mídia e o arquivo são os mesmos: o caso do art. 17. Nenhum dado vai a um operador de fora.
  - O custo é a máquina, previsível para a clínica pequena.
  - O paciente entra pelo navegador, sem instalar nada.
- **Interface de backend.** A app fala com o provedor só por `VideoBackend.join_url` (`backends/`), que recebe:
  - o nome da sala;
  - quem entra (papel e nome exibido);
  - a janela;
  - as configurações da plataforma.

  O Jitsi assina o token com a biblioteca padrão (HMAC-SHA256), sem dependência nova. Trocar de provedor é escrever outro backend. Os testes usam um dublê, e o CI nunca abre o servidor.
- **Credencial.**
  - O endereço, o identificador e a chave do servidor são segredos da instância da app (`jitsi_domain`, `jitsi_app_id`, `jitsi_app_secret`): cifrados, iguais para todas as clínicas.
  - A credencial de entrada vale para uma pessoa, uma sala e a janela da consulta (de 15 minutos antes a 60 minutos depois do fim). O profissional modera; o paciente não.
  - Ela só existe no redirecionamento 303, com `Cache-Control: no-store`, e nunca é guardada nem vai para log, evento ou erro. O nome da sala é aleatório (`mv-` e 32 hexadecimais) e não diz nada do paciente nem da clínica.
- **A entrada passa por um link público do núcleo.** Como o segredo só é lido em `system_context`, quem assina é o handler do link:
  - **Profissional:** `enter` confere que o ator é o profissional da agenda da consulta e emite um link de 5 minutos, que redireciona para a sala.
  - **Paciente:** o paciente recebe o link três horas antes, pelo aviso do Medvita Core no canal preferido dele. A clínica também pode gerar um link novo na página da sala, ou o paciente abre a sala pelo portal (#133). Para o portal, o Skeleton 0.38 abre `PublicLinkService.issue` ao método `allow_external` da própria app (alaorneto/skeleton#1457).
- **O termo é aceito a cada teleconsulta (art. 15):**
  - O texto (versão 1) diz:
    - que a chamada transmite imagem, voz e dados de saúde;
    - que segue o sigilo e não é gravada;
    - que os dados podem ser compartilhados com quem cuida do paciente;
    - que o paciente pode recusar e pedir o presencial;
    - que qualquer um interrompe a chamada.
  - O aceite fica na sala (hora e versão) e no consentimento do Medvita Core (finalidade `med_telehealth.teleconsultation`).
  - A entrada do paciente registra a chegada da consulta na agenda (`check_in_by_patient`).
- **O prontuário.** A seção `med_telehealth.teleconsultation` vai para o rascunho do profissional, criado pela consulta quando preciso, e ele a assina com o atendimento. Ela leva:
  - a plataforma;
  - o aceite do termo, com a hora e a versão;
  - a hora de entrada de cada um.

  Ela é escrita quando o profissional entra e atualizada pelo botão da página da sala.
- **Os documentos (#22).**
  - A receita vai pela Prescrição (`share_prescription`), achada no registro de serviços.
  - Outro documento emitido desde a abertura da sala vai por um link desta app ao PDF (assinado com ICP-Brasil quando há), por 30 dias, com o aviso do Medvita Core.
  - Sem envio, o link aparece uma vez para a clínica entregar.

### Fora do escopo

- **Cifra fim a fim:** experimental no Jitsi e só no Chromium. A mídia é cifrada no transporte (DTLS-SRTP) até o servidor da plataforma, e o servidor é nosso.
- **Atendimento sem consulta marcada, teleinterconsulta, telemonitoramento e teletriagem.**
- **A frase "emitido por telemedicina" nos documentos (art. 13):** ela é do texto do documento, do modelo do profissional e do Medvita Core. Ficou para a #216, que a pôs pela nota de documento do Prontuário (alaorneto/medvita-core#445): a linha entra no fim do texto, dentro do selo.
- **Instalação do servidor Jitsi:** é da infraestrutura da plataforma, descrita no guia de implantação.

## Consequences

- A plataforma opera um servidor de vídeo e responde por ele: disponibilidade, atualização e capacidade.
- Uma clínica sem os segredos configurados vê a sala, mas a entrada responde que o vídeo está fora do ar.
- A Telemedicina depende do Skeleton 0.38 e do Medvita Core 0.27.

## 2. A gravação da teleconsulta (#23)

Situação: **aceita** em 21/12/2026.

## Context

A resolução não exige gravar a chamada, e um considerando diz que a gravação completa não é exigida no presencial e que o mesmo princípio vale para a telemedicina. Gravar traria:

- um consentimento próprio;
- a guarda de vídeo de saúde, com acesso e retenção do prontuário (20 anos);
- o custo de armazenamento.

## Decision

**Não há gravação.**

- O servidor não tem Jibri.
- A sala desliga gravação, transmissão e transcrição também no cliente (`config.fileRecordingsEnabled=false`, `config.liveStreamingEnabled=false`, `config.transcription.enabled=false`).
- O termo diz que a chamada não é gravada.
- O registro da teleconsulta é o atendimento escrito e assinado pelo profissional.

## Consequences

- Nenhum vídeo é guardado: nada a reter, a cifrar ou a entregar num pedido de titular.
- O aceite do termo é eletrônico, não a gravação da leitura (as duas formas do art. 15).
- Se a gravação vier a ser pedida, ela será outra decisão: consentimento próprio, guarda, acesso e retenção.

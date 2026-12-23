# Pré-consulta

Formulários de pré-consulta da clínica: a clínica monta os seus, o paciente responde antes da consulta por um link, sem conta, e a equipe revisa o que ele informou antes de levar ao cadastro e ao prontuário. As decisões (base legal, identidade, revisão, retenção, o que fica fora) estão em [adr.md](adr.md); o contrato do serviço em [service-api.md](service-api.md).

Esta especificação cresce com o épico #170: o construtor de formulários é a #172; o envio e a resposta, a #173; a revisão do cadastro, a #174; a ida ao prontuário, a #175; o envio automático, a #177.

## Contract

**Dependências.** Pacientes, Agenda médica (os tipos de consulta, e as consultas a partir da #173) e Prontuário (a partir da #175). Todas pelo `service_api`.

**Tabelas.**

- `IntakeCenter`: contêiner, um por organização, criado pelo `setup`.
- `IntakeForm`: um formulário da clínica, derivado da central. Guarda o nome, a descrição, o rascunho (a definição, em JSON), o número da última versão publicada (0 antes da primeira), se o rascunho mudou desde ela e se o formulário está ativo. O nome é único na organização.
- `IntakeFormVersion`: uma versão publicada, derivada do formulário: o número, o nome e a definição como estavam. Nunca muda (campos imutáveis no guard do banco) e nunca é apagada.
- `AppointmentTypeForm`: o formulário de um tipo de consulta e com quantos dias de antecedência (1 a 30) ele sai. Um por tipo.
- `IntakeRequest` (#173): o pedido de um formulário para uma consulta, derivado da central. Guarda a consulta, o paciente, o formulário e a versão (imutáveis), a situação, o prazo (o início da consulta), o link público em uso, quantos links já saíram, as tentativas erradas, o resumo da data de nascimento e o rascunho das respostas. Um por consulta e formulário.
- `IntakeAnswer` (#173): a resposta enviada, derivada do pedido: as respostas por chave de pergunta. Nasce selada (`SealableMixin`, com o paciente como quem selou) e nunca muda.

O rascunho e a resposta são dado de saúde (campos sensíveis do registro); o resumo da data de nascimento também.

**A definição de um formulário** (`definition.py`, funções puras):

- **Seções** com título, em ordem. Até 30 seções e 150 perguntas.
- **Perguntas** de oito tipos: texto curto, texto longo, número (com unidade e mínimo e máximo inteiros opcionais), data, sim ou não, escolha única, múltipla escolha (2 a 20 opções, até 80 caracteres cada) e escala de 0 a 10. Cada uma tem o texto (até 200 caracteres), a ajuda opcional (até 300) e se é obrigatória.
- **Exibição condicional, de um nível.** Uma pergunta pode aparecer só quando uma pergunta anterior tem uma resposta dada. A anterior é de sim ou não ou de escolha, e não é condicional ela mesma. Uma condição que aponta para pergunta inexistente, posterior ou condicional, ou para uma resposta que a pergunta não tem, é recusada com o erro no campo; mover ou remover uma pergunta de que outra depende também.
- **Blocos prontos**, um de cada por formulário, com perguntas fixas e o destino de cada uma num vocabulário fechado (`DESTINATIONS`):
  - *Contato e endereço* → o cadastro (`patient.phone`, `patient.email`, `patient.postal_code`, `patient.street`, `patient.number`, `patient.complement`, `patient.district`, `patient.city`, `patient.state`);
  - *Convênio* → as coberturas (`coverage.insurer_name`, `coverage.plan_name`, `coverage.card_number`, `coverage.holder_name`, `coverage.valid_until`);
  - *Alergias* → a lista de alergias do prontuário (`records.allergies`), repetível: substância e reação;
  - *Medicamentos em uso* → a lista de medicamentos (`records.medications`), repetível: nome, dose e frequência.

  As perguntas de um bloco não se editam: o bloco sai inteiro. As demais perguntas vão para a seção do atendimento (#175).
- As chaves (`s<n>`, `q<n>`) nunca se repetem no formulário, para que a resposta continue ligada à pergunta entre versões.

**Versões.** Publicar congela o rascunho numa versão nova (1, 2, …) e a torna a corrente; as anteriores continuam legíveis. Publicar sem mudança desde a última versão é recusado (`nothing_to_publish`), e rascunho sem pergunta também. Desativar o formulário só impede pedidos novos: nada se apaga.

**Tipos de consulta.** Cada tipo de consulta da Agenda médica pode ter um formulário ativo e publicado, enviado de 1 a 30 dias antes do início (o envio é da #173 e da #177). O tipo é lido pelo `SchedulingService` do ator; o vínculo pode ser desligado sem apagar.

**O pedido (#173).**

- **Quem pede:** quem lê a central, a consulta e o cadastro do paciente (por padrão, a recepção e os profissionais), pela ação "Enviar pré-consulta" da consulta. Só para consulta agendada, confirmada ou com o paciente presente, que ainda não começou; o paciente precisa ter a data de nascimento no cadastro e não pode estar falecido ou com o tratamento restrito. O formulário sai na versão publicada daquele momento.
- **O link** é um link público do núcleo (escopo `answer`), sem dado pessoal no endereço. Ele aparece uma vez, na resposta do pedido, num campo para selecionar e copiar; o token nunca é guardado. "Gerar novo link" desativa o anterior. O núcleo aceita o link por até 90 dias e 100 usos; a página recusa depois do início da consulta, e a remarcação move o prazo.
- **A data de nascimento.** O pedido guarda só um resumo com chave (`salted_hmac`) da data, lido do cadastro por quem pede, nunca a data. A data aceita só os números (`31121980`) ou com as barras. Antes da data, a página mostra só o nome e o contato da clínica; cada envio da página leva a data de novo. Cinco datas erradas bloqueiam o pedido e desativam o link; um novo link reabre o pedido, relê a data do cadastro e zera as tentativas, mantendo o rascunho.
- **A resposta**, uma seção por página (o núcleo entrega ao handler no máximo 50 campos de um envio, e cada seção cabe em 40). Escolhas de até cinco opções são botões; mais, uma lista. A condição de uma pergunta da mesma seção mostra e esconde no celular; a de uma seção anterior já vem decidida, e a seção sem pergunta visível não aparece. Cada "Continuar" confere e guarda a seção no rascunho; "Voltar" guarda o que está certo sem cobrar o que falta. As etapas do topo dizem em que parte a pessoa está, e a página diz que ela pode parar e continuar depois. Antes de enviar, "Confira antes de enviar" mostra tudo, com "Corrigir" por seção. O envio confere as obrigatórias, sela a resposta, limpa o rascunho e desativa o link; a resposta nunca muda.
- **O contato da clínica (#229)** fica no pé de cada página, no link e no portal: o telefone e o endereço da Agenda, pelo include comum `med_scheduling/_clinic_contact.html` (#227), sem WhatsApp, que o sistema não guarda. Depois do início da consulta, a página diz que o prazo terminou, com o nome da clínica e o contato. No portal, acima do contato fica o código da consulta, para informar à clínica.
- **No portal (#47).** A página inicial do portal do paciente lista, em "O que falta fazer", os pedidos abertos dos pacientes ligados à pessoa, antes do prazo e de consulta ainda por acontecer. A resposta é na página da app no portal, com as mesmas etapas e sem a data de nascimento, porque a ligação do portal já identifica o paciente. O envio sela a resposta como pelo link, desativa o link e publica o evento com a pessoa como ator; o pedido respondido, cancelado, bloqueado ou vencido some da lista e responde 404.
- **A agenda.** Consulta cancelada cancela os pedidos abertos, apaga o rascunho e desativa o link; consulta remarcada move o prazo, também o do pedido já respondido, que ordena a fila de revisão (`med_scheduling.appointment_cancelled` e `appointment_rescheduled`).
- **Situação:** pendente, bloqueado, respondido, expirado (pendente ou bloqueado depois do início da consulta), cancelado; cadastro revisado e prontuário revisado vêm da #174 e da #175. Sempre em `status_badge` (domínio `med_intake.request`).
- **Evento** `med_intake.form_answered`, com o pedido, a consulta e o paciente pelo `sysid`: nunca resposta, nome do formulário ou dado de saúde.
- **Linha do tempo e relatório do titular:** "Pré-consulta respondida" na data, e, no relatório, o formulário e a situação de cada pedido; nenhum dos dois mostra resposta (as respostas clínicas chegam ao relatório pelo prontuário, #175).

**Quem faz o quê.**

| Ação | Quem |
|---|---|
| Ver os formulários e as versões | Quem lê a central: a administração, e os grupos que o `setup` escolheu (por padrão, recepção e profissionais) |
| Criar, editar, publicar, desativar e vincular a tipo de consulta | Só quem altera a central: a administração da clínica (a central é privada de quem a configurou) |
| Configurar a app | Quem tem a capacidade `access.manage` |
| Pedir um formulário, gerar novo link e ver a situação dos pedidos | Quem lê a central, a consulta e o cadastro do paciente |
| Responder | O paciente, pelo link, depois da data de nascimento; ou a pessoa do portal ligada ao paciente, sem a data (#47) |

Sem leitura da central, nada existe (`NotFound`); outra organização nunca vê os formulários. Toda mudança no rascunho recebe a revisão do formulário (`stale_revision`).

**Telas.**

- **Configuração da clínica › Pré-consulta** (passo opcional do assistente, "Ligue quando quiser"): cria a central, com o formulário "Anamnese geral" publicado na versão 1 (queixa, doenças e cirurgias, os quatro blocos prontos, hábitos e histórico familiar), e escolhe os grupos que leem.
- **Configurações › Prontuário › Pré-consulta** (#229): "Formulários" (nome, versão, perguntas e situação: Ativo, Mudanças não publicadas ou Não publicado) e "Envio por tipo de consulta", cada vista com o seu endereço. Ligar um tipo tem página própria.
- **Formulário**: o rascunho por seção, com as ações de cada pergunta e de cada seção, os blocos prontos que faltam, as versões publicadas e as ações de publicar e desativar.
- **Pergunta**: o texto, o tipo, a ajuda, se é obrigatória, a unidade e os limites (só no número), as opções (só nas escolhas) e "Quando mostrar", com as respostas das perguntas anteriores que podem condicionar esta.
- **Versão**: a versão publicada, só para leitura.
- **Enviar pré-consulta** (#173), pela ação da consulta: os pedidos da consulta com a situação e "Gerar novo link", e o pedido de um formulário ainda não pedido; o link aparece só na resposta.
- **Painel "Pré-consulta"** na consulta (#173): cada pedido com a situação, nunca a resposta.
- **Página pública** (#173): data de nascimento, seções, revisão e "Respostas enviadas", sobre a entrada do núcleo, com o aviso de privacidade.

**Atendimento › Pré-consulta** lista os cadastros a revisar, a consulta mais próxima primeiro e as que já passaram no fim, com aviso também no cabeçalho do paciente. Quem pode alterar o cadastro compara o valor atual ao informado em **Revisar cadastro**, que mostra só os campos diferentes, já marcados, e desmarca o que não aplicar. Campos vazios não apagam informações. Para convênio, a comparação procura o número da carteirinha na mesma operadora ou o único convênio dessa operadora. Um novo convênio exige operadora e carteirinha. Dispensar encerra a revisão sem alterar o cadastro. Uma alteração concorrente exige nova leitura.

Na aba **Pré-consulta** do paciente, quem lê o arquivo clínico vê uma resposta por vez, por seção: a mais recente, ou a escolhida em **Respostas anteriores**. Só a resposta da página passa pela trilha do prontuário. **Incluir** leva uma alergia ou um medicamento informado para a lista do prontuário, uma vez, e o que já está na lista aparece como **Já consta**. Com um atendimento próprio em aberto, **Levar ao atendimento** cria nele, em um clique, uma seção editável com a resposta; sem ele, a página leva a **Iniciar atendimento**. **Importar pré-consulta**, no rascunho do autor, abre a mesma página para aquele atendimento. Repetir preserva a edição do profissional.

Depois da chegada, o paciente da vez (no Início, no Dia e em "Antes de atender") diz a quem lê o prontuário que a pré-consulta foi respondida e quando, com o caminho para a aba, sem nenhuma resposta (#229). As duas revisões são independentes. A situação mostra a última e o pedido conserva as decisões anteriores.

**Automação.** Ao ativar um vínculo, a administração autoriza o processamento das agendas que pode ler. O núcleo revalida o vínculo do membro a cada execução. A varredura diária usa o calendário do consultório. Marcar ou remarcar sinaliza uma nova verificação no próximo ciclo, normalmente em até um minuto mais o tempo de fila. O pedido é único por formulário e consulta. Sem Mensagens, a recepção usa **Gerar novo link**. Com Mensagens, o job de envio confere novamente o pedido e a consulta. Se o responsável perder acesso, outro administrador precisa salvar novamente o vínculo para retomar a automação.

## Acceptance

- A app ativa sobre os pacientes, a agenda e o prontuário, e o assistente de configuração cria a central com a "Anamnese geral" publicada; repetir o `setup` com a mesma chave não cria outro formulário.
- **Construtor.**
  - Um formulário novo recebe seções, perguntas dos oito tipos e os quatro blocos prontos, cada bloco uma vez.
  - Uma pergunta condicionada a uma resposta de pergunta anterior é aceita; a condicionada a pergunta posterior, inexistente ou condicional, ou a resposta que a pergunta não tem, é recusada com o erro no campo.
  - Tipo desconhecido, escolha com menos de duas opções e mínimo maior que o máximo são recusados.
  - As perguntas de um bloco pronto não se editam, não se movem e não se removem sozinhas.
- **Versões.** Publicar cria a versão seguinte; a anterior continua legível como era. Sem mudança, publicar de novo é recusado.
- **Desativar** tira o formulário dos novos vínculos e envios sem apagar nada.
- **Tipos de consulta.** Um tipo recebe um formulário ativo e publicado, de 1 a 30 dias antes; um segundo vínculo ao mesmo tipo é recusado.
- **Acesso.** A recepção lê mas não altera; quem não lê a central (o financeiro) não vê nada; outra organização não vê nada; app desligada recusa tudo; revisão desatualizada é recusada.
- **Pedido (#173).**
  - O pedido sai só para consulta que não começou, de paciente com data de nascimento; um segundo pedido do mesmo formulário para a consulta é recusado (`request_exists`).
  - O link não leva dado pessoal; o pedido não guarda o token nem a data.
  - A página pede a data antes de mostrar o formulário e não mostra nome, documento nem dado do cadastro.
  - Uma data errada é contada; a quinta bloqueia e desativa o link; um novo link reabre e desativa o anterior.
  - Cada seção confere as respostas; a pergunta escondida pela condição não fica na resposta; enviar sem as obrigatórias volta à seção que falta.
  - A resposta enviada sai selada e não muda; o link não serve mais.
  - Consulta cancelada cancela o pedido e o link; remarcada move o prazo; depois do início, a página recusa.
  - O evento leva só os `sysid`; a linha do tempo e o relatório do titular não mostram resposta.
  - Outra organização e quem não lê a central não veem nada; a ação e o painel seguem o contrato dos encaixes.

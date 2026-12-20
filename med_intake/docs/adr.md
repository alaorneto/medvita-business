# Decisões: Pré-consulta

## 1. Pré-consulta respondida pelo paciente (#171)

Situação: **proposta**, à espera da aprovação do responsável pelo produto.

## Context

Pesquisa de 16/12/2026, nas fontes oficiais citadas. Este ADR não é parecer jurídico.

### O que a app precisa

- A clínica monta os próprios formulários e liga cada um a tipos de consulta (#172).
- O paciente responde antes da consulta, pelo celular, sem conta na organização (#173).
- O que ele informa chega ao cadastro (#174) e ao atendimento (#175) sem redigitação.
- O envio é automático, N dias antes, pela Mensagens (#176, #177), e também manual pela página da consulta.
- O Portal do paciente, quando existir, lista os pedidos pendentes (#47).

### O que o núcleo e o Medvita Core oferecem (Skeleton v0.34.0, Medvita Core v0.21.0, as versões fixadas no CI)

- **Núcleo, `PublicLinkService`:**
  - link `/l/<org>/<token>/` para um registro da app, num escopo declarado em `runtime.public_links`;
  - de 1 a 100 usos, com validade de até 90 dias;
  - o banco guarda só o resumo do token;
  - o núcleo confere o link, limita a taxa, audita e mostra a página neutra;
  - o handler da app recebe só o `PublicLinkVisit` (organização, registro, método, campos do formulário e usos restantes), nunca a requisição, a sessão ou um membro.
- **Medvita Core:**
  - `PatientService.update`, `add_coverage` e `update_coverage`, com CAS;
  - `RecordsService.save_section` num tipo de seção registrado por `register_section_type`, no rascunho do autor;
  - `add_allergy`, `add_medication` e `record_read` para a trilha de leitura do prontuário;
  - encaixes `med_records.encounter_draft_actions`, `med_scheduling.appointment_actions`, `med_scheduling.appointment_panels`, `med_patients.notices` e `med_patients.tabs`;
  - eventos de consulta da agenda, `register_timeline_provider` e `register_patient_data_provider`.

### LGPD

- **Base legal.** O dado de saúde é sensível. O art. 11, II, f dispensa o consentimento para a tutela da saúde, exclusivamente em procedimento realizado por profissionais de saúde, serviços de saúde ou autoridade sanitária ([Lei 13.709/2018](https://www.planalto.gov.br/ccivil_03/_ato2015-2018/2018/lei/l13709.htm)).

  A pré-consulta é coletada pela clínica para a consulta marcada: essa é a base. Essa leitura é nossa, não de uma fonte oficial.
- **Necessidade.** O tratamento se limita ao mínimo necessário para a finalidade (art. 6º, III). O formulário é da clínica, e a app não acrescenta pergunta.
- **Correção.** O titular tem direito à correção de dados incompletos, inexatos ou desatualizados (art. 18, III). A pré-consulta é um caminho para isso, mas a correção passa por quem cuida do cadastro.
- **Segurança.** O controlador adota medidas técnicas e administrativas contra acesso não autorizado e tratamento ilícito, desde a concepção (art. 46). Esse ponto foi conferido só por resumo, não no texto integral.

### CFM e prontuário

- **O que é o prontuário.** É o documento único com as informações sobre a saúde do paciente e a assistência prestada, de caráter legal, sigiloso e científico (Resolução CFM 1.638/2002, art. 1º, [texto](https://sistemas.cfm.org.br/normas/arquivos/resolucoes/BR/2002/1638_2002.pdf)).
- **Itens obrigatórios.** O art. 5º, I lista:
  - **a)** a identificação do paciente, com data de nascimento e endereço completo;
  - **b)** a anamnese, entre outros itens.

  A anamnese é parte do prontuário. A resposta do paciente é a matéria-prima dela, não a anamnese registrada.
- **Quem registra.** O prontuário é preenchido em cada avaliação, em ordem cronológica, com data, hora, assinatura e CRM do médico (Código de Ética Médica, Resolução CFM 2.217/2018, art. 87, § 1º, [texto](https://sistemas.cfm.org.br/normas/arquivos/resolucoes/BR/2018/2217_2018.pdf)). Fica sob a guarda do médico ou da instituição (§ 2º).
- **Quem vê.** O médico não permite o manuseio e o conhecimento do prontuário por pessoa não obrigada ao sigilo profissional sob sua responsabilidade (art. 85).
- **Documentos eletrônicos.** A Resolução CFM 2.299/2021 regulamenta a emissão de documentos médicos eletrônicos ([texto](https://sistemas.cfm.org.br/normas/arquivos/resolucoes/BR/2021/2299_2021.pdf)). A resposta do paciente não é um documento médico: não é emitida nem assinada pelo médico.
- **Guarda.** Os prontuários podem ser eliminados só depois do prazo mínimo de 20 anos a partir do último registro (Lei 13.787/2018, art. 6º, [texto](https://www.planalto.gov.br/ccivil_03/_ato2015-2018/2018/lei/l13787.htm)).

## Decision

### Uma app própria, respondida por link

- A pré-consulta é a app **Pré-consulta** (`med_intake`, `io.medvita.intake`), no grupo **Atendimento** do trilho.
- Depende de Pacientes, Agenda médica e Prontuário. A Mensagens é opcional.
- O paciente responde por um link público do núcleo, no escopo `med_intake.answer`, sem conta.
- O Portal (#47) usa o mesmo serviço para quem tem conta.

### Identificação pela data de nascimento

- O link é de um pedido (uma consulta e um formulário). Vale até o início da consulta e para os usos da verificação e do envio.
- Antes do formulário, a página pede a data de nascimento, conferida com o cadastro pelo `PatientService`.
- Cada erro conta no pedido, com trava de linha. No quinto erro, o pedido é bloqueado e o link revogado.
- A recepção reenvia, o que gera link novo e revoga o anterior.
- A página não mostra nome, data, profissional nem nada do cadastro antes da verificação. Depois dela, mostra só o primeiro nome, a data e a hora da consulta.
- **Risco que fica.** Quem tem o link e sabe a data de nascimento responde no lugar do paciente. Esse risco é aceito porque:
  - a resposta não lê nada do prontuário;
  - nada entra no cadastro nem no prontuário sem revisão;
  - o link chega pelo canal de contato do cadastro.

  Um código enviado a cada abertura reduziria o risco, mas cada código é uma mensagem cobrada. Fica fora por ora.

### Revisão humana antes do cadastro e do prontuário

- Nada que o paciente informa é gravado no Core pela app sozinha. O registro é sempre feito pelo membro que aprovou, com o ator dele e a autorização do Core:
  - **Cadastro (#174):** a recepção vê, campo a campo, o que está no cadastro e o que foi informado, e aplica o que escolher (`PatientService.update`, `add_coverage`, `update_coverage`), com CAS.
  - **Prontuário (#175):** o profissional, no próprio rascunho, leva as respostas a uma seção editável (`med_intake.answers`) e aceita, um a um, as alergias e os medicamentos informados. A anamnese é dele, assinada com o atendimento (CFM 2.217/2018, art. 87, § 1º).
- Dispensar é uma decisão registrada, como aplicar. O pedido mostra a situação: cadastro revisado, prontuário revisado.

### Quem lê o quê

- **Recepção:** vê a situação do pedido e só as respostas dos blocos com destino ao cadastro (contato, endereço, convênio).
- **Respostas clínicas:** só quem lê o arquivo clínico do paciente, conferido pelo `RecordsService`. Cada leitura vai para a trilha (`record_read`). A Recepção recebe 404.
- **Fora da tela:** nenhum dado pessoal ou de saúde em URL, log, evento, título ou mensagem.
  - O evento `med_intake.form_answered` leva só o `sysid` do pedido, da consulta e do paciente.
  - A linha do tempo diz "Pré-consulta respondida", sem conteúdo.

### Retenção e integridade

- A resposta enviada é selada (`SealableMixin`) e nunca muda. A correção é feita no cadastro ou no prontuário, não na resposta.
- **Guarda:** a do prontuário, 20 anos a partir do último registro (Lei 13.787/2018, art. 6º).
  - A trava de retenção da app veta a anonimização do paciente com resposta guardada.
  - Nenhum registro é excluído.
- O formulário publicado é imutável: a resposta guarda a versão em que foi escrita.
- O relatório do titular (`register_patient_data_provider`) lista os pedidos e as respostas do paciente.

### O que fica fora

- Assinatura do paciente na resposta e termos (#132, no Portal).
- Envio de arquivo ou foto pelo paciente.
- Condição em vários níveis e escore calculado (escalas clínicas pontuadas).
- Formulário sem consulta marcada.
- Entrada automática no cadastro ou no prontuário.
- Código de verificação por mensagem.

## Consequences

- O paciente responde sem conta e antes do Portal existir. O Portal só acrescenta a lista para quem tem conta (#47).
- A revisão custa um clique à recepção e ao profissional, e é o que mantém a anamnese do médico e o cadastro da clínica sob a responsabilidade de quem os assina.
- A Mensagens ganha um serviço para outra app pedir um envio com link (#176). O check-in por link (#123) pode usá-lo depois.
- A resposta é dado de saúde guardado por 20 anos: a app entra na trava de retenção e no relatório do titular desde a primeira entrega.
- **Revisar este ADR** quando:
  - o núcleo oferecer verificação de identidade para links públicos;
  - o CFM publicar norma sobre a coleta prévia de dados pelo paciente;
  - a clínica pedir formulário sem consulta.

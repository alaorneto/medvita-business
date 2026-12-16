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

Nenhuma delas guarda dado de paciente: as respostas são da #173.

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

**Quem faz o quê.**

| Ação | Quem |
|---|---|
| Ver os formulários e as versões | Quem lê a central: a administração, e os grupos que o `setup` escolheu (por padrão, recepção e profissionais) |
| Criar, editar, publicar, desativar e vincular a tipo de consulta | Só quem altera a central: a administração da clínica (a central é privada de quem a configurou) |
| Configurar a app | Quem tem a capacidade `access.manage` |

Sem leitura da central, nada existe (`NotFound`); outra organização nunca vê os formulários. Toda mudança no rascunho recebe a revisão do formulário (`stale_revision`).

**Telas.**

- **Configuração da clínica › Pré-consulta** (passo do assistente): cria a central, com o formulário "Anamnese geral" publicado na versão 1 (queixa, doenças e cirurgias, os quatro blocos prontos, hábitos e histórico familiar), e escolhe os grupos que leem.
- **Configurações › Pré-consulta**: a lista dos formulários (nome, versão, situação) e o formulário de cada tipo de consulta.
- **Formulário**: o rascunho por seção, com as ações de cada pergunta e de cada seção, os blocos prontos que faltam, as versões publicadas e as ações de publicar e desativar.
- **Pergunta**: o texto, o tipo, a ajuda, se é obrigatória, a unidade e os limites (só no número), as opções (só nas escolhas) e "Quando mostrar", com as respostas das perguntas anteriores que podem condicionar esta.
- **Versão**: a versão publicada, só para leitura.

A app ainda não tem entrada no trilho: a área **Atendimento** recebe a Pré-consulta com os pedidos (#173).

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

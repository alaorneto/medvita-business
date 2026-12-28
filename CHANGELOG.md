# Changelog

Todas as mudanças publicadas deste projeto. Este arquivo é escrito pela automação de release; não edite as seções de versão à mão.

## [0.14.1](https://github.com/alaorneto/medvita-business/compare/v0.14.0...v0.14.1) — 2026-12-28

### Correções

- Corrija os ícones do menu e agrupe as ferramentas de apoio ([#280](https://github.com/alaorneto/medvita-business/issues/280)) — PR [#281](https://github.com/alaorneto/medvita-business/pull/281)

## [0.14.0](https://github.com/alaorneto/medvita-business/compare/v0.13.0...v0.14.0) — 2026-12-26

### ⚠ Mudanças incompatíveis

- **suite:** declare what the apps need from the instance (PR [#279](https://github.com/alaorneto/medvita-business/pull/279)) — `!` em e26f23c: declare what the apps need from the instance; BREAKING CHANGE em e26f23c: Upgrade Skeleton to 0.46.x and the Medvita Core to 0.37.x together with these apps.; `!` em título do PR: declare what the apps need from the instance; label `breaking-change`; a suíte passa a exigir o Skeleton >=0.46.0,<0.47.0 e o Medvita Core >=0.37.0,<0.38.0; o serviço das apps não muda

### Funcionalidades

- Declarar o que as apps exigem da instância e subir para o Skeleton v0.46.0 ([#278](https://github.com/alaorneto/medvita-business/issues/278)) — PR [#279](https://github.com/alaorneto/medvita-business/pull/279)

## [0.13.0](https://github.com/alaorneto/medvita-business/compare/v0.12.0...v0.13.0) — 2026-12-26

### ⚠ Mudanças incompatíveis

- **suite:** make every app a required member of the suite (PR [#277](https://github.com/alaorneto/medvita-business/pull/277)) — `!` em 79c22f8: make every app a required member of the suite; BREAKING CHANGE em 79c22f8: updating the suite installs every app, and an app can no longer be turned off alone. A clinic with only part of the apps on sees the suite off until it activates it again; an AppBundle that names the suite now brings all 18 apps.; `!` em título do PR: make every app a required member of the suite; label `breaking-change`; As 18 apps passam a ser obrigatórias na suíte: a atualização instala as que faltavam, uma app não é mais desligada sozinha e uma clínica com só parte delas precisa ativar a suíte de novo para ligar o resto

### Melhorias

- Tornar obrigatórias todas as apps da suíte Medvita Business ([#276](https://github.com/alaorneto/medvita-business/issues/276)) — PR [#277](https://github.com/alaorneto/medvita-business/pull/277)

## [0.12.0](https://github.com/alaorneto/medvita-business/compare/v0.11.0...v0.12.0) — 2026-12-24

### ⚠ Mudanças incompatíveis

- **deps:** move to Skeleton v0.45.0 and the Medvita Core v0.36.0 (PR [#275](https://github.com/alaorneto/medvita-business/pull/275)) — `!` em 8bd9d39: move to Skeleton v0.45.0 and the Medvita Core v0.36.0; BREAKING CHANGE em 8bd9d39: Upgrade Skeleton to 0.45.x and the Medvita Core to 0.36.x together with these apps.; `!` em título do PR: move to Skeleton v0.45.0 and the Medvita Core v0.36.0; label `breaking-change`

### Manutenção

- Subir para o Skeleton v0.45.0 e o Medvita Core v0.36.0 ([#274](https://github.com/alaorneto/medvita-business/issues/274)) — PR [#275](https://github.com/alaorneto/medvita-business/pull/275)

## [0.11.0](https://github.com/alaorneto/medvita-business/compare/v0.10.0...v0.11.0) — 2026-12-24

### ⚠ Mudanças incompatíveis

- **deps:** move to Skeleton v0.44.0 and the Medvita Core v0.35.0 (PR [#273](https://github.com/alaorneto/medvita-business/pull/273)) — `!` em ccad36a: move to Skeleton v0.44.0 and the Medvita Core v0.35.0; BREAKING CHANGE em ccad36a: Upgrade Skeleton to 0.44.x and the Medvita Core to 0.35.x; `!` em título do PR: move to Skeleton v0.44.0 and the Medvita Core v0.35.0; label `breaking-change`; A suíte passa a exigir o Skeleton 0.44 e o Medvita Core 0.35 e deixa de instalar ao lado das versões anteriores

### Manutenção

- Subir para o Skeleton v0.44.0 e o Medvita Core v0.35.0 ([#272](https://github.com/alaorneto/medvita-business/issues/272)) — PR [#273](https://github.com/alaorneto/medvita-business/pull/273)

## [0.10.0](https://github.com/alaorneto/medvita-business/compare/v0.9.0...v0.10.0) — 2026-12-24

### ⚠ Mudanças incompatíveis

- **suite:** publish Medvita Business as a signed suite (PR [#271](https://github.com/alaorneto/medvita-business/pull/271)) — label `breaking-change`; As 18 apps passam a ser instaladas e atualizadas pela suíte Medvita Business e deixam de ser oferecidas uma a uma; quem já tem apps avulsas precisa marcá-las em "Completar a suíte", e a disponibilidade por organização passa a ser uma só para todas

### Funcionalidades

- Publicar o Medvita Business como suíte ([#270](https://github.com/alaorneto/medvita-business/issues/270)) — PR [#271](https://github.com/alaorneto/medvita-business/pull/271)

## [0.9.0](https://github.com/alaorneto/medvita-business/compare/v0.8.0...v0.9.0) — 2026-12-24

### ⚠ Mudanças incompatíveis

- **deps:** move to the Medvita Core v0.34.0 (PR [#269](https://github.com/alaorneto/medvita-business/pull/269)) — `!` em c19c169: move to the Medvita Core v0.34.0; BREAKING CHANGE em c19c169: the apps now require the Medvita Core 0.34 and no longer; `!` em título do PR: move to the Medvita Core v0.34.0; label `breaking-change`; O Medvita Business passa a exigir o Medvita Core 0.34 e deixa de instalar ao lado do 0.33. Atualize os dois juntos.

### Manutenção

- Subir o Medvita Business para o Medvita Core v0.34.0 ([#268](https://github.com/alaorneto/medvita-business/issues/268)) — PR [#269](https://github.com/alaorneto/medvita-business/pull/269)

## [0.8.0](https://github.com/alaorneto/medvita-business/compare/v0.7.0...v0.8.0) — 2026-12-23

### Funcionalidades

- Registrar os recibos do Receita Saúde pela resposta do Carnê-Leão Web ([#266](https://github.com/alaorneto/medvita-business/issues/266)) — PR [#267](https://github.com/alaorneto/medvita-business/pull/267)

## [0.7.0](https://github.com/alaorneto/medvita-business/compare/v0.6.0...v0.7.0) — 2026-12-23

### Melhorias

- Levar o Assistente e a Interoperabilidade para a seção Medvita da configuração ([#262](https://github.com/alaorneto/medvita-business/issues/262)) — PR [#264](https://github.com/alaorneto/medvita-business/pull/264)

## [0.6.0](https://github.com/alaorneto/medvita-business/compare/v0.5.2...v0.6.0) — 2026-12-23

### ⚠ Mudanças incompatíveis

- **suite:** give each profile of the clinic its own screens in the Business apps (PR [#265](https://github.com/alaorneto/medvita-business/pull/265)) — `!` em 1f78b87: move to Skeleton v0.42.0 and Medvita Core v0.31.0; BREAKING CHANGE em 1f78b87: the apps need Skeleton 0.42 and Medvita Core 0.31.; `!` em 5faa500: move to Skeleton v0.43.0; BREAKING CHANGE em 5faa500: Upgrade Skeleton to 0.43.x together with these apps.; `!` em bafc259: move to the Medvita Core v0.33.1; BREAKING CHANGE em bafc259: the suite needs the Medvita Core 0.33.1 or later in the 0.33 line.; `!` em título do PR: give each profile of the clinic its own screens in the Business apps; label `breaking-change`; As apps passam a exigir o Skeleton 0.43 e o Medvita Core 0.33.1 e deixam de instalar com as versões anteriores; as telas e os menus mudam por perfil, e a API de serviços só ganha métodos e parâmetros opcionais.

### Funcionalidades

- Exportar o prontuário do paciente em FHIR ([#41](https://github.com/alaorneto/medvita-business/issues/41)) — PR [#259](https://github.com/alaorneto/medvita-business/pull/259)

### Melhorias

- Abrir o portal do paciente na próxima consulta e no que falta fazer ([#227](https://github.com/alaorneto/medvita-business/issues/227)) — PR [#265](https://github.com/alaorneto/medvita-business/pull/265)
- Responder mensagens e deixar o paciente confirmar, remarcar e cancelar pelo link ([#228](https://github.com/alaorneto/medvita-business/issues/228)) — PR [#265](https://github.com/alaorneto/medvita-business/pull/265)
- Preparar a consulta e receber o paciente no balcão e no totem ([#229](https://github.com/alaorneto/medvita-business/issues/229)) — PR [#265](https://github.com/alaorneto/medvita-business/pull/265)
- Receitar, assinar e atender a distância a partir do atendimento ([#230](https://github.com/alaorneto/medvita-business/issues/230)) — PR [#265](https://github.com/alaorneto/medvita-business/pull/265)
- Emitir notas, recibos e cobranças em lote, com conferência antes ([#231](https://github.com/alaorneto/medvita-business/issues/231)) — PR [#265](https://github.com/alaorneto/medvita-business/pull/265)
- Fechar o repasse e acompanhar indicadores, estoque e equipamentos ([#232](https://github.com/alaorneto/medvita-business/issues/232)) — PR [#265](https://github.com/alaorneto/medvita-business/pull/265)

### Correções

- Manter a data gravada ao editar formulários com campo de data ([#263](https://github.com/alaorneto/medvita-business/issues/263)) — PR [#265](https://github.com/alaorneto/medvita-business/pull/265)

### Manutenção

- Impedir que o ensaio da publicação falhe por gerar dois índices no mesmo segundo ([#260](https://github.com/alaorneto/medvita-business/issues/260)) — PR [#261](https://github.com/alaorneto/medvita-business/pull/261)
- Subir as apps para o núcleo e o Medvita Core da revisão por perfil ([#226](https://github.com/alaorneto/medvita-business/issues/226)) — PR [#265](https://github.com/alaorneto/medvita-business/pull/265)

## [0.5.2](https://github.com/alaorneto/medvita-business/compare/v0.5.1...v0.5.2) — 2026-12-22

### Correções

- Mostrar a hora da assinatura no fuso da clínica na verificação ([#256](https://github.com/alaorneto/medvita-business/issues/256)) — PR [#258](https://github.com/alaorneto/medvita-business/pull/258)
- Usar o fuso da clínica no dia do pagamento do Receita Saúde fora de uma página ([#257](https://github.com/alaorneto/medvita-business/issues/257)) — PR [#258](https://github.com/alaorneto/medvita-business/pull/258)

## [0.5.1](https://github.com/alaorneto/medvita-business/compare/v0.5.0...v0.5.1) — 2026-12-22

### Manutenção

- Publicar os pacotes assinados das apps em cada versão ([#239](https://github.com/alaorneto/medvita-business/issues/239)) — PR [#240](https://github.com/alaorneto/medvita-business/pull/240)

## [0.5.0](https://github.com/alaorneto/medvita-business/compare/v0.4.0...v0.5.0) — 2026-12-22

### ⚠ Mudanças incompatíveis

- **insurance:** aceitar a glosa e baixar o saldo da conta da guia (PR [#255](https://github.com/alaorneto/medvita-business/pull/255)) — BREAKING CHANGE em 57b6dfe: the apps need Medvita Core 0.31.x; both go up in the; `!` em título do PR: aceitar a glosa e baixar o saldo da conta da guia; label `breaking-change`; Aceite da glosa nos Convênios; a suíte passa a exigir Medvita Core 0.31.x, e os dois sobem no mesmo plano

### Funcionalidades

- Pedir autorização prévia à operadora pelo webservice TISS ([#241](https://github.com/alaorneto/medvita-business/issues/241)) — PR [#253](https://github.com/alaorneto/medvita-business/pull/253)

### Melhorias

- Aceitar a glosa e baixar o saldo da conta da guia ([#254](https://github.com/alaorneto/medvita-business/issues/254)) — PR [#255](https://github.com/alaorneto/medvita-business/pull/255)

### Manutenção

- Dar folga de memória ao PostgreSQL dos testes no CI ([#252](https://github.com/alaorneto/medvita-business/issues/252)) — PR [#253](https://github.com/alaorneto/medvita-business/pull/253)

## [0.4.0](https://github.com/alaorneto/medvita-business/compare/v0.3.0...v0.4.0) — 2026-12-22

### ⚠ Mudanças incompatíveis

- **portal:** let the patient book, pay and reach the clinic in the portal (PR [#201](https://github.com/alaorneto/medvita-business/pull/201)) — `!` em 5e48a24: move to Skeleton v0.35.0 and Medvita Core v0.24.0; BREAKING CHANGE em 5e48a24: Upgrade Skeleton to 0.35.x and Medvita Core to 0.24.x together with the apps.; Portal com marcação, pagamento e contato; a suíte passa a exigir Skeleton 0.35 e Medvita Core 0.24
- **nfse:** issue the national NFS-e of each payment of the practice (PR [#205](https://github.com/alaorneto/medvita-business/pull/205)) — `!` em 237c48d: move to Skeleton v0.36.0 and Medvita Core v0.25.0; BREAKING CHANGE em 237c48d: the Business apps no longer install next to Skeleton; label `breaking-change`; App nova NFS-e (med_nfse); a suíte passa a exigir Skeleton 0.36 e Medvita Core 0.25
- **reception:** call the patient to the waiting room's panel and take the arrival from a link or a kiosk (PR [#212](https://github.com/alaorneto/medvita-business/pull/212)) — `!` em 0c828a6: move to Skeleton v0.37.0 and Medvita Core v0.26.0; BREAKING CHANGE em 0c828a6: the Business apps no longer install next to Skeleton; label `breaking-change`; App nova Recepção (med_reception); a suíte passa a exigir Skeleton 0.37 e Medvita Core 0.26
- **telehealth:** add the Telemedicina app with the video room, the term and the record (PR [#217](https://github.com/alaorneto/medvita-business/pull/217)) — BREAKING CHANGE em 4f576c9: the Business apps no longer install next to Skeleton; label `breaking-change`; App nova Telemedicina (med_telehealth); a suíte passa a exigir a faixa seguinte do Skeleton
- **telehealth:** say the document of the teleconsultation was issued remotely (PR [#218](https://github.com/alaorneto/medvita-business/pull/218)) — BREAKING CHANGE em 9a1ace1: the Business apps no longer install next to Medvita Core; label `breaking-change`; O documento diz que foi emitido em teleconsulta; a suíte passa a exigir a faixa seguinte do Medvita Core
- **deps:** move to Skeleton v0.41.0 and Medvita Core v0.30.0 (PR [#242](https://github.com/alaorneto/medvita-business/pull/242)) — `!` em a3c39ce: move to Skeleton v0.41.0 and Medvita Core v0.30.0; BREAKING CHANGE em a3c39ce: Upgrade Skeleton to 0.41.x and the Medvita Core to 0.30.x together with the apps.; `!` em título do PR: move to Skeleton v0.41.0 and Medvita Core v0.30.0; label `breaking-change`; A suíte passa a exigir Skeleton 0.41.x e Medvita Core 0.30.x; os dois precisam subir no mesmo plano
- **insights:** show billed against denied per health plan operator (PR [#249](https://github.com/alaorneto/medvita-business/pull/249)) — label `breaking-change`

### Funcionalidades

- Criar a app Pré-consulta com o construtor de formulários ([#172](https://github.com/alaorneto/medvita-business/issues/172)) — PR [#187](https://github.com/alaorneto/medvita-business/pull/187)
- Enviar o formulário ao paciente por link com a data de nascimento ([#173](https://github.com/alaorneto/medvita-business/issues/173)) — PR [#187](https://github.com/alaorneto/medvita-business/pull/187)
- Revisar e aplicar ao cadastro os dados informados na pré-consulta ([#174](https://github.com/alaorneto/medvita-business/issues/174)) — PR [#187](https://github.com/alaorneto/medvita-business/pull/187)
- Levar as respostas da pré-consulta ao rascunho do atendimento ([#175](https://github.com/alaorneto/medvita-business/issues/175)) — PR [#187](https://github.com/alaorneto/medvita-business/pull/187)
- Deixar outra app enviar uma mensagem com link pela Mensagens ([#176](https://github.com/alaorneto/medvita-business/issues/176)) — PR [#187](https://github.com/alaorneto/medvita-business/pull/187)
- Enviar a pré-consulta automaticamente antes da consulta ([#177](https://github.com/alaorneto/medvita-business/issues/177)) — PR [#187](https://github.com/alaorneto/medvita-business/pull/187)
- Criar a app Pagamento online com o link de pagamento da conta ([#114](https://github.com/alaorneto/medvita-business/issues/114)) — PR [#190](https://github.com/alaorneto/medvita-business/pull/190)
- Criar a app Portal do paciente com a identidade do paciente ([#45](https://github.com/alaorneto/medvita-business/issues/45)) — PR [#195](https://github.com/alaorneto/medvita-business/pull/195)
- Permitir o agendamento online pelo portal ([#46](https://github.com/alaorneto/medvita-business/issues/46)) — PR [#201](https://github.com/alaorneto/medvita-business/pull/201)
- Mostrar no portal as pré-consultas pendentes do paciente ([#47](https://github.com/alaorneto/medvita-business/issues/47)) — PR [#201](https://github.com/alaorneto/medvita-business/pull/201)
- Mostrar ao paciente a segunda via dos recibos no portal ([#48](https://github.com/alaorneto/medvita-business/issues/48)) — PR [#201](https://github.com/alaorneto/medvita-business/pull/201)
- Oferecer o pagamento antecipado no agendamento online ([#49](https://github.com/alaorneto/medvita-business/issues/49)) — PR [#201](https://github.com/alaorneto/medvita-business/pull/201)
- Pedir a renovação de receita pelo portal ([#131](https://github.com/alaorneto/medvita-business/issues/131)) — PR [#201](https://github.com/alaorneto/medvita-business/pull/201)
- Assinar termos e consentimentos pelo portal ([#132](https://github.com/alaorneto/medvita-business/issues/132)) — PR [#201](https://github.com/alaorneto/medvita-business/pull/201)
- Convidar o paciente para o portal pelo telefone do cadastro ([#191](https://github.com/alaorneto/medvita-business/issues/191)) — PR [#201](https://github.com/alaorneto/medvita-business/pull/201)
- Deixar o paciente cadastrado se inscrever no portal ([#192](https://github.com/alaorneto/medvita-business/issues/192)) — PR [#201](https://github.com/alaorneto/medvita-business/pull/201)
- Dar acesso ao portal ao acompanhante que o paciente autorizar ([#193](https://github.com/alaorneto/medvita-business/issues/193)) — PR [#201](https://github.com/alaorneto/medvita-business/pull/201)
- Avisar o paciente das novidades do portal no canal preferido ([#194](https://github.com/alaorneto/medvita-business/issues/194)) — PR [#201](https://github.com/alaorneto/medvita-business/pull/201)
- Deixar o paciente baixar no portal os documentos emitidos ([#198](https://github.com/alaorneto/medvita-business/issues/198)) — PR [#201](https://github.com/alaorneto/medvita-business/pull/201)
- Cobrar na maquininha Point do Mercado Pago pelo sistema ([#115](https://github.com/alaorneto/medvita-business/issues/115)) — PR [#203](https://github.com/alaorneto/medvita-business/pull/203)
- Conciliar o extrato bancário com o livro ([#116](https://github.com/alaorneto/medvita-business/issues/116)) — PR [#203](https://github.com/alaorneto/medvita-business/pull/203)
- Lançar as taxas do adquirente no livro ([#117](https://github.com/alaorneto/medvita-business/issues/117)) — PR [#203](https://github.com/alaorneto/medvita-business/pull/203)
- Cobrar contas em aberto por régua de mensagens com link de pagamento ([#130](https://github.com/alaorneto/medvita-business/issues/130)) — PR [#203](https://github.com/alaorneto/medvita-business/pull/203)
- Receber pelo Asaas, o segundo provedor do Pagamento online ([#188](https://github.com/alaorneto/medvita-business/issues/188)) — PR [#203](https://github.com/alaorneto/medvita-business/pull/203)
- Criar a app NFS-e com o cadastro fiscal do emitente ([#11](https://github.com/alaorneto/medvita-business/issues/11)) — PR [#205](https://github.com/alaorneto/medvita-business/pull/205)
- Criar a nota pendente a cada pagamento de emitente CNPJ ([#12](https://github.com/alaorneto/medvita-business/issues/12)) — PR [#205](https://github.com/alaorneto/medvita-business/pull/205)
- Emitir a NFS-e no leiaute nacional ([#13](https://github.com/alaorneto/medvita-business/issues/13)) — PR [#205](https://github.com/alaorneto/medvita-business/pull/205)
- Cancelar ou substituir a NFS-e quando o pagamento é estornado ([#14](https://github.com/alaorneto/medvita-business/issues/14)) — PR [#205](https://github.com/alaorneto/medvita-business/pull/205)
- Informar IBS e CBS na NFS-e conforme a transição da reforma tributária ([#15](https://github.com/alaorneto/medvita-business/issues/15)) — PR [#205](https://github.com/alaorneto/medvita-business/pull/205)
- Entregar o relatório mensal da NFS-e para a contabilidade ([#16](https://github.com/alaorneto/medvita-business/issues/16)) — PR [#205](https://github.com/alaorneto/medvita-business/pull/205)
- Criar a app Equipamentos com o cadastro e o ciclo de vida ([#152](https://github.com/alaorneto/medvita-business/issues/152)) — PR [#207](https://github.com/alaorneto/medvita-business/pull/207)
- Planejar a manutenção preventiva e a calibração com alertas ([#153](https://github.com/alaorneto/medvita-business/issues/153)) — PR [#207](https://github.com/alaorneto/medvita-business/pull/207)
- Registrar ordens de serviço de manutenção e calibração ([#154](https://github.com/alaorneto/medvita-business/issues/154)) — PR [#207](https://github.com/alaorneto/medvita-business/pull/207)
- Registrar o equipamento usado no atendimento ([#155](https://github.com/alaorneto/medvita-business/issues/155)) — PR [#207](https://github.com/alaorneto/medvita-business/pull/207)
- Lançar os custos do equipamento no financeiro ([#156](https://github.com/alaorneto/medvita-business/issues/156)) — PR [#207](https://github.com/alaorneto/medvita-business/pull/207)
- Exportar o inventário e o histórico de equipamentos ([#157](https://github.com/alaorneto/medvita-business/issues/157)) — PR [#207](https://github.com/alaorneto/medvita-business/pull/207)
- Criar a app Repasse com as regras de partilha da receita ([#55](https://github.com/alaorneto/medvita-business/issues/55)) — PR [#208](https://github.com/alaorneto/medvita-business/pull/208)
- Apurar e fechar o repasse e o rateio do período ([#56](https://github.com/alaorneto/medvita-business/issues/56)) — PR [#208](https://github.com/alaorneto/medvita-business/pull/208)
- Gerar a conta a pagar do repasse fechado ([#57](https://github.com/alaorneto/medvita-business/issues/57)) — PR [#208](https://github.com/alaorneto/medvita-business/pull/208)
- Mostrar ao profissional o próprio demonstrativo de repasse e rateio ([#58](https://github.com/alaorneto/medvita-business/issues/58)) — PR [#208](https://github.com/alaorneto/medvita-business/pull/208)
- Mostrar na conta a divisão do repasse ([#59](https://github.com/alaorneto/medvita-business/issues/59)) — PR [#208](https://github.com/alaorneto/medvita-business/pull/208)
- Definir as regras de rateio das despesas ([#158](https://github.com/alaorneto/medvita-business/issues/158)) — PR [#208](https://github.com/alaorneto/medvita-business/pull/208)
- Repartir pela utilização do equipamento ([#159](https://github.com/alaorneto/medvita-business/issues/159)) — PR [#208](https://github.com/alaorneto/medvita-business/pull/208)
- Criar a app Pacotes com o pacote de sessões pré-pago ([#61](https://github.com/alaorneto/medvita-business/issues/61)) — PR [#209](https://github.com/alaorneto/medvita-business/pull/209)
- Gerar a conta de cada ciclo do plano recorrente ([#62](https://github.com/alaorneto/medvita-business/issues/62)) — PR [#209](https://github.com/alaorneto/medvita-business/pull/209)
- Criar orçamento de procedimentos e convertê-lo em conta ([#63](https://github.com/alaorneto/medvita-business/issues/63)) — PR [#209](https://github.com/alaorneto/medvita-business/pull/209)
- Mostrar saldo de pacotes e planos na página do paciente ([#64](https://github.com/alaorneto/medvita-business/issues/64)) — PR [#209](https://github.com/alaorneto/medvita-business/pull/209)
- Criar a app Estoque com itens, locais e lotes ([#32](https://github.com/alaorneto/medvita-business/issues/32)) — PR [#210](https://github.com/alaorneto/medvita-business/pull/210)
- Registrar entradas e ajustes de estoque ([#33](https://github.com/alaorneto/medvita-business/issues/33)) — PR [#210](https://github.com/alaorneto/medvita-business/pull/210)
- Baixar o estoque pelo consumo registrado no atendimento ([#34](https://github.com/alaorneto/medvita-business/issues/34)) — PR [#210](https://github.com/alaorneto/medvita-business/pull/210)
- Alertar estoque mínimo e vencimento ([#35](https://github.com/alaorneto/medvita-business/issues/35)) — PR [#210](https://github.com/alaorneto/medvita-business/pull/210)
- Fazer o inventário periódico com a diferença registrada ([#36](https://github.com/alaorneto/medvita-business/issues/36)) — PR [#210](https://github.com/alaorneto/medvita-business/pull/210)
- Criar a app Recepção com o painel de chamada por sala ([#121](https://github.com/alaorneto/medvita-business/issues/121)) — PR [#212](https://github.com/alaorneto/medvita-business/pull/212)
- Chamar o próximo paciente da fila para o painel ([#122](https://github.com/alaorneto/medvita-business/issues/122)) — PR [#212](https://github.com/alaorneto/medvita-business/pull/212)
- Fazer o check-in pelo link ou QR code antes da consulta ([#123](https://github.com/alaorneto/medvita-business/issues/123)) — PR [#212](https://github.com/alaorneto/medvita-business/pull/212)
- Registrar a chegada pelo totem ([#124](https://github.com/alaorneto/medvita-business/issues/124)) — PR [#212](https://github.com/alaorneto/medvita-business/pull/212)
- Receber as mensagens do paciente numa caixa de entrada da recepção ([#125](https://github.com/alaorneto/medvita-business/issues/125)) — PR [#214](https://github.com/alaorneto/medvita-business/pull/214)
- Responder pela caixa de entrada com respostas prontas e atribuição ([#126](https://github.com/alaorneto/medvita-business/issues/126)) — PR [#214](https://github.com/alaorneto/medvita-business/pull/214)
- Marcar e remarcar a consulta pela conversa ([#127](https://github.com/alaorneto/medvita-business/issues/127)) — PR [#214](https://github.com/alaorneto/medvita-business/pull/214)
- Criar a app Indicadores com os indicadores da agenda ([#26](https://github.com/alaorneto/medvita-business/issues/26)) — PR [#215](https://github.com/alaorneto/medvita-business/pull/215)
- Mostrar os indicadores financeiros ([#27](https://github.com/alaorneto/medvita-business/issues/27)) — PR [#215](https://github.com/alaorneto/medvita-business/pull/215)
- Filtrar os indicadores por profissional, agenda e período e exportar CSV ([#29](https://github.com/alaorneto/medvita-business/issues/29)) — PR [#215](https://github.com/alaorneto/medvita-business/pull/215)
- Acompanhar metas por profissional ([#30](https://github.com/alaorneto/medvita-business/issues/30)) — PR [#215](https://github.com/alaorneto/medvita-business/pull/215)
- Criar a app Telemedicina com a sala da teleconsulta ([#19](https://github.com/alaorneto/medvita-business/issues/19)) — PR [#217](https://github.com/alaorneto/medvita-business/pull/217)
- Registrar o termo de consentimento antes da teleconsulta ([#20](https://github.com/alaorneto/medvita-business/issues/20)) — PR [#217](https://github.com/alaorneto/medvita-business/pull/217)
- Registrar a teleconsulta no prontuário ([#21](https://github.com/alaorneto/medvita-business/issues/21)) — PR [#217](https://github.com/alaorneto/medvita-business/pull/217)
- Enviar receita e atestado assinados depois da teleconsulta ([#22](https://github.com/alaorneto/medvita-business/issues/22)) — PR [#217](https://github.com/alaorneto/medvita-business/pull/217)
- Entrar na teleconsulta pelo portal ([#133](https://github.com/alaorneto/medvita-business/issues/133)) — PR [#217](https://github.com/alaorneto/medvita-business/pull/217)
- Substituir a NFS-e emitida com erro por uma nova ([#204](https://github.com/alaorneto/medvita-business/issues/204)) — PR [#219](https://github.com/alaorneto/medvita-business/pull/219)
- Guardar a mídia que o paciente manda na conversa ([#211](https://github.com/alaorneto/medvita-business/issues/211)) — PR [#243](https://github.com/alaorneto/medvita-business/pull/243)
- Criar a app Interoperabilidade com o envio à RNDS ([#40](https://github.com/alaorneto/medvita-business/issues/40)) — PR [#244](https://github.com/alaorneto/medvita-business/pull/244)
- Receber resultados de laboratório no prontuário ([#42](https://github.com/alaorneto/medvita-business/issues/42)) — PR [#244](https://github.com/alaorneto/medvita-business/pull/244)
- Transcrever a consulta e propor o rascunho das seções ([#52](https://github.com/alaorneto/medvita-business/issues/52)) — PR [#245](https://github.com/alaorneto/medvita-business/pull/245)
- Resumir o histórico do paciente para o médico ([#53](https://github.com/alaorneto/medvita-business/issues/53)) — PR [#245](https://github.com/alaorneto/medvita-business/pull/245)
- Criar a app Convênios com operadoras, planos, carteirinha e tabela TUSS ([#106](https://github.com/alaorneto/medvita-business/issues/106)) — PR [#248](https://github.com/alaorneto/medvita-business/pull/248)
- Gerar guias de consulta e SP/SADT a partir da consulta ([#107](https://github.com/alaorneto/medvita-business/issues/107)) — PR [#248](https://github.com/alaorneto/medvita-business/pull/248)
- Montar o lote XML TISS validado pelo XSD ([#108](https://github.com/alaorneto/medvita-business/issues/108)) — PR [#248](https://github.com/alaorneto/medvita-business/pull/248)
- Ler o demonstrativo da operadora, registrar glosas e o recurso ([#109](https://github.com/alaorneto/medvita-business/issues/109)) — PR [#248](https://github.com/alaorneto/medvita-business/pull/248)
- Conciliar o recebido do convênio com o faturado ([#110](https://github.com/alaorneto/medvita-business/issues/110)) — PR [#248](https://github.com/alaorneto/medvita-business/pull/248)
- Consultar elegibilidade e pedir autorização prévia por webservice ([#111](https://github.com/alaorneto/medvita-business/issues/111)) — PR [#248](https://github.com/alaorneto/medvita-business/pull/248)
- Mostrar os indicadores de convênios ([#28](https://github.com/alaorneto/medvita-business/issues/28)) — PR [#249](https://github.com/alaorneto/medvita-business/pull/249)

### Melhorias

- Exportar o estoque para os add-ons de especialidade ([#37](https://github.com/alaorneto/medvita-business/issues/37)) — PR [#210](https://github.com/alaorneto/medvita-business/pull/210)
- Marcar como emitido por telemedicina o documento da teleconsulta ([#216](https://github.com/alaorneto/medvita-business/issues/216)) — PR [#218](https://github.com/alaorneto/medvita-business/pull/218)
- Receita Saúde e Mensagens nos padrões v6 ([#144](https://github.com/alaorneto/medvita-business/issues/144)) — PR [#220](https://github.com/alaorneto/medvita-business/pull/220)

### Correções

- Entregar o aviso de certificado vencendo na caixa de entrada ([#199](https://github.com/alaorneto/medvita-business/issues/199)) — PR [#201](https://github.com/alaorneto/medvita-business/pull/201)
- Recusar a implantação da Recepção a quem não administra, sem erro 500 ([#221](https://github.com/alaorneto/medvita-business/issues/221)) — PR [#223](https://github.com/alaorneto/medvita-business/pull/223)
- Fazer funcionar os botões dos painéis no prontuário e no portal ([#246](https://github.com/alaorneto/medvita-business/issues/246)) — PR [#247](https://github.com/alaorneto/medvita-business/pull/247)

### Documentação

- Decidir a pré-consulta respondida pelo paciente e registrar a decisão ([#171](https://github.com/alaorneto/medvita-business/issues/171)) — PR [#187](https://github.com/alaorneto/medvita-business/pull/187)
- Investigar PSPs de Pix e cartão e registrar a decisão ([#113](https://github.com/alaorneto/medvita-business/issues/113)) — PR [#190](https://github.com/alaorneto/medvita-business/pull/190)
- Investigar o emissor nacional da NFS-e e os municípios fora dele e registrar a decisão ([#10](https://github.com/alaorneto/medvita-business/issues/10)) — PR [#205](https://github.com/alaorneto/medvita-business/pull/205)
- Levantar os requisitos de gestão de equipamentos e registrar a decisão ([#151](https://github.com/alaorneto/medvita-business/issues/151)) — PR [#207](https://github.com/alaorneto/medvita-business/pull/207)
- Definir a fonte de dados dos indicadores e registrar a decisão ([#25](https://github.com/alaorneto/medvita-business/issues/25)) — PR [#215](https://github.com/alaorneto/medvita-business/pull/215)
- Escolher o provedor de vídeo da teleconsulta e registrar a decisão ([#18](https://github.com/alaorneto/medvita-business/issues/18)) — PR [#217](https://github.com/alaorneto/medvita-business/pull/217)
- Decidir sobre a gravação da teleconsulta ([#23](https://github.com/alaorneto/medvita-business/issues/23)) — PR [#217](https://github.com/alaorneto/medvita-business/pull/217)
- Investigar o credenciamento e os registros da RNDS e registrar a decisão ([#39](https://github.com/alaorneto/medvita-business/issues/39)) — PR [#244](https://github.com/alaorneto/medvita-business/pull/244)
- Decidir a base legal, o provedor e a retenção do assistente de IA ([#51](https://github.com/alaorneto/medvita-business/issues/51)) — PR [#245](https://github.com/alaorneto/medvita-business/pull/245)
- Investigar o webservice TISS das operadoras e registrar a decisão ([#225](https://github.com/alaorneto/medvita-business/issues/225)) — PR [#248](https://github.com/alaorneto/medvita-business/pull/248)

### Manutenção

- Subir o Medvita Core para a v0.22.0 ([#189](https://github.com/alaorneto/medvita-business/issues/189)) — PR [#190](https://github.com/alaorneto/medvita-business/pull/190)
- Subir o núcleo para a v0.34.1 ([#196](https://github.com/alaorneto/medvita-business/issues/196)) — PR [#195](https://github.com/alaorneto/medvita-business/pull/195)
- Subir o Medvita Core para a v0.23.0 ([#197](https://github.com/alaorneto/medvita-business/issues/197)) — PR [#201](https://github.com/alaorneto/medvita-business/pull/201)
- Atualizar as apps para o Skeleton 0.35 e o Medvita Core 0.24 ([#200](https://github.com/alaorneto/medvita-business/issues/200)) — PR [#201](https://github.com/alaorneto/medvita-business/pull/201)
- Dividir os testes do CI em partes paralelas ([#202](https://github.com/alaorneto/medvita-business/issues/202)) — PR [#201](https://github.com/alaorneto/medvita-business/pull/201)
- Enviar a semana mostrada no formulário de marcação do teste do portal ([#213](https://github.com/alaorneto/medvita-business/issues/213)) — PR [#212](https://github.com/alaorneto/medvita-business/pull/212)
- Medir as telas no orçamento de 300 ms ([#142](https://github.com/alaorneto/medvita-business/issues/142)) — PR [#222](https://github.com/alaorneto/medvita-business/pull/222)
- Fazer os testes usarem o dia da clínica, e não o do servidor ([#236](https://github.com/alaorneto/medvita-business/issues/236)) — PR [#237](https://github.com/alaorneto/medvita-business/pull/237)
- Subir as apps para o núcleo v0.41.0 e o Medvita Core v0.30.0 ([#238](https://github.com/alaorneto/medvita-business/issues/238)) — PR [#242](https://github.com/alaorneto/medvita-business/pull/242)
- Subir as apps para o núcleo v0.40.0 e o Medvita Core v0.29.0 ([#234](https://github.com/alaorneto/medvita-business/issues/234)) — PR [#242](https://github.com/alaorneto/medvita-business/pull/242)
- Dar tempo ao CI para medir todas as telas ([#250](https://github.com/alaorneto/medvita-business/issues/250)) — PR [#244](https://github.com/alaorneto/medvita-business/pull/244)
- Repartir os testes do CI em seis partes e registrar a memória ([#251](https://github.com/alaorneto/medvita-business/issues/251)) — PR [#245](https://github.com/alaorneto/medvita-business/pull/245)
- Versionar os XSD do TISS e validar com a lxml do núcleo ([#224](https://github.com/alaorneto/medvita-business/issues/224)) — PR [#248](https://github.com/alaorneto/medvita-business/pull/248)
- **deps:** bump anthropics/claude-code-action from 1.0.296 to 1.0.298 (PR [#206](https://github.com/alaorneto/medvita-business/pull/206))

## [0.3.0](https://github.com/alaorneto/medvita-business/compare/v0.2.0...v0.3.0) — 2026-12-20

### ⚠ Mudanças incompatíveis

- move to Skeleton v0.34 and Medvita Core v0.21, notify the patient on the preferred channel (PR [#186](https://github.com/alaorneto/medvita-business/pull/186)) — `!` em e20f6d9: move to Skeleton v0.34.0 and Medvita Core v0.21.0; BREAKING CHANGE em e20f6d9: the Business apps no longer install next to Skeleton; `!` em título do PR: move to Skeleton v0.34 and Medvita Core v0.21, notify the patient on the preferred channel; label `breaking-change`; As apps passam a exigir o núcleo >=0.34 e o Medvita Core >=0.21, e o banco passa a precisar do pg_trgm no public: quem está nas versões anteriores precisa atualizar antes. Traz também funcionalidades novas, sem quebrar as chamadas existentes: os avisos de outras apps pelo WhatsApp na Mensagens (tipo med_messages.notice e register_notice_sender) e o link da receita pelo canal preferido. O motivo de não envio channel_not_email de SharedLink.reason dá lugar a no_sender e send_failed.

### Funcionalidades

- Entregar pelo WhatsApp os avisos que outras apps pedem ao Medvita Core ([#184](https://github.com/alaorneto/medvita-business/issues/184)) — PR [#186](https://github.com/alaorneto/medvita-business/pull/186)
- Enviar o link da receita pelo canal preferido do paciente ([#183](https://github.com/alaorneto/medvita-business/issues/183)) — PR [#186](https://github.com/alaorneto/medvita-business/pull/186)

### Manutenção

- Subir o núcleo para a v0.34.0 e o Medvita Core para a v0.21.0 ([#182](https://github.com/alaorneto/medvita-business/issues/182)) — PR [#186](https://github.com/alaorneto/medvita-business/pull/186)

## [0.2.0](https://github.com/alaorneto/medvita-business/compare/v0.1.0...v0.2.0) — 2026-12-17

### ⚠ Mudanças incompatíveis

- **deps:** move to the core v0.27.0 and Medvita Core v0.12.0 (PR [#141](https://github.com/alaorneto/medvita-business/pull/141)) — `!` em 50aed59: bump the core to v0.22.0 and Medvita Core to v0.11.0; BREAKING CHANGE em 50aed59: the apps require the core >=0.22.0,<0.23.0 and the Medvita; `!` em 63846c2: move to the core v0.27.0 and Medvita Core v0.12.0; BREAKING CHANGE em 63846c2: the apps no longer install on the core 0.22 or the; `!` em título do PR: move to the core v0.27.0 and Medvita Core v0.12.0; label `breaking-change`; As apps passam a exigir o núcleo >=0.27 e o Medvita Core >=0.12: quem está nas versões anteriores não instala sem atualizar antes.
- **signature:** sign documents with ICP-Brasil certificates (PR [#166](https://github.com/alaorneto/medvita-business/pull/166)) — `!` em 18e4eeb: move to the core v0.29.0 and Medvita Core v0.15.0; BREAKING CHANGE em 18e4eeb: the apps no longer install on the core 0.27 or the; `!` em 9b97cec: move to the core v0.31.0 and Medvita Core v0.16.0; BREAKING CHANGE em 9b97cec: the apps no longer install on the core 0.29 or the; `!` em 2bdd5bc: move to the core v0.32.0 and Medvita Core v0.17.0; BREAKING CHANGE em 2bdd5bc: the apps no longer install on the core 0.31 or the; `!` em d8da452: move to the core v0.33.0 and Medvita Core v0.18.0; BREAKING CHANGE em d8da452: the apps no longer install on the core 0.32 or the; `!` em 17584f9: move to Medvita Core v0.19.0; BREAKING CHANGE em 17584f9: the Business apps no longer install next to Medvita; label `breaking-change`; App nova Assinatura digital e o Recibo assinado, mas as apps passam a exigir o núcleo >=0.33 e o Medvita Core >=0.19: quem está nas versões anteriores precisa atualizar antes.

### Funcionalidades

- Criar a app Mensagens sobre o canal e o consentimento de contato do core ([#87](https://github.com/alaorneto/medvita-business/issues/87)) — PR [#141](https://github.com/alaorneto/medvita-business/pull/141)
- Enviar lembretes pelas regras de cada agenda ([#88](https://github.com/alaorneto/medvita-business/issues/88)) — PR [#141](https://github.com/alaorneto/medvita-business/pull/141)
- Confirmar ou cancelar a consulta por link de uso único ([#89](https://github.com/alaorneto/medvita-business/issues/89)) — PR [#141](https://github.com/alaorneto/medvita-business/pull/141)
- Oferecer o horário cancelado à lista de espera ([#90](https://github.com/alaorneto/medvita-business/issues/90)) — PR [#141](https://github.com/alaorneto/medvita-business/pull/141)
- Enviar pesquisa de satisfação depois da consulta ([#91](https://github.com/alaorneto/medvita-business/issues/91)) — PR [#141](https://github.com/alaorneto/medvita-business/pull/141)
- Registrar a entrega de cada mensagem e o custo do mês ([#92](https://github.com/alaorneto/medvita-business/issues/92)) — PR [#141](https://github.com/alaorneto/medvita-business/pull/141)
- Avisar o paciente do retorno pedido pelo médico ([#128](https://github.com/alaorneto/medvita-business/issues/128)) — PR [#141](https://github.com/alaorneto/medvita-business/pull/141)
- Enviar campanhas segmentadas com consentimento de marketing ([#129](https://github.com/alaorneto/medvita-business/issues/129)) — PR [#164](https://github.com/alaorneto/medvita-business/pull/164)
- Criar a app Assinatura digital com o cofre de certificados ([#95](https://github.com/alaorneto/medvita-business/issues/95)) — PR [#166](https://github.com/alaorneto/medvita-business/pull/166)
- Criar a app Prescrição com a receita estruturada ([#100](https://github.com/alaorneto/medvita-business/issues/100)) — PR [#181](https://github.com/alaorneto/medvita-business/pull/181)
- Emitir receita de controle especial ([#101](https://github.com/alaorneto/medvita-business/issues/101)) — PR [#181](https://github.com/alaorneto/medvita-business/pull/181)
- Alertar alergia registrada e medicamento duplicado na prescrição ([#103](https://github.com/alaorneto/medvita-business/issues/103)) — PR [#181](https://github.com/alaorneto/medvita-business/pull/181)
- Enviar a receita ao paciente e permitir a conferência pela farmácia ([#104](https://github.com/alaorneto/medvita-business/issues/104)) — PR [#181](https://github.com/alaorneto/medvita-business/pull/181)
- Salvar prescrições favoritas e protocolos do médico ([#134](https://github.com/alaorneto/medvita-business/issues/134)) — PR [#181](https://github.com/alaorneto/medvita-business/pull/181)

### Correções

- Usar o fuso da clínica na campanha agendada fora de uma página ([#179](https://github.com/alaorneto/medvita-business/issues/179)) — PR [#180](https://github.com/alaorneto/medvita-business/pull/180)

### Documentação

- Alinhar a documentação do Medvita Business ao sistema de design v6 ([#145](https://github.com/alaorneto/medvita-business/issues/145)) — PR [#146](https://github.com/alaorneto/medvita-business/pull/146)
- Investigar provedores de WhatsApp, SMS e e-mail e registrar a decisão ([#86](https://github.com/alaorneto/medvita-business/issues/86)) — PR [#141](https://github.com/alaorneto/medvita-business/pull/141)
- Registrar laudos no Core, o rateio no Repasse e a app Equipamentos no roteiro ([#161](https://github.com/alaorneto/medvita-business/issues/161)) — PR [#162](https://github.com/alaorneto/medvita-business/pull/162)
- Investigar provedores de certificado em nuvem e a custódia do A1 e registrar a decisão ([#94](https://github.com/alaorneto/medvita-business/issues/94)) — PR [#166](https://github.com/alaorneto/medvita-business/pull/166)
- Escolher a base de medicamentos e registrar a decisão ([#102](https://github.com/alaorneto/medvita-business/issues/102)) — PR [#181](https://github.com/alaorneto/medvita-business/pull/181)

### Manutenção

- Atualizar o skill dev-workflow para a 1.3.1 (gatilho do workflow de evidências) ([#147](https://github.com/alaorneto/medvita-business/issues/147)) — PR [#148](https://github.com/alaorneto/medvita-business/pull/148)
- Subir o núcleo para a v0.27.0 e o Medvita Core para a v0.12.0 ([#140](https://github.com/alaorneto/medvita-business/issues/140)) — PR [#141](https://github.com/alaorneto/medvita-business/pull/141)
- Acelerar a suíte com retratos do banco depois de clinic e das fixtures da app ([#163](https://github.com/alaorneto/medvita-business/issues/163)) — PR [#165](https://github.com/alaorneto/medvita-business/pull/165)
- Subir o núcleo para a v0.33.0 e o Medvita Core para a v0.18.0 ([#169](https://github.com/alaorneto/medvita-business/issues/169)) — PR [#166](https://github.com/alaorneto/medvita-business/pull/166)
- Usar o cryptography do núcleo na Assinatura digital ([#167](https://github.com/alaorneto/medvita-business/issues/167)) — PR [#166](https://github.com/alaorneto/medvita-business/pull/166)
- Declarar pyHanko como dependência da Assinatura digital ([#168](https://github.com/alaorneto/medvita-business/issues/168)) — PR [#166](https://github.com/alaorneto/medvita-business/pull/166)
- Usar o qrcode do núcleo na Assinatura digital ([#178](https://github.com/alaorneto/medvita-business/issues/178)) — PR [#166](https://github.com/alaorneto/medvita-business/pull/166)

## [0.1.0](https://github.com/alaorneto/medvita-business/compare/v0.0.0...v0.1.0) — 2026-12-08

### Funcionalidades

- Criar a app Receita Saúde com o registro do recibo fiscal ([#77](https://github.com/alaorneto/medvita-business/issues/77)) — PR [#139](https://github.com/alaorneto/medvita-business/pull/139)
- Configurar a emissão do Receita Saúde por profissional ([#78](https://github.com/alaorneto/medvita-business/issues/78)) — PR [#139](https://github.com/alaorneto/medvita-business/pull/139)
- Criar o recibo fiscal pendente a cada pagamento elegível ([#79](https://github.com/alaorneto/medvita-business/issues/79)) — PR [#139](https://github.com/alaorneto/medvita-business/pull/139)
- Oferecer a emissão assistida com a lista do dia para lançar no app oficial ([#80](https://github.com/alaorneto/medvita-business/issues/80)) — PR [#139](https://github.com/alaorneto/medvita-business/pull/139)
- Gerar o lote do Carnê-Leão Web com os recibos pendentes ([#81](https://github.com/alaorneto/medvita-business/issues/81)) — PR [#139](https://github.com/alaorneto/medvita-business/pull/139)
- Cancelar o recibo fiscal quando o pagamento é estornado ([#82](https://github.com/alaorneto/medvita-business/issues/82)) — PR [#139](https://github.com/alaorneto/medvita-business/pull/139)
- Mostrar o relatório mensal do Receita Saúde por profissional ([#83](https://github.com/alaorneto/medvita-business/issues/83)) — PR [#139](https://github.com/alaorneto/medvita-business/pull/139)
- Vetar a anonimização de paciente com recibo fiscal no prazo fiscal ([#84](https://github.com/alaorneto/medvita-business/issues/84)) — PR [#139](https://github.com/alaorneto/medvita-business/pull/139)

### Documentação

- Acrescentar as apps vindas do Pro e chamar o core de Medvita Core ([#65](https://github.com/alaorneto/medvita-business/issues/65)) — PR [#66](https://github.com/alaorneto/medvita-business/pull/66)
- Trazer para o Business as apps e o planejamento do Medvita Pro ([#74](https://github.com/alaorneto/medvita-business/issues/74)) — PR [#118](https://github.com/alaorneto/medvita-business/pull/118)
- Escrever o roteiro do Business e atualizar as apps planejadas ([#135](https://github.com/alaorneto/medvita-business/issues/135)) — PR [#138](https://github.com/alaorneto/medvita-business/pull/138)
- Documentar pontos de extensão e conformidade do pacote ([#8](https://github.com/alaorneto/medvita-business/issues/8)) — PR [#138](https://github.com/alaorneto/medvita-business/pull/138)
- Investigar o canal de emissão do Receita Saúde e registrar a decisão ([#76](https://github.com/alaorneto/medvita-business/issues/76)) — PR [#139](https://github.com/alaorneto/medvita-business/pull/139)

### Manutenção

- Subir o núcleo para a v0.5.0 ([#67](https://github.com/alaorneto/medvita-business/issues/67)) — PR [#69](https://github.com/alaorneto/medvita-business/pull/69), PR [#71](https://github.com/alaorneto/medvita-business/pull/71)
- Subir o núcleo para a v0.6.0 ([#70](https://github.com/alaorneto/medvita-business/issues/70)) — PR [#71](https://github.com/alaorneto/medvita-business/pull/71)
- Montar o harness de testes com o núcleo e o Medvita Core instalados ([#5](https://github.com/alaorneto/medvita-business/issues/5)) — PR [#138](https://github.com/alaorneto/medvita-business/pull/138)
- Rodar os testes no CI com PostgreSQL e as apps de baixo instaladas ([#6](https://github.com/alaorneto/medvita-business/issues/6)) — PR [#138](https://github.com/alaorneto/medvita-business/pull/138)
- Conferir e ensaiar os pacotes .skapp no CI ([#7](https://github.com/alaorneto/medvita-business/issues/7)) — PR [#138](https://github.com/alaorneto/medvita-business/pull/138)
- **deps:** Bump anthropics/claude-code-action from 1.0.281 to 1.0.284 (PR [#2](https://github.com/alaorneto/medvita-business/pull/2))
- **deps:** Bump anthropics/claude-code-action from 1.0.284 to 1.0.294 (PR [#73](https://github.com/alaorneto/medvita-business/pull/73))

# Changelog

Todas as mudanças publicadas deste projeto. Este arquivo é escrito pela automação de release; não edite as seções de versão à mão.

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

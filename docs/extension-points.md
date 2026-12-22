# Pontos de extensão

Guia de quem escreve uma app daqui ou um add-on de especialidade por cima do Medvita Business: por onde as apps daqui se plugam no Medvita Core, o que toda app nova precisa ter e o que cada app planejada vai oferecer a quem vem por cima.

Os mecanismos (API de serviços, eventos de domínio, encaixes de interface, registries de regra, perfis de acesso, configurações, trilha de leitura e selo) são os do Medvita Core e não se repetem aqui: a referência é o [`docs/extension-points.md` do Medvita Core](https://github.com/alaorneto/medvita-core/blob/v0.24.0/docs/extension-points.md), na tag `MEDVITA_CORE_REF` do CI. As regras gerais (importar só o `service_api` de outra app, dados pessoais e de saúde fora de URL, log e evento) estão no [`AGENTS.md`](../AGENTS.md).

## Como as apps daqui se relacionam

- Uma app daqui depende das apps do Medvita Core e das outras apps daqui só no sentido de [arquitetura](architecture.md#apps-planejadas), declarado em `dependencies` do manifesto.
- Ela chama outra app só pelo `service_api` dela. O sentido contrário (a Assinatura digital avisar a Prescrição que a receita foi assinada, por exemplo) vai por evento de domínio do núcleo ou por um registry exportado no `service_api` de quem é chamado.
- Dependência opcional (o Pagamento online para o Portal, por exemplo) é usada só por registry, evento ou encaixe, nunca por import obrigatório: a app funciona sem a outra ativa.
- Quando falta um ponto de extensão no Medvita Core, abre-se uma issue lá; nunca se lê modelo de outra app.

A app de referência [`tests/apps/med_business_example/`](../tests/apps/med_business_example/) mostra o mínimo: depende de Pacientes pelo manifesto, chama `PatientService` pelo `service_api` e roda nos testes com as quatro apps do Medvita Core ativas, sem nunca ser empacotada para publicação.

## Checklist de uma app nova

Cada item vale "quando couber": a `docs/spec.md` da app diz quais se aplicam e por quê, e o epic dela tem uma issue para cada um que se aplica.

| Item | Mecanismo | Cabe quando |
|---|---|---|
| Perfis de acesso | `runtime.access_profile_contributions` no manifesto (permissões das próprias tabelas aos perfis da suíte, pelo `id`) e, se preciso, `runtime.access_profiles` com perfis próprios `med_<nome>.<perfil>` | A app tem contêineres próprios. Conteúdo clínico só vai para Profissional de saúde, Médico ou perfil próprio, nunca para Recepção, Financeiro ou Administrador da clínica |
| Passo de configuração | `register_setup_step(SetupStep(...))` de `med_patients` | A app precisa de cadastro antes do primeiro uso (cadastro fiscal, certificado, provedor de mensagem). `order` entre os da suíte, `is_done(actor=...)` pelo serviço da app |
| Tela de administração | Uma tela em `runtime.administration.screens` (`scope: "organization"`, `kind: "custom"`, `url_name` = `med_<nome>:settings`), abas em `settings/…` | A app tem configuração da organização. Credencial de provedor nunca aparece de volta na tela depois de gravada |
| Finalidade de consentimento | `register_consent_purpose(ConsentPurpose(...))` de `med_patients` | O tratamento tem como base o consentimento (marketing, gravação, contato fora do lembrete). Contato de lembrete usa a finalidade `med_patients.contact` do Core |
| Trava de retenção | `register_retention_guard(code, guard)` de `med_patients` | A app guarda registro que tem prazo legal (fiscal, prontuário, TISS) e impede anonimizar o paciente antes dele. O prazo está em [conformidade](compliance.md) |
| Dados do titular | `register_patient_data_provider(code, provider)` de `med_patients` | A app guarda dado pessoal do paciente que o relatório do titular precisa mostrar |
| Leitura na trilha | `RecordsService().record_read(...)` de `med_records` | A app mostra conteúdo clínico próprio (receita, transcrição, guia com CID) |
| Origem de conta | `register_charge_origin` ou `register_bill_origin` de `med_finance` | A app cria contas a receber (pacote, convênio) ou a pagar (repasse) |
| Encaixes | `SlotContribution` nos encaixes das telas do Core, provada com `assert_slot_contract`. Na **v6** (`E2`), o painel de extensão é um cartão com o nome do aplicativo e uma ação secundária, **sem marcador "Business" nem selo de suíte** ("para quem usa, é tudo Medvita") | A app põe painel, aba ou ação nas telas do paciente, da agenda, do prontuário ou do caixa |
| Consumidores de evento | `register_consumer(...)` no `ready()`, idempotente pelo `sysid` | A app reage ao que acontece em outra app; o consumidor roda sem ator e registra o pendente, que uma ação de quem lê completa |
| Integração externa | Interface de backend da app, dublê nos testes, job do núcleo com idempotência e nova tentativa | A app fala com governo, operadora, provedor ou PSP; antes, uma issue de investigação que termina num ADR (`AGENTS.md`) |
| Conformidade | Linha da app em [`docs/compliance.md`](compliance.md) | Sempre |

## O que as apps daqui vão oferecer

O contrato de cada superfície se fecha na `docs/spec.md` e na `docs/service-api.md` da app, no epic dela; a tabela abaixo é o plano, para quem escreve por cima saber onde se plugar. Nome de evento, registry e encaixe é contrato público: renomear exige depreciação e versão *major*.

| App | Para quem vem por cima | Epic |
|---|---|---|
| Receita Saúde (`med_health_receipt`) | Situação do recibo fiscal de um pagamento, pelo serviço; trava de retenção pelo prazo fiscal | #75 |
| Mensagens (`med_messages`) | Envio por finalidade e modelo, com o canal e o consentimento do Core. O provedor do WhatsApp atende aos avisos pedidos por `send_notice` (`register_notice_sender`, #184). As apps podem usar `register_link_message` e `MessagesService.send_link` para enviar links com o modelo da clínica (#176). Eventos de entrega e as mensagens recebidas, na caixa de conversas (`InboxService`, #125–#127), que reconhece o paciente por `recognize_phone` e marca pelo `book_by_patient` da agenda | #85, #120, #170 |
| Assinatura digital (`med_signature`) | Assinatura ICP-Brasil de um documento selado (`seal_digest`), pelo serviço, com o certificado do profissional no cofre da app; evento de documento assinado; página pública de verificação | #93 |
| Prescrição (`med_prescription`) | Receita estruturada emitida como documento do prontuário (`kind` `med_prescription.prescription`, publicado pelo `med_records.document_issued` do Core); busca no catálogo da Anvisa pelo serviço; envio ao paciente por link público do núcleo e pelo `send_notice` do Medvita Core, no canal preferido (#104, #183) | #99 |
| Pagamento online (`med_online_payments`) | Link de pagamento de uma conta do Financeiro, pelo serviço e pelo painel `med_finance.charge_panels`; o pagamento confirmado entra no Financeiro por `register_online_payment` (Medvita Core 0.22), que publica `payment_registered` | #112 |
| Portal do paciente (`med_portal`) | Identidade do paciente externo: o convite pelo e-mail do cadastro, a admissão do núcleo (`register_external_admission`) e os pacientes da pessoa pelo `register_portal_patients` do Core, que `PatientService.portal_patients` devolve a qualquer app do portal; painel `med_portal.access_panel` na página do paciente (#45). Depois, encaixes no portal para outras apps (teleconsulta, renovação de receita, termos, pagamento, pré-consultas pendentes) | #44 |
| Pré-consulta (`med_intake`) | Evento `med_intake.form_answered` (pedido, consulta e paciente pelo `sysid`; nunca resposta nem nome do formulário); pedidos pendentes de um paciente pelo serviço, para o Portal; ação e painel na consulta, ação no rascunho do atendimento, aviso e aba na página do paciente pelos encaixes do Core | #170 |
| NFS-e (`med_nfse`) | Situação da nota de um pagamento, pelo serviço; trava de retenção pelo prazo fiscal | #9 |
| Equipamentos (`med_equipment`) | Equipamentos em uso no atendimento pelo `register_consumable_provider` do Core; eventos `med_equipment.equipment_used` (equipamento, atendimento, profissional, sem paciente) e `med_equipment.cost_recorded` (equipamento, origem da conta, categoria, valor); contas a pagar pelo `register_bill_origin` do Core; quadro de manutenções vencidas no painel | #150 |
| Repasse e rateio (`med_payout`) | Demonstrativo do profissional em PDF pelos documentos do núcleo; contas a pagar pelo `register_bill_origin` do Core; consome `med_finance.payment_registered` e `payment_reversed`, e os eventos da app Equipamentos por `*`, sem importá-la, para o rateio por equipamento; painel da divisão na conta (`med_finance.charge_panels`) | #54 |
| Convênios (`med_insurance`) | A guia de uma consulta (operadora, plano, procedimento e valor) por `InsuranceService.appointment_guide`; as carteirinhas do paciente com a operadora de cada uma por `patient_cards`; os procedimentos da tabela TUSS global por `procedures`; contas a receber de convênio com a origem `med_insurance`; painel `med_insurance.cards` no Resumo do paciente; consome `med_scheduling.appointment_completed` e `med_finance.payment_reversed`. Publica `med_insurance.guide_issued` e `med_insurance.guide_reconciled` (registro: a guia; payload: `operator`, `operator_name`, `performed_on`, `kind`, `status`, `amount`, `received_amount`, `glossed_amount`, o estado depois da mudança e sem dado pessoal), para os Indicadores. Não oferece registries | #105 |
| Pacotes (`med_packages`) | Saldo de sessões do paciente, pelo serviço e por encaixe na página do paciente | #60 |
| Telemedicina (`med_telehealth`) | Consumidores dos eventos de consulta da Agenda; ações da consulta "Entrar na teleconsulta" e "Sala da teleconsulta"; quadro da página inicial do portal (`med_portal.home_panels`); tipo de seção `med_telehealth.teleconsultation`; nota de documento `med_telehealth.issued_remotely` (a linha "emitido por telemedicina", #216); finalidade de consentimento `med_telehealth.teleconsultation`; passo `med_telehealth.rooms` do assistente. Não publica eventos nem oferece registries | #17 |
| Recepção (`med_reception`) | Ação de chamada no encaixe `med_scheduling.appointment_actions`; painel por sala sem dado pessoal | #119 |
| Indicadores (`med_insights`) | Consumidores dos eventos de consulta da Agenda, sem o paciente; relatórios do Financeiro lidos como o ator; passo `med_insights.board` do assistente. Sem registry de indicadores: o ADR da fonte (#25) não o pediu | #24 |
| Estoque (`med_inventory`) | Itens consumíveis pelo `register_consumable_provider` do Core; exportação para add-ons de especialidade | #31 |
| Interoperabilidade (`med_interop`) | Aba "Vacinas" da página do paciente (`med_patients.tabs`, `med_interop.vaccines_tab`), com a leitura de cada dose na trilha do prontuário (`record_read`); seção do relatório do titular (`register_patient_data_provider`, `med_interop.vaccines`); passo `med_interop.book` do assistente; situação `med_interop.record` (`register_status`); job `med_interop.send` (sistema) com o A1 pela `A1_APPS` da Assinatura digital. Exportação FHIR R4 do prontuário (`InteropService.export_chart`), lida pelo `RecordsService` como o ator e registrada na trilha (`record_read(action="export")`). Webhook de entrada `med_interop.lab_results` (`register_inbound_webhook`) com o job `med_interop.receive_lab_result`, consumidor de `med_records.lab_order_issued`, `PatientService.recognize_patient` no job, e o lançamento pelo `RecordsService` como a pessoa (`attach_to_chart`, `draft_lab_results`, `set_lab_result`, `confirm_lab_results`); situações `med_interop.received` e `med_interop.lab_source`; tela Configurações › Laboratórios. Não publica eventos nem oferece registries | #38, #40, #41, #42 |
| Assistente (`med_assistant`) | Ações do rascunho do atendimento "Gravar a consulta" e "Resumir o histórico" (`med_records.encounter_draft_actions`); tipo de seção `med_assistant.ai_support` (a linha do apoio da IA); finalidade de consentimento `med_assistant.recording`; passo `med_assistant.terms` do assistente; medidores `med_assistant.recordings` e `med_assistant.summaries`. Não publica eventos nem oferece registries | #50 |

Toda superfície nova de uma app daqui entra nesta tabela no PR que a cria. O `service_api.py`, o manifesto e as migrations de cada app já são superfícies públicas em `[[versioning.public_surfaces]]` de `.github/dev-workflow.toml`: remover um deles pede versão *major* (*minor* em 0.x).

### Mensagens opcionais

A integração da Pré-consulta usa o catálogo público `service_registry()` e a declaração `link_messages` da classe de serviço. O catálogo resolve as classes depois da inicialização. Somente com Mensagens ativa a Pré-consulta pede o envio. O contrato dos tipos, dos modelos e das tentativas fica em `med_messages/docs/service-api.md`.

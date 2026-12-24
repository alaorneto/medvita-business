# Medvita Business

[![CI](https://github.com/alaorneto/medvita-business/actions/workflows/ci.yml/badge.svg)](https://github.com/alaorneto/medvita-business/actions/workflows/ci.yml)

Medvita Business é o pacote da suíte Medvita que reúne tudo o que vai além do [Medvita Core](https://github.com/alaorneto/medvita-core): documentos fiscais e clínicos com validade legal, comunicação com o paciente, convênios, pagamento online e o que é de clínica (pessoa jurídica). Ele roda sobre o [Skeleton](https://github.com/alaorneto/skeleton) e se instala por cima do Medvita Core; as apps formam uma suíte assinada, instalada num plano só, em que o operador escolhe as que quer, e cada organização liga as que usa.

## Apps planejadas

Receita Saúde, Mensagens, Assinatura digital, Prescrição, Pré-consulta, Pagamento online, Portal do paciente (a entrada por convite, #45), NFS-e, Equipamentos, Repasse e rateio, Convênios (operadoras, tabelas TUSS, guias, lote XML TISS, demonstrativo e glosas, recebimento e conciliação, elegibilidade e autorização prévia pelo webservice, #106 a #111 e #241), Pacotes, Estoque, Recepção, Indicadores, Telemedicina, Assistente e Interoperabilidade (o envio das vacinas aplicadas à RNDS, #40; a exportação do prontuário em FHIR, #41; os resultados de exame recebidos dos laboratórios, #42) já existem; as demais nascem no epic de cada uma (veja as issues `epic`). A tabela segue a ordem do roteiro em `docs/roadmap.md`: fase 1 (consultório) até Portal do paciente, fase 2 (clínica) até Indicadores, fase 3 (ampliação) no fim.

| Pacote e label | `app_id` | Nome exibido | Para quê |
|---|---|---|---|
| `med_health_receipt` | `io.medvita.health_receipt` | Receita Saúde | Recibo do Receita Saúde emitido para cada consulta paga por pessoa física |
| `med_messages` | `io.medvita.messages` | Mensagens | Lembrete, confirmação, aviso de retorno, campanhas e caixa de entrada por WhatsApp, SMS e e-mail |
| `med_intake` | `io.medvita.intake` | Pré-consulta | Formulário por link, revisão do cadastro pela recepção e importação no rascunho pelo profissional |
| `med_signature` | `io.medvita.signature` | Assinatura digital | Cofre de certificados e assinatura ICP-Brasil sobre o selo dos registros |
| `med_prescription` | `io.medvita.prescription` | Prescrição | Receita eletrônica, inclusive de controle especial, com favoritos e protocolos |
| `med_online_payments` | `io.medvita.online_payments` | Pagamento online | Link de Pix e cartão, TEF, conciliação bancária e régua de cobrança |
| `med_portal` | `io.medvita.portal` | Portal do paciente | Agendamento online, pedidos de pré-consulta pendentes, documentos, recibos, renovação de receita e termos |
| `med_nfse` | `io.medvita.nfse` | NFS-e | Nota fiscal de serviço eletrônica no padrão nacional |
| `med_equipment` | `io.medvita.equipment` | Equipamentos | Inventário, manutenção e calibração dos aparelhos (RDC 509/2021), ordens de serviço, uso e custo |
| `med_payout` | `io.medvita.payout` | Repasse e rateio | Repasse da receita e rateio das despesas entre os profissionais, por regra, com fechamento selado, demonstrativo e conta a pagar do saldo |
| `med_insurance` | `io.medvita.insurance` | Convênios | Operadoras pelo registro ANS, tabelas de preço TUSS, guias de consulta e SP/SADT das consultas realizadas com a conta no Financeiro lotes XML TISS 04.03.00 validados pelo XSD oficial, demonstrativos, glosas e recursos, recebimento e conciliação com as operadoras e elegibilidade da carteirinha e autorização prévia pelo webservice TISS |
| `med_packages` | `io.medvita.packages` | Pacotes | Pacotes de sessões pré-pagos usados pela consulta realizada, planos recorrentes com a conta de cada ciclo e orçamentos convertidos em conta |
| `med_telehealth` | `io.medvita.telehealth` | Telemedicina | Teleconsulta conforme a Resolução CFM 2.314/2022: sala de vídeo por consulta no servidor Jitsi da plataforma, termo antes de cada chamada, registro no prontuário, envio dos documentos e entrada pelo portal |
| `med_reception` | `io.medvita.reception` | Recepção | Painel de chamada, check-in por link ou QR code e totem |
| `med_insights` | `io.medvita.insights` | Indicadores | Faltas, cancelamentos, antecedência e ocupação por agenda, faturado, recebido e atraso, metas por profissional e exportação em CSV |
| `med_inventory` | `io.medvita.inventory` | Estoque | Materiais, medicamentos e vacinas por local e lote, com a conta a pagar da compra, a baixa pelo atendimento, alertas de mínimo e validade e inventário |
| `med_interop` | `io.medvita.interop` | Interoperabilidade | RNDS, exportação FHIR e resultados de laboratório |
| `med_assistant` | `io.medvita.assistant` | Assistente | Assistente de IA opcional (ADR 1): a consulta gravada com o consentimento do paciente vira rascunho da anamnese e do exame físico, que o médico revisa e salva, e o resumo do histórico pedido pelo médico; Amazon Transcribe e Claude no Amazon Bedrock pela plataforma |

O núcleo e as apps do Medvita Core não são copiados para cá: entram no ambiente como dependências instaladas.

## Como desenvolver

As regras para agentes e desenvolvedores estão no `AGENTS.md`; a arquitetura em `docs/architecture.md`; as fases de entrega em `docs/roadmap.md`. O ambiente, os testes e o que o CI roda estão em `docs/development.md`; por onde uma app se pluga e o checklist de toda app nova, em `docs/extension-points.md`; a base legal e a retenção de cada app, em `docs/compliance.md`; como os pacotes são publicados, em `docs/releasing.md`.

## Licença

Software proprietário da Katuá Tech. Todos os direitos reservados; veja `LICENSE`.

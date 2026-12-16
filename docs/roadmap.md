# Roteiro

O que o Medvita Business entrega, em que ordem e por quê. O plano vive nas issues: cada fase é um conjunto de epics, filhos do epic #3, e cada epic tem um PR próprio. Este arquivo explica a ordem; o estado de cada item está no GitHub.

## Público

Consultório (profissional pessoa física) e clínica pequena ou média (pessoa jurídica). Rede com várias unidades fica para depois: o Medvita Core tem uma só Practice por organização e não tem unidades.

## Princípios

- **O que o Core já faz não se refaz.** Lista de espera, retornos, fila e chegada, pedidos e resultados de exame, laudos de exame (alaorneto/medvita-core#356), recursos de agenda (sala ou equipamento), contas a pagar, DRE, consentimento e canal de contato do paciente e convênio no paciente são do Core. As apps daqui usam essas funções pelo `service_api`, pelos eventos e pelos registries. Se faltar um ponto de extensão, abre-se uma issue no Medvita Core antes.
- **O consultório primeiro.** A fase 1 resolve o que todo profissional quer além do Core: recibo fiscal, falta à consulta, receita assinada, pagamento e agendamento online.
- **Integração externa começa por ADR.** Cada epic com serviço externo tem uma issue de investigação que decide canal, credencial, custo e limites antes do código.

## Fases

Cada fase começa quando a anterior está na `main`. Ela termina quando as apps dela instalam juntas num ambiente de ensaio, sobre o Medvita Core da versão fixada no CI, com os pacotes `.skapp` conferidos no CI (#7).

### Fase 0: fundação

| Epic | Entrega | Depende de |
|---|---|---|
| #4 | Harness de testes, CI com PostgreSQL e o Medvita Core instalado, ensaio dos `.skapp`, pontos de extensão e conformidade | — |

### Fase 1: consultório

| Epic | App | Entrega | Depende de |
|---|---|---|---|
| #75 | Receita Saúde | Recibo do Receita Saúde a cada pagamento de pessoa física, emissão assistida ou automática | #4 |
| #85 | Mensagens | Lembrete, confirmação por link, oferta à lista de espera do Core, pesquisa de satisfação, aviso de retorno e campanhas com consentimento de marketing | #4 |
| #93 | Assinatura digital | Cofre de certificados, PAdES sobre o PDF do atendimento e do documento, página de verificação | #4 |
| #99 | Prescrição | Receita estruturada e de controle especial, alertas, envio ao paciente, favoritos e protocolos | #93 |
| #112 | Pagamento online | Link de Pix e cartão, TEF, conciliação bancária, taxas do adquirente e régua de cobrança | #4 |
| #44 | Portal do paciente | Agendamento online, pré-consultas pendentes, documentos e recibos, pagamento antecipado, renovação de receita, termos assinados pelo paciente | #4 |
| #170 | Pré-consulta | Formulários da clínica respondidos pelo paciente por link, com a data de nascimento; revisão do cadastro pela recepção e importação no rascunho do atendimento; envio automático pela Mensagens | #85 |

### Fase 2: clínica

| Epic | App | Entrega | Depende de |
|---|---|---|---|
| #9 | NFS-e | NFS-e no leiaute nacional para o emitente CNPJ, cancelamento, IBS e CBS, relatório para a contabilidade | #93 |
| #150 | Equipamentos | Cadastro e ciclo de vida, manutenção preventiva e calibração com alertas, ordens de serviço, uso no atendimento, custos no financeiro do Core, inventário | #4 |
| #54 | Repasse e rateio | Partilha de receitas e despesas entre profissionais por procedimento, categoria de despesa e equipamento; fechamento com saldo líquido, conta a pagar no financeiro do Core, demonstrativo | #4; #150 para o rateio por equipamento |
| #105 | Convênios | Operadoras e TUSS sobre o convênio do paciente do Core, guias, lote XML TISS, glosas, conciliação e elegibilidade | #4 |
| #60 | Pacotes | Pacote de sessões, plano recorrente, orçamento convertido em conta | #4 |
| #17 | Telemedicina | Sala da teleconsulta, consentimento, registro no prontuário, receita e atestado assinados, entrada pelo portal | #99 |
| #119 | Recepção | Painel de chamada por sala, chamada pela fila, check-in por link ou QR code, totem | #4 |
| #120 | Mensagens (central) | Caixa de entrada da recepção, respostas prontas e atribuição, marcação pela conversa | #85 |
| #24 | Indicadores | Agenda, financeiro e convênios por profissional, agenda e período, CSV e metas | #4 |

### Fase 3: ampliação

| Epic | App | Entrega | Depende de |
|---|---|---|---|
| #31 | Estoque | Itens, locais e lotes, entradas, baixa pelo consumo do atendimento, alertas e inventário | #4 |
| #38 | Interoperabilidade | Envio à RNDS, exportação FHIR, resultados de laboratório nos pedidos de exame do Core | #93 |
| #50 | Assistente | Transcrição e rascunho do atendimento, resumo do histórico; opcional, depois da decisão de LGPD | #4 |

## Dependências no Medvita Core

Os pontos de extensão pedidos no epic alaorneto/medvita-core#95 já estão no Core: painéis na conta e no recibo, dados fiscais do pagamento, modalidade da consulta, horários livres e marcação por ator externo, painéis no atendimento e no documento, e itens consumidos no atendimento. Alguns itens podem pedir um ponto novo, e cada issue diz como conferir antes de começar:

- convênio e carteirinha do paciente expostos no `service_api` (#106);
- chegada registrada por ator externo (#123);
- bloqueio de um recurso de agenda (sala ou equipamento) durante a manutenção (#154) e o vínculo entre atendimento e conta para o rateio por equipamento (#159).

A emissão de laudos de exame é um epic do Core (alaorneto/medvita-core#356); a assinatura ICP do laudo, daqui (#160), espera a emissão de lá.

## Fora das fases

- **Rede multiunidade:** a transferência do paciente entre unidades (#43), e o recorte dos indicadores em unidades voltam quando o Medvita Core tiver unidades.

## Revisões

- 2026-11-22: plano aceito.
- 2026-11-23: repasse, pacotes, portal do paciente e assistente de IA vieram do Medvita Pro.
- 2026-12-08: o Medvita Pro deixa de ser pacote e o resto do plano dele vem para cá (#74). O plano foi revisto para consultório e clínica, entraram a recepção (#119) e a central de mensagens (#120), e a app Lembretes passou a ser Mensagens (#135).
- 2026-12-14: a emissão de laudos fica no Medvita Core (alaorneto/medvita-core#356); o Repasse (#54) passa a repartir receitas e despesas entre profissionais por procedimento, categoria de despesa e equipamento; entra a app Equipamentos (#150) na fase 2, antes do Repasse (#161).
- 2026-12-16: a pré-consulta sai do Portal e vira a app Pré-consulta (#170) na fase 1, depois da Mensagens: o paciente responde por link, sem conta, e o Portal só lista os pedidos pendentes (#47) (#171).

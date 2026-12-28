# Interoperabilidade

A entrada Interoperabilidade fica no grupo **Apoio** do menu lateral.

O envio à RNDS de cada dose de vacina aplicada na clínica: o RIA-R, um `Bundle` FHIR R4 do tipo `document` com uma `Composition` e uma `Immunization`. As decisões de canal estão em [adr.md](adr.md) (ADR 1); o contrato do serviço em [service-api.md](service-api.md).

## Contract

**Dependências.** Pacientes (o CPF e o CNS do paciente, o fuso da clínica, a aba e os registries), Prontuário (o prontuário e a trilha de leitura), Agenda médica (o profissional que aplicou e o CNS dele, a UF do consultório) e Assinatura digital (o A1 da clínica). Todas pelo `service_api`.

**Tabelas.**

- `InteropBook`: contêiner, um por organização.
- `RndsSettings`: o estabelecimento na RNDS, um por livro.
- `Vaccine`: as vacinas que a clínica aplica, com o código do imunobiológico (`BRImunobiologico`) e o do fabricante (`BRFabricantePNI`).
- `VaccineRecord`: a dose aplicada, ligada ao paciente, ao prontuário e ao profissional, com a situação do envio.
- `LabSource`: um laboratório que envia resultados, com o identificador público e o segredo cifrado (#42).
- `LabOrderIndex`: os pedidos de exame emitidos no Prontuário (código, prontuário e paciente), do evento `lab_order_issued`.
- `ReceivedResult`: o resultado recebido de um laboratório, até ser lançado, descartado ou expirar.
- Todas derivam do livro.

**Acesso.**

- **Livro.** O passo "Interoperabilidade" do assistente de configuração cria o livro e dá leitura e alteração aos grupos escolhidos; vêm marcados os dos perfis Médico e Profissional de saúde, que o manifesto alcança pela tabela do livro. A recepção e o financeiro não o alcançam.
- **Ler uma dose.** Pede o livro e ler o arquivo do prontuário da dose; cada dose mostrada vai para a trilha de leitura do prontuário.
- **Registrar, enviar de novo ou corrigir.** Pede alteração no livro e escrever o arquivo do prontuário (aberto no primeiro uso).
- **Configuração da RNDS.** Pede alteração no livro e a administração da organização (`access.manage`). A tela fica em Configurações › Medvita › Prontuário › Interoperabilidade, só do administrador.

**Configuração.**

- CNES (7 dígitos), identificador do solicitante (o número que o Portal de Serviços do DATASUS dá ao pedido aprovado), ambiente, UF (vem do consultório) e o A1 ativo do cofre, por referência.
- **Produção:** os serviços de produção da RNDS são um host por UF, `{uf}-ehr-services.saude.gov.br`, todos declarados no manifesto com os dois da homologação e o de autenticação. A UF é obrigatória na produção, porque escolhe o host. A RNDS só libera o estabelecimento depois de aprovar os testes da homologação; antes disso ela recusa as doses, e o motivo aparece na dose.

**A dose.**

- O profissional registra na aba "Vacinas" do paciente: a vacina, quem aplicou, a hora (nunca no futuro), o lote, a validade, a dose (`BRDose`), a via (`BRViaAdministracao`), o local (`BRLocalAplicacao`), a estratégia (`BREstrategiaVacinacao`, padrão 1, rotina), o grupo de atendimento (`BRGrupoAtendimento`, padrão 000210, população geral) e a condição maternal (`BRCondicaoMaternal`, padrão 1, nenhuma). Na BCG (código 15), se a pessoa é contato de hanseníase.
- No registro e em cada "Enviar de novo", o serviço lê, como o ator, o CPF (preferido) ou o CNS do paciente, o CNS do profissional e os códigos da vacina, e os guarda na dose para o job.
- Faltando a configuração, o A1, um documento do paciente, o CNS do profissional ou os códigos, a dose fica "A enviar" com o que falta, nenhum job é criado e a página diz o quê.
- Completa, a dose vai para "Enviando" e um job de sistema (`med_interop.send`, idempotente pelo `sysid` e pela tentativa) a envia.

**O envio.**

- O job pede o token (`GET /api/token` com o A1 no TLS mútuo) e envia o `Bundle` (`POST /api/fhir/r4/Bundle`, com `X-Authorization-Server: Bearer` e `Authorization: <CNS do profissional>`). O `identifier.value` do `Bundle` é o `sysid` da dose.
- **Aceito (200/201):** "Enviado", com o id da RNDS (o último segmento de `Location`); a dose é selada.
- **401:** um token novo e uma segunda tentativa; outro 401, nova tentativa do job mais tarde.
- **Rede, 5xx ou resposta cortada:** nova tentativa do job (10 tentativas com espera crescente a partir de 2 minutos, dentro das 24 h da Portaria).
- **`EHR-ERR866` (documento já recebido):** numa dose original, conta como enviada, sem o id que a RNDS não devolveu, com o código guardado; numa correção, é recusa. As duas leituras são conferidas na homologação (ADR 1).
- **Outra recusa (4xx):** "Recusado", com o código (`EHR-ERRxxx`, `practitioner_unknown` ou `http_<status>`), sem nova tentativa; a página explica o código em texto fixo. Resolvida a causa, "Enviar de novo" põe a dose de volta na fila.
- Uma dose presa em "Enviando" por mais de 24 h (as tentativas acabaram) também pode ser enviada de novo.

**Correção.** Só de uma dose enviada com o id da RNDS: um registro novo do mesmo paciente e prontuário, com o mesmo `identifier.value` e `relatesTo replaces` para `Composition/<id da RNDS>`. Quando a correção é aceita, a dose corrigida fica "Substituído". Uma correção por vez (restrição do banco).

**Exportação em FHIR (#41, ADR 2).**

- Na aba "Vacinas" do paciente, quem lê o livro e o prontuário exporta cada prontuário que lê (um por arquivo) num `Bundle` FHIR R4 (4.0.1) do tipo `collection`, com recursos base e sem perfil brasileiro.
- Vão: Patient, Practitioner, Encounter (atendimentos assinados, com as seções como narrativa), Condition (CID-10 das hipóteses diagnósticas), AllergyIntolerance, MedicationStatement, Observation (resultados confirmados, com LOINC quando o marcador tem), DocumentReference (documentos emitidos, com o texto) e Immunization (as doses desta app). Rascunhos nunca vão; o PDF fica fora.
- Tudo é lido pelos serviços do Medvita Core como o ator: um arquivo que ele não lê não aparece, e quem não lê o prontuário recebe 404, sem linha na trilha.
- É um POST que gera o arquivo na requisição e o entrega como download (`application/fhir+json`, sem cache); nada é guardado. O nome é `prontuario-fhir-<sysid do prontuário>.json`, sem dado pessoal.
- A exportação vai para a trilha do prontuário (`export`, `med_interop.fhir_export`).
- **Validação.** Em 22/12/2026, o validador oficial do HL7 (`validator_cli` 7.0.10, FHIR 4.0.1, sem servidor de terminologia) não achou erro em quatro exportações com dados fictícios: a do serviço, a do mapeamento completo, a de variações dos campos e a mínima. Os avisos são recomendações (narrativa em cada recurso, código no tipo do identificador) e códigos que ele não consulta sem servidor. A conferência é manual, porque pede Java. Nada é enviado a um validador público. No CI, `tests/r4.py` confere a estrutura base do R4: elementos obrigatórios, conjuntos de valores obrigatórios dos elementos codificados usados, as invariantes `ait-1` e `obs-3`, a narrativa XHTML e que toda referência resolve dentro do `Bundle`.

**Resultados de exame recebidos (#42, ADR 3).**

- **Laboratórios.** Em Configurações › Medvita › Prontuário › Laboratórios, a administração (alteração no livro e `access.manage`) cadastra cada laboratório: a app gera o identificador e o segredo e mostra o segredo uma vez. Gerar novo segredo invalida o anterior na hora; desligar recusa os envios.
- **Entrada.** O laboratório chama o webhook de entrada do núcleo (abaixo). O job guarda o resultado e casa o paciente pelo CPF e pela data de nascimento e o pedido pelo código. Nada vai ao prontuário sem uma pessoa.
- **Fila "Resultados recebidos".** Aba da Interoperabilidade. Um resultado casado aparece a quem lê o prontuário do pedido (ou um prontuário do paciente); um de paciente não reconhecido, só a quem escreve o livro, que o vincula ao paciente pelo código do cadastro. Fica "Revisar" o que não é certo: paciente não reconhecido, pedido desconhecido ou de outro paciente.
- **Conferir e lançar.** A página mostra o que o laboratório enviou, o PDF e, para cada valor, o marcador do arquivo com o mesmo LOINC e a mesma unidade; um LOINC desconhecido, uma unidade diferente ou mais de um marcador ficam sem escolha, e a pessoa escolhe outro marcador da mesma unidade ou deixa o valor de fora. Lançar pede escrever o livro e o prontuário e grava, como a pessoa: o PDF anexado ao prontuário, o rascunho de resultados (com o pedido, quando é deste prontuário), cada resultado e a confirmação, que publica `lab_results_confirmed`. Repetir depois de uma interrupção termina o mesmo conjunto.
- **Descartar.** Para o resultado que não é desta clínica: nada vai ao prontuário.
- **Retenção.** Lançado ou descartado, o que veio do laboratório (CPF, nome, nascimento, valores e PDF) é apagado na hora; o que ninguém decide expira em 30 dias e é apagado. A linha fica com as referências; nada é excluído fisicamente.

**Interface para o desenvolvedor do laboratório.**

- **Endereço:** `POST https://<instalação>/hooks/<id da organização>/med_interop/lab_results/`, mostrado na tela Configurações › Medvita › Prontuário › Laboratórios. Só HTTPS. Sem sessão, sem cookie.
- **Corpo:** `Content-Type: application/json`, um `Bundle` FHIR R4 (4.0.1), de qualquer tipo, com:
  - um `Patient` com `birthDate` e o CPF em `identifier` (`system` `http://www.saude.gov.br/fhir/r4/StructureDefinition/BRIndividuo-1.0` ou `http://rnds.saude.gov.br/fhir/r4/NamingSystem/cpf`, ou `type.text` `"CPF"`; com ou sem pontuação);
  - um `DiagnosticReport` com `status` `final`, `amended` ou `corrected`, a coleta em `effectiveDateTime` (ou `effectivePeriod.start`), `result` apontando as `Observation`s (por `fullUrl` ou `Observation/<id>`) e, opcionalmente, o PDF em `presentedForm` (`contentType` `application/pdf`, `data` em base64);
  - uma `Observation` por resultado (até 200), `status` `final`, `amended` ou `corrected`, o código LOINC em `code.coding` (`system` `http://loinc.org`) e o valor em `valueQuantity` (número com até 4 casas, `unit` como no laudo), `valueString` ou `valueCodeableConcept`;
  - opcionalmente um `ServiceRequest` com o código do pedido da clínica (impresso no pedido de exame, como `X00000012`) no primeiro `identifier.value`.
- **Cabeçalhos:**
  - `X-Medvita-Source`: o identificador do laboratório (`lab_` e 16 hexadecimais);
  - `X-Medvita-Timestamp`: a hora do envio em segundos Unix; vale com até 5 minutos de diferença do nosso relógio;
  - `X-Medvita-Event`: o id do envio no laboratório (letras, números, `.`, `_` e `-`, até 100); um reenvio leva o mesmo id;
  - `X-Medvita-Signature`: `sha256=` e o HMAC-SHA256, em hexadecimal minúsculo, de `<timestamp>.<corpo>` (os bytes exatos do corpo) com o segredo.
- **Respostas:** `200 {"received": true}` (gravado); `200 {"received": true, "duplicate": true}` (o mesmo id já chegou: nada muda); `401` (laboratório desconhecido ou desligado, hora fora da tolerância, assinatura errada, id inválido ou `Bundle` fora do formato acima, sem dizer qual); `404` (endereço ou organização desconhecidos, app desligada); `413` (corpo acima de 10 MiB); `429` (acima de 120 chamadas por minuto). Em 5xx ou falha de rede, reenviar com o mesmo id de evento.
- **Limite:** 10 MiB por chamada, com o PDF dentro em base64 (cabe um PDF de cerca de 7,5 MB). Um laudo maior vai sem o PDF.
- **Fora:** HL7 v2 (MLLP), envio de PDF sem os resultados estruturados, consulta do pedido pelo laboratório e confirmação de leitura de volta.

**Situações** (`med_interop.record`): A enviar (atenção), Enviando (em andamento), Enviado (sucesso), Recusado (perigo), Substituído (neutro). Resultados recebidos (`med_interop.received`): Revisar (atenção), Pronto para lançar (marca), Lançado (sucesso), Descartado e Expirado (neutro).

**Cobrança.** A RNDS não cobra pelo envio e o `billing.md` do núcleo não pede medidor: nenhum consumo é medido.

**Retenção.** A dose segue o prontuário (20 anos), e a trava de retenção do prontuário a cobre; nada é excluído. O relatório do titular lista as doses (`register_patient_data_provider`).

## Acceptance

- O `Bundle` tem os elementos obrigatórios, os sistemas e os perfis do RIA-R; a correção leva `relatesTo`; a BCG leva o contato de hanseníase (`tests/test_ria.py`).
- O CNES tem 7 dígitos; a aplicação no futuro, um código fora da tabela e a BCG sem o contato são recusados.
- A dose é enviada uma vez, mesmo com o job rodando duas vezes, e fica selada.
- `EHR-ERR924` deixa a dose recusada, sem nova tentativa; rede ou 5xx são tentados de novo; um 401 pede um token novo e o envio sai.
- Sem o CNS do profissional ou sem CPF e CNS do paciente, a dose não sai e a página diz por quê; com o documento acrescentado, "Enviar de novo" a envia.
- A correção envia `relatesTo` com o id da RNDS e o mesmo identificador, e a dose anterior fica substituída.
- A organização B e a recepção não veem nem registram doses; a configuração é só da administração.
- O token nunca aparece numa URL chamada nem num log (`tests/test_rnds.py`).
- Com o cofre real, o job alcança o A1 da clínica (`tests/integration/test_interop_signature.py`).
- A exportação FHIR leva os recursos do prontuário, sem rascunhos; toda referência resolve; cada recurso tem os elementos obrigatórios do R4 e os códigos dos conjuntos de valores (`tests/test_fhir_chart.py`, `tests/test_export.py`).
- A exportação aparece na trilha do prontuário; sem acesso, 404 e nenhuma linha na trilha.
- O `Bundle` passa sem erro no validador oficial do HL7 (conferência manual de 22/12/2026). Refazer quando `fhir/chart.py` mudar:

  ```bash
  java -jar validator_cli.jar exportacao.json -version 4.0.1 -tx n/a
  ```

  Só com dados fictícios. `-tx n/a` impede o envio de códigos a um servidor de terminologia.
- O `Bundle` do laboratório é lido com o paciente, o pedido, os valores em texto decimal e o PDF; o que não se lê diz o código, nunca o valor (`tests/test_lab_bundle.py`).
- Um envio assinado é guardado uma vez e casado com o paciente e o pedido; assinatura errada, hora antiga, id malformado, fonte desligada ou com segredo trocado e outra organização respondem 401 sem gravar nada (`tests/test_lab_results.py`).
- Paciente não certo (o CPF com outra data de nascimento, ou nenhum: o cadastro não deixa dois pacientes vivos com o mesmo CPF, e `recognize_patient` não escolhe entre vários), pedido desconhecido e pedido de outro paciente ficam para revisão; LOINC desconhecido e unidade diferente ficam sem marcador escolhido, e a unidade diferente é recusada ao lançar.
- O médico lança: o PDF anexado, o conjunto confirmado com o pedido, e o que veio do laboratório apagado; repetir não cria outro conjunto, nem depois de uma interrupção. A recepção não vê nem lança.
- Descartar e expirar apagam o que veio do laboratório sem excluir a linha.

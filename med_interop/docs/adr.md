# Decisões: Interoperabilidade

## 1. O credenciamento na RNDS e os registros enviados (#39)

Situação: **aceita** em 21/12/2026, na implementação do epic #38. As fontes foram lidas em 21/12/2026. O guia novo em `rnds-guia.prod.saude.gov.br`, citado pela Nota Informativa 2/2026, não respondeu nessa data. As questões abertas estão no fim e são conferidas na homologação.

## Context

A RNDS (Rede Nacional de Dados em Saúde) foi criada pela Portaria GM/MS 1.434/2020 (art. 254-A da PRC 1/2017) e inclui os estabelecimentos públicos e privados. O Decreto 12.560/2025 diz que a RNDS é alimentada por estabelecimentos públicos e privados (art. 4º), que os modelos de informação são pactuados na CIT e publicados em portaria (art. 11, § 4º) e que o acesso de profissionais e estabelecimentos fica restrito ao contexto de atendimento (art. 17, parágrafo único). O credenciamento ainda será regulamentado (art. 14, IV).

**Credenciamento** ([passo a passo](https://rnds-guia.saude.gov.br/docs/passo-a-passo/), [portal](https://rnds-guia.saude.gov.br/docs/publico-alvo/gestor/portal/), [FAQ](https://webatendimento.saude.gov.br/faq/rnds)):

- Quem pede é o **gestor**, isto é, o responsável pelo estabelecimento, com CNES válido.
  - O pedido é feito no [Portal de Serviços do DATASUS](https://servicos-datasus.saude.gov.br/detalhe/urB3hXWTee), com login gov.br, em "Solicitar acesso".
  - O gestor assina o termo de compromisso.
- O integrador constrói e homologa o conector.
- A ida para a produção pede as evidências da homologação: o Bundle enviado, o validador e o identificador devolvido em `location`/`content-location` ([homologar](https://rnds-guia.saude.gov.br/docs/publico-alvo/ti/homologar/)).
- O **certificado ICP-Brasil é obrigatório** ([certificado](https://rnds-guia.saude.gov.br/docs/publico-alvo/gestor/certificado/)):
  - pode ser o e-CPF do gestor ou o e-CNPJ do estabelecimento, do tipo A1 (`.pfx`);
  - tem de ser o mesmo no pedido e na autenticação.
- O pedido aprovado gera um **identificador do solicitante** por estabelecimento ([identificador](https://rnds-guia.saude.gov.br/docs/publico-alvo/gestor/identificador/)). Ele entra no `identifier.system` dos documentos: `http://www.saude.gov.br/fhir/r4/NamingSystem/BRRNDS-{id}`.
- A integração é única por estabelecimento, e o token depende do certificado associado a ele ([conector](https://rnds-guia.saude.gov.br/docs/conector/)). Cada clínica cliente se credencia com o próprio CNES e o próprio certificado.

**Autenticação e endereços** ([ambientes](https://rnds-guia.saude.gov.br/docs/rnds/ambientes/), [serviços](https://rnds-guia.saude.gov.br/docs/rnds/servicos/), [conhecer](https://rnds-guia.saude.gov.br/docs/publico-alvo/ti/conhecer/), [erros](https://rnds-guia.saude.gov.br/docs/publico-alvo/ti/erros/)):

| | Homologação | Produção |
|---|---|---|
| Autenticação | `ehr-auth-hmg.saude.gov.br` | `ehr-auth.saude.gov.br` |
| Serviços | `ehr-services.hmg.saude.gov.br` | `{uf}-ehr-services.saude.gov.br` |

- **Token:** `GET /api/token` com TLS mútuo e o certificado. O token vale 30 minutos (EHR-ERR882 quando vence).
- **Cabeçalhos das chamadas:** `X-Authorization-Server: Bearer <token>` e `Authorization: <CNS do profissional>`, sobre a base `/api/fhir/r4`.
- **Profissional:** precisa estar lotado no estabelecimento com CBO autorizado (EHR-ERR906).
- **Idempotência:** um `identifier.value` repetido dá EHR-ERR866, e o documento precisa estar `final` (EHR-ERR924).
- **Limites e custo:** não há limite de taxa documentado, e não foi achado custo de acesso.

**Modelos** (FHIR R4; [perfis no Simplifier](https://simplifier.net/redenacionaldedadosemsaude/~resources?category=Profile), espelho não oficial do Portal de Serviços):

- **RIA-R, Registro de Imunobiológico Administrado em Rotina** (ativo, 2025-07-18): um Bundle `document` com `Composition` e `Immunization`. A substituição usa `relatesTo` com o código `replaces` ([modelo](https://rnds-guia.saude.gov.br/docs/ria-rotina/mc-ria-r/)). O RIA Campanha foi aposentado em 2026-06-15.
  - **Obrigatório** para todo sistema que registra vacina, inclusive o privado, pela Portaria GM/MS 5.663/2024 (art. 312-A da PRC 1/2017):
    - a dose aplicada vai exclusivamente à RNDS, no modelo vigente;
    - o sistema guarda o identificador e o status do envio;
    - o envio é feito em até 24 h (15 dias numa sala sem conectividade);
    - o sistema se adequa em 15 dias a cada revisão técnica.
  - A Nota Técnica 115/2024-DPNI pede para validar o CPF/CNS do cidadão e o CNS do vacinador antes do envio.
  - A RDC Anvisa 197/2017, art. 15, I, obriga o serviço de vacinação a registrar as doses, e não enviar é infração sanitária (Nota Informativa 2/2026-CGIIS/DATASUS).
- **REL, Resultado de Exame Laboratorial:** só COVID-19 e Monkeypox, obrigatório para laboratórios (Portarias 1.792/2020, 1.046/2021, 3.328/2022).
- **Modelos sem obrigação achada para o consultório privado** ([legislação](https://www.gov.br/saude/pt-br/composicao/seidigi/rnds/legislacao)):
  - RAC e Contato Assistencial (Portaria 234/2022, atenção primária e especializada);
  - Sumário de Alta (Portarias 701/2022 e 8.026/2025, hospitalar);
  - prescrição e dispensação (Portaria SAES 50/2022, dispensadores do SUS e conveniados).
- **Consultas:** há GET em `Patient`, `Organization`, `Practitioner` e `PractitionerRole`. O histórico do cidadão é exposto ao profissional pelo SUS Digital Profissional, só durante o atendimento.

## Decision

- **O que se envia:** só o **RIA-R**, a dose de vacina aplicada na clínica. É o único registro obrigatório para quem usa o Medvita Business: o consultório e a clínica que vacinam.
  - O registro de vacina aplicada é da app Interoperabilidade (#40). Quem cria é o profissional que aplica, no atendimento ou na consulta, com estes dados:
    - o paciente;
    - a vacina, do cadastro de vacinas da própria app, com o lote;
    - o código do imunobiológico e o do fabricante, das tabelas da RNDS, guardados no cadastro da vacina;
    - a dose, a via, o local e a data.
  - O envio sai em até 24 h, normalmente minutos depois.
  - A app guarda a situação (a enviar, enviado, recusado com o código) e o identificador devolvido.
  - Uma correção é um novo RIA-R que substitui o anterior (`relatesTo replaces`).
- **Credencial:** o certificado A1 do estabelecimento (e-CNPJ) fica no cofre da Assinatura digital (#95).
  - O Interoperabilidade o usa só em job de sistema, para o TLS mútuo do token (`OutboundService` com `client_certificate`). É o mesmo caminho da NFS-e.
  - O token de 30 minutos vive só na memória do job: nunca é guardado, e nunca vai para log, evento, erro ou URL.
  - O identificador do solicitante e o CNES ficam na configuração da app. São dados públicos do estabelecimento.
- **Profissional e paciente:**
  - O CNS do profissional que envia vem do cadastro do profissional da Agenda médica (alaorneto/medvita-core#447). Sem CNS, o registro não sai, e a tela diz o que falta.
  - O paciente é identificado pelo CPF (preferido) ou pelo CNS do cadastro do Medvita Core. Sem nenhum dos dois, o registro não sai.
- **Ambiente:** homologação ou produção, escolhido na configuração. A UF da produção vem do endereço da clínica. Os hosts são declarados no manifesto.
  - Revisão na implementação (#40): a produção tem um host de serviços por UF (`{uf}-ehr-services.saude.gov.br`), mais do que os 16 hosts exatos que o núcleo deixa um manifesto declarar. A primeira versão declara só os dois hosts da homologação e recusa a produção (`production_unavailable`); a produção abre com a mudança do núcleo que permita os hosts da RNDS.
- **Cadastro de vacinas (revisão na implementação, #40):** a vacina é um cadastro da própria app (nome, código do imunobiológico, código do fabricante), não um item do Estoque. A baixa do lote no Estoque, quando houver, é uma issue própria, pelo `service_api` dele.
- **Chamada externa:** pela interface de backend da app (`RndsBackend`), em job do núcleo, com idempotência pelo `sysid` do registro, usado como `identifier.value`, e nova tentativa. Os testes usam um dublê, e o CI nunca chama a RNDS.
- **Ficam para depois, por issue própria quando houver demanda ou norma:**
  - **Consulta do histórico de vacinas e do cadastro do cidadão:** o acesso é restrito ao contexto de atendimento e à interface do SUS Digital Profissional, e a API para terceiros não está documentada.

### Fora do escopo

- **REL:** é de laboratório, e o Medvita Business não é sistema de laboratório.
- **RAC, Contato Assistencial e Sumário de Alta:** não são obrigatórios para o consultório privado, e foram desenhados para a atenção do SUS e para a internação.
- **Prescrição e Atestado Digital da RNDS:** a receita é da Prescrição, com o próprio caminho de assinatura e entrega.
- **Um certificado para várias clínicas:** cada estabelecimento tem a própria credencial.

### Questões abertas (conferidas na homologação)

- O caminho HTTP exato do envio do RIA-R (`POST /api/fhir/r4/Bundle` está documentado para o REL).
- Se há um cabeçalho de CNES nas versões novas.
- Se o A3 é aceito (o guia só garante o A1). O cofre já guarda o A1.
- O prazo de aprovação e as evidências exigidas para o RIA-R.

## Consequences

- A clínica que vacina cumpre a Portaria 5.663/2024 sem outro sistema. A que não vacina não precisa ativar a app.
- O gestor ainda faz o pedido no portal do DATASUS e envia o certificado. A app só guia: o passo de configuração lista o CNES, o identificador do solicitante, o certificado no cofre e o ambiente.
- O Medvita Core passa a guardar o CNS do profissional (alaorneto/medvita-core#447).
- Cada revisão técnica do modelo RIA dá 15 dias de prazo. A versão do perfil usada fica numa constante, e mudá-la é uma issue.

## 2. A exportação do prontuário em FHIR (#41)

## Context

O titular tem direito à portabilidade (LGPD, art. 18, V), e o paciente pede a cópia do prontuário num formato que outro sistema leia. O FHIR R4 é o padrão da RNDS e dos sistemas de saúde. O prontuário é do Medvita Core: a app só o lê pelo `RecordsService`, como o ator.

## Decision

- **Formato:** FHIR R4 (4.0.1), recursos base, sem declarar perfil brasileiro (os perfis da RNDS são para os registros enviados a ela, não para a cópia do prontuário). JSON montado com a biblioteca padrão, por uma função pura (`fhir/chart.py`).
- **Um `Bundle` por prontuário, do tipo `collection`:** um `document` exige uma `Composition` atestada como um todo, que a clínica assinaria; a exportação é uma cópia do que o prontuário guarda, reunida num momento, e cada atendimento e documento mantém o próprio selo no Prontuário. O `collection` não exige servidor nem `Composition`; as referências são `urn:uuid:<sysid>`, resolvidas dentro do `Bundle`.
- **Recursos:** Patient; Practitioner (quem assinou, emitiu ou aplicou: nome e conselho); Encounter (os atendimentos assinados, com as seções como narrativa XHTML; o adendo é `partOf` do atendimento que corrige); Condition (cada CID-10 das "Hipóteses diagnósticas", `provisional` e `encounter-diagnosis`); AllergyIntolerance; MedicationStatement; Observation (resultados de exame confirmados, com o LOINC quando o marcador tem um; o conjunto corrigido some e a correção sai `amended`); DocumentReference (documentos emitidos, com o texto em `text/plain`); Immunization (as doses desta app; a substituída por correção fica fora).
- **Rascunhos nunca vão:** atendimento não assinado, documento não emitido e conjunto de resultados não confirmado.
- **O PDF fica fora:** os PDFs são gerados sob pedido pelo Prontuário e baixados por URL assinada; incluí-los multiplicaria o tamanho e o tempo da exportação. O texto do documento vai no `DocumentReference`.
- **Acesso:** só quem lê o livro e o arquivo do prontuário; um arquivo que o ator não lê simplesmente não aparece (`NotFound`). Cada exportação vai para a trilha do prontuário (`record_read(action="export", via="med_interop.fhir_export")`); as leituras que o Prontuário registra por si ficam também.
- **Entrega:** um POST na aba "Vacinas" do paciente gera o `Bundle` na requisição e o devolve como download (`application/fhir+json`, `Cache-Control: no-store`). Nada é guardado. O nome do arquivo é o `sysid` do prontuário.
- **Rótulos:** o `service_api` do Medvita Core não expõe os nomes dos tipos de seção e de atendimento; a app repete os do Prontuário e um código desconhecido sai como ele mesmo.

## Consequences

- Um prontuário muito grande (centenas de atendimentos) faz uma requisição longa. Se isso aparecer, a exportação passa a um job do núcleo com o arquivo do `FileService` que expira, por issue própria.
- A validação no validador oficial do HL7 está pendente: ele pede Java e um download que não foram autorizados. Os testes conferem a estrutura base do R4 (elementos obrigatórios, conjuntos de valores, invariantes usadas e referências).

## 3. O recebimento de resultados de exame dos laboratórios (#42)

## Context

Os resultados chegam por email ou papel e alguém os digita no prontuário. Não há um canal oficial nacional por onde o laboratório privado entregue o resultado à clínica: cada laboratório tem o seu portal ou a sua integração (HL7 v2 por VPN, FHIR, PDF por email). O prontuário é do Medvita Core, que grava os resultados pelo `RecordsService` em nome de uma pessoa; o núcleo oferece webhooks de entrada (`runtime.inbound_webhooks`, `register_inbound_webhook`), que verificam, guardam e entregam o corpo a um job da app.

## Decision

- **Canal:** uma interface própria, documentada para o desenvolvedor do laboratório na `spec.md`: `POST https://<instalação>/hooks/<organização>/med_interop/lab_results/`, pelo webhook de entrada do núcleo, só HTTPS. O corpo é um `Bundle` FHIR R4 em JSON com um `DiagnosticReport` (`final`, `amended` ou `corrected`), as `Observation`s (código LOINC), o `Patient` (CPF como identificador e data de nascimento), opcionalmente o `ServiceRequest` cujo identificador é o código do pedido da clínica e o PDF do laudo em `DiagnosticReport.presentedForm`.
- **HL7 v2 fica fora:** pede um canal de transporte (MLLP sobre VPN) que o núcleo não oferece e que não cabe num webhook HTTPS; o laboratório que só fala v2 converte para FHIR do seu lado.
- **Credencial:** uma por laboratório (`LabSource`): um identificador público (`lab_` e 16 hexadecimais) e um segredo de 32 bytes gerado pela app, cifrado com o chaveiro das apps (`AppSecretField`) e mostrado uma vez, ao criar ou trocar. Cada chamada leva `X-Medvita-Source`, `X-Medvita-Timestamp` (segundos Unix), `X-Medvita-Event` (o id do envio no laboratório) e `X-Medvita-Signature: sha256=<HMAC-SHA256 de "<timestamp>.<corpo>">`, comparado em tempo constante. O relógio pode diferir em até 5 minutos. Um envio repetido (o mesmo id de evento do mesmo laboratório) responde 200 e não grava nada de novo: o núcleo guarda cada id uma vez. O laboratório desligado ou o segredo trocado deixam de valer na hora.
- **Recusa:** fonte desconhecida, desligada, hora fora da tolerância, assinatura errada, id de evento malformado ou `Bundle` que a app não lê respondem 401 e nada é gravado; o log do núcleo leva só o código curto da recusa, nunca o corpo, um cabeçalho ou o segredo.
- **Limite do corpo:** o do núcleo, 256 KB (262.144 bytes) por chamada, com o PDF em base64 dentro (o base64 aumenta um terço: cabe um PDF de cerca de 190 KB). Acima disso o núcleo responde 413. É menos que o laudo comum com logotipo e várias páginas; o que falta está em "Consequences".
- **Casamento, sem gravar no prontuário:** o job do webhook guarda o resultado nesta app (`ReceivedResult`) e casa, em `system_context`: o paciente pelo CPF e pela data de nascimento (`PatientService.recognize_patient`, que só devolve um paciente único) e o pedido pelo código, num índice que a app mantém do evento `lab_order_issued` (código, prontuário e paciente; nunca o marcador). O que não é certo fica para revisão: paciente não reconhecido (nenhum paciente único, ativo e sem restrição com o CPF e a data de nascimento), pedido desconhecido, pedido de outro paciente (que não é usado). O marcador é casado quando uma pessoa abre o resultado, no arquivo do prontuário dela: o marcador com o mesmo LOINC e a mesma unidade; LOINC desconhecido, unidade diferente ou mais de um marcador ficam sem escolha.
- **Confirmação por uma pessoa:** em "Resultados recebidos", quem escreve o prontuário confere e lança. A app chama, como essa pessoa, `attach_to_chart` (o PDF), `draft_lab_results` (com o pedido, quando é deste prontuário), `set_lab_result` por marcador e `confirm_lab_results`, que publica `lab_results_confirmed`. Tudo numa transação e com chave de idempotência pelo `sysid` do resultado recebido: repetir depois de uma interrupção termina o mesmo conjunto. Um número só vai para um marcador da mesma unidade. O `register_lab_scope` não se aplica: ele limita o que se pede num pedido de exame, e o núcleo o confere ao emitir o pedido, não ao lançar o resultado.
- **Quem vê a fila:** quem lê o livro e, para um paciente reconhecido, lê o prontuário do pedido ou um prontuário dele (sem prontuário, quem escreve o livro e um arquivo e lê o paciente: o prontuário abre ao lançar). Um resultado de paciente não reconhecido é dado de saúde de alguém que a clínica ainda não identificou; fica só com quem escreve o livro (os perfis Médico e Profissional de saúde), que é quem lança resultados e pode achar o paciente no cadastro e vinculá-lo. A recepção e o financeiro não veem a fila.
- **Retenção:** um resultado confirmado ou descartado apaga na hora o que veio do laboratório (CPF, nome, nascimento, valores e PDF) e guarda só as referências (o conjunto de resultados no prontuário, quem decidiu e quando). Um resultado que ninguém confirma nem descarta expira em 30 dias e é apagado do mesmo jeito, por um job diário. O laboratório guarda o original e reenvia, se preciso. Nada é excluído fisicamente.

## Consequences

- **Lacuna do núcleo:** o limite de 256 KB do webhook de entrada (`skeleton/integrations/inbound/views.py`, `MAX_BODY`) não comporta um laudo PDF comum (de 300 KB a alguns MB). Para o PDF caber, o núcleo precisa deixar o manifesto declarar um limite maior por webhook (por exemplo `max_body_bytes` até 10 MB em `runtime.inbound_webhooks`, com a mesma cifra e o mesmo prazo curto do corpo). Até lá, o laboratório manda o PDF de até cerca de 190 KB, ou os resultados sem o PDF, e a clínica anexa o laudo à mão.
- Pedidos emitidos antes da app estar ativa não estão no índice: o resultado que os cita fica para revisão ("pedido desconhecido") e é lançado sem o pedido.
- O laboratório precisa de um contrato e de uma conversa com a clínica para receber o identificador e o segredo; não há descoberta automática nem cadastro do laboratório pelo próprio laboratório.
- Custo: nenhum para a clínica além do plano; o webhook não é medido (`docs/billing.md` do núcleo não pede medidor para entrada).

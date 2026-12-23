# Assistente

O assistente de IA no atendimento, opcional (#50), no grupo **Atendimento** do trilho. As decisões estão em [adr.md](adr.md); o contrato do serviço, em [service-api.md](service-api.md).

## Contract

**Dependências.** Pacientes (consentimento, cabeçalho, fuso e assistente de configuração) e Prontuário (o rascunho do atendimento, as seções e a leitura do prontuário).

**Tabelas.**

- `Assistant`: contêiner, um por organização. É criado no assistente de configuração (passo "Assistente de IA", ordem 66), com o aceite do termo de uso, e dado ao grupo do perfil "Médico" (leitura e alteração). O administrador não lê os pedidos dos médicos (`admin_reads=False`).
- `Recording`: a consulta gravada num atendimento em rascunho. Guarda o paciente, o prontuário, o atendimento e o consentimento pelo `sysid`, o áudio como anexo (WebM, Ogg ou MP4, até 12 MiB), a situação, a transcrição e a hora de cada passo.
- `Draft`: o rascunho de um campo do atendimento, com a fonte na transcrição e a situação (para revisar, aceito, descartado ou expirado).
- `Summary`: o resumo do histórico pedido, com o trecho lido do prontuário e o resumo até ser mostrado.

**O termo de uso.** O administrador aceita, em nome da clínica, o termo com:

- a classificação de risco (médio, com o motivo);
- o diretor técnico e o registro dele no conselho;
- o texto da transferência internacional (Resolução ANPD 19, art. 17).

O aceite guarda a versão, quem e quando. Em **Configurações › Medvita › Prontuário › Assistente**, ele é visto e feito de novo. Um termo de versão nova vale só depois de aceito; até lá, nada é gravado nem resumido.

**A gravação (#52).**

- "Gravar a consulta" fica na barra do editor do atendimento em rascunho, só para o autor (`med_records.encounter_draft_actions`), e abre a página do assistente no atendimento.
- A página diz por que não grava, quando não grava: termo a aceitar, paciente com tratamento restrito ou sem o consentimento `med_assistant.recording`, com o caminho para registrá-lo.
- O navegador grava (MediaRecorder) e envia o áudio ao parar. Sem MediaRecorder, o médico envia o arquivo gravado.
- O envio confere o termo, o rascunho do autor, a restrição e o consentimento. Ele anexa o áudio, conta uma gravação (`med_assistant.recordings`) e enfileira o job, tudo numa transação.
- O job `med_assistant.transcribe` faz um passo por vez:
  1. manda o áudio ao Amazon Transcribe;
  2. pergunta a cada 20 segundos se a transcrição ficou pronta;
  3. guarda a transcrição e retira o anexo do áudio;
  4. apaga as cópias na AWS e pede ao modelo os rascunhos.
- Os rascunhos vão só para a anamnese (queixa principal, história da doença atual, antecedentes pessoais e familiares, hábitos) e para o exame físico. Cada um leva a fonte. Diagnóstico, conduta e prescrição nunca.
- **No atendimento:** o médico edita cada rascunho e o leva ao atendimento ("Levar ao atendimento"), ou o descarta. A página que mostra rascunhos a revisar registra a leitura deles na trilha do prontuário (`record_read`).
  - O texto entra no campo, depois do que o campo já tem, pelo `RecordsService.save_section` do médico.
  - O atendimento ganha uma vez a seção "Apoio de inteligência artificial", com a linha "Rascunho elaborado com apoio de inteligência artificial e revisado pelo médico."
  - Nada é assinado.
- **Falha:** a falha passageira do provedor é tentada de novo pelo núcleo. A recusa (4xx) marca a gravação como falha, retira o áudio e devolve a unidade contada.

**O resumo (#53).**

- "Resumir o histórico" fica na mesma barra e abre a página do pedido.
- O pedido lê o prontuário como o médico, pelo `RecordsService` (alergias, medicamentos e atendimentos assinados, do mais recente, até 40 no total), e a leitura entra na trilha.
- Paciente com tratamento restrito, ou prontuário que o médico não lê, é recusa.
- Quando há atendimentos mais antigos que não couberam, o trecho diz isso ao modelo. O trecho fica no pedido, que conta um resumo (`med_assistant.summaries`) e enfileira o job `med_assistant.summarize`.
- A página acompanha o job e, pronto, mostra o resumo uma vez, com o aviso do apoio da IA. A leitura do resumo entra na trilha (`record_read`), e depois o resumo é apagado.

**A retenção.** O job periódico `med_assistant.retention` roda a cada 5 minutos:

- apaga o resumo não mostrado em 15 minutos e, se ele nem chegou a ser escrito, devolve a unidade contada;
- apaga a transcrição e os rascunhos em 7 dias;
- marca como falha o pedido parado há um dia, sem o áudio.

**O provedor** (ADR 1):

- Amazon Transcribe em lote, pt-BR, em `sa-east-1`, com o bucket de trabalho da plataforma;
- Claude Sonnet 5.6 no Amazon Bedrock, pela API Converse e pelo perfil global (`MODEL_ID` em `backends/aws.py`). O modelo precisa estar liberado na conta da plataforma, com o modo de retenção `none`.

O modelo só responde quando termina o texto: a chamada espera até 240 segundos, e o envio do áudio, até 180 (`timeout_seconds` do `OutboundService`, desde o núcleo 0.40.0). As chamadas são assinadas com SigV4 pela própria app e saem pelo `OutboundService` do núcleo. A credencial e o bucket são segredos da instância (`secret_fields`).

**Limite conhecido.** A página e o serviço mostram a gravação só ao autor. Enquanto o áudio existe, até a transcrição, a regra de acesso do anexo no núcleo é a do assistente: outro médico da clínica com o endereço do anexo poderia baixá-lo. O endereço não aparece em nenhuma tela, e o administrador não lê o anexo (`admin_reads=False`).

**Registros:**

- as ações `med_assistant.record` e `med_assistant.summary` do editor do atendimento;
- a finalidade de consentimento `med_assistant.recording`;
- o tipo de seção `med_assistant.ai_support`;
- o passo `med_assistant.terms` do assistente de configuração;
- os jobs `med_assistant.transcribe`, `med_assistant.summarize` e `med_assistant.retention` (periódico);
- os medidores `med_assistant.recordings` e `med_assistant.summaries`;
- os domínios de situação `med_assistant.recording`, `med_assistant.draft` e `med_assistant.summary`.

## Acceptance

- Sem o termo aceito, nada grava nem resume. Sem o consentimento do paciente, a página diz por quê e o envio é recusado.
- A gravação é transcrita uma vez, mesmo com o job repetido. O anexo do áudio é retirado depois da transcrição, e os rascunhos ficam guardados.
- O rascunho aceito entra no atendimento com a linha do apoio da IA, e nada é assinado.
- Outro profissional, a recepção e a organização B não veem a gravação nem os rascunhos.
- A retenção apaga a transcrição e os rascunhos em 7 dias, e o resumo em 15 minutos.
- A falha passageira do provedor é tentada de novo; a recusa (4xx) deixa o pedido como falha.
- O resumo entra na trilha do prontuário, é recusado sem acesso e não é guardado depois de mostrado.

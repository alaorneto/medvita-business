# Decisões: Assistente

## 1. A base legal, o provedor e a retenção do assistente de IA (#51)

Situação: **aceita** em 21/12/2026, na implementação do epic #50.

O assistente existe, é opcional e funciona nas condições abaixo.

Três pontos ficam para a assessoria jurídica e para o responsável pelo produto antes da primeira clínica em produção:

- o contrato com o provedor e as cláusulas-padrão da ANPD;
- a leitura do art. 11, § 4º;
- a classificação de risco.

As fontes foram lidas em 21/12/2026.

## Context

**LGPD** ([Lei 13.709/2018](https://www.planalto.gov.br/ccivil_03/_ato2015-2018/2018/lei/l13709.htm)):

- Dado de saúde é dado sensível (art. 5º, II).
- O tratamento sem consentimento é admitido quando indispensável à "tutela da saúde, exclusivamente, em procedimento realizado por profissionais de saúde, serviços de saúde ou autoridade sanitária" (art. 11, II, "f").
- O consentimento, quando é a base, é "específico e destacado, para finalidades específicas" (art. 11, I).
- O art. 11, § 4º, veda o compartilhamento de dado de saúde **entre controladores** com objetivo de vantagem econômica. Há exceção para a prestação de serviços de saúde.
- O operador trata em nome do controlador e segundo as instruções dele (arts. 5º, VII, e 39).
- A transferência internacional só é permitida nas hipóteses do art. 33, entre elas as cláusulas-padrão (II, "b") e o consentimento específico (VIII).
- A [Resolução CD/ANPD nº 19/2024](https://www.gov.br/anpd/pt-br/acesso-a-informacao/institucional/atos-normativos/regulamentacoes_anpd/resolucao-cd-anpd-no-19-de-23-de-agosto-de-2024) trata das cláusulas-padrão:
  - aprova as cláusulas-padrão, inclusive de operador para operador (Anexo II, cláusula 4, opção B);
  - deu 12 meses para incorporá-las aos contratos;
  - exige que o controlador publique, em português simples, a forma, a finalidade e o país da transferência (art. 17, §§ 2º e 3º).
- A ANPD reconheceu a União Europeia como adequada (Resolução 32/2026). Não há adequação para os EUA.

**CFM** ([Resolução 2.454/2026](https://sistemas.cfm.org.br/normas/arquivos/resolucoes/BR/2026/2454_2026.pdf), DOU de 27/02/2026, em vigor 180 dias depois; vale também para sistemas já em uso, art. 21):

- **Papel da IA e do médico:**
  - a IA é só ferramenta de apoio, e o médico é o responsável final (arts. 4º, I, e 7º);
  - o ato médico é sempre do médico (art. 18, § 2º);
  - a supervisão humana é obrigatória (art. 15, parágrafo único);
  - é vedado delegar à IA a comunicação de diagnóstico, prognóstico ou decisão terapêutica (art. 5º, § 2º).
- **Paciente:**
  - o uso de IA é comunicado e explicado (art. 11);
  - o paciente é informado quando a IA é apoio relevante e pode recusá-la (art. 5º, §§ 1º e 3º).
- **Prontuário:** o uso de IA como apoio é registrado (art. 4º, V).
- **Dados:**
  - o compartilhamento é só o estritamente necessário, com base legal idônea (art. 6º, § 1º);
  - a segurança é compatível com dado sensível (art. 6º, § 3º).
- **Governança:**
  - quem usa IA faz uma avaliação preliminar de risco (arts. 12 e 13, Anexo II);
  - quem contrata IA tem governança, pela qual o diretor técnico responde (art. 14, Anexo III);
  - os LLMs para "auxílio na redação de documentos clínicos" são citados no Anexo I, item XI.

**Código de Ética Médica, art. 73:** o sigilo cede por motivo justo, dever legal ou consentimento por escrito do paciente.

**Provedores:**

- **API da Anthropic:**
  - [retenção](https://privacy.claude.com/en/articles/7996866-how-long-do-you-store-my-organization-s-data) de até 30 dias por padrão, com [ZDR por contrato](https://platform.claude.com/docs/en/manage-claude/api-and-data-retention);
  - não treina com o conteúdo do cliente ([termos comerciais](https://www.anthropic.com/legal/commercial-terms));
  - a [residência de dados](https://platform.claude.com/docs/en/manage-claude/data-residency) é só `us` ou `global`, sem Brasil.
- **Claude no Amazon Bedrock:**
  - em `sa-east-1` só pelo perfil global entre regiões, que [processa em qualquer região comercial](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-anthropic-claude-sonnet-5-6.html);
  - o modo de [retenção](https://docs.aws.amazon.com/bedrock/latest/userguide/data-retention.html) `none` é ZDR. Os modelos que [exigem guardar o conteúdo por até 30 dias](https://docs.aws.amazon.com/bedrock/latest/userguide/abuse-detection.html) (família Fable 5 e Opus 5.6, em 2026-12-21) não rodam nele sem aprovação da AWS, e o Sonnet 5.6 não está entre eles;
  - o Bedrock [não compartilha](https://docs.aws.amazon.com/bedrock/latest/userguide/data-protection.html) o conteúdo com o provedor do modelo.
- **Transcrição:**
  - **Amazon Transcribe:** tem pt-BR em lote e em streaming, com [endpoint em `sa-east-1`](https://docs.aws.amazon.com/general/latest/gr/transcribe.html). O Transcribe Medical é só inglês. Por padrão, o Transcribe guarda e usa o áudio para melhorar o serviço, o que exige a [política de opt-out](https://docs.aws.amazon.com/transcribe/latest/dg/opt-out.html) da AWS Organizations.
  - **Azure Speech:** [processa e guarda na região](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/regions) do recurso, e Brazil South existe.
  - **Google Speech-to-Text v2:** não lista `southamerica-east1` para pt-BR.

## Decision

**Existe, como app opcional (`med_assistant`) do grupo Atendimento, nestas condições:**

- **Papéis:**
  - A clínica é a controladora.
  - O Medvita é operador.
  - O provedor de IA é operador contratado pelo Medvita, com contrato que proíbe o uso dos dados para treino e inclui as cláusulas-padrão da Resolução ANPD 19/2024 (opção operador–operador).
  - Não há compartilhamento entre controladores, e o art. 11, § 4º, não se aplica, leitura que fica para a validação jurídica.
- **Base legal:**
  - **Resumo do histórico (#53):** tutela da saúde (art. 11, II, "f"), porque é o médico que o pede durante o cuidado do paciente.
  - **Gravação da consulta (#52):** pede, além da tutela da saúde, a **finalidade de consentimento própria** do Pacientes (`register_consent_purpose`, `med_assistant.recording`).
    - Sem o consentimento ativo, nada é gravado.
    - O texto da finalidade diz que o áudio e o texto vão a um provedor fora do Brasil, para quê, e por quanto tempo ficam.
    - Isso atende o art. 11, I, o art. 73 do CEM (o consentimento fica registrado) e o art. 5º, § 3º, da Resolução CFM 2.454 (recusa informada).
- **Provedor:** um só, a AWS, atrás de interfaces de backend da app (`TranscriptionBackend` e `LanguageBackend`). Os testes usam dublês, e o CI nunca chama a AWS.
  - **Transcrição:** Amazon Transcribe em `sa-east-1`, pt-BR, com a política de opt-out ativa na conta. O áudio não sai do Brasil.
  - **Texto:** Claude no Amazon Bedrock pelo perfil global, com o modo de retenção `none`. O modelo é um dos que admitem retenção zero (Sonnet 5.6 hoje). O texto pode ser processado fora do Brasil: é transferência internacional coberta pelas cláusulas-padrão, declarada à clínica e ao paciente.
  - Trocar de provedor ou de modelo é uma issue que revisa este ADR.
- **Credencial:**
  - É da plataforma, não da clínica: um segredo da instância (`secret_fields`, como o da Telemedicina), cifrado e lido só pelo job de sistema (`AppSecretService`). Nunca vai para log, evento, erro, URL ou nome de arquivo.
  - As chamadas rodam em job do núcleo, com idempotência pelo `sysid` do pedido e nova tentativa.
  - O uso é medido para a cobrança, conforme o `docs/billing.md` do núcleo.
- **Retenção:**
  - **Áudio:** fica como anexo do pedido só até a transcrição. Depois é retirado e expurgado no prazo dos anexos excluídos, e nunca é guardado no prontuário.
  - **Transcrição e rascunho:** ficam só na app, até o médico aceitar ou descartar, ou por 7 dias. Depois o texto é apagado (`redacted_at`) e o pedido guarda só a situação.
  - **Rascunho aceito:** entra no atendimento pelo `RecordsService` do médico, como texto que ele revisa e salva.
  - **Resumo (#53):** não entra no prontuário.
    - Ele é gerado sob demanda por um job, porque o núcleo não chama serviço externo durante uma requisição e só o job de sistema lê a credencial.
    - Por isso, o trecho do histórico lido pelo médico e o resumo ficam no pedido da app só até o resumo ser mostrado uma vez, ou no máximo 15 minutos. Depois são apagados (`redacted_at`).
    - Esta é a revisão da decisão inicial, que era nunca guardar. Ela foi forçada pelas regras do núcleo na implementação.
- **Médico e prontuário (Resolução CFM 2.454):**
  - O rascunho nunca é assinado nem finalizado pela app: só o médico salva, edita e assina.
  - O atendimento que recebeu um rascunho registra "Rascunho elaborado com apoio de inteligência artificial e revisado pelo médico."
  - O resumo mostra o mesmo aviso na tela.
  - O resumo e o rascunho não sugerem diagnóstico, conduta nem prescrição. O prompt pede só organização e síntese do que foi dito ou registrado, e cada saída leva a fonte (a seção e a data).
- **Governança da clínica:**
  - O passo de implantação da app pede ao administrador o aceite do termo de uso, registrado com quem e quando. O termo traz:
    - a classificação de risco (médio: apoia sem executar, e os erros são corrigíveis pelo médico, Anexo II, item II);
    - o diretor técnico responsável;
    - o texto da transferência internacional (Resolução ANPD 19, art. 17).
  - Sem o aceite, a app não grava nem resume.
- **Leitura do prontuário (#53):**
  - É feita pelo `RecordsService` com o médico como ator, e a leitura aparece na trilha do prontuário.
  - Nada é lido em contexto de sistema.
  - Arquivo restrito ou sem acesso dá recusa, nunca um resumo parcial calado.

### Fora do escopo

- Sugestão de diagnóstico, conduta ou prescrição, e qualquer comunicação da IA direto ao paciente (art. 5º, § 2º, da Resolução CFM).
- Treino ou ajuste de modelo com dados das clínicas.
- Provedor escolhido pela clínica e chave própria da clínica.
- Transcrição em tempo real durante a consulta: a gravação é enviada ao terminar.

## Consequences

- A clínica tem o assistente sem contratar nada à parte. O Medvita responde, como operador, pelo contrato com a AWS e pelas cláusulas-padrão.
- O texto sai do Brasil, e a clínica e o paciente sabem disso pelo termo e pela finalidade de consentimento. Se surgir oferta do modelo processado só no Brasil, a decisão é revista.
- A clínica que não aceita o termo, ou o paciente que não consente, simplesmente não usa a gravação. O resumo depende só do termo.
- O custo por uso entra na cobrança. O limite por clínica fica nas cotas do plano.

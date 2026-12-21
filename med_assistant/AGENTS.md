# med_assistant: Assistente

Regras do repositório: [`../AGENTS.md`](../AGENTS.md), e por ele as do núcleo e do Medvita Core. Este arquivo só traz o que é próprio desta app.

## Propósito e limites

O assistente de IA no atendimento, opcional (#50), nas condições do ADR 1 (#51):

- a consulta gravada com o consentimento do paciente vira rascunho da anamnese e do exame físico, que o médico revisa e leva ao atendimento (#52);
- o resumo do histórico do paciente, pedido pelo médico (#53).

**Não faz:** sugestão de diagnóstico, conduta ou prescrição; comunicação com o paciente; transcrição em tempo real; provedor ou chave da clínica; treino de modelo.

## Tabelas

- **Contêiner:** `Assistant`, um por organização, com o aceite do termo de uso (versão, classe de risco, diretor técnico, quem e quando). `admin_reads=False`.
- **Derivadas:** `Recording` (a consulta gravada, com o áudio como anexo só até a transcrição), `Draft` (o rascunho de um campo) e `Summary` (o resumo pedido).
- **Dados de saúde:** a transcrição, os rascunhos, o trecho do prontuário e o resumo. Ficam em `sensitive_fields` e são apagados pela retenção (`redacted_at`).

## Invariantes

1. Sem o termo da versão atual aceito, nada é gravado nem resumido. Sem o consentimento ativo `med_assistant.recording`, nada é gravado.
2. Cada pedido é só do médico que o fez: o serviço devolve só os do ator, mesmo a quem lê o assistente. A recepção, os outros médicos e a organização B não veem nada.
3. O provedor só é chamado pelos jobs de sistema da app, os únicos que leem a credencial da plataforma (`AppSecretService`). Nenhuma página chama serviço externo.
4. A leitura do prontuário para o resumo é a do médico, pelo `RecordsService`, e entra na trilha. Prontuário restrito ou ilegível é recusa, nunca resumo parcial calado.
5. A escrita no atendimento é a do médico, pelo `RecordsService.save_section`, no rascunho dele. A app nunca assina nem finaliza. O atendimento que recebe um rascunho ganha a seção `med_assistant.ai_support` com a linha do apoio da IA.
6. O áudio sai do anexo assim que a transcrição é guardada. A transcrição e os rascunhos são apagados no aceite, no descarte ou em 7 dias. O resumo, quando é mostrado ou em 15 minutos.
7. Cada passo do job é uma transação: o passo repetido não chama o provedor de novo.
8. Nada é excluído.

## Testes e especificação

- Testes: `python -m pytest med_assistant/tests -q -n 4` a partir da raiz, com o ambiente de `docs/development.md`. Os provedores são trocados por `backends.override`, e as chamadas reais, testadas com o dublê do `OutboundService` do núcleo. O CI nunca chama a AWS.
- Especificação em `docs/spec.md`, decisões em `docs/adr.md` e contrato em `docs/service-api.md`.

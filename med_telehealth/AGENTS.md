# med_telehealth: Telemedicina

Regras do repositório: [`../AGENTS.md`](../AGENTS.md), e por ele as do núcleo e do Medvita Core. Este arquivo só traz o que é próprio desta app.

## Propósito e limites

A teleconsulta conforme a Resolução CFM 2.314/2022 (#17):

- a sala de vídeo de cada consulta de modalidade "teleconsulta" (#19);
- o termo de concordância antes de cada chamada (#20);
- o registro no prontuário (#21);
- o envio dos documentos assinados depois da chamada (#22);
- a entrada pelo portal (#133).

**Não faz:** a gravação da chamada (ADR 2, #23), o atendimento sem consulta marcada, a teleinterconsulta entre médicos e o telemonitoramento.

## Tabelas

- **Contêiner:** `Telehealth`.
- **Derivadas:** `Room` (a sala de uma consulta) e `SentDocument` (um documento enviado depois da chamada).
- **Dados pessoais:**
  - a sala guarda o paciente, a consulta e a agenda por id;
  - o nome da sala no provedor é aleatório, e a sala guarda a hora do aceite do termo e das entradas;
  - nada clínico.

## Invariantes

1. O segredo do servidor de vídeo só é lido em `system_context`, pelo handler do link público (`public.py`). A credencial de entrada é assinada na hora, para uma pessoa, uma sala e a janela da consulta, e nunca é guardada nem vai para log.
2. Ninguém entra direto:
   - o profissional entra por um link de poucos minutos emitido por `enter`, só se for o profissional da agenda da consulta;
   - o paciente entra pelo link dele (enviado, entregue pela clínica ou aberto pelo portal) e só depois de aceitar o termo naquela chamada.
3. O aceite do termo é da sala: cada teleconsulta tem o seu (art. 15). O consentimento do Medvita Core registra a finalidade e a versão.
4. O nome da sala não sai do serviço: nenhum DTO nem página o mostra.
5. A sala fecha quando a consulta é cancelada ou passa a presencial, e o link do paciente é revogado. Remarcada, o link enviado é revogado e um novo vai antes do novo horário.
6. A seção `med_telehealth.teleconsultation` vai para o rascunho do próprio profissional. Quem assina é ele, com o atendimento.
7. Nada é excluído.

## Testes e especificação

- Testes: `python -m pytest med_telehealth/tests -q -n auto` a partir da raiz, com o ambiente de `docs/development.md`. O provedor é trocado por `backends.override`, e o CI nunca chama o servidor de vídeo.
- Especificação em `docs/spec.md`, decisões em `docs/adr.md` e contrato em `docs/service-api.md`.

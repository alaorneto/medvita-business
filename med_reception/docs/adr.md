# Decisões: Recepção

## 1. Dispositivos como links permanentes do núcleo, e a chegada pela Agenda em system_context (#119)

## Context

O painel da sala de espera e o totem ficam ligados o dia todo, sem ninguém logado. O QR code da recepção é impresso e lido pelo celular de cada paciente. O link do check-in vai para o paciente.

Nenhum deles tem sessão de usuário. Um usuário de serviço logado na TV abriria o sistema a quem mexesse nela.

## Decision

- **O dispositivo é um link público do núcleo.**
  - O painel usa um link permanente que só responde GET.
  - O totem e o QR code usam um link permanente que aceita POST, com limite de recusas por hora por link (`accepts_post` e `failure_limit`, alaorneto/skeleton#1453).
  - A app guarda o id do link, nunca o token. A revogação é a do núcleo.
- **A chegada é da Agenda.** O handler chama, em `system_context`:
  - `PatientService.recognize_patient` (CPF e data de nascimento);
  - `SchedulingService.check_in_by_patient` (alaorneto/medvita-core#437).

  A app nunca lê modelo da Agenda nem do cadastro.
- **A máscara do painel é do serviço.** A chamada guarda o rótulo pronto (número de chegada ou iniciais) e o nome da sala. O painel não lê mais nada.
- **O link de check-in vai pela Mensagens.** Ela é achada no registro de serviços (`link_messages` e `send_link`), sem import nem dependência no manifesto. Sem ela, só o QR code e o totem.

- **O totem pergunta uma coisa por vez e volta ao começo sozinho (#229).**
  - A tela é pública e a próxima pessoa não pode ver o que a anterior digitou nem a resposta dela.
  - A primeira etapa não consulta o cadastro: uma resposta diferente para um CPF conhecido diria quem é paciente.

### Fora do escopo

- **Identificação pelo QR code do link no totem:** o totem não tem câmera garantida. O link é aberto no celular do paciente.
- **Senha impressa.**
- **Ordem da fila e prioridade legal:** ficam na Agenda e com a recepção.

## Consequences

- A TV e o totem não guardam credencial de usuário. Revogar o dispositivo basta.
- O limite de falhas por link barra a tentativa em série de CPF. O 429 é a mesma página neutra do núcleo.
- A app depende do Skeleton 0.37 e do Medvita Core 0.26.

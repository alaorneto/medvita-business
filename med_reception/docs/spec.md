# Recepção

A app tira o paciente da fila do balcão (#119):

- o painel de chamada da sala de espera, que não mostra o nome do paciente (#121);
- a chamada do paciente pela consulta (#122);
- o check-in pelo link da consulta ou pelo QR code da recepção (#123);
- a chegada pelo totem (#124).

## Contract

- **Serviço:** `ReceptionService` em `service_api.py`, descrito em [service-api.md](service-api.md).
- **Contêiner:** `Desk`, um por organização.
  - A recepção e os profissionais alteram a recepção, isto é, chamam os pacientes.
  - Quem só lê acompanha as chamadas.
  - Quem tem `access.manage` cadastra e revoga os dispositivos.
- **Dispositivos (#121, #124):**
  - Há três tipos: o painel (de uma sala ou de todas), o totem e o QR code da recepção.
  - Cada um é um link permanente do núcleo, sem conta de usuário. O endereço aparece uma vez, com o QR code, na resposta do cadastro.
  - Revogado, o link para na próxima atualização ou tentativa.
- **Onde fica (#229):**
  - "Painel de chamadas" é uma aba da Agenda, para quem lê a recepção: as chegadas de hoje por caminho e as chamadas do dia, com atualização a cada 30 segundos.
  - "Painéis e totens" fica em Configurações › Agenda. Cadastrar tem página própria, que mostra o endereço uma vez, e revogar pede confirmação com o que acontece. O endereço antigo da lista leva à nova.
- **Painel (#121):**
  - Mostra as chamadas de hoje da sala, a última bem grande com a sala e as anteriores embaixo, e se atualiza a cada dez segundos.
  - Cada chamada traz o número de chegada (sessão de ordem de chegada) ou as iniciais do nome que a clínica usa, e a sala.
  - Nunca mostra o nome completo nem dado clínico.
- **Chamada (#122):**
  - O botão "Chamar no painel" da consulta aparece para quem altera a recepção, quando o paciente já chegou (ou está em atendimento).
  - Chamar de novo repete a chamada no painel, na mesma linha.
  - A sala é a da consulta ou a da agenda. Sem nenhuma das duas, o painel mostra o nome da agenda.
- **Check-in pelo link (#123):**
  - Com a app Mensagens ativa e o envio ligado, o paciente recebe até três horas antes da consulta um link de uso único, válido até o fim do dia.
  - A página diz a hora da consulta e, no pé, o telefone e o endereço da clínica, sem o nome do paciente.
  - Na sessão por ordem de chegada, a resposta diz "No painel, você será chamado pelo número N" (`AppointmentNotice.arrival_number`, #227).
  - No link, "Cheguei" registra a chegada pela Agenda (`check_in_by_patient`) e gasta o link.
  - Outro dia ou uma consulta cancelada não gastam o link.
- **QR code da recepção e totem (#123, #124):**
  - O paciente digita o CPF e a data de nascimento, só com números.
  - No totem, uma etapa por vez (#229), com teclado na tela. A primeira só confere que o CPF tem 11 números e não consulta o cadastro, então não diz nada sobre o número. O CPF segue para a segunda no corpo do formulário, nunca no endereço.
  - No celular, pelo QR code, os dois ficam na mesma página, com o contato da clínica no pé também antes da identificação (#227). O totem não tem esse pé: o aparelho é da clínica, e ligar ou abrir um mapa tiraria a tela do lugar.
  - A resposta diz como o painel vai chamar (o número de chegada ou as iniciais; sem nenhum dos dois, que a pessoa pergunte na recepção), nunca o nome nem a hora da consulta.
  - O totem volta ao começo sozinho: 12 segundos depois de uma resposta e um minuto depois de uma digitação parada.
  - A chegada registrada é a da consulta do dia dele, pela Agenda.
  - Qualquer recusa tem a mesma resposta. O núcleo para o link depois de 5 recusas na hora (totem) ou 30 (QR code, que todos usam).
- **Exclusão:** nada é excluído. O dispositivo é revogado, e a chamada e o check-in ficam como estão.

## Checklist de app nova

| Item | Aqui |
|---|---|
| Perfis de acesso | Recepção, médicos e profissionais de saúde alteram a recepção (chamam); a administração cadastra os dispositivos |
| Passo de configuração | "Recepção", ordem 62 |
| Tela de administração | "Painel e totem da recepção", em Configurações › Agenda |
| Finalidade de consentimento | `med_patients.contact` para o link de check-in, pela Mensagens |
| Trava de retenção e dados do titular | Não se aplica: o check-in guarda o paciente por id, sem conteúdo; a chegada é da Agenda |
| Leitura na trilha | Não se aplica: nenhum conteúdo clínico |
| Links públicos | `panel`, `kiosk`, `desk_qr` (permanentes) e `check_in` (uso único) |
| Consumidores de evento | `med_scheduling.appointment_booked` e `appointment_rescheduled` |
| Tarefas | `med_reception.send_links`, a cada meia hora |
| Slot | `med_scheduling.appointment_actions` ("Chamar no painel", ordem 15) e `med_scheduling.tabs` ("Painel de chamadas") |
| Integração externa | Não se aplica: o envio é da Mensagens |
| Conformidade | Linha em `docs/compliance.md` |

## Acceptance

- O painel mostra o número de chegada ou as iniciais e a sala, nunca o nome completo.
- O painel abre sem sessão de usuário, e o dispositivo revogado para na próxima atualização.
- Chamar mostra a chamada no painel, e rechamar não a duplica.
- O paciente sem chegada registrada não é chamado.
- O link de check-in é de uso único e expira, e o check-in aparece na fila da Agenda.
- Sem a Mensagens, o check-in funciona pelo QR code.
- O totem identifica por CPF e data de nascimento sem listar pacientes, limita as tentativas por dispositivo, volta ao começo sozinho e, para um CPF sem consulta no dia, não revela se o paciente existe.

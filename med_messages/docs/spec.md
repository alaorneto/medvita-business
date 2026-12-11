# Mensagens

Mensagens aos pacientes sobre o próprio atendimento: lembrete, confirmação, cancelamento, vaga da lista de espera, pesquisa de satisfação e aviso de retorno. As decisões de provedor, custo e recebimento estão em [adr.md](adr.md); o contrato do serviço em [service-api.md](service-api.md).

## Contract

**Dependências.** Pacientes (contato, canal preferido e consentimento) e Agenda médica (as consultas dos avisos, a partir da #88). Todas pelo `service_api`.

**Tabelas.**

- `MessageCenter`: contêiner, um por organização.
- `Message`: uma mensagem a um paciente, derivada da central. Guarda o paciente, o tipo, a finalidade de consentimento lida, o canal, a situação, o motivo em código e o `sysid` do registro de origem (a consulta). Nunca guarda telefone, e-mail, nome nem texto.

**Quem decide se a mensagem sai (#87).** Não a app: a cada mensagem, `PatientService.contact_for` com a finalidade `med_patients.contact` do Medvita Core.

- A app não tem canal nem finalidade de consentimento próprios. O canal é o `contact_preference` do cadastro.
- Sem consentimento vivo, com tratamento restrito, paciente falecido ou anonimizado, menor sem responsável ou sem contato no canal preferido, a mensagem é gravada como "Não enviada", com o motivo em código (`CONTACT_REASONS` do Medvita Core), e nada sai.
- Com tudo certo, a mensagem entra "Na fila" com o canal. O envio (#88) chama `recheck` logo antes do provedor: uma revogação depois da fila também vale.
- O telefone e o e-mail são lidos de novo a cada envio e nunca copiados.

**Acesso.**

- **Central.** O passo "Mensagens" do assistente de configuração cria a central e dá leitura aos grupos escolhidos. Vêm marcados os dos perfis Recepção, Médico e Profissional de saúde, que o manifesto alcança pela tabela da central.
- **Histórico.** A aba "Mensagens" da página do paciente pede a leitura da central e do cadastro do paciente. É só leitura.
- **Fila.** `queue` e `recheck` são tarefas do sistema (`actor=None` em `system_context`, num job ou consumidor): uma pessoa é recusada, até o administrador.

**Situações.**

| Situação | Quando |
|---|---|
| Na fila (`queued`) | O Medvita Core deixou a mensagem sair |
| Não enviada (`blocked`) | O Medvita Core recusou; `reason` diz por quê |
| Enviada, Entregue, Lida, Falhou | O envio e os eventos do provedor (#88) |

Nada é apagado fisicamente.

**Pontos de extensão.**

- Encaixe `med_patients.tabs`: a aba "Mensagens" (`med_messages.history_tab`, ordem 60, depois das abas do cadastro).
- `register_setup_step("med_messages.center", ordem 60)` e `register_patient_data_provider("med_messages.messages")`, com a contagem por situação no relatório do titular.

## Acceptance

- A app ativa sobre os pacientes e a agenda, e o assistente de configuração cria a central.
- **Consentimento.**
  - Sem consentimento de contato, a mensagem fica "Não enviada" com `no_consent` e sem canal.
  - Com consentimento e contato no canal preferido, a mensagem entra na fila com esse canal.
  - Revogado o consentimento, as mensagens seguintes ficam "Não enviada", e a que já estava na fila passa a "Não enviada" no `recheck`.
- **Fila.** Uma pessoa não enfileira nem reconfere; a mesma chave devolve a mesma mensagem, sem decidir de novo.
- **Histórico.** A aba aparece para quem lê a central e o paciente, não mostra telefone nem e-mail, e some para quem não lê a central ou é de outra organização.

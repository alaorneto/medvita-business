# Decisões: Portal do paciente

## 1. A identidade do paciente no portal (#45)

Situação: **aceita** pelo responsável pelo produto em 20/12/2026.

### Context

O paciente não é membro da organização, e o Portal do paciente (#44) é o primeiro acesso externo da suíte: agendamento (#46), pré-consultas (#47), documentos e recibos (#48), pagamento antecipado (#49), renovação de receita (#131) e termos (#132).

**O que o núcleo oferece (Skeleton v0.34.0, `docs/portal.md`):**

- A pessoa externa usa uma conta comum, autenticada pelo allauth.
  - O vínculo dela é o `ExternalAccess` (organização, pessoa, app que a admitiu), separado de `Membership`.
  - Não ocupa assento, e a métrica de plano é `external_people`.
- **Só por convite:** não há autoinscrição.
  - `ExternalAccessService().invite(actor, email, app_label, subject_ref, idempotency_key)` manda o e-mail com um token de uso único, guardado só pelo resumo SHA-256.
  - O aceite exige conta com o **e-mail verificado igual ao convidado**.
  - Token vencido, usado, revogado ou de outra organização dá a mesma página neutra, com limite de taxa.
  - Um novo convite para o mesmo `subject_ref` revoga o aberto.
- **Admissão:** no aceite, o núcleo chama, na mesma transação, o manipulador da app (`register_external_admission`) com `access_id`, `user_id` e `subject_ref`. Se ele falhar, o aceite é desfeito.
- **Superfície:**
  - as rotas `/portal/<org>/apps/<label>/` abrem `external_context`, sem navegação de membro e sem JavaScript;
  - qualquer impedimento dá 404;
  - a organização suspensa dá 503, e a restrita fica só leitura.
- **Regra das apps:** um método `allow_external=True` autoriza pela ligação da própria app, nunca por concessão em contêiner. Ele responde igual para o que não existe e para o que não é da pessoa, e é conferido por `assert_external_contract`.
- **Fim do acesso:** revogar, desativar a pessoa ou desligar o portal fecha o portal na requisição seguinte. A eliminação da identidade preserva os acessos como histórico.
- **Avisos:** só por e-mail (`audience="external"`). Não há central de notificações no portal.

**O que o Medvita Core oferece (v0.22.0):**

- `register_portal_patients(code, resolver)`: a app que admitiu a pessoa diz por quais pacientes ela age.
- `PatientService.portal_patients`, `allow_external`: os pacientes da pessoa, só no portal.
- O cadastro tem o e-mail do paciente e os responsáveis, cada um com e-mail e a marca de representante legal.

**O que não existe:** convite ou verificação por telefone. O aceite do núcleo só confere e-mail.

### Decision

- **Convite pelo e-mail do cadastro, nunca por um endereço digitado.** Na página do paciente, quem altera o cadastro convida:
  - o próprio paciente, para o e-mail do cadastro dele;
  - ou um responsável marcado como **representante legal**, para o e-mail desse responsável.
  
  Para mudar o endereço, a recepção corrige o cadastro antes. Isso evita mandar o acesso a um endereço que ninguém conferiu.
- **A ligação é da app (`PortalLink`):**
  - **o que guarda:** organização, paciente, a quem foi o convite ("paciente" ou "responsável", com o `sysid` do responsável), o `sysid` do convite do núcleo e, depois do aceite, o `access_id`, a situação e as datas;
  - **`subject_ref`:** é o `sysid` da ligação, nunca o do paciente;
  - **no aceite:** o manipulador grava o `access_id` na ligação;
  - **o resolver do Core:** devolve os pacientes das ligações ativas daquele acesso.
- **Uma pessoa, vários pacientes.** O mesmo e-mail convidado por pacientes diferentes cai no mesmo acesso, e cada aceite acrescenta uma ligação. Assim a mãe vê os filhos de que é representante legal, cada um por um convite próprio.
- **Revogar:**
  - a recepção revoga uma ligação, e o paciente some do portal na requisição seguinte;
  - quando a última ligação do acesso é revogada, a app revoga o acesso no núcleo;
  - nada é apagado.
- **O que #45 mostra:** a página do portal lista os pacientes da pessoa (nome, código e data de nascimento, por `portal_patients`). As outras páginas vêm nas issues próprias, sempre por métodos `allow_external` que partem do resolver.
- **Base legal (LGPD):** execução de contrato (art. 7º, V) para o acesso; os dados de saúde que as próximas issues mostrarem seguem a base da app dona deles. A ligação guarda só identificadores e datas, e o e-mail fica no cadastro e no convite do núcleo. A ligação revogada é guardada como histórico, com o prazo do prontuário enquanto o paciente tiver um.
- **Fora:**
  - convite por telefone: pede verificação do número no aceite do núcleo (alaorneto/skeleton#1422), e a app o usa em #191;
  - autoinscrição: o núcleo não oferece (alaorneto/skeleton#1423); a app a usa em #192;
  - responsável sem a marca de representante legal: só com a autorização do paciente, em #193;
  - aviso ao paciente fora do e-mail do núcleo: as novidades do portal pelo `send_notice` do Medvita Core, em #194.

### Consequences

- **Para a recepção:** o convite é uma ação na página do paciente. O paciente sem e-mail no cadastro não é convidado até a recepção completar o cadastro.
- **Para o paciente:** ele cria a conta ou entra com o e-mail convidado, confirma o e-mail e vê só os pacientes ligados a ele. Um convite vencido é pedido de novo à clínica.
- **Para as próximas issues:** todo método do portal parte do resolver desta app, e nenhuma rota recebe o `sysid` de um paciente sem conferir a ligação.
- **Para a cobrança:** cada pessoa admitida conta em `external_people` no aceite.
- **A rever** se o núcleo passar a verificar telefone, ou se a suíte quiser mais de uma app admitindo pacientes no portal.

## 2. O convite pelo telefone do cadastro (#191)

Situação: **aceita** em 21/12/2026.

### Context

O ADR 1 convidava só pelo e-mail, porque o aceite do núcleo só conferia e-mail. Muitos pacientes só têm telefone com WhatsApp. O Skeleton v0.35.0 convida também pelo número (alaorneto/skeleton#1422): confirma o número com um código de 6 dígitos e deixa a entrega para um canal que a app declara.

### Decision

- O convite pelo telefone usa só o número do cadastro (paciente ou responsável), convertido para E.164; a recepção nunca digita um número.
- A entrega é do app Mensagens, pelo WhatsApp da clínica (`MessagesService.send_access`), descoberto pelo registro público de serviços, como na pré-consulta. Sem o Mensagens ativo, o convite pelo WhatsApp é recusado.
- O canal roda depois do commit no contexto de sistema da clínica (Skeleton v0.35.0), para chegar ao número e ao token da clínica e medir o consumo.
- Só a mensagem do Mensagens fica registrada, sem número, link nem código; a ligação guarda o canal.
- O envio segue o consentimento de contato do paciente, como os outros avisos.

### Consequences

- Um paciente sem e-mail entra no portal pelo WhatsApp e confirma que o número é dele.
- Cada convite e cada código custam uma mensagem de utilidade do WhatsApp da clínica.
- Fica fora: SMS (nenhum provedor declarado) e o convite por um número fora do cadastro.

## 3. A inscrição do paciente já cadastrado (#192)

Situação: **aceita** em 21/12/2026.

### Context

O ADR 1 só admitia por convite. O Skeleton v0.35.0 abre a inscrição de uma app (alaorneto/skeleton#1423): a pessoa prova o e-mail, informa o que a app pede, e o reconhecedor da app diz qual registro ela é.

### Decision

- A clínica liga a inscrição em **Pessoas externas**; desligada por padrão.
- O reconhecimento pede duas coisas: o e-mail verificado da conta, igual ao do cadastro, e a data de nascimento. O Medvita Core compara (`recognize_portal_patient`), porque a app não lê o cadastro.
- Só um paciente vivo, ativo e maior de idade, sem acesso ativo, é reconhecido. O menor entra pelo convite do representante legal; dois pacientes com o mesmo e-mail e a mesma data não são reconhecidos.
- Toda recusa é a resposta neutra do núcleo, que não diz se o paciente existe; os limites de tentativa são os do núcleo.

### Consequences

- O paciente com e-mail no cadastro entra sem pedir convite.
- Quem conhece o e-mail e a data de nascimento de alguém não entra sem a caixa de e-mail dessa pessoa.
- Fica fora: cadastrar paciente novo pela inscrição e a inscrição do responsável.

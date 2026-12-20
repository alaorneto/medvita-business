# Portal do paciente

O portal da clínica para o paciente: ele, ou o representante legal, entra por convite ao e-mail do cadastro e vê só os pacientes ligados ao acesso dele. As decisões de identidade estão em [adr.md](adr.md); o contrato do serviço em [service-api.md](service-api.md).

## Contract

**Dependências.** Pacientes (o cadastro, os responsáveis, `register_portal_patients` e `portal_patients`, o passo do assistente e o painel da página do paciente), pelo `service_api`. O acesso externo, o convite e o portal são do núcleo (`ExternalAccessService`, `docs/portal.md` do Skeleton).

**Tabelas.**

- `Portal`: contêiner, um por organização.
- `PortalLink`: a ligação de um paciente com a pessoa do portal, derivada do portal.
  - **O que guarda:** o paciente, a quem foi o convite (o paciente ou um responsável), o convite do núcleo e a validade dele, o acesso admitido e as datas.
  - **Sem dado pessoal:** nem o e-mail, que é do cadastro e do convite do núcleo.

**Acesso.**

- **Portal.** O passo "Portal do paciente" do assistente cria o portal e dá leitura e alteração aos grupos escolhidos. Vem marcado o grupo do perfil Recepção, que o manifesto alcança pela tabela do portal. Ligar o portal da organização fica com quem gerencia pessoas externas (Administração › Pessoas externas).
- **Ver as ligações.** Pede a leitura do portal e a do cadastro do paciente.
- **Convidar e revogar.** Pedem alteração no portal e no cadastro do paciente.
- **No portal.** A pessoa admitida vê só os pacientes das ligações ativas do acesso dela. O resolver da app (`register_portal_patients`) os entrega ao Medvita Core, e nenhuma concessão em contêiner é usada.

**Convite (#45).**

1. No painel "Portal do paciente" da página do paciente, quem altera convida o paciente ou um responsável marcado como **representante legal**, sempre para o e-mail do cadastro.
   - Sem e-mail, o painel mostra o motivo e não convida.
   - O paciente precisa estar ativo, sem anonimização nem restrição de tratamento.
2. A ligação nasce "convidado", e o núcleo manda o e-mail com o link de uso único, válido pelo prazo da política de pessoas externas.
   - Convidar de novo o mesmo destinatário reenvia: o núcleo revoga o convite aberto.
   - O destinatário que já tem acesso é recusado (`already_active`).
3. **No aceite:**
   - o núcleo confere o e-mail verificado da conta;
   - o manipulador de admissão da app torna a ligação "com acesso", com o `access_id`;
   - uma ligação revogada, ou já usada, desfaz o aceite.
4. **Uma pessoa, vários pacientes:** o mesmo e-mail convidado por pacientes diferentes cai no mesmo acesso, com uma ligação por paciente.
5. **Revogar:**
   - o convite aberto é revogado no núcleo;
   - com acesso, o paciente sai do portal da pessoa na requisição seguinte;
   - sem outra ligação ativa, o acesso do núcleo é revogado;
   - nada é apagado.

**Página do portal.** `/portal/<organização>/apps/med_portal/` lista os pacientes da pessoa: nome, código e data de nascimento, por `PortalService.my_patients` (`allow_external`).

**Situações da ligação.** Convidado, Convite vencido (convidado fora da validade), Com acesso e Revogado, nos cinco tons da base.

## Acceptance

- A app ativa sobre Pacientes, e o assistente cria o portal.
- Quem altera o cadastro e o portal convida o paciente e o representante legal pelo e-mail do cadastro; o responsável que não é representante legal e o cadastro sem e-mail são recusados.
- Entrar pelo convite dá acesso ao portal, e o paciente vê só o próprio cadastro.
- O representante legal de dois pacientes vê os dois; outra pessoa não vê nenhum.
- Convite usado, vencido ou de ligação revogada é recusado.
- Revogar a ligação tira o paciente do portal na requisição seguinte.
- Quem só lê o portal não convida nem revoga; o método do portal passa no `assert_external_contract` do núcleo.

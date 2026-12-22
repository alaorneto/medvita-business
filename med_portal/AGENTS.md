# med_portal: Portal do paciente

Regras do repositório: [`../AGENTS.md`](../AGENTS.md), e por ele as do núcleo e do Medvita Core. Este arquivo só traz o que é próprio desta app.

## Propósito e limites

O acesso do paciente, ou do representante legal, ao portal da clínica: o convite pelo e-mail do cadastro, a ligação com o paciente e as páginas do portal.

**Não faz:**

- convite por telefone (#191) e inscrição sem convite (#192);
- acompanhante que não é representante legal (#193);
- aviso fora do e-mail do núcleo (#194).

As outras apps entram na página inicial só pelos encaixes, sem que o Portal as conheça: o que falta fazer por `med_portal.home_tasks`, uma página própria por `med_portal.home_links` e um quadro por `med_portal.home_panels`. A regra de remarcar e cancelar é da Agenda: aqui só o link e a página.

## Tabelas

- **Contêiner:** `Portal`.
- **Derivadas:** `PortalLink`; `PortalTerm`, `PortalTermVersion` e `PortalTermAcceptance` (#132).
- **Dados pessoais:** nenhum na ligação. O e-mail é do cadastro e do convite do núcleo. A evidência do aceite guarda só identificadores (paciente, acesso e conta) e a hora.

## Invariantes

1. O convite vai só para o e-mail do cadastro (o do paciente ou o de um representante legal), nunca para um endereço da requisição.
2. Todo método do portal (`allow_external`) parte das ligações ativas do acesso da pessoa (`PortalService.my_patients`, o resolver de `register_portal_patients`) e nunca aceita o `sysid` de um paciente sem conferir a ligação.
3. Uma ligação viva (convidado ou com acesso) por paciente e destinatário (restrição do banco); revogar não apaga.
4. O e-mail, o token do convite e o dado do paciente nunca vão para log, evento, erro ou URL.
5. A versão de um termo e a evidência de um aceite nunca mudam; o aceite é da versão que a pessoa leu.

## Testes e especificação

- Testes: `python -m pytest med_portal/tests -q -n auto` a partir da raiz, com o ambiente de `docs/development.md`. O aceite passa pela rota do núcleo (`/portal/invite/<org>/<token>/`) com o token do e-mail de teste.
- Especificação em `docs/spec.md`, decisões em `docs/adr.md` e contrato em `docs/service-api.md`.

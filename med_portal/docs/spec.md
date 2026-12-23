# Portal do paciente

O portal da clínica para o paciente: ele, ou o representante legal, entra por convite ao e-mail do cadastro e vê só os pacientes ligados ao acesso dele. As decisões de identidade estão em [adr.md](adr.md); o contrato do serviço em [service-api.md](service-api.md).

## Contract

**Dependências.** Pacientes (o cadastro, os responsáveis, `register_portal_patients` e `portal_patients`, as finalidades e o consentimento no portal, o aviso no canal preferido, a área de configuração e o painel da página do paciente), Agenda (a marcação online), Financeiro (os recibos) e Prontuário (os documentos emitidos), pelo `service_api` e pelos eventos. O acesso externo, o convite e o portal são do núcleo (`ExternalAccessService`, `docs/portal.md` do Skeleton).

**Tabelas.**

- `Portal`: contêiner, um por organização.
- `PortalTerm`, `PortalTermVersion` e `PortalTermAcceptance` (#132): o termo de uma finalidade de consentimento, as versões do texto, que nunca mudam, e a evidência de cada aceite, derivados do portal.
- `PortalLink`: a ligação de um paciente com a pessoa do portal, derivada do portal.
  - **O que guarda:** o paciente, a quem foi o convite (o paciente, o representante legal ou um acompanhante), o convite do núcleo e a validade dele, o acesso admitido e as datas; do acompanhante, os escopos, quem da clínica registrou a autorização do paciente e quando, e quem revogou (um membro ou o paciente, no portal).
  - **Sem dado pessoal:** nem o e-mail, que é do cadastro e do convite do núcleo.

**Acesso.**

- **Portal.** Configurações › Mensagens e portal › Portal cria o portal e dá leitura e alteração aos grupos escolhidos. Vem marcado o grupo do perfil Recepção, que o manifesto alcança pela tabela do portal. Ligar o portal da organização fica com quem gerencia pessoas externas (Administração › Pessoas externas); a página leva até lá. Não é passo do assistente da clínica (#227): "Agora não" sai sem gravar, e a clínica atende sem o portal.
- **Ver as ligações.** Pede a leitura do portal e a do cadastro do paciente.
- **Convidar e revogar.** Pedem alteração no portal e no cadastro do paciente.
- **No portal.** A pessoa admitida vê só os pacientes das ligações ativas do acesso dela. O resolver da app (`register_portal_patients`) os entrega ao Medvita Core, e nenhuma concessão em contêiner é usada.

**Convite (#45).**

1. No painel "Portal do paciente" da página do paciente, quem altera convida o paciente ou um responsável marcado como **representante legal**, sempre para o e-mail (ou, pelo WhatsApp, o telefone) do cadastro.
   - Sem e-mail, o painel mostra o motivo e não convida.
   - O paciente precisa estar ativo, sem anonimização nem restrição de tratamento.
2. A ligação nasce "convidado", e o núcleo manda o e-mail com o link de uso único, válido pelo prazo da política de pessoas externas.
   - Convidar de novo o mesmo destinatário reenvia: o núcleo revoga o convite aberto.
   - O destinatário que já tem acesso é recusado (`already_active`).
3. **No aceite:**
   - o núcleo confere o e-mail verificado da conta;
   - o manipulador de admissão da app torna a ligação "com acesso", com o `access_id`;
   - uma ligação revogada, ou já usada, desfaz o aceite.
4. **Pelo telefone (#191).** Com o app Mensagens ativo, o painel oferece "E-mail" ou "WhatsApp" para quem tem o contato no cadastro:
   - o número é sempre o do cadastro (do paciente ou do responsável), em E.164, nunca um digitado; sem telefone ou sem o Mensagens ativo, o convite pelo WhatsApp é recusado;
   - o núcleo manda o link e, na página do convite, o código de 6 dígitos pelo canal da app (`register_external_phone_channel`), que roda depois do commit no contexto de sistema da clínica e entrega por `MessagesService.send_access` com os modelos `med_portal.phone_invitation` e `med_portal.phone_code`;
   - só entra quem confirma o número com o código, na conta que o pediu; o número, o link e o código não ficam em lugar nenhum daqui (a mensagem do Mensagens guarda só o tipo, o canal e a situação);
   - a ligação guarda só o canal (`email` ou `phone`), e o painel mostra "por WhatsApp";
   - o envio segue o consentimento de contato do paciente (`med_patients.contact`) e conta no medidor do WhatsApp; uma falha do provedor não é tentada de novo: a pessoa pede outro código.
5. **Uma pessoa, vários pacientes:** o mesmo e-mail convidado por pacientes diferentes cai no mesmo acesso, com uma ligação por paciente.
6. **Revogar:**
   - o convite aberto é revogado no núcleo;
   - com acesso, o paciente sai do portal da pessoa na requisição seguinte;
   - sem outra ligação ativa, o acesso do núcleo é revogado;
   - nada é apagado.

**Inscrição pelo portal (#192).** O paciente já cadastrado pode entrar sem convite quando a clínica abre a inscrição do Portal do paciente em **Pessoas externas** (desligada por padrão):

- a página é a do núcleo (`/portal/signup/<org>/med_portal/`): a pessoa entra ou cria a conta, confirma o e-mail e informa a data de nascimento;
- o reconhecedor da app pede ao Medvita Core o paciente do e-mail verificado e da data (`PatientService.recognize_portal_patient`, em `system_context`): só um paciente vivo, ativo, maior de idade e sem acesso ativo é reconhecido; nenhum, dois (gêmeos com o mesmo e-mail), menor de idade ou já com acesso dão a mesma resposta neutra do núcleo;
- o reconhecido ganha a ligação ativa do paciente (ou o convite aberto dele vira esse acesso), com o canal `signup`; o responsável segue por convite;
- a data informada vai só para o reconhecedor: nunca para o banco, o log ou a URL; a revogação pela clínica fecha também o acesso do núcleo.

**Acompanhante (#193).**

1. O paciente maior de idade (pela data de nascimento do cadastro) pode autorizar, na clínica, um responsável que não é o representante legal a acompanhá-lo no portal: o cônjuge, um filho, um cuidador.
2. No painel da página do paciente, quem altera marca o que o acompanhante vê (agenda, documentos, recibos) e convida. A ligação grava os escopos, quem registrou a autorização e quando; sem escopo, ou para paciente menor ou sem data de nascimento, o convite é recusado.
3. O resolver entrega ao Medvita Core o par (paciente, escopos), e cada leitura do portal pede o seu escopo (`PatientService.portal_patients(scope=...)`). O acompanhante nunca age pelo paciente (escopo `act`): não marca consulta, não responde pré-consulta, não aceita termo, não pede renovação de receita.
4. Na página inicial, o paciente acompanhado aparece com "Você acompanha este paciente.", sem os botões de remarcar, cancelar, marcar ou entrar na teleconsulta. O paciente, ou o representante, vê os acompanhantes em "Acompanhantes" (`acompanhantes/`), com o que cada um vê, e retira o acesso; a clínica também revoga pelo painel. Mudar os escopos é revogar e convidar de novo: a autorização é sempre a registrada.

**Página inicial (#227).** `/portal/<organização>/apps/med_portal/` abre no que a pessoa precisa agora:

1. **A próxima consulta** de quem ela pode ver a agenda: o dia, a hora, o profissional e o local, no relógio da clínica. Com pagamento pendente, o quadro diz o valor, o prazo e o que acontece sem ele, com "Pagar agora". Na hora da teleconsulta, "Entrar na sala" vai para o topo. Sem consulta, a página diz isso e oferece "Marcar consulta".
2. **O que falta fazer:** o pagamento, a pré-consulta e os termos, cada um com o seu botão. Vem das apps ativas pelo encaixe `med_portal.home_tasks` ([contrato](service-api.md#encaixes-oferecidos)); o Portal não conhece nenhuma delas.
3. **As outras consultas,** cada uma com a página própria (`consultas/<consulta>/`), e **os documentos dos últimos 14 dias.** O Portal não sabe o que a pessoa já leu, por isso "recentes", e não "novos".
4. **Outros serviços:** só os cartões que levam a uma página que existe.

O nome do paciente só aparece quando a pessoa vê mais de um, ou não é ela mesma.

**Remarcar e cancelar (#227).** Os botões do quadro pedem ao Portal um link público curto da própria pessoa (`change_link`): 30 minutos, nunca depois do começo da consulta, e uma resposta só. A página do link:

- diz o que acontece antes de confirmar: o horário fica livre para outra pessoa, e o que já foi pago é com a clínica;
- confere de novo a ligação, que não pode ser de acompanhante, e a consulta do paciente;
- recusa a resposta quando a consulta mudou depois que a página abriu, ou quando o horário escolhido foi ocupado;
- grava pela Agenda, com as regras dela: `cancel_by_patient` e `reschedule_by_patient`, e só os horários publicados.

"Remarcar" não aparece para agenda ou tipo que a clínica não publica, nem enquanto a consulta espera o pagamento antecipado, cujo prazo é do horário marcado.

**Marcar (#46, #227).** Dois passos: o que marcar e o horário. O segundo mostra uma semana por vez, e o botão diz para quem, o dia e a hora ("Marcar para Pedro: 22/12, às 09:00"). Quem representa mais de um paciente escolhe para quem é, com o que ela é de cada um e a idade. Depois de marcar, a página inicial diz que o horário está reservado e, com pagamento antecipado, até quando pagar.

**Pagamento antecipado (#49).** É do Pagamento online: numa agenda que o pede, a consulta marcada aqui só é confirmada depois do pagamento (`med_online_payments/docs/spec.md`). O Portal não sabe de pagamento.

**Recibos (#48).** "Recibos" (`recibos/`) lista os recibos dos pacientes da pessoa, do mais recente ao mais antigo, até 50, por `FinanceService.portal_receipts`. Cada um abre a segunda via (`recibos/<recibo>/`), relida a cada pedido por `portal_receipt`, com "Salvar ou imprimir" e a explicação para o celular; a lista mostra primeiro o valor e a data, e a situação só quando o recibo foi anulado. Recibo de outro paciente responde como inexistente.

**Documentos (#198).** "Documentos" (`documentos/`) lista os documentos emitidos dos pacientes cuja ligação tem o escopo `documentos`, do mais recente ao mais antigo, até 50, por `RecordsService.portal_documents`:

- cada um mostra primeiro o título e o dia (no relógio da clínica), depois o profissional, o paciente e o código, nunca o texto;
- "Baixar PDF" (`documentos/<documento>/<pdf>/`) pede ao Medvita Core o endereço do download do portal (`portal_document_url`, que grava a impressão na trilha do prontuário com a origem `portal`) e redireciona para ele; o PDF assinado vem marcado "Assinado" e tem a preferência;
- o núcleo pergunta de novo ao Prontuário a cada download: rascunho, documento substituído, de outro paciente ou de uma ligação revogada responde 404, e o endereço só leva `sysid`s;
- enquanto não há PDF, o documento aparece com "PDF ainda não gerado pela clínica.": a página não mostra o texto, então é o PDF que o paciente lê.

O Receita Saúde não tem PDF aqui: o recibo é emitido e guardado no sistema da Receita Federal, onde o paciente o consulta.

**Aviso de novidade (#194).** Um recibo emitido no caixa (`med_finance.receipt_issued`) ou um documento do prontuário com o PDF pronto vira um aviso ao paciente, no canal preferido do cadastro, por `PatientService.send_notice` (finalidade `med_patients.contact`, que confere o contato e o consentimento a cada aviso):

- só para o paciente com uma ligação ativa (dele, do representante ou de um acompanhante);
- o texto diz só que há um recibo ou um documento novo no portal e o endereço da página que o lista (Documentos ou Recibos, por `ExternalAccessService.portal_url`), nunca o tipo do documento, o valor ou um nome;
- um aviso por recibo ou documento (a chave é o registro); a falha do provedor não é tentada de novo: o portal já mostra a novidade;
- **o documento é avisado quando há o que abrir (#227).** Na emissão (`med_records.document_issued`), um job pede o PDF como quem emitiu, se ninguém o pediu; o pedido fica na trilha do prontuário em nome dele. Todo pedido de PDF (`med_records.document_pdf_requested`) leva a outro job, que espera o PDF ficar pronto por até 6 tentativas, cerca de 15 minutos. Se só há PDF com falha, ninguém é avisado, e um novo pedido da clínica recomeça a espera. Sem acesso ativo ao portal, nada disso roda;
- a pré-consulta não ganha aviso daqui: o pedido já vai ao paciente com o link dele.

**Contato da clínica (#227).** Toda página do portal, e a do link que remarca ou cancela, termina com "Falar com a clínica" (o telefone, para ligar) e "Como chegar" (o endereço num mapa), do cadastro da Agenda. Sem telefone nem endereço, o pé não aparece. Com mais de uma unidade, a página do link mostra a da consulta, e as do portal mostram todas, porque a Agenda não diz ao portal a unidade de cada consulta. A segunda via do recibo é impressa sem ele.

**Termos e consentimentos (#132).**

1. Em Configurações › Mensagens e portal › Termos, com "Novo termo", quem altera o portal escreve um termo para uma finalidade de consentimento do cadastro (uma por finalidade), com título e texto. O termo nasce na versão 1.
2. Mudar o texto publica uma versão nova, e o portal pede o aceite de novo; a página avisa antes ("Quem já aceitou precisará aceitar a versão nova."). O mesmo texto não muda a versão. Desativar o termo faz o portal parar de pedi-lo, e os aceites ficam.
3. No portal, "O que falta fazer" da página inicial lista, para cada paciente da pessoa, os termos ativos ainda não aceitos na versão atual. A página do termo mostra o texto, diz por quem é o aceite e pede "Li o termo e aceito" ao lado do botão.
4. O aceite grava a evidência e o consentimento no cadastro:
   - **a evidência:** a versão, o paciente, o acesso externo e a conta de quem aceitou (o paciente ou o representante legal), a hora e o resumo SHA-256 do texto;
   - **o consentimento:** `PatientService.grant_consent_in_portal`, com `collected_via="portal"`, o número da versão e, na nota, o registro da evidência. A versão nova revoga o consentimento da versão anterior.
5. A página aberta antes de uma versão nova recusa o aceite (`term_changed`): ninguém aceita um texto que não viu.

**Situações da ligação.** Convidado, Convite vencido (convidado fora da validade), Com acesso e Revogado, nos cinco tons da base.

## Acceptance

- A app ativa sobre Pacientes, e a aba Portal da configuração cria o portal, sem ser passo do assistente.
- Quem altera o cadastro e o portal convida o paciente e o representante legal pelo e-mail do cadastro; o responsável que não é representante legal e o cadastro sem e-mail são recusados.
- Entrar pelo convite dá acesso ao portal, e o paciente vê só o próprio cadastro.
- O representante legal de dois pacientes vê os dois; outra pessoa não vê nenhum.
- Convite usado, vencido ou de ligação revogada é recusado.
- Revogar a ligação tira o paciente do portal na requisição seguinte.
- Quem só lê o portal não convida nem revoga; o método do portal passa no `assert_external_contract` do núcleo.
- A pessoa vê e abre só os recibos dos pacientes ligados; o recibo de outro paciente e o membro da clínica recebem 404.
- Os documentos emitidos dos pacientes da pessoa (com o escopo `documentos`) são listados e baixados pelo download do portal do núcleo; o de outro paciente, o rascunho e o substituído respondem 404, e cada download fica na trilha do prontuário.
- O recibo ou o documento novo do paciente com acesso vira um aviso no canal preferido, só com o endereço do portal; sem acesso ou com o acesso revogado, nada vai.
- Com a inscrição aberta, só o paciente adulto do e-mail verificado e da data de nascimento do cadastro entra sozinho; qualquer outro vê a resposta neutra.
- O acompanhante é convidado só com escopos e para paciente maior de idade; vê só o que foi escolhido, não marca nem aceita termo, e o paciente o retira no portal.
- A página inicial abre na próxima consulta e no que falta fazer, com as linhas e os cartões das apps ativas; a pré-consulta pendente do paciente ligado aparece nela.
- Quem age pelo paciente remarca ou cancela pelo portal, com as regras da Agenda; o acompanhante, outra pessoa e a página aberta antes de uma mudança são recusados.
- Uma app de outro repositório oferece a página dela na página inicial só pelo encaixe.
- O aceite de um termo grava a versão, a hora, o acesso e o resumo do texto, e cria o consentimento no cadastro; termo alterado pede novo aceite, e o aceite de uma página antiga é recusado.

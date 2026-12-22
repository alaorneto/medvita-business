# Telemedicina

A teleconsulta conforme a Resolução CFM 2.314/2022 (#17), no grupo **Atendimento** do trilho. As decisões estão em [adr.md](adr.md); o contrato do serviço, em [service-api.md](service-api.md).

## Contract

**Dependências.** Pacientes (consentimento, aviso ao paciente, fuso e assistente de configuração), Agenda médica (os eventos das consultas, a consulta, a agenda e a chegada) e Prontuário (o rascunho, a seção e os documentos). A Prescrição é usada pelo registro de serviços, quando ativa.

**Tabelas.**

- `Telehealth`: contêiner, um por organização. É criado no assistente de configuração (passo "Telemedicina", ordem 64) e dado à recepção e aos profissionais.
- `Room`: a sala de uma consulta. Guarda:
  - a consulta, o paciente e a agenda pelo `sysid`;
  - o início e o fim;
  - o nome aleatório no provedor;
  - a situação (aberta ou fechada, com o motivo);
  - o link do paciente (o id, nunca o token) e o envio;
  - o aceite do termo (hora e versão) e o consentimento;
  - as entradas;
  - o atendimento onde foi registrada.
- `SentDocument`: um documento enviado depois da chamada: o documento, o link, a validade, se é assinado, o envio, o canal e quem enviou.

**A sala (#19).**

- Os eventos `med_scheduling.appointment_*` mantêm a sala:
  - uma consulta de modalidade "teleconsulta" ganha a sala;
  - a remarcada muda o horário e revoga o link já enviado;
  - a cancelada ou passada a presencial fecha a sala e revoga o link.
- Um evento repetido ou atrasado não muda nada (pela revisão).
- A sala recebe de 15 minutos antes do início a 60 minutos depois do fim.
- **Envio do link:** a cada 15 minutos, o link vai ao paciente, três horas antes, pelo aviso do Medvita Core. Se não houver contato ou consentimento, nada vai, e a clínica gera o link na página da sala.

**A entrada.**

- **Profissional:** só o profissional da agenda entra, pela ação "Entrar na teleconsulta" da consulta ou da página da sala.
- **Paciente:** entra pelo link: vê a clínica, o horário e o termo, marca que concorda e entra.
- **Fora da janela:** a página diz quando a sala abre ou que ela terminou.

**O termo (#20).** É aceito a cada teleconsulta, antes de entrar, e guardado:

- na sala;
- no consentimento do Medvita Core (`med_telehealth.teleconsultation`, `collected_via="link"`);
- no prontuário.

**O prontuário (#21).**

- A seção "Teleconsulta" vai para o rascunho do profissional, criado pela consulta quando preciso. Ela traz a plataforma, o aceite do termo com a hora e a versão, e as entradas.
- Ela é escrita quando ele entra e atualizada pela página da sala.
- O profissional a assina com o atendimento.

**Os documentos (#22).**

- A página da sala lista os documentos do paciente emitidos desde a abertura.
- "Enviar ao paciente" manda o PDF (o assinado com ICP-Brasil, quando há):
  - a receita pela Prescrição;
  - os outros por um link de 30 dias desta app.
- O documento emitido na teleconsulta diz no fim do texto, dentro do selo, "Documento emitido por telemedicina (Resolução CFM nº 2.314/2022)." (art. 13, #216). Isso vale para o documento do atendimento da sala, ou para o emitido enquanto a sala aberta recebe entradas, e só quando quem emite é o profissional da agenda. Quem põe a linha é a nota de documento do Prontuário (`register_document_note`, alaorneto/medvita-core#445). A receita da Prescrição também recebe a linha.

**O portal (#133).**

- A página inicial do portal diz quando a sala abre e, com ela aberta, mostra "Entrar na sala" no topo (`med_portal.home_tasks`), só a quem age pelo paciente: o acompanhante vê a consulta e não entra, porque o termo da sala é do paciente (#227).
- "Entrar na sala" abre a mesma página do link, por um link de 30 minutos.

**Registros:**

- os links públicos `patient`, `professional` e `document`;
- os consumidores `med_telehealth.room_on_<evento>`;
- o job `med_telehealth.send_links`;
- as ações da consulta "Entrar na teleconsulta" e "Sala da teleconsulta";
- o quadro do portal;
- o tipo de seção, a finalidade de consentimento, o domínio de situação `med_telehealth.room` e o passo do assistente;
- a nota de documento `med_telehealth.issued_remotely`.

## Acceptance

- Consulta marcada como teleconsulta tem sala; presencial não.
- O documento emitido pelo profissional na teleconsulta traz a linha de telemedicina; o emitido depois da janela ou numa consulta presencial, não.
- Link vencido, revogado ou de sala fechada recebe a página neutra ou "indisponível".
- O paciente só entra depois de aceitar o termo naquela teleconsulta; o aceite fica na sala, no consentimento e no prontuário.
- Só o profissional da agenda entra como responsável pela sala.
- A credencial do provedor nunca é guardada, e o nome da sala não aparece em página nem em DTO.
- Cancelada ou passada a presencial, a sala fecha e o link para.
- O documento emitido na teleconsulta chega ao paciente pelo link, assinado quando há assinatura.

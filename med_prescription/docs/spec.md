# Prescrição

A receita estruturada do prontuário. O médico monta a receita com os medicamentos do catálogo da Anvisa ou digitados, a apresentação, a quantidade, a via e a posologia, a partir dos medicamentos em uso do paciente. A receita é emitida como documento do prontuário e assinada com ICP-Brasil pela Assinatura digital. A escolha da base de medicamentos está em [adr.md](adr.md); o contrato do serviço, em [service-api.md](service-api.md).

## Contract

**Dependências.** Pacientes (o assistente de configuração e o cabeçalho do paciente) e Prontuário (o prontuário, os medicamentos em uso, as alergias e o documento clínico) e Agenda médica (o telefone e o endereço da clínica nas páginas do paciente), pelo `service_api`. A Assinatura digital não é dependência declarada: ela assina o documento emitido pelo painel dela na página do documento (#97). Sem ela ativa, a receita emitida é selada pelo Prontuário e impressa para a assinatura à mão.

**Tabelas.**

- `MedicationProduct`: o catálogo de medicamentos, global, escrito só por `load_medications`. Um produto com registro ativo na Anvisa, por produto e princípio ativo, com a categoria regulatória, a classe terapêutica, as formas e a restrição de prescrição das apresentações. Um produto que sai do arquivo numa carga nova fica `listed=False`: some da busca e fica na tabela.
- `ControlledSubstance`: as substâncias do Anexo I da Portaria SVS/MS 344/1998, global, escrita só por `load_controlled_substances`. Cada uma com a lista, os outros nomes, a regra (`special`, `limit`, `notification`, `proscribed` ou `common`) e a nota do adendo que a decide. Uma substância que sai numa RDC nova fica `listed=False`: deixa de decidir a receita e fica na tabela.
- `PrescriptionFavorite`: um favorito (um item) ou protocolo (vários) de um médico (#134), derivado do receituário. Guarda o dono, o nome e os itens, no formato dos da receita. Não guarda paciente, prontuário nem receita. Arquivado, sai da lista e fica na tabela.
- `RenewalRequest` (#131): o pedido de renovação de uma receita emitida, feito no portal do paciente, derivado do receituário. Guarda a receita de origem, o paciente, o autor dela, a conta e o acesso do portal de quem pediu (o paciente ou o representante legal), a mensagem (até 300 caracteres, dado de saúde em `sensitive_fields`), a situação (`pending`, `approved` ou `refused`), quem decidiu e quando, o motivo da recusa e a receita nova da aprovação. Um pedido pendente por receita.
- `PrescriptionPad`: contêiner, um por organização, criado pelo assistente. Quem o altera prescreve; quem o lê vê as receitas dos prontuários que lê.
- `Prescription`: uma receita de um prontuário, derivada do receituário. Guarda o prontuário, o paciente, o autor, o atendimento em que nasceu (`encounter_id`, imutável, vazio na receita feita direto no prontuário, #230), a situação (`draft` ou `issued`), o tipo (`common` ou `special`), a justificativa do art. 60 da Portaria 344 (dado de saúde, em `sensitive_fields`), os itens (`items`, dado de saúde em `sensitive_fields`) e o documento clínico que a leva. Emitida, guarda também o `sysid` do link do paciente (#104), a validade dele e a data e o canal do envio; nunca o link nem o endereço de e-mail.

**Acesso.** O receituário decide quem prescreve; o prontuário decide em qual paciente. O serviço pergunta ao `RecordsService` a cada chamada:

- ler uma receita pede leitura do receituário e do arquivo do prontuário, e a leitura vai para a trilha do prontuário (`record_read`);
- o rascunho é só do autor: outra pessoa não o vê nem o altera;
- prescrever pede alteração no receituário e escrita no prontuário.

**Perfis.** O Médico recebe leitura e alteração do receituário, e o Profissional de saúde só leitura. Recepção, Financeiro e Administrador da clínica não recebem nada: a receita é conteúdo clínico.

**Receita.**

1. **Nova receita** fica no cabeçalho da aba Prontuário do paciente e, com o atendimento aberto, no quadro "Receita" ao lado do rascunho. A página abre em branco e nada é gravado até o primeiro "Salvar", "Acrescentar", "Incluir" ou "Revisar" (#230): quem abre e volta não deixa rascunho.
2. Na página da receita, cada item tem medicamento (obrigatório), apresentação, quantidade, via e posologia (obrigatória). O item vem de três lugares: digitado; dos **medicamentos em uso** do prontuário, com nome, dose, via e frequência; ou do **catálogo**, buscado por produto ou princípio ativo. Até 20 itens. Todo botão grava o que foi digitado: **Acrescentar medicamento** abre mais um sem salvar antes, e **Retirar** tira só o dele. A justificativa do art. 60 aparece só na receita de controle especial.
3. **Revisar e emitir** cria o rascunho do documento clínico `med_prescription.prescription` no prontuário. O texto traz o paciente e os itens agrupados por via ("Uso oral"), numerados, com a posologia. A página mostra esse texto e as alergias ativas que ele cita, pela comparação do Prontuário. Só há o que marcar quando há aviso: uma alergia citada ou um limite de adendo.
4. **Emitir a receita** emite o documento pelo Prontuário, com a confirmação de cada alergia citada. Ele fica selado, com o profissional e o conselho do autor, e publica o `med_records.document_issued`. A receita passa a `issued` e não muda mais: a correção é substituir o documento (item 7). O PDF é pedido na hora.
5. Feita dentro do atendimento, a emissão volta a ele, onde estão Imprimir e Enviar; fora dele, leva à página do documento, com imprimir, assinar e enviar.
6. Na página do documento, o autor assina com ICP-Brasil, pelo painel da Assinatura digital.
7. **Substituir documento**, na página do documento, abre "Substituir a receita" (#230). O botão começa um rascunho com os mesmos medicamentos, que passa por revisão e emissão com os mesmos avisos e regras. A receita antiga vale até a nova ser emitida; depois consta como substituída, o link dela deixa de funcionar e ela não é mais enviada. Substitui quem a emitiu ou quem gere o acesso do arquivo, e prescreve. Cada pessoa tem um só rascunho de substituição por documento, e só a primeira substituta emitida vale.
8. O documento "Receita" só é escrito nestas páginas: ele não aparece em "Novo documento", "Outro documento" nem nos modelos de texto, e as páginas comuns do Prontuário trazem para cá (alaorneto/medvita-core#477). Um rascunho escrito antes no editor comum, sem receita, abre só para leitura, com "Nova receita" como caminho: ele nunca é emitido.

**Rascunhos (#230).** A receita em rascunho do autor aparece em Prontuário › Meus rascunhos, com o paciente e quantos medicamentos, nunca quais. Um rascunho sem medicamento não aparece. Na conferência antes de assinar o atendimento, um aviso diz que a receita dele ainda está em rascunho: a assinatura do atendimento não a emite.

Receita sem item é recusada na revisão e na emissão.

**Alertas (#103).** São avisos para o médico conferir:

- **Alergia:** o alerta é o do Prontuário, com a mesma regra e o mesmo texto, sem regra paralela. Na revisão, o documento da receita é comparado com as alergias ativas do paciente (`document_allergy_alerts`: a substância em palavra inteira, sem acento nem caixa). A página mostra cada alergia citada, com a gravidade e a reação. Na emissão, o médico marca cada uma, e a confirmação fica registrada no documento: o alerta não impede a emissão. Enquanto escreve, o médico vê as alergias ativas na faixa clínica da página. Um alerta por item, já na edição, pediria ao Medvita Core uma comparação de texto no `service_api`, que ele ainda não oferece.
- **Medicamento duplicado:** cada item do rascunho é comparado com os medicamentos em uso do prontuário (`RecordsService().medications`, situação "em uso"). A comparação usa o nome do medicamento e o princípio ativo do catálogo, em palavras inteiras, sem acento nem caixa, nos dois sentidos: "Losartana potássica 50 mg" e "Losartana" são o mesmo. O item mostra o medicamento em uso, com dose, via e frequência, na edição e na revisão. É informativo e não impede a emissão: renovar um medicamento de uso contínuo é o caso comum.
- **Interação medicamentosa:** fica fora. Nenhuma das bases escolhidas na #102 a traz (`docs/adr.md`).

**Receita de controle especial (#101).** Cada item é comparado, pelo nome do medicamento e pelo princípio ativo do catálogo, com as substâncias das listas, em palavra inteira, sem acento nem caixa: o sal ("cloridrato de sertralina") cita a substância. A página mostra, em cada item, a substância, a lista e a nota do adendo, e diz que a conferência é do médico. A regra mais estrita dos itens decide:

| Regra | De onde vem | O que a receita faz |
|---|---|---|
| `special` | Listas C1 e C5; adendos de fenobarbital, metilfenobarbital, barbital, barbexaclona (B1, adendo 2) e perampanel (B1, adendo 9) | Sai como Receita de Controle Especial, mesmo com receita comum marcada |
| `limit` | Adendos com limite: codeína e afins, tramadol, dextropropoxifeno, nalbufina e propiram (A2, adendos 2 a 6); difenoxilato, ópio, oxicodona e buprenorfina (A1, adendos 2, 3, 5 e 8); produtos de Cannabis com até 0,2% de THC (A3, adendo 12) | Receita de Controle Especial; na emissão, o médico confirma que cada item está dentro do limite do adendo, porque acima dele a receita é a notificação |
| `notification` | Listas A1, A2, A3, B1, B2, C2 e C3 | Não é emitida aqui: a notificação de receita é do talonário oficial, em papel (arts. 35 a 50) |
| `proscribed` | Listas E e F | Recusada: uso proscrito no Brasil |
| `common` | Carisoprodol (B1, adendo 16), loperamida (C1, adendo 2) e as substâncias das listas C2 e C5 em uso tópico (adendo 2 de cada uma) | Receita comum |

O médico também pode marcar a receita de controle especial para um medicamento que a comparação não encontrou. A receita de controle especial segue a Portaria SVS/MS 344/1998:

- duas vias no mesmo documento, cada uma com os dizeres "1ª via - Retenção da Farmácia ou Drogaria" e "2ª via - Orientação ao Paciente" (art. 52);
- o nome e o endereço completo do paciente, lidos do cadastro na emissão (art. 55, b): sem rua e cidade no cadastro, a revisão é recusada;
- a quantidade de cada item em algarismos e por extenso, como "30 (trinta) comprimidos" (art. 52, § 1º): sem isso, o item é recusado;
- a validade de 30 dias escrita na receita (art. 52, § 1º);
- os blocos de identificação do comprador e do fornecedor, em branco, que a farmácia preenche (Anexo XVII);
- no máximo três substâncias da lista C1 (art. 57); acima disso, a receita pede a justificativa com o CID ou o diagnóstico (art. 60), escrita nas duas vias. A justificativa também serve aos 60 dias de tratamento e é dado de saúde, como os itens.

O emitente, o conselho e a data vêm do documento do Prontuário (art. 55, a, d), e a assinatura, do painel da Assinatura digital. A receita de controle especial não tem numeração oficial: só as notificações têm talonário numerado pela vigilância. O limite de 60 dias de tratamento e de 5 ampolas por substância (art. 59) é do médico, que escreve a quantidade e, acima dele, a justificativa; a app não o calcula. Com mais de 20.000 caracteres nas duas vias, a revisão pede para dividir a receita.

**Favoritos e protocolos (#134).** Na página da receita em edição:

- **Salvar:** "Salvar como favorito" grava os itens da receita com um nome. Um item é um favorito; vários, um protocolo.
- **Aplicar:** "Aplicar", ao lado da receita, soma os itens do favorito depois dos da receita. Um item igual, campo a campo, a um que já está nela não se repete, e a soma vale até 20 itens. O médico confere a quantidade e a posologia antes de emitir.
- **Posse:** o favorito é só de quem o salvou. Outro médico não o vê, não o aplica nem o arquiva; quem não prescreve não tem favoritos.
- **Arquivar:** em Prontuário › Modelos › Receitas favoritas (#230). O favorito arquivado sai da lista e fica guardado, sem exclusão física.
- **Limite:** até 100 favoritos ativos por médico.
- **Conteúdo:** o favorito guarda só o que foi prescrito, sem dado do paciente. As regras da receita (listas de controle, alergias, duplicidade) valem na receita em que ele é aplicado.

**Envio ao paciente e conferência pela farmácia (#104).** O painel "Entregar ao paciente" (encaixe `med_records.document_panels`) aparece no documento de uma receita emitida. Quem prescreve no receituário usa "Enviar ao paciente":

- **O PDF.** A app escolhe o PDF mais novo assinado com ICP-Brasil, o que o núcleo derivou do original (`derived_from`); sem ele, o PDF mais novo do documento. Sem PDF disponível, ela pede o PDF ao Prontuário e recusa o envio até o núcleo gerá-lo (`pdf_pending`). A página avisa quando o link entrega o PDF ainda sem assinatura.
- **O link.** É um link público do núcleo (escopo `download`), com validade de 30 dias, a validade da receita de controle especial. O núcleo guarda só o digest do token e, a cada abertura, entrega o PDF conferido com o selo. A app confere também que a receita segue emitida e que o link é o último dela: link vencido, revogado ou substituído cai numa página neutra, sem paciente nem medicamento; quando é a app que recusa, ela traz no pé o contato da clínica (#227). Um link novo revoga o anterior; "Revogar o link" o desfaz na hora. O endereço é `/l/<organização>/<token>/`, sem dado pessoal.
- **O envio (#183).** Ele vai pelo `PatientService.send_notice` do Medvita Core, com a finalidade `med_patients.contact`. O Medvita Core confere o contato, o consentimento e o responsável legal, e entrega pelo canal preferido do paciente: o e-mail pelo `MailService` do núcleo, com o assunto "Aviso da clínica", e o WhatsApp pela Mensagens, quando ela está ativa (#184). A Prescrição não depende da Mensagens nem lê o telefone ou o e-mail: de `contact_for` ela usa só o primeiro nome, para a saudação. O aviso leva só o primeiro nome, o link e a validade, nunca medicamento ou diagnóstico. A chave `med_prescription:link:<sysid do link>` torna o pedido repetido inofensivo.
- **Sem envio.** Sem consentimento, sem quem entregue pelo canal (`no_sender`, como o telefone, ou o WhatsApp sem a Mensagens) ou com o envio recusado na hora (`send_failed`), nada sai. A página mostra o link uma vez, sem cache, para quem prescreve entregá-lo, e diz o motivo. O painel diz por qual canal o link foi.
- **A farmácia** confere a assinatura pela página de verificação impressa no PDF assinado (#98) e pelo Validar do ITI. A dispensação não é registrada aqui.

**Listas de controle.** O pacote traz `refdata/controlados_rdc_1036_2026.csv`, extraído do anexo da RDC 1.036/2026 (atualização 101 do Anexo I) por `tools/refdata_controlled.py`. A ferramenta lê o texto oficial e aplica os adendos, escritos nela com o número de cada um. As listas D1 e D2 ficam fora. A carga é igual à do catálogo, com `load_controlled_substances <arquivo.csv> --version RDC-<número>-<ano>`. A revisão do arquivo por farmacêutico ou médico, pedida pelo ADR, está registrada em `refdata/README.md`.

**Catálogo.** O pacote traz `refdata/medicamentos_anvisa.csv`, convertido dos dados abertos da Anvisa por `tools/refdata_medications.py`; a origem, a data e o SHA-256 estão em `refdata/README.md`. Depois de cada `migrate`, a app carrega a versão do pacote quando ela ainda não está no banco; `MED_PRESCRIPTION_REFERENCE_DATA=off` desliga a carga. O operador carrega outro arquivo no mesmo formato com:

```bash
python -m django load_medications <arquivo.csv> --version AAAA-MM            # só valida
python -m django load_medications <arquivo.csv> --version AAAA-MM --confirm  # grava
```

A busca é sem acento nem caixa e aceita parte de palavra. A página mostra a versão carregada e credita a fonte ("Fonte: Anvisa"). Sem catálogo, a receita aceita o medicamento digitado.

**Encaixes e registros.**

- `register_document_kind("med_prescription.prescription")`: o tipo do documento clínico da receita;
- o painel "Prescrição" no encaixe `med_records.chart_overview`;
- o painel "Entregar ao paciente" no encaixe `med_records.document_panels` (#104);
- os encaixes do Prontuário para trabalhar sem sair do atendimento (#230): `med_records.chart_actions` (Nova receita), `med_records.encounter_draft_panels` (Receita), `med_records.sign_review` (receita em rascunho), `med_records.drafts` (Meus rascunhos), `med_records.work_tabs` (Renovações de receita) e `med_records.template_tabs` (Receitas favoritas);
- a linha dos pedidos de renovação em `med_patients.home_to_finish`, no Início, só com a quantidade;
- o link público `med_prescription.download`, atendido por `sharing.download` (#104);
- o passo "Prescrição" do assistente de configuração (`med_prescription.pad`, ordem 75);
- os estados `med_prescription.prescription` (rascunho, emitida) para o `status_badge`.

**Renovação pelo portal (#131).**

1. No portal do paciente, o cartão "Renovar receita" da página inicial, só para quem tem o que renovar, leva à página `/portal/<org>/apps/med_prescription/renovar/`, que lista as receitas comuns emitidas no último ano para os pacientes da pessoa (no máximo 20), com os medicamentos e a resposta do último pedido. A receita de controle especial nunca aparece.
2. A pessoa pede a renovação, com uma mensagem opcional ao médico. O pedido vai ao autor da receita, que recebe o aviso "Pedido de renovação de receita" na caixa de entrada, sem paciente nem medicamento. Pedir de novo com um pedido pendente não cria outro.
3. Em **Prontuário › Renovações de receita** (#230), o autor vê os pedidos pendentes das receitas que emitiu, com o paciente, os medicamentos, a mensagem e há quanto tempo o pedido espera.
4. **Aprovar e abrir** cria o rascunho no mesmo prontuário, com os itens da receita de origem. O médico confere, revisa e emite pelo fluxo normal. **Recusar pedido**, no menu da linha, abre uma página que pede o motivo, o que a pessoa lê no portal; depois dela, a pessoa pode pedir de novo.
5. Só o autor responde: outro médico, a recepção e quem não escreve no prontuário recebem `NotFound` ou `Forbidden`.

**Dados pessoais e de saúde.** Os itens são dado de saúde: ficam no banco, só aparecem nas páginas de quem lê o prontuário e nunca vão para URL, log ou evento. A busca no catálogo vai por POST. Os URLs levam só `sysid`. A receita emitida é o documento do Prontuário, com a retenção do prontuário.

**Fora do escopo.** Notificação de receita (talonário oficial em papel), antimicrobianos da RDC 471/2021, o envio pelo WhatsApp (depende de um ponto de extensão do Medvita Core), a dispensação registrada pela farmácia e o compartilhamento de favoritos entre médicos.

## Acceptance

- A app ativa sobre os pacientes e o prontuário, e o assistente cria o receituário, alterado pelos médicos.
- Depois do `migrate`, o catálogo da Anvisa está carregado; a busca acha o produto por parte do nome ou do princípio ativo, sem acento nem caixa, e uma carga nova tira da busca o produto que saiu do arquivo, sem apagá-lo.
- O médico que escreve no prontuário começa a receita, inclui um medicamento do catálogo, um em uso e um digitado, revisa e emite.
- A receita emitida aparece no prontuário, como documento selado do tipo Receita, e é assinada com ICP-Brasil pelo painel do documento.
- Receita sem item é recusada; item sem medicamento ou sem posologia é recusado com o campo.
- Quem não lê o arquivo do prontuário não vê nem começa a receita, a recepção não lê o receituário, e outra pessoa não vê o rascunho do autor.
- A leitura de uma receita vai para a trilha do prontuário.
- Depois do `migrate`, as listas da RDC 1.036/2026 estão carregadas, e uma RDC nova tira da lista a substância que saiu, sem apagá-la.
- Um medicamento de lista controlada (C1, por exemplo) faz a receita sair como Receita de Controle Especial, mesmo com receita comum marcada, com as duas vias, o endereço do paciente e os blocos do comprador e do fornecedor.
- Item de lista de notificação ou proscrita é recusado, como a quantidade sem extenso e o paciente sem endereço; mais de três substâncias da C1 pedem a justificativa do art. 60.
- Item com limite de adendo (codeína, tramadol) pede a confirmação do limite antes da emissão.
- O médico salva os itens de uma receita como favorito ou protocolo e os aplica numa receita nova. Outro médico não vê nem usa o favorito dele.
- A receita emitida vai ao paciente por um link de 30 dias, pelo canal preferido (e-mail ou, com a Mensagens, WhatsApp) quando o consentimento de contato do Medvita Core deixa, e o paciente baixa o PDF, o assinado quando há. Link vencido, revogado ou substituído é recusado.
- No portal, a pessoa pede a renovação de uma receita comum emitida no último ano para o seu paciente. O autor é avisado, aprova (a receita nova abre com os mesmos itens) ou recusa com motivo, que a pessoa lê. A receita de outro paciente não aparece nem é pedida.
- A alergia ativa citada aparece na revisão com o alerta do Prontuário, e a receita é emitida depois da confirmação. O item que já está nos medicamentos em uso mostra o aviso de duplicidade, que não impede a emissão.

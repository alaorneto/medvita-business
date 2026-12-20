# Conformidade

> Este documento não é parecer jurídico. Confira o texto oficial antes de afirmar conformidade.

O que as apps do Medvita Business tratam, com que base legal e por quanto tempo guardam. As regras da suíte (classes de dado pessoal e de saúde, nada apagado fisicamente, eventos sem dado pessoal, trilha de leitura do prontuário, consentimento, direitos do titular) são as do [`docs/compliance.md` do Medvita Core](https://github.com/alaorneto/medvita-core/blob/v0.23.0/docs/compliance.md) e valem aqui sem repetição. Cada epic atualiza a linha da app que entregou e acrescenta uma seção com o que ela cobre de fato.

## Normas de referência

Além das do Medvita Core (CFM 2.299/2021 e 2.314/2022, Lei 13.787/2018, LGPD, RDC Anvisa 1.000/2025, Padrão TISS):

| Norma | Assunto | Apps |
|---|---|---|
| Código Tributário Nacional, arts. 173 e 174 | Prazo de 5 anos para constituir e cobrar crédito tributário: guarda dos documentos fiscais | Receita Saúde, NFS-e, Pagamento online, Repasse e rateio, Equipamentos, Pacotes |
| LC 214/2025 | IBS e CBS na transição da reforma tributária | NFS-e |
| MP 2.200-2/2001 (ICP-Brasil) | Validade jurídica da assinatura digital | Assinatura digital, Prescrição |
| Lei 12.965/2014 (Marco Civil), art. 15 | Guarda dos registros de acesso a aplicação por 6 meses | Portal do paciente, Recepção |
| Lei 10.048/2000 | Atendimento prioritário | Recepção |
| Portaria SVS/MS 344/1998 e RDC Anvisa 1.036/2026 (Anexo I) | Substâncias sob controle especial: a receita de controle especial em duas vias e as notificações de receita | Prescrição |
| RDC Anvisa 509/2021 | Gerenciamento de tecnologias em saúde: inventário, manutenção, calibração e registros dos equipamentos | Equipamentos |
| Padrão TISS (ANS) | Guias, lotes e demonstrativos com as operadoras | Convênios |

## Base legal e retenção por app

As bases citam a LGPD: art. 7º para dado pessoal, art. 11 para dado de saúde. "Prontuário" quer dizer que o registro faz parte do prontuário e segue a guarda dele (20 anos a partir do último registro, Lei 13.787/2018), com a trava de retenção da app. A coluna "Fecha em" diz a issue que confirma a linha antes da primeira entrega; até lá, a linha é a expectativa do plano.

| App | Dados que trata | Base legal esperada | Retenção esperada | Fecha em |
|---|---|---|---|---|
| Receita Saúde | Nome e CPF do pagador, do paciente e do profissional, valor e data do recibo fiscal | Obrigação legal (art. 7º, II; art. 11, II, a) | Até 1º de janeiro do sexto ano depois do pagamento (CTN, art. 173); a trava de retenção veta a anonimização do paciente nesse prazo; nenhum recibo é excluído | #76 (ADR 2 da app) |
| Mensagens | Telefone e email do paciente, lidos do Core a cada envio e nunca copiados; tipo, canal e situação de cada mensagem, sem o texto (#87); o texto do aviso que outra app pede pelo Medvita Core, cifrado só até o envio e apagado depois, e o SHA-256 dele (#184); regra, modelo, hora de saída e id do provedor do lembrete, sem o tipo de atendimento (#88); id do link público e resposta do paciente, sem o token (#89); entrada da lista de espera de cada oferta (#90); nota e comentário da pesquisa de satisfação, o comentário como dado pessoal (#91); hora da entrega e da leitura, informadas pelo provedor (#92); campanha com segmento, modelo e hora, sem a lista de pacientes, e a mensagem de cada um com a finalidade de marketing e o descadastro (#129); mensagens recebidas | Lembrete e confirmação: consentimento de contato do Core (`med_patients.contact`); campanhas: consentimento de marketing próprio, separado e revogável em um toque | Registro de envio e entrega: 5 anos; conteúdo da conversa da central: a definir na spec, nunca maior que o do registro | #86, #125 |
| Assinatura digital | Autorização do profissional no PSC (o certificado dele fica no PSC, nunca na app), A1 do CNPJ da clínica, evidências da assinatura | Execução de contrato com o profissional (art. 7º, V) | Autorização: até vencer, no máximo 12 horas, cifrada e fora de log; A1 do CNPJ: até revogado, vencido ou trocado, cifrado e fora de log, sem o `.pfx` nem a senha; registro de cada uso (`SignatureUse`: quem pediu, a app, a finalidade e o resumo, nunca o documento): enquanto houver o documento assinado, sem exclusão física; evidências: as do documento assinado (prontuário); página de verificação: link permanente do núcleo, que mostra a quem tem o código impresso só o nome do certificado, a data e o PDF assinado, nunca o paciente; do código, só o SHA-256 | #94, #95, #98 |
| Prescrição | Itens da receita (medicamento, apresentação, quantidade, via, posologia) e as alergias citadas, confirmadas na emissão; na receita de controle especial, também o endereço completo do paciente, lido do cadastro na emissão porque a Portaria SVS/MS 344/1998 o exige (art. 55, b). O envio ao paciente (#104) guarda só a validade do link, a data e o canal; o e-mail, lido do cadastro pelo `contact_for` do Medvita Core, não fica na app. Os favoritos do médico (#134) guardam só os itens prescritos, sem dado de paciente. O catálogo da Anvisa e as listas de controle não têm dado pessoal | Tutela da saúde (art. 11, II, f); a receita de controle especial também cumpre a Portaria SVS/MS 344/1998 (art. 11, II, a) | A do prontuário: a receita emitida é um documento dele, selado, sem exclusão física; o rascunho fica com o prontuário e só o autor o vê | #100, #101, #102, #104, #134 |
| Pagamento online | Valor, situação e identificadores do Mercado Pago do link e do pagamento; nunca o pagador nem dado de cartão, que ficam na conta da clínica no Mercado Pago | Execução de contrato (art. 7º, V) | 5 anos (prazo fiscal), com o pagamento do Financeiro; nenhum link é excluído | #113 (ADR da app) |
| Portal do paciente | Ligação entre a pessoa do portal (o paciente ou o representante legal) e o paciente: a quem foi o convite, quando aceitou e quando foi revogada, sem o e-mail; a conta, o convite e os registros de acesso são do núcleo; aceite de termos (a versão, o paciente, o acesso, a conta e a hora, sem o texto do paciente); a pré-consulta é da app Pré-consulta | Execução de contrato (art. 7º, V); termos: consentimento | Ligações: com o cadastro do paciente, nenhuma é excluída (revogar só fecha); registros de acesso: 6 meses (Marco Civil); aceites: prontuário | #45, #49, #132 |
| Pré-consulta | Formulários da clínica, sem dado de paciente; pedido por consulta com o id do link público, sem o token, e as tentativas da data de nascimento; resposta do paciente, com dado de saúde, selada; o que cada membro aplicou ao cadastro e ao prontuário | Tutela da saúde (art. 11, II, f): coleta da clínica para a consulta marcada; nada entra no cadastro nem no prontuário sem revisão de um membro | Resposta e revisões: prontuário (20 anos do último registro, Lei 13.787/2018, art. 6º), com a trava de retenção da app; nada é excluído | #171 (ADR 1 da app) |
| NFS-e | Tomador, prestador, valor e tributos da nota | Obrigação legal (art. 7º, II) | 5 anos da nota (prazo fiscal); trava de retenção no paciente | #10 |
| Equipamentos | Ficha, ciclo de vida, ordens de serviço e certificados; responsável (profissional); uso por atendimento (referência opaca, sem paciente) | Obrigação regulatória (art. 7º, II) e legítimo interesse (art. 7º, IX) | Registros de manutenção e calibração: o prazo que o ADR (#151) confirmar, nunca menor que a vida do equipamento; custos: 5 anos (prazo fiscal); nada é excluído | #151 |
| Repasse e rateio | Produção, receitas partilhadas e despesas rateadas por profissional | Execução de contrato com o profissional (art. 7º, V) | 5 anos (prazo fiscal) | #55 |
| Convênios | Carteirinha (do Core), guias com CID e procedimentos, glosas | Execução de contrato e tutela da saúde (art. 11, II, f) | Guias com dado clínico: prontuário; faturamento e demonstrativos: 5 anos | #106 |
| Pacotes | Contrato, sessões e saldo do paciente | Execução de contrato (art. 7º, V) | 5 anos do fim do pacote ou plano | #61 |
| Telemedicina | Sala, presença e consentimento da teleconsulta | Tutela da saúde (art. 11, II, f); consentimento livre e esclarecido da CFM 2.314/2022 | Consentimento e registro do atendimento: prontuário; gravação só se o ADR (#23) a admitir, com prazo próprio | #18, #23 |
| Recepção | Senha ou iniciais no painel, chegada, check-in por link e totem | Execução de contrato (art. 7º, V); prioridade legal: a regra do Core (dado sensível) | Chamadas e check-ins: 6 meses (Marco Civil); a chegada fica na consulta do Core | #121 |
| Indicadores | Agregados da agenda, do financeiro e dos convênios | Não trata dado pessoal novo: lê agregados pelos serviços | Sem guarda própria além dos agregados | #25 |
| Estoque | Itens, lotes, validade e consumo por atendimento (referência opaca) | Obrigação regulatória e legítimo interesse (art. 7º, II e IX) | Rastreabilidade de lote: 5 anos | #32 |
| Interoperabilidade | Prontuário enviado à RNDS ou exportado em FHIR | Obrigação legal quando o envio é obrigatório; direito do titular (portabilidade) na exportação | Protocolos de envio: prontuário | #39 |
| Assistente | Áudio e texto da consulta enviados ao modelo, rascunho das seções | Tutela da saúde (art. 11, II, f), com aviso ao paciente | Áudio: não guardado depois da transcrição; rascunho: só entra no prontuário assinado pelo médico | #51 |

## Regras próprias do Business

- **Credenciais.** Certificado, token de provedor e chave de PSP ficam cifrados ou fora do banco e nunca aparecem em log, evento, mensagem de erro, URL ou nome de arquivo. Senha gov.br de usuário nunca é guardada (`AGENTS.md`).
- **Integrações externas.** Toda integração começa por um ADR com o canal oficial, a credencial, o custo, os limites e o que fica fora; o CI nunca chama serviço real.
- **O que sai para o provedor.** Mensagem, nota, guia ou pedido de pagamento leva o mínimo que o serviço externo exige; dado de saúde só sai quando é o objeto do serviço (receita, guia TISS, envio à RNDS) e o ADR o registra.
- **Telas públicas.** Painel de chamada, totem, link de confirmação, check-in e página de verificação nunca mostram nome completo, CPF nem dado clínico; links são de uso único ou expiram. A página da pré-consulta só mostra o formulário depois da data de nascimento, e o dado de saúde que o paciente digita nunca volta a ser exibido no link.

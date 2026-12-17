# Prescrição

A receita estruturada do prontuário. O médico monta a receita com os medicamentos do catálogo da Anvisa ou digitados, a apresentação, a quantidade, a via e a posologia, a partir dos medicamentos em uso do paciente. A receita é emitida como documento do prontuário e assinada com ICP-Brasil pela Assinatura digital. A escolha da base de medicamentos está em [adr.md](adr.md); o contrato do serviço, em [service-api.md](service-api.md).

## Contract

**Dependências.** Pacientes (o assistente de configuração e o cabeçalho do paciente) e Prontuário (o prontuário, os medicamentos em uso, as alergias e o documento clínico), pelo `service_api`. A Assinatura digital não é dependência declarada: ela assina o documento emitido pelo painel dela na página do documento (#97). Sem ela ativa, a receita emitida é selada pelo Prontuário e impressa para a assinatura à mão.

**Tabelas.**

- `MedicationProduct`: o catálogo de medicamentos, global, escrito só por `load_medications`. Um produto com registro ativo na Anvisa, por produto e princípio ativo, com a categoria regulatória, a classe terapêutica, as formas e a restrição de prescrição das apresentações. Um produto que sai do arquivo numa carga nova fica `listed=False`: some da busca e fica na tabela.
- `PrescriptionPad`: contêiner, um por organização, criado pelo assistente. Quem o altera prescreve; quem o lê vê as receitas dos prontuários que lê.
- `Prescription`: uma receita de um prontuário, derivada do receituário. Guarda o prontuário, o paciente, o autor, a situação (`draft` ou `issued`), os itens (`items`, dado de saúde em `sensitive_fields`) e o documento clínico que a leva.

**Acesso.** O receituário decide quem prescreve; o prontuário decide em qual paciente. O serviço pergunta ao `RecordsService` a cada chamada:

- ler uma receita pede leitura do receituário e do arquivo do prontuário, e a leitura vai para a trilha do prontuário (`record_read`);
- o rascunho é só do autor: outra pessoa não o vê nem o altera;
- prescrever pede alteração no receituário e escrita no prontuário.

**Perfis.** O Médico recebe leitura e alteração do receituário, e o Profissional de saúde só leitura. Recepção, Financeiro e Administrador da clínica não recebem nada: a receita é conteúdo clínico.

**Receita.**

1. O botão **Nova receita** do painel "Prescrição", na aba Prontuário, cria o rascunho do prontuário.
2. Na página da receita, cada item tem medicamento (obrigatório), apresentação, quantidade, via e posologia (obrigatória). O item vem de três lugares: digitado; dos **medicamentos em uso** do prontuário, com nome, dose, via e frequência; ou do **catálogo**, buscado por produto ou princípio ativo. Até 20 itens. Todo botão grava o que foi digitado.
3. **Revisar e emitir** cria o rascunho do documento clínico `med_prescription.prescription` no prontuário. O texto traz o paciente e os itens agrupados por via ("Uso oral"), numerados, com a posologia. A página mostra esse texto e as alergias ativas que ele cita, pela comparação do Prontuário.
4. **Emitir a receita** emite o documento pelo Prontuário, com a confirmação de cada alergia citada. Ele fica selado, com o profissional e o conselho do autor, e publica o `med_records.document_issued`. A receita passa a `issued` e não muda mais: a correção é substituir o documento no Prontuário.
5. Na página do documento, o autor gera o PDF e assina com ICP-Brasil, pelo painel da Assinatura digital.

Receita sem item é recusada na revisão e na emissão.

**Catálogo.** O pacote traz `refdata/medicamentos_anvisa.csv`, convertido dos dados abertos da Anvisa por `tools/refdata_medications.py`; a origem, a data e o SHA-256 estão em `refdata/README.md`. Depois de cada `migrate`, a app carrega a versão do pacote quando ela ainda não está no banco; `MED_PRESCRIPTION_REFERENCE_DATA=off` desliga a carga. O operador carrega outro arquivo no mesmo formato com:

```bash
python -m django load_medications <arquivo.csv> --version AAAA-MM            # só valida
python -m django load_medications <arquivo.csv> --version AAAA-MM --confirm  # grava
```

A busca é sem acento nem caixa e aceita parte de palavra. A página mostra a versão carregada e credita a fonte ("Fonte: Anvisa"). Sem catálogo, a receita aceita o medicamento digitado.

**Encaixes e registros.**

- `register_document_kind("med_prescription.prescription")`: o tipo do documento clínico da receita;
- o painel "Prescrição" no encaixe `med_records.chart_overview`;
- o passo "Prescrição" do assistente de configuração (`med_prescription.pad`, ordem 75);
- os estados `med_prescription.prescription` (rascunho, emitida) para o `status_badge`.

**Dados pessoais e de saúde.** Os itens são dado de saúde: ficam no banco, só aparecem nas páginas de quem lê o prontuário e nunca vão para URL, log ou evento. A busca no catálogo vai por POST. Os URLs levam só `sysid`. A receita emitida é o documento do Prontuário, com a retenção do prontuário.

**Fora do escopo.** Receita de controle especial (#101), alertas de duplicidade (#103), envio ao paciente e conferência pela farmácia (#104) e favoritos (#134).

## Acceptance

- A app ativa sobre os pacientes e o prontuário, e o assistente cria o receituário, alterado pelos médicos.
- Depois do `migrate`, o catálogo da Anvisa está carregado; a busca acha o produto por parte do nome ou do princípio ativo, sem acento nem caixa, e uma carga nova tira da busca o produto que saiu do arquivo, sem apagá-lo.
- O médico que escreve no prontuário começa a receita, inclui um medicamento do catálogo, um em uso e um digitado, revisa e emite.
- A receita emitida aparece no prontuário, como documento selado do tipo Receita, e é assinada com ICP-Brasil pelo painel do documento.
- Receita sem item é recusada; item sem medicamento ou sem posologia é recusado com o campo.
- Quem não lê o arquivo do prontuário não vê nem começa a receita, a recepção não lê o receituário, e outra pessoa não vê o rascunho do autor.
- A alergia ativa citada pede confirmação antes da emissão.
- A leitura de uma receita vai para a trilha do prontuário.

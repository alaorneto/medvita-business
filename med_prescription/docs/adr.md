# Decisões: Prescrição

## 1. A base de medicamentos e as listas de controle (#102)

Situação: **aceita** pelo responsável pelo produto em 17/12/2026, com uma mudança: o catálogo da Anvisa vem no pacote.

## Context

Pesquisa de 17/12/2026 nas fontes oficiais citadas. "Não confirmado" marca o que não tem fonte oficial ou o que não foi possível abrir.

### O que a prescrição precisa

- **Buscar o medicamento** pelo nome comercial ou pelo princípio ativo, com concentração e forma farmacêutica, para montar o item da receita (#100).
- **Saber o tipo de receita que o medicamento exige**: comum, de controle especial ou notificação (#101). A base sozinha não responde isso: a resposta é a lista da Portaria SVS/MS 344/1998 em que está o princípio ativo.
- **Comparar o item com as alergias e os medicamentos do prontuário** (#103), pelo princípio ativo.
- **Continuar prescrevendo sem a base:** fórmula manipulada, medicamento importado, produto que ainda não entrou no arquivo. O medicamento do prontuário (`Medication` do Medvita Core v0.19.0) já é texto livre (nome, dose, via, frequência), e a alergia (`Allergy`) guarda a substância em texto.

### O que o Medvita Core já tem

- Tabelas de referência globais carregadas por comando, que validam o arquivo inteiro antes de gravar, numa transação, e nunca apagam um termo: `load_icd10`, `load_tuss`, `load_loinc`, `load_lab_catalog` (`med_records/refdata/README.md`).
- Nenhuma tabela de medicamentos nem de substâncias controladas.

### Fontes avaliadas

| Fonte | O que traz | Atualização | Licença | Situação |
|---|---|---|---|---|
| **Produtos registrados (Anvisa, dados abertos)** `DADOS_ABERTOS_MEDICAMENTOS.csv` | Registros válidos, pelo dicionário (o arquivo baixado traz também os inativos, na coluna `SITUACAO_REGISTRO`): nome do produto, princípio ativo, número do registro e do processo, empresa detentora (CNPJ e razão social), vencimento do registro, categoria regulatória (novo, similar, genérico...), classe terapêutica. Não traz apresentação nem EAN | Mensal, com dados até o fim do mês anterior | Não confirmado | Escolhida |
| **Restrição de medicamentos (Anvisa, dados abertos)** `TA_RESTRICAO_MEDICAMENTO.csv` | Nome do produto, classe terapêutica (EphMRA), princípio ativo, concentração, destinação, forma física, restrição de prescrição, uso restrito a hospital, restrição de uso | Diária | Não confirmado | Escolhida |
| **Lista de preços da CMED (Anvisa)** PMC e PMVG em XLSX | Preço máximo por apresentação; a página não descreve as colunas | Arquivo de 09/12/2026; periodicidade não confirmada | A página não diz; o rodapé do portal gov.br põe o conteúdo do site em CC BY-ND 3.0, que proíbe obra derivada | Fora agora |
| **Anexo I da Portaria 344/1998** (listas A1 a F) | As substâncias de cada lista e as exceções (adendos) | Por RDC; a versão vigente na página da Anvisa, modificada em 13/07/2026, é a RDC 1.036, de 09/07/2026 | Ato oficial: não tem proteção autoral (Lei 9.610/1998, art. 8º, IV) | Escolhida, extraída do texto oficial |
| **Plataformas de prescrição** (Memed e similares) | Base própria de medicamentos e a receita pronta | Da plataforma | Contrato comercial | Recusada |

Fontes:

- [Dicionário de dados dos produtos registrados (Anvisa, dez. 2020)](https://dados.anvisa.gov.br/dados/Documentacao_e_Dicionario_de_Dados_Registros_Validos_Medicamento_V1.pdf): campos, atualização mensal, CSV separado por `;` em Windows-1252.
- [Dicionário de dados da restrição de medicamentos (Anvisa, dez. 2023)](https://dados.anvisa.gov.br/dados/Documentacao_e_Dicionario_Restricao_Medicamento_V1.pdf): campos, atualização diária, mesmo formato.
- [Diretório de dados abertos da Anvisa](https://dados.anvisa.gov.br/dados/): os dois CSV, regerados em 17/12/2026 (46.227 KB e 1.892 KB).
- [Listas de preços da CMED](https://www.gov.br/anvisa/pt-br/assuntos/medicamentos/cmed/precos).
- [Lista de substâncias sujeitas a controle especial (Anvisa)](https://www.gov.br/anvisa/pt-br/assuntos/medicamentos/controlados/lista-substancias): o histórico das atualizações do Anexo I, em HTML, ligando às RDCs. Não há arquivo legível por máquina.
- [Portaria SVS/MS 344/1998](https://bvsms.saude.gov.br/bvs/saudelegis/svs/1998/prt0344_12_05_1998_rep.html): o documento exigido por lista (arts. 41 a 61).
- [Memed para sistemas de saúde](https://memed.com.br/parceiro-software): integração por parceria comercial, pelo formulário "Quero ser um parceiro"; sem documentação pública de API nem preço.

### Por que a plataforma de prescrição fica fora

- A receita sairia da suíte: seria montada e guardada pela plataforma, e não seria um documento do núcleo assinado pela Assinatura digital (decisões 1 e 2 de `med_signature/docs/adr.md`).
- A integração depende de contrato comercial, sem API pública nem preço publicado.
- O prontuário, as alergias e o histórico teriam de ir à plataforma para os alertas.

Uma integração com plataforma, se o produto quiser, é outra decisão, com a própria issue de investigação.

## Decision

### Duas tabelas globais da app, carregadas pelo operador

- **Catálogo de medicamentos:** uma tabela global (de todas as organizações, como a CID-10 do prontuário), com uma linha por produto e princípio ativo de registro ativo, montada dos dois arquivos de dados abertos da Anvisa:
  - dos produtos registrados, o produto, o princípio ativo, o número do registro, a categoria regulatória e a classe terapêutica;
  - da restrição de medicamentos, quando o produto e o princípio ativo cruzam: as formas físicas das apresentações, a restrição de prescrição e o uso só hospitalar (quando todas as apresentações dizem que sim).

  A concentração da restrição vem sem unidade: a apresentação do item fica em texto livre, escrita pelo médico. Um produto que sai do arquivo numa carga nova fica marcado como fora da lista e deixa de aparecer na busca. O item que já está numa receita não muda, porque a receita guarda o texto do item.
- **Substâncias controladas:** uma tabela global com a substância, a lista do Anexo I (A1, A2, A3, B1, B2, C1, C2, C3, C5, D1, D2, E, F1 a F4) e as exceções que mudam a receita (por exemplo, o carisoprodol da lista B1, adendo 16, "sem retenção de receita" na RDC 1.023/2026). A tabela é extraída do anexo da RDC vigente por `tools/refdata_controlled.py`, que lê o texto publicado no portal de legislação da Anvisa e aplica as exceções dos adendos, escritas numa tabela da própria ferramenta com o número de cada adendo; a ferramenta para quando um adendo cita uma substância que a lista não tem mais. O resultado é um CSV da app (`med_prescription/refdata/`), com a RDC na versão, revisado por um farmacêutico ou médico antes da `main`, como as faixas do catálogo de exames do Medvita Core. As listas D1 e D2 (precursores e insumos) ficam fora: não decidem a receita.

### Comandos de carga

Como o `load_icd10` do Medvita Core: validam o arquivo inteiro antes de gravar, gravam numa transação, só gravam com `--confirm` e nunca apagam uma linha (exclusão física é proibida).

```bash
py -3 -I tools/refdata_medications.py DADOS_ABERTOS_MEDICAMENTOS.csv TA_RESTRICAO_MEDICAMENTO.csv  # converte
python -m django load_medications med_prescription/refdata/medicamentos_anvisa.csv --version 2026-12            # só valida
python -m django load_medications med_prescription/refdata/medicamentos_anvisa.csv --version 2026-12 --confirm  # grava
python -m django load_controlled_substances med_prescription/refdata/controlados_rdc_1036_2026.csv --version RDC-1036-2026 --confirm
```

- A ferramenta lê os CSV como a Anvisa publica (Windows-1252, `;`), fica só com os registros ativos e cruza os dois arquivos pelo nome do produto e pelo princípio ativo, sem acento nem caixa. `load_medications` lê o CSV convertido (UTF-8). Uma versão nova acrescenta e atualiza; o que saiu fica fora da lista.
- **O catálogo vem no pacote** (decisão do responsável em 17/12/2026), convertido dos dois arquivos da Anvisa para um CSV só com as colunas que a prescrição usa, em `med_prescription/refdata/`, com a origem, a data e o SHA-256 dos arquivos baixados num README, e a fonte creditada ("Fonte: Anvisa, dados abertos"). A conversão é uma ferramenta em `tools/`, só com a biblioteca padrão. O operador pode carregar um mês mais novo com o comando, sem esperar a release.
- **As substâncias controladas também vêm no pacote,** na #101: são texto de ato oficial e sem elas a #101 não decide o tipo de receita.
- As duas tabelas são carregadas depois do `migrate` quando ainda não estão no banco, como as do prontuário; uma tabela já carregada fica como está.
- O CI nunca baixa nada da Anvisa.

### O que a tabela de controladas decide

| Lista | Documento | Eletrônico na suíte |
|---|---|---|
| A1, A2, A3 | Notificação de Receita A | Não: notificação eletrônica só por plataforma integrada ao SNCR (RDC 1.000/2025, decisão 1 de `med_signature/docs/adr.md`) |
| B1, B2 | Notificação de Receita B ou B2 | Não, pelo mesmo motivo |
| C2 (retinoides sistêmicos), C3 (talidomida) | Notificação de receita especial | Não, pelo mesmo motivo |
| C1, C5 | Receita de controle especial, em duas vias | Sim, com assinatura ICP-Brasil (Lei 14.063/2020, art. 13) |
| Adendos que levam à receita de controle especial: codeína, tramadol e outros da A2 até o limite por unidade posológica; difenoxilato, ópio, oxicodona e buprenorfina da A1 nas formas do adendo; fenobarbital, barbital, barbexaclona e perampanel da B1; produtos de Cannabis com até 0,2% de THC | Receita de controle especial, em duas vias; nos itens com limite, o médico confirma que está dentro dele | Sim |
| Adendos que tiram a retenção: carisoprodol (B1), loperamida (C1), C2 e C5 de uso tópico | Receita comum | Sim |
| E, F | Não podem ser prescritas (Portaria 344/1998, art. 61) | Não |

- Prazos e quantidades da receita de controle especial (duas vias, 30 dias de validade, endereço do paciente, quantidade por extenso, no máximo três substâncias da C1 e 60 dias de tratamento, salvo justificativa com CID) estão em `spec.md`, conferidos nos arts. 52, 55, 57, 59 e 60 da Portaria.
- Quando um item cai numa lista de notificação, a prescrição avisa que a receita é a notificação em papel e não emite o documento.

### Fora desta decisão

- Preço (CMED), EAN e código GGREM.
- Integração com o SNCR para a notificação eletrônica.
- A lista de antimicrobianos da RDC 471/2021 (receita em duas vias, validade de 10 dias): não confirmada nesta pesquisa e fora da #101; pede issue própria.
- Bulas, interações entre medicamentos e posologia sugerida.
- Plataformas comerciais de prescrição.

## Consequences

- **Do responsável pelo produto:**
  - designar o farmacêutico ou médico que revisa o CSV de substâncias controladas a cada RDC.
- **Da manutenção:** gerar o CSV do catálogo de novo a cada release, do mês mais recente da Anvisa. A tela de busca diz a versão carregada.
- **Da #100:** o catálogo, a ferramenta e o comando. O cruzamento medido nos arquivos de 17/12/2026: 230.352 registros, 85.759 ativos, que dão 8.594 produtos por princípio ativo; das 16.395 apresentações da restrição, 11.938 cruzam com um registro ativo, e 3.075 produtos do catálogo ganham as formas e a restrição delas. O catálogo parte, então, dos registros: a restrição só completa o que cruza.
- **Da #101:** o CSV da RDC vigente e o comando; a cada RDC nova, uma versão nova do CSV.
- **Da #103:** o alerta compara princípio ativo com a substância da alergia em texto, normalizando acentos e caixa; o que não casa não gera alerta, e a tela diz que a conferência é do médico.
- **Conferido na #101:** o texto da Portaria 344/1998 na Biblioteca Virtual em Saúde (arts. 52, 55, 57, 59 e 60), em 17/12/2026.

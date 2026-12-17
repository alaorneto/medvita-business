# Dados de referência da Prescrição

## `medicamentos_anvisa.csv`

Fonte: Anvisa, dados abertos. O catálogo de medicamentos da busca da receita, convertido por `tools/refdata_medications.py` (decisão em [`../docs/adr.md`](../docs/adr.md)) e carregado depois do `migrate` como a versão `2026-12` (`reference_data.CATALOG_VERSION`).

| Arquivo da Anvisa | Baixado em | Bytes | SHA-256 |
|---|---|---|---|
| `DADOS_ABERTOS_MEDICAMENTOS.csv` (produtos registrados) | 17/12/2026, 10:39 UTC | 46.227.413 | `a827f4d07dbd81eb3317c6f9aa6cd3657196b96e71d9a3f3f5b37f6793b11bc6` |
| `TA_RESTRICAO_MEDICAMENTO.csv` (restrição de medicamentos) | 17/12/2026, 10:39 UTC | 1.892.351 | `48590dceb6518874f9764f970dc2251b3f2529b57fd3f1a69ed4eee83c4522a8` |

O CSV convertido: 8.594 produtos, um por produto e princípio ativo de registro ativo; 3.075 com as formas e a restrição das apresentações que cruzam. UTF-8, separado por `;`, colunas `product;active_ingredient;registration;category;therapeutic_class;forms;restriction;hospital_only`. SHA-256 `5833fe622e8ab3c40614d9c327eaec45fd2cfe722b63c41bd1a574a232671b89`.

Para um mês novo: baixar os dois arquivos do portal de dados abertos da Anvisa, rodar a ferramenta, atualizar esta tabela e `CATALOG_VERSION`. O CI nunca baixa nada.

## `controlados_rdc_1036_2026.csv`

Fonte: Anvisa, RDC nº 1.036, de 9 de julho de 2026 (atualização 101 do Anexo I da Portaria SVS/MS nº 344/1998), no portal de legislação da Anvisa (anvisalegis.datalegis.net), ligado pela página "Lista de substâncias sujeitas a controle especial" do gov.br. Extraído por `tools/refdata_controlled.py` (decisão em [`../docs/adr.md`](../docs/adr.md)) e carregado depois do `migrate` como a versão `RDC-1036-2026` (`reference_data.CONTROLLED_VERSION`).

| Página | Baixada em | Bytes | SHA-256 |
|---|---|---|---|
| Texto da RDC 1.036/2026 (HTML, ISO-8859-1) | 17/12/2026, 12:19 UTC | 172.145 | `33fa3a18aede5e3e86cdc18e09efd195c25067670813f8741e23da40ed34dca3` |

O CSV traz 735 substâncias das listas A1 a C5, E e F (D1 e D2 ficam fora):

| Lista | A1 | A2 | A3 | B1 | B2 | C1 | C2 | C3 | C5 | E | F1 | F2 | F3 | F4 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Substâncias | 94 | 13 | 15 | 95 | 8 | 213 | 5 | 3 | 31 | 8 | 56 | 186 | 1 | 7 |

A Cannabis sativa L. sai da lista E para a A3, pelos adendos 13 e 16 da E. Por regra: 248 `special`, 16 `limit`, 211 `notification`, 258 `proscribed` e 2 `common`. UTF-8, separado por `;`, colunas `substance;list;rule;names;note`. SHA-256 `c69c5d4079bc0d7f5f5c3fb2c2a18e34e6f5068d3a83cc8d00e06bb0ed4d2340`.

As exceções dos adendos ficam em `OVERRIDES` da ferramenta, cada uma com o número do adendo. A ferramenta para quando um adendo cita uma substância que a lista não tem mais.

**Revisão profissional:** pendente. O ADR pede que um farmacêutico ou médico confira este arquivo e as regras dos adendos antes da `main`; o nome e a data da revisão entram aqui.

Para uma RDC nova: salvar a página do texto da RDC, rodar a ferramenta, conferir os adendos, atualizar esta seção, o nome do arquivo e `CONTROLLED_VERSION`.

# Dados de referência da Prescrição

## `medicamentos_anvisa.csv`

Fonte: Anvisa, dados abertos. O catálogo de medicamentos da busca da receita, convertido por `tools/refdata_medications.py` (decisão em [`../docs/adr.md`](../docs/adr.md)) e carregado depois do `migrate` como a versão `2026-12` (`reference_data.CATALOG_VERSION`).

| Arquivo da Anvisa | Baixado em | Bytes | SHA-256 |
|---|---|---|---|
| `DADOS_ABERTOS_MEDICAMENTOS.csv` (produtos registrados) | 17/12/2026, 10:39 UTC | 46.227.413 | `a827f4d07dbd81eb3317c6f9aa6cd3657196b96e71d9a3f3f5b37f6793b11bc6` |
| `TA_RESTRICAO_MEDICAMENTO.csv` (restrição de medicamentos) | 17/12/2026, 10:39 UTC | 1.892.351 | `48590dceb6518874f9764f970dc2251b3f2529b57fd3f1a69ed4eee83c4522a8` |

O CSV convertido: 8.594 produtos, um por produto e princípio ativo de registro ativo; 3.075 com as formas e a restrição das apresentações que cruzam. UTF-8, separado por `;`, colunas `product;active_ingredient;registration;category;therapeutic_class;forms;restriction;hospital_only`. SHA-256 `5833fe622e8ab3c40614d9c327eaec45fd2cfe722b63c41bd1a574a232671b89`.

Para um mês novo: baixar os dois arquivos do portal de dados abertos da Anvisa, rodar a ferramenta, atualizar esta tabela e `CATALOG_VERSION`. O CI nunca baixa nada.

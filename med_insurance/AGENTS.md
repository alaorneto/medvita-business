# med_insurance: Convênios

Regras do repositório: [`../AGENTS.md`](../AGENTS.md), e por ele as do núcleo e do Medvita Core. Este arquivo só traz o que é próprio desta app.

## Propósito e limites

Faturamento de convênio no padrão TISS: operadoras, tabelas de preço TUSS, a carteirinha do paciente ligada à operadora e as guias de consulta e SP/SADT, cada uma com a conta no Financeiro.

Também monta o lote XML TISS 04.03.00, validado pelo XSD oficial (#108, #224), e importa o demonstrativo de análise de conta, com as glosas e o recurso (#109).

**Não faz ainda:** conciliação (#110) e webservice da operadora (#111, decidido no ADR 6).

## Tabelas

- **Contêiner:** `InsuranceBook`.
- **Derivadas:** `Operator`, `PriceTable`, `PriceItem`, `Guide`, `ProfessionalCode`, `Batch`, `BatchGuide`, `Statement`, `StatementGuide` e `Gloss`.
- **Global:** `TussProcedure`, gravada só por `load_insurance_tuss`.
- **Dados pessoais:** o paciente por referência; o número da carteirinha copiado na guia emitida, em `personal_fields` (a guia TISS não leva o nome do titular). O procedimento da guia é dado de saúde: não vai para URL, log nem evento.

## Invariantes

1. A carteirinha é do Core: a app a lê por `PatientService.coverages` e só a copia na guia emitida.
2. Uma guia por consulta (restrição do banco). O consumidor e `issue_guides` emitem pelo mesmo `complete_guide`; o que não se completa fica pendente com o motivo, e a recusa do Financeiro roda num savepoint.
3. Toda conta é do Financeiro, com a origem `med_insurance` e a chave `guide:<sysid>`.
4. A carga da TUSS é tudo ou nada.
5. Nada é excluído; a operadora e a tabela saem por `is_active`, o preço por exclusão lógica, a guia pela situação.
6. Um lote fechado nunca muda: o XML é refeito dos dados congelados e conferido pelo SHA-256 gravado. Uma guia está em um lote vivo só.
7. Um demonstrativo é guardado uma vez por operadora e número, e nunca muda; a análise da guia é a do demonstrativo mais recente.
8. Todo XML do TISS é lido por `tiss/validation.py` (sem DOCTYPE, entidade nem rede) e validado pelos XSD de `tiss/schemas/`, que nunca são editados (`SOURCE.md`). A `lxml` vem do núcleo e não entra no pacote.

## Testes e especificação

- Testes: `python -m pytest med_insurance/tests -q -n auto` a partir da raiz, com o ambiente de `docs/development.md`.
- Especificação em `docs/spec.md`, decisões em `docs/adr.md` e contrato em `docs/service-api.md`.

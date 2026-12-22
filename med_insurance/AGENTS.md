# med_insurance: Convênios

Regras do repositório: [`../AGENTS.md`](../AGENTS.md), e por ele as do núcleo e do Medvita Core. Este arquivo só traz o que é próprio desta app.

## Propósito e limites

Faturamento de convênio no padrão TISS: operadoras, tabelas de preço TUSS, a carteirinha do paciente ligada à operadora e as guias de consulta e SP/SADT, cada uma com a conta no Financeiro.

Também monta o lote XML TISS 04.03.00, validado pelo XSD oficial (#108, #224), e importa o demonstrativo de análise de conta, com as glosas e o recurso (#109). Registra no Financeiro o que a operadora depositou e concilia faturado, recebido, glosado e pendente (#110).

Consulta a elegibilidade da carteirinha no webservice TISS da operadora, no painel da consulta (#111, ADR 6 e 10).

Pede a autorização prévia do procedimento da consulta e consulta a situação dela no mesmo webservice (#241, ADR 11).

**Não faz ainda:** a senha digitada à mão, o cancelamento da guia na operadora e a autorização de procedimento além do da consulta.

## Tabelas

- **Contêiner:** `InsuranceBook`.
- **Derivadas:** `Operator`, `PriceTable`, `PriceItem`, `Guide`, `ProfessionalCode`, `Batch`, `BatchGuide`, `Statement`, `StatementGuide`, `Gloss`, `GuideReceipt`, `OperatorWebservice` (derivada da operadora), `EligibilityCheck` e `Authorization`.
- **À parte do livro:** `ClinicalIndication`, privada do profissional que a escreveu (`admin_reads=False`).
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
9. O recebimento é um pagamento do Financeiro feito como a pessoa, um vivo por demonstrativo e guia (restrição do banco; o estornado libera a guia para outro); o `received_amount` da guia é a soma dos recebimentos não estornados.
10. Os eventos da guia levam só os campos de `GUIDE_EVENT_FIELDS`, o estado depois da mudança, e nunca o paciente, a carteirinha, o profissional, o procedimento nem o número da guia.
11. Toda chamada à operadora passa por `backends.backend()` num job de sistema; os testes usam `backends.override`, e o CI nunca chama uma operadora. A senha do webservice é um `AppSecretField`, revelada só no job; nem ela nem o MD5 dela vão para log, evento, erro ou URL. Um host novo entra em `runtime.outbound_hosts` por issue, depois da homologação da operadora.
12. A indicação clínica é dado de saúde: só o profissional da consulta a manda, só ele a lê, e o texto nunca sai do `ClinicalIndication` a não ser na mensagem à operadora. Nenhum DTO, payload de job, evento, log ou erro a leva; só `AuthorizationPanel.indication`, a quem a escreveu.
13. A autorização é copiada na guia na emissão ou, chegando depois, só na guia que nunca entrou num lote.

## Testes e especificação

- Testes: `python -m pytest med_insurance/tests -q -n auto` a partir da raiz, com o ambiente de `docs/development.md`.
- Especificação em `docs/spec.md`, decisões em `docs/adr.md` e contrato em `docs/service-api.md`.

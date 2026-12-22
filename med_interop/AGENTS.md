# med_interop: Interoperabilidade

Regras do repositório: [`../AGENTS.md`](../AGENTS.md), e por ele as do núcleo e do Medvita Core. Este arquivo só traz o que é próprio desta app.

## Propósito e limites

O registro de cada dose de vacina aplicada na clínica e o envio do RIA-R (Registro de Imunobiológico Administrado na Rotina) à RNDS, como pede a Portaria GM/MS 5.663/2024: a configuração do estabelecimento (CNES, identificador do solicitante, ambiente e o A1 do cofre da Assinatura digital), o cadastro de vacinas com os códigos das tabelas da RNDS, a aba "Vacinas" da página do paciente, a situação do envio e a correção (`relatesTo replaces`).

Exporta também o prontuário do paciente em FHIR R4 (`Bundle` `collection`, ADR 2), para a portabilidade: só o que o ator lê, sem rascunhos, com a exportação na trilha. Recebe resultados de exame dos laboratórios (ADR 3) pelo webhook de entrada do núcleo, assinados com o segredo de cada laboratório, e os deixa em "Resultados recebidos" até uma pessoa que escreve o prontuário lançar.

**Não faz:** outros registros da RNDS (REL, RAC, Sumário de Alta), consulta do histórico do cidadão, o PDF na exportação, HL7 v2 e a baixa do lote no Estoque (ADR 1).

## Tabelas

- **Contêiner:** `InteropBook`.
- **Derivadas:** `RndsSettings`, `Vaccine` e `VaccineRecord`.
- **Dados de saúde:** a dose em `sensitive_fields`; o CPF ou o CNS do paciente e o CNS do profissional copiados para o envio, também em `personal_fields`.

## Invariantes

1. A dose pertence a um prontuário do Prontuário: só quem lê o arquivo dele a vê (cada leitura vai para a trilha, `record_read`), e só quem altera o livro e escreve o arquivo a registra, envia ou corrige.
2. A situação só anda pelas transições de `services.TRANSITIONS`. A dose enviada é selada e nunca muda; a correção é um registro novo, com o mesmo `identifier.value` e `relatesTo` para o id da RNDS.
3. O A1 só é alcançado pelo sistema, em job desta app (`A1_APPS` da Assinatura digital), por referência. O token da RNDS vive só nas variáveis locais do job: nunca numa linha, log, evento, erro ou URL.
4. Da RNDS só se guarda o id do documento e o código da recusa (`EHR-ERRxxx`), nunca o texto, que pode ecoar um CPF ou um CNS.
5. Nenhum CPF, CNS ou dado da dose em evento, log, erro, URL ou nome de arquivo; o que falta para enviar é uma lista de códigos.
6. A exportação FHIR só lê pelos serviços do Medvita Core, como o ator, e nunca é guardada: é gerada no POST e entregue; o nome do arquivo é o `sysid` do prontuário.
7. O sistema nunca grava um resultado recebido no prontuário: o job só guarda e casa; lançar é da pessoa, pelo `RecordsService`, como ela. O corpo, os cabeçalhos e o segredo de um laboratório nunca vão para log, erro ou URL; o segredo só aparece na resposta que o cria ou troca.
8. O CI nunca chama a RNDS: os testes usam o dublê de `backends.override` e o `outbound_double` do núcleo.

## Testes e especificação

- Testes: `python -m pytest med_interop/tests -q -n auto` a partir da raiz, com o ambiente de `docs/development.md`. O cenário com o cofre real está em `tests/integration/test_interop_signature.py`.
- Especificação em `docs/spec.md`, decisões em `docs/adr.md` e contrato em `docs/service-api.md`.

# med_prescription: Prescrição

Regras do repositório: [`../AGENTS.md`](../AGENTS.md), e por ele as do núcleo e do Medvita Core. Este arquivo só traz o que é próprio desta app.

## Propósito e limites

A receita estruturada do prontuário: os itens, a busca no catálogo da Anvisa, a revisão com as alergias e a emissão como documento clínico do Prontuário, assinado pela Assinatura digital.

**Não faz:** o documento em si (é do Prontuário), a assinatura (é da Assinatura digital), a notificação de receita (talonário oficial em papel) nem integração com o SNCR.

## Tabelas

- **Global:** `MedicationProduct` e `ControlledSubstance`, escritas só por `load_medications` e `load_controlled_substances`.
- **Contêiner:** `PrescriptionPad`.
- **Derivada:** `Prescription`; os itens em `sensitive_fields`.

## Invariantes

1. Quem lê ou escreve a receita é decidido também pelo prontuário, pelo `RecordsService`, a cada chamada.
2. O rascunho é só do autor; a receita emitida não muda.
3. Os itens nunca vão para URL, log, evento ou nome de arquivo; a busca no catálogo vai por POST.
4. Nenhum produto do catálogo nem substância controlada é apagado: o que sai do arquivo fica `listed=False`.
5. As exceções dos adendos ficam em `tools/refdata_controlled.py`, com o número de cada adendo; mudar uma regra é mudar a ferramenta e gerar o CSV de novo, nunca editar o CSV à mão.

## Testes e especificação

- Testes: `python -m pytest med_prescription/tests -q -n auto` a partir da raiz, com o ambiente de `docs/development.md`.
- Especificação em `docs/spec.md`, decisões em `docs/adr.md` e contrato em `docs/service-api.md`.

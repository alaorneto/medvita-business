# med_prescription: Prescrição

Regras do repositório: [`../AGENTS.md`](../AGENTS.md), e por ele as do núcleo e do Medvita Core. Este arquivo só traz o que é próprio desta app.

## Propósito e limites

A receita estruturada do prontuário: os itens, a busca no catálogo da Anvisa, a revisão com as alergias e a emissão como documento clínico do Prontuário, assinado pela Assinatura digital.

**Não faz:** o documento em si (é do Prontuário), a assinatura (é da Assinatura digital), a notificação de receita (talonário oficial em papel), a integração com o SNCR, o envio pelo WhatsApp (sem ponto de extensão no Medvita Core) nem o registro da dispensação.

## Tabelas

- **Global:** `MedicationProduct` e `ControlledSubstance`, escritas só por `load_medications` e `load_controlled_substances`.
- **Contêiner:** `PrescriptionPad`.
- **Derivadas:** `Prescription`, com os itens em `sensitive_fields`, e `PrescriptionFavorite` (#134), do médico que a salvou, sem dado de paciente. `RenewalRequest` (#131): o pedido de renovação feito no portal, com a mensagem em `sensitive_fields`; só o autor da receita responde.

## Invariantes

1. Quem lê ou escreve a receita é decidido também pelo prontuário, pelo `RecordsService`, a cada chamada.
2. O rascunho é só do autor; a receita emitida não muda.
3. Os itens nunca vão para URL, log, evento ou nome de arquivo; a busca no catálogo vai por POST.
4. Nenhum produto do catálogo nem substância controlada é apagado: o que sai do arquivo fica `listed=False`.
5. As exceções dos adendos ficam em `tools/refdata_controlled.py`, com o número de cada adendo; mudar uma regra é mudar a ferramenta e gerar o CSV de novo, nunca editar o CSV à mão.
6. O link do paciente (#104) existe só na resposta que o emitiu: a receita guarda o `sysid` do link do núcleo e a validade, nunca o token nem o endereço de e-mail; o e-mail não leva medicamento nem diagnóstico.
7. A receita liga-se só a um atendimento do próprio prontuário (#230), e o vínculo não muda. As contribuições nos encaixes do Prontuário mostram quantos medicamentos há, nunca quais.
8. Um favorito (#134) é só de quem o salvou, e o serviço filtra pelo dono em toda chamada. Ele guarda só os itens prescritos, nunca paciente, prontuário ou receita.

## Testes e especificação

- Testes: `python -m pytest med_prescription/tests -q -n auto` a partir da raiz, com o ambiente de `docs/development.md`.
- Especificação em `docs/spec.md`, decisões em `docs/adr.md` e contrato em `docs/service-api.md`.

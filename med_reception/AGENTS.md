# med_reception: Recepção

Regras do repositório: [`../AGENTS.md`](../AGENTS.md), e por ele as do núcleo e do Medvita Core. Este arquivo só traz o que é próprio desta app.

## Propósito e limites

A recepção sem fila no balcão:

- o painel de chamada da sala de espera, por sala;
- a chamada do paciente pela consulta;
- o check-in pelo link da consulta ou pelo QR code da recepção;
- a chegada pelo totem.

**Não faz:** a fila e a ordem de atendimento (são da Agenda), a prioridade legal (fica com a recepção), a senha em papel e a pré-consulta.

## Tabelas

- **Contêiner:** `Desk`.
- **Derivadas:** `Device`, `Call` e `CheckIn`.
- **Dados pessoais:**
  - `CheckIn` guarda o paciente e a consulta por id, para o link;
  - `Call` guarda só o rótulo mascarado (número de chegada ou iniciais) e o nome da sala.

## Invariantes

1. O painel nunca mostra o nome completo nem dado clínico; a máscara é do serviço, nunca do template.
2. O dispositivo guarda o id do link do núcleo, nunca o token. O endereço aparece uma vez, na resposta do cadastro.
3. O totem e o QR code respondem que a chegada está registrada ou que não encontraram a consulta de hoje, com o mesmo texto e a mesma situação para qualquer recusa, sem dizer se o CPF existe. A primeira etapa do totem só conta os números e nunca consulta o cadastro. O CPF nunca vai para um endereço, e o totem volta ao começo sozinho. O núcleo limita as falhas por link (`failure_limit`).
4. Uma consulta tem uma chamada (rechamar repete a mesma) e um check-in.
5. Nada é excluído: o dispositivo é revogado.

## Testes e especificação

- Testes: `python -m pytest med_reception/tests -q -n auto`.
- Especificação em `docs/spec.md`, decisões em `docs/adr.md` e contrato em `docs/service-api.md`.

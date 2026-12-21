# med_insights: Indicadores

Regras do repositório: [`../AGENTS.md`](../AGENTS.md), e por ele as do núcleo e do Medvita Core. Este arquivo só traz o que é próprio desta app.

## Propósito e limites

Os indicadores de gestão da clínica (#24), por agenda, profissional e período:

- a agenda: consultas, realizadas, faltas e taxa de falta, cancelamentos por motivo, antecedência média e ocupação (#26);
- o dinheiro: faturado, ticket médio, recebido por forma e por profissional e o que está em atraso (#27);
- os filtros e a exportação em CSV (#29);
- as metas de cada profissional por mês (#30).

**Não faz:** os indicadores de convênios (#28), que esperam a app Convênios (#109); o recorte por unidade, que volta com a rede (#43); nenhum dado de paciente.

## Tabelas

- **Contêiner:** `InsightsBoard`, um por organização.
- **Derivadas:** `AppointmentFact`, o que os eventos da agenda disseram de cada consulta, sem o paciente; `Goal`, as metas.

## Invariantes

1. Nenhuma tabela guarda o paciente, o nome, a observação ou o tipo discreto pelo rótulo: o fato tem a consulta, a agenda e o tipo pelo `sysid`, os horários, a situação e o motivo do cancelamento em código.
2. Os fatos só nascem dos eventos `med_scheduling.appointment_*`, num consumidor idempotente pela revisão da consulta, ou da importação do histórico pelo `appointments` da agenda, como quem importa.
3. Os indicadores da agenda só contam as agendas que o ator lê pelo `SchedulingService`; agenda ou profissional fora disso é `NotFound`.
4. O dinheiro nunca é guardado aqui: vem do `receipts_report` e do `receivables` do `FinanceService`, lidos como o ator; sem leitura do financeiro, a seção some.
5. Valores em centavos inteiros; taxas em percentual com uma casa.
6. Nada é excluído: a meta sai do mês por `is_active`.

## Testes e especificação

- Testes: `python -m pytest med_insights/tests -q -n auto` a partir da raiz, com o ambiente de `docs/development.md`.
- Especificação em `docs/spec.md`, decisões em `docs/adr.md` e contrato em `docs/service-api.md`.

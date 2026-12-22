# Indicadores

Os indicadores de gestão da clínica (#24), no grupo **Gestão** do trilho: a agenda, o dinheiro e as metas por agenda, profissional e período. A fonte de cada número está em [adr.md](adr.md); o contrato do serviço em [service-api.md](service-api.md).

## Contract

**Dependências.** Agenda médica (os eventos das consultas, as agendas, os profissionais e a grade), Financeiro (os relatórios de recebimentos e de vencidos) e Pacientes (o fuso e o assistente de configuração). Todas pelo `service_api`. O Convênios é opcional e chega só pelos eventos dele.

**Tabelas.**

- `InsightsBoard`: contêiner, um por organização, criado no assistente de configuração (passo "Indicadores", ordem 70): a administração da clínica cuida dele (metas e importação) e o financeiro o consulta, por padrão.
- `AppointmentFact`: uma consulta como os eventos a contaram: a consulta, a agenda e o tipo pelo `sysid`, o modo, a modalidade, a situação, o início e o fim, a hora da marcação (do evento de marcação), a hora, o motivo e a origem do cancelamento, a fonte (eventos ou histórico) e a última revisão aplicada. Nunca o paciente.
- `InsuranceFact`: uma guia de convênio como os eventos a contaram: a guia e a operadora pelo `sysid`, o nome da operadora, o dia da consulta, o faturado, o pago e o glosado em centavos e a última revisão aplicada. Nunca o paciente, a carteirinha, o procedimento nem o número da guia.
- `Goal`: a meta de um profissional num mês, em receita recebida (centavos) ou consultas realizadas.

**Agenda (#26).** Por agenda e no total, pelos dias locais do início das consultas:

- **Consultas** são as não canceladas; **realizadas** e **faltas** pela situação.
- **Taxa de falta** = faltas ÷ (realizadas + faltas).
- **Cancelamentos** por motivo (pedido do paciente, do profissional, da clínica, remarcada para outra agenda, outro ou sem motivo).
- **Antecedência média**: os dias entre a marcação e o início, nas consultas por hora marcada não canceladas cuja marcação o evento contou.
- **Ocupação**: os minutos planejados sobre os minutos abertos da grade (`day_plan`), nos períodos por hora marcada; nos de ordem de chegada, as vagas tomadas sobre a capacidade.
- Os fatos contam a partir da configuração. A importação do histórico traz de uma vez até 92 dias de consultas passadas pelo `appointments` da agenda, sem a hora da marcação nem o motivo do cancelamento; o que já tem fato fica como está.

**Dinheiro (#27).** Do `receipts_report` e do `receivables` do Financeiro, como quem abre a página: faturado e contas emitidas no período (não canceladas), ticket médio, recebido líquido (pagamentos menos estornos) por forma e por profissional (o da consulta da conta) e o saldo em atraso hoje. Quem não lê o financeiro não vê a seção.

**Convênios (#28).** Com o Convênios ativo na organização, e para quem lê algum caixa do Financeiro, as guias das consultas do período por operadora e no total:

- **Faturado**, **pago** e **glosado** são a situação da guia no último evento: um recurso aceito sai do glosado.
- **Taxa de glosa** = glosado ÷ faturado. **Sem resposta** = o que a operadora ainda não pagou nem glosou.
- As guias contam a partir da configuração dos indicadores. O filtro de agenda e de profissional não vale aqui: o evento não os leva.
- Sem o Convênios ativo, o painel some; os fatos ficam e voltam com ele.

**Filtros e CSV (#29).** Período (até 366 dias), agenda e profissional, entre as agendas que o ator lê. O CSV tem uma linha por agenda e o total, separado por ponto e vírgula, com as células que começam por `=`, `+`, `-` ou `@` protegidas.

**Metas (#30).** Por profissional, mês e medida (uma de cada). O progresso é o recebido do profissional no mês (pelo relatório do Financeiro, como o ator) ou as consultas realizadas nas agendas dele. Sem leitura do financeiro, a meta de receita mostra "Sem leitura do financeiro".

**Registros.** Um consumidor por evento de consulta da agenda (`med_insights.fact_on_<evento>`), um para os das guias do Convênios (`med_insights.insurance_facts`), o passo de configuração `med_insights.board` e a entrada "Indicadores" do trilho, em Gestão.

## Telas (#232)

- **Resumo, Agenda, Financeiro e Metas** são abas. O período vem dos atalhos (este mês, mês anterior, este ano) ou das datas, e os números carregam numa região adiada depois que a página abre.
- **Período comparado:** o mês inteiro anterior para um mês começado no dia 1º, o ano inteiro anterior para o ano, e o mesmo número de dias antes para qualquer outro (`periods.py`).
- **Vencido a receber** é o de hoje e não é comparado: o Financeiro só informa as contas ainda abertas, e o vencido de um dia passado sairia menor do que foi.
- **Importar o histórico** tem página própria, para quem altera o quadro.
- O menu mostra Indicadores a quem lê o quadro e, antes da configuração, a quem administra o acesso.

## Acceptance

- Os números da agenda batem com as consultas do período: um evento repetido ou atrasado não muda nada.
- Cancelamento por motivo e antecedência vêm do evento; a falta conta na taxa só contra as realizadas.
- Os totais do financeiro batem com o relatório de recebimentos; o estorno sai do recebido.
- O ator não vê agenda nem profissional que não lê, nem pelo filtro nem pelo CSV.
- O faturado e o glosado de cada operadora batem com as guias; um evento repetido ou atrasado não muda nada, e o painel some sem o Convênios.
- A meta de receita progride com o recebido do profissional; a de consultas, com as realizadas.
- Quem só lê os indicadores não cadastra meta nem importa o histórico.

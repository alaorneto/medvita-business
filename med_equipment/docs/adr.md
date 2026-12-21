# Decisões: Equipamentos

## 1. Os requisitos do gerenciamento de equipamentos (#151)

Situação: aceito em 2026-12-21.

## Context

Clínicas com aparelhos respondem à vigilância sanitária pelo gerenciamento das tecnologias em saúde (ultrassom, eletrocardiógrafo, autoclave, laser, desfibrilador). A app Equipamentos é o inventário e o histórico desses aparelhos: ficha, plano de manutenção, ordem de serviço, uso no atendimento e custo. Este ADR registra o que a norma exige, o que a app grava e o que fica de fora.

### Fontes

Os textos foram lidos na base oficial de legislação da Anvisa (Datalegis) em 2026-12-21:

- **RDC Anvisa nº 509, de 27 de maio de 2021.** Gerenciamento de tecnologias em saúde em estabelecimentos de saúde. Publicada no DOU de 31/05/2021 e retificada em 02/06/2021, vigora desde 1º/07/2021 (art. 22) e está vigente. Revogou a RDC 2/2010 e a RDC 20/2012 (art. 21). Na Agenda Regulatória 2026-2027 não há tema de revisão dela.
- **RDC Anvisa nº 63, de 25 de novembro de 2011.** Boas práticas de funcionamento dos serviços de saúde. Vigente.
- **ABNT NBR 15943:2011.** Programa de gerenciamento de equipamentos de infraestrutura e de saúde. É paga e não foi lida: a app não diz cumpri-la. Os campos da ficha seguem o uso comum dos inventários de engenharia clínica, e o cliente pode completar o plano com o que a norma dele pede.

### O que a norma exige

A RDC 509 é de princípios. Ela não lista campos de inventário nem menciona manutenção preventiva, calibração ou segurança elétrica: esses detalhes ficam no Plano de Gerenciamento de cada estabelecimento.

| Exigência | Fonte | Como a app atende |
|---|---|---|
| Plano de gerenciamento de cada tipo de tecnologia, disponível à autoridade sanitária | RDC 509, art. 5º | Planos por equipamento (#153) e a exportação do inventário com a próxima data de cada plano (#157) |
| Critérios padronizados para cada etapa, do recebimento ao descarte | RDC 509, arts. 1º, 3º (XI, XIV) e 4º; RDC 63, art. 54 | Ciclo de vida com data, motivo e autor de cada passo (#152) |
| Registro sistemático da execução de cada etapa | RDC 509, art. 8º | Linha do tempo do equipamento e ordens de serviço seladas (#154) |
| Registro da manutenção corretiva e preventiva dos equipamentos | RDC 63, art. 23, IX | Ordem de serviço com o problema, o executor, as datas, o resultado, o laudo e o certificado anexado (#154) |
| Rastreabilidade: histórico, aplicação e localização do item | RDC 509, arts. 3º (XIX) e 15 | Local e responsável na ficha; uso por atendimento e profissional, sem paciente (#155) |
| Responsável de nível superior pelo plano, com avaliação anual | RDC 509, art. 7º | Responsável da ficha é um profissional do consultório; a avaliação anual fica fora (abaixo) |
| Terceirização só por contrato formal, sem isentar o estabelecimento | RDC 509, art. 6º; RDC 63, arts. 11 e 23 (V) | Executor "fornecedor" com o fornecedor do financeiro; o contrato vai como anexo da ficha |
| Guarda da documentação: Lei 8.159/1991 ou, na falta dela, no mínimo 5 anos | RDC 509, art. 16 | Nada é excluído (abaixo) |

A RDC 509 deixa fora os equipamentos gerais: mobiliário, máquinas de escritório, informática, telefonia e prevenção de incêndio (arts. 2º, §1º, e 3º, VII). A app não impede o cadastro deles, mas a documentação fala dos equipamentos de saúde.

## Decision

### Ficha do equipamento

| Campo | Obrigatório | Regra |
|---|---|---|
| Código patrimonial | sim, gerado | Numeração do núcleo, `EQ000001`, sem lacunas |
| Nome e tipo | sim | Texto; o tipo ("Ultrassom", "Autoclave") filtra a lista |
| Fabricante, modelo | não | Texto |
| Número de série | não | Único no livro quando informado |
| Registro ou notificação na Anvisa | não | 11 dígitos; vazio quando o produto é dispensado |
| Classe de risco | não | I, II, III ou IV (classes dos dispositivos médicos da Anvisa) |
| Local | não | Texto (sala, unidade) |
| Responsável | não | Profissional do consultório (Agenda médica) |
| Fornecedor | não | Fornecedor do financeiro do Core |
| Aquisição, fim da garantia | não | Datas; a garantia não vem antes da aquisição |
| Valor de aquisição, vida útil, valor residual | não | Centavos e meses; a depreciação pede os três |
| Recurso da agenda | não | Sala ou equipamento do Core de tipo `equipment` |
| Observações; anexos (manual, nota fiscal, contrato, certificados) | não | Anexos do núcleo, até 10 MB, PDF ou imagem |

Os campos facultativos são facultativos porque a norma não os exige e um consultório pequeno nem sempre tem o registro ou a nota de um aparelho antigo. Ficar sem eles não impede o plano nem a ordem.

### Ciclo de vida

Os estados ficam como propostos:

- `received`: recebido, ainda não liberado para uso;
- `in_service`: em uso;
- `maintenance`: em manutenção;
- `inactive`: inativo;
- `retired`: baixado.

As transições aceitas:

- `received → in_service`;
- `in_service ⇄ maintenance`;
- `in_service` ou `maintenance → inactive`;
- `inactive → in_service`;
- qualquer estado `→ retired`. A baixa é final e exige um motivo: descarte, doação, venda ou perda.

Cada transição grava a data, o motivo e o autor. A transição para `maintenance` e a volta para `in_service` também acontecem pela ordem de serviço. Inativar ou baixar um equipamento desliga o recurso dele na agenda, e reativar volta a ligar.

### Planos

Os tipos de plano são preventiva, calibração, segurança elétrica e qualificação. A periodicidade é contada em dias, meses ou usos. A próxima data parte da última ordem fechada do plano ou, antes da primeira, da data de início.

As situações do plano:

| Situação | Quando |
|---|---|
| "Em dia" | Antes do prazo de aviso |
| "A vencer" | Dentro do prazo de aviso: em dias para o plano por tempo, em usos para o plano por uso |
| "Vencido" | Passou da data, ou o contador chegou ao limite |
| "Suspenso" | O equipamento está inativo |

Equipamento baixado não aceita plano novo.

### Ordem de serviço

As ordens são preventiva, corretiva, calibração, segurança elétrica ou qualificação. Uma ordem pode partir de um plano ou ser avulsa.

Abrir uma ordem tem dois efeitos:

- o equipamento passa para `maintenance`;
- o recurso vinculado fica bloqueado na agenda até o fechamento, pelo bloqueio de sala do Core (`block_room`, medvita-core#432).

O fechamento leva:

- a data da execução;
- o resultado: aprovado, aprovado com restrição (com o texto da restrição) ou reprovado;
- o laudo;
- o custo das peças e o do serviço.

Uma calibração só fecha como aprovada com o certificado anexado. O fechamento sela a ordem com o selo do núcleo, que congela os campos e os anexos.

Depois do fechamento:

- **aprovado ou aprovado com restrição:** o equipamento volta a `in_service`, e o plano da ordem é reprogramado a partir da data da execução;
- **reprovado:** o equipamento fica `inactive`, e o recurso da agenda é desligado.

Em qualquer resultado, o bloqueio da agenda é liberado.

### Retenção

A RDC 509 manda guardar a documentação do gerenciamento por no mínimo 5 anos (art. 16). A app guarda mais do que isso: como toda a suíte, nunca exclui um registro.

- A ficha baixada fica no livro.
- O plano sai por `is_active`.
- A ordem fechada é selada.
- O uso e o custo ficam como foram gravados.

Nenhum registro da app tem dado pessoal de paciente: o uso guarda o atendimento e o profissional, nunca o paciente. Por isso a app não registra trava de retenção do paciente.

### Fora do escopo

- **Integração com o aparelho** (leitura do contador ou de alarmes pela rede): o contador sobe pelo uso registrado no atendimento.
- **Metrologia própria e acreditação:** a app guarda o certificado emitido pelo laboratório; ela não faz nem acredita calibração, nem calcula incerteza.
- **Controle de amostras de laboratório.**
- **Lançamento contábil da depreciação:** a app mostra o valor contábil, e a conta a pagar vai ao financeiro do Core pela origem da app (#156).
- **Avaliação anual da efetividade do plano** (RDC 509, art. 7º, §2º) e **notificação de evento adverso e queixa técnica** ao sistema de vigilância sanitária (art. 19): ficam com o responsável, fora da app.
- **Tecnologias que não são equipamento** (medicamentos, saneantes, cosméticos), que a RDC 509 também cobre.

## Consequences

- Um requisito novo da NBR 15943 ou da vigilância local entra por uma issue que muda este ADR e a ficha.
- O bloqueio de sala depende do Medvita Core 0.25, e a app declara a faixa desde a primeira versão.

# Decisões: Receita Saúde

## 1. Um contêiner próprio, e a leitura do caixa pelo serviço

## Context

O recibo fiscal nasce de um pagamento do financeiro, e a ideia inicial (#77) era derivá-lo do caixa. O núcleo só aceita `access_parent` para uma tabela da mesma app, e a regra da suíte é ler o dado de outra app pelo serviço dela. O evento `med_finance.payment_registered` traz só identificadores, e o consumidor roda sem ator, sem poder chamar `FinanceService.fiscal_data`.

## Decision

- **Livro.** A app tem um contêiner, `HealthReceiptBook`, um por organização, criado pelo passo "Receita Saúde" do assistente de configuração. Configuração dos profissionais, avisos de pagamento e recibos derivam dele.
- **Leitura de um recibo.** Pede o livro e, além dele, ler o caixa do pagamento (`FinanceService.desks`) ou ser o profissional do recibo (`SchedulingService.my_professional`).
- **Avisos de pagamento.** O consumidor só guarda um `PaymentNotice` com o pagamento e a conta.
- **Conferência.** O recibo nasce na conferência (`review_payments`), uma ação `POST` de quem lê o caixa. Ela lê `fiscal_data` como o ator e guarda no recibo o retrato dos dados fiscais (`personal_fields`).

## Consequences

- O recibo não depende de o caixa continuar legível para quem o emitiu: o profissional vê os seus mesmo sem ler o caixa.
- Um pagamento só vira recibo depois da conferência. A página mostra quantos esperam por ela.
- Um caixa que o ator não lê deixa o pagamento para quem o lê.
- O retrato fiscal é o que foi para a Receita. Uma correção da conta depois disso não muda o recibo: o caminho é cancelar e emitir de novo.

## 2. O canal de emissão é o lote do Carnê-Leão Web, sem intermediário e sem senha guardada (#76)

## Context

Pesquisa de 08/12/2026, nas fontes oficiais citadas.

- **Norma.** A IN RFB 2.240/2024, em vigor desde 01/01/2025, obriga o profissional pessoa física (médico, dentista, psicólogo, fisioterapeuta, fonoaudiólogo, terapeuta ocupacional) a emitir o recibo do Receita Saúde.
  - O recibo sai na data do pagamento, um por parcela (art. 3, §1).
  - A emissão retroativa é aceita até o último dia de fevereiro do ano seguinte (ADE Cofis 11/2025).
  - Quem não emite ou emite errado paga multa de R$ 100 por mês (art. 4).
  - O cancelamento é possível em até 10 dias da emissão (art. 7).
  - A norma não prevê retificação.
- **Conteúdo mínimo (art. 5).** CPF do prestador, do beneficiário e do pagador, registro no conselho, data de emissão, data do pagamento e valor.
- **Canais oficiais.** O app Receita Federal e o Carnê-Leão Web no e-CAC (manual do Receita Saúde v2.1, out/2025).
  - Desde 03/11/2025, o Carnê-Leão Web importa um arquivo de lote em "Escrituração › Importar Escrituração" (manual, pergunta 24).
  - O arquivo é um CSV separado por `;`, com até 1.000 linhas do mesmo ano e 16 colunas: data, código do rendimento R01.001.001, ocupação, valor, descrição, "PF", CPF do pagador e do beneficiário, indicador "S", CPF do profissional e registro.
  - Não há API oficial nem webservice publicado, nem no Integra Contador do Serpro.
- **Credencial.** Todo canal oficial exige conta gov.br prata ou ouro, do profissional ou de um representante com procuração eletrônica no e-CAC ("IRPF – Carnê Leão Web"). Nenhuma fonte oficial exige certificado e-CPF.
- **Intermediários avaliados.** Rebots (API REST), Tivita, SinapSYS e Agilize. Nenhum publica como se autentica junto à Receita: o mais provável é procuração mais automação do portal. Nenhum diz pedir a senha gov.br, e nenhum o descarta. Os preços são só por cotação.

## Decision

- **Canal.** O canal da app é o **arquivo de lote oficial**.
  - A app gera o CSV dos recibos pendentes de um profissional num ano (`export_batch`).
  - O profissional, ou um representante com procuração, o importa no Carnê-Leão Web com o próprio login gov.br.
  - O número de cada recibo é registrado na app (`register_issuance`), ou o do lote inteiro pela lista que o site devolve (ADR 3).
  - Um lote que não foi importado volta a pendente (`undo_batch`).
  - A emissão um a um no app oficial, com o número registrado depois, é o modo assistido (#80).
- **Senha gov.br.** A app nunca guarda, recebe nem pede a senha gov.br, nem nenhuma credencial do profissional. Qualquer canal que exija isso está recusado.
- **Intermediários.** Ficam fora até que um deles documente o mecanismo: procuração eletrônica para o CNPJ dele, nunca a senha. Também precisam de contrato de operador (LGPD) e de ambiente de homologação. Quando um cumprir isso, ele entra atrás da interface abaixo, com uma issue e um ADR próprios.
- **Interface de backend.** Emitir, consultar e cancelar são os passos da situação do recibo:
  - `pending` → `sent` (lote gerado) → `issued` (número registrado) ou `rejected`;
  - `issued` → `cancel_pending` → `cancelled`.
  - Um backend automático futuro faz os mesmos passos num job do núcleo, com idempotência pelo `sysid` do recibo.
- **Campos obrigatórios.** CPF do profissional, do pagador e do beneficiário (o do pagador quando é o mesmo), valor, data do pagamento e ocupação. A descrição é opcional, até 255 caracteres.
  - O registro no conselho fica vazio no arquivo: o manual o dispensa quando o profissional tem um só, e a agenda não traz o número no formato que o arquivo pede. Quem tem mais de um registro ativo o informa na configuração (ADR 3).

## Consequences

- O modo "automático" da configuração (#78) quer dizer "sem revisão": o recibo vai direto para o próximo lote. Nada sai da app sozinho para a Receita. A #81 passa a entregar o lote.
- O custo é zero e não há dado pessoal com terceiro além da própria Receita.
- O trabalho manual cai de um recibo por vez para um lote por fechamento. Como o recibo deveria sair na data do pagamento, a página recomenda gerar o lote com frequência, e o prazo legal de fevereiro limita o atraso.
- O cancelamento é feito pelo profissional no app oficial, em até 10 dias; a app só o lembra e registra.
- Uma API oficial ou um intermediário aceito entra como outro backend, sem mudar a situação do recibo.

Fontes:

- IN RFB 2.240/2024 (reprodução em normaslegais.com.br): <https://www.normaslegais.com.br/legislacao/instrucao-normativa-rfb-2240-2024.htm>
- Manual do Receita Saúde v2.1: <https://www.gov.br/receitafederal/pt-br/centrais-de-conteudo/publicacoes/manuais/orientacao-tributaria/receita-saude-2.1.pdf>
- Notícia do lote, de 03/11/2025: <https://www.gov.br/receitafederal/pt-br/assuntos/noticias/2025/novembro/disponibilizada-nova-funcionalidade-para-emissao-em-lote-de-recibos-do-receita-saude>
- Procuração no e-CAC: <https://www.gov.br/pt-br/servicos/cadastrar-ou-cancelar-procuracao-para-acesso-ao-e-cac>

## 3. A lista de recibos gerados é lida pelos dados fiscais, e não pela posição das colunas (#266)

## Context

Pesquisa de 23/12/2026.

**Documentado pela Receita Federal:**

- Depois da importação, o Carnê-Leão Web baixa até três arquivos: os erros em PDF, as linhas com erro em CSV e a lista dos recibos gerados em CSV. A lista também fica em Escrituração › Histórico da Escrituração.
- A lista traz a numeração de cada recibo (manual do Receita Saúde v2.1, pergunta 24, passo 7).
- As linhas com erro que não forem corrigidas são desprezadas, e a importação fica parcial.
- Desfazer a escrituração cancela os recibos dela.
- O número tem a forma `315.231.25.00001` (figuras 13 a 15 do manual).
- O arquivo de lote tem 16 colunas separadas por `;`, e a pergunta 24 traz um exemplo de linha. O registro profissional só pode ficar vazio para quem tem um único registro ativo.

**Não documentado:** as colunas, a ordem, o separador, o cabeçalho e a codificação da lista; e a codificação do arquivo de lote. Não achamos exemplo público da lista.

## Decision

- **Número.** É a célula com a forma `000.000.00.00000`, ou com os mesmos 12 ou 13 dígitos sem pontos, como uma planilha os deixa. Uma linha com nenhum ou com dois números fica de fora.
- **Recibo.** A linha é do recibo com o mesmo dia, o mesmo valor e os mesmos CPFs, entre os que esperam o número e que a pessoa pode registrar. Se dois recibos diferentes servem, a linha fica de fora.
- **Recibos iguais.** Mesmo dia, valor e pessoas são o mesmo para a Receita: cada um recebe um dos números, pela descrição quando a lista a repete, ou na ordem do lote.
- **Conferência.** A página mostra o que foi reconhecido e o que ficou de fora, e só grava depois da confirmação, tudo ou nada. Entre as duas viajam só os identificadores, as revisões e os números, assinados e válidos por uma hora.
- **Arquivo.** É lido e não é guardado. Um problema leva o número da linha e um código, nunca o conteúdo.
- **Lote.** A descrição vai sem acentos, ponto e vírgula nem aspas, porque o manual não prevê aspas nem diz a codificação. O registro profissional é um campo opcional da configuração.

## Consequences

- A lista funciona com qualquer ordem de colunas, e a app recusa o que não reconhece, em vez de adivinhar.
- Se a lista real não trouxer o dia, o valor ou um CPF, nenhuma linha é reconhecida e o registro manual continua valendo. **Falta conferir com um arquivo real.**
- O recibo sai sem acentos na descrição. Confirmada a codificação, eles podem voltar.
- Uma mudança na forma do número pede uma nova versão da app.

Fontes:

- Manual do Carnê-Leão, seção Escrituração: <https://www.gov.br/receitafederal/pt-br/assuntos/meu-imposto-de-renda/pagamento/carne-leao/manual>
- Formato do arquivo de escrituração: <https://www.gov.br/receitafederal/pt-br/assuntos/meu-imposto-de-renda/pagamento/carne-leao/manual/formato-arquivo>
- Manual do Receita Saúde v2.1: <https://www.gov.br/receitafederal/pt-br/centrais-de-conteudo/publicacoes/manuais/orientacao-tributaria/receita-saude-2.1.pdf>

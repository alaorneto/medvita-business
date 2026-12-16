# med_intake: Pré-consulta

Regras do repositório: [`../AGENTS.md`](../AGENTS.md), e por ele as do núcleo e do Medvita Core. Este arquivo só traz o que é próprio desta app.

## Propósito e limites

Formulários de pré-consulta da clínica, respondidos pelo paciente antes da consulta por um link público, sem conta, e revisados pela equipe antes de entrar no cadastro e no prontuário (épico #170, decisões em `docs/adr.md`).

**Não faz:** assinatura do paciente, envio de arquivo, condição de mais de um nível, escore calculado, formulário sem consulta e entrada automática no cadastro ou no prontuário (ADR 1).

## Tabelas

- **Contêiner:** `IntakeCenter`.
- **Derivadas:** `IntakeForm` (o rascunho, em JSON), `IntakeFormVersion` (a definição publicada, imutável) e `AppointmentTypeForm` (o formulário de cada tipo de consulta). Nenhuma guarda dado de paciente.

## Invariantes

1. A definição de um formulário só muda pelas funções de `definition.py`, e o serviço confere a definição inteira (`check`) antes de gravar. Tipo, bloco e destino são vocabulários fechados; nenhuma pergunta escrita pela clínica tem destino.
2. A condição de exibição tem um nível: aponta para uma pergunta anterior, não condicional, de sim ou não ou de escolha, e para uma resposta que ela tem. Mover ou remover o que quebraria uma condição é recusado.
3. As chaves das seções e das perguntas nunca se repetem no formulário (`next`), para a resposta seguir ligada à pergunta entre versões.
4. Uma versão publicada nunca muda (`immutable_fields`) e nunca é apagada; desativar um formulário só impede pedidos novos.
5. Só quem altera a central (a administração) cria, muda, publica e liga a tipo de consulta; quem só lê vê os formulários, e quem não lê não vê nada.
6. As perguntas dos blocos prontos são fixas: o bloco entra e sai inteiro.

## Testes e especificação

- Testes: `python -m pytest med_intake/tests -q -n auto` a partir da raiz, com o ambiente de `docs/development.md`. `test_definition.py` roda sem banco.
- Especificação em `docs/spec.md`, decisões em `docs/adr.md` e contrato em `docs/service-api.md`.

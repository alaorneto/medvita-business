# med_intake: Pré-consulta

Regras do repositório: [`../AGENTS.md`](../AGENTS.md), e por ele as do núcleo e do Medvita Core. Este arquivo só traz o que é próprio desta app.

## Propósito e limites

Formulários de pré-consulta da clínica, respondidos pelo paciente antes da consulta por um link público, sem conta, e revisados pela equipe antes de entrar no cadastro e no prontuário (épico #170, decisões em `docs/adr.md`).

**Não faz:** assinatura do paciente, envio de arquivo, condição de mais de um nível, escore calculado, formulário sem consulta e entrada automática no cadastro ou no prontuário (ADR 1).

## Tabelas

- **Contêiner:** `IntakeCenter`.
- **Derivadas:** `IntakeForm` (o rascunho, em JSON), `IntakeFormVersion` (a definição publicada, imutável) e `AppointmentTypeForm` (o formulário de cada tipo de consulta), sem dado de paciente; `IntakeRequest` (o pedido de uma consulta, com o rascunho das respostas) e `IntakeAnswer` (a resposta selada), com dado de saúde nos campos sensíveis.

## Invariantes

1. A definição de um formulário só muda pelas funções de `definition.py`, e o serviço confere a definição inteira (`check`) antes de gravar. Tipo, bloco e destino são vocabulários fechados; nenhuma pergunta escrita pela clínica tem destino.
2. A condição de exibição tem um nível: aponta para uma pergunta anterior, não condicional, de sim ou não ou de escolha, e para uma resposta que ela tem. Mover ou remover o que quebraria uma condição é recusado.
3. As chaves das seções e das perguntas nunca se repetem no formulário (`next`), para a resposta seguir ligada à pergunta entre versões.
4. Uma versão publicada nunca muda (`immutable_fields`) e nunca é apagada; desativar um formulário só impede pedidos novos.
5. Só quem altera a central (a administração) cria, muda, publica e liga a tipo de consulta; quem só lê vê os formulários, e quem não lê não vê nada.
6. As perguntas dos blocos prontos são fixas: o bloco entra e sai inteiro.
7. O pedido guarda da data de nascimento só o resumo com chave (`requesting.birth_check`); o token do link nunca é guardado, e o link só aparece na resposta de `request_form` e `resend`.
8. A página pública (`public.py`) é a única que lê o pedido sem ator, e só pelo registro e pelo link da visita. Ela não mostra dado do cadastro, confere a data em todo envio, e não desativa o link pelo qual é visitada: usa `requesting.revoke_later`, porque o núcleo grava o uso desse link logo depois.
9. O núcleo desfaz toda página respondida com 4xx: o que precisa ficar gravado (a tentativa errada, o bloqueio) responde 200; a seção com erro responde 400 e não grava nada.
10. Cada seção cabe em `MAX_SECTION_FIELDS` (40) campos, porque o núcleo entrega ao handler no máximo 50 de um envio.
11. A resposta nasce selada e nunca muda; o evento `form_answered`, a linha do tempo e o relatório do titular nunca levam resposta.

## Testes e especificação

- Testes: `python -m pytest med_intake/tests -q -n auto` a partir da raiz, com o ambiente de `docs/development.md`. `test_definition.py` e `test_answering.py` rodam sem banco; `tests/scenario.py` monta as duas organizações com agenda e o formulário "Curta".
- Especificação em `docs/spec.md`, decisões em `docs/adr.md` e contrato em `docs/service-api.md`.

## Revisões e envio

- Fora da aba Pré-consulta e do atendimento, nenhuma contribuição mostra resposta: o destaque do paciente da vez só diz quando ela chegou. A aba lê uma resposta por vez, e só ela entra na trilha.
- A revisão de cadastro só expõe destinos `patient.*` e `coverage.*`. Leitura clínica exige prontuário legível e `record_read`. A resposta selada nunca recebe a decisão do revisor.
- O consumidor de agenda apenas sinaliza o trabalho. O job com o ator da configuração revalida permissões antes de pedir o formulário. O job de sistema de envio recebe só o identificador do pedido.

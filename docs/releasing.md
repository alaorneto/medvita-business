# Publicação

As apps do Medvita Business formam uma suíte e andam num só trem de versão: a suíte e as apps têm sempre a mesma versão, escrita pela automação no `suite.json` e nos manifestos. Ninguém edita a versão nem o `CHANGELOG.md` à mão.

## O que o responsável cadastra uma vez

Em Settings → Secrets and variables → Actions deste repositório, com a mesma chave do publicador `katua-tech` usada no Medvita Core e no Nutri:

| Onde | Nome | Conteúdo |
|---|---|---|
| Secrets | `SKAPP_SIGNING_KEY` | a chave privada, o arquivo PEM inteiro |
| Variables | `SKAPP_PUBLIC_KEY` | a chave pública, o arquivo PEM inteiro |

A chave privada fica numa máquina confiável, fora do Git. Uma chave diferente da usada nos outros repositórios faria a instância recusar os pacotes: ela confia num publicador por chave.

## Como uma versão sai

1. Um PR com o label `release` entra na `main`. O check "Verificação do PR" mostra antes a prévia da versão.
2. O workflow **Versão e release** calcula o número, escreve a versão no `suite.json` e nos manifestos, atualiza o `CHANGELOG.md` e cria a tag `v<versão>` e a GitHub Release.
3. O workflow **Publicação dos pacotes** (`.github/workflows/publish.yml`) roda quando o anterior termina. Ele pega a release final mais nova que ainda não tem `.skapp`, instala o núcleo que a tag fixa no `ci.yml` dela e chama `tools/publish_packages.py`, que monta com `build-suite` um `.skapp` por app e o `.sksuite` da suíte, assina, confere e gera o índice. No fim, anexa os pacotes, a chave pública e o índice.

Sem a chave cadastrada, o passo 3 só avisa e a release fica sem pacotes. Depois de cadastrar, publique à mão: `gh workflow run publish.yml -f tag=v<versão>`. Uma pré-release também é publicada à mão, e entra no canal dela (`alpha`, `beta` ou `rc`).

As versões v0.1.0 a v0.5.0 são anteriores a essa rotina e não têm pacotes.

## O índice

A instância instala e atualiza a suíte em `/platform/updates/`, com este repositório cadastrado na aba "Fontes", o publicador `katua-tech` e o canal `stable`. As apps do Medvita Core, de que estas dependem, vêm da fonte do repositório do Core. O agente lê o `skeleton-index.json` da release marcada **Latest** no GitHub e baixa cada pacote da release que a entrada aponta (`<tag>/<arquivo>`). Por isso:

- o índice é acumulado: o novo leva as entradas do anterior e vai sempre para a release Latest, mesmo quando a versão publicada é de manutenção;
- um pacote publicado nunca é montado de novo nem trocado: numa release que já tem os `.skapp` e o `.sksuite`, eles são baixados, conferidos e indexados;
- o índice vale 120 dias e é renovado no dia 1 de cada mês. Para renovar à mão, `gh workflow run publish.yml` sem tag. O GitHub desliga o agendamento depois de 60 dias sem atividade no repositório, e um índice vencido bloqueia a fonte (`catalogue_verification_failed`).

## Como conferir

- `gh run list --workflow publish.yml --limit 1` termina com sucesso.
- A release tem `io.medvita.<nome>-<versão>.skapp` para cada app, `io.medvita.business-<versão>.sksuite` e `katua-tech.pub.pem`, e a release Latest tem o `skeleton-index.json`.
- Em `/platform/updates/`, a fonte deste repositório mostra a suíte Medvita Business na versão nova, e nenhuma app dela aparece em "Disponíveis para instalar".

Se a publicação parar no meio, apague da release os `.skapp` e o `.sksuite` que ela já tem e rode-a de novo com a tag. Ela recusa completar o que falta: o `.sksuite` fixa o conteúdo de cada app, e cada montagem gera arquivos diferentes. Apagar é seguro enquanto o índice não foi anexado, porque ele vai por último e sem ele nenhuma instância vê os pacotes. Se só o índice faltou, basta rodar de novo.

## Das apps avulsas para a suíte

Até a v0.9.0 cada app era publicada avulsa (`med_<nome>-<versão>.skapp`). Essas versões continuam no índice, com os mesmos pacotes, mas a instância não as oferece mais sozinhas: uma app que é membro de uma suíte do índice só é instalada por ela.

Numa instância que já tem apps avulsas, a suíte aparece com o botão "Completar a suíte". Não há nada a marcar: o plano atualiza as que já estão instaladas, instala as que faltam e passa todas para a suíte. Os dados e a configuração ficam, e a app que uma clínica já usava continua ligada nela. Duas coisas mudam:

- a disponibilidade passa a ser uma só, a mais restritiva entre as das apps instaladas: confira-a em seguida, em Aplicativos instalados;
- para ligar as que faltam, a clínica ativa a suíte, que liga todas.

## Da suíte com opcionais para a suíte inteira

Da v0.10.0 à v0.12.0 só a Assinatura digital era obrigatória, e o operador marcava as outras. Desde a versão seguinte todas são obrigatórias (#276). Em quem já tem a suíte:

- **Na instância:** "Atualizar a suíte" instala também as apps que tinham ficado de fora.
- **Na organização:** nenhuma app ligada é desligada. Uma clínica que tinha só parte delas vê a suíte como **Desligada**, em Aplicativos, até alguém clicar em "Ativar a suíte", que liga as que faltam. Até lá, as que já estavam ligadas continuam funcionando, mas nenhuma pode ser ligada ou desligada sozinha.
- **Nos pacotes do produto (`AppBundle`):** um pacote que cita a suíte passa a trazer as 18 apps. Confira os preços e a descrição dele antes de atualizar; salvar o pacote de novo tira dele a lista antiga de opcionais.

## Ensaio

O job `packages` do CI roda a mesma rotina em todo PR, com uma chave descartável: publica a suíte e as apps, recusa uma release sem o `.sksuite`, publica de novo sem remontar nada e renova o índice. Nada sai do job. Na sua máquina (Linux, macOS ou WSL), com o núcleo instalado:

```bash
python -m skeleton.system.packages keygen --private-key var/ensaio.pem --public-key var/ensaio.pub.pem
python tools/publish_packages.py publish --tag v<versão dos manifestos> --ref HEAD --work var/ensaio \
  --private-key var/ensaio.pem --public-key var/ensaio.pub.pem
```

## Desfazer

Uma versão publicada não é editada. Se um pacote saiu com defeito, corrija numa issue e publique a versão seguinte. A tag não é reaproveitada.

# Desenvolvimento

Como preparar o ambiente, rodar os testes e conferir os pacotes das apps do Medvita Business. As regras de implementação estão no `AGENTS.md`; este guia é só o procedimento.

## Ambiente

```text
medvita-business/     <- raiz do repositório git; não é pacote Python
  .venv/              <- virtualenv só deste repositório, com o núcleo instalado
  var/medvita-core/   <- checkout do Medvita Core na tag fixada (ignorado pelo Git)
  med_<nome>/         <- uma app por diretório
  tests/apps/med_business_example/   <- a app de referência, que nunca é publicada
```

Duas coisas vêm de fora, nunca por cópia de código:

- **O núcleo (Skeleton)** entra no virtualenv pelos wheels anexados à release `SKELETON_REF` de `.github/workflows/ci.yml` (hoje `v0.43.0`): o do núcleo e o da biblioteca de protocolo (`skeleton-protocol`, fora do PyPI), conferidos contra o `SHA256SUMS` da release.
- **As apps do Medvita Core** (Pacientes, Agenda médica, Prontuário, Financeiro) vêm de um checkout da tag `MEDVITA_CORE_REF` do mesmo arquivo (hoje `v0.34.0`) e entram como apps de desenvolvimento, como no CI.
- **As bibliotecas que uma app leva no pacote** (`python_dependencies` do `manifest.json`, hoje só o pyHanko da Assinatura digital) vêm do PyPI pelo `tools/app_wheels.py`, que baixa cada wheel pelo nome exato do arquivo e confere o SHA-256 do manifesto: os testes rodam com os mesmos bytes do pacote.

```bash
uv venv --python 3.14 .venv
. .venv/Scripts/activate        # no Linux e no macOS: . .venv/bin/activate
bash tools/install_core.sh pytest==9.2.0 pytest-django==4.14.0 pytest-xdist==3.8.0 ruff==0.17.4
git clone --depth 1 --branch v0.34.0 https://github.com/alaorneto/medvita-core var/medvita-core
```

Depois, os wheels das apps (de novo sempre que um `manifest.json` mudar a lista):

```bash
for root in med_*/; do python tools/app_wheels.py fetch "$root" --dest var/app-wheels; done > var/app-wheels.txt
python -m pip install $(cat var/app-wheels.txt)
```

Para trocar a versão de uma dessas bibliotecas, baixe os wheels novos (só puros, `py3-none-any`: o que é nativo vem do núcleo) e grave-os no manifesto com `python tools/app_wheels.py pin <app> <wheels>`. Ele reescreve `python_dependencies` e as entradas `wheels/` de `files`, que o núcleo confere no manifesto de origem. Os wheels nunca entram no repositório.

`tools/install_core.sh` lê `SKELETON_REF` do `ci.yml` quando a variável não está definida. Sem `uv`, `python -m venv .venv` serve. Para pôr o Medvita Core em outro lugar, defina `MEDVITA_CORE_PATH`.

Quando as tags sobem no `ci.yml`, reinstale o núcleo e troque o checkout: apague `var/medvita-core` e clone a tag nova. O wheel do protocolo pode mudar de conteúdo sem mudar de versão (a v0.27.0 traz outro `skeleton_protocol-0.20.0`), e o `pip` não reinstala uma versão que já está no virtualenv: se o núcleo novo falhar ao importar algo de `skeleton_protocol`, reinstale esse wheel da release com `python -m pip install --force-reinstall --no-deps <wheel>`. `tools/devenv.py` avisa, num comentário, quando o checkout falta ou está em outra tag.

## Variáveis

`tools/devenv.py` imprime as variáveis de desenvolvimento, com os caminhos absolutos calculados:

```bash
eval "$(python tools/devenv.py)"
```

No PowerShell: `python tools/devenv.py --powershell | Invoke-Expression`. O CI usa `--dotenv`, no formato do `$GITHUB_ENV`.

| Variável | Valor |
|---|---|
| `DJANGO_SETTINGS_MODULE` | `skeleton.testing.host.settings`: o projeto hospedeiro do núcleo |
| `SKELETON_DEV_APPS` | na ordem de carga: as quatro apps do Medvita Core, as apps daqui (`med_*` com `manifest.json`, uma dependência antes de quem depende dela) e a app de referência |
| `SKELETON_BUNDLED_APPS` | `calendar,ledger`: as apps first-party de que a agenda e o financeiro dependem |
| `SKELETON_TEST_ALLOW_SCHEMA_RESET` | `1`: autoriza recriar o schema do banco de teste |
| `TEST_DATABASE_URL` | banco de teste com a role `skeleton_runtime` (asserções) |
| `TEST_MIGRATION_DATABASE_URL` | o mesmo banco com a role `skeleton_owner` (migrations) |
| `SKELETON_TEST_PG_DUMP` | opcional: caminho do `pg_dump` da mesma versão do servidor; num `.env` lido pelo bash, com `/` (`C:/...`), porque o `.` do bash apaga as `\` |

As duas URLs têm senha: ficam no ambiente ou num `.env` na raiz, que o Git ignora (`set -a; . ./.env; set +a` no bash). O script nunca as imprime.

## Banco de teste

O nome do banco termina em `_skeleton_test`, as migrations rodam como `skeleton_owner` e toda asserção roda como `skeleton_runtime`; o `conftest.py` recusa outro nome. Para provisionar num PostgreSQL que você administra, com um banco por worker do `pytest -n`:

```bash
SKELETON_TEST_ADMIN_DATABASE_URL=postgres://postgres:<senha>@127.0.0.1:5432/postgres \
SKELETON_TEST_OWNER_PASSWORD=<senha do owner> SKELETON_TEST_RUNTIME_PASSWORD=<senha do runtime> \
python -m skeleton.testing.database provision --database med_skeleton_test --workers 4
```

Desde o Skeleton 0.34 o bootstrap instala a extensão `pg_trgm` no schema `public`: o servidor precisa dos módulos contrib, e um banco de teste provisionado antes precisa ser provisionado de novo.

Sem PostgreSQL instalado, `python tools/dev_postgres.py start --workers 4`, na pasta de um clone do Skeleton, sobe um servidor descartável (sem Docker) com `local_skeleton_test` e um banco por worker; `python tools/dev_postgres.py env` mostra as URLs a copiar para o `.env`. Se o PostgreSQL embutido vier sem `pg_trgm`, defina `SKELETON_TEST_POSTGRES_BIN` com o diretório de binários de uma instalação completa antes de criar o servidor.

A fixture `skeleton_db` escolhe o banco do worker (`<base>_gwN_skeleton_test`), migra o schema uma vez por execução (o primeiro worker migra e os outros leem o `pg_dump` dele) e, antes de cada teste, o recria a partir desse `pg_dump`. Sem `pg_dump`, ou com `MED_TEST_SCHEMA_TEMPLATE=0`, cada teste migra do zero. A fixture `clinic` monta duas organizações (A e B) com os perfis da suíte e as quatro apps do Medvita Core ativas; `clinic.activate("<label>")` ativa uma app daqui nas duas.

**Retratos do banco** (`tests/snapshots.py`, #163). Montar `clinic` e a fixture da app (`ready`, `scenario`) custa segundos por teste, e o corpo do teste, centésimos. Por isso:

- o primeiro teste de um worker que monta `clinic`, e cada fixture feita só sobre o elo anterior (`ready(clinic)`), guarda um `pg_dump` do schema logo depois dela e uma cópia do valor;
- os testes seguintes do worker que pedem a mesma cadeia recriam o schema a partir desse retrato e recebem uma cópia nova do valor, sem rodar a fixture. Cada teste continua partindo de um schema recriado do zero, só que já com as linhas que a fixture gravaria.

Uma fixture só entra na cadeia quando:

- é de escopo de função;
- não tem `yield` nem `params`;
- o único argumento dela é o elo anterior;
- nada que possa mexer no banco ou no relógio é montado antes dela no teste. Valem só as fixtures do pytest e do pytest-django.

Fora disso, a fixture roda como sempre. Por isso:

- a fixture da app não recebe `settings` nem outra fixture;
- num teste, as fixtures da cadeia vêm antes das outras (`def test_x(ready, whatsapp)`);
- o endereço público da instância (`SKELETON_PUBLIC_URL`) já vem definido em todo teste pelo `conftest.py`.

`--dist loadfile` mantém os testes de um arquivo no mesmo worker, e o mesmo retrato. `MED_TEST_SNAPSHOTS=0` desliga os retratos, para investigar um teste que só falha acompanhado de outros.

## Comandos

Todos a partir da raiz, com o virtualenv e as variáveis carregados.

| Para | Comando |
|---|---|
| Checks do Django e do núcleo | `python tools/system_checks.py`: o `django check --fail-level WARNING` que tolera só o `skeleton.W063` (as apps do Medvita Core declaram a suíte, que só existe numa instalação). Reprova o W019, import de outra app fora do `service_api` |
| Criar migration | `python -m django makemigrations <label>`, depois `python -m django record_infrastructure <label> --write`, depois `migrations.leaves` do manifesto |
| Conferir que não falta migration | `python -m django makemigrations --check --dry-run` |
| Testes de uma app | `python -m pytest med_<nome>/tests -q` |
| Suíte inteira | `python -m pytest -q -n auto --dist loadfile` |
| Uma das partes do CI (#202) | `python -m pytest -q -n auto --dist loadfile $(python tools/test_shard.py 1 6)` |
| Orçamento das telas (#142) | `python -m pytest tests/test_page_budget.py -q -s`, sozinho e sem `-n` (veja abaixo) |
| Lint | `ruff check .` e `ruff format --check .` |
| Diagnóstico de um pacote | `python -m skeleton.system.packages doctor med_<nome> --git-ref HEAD` (só enxerga o que está commitado; sem `--git-ref`, reprova o `.gitattributes` da app, que é `export-ignore`) |
| Diagnóstico da suíte (#270) | `python -m skeleton.system.packages suite-doctor . --git-ref HEAD --bundled-app calendar --bundled-app ledger`: `suite.json`, versão e publicador de todas as apps e o `doctor` de cada uma |
| Conteúdo de um `.skapp` | `python tools/check_package.py <arquivo>.skapp med_<nome>`: reprova arquivo de desenvolvimento, do repositório ou de outra app, e pacote sem `LICENSE` |

O `build` do pacote precisa de um sistema de arquivos POSIX (`os.O_NOFOLLOW`); no Windows, ele roda só no CI ou no WSL.

## Orçamento das telas

O núcleo exige que toda página responda em `SKELETON_REQUEST_BUDGET_MS` (300 ms por padrão) no servidor. `tests/test_page_budget.py` mede as telas das apps daqui contra esse orçamento, no molde do teste de mesmo nome do Medvita Core:

- cada app é medida numa clínica só dela, montada pelo cenário dos testes dela (`med_<app>/tests/scenario.py`), com as poucas linhas a mais que fazem as listas e as fichas mostrarem algo, sempre pelos serviços públicos;
- cada pessoa da organização A (recepção, médica, financeiro e administração) abre toda rota da app que só recebe a organização (início, configurações, passo de implantação) e as páginas com id que o cenário criou, e segue os links: o que cai numa app daqui é medido e seguido; uma ficha do Medvita Core (uma rota com id: a cobrança com o painel da Receita Saúde, o paciente com as mensagens, o atendimento com a sala da teleconsulta) alcançada de uma página daqui é medida, e dela só se seguem os links para as apps daqui. O início e as configurações das apps do Medvita Core, que o menu liga de toda página, ficam com o teste de lá. O Portal do paciente é percorrido também como o paciente que aceitou o convite;
- cada rota é pedida uma vez para aquecer e depois três vezes; a mediana tem de caber no orçamento, e uma rota acima dele é medida de novo antes de contar;
- a rede fica fechada durante a medição (`outbound_double` do núcleo): uma tela que chama um provedor reprova; uma tela que responde com erro do servidor também, salvo se estiver em `KNOWN_ERRORS` com a issue que a corrige (hoje `med_reception:setup`, #221);
- um percurso que não alcança o mínimo de rotas de uma app (`MIN_ROUTES`) reprova, em vez de passar vazio; e uma app nova sem entrada no teste também.

O tempo só se mede com a máquina livre: com `-n` o teste é pulado, o arquivo fica fora dos `testpaths` e das partes do `tools/test_shard.py`, e roda sozinho:

```bash
python -m pytest tests/test_page_budget.py -q -s
```

Com `-s`, ele mostra por app as páginas acima de 80 % do orçamento. Uma rota acima do orçamento hoje só passa se estiver em `KNOWN_OVER`, com a issue que a corrige; a lista só diminui. Uma app nova entra no teste (`PREPARE` e `MIN_ROUTES`) na issue que a cria. Numa máquina de desenvolvimento lenta, confirme uma página acima do orçamento rodando de novo antes de tratá-la como lenta.

## O que o CI roda

`.github/workflows/ci.yml`, em todo PR e na `main`:

| Job | O que faz |
|---|---|
| `lint` | `ruff check .` e `ruff format --check .` |
| `test` (Python 3.12 e 3.14) | PostgreSQL 16 descartável, o núcleo pelos wheels da release, o Medvita Core pelo checkout da tag em `var/medvita-core`, os wheels de `python_dependencies` das apps (`tools/app_wheels.py`), os bancos por worker, `tools/system_checks.py`, `makemigrations --check` e a suíte com `pytest -n 4`, em seis partes por versão do Python (`tools/test_shard.py` reparte os arquivos por tamanho e confere com `--check 6` que nenhum fica fora), com a memória do executor no log a cada minuto. Depois da parte 2 do Python 3.14, o orçamento das telas (`tests/test_page_budget.py`), sozinho e sem `-n` |
| `packages` | Para cada app daqui e a de referência, a partir da árvore commitada: `doctor`, `build` com uma chave descartável do job e os wheels de `python_dependencies` conferidos pelo SHA-256, `tools/check_package.py`, `validate`, `inspect` e `extract`. Depois, o [ensaio da publicação](releasing.md#ensaio) com `tools/publish_packages.py` |
| `CI` | O agregador que o ruleset da `main` exige: falha se qualquer job acima falhar |

O CI nunca chama serviço externo real: as integrações usam um dublê do backend da app (`AGENTS.md`).

## Uma app nova

1. Crie `med_<nome>/` no formato da app de referência (`tests/apps/med_business_example/`): `manifest.json` com `app_id` `io.medvita.<nome>`, `publisher` `katua-tech` e as apps de que ela depende em `dependencies`; `LICENSE`; `.gitattributes` com `export-ignore` para os arquivos de desenvolvimento; `AGENTS.md`; `docs/spec.md` (com `## Contract` e `## Acceptance`), `docs/adr.md` e, com `service_api`, `docs/service-api.md`.
2. Acrescente o manifesto em `[[versioning.files]]` de `.github/dev-workflow.toml`, no epic da app: todas andam num só trem de versão.
3. Siga o checklist de [pontos de extensão](extension-points.md#checklist-de-uma-app-nova) e acrescente a linha da app em [conformidade](compliance.md).
4. Acrescente a app ao [orçamento das telas](#orçamento-das-telas): a montagem dela em `PREPARE` (o cenário dos testes dela e o mínimo de dados que faz as telas mostrarem algo) e o mínimo de rotas em `MIN_ROUTES`. Sem isso o teste reprova.
5. `tools/devenv.py`, os testes, o job `packages` e a [publicação](releasing.md) passam a incluí-la sozinhos.

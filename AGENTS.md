# Instruções para agentes: Medvita Business

## Contrato do núcleo e da suíte

Valem integralmente aqui, e não são repetidos:

- o `AGENTS.md` do Skeleton, na tag da release do núcleo instalada (`SKELETON_REF` em `.github/workflows/ci.yml`): <https://github.com/alaorneto/skeleton/blob/v0.46.0/AGENTS.md>;
- o `AGENTS.md` do Medvita Core, na tag da release instalada (`MEDVITA_CORE_REF` em `.github/workflows/ci.yml`): <https://github.com/alaorneto/medvita-core/blob/v0.37.0/AGENTS.md>, e o sistema de design **v6** em `DESIGN.md` do Medvita Core (`alaorneto/medvita-core#329`). As regras da suíte (camadas, acesso por contêiner, relações entre apps, dinheiro, datas, texto visível, interface v6, dados pessoais e de saúde, retenção, testes) são as de lá.

Em divergência, vale o do núcleo; depois, o do Medvita Core. Este arquivo guarda só o que é próprio do Medvita Business.

## Ordem de leitura

1. `README.md` e este arquivo.
2. `docs/architecture.md` e `docs/roadmap.md`, que diz a fase e a ordem dos epics.
3. Os `AGENTS.md` acima e o `docs/extension-points.md` do Medvita Core, que diz por onde uma app se pluga.
4. `docs/development.md` (ambiente, testes e o que o CI roda), `docs/extension-points.md` (o checklist de toda app nova e o que cada app vai oferecer), `docs/compliance.md` (base legal e retenção de cada app) e `docs/releasing.md` (como os pacotes são publicados).
5. O `AGENTS.md` e a `docs/spec.md` da app em que vai trabalhar, quando ela existir. A app de referência `tests/apps/med_business_example/` é o modelo mínimo.

## Fronteiras do repositório

- A raiz não é pacote Python. Cada app é um diretório com o nome do pacote (`med_<nome>`) e o `manifest.json` na raiz dele; `app_id` `io.medvita.<nome>`, `publisher` `katua-tech`.
- As apps daqui formam a suíte `io.medvita.business` (`suite.json`), instalada, atualizada e removida como unidade. Toda app nova declara `"suite": "io.medvita.business"` no manifesto e entra em `members.required`: as apps da suíte são instaladas e ativadas todas juntas, e `members.optional` fica vazio (#276). `package suite-doctor . --git-ref HEAD` passa antes do PR.
- As apps daqui dependem das apps do Medvita Core e, entre si, só no sentido declarado em `docs/architecture.md` (o cofre de certificados e a assinatura, por exemplo, são da Assinatura digital e servem à Prescrição, à NFS-e e à Interoperabilidade).
- Uma app só importa de outra o `service_api` dela. O sentido contrário é feito por eventos de domínio do núcleo e pelos registries exportados no `service_api`.
- Quando uma app precisa de um ponto de extensão que o Medvita Core não tem, a mudança é uma issue no Medvita Core; nunca se contorna lendo modelo de outra app.
- O que uma app precisa da instância (chaveiro, email, endereço público, segredo da plataforma) vai em `runtime.requirements` do manifesto dela, com o motivo: o agente confere antes de instalar, atualizar ou retirar. Só o que a app não funciona sem é obrigatório; o resto é `recommended` (`tests/test_instance_requirements.py`).
- `tests/` da raiz guarda os cenários que cruzam apps; `tools/` guarda scripts de desenvolvimento, que nunca entram num pacote.
- Toda tela das apps daqui responde no orçamento de 300 ms do núcleo (`SKELETON_REQUEST_BUDGET_MS`): `tests/test_page_budget.py` percorre as telas de cada app, pelo cenário dela, e reprova a que passa. Uma app nova entra nele (`PREPARE` e `MIN_ROUTES`) na issue que a cria; uma tela acima do orçamento só passa em `KNOWN_OVER`, com a issue que a corrige, e essa lista só diminui (`docs/development.md`).

## Interface (v6)

As telas e os painéis das apps do Medvita Business seguem o sistema de design **v6** (Base Skeleton + Extensão Medvita em `medvita-core/DESIGN.md`, pranchas `E0`–`E2`, `B02`–`B05`, `M2a`–`M2b`; issue #145):

- **Trilho por assunto, nunca por suíte:** a suíte agrupa a instalação e a ativação, não o menu. Nenhuma app entra num grupo "Medvita Business" nem ganha cor ou selo de suíte. Cada app entra no grupo do seu assunto (**Atendimento**, **Relacionamento** ou **Gestão**; apps não contratadas não aparecem no menu; planos e add-ons ficam em **Configurações › Plano e aplicativos**).
- **Painel de extensão sem selo de suíte (`E2`):** quando uma app do Business aparece numa tela do Core, o painel é um cartão com o nome do aplicativo e uma ação secundária — **sem marcador "Business"** ("para quem usa, é tudo Medvita").
- **Cinco tons de estado fixos da base:** usar sempre `status_badge`/`marker` nos cinco tons fixos (nunca `<span class="badge">` manual nem `Em andamento` atrelado à cor de marca).
- **Padrões de domínio (`E2`):** conversa em bolhas planas com borda e canal sempre escrito em texto (nunca só ícone); gráficos em azul da marca + comparação em ardósia/identidade, sem arco-íris e com valores em texto; painel lateral para correções contextuais (`M2b`).

## Integrações externas

- Toda integração (governo, operadora, provedor de mensagem, pagamento, certificado, vídeo) começa por uma issue de investigação que termina num ADR: canal oficial, credencial exigida, custo, limites e o que fica fora.
- O código fala com o serviço externo por uma interface de backend da app; os testes usam um dublê. O CI nunca chama serviço real.
- Credencial (certificado, token de provedor) fica cifrada ou fora do banco e nunca aparece em log, evento, mensagem de erro, URL ou nome de arquivo. Senha gov.br de usuário nunca é guardada.
- Chamada externa roda em job do núcleo, com idempotência pelo `sysid` do registro e nova tentativa; o consumo cobrável segue a regra de `docs/billing.md` do núcleo.

## Rastreabilidade

O fluxo deste repositório é o skill `dev-workflow` (`.claude/skills/dev-workflow/`, configurado em
`.github/dev-workflow.toml`). Carregue o skill e siga-o (no Claude Code, pela ferramenta Skill; em
outro agente ou à mão, lendo `.claude/skills/dev-workflow/SKILL.md`) sempre que:

- entrar no modo de planejamento ou escrever um plano: ele termina com a seção "Itens do GitHub";
- um plano for aceito: as issues e o epic são criados antes de qualquer edição;
- for começar, sem plano, qualquer mudança em arquivo versionado (código, testes, documentação, CI,
  dependências);
- for criar ou atualizar uma issue ou um epic, criar branch, commitar ou abrir PR;
- for decidir se um PR publica versão e com que nível, ou mexer em release, changelog ou tag;
- for fechar uma issue.

Perguntas e investigações sem mudança de arquivo não precisam do skill. Valem sempre, mesmo sem ele:
nenhuma mudança versionada sem issue; nunca `--no-verify`; ninguém edita a versão nem o changelog à mão.

Próprio deste repositório:

- Issues e PRs têm a seção "Segurança e contrato do AGENTS.md"; o label `security` marca impacto em isolamento, autorização, dados de saúde, auditoria ou segredos.
- As apps daqui andam num só trem de versão: a automação escreve o mesmo número no `suite.json` e em todos os manifestos (cada app nova entra em `[[versioning.files]]` no epic dela). Ninguém edita `version` nem o changelog.
- Um PR por epic; cada epic parte da branch do anterior enquanto o anterior não está na `main`.

## Proibido

- Copiar código do núcleo ou do Medvita Core para o repositório, ou importar módulo deles fora das superfícies públicas.
- Abrir `system_context` num serviço de app, usar SQL cru ou relação reversa sem filtro.
- Excluir fisicamente qualquer registro.
- Acrescentar biblioteca de terceiros sem issue própria.

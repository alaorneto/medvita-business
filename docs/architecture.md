# Arquitetura

Medvita Business é uma suíte de apps do Skeleton (`io.medvita.business`, no `suite.json` da raiz). Cada app é um pacote `.skapp`, e a suíte tem o seu, o `.sksuite`, que fixa o conteúdo de cada uma. Todas andam num só trem de versão.

## Lugar na suíte

```text
add-ons de especialidade
        ▲
Medvita Business   (tudo além do core: fiscal, assinatura, mensagens, convênios, pagamento, clínica)
        ▲
Medvita Core       (pacientes, agenda, prontuário, financeiro)
        ▲
Skeleton           (núcleo)
```

A seta aponta para quem se instala por cima. Uma camada usa a de baixo pelo `service_api`, pelos eventos de domínio e pelos registries (`docs/extension-points.md` do Medvita Core); a de baixo nunca conhece a de cima.

## Árvore do repositório

```text
medvita-business/                <- raiz do repositório git; não é pacote Python
  AGENTS.md  LICENSE  README.md  pyproject.toml
  suite.json  icon.svg <- o manifesto e o ícone da suíte
  .github/             <- dev-workflow, CI, modelos de issue e PR
  .claude/skills/dev-workflow/
  conftest.py          <- harness de testes: banco descartável por worker e a fixture clinic
  docs/                <- documentação do pacote
  tools/               <- scripts de desenvolvimento e de CI; nunca entram num pacote
  tests/               <- harness, cenários que cruzam apps e a app de referência (tests/apps/)
  var/                 <- checkout do Medvita Core na tag fixada (ignorado pelo Git)
  med_<nome>/          <- uma app por diretório, no formato das apps do Medvita Core
```

## A suíte

O Medvita Business é instalado, atualizado e removido inteiro, como o Medvita Core ([suíte de apps](https://github.com/alaorneto/skeleton/blob/v0.46.0/docs/concepts.md#suíte-de-apps) do núcleo, #270):

- **Na instância:** o operador instala a suíte em `/platform/updates/`, e as 18 apps vão no mesmo plano, sem nada a marcar. Uma app nova chega com a atualização da suíte.
- **Na plataforma:** a disponibilidade é da suíte, e uma organização a recebe ou a perde inteira. O pacote do produto (`AppBundle` do núcleo) cita a suíte e traz as 18 apps; elas não são vendidas separadas.
- **Na organização:** quem gere os aplicativos ativa a suíte, o que liga as 18 apps de uma vez. Desligar uma sozinha é recusado; desativar a suíte desliga todas, sem apagar dados.

Todos os membros são obrigatórios, como no Medvita Core e no Medvita Nutri: uma suíte é um produto só (#276). Ligada não quer dizer configurada: a credencial, o consentimento e o passo de configuração de cada app continuam exigidos antes do uso, e quem vê cada tela é decidido pelos perfis. Entre as apps, a dependência opcional continua valendo: numa clínica que tinha só parte da suíte e ainda não a ativou de novo, uma app pode estar ligada sem a outra.

O menu não muda: o trilho continua por assunto ([abaixo](#posicionamento-no-menu-lateral-v6)).

## Apps planejadas

| Pacote e label | `app_id` | Nome exibido | Depende de |
|---|---|---|---|
| `med_health_receipt` | `io.medvita.health_receipt` | Receita Saúde | Financeiro, Agenda médica, Pacientes |
| `med_messages` | `io.medvita.messages` | Mensagens | Pacientes, Agenda médica |
| `med_signature` | `io.medvita.signature` | Assinatura digital | Pacientes, Prontuário |
| `med_prescription` | `io.medvita.prescription` | Prescrição | Pacientes, Prontuário, Agenda médica (o contato da clínica nas páginas do paciente); Assinatura digital (opcional: assina pelo painel do documento) |
| `med_online_payments` | `io.medvita.online_payments` | Pagamento online | Financeiro, Pacientes; Mensagens (opcional, régua de cobrança #130) |
| `med_portal` | `io.medvita.portal` | Portal do paciente | Pacientes, Agenda médica, Prontuário, Financeiro, Pagamento online (opcional), Prescrição (opcional), Pré-consulta (opcional) |
| `med_intake` | `io.medvita.intake` | Pré-consulta | Pacientes, Agenda médica, Prontuário, Mensagens (opcional) |
| `med_nfse` | `io.medvita.nfse` | NFS-e | Financeiro, Assinatura digital |
| `med_equipment` | `io.medvita.equipment` | Equipamentos | Agenda médica, Prontuário, Financeiro |
| `med_payout` | `io.medvita.payout` | Repasse e rateio | Financeiro, Agenda médica, Equipamentos (opcional) |
| `med_insurance` | `io.medvita.insurance` | Convênios | Pacientes, Financeiro, Agenda médica |
| `med_packages` | `io.medvita.packages` | Pacotes | Financeiro, Agenda médica, Pacientes |
| `med_telehealth` | `io.medvita.telehealth` | Telemedicina | Pacientes, Agenda médica, Prontuário; Prescrição pelo registro de serviços e Portal do paciente pelo encaixe da página inicial, quando ativos |
| `med_reception` | `io.medvita.reception` | Recepção | Pacientes, Agenda médica, Mensagens (opcional) |
| `med_insights` | `io.medvita.insights` | Indicadores | Pacientes, Agenda médica, Financeiro; Convênios (opcional, só pelos eventos) |
| `med_inventory` | `io.medvita.inventory` | Estoque | Prontuário, Financeiro, Pacientes |
| `med_interop` | `io.medvita.interop` | Interoperabilidade | Pacientes, Prontuário, Agenda médica, Assinatura digital |
| `med_assistant` | `io.medvita.assistant` | Assistente | Pacientes, Prontuário e a Agenda médica de que ele depende (a ficha com conselho de quem assina) |

Pacientes, Agenda médica, Prontuário e Financeiro são apps do Medvita Core; as demais são daqui. A ordem da tabela é a do roteiro (`docs/roadmap.md`, epic #3), que respeita essas dependências. Dependência opcional é usada só quando a outra app está ativa, por registry ou evento, nunca por import obrigatório.

Cada dependência é declarada em `dependencies` do manifesto da app, com a faixa da versão instalada.

O Repasse e rateio usa a app Equipamentos só pelos eventos `med_equipment.equipment_used` e `med_equipment.cost_recorded`; sem ela ativa, o rateio por equipamento some e o resto funciona.

O A1 do CNPJ guardado pela Assinatura digital só é usado pelo sistema, em job das apps da lista `A1_APPS` do `service_api` dela (hoje a NFS-e e a Interoperabilidade): a app que chama é lida da pilha de chamadas, nunca de um argumento.

A Pré-consulta envia o link pela Mensagens só quando ela está ativa, pelo serviço que a Mensagens exporta (#176); sem ela, a recepção copia o link ou mostra o QR code. As respostas entram no cadastro e no prontuário só pelo membro que as revisa, pelos serviços do Core (`med_intake/docs/adr.md`).

Os Convênios leem a carteirinha do paciente só pelo `PatientService` do Medvita Core e a copiam na guia emitida; a guia nasce e é emitida, sem ator, no evento da consulta realizada de convênio, com a conta da operadora no Financeiro fora do saldo do paciente; o que não se completa espera o faturista, que pode escolher a carteirinha do paciente (`med_insurance/docs/adr.md`). O recebimento da operadora é um pagamento da conta da guia no Financeiro, confirmado pelo faturista, e o estorno nele volta à guia pelo evento `payment_reversed`; a guia publica `guide_issued` e `guide_reconciled`, sem dado pessoal, para os Indicadores. A elegibilidade da carteirinha é consultada no webservice TISS da operadora por um job de sistema, pela interface `backends/` e pelo `OutboundService` do núcleo, só nos hosts declarados no manifesto. A autorização prévia do procedimento vai pelo mesmo caminho, e a indicação clínica que o profissional da consulta manda com ela fica num registro só dele. O lote XML, o demonstrativo da operadora e as glosas são da app, lidos e validados pelos XSD do TISS com a `lxml` do núcleo. A tabela TUSS é global, como a CID-10, e o operador a carrega com `load_insurance_tuss`.

Laudo de exame não é app daqui: a emissão é do prontuário do Medvita Core (alaorneto/medvita-core#356). A Assinatura digital assina o laudo emitido pelo encaixe e pelo evento que o Core publica (#160).

## Posicionamento no menu lateral (v6)

No sistema de design **v6** (`DESIGN.md` do Medvita Core, pranchas `E0` e `E2`, tela `C15`), o trilho agrupa aplicativos **por assunto, nunca por suíte**, com 2 a 5 itens por grupo e sem exibir aplicativos não contratados:

| Grupo no trilho | Apps do Business (com a suíte ativa) |
|---|---|
| **Atendimento** | Pré-consulta (`med_intake`), além de apps clínicas que criam registros de atendimento |
| **Apoio** | Assistente (`med_assistant`), Interoperabilidade (`med_interop`) e Mensagens (`med_messages`, para quem atende o balcão) |
| **Balcão** | Pacotes (`med_packages`) e Estoque (`med_inventory`), de quem trabalha na recepção |
| **Meu trabalho** | Mensagens (`med_messages`), do profissional: só as conversas encaminhadas a ele (#228); Meu repasse (`med_payout`, #232) |
| **Financeiro** | Notas e recibos (`med_nfse` e `med_health_receipt`, #231), Pacotes (`med_packages`) e Repasse (`med_payout`), além de apps fiscais e financeiras |
| **Gestão** | Indicadores (`med_insights`), Estoque (`med_inventory`), Equipamentos (`med_equipment`) e Convênios (`med_insurance`) |

Apps sem entrada própria no trilho (como Assinatura digital, Prescrição, Telemedicina e Pagamento online) se plugam nas telas do Core por abas, painéis de extensão, ações e eventos: as teleconsultas são uma aba da Agenda e as renovações de receita, uma aba do Prontuário (#230) — sempre sem marcador "Business" nem selo de suíte (`docs/extension-points.md`). Planos, suítes e add-ons ficam em **Configurações › Plano e aplicativos**.

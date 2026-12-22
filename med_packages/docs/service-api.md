# API de serviço: Pacotes

`applications.med_packages.service_api.PackagesService`, no contrato do núcleo:

- os métodos são keyword-only, com `actor`;
- os DTOs são congelados;
- as alterações levam `expected_revision`;
- as criações levam `idempotency_key`.

A autorização de cada método está na docstring dele e no resumo de [spec.md](spec.md#contract). Dinheiro em centavos inteiros.

## Serviços

| Método | Para quê |
|---|---|
| `setup(*, actor, writer_group_ids, reader_group_ids, idempotency_key) -> BookInfo` | Cria o livro e o compartilha |
| `book(*, actor) -> BookInfo` | O livro e se o ator o altera |
| `is_set_up(*, actor) -> bool` | Se o livro existe (passo do assistente) |
| `products(*, actor, kind, active_only) -> tuple[ProductInfo, ...]` | Os pacotes e planos à venda |
| `add_product(*, actor, data, idempotency_key) -> ProductInfo` | Um pacote ou plano novo |
| `set_product_active(*, actor, product_id, active, expected_revision) -> ProductInfo` | Para ou volta a vender |
| `sell_package(*, actor, patient_id, product_id, idempotency_key) -> PackageInfo` | Vende o pacote e faz a conta |
| `package(*, actor, package_id) -> PackageInfo` | Um pacote vendido (0.6.0) |
| `sold_packages(*, actor, attention, query, page) -> SoldPackages` | Os pacotes de todos os pacientes, 25 por página, com quantos acabam ou vencem (0.6.0) |
| `sales(*, actor, start, end) -> PackageSales` | Quantos foram vendidos no período e o total (0.6.0) |
| `packages(*, actor, patient_id) -> tuple[PackageInfo, ...]` | Os pacotes do paciente, com as sessões restantes |
| `cancel_package(*, actor, package_id, expected_revision) -> PackageInfo` | Cancela o pacote |
| `join_plan(*, actor, patient_id, product_id, starts_on, idempotency_key) -> MembershipInfo` | A adesão ao plano |
| `cancel_membership(*, actor, membership_id, expected_revision) -> MembershipInfo` | Cancela a adesão |
| `memberships(*, actor, patient_id) -> tuple[MembershipInfo, ...]` | As adesões do paciente, com os ciclos |
| `membership(*, actor, membership_id) -> MembershipInfo` | Uma adesão, com os ciclos (0.6.0) |
| `create_quote(*, actor, patient_id, items, valid_until, note, idempotency_key) -> QuoteInfo` | Um orçamento novo |
| `quotes(*, actor, patient_id) -> tuple[QuoteInfo, ...]` | Os orçamentos, de um paciente ou todos |
| `quote_page(*, actor, state, query, page) -> QuotePage` | Os orçamentos de todos os pacientes numa situação, 25 por página, sem as linhas (0.6.0) |
| `quote(*, actor, quote_id) -> QuoteInfo` | Um orçamento com as linhas |
| `approve_quote(*, actor, quote_id, approval_via, expected_revision) -> QuoteInfo` | Registra a aprovação e faz a conta |
| `cancel_quote(*, actor, quote_id, expected_revision) -> QuoteInfo` | Cancela o orçamento |
| `patient_summary(*, actor, patient_id) -> PatientSummary` | O que a página dos pacotes do paciente mostra |

## DTOs

Os DTOs são congelados, e as datas e horas estão em UTC:

- `BookInfo`, `ProductInput` e `ProductInfo`;
- `PackageInfo`, `MembershipInfo` e `CycleInfo`;
- `QuoteItemInput`, `QuoteItemInfo` e `QuoteInfo`;
- `SoldPackages`, `PackageSales` e `QuotePage`;
- `PatientSummary`.

`PackageInfo.attention` é `ending` (uma sessão restante), `expiring` (vence em até 7 dias) ou vazio. A busca de `sold_packages` e de `quote_page` é a do cadastro de pacientes e não é guardada.

## Eventos

A app não publica eventos. Ela consome `med_scheduling.appointment_completed` (o paciente, o tipo de consulta e o início), para usar a sessão.

## Pontos de extensão usados

- **Financeiro:** `register_charge_origin`, `FinanceService.finance_use` (o menu Balcão ou Financeiro), `FinanceService.create_charge`, `create_charge_by_origin` e `price_items`.
- **Agenda médica:** o evento `appointment_completed` e `SchedulingService.appointment_types`.
- **Financeiro (Medvita Core 0.32):** a vista "Pacotes" ao lado de "Contas", no Financeiro do paciente (`med_finance.patient_views`, `med_packages.patient_view`).
- **Pacientes:** a aba `med_patients.tabs` (`med_packages.tab`), só para quem lê os pacotes e nenhum caixa, a linha do início `med_patients.home_pending` (ordem 400), o número do mês `med_patients.home_month` (ordem 30), `PatientChoiceField`, `PatientService.header` e `page_tabs`, `register_setup_step`, `clinic_today` e `clinic_timezone`.
- **Núcleo:** a numeração `med_packages.quote` e a tarefa `med_packages.cycle`.

## Histórico de versões

- 0.6.0: a lista dos vendidos e a dos orçamentos, a venda a partir de Pacotes e o resumo do mês (#231); os pacotes do paciente no Financeiro dele.
- 0.4.0: a app nasce, com todos os métodos acima (#60).

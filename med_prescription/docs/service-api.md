# API de serviço: Prescrição

`applications.med_prescription.service_api.PrescriptionService`, no contrato do núcleo: métodos keyword-only com `actor`, DTOs congelados, `expected_revision` nas alterações e `idempotency_key` nas criações. A autorização de cada método está na docstring dele e no resumo de [spec.md](spec.md#contract).

## Serviços

| Método | Para quê |
|---|---|
| `setup(*, actor, writer_group_ids, reader_group_ids, idempotency_key) -> PadInfo` | Cria o receituário e o compartilha; a mesma chave devolve o mesmo |
| `is_set_up(*, actor) -> bool` | Se o receituário existe (passo do assistente) |
| `pad(*, actor) -> PadInfo` | O receituário e se o ator prescreve |
| `search_medications(*, actor, query, limit=20) -> tuple[MedicationOption, ...]` | Busca no catálogo da Anvisa por produto ou princípio ativo |
| `catalog_version(*, actor) -> str` | O mês dos arquivos da Anvisa do catálogo carregado |
| `start_prescription(*, actor, chart_id, encounter_id=None, idempotency_key) -> PrescriptionInfo` | Começa a receita do prontuário; `encounter_id` (0.6.0) a liga a um atendimento do mesmo prontuário; o de outro é `InvalidInput` |
| `own_drafts(*, actor, limit=50) -> tuple[DraftInfo, ...]` | As receitas em rascunho do ator com algum medicamento, nos prontuários que ele lê, da mais recente à mais antiga (0.6.0, #230) |
| `draft_for_document(*, actor, document_id) -> PrescriptionHeader \| None` | O rascunho do ator que escreve um documento do prontuário: a receita do documento em rascunho, ou a substituição já começada do emitido. `None` quando nenhuma o escreve (0.6.0, #230) |
| `replace_prescription(*, actor, document_id) -> PrescriptionInfo` | Começa a receita que substitui um documento emitido, com os mesmos itens, para quem `DocumentInfo.can_replace` deixa; pedir de novo devolve o mesmo rascunho (0.6.0, #230) |
| `prescriptions(*, actor, chart_id) -> tuple[PrescriptionHeader, ...]` | As receitas emitidas do prontuário e os rascunhos do ator |
| `prescription(*, actor, prescription_id) -> PrescriptionInfo` | Uma receita com os itens; a leitura vai para a trilha |
| `update_prescription(*, actor, prescription_id, items, expected_revision, kind=None, justification=None) -> PrescriptionInfo` | Troca os itens do rascunho e, quando dados, o tipo escolhido (`common` ou `special`) e a justificativa do art. 60 da Portaria 344 |
| `review_prescription(*, actor, prescription_id, expected_revision) -> PrescriptionReview` | Confere as listas de controle, faz o rascunho do documento e diz as alergias citadas |
| `issue_prescription(*, actor, prescription_id, expected_revision, confirmed_allergy_ids=(), limits_confirmed=False) -> PrescriptionInfo` | Emite o documento do prontuário; `limits_confirmed` confirma os itens com limite de adendo |
| `prescription_for_document(*, actor, document_id) -> PrescriptionInfo` | A receita emitida que o documento clínico leva, para o painel dele (#104) |
| `share_prescription(*, actor, prescription_id) -> SharedLink` | Emite o link de 30 dias do paciente para o PDF (o assinado, quando há) e o envia por e-mail quando o Medvita Core deixa; revoga o anterior (#104) |
| `revoke_link(*, actor, prescription_id) -> PrescriptionInfo` | Revoga o link do paciente (#104) |
| `favorites(*, actor) -> tuple[FavoriteInfo, ...]` | Os favoritos e protocolos do próprio ator, por nome (#134) |
| `save_favorite(*, actor, name, items, idempotency_key) -> FavoriteInfo` | Salva os itens como favorito (um item) ou protocolo (vários), sem dado do paciente (#134) |
| `retire_favorite(*, actor, favorite_id, expected_revision) -> FavoriteInfo` | Arquiva um favorito do ator (#134) |
| `apply_favorite(*, actor, prescription_id, favorite_id, expected_revision) -> PrescriptionInfo` | Soma os itens do favorito aos do rascunho, sem repetir (#134) |
| `portal_renewables(*, actor) -> tuple[RenewableInfo, ...]` | No portal (`allow_external`, #131): as receitas comuns do último ano dos pacientes da pessoa, com a resposta do último pedido |
| `request_renewal(*, actor, prescription_id, note="") -> RenewableInfo` | No portal (`allow_external`, #131): pede a renovação ao autor; um pedido pendente é devolvido como está |
| `renewal_requests(*, actor) -> tuple[RenewalInfo, ...]` | Os pedidos pendentes das receitas do ator (#131) |
| `renewal_request(*, actor, request_id) -> RenewalInfo` | Um pedido pendente das receitas do ator (0.6.0, #230) |
| `pending_renewals(*, actor) -> int` | Quantos pedidos esperam o ator, para o Início (0.6.0, #230) |
| `approve_renewal(*, actor, request_id, expected_revision) -> PrescriptionInfo` | Abre o rascunho com os itens da receita de origem; só o autor (#131) |
| `refuse_renewal(*, actor, request_id, reason, expected_revision) -> RenewalInfo` | Recusa com o motivo que a pessoa lê no portal; só o autor (#131) |

`DOCUMENT_KIND` (`"med_prescription.prescription"`) é o `kind` do documento clínico da receita, o que o `med_records.document_issued` publica.

## DTOs

| DTO | Campos |
|---|---|
| `PadInfo` | `sysid`, `name`, `writable`, `revision` |
| `MedicationOption` | `sysid`, `product`, `active_ingredient`, `category`, `therapeutic_class`, `forms`, `restriction`, `hospital_only` |
| `PrescriptionItem` | `medication`, `product_ref`, `presentation`, `quantity`, `route`, `dosage` |
| `PrescriptionHeader` | `sysid`, `chart_id`, `status`, `kind` (o escolhido no rascunho; o emitido depois), `author_id`, `item_count`, `document_id`, `issued_at`, `created_at`, `encounter_id` e `sent_at` (0.6.0, com padrão) |
| `DraftInfo` | `sysid`, `chart_id`, `patient_id`, `patient_name`, `item_count`, `updated_at`, `document_id` (0.6.0): quantos medicamentos, nunca quais |
| `PrescriptionInfo` | `header`, `patient_id`, `items`, `writable`, `revision`, `kind` (o tipo com que sai), `controls`, `justification`, `duplicates` (só no rascunho de quem o altera), `sharing` (só na receita emitida com link) |
| `SharingInfo` | `active`, `expires_at`, `sent_at`, `channel` (`email`, ou vazio quando o link foi entregue na página) |
| `FavoriteInfo` | `sysid`, `name`, `items`, `revision` (#134) |
| `SharedLink` | `url` (só nesta resposta; fora do `repr`), `expires_at`, `signed`, `sent`, `channel`, `reason` (o motivo de `send_notice` do Medvita Core, de `NOTICE_REASONS`, ou `send_failed`) |
| `ItemControl` | `number`, `rule` (a mais estrita do item), `matches` |
| `ControlledMatch` | `substance`, `list_code`, `rule`, `note` |
| `DuplicateAlert` | `number`, `medication_id`, `name`, `dose`, `route`, `frequency`: o item que cita um medicamento em uso do prontuário (#103), só informativo |
| `PrescriptionReview` | `prescription`, `allergy_ids` |
| `RenewableInfo` | `prescription_id`, `patient_id`, `patient_name`, `issued_at`, `medications`, `request_id`, `request_status`, `refusal` (#131) |
| `RenewalInfo` | `sysid`, `source_id`, `chart_id`, `patient_id`, `patient_name`, `medications`, `note`, `status`, `created_at`, `renewal_id`, `revision` (#131), `source_issued_at` (0.6.0, com padrão) |

## Erros

`NotFound` para receituário, receita ou prontuário ilegível (e para o rascunho de outra pessoa); `Forbidden` para quem não prescreve, não escreve no prontuário ou não é o autor; `InvalidInput` com os campos `items.<n>.<campo>` ou `items` (receita sem item); `Conflict` com `issued`, `stale_revision`, `allergy`, `professional_required`, `already_set_up`, `not_issued`, `pdf_pending` e `link_unavailable` (#104), `renewal_decided` (#131), `already_replaced` (0.6.0: substituir, emitir no lugar ou enviar a receita que outro documento já substituiu), e, na receita de controle especial (#101), `notification_required`, `proscribed`, `address_required` e `limit_unconfirmed`. As mensagens citam o número do item, nunca a substância. `InvalidInput` também traz `items` (receita longa demais), `items.<n>.quantity` (quantidade sem extenso), `justification` (mais de três substâncias da C1 sem ela, ou mais de 500 caracteres) e `kind`.

## Pontos de extensão usados

- **Registries de `med_records`:** `register_document_kind("med_prescription.prescription")`, com o editor próprio `med_prescription:document_editor` (alaorneto/medvita-core#477): as páginas comuns do Prontuário não escrevem, emitem nem substituem a receita, e levam a ele.
- **Registries de `med_patients`:** `register_setup_step("med_prescription.pad", order 75)`.
- **Encaixes:** `med_records.chart_overview` (`med_prescription.prescriptions`), `med_records.document_panels` (`med_prescription.document`, #104) e, desde a 0.6.0 (#230), `med_records.chart_actions` (`med_prescription.new`), `med_records.encounter_draft_panels` (`med_prescription.encounter`), `med_records.sign_review` (`med_prescription.sign_review`), `med_records.drafts` (`med_prescription.drafts`), `med_records.work_tabs` (`med_prescription.renewals_tab`), `med_records.template_tabs` (`med_prescription.favorites_tab`) e `med_patients.home_to_finish` (`med_prescription.home_renewals`).
- **Serviços do Prontuário:** `chart`, `medications`, `allergies`, `draft_document`, `update_document`, `replace_document`, `document`, `document_header`, `document_allergy_alerts`, `issue_document`, `document_pdfs`, `issue_document_pdf` e `record_read`.
- **Agenda médica:** `clinic_contacts` e o include `med_scheduling/_clinic_contact.html`, no pé da página do link e da renovação no portal (#227).
- **Pacientes:** `contact_for` com `med_patients.contact` e `clinic_timezone` (#104).
- **Núcleo (#104):** `PublicLinkService` (`issue`, `attach_document`, `revoke`) e `register_public_link("med_prescription.download")`; `DocumentService().get` para achar o PDF derivado (assinado); `MailService().send`.

- **Portal do paciente (#131):** o encaixe `med_portal.home_links` (`med_prescription.renewals`, ordem 30), por nome, sem dependência; `PatientService.portal_patients` e `ExternalAccessService.me`; as páginas em `runtime.portal_urls`.
- **Eventos e avisos (#131):** publica `med_prescription.renewal_requested` (campo `source`), consumido pela própria app (`med_prescription.notify_renewal`) para o aviso `med_prescription.renewal_requested` ao autor.

A app não oferece registries.

## Histórico de versões

- 0.1.0: primeira versão (epic #99).
- 0.4.0: a renovação pelo portal do paciente (#131): `portal_renewables`, `request_renewal`, `renewal_requests`, `approve_renewal`, `refuse_renewal`, `RenewableInfo` e `RenewalInfo`, e o evento `med_prescription.renewal_requested`.
- 0.6.0: o cartão "Renovar receita" na página inicial do portal (#227). Prescrever de dentro do atendimento (#230): `start_prescription(encounter_id=)`, `own_drafts` (`DraftInfo`), `renewal_request`, `pending_renewals`, e, com padrão, `encounter_id` e `sent_at` em `PrescriptionHeader` e `source_issued_at` em `RenewalInfo`. O editor próprio do documento "Receita" (alaorneto/medvita-core#477): `draft_for_document` e `replace_prescription`; emitir a substituta revoga o link da substituída, que não é mais enviada (`already_replaced`). "Renovações de receita" sai do menu e vira aba do Prontuário.

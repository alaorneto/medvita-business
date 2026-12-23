# API de serviço: Portal do paciente

`applications.med_portal.service_api.PortalService`, no contrato do núcleo: métodos keyword-only com `actor`, DTOs congelados, `expected_revision` nas alterações e `idempotency_key` no `setup` e no `invite`. A autorização de cada método está na docstring dele e no resumo de [spec.md](spec.md#contract).

## Serviços

| Método | Para quê |
|---|---|
| `setup(*, actor, writer_group_ids, reader_group_ids, idempotency_key) -> PortalInfo` | Cria o portal e o compartilha; a mesma chave devolve o mesmo |
| `portal(*, actor) -> PortalInfo` | O portal e se o ator o altera |
| `is_set_up(*, actor) -> bool` | Se o portal existe (aba Portal da configuração) |
| `links_for_patient(*, actor, patient_id) -> tuple[LinkInfo, ...]` | As ligações de um paciente (painel) |
| `invite(*, actor, patient_id, recipient, idempotency_key, scopes=()) -> LinkInfo` | Convida o paciente (`"patient"`), um representante legal ou um acompanhante (o `sysid` do responsável) pelo e-mail do cadastro; o acompanhante pede `scopes` de `COMPANION_SCOPES` e paciente maior de idade (#193) |
| `revoke(*, actor, link_id, expected_revision) -> LinkInfo` | Revoga a ligação, o convite aberto e, sem outra ligação ativa, o acesso |
| `is_in_use(*, actor) -> bool` | Se pacientes entram no portal: configurado e com alguém já convidado ou cadastrado (#227). O núcleo não diz a uma app se o portal está ligado, mas recusa o convite enquanto está desligado |
| `my_patients(*, actor, with_relationship=False) -> tuple[PortalPatient, ...]` | No portal (`allow_external`): os pacientes da pessoa, com os escopos de cada um; `with_relationship` lê também o que a pessoa é do paciente (#227) |
| `change_link(*, actor, appointment_id) -> ChangeLink` | No portal (`allow_external`, #227): o link curto da página que remarca ou cancela a consulta, a quem age pelo paciente; `not_changeable` para consulta começada ou encerrada |
| `portal_companions(*, actor) -> tuple[LinkInfo, ...]` | No portal (`allow_external`): os acompanhantes dos pacientes por quem a pessoa age (escopo `act`), convidados ou com acesso (#193) |
| `revoke_companion(*, actor, link_id) -> LinkInfo` | No portal (`allow_external`): o paciente, ou o representante, retira o acompanhante; `not_live` para ligação já revogada (#193) |
| `terms(*, actor) -> tuple[TermInfo, ...]` | Os termos do portal, com o texto da versão atual (#132) |
| `create_term(*, actor, purpose, title, body, idempotency_key) -> TermInfo` | Um termo para uma finalidade de consentimento; um por finalidade (`term_exists`) |
| `publish_term_version(*, actor, term_id, title, body, expected_revision) -> TermInfo` | Versão nova do texto; o mesmo texto não muda a versão |
| `set_term_active(*, actor, term_id, is_active, expected_revision) -> TermInfo` | Desativa ou reativa o termo |
| `terms_to_accept(*, actor) -> tuple[PendingTerm, ...]` | No portal (`allow_external`): os termos ativos que cada paciente da pessoa não aceitou na versão atual |
| `accept_term(*, actor, term_id, patient_id, version) -> TermAcceptance` | No portal (`allow_external`): aceita a versão lida; grava a evidência e o consentimento; versão mudada é `term_changed` |

## DTOs

`PortalInfo`, `LinkInfo`, `PortalPatient`, `ChangeLink`, `TermInfo`, `PendingTerm` e `TermAcceptance`, congelados, com datas em UTC.

- `LinkInfo.recipient_name` é o nome do cadastro para a página da clínica, e `expired` diz se o convite passou da validade.
- `LinkInfo.scopes`, `authorized_at` e `revoked_in_portal` são do acompanhante (#193): o que ele vê, quando a clínica registrou a autorização do paciente e se foi o paciente quem o retirou.
- `PortalPatient` traz só código, nome de exibição, data de nascimento e `scopes`, os escopos do portal do Medvita Core que a pessoa tem para o paciente: todos para o paciente e o representante, a escolha do paciente para o acompanhante.
- `PortalPatient.is_self` diz se a pessoa é o próprio paciente, e `relationship` é o código do parentesco do cadastro (vazio sem `with_relationship`).
- `ChangeLink` traz o endereço e a validade. O endereço é a credencial: vai só no redirecionamento, nunca para log, evento ou texto.
- Nenhum DTO traz e-mail.

## Pontos de extensão usados

- **Núcleo:**
  - `ExternalAccessService`: `invite`, `revoke_invitation`, `access_for` e `revoke`, como a própria app;
  - `register_external_admission("med_portal")`;
  - `runtime.portal_urls`;
  - `ExternalAccessService.portal_url` (Skeleton 0.35), o endereço do portal no aviso de novidade (#194);
  - `register_portal_card` (Skeleton 0.42), o cartão da clínica na entrada do portal (#227);
  - `runtime.public_links` com `register_public_link` e `PublicLinkService.issue`, escopo `change` (#227): a página que remarca ou cancela.
- **Registries de `med_patients`:** `register_portal_patients("med_portal.links")`; a tela `med_portal:settings` da área `med_patients.messages` ("Mensagens e portal", ordem 50).
- **Encaixes:** `med_patients.summary` (`med_portal.access_panel`) e, pelo nome, `med_nutrition.plan_delivery` (`med_portal.plan_delivery`, #227): na entrega do plano alimentar do add-on de Nutrição, diz se o paciente, o representante ou só um acompanhante com os documentos tem acesso, se o convite espera ou venceu, ou que não há acesso. O Portal não importa nem declara o add-on: sem ele, a contribuição não aparece.
- **Agenda:** `register_booking_portal` (`med_portal.portal`, medvita-core#463), com que a lista de conferência da marcação online sabe se o portal está em uso (`is_in_use`), o endereço dele e onde ligá-lo; `SchedulingService.clinic_contacts` e o include `med_scheduling/_clinic_contact.html` no pé das páginas (#227).
- **Consentimento:** `PatientService.consent_purposes` e, no portal, `grant_consent_in_portal` (#132).
- **Avisos (#194):** consumidores de `med_finance.receipt_issued` (`med_portal.notice_receipt`, com `FinanceService.receipt_notice`), de `med_records.document_issued` (`med_portal.notice_document`) e de `med_records.document_pdf_requested` (`med_portal.notice_document_pdf`, #227); `PatientService.send_notice`, em `system_context`.
- **Jobs do aviso de documento (#227), só com identificadores:** `med_portal.prepare_document` (como quem emitiu: pede o PDF que ninguém pediu, por `RecordsService.issue_document_pdf`), `med_portal.wait_document_pdf` (como quem pediu o PDF: `document_pdfs`, até 6 tentativas) e `med_portal.tell_document` (sistema: `send_notice`).
- **Escopos do portal (Medvita Core 0.24):** o resolver devolve o par (paciente, escopos) para o acompanhante (#193); as leituras daqui pedem o escopo `act`.
- **Medvita Core no portal (`allow_external`):** `SchedulingService.public_schedules`, `public_slots` e `book_external` (#46); `FinanceService.portal_receipts` e `portal_receipt` (#48); `RecordsService.portal_documents` e `portal_document_url` (#198, Medvita Core 0.24); `clinic_timezone` dá as horas no relógio da clínica.
- **Agenda em nome do paciente (#227):** `patient_appointments`, `public_schedules`, `public_slots`, `cancel_by_patient` e `reschedule_by_patient`, em contexto de sistema, na página do link: as regras são as da Agenda, as mesmas do link do Mensagens.

## Encaixes oferecidos

Os três são da página inicial do portal, com audiência `external` e sujeito `organization_id`, só para quem tem paciente ligado.

| Encaixe | Tipo | Limite | Para quê |
|---|---|---|---|
| `med_portal.home_tasks` | `panel` | 12 | O que a pessoa tem a fazer (#227): linhas de "O que falta fazer", e a frase do quadro da consulta |
| `med_portal.home_links` | `highlight` | 12 | Uma página da app como cartão de "Outros serviços" (#227) |
| `med_portal.home_panels` | `panel` | 8 | Um quadro próprio da app, no fim da página (#47) |

Uma app preenche um encaixe pelo nome, sem importar o Portal nem declará-lo em `dependencies`. O `context(*, request, actor, organization_id)` roda no contexto externo e lê só pelo serviço da própria app, com métodos `allow_external` autorizados por `PatientService.portal_patients(scope=...)`. `None` esconde a contribuição, e a que falha some sem derrubar a página.

### Uma página como cartão: `med_portal.home_links`

É o caminho de um add-on de outro repositório que publica uma página ao paciente, como o plano alimentar e a lista de compras da Nutrição. A página é dele (`runtime.portal_urls`), e o cartão é um `Highlight`, ou até três:

```python
def portal_links(*, request, actor, organization_id):
    if not MyService().portal_plans(actor=actor):  # Sem nada publicado, sem cartão.
        return None
    return (
        Highlight(label="Meu plano alimentar", value="Refeições e quantidades", href_name="my_app_portal:plan"),
        Highlight(label="Lista de compras", value="Para a semana", href_name="my_app_portal:shopping"),
    )


contribute(
    SlotContribution(
        slot="med_portal.home_links",
        name="my_app.plan",
        owner_app="my_app",
        label="Meu plano alimentar",
        icon="documents",
        order=50,
        context=portal_links,
    )
)
```

`label` é o título do cartão e `value` a linha abaixo dele: sem nome de paciente, e sem dado de saúde além do que o título da página já diz. O `href_name` recebe só a organização, então o cartão só aparece quando a página existe.

### O que falta fazer: `med_portal.home_tasks`

O `context` devolve `{"rows": [...]}`, e o `template` é `skeleton/web/components/action-list.html`. Cada linha é um dicionário:

| Chave | O que é |
|---|---|
| `title`, `detail`, `icon`, `tone` | O texto da linha, sem o nome do paciente: a página o acrescenta quando a pessoa vê mais de um |
| `action` | `label` e `url`, com `method: "post"` e `fields` quando a ação grava. Sem `action`, a linha não é listada e só informa o quadro da consulta |
| `patient_id` | De quem é a linha |
| `appointment_id` | A consulta de que a linha fala. A linha da consulta mostrada no quadro sobe para ele quando traz `lead` |
| `lead` | O que o quadro da consulta passa a dizer: `eyebrow`, `detail`, `notice` (a frase logo depois de marcar), `now` (a sala está aberta: vai para o topo e esconde remarcar e cancelar) e `holds` (o horário espera o pagamento: esconde remarcar) |

As linhas seguem a `order` da contribuição, e os termos do Portal vêm por último. Preenchem os encaixes: Pagamento online (`home_tasks`, 5), Telemedicina (`home_tasks`, 10), Pré-consulta (`home_tasks`, 20) e Prescrição (`home_links`, 30). A app de exemplo dos testes (`tests/apps/med_business_example/portal.py`) preenche os dois como faria um add-on.

A app ainda não publica eventos nem oferece registries.

## Histórico de versões

- 0.4.0: primeira versão (epic #44): convite e ligação (#45), marcação online (#46), o encaixe `med_portal.home_panels` (#47), a segunda via dos recibos (#48) e os termos aceitos no portal (#132), o acompanhante autorizado (#193) e o aviso de novidade no canal preferido (#194).
- 0.6.0: a página inicial abre na próxima consulta e no que falta fazer (#227): `change_link` e `ChangeLink`, `with_relationship`, `is_self` e `relationship`, os encaixes `med_portal.home_tasks` e `med_portal.home_links`, o cartão na entrada do portal, e a configuração em Configurações › Mensagens e portal, fora do assistente. Também `is_in_use`, o aviso de documento só depois do PDF pronto, o encaixe `med_nutrition.plan_delivery` e o registro na marcação online da Agenda.

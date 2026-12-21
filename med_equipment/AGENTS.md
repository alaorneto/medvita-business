# med_equipment: Equipamentos

Regras do repositório: [`../AGENTS.md`](../AGENTS.md), e por ele as do núcleo e do Medvita Core. Este arquivo só traz o que é próprio desta app.

## Propósito e limites

O inventário dos equipamentos da clínica (RDC Anvisa 509/2021): a ficha, o ciclo de vida, os planos de manutenção e calibração, as ordens de serviço seladas, o uso no atendimento, os custos e a depreciação.

**Não faz:** integração com o aparelho, metrologia própria, controle de amostras, lançamento contábil da depreciação, avaliação anual do plano e notificação de evento adverso (ADR).

## Tabelas

- **Contêiner:** `EquipmentBook`.
- **Derivadas:** `Equipment`, `EquipmentEvent`, `MaintenancePlan`, `ServiceOrder` (selável), `EquipmentUse`, `Cost` e `ExportLog`.
- **Dados pessoais:** nenhum dado de paciente. O uso guarda o atendimento e o profissional, nunca o paciente.

## Invariantes

1. O estado só anda pelas transições de `services.TRANSITIONS`, e cada passo grava a data, o motivo e o autor. A baixa é final.
2. A ordem fechada é selada (`RecordSealService`) com os anexos; a calibração só fecha aprovada com o certificado anexado.
3. O recurso da agenda segue o equipamento por `jobs.sync_resource`, no sistema e pela origem da app: ligado em `received`, `in_service` e `maintenance`, bloqueado enquanto há ordem aberta.
4. Um uso por item consumido (restrição do banco); o consumidor de `items_consumed` só lê o item por `consumption_notice`.
5. Nada é excluído; o plano sai por `is_active`.
6. Arquivo anexado e exportado leva o código ou a data, nunca o nome enviado nem o de uma pessoa.

## Testes e especificação

- Testes: `python -m pytest med_equipment/tests -q -n auto` a partir da raiz, com o ambiente de `docs/development.md`. O uso no atendimento assinado está em `tests/integration/test_equipment_use.py`.
- Especificação em `docs/spec.md`, decisões em `docs/adr.md` e contrato em `docs/service-api.md`.

# API de serviços: Exemplo do Business

## Visão geral

`ReferenceService` cadastra e lê pacientes pelo `PatientService` do Medvita Core.

## Dependência

`app_id`: `io.medvita.business_example`. Só para os testes.

## Serviços

### `ReferenceService`

`register_patient` e `patient`; as docstrings trazem autorização, erros e efeitos.

## DTOs

`ReferencePatient`: `sysid`, `full_name`.

## Histórico de versões
| Versão | Mudança |
|---|---|
| 0.1.0 | Primeira versão |

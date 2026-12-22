# Exemplo do Business

App de referência dos testes do Medvita Business. Nunca é publicada: existe para que o harness, o CI e o ensaio de pacote tenham uma app de verdade antes da primeira app do plano.

## Contract

Depende do Pacientes do Medvita Core pelo manifesto (`dependencies`) e usa só o `service_api` dele: `ReferenceService.register_patient` cadastra o paciente por `PatientService.create`, e `ReferenceService.patient` o lê por `PatientService.get`. Não tem tabelas; no portal do paciente, faz o papel de um add-on de outro repositório (#227): uma página própria (`runtime.portal_urls`), oferecida pelo encaixe `med_portal.home_links`, e uma pendência em `med_portal.home_tasks`, para os pacientes que o portal liga à pessoa. As permissões são as do cadastro de pacientes. O pacote `.skapp` sai sem arquivo de desenvolvimento (`AGENTS.md`, `.gitattributes`), pelo `export-ignore` do `.gitattributes`.

## Acceptance

- A recepção da organização A cadastra um paciente pelo serviço da app, e a mesma chave devolve o mesmo paciente.
- A recepção da organização B não lê o paciente de A (NotFound).
- `tools/system_checks.py` passa sem aviso de import fora do `service_api` (W019).
- O pacote montado pelo CI passa em `tools/check_package.py`.

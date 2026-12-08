# Decisões: Exemplo do Business

## 1. Uma app de referência sem tabelas

## Context

O harness, o CI e o ensaio de pacote precisam de uma app antes da primeira app do plano (epic #4).

## Decision

A app de referência não tem tabelas nem migrations. Ela prova o caminho que toda app daqui segue: depender das apps do Medvita Core pelo manifesto e usar só o `service_api` delas.

## Consequences

Migrations e tabelas passam a ser exercitadas no CI com a primeira app do plano. Até lá, `makemigrations --check` só confere que as apps do Core não têm migration pendente na tag fixada.

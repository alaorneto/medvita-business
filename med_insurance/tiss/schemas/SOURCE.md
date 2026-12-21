# Esquemas TISS 04.03.00 (ANS)

Cópia sem alteração, byte a byte, dos esquemas do Componente de Comunicação do Padrão TISS, versão 04.03.00 (#224). Não edite: a próxima versão do padrão entra numa issue própria, com outra pasta ou a troca destes arquivos e um novo registro aqui.

- **Fonte:** <https://www.gov.br/ans/pt-br/assuntos/prestadores/padrao-para-troca-de-informacao-de-saude-suplementar-2013-tiss/padrao-tiss-novembro-2026>
- **Pacote:** `PadroTISSComunicao_202511.zip`, 102.554 bytes, SHA-256 `db8640e1c3b87085892f54f838bfcea9934439ff365798c8428559f88c13d62d`.
- **Baixado em:** 21/12/2026, com a autorização do responsável.
- **Conteúdo usado:** só os esquemas 04.03.00 (mensagens entre prestador e operadora). Os esquemas 01.06.00 (monitoramento, da operadora para a ANS) e os WSDL ficaram fora (os WSDL são de #111).
- **Conferência:** cada arquivo bate, pelo SHA-256, com a entrada de mesmo nome no pacote.
- **Codificação:** os arquivos têm fim de linha CRLF; os da ANS são ISO-8859-1, e `tissAssinaturaDigital_v1.01.xsd` e `xmldsig-core-schema.xsd` declaram UTF-8. O `.gitattributes` da app os marca `-text`, para o Git não mudar nenhum byte. `xmldsig-core-schema.xsd` é o esquema da assinatura XML do W3C que a ANS distribui no pacote.

| Arquivo | SHA-256 | Bytes |
|---|---|---|
| `tissAssinaturaDigital_v1.01.xsd` | `8567690a0eb05b9681fdc575ca7c867f75bf5cb33573175b8d333617ef035221` | 1088 |
| `tissComplexTypesV4_03_00.xsd` | `83a24d606620cd3907c5cd574a71bf9c4411a2ec9e0510979f44293fe7c5956a` | 66305 |
| `tissGuiasV4_03_00.xsd` | `587f0b6bac24175c50635ede52356cab00ff1ae28b550adc42e3a7f03cf605c7` | 67906 |
| `tissSimpleTypesV4_03_00.xsd` | `d854debf58ac2d96194f72db95315ef2d102de57aeaf0388512f242824fdc794` | 173794 |
| `tissV4_03_00.xsd` | `d4c421c7e3cf936551b70d6bd794a419867b6daea554d557b4d928363c54044c` | 6404 |
| `tissWebServicesV4_03_00.xsd` | `3044f18d2e984910c7670e3357724c2f5798d64cc4ab5919094389a3f01bce02` | 15012 |
| `xmldsig-core-schema.xsd` | `b6388292d746c6cc8f932ce3b6bf7c7fc0bf6cba58ec385b38988887bcf5fdbb` | 10559 |

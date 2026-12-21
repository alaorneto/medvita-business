# Decisões: NFS-e

## 1. Só o emissor nacional (Sefin Nacional), pela API com o A1 da clínica (#10)

## Context

Pesquisa de 21/12/2026 nas fontes oficiais do portal `gov.br/nfse` (Documentação Técnica):

- o Manual Integrado do Sistema Nacional NFS-e;
- os Anexos I (leiaute e regras da DPS e da NFS-e, v1.02 de 10/12/2026), II (eventos) e VIII (códigos indicadores da operação do IBS/CBS);
- os esquemas XSD v1.02 de 08/12/2026;
- as Notas Técnicas 008 (DANFSe, v1.03.01) e 009 (reforma tributária, v1.01);
- o manual do ADN para contribuintes.

**O que diz a norma.**
- A LC 214/2025 (art. 62) torna o padrão nacional da NFS-e o documento do IBS e da CBS nas prestações de serviço. O município que mantém emissor próprio tem de compartilhar as notas com o Ambiente de Dados Nacional (ADN).
- O emissor nacional só aceita a DPS de um município conveniado. O município não aderido devolve a rejeição `E0039`. O convênio de cada município pode ser consultado na parametrização municipal (`/parametros_municipais/{código IBGE}/convenio`).

**O canal oficial.**
- A API da Sefin Nacional recebe a DPS, devolve a NFS-e e registra os eventos.
  - **Produção restrita**, para testes e sem valor jurídico: `sefin.producaorestrita.nfse.gov.br`. A documentação Swagger fica em `/API/SefinNacional/docs/index`.
  - **Produção:** `sefin.nfse.gov.br`.
- Métodos:
  - `POST /nfse` envia uma DPS e devolve a NFS-e, sem lote e sem fila.
  - `GET /nfse/{chave}` consulta uma NFS-e.
  - `GET /dps/{id}` devolve a chave da NFS-e gerada por uma DPS, o que recupera um envio interrompido.
  - `POST /nfse/{chave}/eventos` registra um evento, como o cancelamento.
- O corpo é JSON. O XML viaja comprimido em GZip e codificado em base64: na DPS, na NFS-e e no pedido de evento.

**A credencial.**
- TLS mútuo com um certificado ICP-Brasil do contribuinte, A1 ou A3, com uso de autenticação de cliente.
- A mesma chave assina a DPS e o pedido de evento: XMLDSig envelopada, referência ao `Id` de `infDPS` ou `infPedReg`, transformações *enveloped* e C14N 1.0 (20010315), e algoritmo **RSA-SHA1** com resumo SHA-1 (Manual Integrado, §6.2). A assinatura é obrigatória (`E0717`).
- Não há usuário e senha nem cadastro prévio do sistema emissor.

**Custo e limites.** O emissor nacional é gratuito para o contribuinte. Nenhum documento oficial publica um limite de requisições. A DPS duplicada é rejeitada (`E0014`), o que garante a idempotência do lado do Fisco.

**A reforma tributária.**
- O grupo `IBSCBS` da DPS é obrigatório a partir da competência 01/10/2026 (`E0855`). Para o optante do Simples Nacional, só a partir de 2027.
- O emitente informa só a classificação: `CST`, `cClassTrib`, o indicador da operação `cIndOp` e o consumidor final `indFinal`. Os valores, as alíquotas e as reduções são calculados pela calculadora integrada ao emissor e voltam na NFS-e.

**O DANFSe.** A API pública do DANFSe foi suspensa em 03/08/2026. A NT 008 define o leiaute para o próprio emitente gerar o documento auxiliar.

## Decision

**Escopo e município.**
- **Só o padrão nacional.**
  - O emitente é a clínica pessoa jurídica (CNPJ), cujo município é conveniado ao emissor nacional.
  - O município não aderido fica fora: a nota é recusada com `municipality_not_adhered` (de `E0039`), e a tela explica que a nota sai no emissor do município.
  - A app não fala com o webservice próprio de nenhum município (ABRASF ou outro).
- **Interface de backend.** Ela fica em `med_nfse/backends/base.py` (`NfseBackend`):
  - `submit(dps)` devolve a NFS-e, uma rejeição com os códigos, ou `duplicate`;
  - `find_dps(id)` dá a chave de uma DPS já aceita;
  - `fetch(chave)` traz a NFS-e;
  - `register_event(chave, pedido)` registra o cancelamento.
  - A implementação real é `backends/national.py`. Os testes usam um dublê, e o CI nunca chama o emissor.

**Credencial e certificado.**
- O certificado é o A1 (e-CNPJ) do cofre da app Assinatura digital (#95), só por referência (`certificate_id`). A app nunca recebe o `.pfx` nem a senha.
- A assinatura da DPS e do pedido usa `SignatureService.sign_digests` com `algorithm="sha1"`, só para o A1 e só para as apps de `A1_APPS`, e fica auditada como `SignatureUse`.
- O TLS mútuo usa `SignatureService.tls_identity`, só do sistema numa app de `A1_APPS`. A cadeia e a chave vão em memória ao `OutboundService(client_certificate=...)` do núcleo, que nunca as grava (alaorneto/skeleton#1450). Nenhuma credencial vai para log, evento, mensagem de erro, URL ou nome de arquivo.

**XML sem biblioteca nova.**
- A DPS e o pedido de evento são montados pela própria app num serializador que já escreve a forma canônica C14N 1.0:
  - um só namespace padrão;
  - atributos em ordem;
  - os escapes da C14N;
  - sem comentários nem espaços entre elementos.
- O resumo e a assinatura são feitos sobre esse texto. Assim não entra `lxml` nem `xmlsec` no pacote, e a assinatura é a mesma que um canonicalizador geraria. A leitura da resposta usa `xml.etree` da biblioteca padrão, sem DTD nem entidade externa.

**Idempotência.**
- A DPS tem número e série próprios, e o `Id` sai deles (`DPS` + município + tipo e número de inscrição + série + número).
- O número é reservado uma vez, quando a nota sai para envio, e nunca é reusado.
- O envio são dois passos de job, porque o núcleo desfaz o job que falha. O primeiro reserva o número e guarda a DPS assinada; o segundo a envia. Um envio que a rede interrompeu é tentado de novo com o mesmo documento.
- Um envio interrompido ou duplicado (`E0014`) é recuperado por `GET /dps/{id}`. O job tenta de novo e a chave idempotente é o `sysid` da nota.

**Reforma tributária.**
- O grupo `IBSCBS` sai pela data de competência da nota, nunca pela versão do código, a partir de 01/10/2026 (2027 para o Simples).
- O cadastro do emitente traz `CST`, `cClassTrib` e `cIndOp`. O padrão para consulta presencial é `030101`, "serviço prestado fisicamente sobre a pessoa".
- `indFinal` é 1 quando o tomador é pessoa física.

**DANFSe.** É gerado pela app a partir do XML autorizado, com os campos da NT 008, numa página para imprimir ou salvar em PDF.

**Cancelamento.**
- O estorno do pagamento cancela a nota emitida pelo evento `e101101`, com `cMotivo` 9 e `xMotivo` "Pagamento estornado no caixa".
- A recusa do evento fica com o código, por exemplo o prazo de cancelamento do município (`E0822`), e a nota passa a esperar a decisão da clínica.
- O cancelamento por análise fiscal fica fora.

**Substituição (#204).**
- A nota emitida com erro é substituída pela DPS com o grupo `subst` (`TCSubstituicao` do XSD v1.02): `chSubstda` com a chave da antiga, `cMotivo` (`TSCodJustSubst`: 01 a 05 e 99) e `xMotivo` (`TSMotivo`, 15 a 255 caracteres). O XSD deixa `xMotivo` opcional; a app o pede quando o motivo é 99.
- A nova é outra nota do mesmo pagamento, com série e número novos, enviada pelo mesmo job da emissão. A Sefin registra na antiga o evento `e105102` (cancelamento por substituição) quando autoriza a nova; a app não envia evento, só passa a antiga a "substituída" e a liga à nova.
- A recusa (o prazo do município para substituir, por exemplo) fica na nova com o código do emissor, e a antiga segue emitida.
- A substituição por decisão do Fisco fica fora.

**Fora do escopo.**
- O município fora do emissor nacional e o A3 em token ou cartão.
- A NFS-e de pessoa física, que é o Receita Saúde.
- A apuração do ISS, do IBS ou da CBS, a NFS-e de exportação, de obra, de evento e de dedução.
- A emissão pelo tomador ou pelo intermediário (`tpEmit` 2 ou 3).

## Consequences

- O CI só roda o dublê. A conferência real é a emissão na produção restrita com um A1 de teste, que fica na verificação humana do épico.
- O caminho da API ainda é confirmado nessa conferência, porque o Swagger só abre com certificado de cliente (403 sem ele). É o caso de `/SefinNacional` e do nome do campo `dpsXmlGZipB64`. As duas constantes ficam em `backends/national.py`.
- Os testes validam a DPS e o pedido de cancelamento contra os XSD oficiais v1.02 (`tests/fixtures/nfse_xsd_v1.02`) e comparam a forma canônica com a C14N do `lxml`, que já vem com o núcleo e só é usado nos testes.
- A app depende do núcleo com certificado de cliente na saída (skeleton 0.36). Os testes do cliente real são pulados com o núcleo 0.35, e a cadeia de versões leva o Medvita Business ao 0.36.
- Um município que deixa o convênio faz as notas voltarem com `municipality_not_adhered`. A clínica emite pelo emissor do município e registra o número à mão (fora da app nesta versão).
- A alíquota do ISS só é informada quando o cadastro pede. O emissor rejeita a alíquota onde o convênio a calcula, e a exige onde não calcula (Anexo I, regras de `pAliq`), e quem sabe disso é a contabilidade da clínica.

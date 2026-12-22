"""The TISS 04.03.00 schemas versioned with their source, and the validation of a message (#224)."""

from __future__ import annotations

import hashlib
import re

import pytest

from ..tiss import validation
from ..tiss.validation import TissXmlError

SCHEMAS = validation.SCHEMA_DIR
SOURCE = (SCHEMAS / "SOURCE.md").read_text(encoding="utf-8")
LISTED = dict(re.findall(r"^\| `([\w.-]+\.xsd)` \| `([0-9a-f]{64})` \|", SOURCE, re.MULTILINE))

MESSAGE = """<?xml version="1.0" encoding="ISO-8859-1"?>
<ans:mensagemTISS xmlns:ans="http://www.ans.gov.br/padroes/tiss/schemas">
<ans:cabecalho>
<ans:identificacaoTransacao>
<ans:tipoTransacao>SOLIC_STATUS_PROTOCOLO</ans:tipoTransacao>
<ans:sequencialTransacao>1</ans:sequencialTransacao>
<ans:dataRegistroTransacao>2026-12-21</ans:dataRegistroTransacao>
<ans:horaRegistroTransacao>10:00:00</ans:horaRegistroTransacao>
</ans:identificacaoTransacao>
<ans:origem><ans:identificacaoPrestador><ans:CNPJ>11222333000181</ans:CNPJ></ans:identificacaoPrestador></ans:origem>
<ans:destino><ans:registroANS>{ans}</ans:registroANS></ans:destino>
<ans:Padrao>4.03.00</ans:Padrao>
</ans:cabecalho>
<ans:prestadorParaOperadora>
<ans:solicitacaoStatusProtocolo>
<ans:dadosPrestador><ans:cnpjContratado>11222333000181</ans:cnpjContratado></ans:dadosPrestador>
<ans:numeroProtocolo>123</ans:numeroProtocolo>
</ans:solicitacaoStatusProtocolo>
</ans:prestadorParaOperadora>
<ans:epilogo><ans:hash>0123456789abcdef0123456789abcdef</ans:hash></ans:epilogo>
</ans:mensagemTISS>
"""


def message(ans: str = "123456") -> bytes:
    return MESSAGE.format(ans=ans).encode("iso-8859-1")


def test_the_versioned_schemas_match_the_recorded_digests():
    files = sorted(path.name for path in SCHEMAS.glob("*.xsd"))
    assert files == sorted(LISTED) and len(files) == 7
    for name, digest in LISTED.items():
        assert hashlib.sha256((SCHEMAS / name).read_bytes()).hexdigest() == digest, name
    assert "db8640e1c3b87085892f54f838bfcea9934439ff365798c8428559f88c13d62d" in SOURCE
    assert "102.554 bytes" in SOURCE


def test_git_keeps_the_bytes_of_the_schemas():
    # ``-text``: Git changes no line ending (the files have CRLF), so the checkout has the digests above.
    attributes = (SCHEMAS.parents[1] / ".gitattributes").read_text(encoding="utf-8").splitlines()
    assert "tiss/schemas/*.xsd -text" in attributes
    assert all(b"\r\n" in (SCHEMAS / name).read_bytes() for name in LISTED)


def test_a_valid_message_passes():
    tree = validation.validate(message())
    assert tree.getroot().tag == f"{{{validation.NAMESPACE}}}mensagemTISS"


def test_an_invalid_message_names_the_line_and_the_element_never_the_value():
    with pytest.raises(TissXmlError) as error:
        validation.validate(message(ans="98765X"))
    (issue,) = error.value.issues
    assert (issue.line, issue.element) == (11, "registroANS")
    assert "98765X" not in str(error.value) and issue.rule == "o valor não segue a regra pattern do esquema"


def test_a_missing_element_says_which():
    content = message().replace(b"<ans:numeroProtocolo>123</ans:numeroProtocolo>\n", b"")
    with pytest.raises(TissXmlError) as error:
        validation.validate(content)
    assert "numeroProtocolo" in str(error.value) and error.value.issues[0].element == "solicitacaoStatusProtocolo"
    assert str(error.value.issues[0]).startswith("Linha ") and "falta o elemento numeroProtocolo" in str(error.value)


@pytest.mark.parametrize(
    "content",
    [
        b'<?xml version="1.0"?>\n<!DOCTYPE x [<!ENTITY a "aaaa">]>\n<x>&a;</x>',
        b'<?xml version="1.0"?>\n<!DOCTYPE x SYSTEM "http://example.invalid/x.dtd">\n<x/>',
        b'<?xml version="1.0"?>\n<!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]>\n<x>&e;</x>',
        b'<?xml version="1.0"?>\n<!DOCTYPE x [<!ENTITY a "a"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">]>\n<x>&b;</x>',
    ],
    ids=["internal-entity", "external-dtd", "external-entity", "entity-expansion"],
)
def test_a_doctype_or_an_entity_is_refused(content):
    with pytest.raises(TissXmlError, match="DOCTYPE e entidades não são aceitos"):
        validation.validate(content)


def test_a_doctype_hidden_from_the_byte_scan_is_refused_by_the_parser(monkeypatch):
    monkeypatch.setattr(validation, "MAX_BYTES", validation.MAX_BYTES)
    content = b'<?xml version="1.0"?>\n<!DOCTYPE x>\n<x/>'
    real = bytes.__contains__

    class Blind(bytes):
        def __contains__(self, item):  # the byte scan misses it: the parser's check stays
            return False if item in (b"<!DOCTYPE", b"<!ENTITY") else real(self, item)

    with pytest.raises(TissXmlError, match="DOCTYPE e entidades não são aceitos"):
        validation.parse(Blind(content))


def test_a_message_above_the_limit_or_malformed_is_refused(monkeypatch):
    monkeypatch.setattr(validation, "MAX_BYTES", 100)
    with pytest.raises(TissXmlError, match="passa do limite de"):
        validation.validate(message())
    monkeypatch.undo()
    with pytest.raises(TissXmlError, match="o XML está malformado") as error:
        validation.validate(b"<ans:mensagemTISS><ans:cabecalho></ans:mensagemTISS>")
    assert error.value.issues[0].line == 1
    with pytest.raises(TissXmlError, match="ISO-8859-1 ou UTF-8"):
        validation.validate(message().decode("iso-8859-1").encode("utf-16"))


def test_the_schema_loads_only_from_its_own_folder():
    resolver = validation._SchemaFiles()
    with pytest.raises(Exception, match="outside the schemas"):
        resolver.resolve("http://www.w3.org/2001/XMLSchema.dtd", None, None)
    with pytest.raises(Exception, match="outside the schemas"):
        resolver.resolve("file:///etc/passwd", None, None)
    assert validation.schema() is validation.schema()

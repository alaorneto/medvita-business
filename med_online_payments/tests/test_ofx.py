"""The OFX reader (#116): 1.x and 2.x, the charset the bank really sent, the bank's day, and what it refuses.

The samples are made up, in the shape the banks here export; no real account or person.
"""

from __future__ import annotations

from datetime import date
from zoneinfo import ZoneInfo

import pytest

from ..ofx import InvalidStatement, centavos, parse

SP = ZoneInfo("America/Sao_Paulo")

SGML = """OFXHEADER:100
DATA:OFXSGML
VERSION:102
SECURITY:NONE
ENCODING:USASCII
CHARSET:1252
COMPRESSION:NONE
OLDFILEUID:NONE
NEWFILEUID:NONE

<OFX>
<SIGNONMSGSRSV1><SONRS><STATUS><CODE>0<SEVERITY>INFO</STATUS><DTSERVER>20261221120000[-3:BRT]<LANGUAGE>POR</SONRS></SIGNONMSGSRSV1>
<BANKMSGSRSV1><STMTTRNRS><TRNUID>1<STATUS><CODE>0<SEVERITY>INFO</STATUS>
<STMTRS><CURDEF>BRL
<BANKACCTFROM><BANKID>0341<BRANCHID>1234<ACCTID>98765-4<ACCTTYPE>CHECKING</BANKACCTFROM>
<BANKTRANLIST><DTSTART>20261201<DTEND>20261221
<STMTTRN><TRNTYPE>CREDIT<DTPOSTED>20261215<TRNAMT>250.00<FITID>A1<MEMO>PIX RECEBIDO JOSÉ</STMTTRN>
<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20261216000000[-3:BRT]<TRNAMT>-1.234,56<FITID>A2<NAME>TARIFA</STMTTRN>
<STMTTRN><TRNTYPE>CREDIT<DTPOSTED>20261217020000<TRNAMT>80<FITID>A3<MEMO>TED
</BANKTRANLIST><LEDGERBAL><BALAMT>100.00<DTASOF>20261221</LEDGERBAL>
</STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>
"""

XML = """<?xml version="1.0" encoding="UTF-8"?>
<?OFX OFXHEADER="200" VERSION="220" SECURITY="NONE" OLDFILEUID="NONE" NEWFILEUID="NONE"?>
<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS><CURDEF>BRL</CURDEF>
<BANKACCTFROM><BANKID>260</BANKID><ACCTID>11112222</ACCTID><ACCTTYPE>CHECKING</ACCTTYPE></BANKACCTFROM>
<BANKTRANLIST><DTSTART>20261201000000[-3:BRT]</DTSTART><DTEND>20261221000000[-3:BRT]</DTEND>
<STMTTRN><TRNTYPE>CREDIT</TRNTYPE><DTPOSTED>20261218103000[-3:BRT]</DTPOSTED><TRNAMT>99.90</TRNAMT><FITID>X-1</FITID><NAME>Maria</NAME><MEMO>Consulta</MEMO></STMTTRN>
</BANKTRANLIST></STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>
"""


def test_an_sgml_statement_of_1252_with_unclosed_tags():
    statement = parse(SGML.encode("cp1252"), zone=SP)
    assert (statement.account_hint, statement.currency) == ("7654", "BRL")
    assert (statement.start, statement.end) == (date(2026, 12, 1), date(2026, 12, 21))
    first, second, third = statement.transactions
    assert (first.fitid, first.posted_on, first.amount, first.memo) == (
        "A1",
        date(2026, 12, 15),
        25000,
        "PIX RECEBIDO JOSÉ",
    )
    assert (second.posted_on, second.amount, second.description) == (date(2026, 12, 16), -123456, "TARIFA")
    # 02:00 GMT (no offset) is still the 16th in São Paulo.
    assert (third.posted_on, third.amount) == (date(2026, 12, 16), 8000)
    assert len(statement.account_key) == 64 and "98765" not in statement.account_key


def test_an_xml_statement_and_a_charset_that_lies():
    statement = parse(XML.encode(), zone=SP)
    (only,) = statement.transactions
    assert (only.posted_on, only.amount, only.description) == (date(2026, 12, 18), 9990, "Maria · Consulta")
    lying = parse(SGML.replace("CHARSET:1252", "CHARSET:UTF-8").encode("cp1252"), zone=SP)
    assert lying.transactions[0].memo == "PIX RECEBIDO JOSÉ"


def test_the_same_account_gives_the_same_key_and_the_fingerprint_ignores_spacing():
    one, two = parse(SGML.encode("cp1252"), zone=SP), parse(SGML.encode("cp1252"), zone=SP)
    assert one.account_key == two.account_key
    assert one.transactions[0].fingerprint(one.account_key) == two.transactions[0].fingerprint(two.account_key)
    spaced = parse(SGML.replace("PIX RECEBIDO JOSÉ", "pix  recebido   josé").encode("cp1252"), zone=SP)
    assert spaced.transactions[0].fingerprint(spaced.account_key) == one.transactions[0].fingerprint(one.account_key)


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (b"", "empty"),
        (b"just,a,csv\n1,2,3", "not_ofx"),
        (SGML.replace("<ACCTID>98765-4", "").encode(), "no_account"),
        (SGML.split("<BANKTRANLIST>")[0].encode() + b"</OFX>", "no_transactions"),
        (SGML.replace("<TRNAMT>250.00", "<TRNAMT>dois").encode(), "amount"),
        (SGML.replace("<TRNAMT>250.00", "<TRNAMT>2.505").encode(), "amount"),
        (SGML.replace("<DTPOSTED>20261215", "<DTPOSTED>20261315").encode(), "date"),
        (SGML.replace("<FITID>A1", "").encode(), "incomplete_transaction"),
        (SGML.replace("<CURDEF>BRL", "<CURDEF>USD").encode(), "currency"),
    ],
)
def test_what_is_not_a_readable_statement_is_refused_by_a_code(data, code):
    with pytest.raises(InvalidStatement) as refused:
        parse(data, zone=SP)
    assert refused.value.code == code


def test_amounts_in_both_notations():
    assert [centavos(text) for text in ("10", "-0.5", "1.234,56", "1,234.56", "-7,10")] == [
        1000,
        -50,
        123456,
        123456,
        -710,
    ]

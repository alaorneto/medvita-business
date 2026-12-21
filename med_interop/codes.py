"""The RNDS codes the app offers and the checks of the identifiers it sends (``docs/spec.md``, ADR 1).

Only codes read from the RNDS tables (``BRDose``, ``BRViaAdministracao``, ``BRLocalAplicacao``,
``BREstrategiaVacinacao``, ``BRGrupoAtendimento``, ``BRCondicaoMaternal``) on 21/12/2026: a small
fixed set the clinic chooses from. The immunobiological (``BRImunobiologico``) and the manufacturer
(``BRFabricantePNI``) are typed in the vaccine of the clinic, because their tables are long and
change with the national calendar. Nothing here is a person's data.
"""

from __future__ import annotations

import re

from django.utils.translation import gettext_lazy

DOSES = (
    ("1", gettext_lazy("1ª dose")),
    ("2", gettext_lazy("2ª dose")),
    ("3", gettext_lazy("3ª dose")),
    ("6", gettext_lazy("1º reforço")),
    ("7", gettext_lazy("2º reforço")),
    ("8", gettext_lazy("Dose")),
    ("9", gettext_lazy("Dose única")),
    ("10", gettext_lazy("Revacinação")),
    ("38", gettext_lazy("Reforço")),
)
ROUTES = (
    ("10890", gettext_lazy("Intramuscular")),
    ("10916", gettext_lazy("Subcutânea")),
    ("10885", gettext_lazy("Intradérmica")),
    ("10907", gettext_lazy("Oral")),
    ("10904", gettext_lazy("Nasal")),
)
SITES = (
    ("1", gettext_lazy("Deltoide direito")),
    ("2", gettext_lazy("Deltoide esquerdo")),
    ("3", gettext_lazy("Vasto lateral da coxa direita")),
    ("4", gettext_lazy("Vasto lateral da coxa esquerda")),
    ("5", gettext_lazy("Ventroglúteo direito")),
    ("6", gettext_lazy("Ventroglúteo esquerdo")),
    ("9", gettext_lazy("Boca")),
    ("99", gettext_lazy("Outro")),
)
# "1 Rotina" by default: the RIA-R is the record of the routine (the national calendar), and it is
# the strategy of the guide's example; "8 Serviço Privado" is offered for the dose outside the
# calendar. Which one a private clinic must send is confirmed in the homologation (ADR 1).
STRATEGIES = (
    ("1", gettext_lazy("Rotina")),
    ("8", gettext_lazy("Serviço privado")),
)
DEFAULT_STRATEGY = "1"
# Of the 109 groups, the three a clinic uses most: the age group (the default), the pregnant and
# the postpartum woman. The default is confirmed in the homologation (ADR 1).
GROUPS = (
    ("000210", gettext_lazy("Faixa etária")),
    ("001801", gettext_lazy("Gestante")),
    ("001901", gettext_lazy("Puérpera")),
)
DEFAULT_GROUP = "000210"
MATERNAL = (
    ("1", gettext_lazy("Não se aplica")),
    ("2", gettext_lazy("Gestante")),
    ("3", gettext_lazy("Puérpera")),
)
DEFAULT_MATERNAL = "1"
# The BCG asks whether the person is a contact of leprosy (``BRContatoHanseniase``).
BCG = "15"

UFS = (
    "AC",
    "AL",
    "AM",
    "AP",
    "BA",
    "CE",
    "DF",
    "ES",
    "GO",
    "MA",
    "MG",
    "MS",
    "MT",
    "PA",
    "PB",
    "PE",
    "PI",
    "PR",
    "RJ",
    "RN",
    "RO",
    "RR",
    "RS",
    "SC",
    "SE",
    "SP",
    "TO",
)

IMMUNOBIOLOGICAL = re.compile(r"[0-9]{1,6}")
MANUFACTURER = re.compile(r"[0-9]{1,8}")
CNES = re.compile(r"[0-9]{7}")
# The requester's id the RNDS gives the establishment (``BRRNDS-{id}``): digits, as the portal shows it.
REQUESTER = re.compile(r"[0-9]{1,20}")


def digits(value: object) -> str:
    return "".join(char for char in str(value or "") if char.isdigit())


def is_cpf(value: object) -> bool:
    number = digits(value)
    if len(number) != 11 or number == number[0] * 11:
        return False
    for size in (9, 10):
        total = sum(int(number[index]) * (size + 1 - index) for index in range(size))
        if (total * 10) % 11 % 10 != int(number[size]):
            return False
    return True


def is_cns(value: object) -> bool:
    """A Cartão Nacional de Saúde: 15 digits, starting with 1, 2, 7, 8 or 9, weighted sum divisible by 11.

    The same rule covers the definitive (1 and 2) and the provisional (7, 8 and 9) numbers.
    """
    number = digits(value)
    if len(number) != 15 or number[0] not in "12789":
        return False
    return sum(int(char) * (15 - index) for index, char in enumerate(number)) % 11 == 0


def is_cnes(value: object) -> bool:
    return isinstance(value, str) and CNES.fullmatch(value) is not None and value != "0000000"


def citizen(cpf: object, cns: object) -> str:
    """The identifier the RNDS takes for the patient: the CPF (preferred) or the CNS; empty without a valid one."""
    if is_cpf(cpf):
        return digits(cpf)
    if is_cns(cns):
        return digits(cns)
    return ""

"""Forms of the Interoperabilidade pages; the service validates again and has the last word."""

from __future__ import annotations

from typing import Any

from django import forms
from django.utils.translation import gettext_lazy

from . import codes
from .models import RndsSettings

TABLES_HELP = gettext_lazy(
    "Os códigos das tabelas da RNDS (BRImunobiologico e BRFabricantePNI), publicadas no Portal de Serviços do "
    "DATASUS e no guia da RNDS."
)


class SetupForm(forms.Form):
    writer_groups = forms.MultipleChoiceField(
        label=gettext_lazy("Quem registra as vacinas aplicadas"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text=gettext_lazy("Cada pessoa vê só as doses dos prontuários que lê."),
    )

    def __init__(self, *args: Any, groups: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["writer_groups"].choices = [(str(group.sysid), group.name) for group in groups]


def _digits(label: Any, length: int, help_text: Any = "") -> forms.CharField:
    return forms.CharField(
        label=label,
        max_length=length,
        help_text=help_text,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "off"}),
    )


class SettingsForm(forms.Form):
    """The establishment at the RNDS, as the clinic's manager got it from the DATASUS portal."""

    cnes = _digits(gettext_lazy("CNES do estabelecimento"), 7, gettext_lazy("O código do CNES, com 7 dígitos."))
    requester_id = _digits(
        gettext_lazy("Identificador do solicitante"),
        20,
        gettext_lazy("O número que a RNDS dá ao estabelecimento depois do pedido aprovado no Portal de Serviços."),
    )
    environment = forms.ChoiceField(
        label=gettext_lazy("Ambiente da RNDS"),
        choices=RndsSettings.Environment.choices,
        widget=forms.RadioSelect,
        help_text=gettext_lazy(
            "Comece pela homologação, só com doses de teste. A RNDS libera a produção depois de aprovar os testes."
        ),
    )
    uf = forms.ChoiceField(
        label=gettext_lazy("UF do estabelecimento"),
        required=False,
        choices=[("", gettext_lazy("Escolha"))] + [(uf, uf) for uf in codes.UFS],
        help_text=gettext_lazy("Vem do endereço do consultório; a produção da RNDS é por estado."),
    )
    certificate = forms.ChoiceField(label=gettext_lazy("Certificado A1 da clínica"), required=False)

    def __init__(self, *args: Any, certificates: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["certificate"].choices = [("", gettext_lazy("Nenhum"))] + [
            (str(item.sysid), item.alias or item.subject_name) for item in certificates
        ]


class VaccineForm(forms.Form):
    name = forms.CharField(label=gettext_lazy("Nome"), max_length=120)
    immunobiological_code = _digits(gettext_lazy("Código do imunobiológico"), 6, TABLES_HELP)
    manufacturer_code = _digits(
        gettext_lazy("Código do fabricante"), 8, gettext_lazy("Da tabela BRFabricantePNI, como 152 para o Butantan.")
    )
    active = forms.BooleanField(label=gettext_lazy("Oferecer no registro de doses"), required=False, initial=True)


CONTACT_CHOICES = (
    ("", gettext_lazy("Não se aplica")),
    ("yes", gettext_lazy("Sim")),
    ("no", gettext_lazy("Não")),
)


class DoseForm(forms.Form):
    """A dose applied in the clinic, as the professional fills it after the application."""

    vaccine = forms.ChoiceField(label=gettext_lazy("Vacina"))
    professional = forms.ChoiceField(label=gettext_lazy("Quem aplicou"))
    applied_at = forms.DateTimeField(
        label=gettext_lazy("Aplicada em"),
        input_formats=["%Y-%m-%dT%H:%M"],
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
    )
    lot = forms.CharField(
        label=gettext_lazy("Lote"), max_length=30, widget=forms.TextInput(attrs={"autocomplete": "off"})
    )
    expiry = forms.DateField(
        label=gettext_lazy("Validade do lote"),
        required=False,
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
    )
    dose = forms.ChoiceField(label=gettext_lazy("Dose"), choices=codes.DOSES)
    route = forms.ChoiceField(label=gettext_lazy("Via"), choices=codes.ROUTES)
    site = forms.ChoiceField(label=gettext_lazy("Local"), choices=codes.SITES)
    strategy = forms.ChoiceField(label=gettext_lazy("Estratégia"), choices=codes.STRATEGIES)
    group = forms.ChoiceField(label=gettext_lazy("Grupo de atendimento"), choices=codes.GROUPS)
    maternal = forms.ChoiceField(label=gettext_lazy("Condição maternal"), choices=codes.MATERNAL)
    leprosy_contact = forms.ChoiceField(
        label=gettext_lazy("Contato de hanseníase"),
        required=False,
        choices=CONTACT_CHOICES,
        help_text=gettext_lazy("Só na BCG."),
    )

    def __init__(self, *args: Any, vaccines: Any = (), professionals: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["vaccine"].choices = [(str(item.sysid), item.name) for item in vaccines]
        self.fields["professional"].choices = [(str(item.sysid), item.display_name) for item in professionals]

    def contact(self) -> bool | None:
        return {"yes": True, "no": False}.get(self.cleaned_data.get("leprosy_contact") or "")


def contact_value(value: bool | None) -> str:
    return {True: "yes", False: "no"}.get(value, "") if value is not None else ""


class LabSourceForm(forms.Form):
    """A laboratory that will send results (#42); its key and secret are made by the service."""

    name = forms.CharField(label=gettext_lazy("Nome do laboratório"), max_length=120)


class ConfirmResultForm(forms.Form):
    """The confirmation of a received result; the marker of each value goes in ``marker_<n>``."""

    expected_revision = forms.IntegerField(min_value=1, widget=forms.HiddenInput)


class LinkResultForm(forms.Form):
    patient_code = forms.RegexField(
        label=gettext_lazy("Código do paciente"),
        regex=r"^[Pp][0-9]{1,12}$",
        max_length=13,
        help_text=gettext_lazy("Como aparece no cadastro, por exemplo P00000123."),
    )

    def clean_patient_code(self) -> str:
        return self.cleaned_data["patient_code"].upper()

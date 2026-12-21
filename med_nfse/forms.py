"""Forms of the NFS-e pages; the service validates again and has the last word."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django import forms
from django.utils.translation import gettext_lazy

from .models import Emitter, Invoice


class SetupForm(forms.Form):
    writer_groups = forms.MultipleChoiceField(
        label=gettext_lazy("Quem confere os pagamentos e envia as notas"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text=gettext_lazy("Cada pessoa vê só as notas dos caixas que lê."),
    )

    def __init__(self, *args: Any, groups: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["writer_groups"].choices = [(str(group.sysid), group.name) for group in groups]


def _code(label: str, length: int, *, required: bool = True, help_text: str = "") -> forms.CharField:
    return forms.CharField(
        label=label,
        required=required,
        min_length=length if required else None,
        max_length=length,
        help_text=help_text,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "off"}),
    )


class EmitterForm(forms.Form):
    """The practice's registration as the NFS-e emitter (#11), as the accountant fills it."""

    enabled = forms.BooleanField(label=gettext_lazy("Emitir a NFS-e dos pagamentos do consultório"), required=False)
    mode = forms.ChoiceField(
        label=gettext_lazy("Modo"),
        choices=Emitter.Mode.choices,
        widget=forms.RadioSelect,
        help_text=gettext_lazy(
            "Com revisão, cada nota espera o envio. Automática, os pagamentos são conferidos de hora em hora "
            "e as notas saem sozinhas."
        ),
    )
    environment = forms.ChoiceField(
        label=gettext_lazy("Ambiente do emissor nacional"),
        choices=Emitter.Environment.choices,
        widget=forms.RadioSelect,
        help_text=gettext_lazy("Comece pela produção restrita: as notas de lá não têm valor fiscal."),
    )
    cnpj = forms.CharField(
        label=gettext_lazy("CNPJ do consultório"),
        max_length=18,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "off"}),
    )
    municipal_registration = forms.CharField(
        label=gettext_lazy("Inscrição municipal"),
        required=False,
        max_length=15,
        help_text=gettext_lazy("Só quando o município tem inscrição complementar para o CNPJ."),
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )
    municipality = _code(
        gettext_lazy("Código IBGE do município"),
        7,
        help_text=gettext_lazy("O município do consultório, com 7 dígitos."),
    )
    simples = forms.ChoiceField(label=gettext_lazy("Simples Nacional"), choices=Emitter.Simples.choices)
    simples_regime = forms.ChoiceField(
        label=gettext_lazy("Apuração no Simples (ME ou EPP)"),
        required=False,
        choices=(
            ("", gettext_lazy("Não se aplica")),
            ("1", gettext_lazy("Tributos federais e ISS pelo Simples")),
            ("2", gettext_lazy("Federais pelo Simples, ISS fora dele")),
            ("3", gettext_lazy("Federais e ISS fora do Simples")),
        ),
    )
    simples_rate = forms.DecimalField(
        label=gettext_lazy("Alíquota do Simples (%)"),
        required=False,
        min_value=Decimal("0.01"),
        max_value=Decimal("99.99"),
        decimal_places=2,
        help_text=gettext_lazy("Obrigatória para ME ou EPP: sai na nota como o percentual de tributos."),
    )
    special_regime = forms.ChoiceField(
        label=gettext_lazy("Regime especial"),
        choices=(("0", gettext_lazy("Nenhum")), ("6", gettext_lazy("Sociedade de profissionais"))),
    )
    service_code = _code(
        gettext_lazy("Código de tributação nacional"),
        6,
        help_text=gettext_lazy("040101 medicina, 040303 clínicas, 041201 odontologia, 041601 psicologia."),
    )
    municipal_service_code = _code(gettext_lazy("Código de tributação municipal"), 3, required=False)
    nbs = _code(gettext_lazy("Código NBS"), 9, required=False, help_text=gettext_lazy("123012200 para medicina."))
    iss_rate = forms.DecimalField(
        label=gettext_lazy("Alíquota do ISS (%)"),
        required=False,
        min_value=Decimal("0.01"),
        max_value=Decimal("5.00"),
        decimal_places=2,
        help_text=gettext_lazy("Só quando o município não a calcula pelo convênio: confira com a contabilidade."),
    )
    ibs_cst = _code(gettext_lazy("CST do IBS e da CBS"), 3, help_text=gettext_lazy("Vale a partir de 01/10/2026."))
    ibs_class = _code(gettext_lazy("Classificação tributária do IBS e da CBS"), 6)
    operation_code = _code(
        gettext_lazy("Indicador da operação (cIndOp)"),
        6,
        help_text=gettext_lazy("030101 para o atendimento presencial no consultório."),
    )
    series = forms.CharField(
        label=gettext_lazy("Série da DPS"), max_length=5, widget=forms.TextInput(attrs={"inputmode": "numeric"})
    )
    certificate = forms.ChoiceField(label=gettext_lazy("Certificado A1 da clínica"), required=False)
    default_description = forms.CharField(
        label=gettext_lazy("Discriminação padrão do serviço"),
        required=False,
        max_length=500,
        help_text=gettext_lazy("Vazia, vale a descrição dos itens da conta."),
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )
    starts_on = forms.DateField(
        label=gettext_lazy("Pagamentos a partir de"), widget=forms.DateInput(attrs={"type": "date"})
    )

    def __init__(self, *args: Any, certificates: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["certificate"].choices = [("", gettext_lazy("Nenhum"))] + [
            (str(item.sysid), item.alias or item.subject_name) for item in certificates
        ]


class ReplaceForm(forms.Form):
    """The replacement of an issued NFS-e (#204): the corrected payer and description, and the motive."""

    reason = forms.ChoiceField(label=gettext_lazy("Motivo da substituição"), choices=Invoice.ReplaceReason.choices)
    reason_text = forms.CharField(
        label=gettext_lazy("Descrição do motivo"),
        required=False,
        max_length=255,
        help_text=gettext_lazy("Obrigatória em Outros: de 15 a 255 caracteres. Sai na nota nova."),
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )
    payer_document = forms.CharField(
        label=gettext_lazy("CPF ou CNPJ do tomador"),
        required=False,
        max_length=18,
        help_text=gettext_lazy("Em branco, a nota nova sai sem tomador."),
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "off"}),
    )
    payer_name = forms.CharField(
        label=gettext_lazy("Nome do tomador"),
        required=False,
        max_length=300,
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )
    description = forms.CharField(
        label=gettext_lazy("Discriminação do serviço"),
        max_length=2000,
        widget=forms.Textarea(attrs={"rows": 3}),
    )

    def clean(self) -> dict[str, Any]:
        values = super().clean()
        if values.get("reason") == Invoice.ReplaceReason.OTHER and len((values.get("reason_text") or "").strip()) < 15:
            self.add_error("reason_text", gettext_lazy("Descreva o motivo com pelo menos 15 caracteres."))
        return values


def hundredths(value: Decimal | None) -> int | None:
    """A percentage from the form (2.5) as the service's hundredths of a percent (250)."""
    return int((value * 100).to_integral_value()) if value is not None else None

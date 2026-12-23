"""Forms of the Receita Saúde pages; the service validates again and has the last word."""

from __future__ import annotations

from typing import Any

from django import forms
from django.utils.translation import gettext_lazy

from .models import IssuerSettings
from .services import OCCUPATIONS, REGISTRATION_LENGTH


class SetupForm(forms.Form):
    writer_groups = forms.MultipleChoiceField(
        label=gettext_lazy("Quem confere os pagamentos e registra a emissão"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text=gettext_lazy("Cada profissional vê só os próprios recibos; quem lê um caixa vê os desse caixa."),
    )

    def __init__(self, *args: Any, groups: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["writer_groups"].choices = [(str(group.sysid), group.name) for group in groups]


class IssuanceForm(forms.Form):
    """The number the official app gave to a receipt (#80)."""

    protocol = forms.CharField(
        label=gettext_lazy("Número do recibo"),
        max_length=80,
        help_text=gettext_lazy("Está no recibo emitido, no app ou no Carnê-Leão Web."),
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )


class BatchForm(forms.Form):
    """The batch file for the Carnê-Leão Web: one professional and one year (ADR 2)."""

    professional = forms.ChoiceField(label=gettext_lazy("Profissional"))
    year = forms.IntegerField(label=gettext_lazy("Ano dos pagamentos"), min_value=2024, max_value=2100)

    sections = ((gettext_lazy("Lote para o Carnê-Leão Web"), (("professional", 8), ("year", 4))),)

    def __init__(self, *args: Any, professionals: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["professional"].choices = [(str(item.sysid), item.display_name) for item in professionals]


class ReturnForm(forms.Form):
    """The list of receipts the Carnê-Leão Web downloads after the import (#266): read, never kept."""

    file = forms.FileField(
        label=gettext_lazy("Lista de recibos gerados"),
        help_text=gettext_lazy(
            "O CSV que o Carnê-Leão Web baixa no fim da importação. Também está em Escrituração, Histórico da Escrituração."
        ),
        widget=forms.ClearableFileInput(attrs={"accept": ".csv,.txt,text/csv,text/plain"}),
    )


class IssuerForm(forms.Form):
    sections = (
        (gettext_lazy("Emissão"), ("enabled", "mode", ("starts_on", 4))),
        (gettext_lazy("Carnê-Leão Web"), (("occupation", 6), ("registration", 6), "default_description")),
    )
    enabled = forms.BooleanField(label=gettext_lazy("Emitir o recibo do Receita Saúde"), required=False)
    mode = forms.ChoiceField(
        label=gettext_lazy("Modo"),
        choices=IssuerSettings.Mode.choices,
        widget=forms.RadioSelect,
        help_text=gettext_lazy("Com revisão, cada recibo espera a aprovação antes de entrar no lote."),
    )
    starts_on = forms.DateField(
        label=gettext_lazy("Pagamentos a partir de"), widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
    )
    occupation = forms.ChoiceField(label=gettext_lazy("Ocupação no Carnê-Leão"), choices=sorted(OCCUPATIONS.items()))
    registration = forms.CharField(
        label=gettext_lazy("Registro profissional"),
        required=False,
        max_length=REGISTRATION_LENGTH,
        help_text=gettext_lazy("Só para quem tem mais de um registro ativo. Escreva como está no Carnê-Leão Web."),
        widget=forms.TextInput(attrs={"autocomplete": "off", "spellcheck": "false"}),
    )
    default_description = forms.CharField(
        label=gettext_lazy("Descrição padrão do serviço"),
        required=False,
        max_length=200,
        help_text=gettext_lazy("Vazia: a descrição dos itens da conta."),
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )

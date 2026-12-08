"""Forms of the Receita Saúde pages; the service validates again and has the last word."""

from __future__ import annotations

from typing import Any

from django import forms
from django.utils.translation import gettext_lazy

from .models import IssuerSettings
from .services import OCCUPATIONS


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


class IssuerForm(forms.Form):
    enabled = forms.BooleanField(label=gettext_lazy("Emitir o recibo do Receita Saúde"), required=False)
    mode = forms.ChoiceField(
        label=gettext_lazy("Modo"),
        choices=IssuerSettings.Mode.choices,
        widget=forms.RadioSelect,
        help_text=gettext_lazy("Com revisão, cada recibo espera a aprovação antes de entrar no lote."),
    )
    starts_on = forms.DateField(
        label=gettext_lazy("Pagamentos a partir de"), widget=forms.DateInput(attrs={"type": "date"})
    )
    occupation = forms.ChoiceField(label=gettext_lazy("Ocupação no Carnê-Leão"), choices=sorted(OCCUPATIONS.items()))
    default_description = forms.CharField(
        label=gettext_lazy("Descrição padrão do serviço"),
        required=False,
        max_length=200,
        help_text=gettext_lazy("Vazia, vale a descrição dos itens da conta."),
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )

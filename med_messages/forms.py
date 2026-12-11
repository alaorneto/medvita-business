"""Forms of the Messages pages; the service validates again and has the last word."""

from __future__ import annotations

from typing import Any

from django import forms
from django.utils.translation import gettext_lazy


class SetupForm(forms.Form):
    reader_groups = forms.MultipleChoiceField(
        label=gettext_lazy("Quem vê as mensagens enviadas aos pacientes"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text=gettext_lazy("O histórico mostra o tipo, o canal e a situação de cada mensagem, nunca o contato."),
    )

    def __init__(self, *args: Any, groups: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["reader_groups"].choices = [(str(group.sysid), group.name) for group in groups]

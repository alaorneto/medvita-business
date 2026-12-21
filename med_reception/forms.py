"""Forms of the Recepção app's pages; the rules are the service's, the forms only shape the input."""

from __future__ import annotations

from typing import Any

from django import forms
from django.utils.translation import gettext_lazy

from .models import Device


def _choices(rows: Any, attribute: str = "name") -> list[tuple[str, str]]:
    return [(str(row.sysid), getattr(row, attribute)) for row in rows]


class SetupForm(forms.Form):
    writer_groups = forms.MultipleChoiceField(
        label=gettext_lazy("Quem chama os pacientes no painel"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )
    reader_groups = forms.MultipleChoiceField(
        label=gettext_lazy("Quem só acompanha as chamadas"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )

    def __init__(self, *args: Any, groups: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["writer_groups"].choices = _choices(groups)
        self.fields["reader_groups"].choices = _choices(groups)


class DeviceForm(forms.Form):
    kind = forms.ChoiceField(label=gettext_lazy("Tipo"), choices=Device.Kind.choices)
    name = forms.CharField(
        label=gettext_lazy("Nome"),
        max_length=80,
        help_text=gettext_lazy("Por exemplo: TV da sala de espera, totem da entrada."),
    )
    room = forms.ChoiceField(
        label=gettext_lazy("Sala do painel"),
        required=False,
        help_text=gettext_lazy("Só para o painel; sem sala, ele mostra as chamadas de todas."),
    )

    def __init__(self, *args: Any, rooms: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["room"].choices = [("", gettext_lazy("Todas as salas")), *_choices(rooms)]

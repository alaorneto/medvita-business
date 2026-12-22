"""Forms of the portal's pages; the service validates again and has the last word."""

from __future__ import annotations

from typing import Any

from django import forms
from django.utils.translation import gettext_lazy


class SetupForm(forms.Form):
    writer_groups = forms.MultipleChoiceField(
        label=gettext_lazy("Quem convida pacientes e revoga o acesso ao portal"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text=gettext_lazy("Só convida quem também altera o cadastro do paciente."),
    )
    reader_groups = forms.MultipleChoiceField(
        label=gettext_lazy("Quem só vê se o paciente tem acesso ao portal"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )

    def __init__(self, *args: Any, groups: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        choices = [(str(group.sysid), group.name) for group in groups]
        self.fields["writer_groups"].choices = choices
        self.fields["reader_groups"].choices = choices


class TermForm(forms.Form):
    """A term of the portal (#132): the purpose (only when new), the title and the text the patient reads."""

    purpose = forms.ChoiceField(
        label=gettext_lazy("Finalidade do consentimento"),
        help_text=gettext_lazy("O aceite no portal registra o consentimento desta finalidade no cadastro do paciente."),
    )
    title = forms.CharField(label=gettext_lazy("Título"), max_length=160)
    body = forms.CharField(
        label=gettext_lazy("Texto do termo"),
        max_length=20000,
        widget=forms.Textarea(attrs={"rows": 14}),
        help_text=gettext_lazy("Mudar o texto cria uma versão nova, e o portal pede o aceite de novo a cada paciente."),
    )

    def __init__(self, *args: Any, purposes: Any = (), editing: bool = False, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if editing:
            del self.fields["purpose"]
        else:
            self.fields["purpose"].choices = [("", "—")] + [(item.code, item.label) for item in purposes]


class SignupForm(forms.Form):
    """The self signup to the portal (#192): what only the patient knows, besides the verified email."""

    birth_date = forms.DateField(
        label=gettext_lazy("Data de nascimento"),
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
        help_text=gettext_lazy("A mesma do seu cadastro na clínica."),
    )

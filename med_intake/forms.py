"""Forms of the Pré-consulta pages; the service validates again and has the last word."""

from __future__ import annotations

from typing import Any

from django import forms
from django.utils.translation import gettext_lazy

from skeleton.web.form_widgets import show_when

from . import definition as spec


class SetupForm(forms.Form):
    reader_groups = forms.MultipleChoiceField(
        label=gettext_lazy("Quem vê os formulários"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text=gettext_lazy(
            "Para enviar a pré-consulta ao paciente. Só a administração da clínica cria e muda os formulários."
        ),
    )

    def __init__(self, *args: Any, groups: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["reader_groups"].choices = [(str(group.sysid), group.name) for group in groups]


class FormForm(forms.Form):
    name = forms.CharField(
        label=gettext_lazy("Nome"),
        max_length=120,
        widget=forms.TextInput(attrs={"autocomplete": "off", "placeholder": gettext_lazy("Primeira consulta")}),
        help_text=gettext_lazy("Só a clínica vê o nome. O paciente vê o título de cada seção."),
    )
    description = forms.CharField(
        label=gettext_lazy("Descrição"),
        max_length=300,
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text=gettext_lazy("Para que serve o formulário. Até 300 caracteres."),
    )


class SectionForm(forms.Form):
    title = forms.CharField(
        label=gettext_lazy("Título da seção"),
        max_length=120,
        widget=forms.TextInput(attrs={"autocomplete": "off", "placeholder": gettext_lazy("Hábitos")}),
        help_text=gettext_lazy("O paciente vê o título acima das perguntas da seção."),
    )


class BlockForm(forms.Form):
    block = forms.ChoiceField(label=gettext_lazy("Bloco pronto"), widget=forms.RadioSelect)

    def __init__(self, *args: Any, missing: tuple[str, ...] = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        descriptions = {
            "contact": gettext_lazy("Celular, e-mail e endereço, conferidos pela recepção antes de ir ao cadastro."),
            "coverage": gettext_lazy("Convênio, plano e carteirinha, conferidos pela recepção."),
            "allergies": gettext_lazy("Substância e reação, aceitas uma a uma pelo profissional no prontuário."),
            "medications": gettext_lazy("Nome, dose e frequência, aceitos um a um pelo profissional no prontuário."),
        }
        self.fields["block"].choices = [
            (code, f"{spec.BLOCKS[code][0]}: {descriptions[code]}") for code in spec.BLOCKS if code in missing
        ]


class QuestionForm(forms.Form):
    label = forms.CharField(
        label=gettext_lazy("Pergunta"),
        max_length=200,
        widget=forms.TextInput(
            attrs={"autocomplete": "off", "placeholder": gettext_lazy("Você tem alguma doença crônica?")}
        ),
        help_text=gettext_lazy("Como o paciente vai ler. Até 200 caracteres."),
    )
    type = forms.ChoiceField(label=gettext_lazy("Tipo de resposta"), choices=list(spec.TYPES.items()))
    required = forms.BooleanField(label=gettext_lazy("Resposta obrigatória"), required=False)
    help = forms.CharField(
        label=gettext_lazy("Ajuda"),
        max_length=300,
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text=gettext_lazy("Um exemplo ou uma explicação, abaixo da pergunta. Até 300 caracteres."),
    )
    unit = show_when(
        forms.CharField(
            label=gettext_lazy("Unidade"),
            max_length=20,
            required=False,
            widget=forms.TextInput(attrs={"autocomplete": "off", "placeholder": "kg"}),
            help_text=gettext_lazy("Só no número."),
        ),
        "type",
        "number",
    )
    min_value = show_when(
        forms.IntegerField(
            label=gettext_lazy("Mínimo"),
            required=False,
            min_value=-100000,
            max_value=100000,
            help_text=gettext_lazy("Só no número."),
        ),
        "type",
        "number",
    )
    max_value = show_when(
        forms.IntegerField(
            label=gettext_lazy("Máximo"),
            required=False,
            min_value=-100000,
            max_value=100000,
            help_text=gettext_lazy("Só no número."),
        ),
        "type",
        "number",
    )
    choices = show_when(
        forms.CharField(
            label=gettext_lazy("Opções"),
            required=False,
            widget=forms.Textarea(attrs={"rows": 4}),
            help_text=gettext_lazy("Só na escolha única ou múltipla: de 2 a 20, uma por linha."),
        ),
        "type",
        *spec.CHOICE_TYPES,
    )
    condition = forms.ChoiceField(
        label=gettext_lazy("Quando mostrar"),
        required=False,
        help_text=gettext_lazy(
            "Só respostas de perguntas anteriores de sim ou não ou de escolha, que não dependem de outra."
        ),
    )

    sections = (
        (None, ("label", ("type", 6), ("required", 6), "help")),
        (gettext_lazy("Número"), (("unit", 4), ("min_value", 4), ("max_value", 4)), {"show_when": "type=number"}),
        (gettext_lazy("Opções"), ("choices",), {"show_when": "type=single_choice|multiple_choice"}),
        (gettext_lazy("Exibição"), ("condition",)),
    )

    def __init__(self, *args: Any, conditions: list[tuple[str, str, str]] = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["condition"].choices = [("", gettext_lazy("Sempre"))] + [
            (f"{key}={value}", text) for key, value, text in conditions
        ]
        # Not "(opcional)": the options are required whenever their group shows, and "Sempre" is a choice.
        self.fields["choices"].marked_required = True
        self.fields["condition"].marked_required = True

    def question_values(self) -> dict[str, Any]:
        values = self.cleaned_data
        target, _, answer = (values.get("condition") or "").partition("=")
        return {
            "type": values["type"],
            "label": values["label"],
            "help": values.get("help") or "",
            "required": bool(values.get("required")),
            "unit": values.get("unit") or "",
            "min_value": values.get("min_value"),
            "max_value": values.get("max_value"),
            "choices": tuple(line.strip() for line in (values.get("choices") or "").splitlines() if line.strip()),
            "condition_question": target,
            "condition_value": answer,
        }


class TypeLinkForm(forms.Form):
    appointment_type = forms.ChoiceField(label=gettext_lazy("Tipo de consulta"))
    form = forms.ChoiceField(label=gettext_lazy("Formulário"))
    days_before = forms.IntegerField(
        label=gettext_lazy("Dias antes"),
        min_value=1,
        max_value=30,
        initial=2,
        widget=forms.NumberInput(attrs={"inputmode": "numeric"}),
        help_text=gettext_lazy("De 1 a 30 dias antes da consulta."),
    )

    def __init__(self, *args: Any, kinds: Any = (), forms_: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["appointment_type"].choices = [(str(kind.sysid), kind.name) for kind in kinds]
        self.fields["form"].choices = [(str(form.sysid), form.name) for form in forms_]


class TypeLinkEditForm(forms.Form):
    form = forms.ChoiceField(label=gettext_lazy("Formulário"))
    days_before = forms.IntegerField(
        label=gettext_lazy("Dias antes"),
        min_value=1,
        max_value=30,
        widget=forms.NumberInput(attrs={"inputmode": "numeric"}),
        help_text=gettext_lazy("De 1 a 30 dias antes da consulta."),
    )
    is_active = forms.BooleanField(label=gettext_lazy("Envio ligado"), required=False)

    def __init__(self, *args: Any, forms_: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["form"].choices = [(str(form.sysid), form.name) for form in forms_]


class SendForm(forms.Form):
    """The form to send for an appointment: buttons up to five forms, a list beyond."""

    form = forms.ChoiceField(label=gettext_lazy("Formulário"))

    def __init__(self, *args: Any, choices: list[tuple[str, str]] = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["form"].choices = list(choices)
        if len(choices) <= 5:
            self.fields["form"].widget = forms.RadioSelect(choices=list(choices))
        if len(choices) == 1:
            self.initial.setdefault("form", choices[0][0])

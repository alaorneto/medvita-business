"""The patient portal: the patient enters the clinic's portal by invitation and sees only what is theirs."""

from __future__ import annotations

from django.apps import AppConfig


class MedPortalConfig(AppConfig):
    name = __package__
    label = "med_portal"
    verbose_name = "Portal do paciente"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        from pathlib import Path

        from django.utils.translation import gettext_lazy

        from skeleton.system.app_registry import AppManifest, register_app
        from skeleton.system.registry import TableSpec, register

        from .integration import register_all
        from .models import Portal, PortalLink, PortalTerm, PortalTermAcceptance, PortalTermVersion

        register_app(AppManifest.from_json(Path(self.path) / "manifest.json", app_config=self))
        register(
            TableSpec(
                model=Portal,
                description=gettext_lazy("O portal do paciente da organização."),
                label=gettext_lazy("Portal do paciente"),
                read_fields=("name", "owner", "visibility"),
                write_fields=(),
                expose_api=True,
            )
        )
        register(
            TableSpec(
                model=PortalLink,
                description=gettext_lazy(
                    "As ligações entre uma pessoa do portal e um paciente, do convite à revogação, sem e-mail."
                ),
                read_fields=(
                    "portal",
                    "patient",
                    "recipient",
                    "guardian_id",
                    "status",
                    "invited_until",
                    "accepted_at",
                    "revoked_at",
                ),
                access_parent="portal",
            )
        )
        register(
            TableSpec(
                model=PortalTerm,
                description=gettext_lazy("Os termos que o portal pede ao paciente para aceitar, um por finalidade."),
                read_fields=("portal", "purpose", "title", "current_version", "is_active"),
                access_parent="portal",
            )
        )
        register(
            TableSpec(
                model=PortalTermVersion,
                description=gettext_lazy("As versões do texto de cada termo, que nunca mudam."),
                read_fields=("term", "number", "title", "digest"),
                access_parent="term",
            )
        )
        register(
            TableSpec(
                model=PortalTermAcceptance,
                description=gettext_lazy(
                    "A evidência de cada aceite no portal: a versão, o paciente, o acesso e a hora, sem e-mail."
                ),
                read_fields=("version", "patient", "access_id", "digest", "accepted_at", "consent_id"),
                access_parent="version",
            )
        )
        register_all()

"""Roda os checks do Django e do núcleo como `django check --fail-level WARNING`, menos o W063.

    python tools/system_checks.py

As apps do Medvita Core declaram a suíte no manifesto (`"suite": "io.medvita.core"`), e o núcleo
só conhece uma suíte instalada pelo inventário da instalação (pacote `.sksuite`). As apps
carregadas por `SKELETON_DEV_APPS` (desenvolvimento, testes e CI) nunca têm esse inventário, então
o `skeleton.W063` ("a app pertence à suíte, que não está instalada") aparece em todo ambiente que
não é uma instalação. Este script mostra tudo o que o `django check` mostra e falha em qualquer
aviso ou erro, exceto esse código. Entre eles está o W019, que reprova import de módulo de outra
app fora do `service_api`.

Precisa das mesmas variáveis do `django check` (`tools/devenv.py`).
"""

from __future__ import annotations

import sys

# Só o aviso de suíte não instalada; qualquer outro W ou E continua reprovando.
TOLERATED = frozenset({"skeleton.W063"})


def main() -> int:
    import django
    from django.core import checks

    django.setup()
    messages = [message for message in checks.run_checks() if not message.is_silenced()]
    failing = [message for message in messages if message.level >= checks.WARNING and message.id not in TOLERATED]
    for message in messages:
        print(f"{message} (tolerado)" if message.id in TOLERATED else message)
    print(f"{len(messages)} mensagem(ns), {len(failing)} reprovando.")
    return 1 if failing else 0


if __name__ == "__main__":
    sys.exit(main())

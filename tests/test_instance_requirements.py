"""Each app says in its manifest what it needs from the instance (``runtime.requirements``, skeleton#1546).

The deployment agent checks it before an installation, an update or a removal starts, so what the code
uses and the manifest leaves out would only be found out halfway. No database: the source is read.
"""

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MEMBERS = json.loads((ROOT / "suite.json").read_text(encoding="utf-8"))["members"]["required"]
APPS = {
    manifest["app_id"]: (path.parent, manifest["runtime"])
    for path in sorted(ROOT.glob("med_*/manifest.json"))
    for manifest in [json.loads(path.read_text(encoding="utf-8"))]
}
KEYRING = "APP_SECRET_ENCRYPTION_KEYS"


def declared(runtime, kind):
    return {entry[kind] for entry in runtime.get("requirements", ()) if kind in entry}


def uses(root, pattern):
    return any(
        re.search(pattern, path.read_text(encoding="utf-8"))
        for path in root.rglob("*.py")
        if not {"tests", "migrations"} & set(path.relative_to(root).parts)
    )


def test_every_member_of_the_suite_is_read():
    assert set(APPS) == {member if isinstance(member, str) else member["app_id"] for member in MEMBERS}


@pytest.mark.parametrize("app_id", sorted(APPS))
def test_the_manifest_declares_what_the_code_uses(app_id):
    root, runtime = APPS[app_id]
    encrypts = uses(root, r"\bAppSecretField\(") or runtime.get("secret_fields") or runtime.get("inbound_webhooks")
    assert (KEYRING in declared(runtime, "setting")) == bool(encrypts)
    assert ("EMAIL_URL" in declared(runtime, "setting")) == uses(root, r"\bMailService\b")
    instance = {field["name"] for field in runtime.get("secret_fields", ()) if field.get("scope") == "instance"}
    assert declared(runtime, "secret") == instance


@pytest.mark.parametrize("app_id", sorted(APPS))
def test_only_the_keyring_may_stop_an_operation(app_id):
    """A required one also blocks the update of every other app: what an app works without is recommended."""
    _root, runtime = APPS[app_id]
    for entry in runtime.get("requirements", ()):
        assert entry["reason"].endswith("."), entry
        if entry.get("setting") not in (None, KEYRING):
            assert entry["level"] == "recommended", entry

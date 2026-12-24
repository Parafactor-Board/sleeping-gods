"""Keys and addresses of the external services, from the launcher's shared store.

They are entered once, in the launcher's Services window, for every game (plugin.json "services"). This plugin
only reads them: no key in its settings, a command line or the export archive.
"""

import json
import os

from library import ROOT, text

STORE = ROOT / "userdata" / "services.json"
WHERE = text("az indító Szolgáltatások… ablakában", "in the launcher's Services… window")


def value(service, field, default=""):
    """A missing or unreadable entry is simply not set: the caller decides whether it can work without it."""
    try:
        found = json.loads(STORE.read_text(encoding="utf-8"))[service][field]
    except (OSError, ValueError, LookupError, TypeError):
        return default
    return found.strip() or default if isinstance(found, str) else default


def load(service="openai"):
    """The key as it goes into a request header, so a value that cannot be one counts as none."""
    key = value(service, "key")
    if not key and service == "openai":
        key = os.environ.get("OPENAI_API_KEY", "").strip()
    return key if key.isascii() and key.isprintable() and " " not in key else ""

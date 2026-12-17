"""Loading and fingerprinting of the versioned rule set."""
import hashlib
import json
import os
from pathlib import Path

import yaml

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "config" / "rules.yaml"


def load_rules(path: str | Path | None = None) -> dict:
    path = Path(path or os.getenv("ZIMRECON_RULES") or DEFAULT_PATH)
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def rules_hash(rules: dict) -> str:
    return hashlib.sha256(json.dumps(rules, sort_keys=True).encode()).hexdigest()

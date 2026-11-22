"""Credential store: ~/.config/huesync/config.json (mode 0600)."""

from __future__ import annotations

import json
import os
from pathlib import Path

PATH = Path(
    os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")
) / "huesync" / "config.json"


def load() -> dict:
    try:
        return json.loads(PATH.read_text())
    except (OSError, ValueError):
        return {}


def save(cfg: dict) -> None:
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=2))
    os.chmod(tmp, 0o600)
    tmp.replace(PATH)


def set_device(kind: str, **fields) -> dict:
    cfg = load()
    cfg.setdefault(kind, {}).update(fields)
    save(cfg)
    return cfg

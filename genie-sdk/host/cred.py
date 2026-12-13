'genie.host.cred — the cloud credential store (``~/.genie/credentials.json``, 0600).'
from __future__ import annotations

import json
import os

from genie import paths

__all__ = ["save_token", "load_token", "clear", "DEFAULT_PATH",
           "save_model", "load_model", "load_model_file", "MODEL_PATH"]

DEFAULT_PATH = paths.cred()            # 唯一主人 = genie/paths.py（GENIE_HOME）
MODEL_PATH = paths.model()

def _write_store(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.chmod(path, 0o600)

def save_token(token: str, *, path: str | None = None) -> None:
    'login entry point: store the cloud token.'
    _write_store(path or DEFAULT_PATH, {"token": token})

def load_token(*, path: str | None = None) -> str | None:
    return paths.read_json(path or DEFAULT_PATH, {}).get("token")

def clear(*, path: str | None = None) -> None:
    'logout entry point: withdraw the store (delete the file; the token value never lands in a second place).'
    p = path or DEFAULT_PATH
    if os.path.exists(p):
        os.remove(p)

#: Environment overrides for the model config (dev / tests / CI; a value here
#: wins over the file, like every other Genie knob).
MODEL_ENV = {"base_url": "GENIE_MODEL_BASE_URL", "api_key": "GENIE_MODEL_KEY",
             "model": "GENIE_MODEL_NAME"}

def save_model(cfg: dict, *, path: str | None = None) -> None:
    'Write the model config (base_url / api_key / model) — 0600, same single writer.'
    _write_store(path or MODEL_PATH, {k: str(v) for k, v in cfg.items() if v})

def load_model_file(*, path: str | None = None) -> dict:
    'The file as written — no environment overlay.'
    data = paths.read_json(path or MODEL_PATH, {})
    return {k: v for k, v in data.items() if isinstance(v, str)}

def load_model(*, path: str | None = None) -> dict:
    'What the brain uses: the file, then the environment wins per field (see ``MODEL_ENV``).'
    cfg = dict(load_model_file(path=path))
    for key, env in MODEL_ENV.items():
        if os.environ.get(env):
            cfg[key] = os.environ[env]
    return cfg

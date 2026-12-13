'genie.agent.runner — ``genie agent``: run one turn of a conversation (Q144).'
from __future__ import annotations

from pathlib import Path

from ..paths import read_json
from . import run_code
from .chat import run_turn
from .history import History
from .model import ChatModel, ModelConfig, ModelError

__all__ = ["StudioSession", "main"]

class StudioSession:
    "The turn's ``exec`` facade over the **live** Studio session."
    def exec(self, code: str) -> dict:
        return run_code(code)

def _clear_run_json(home: Path) -> None:
    (Path(home) / "run.json").unlink(missing_ok=True)

def _preset(home: Path) -> str | None:
    meta = read_json(home / "meta.json", {})
    return meta.get("preset") if isinstance(meta, dict) else None

#: how a turn can end with nothing to print but one line (exit 0)
_SETTLED = {"idle": "genie agent: nothing to answer — this conversation has no new message",
            "stopped": "genie agent: stopped"}

def main(case: str, *, session: str, model_cfg: dict) -> int:
    'Entry for the ``genie agent`` verb.'
    home = Path(case) / "agent" / "sessions" / str(session)
    try:
        cfg = ModelConfig.from_dict(model_cfg)
    except ModelError as e:
        print(f"genie agent: {e}")
        _clear_run_json(home)
        return 2
    try:
        out = run_turn(home, StudioSession(),
                       ChatModel(cfg, history=History(home / "model.jsonl"),
                                 case_dir=case, preset=_preset(home)),
                       read_root=case)
    finally:
        _clear_run_json(home)
    if out["status"] == "reply":
        print()
        print(out["text"])
        return 0
    if out["status"] in _SETTLED:
        print(_SETTLED[out["status"]])
        return 0
    print(f"genie agent: {out.get('error') or out['status']}")
    return 1

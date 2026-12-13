'genie.worker.main — process shell: stdin JSON line loop → dispatch; ev emission.'
from __future__ import annotations

import json
import os
import sys

from genie import ipc
from genie.core.model import Model

from .exec import ExecContext

__all__ = ["main", "ENV_GW_BASE_URL", "ENV_WORKER_TOKEN", "ENV_DOC_PATH"]

#: spawn env names (reader side; the session write side has same-named
#: constants; env is not a pipe word and never enters ipc)
ENV_GW_BASE_URL = "GENIE_GW_BASE_URL"
ENV_WORKER_TOKEN = "GENIE_WORKER_TOKEN"
ENV_DOC_PATH = "GENIE_DOC_PATH"

def _stdout_emit(msg: dict, _w=None) -> None:
    w = _w if _w is not None else sys.stdout
    w.write(json.dumps(msg, ensure_ascii=False) + "\n")
    w.flush()

def main(read_lines=None, emit=None, env=None) -> None:
    'Line loop: one op per line (exec is the only write channel) → dispatch.'
    read_lines = read_lines if read_lines is not None else sys.stdin
    real_stdout = sys.stdout                 # grab it before the first exec hijack
    if emit is None:
        def emit(msg, _w=real_stdout):
            _stdout_emit(msg, _w)
    env = os.environ if env is None else env

    doc_path = env.get(ENV_DOC_PATH)
    if doc_path and os.path.isfile(doc_path):
        # 不载入它，就也不把它当默认保存目标——绝不覆盖一份没打开过的旧档。
        # 用户显式 open 之后 doc_path 才会重新指过去。
        doc_path = None
    ctx = ExecContext(
        emit=emit,
        model=Model(),                     # 启动 = 空模型；载入只有 genie.open(path) 一条路
        gw_base_url=env.get(ENV_GW_BASE_URL),
        worker_token=env.get(ENV_WORKER_TOKEN),
        doc_path=doc_path,
    )
    emit(ipc.ready())
    emit(ipc.cfg(ctx.gui_snapshot(),           # initial emission right after ready
                 ctx.gui_snapshot_resolved()))

    for line in read_lines:                       # one JSON per line (guaranteed by the session)
        line = line.strip()
        if not line:
            continue
        op = json.loads(line)
        if op.get("op") == ipc.OP_EXEC:
            ctx.exec_op(op)

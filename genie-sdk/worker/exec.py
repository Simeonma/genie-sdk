"""genie.worker.exec — execution plane: namespaces / the genie composite / output capture.

- REPL: exec runs in place in the current namespace (a mid-way failure
  **keeps everything before it**);
- fresh (Run): rebuilds wholesale in a **shallow copy of the old
  namespace** against a **new empty model**; only on success is the
  namespace replaced wholesale + the model atomically swapped; on failure
  nothing moves, but commits and staging that already happened inside
  fresh are **not rolled back** (external side effects are not rolled
  back with the namespace);
- ``genie`` is re-injected on every exec (bound to run's action plane — this
  module only builds the binding; the action implementations live in
  run.py);
- stdout is the IPC channel: hijacked during exec (captured into out);
  ``echo=False`` turns off only the user's stdout — cfg is still
  emitted, and stderr still goes into the ring (red error lines);
- cfg emission: one version is always emitted after each
  exec completes (an unconditional snapshot regardless of success or
  failure — idempotent, naturally coalesced by the 300ms tick).
"""
from __future__ import annotations

import io
import sys

from genie import ipc
from genie.core.model import Model

from .run import bind
from .api import Surface


def _json_safe(obj):
    """Strict-JSON normalization for the GUI boundary: NaN / ±Infinity →
    None (recursively; dicts / lists / tuples). Polygon sub-polygon
    separators are ``(nan, nan)`` in the draft; a NaN literal in the
    /events payload makes the browser's JSON.parse reject the whole
    batch and the GUI goes blind — so the snapshot must never carry
    one."""
    import math
    if isinstance(obj, dict):
        return {k: _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    if isinstance(obj, float) and not math.isfinite(obj):
        return None
    return obj


class ExecContext:
    """The worker's execution-plane state: the live model, the namespace,
    and the action environment (emit / document path / gateway inputs).
    run's actions lazily build a net Client via ``client()``."""

    def __init__(self, emit, model=None, gw_base_url=None,
                 worker_token=None, doc_path=None):
        self.emit = emit
        self.model = model if model is not None else Model()
        self.gw_base_url = gw_base_url
        self.worker_token = worker_token
        self.doc_path = doc_path
        self.inflight: set = set()          # in-flight jobs of this genie (used by _cancel(None))
        self.analysis: dict = {}            # named recipes {name: {code, script}}
        self.sweeps: dict = {}              # named sweep definitions {name: {parameters, mode, n_gpu, on_failure}}
        self.structures: dict = {}          # Q12 named structures {name: {script, inputs}}
        self.structure_status: dict = {}    # Q12 last build outcome {name: {ok, error, products}}
        self.structure_log: dict = {}       # Q12 build log lines {name: [line, ...]}
        self.ns: dict = {}
        self._active_ns: "dict | None" = None   # the ns currently being exec'd (fresh = a local copy)
        self._reinject_genie()

    # -- genie / net ---------------------------------------------------

    def _reinject_genie(self) -> None:
        self.ns["genie"] = bind(self.model, self)

    def current_ns(self) -> dict:
        """The namespace currently being exec'd (fresh = a local copy;
        normally self.ns). The post execution plane takes its shallow
        copy here — recipes must resolve to the functions just defined in
        this exec segment."""
        return self._active_ns if self._active_ns is not None else self.ns

    def client(self):
        """net Client (zero-credentials discipline: base_url / token passed in explicitly)."""
        from genie.net import Client
        return Client(self.gw_base_url, worker_token=self.worker_token)

    def gui_snapshot(self) -> dict:
        """The cfg event's model snapshot: the **document shape** with
        effective values — ``{model, solvers: [{id,name,kind,config}]}`` —
        plus ``analysis`` (Q11 recipes; the inspector edits the source text
        in place).

        One solver config path: every solver (fdtd included) lives under
        ``solvers[]``; there is no flattened fdtd copy and no payload
        wrapper. The form reads ``solvers[<kind>].config``. Defaults are
        applied by ``Model.to_view``; the document stays sparse.
        """
        snap = self.model.to_view()
        snap["analysis"] = [
            {"name": n,
             "script": (rec or {}).get("script") or "",
             "params": self._analysis_params(n, rec),
             "inputs": dict((rec or {}).get("inputs") or {})}
            for n, rec in getattr(self, "analysis", {}).items()]
        snap["structures"] = [
            {"name": n, "script": (rec or {}).get("script") or "",
             "body": self._structure_body(n, rec),
             "params": self._structure_params(n, rec),
             "inputs": dict((rec or {}).get("inputs") or {}),
             "position": list((rec or {}).get("position")
                              or [0.0, 0.0, 0.0]),
             "enabled": (rec or {}).get("enabled"),
             "status": (getattr(self, "structure_status", {}) or {}).get(n),
             "log": list((getattr(self, "structure_log", {}) or {})
                         .get(n, []))}
            for n, rec in getattr(self, "structures", {}).items()]
        # Q12 结构库（随包脚本 + 清单）——GUI 新建菜单 / 将来画廊的数据源。
        from genie.core import structurelib as core_structurelib
        snap["structure_library"] = core_structurelib.describe_structure_library()
        # 扫参定义（Q10；L-37 GUI 读面）：具名定义住 sweeps.json，GUI 编辑
        # 只经 set('sweep.X', …) 一条写腿——读面随快照走（与 analysis 同款）。
        snap["sweeps"] = {n: {"parameters": {k: list(v) for k, v in
                                            (rec or {}).get("parameters", {}).items()},
                              "mode": (rec or {}).get("mode") or "product",
                              "on_failure": (rec or {}).get("on_failure") or "continue"}
                          for n, rec in getattr(self, "sweeps", {}).items()}
        # 文档状态（M6/L-41）：GUI 显示"当前文档 + 未保存 •"的唯一出口。
        # dirty 的唯一源 = run.Genie._dirty（与档里 state.digest 比对）；
        # 用当前 model 现绑一次再问，不吃 exec 段里的旧绑定。
        snap["doc"] = {"path": self.doc_path,
                       "dirty": bool(bind(self.model, self)._dirty())}
        # 库材的拟合账（L-30）：库名 / 窗口 / 旋钮 / 上次质量报告——与
        # `get(material)` 同一份白名单（api._LIB_META_KEYS）；meta["fits"]
        # 是 NKFit 对象，不进快照，曲线走 matfit 事件那一份。
        mat_meta = (getattr(self, "api_state", None) or {}).get("mat_meta") or {}
        if mat_meta:
            for m in (snap.get("model") or {}).get("materials") or []:
                mm = mat_meta.get((m or {}).get("name"))
                if mm:
                    m["meta"] = {k: mm[k] for k in Surface._LIB_META_KEYS
                                 if k in mm}
        return _json_safe(snap)

    @staticmethod
    def _structure_body(name, rec) -> str:
        """The function body (GUI edits this — no ``def`` header). Bad /
        missing script → ``""`` (the snapshot never raises)."""
        code = (rec or {}).get("script") or ""
        if not code:
            return ""
        try:
            from . import structure as structure_mod
            return structure_mod.parse_entry(code, name)["body"]
        except Exception:                    # noqa: BLE001 — snapshot is total
            return ""

    @staticmethod
    def _structure_params(name, rec) -> list:
        """The function's parameter names after ``genie`` (the GUI Inputs
        table's rows). Bad / missing script → ``[]``."""
        code = (rec or {}).get("script") or ""
        if not code:
            return []
        try:
            from . import structure as structure_mod
            return list(structure_mod.parse_entry(code, name)["params"])
        except Exception:                    # noqa: BLE001 — snapshot is total
            return []

    def _analysis_params(self, name, rec) -> list:
        """同 ``_structure_params``：分析函数签名 = Inputs 表行。"""
        code = (rec or {}).get("script") or ""
        if not code:
            return []
        try:
            from . import recipe as recipe_mod
            return list(recipe_mod.parse_entry(code, name,
                                               kind="analysis")["params"])
        except Exception:                    # noqa: BLE001 — snapshot is total
            return []

    def gui_snapshot_resolved(self):
        """Evaluated twin of :meth:`gui_snapshot` for rendering (3D / ribbon).

        Same view shape, every expression slot resolved by
        ``genie_protocol.resolve`` — the GUI never evaluates expressions
        (one evaluator only). ``None`` when any expression fails: a
        half-evaluated twin would be a second truth, so the display layer
        falls back to the document shape (errors surface at validate/run).
        """
        try:
            return _json_safe(self.model.to_view(resolved=True))
        except Exception:  # noqa: BLE001 — bad expression: no resolved twin
            return None

    # -- exec (the execution plane, the only write channel)------------------------------------

    def exec_op(self, op: dict) -> None:
        """One exec op: run → out line → cfg snapshot → done."""
        ok, err = self._run(op["code"], op.get("fresh", False),
                            op.get("echo", True))
        # unconditional cfg snapshot: emitted even on failure (the current live model)
        self.emit(ipc.cfg(self.gui_snapshot(), self.gui_snapshot_resolved()))
        self.emit(ipc.done(op["id"], ok, err))

    def _run(self, code: str, fresh: bool, echo: bool):
        """One piece of code: REPL in place / fresh rebuild in a shallow copy;
        stdout hijack; result (ok, err)."""
        ns = dict(self.ns) if fresh else self.ns
        model = Model() if fresh else self.model
        ns["genie"] = bind(model, self)     # genie is re-injected on every exec
        # fresh = **整份**重建：文档级账本（配方/扫参/结构组及其状态/日志）
        # 与 model 同步换血——否则脚本第二次 Run 在 add_* 上撞 already
        # exists（账本活着、模型却是空的）。失败连账本一起回滚：换血是
        # 原子的（2026-12-01，bench7 重跑实测）。
        stash = None
        if fresh:
            stash = (self.analysis, self.sweeps, self.structures,
                     self.structure_status, self.structure_log)
            self.analysis, self.sweeps, self.structures = {}, {}, {}
            self.structure_status, self.structure_log = {}, {}

        saved_out, saved_err = sys.stdout, sys.stderr
        buf_out, buf_err = io.StringIO(), io.StringIO()
        sys.stdout, sys.stderr = buf_out, buf_err
        self._active_ns = ns                 # the post plane takes the ns currently being exec'd
        try:
            exec(compile(code, "<genie>", "exec"), ns)
        except Exception as e:               # noqa: BLE001 — a user-code failure goes back as done
            # failure: neither namespace nor model moves (the fresh copy is simply discarded)
            if stash is not None:
                (self.analysis, self.sweeps, self.structures,
                 self.structure_status, self.structure_log) = stash
            return False, f"{type(e).__name__}: {e}"
        finally:
            sys.stdout, sys.stderr = saved_out, saved_err
            self._active_ns = None

        if fresh:                            # only on success: wholesale replace + atomic swap of the model
            self.ns = ns
            self.model = model
            self.api_state = None            # Q25 surface state follows the model
        self._reinject_genie()

        text = buf_out.getvalue()
        if echo and text:                    # echo=False: stdout captured, then discarded
            self.emit(ipc.out(text))
        errtext = buf_err.getvalue()
        if errtext:                          # stderr → red error lines (echo=False only turns off stdout)
            self.emit(ipc.out(errtext, kind=ipc.OUT_KIND_ERROR))
        return True, None

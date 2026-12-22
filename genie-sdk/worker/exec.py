'genie.worker.exec — execution plane: namespaces / the genie composite / output capture.'
from __future__ import annotations

import io
import os
import sys

from genie import ipc
from genie.core.model import Model

from .run import bind
from .api import Surface
from .recipe import parse_entry

def _json_safe(obj):
    import math
    if isinstance(obj, dict):
        return {k: _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    if isinstance(obj, float) and not math.isfinite(obj):
        return None
    return obj

class ExecContext:
    "The worker's execution-plane state: the live model, the namespace, and the action environment (emit / document path / gateway inputs). run's actions lazily …"
    def __init__(self, emit, model=None, gw_base_url=None,
                 worker_token=None, doc_path=None):
        self.emit = emit
        self.model = model if model is not None else Model()
        self.gw_base_url = gw_base_url
        self.worker_token = worker_token
        self.doc_path = doc_path
        self.analysis: dict = {}            # named recipes {name: {code, script}}
        self.sweeps: dict = {}              # named sweep definitions {name: {parameters, mode, n_gpu, on_failure}}
        self.structures: dict = {}
        self.structure_status: dict = {}
        self.structure_log: dict = {}
        self.ns: dict = {}
        self._active_ns: "dict | None" = None   # the ns currently being exec'd (fresh = a local copy)
        self._reinject_genie()

    # -- genie / net ---------------------------------------------------

    def _reinject_genie(self) -> None:
        (self._active_ns if self._active_ns is not None
         else self.ns)["genie"] = bind(self.model, self)

    def current_ns(self) -> dict:
        "The namespace currently being exec'd (fresh = a local copy; normally self.ns)."
        return self._active_ns if self._active_ns is not None else self.ns

    def client(self):
        'net Client (zero-credentials discipline: base_url / token passed in explicitly).'
        from genie.net import Client
        return Client(self.gw_base_url, worker_token=self.worker_token)

    def gui_snapshot(self) -> dict:
        "The cfg event's model snapshot: the **document shape** with effective values — ``{model, solvers: [{id,name,kind,config}]}`` — plus ``analysis`` (Q11 recipes …"
        snap = self.model.to_view()
        solvers = [s for s in snap["solvers"] if s["kind"] in ("mode", "rcwa")]
        if solvers:
            report = bind(self.model, self)._solver_report()
            owner = report.get("solver_id")
            count = (report.get("harmonics") or {}).get("count")
            for s in solvers:
                if owner is not None:
                    s["has_result"] = s["id"] == owner
                if s["kind"] == "rcwa" and s["id"] == owner and count is not None:
                    s["harmonics_count"] = count
        snap["analysis"] = [self._analysis_row(n, rec)
                            for n, rec in self.analysis.items()]
        snap["structures"] = [self._structure_row(n, rec)
                              for n, rec in self.structures.items()]
        from genie.core import structurelib as core_structurelib
        if self.sweeps:
            from genie.core.orchestration.expand import MAX_SWEEP_POINTS
            snap["sweep_point_limit"] = MAX_SWEEP_POINTS
        snap["structure_library"] = core_structurelib.describe_structure_library()
        snap["sweeps"] = {n: self._sweep_row(rec)
                          for n, rec in self.sweeps.items()}
        snap["doc"] = {"path": self.doc_path,
                       "dirty": bool(bind(self.model, self)._dirty())}
        mat_meta = (getattr(self, "api_state", None) or {}).get("mat_meta") or {}
        for m in (snap.get("model") or {}).get("materials") or []:
            mm = mat_meta.get((m or {}).get("name"))
            if mm:
                m["meta"] = Surface.material_snapshot(mm)
        return _json_safe(snap)

    def _analysis_row(self, name, rec) -> dict:
        rec = rec or {}
        return {"name": name,
                "script": rec.get("script") or "",
                "params": list(self._parsed(name, rec, "analysis")["params"]),
                "inputs": dict(rec.get("inputs") or {})}

    def _structure_row(self, name, rec) -> dict:
        rec = rec or {}
        parsed = self._parsed(name, rec)
        return {"name": name,
                "script": rec.get("script") or "",
                "body": parsed["body"],
                "params": list(parsed["params"]),
                "inputs": dict(rec.get("inputs") or {}),
                "position": list(rec.get("position") or [0.0, 0.0, 0.0]),
                "enabled": rec.get("enabled"),
                "status": (self.structure_status or {}).get(name),
                "log": list((self.structure_log or {}).get(name, []))}

    @staticmethod
    def _sweep_row(rec) -> dict:
        rec = rec or {}
        return {"parameters": {k: list(v)
                               for k, v in rec.get("parameters", {}).items()},
                "mode": rec.get("mode") or "product",
                "on_failure": rec.get("on_failure") or "continue"}

    @staticmethod
    def _parsed(name, rec, kind="structure") -> dict:
        try:
            return parse_entry((rec or {}).get("script") or "", name, kind=kind)
        except Exception:                    # noqa: BLE001 — snapshot is total
            return {"params": [], "body": ""}

    def gui_snapshot_resolved(self):
        'Evaluated twin of :meth:`gui_snapshot` for rendering (3D / ribbon).'
        try:
            return _json_safe(self.model.to_view(resolved=True))
        except Exception:  # noqa: BLE001 — bad expression: no resolved twin
            return None

    # -- exec (the execution plane, the only write channel)------------------------------------

    def exec_op(self, op: dict) -> None:
        'One exec op: run → out line → cfg snapshot → done.'
        ok, err = self._run(op["code"], op.get("fresh", False),
                            op.get("echo", True))
        # unconditional cfg snapshot: emitted even on failure (the current live model)
        self.emit(ipc.cfg(self.gui_snapshot(), self.gui_snapshot_resolved()))
        self.emit(ipc.done(op["id"], ok, err))

    def _run(self, code: str, fresh: bool, echo: bool):
        ns = dict(self.ns) if fresh else self.ns
        model = Model() if fresh else self.model
        ns["genie"] = bind(model, self)     # genie is re-injected on every exec
        stash = None
        if fresh:
            stash = (self.analysis, self.sweeps, self.structures,
                     self.structure_status, self.structure_log)
            self.analysis, self.sweeps, self.structures = {}, {}, {}
            self.structure_status, self.structure_log = {}, {}
        before = (self.model, self.doc_path, os.getcwd()) if fresh else None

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
                self.model, self.doc_path = before[0], before[1]
                try:
                    os.chdir(before[2])      # 另存 / open 把家搬走过：搬回去
                except OSError:
                    pass
            return False, f"{type(e).__name__}: {e}"
        finally:
            sys.stdout, sys.stderr = saved_out, saved_err
            self._active_ns = None

        if fresh:                            # only on success: wholesale replace + atomic swap of the model
            self.ns = ns
            # 收下的是脚本结束时所在的那份模型：途中 open / _new 换过，就以它为准
            if self.model is before[0]:
                self.model = model
            self.api_state = None
        self._reinject_genie()

        text = buf_out.getvalue()
        if echo and text:                    # echo=False: stdout captured, then discarded
            self.emit(ipc.out(text))
        errtext = buf_err.getvalue()
        if errtext:                          # stderr → red error lines (echo=False only turns off stdout)
            self.emit(ipc.out(errtext, kind=ipc.OUT_KIND_ERROR))
        return True, None

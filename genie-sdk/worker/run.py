'genie.worker.run — the genie handle: ``Genie`` inherits the verb surface (api.Surface) and adds the material-library bridges.'
from __future__ import annotations

import os

from genie import ipc, paths
from genie.core import archive
from genie.core import material as core_material
from genie.core import results as core_results
from genie.core.model import Model
from genie.core.model.draft import digest
from .api import Drude, Lorentz, Surface, _SolverHandle, library_groups

__all__ = ["Genie", "bind"]

class Genie(Surface):
    'genie = core ``Model`` + actions (semantics live in core; binding and action implementations live in worker).'
    __slots__ = ()

    def __getattr__(self, name):
        # solver access: a well-formed but undeclared name raises with
        # add_solver guidance (as AttributeError, so hasattr() behaves);
        # anything else points at the one read/write path
        try:
            self._model.envelope(name)
        except LookupError as e:
            raise AttributeError(str(e)) from None
        except AttributeError:
            pass
        else:
            return _SolverHandle(self, name)
        raise AttributeError(
            f"genie.{name}: no such attribute — the public surface is "
            f"genie.get / genie.set / add_* / remove / the action verbs; "
            f"a solver arrives via genie.add_solver")

    def __setattr__(self, name, value):
        raise AttributeError(
            f"genie.{name}: attributes are read-only — use "
            f"genie.set(\"<family>.{name}\", ...)")

    def __repr__(self):
        return f"<genie model={self._model!r}>"

    # -- the material library (GUI bridges + the one creation door; implementation lives in core/material, zero terminal lines)----
    def _material_points(self, name):
        payload = {"name": str(name), "params": None,
                   "fits": library_groups(name, paths.library())}
        self._env.emit(ipc.out(f"material data {name}",
                               kind=ipc.OUT_KIND_MATFIT, data=payload))
        return payload

    def _material_library(self):
        from genie.core.material import userlib
        names = list(core_material.list_library_materials(paths.library()))
        rows = [{"name": n, "source": userlib.entry_source(n,
                                                          user_dir=paths.library())}
                for n in names]
        self._env.emit(ipc.out("material library", kind=ipc.OUT_KIND_MATLIB,
                               data={"materials": rows}))
        return names

    def _library_delete(self, name):
        from genie.core.material import userlib
        got = userlib.remove_user_entry(name, user_dir=paths.library())
        self._material_library()
        return got

    def import_material(self, name, rows, mode="iso", wl_unit="um"):
        'Create a **user** library entry from entered n-k rows (Q80; the one path the GUI New-material form and scripts share).'
        from genie.core.material import userlib
        got = userlib.save_nk(name, rows, mode=mode, user_dir=paths.library(),
                              wl_unit=wl_unit)
        self._material_library()
        return got

    def list_library_materials(self):
        'Local library material names (sorted; bundled + user library).'
        return core_material.list_library_materials(paths.library())

    def _dirty(self) -> bool:
        env = self._env
        doc = env.doc_path
        try:
            if doc and os.path.isfile(doc):
                reference = archive.read_state(doc).get("digest")
            else:
                if env.analysis or env.sweeps or env.structures:
                    return True
                reference = digest(Model().to_document())
        except Exception:                   # noqa: BLE001 — no saved state to compare against
            return True
        return digest(self._model.to_document()) != reference

    def dataset(self, fields, *, axes=None, dims=None, units=None):
        '结果构造器（Q67，纯计算、零模型/文档访问）：裸 data + 轴 → 结果容器（与 monitor 结果**同一副接口**：`.fields` / `.dims` / `.coords(comp)` / `.units`）。analysis 配方用它出声—— ``genie.dataset({"R": r …'
        return core_results.make_dataset(fields, axes=axes, dims=dims,
                                         units=units)

    # payload constructors (values, not model objects)
    Drude = staticmethod(Drude)
    Lorentz = staticmethod(Lorentz)

def bind(model, env) -> Genie:
    'The genie composite (exec.py only builds the binding; action implementations live in this package).'
    return Genie(model, env)

'genie_protocol — the single source of truth for the SimConfig wire format.'
from __future__ import annotations

__version__ = "2.1.1a7"

def _forbid_double_owner() -> None:
    import importlib.metadata as md
    owners = []
    for name in ("genie-sdk", "genie-protocol"):
        try:
            dist = md.distribution(name)
        except md.PackageNotFoundError:
            continue
        files = {str(f).replace("\\", "/") for f in (dist.files or ())}
        if "genie_protocol/__init__.py" in files:
            owners.append(name)
    if len(owners) == 2:
        raise ImportError(
            "genie-sdk 与 genie-protocol 都装了，且都带 genie_protocol/——"
            "两份副本并存时由装包顺序决定加载哪份，必出错。只留一个："
            "用户机 `pip uninstall genie-protocol`；"
            "内核/网关 `pip uninstall genie-sdk`，再重跑一次安装。"
        )

_forbid_double_owner()

__all__ = [
    # basic type aliases
    "Range2", "Vec3",
    "BoundarySpec", "DomainSpec", "SpacingSegmentSpec", "MeshSpec",
    # Materials
    "PoleSpec", "ConstMatSpec", "LorentzMatSpec",
    "MaterialSpec",
    # Attributes (named, reusable per-object properties)
    "MatrixFrameSpec", "AttributeSpec",
    # Geometry
    "BoxSpec", "SphereSpec", "CylinderSpec", "NgonZSpec", "PolygonZSpec",
    "EllipseZSpec", "RingZSpec", "GeometrySpec",
    # Source
    "SoftSourceSpec", "PlaneWaveSpec", "GaussianBeamSpec",
    "ModeSelectionSpec", "ModeSourceSpec", "SourceSpec",
    # Monitor
    "DownSampleSpec", "ApodizeSpec", "TimeMonSpec", "FreqMonSpec", "ModeExpansionSpec",
    "IndexMonSpec", "MonitorSpec",
    "PortExcitationSpec", "PortSpec",
    "RunSpec", "ModelSpec", "FdtdConfigSpec", "DgtdConfigSpec",
    "ModeDomainSpec", "ModeMeshSpec", "ModeConfigSpec",
    "RcwaDomainSpec", "RcwaConfigSpec", "EigenConfigSpec",
    "SimConfig",
    # wire-format constants (resource-guard thresholds such as MAX_CELLS are deployment policy and live outside this package)
    "FACES", "BC_KINDS", "MAX_GPU_PER_RUN",
    "norm_vertices_pairs", "spacing_equal",
]

# Internal names that __getattr__ also serves: cross-module reuse needs
# them and dir() must enumerate them (locked by tests); they stay out of
# __all__.
_INTERNAL = frozenset({
    "_StrictModel", "_BoxVocab", "_TemporalMixin", "_MonitorMixin",
    "_env_int", "_check_range",
})

def __getattr__(name: str):
    if name in __all__ or name in _INTERNAL:
        from . import _wire
        return getattr(_wire, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

def __dir__() -> list[str]:
    return sorted(set(__all__) | set(_INTERNAL))

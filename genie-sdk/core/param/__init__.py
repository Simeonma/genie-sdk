'求值器（expr）+ 参数解析（resolve）。'
_EXPR = frozenset({
    "ExprError", "PARAM_NAME_RULE", "eval_expr", "param_name_error",
    "resolve_parameter_table", "valid_param_name",
})
_RESOLVE = frozenset({
    "check_raw_param_keys", "resolve_parameters",
    "resolve_parameters_detailed", "validate_for_ui", "validate_resolved",
})

__all__ = sorted(_EXPR | _RESOLVE)

def __getattr__(name: str):
    # 懒壳（PEP 562，沿袭 genie_protocol.__init__ 的纪律）：import
    # genie.core.param.expr 不拉 resolve → 不拉 pydantic——求值器保持
    # 纯 stdlib 可独立 import（tests/protocol/test_b1_breaking 锁着）。
    if name in _EXPR:
        from . import expr
        return getattr(expr, name)
    if name in _RESOLVE:
        from . import resolve
        return getattr(resolve, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

def __dir__() -> list:
    return sorted(__all__)

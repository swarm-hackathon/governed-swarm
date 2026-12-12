"""Static checker + local executor for the onboard Python-subset VM (FLIGHT_VM_SPEC §1).

`lint(source)` rejects constructs the server compiler refuses (so we never burn an upload or a
$2,000 stand run on a compile error). `load(source)` execs the program locally with the VM's
builtin namespace so the exact uploaded text drives our RK4 twin.
"""
from __future__ import annotations

import ast
import math
from typing import Callable

MAX_SOURCE_BYTES = 24_576

BUILTINS = {
    "abs": abs, "fabs": math.fabs, "sqrt": math.sqrt, "sin": math.sin, "cos": math.cos, "tan": math.tan,
    "asin": math.asin, "acos": math.acos, "atan": math.atan, "atan2": math.atan2, "hypot": math.hypot,
    "exp": math.exp, "log": math.log, "log10": math.log10, "pow": pow, "floor": math.floor, "ceil": math.ceil,
    "round": round, "radians": math.radians, "degrees": math.degrees,
    "clamp": lambda x, lo, hi: lo if x < lo else hi if x > hi else x,
    "min": min, "max": max, "sum": sum, "len": len, "int": int, "float": float, "bool": bool,
    "isnan": math.isnan, "isinf": math.isinf, "range": range, "math": math, "True": True, "False": False,
    "None": None,
}

_FORBIDDEN = {
    ast.Lambda: "lambda", ast.ClassDef: "class", ast.Try: "try", ast.With: "with", ast.Global: "global",
    ast.Nonlocal: "nonlocal", ast.Delete: "del", ast.Assert: "assert", ast.Yield: "yield",
    ast.YieldFrom: "yield from", ast.AsyncFunctionDef: "async def", ast.Await: "await",
    ast.ListComp: "list comprehension", ast.DictComp: "dict comprehension", ast.SetComp: "set comprehension",
    ast.GeneratorExp: "generator expression", ast.JoinedStr: "f-string", ast.Set: "set literal",
    ast.Starred: "star-args", ast.NamedExpr: "walrus", ast.Raise: "raise",
}
if hasattr(ast, "TryStar"):
    _FORBIDDEN[ast.TryStar] = "try"
if hasattr(ast, "Match"):
    _FORBIDDEN[ast.Match] = "match"


class VmLintError(ValueError):
    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


def lint(source: str, entry: str = "step") -> list[str]:
    problems: list[str] = []
    if len(source.encode()) > MAX_SOURCE_BYTES:
        problems.append(f"source {len(source.encode())} B > {MAX_SOURCE_BYTES} B")
    try:
        tree = ast.parse(source)
    except SyntaxError as e:
        return [f"syntax error line {e.lineno}: {e.msg}"]
    names_defined = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
    if entry not in names_defined:
        problems.append(f"missing def {entry}(telem, mem)")
    for node in ast.walk(tree):
        ln = getattr(node, "lineno", "?")
        for t, label in _FORBIDDEN.items():
            if isinstance(node, t):
                problems.append(f"line {ln}: `{label}` not supported")
        if isinstance(node, ast.Compare) and any(isinstance(o, (ast.Is, ast.IsNot)) for o in node.ops):
            problems.append(f"line {ln}: use `== None` / `!= None` instead of `is`")
        if isinstance(node, ast.AugAssign) and isinstance(node.op, (ast.FloorDiv, ast.Mod, ast.Pow)):
            problems.append(f"line {ln}: augmented `//=`, `%=`, `**=` not supported")
        if isinstance(node, ast.Import) and any(a.name != "math" for a in node.names):
            problems.append(f"line {ln}: only `import math` allowed")
        if isinstance(node, ast.ImportFrom):
            problems.append(f"line {ln}: `from ... import` not supported")
        if isinstance(node, ast.FunctionDef):
            if node.decorator_list:
                problems.append(f"line {ln}: decorators not supported")
            if node.args.defaults or node.args.vararg or node.args.kwarg or node.args.kwonlyargs:
                problems.append(f"line {ln}: only plain positional parameters supported")
        if isinstance(node, ast.Attribute):
            ok = (isinstance(node.value, ast.Name) and node.value.id == "math") or node.attr in ("get", "append",
                                                                                                    "keys", "values",
                                                                                                    "items")
            if not ok:
                problems.append(f"line {ln}: attribute `.{node.attr}` likely unsupported")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            fn = node.func.id
            if fn not in BUILTINS and fn not in names_defined:
                problems.append(f"line {ln}: unknown builtin `{fn}`")
    return problems


def check(source: str, entry: str = "step") -> None:
    p = lint(source, entry)
    if p:
        raise VmLintError(p)


def load(source: str, entry: str = "step") -> Callable[[dict, dict], dict]:
    check(source, entry)
    ns: dict = {"__builtins__": BUILTINS}
    exec(compile(source.replace("import math\n", ""), "<fsw>", "exec"), ns)
    return ns[entry]

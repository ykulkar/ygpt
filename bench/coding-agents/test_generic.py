"""Applied to every task: the module still imports, and every call to a module-level function
passes at least its required positional/keyword arguments (catches half-updated call sites)."""
import ast, inspect, importlib
def test_call_sites():
    c = importlib.import_module("copilot")
    mods = [c] + [importlib.import_module(m) for m in ("espn",) if importlib.util.find_spec(m)]
    for mod in mods:
        tree = ast.parse(inspect.getsource(mod))
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name):
                f = getattr(mod, n.func.id, None)
                if inspect.isfunction(f) and f.__module__ == mod.__name__ and not any(isinstance(a, ast.Starred) for a in n.args) and not any(k.arg is None for k in n.keywords):
                    sig = inspect.signature(f)
                    req = [p for p in sig.parameters.values() if p.default is p.empty and p.kind in (p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY)]
                    given = len(n.args); kws = {k.arg for k in n.keywords}
                    missing = [p.name for i, p in enumerate(req) if i >= given and p.name not in kws]
                    assert not missing, f"{mod.__name__}:{n.lineno} {n.func.id}() missing {missing}"

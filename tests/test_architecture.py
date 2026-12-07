"""Design-review checks that run as tests (FR-08, NFR-07, NFR-08, R3, R4).

They read the source with `ast` and fail if the architecture is violated, e.g. if the AI package
could import the database, or if anything other than the orchestrator could change a case.
"""
import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "foia_triage"
WRITE_METHODS = {"set_status", "init_status", "mark_sampling", "save_release", "save_legal_review",
                 "save_decision", "save_suggestion", "save_records_return", "save_change_entry"}


def py_files():
    return [p for p in SRC.rglob("*.py")]


def calls_of(path: Path):
    tree = ast.parse(path.read_text())
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for node in ast.walk(fn):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    yield fn.name, node.func.attr


def test_ai_package_cannot_import_anything_that_can_change_a_case():
    forbidden = {"store", "orchestrator", "db", "audit", "queues", "auth", "app", "services", "intake", "monitor", "seed"}
    for path in (SRC / "triage").glob("*.py"):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            mods = []
            if isinstance(node, ast.ImportFrom):
                mods = [(node.module or "").split(".")[-1]] + [a.name for a in node.names]
                if node.level == 2 or (node.module or "").startswith("foia_triage"):
                    pass
            elif isinstance(node, ast.Import):
                mods = [a.name.split(".")[-1] for a in node.names]
            bad = forbidden & set(mods)
            assert not bad, f"{path.name} imports {bad}: the AI side must not reach state-changing code"


def test_only_the_orchestrator_calls_state_changing_store_methods():
    offenders = []
    for path in py_files():
        if path.name in ("orchestrator.py", "store.py"):
            continue
        for fn, attr in calls_of(path):
            if attr in WRITE_METHODS:
                offenders.append(f"{path.name}:{fn} calls {attr}")
    assert offenders == []


def test_the_store_write_methods_are_only_called_from_orchestrator_methods():
    seen = {m: set() for m in WRITE_METHODS}
    for fn, attr in calls_of(SRC / "orchestrator.py"):
        if attr in WRITE_METHODS:
            seen[attr].add(fn)
    assert seen["set_status"] == {"_move"}                  # every status change goes through one function
    assert seen["save_release"] == {"release"}              # exactly one place can create a release record
    assert seen["save_legal_review"] == {"legal_review"}
    assert seen["save_decision"] <= {"submit_decision", "complete_records_review"}


def test_no_automated_release_path_exists():
    """A release record is created in exactly one function, which requires a User and the officer role."""
    tree = ast.parse((SRC / "orchestrator.py").read_text())
    release = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "release")
    args = [a.arg for a in release.args.args]
    assert args[:3] == ["self", "user", "request_id"]
    src = ast.unparse(release)
    assert "require_role(user, OFFICER)" in src and "save_release" in src
    # run_triage (the only AI-driven path) never reaches release code
    run_triage = ast.unparse(next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "run_triage"))
    for banned in ("save_release", "release(", "notify_liaison", "save_decision", "legal"):
        assert banned not in run_triage


def test_status_column_is_only_updated_in_store_py():
    for path in py_files():
        if path.name == "store.py":
            continue
        assert "UPDATE case_status" not in path.read_text(), path.name


def test_workbench_http_layer_does_not_touch_store_writes():
    text = (SRC / "app.py").read_text()
    for m in WRITE_METHODS:
        assert f".{m}(" not in text
    assert "svc.db" not in text.replace("svc.db_path", "")


def test_no_secrets_in_source():
    import re
    for path in list(py_files()) + list(SRC.parent.parent.glob("*.md")):
        t = path.read_text()
        assert not re.search(r"sk-ant-[A-Za-z0-9_-]{10,}", t), path

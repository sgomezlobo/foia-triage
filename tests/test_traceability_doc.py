"""Every test named in docs/requirements-traceability.md must exist."""
import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def all_test_names():
    names = set()
    for p in (ROOT / "tests").glob("test_*.py"):
        names |= {n.name for n in ast.walk(ast.parse(p.read_text())) if isinstance(n, ast.FunctionDef)}
    return names


def test_every_test_named_in_the_traceability_table_exists():
    doc = (ROOT / "docs" / "requirements-traceability.md").read_text()
    cited = set(re.findall(r"`(test_[a-z0-9_]+)`", doc))
    assert len(cited) > 40
    assert cited - all_test_names() == set()


def test_every_requirement_id_is_in_the_table():
    doc = (ROOT / "docs" / "requirements-traceability.md").read_text()
    for i in range(1, 12):
        assert f"| FR-{i:02d} " in doc
    for i in range(1, 14):
        assert f"| NFR-{i:02d} " in doc

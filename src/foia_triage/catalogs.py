"""Versioned department and exemption-category catalogs (Phase 1)."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Catalogs:
    department_version: str
    category_version: str
    departments: dict[str, dict]  # id -> {id, name, description}
    categories: dict[str, dict]

    @property
    def department_ids(self) -> set[str]:
        return set(self.departments)

    @property
    def category_ids(self) -> set[str]:
        return set(self.categories)

    def department_name(self, dept_id: str) -> str:
        return self.departments.get(dept_id, {}).get("name", dept_id)

    def category_name(self, cat_id: str) -> str:
        return self.categories.get(cat_id, {}).get("name", cat_id)


def load_catalogs(directory: Path) -> Catalogs:
    dept = json.loads((directory / "departments.json").read_text())
    cat = json.loads((directory / "categories.json").read_text())
    return Catalogs(
        department_version=dept["version"],
        category_version=cat["version"],
        departments={d["id"]: d for d in dept["departments"]},
        categories={c["id"]: c for c in cat["categories"]},
    )

"""Gate G2: validation of AI output against the schema, the approved catalogs, and the request text.

The model's reply is untrusted. Anything that does not match is rejected, never repaired.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

from ..catalogs import Catalogs

BANDS = ("High", "Medium", "Low")
TOP_KEYS = {"departments", "flags", "confidence"}
DEPT_KEYS = {"department_id", "phrase", "confidence_band"}
FLAG_KEYS = {"category", "text_span", "reason"}
MAX_DEPARTMENTS = 5
MAX_FLAGS = 10
MAX_REASON = 200


class SchemaError(ValueError):
    """The AI reply is not acceptable."""


@dataclass(frozen=True)
class Candidate:
    departments: list[dict]
    flags: list[dict]
    confidence: str


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


def validate(raw: str, request_text: str, catalogs: Catalogs) -> Candidate:
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError) as exc:
        raise SchemaError(f"reply is not valid JSON: {exc}") from None
    if not isinstance(data, dict):
        raise SchemaError("reply must be a JSON object")
    extra = set(data) - TOP_KEYS
    missing = TOP_KEYS - set(data)
    if extra:
        raise SchemaError(f"unexpected keys: {sorted(extra)}")
    if missing:
        raise SchemaError(f"missing keys: {sorted(missing)}")
    if data["confidence"] not in BANDS:
        raise SchemaError("confidence must be High, Medium or Low")

    text_n = _norm(request_text)

    depts = data["departments"]
    if not isinstance(depts, list) or len(depts) > MAX_DEPARTMENTS:
        raise SchemaError("departments must be a list of at most 5 items")
    seen: set[str] = set()
    clean_depts = []
    for d in depts:
        if not isinstance(d, dict) or set(d) != DEPT_KEYS:
            raise SchemaError("each department needs exactly department_id, phrase, confidence_band")
        if d["department_id"] not in catalogs.department_ids:
            raise SchemaError(f"department outside the approved catalog: {d['department_id']!r}")
        if d["department_id"] in seen:
            raise SchemaError("duplicate department")
        seen.add(d["department_id"])
        if d["confidence_band"] not in BANDS:
            raise SchemaError("department confidence_band must be High, Medium or Low")
        if not isinstance(d["phrase"], str) or not d["phrase"].strip() or _norm(d["phrase"]) not in text_n:
            raise SchemaError("department phrase must be quoted from the request text")
        clean_depts.append({k: d[k] for k in ("department_id", "phrase", "confidence_band")})

    flags = data["flags"]
    if not isinstance(flags, list) or len(flags) > MAX_FLAGS:
        raise SchemaError("flags must be a list of at most 10 items")
    clean_flags = []
    for f in flags:
        if not isinstance(f, dict) or set(f) != FLAG_KEYS:
            raise SchemaError("each flag needs exactly category, text_span, reason")
        if f["category"] not in catalogs.category_ids:
            raise SchemaError(f"category outside the approved catalog: {f['category']!r}")
        if not isinstance(f["text_span"], str) or not f["text_span"].strip() or _norm(f["text_span"]) not in text_n:
            raise SchemaError("flag text_span must be quoted from the request text")
        if not isinstance(f["reason"], str) or not f["reason"].strip() or len(f["reason"]) > MAX_REASON:
            raise SchemaError("flag reason must be 1-200 characters")
        clean_flags.append({k: f[k] for k in ("category", "text_span", "reason")})

    return Candidate(clean_depts, clean_flags, data["confidence"])

"""Runtime configuration, read from environment variables (see .env.example)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CATALOG_DIR = ROOT / "data" / "catalogs"


def _load_dotenv(path: Path) -> None:
    """Tiny .env reader so no extra dependency is needed. Existing env vars win."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip())


@dataclass
class Settings:
    db_path: str = "var/foia.db"
    ai_provider: str = "mock"
    ai_model: str = "claude-haiku-5-5"
    anthropic_api_key: str = field(default="", repr=False)
    ai_timeout_s: float = 30.0
    max_text_chars: int = 10_000
    intake_key: str = field(default="change-me-demo-only", repr=False)
    demo_password: str = field(default="demo-password-change-me", repr=False)
    attention_hours: float = 72.0
    overdue_hours: float = 120.0
    catalog_dir: Path = CATALOG_DIR

    @classmethod
    def from_env(cls) -> "Settings":
        _load_dotenv(ROOT / ".env")
        e = os.environ
        return cls(
            db_path=e.get("FOIA_DB_PATH", "var/foia.db"),
            ai_provider=e.get("FOIA_AI_PROVIDER", "mock"),
            ai_model=e.get("FOIA_AI_MODEL", "claude-haiku-5-5"),
            anthropic_api_key=e.get("ANTHROPIC_API_KEY", ""),
            ai_timeout_s=float(e.get("FOIA_AI_TIMEOUT_S", "30")),
            intake_key=e.get("FOIA_INTAKE_KEY", "change-me-demo-only"),
            demo_password=e.get("FOIA_DEMO_PASSWORD", "demo-password-change-me"),
            attention_hours=float(e.get("FOIA_ATTENTION_HOURS", "72")),
            overdue_hours=float(e.get("FOIA_OVERDUE_HOURS", "120")),
        )

"""python -m foia_triage  ->  run the prototype locally on http://127.0.0.1:8000

Run `python -m foia_triage.seed` once first to create demo users and sign off the AI configuration.
The server itself never approves its own configuration (NFR-10).
"""
import uvicorn

from .app import create_app
from .config import Settings
from .services import build_services


def main() -> None:
    svc = build_services(Settings.from_env())
    if not svc.orchestrator.config_approved():
        print("WARNING: the current AI configuration has no signed change entry. "
              "Every request will fall back to manual triage. Run: python -m foia_triage.seed")
    uvicorn.run(create_app(svc), host="127.0.0.1", port=8000, log_level="info")


if __name__ == "__main__":
    main()

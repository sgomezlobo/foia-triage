"""Wires the components together (composition root)."""
from __future__ import annotations

from dataclasses import dataclass

from .audit import AuditLog
from .auth import AuthService
from .catalogs import Catalogs, load_catalogs
from .clock import Clock
from .config import Settings
from .db import Database
from .intake import IntakeService
from .monitor import ClockMonitor
from .orchestrator import Orchestrator
from .queues import QueueService
from .store import CaseStore
from .triage.providers import Provider, make_provider
from .triage.service import TriageService


@dataclass
class Services:
    settings: Settings
    clock: Clock
    db: Database
    audit: AuditLog
    auth: AuthService
    store: CaseStore
    queues: QueueService
    catalogs: Catalogs
    triage: TriageService
    monitor: ClockMonitor
    orchestrator: Orchestrator


def build_services(settings: Settings | None = None, provider: Provider | None = None,
                   clock: Clock | None = None, db_path: str | None = None) -> Services:
    settings = settings or Settings.from_env()
    clock = clock or Clock()
    db = Database(db_path or settings.db_path)
    audit = AuditLog(db, clock)
    auth = AuthService(db, clock)
    store = CaseStore(db, clock)
    queues = QueueService(db, clock)
    catalogs = load_catalogs(settings.catalog_dir)
    provider = provider or make_provider(settings.ai_provider, settings.ai_model, settings.anthropic_api_key)
    triage = TriageService(provider, catalogs, settings.ai_timeout_s)
    monitor = ClockMonitor(db, store, queues, audit, clock, settings)
    intake = IntakeService(store, settings.max_text_chars)
    orch = Orchestrator(db, store, audit, queues, triage, intake, monitor, catalogs, clock, settings)
    return Services(settings, clock, db, audit, auth, store, queues, catalogs, triage, monitor, orch)

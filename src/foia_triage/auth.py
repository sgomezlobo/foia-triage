"""Authentication and roles (control gate G6).

A simple username/password login with server-side sessions stands in for an agency
identity provider (out of scope for the prototype). Passwords are salted PBKDF2 hashes.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import timedelta

from .clock import Clock, iso, parse
from .db import Database
from .errors import Forbidden, Unauthorized

STAFF = "staff"
OFFICER = "records_officer"
COUNSEL = "legal_counsel"
SUPERVISOR = "supervisor"
LIAISON = "liaison"
ROLES = {STAFF, OFFICER, COUNSEL, SUPERVISOR, LIAISON}

ROLE_LABELS = {
    STAFF: "Intake staff",
    OFFICER: "Records officer",
    COUNSEL: "Legal counsel",
    SUPERVISOR: "Records supervisor",
    LIAISON: "Department liaison",
}

PBKDF2_ITERATIONS = 200_000
SESSION_HOURS = 8


@dataclass(frozen=True)
class User:
    user_id: int
    username: str
    display_name: str
    role: str
    department_id: str | None

    @property
    def role_label(self) -> str:
        return ROLE_LABELS[self.role]


def _hash(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), PBKDF2_ITERATIONS).hex()


def _row_to_user(row) -> User:
    return User(row["user_id"], row["username"], row["display_name"], row["role"], row["department_id"])


class AuthService:
    def __init__(self, db: Database, clock: Clock):
        self.db = db
        self.clock = clock

    def create_user(self, username: str, display_name: str, role: str, password: str,
                    department_id: str | None = None) -> User:
        if role not in ROLES:
            raise ValueError(f"unknown role {role}")
        salt = secrets.token_hex(16)
        with self.db.transaction():
            cur = self.db.execute(
                "INSERT INTO users(username,display_name,role,department_id,password_hash,salt,created_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (username, display_name, role, department_id, _hash(password, salt), salt, self.clock.now_iso()),
            )
        return self.get_user(cur.lastrowid)

    def get_user(self, user_id: int) -> User | None:
        row = self.db.one("SELECT * FROM users WHERE user_id=?", (user_id,))
        return _row_to_user(row) if row else None

    def get_by_username(self, username: str) -> User | None:
        row = self.db.one("SELECT * FROM users WHERE username=?", (username,))
        return _row_to_user(row) if row else None

    def users_with_role(self, role: str) -> list[User]:
        return [_row_to_user(r) for r in self.db.all("SELECT * FROM users WHERE role=? ORDER BY user_id", (role,))]

    def authenticate(self, username: str, password: str) -> User | None:
        row = self.db.one("SELECT * FROM users WHERE username=?", (username,))
        # Hash even for unknown users so response time does not reveal which usernames exist.
        salt = row["salt"] if row else "00" * 16
        candidate = _hash(password, salt)
        if row and hmac.compare_digest(candidate, row["password_hash"]):
            return _row_to_user(row)
        return None

    def create_session(self, user: User) -> str:
        token = secrets.token_urlsafe(32)
        now = self.clock.now()
        with self.db.transaction():
            self.db.execute(
                "INSERT INTO sessions(token_hash,user_id,created_at,expires_at) VALUES (?,?,?,?)",
                (hashlib.sha256(token.encode()).hexdigest(), user.user_id, iso(now),
                 iso(now + timedelta(hours=SESSION_HOURS))),
            )
        return token

    def user_from_token(self, token: str | None) -> User | None:
        if not token:
            return None
        row = self.db.one(
            "SELECT s.expires_at, u.* FROM sessions s JOIN users u ON u.user_id=s.user_id WHERE s.token_hash=?",
            (hashlib.sha256(token.encode()).hexdigest(),),
        )
        if not row or parse(row["expires_at"]) < self.clock.now():
            return None
        return _row_to_user(row)

    def end_session(self, token: str | None) -> None:
        if token:
            with self.db.transaction():
                self.db.execute("DELETE FROM sessions WHERE token_hash=?",
                                (hashlib.sha256(token.encode()).hexdigest(),))


def require_user(user: User | None) -> User:
    if user is None:
        raise Unauthorized("Sign in required.")
    return user


def require_role(user: User | None, *roles: str) -> User:
    user = require_user(user)
    if user.role not in roles:
        allowed = ", ".join(ROLE_LABELS[r] for r in roles)
        raise Forbidden(f"This action is limited to: {allowed}.")
    return user

"""Sign-in and access control for the three ways into the app.

- UX (people): user name and password, then an HttpOnly session cookie and a CSRF token.
- REST API (automation): `Authorization: Bearer` with a token whose audience is `api`.
- MCP (agents): `Authorization: Bearer` with a token whose audience is `mcp`, from a
  personal token or the built-in OAuth 2.1 authorization server (see `oauth.py`).

Each user has roles: `ux`, `api` and `mcp` say which surfaces they may use, and
`admin` allows the settings pages and user management. Every request runs with a
`Principal`, which the rest of the app reads with `current()`, for example to record
who asked or to run database queries as the signed-in user (do-as).

Set `<PREFIX>_AUTH=off` to turn it all off, for local development only.
"""

import contextvars
import logging
import os
import secrets
from dataclasses import dataclass

from backend.security import store
from backend.security.config import APP, PREFIX

log = logging.getLogger(APP.lower())


@dataclass(frozen=True)
class Principal:
    username: str
    roles: frozenset
    surface: str  # ux, api or mcp
    method: str  # session, token, oauth or none
    client_id: str = ""

    @property
    def is_admin(self) -> bool:
        return "admin" in self.roles

    def public(self) -> dict:
        return {"username": self.username, "roles": sorted(self.roles), "surface": self.surface, "method": self.method}


_current: contextvars.ContextVar[Principal | None] = contextvars.ContextVar("principal", default=None)


def env(name: str, default: str = "") -> str:
    return os.environ.get(f"{PREFIX}_{name}", default).strip()


def enabled() -> bool:
    return env("AUTH", "on").lower() not in ("off", "0", "false", "no")


def session_hours() -> int:
    try:
        return max(1, min(int(env("SESSION_HOURS", "12")), 24 * 30))
    except ValueError:
        return 12


def current() -> Principal | None:
    return _current.get()


def current_user() -> str:
    """The signed-in user name, or "" when sign-in is off or outside a request."""
    principal = _current.get()
    return principal.username if principal else ""


def set_current(principal: Principal | None):
    return _current.set(principal)


def reset_current(token) -> None:
    _current.reset(token)


def can_see(owner: str | None) -> bool:
    """Whether the current caller may see a record owned by `owner`.

    Background work (no principal), sign-in turned off, admins, and records made
    before sign-in existed (no owner) are allowed.
    """
    principal = _current.get()
    if principal is None or not principal.username or principal.is_admin or not owner:
        return True
    return owner == principal.username


def bootstrap() -> None:
    """Create the first admin when there are no users yet."""
    if not enabled() or store.count_users():
        return
    username = env("ADMIN_USER", "admin") or "admin"
    password = env("ADMIN_PASSWORD")
    generated = not password
    if generated:
        password = secrets.token_urlsafe(15)
    store.create_user(username, password, ["admin", "ux", "api", "mcp"])
    if generated:
        message = (
            f"{APP}: created the first admin user {username!r} with password {password!r}. "
            f"Sign in and change it, or set {PREFIX}_ADMIN_PASSWORD before the first start."
        )
        print(message, flush=True)
        log.warning("Created the first admin user %r with a generated password (printed to the application log).", username)

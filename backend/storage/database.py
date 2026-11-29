"""Short PostgreSQL transactions; use the provider's transaction-pooler URL."""

import os
import re
from contextlib import contextmanager
from dataclasses import dataclass, field
from threading import BoundedSemaphore
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

# Connection resource cap only. All investigation state/quotas live in PostgreSQL.
_CONNECTION_SLOTS = BoundedSemaphore(4)


class StorageError(RuntimeError):
    pass


class StorageConfigurationError(StorageError):
    pass


class StorageUnavailable(StorageError):
    pass


class NotFound(StorageError):
    pass


class Conflict(StorageError):
    pass


class LimitReached(StorageError):
    pass


class ExecutionDisabled(StorageError):
    pass


class SessionDenied(StorageError):
    pass


@dataclass(frozen=True)
class Settings:
    database_url: str = field(repr=False)
    app_origin: str = "https://supportbridge-agentathon.vercel.app"
    session_ttl: int = 28800
    session_daily_limit: int = 2
    global_active_limit: int = 4
    global_daily_limit: int = 20
    experiment_limit: int = 8
    model_limit: int = 10
    lease_seconds: int = 60
    ai_enabled: bool = False
    support_engine: str = "custom"
    repository_engine: str = "custom"
    reproduction_engine: str = "custom"
    verification_engine: str = "custom"

    def __post_init__(self):
        if self.support_engine not in ("custom", "react_v1"):
            raise StorageConfigurationError("Invalid Support specialist engine")
        if self.repository_engine not in ("custom", "react_v1"):
            raise StorageConfigurationError("Invalid Repository specialist engine")
        if self.reproduction_engine not in ("custom", "react_v1"):
            raise StorageConfigurationError("Invalid Reproduction specialist engine")
        if self.verification_engine not in ("custom", "react_v1"):
            raise StorageConfigurationError("Invalid Verifier specialist engine")

    @classmethod
    def from_env(cls):
        try:
            url = os.getenv("DATABASE_URL", "")
            parsed = urlsplit(url)
            if (
                parsed.scheme not in ("postgres", "postgresql")
                or not parsed.hostname
                or not parsed.path.strip("/")
            ):
                raise ValueError
            if parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
                ssl_modes = parse_qs(parsed.query).get("sslmode", [])
                if ssl_modes not in (["require"], ["verify-ca"], ["verify-full"]):
                    raise ValueError
            origin = os.getenv(
                "PUBLIC_APP_ORIGIN", "https://supportbridge-agentathon.vercel.app"
            )
            if not re.fullmatch(
                "https://[a-zA-Z0-9.-]+(?::[0-9]{1,5})?|http://(?:localh"
                "ost|127\\.0\\.0\\.1)(?::[0-9]{1,5})?",
                origin,
            ):
                raise ValueError
            values = {}
            for attr, name, default, low, high in (
                ("session_ttl", "SESSION_TTL_SECONDS", 28800, 300, 604800),
                (
                    "session_daily_limit",
                    "SESSION_NEW_INVESTIGATIONS_PER_DAY",
                    2,
                    1,
                    100,
                ),
                ("global_active_limit", "MAX_GLOBAL_ACTIVE_RUNS", 4, 1, 100),
                ("global_daily_limit", "MAX_GLOBAL_NEW_RUNS_PER_DAY", 20, 1, 10000),
                ("experiment_limit", "MAX_EXPERIMENTS_PER_RUN", 8, 1, 8),
                ("model_limit", "MAX_MODEL_CALLS_PER_RUN", 10, 1, 20),
                ("lease_seconds", "STAGE_LEASE_SECONDS", 60, 20, 120),
            ):
                value = os.getenv(name, str(default))
                if (
                    not value.isascii()
                    or not value.isdigit()
                    or not low <= int(value) <= high
                ):
                    raise ValueError
                values[attr] = int(value)
            enabled = os.getenv("AI_RUNS_ENABLED", "false")
            if enabled not in ("true", "false"):
                raise ValueError
            return cls(
                url,
                app_origin=origin,
                ai_enabled=enabled == "true",
                support_engine=os.getenv("SUPPORT_SPECIALIST_ENGINE", "custom"),
                repository_engine=os.getenv("REPOSITORY_SPECIALIST_ENGINE", "custom"),
                reproduction_engine=os.getenv(
                    "REPRODUCTION_SPECIALIST_ENGINE", "custom"
                ),
                verification_engine=os.getenv(
                    "VERIFICATION_SPECIALIST_ENGINE", "custom"
                ),
                **values,
            )
        except ValueError:
            raise StorageConfigurationError(
                "Configure a valid backend DATABASE_URL and investigation settings"
            ) from None


class Database:
    def __init__(self, settings: Settings, *, schema: str = "public"):
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,62}", schema):
            raise ValueError("Invalid storage schema")
        self.settings, self.schema = settings, schema
        self._local_scope = None

    @staticmethod
    def _check_local_target(settings):
        try:
            parsed = urlsplit(settings.database_url)
            origin = urlsplit(settings.app_origin)
            port = parsed.port
        except ValueError:
            raise StorageConfigurationError(
                "Invalid local evaluation configuration"
            ) from None
        if (
            "VERCEL" in os.environ
            or "VERCEL_ENV" in os.environ
            or parsed.scheme not in ("postgres", "postgresql")
            or parsed.hostname not in ("127.0.0.1", "::1")
            or not port
            or not parsed.path.strip("/")
            or parsed.query
            or parsed.fragment
            or origin.scheme != "http"
            or origin.hostname not in ("localhost", "127.0.0.1", "::1")
        ):
            raise StorageConfigurationError(
                "ReAct Support requires isolated local evaluation storage"
            )

    @classmethod
    @contextmanager
    def local_evaluation(cls, settings):
        """Explicit test/evaluation host configuration, never called by API setup.

        Create a fresh private namespace; never authorize an existing public or
        production namespace. The caller explicitly migrates this new schema.
        Use with the existing owned disposable PostgreSQL helper.
        """
        cls._check_local_target(settings)
        database = cls(settings, schema="sb_local_" + uuid4().hex)
        with database.transaction(migration=True) as connection:
            connection.execute(
                sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(database.schema))
            )
        scope = {"target": (settings.database_url, database.schema), "active": True}
        database._local_scope = scope
        try:
            yield database
        finally:
            scope["active"] = False
            cleanup = cls(settings, schema=scope["target"][1])
            with cleanup.transaction(migration=True) as connection:
                connection.execute(
                    sql.SQL("DROP SCHEMA {} CASCADE").format(
                        sql.Identifier(cleanup.schema)
                    )
                )

    def require_local_react(self):
        self._check_local_target(self.settings)
        if (
            not self._local_scope
            or not self._local_scope["active"]
            or self._local_scope["target"] != (self.settings.database_url, self.schema)
            or not re.fullmatch(r"sb_local_[0-9a-f]{32}", self.schema)
        ):
            raise StorageConfigurationError(
                "ReAct Support storage is not locally authorized"
            )

    def local_reconnect(self):
        """New connection configuration for a still-owned evaluation namespace.

        No messages, run state, counters or leases are copied; PostgreSQL owns them.
        """
        self.require_local_react()
        other = type(self)(self.settings, schema=self.schema)
        other._local_scope = self._local_scope
        return other

    @contextmanager
    def transaction(self, *, migration=False):
        if not _CONNECTION_SLOTS.acquire(timeout=3):
            raise StorageUnavailable("Investigation storage connections are busy")
        try:
            with psycopg.connect(
                self.settings.database_url,
                connect_timeout=3,
                prepare_threshold=None,
                row_factory=dict_row,
                application_name="supportbridge",
            ) as connection:
                connection.execute(
                    "SELECT set_config('search_path', %s, true)", (self.schema,)
                )
                connection.execute(
                    "SELECT set_config('statement_timeout', %s, true)",
                    ("30000" if migration else "5000",),
                )
                connection.execute("SELECT set_config('lock_timeout', '2000', true)")
                yield connection
        except psycopg.Error:
            raise StorageUnavailable(
                "Investigation storage is unavailable; check backend database setup"
            ) from None
        finally:
            _CONNECTION_SLOTS.release()

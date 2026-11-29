"""Short PostgreSQL transactions; use the provider's transaction-pooler URL."""

import os
import re
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from threading import BoundedSemaphore
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import certifi
import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row

if __package__ == "storage":
    from tools._config import PRODUCTION_SANDBOX_ORIGIN
else:
    from ..tools._config import PRODUCTION_SANDBOX_ORIGIN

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


def _configure_ca_bundle():
    """Give libpq/OpenSSL packaged CA roots without replacing operator trust."""
    if "SSL_CERT_FILE" in os.environ:
        return
    try:
        bundle = certifi.where()
        if not Path(bundle).is_file():
            raise OSError
    except OSError:
        raise StorageUnavailable(
            "Database certificate authority bundle is unavailable"
        ) from None
    os.environ.setdefault("SSL_CERT_FILE", bundle)


@dataclass(frozen=True)
class Settings:
    database_url: str = field(repr=False)
    app_origin: str = "https://supportbridge-agentathon.vercel.app"
    session_ttl: int = 28800
    session_daily_limit: int = 2
    global_active_limit: int = 4
    global_daily_limit: int = 20
    experiment_limit: int = 8
    model_limit: int = 15
    lease_seconds: int = 60
    ai_enabled: bool = False
    support_engine: str = "custom"
    repository_engine: str = "custom"
    reproduction_engine: str = "custom"
    verification_engine: str = "custom"
    hosted_react_enabled: bool = False
    hosted_react_database_host: str = ""
    hosted_react_database_name: str = ""

    def __post_init__(self):
        if type(self.hosted_react_enabled) is not bool:
            raise StorageConfigurationError("Invalid hosted ReAct authorization flag")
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
                ("model_limit", "MAX_MODEL_CALLS_PER_RUN", cls.model_limit, 1, 20),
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
            hosted = os.getenv("HOSTED_REACT_ENABLED", "false")
            if enabled not in ("true", "false") or hosted not in ("true", "false"):
                raise ValueError
            return cls(
                url,
                app_origin=origin,
                ai_enabled=enabled == "true",
                hosted_react_enabled=hosted == "true",
                hosted_react_database_host=os.getenv("HOSTED_REACT_DATABASE_HOST", ""),
                hosted_react_database_name=os.getenv("HOSTED_REACT_DATABASE_NAME", ""),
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

    def require_hosted_react(self):
        """Authorize only an explicitly pinned production target; never connect here.

        A server-side opt-in is independent of AI_RUNS_ENABLED and of the engines
        captured on a run. Disabling it blocks native continuation, not reading.
        No libpq target overrides or alternate schemas are accepted.
        """
        settings = self.settings
        try:
            parsed = urlsplit(settings.database_url)
            query = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
            host = settings.hosted_react_database_host
            name = settings.hosted_react_database_name
            valid = (
                settings.hosted_react_enabled
                and os.getenv("VERCEL") == "1"
                and os.getenv("VERCEL_ENV") == "production"
                and os.getenv("VERCEL_PROJECT_PRODUCTION_URL")
                == urlsplit(PRODUCTION_SANDBOX_ORIGIN).hostname
                and settings.app_origin == PRODUCTION_SANDBOX_ORIGIN
                and os.getenv("SANDBOX_API_BASE_URL") == PRODUCTION_SANDBOX_ORIGIN
                and os.getenv("MODEL_ACTION_MODE", "native") == "native"
                and self.schema == "public"
                and self._local_scope is None
                and not any(
                    os.getenv(key)
                    for key in ("PGHOSTADDR", "PGSERVICE", "PGSERVICEFILE", "PGOPTIONS")
                )
                and isinstance(host, str)
                and re.fullmatch(
                    r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}",
                    host,
                )
                and not host.endswith((".localhost", ".local", ".internal"))
                and isinstance(name, str)
                and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,62}", name)
                and parsed.scheme in ("postgres", "postgresql")
                and parsed.hostname == host
                and parsed.port in (None, 5432)
                and parsed.path == "/" + name
                and parsed.username
                and parsed.password
                and not parsed.fragment
                and not any(c.isspace() or ord(c) < 32 for c in settings.database_url)
                and set(query) <= {"sslmode", "sslrootcert", "channel_binding"}
                and query.get("sslmode") == ["verify-full"]
                and query.get("sslrootcert", ["system"]) == ["system"]
                and query.get("channel_binding", ["require"]) == ["require"]
            )
            if valid:
                # libpq, not urllib, ultimately interprets the connection URI.
                # For example, raw multiple '@' characters parse differently.
                parameters = conninfo_to_dict(settings.database_url)
                valid = (
                    parameters.get("host") == host
                    and parameters.get("dbname") == name
                    and parameters.get("port", "5432") == "5432"
                    and parameters.get("sslmode") == "verify-full"
                    and set(parameters)
                    <= {
                        "host",
                        "port",
                        "dbname",
                        "user",
                        "password",
                        "sslmode",
                        "sslrootcert",
                        "channel_binding",
                    }
                )
        except (ValueError, TypeError, psycopg.Error):
            valid = False
        if not valid:
            raise StorageConfigurationError(
                "Hosted ReAct requires explicit approved production "
                "storage configuration"
            )

    def require_react(self):
        """Separate authorizations: a hosted opt-in never grants a local scope."""
        if self.settings.hosted_react_enabled:
            self.require_hosted_react()
        else:
            self.require_local_react()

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
            _configure_ca_bundle()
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

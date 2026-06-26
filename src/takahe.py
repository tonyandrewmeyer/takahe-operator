# Copyright 2024 Tony Meyer
# See LICENSE file for licensing details.

"""Helpers for configuring and operating the Takahē workload.

This module is intentionally independent of the charm framework so that it can
be unit-tested without needing a full Juju model.
"""

from __future__ import annotations

import textwrap
import urllib.parse
from typing import Any

LOCAL_MEDIA_SCHEME = "local" + "://"

DB_NAME = "takahē"

# Pebble service names.
WEB_SERVICE_NAME = "takahe-web"
BACKGROUND_SERVICE_NAME = "takahe-background"
METRICS_SERVICE_NAME = "metrics-exporter"

# Pebble service summaries.
WEB_SERVICE_SUMMARY = "Takahē web server"
BACKGROUND_SERVICE_SUMMARY = "Takahē background service"
METRICS_SERVICE_SUMMARY = "Takahē operational metrics exporter"


def build_gunicorn_command(
    workers: int = 4,
    threads: int = 1,
    timeout: int = 30,
) -> str:
    """Return the gunicorn command for the web container."""
    return (
        f"gunicorn takahe.wsgi:application -b 0.0.0.0:8001 "
        f"--workers {workers} --threads {threads} --timeout {timeout} "
        f"--access-logfile - --error-logfile -"
    )


def build_stator_command() -> str:
    """Return the Stator command for the background container."""
    return "python3 manage.py runstator"


def build_metrics_command() -> str:
    """Return the command that runs the operational metrics exporter."""
    return "python3 /takahe/metrics_exporter.py"


def parse_s3_media_uri(media_uri: str, secret: dict[str, str]) -> str:
    """Return an S3 MEDIA_BACKEND URI from config and a Juju secret.

    The ``media_uri`` argument is the raw config value (e.g. ``s3://secret-id``).
    The ``secret`` argument must contain ``access-key``, ``secret-key``,
    ``endpoint``, and ``bucket``.
    """
    access_key = urllib.parse.quote(secret["access-key"], safe="")
    secret_key = urllib.parse.quote(secret["secret-key"], safe="")
    endpoint = secret["endpoint"].rstrip("/")
    bucket = secret["bucket"]
    return f"s3://{access_key}:{secret_key}@{endpoint}/{bucket}"


def parse_gcs_media_uri(media_uri: str) -> str:
    """Return a GCS MEDIA_BACKEND URI from config.

    ``media_uri`` is expected to be ``gcs://bucket-name``.
    """
    bucket = media_uri.split("//", 1)[1]
    return f"gs://{bucket}"


def build_takahe_env(
    *,
    main_domain: str,
    secret_key: str,
    media_backend: str,
    media_root: str,
    media_url: str,
    database_server: str,
    email_server: str,
    email_from: str,
    auto_admin_email: str,
    stator_concurrency: int = 20,
    stator_concurrency_per_model: int = 4,
    remote_prune_horizon: int = 90,
    remote_timeout: float | tuple[float, float, float, float] = 5.0,
    debug: bool = False,
    environment: str = "production",
    allowed_hosts: list[str] | None = None,
    csrf_hosts: list[str] | None = None,
    cors_hosts: list[str] | None = None,
    robots_txt_disallowed_user_agents: list[str] | None = None,
    media_max_image_filesize_mb: int = 10,
    avatar_max_image_filesize_kb: int = 1000,
    emoji_max_image_filesize_kb: int = 200,
    search_enabled: bool = True,
    allow_user_migration: bool = False,
    error_emails: list[str] | None = None,
    sentry_dsn: str = "",
    sentry_environment: str = "production",
    sentry_sample_rate: float = 1.0,
    sentry_traces_sample_rate: float = 0.01,
    vapid_public_key: str = "",
    vapid_private_key: str = "",
    cache_url: str = "",
    use_proxy_headers: bool = True,
) -> dict[str, str]:
    """Return the environment variables used to configure Takahē."""
    env: dict[str, str] = {
        "TAKAHE_DATABASE_SERVER": database_server,
        "TAKAHE_SECRET_KEY": secret_key,
        "TAKAHE_MEDIA_BACKEND": media_backend,
        "TAKAHE_MAIN_DOMAIN": main_domain,
        "TAKAHE_EMAIL_SERVER": email_server,
        "TAKAHE_EMAIL_FROM": email_from,
        "TAKAHE_AUTO_ADMIN_EMAIL": auto_admin_email,
        "TAKAHE_STATOR_CONCURRENCY": str(stator_concurrency),
        "TAKAHE_STATOR_CONCURRENCY_PER_MODEL": str(stator_concurrency_per_model),
        "TAKAHE_REMOTE_PRUNE_HORIZON": str(remote_prune_horizon),
        "TAKAHE_DEBUG": "true" if debug else "false",
        "TAKAHE_ENVIRONMENT": environment,
        "TAKAHE_MEDIA_MAX_IMAGE_FILESIZE_MB": str(media_max_image_filesize_mb),
        "TAKAHE_AVATAR_MAX_IMAGE_FILESIZE_KB": str(avatar_max_image_filesize_kb),
        "TAKAHE_EMOJI_MAX_IMAGE_FILESIZE_KB": str(emoji_max_image_filesize_kb),
        "TAKAHE_SEARCH": "true" if search_enabled else "false",
        "TAKAHE_ALLOW_USER_MIGRATION": "true" if allow_user_migration else "false",
        "TAKAHE_USE_PROXY_HEADERS": "true" if use_proxy_headers else "false",
    }
    if media_backend == LOCAL_MEDIA_SCHEME:
        env["TAKAHE_MEDIA_ROOT"] = media_root
        env["TAKAHE_MEDIA_URL"] = media_url

    if isinstance(remote_timeout, tuple):
        env["TAKAHE_REMOTE_TIMEOUT"] = ", ".join(str(v) for v in remote_timeout)
    else:
        env["TAKAHE_REMOTE_TIMEOUT"] = str(remote_timeout)

    if allowed_hosts:
        env["TAKAHE_ALLOWED_HOSTS"] = ", ".join(allowed_hosts)
    if csrf_hosts:
        env["TAKAHE_CSRF_HOSTS"] = ", ".join(csrf_hosts)
    if cors_hosts:
        env["TAKAHE_CORS_HOSTS"] = ", ".join(cors_hosts)
    if robots_txt_disallowed_user_agents:
        env["TAKAHE_ROBOTS_TXT_DISALLOWED_USER_AGENTS"] = str(robots_txt_disallowed_user_agents)
    if error_emails:
        env["TAKAHE_ERROR_EMAILS"] = ", ".join(error_emails)
    if sentry_dsn:
        env["TAKAHE_SENTRY_DSN"] = sentry_dsn
        env["TAKAHE_SENTRY_ENVIRONMENT"] = sentry_environment
        env["TAKAHE_SENTRY_SAMPLE_RATE"] = str(sentry_sample_rate)
        env["TAKAHE_SENTRY_TRACES_SAMPLE_RATE"] = str(sentry_traces_sample_rate)
    if vapid_public_key and vapid_private_key:
        env["TAKAHE_VAPID_PUBLIC_KEY"] = vapid_public_key
        env["TAKAHE_VAPID_PRIVATE_KEY"] = vapid_private_key
    if cache_url:
        env["TAKAHE_CACHES_DEFAULT"] = cache_url

    return env


def validate_media_uri(media_uri: str) -> bool:
    """Return True if the media URI is a supported scheme."""
    return media_uri.startswith((LOCAL_MEDIA_SCHEME, "s3://", "gcs://"))


def is_s3_media_uri(media_uri: str) -> bool:
    """Return True if the media URI references an S3 backend."""
    return media_uri.startswith("s3://")


def is_gcs_media_uri(media_uri: str) -> bool:
    """Return True if the media URI references a GCS backend."""
    return media_uri.startswith("gcs://")


def get_s3_secret_id(media_uri: str) -> str:
    """Return the Juju secret id embedded in an S3 media URI."""
    return media_uri.split("//", 1)[1]


def validate_s3_secret(secret: dict[str, str]) -> list[str]:
    """Return a list of missing required fields in an S3 secret."""
    required = ("access-key", "secret-key", "endpoint", "bucket")
    return [field for field in required if field not in secret]


def build_media_url(ingress_url: str) -> str:
    """Return the public URL prefix for locally-stored media."""
    base = ingress_url.rstrip("/")
    return f"{base}/media/"


def build_dsn(
    username: str,
    password: str,
    endpoints: str,
    database: str = DB_NAME,
    connect_timeout: int = 10,
    ssl_mode: str = "",
    ssl_root_cert: str = "",
) -> str:
    """Return a PostgreSQL DSN from the data-platform relation values."""
    dsn = f"postgresql://{username}:{password}@{endpoints}/{database}?connect_timeout={connect_timeout}"
    if ssl_mode:
        dsn += f"&sslmode={ssl_mode}"
    if ssl_root_cert:
        dsn += f"&sslrootcert={ssl_root_cert}"
    return dsn


def parse_remote_timeout(value: str) -> float | tuple[float, float, float, float]:
    """Parse the remote-timeout config value into a float or tuple."""
    parts = [p.strip() for p in value.split(",")]
    if len(parts) == 1:
        return float(parts[0])
    if len(parts) == 4:
        return tuple(float(p) for p in parts)  # type: ignore[return-value]
    raise ValueError(
        "remote-timeout must be a single float or a comma-separated tuple of four floats"
    )


def comma_split(value: str) -> list[str]:
    """Split a comma-separated config value into a list, filtering empty items."""
    return [item.strip() for item in value.split(",") if item.strip()]


def build_metrics_exporter_script(port: int = 9100, database: str = DB_NAME) -> str:
    """Return the source of the operational metrics exporter served by the workload."""
    return textwrap.dedent(
        f"""\
        #!/usr/bin/env python3
        # Generated by the takahe-k8s charm. Do not edit manually.

        import os
        import sys
        import threading
        import time
        from http.server import BaseHTTPRequestHandler, HTTPServer
        from urllib.parse import urlparse

        import psycopg2

        PORT = {port}
        DBNAME = {database!r}

        _queries = {{
            "takahe_users_total": "SELECT count(*) FROM users_user",
            "takahe_identities_total": "SELECT count(*) FROM users_identity",
            "takahe_posts_total": "SELECT count(*) FROM activities_post",
            "takahe_posts_outdated_total": "SELECT count(*) FROM activities_post WHERE state = 'outdated'",
            "takahe_domains_total": "SELECT count(*) FROM users_domain",
            "takahe_invites_total": "SELECT count(*) FROM users_invite",
            "takahe_follows_total": "SELECT count(*) FROM users_follow",
            "takahe_inbound_messages_total": "SELECT count(*) FROM activities_postinteraction WHERE type = 'like'",
        }}

        _metrics = {{}}
        _lock = threading.Lock()


        def dsn():
            server = os.environ.get("TAKAHE_DATABASE_SERVER", "")
            parsed = urlparse(server)
            if not parsed.scheme:
                return None
            dbname = parsed.path.lstrip("/") or DBNAME
            query = parsed.query
            sslmode = ""
            sslrootcert = ""
            if query:
                params = dict(p.split("=", 1) for p in query.split("&") if "=" in p)
                sslmode = params.get("sslmode", "")
                sslrootcert = params.get("sslrootcert", "")
            result = f"dbname={{dbname}} user={{parsed.username}} password={{parsed.password}} host={{parsed.hostname}} port={{parsed.port or 5432}}"
            if sslmode:
                result += f" sslmode={{sslmode}}"
            if sslrootcert:
                result += f" sslrootcert={{sslrootcert}}"
            return result


        def refresh_metrics():
            conn_str = dsn()
            if not conn_str:
                return
            try:
                conn = psycopg2.connect(conn_str, connect_timeout=5)
            except Exception as exc:  # noqa: BLE001
                with _lock:
                    _metrics["takahe_exporter_errors_total"] = (1, "error=\"connection\"")
                print(f"metrics exporter: could not connect: {{exc}}", file=sys.stderr)
                return
            try:
                with conn.cursor() as cur:
                    for name, query in _queries.items():
                        try:
                            cur.execute(query)
                            value = cur.fetchone()[0]
                            with _lock:
                                _metrics[name] = (value, "")
                        except Exception as exc:  # noqa: BLE001
                            print(f"metrics exporter: query {{name}} failed: {{exc}}", file=sys.stderr)
                with _lock:
                    _metrics["takahe_exporter_errors_total"] = (0, "")
            finally:
                conn.close()


        def metrics_text():
            lines = []
            with _lock:
                for name, (value, labels) in _metrics.items():
                    metric_name = name.replace("-", "_")
                    lines.append(f"# HELP {{metric_name}} Operational metric from takahe-k8s")
                    lines.append(f"# TYPE {{metric_name}} gauge")
                    if labels:
                        lines.append(f"{{metric_name}}{{{{labels}}}} {{value}}")
                    else:
                        lines.append(f"{{metric_name}} {{value}}")
            return "\\n".join(lines) + "\\n"


        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/metrics":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain; version=0.0.4")
                    self.end_headers()
                    self.wfile.write(metrics_text().encode())
                else:
                    self.send_response(404)
                    self.end_headers()

            def log_message(self, fmt, *args):
                print(fmt % args)


        def main():
            refresh_metrics()
            threading.Thread(target=lambda: [time.sleep(15) or refresh_metrics() for _ in iter(int, 1)], daemon=True).start()
            server = HTTPServer(("0.0.0.0", PORT), Handler)
            print(f"Takahē metrics exporter listening on port {{PORT}}")
            server.serve_forever()


        if __name__ == "__main__":
            main()
        """
    )


def container_layer(
    service_name: str,
    summary: str,
    command: str,
    environment: dict[str, str],
    **extra: Any,
) -> dict[str, Any]:
    """Return a Pebble layer dictionary for a single service."""
    service: dict[str, Any] = {
        "override": "replace",
        "summary": summary,
        "command": command,
        "startup": "enabled",
        "environment": environment,
    }
    service.update(extra)
    return {
        "summary": summary,
        "description": "Service for Takahē ActivityPub instance",
        "services": {service_name: service},
    }

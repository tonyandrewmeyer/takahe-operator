#!/usr/bin/env python3
# Copyright 2024 Tony Meyer
# See LICENSE file for licensing details.

"""Charm the Takahē instance."""

from __future__ import annotations

import logging
import random
import secrets
import string
import typing

import ops
from charms.data_platform_libs.v0.database_requires import (
    DatabaseCreatedEvent,
    DatabaseRequires,
)
from charms.grafana_k8s.v0.grafana_dashboard import GrafanaDashboardProvider
from charms.loki_k8s.v1.loki_push_api import LogForwarder
from charms.prometheus_k8s.v0.prometheus_scrape import MetricsEndpointProvider
from charms.traefik_k8s.v2.ingress import IngressPerAppReadyEvent, IngressPerAppRequirer

import takahe

logger = logging.getLogger(__name__)

SECRET_KEY_LABEL = "takahe-secret-key"
VAPID_SECRET_LABEL = "takahe-vapid-keys"
ADMIN_SECRET_LABEL = "takahe-admin-credentials"


class TakahēOperatorCharm(ops.CharmBase):
    """Charm the Takahē instance."""

    def __init__(self, framework: ops.Framework):
        super().__init__(framework)

        # Core lifecycle observers.
        framework.observe(self.on.install, self._on_install)
        framework.observe(self.on.upgrade_charm, self._on_upgrade_charm)
        framework.observe(self.on.config_changed, self._on_config_changed)
        framework.observe(self.on.secret_changed, self._on_secret_changed)
        framework.observe(self.on.collect_unit_status, self._on_collect_status)

        # Container observers.
        framework.observe(self.on[takahe.WEB_SERVICE_NAME].pebble_ready, self._on_pebble_ready)
        framework.observe(
            self.on[takahe.BACKGROUND_SERVICE_NAME].pebble_ready, self._on_pebble_ready
        )
        framework.observe(self.on[takahe.METRICS_SERVICE_NAME].pebble_ready, self._on_pebble_ready)

        # Peer relation for secret sharing across units.
        framework.observe(self.on.takahe_peer_relation_created, self._on_peer_relation_created)

        # Database relation.
        self.database = DatabaseRequires(
            self, relation_name="database", database_name=takahe.DB_NAME
        )
        framework.observe(self.database.on.database_created, self._on_database_created)
        framework.observe(self.database.on.endpoints_changed, self._on_database_endpoints_changed)

        # Ingress relation.
        self.ingress = IngressPerAppRequirer(self, port=8001)
        framework.observe(self.ingress.on.ready, self._on_ingress_ready)

        # Cache relation (optional, manual handling).
        framework.observe(self.on.cache_relation_changed, self._on_cache_relation_changed)
        framework.observe(self.on.cache_relation_broken, self._on_cache_relation_broken)
        framework.observe(self.on.cache_relation_departed, self._on_cache_relation_broken)

        # Actions.
        framework.observe(self.on.add_superuser_action, self._on_add_superuser_action)
        framework.observe(self.on.cycle_secret_key_action, self._on_cycle_secret_key)
        framework.observe(self.on.generate_vapid_keys_action, self._on_generate_vapid_keys)
        framework.observe(self.on.prune_posts_action, self._on_prune_posts_action)
        framework.observe(self.on.prune_identities_action, self._on_prune_identities_action)
        framework.observe(self.on.migrate_action, self._on_migrate_action)
        framework.observe(self.on.get_admin_password_action, self._on_get_admin_password_action)

        # Observability integrations.
        self._log_forwarder = LogForwarder(self, relation_name="log-proxy")
        self._metrics_endpoint = MetricsEndpointProvider(
            self,
            relation_name="metrics-endpoint",
            jobs=[{"static_configs": [{"targets": ["*:9100"]}]}],
            refresh_event=self.on.config_changed,
        )
        self._grafana_dashboards = GrafanaDashboardProvider(
            self, relation_name="grafana-dashboard"
        )

    # ------------------------------------------------------------------
    # Config helpers
    # ------------------------------------------------------------------

    def _config_str(self, key: str, default: str = "") -> str:
        return str(self.config.get(key, default))

    def _config_int(self, key: str, default: int = 0) -> int:
        """Return a config value as an integer."""
        return int(self.config.get(key, default))

    def _config_bool(self, key: str, default: bool = False) -> bool:
        """Return a config value as a boolean."""
        return bool(self.config.get(key, default))

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def peers(self) -> ops.Relation | None:
        """Fetch the peer relation."""
        return self.model.get_relation("takahe-peer")

    @property
    def peer_app_data(self) -> ops.RelationDataContent:
        """Return the peer relation application data bag, or an empty dict proxy."""
        if not self.peers:
            return {}  # type: ignore[return-value]
        return self.peers.data[self.app]

    @property
    def secret_key_secret_id(self) -> str | None:
        """Return the Juju secret id holding the Django secret key."""
        return self.peer_app_data.get("secret-id")

    @property
    def vapid_secret_id(self) -> str | None:
        """Return the Juju secret id holding the VAPID keys."""
        return self.peer_app_data.get("vapid-secret-id")

    @property
    def admin_secret_id(self) -> str | None:
        """Return the Juju secret id holding the admin credentials."""
        return self.peer_app_data.get("admin-secret-id")

    @property
    def dsn(self) -> str:
        """The string used to connect to the related PostgreSQL database."""
        if "database" not in self.model.relations or not self.model.relations["database"]:
            logger.debug("Cannot get DSN: relation is not ready.")
            return ""
        relation = self.model.relations["database"][0]
        raw_data = typing.cast(
            dict[int, dict[str, str]],
            self.database.fetch_relation_data(),  # type: ignore[no-any-return]
        )
        data = raw_data.get(relation.id, {})
        db_user = data.get("username") or ""
        db_password = data.get("password") or ""
        db_host = data.get("endpoints") or ""
        if not all((db_user, db_password, db_host)):
            logger.debug("Cannot get DSN: DB credentials not yet available.")
            return ""
        ssl_mode = self._config_str("db-ssl-mode")
        tls_ca = data.get("tls-ca", "")
        return takahe.build_dsn(
            username=db_user,
            password=db_password,
            endpoints=db_host,
            database=takahe.DB_NAME,
            connect_timeout=self._config_int("db-connect-timeout", 10),
            ssl_mode=ssl_mode,
            ssl_root_cert=tls_ca if ssl_mode in ("verify-ca", "verify-full") else "",
        )

    @property
    def ingress_url(self) -> str | None:
        """The public URL assigned by the ingress relation."""
        if not self.ingress.is_ready():
            return None
        return self.ingress.url

    @property
    def cache_url(self) -> str | None:
        """Redis connection URL from the optional cache relation."""
        cache = self.model.get_relation("cache")
        if not cache or not cache.app:
            return None
        data = cache.data[cache.app]
        host = data.get("hostname") or data.get("host")
        port = data.get("port", "6379")
        if not host:
            return None
        password = data.get("password")
        if password:
            return f"redis://:{password}@{host}:{port}/0"
        return f"redis://{host}:{port}/0"

    @property
    def _s3_secret(self) -> dict[str, str] | None:
        """Return the validated S3 media secret, or None if unavailable."""
        media_uri = self._config_str("media-uri")
        if not takahe.is_s3_media_uri(media_uri):
            return None
        secret_id = takahe.get_s3_secret_id(media_uri)
        try:
            secret = self.model.get_secret(id=secret_id).get_content()
        except ops.SecretNotFoundError:
            return None
        missing = takahe.validate_s3_secret(secret)
        if missing:
            logger.warning("S3 secret is missing fields: %s", missing)
            return None
        return secret

    @property
    def _media_backend(self) -> str:
        """Return the resolved media backend URI for Takahē."""
        media_uri = self._config_str("media-uri")
        if takahe.is_s3_media_uri(media_uri):
            secret = self._s3_secret
            if secret is None:
                return ""
            return takahe.parse_s3_media_uri(media_uri, secret)
        if takahe.is_gcs_media_uri(media_uri):
            return takahe.parse_gcs_media_uri(media_uri)
        return media_uri

    @property
    def _takahē_env(self) -> dict[str, str]:
        """Return the complete environment for Takahē containers."""
        if not self.peers:
            return {}
        secret_id = self.secret_key_secret_id
        if not secret_id:
            return {}
        try:
            secret = self.model.get_secret(id=secret_id).get_content(refresh=True)
        except ops.SecretNotFoundError:
            return {}
        secret_key = secret.get(SECRET_KEY_LABEL, "")
        if not secret_key:
            return {}

        media_backend = self._media_backend
        if not media_backend:
            return {}

        main_domain = self._config_str("main-domain")
        email_from = self._config_str("email-from") or f"takahē@{main_domain}"
        auto_admin_email = self._config_str("auto-admin-email") or f"takahē@{main_domain}"

        media_root = ""
        media_url = ""
        if media_backend == takahe.LOCAL_MEDIA_SCHEME:
            storages = self.model.storages.get("local-media")
            if not storages:
                return {}
            media_root = str(storages[0].location)
            ingress_url = self.ingress_url
            if ingress_url:
                media_url = takahe.build_media_url(ingress_url)
            else:
                return {}

        vapid_public_key = ""
        vapid_private_key = ""
        vapid_secret_id = self.vapid_secret_id
        if vapid_secret_id:
            try:
                vapid_secret = self.model.get_secret(id=vapid_secret_id).get_content(refresh=True)
                vapid_public_key = vapid_secret.get("public-key", "")
                vapid_private_key = vapid_secret.get("private-key", "")
            except ops.SecretNotFoundError:
                pass

        remote_timeout_raw = self._config_str("remote-timeout", "5.0")
        try:
            remote_timeout = takahe.parse_remote_timeout(remote_timeout_raw)
        except ValueError:
            remote_timeout = 5.0

        return takahe.build_takahe_env(
            main_domain=main_domain,
            secret_key=secret_key,
            media_backend=media_backend,
            media_root=media_root,
            media_url=media_url,
            database_server=self.dsn,
            email_server=self._config_str("email-uri", "console://localhost"),
            email_from=email_from,
            auto_admin_email=auto_admin_email,
            stator_concurrency=self._config_int("stator-concurrency", 20),
            stator_concurrency_per_model=self._config_int("stator-concurrency-per-model", 4),
            remote_prune_horizon=self._config_int("remote-prune-horizon", 90),
            remote_timeout=remote_timeout,
            debug=self._config_bool("debug", False),
            environment=self._config_str("environment", "production"),
            allowed_hosts=takahe.comma_split(self._config_str("allowed-hosts")),
            csrf_hosts=takahe.comma_split(self._config_str("csrf-hosts")),
            cors_hosts=takahe.comma_split(self._config_str("cors-hosts")),
            robots_txt_disallowed_user_agents=takahe.comma_split(
                self._config_str("robots-txt-disallowed-user-agents")
            ),
            media_max_image_filesize_mb=self._config_int("media-max-image-filesize-mb", 10),
            avatar_max_image_filesize_kb=self._config_int("avatar-max-image-filesize-kb", 1000),
            emoji_max_image_filesize_kb=self._config_int("emoji-max-image-filesize-kb", 200),
            search_enabled=self._config_bool("search-enabled", True),
            allow_user_migration=self._config_bool("allow-user-migration", False),
            error_emails=takahe.comma_split(self._config_str("error-emails")),
            sentry_dsn=self._config_str("sentry-dsn"),
            sentry_environment=self._config_str("sentry-environment", "production"),
            sentry_sample_rate=self._config_int("sentry-sample-rate", 1),
            sentry_traces_sample_rate=self._config_int("sentry-traces-sample-rate", 0),
            vapid_public_key=vapid_public_key,
            vapid_private_key=vapid_private_key,
            cache_url=self.cache_url or "",
        )

    # ------------------------------------------------------------------
    # Event handlers
    # ------------------------------------------------------------------

    def _on_install(self, event: ops.InstallEvent) -> None:
        if not self.unit.is_leader():
            logger.debug("Non-leader doesn't need to handle install.")
            return
        if not self.peers:
            logger.debug("Waiting for peer relation before creating secrets.")
            return
        self._ensure_secret_key()

    def _on_peer_relation_created(self, event: ops.RelationCreatedEvent) -> None:
        if not self.unit.is_leader():
            logger.debug("Non-leader doesn't need to handle peer-relation-created.")
            return
        self._ensure_secret_key()

    def _on_config_changed(self, event: ops.ConfigChangedEvent) -> None:
        self._replan_all(event)

    def _on_secret_changed(self, event: ops.SecretChangedEvent) -> None:
        self._replan_all(event)

    def _on_pebble_ready(self, event: ops.PebbleReadyEvent) -> None:
        container = event.workload
        if container.name == takahe.METRICS_SERVICE_NAME:
            self._push_metrics_exporter(container)
        try:
            self._replan_container(container)
        except ops.pebble.ConnectionError:
            self.unit.status = ops.WaitingStatus(f"Unable to connect to {container.name}")
            event.defer()
        except ops.pebble.ChangeError as exc:
            self.unit.status = ops.BlockedStatus(f"Could not start {container.name}: {exc}")
            event.defer()

    def _on_database_created(self, event: DatabaseCreatedEvent) -> None:
        self._run_migration("Creating database tables...", event)

    def _on_database_endpoints_changed(self, event: ops.EventBase) -> None:
        self._replan_all(event)

    def _on_ingress_ready(self, event: IngressPerAppReadyEvent) -> None:
        logger.info("Ingress ready: %s", event.url)
        self._replan_all(event)

    def _on_cache_relation_changed(self, event: ops.RelationChangedEvent) -> None:
        self._replan_all(event)

    def _on_cache_relation_broken(self, event: ops.RelationBrokenEvent) -> None:
        self._replan_all(event)

    def _on_upgrade_charm(self, event: ops.UpgradeCharmEvent) -> None:
        self._run_migration("Upgrading database tables...", event)

    def _on_collect_status(self, event: ops.CollectStatusEvent) -> None:
        # Default to active; add more specific statuses below as needed.
        event.add_status(ops.ActiveStatus())

        if not self._config_str("main-domain"):
            event.add_status(ops.BlockedStatus("Please set the main domain with `juju config`"))
        elif self._config_str("main-domain") == "example.com":
            event.add_status(ops.BlockedStatus("example.com is not a valid main domain"))

        media_uri = self._config_str("media-uri")
        if not takahe.validate_media_uri(media_uri):
            event.add_status(ops.BlockedStatus("Invalid 'media-uri' config value"))
        elif takahe.is_s3_media_uri(media_uri) and self._s3_secret is None:
            event.add_status(ops.BlockedStatus("Waiting for S3 user secret"))

        try:
            takahe.parse_remote_timeout(self._config_str("remote-timeout", "5.0"))
        except ValueError:
            event.add_status(ops.BlockedStatus("Invalid 'remote-timeout' config value"))

        if self.model.storages:
            if "media-cache" not in self.model.storages:
                event.add_status(ops.WaitingStatus("Waiting for media-cache"))
            if media_uri == takahe.LOCAL_MEDIA_SCHEME and "local-media" not in self.model.storages:
                event.add_status(ops.WaitingStatus("Waiting for local-media"))
        else:
            event.add_status(ops.WaitingStatus("Waiting for storage"))

        if not self.peers:
            event.add_status(ops.WaitingStatus("Waiting for peer relation"))
        elif not self.secret_key_secret_id:
            event.add_status(ops.BlockedStatus("Waiting for secret key"))

        if not self.dsn:
            event.add_status(ops.WaitingStatus("Waiting for database relation"))

        if not self.ingress.is_ready():
            event.add_status(ops.WaitingStatus("Waiting for ingress"))

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def _on_add_superuser_action(self, event: ops.ActionEvent) -> None:
        container = self.unit.get_container(takahe.BACKGROUND_SERVICE_NAME)
        env = self._takahē_env.copy()
        if not env:
            event.fail("Takahē is not yet configured.")
            return
        password = self._generate_password(32)
        env["DJANGO_SUPERUSER_USERNAME"] = event.params["username"]
        env["DJANGO_SUPERUSER_PASSWORD"] = password
        env["DJANGO_SUPERUSER_EMAIL"] = event.params["email"]
        try:
            manage = container.exec(
                ["python3", "manage.py", "createsuperuser", "--no-input"],
                working_dir="/takahe",
                environment=env,
            )
            out, err = manage.wait_output()
            logger.info("Add superuser: %r, %r", out, err)
        except ops.pebble.ConnectionError:
            event.fail("Unable to connect to container.")
            return
        except ops.pebble.ExecError as exc:  # type: ignore[unknownVariableType]
            logger.error("Unable to create super-user: %s", exc)  # type: ignore[arg-type]
            event.fail("Unable to add user.")
            return

        secret_id = self._ensure_admin_secret(event.params["username"], password)
        event.set_results({"initial-password": password, "secret-id": secret_id or ""})

    def _on_get_admin_password_action(self, event: ops.ActionEvent) -> None:
        secret_id = self.admin_secret_id
        if not secret_id:
            event.fail("No admin credentials have been stored yet.")
            return
        try:
            secret = self.model.get_secret(id=secret_id).get_content()
        except ops.SecretNotFoundError:
            event.fail("Stored admin credentials could not be found.")
            return
        event.set_results(
            {
                "username": secret.get("username", ""),
                "password": secret.get("password", ""),
            }
        )

    def _on_cycle_secret_key(self, event: ops.ActionEvent) -> None:
        if not self.unit.is_leader():
            event.fail("Please run this action on the leader unit.")
            return
        secret_id = self.secret_key_secret_id
        if not secret_id:
            event.fail("No secret key has been created yet.")
            return
        try:
            secret = self.model.get_secret(id=secret_id)
        except ops.SecretNotFoundError:
            event.fail("Secret key is being created; try again later.")
            return
        secret.set_content({SECRET_KEY_LABEL: self._generate_secret_key()})
        event.set_results({"result": "success"})

    def _on_generate_vapid_keys(self, event: ops.ActionEvent) -> None:
        if not self.unit.is_leader():
            event.fail("Please run this action on the leader unit.")
            return
        if not self.peers:
            event.fail("Peer relation is not yet available.")
            return
        public_key, private_key = self._generate_vapid_keys()
        secret = self.unit.add_secret(
            {"public-key": public_key, "private-key": private_key},
            label=f"{self.app.name}-vapid-keys",
            description="VAPID keys for Takahē Web Push notifications",
        )
        if not secret.id:
            event.fail("Failed to create VAPID secret.")
            return
        self.peer_app_data["vapid-secret-id"] = secret.id
        # Replan so the new keys are picked up.
        self._replan_all(event)
        event.set_results({"public-key": public_key, "secret-id": secret.id})

    def _on_prune_posts_action(self, event: ops.ActionEvent) -> None:
        env = self._takahē_env.copy()
        if not env:
            event.fail("Takahē is not yet configured.")
            return
        if "horizon" in event.params:
            env["TAKAHE_REMOTE_PRUNE_HORIZON"] = str(event.params["horizon"])
        self._run_management_command("python3", "manage.py", "pruneposts", event=event, env=env)
        event.set_results({})

    def _on_prune_identities_action(self, event: ops.ActionEvent) -> None:
        env = self._takahē_env.copy()
        if not env:
            event.fail("Takahē is not yet configured.")
            return
        if "horizon" in event.params:
            env["TAKAHE_REMOTE_PRUNE_HORIZON"] = str(event.params["horizon"])
        self._run_management_command(
            "python3", "manage.py", "pruneidentities", event=event, env=env
        )
        event.set_results({})

    def _on_migrate_action(self, event: ops.ActionEvent) -> None:
        env = self._takahē_env.copy()
        if not env:
            event.fail("Takahē is not yet configured.")
            return
        self._run_management_command("python3", "manage.py", "migrate", event=event, env=env)
        event.set_results({})

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _generate_secret_key(length: int = 128) -> str:
        """Return a random sequence of characters suitable for a Django secret key."""
        choice = random.SystemRandom().choice
        return "".join(choice(string.ascii_letters + string.digits) for _ in range(length))

    @staticmethod
    def _generate_password(length: int = 32) -> str:
        """Return a random password."""
        alphabet = string.ascii_letters + string.digits + "!@#$%^&*-_+="
        return "".join(secrets.choice(alphabet) for _ in range(length))

    @staticmethod
    def _generate_vapid_keys() -> tuple[str, str]:
        """Generate a VAPID key pair for Web Push notifications."""
        import base64

        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec

        private_key = ec.generate_private_key(ec.SECP256R1())
        private_bytes = private_key.private_numbers().private_value.to_bytes(32, "big")
        public_bytes = private_key.public_key().public_bytes(
            encoding=serialization.Encoding.X962,
            format=serialization.PublicFormat.UncompressedPoint,
        )
        private_b64 = base64.urlsafe_b64encode(private_bytes).decode("ascii").rstrip("=")
        public_b64 = base64.urlsafe_b64encode(public_bytes).decode("ascii").rstrip("=")
        return public_b64, private_b64

    def _ensure_secret_key(self) -> None:
        """Generate a secret key for Takahē and store it as a Juju secret."""
        if not self.peers:
            logger.warning("Cannot add secret key before peer relation exists.")
            return
        if self.secret_key_secret_id:
            logger.debug("Secret key already exists.")
            return
        secret_key = self._generate_secret_key()
        secret = self.unit.add_secret(
            {SECRET_KEY_LABEL: secret_key},
            label=f"{self.app.name}-secret-key",
            description="Django secret key for Takahē",
        )
        if not secret.id:
            logger.warning("Juju secret is missing ID")
            return
        self.peer_app_data["secret-id"] = secret.id
        logger.debug("Set Takahē secret key, id %s", secret.id)

    def _ensure_admin_secret(self, username: str, password: str) -> str | None:
        """Store admin credentials in a Juju secret and return the secret id."""
        if not self.peers:
            return None
        secret_id = self.admin_secret_id
        if secret_id:
            try:
                secret = self.model.get_secret(id=secret_id)
                secret.set_content({"username": username, "password": password})
                return secret_id
            except ops.SecretNotFoundError:
                pass
        secret = self.unit.add_secret(
            {"username": username, "password": password},
            label=f"{self.app.name}-admin-credentials",
            description="Credentials for the Takahē superuser created by the charm",
        )
        if not secret.id:
            return None
        self.peer_app_data["admin-secret-id"] = secret.id
        return secret.id

    def _run_migration(self, maintenance_message: str, event: ops.EventBase) -> None:
        """Run ``manage.py migrate`` and replan services."""
        self.unit.status = ops.MaintenanceStatus(maintenance_message)
        env = self._takahē_env.copy()
        if not env:
            logger.info("Cannot run migration yet; deferring.")
            event.defer()
            return
        try:
            self._run_management_command("python3", "manage.py", "migrate", event=event, env=env)
        except ops.pebble.ConnectionError:
            self.unit.status = ops.WaitingStatus(
                f"Unable to connect to {takahe.BACKGROUND_SERVICE_NAME}"
            )
            event.defer()
            return
        self._replan_all(event)

    def _run_management_command(
        self,
        *command: str,
        event: ops.EventBase,
        env: dict[str, str],
        working_dir: str = "/takahe",
    ) -> None:
        """Run a Django management command in the background container."""
        container = self.unit.get_container(takahe.BACKGROUND_SERVICE_NAME)
        try:
            process = container.exec(list(command), working_dir=working_dir, environment=env)
            out, err = process.wait_output()
            logger.info("Management command %r: %r, %r", command, out, err)
        except ops.pebble.ConnectionError:
            self.unit.status = ops.WaitingStatus(
                f"Unable to connect to {takahe.BACKGROUND_SERVICE_NAME}"
            )
            event.defer()
            raise
        except ops.pebble.ExecError as exc:  # type: ignore[unknownVariableType]
            logger.error("Management command %r failed: %s", command, exc)  # type: ignore[arg-type]
            if isinstance(event, ops.ActionEvent):
                event.fail(f"Command failed: {exc}")
            else:
                self.unit.status = ops.BlockedStatus(
                    f"Management command {command[-1]} failed: {exc}"
                )
                event.defer()
            raise

    def _push_metrics_exporter(self, container: ops.Container) -> None:
        """Push the operational metrics exporter script into the metrics container."""
        if not container.can_connect():
            return
        script = takahe.build_metrics_exporter_script()
        container.push("/takahe/metrics_exporter.py", script, make_dirs=True, permissions=0o755)

    def _replan_all(self, event: ops.EventBase) -> None:
        """Replan all workload containers."""
        for container_name in (takahe.BACKGROUND_SERVICE_NAME, takahe.WEB_SERVICE_NAME):
            if container_name not in self.meta.containers:
                continue
            try:
                container = self.unit.get_container(container_name)
            except (ops.model.ModelError, RuntimeError):
                continue
            try:
                self._replan_container(container)
            except ops.pebble.ConnectionError:
                self.unit.status = ops.WaitingStatus(f"Unable to connect to {container_name}")
                event.defer()
                return
            except ops.pebble.ChangeError as exc:
                self.unit.status = ops.BlockedStatus(f"Could not start {container_name}: {exc}")
                event.defer()
                return

        if takahe.METRICS_SERVICE_NAME not in self.meta.containers:
            return
        try:
            metrics_container = self.unit.get_container(takahe.METRICS_SERVICE_NAME)
        except (ops.model.ModelError, RuntimeError):
            return
        self._push_metrics_exporter(metrics_container)
        try:
            self._replan_container(metrics_container)
        except ops.pebble.ConnectionError:
            self.unit.status = ops.WaitingStatus(
                f"Unable to connect to {takahe.METRICS_SERVICE_NAME}"
            )
            event.defer()
            return
        except ops.pebble.ChangeError as exc:
            self.unit.status = ops.BlockedStatus(
                f"Could not start {takahe.METRICS_SERVICE_NAME}: {exc}"
            )
            event.defer()
            return

    def _replan_container(self, container: ops.Container) -> None:
        """Replan a single container's Pebble layer."""
        env = self._takahē_env
        if not env and container.name != takahe.METRICS_SERVICE_NAME:
            logger.debug("Not replanning %s: environment not ready.", container.name)
            return

        if container.name == takahe.WEB_SERVICE_NAME:
            layer = takahe.container_layer(
                takahe.WEB_SERVICE_NAME,
                takahe.WEB_SERVICE_SUMMARY,
                takahe.build_gunicorn_command(
                    workers=self._config_int("web-workers", 4),
                    threads=self._config_int("web-threads", 1),
                    timeout=self._config_int("web-timeout", 30),
                ),
                env,
            )
        elif container.name == takahe.BACKGROUND_SERVICE_NAME:
            layer = takahe.container_layer(
                takahe.BACKGROUND_SERVICE_NAME,
                takahe.BACKGROUND_SERVICE_SUMMARY,
                takahe.build_stator_command(),
                env,
            )
        elif container.name == takahe.METRICS_SERVICE_NAME:
            metrics_env = {"TAKAHE_DATABASE_SERVER": self.dsn}
            layer = takahe.container_layer(
                takahe.METRICS_SERVICE_NAME,
                takahe.METRICS_SERVICE_SUMMARY,
                takahe.build_metrics_command(),
                metrics_env,
            )
        else:
            logger.warning("Unknown container: %s", container.name)
            return

        new_layer = layer.get("services", {})
        plan = container.get_plan().to_dict().get("services", {})
        if plan.get(container.name) == new_layer.get(container.name):
            logger.debug("Plan for %s is unchanged.", container.name)
            return
        container.add_layer(
            container.name,
            ops.pebble.Layer(typing.cast(ops.pebble.LayerDict, layer)),
            combine=True,
        )
        logger.info("Added updated layer %r to Pebble plan.", container.name)
        container.replan()
        logger.info("Updated services for %s.", container.name)

        if container.name == takahe.BACKGROUND_SERVICE_NAME:
            self._set_workload_version()

    def _set_workload_version(self) -> None:
        """Set the workload version from the running Takahē image."""
        version = self._get_workload_version()
        if version:
            self.unit.set_workload_version(version)

    def _get_workload_version(self) -> str:
        """Get the version of Takahē installed in the containers."""
        logger.debug("Getting the workload version.")
        container = self.unit.get_container(takahe.BACKGROUND_SERVICE_NAME)
        try:
            python = container.exec(
                ["python", "-c", "import takahe;print(takahe.__version__)"],
                working_dir="/takahe",
            )
            return python.wait_output()[0].strip()
        except (ops.pebble.APIError, ops.pebble.ExecError) as exc:  # type: ignore[unknownVariableType]
            logger.warning("Unable to get version from Takahē: %s", exc)  # type: ignore[arg-type]
            return ""


if __name__ == "__main__":  # pragma: nocover
    ops.main(TakahēOperatorCharm)  # type: ignore

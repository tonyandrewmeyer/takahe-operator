#!/usr/bin/env python3
# Copyright 2024 Tony Meyer
# See LICENSE file for licensing details.

"""Unit tests for the Takahē charm."""

import ops
import pytest
import yaml
from ops import testing

import takahe
from charm import SECRET_KEY_LABEL, TakahēOperatorCharm


def _read_charmcraft() -> dict:
    with open("charmcraft.yaml") as f:
        return yaml.safe_load(f)


@pytest.fixture
def ctx():
    charmcraft = _read_charmcraft()
    return testing.Context(
        TakahēOperatorCharm,
        meta=charmcraft,
    )


def _secret() -> testing.Secret:
    return testing.Secret(
        {"takahe-secret-key": "old-secret"},
        latest_content={SECRET_KEY_LABEL: "friend"},
        id="secret:1234",
        owner="unit",
    )


def _peer_relation(secret: testing.Secret | None = None) -> testing.PeerRelation:
    local_app_data = {"secret-id": secret.id} if secret else {}
    return testing.PeerRelation("takahe-peer", "takahe-peer", local_app_data=local_app_data)


def _database_relation() -> testing.Relation:
    return testing.Relation(
        "database",
        "postgresql_client",
        remote_app_data={
            "database": "takahē",
            "username": "USER",
            "password": "PASS",
            "endpoints": "db.local:8000",
        },
    )


def _ingress_relation(url: str = "https://aotearoa.dev") -> testing.Relation:
    return testing.Relation(
        "ingress",
        "ingress",
        remote_app_data={"ingress": '{"url": "' + url + '"}'},
    )


def _local_media_storage() -> testing.Storage:
    return testing.Storage("local-media", index=0)


def _media_cache_storage() -> testing.Storage:
    return testing.Storage("media-cache", index=0)


def _web_container() -> testing.Container:
    return testing.Container("takahe-web", can_connect=True)


def _background_container(version: str = "1.2.3") -> testing.Container:
    return testing.Container(
        "takahe-background",
        can_connect=True,
        execs={
            testing.Exec(
                command_prefix=("python", "-c", "import takahe;print(takahe.__version__)"),
                return_code=0,
                stdout=version,
            )
        },
    )


def _metrics_container() -> testing.Container:
    return testing.Container("metrics-exporter", can_connect=True)


def _all_containers(version: str = "1.2.3") -> set[testing.Container]:
    return {_web_container(), _background_container(version), _metrics_container()}


def _fully_configured_state(
    secret: testing.Secret | None = None,
) -> tuple[testing.State, testing.PeerRelation, testing.Relation, testing.Relation]:
    secret = secret or _secret()
    peer = _peer_relation(secret)
    db = _database_relation()
    ingress = _ingress_relation()
    state = testing.State(
        leader=True,
        relations={peer, db, ingress},
        containers=_all_containers(),
        storages={_local_media_storage(), _media_cache_storage()},
        secrets={secret},
        config={"main-domain": "aotearoa.dev", "media-uri": takahe.LOCAL_MEDIA_SCHEME},
    )
    return state, peer, db, ingress


def _expected_env(
    secret: testing.Secret,
    ctx: testing.Context,
    storage: testing.Storage,
    ingress_url: str = "https://aotearoa.dev",
) -> dict:
    return {
        "TAKAHE_DATABASE_SERVER": "postgresql://USER:PASS@db.local:8000/takahē?connect_timeout=10",
        "TAKAHE_SECRET_KEY": secret.latest_content[SECRET_KEY_LABEL],
        "TAKAHE_MEDIA_BACKEND": takahe.LOCAL_MEDIA_SCHEME,
        "TAKAHE_MAIN_DOMAIN": "aotearoa.dev",
        "TAKAHE_EMAIL_SERVER": "console://localhost",
        "TAKAHE_EMAIL_FROM": "takahē@aotearoa.dev",
        "TAKAHE_AUTO_ADMIN_EMAIL": "takahē@aotearoa.dev",
        "TAKAHE_STATOR_CONCURRENCY": "20",
        "TAKAHE_STATOR_CONCURRENCY_PER_MODEL": "4",
        "TAKAHE_REMOTE_PRUNE_HORIZON": "90",
        "TAKAHE_DEBUG": "false",
        "TAKAHE_ENVIRONMENT": "production",
        "TAKAHE_MEDIA_MAX_IMAGE_FILESIZE_MB": "10",
        "TAKAHE_AVATAR_MAX_IMAGE_FILESIZE_KB": "1000",
        "TAKAHE_EMOJI_MAX_IMAGE_FILESIZE_KB": "200",
        "TAKAHE_SEARCH": "true",
        "TAKAHE_ALLOW_USER_MIGRATION": "false",
        "TAKAHE_USE_PROXY_HEADERS": "true",
        "TAKAHE_REMOTE_TIMEOUT": "5.0",
        "TAKAHE_MEDIA_ROOT": str(storage.get_filesystem(ctx)),
        "TAKAHE_MEDIA_URL": f"{ingress_url}/media/",
    }


class TestLifecycle:
    def test_start(self, ctx):
        out = ctx.run(ctx.on.start(), testing.State())
        assert out.unit_status.name == "blocked"

    def test_install_non_leader(self, ctx):
        out = ctx.run(ctx.on.install(), testing.State(leader=False))
        assert out.unit_status.name == "blocked"

    def test_install_leader_creates_secret(self, ctx):
        peer = _peer_relation()
        out = ctx.run(ctx.on.install(), testing.State(leader=True, relations={peer}))
        assert out.unit_status.name == "blocked"
        out_peer = out.get_relation(peer.id)
        secret_id = out_peer.local_app_data["secret-id"]
        secret = out.get_secret(id=secret_id)
        assert len(secret.tracked_content[SECRET_KEY_LABEL]) == 128

    def test_peer_relation_created_creates_secret(self, ctx):
        peer = _peer_relation()
        out = ctx.run(ctx.on.relation_created(peer), testing.State(leader=True, relations={peer}))
        out_peer = out.get_relation(peer.id)
        secret_id = out_peer.local_app_data["secret-id"]
        secret = out.get_secret(id=secret_id)
        assert len(secret.tracked_content[SECRET_KEY_LABEL]) == 128

    def test_config_changed_replans_containers(self, ctx):
        secret = _secret()
        state, _, _, _ = _fully_configured_state(secret)
        out = ctx.run(ctx.on.config_changed(), state)
        web = out.get_container("takahe-web")
        bg = out.get_container("takahe-background")
        assert web.service_statuses["takahe-web"] == ops.pebble.ServiceStatus.ACTIVE
        assert bg.service_statuses["takahe-background"] == ops.pebble.ServiceStatus.ACTIVE


class TestPebble:
    def test_pebble_ready_web(self, ctx):
        secret = _secret()
        state, _, _, _ = _fully_configured_state(secret)
        out = ctx.run(ctx.on.pebble_ready(state.get_container("takahe-web")), state)
        container = out.get_container("takahe-web")
        plan = container.plan
        assert plan.services["takahe-web"].command.startswith("gunicorn")
        assert plan.services["takahe-web"].environment == _expected_env(
            secret, ctx, out.get_storage("local-media")
        )
        assert container.service_statuses["takahe-web"] == ops.pebble.ServiceStatus.ACTIVE

    def test_pebble_ready_background_sets_version(self, ctx):
        secret = _secret()
        state, _, _, _ = _fully_configured_state(secret)
        out = ctx.run(ctx.on.pebble_ready(state.get_container("takahe-background")), state)
        container = out.get_container("takahe-background")
        plan = container.plan
        assert plan.services["takahe-background"].command == "python3 manage.py runstator"
        assert container.service_statuses["takahe-background"] == ops.pebble.ServiceStatus.ACTIVE
        assert out.workload_version == "1.2.3"

    def test_pebble_ready_metrics_pushes_script(self, ctx):
        secret = _secret()
        state, _, _, _ = _fully_configured_state(secret)
        out = ctx.run(ctx.on.pebble_ready(state.get_container("metrics-exporter")), state)
        container = out.get_container("metrics-exporter")
        fs = container.get_filesystem(ctx)
        assert (fs / "takahe" / "metrics_exporter.py").exists()
        plan = container.plan
        assert plan.services["metrics-exporter"].command == "python3 /takahe/metrics_exporter.py"
        assert container.service_statuses["metrics-exporter"] == ops.pebble.ServiceStatus.ACTIVE

    def test_pebble_ready_no_connect_deferred(self, ctx):
        secret = _secret()
        peer = _peer_relation(secret)
        db = _database_relation()
        ingress = _ingress_relation()
        container = testing.Container("takahe-web")
        state = testing.State(
            leader=True,
            relations={peer, db, ingress},
            containers={container, _background_container(), _metrics_container()},
            storages={_local_media_storage(), _media_cache_storage()},
            secrets={secret},
            config={"main-domain": "aotearoa.dev", "media-uri": takahe.LOCAL_MEDIA_SCHEME},
        )
        out = ctx.run(ctx.on.pebble_ready(container), state)
        assert out.deferred[0].name == "takahe_web_pebble_ready"


class TestDatabase:
    def test_database_created_runs_migration(self, ctx):
        secret = _secret()
        state, _, db, _ = _fully_configured_state(secret)
        bg = testing.Container(
            "takahe-background",
            can_connect=True,
            execs={
                testing.Exec(
                    command_prefix=("python", "-c", "import takahe;print(takahe.__version__)"),
                    return_code=0,
                    stdout="1.2.3",
                ),
                testing.Exec(
                    command_prefix=("python3", "manage.py", "migrate"),
                    return_code=0,
                ),
            },
        )
        state = testing.State(
            leader=state.leader,
            relations=state.relations,
            containers={
                state.get_container("takahe-web"),
                bg,
                state.get_container("metrics-exporter"),
            },
            storages=state.storages,
            secrets=state.secrets,
            config=state.config,
        )
        out = ctx.run(ctx.on.relation_changed(db), state)
        assert out.workload_version == "1.2.3"
        assert (
            out.get_container("takahe-web").service_statuses["takahe-web"]
            == ops.pebble.ServiceStatus.ACTIVE
        )

    def test_upgrade_charm_runs_migration(self, ctx):
        secret = _secret()
        state, _, _, _ = _fully_configured_state(secret)
        bg = testing.Container(
            "takahe-background",
            can_connect=True,
            execs={
                testing.Exec(
                    command_prefix=("python", "-c", "import takahe;print(takahe.__version__)"),
                    return_code=0,
                    stdout="1.2.3",
                ),
                testing.Exec(
                    command_prefix=("python3", "manage.py", "migrate"),
                    return_code=0,
                ),
            },
        )
        state = testing.State(
            leader=state.leader,
            relations=state.relations,
            containers={
                state.get_container("takahe-web"),
                bg,
                state.get_container("metrics-exporter"),
            },
            storages=state.storages,
            secrets=state.secrets,
            config=state.config,
        )
        out = ctx.run(ctx.on.upgrade_charm(), state)
        assert out.workload_version == "1.2.3"


class TestIngress:
    def test_ingress_ready_updates_media_url(self, ctx):
        secret = _secret()
        state, _, _, ingress = _fully_configured_state(secret)
        out = ctx.run(ctx.on.relation_changed(ingress), state)
        web = out.get_container("takahe-web")
        assert (
            web.plan.services["takahe-web"].environment["TAKAHE_MEDIA_URL"]
            == "https://aotearoa.dev/media/"
        )


class TestActions:
    def test_add_superuser_action(self, ctx):
        secret = _secret()
        state, _, _, _ = _fully_configured_state(secret)
        bg = testing.Container(
            "takahe-background",
            can_connect=True,
            execs={
                testing.Exec(
                    command_prefix=("python3", "manage.py", "createsuperuser", "--no-input"),
                    return_code=0,
                )
            },
        )
        state = testing.State(
            leader=state.leader,
            relations=state.relations,
            containers={
                state.get_container("takahe-web"),
                bg,
                state.get_container("metrics-exporter"),
            },
            storages=state.storages,
            secrets=state.secrets,
            config=state.config,
        )
        ctx.run(
            ctx.on.action("add-superuser", {"username": "admin", "email": "admin@example.com"}),
            state,
        )
        assert "initial-password" in ctx.action_results
        assert "secret-id" in ctx.action_results

    def test_cycle_secret_key_action(self, ctx):
        secret = _secret()
        peer = _peer_relation(secret)
        state = testing.State(leader=True, relations={peer}, secrets={secret})
        out = ctx.run(ctx.on.action("cycle-secret-key"), state)
        assert ctx.action_results["result"] == "success"
        out_secret = out.get_secret(id=secret.id)
        assert out_secret.latest_content[SECRET_KEY_LABEL] != "friend"

    def test_cycle_secret_key_action_nonleader(self, ctx):
        with pytest.raises(testing.ActionFailed):
            ctx.run(ctx.on.action("cycle-secret-key"), testing.State(leader=False))

    def test_generate_vapid_keys_action(self, ctx):
        secret = _secret()
        peer = _peer_relation(secret)
        state = testing.State(
            leader=True, relations={peer}, secrets={secret}, containers=_all_containers()
        )
        out = ctx.run(ctx.on.action("generate-vapid-keys"), state)
        assert "public-key" in ctx.action_results
        peer = out.get_relation(peer.id)
        vapid_secret = out.get_secret(id=peer.local_app_data["vapid-secret-id"])
        assert "private-key" in vapid_secret.latest_content

    def test_get_admin_password_action(self, ctx):
        admin_secret = testing.Secret(
            {"username": "admin", "password": "hunter2"}, label="takahe-k8s-admin-credentials"
        )
        peer = _peer_relation()
        peer.local_app_data["admin-secret-id"] = admin_secret.id
        state = testing.State(leader=True, relations={peer}, secrets={admin_secret})
        ctx.run(ctx.on.action("get-admin-password"), state)
        assert ctx.action_results["username"] == "admin"
        assert ctx.action_results["password"] == "hunter2"

    def test_migrate_action(self, ctx):
        secret = _secret()
        state, _, _, _ = _fully_configured_state(secret)
        bg = testing.Container(
            "takahe-background",
            can_connect=True,
            execs={
                testing.Exec(
                    command_prefix=("python3", "manage.py", "migrate"),
                    return_code=0,
                )
            },
        )
        state = testing.State(
            leader=state.leader,
            relations=state.relations,
            containers={
                state.get_container("takahe-web"),
                bg,
                state.get_container("metrics-exporter"),
            },
            storages=state.storages,
            secrets=state.secrets,
            config=state.config,
        )
        ctx.run(ctx.on.action("migrate"), state)
        assert ctx.action_results == {}

    def test_prune_posts_action(self, ctx):
        secret = _secret()
        state, _, _, _ = _fully_configured_state(secret)
        bg = testing.Container(
            "takahe-background",
            can_connect=True,
            execs={
                testing.Exec(
                    command_prefix=("python3", "manage.py", "pruneposts"),
                    return_code=0,
                )
            },
        )
        state = testing.State(
            leader=state.leader,
            relations=state.relations,
            containers={
                state.get_container("takahe-web"),
                bg,
                state.get_container("metrics-exporter"),
            },
            storages=state.storages,
            secrets=state.secrets,
            config=state.config,
        )
        ctx.run(ctx.on.action("prune-posts", {"horizon": 30}), state)
        assert ctx.action_results == {}

    def test_prune_identities_action(self, ctx):
        secret = _secret()
        state, _, _, _ = _fully_configured_state(secret)
        bg = testing.Container(
            "takahe-background",
            can_connect=True,
            execs={
                testing.Exec(
                    command_prefix=("python3", "manage.py", "pruneidentities"),
                    return_code=0,
                )
            },
        )
        state = testing.State(
            leader=state.leader,
            relations=state.relations,
            containers={
                state.get_container("takahe-web"),
                bg,
                state.get_container("metrics-exporter"),
            },
            storages=state.storages,
            secrets=state.secrets,
            config=state.config,
        )
        ctx.run(ctx.on.action("prune-identities", {"horizon": 30}), state)
        assert ctx.action_results == {}


class TestStatus:
    def test_missing_main_domain_blocked(self, ctx):
        out = ctx.run(ctx.on.config_changed(), testing.State(containers=_all_containers()))
        assert "main domain" in out.unit_status.message.lower()

    def test_example_domain_blocked(self, ctx):
        out = ctx.run(
            ctx.on.config_changed(),
            testing.State(config={"main-domain": "example.com"}, containers=_all_containers()),
        )
        assert "example.com" in out.unit_status.message

    def test_invalid_media_uri_blocked(self, ctx):
        out = ctx.run(
            ctx.on.config_changed(),
            testing.State(
                config={"main-domain": "aotearoa.dev", "media-uri": "ftp://"},
                containers=_all_containers(),
            ),
        )
        assert "media-uri" in out.unit_status.message

    def test_waiting_for_peer(self, ctx):
        out = ctx.run(
            ctx.on.config_changed(),
            testing.State(
                config={"main-domain": "aotearoa.dev", "media-uri": takahe.LOCAL_MEDIA_SCHEME},
                containers=_all_containers(),
            ),
        )
        assert out.unit_status.name == "waiting"
        assert "peer" in out.unit_status.message.lower()

    def test_waiting_for_database(self, ctx):
        secret = _secret()
        peer = _peer_relation(secret)
        state = testing.State(
            leader=True,
            relations={peer},
            containers=_all_containers(),
            storages={_local_media_storage(), _media_cache_storage()},
            secrets={secret},
            config={"main-domain": "aotearoa.dev", "media-uri": takahe.LOCAL_MEDIA_SCHEME},
        )
        out = ctx.run(ctx.on.config_changed(), state)
        assert out.unit_status.name == "waiting"
        assert "database" in out.unit_status.message.lower()

    def test_waiting_for_ingress(self, ctx):
        secret = _secret()
        peer = _peer_relation(secret)
        db = _database_relation()
        state = testing.State(
            leader=True,
            relations={peer, db},
            containers=_all_containers(),
            storages={_local_media_storage(), _media_cache_storage()},
            secrets={secret},
            config={"main-domain": "aotearoa.dev", "media-uri": takahe.LOCAL_MEDIA_SCHEME},
        )
        out = ctx.run(ctx.on.config_changed(), state)
        assert out.unit_status.name == "waiting"
        assert "ingress" in out.unit_status.message.lower()


class TestMedia:
    def test_s3_media_backend(self, ctx):
        s3_secret = testing.Secret(
            {
                "access-key": "AKIA",
                "secret-key": "secret",
                "endpoint": "s3.example.com",
                "bucket": "takahe",
            }
        )
        secret = _secret()
        peer = _peer_relation(secret)
        db = _database_relation()
        ingress = _ingress_relation()
        state = testing.State(
            leader=True,
            relations={peer, db, ingress},
            containers=_all_containers(),
            storages={_media_cache_storage()},
            secrets={secret, s3_secret},
            config={"main-domain": "aotearoa.dev", "media-uri": f"s3://{s3_secret.id}"},
        )
        out = ctx.run(ctx.on.config_changed(), state)
        web = out.get_container("takahe-web")
        assert (
            web.plan.services["takahe-web"].environment["TAKAHE_MEDIA_BACKEND"].startswith("s3://")
        )

    def test_gcs_media_backend(self, ctx):
        secret = _secret()
        peer = _peer_relation(secret)
        db = _database_relation()
        ingress = _ingress_relation()
        state = testing.State(
            leader=True,
            relations={peer, db, ingress},
            containers=_all_containers(),
            storages={_media_cache_storage()},
            secrets={secret},
            config={"main-domain": "aotearoa.dev", "media-uri": "gcs://takahe-bucket"},
        )
        out = ctx.run(ctx.on.config_changed(), state)
        web = out.get_container("takahe-web")
        assert (
            web.plan.services["takahe-web"].environment["TAKAHE_MEDIA_BACKEND"]
            == "gs://takahe-bucket"
        )


class TestCache:
    def test_cache_relation_provides_redis_url(self, ctx):
        secret = _secret()
        peer = _peer_relation(secret)
        db = _database_relation()
        ingress = _ingress_relation()
        cache = testing.Relation(
            "cache",
            "redis",
            remote_app_data={"hostname": "redis.internal", "port": "6379"},
        )
        state = testing.State(
            leader=True,
            relations={peer, db, ingress, cache},
            containers=_all_containers(),
            storages={_local_media_storage(), _media_cache_storage()},
            secrets={secret},
            config={"main-domain": "aotearoa.dev", "media-uri": takahe.LOCAL_MEDIA_SCHEME},
        )
        out = ctx.run(ctx.on.relation_changed(cache), state)
        web = out.get_container("takahe-web")
        assert (
            web.plan.services["takahe-web"].environment["TAKAHE_CACHES_DEFAULT"]
            == "redis://redis.internal:6379/0"
        )


class TestDatabaseTLS:
    def test_database_dsn_with_verify_ca(self, ctx):
        secret = _secret()
        peer = _peer_relation(secret)
        db = testing.Relation(
            "database",
            "postgresql_client",
            remote_app_data={
                "database": "takahe",
                "username": "USER",
                "password": "PASS",
                "endpoints": "db.local:8000",
                "tls-ca": "CA-PEM",
            },
        )
        ingress = _ingress_relation()
        state = testing.State(
            leader=True,
            relations={peer, db, ingress},
            containers=_all_containers(),
            storages={_local_media_storage(), _media_cache_storage()},
            secrets={secret},
            config={
                "main-domain": "aotearoa.dev",
                "media-uri": takahe.LOCAL_MEDIA_SCHEME,
                "db-ssl-mode": "verify-ca",
            },
        )
        out = ctx.run(ctx.on.config_changed(), state)
        web = out.get_container("takahe-web")
        dsn = web.plan.services["takahe-web"].environment["TAKAHE_DATABASE_SERVER"]
        assert dsn.startswith("postgresql://USER:PASS@db.local:8000/takahē")
        assert "sslmode=verify-ca" in dsn


class TestWebWorkers:
    def test_web_workers_config_applied(self, ctx):
        secret = _secret()
        state, _, _, _ = _fully_configured_state(secret)
        state = testing.State(
            leader=state.leader,
            relations=state.relations,
            containers=state.containers,
            storages=state.storages,
            secrets=state.secrets,
            config={
                "main-domain": "aotearoa.dev",
                "media-uri": takahe.LOCAL_MEDIA_SCHEME,
                "web-workers": 8,
                "web-threads": 4,
                "web-timeout": 60,
            },
        )
        out = ctx.run(ctx.on.config_changed(), state)
        web = out.get_container("takahe-web")
        command = web.plan.services["takahe-web"].command
        assert "--workers 8" in command
        assert "--threads 4" in command
        assert "--timeout 60" in command

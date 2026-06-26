#!/usr/bin/env python3
# Copyright 2024 Tony Meyer
# See LICENSE file for licensing details.

"""Integration tests for the Takahe charm using Jubilant."""

import json
import logging
import subprocess
from pathlib import Path

import jubilant
import pytest
import yaml

logger = logging.getLogger(__name__)

CHARMCRAFT = yaml.safe_load(Path("charmcraft.yaml").read_text())
APP_NAME = CHARMCRAFT["name"]
DATABASE_APP = "postgresql-k8s"
INGRESS_APP = "traefik-k8s"
TAKAHE_IMAGE = CHARMCRAFT["resources"]["takahe-image"]["upstream-source"]


@pytest.fixture(scope="module")
def charm_file():
    """Build the Takahe charm once per module."""
    result = subprocess.run(
        ["charmcraft", "pack", "--format", "json"],
        capture_output=True,
        text=True,
        check=True,
    )
    # charmcraft pack --format json prints a list of built charm paths.
    return json.loads(result.stdout)[0]


@pytest.fixture(scope="module")
def juju_env():
    """Provide a Jubilant Juju environment for the test module."""
    env = jubilant.Juju()
    yield env


def _ready(apps: set[str]):
    """Return a waiter predicate that waits for *apps* to be active/idle."""

    def predicate(status: jubilant.Status) -> bool:
        for app in apps:
            app_status = status.apps.get(app)
            if app_status is None:
                return False
            if app_status.app_status.current == "error":
                raise RuntimeError(f"{app} is in error: {app_status.app_status.message}")
            if app_status.app_status.current != "active":
                return False
        return True

    return predicate


@pytest.mark.abort_on_fail
def test_build_and_deploy(juju_env: jubilant.Juju, charm_file: str):
    """Build the charm and deploy a minimal production-like topology.

    The charm should block when the mandatory ``main-domain`` config is missing.
    Once a domain is provided and the database/ingress relations are added, it
    should eventually become active/idle.
    """
    juju_env.deploy(
        DATABASE_APP,
        channel="14/stable",
        trust=True,
    )
    juju_env.deploy(
        INGRESS_APP,
        channel="latest/stable",
        trust=True,
    )

    juju_env.deploy(
        charm_file,
        app_name=APP_NAME,
        resources={"takahe-image": TAKAHE_IMAGE},
    )

    juju_env.integrate(APP_NAME, DATABASE_APP)
    juju_env.integrate(APP_NAME, INGRESS_APP)

    # Without a main-domain the charm should block and wait.
    juju_env.wait(
        ready=lambda status: status.apps[APP_NAME].app_status.current == "blocked",
        timeout=600,
    )
    status = juju_env.status()
    assert "main domain" in status.apps[APP_NAME].app_status.message.lower()

    # Provide the domain and wait for the workload to settle.
    juju_env.config(APP_NAME, {"main-domain": "takahe.example.com"})
    juju_env.wait(
        ready=_ready({APP_NAME, DATABASE_APP, INGRESS_APP}),
        timeout=1200,
    )

    # The application should be active.
    status = juju_env.status()
    assert status.apps[APP_NAME].app_status.current == "active"

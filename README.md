# takahe-operator

> ## ⚠️ Recommendation: archive this repository and start fresh
>
> This repository currently contains **no charm code** — only this README.
> There is no `charmcraft.yaml`, no `src/`, no `tests/`, no CI, no Python
> packaging metadata; the entire history is a single commit (`Create
> README.md`) whose body was the word "Placeholder".
>
> Because there is nothing here to incrementally modernise, the right move
> is to **archive this repo and scaffold a fresh charm** that follows
> current best practice from the first commit, rather than building one up
> piecemeal on top of an empty placeholder. A fresh `charmcraft init` will
> produce a more coherent starting point than any sequence of additive PRs
> against this tree.
>
> *This recommendation is advisory — no destructive action has been taken;
> the human reviewer should make the final call.*

## What a fresh Takahē charm should look like

If/when work on a Takahē operator does start, the following patterns are
the current best practice and should be adopted from the first commit.
They are drawn from the
[`canonical/operator`](https://github.com/canonical/operator) framework,
the [`charming-with-claude`](https://github.com/tonyandrewmeyer/charming-with-claude)
guide, and the [`cascade`](https://github.com/tonyandrewmeyer/cascade)
reference charm.

### Tooling & layout

- Scaffold with `charmcraft init` (profile `machine` or `kubernetes`
  depending on the deployment target for Takahē) and Charmcraft 3+.
- Use `uv` for dependency management; declare dev tooling in
  `[dependency-groups]` (`lint`, `unit`, `integration`) in
  `pyproject.toml`. No `requirements.txt`.
- `requires-python = ">=3.10"`; pin Ruff, Pyright, pytest, tox in the
  lockfile.
- `tox.ini` with `lint`, `unit`, `integration` environments; `tox-uv` to
  drive them.
- `.pre-commit-config.yaml` with `ruff`, `codespell`, and `zizmor`
  (workflow security scanner) hooks.

### Charm code (`src/charm.py`)

- Subclass `ops.CharmBase`; `import ops` rather than `from ops import …`.
- Wire all observers in `__init__`; prefer the holistic pattern
  (idempotent reconcile triggered from every relevant event).
- Use `collect_unit_status` to report status holistically, rather than
  setting `self.unit.status` ad-hoc throughout handlers.
- Centralise configuration in a frozen `@dataclasses.dataclass` loaded
  via `self.load_config(...)`, with validation in `__post_init__`.
- Use `logging.getLogger(__name__)` with printf-style formatting; never
  log secrets.
- Wire `ops_tracing.Tracing(self, "tracing")` in `__init__` and declare
  the `tracing` relation in `charmcraft.yaml`. Add `metrics-endpoint`,
  `logging`, and `grafana-dashboard` relations for COS integration.
- Prefer PyPI `charmlibs-*` packages (`charmlibs-apt`, `charmlibs-snap`,
  `charmlibs-systemd`, …) over `charmcraft fetch-lib` for the libraries
  that are published there.

### Tests

- **Unit tests** (`tests/unit/`): use `ops.testing.Context` + `State`.
  Do **not** use `ops.testing.Harness` (legacy). Aim for ≥80% coverage
  (`fail_under = 80`).
- **Integration tests** (`tests/integration/`): use `jubilant` +
  `pytest-jubilant`. Do **not** use `pytest-operator` or `python-libjuju`
  (both legacy). Resolve the packed `.charm` via a `charm` fixture in
  `conftest.py`; deploy with `juju.deploy(charm)`; wait with predicates
  like `jubilant.all_active`.

### CI (`.github/workflows/`)

- One workflow that runs `tox -e lint`, `tox -e unit`, and
  `tox -e integration` on push, PR, and `workflow_dispatch`.
- Matrix `python-version: ["3.10", "3.12", "3.14"]` for unit tests.
- Install tooling via `astral-sh/setup-uv` and `uv tool install tox
  --with tox-uv`.

### Takahē-specific notes for the future implementer

Takahē is a Django-based ActivityPub server (PostgreSQL + object
storage + worker process for the stator). A charm will likely need:

- A PostgreSQL relation (via `data_platform_libs`'
  `postgresql_client` interface).
- An S3 / object-storage relation for media (via
  `data_platform_libs`' `s3` interface).
- Ingress (via `traefik_k8s`' `ingress` interface on Kubernetes, or
  `nginx` on machine).
- Separate processes for the web frontend and the stator worker — on
  Kubernetes this is two containers in the same Pod (two `containers`
  entries in `charmcraft.yaml`); on machines, two systemd services.
- Domain configuration as a charm config option (Takahē needs to know
  its public hostname before it will serve traffic).

None of the above can be retrofitted cleanly onto an empty repo by an
external PR — it needs a coherent initial design pass, which is why a
fresh start is the recommendation here.

# Implementation Plan

Detailed plan for completing the takahē-k8s charm, ordered by priority and
dependency. See [ROADMAP.md](ROADMAP.md) for the full feature list.

## Phase 1: Fix Blockers (Alpha)

### 1.1 Fix duplicate migrate in `_on_upgrade_charm`

**File**: `src/charm.py`, lines 447-449

The method calls `container.exec(["python3", "manage.py", "migrate"])` without
`working_dir` or `environment` before calling it correctly. Remove the first
(broken) call.

**Effort**: Trivial — delete 1 line, update unit test.

### 1.2 Fix local media URL

**File**: `src/charm.py`, line 438-439

Currently hardcoded to `https://example.com/`. The media URL for local storage
needs to point to the actual ingress URL so that media files are accessible.

**Approach**:
- Use `self.ingress.url` (from IngressPerAppRequirer) when available.
- Construct as `{ingress_url}/media/`.
- Requires the web container to serve `/media/` from the local-media storage
  mount — Takahē does this by default when `TAKAHE_MEDIA_BACKEND` is
  `local://`.
- If ingress is not yet ready, the env will be incomplete, which is fine
  since the status check already blocks on ingress readiness.

**Effort**: Small — modify `_takahē_env`, add/update unit tests.

### 1.3 Add SMTP configuration

Takahē needs `TAKAHE_EMAIL_SERVER` and `TAKAHE_EMAIL_FROM` to send emails
(account verification, notifications). Without email, new user signups won't
work.

**Approach** (short-term): Add an `email-uri` config option accepting an SMTP
URI (e.g. `smtp://user:pass@host:587/?tls=true` or
`sendgrid://api-key-here`). Pass directly as `TAKAHE_EMAIL_SERVER`.

**Approach** (long-term): Integrate with an SMTP relay charm via a relation.

**Files to change**:
- `charmcraft.yaml` — add `email-uri` config option
- `src/charm.py` — add to `_takahē_env`, add status check for missing email
- `tests/unit/test_charm.py` — test email config handling

**Effort**: Small-medium.

### 1.4 Integration tests

**File**: `tests/integration/test_charm.py`

Expand beyond the single stub test:

1. **Deploy and configure**: Build charm, deploy with postgresql-k8s and
   traefik-k8s, set `main-domain`, verify active status.
2. **Add superuser action**: Run action, verify it succeeds and returns a
   password.
3. **Cycle secret key action**: Run action, verify services restart.
4. **Upgrade**: Deploy, relate, then refresh the charm and verify migrations
   run.

**Effort**: Medium — needs a working Juju + K8s environment for testing.

## Phase 2: Observability (Beta)

### 2.1 Loki log forwarding

**Current state**: `LogProxyConsumer` is configured to watch gunicorn log
files, but Pebble log forwarding is now the recommended approach.

**Approach**: Switch to Pebble log forwarding. This captures stdout/stderr
from both services and forwards to Loki without needing log files on disk.
The LogProxyConsumer supports this via `log_scheme` with container syslog
ports, or the newer Pebble log-targets mechanism.

**Research needed**: Check current best practices in the Juju charm ecosystem
for Pebble log forwarding to Loki. The loki-k8s lib may have been updated.

**Effort**: Medium — need to verify the approach and test with a real Loki
deployment.

### 2.2 Prometheus metrics

**Current state**: `MetricsEndpointProvider` targets `*:8444` but nothing
listens there.

**Approach options**:
1. **django-prometheus middleware**: Add to Takahē's `INSTALLED_APPS` and
   `MIDDLEWARE` via container file push or custom image. Exposes `/metrics`
   on the web port.
2. **Statsd exporter sidecar**: Use `TAKAHE_STATSD_SERVER` if available, with
   a statsd-exporter container.
3. **Custom metrics script**: A simple script that queries Django's admin
   stats and exposes them as Prometheus metrics.

Option 1 is cleanest but requires modifying Django settings inside the
container (push a settings override file, or use a custom image layer).

**Effort**: Medium-large — need to decide on approach and test.

### 2.3 Grafana dashboards

**Directory**: `src/grafana_dashboards/`

Create `.tmpl` files (Grafana JSON dashboard templates with Juju topology
variable substitution).

**Useful panels**:
- Request rate and latency (from django-prometheus if implemented)
- Stator queue depth and processing rate
- Database connection count
- Error rate (4xx, 5xx)
- Active users / federation stats

**Effort**: Medium — depends on metrics being available first (2.2).

## Phase 3: Operational Features (Beta)

### 3.1 VAPID push notification keys

Add a `generate-vapid-keys` action that generates a VAPID key pair and stores
them as a Juju secret. Pass `TAKAHE_VAPID_PUBLIC_KEY` and
`TAKAHE_VAPID_PRIVATE_KEY` in the environment.

**Effort**: Small-medium.

### 3.2 Stator tuning config

Add config options in `charmcraft.yaml`:
- `stator-concurrency` (int, default 20)
- `stator-concurrency-per-model` (int, default 4)

Map to `TAKAHE_STATOR_CONCURRENCY` and `TAKAHE_STATOR_CONCURRENCY_PER_MODEL`.

**Effort**: Small.

### 3.3 Content pruning actions

Add actions:
- `prune-posts` — runs `manage.py pruneposts`
- `prune-identities` — runs `manage.py pruneidentities`

Both should accept an optional `horizon` parameter (days) mapping to
`TAKAHE_REMOTE_PRUNE_HORIZON`.

**Effort**: Small.

### 3.4 Sentry config

Add `sentry-dsn` config option. Pass as `TAKAHE_SENTRY_DSN`.

**Effort**: Trivial.

## Phase 4: Production Readiness (Stable)

### 4.1 Cache relation

Add optional `cache` requires relation using the memcached or redis interface.
Construct `TAKAHE_CACHES_DEFAULT` from the relation data (e.g.
`redis://host:port/0`).

**Effort**: Medium — need to evaluate which cache charm and interface lib to
use.

### 4.2 TLS database connections

Request TLS from the PostgreSQL data-platform interface. Add `sslmode=require`
and CA certificate to the DSN.

**Effort**: Small-medium — depends on data-platform-libs TLS support.

### 4.3 SMTP relay relation

Integrate with an SMTP relay charm (exim-operator or similar) via a relation
interface, as an alternative to the `email-uri` config option.

**Effort**: Medium — depends on the relay charm existing and having a stable
interface.

### 4.4 Documentation & CharmHub

- Write Charmhub documentation (tutorial, how-to, reference, explanation)
- Fill in the `charmcraft.yaml` description
- Publish to CharmHub

**Effort**: Medium.

## Bugs to Fix

These should be addressed as encountered:

1. **Typo**: `TAKAKE_USE_PROXY_HEADERS` should be `TAKAHE_USE_PROXY_HEADERS`
   (line 431 in charm.py).
2. **Duplicate migrate**: First `container.exec` call in `_on_upgrade_charm`
   has no working_dir/environment (line 447).
3. **DSN uses private API**: `self.database._generate_secret_label()` accesses
   a private method of data-platform-libs (line 372). May break on library
   updates.

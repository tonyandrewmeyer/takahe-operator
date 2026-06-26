# Roadmap

Status of the takahē-k8s charm. The charm is currently **pre-alpha** (v0.1dev1).

## Done

These features are implemented and have unit test coverage:

- [x] Core charm lifecycle (install, upgrade, config-changed, pebble-ready)
- [x] Two-container deployment (takahe-web + takahe-background)
- [x] PostgreSQL integration via `data-platform-libs`
- [x] Traefik ingress integration
- [x] Juju secret management for Takahē secret key
- [x] Secret rotation via `cycle-secret-key` action
- [x] Superuser creation via `add-superuser` action
- [x] Pluggable media storage (local, S3 via user secret, GCS)
- [x] Database migrations on install and upgrade
- [x] Status aggregation with meaningful blocked/waiting messages
- [x] Workload version reporting
- [x] Unit tests (20+ scenarios using ops-scenario)
- [x] Linting, formatting, static analysis (ruff, pyright, codespell)

## In Progress / Partial

These have scaffolding in place but need completion:

- [ ] **Loki log forwarding** — `LogProxyConsumer` is configured, but Takahē
  doesn't write log files by default. Gunicorn is configured to write
  `access.log` and `error.log`, but Pebble log forwarding may be the
  better approach (see TODO in charm.py).
- [ ] **Prometheus metrics** — `MetricsEndpointProvider` is set up targeting
  `*:8444`, but Takahē has no built-in metrics endpoint. Needs
  `django-prometheus` middleware or similar.
- [ ] **Grafana dashboards** — `GrafanaDashboardProvider` is initialised but
  `src/grafana_dashboards/` is empty. Needs dashboard `.tmpl` files.

## TODO

### High Priority

- [ ] **Fix local media URL** — Currently hardcoded to `https://example.com/`.
  Needs to use the ingress URL or a configured media domain. This is
  **blocking** local media storage from working properly.
- [ ] **SMTP email relay** — Takahē requires `TAKAHE_EMAIL_SERVER` for account
  verification and notifications. No email charm relation exists yet.
  Options: finish the exim-operator charm, use a config option for SMTP
  URI, or integrate with an existing mail relay charm.
- [ ] **Integration tests** — Only one stub test exists. Needs end-to-end
  testing of deploy, configure, database relation, ingress, and actions.
- [ ] **Fix duplicate `manage.py migrate`** — `_on_upgrade_charm` calls
  `container.exec(["python3", "manage.py", "migrate"])` twice (lines
  447-449 in charm.py). The first call has no working_dir or environment
  and will likely fail.

### Medium Priority

- [ ] **VAPID push notification keys** — Add config or action to generate/set
  `TAKAHE_VAPID_PUBLIC_KEY` and `TAKAHE_VAPID_PRIVATE_KEY` for web push.
- [ ] **Stator tuning config** — Expose `TAKAHE_STATOR_CONCURRENCY` and
  `TAKAHE_STATOR_CONCURRENCY_PER_MODEL` as charm config options.
- [ ] **Cache relation** — Optional Redis or Memcached relation for
  `TAKAHE_CACHES_DEFAULT`. Not required (Takahē works without it) but
  improves performance.
- [ ] **TLS database connections** — Request TLS from the PostgreSQL interface
  and pass `tls` and `tls-ca` in the DSN (noted as TODO in charm.py).
- [ ] **Content pruning action** — Expose `manage.py pruneposts` and
  `manage.py pruneidentities` as Juju actions for operators.
- [ ] **Sentry integration** — Config option for `TAKAHE_SENTRY_DSN`.

### Low Priority / Nice to Have

- [ ] **Federation tuning config** — Expose `TAKAHE_REMOTE_TIMEOUT` and
  `TAKAHE_REMOTE_PRUNE_HORIZON` as config options.
- [ ] **CSRF trusted origins** — Expose `TAKAHE_CSRF_HOSTS` for CDN/proxy
  setups.
- [ ] **EmptyDir for media-cache** — The `media-cache` storage should be a
  Kubernetes EmptyDir rather than persistent storage (noted as TODO in
  charmcraft.yaml).
- [ ] **Multi-unit scaling documentation** — Document scaling considerations
  (database connections, Stator worker count).
- [ ] **Charmhub publication** — Publish to CharmHub with proper documentation
  and metadata.

## Milestones

### Alpha (v0.1)
Target: basic deployable charm with core functionality working end-to-end.
- Fix local media URL
- Fix duplicate migrate call
- SMTP config option (even if just a config string, not a relation)
- Integration test for basic deploy + configure + relate flow

### Beta (v0.2)
Target: observability stack and operational maturity.
- Loki log forwarding working
- Prometheus metrics (via django-prometheus or similar)
- Grafana dashboard templates
- VAPID key support
- Stator tuning config
- Content pruning actions
- More comprehensive integration tests

### Stable (v1.0)
Target: production-ready with full feature set.
- Cache relation (Redis/Memcached)
- TLS database connections
- SMTP relay charm integration
- Sentry config
- Published on CharmHub
- Full documentation

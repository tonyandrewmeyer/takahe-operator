# Design

This document describes the architecture and key design decisions of the
takahē-k8s Juju charm.

## Overview

The charm manages a [Takahē](https://jointakahe.org) ActivityPub server on
Kubernetes via Juju. Takahē is a Django-based Fediverse microblogging server
supporting multiple domains on a single instance.

## Architecture

```
                    ┌───────────────┐
                    │  traefik-k8s  │
                    │   (ingress)   │
                    └───────┬───────┘
                            │ :8001
              ┌─────────────┴─────────────┐
              │       takahe-k8s          │
              │                           │
              │  ┌─────────────────────┐  │
              │  │    takahe-web       │  │
              │  │  (gunicorn WSGI)    │  │
              │  │    port 8001        │  │
              │  └─────────────────────┘  │
              │                           │
              │  ┌─────────────────────┐  │
              │  │ takahe-background   │  │
              │  │ (manage.py          │  │
              │  │  runstator)         │  │
              │  └─────────────────────┘  │
              │                           │
              └─────┬──────────┬──────────┘
                    │          │
          ┌─────────┘          └────────┐
          │                             │
  ┌───────┴────────┐          ┌─────────┴──────┐
  │ postgresql-k8s │          │  Media Storage  │
  │  (database)    │          │ (local/S3/GCS)  │
  └────────────────┘          └────────────────┘
```

### Containers

Both containers use the same OCI image (`jointakahe/takahe`):

- **takahe-web**: Runs gunicorn serving the Django WSGI app on port 8001.
  Handles all HTTP requests (UI, API, ActivityPub federation). Mounts
  `media-cache` at `/cache/` and optionally `local-media` at `/media/`.

- **takahe-background**: Runs Takahē's "Stator" background processor
  (`manage.py runstator`). Stator is a reconciliation loop (not a message
  queue) that finds objects needing action in PostgreSQL and processes them.
  Multiple workers can run concurrently using database-level locking.

### Key Design Decisions

**No Redis/message broker required.** Takahē uses its "Stator" system, which
stores task state directly in PostgreSQL. This simplifies the charm's relation
graph — the only mandatory data relation is PostgreSQL.

**Secrets via Juju secrets + peer relation.** The Takahē secret key (used for
Django cryptography and session signing) is stored as a Juju secret. The
secret's ID is shared across units via the peer relation's app data bag. This
allows secret rotation via the `cycle-secret-key` action without redeploying.

**Media storage is pluggable.** The `media-uri` config option supports three
backends — `local://` (Juju filesystem storage), `s3://` (via a user secret
containing credentials), and `gcs://` (Google Cloud Storage bucket). S3
credentials are passed as a Juju user secret to avoid putting secrets in
config values.

**Environment-driven configuration.** Takahē is configured entirely via
environment variables. The charm constructs these in the `_takahē_env`
property and passes them to both Pebble services. This means config changes
trigger a full replan of both containers.

## Relations

| Relation           | Interface            | Role     | Required | Purpose                             |
|--------------------|----------------------|----------|----------|-------------------------------------|
| database           | postgresql_client    | requires | yes      | PostgreSQL 14+ for all data         |
| ingress            | ingress              | requires | yes      | Traefik reverse proxy with HTTPS    |
| log-proxy          | loki_push_api        | requires | no       | Log aggregation via Loki            |
| metrics-endpoint   | prometheus_scrape    | provides | no       | Prometheus metrics scraping         |
| grafana-dashboard  | grafana_dashboard    | provides | no       | Grafana dashboard templates         |
| takahe-peer        | takahe-peers         | peer     | auto     | Secret sharing across units         |

## Status Logic

The charm uses `collect-unit-status` to aggregate health from multiple
subsystems, checked in order:

1. Promtail errors (from log-proxy)
2. Valid `media-uri` format and S3 secret availability
3. `main-domain` is set and not `example.com`
4. Required storage is provisioned
5. Peer relation exists with a valid secret-id
6. Database DSN is available
7. Ingress is ready

If all checks pass, the unit reports `ActiveStatus`.

## Actions

- **add-superuser**: Creates a Django superuser via `manage.py createsuperuser`.
  Generates a random 32-character password returned to the Juju user.
- **cycle-secret-key**: Rotates the Takahē secret key in the Juju secret.
  Invalidates all sessions. Leader-only.

## Known Limitations & Quirks

- **Non-ASCII in Juju**: Takahē uses "ē" in its name, but Juju doesn't
  support non-ASCII in charm names, model names, relation names, container
  names, or secret keys. The charm uses ASCII-safe alternatives throughout
  (e.g. `takahe-k8s`, `takahe-peer`, `takahe-secret-key`).

- **Domain immutability**: ActivityPub domains cannot be changed after initial
  federation — they become embedded in URIs across the Fediverse. The charm
  does not prevent domain changes, but users should be aware this will
  break federation.

- **Database is the bottleneck**: Stator stores all task state in PostgreSQL.
  Scaling the web or background containers only helps if the database can
  keep up. Stator workers are connection-hungry.

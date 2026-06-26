# Contributing

To make contributions to this charm, you'll need a working [development setup](https://juju.is/docs/sdk/dev-setup).
The project uses `uv` for dependency management and `tox` for test environments.

## Environment setup

```shell
python -m venv .venv
source .venv/bin/activate
pip install uv
uv pip install --group unit --group lint --group static
```

## Testing

This project uses `tox` for managing test environments. The pre-configured environments
can be used for linting, formatting, and testing code when you're preparing contributions:

```shell
tox run -e format        # format code
tox run -e lint          # code style, spelling, and ruff checks
tox run -e static        # static type checking with pyright
tox run -e unit          # unit tests
tox run -e integration   # integration tests with Jubilant
tox                      # runs format, lint, static, and unit environments
```

## Build the charm

Build the charm in this git repository using:

```shell
charmcraft pack
```

## Deploy locally

1. Build and deploy the charm:

```shell
juju deploy ./takahe-k8s_amd64.charm --resource takahe-image=jointakahe/takahe
```

2. Deploy postgresql-k8s and traefik-k8s:

```shell
juju deploy postgresql-k8s --channel=14/stable --trust
juju deploy traefik-k8s --channel=latest/stable --trust
```

3. Integrate Takahē with postgresql and traefik:

```shell
juju integrate takahe-k8s postgresql-k8s
juju integrate takahe-k8s traefik-k8s
juju config takahe-k8s main-domain=example.com
```

## Notes

### Places where non-ASCII characters don't work

- Charm name: "Invalid instance name: Name can only contain alphanumeric and hyphen characters"
- Juju model names: "model names may only contain lowercase letters, digits and hyphens"
- Juju relations: "ERROR `takahe-operator:takahē-peer` is not a valid relation key"
- Juju container and image names
- Secret keys: invalid secret keys like `takahē-secret-key`
- GitHub repo names
- `pyproject.toml` `project.name`

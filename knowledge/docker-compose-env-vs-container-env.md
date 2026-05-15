# Docker Compose Env File Vs Container Environment

> Recorded: 2026-05-15 UTC
> Triggered by: "добавь мне обьясние про это в md файле про то когда и почему нужно указывать ключи именно в docker"

## TL;DR

A variable in `.env` is not automatically available inside a container. Docker Compose can use that file to substitute values in `docker-compose.yml`, but the container receives only the variables that are explicitly passed into the service environment.

## Definition

There are two separate phases:

1. Compose parses `docker-compose.yml` on the host.
2. Docker starts the container with the environment assigned to that service.

These phases are related, but they are not the same.

## Why It Matters

This distinction explains bugs like:

- the key exists in `backend/.env`
- `docker compose --env-file backend/.env up` is used
- the app still behaves as if the key is missing

That happens because the variable was available to Compose during YAML parsing, but was never injected into the running container.

## How It Works

### Compose-time substitution

When you run:

```bash
docker compose --env-file backend/.env up
```

Compose reads `backend/.env` and uses it to expand expressions like:

```yaml
CURRENT_API_KEY: ${CURRENT_API_KEY:-}
WEB_PORT: ${WEB_PORT:-8000}
```

This step happens on the host before the container starts.

### Container runtime environment

The process inside the container sees only variables passed through one of these mechanisms:

- `environment:` in `docker-compose.yml`
- `env_file:` in `docker-compose.yml`
- values baked into the image
- values provided directly with `docker run -e ...`

If a variable is not passed through one of those channels, Python code inside the container will not see it.

## Example

### Looks correct, but is incomplete

```bash
docker compose --env-file backend/.env up
```

And in `backend/.env`:

```dotenv
CURRENT_API_KEY=...
```

This is not enough by itself.

### Runtime-safe version

```yaml
hedge1-web:
  environment:
    CURRENT_API_KEY: ${CURRENT_API_KEY:-}
```

Now Compose reads the value from the env file and also passes it into the container.

## When You Must Add A Variable To Docker

Add the variable to a service's `environment:` or `env_file:` when:

- application code inside the container reads it via `os.environ`
- Pydantic `BaseSettings` reads it at runtime
- a library inside the container expects it as a runtime env var
- the same image is used by multiple services and each service needs that value

Typical examples in this project:

- `CURRENT_API_KEY`
- `OPENAI_API_KEY`
- `CAPITAL_COM_API_KEY`
- `CAPITAL_COM_PASSWORD`

## When `--env-file` Alone Is Enough

`--env-file` alone is enough when the variable is only used to configure Compose itself, for example:

- port interpolation in `docker-compose.yml`
- image tags
- values copied into `environment:` entries
- conditional YAML defaults

In other words, Compose can use a variable without the container ever receiving it.

## Rule Of Thumb

- If Compose needs the value while parsing YAML, `--env-file` may be enough.
- If code inside the container needs the value at runtime, pass it explicitly into that service.
- If several services need it, inject it into each service explicitly.

## In This Project

The news fetch path reads `CURRENT_API_KEY` from backend settings inside the `hedge1-web` container. Therefore it is not enough to keep the key only in `backend/.env`; the key must also be passed into the `hedge1-web` service environment in `docker-compose.yml`.

The same logic applies to `hedge1-cli` and `hedge1-scheduler` if they also execute code paths that fetch news.

## Common Pitfalls

- Assuming `.env` is magically mounted into every container.
- Confusing Compose substitution with container runtime environment.
- Passing a secret to one service and assuming sibling services also receive it.
- Restarting the app without recreating the container after changing Compose env wiring.

## Related Files

- `/README.md`
- `/docker-compose.yml`
- `/backend/src/shared/config.py`
- `/backend/src/news/adapters/current_api.py`

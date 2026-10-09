# [review:need-review] security-hardening
# summary: Docker SDK wrapper for sibling-container logs; fails fast with
# DockerUnavailableError when the socket is not mounted (production).
"""Thin wrapper over the Docker SDK for reading sibling-container logs.

Requires `/var/run/docker.sock` mounted into this container, which only
`docker-compose.dev.yml` does (`make up`). Production runs without it, and
every call raises `DockerUnavailableError`, which the router maps to 503.

All calls are blocking — callers must run them in a worker thread
(`asyncio.to_thread`) so the event loop stays responsive.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import docker
from docker.errors import DockerException, NotFound

logger = logging.getLogger(__name__)

# Only surface containers from this compose project — never the whole host.
_COMPOSE_PROJECT_LABEL: Final[str] = "com.docker.compose.project"
_COMPOSE_SERVICE_LABEL: Final[str] = "com.docker.compose.service"
_PROJECT_NAME: Final[str] = "hedge1"
# Where the SDK looks when DOCKER_HOST is unset. Module-level so tests can
# point it elsewhere.
DOCKER_SOCKET_PATH: Path = Path("/var/run/docker.sock")
_UNAVAILABLE_DETAIL: Final[str] = (
    "Docker socket unavailable: container logs are a local-dev feature "
    "(docker-compose.dev.yml mounts /var/run/docker.sock)."
)


class DockerUnavailableError(RuntimeError):
    """Docker socket is not mounted / daemon unreachable."""


@dataclass(frozen=True)
class ContainerInfo:
    name: str
    service: str
    status: str


def _client() -> docker.DockerClient:
    # Check the socket first: the SDK would otherwise spend a connection
    # attempt finding out, and its error text names internals, not the fix.
    if not os.environ.get("DOCKER_HOST") and not DOCKER_SOCKET_PATH.exists():
        raise DockerUnavailableError(_UNAVAILABLE_DETAIL)
    try:
        return docker.from_env()
    except DockerException as exc:
        raise DockerUnavailableError(_UNAVAILABLE_DETAIL) from exc


def list_services() -> list[ContainerInfo]:
    """List containers belonging to the hedge1 compose project."""
    client = _client()
    try:
        containers = client.containers.list(
            all=True,
            filters={"label": f"{_COMPOSE_PROJECT_LABEL}={_PROJECT_NAME}"},
        )
        return [
            ContainerInfo(
                name=c.name,
                service=c.labels.get(_COMPOSE_SERVICE_LABEL, c.name),
                status=c.status,
            )
            for c in containers
        ]
    finally:
        client.close()


def container_logs(name: str, *, tail: int = 200) -> str:
    """Return the last `tail` lines of a container's logs as decoded text.

    `name` must be a container in the hedge1 compose project (validated against
    list_services to prevent reading arbitrary host containers).
    """
    allowed = {c.name for c in list_services()}
    if name not in allowed:
        raise NotFound(f"Container {name!r} is not part of the hedge1 project.")

    client = _client()
    try:
        container = client.containers.get(name)
        raw = container.logs(tail=tail, timestamps=True, stdout=True, stderr=True)
        decoded: str = raw.decode("utf-8", errors="replace")
        return decoded
    finally:
        client.close()

"""Thin wrapper over the Docker SDK for reading sibling-container logs.

Requires `/var/run/docker.sock` mounted into this container (see docker-compose;
dev-only). All calls are blocking — callers must run them in a worker thread
(`asyncio.to_thread`) so the event loop stays responsive.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Final

import docker
from docker.errors import DockerException, NotFound

logger = logging.getLogger(__name__)

# Only surface containers from this compose project — never the whole host.
_COMPOSE_PROJECT_LABEL: Final[str] = "com.docker.compose.project"
_COMPOSE_SERVICE_LABEL: Final[str] = "com.docker.compose.service"
_PROJECT_NAME: Final[str] = "hedge1"


class DockerUnavailableError(RuntimeError):
    """Docker socket is not mounted / daemon unreachable."""


@dataclass(frozen=True)
class ContainerInfo:
    name: str
    service: str
    status: str


def _client() -> docker.DockerClient:
    try:
        return docker.from_env()
    except DockerException as exc:
        raise DockerUnavailableError(
            "Docker socket unavailable — is /var/run/docker.sock mounted?"
        ) from exc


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

# [review:need-review] security-hardening
# summary: unit — without a mounted docker socket the log endpoints answer a clear 503.
"""Unit: the container-log viewer degrades to 503 when docker.sock is absent.

Production no longer mounts the socket (docker-compose.dev.yml does, locally),
so "no socket" is the normal production state, not an error to dig into.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from src.dashboard.router import router as dashboard_router
from src.shared import docker_logs

SERVICE_UNAVAILABLE = 503


@pytest.fixture
def no_socket(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("DOCKER_HOST", raising=False)
    monkeypatch.setattr(docker_logs, "DOCKER_SOCKET_PATH", tmp_path / "absent.sock")


def test_list_services_raises_unavailable(no_socket: None) -> None:
    with pytest.raises(docker_logs.DockerUnavailableError, match=r"docker-compose\.dev\.yml"):
        docker_logs.list_services()


@pytest.mark.parametrize(
    "path", ["/api/docker/services", "/api/docker/logs?container=hedge1-web-1"]
)
async def test_endpoints_answer_503(no_socket: None, path: str) -> None:
    app = FastAPI()
    app.include_router(dashboard_router, prefix="/api")
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get(path)
    assert response.status_code == SERVICE_UNAVAILABLE
    assert "docker" in response.json()["detail"].lower()

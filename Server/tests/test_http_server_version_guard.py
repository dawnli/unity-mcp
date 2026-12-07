import logging
import pytest


MCP_HEALTH_MESSAGE = "MCP for Unity server is running"


@pytest.fixture
def server_main():
    server_logger = logging.getLogger("mcp-for-unity-server")
    telemetry_logger = logging.getLogger("unity-mcp-telemetry")
    prev_server_prop = server_logger.propagate
    prev_telemetry_prop = telemetry_logger.propagate
    import main as mod
    try:
        yield mod
    finally:
        server_logger.propagate = prev_server_prop
        telemetry_logger.propagate = prev_telemetry_prop


def test_should_start_http_server_returns_false_for_same_version(server_main, monkeypatch):
    monkeypatch.setattr(
        server_main,
        "_read_existing_http_server_health",
        lambda host, port: {"version": "v1.2.3", "pid": 1234, "message": MCP_HEALTH_MESSAGE},
    )

    assert server_main._should_start_http_server("127.0.0.1", 8080, "1.2.3") is False


def test_should_start_http_server_stops_different_version(server_main, monkeypatch):
    stopped = []
    monkeypatch.setattr(
        server_main,
        "_read_existing_http_server_health",
        lambda host, port: {"version": "1.2.2", "pid": 1234, "message": MCP_HEALTH_MESSAGE},
    )
    monkeypatch.setattr(
        server_main,
        "_terminate_existing_http_server",
        lambda host, port, health: stopped.append((port, health["pid"])) or True,
    )

    assert server_main._should_start_http_server("127.0.0.1", 8080, "1.2.3") is True
    assert stopped == [(8080, 1234)]


def test_should_start_http_server_treats_three_part_running_version_as_older(server_main, monkeypatch):
    stopped = []
    monkeypatch.setattr(
        server_main,
        "_read_existing_http_server_health",
        lambda host, port: {"version": "9.6.9", "pid": 1234, "message": MCP_HEALTH_MESSAGE},
    )
    monkeypatch.setattr(
        server_main,
        "_terminate_existing_http_server",
        lambda host, port, health: stopped.append((port, health["version"])) or True,
    )

    assert server_main._should_start_http_server("127.0.0.1", 8080, "9.6.8.1") is True
    assert stopped == [(8080, "9.6.9")]


def test_should_start_http_server_keeps_four_part_running_version_for_three_part_expected(server_main, monkeypatch):
    stopped = []
    monkeypatch.setattr(
        server_main,
        "_read_existing_http_server_health",
        lambda host, port: {"version": "9.6.8.1", "pid": 1234, "message": MCP_HEALTH_MESSAGE},
    )
    monkeypatch.setattr(
        server_main,
        "_terminate_existing_http_server",
        lambda host, port, health: stopped.append((port, health["version"])) or True,
    )

    assert server_main._should_start_http_server("127.0.0.1", 8080, "9.6.9") is False
    assert stopped == []


def test_should_start_http_server_compares_four_part_revisions(server_main, monkeypatch):
    stopped = []
    monkeypatch.setattr(
        server_main,
        "_read_existing_http_server_health",
        lambda host, port: {"version": "9.6.8.1", "pid": 1234, "message": MCP_HEALTH_MESSAGE},
    )
    monkeypatch.setattr(
        server_main,
        "_terminate_existing_http_server",
        lambda host, port, health: stopped.append((port, health["version"])) or True,
    )

    assert server_main._should_start_http_server("127.0.0.1", 8080, "9.6.8.2") is True
    assert stopped == [(8080, "9.6.8.1")]


def test_should_start_http_server_treats_upm_patch_version_as_four_part_revision(server_main, monkeypatch):
    stopped = []
    monkeypatch.setattr(
        server_main,
        "_read_existing_http_server_health",
        lambda host, port: {"version": "9.6.9", "pid": 1234, "message": MCP_HEALTH_MESSAGE},
    )
    monkeypatch.setattr(
        server_main,
        "_terminate_existing_http_server",
        lambda host, port, health: stopped.append((port, health["version"])) or True,
    )

    assert server_main._should_start_http_server("127.0.0.1", 8080, "9.6.8-patch.2") is True
    assert stopped == [(8080, "9.6.9")]


def test_should_start_http_server_exits_when_different_version_cannot_stop(server_main, monkeypatch):
    monkeypatch.setattr(
        server_main,
        "_read_existing_http_server_health",
        lambda host, port: {"version": "1.2.2", "pid": 1234, "message": MCP_HEALTH_MESSAGE},
    )
    monkeypatch.setattr(server_main, "_terminate_existing_http_server", lambda host, port, health: False)

    with pytest.raises(SystemExit) as exc:
        server_main._should_start_http_server("127.0.0.1", 8080, "1.2.3")

    assert exc.value.code == 1


def test_should_start_http_server_ignores_unrelated_health_payload(server_main, monkeypatch):
    monkeypatch.setattr(
        server_main,
        "_read_existing_http_server_health",
        lambda host, port: {"version": "1.2.3", "message": "other service"},
    )

    assert server_main._should_start_http_server("127.0.0.1", 8080, "1.2.3") is True


def test_build_health_url_uses_loopback_for_bind_all(server_main):
    assert server_main._build_health_url("0.0.0.0", 8080) == "http://127.0.0.1:8080/health"

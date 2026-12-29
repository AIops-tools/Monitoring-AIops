"""Exercise the public read path with real HTTPX response decoding."""

import httpx
import pytest

from monitoring_aiops.config import TargetConfig
from monitoring_aiops.connection import MonitoringApiError, MonitoringConnection

PATH = "/api/status.json"


def _connection(monkeypatch, response, method="GET", path=PATH):
    def handler(request):
        assert request.method == method and request.url.path.endswith(path)
        return response

    monkeypatch.setattr(TargetConfig, "secret", property(lambda self: "fixture"))
    target = TargetConfig(name="lab", platform="prtg", host="api.test")
    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.test")
    return MonitoringConnection(target, client=client)


@pytest.mark.parametrize(
    "status, body",
    [
        (200, b""),
        (204, b""),
        (200, b"   "),
        (200, b"null"),
        (200, b"<html>private-marker</html>"),
        (200, b'{"items":['),
        (200, b"\xff"),
    ],
)
def test_invalid_read_is_not_an_empty_inventory(monkeypatch, status, body):
    conn = _connection(monkeypatch, httpx.Response(status, content=body))
    with pytest.raises(MonitoringApiError) as raised:
        conn.prtg_get(PATH)
    assert raised.value.status_code == status
    assert raised.value.path == PATH
    assert "private-marker" not in str(raised.value)


def test_valid_json_still_passes_through(monkeypatch):
    payload = {"version": "1"}
    conn = _connection(monkeypatch, httpx.Response(200, json=payload))
    assert conn.prtg_get(PATH) == payload


def test_empty_write_ack_and_unreadable_write_response(monkeypatch):
    from monitoring_aiops.mcp_server._shared import tool_errors

    conn = _connection(monkeypatch, httpx.Response(204), "POST", "/api/pause.htm")
    assert conn.prtg_post("/api/pause.htm") == {}

    # The write was sent. Losing the response is not confirmation either way.
    conn = _connection(
        monkeypatch,
        httpx.Response(200, text="<html>private-marker</html>"),
        "POST",
        "/api/pause.htm",
    )

    @tool_errors()
    def perform():
        return conn.prtg_post("/api/pause.htm")

    outcome = perform()
    assert outcome["outcomeUnknown"] is True
    assert "private-marker" not in str(outcome)


@pytest.mark.parametrize(
    "payload",
    [None, {}, {"results": ["invalid"]}, {"results": [{"NodeID": 1}, "junk", {"NodeID": 2}]}],
)
def test_swql_reads_require_a_row_array(monkeypatch, payload):
    monkeypatch.setattr(TargetConfig, "secret", property(lambda self: "fixture"))

    def handler(req):
        assert req.method == "POST" and req.url.path.endswith("/Json/Query")
        return httpx.Response(200, json=payload)

    target = TargetConfig(name="lab", host="api.test", platform="solarwinds", username="u")
    with httpx.Client(
        transport=httpx.MockTransport(handler), base_url="https://api.test"
    ) as client:
        with pytest.raises(MonitoringApiError):
            MonitoringConnection(target, client=client).swql("SELECT NodeID FROM Orion.Nodes")


@pytest.mark.parametrize(
    "method,err",
    [("host.get", MonitoringApiError), ("maintenance.create", httpx.RemoteProtocolError)],
)
def test_rpc_needs_result_or_error(method, err, monkeypatch):
    monkeypatch.setattr(TargetConfig, "secret", property(lambda self: "fixture"))

    def handler(req):
        assert req.method == "POST" and req.url.path == "/api_jsonrpc.php"
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1})

    with httpx.Client(
        transport=httpx.MockTransport(handler), base_url="https://api.test"
    ) as client:
        conn = MonitoringConnection(
            TargetConfig(name="lab", host="api.test", platform="zabbix"), client=client
        )
        with pytest.raises(err):
            conn.zabbix_rpc(method)

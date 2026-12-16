"""The hosted server carries every tool unchanged, refuses to run unkeyed, checks the Host header, and serves MCP over HTTP."""
import json

import httpx
import pytest
from mcp.server.mcpserver.exceptions import UnexpectedToolError
from mcp.types import CallToolResult, TextContent

from highered_hosted import prewarm
from highered_hosted import server as hosted

EXPECTED_TOOLS = sum(len(p.mcp._tool_manager.list_tools()) for p in hosted.PARTS)


def _payload(r: httpx.Response) -> dict:
    """The JSON-RPC body, whether the server answered as JSON or as one SSE event."""
    if r.headers.get("content-type", "").startswith("application/json"):
        return r.json()
    data = [line[5:].strip() for line in r.text.splitlines() if line.startswith("data:")]
    assert data, r.text
    return json.loads(data[-1])


async def test_every_tool_once_with_metadata():
    mcp = hosted.build()
    tools = await mcp.list_tools()
    assert len(tools) == EXPECTED_TOOLS >= 25
    names = [t.name for t in tools]
    assert len(set(names)) == len(names)
    for t in tools:
        assert t.title and t.description, t.name
        assert t.annotations is not None and t.annotations.read_only_hint is True, t.name


async def test_prompt_carried_over():
    prompts = await hosted.build().list_prompts()
    assert "institution_brief" in {p.name for p in prompts}


def test_prewarm_plan_names_real_tools_with_valid_arguments():
    for part, name, args in prewarm.PLAN:
        tool = part.mcp._tool_manager.get_tool(name)
        assert tool is not None, name
        assert set(args) <= set(tool.parameters["properties"]), name


def test_refuses_to_start_on_demo_keys(monkeypatch):
    for v in hosted.REQUIRED_ENV:
        monkeypatch.delenv(v, raising=False)
    monkeypatch.delenv(hosted.ALLOW_UNKEYED_VAR, raising=False)
    with pytest.raises(SystemExit) as e:
        hosted.check_env()
    assert all(v in str(e.value) for v in hosted.REQUIRED_ENV)
    monkeypatch.setenv(hosted.ALLOW_UNKEYED_VAR, "1")
    hosted.check_env()


def test_security_settings_follow_the_host_list(monkeypatch):
    monkeypatch.setenv(hosted.ALLOWED_HOSTS_VAR, "mcp.example.org, app.example.net")
    s = hosted.security()
    assert s.enable_dns_rebinding_protection
    assert s.allowed_hosts == ["mcp.example.org", "app.example.net"]
    assert s.allowed_origins == ["https://mcp.example.org", "https://app.example.net"]
    monkeypatch.delenv(hosted.ALLOWED_HOSTS_VAR)
    assert not hosted.security().enable_dns_rebinding_protection


async def test_http_endpoint(monkeypatch, tmp_path):
    monkeypatch.setenv("HIGHERED_MCPS_CACHE", str(tmp_path))
    monkeypatch.setenv(hosted.ALLOWED_HOSTS_VAR, "testserver")
    app = hosted.app()
    headers = {"content-type": "application/json", "accept": "application/json, text/event-stream"}
    async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as c:
        r = await c.get("/healthz")
        assert r.status_code == 200 and r.json() == {"status": "ok", "name": hosted.NAME, "version": hosted.__version__}

        init = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "0"}}}
        r = await c.post(hosted.MCP_PATH, json=init, headers=headers)
        assert r.status_code == 200, r.text
        assert _payload(r)["result"]["serverInfo"]["name"] == hosted.NAME

        r = await c.post(hosted.MCP_PATH, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, headers=headers)
        assert r.status_code == 200, r.text
        assert len(_payload(r)["result"]["tools"]) == EXPECTED_TOOLS

        # The prompt as a client form submits it: the optional format box left empty arrives as "".
        r = await c.post(hosted.MCP_PATH, json={"jsonrpc": "2.0", "id": 4, "method": "prompts/get", "params": {
            "name": "institution_brief", "arguments": {"institution": "Coastal Carolina University", "format": ""}}}, headers=headers)
        assert r.status_code == 200, r.text
        assert "Coastal Carolina University" in _payload(r)["result"]["messages"][0]["content"]["text"]

        r = await c.post(hosted.MCP_PATH, json={"jsonrpc": "2.0", "id": 3, "method": "tools/list"}, headers={**headers, "host": "evil.example"})
        assert r.status_code == 421

        r = await c.post(hosted.MCP_PATH, content=b"x" * 10, headers={**headers, "content-type": "text/plain"})
        assert r.status_code == 400


class _Flaky:
    """A stand-in server part whose one tool fails `fails` times, then answers."""

    def __init__(self, fails: int, message: str):
        self.calls, self.fails, self.message = 0, fails, message
        self.mcp = self

    async def call_tool(self, name, args):
        self.calls += 1
        if self.calls <= self.fails:
            raise prewarm.ToolError(self.message)
        return {}


async def test_prewarm_retries_an_upstream_failure_after_a_pause(monkeypatch):
    monkeypatch.setattr(prewarm, "PAUSE", 0.01)
    part = _Flaky(2, "educationdata.urban.org returned a non-JSON response.")
    ok, _secs, _note = await prewarm.warm(part, "resolve_institution", {})
    assert ok and part.calls == 3


async def test_prewarm_gives_up_after_the_last_attempt_and_reports_the_reason(monkeypatch):
    monkeypatch.setattr(prewarm, "PAUSE", 0.01)
    part = _Flaky(99, "Could not reach educationdata.urban.org.")
    ok, _secs, note = await prewarm.warm(part, "resolve_institution", {})
    assert not ok and part.calls == prewarm.ATTEMPTS and note == "Could not reach educationdata.urban.org."


class _Crashing:
    """A stand-in part whose tool crashes the way the SDK reports it: a bare message with the real exception chained."""

    def __init__(self):
        self.mcp = self

    async def call_tool(self, name, args):
        try:
            {}["inst_name"]
        except KeyError as e:
            raise UnexpectedToolError(f"Error executing tool {name}") from e


async def test_prewarm_log_names_the_exception_behind_a_bare_crash(monkeypatch):
    monkeypatch.setattr(prewarm, "PAUSE", 0.01)
    ok, _secs, note = await prewarm.warm(_Crashing(), "resolve_institution", {})
    assert not ok and note == "Error executing tool resolve_institution (KeyError: 'inst_name')"


class _ErrorResult:
    """A stand-in part whose tool reports failure as an error result instead of raising."""

    def __init__(self):
        self.mcp = self

    async def call_tool(self, name, args):
        return CallToolResult(content=[TextContent(type="text", text="Could not reach educationdata.urban.org.")], is_error=True)


async def test_prewarm_counts_an_error_result_as_a_failure(monkeypatch):
    monkeypatch.setattr(prewarm, "PAUSE", 0.01)
    ok, _secs, note = await prewarm.warm(_ErrorResult(), "resolve_institution", {})
    assert not ok and note == "Could not reach educationdata.urban.org."


def test_the_installed_labor_server_can_read_its_bundled_earnings_data():
    from highered_labor_market.sources import ppd
    assert "site-packages" in str(ppd.DIR)  # the installed copy, not the source tree
    assert ppd.meta()["rows"] == 209321 and ppd.for_opeid6("001081")

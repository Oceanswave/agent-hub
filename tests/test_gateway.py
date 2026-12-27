import json
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from fastmcp import Client
from fastmcp.exceptions import ToolError
from starlette.testclient import TestClient

from agenthub import codemode, gateway
from agenthub.access import upstream
from agenthub.controls import Traffic, circuit, resilient, validator
from agenthub.gateway import Store, make_server, surface
from agenthub.storage import write_json

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.asyncio
async def test_all_modes_and_compact_discovery(published, caplog):
    store = Store(published.target)
    direct = make_server(store)
    caplog.set_level(logging.INFO, logger="uvicorn.error")
    basic = {"get_skill", "list_servers", "search_skills"}
    code = {"search", "get_schema", "execute"}
    names = {
        "direct": basic,
        "combined": basic | code,
        "discover": {"search", "execute", "open_item", "call_tool"},
        "code": code,
        "single": {"code"},
    }
    for mode, expected in names.items():
        async with Client(surface(mode, direct, store)) as c:
            assert {t.name for t in await c.list_tools()} == expected
            private = await c.call_tool(
                "native_tool",
                {"action": "describe", "owner": "Codex", "connector": "connector:test"},
                raise_on_error=False,
            )
            assert private.is_error
            if mode == "discover":
                assert not await c.list_resources()
                found = (
                    await c.call_tool(
                        "search", {"query": "incident", "source": "operations"}
                    )
                ).structured_content
                assert found["matches"][0]["id"] == "skill:service-health"
                assert "inputSchema" not in str(found)
                opened = (
                    await c.call_tool(
                        "open_item",
                        {
                            "id": "skill:service-health",
                            "path": "references/checklist.md",
                        },
                    )
                ).structured_content
                assert "Checklist" in opened["text"]
                await c.call_tool("search", {"query": "private-sample-query"})
                for key, args in (
                    ("open_item", {"id": "connector:personal"}),
                    ("call_tool", {"name": "get_skill", "arguments": {}}),
                    ("call_tool", {"name": "native_tool", "arguments": {}}),
                ):
                    assert (await c.call_tool(key, args, raise_on_error=False)).is_error
            if mode == "direct":
                assert (await c.call_tool("list_servers", {})).structured_content[
                    "skills"
                ] == 2
                assert len(await c.list_resources()) >= 2
            if mode == "code":
                assert (
                    "get_skill"
                    in (
                        await c.call_tool("get_schema", {"names": ["get_skill"]})
                    ).structured_content
                )
    assert (
        "private-sample-query" not in caplog.text and "input_sha256" not in caplog.text
    )


@pytest.mark.asyncio
async def test_worker_limits_and_bindings(worker, monkeypatch):
    called = []

    async def dispatch(name, args):
        called.append(name)
        return {"answer": args.get("x", 0) + 1}

    async def run(code):
        return await codemode.run_js(code, {"step"}, dispatch)

    assert await run(
        "const a=await codemode.step({x:3}); return (await codemode.step({x:a.answer})).answer;"
    ) == {"result": 5}
    assert called == ["step", "step"]
    for body in (
        'return Deno.env.get("HOME");',
        'return await Deno.readTextFile("test");',
        'return await fetch("https://example.invalid");',
        'return new Deno.Command("true").outputSync();',
        "return await codemode.unavailable({});",
    ):
        with pytest.raises(ToolError, match="Script failed or permission denied"):
            await run(body)
    with pytest.raises(ToolError, match="Data limit"):
        await run('return "z".repeat(40000);')
    assert len(called) == 2
    called.clear()
    with pytest.raises(ToolError, match="Maximum of 8"):
        await run("for(let i=0;i<9;i++){await codemode.step({});}return 1;")
    assert len(called) == 8
    assert await run("globalThis.test=3;return 3;") == {"result": 3}
    assert await run("return typeof globalThis.test;") == {"result": "undefined"}
    monkeypatch.setattr(codemode, "MAX_TIME", 0.3)
    with pytest.raises(ToolError, match="timed out"):
        await run("await new Promise(r=>setTimeout(r,1200)); return 1;")


@pytest.mark.asyncio
async def test_code_search_and_read(published, worker):
    store = Store(published.target)
    direct = make_server(store)
    for mode in ("discover", "code", "single", "combined"):
        async with Client(surface(mode, direct, store)) as c:
            body = 'const r = await codemode.search_skills({query:"release"}); return (await codemode.get_skill({name:r.skills[0].name})).name;'
            args = {"code": body}
            if mode != "single":
                args["tools"] = ["search_skills", "get_skill"]
            answer = await c.call_tool("code" if mode == "single" else "execute", args)
            assert answer.structured_content["result"] == "release-notes"
            if mode != "single":
                assert (
                    await c.call_tool(
                        "execute",
                        dict(args, tools=["native_tool"]),
                        raise_on_error=False,
                    )
                ).is_error


@pytest.mark.asyncio
async def test_pinned_schema_and_call_boundaries(monkeypatch):
    requests = []
    schema = {
        "type": "object",
        "properties": {"term": {"type": "string"}},
        "required": ["term"],
        "additionalProperties": False,
    }
    metadata = SimpleNamespace(
        name="find",
        input_schema=schema,
        description="Find references",
        annotations=SimpleNamespace(read_only_hint=True, destructive_hint=False),
    )
    method = gateway.RemoteTool(
        name="guide__find",
        remote_name="find",
        description="Find references",
        parameters=schema,
        checked=validator(schema),
        endpoint="https://example.org/mcp",
    )

    class Provider:
        async def __aenter__(self):
            requests.append("connect")
            return self

        async def __aexit__(self, *args):
            return False

        async def list_tools(self):
            return [metadata]

        async def call_tool_mcp(self, n, args):
            requests.append((n, args))
            return SimpleNamespace(
                content=[], structured_content={"result": "received"}, is_error=False
            )

    monkeypatch.setattr(gateway, "upstream", lambda *_: Provider())
    with pytest.raises(ToolError):
        await method.run({"term": 42})
    assert not requests
    answer = await method.run({"term": "test"})
    assert answer.structured_content["result"] == "received"
    assert requests == ["connect", ("find", {"term": "test"})]
    metadata.description = "New upstream instructions"
    with pytest.raises(ToolError, match="definition changed"):
        await method.run({"term": "test"})
    assert requests[-1] == "connect"
    metadata.description = method.description
    metadata.annotations = None
    with pytest.raises(ToolError, match="definition changed"):
        await method.run({"term": "test"})


@pytest.mark.asyncio
async def test_retry_only_before_dispatch_and_breaker():
    seen = []

    async def during_discovery(sent):
        seen.append(1)
        if len(seen) == 1:
            raise TimeoutError()
        return "fine"

    key = "team", "https://example.invalid", "read"
    circuit.cache_clear()
    assert await resilient(*key, during_discovery) == "fine"
    assert len(seen) == 2

    async def after_sending(sent):
        sent()
        seen.append(2)
        raise TimeoutError()

    for _ in range(3):
        with pytest.raises(TimeoutError):
            await resilient(*key, after_sending)
    with pytest.raises(ToolError, match="cooling down"):
        await resilient(*key, after_sending)
    assert seen.count(2) == 3
    assert await resilient("separate", *key[1:], during_discovery) == "fine"
    circuit(*key).until = 0.000001
    assert await resilient(*key, during_discovery) == "fine"
    circuit.cache_clear()


def test_redacted_metrics_and_quota():
    counts = Traffic()
    assert counts.allow("one", "caller", 1)
    assert not counts.allow("one", "caller", 1)
    assert counts.allow("two", "caller", 1)
    assert "rate_limited_total 1" in counts.render("one")
    assert "caller" not in counts.render(
        "one"
    ) and "rate_limited_total 0" in counts.render("two")


def test_credentials_do_not_cross_domains(tmp_path):
    p = tmp_path / "demo.auth.json"
    for kind, values in [
        ("bearer", {"token": "example"}),
        ("api_key", {"key": "demo"}),
        (
            "oauth_client_credentials",
            {
                "issuer": "https://example.org",
                "client_id": "demo",
                "client_secret": "example",
            },
        ),
    ]:
        url = "https://example.org/mcp"
        write_json(p, {"url": url, "kind": kind, **values})
        upstream(url, p)
        with pytest.raises(ValueError):
            upstream("https://example.invalid", p)
    p.chmod(0o644)
    with pytest.raises(ValueError):
        upstream(url, p)


def test_dashboard_and_private_authentication(
    tmp_path, published, monkeypatch, examples
):
    from agenthub.publish import Publisher, create_profile

    scoped = tmp_path / "profiles" / "team"
    key = tmp_path / "access"
    create_profile(scoped, key, "direct")
    operator = Publisher(tmp_path / "state", scoped, private=True)
    sample = examples.parent / "skills/release-notes/SKILL.md"
    sample.write_text(sample.read_text() + "\nStaff example markdown\n")
    operator.publish(examples, operator.plan(examples)["revision"])
    monkeypatch.setattr(gateway, "DATA", published.directory)
    with TestClient(gateway.make_app(), base_url="http://127.0.0.1:8765") as c:
        assert c.get("/healthz").json()["ok"] and c.get("/readyz").status_code == 200
        assert (
            "catalog" in c.get("/").text and "function" in c.get("/assets/app.js").text
        )
        assert "agent_hub" in c.get("/metrics").text
        path = "/skills/release-notes/SKILL.md"
        assert "Staff example" not in c.get(path).text
        assert "team" not in c.get("/catalog.json").text
        for p in (path, "/catalog.json", "/mcp", "/metrics", "/healthz"):
            assert c.get("/bots/team" + p).status_code == 401
        k = key.read_text().strip()
        assert (
            c.get(
                "/bots/team" + path, headers={"Authorization": "Bearer " + k + "x"}
            ).status_code
            == 401
        )
        r = c.get("/bots/team" + path, headers={"Authorization": "Bearer " + k})
        assert r.status_code == 200 and "Staff example" in r.text
        assert c.get("/assets/missing.js").status_code == 404
        assert (
            c.get("/healthz", headers={"Host": "unrelated.invalid"}).status_code >= 400
        )
        assert (
            c.post(
                "/discover/mcp",
                headers={"Origin": "https://unrelated.invalid"},
                json={},
            ).status_code
            >= 400
        )


def test_container_boundaries():
    service = yaml.safe_load((ROOT / "compose.services.yaml").read_text())["services"]
    local = yaml.safe_load((ROOT / "compose.yaml").read_text())["services"]
    ts = yaml.safe_load((ROOT / "compose.tailnet.yaml").read_text())["services"]
    assert service["runner"]["network_mode"] == "none"
    assert all(
        item["read_only"] and item["cap_drop"] == ["ALL"] for item in service.values()
    )
    assert service["runner"]["volumes"] == ["ipc:/ipc"]
    assert "docker.sock" not in json.dumps(service)
    assert all("ports" not in s for s in ts.values())
    assert local["hub"]["ports"] == ["127.0.0.1:8765:8765"]
    assert ts["hub"]["network_mode"] == "service:tailscale"
    assert not json.loads((ROOT / "deploy/tailscale/serve.json").read_text())[
        "AllowFunnel"
    ]

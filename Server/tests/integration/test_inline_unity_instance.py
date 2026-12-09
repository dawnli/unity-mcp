"""
Tests for strict per-call unity_instance routing.
"""
from types import SimpleNamespace

import pytest

from .test_helpers import DummyContext
from core.config import config
from transport.unity_instance_middleware import UnityInstanceMiddleware


class DummyMiddlewareContext:
    def __init__(
        self,
        ctx,
        arguments: dict | None = None,
        uri: str | None = None,
        name: str | None = "manage_scene",
    ):
        self.fastmcp_context = ctx
        self.message = SimpleNamespace(
            arguments=arguments if arguments is not None else {},
            name=name,
        )
        if uri is not None:
            self.message.uri = uri


@pytest.mark.asyncio
async def test_unity_instance_is_popped_from_arguments(monkeypatch):
    monkeypatch.setattr(config, "transport_mode", "stdio")
    mw = UnityInstanceMiddleware()
    ctx = DummyContext()
    args = {"action": "get_active", "unity_instance": "abc123"}

    await mw._inject_unity_instance(DummyMiddlewareContext(ctx, arguments=args))

    assert args == {"action": "get_active"}
    assert await ctx.get_state("unity_instance") == "abc123"
    assert await mw.get_active_instance(ctx) is None


@pytest.mark.asyncio
async def test_missing_unity_instance_errors_and_does_not_autoselect():
    mw = UnityInstanceMiddleware()
    ctx = DummyContext()
    args = {"action": "get_active"}

    with pytest.raises(ValueError, match="unity_instance is required"):
        await mw._inject_unity_instance(DummyMiddlewareContext(ctx, arguments=args))

    assert args == {"action": "get_active"}
    assert await mw.get_active_instance(ctx) is None


@pytest.mark.asyncio
async def test_same_session_may_repeat_same_project_hash():
    mw = UnityInstanceMiddleware()
    ctx = DummyContext()

    await mw._inject_unity_instance(
        DummyMiddlewareContext(ctx, arguments={"unity_instance": "Project@abc123"})
    )
    await mw._inject_unity_instance(
        DummyMiddlewareContext(ctx, arguments={"unity_instance": "abc123"})
    )

    assert await ctx.get_state("unity_instance") == "abc123"
    assert await mw.get_active_instance(ctx) is None


@pytest.mark.asyncio
async def test_same_session_can_switch_project_hash_per_request():
    mw = UnityInstanceMiddleware()
    ctx = DummyContext()

    await mw._inject_unity_instance(
        DummyMiddlewareContext(ctx, arguments={"unity_instance": "ProjectA@aaa111"})
    )
    assert await ctx.get_state("unity_instance") == "ProjectA@aaa111"
    assert await mw.get_active_instance(ctx) is None

    await mw._inject_unity_instance(
        DummyMiddlewareContext(ctx, arguments={"unity_instance": "ProjectB@bbb222"})
    )
    assert await ctx.get_state("unity_instance") == "ProjectB@bbb222"
    assert await mw.get_active_instance(ctx) is None


@pytest.mark.asyncio
async def test_invalid_non_hex_unity_instance_fails_without_poisoning_session():
    mw = UnityInstanceMiddleware()
    ctx = DummyContext()

    with pytest.raises(ValueError, match="Invalid unity_instance 'clientproj'"):
        await mw._inject_unity_instance(
            DummyMiddlewareContext(ctx, arguments={"unity_instance": "clientproj"})
        )

    assert await mw.get_active_instance(ctx) is None

    # Subsequent valid hash on the same session succeeds cleanly.
    await mw._inject_unity_instance(
        DummyMiddlewareContext(ctx, arguments={"unity_instance": "2398971ad994de6263c7eefe"})
    )
    assert await ctx.get_state("unity_instance") == "2398971ad994de6263c7eefe"


@pytest.mark.asyncio
async def test_concurrent_requests_on_shared_session_use_request_scoped_state():
    """Two concurrent requests sharing one session_id must not overwrite each other's unity_instance."""
    import asyncio

    mw = UnityInstanceMiddleware()
    shared_session_store: dict[str, object] = {}

    class SharedSessionRequestContext:
        def __init__(self, session_id: str):
            self.session_id = session_id
            self._request_state: dict[str, object] = {}

        async def set_state(self, key: str, value: object, *, serializable: bool = True) -> None:
            if not serializable:
                self._request_state[key] = value
                return
            self._request_state.pop(key, None)
            shared_session_store[key] = value

        async def get_state(self, key: str, default=None):
            if key in self._request_state:
                return self._request_state[key]
            return shared_session_store.get(key, default)

    ctx_a = SharedSessionRequestContext("shared-antigravity-session")
    ctx_b = SharedSessionRequestContext("shared-antigravity-session")
    barrier = asyncio.Event()
    observed: dict[str, object] = {}

    async def call_project_a(_mc):
        await barrier.wait()
        observed["a"] = await ctx_a.get_state("unity_instance")
        return {"ok": True}

    async def call_project_b(_mc):
        observed["b"] = await ctx_b.get_state("unity_instance")
        barrier.set()
        return {"ok": True}

    await asyncio.gather(
        mw.on_call_tool(
            DummyMiddlewareContext(ctx_a, arguments={"unity_instance": "aaa111222333"}),
            call_project_a,
        ),
        mw.on_call_tool(
            DummyMiddlewareContext(ctx_b, arguments={"unity_instance": "bbb444555666"}),
            call_project_b,
        ),
    )

    assert observed == {"a": "aaa111222333", "b": "bbb444555666"}
    assert shared_session_store == {}

    # A subsequent request on the same shared session that omits unity_instance still fails!
    ctx_missing = SharedSessionRequestContext("shared-antigravity-session")
    with pytest.raises(ValueError, match="unity_instance is required"):
        await mw.on_call_tool(
            DummyMiddlewareContext(ctx_missing, arguments={}),
            call_project_b,
        )


@pytest.mark.asyncio
async def test_empty_unity_instance_errors():
    mw = UnityInstanceMiddleware()
    ctx = DummyContext()

    with pytest.raises(ValueError, match="must not be empty"):
        await mw._inject_unity_instance(
            DummyMiddlewareContext(ctx, arguments={"unity_instance": "  "})
        )


@pytest.mark.asyncio
async def test_port_number_targeting_errors():
    mw = UnityInstanceMiddleware()
    ctx = DummyContext()

    with pytest.raises(ValueError, match="Port-based Unity targeting is not supported"):
        await mw._inject_unity_instance(
            DummyMiddlewareContext(ctx, arguments={"unity_instance": "6401"})
        )


@pytest.mark.asyncio
async def test_resource_uri_query_routes_and_strips_query():
    mw = UnityInstanceMiddleware()
    ctx = DummyContext()
    resource_ctx = DummyMiddlewareContext(
        ctx,
        uri="mcpforunity://editor/state?unity_instance=bbb222",
        name=None,
    )

    await mw._inject_unity_instance(resource_ctx)

    assert await ctx.get_state("unity_instance") == "bbb222"
    assert resource_ctx.message.uri == "mcpforunity://editor/state"


@pytest.mark.asyncio
async def test_resource_without_query_errors():
    mw = UnityInstanceMiddleware()
    ctx = DummyContext()

    with pytest.raises(ValueError, match="unity_instance is required"):
        await mw._inject_unity_instance(
            DummyMiddlewareContext(ctx, uri="mcpforunity://editor/state", name=None)
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "uri",
    [
        "mcpforunity://tool-groups",
        "mcpforunity://scene/gameobject-api",
        "mcpforunity://prefab-api",
    ],
)
async def test_server_only_resources_do_not_require_unity_instance(uri):
    mw = UnityInstanceMiddleware()
    ctx = DummyContext()
    resource_ctx = DummyMiddlewareContext(
        ctx,
        uri=uri,
        name=None,
    )

    async def call_next(_context):
        return {}

    await mw.on_read_resource(resource_ctx, call_next)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tool_name",
    [
        "manage_tools",
        "set_active_instance",
        "debug_request_context",
        "manage_script_capabilities",
    ],
)
async def test_server_only_tools_do_not_require_unity_instance(tool_name):
    mw = UnityInstanceMiddleware()
    ctx = DummyContext()
    tool_ctx = DummyMiddlewareContext(ctx, arguments={}, name=tool_name)

    async def call_next(_context):
        return {"success": True}

    result = await mw.on_call_tool(tool_ctx, call_next)
    assert result == {"success": True}


@pytest.mark.asyncio
async def test_list_tools_marks_unity_instance_required(monkeypatch):
    mw = UnityInstanceMiddleware()

    def fake_registry():
        return [
            {"name": "manage_scene", "unity_target": "manage_scene"},
            {"name": "set_active_instance", "unity_target": None},
        ]

    monkeypatch.setattr("transport.unity_instance_middleware.get_registered_tools", fake_registry)

    ctx = DummyContext()
    tools = [
        SimpleNamespace(name="manage_scene", parameters={"type": "object", "properties": {}}),
        SimpleNamespace(name="set_active_instance", parameters={"type": "object", "properties": {}}),
    ]

    async def call_next(_context):
        return tools

    result = await mw.on_list_tools(DummyMiddlewareContext(ctx), call_next)

    manage_schema = result[0].parameters
    server_schema = result[1].parameters
    assert "unity_instance" in manage_schema["properties"]
    assert "unity_instance" in manage_schema["required"]
    assert "unity_instance" not in server_schema["properties"]


@pytest.mark.asyncio
async def test_set_active_instance_rejects_port(monkeypatch):
    monkeypatch.setattr(config, "transport_mode", "stdio")

    from services.tools.set_active_instance import set_active_instance

    result = await set_active_instance(DummyContext(), instance="6401")

    assert result["success"] is False
    assert "Port-based targeting is not supported" in result["error"]


@pytest.mark.asyncio
async def test_batch_execute_rejects_inner_unity_instance():
    from services.tools.batch_execute import batch_execute

    ctx = DummyContext()
    ctx._state["unity_instance"] = "Proj@abc123"
    commands = [
        {"tool": "manage_scene", "params": {"action": "get_active", "unity_instance": "6402"}},
    ]

    with pytest.raises(ValueError, match="Per-command instance routing is not supported inside batch_execute"):
        await batch_execute(ctx, commands=commands)


@pytest.mark.asyncio
async def test_plugin_hub_register_tools_unions_sessions_and_respects_project_scope(monkeypatch):
    """Registering tools on Editor B must not overwrite Editor A's enabled groups or register global custom tools when project_scoped_tools=True."""
    import asyncio
    from unittest.mock import AsyncMock, MagicMock
    from models.models import ToolDefinitionModel
    from transport.models import RegisterToolsMessage
    from transport.plugin_hub import PluginHub
    from transport.plugin_registry import PluginRegistry

    registry = PluginRegistry()
    loop = asyncio.get_running_loop()
    PluginHub.configure(registry, loop)

    ws_a = object()
    ws_b = object()
    await registry.register("sess-a", "ProjA", "aaaa1111", "2022.3")
    await registry.register("sess-b", "ProjB", "bbbb2222", "2022.3")
    PluginHub._connections = {"sess-a": ws_a, "sess-b": ws_b}

    synced_batches: list[set[str]] = []
    monkeypatch.setattr(
        PluginHub,
        "_sync_server_tool_visibility",
        classmethod(lambda cls, tools: synced_batches.append({t.name for t in tools})),
    )
    monkeypatch.setattr(PluginHub, "_notify_mcp_tool_list_changed", AsyncMock())

    mock_custom_service = MagicMock()
    mock_custom_service.project_scoped_tools = True
    monkeypatch.setattr(
        "services.custom_tool_service.CustomToolService.get_instance",
        lambda: mock_custom_service,
    )

    hub = PluginHub.__new__(PluginHub)
    await hub._handle_register_tools(
        ws_a,
        RegisterToolsMessage(
            type="register_tools",
            tools=[
                ToolDefinitionModel(name="manage_scene", description="scene"),
                ToolDefinitionModel(name="manage_vfx", description="vfx"),
            ],
        ),
    )
    await hub._handle_register_tools(
        ws_b,
        RegisterToolsMessage(
            type="register_tools",
            tools=[
                ToolDefinitionModel(name="manage_scene", description="scene"),
                ToolDefinitionModel(name="custom_proj_b", description="custom"),
            ],
        ),
    )

    # Second sync must include manage_vfx from sess-a AND custom_proj_b from sess-b!
    assert synced_batches[-1] == {"manage_scene", "manage_vfx", "custom_proj_b"}
    # With project_scoped_tools=True, global custom tool registration must be skipped.
    mock_custom_service.register_global_tools.assert_not_called()


@pytest.mark.asyncio
async def test_manage_tools_list_and_toggle_groups():
    from unittest.mock import AsyncMock
    from services.tools.manage_tools import manage_tools

    ctx = DummyContext()
    ctx.enable_components = AsyncMock()
    ctx.disable_components = AsyncMock()
    ctx.reset_visibility = AsyncMock()

    listed = await manage_tools(ctx, action="list_groups")
    assert "groups" in listed and len(listed["groups"]) > 0

    activated = await manage_tools(ctx, action="activate", group="vfx")
    assert activated["activated"] == "vfx"
    ctx.enable_components.assert_awaited_once()

    deactivated = await manage_tools(ctx, action="deactivate", group="vfx")
    assert deactivated["deactivated"] == "vfx"
    ctx.disable_components.assert_awaited_once()

    reset_res = await manage_tools(ctx, action="reset")
    assert reset_res["reset"] is True
    ctx.reset_visibility.assert_awaited_once()


@pytest.mark.asyncio
async def test_plugin_hub_handle_pong_resolves_session_from_websocket():
    """Pong frames with missing or stale session_id still refresh the live socket's heartbeat."""
    import asyncio
    from transport.models import PongMessage
    from transport.plugin_hub import PluginHub
    from transport.plugin_registry import PluginRegistry

    registry = PluginRegistry()
    loop = asyncio.get_running_loop()
    PluginHub.configure(registry, loop)

    ws_live = object()
    await registry.register("sess-live", "ProjA", "aaaa1111", "2022.3")
    PluginHub._connections = {"sess-live": ws_live}
    PluginHub._last_pong = {"sess-live": 0.0}

    hub = PluginHub.__new__(PluginHub)

    # Missing session_id (e.g., pong sent before 'registered' processed on client)
    await hub._handle_pong(PongMessage(type="pong", session_id=None), websocket=ws_live)
    first_pong = PluginHub._last_pong["sess-live"]
    assert first_pong > 0.0

    # Stale session_id from an evicted session should still refresh the live socket's session,
    # and must NOT create an orphan entry for the stale ID.
    PluginHub._last_pong["sess-live"] = 0.0
    await hub._handle_pong(PongMessage(type="pong", session_id="sess-evicted-old"), websocket=ws_live)
    assert PluginHub._last_pong["sess-live"] > 0.0
    assert "sess-evicted-old" not in PluginHub._last_pong

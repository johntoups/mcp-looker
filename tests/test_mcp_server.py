"""Tests that run the MCP server through a real client connection, in memory.

Nothing here reaches Looker: the functions the tools call are replaced.
"""

import asyncio
import threading
import time

import pytest
from mcp import Client

from lookerctl import mcp_server


@pytest.fixture(autouse=True)
def no_looker(monkeypatch):
    """Skip the credential check and make any attempt to connect to Looker fail."""

    def refuse(*_args, **_kwargs):
        raise AssertionError("test tried to connect to Looker")

    monkeypatch.setattr(mcp_server, "verify_env_vars", lambda: None)
    monkeypatch.setattr(mcp_server, "LookerClient", refuse)


async def test_lists_tools():
    async with Client(mcp_server.mcp) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    assert {"run_query", "set_workspace", "sync_with_local_git", "get_dependency_tree"} <= set(
        tools
    )
    assert set(tools["checkout_branch"].input_schema["required"]) == {"project_id", "branch"}
    assert "Export all LookML files" in tools["export_project"].description


async def test_runs_a_tool(monkeypatch):
    monkeypatch.setattr(mcp_server, "build_dependency_graph", lambda _path: "graph")
    monkeypatch.setattr(mcp_server, "find_circular_dependencies", lambda _graph: [["a", "b", "a"]])
    async with Client(mcp_server.mcp) as client:
        result = await client.call_tool("find_circular_deps", {"project_dir": "."})
    assert not result.is_error
    assert result.structured_content["total_cycles"] == 1


async def test_missing_argument_is_refused():
    async with Client(mcp_server.mcp) as client:
        result = await client.call_tool("checkout_branch", {"project_id": "p"})
    assert result.is_error
    assert "branch" in result.content[0].text
    assert "Field required" in result.content[0].text


async def test_failure_says_why(monkeypatch):
    def fail(_path):
        raise RuntimeError("no such project")

    monkeypatch.setattr(mcp_server, "build_dependency_graph", fail)
    async with Client(mcp_server.mcp) as client:
        result = await client.call_tool("find_circular_deps", {"project_dir": "."})
    assert result.is_error
    assert "no such project" in result.content[0].text


async def test_tools_never_overlap(monkeypatch):
    counter = threading.Lock()
    running = 0
    most = 0

    def slow(_path):
        nonlocal running, most
        with counter:
            running += 1
            most = max(most, running)
        time.sleep(0.05)
        with counter:
            running -= 1
        return "graph"

    monkeypatch.setattr(mcp_server, "build_dependency_graph", slow)
    monkeypatch.setattr(mcp_server, "find_circular_dependencies", lambda _graph: [])
    async with Client(mcp_server.mcp) as client:
        calls = [client.call_tool("find_circular_deps", {"project_dir": "."}) for _ in range(5)]
        results = await asyncio.gather(*calls)
    assert not any(result.is_error for result in results)
    assert most == 1

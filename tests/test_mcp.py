"""The commands as an MCP server. One JSON-RPC message goes in on each line, and at most one comes out."""

from __future__ import annotations

import io
import json
import os
import re
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from brain import VERSION, agent, choice, db, mcp, memory

SRC = Path(mcp.__file__).resolve().parents[1]
CHILD = [sys.executable, "-m", "brain.mcp"]


@pytest.fixture
def talk(home):
    """The owner picked Muse in the app, and the free keys stay off. So no test asks an AI or the Keychain."""
    choice.save(way="muse", keys_too=False)
    return mcp.Talk()


def line(method, params=None, number=1):
    return json.dumps({"jsonrpc": "2.0", "id": number, "method": method} | ({} if params is None else {"params": params}))


def ask(talk, method, params=None):
    out = talk.answer(line(method, params))
    assert (out["jsonrpc"], out["id"]) == ("2.0", 1) and set(out) == {"jsonrpc", "id", "result"}, out
    return out["result"]


def wrong(talk, words):
    """The code and the words of the error."""
    out = talk.answer(words)
    assert set(out) == {"jsonrpc", "id", "error"}, out
    return out["error"]["code"], out["error"]["message"]


def call(talk, command, /, **values):
    """(is it an error, the JSON object of the command)"""
    out = ask(talk, "tools/call", {"name": command, "arguments": values})
    assert [c["type"] for c in out["content"]] == ["text"]
    return out["isError"], json.loads(out["content"][0]["text"])


# Hello -----------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("asked, said", [
    ("2024-11-05", "2024-11-05"), ("2025-03-26", "2025-03-26"), ("2025-06-18", "2025-06-18"), ("2025-11-25", "2025-11-25"),
    ("2099-01-01", "2025-11-25"), (None, "2025-11-25"), (["2024-11-05"], "2025-11-25"),
])  # fmt: skip
def test_hello(talk, asked, said):
    out = ask(talk, "initialize", {"protocolVersion": asked, "capabilities": {}, "clientInfo": {"name": "x", "version": "1"}})
    assert out["protocolVersion"] == said and out["capabilities"] == {"tools": {}} and out["serverInfo"] == {"name": "sales-sq", "version": VERSION}
    assert "Start with status." in out["instructions"] and all(x in out["instructions"] for x in agent.OWNER_ONLY) and len(out["instructions"]) < 2000


@pytest.mark.parametrize("info, who", [
    ({"name": "claude-code"}, "Claude"), ({"name": "Claude"}, "Claude"), ({"name": "Muse"}, "Muse"), ({"name": "com.meta.muse"}, "Muse"),
    ({"name": "other"}, "AI agent"), ({"name": 5}, "AI agent"), ({}, "AI agent"), ("Claude", "AI agent"), (None, "AI agent"),
])  # fmt: skip
def test_the_app_says_who_it_is(talk, conn, info, who):
    choice.save(way="muse" if who == "Muse" else "claude")
    ask(talk, "initialize", {"clientInfo": info})
    assert call(talk, "status")[1]["who"] == who == agent.seen(conn)["who"]


# The commands ----------------------------------------------------------------------------------------------------------


def test_the_tools_are_the_commands(talk):
    tools = ask(talk, "tools/list")["tools"]
    assert [t["name"] for t in tools] == [c.name for c in agent.COMMANDS]
    for t, c in zip(tools, agent.COMMANDS, strict=True):
        shape = t["inputSchema"]
        assert t["description"] == c.say and re.fullmatch(r"[a-z][a-z-]{0,63}", t["name"])
        assert (shape["type"], shape["additionalProperties"], list(shape["properties"])) == ("object", False, [a.name for a in c.args])
        assert shape["required"] == [a.name for a in c.args if a.must]
        assert t["annotations"] == {"readOnlyHint": not c.changes, "destructiveHint": False, "openWorldHint": c.name in ("brief", "save")}
    save = next(t for t in tools if t["name"] == "save")["inputSchema"]["properties"]
    assert save["work"]["enum"] == list(agent.WORKS) and {k: v["type"] for k, v in save.items()} == {"work": "string", "id": "integer", "result": "object"}
    answer = next(t for t in tools if t["name"] == "answer")["inputSchema"]["properties"]
    assert answer["nothing"] == {"type": "boolean", "description": agent.BY_NAME["answer"].args[2].say}


def test_a_command_runs_with_its_values(talk, conn):
    bad, out = call(talk, "add-brand", name="Caf\u00e9 Moon \U0001f319", category="Lamps")
    assert not bad and out["ok"] and db.scalar(conn, "SELECT name FROM brands WHERE id=?", out["id"]) == "Caf\u00e9 Moon \U0001f319"
    assert call(talk, "brand", id=out["id"])[1]["category"] == "Lamps" and call(talk, "answer", question="skip", nothing=True)[1]["ok"]
    bad, out = call(talk, "answer", question="offer", boxes={"offer": "We film one short video."})
    assert not bad and "We film one short video" in out["learned"]
    assert call(talk, "brand", id=99) == (True, {"ok": False, "say": "There is no such brand."})


def test_the_word_of_the_owner_counts_here_too(talk):
    choice.save(way="keys")
    assert call(talk, "status") == (False, {"ok": True, "connected": False, "say": agent.NOT_YET})
    assert call(talk, "brands") == (True, {"ok": False, "say": agent.NOT_YET})


@pytest.mark.parametrize("params, say", [
    ({"name": "approve", "arguments": {"id": 1}}, 'There is no command "approve"'), ({"name": "help"}, 'There is no command "help"'),
    ({"name": "brand"}, 'brand needs "id"'), ({"name": "brand", "arguments": {"id": "x"}}, "whole number"),
    ({"name": "brand", "arguments": {"id": True}}, "whole number"),
    ({"name": "brand", "arguments": {"id": 1, "yes": 1}}, 'does not know "yes"'), ({"name": "brand", "arguments": [1]}, "one JSON object"),
    ({"arguments": {}}, "the name of one command"), ({"name": ["brand"]}, "the name of one command"), (["brand"], "params must be one JSON object"),
])  # fmt: skip
def test_wrong_tools_and_values(talk, conn, params, say):
    code, words = wrong(talk, line("tools/call", params))
    assert code == -32602 and say in words and agent.seen(conn) == {}  # nothing ran


def test_an_error_that_nobody_expected(talk, monkeypatch, capsys):
    def breaks(*_):
        raise KeyError("mira@claymoon.example.com")

    monkeypatch.setattr(memory, "find", breaks)
    assert call(talk, "notes", find="lamp") == (True, {"ok": False, "say": agent.FAILED})
    monkeypatch.setattr(mcp, "tool", breaks)
    assert wrong(talk, line("tools/list")) == (-32603, agent.FAILED)
    said = capsys.readouterr()
    assert said.out == "" and said.err.count("Unexpected: KeyError in test_mcp.py") == 2 and "mira" not in said.err
    assert ask(talk, "ping") == {}  # the talk goes on


# Messages --------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("words", ["", "  \n", '{"jsonrpc":"2.0","method":"notifications/initialized"}', '{"jsonrpc":"2.0","method":"dance"}',
                                   '{"jsonrpc":"2.0","method":"tools/call","params":{"name":"stop-email"}}', '{"jsonrpc":"2.0","id":7,"result":{}}',
                                   '{"jsonrpc":"2.0","id":7,"error":{"code":1,"message":"x"}}'])  # fmt: skip
def test_what_needs_no_answer(talk, conn, words):
    assert talk.answer(words) is None and talk.answer(words.encode()) is None
    assert agent.seen(conn) == {} and db.note(conn, "paused") == ""


@pytest.mark.parametrize("words, code", [
    ("{", -32700), ("hello", -32700), (b"\xff\xfe\x00", -32700), ("[" * 100_000, -32700), ('{"id": ' + "1" * 5000 + "}", -32700),
    ("[]", -32600), ("5", -32600), ("null", -32600), ('[{"jsonrpc":"2.0","id":1,"method":"ping"}]', -32600), ("{}", -32600), ('{"id": 1}', -32600),
    ('{"id": 1, "method": 5}', -32600), ('{"id": null, "method": "ping"}', -32600), ('{"id": true, "method": "ping"}', -32600),
    ('{"id": [1], "method": "ping"}', -32600), ('{"id": 1e999, "method": "ping"}', -32600), ('{"id": NaN, "method": "ping"}', -32600),
])  # fmt: skip
def test_bad_messages(talk, words, code):
    out = talk.answer(words)
    assert (out["error"]["code"], out["id"]) == (code, None) and json.loads(json.dumps(out, allow_nan=False)) == out
    assert ask(talk, "ping") == {}


def test_ids_come_back_as_they_were(talk):
    for number in (0, 7, -1, "", "a-1", 10**20):
        assert talk.answer(line("ping", number=number)) == {"jsonrpc": "2.0", "id": number, "result": {}}
    assert talk.answer('{"id": 3, "method": "ping", "params": null}') == {"jsonrpc": "2.0", "id": 3, "result": {}}
    for method in ("resources/list", "prompts/list", "Ping", "", "x" * 500):
        code, say = wrong(talk, line(method))
        assert code == -32601 and len(say) < 120


def test_nothing_else_gets_between_the_messages(talk, monkeypatch):
    def noisy(name, given, who):
        print("noise")
        return {"ok": True}

    monkeypatch.setattr(agent, "do", noisy)
    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(f"{line('tools/call', {'name': 'status'})}\n\n{line('ping', number=2)}\n".encode())))
    monkeypatch.setattr("sys.stdout", out)
    monkeypatch.setattr("sys.stderr", err)
    mcp.main()
    assert [json.loads(x)["id"] for x in out.getvalue().splitlines()] == [1, 2] and err.getvalue() == "noise\n"


# A real program --------------------------------------------------------------------------------------------------------


@pytest.fixture
def child(talk, home):
    """The server as a program of its own, in the folder of this test. If it does not answer, it is ended, so a test never waits for good."""
    p = subprocess.Popen(CHILD, env={"PATH": "/usr/bin:/bin", "HOME": str(home), "BRAIN_HOME": str(home), "PYTHONPATH": str(SRC), "PYTHONDONTWRITEBYTECODE": "1"},
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=os.path.dirname(home))  # fmt: skip
    end = threading.Timer(30, p.kill)
    end.start()
    yield p
    end.cancel()
    p.kill()
    p.wait()
    for pipe in (p.stdin, p.stdout, p.stderr):
        pipe.close()


def test_a_whole_talk_with_the_program(child, conn):
    choice.save(way="claude")

    def say(words):
        child.stdin.write(words.encode() + b"\n")
        child.stdin.flush()

    def hear():
        return json.loads(child.stdout.readline())

    say(line("initialize", {"protocolVersion": "2025-06-18", "clientInfo": {"name": "claude-code", "version": "2"}}, "first"))
    out = hear()
    assert out["id"] == "first" and out["result"]["protocolVersion"] == "2025-06-18"
    say('{"jsonrpc":"2.0","method":"notifications/initialized"}')
    say(line("tools/list", number=2))
    out = hear()
    assert out["id"] == 2 and len(out["result"]["tools"]) == len(agent.COMMANDS)
    say("this is no JSON")
    assert hear()["error"]["code"] == -32700
    say(line("tools/call", {"name": "add-brand", "arguments": {"name": "Caf\u00e9 Moon", "category": "Lamps\nand more"}}, 3))
    out = hear()
    assert out["id"] == 3 and out["result"]["isError"] is False
    say(line("tools/call", {"name": "status"}, 4))
    out = json.loads(hear()["result"]["content"][0]["text"])
    assert out["who"] == "Claude" and "Decide on 1 new brand in Brands." in out["needs_owner"]
    assert db.scalar(conn, "SELECT category FROM brands") == "Lamps and more" and agent.seen(conn)["command"] == "status"
    child.stdin.close()
    assert child.wait(20) == 0  # it ends when nobody talks any more
    assert child.stdout.read() == child.stderr.read() == b""


def test_the_program_ends_quietly_when_nobody_listens(child):
    child.stdout.close()
    child.stdin.write(f"{line('ping')}\n{line('ping')}\n".encode())
    child.stdin.close()
    assert child.wait(20) == 0 and child.stderr.read() == b""

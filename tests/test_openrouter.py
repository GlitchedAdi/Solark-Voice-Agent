"""The brain with OpenRouter as its backup, against local stand-ins for both companies."""
import json

import pytest

from solark import brain as brain_module
from solark import config, openrouter, vault
from solark.brain import FAILED
from test_brain import b, call, responses, text  # noqa: F401  (b is a fixture)


def delta(finish=None, **d):
    return {"model": "some/model", "choices": [{"delta": d, "finish_reason": finish}]}


def tool(name, args, id="or1"):
    """A function call that arrives in two pieces."""
    whole = json.dumps(args)
    return [delta(tool_calls=[{"index": 0, "id": id, "function": {"name": name, "arguments": whole[:3]}}]),
            delta("tool_calls", tool_calls=[{"index": 0, "function": {"arguments": whole[3:]}}])]


@pytest.fixture
def r(b, serve, monkeypatch):  # noqa: F811
    """b with an OpenRouter key. b.router_replies: lists of chunks, or (status, message)."""
    b.router_replies, b.router_seen = [], []

    def handler(method, path, query, body, headers):
        assert headers["Authorization"] == "Bearer sk-or-v1-test"
        b.router_seen.append(body)
        reply = b.router_replies.pop(0)
        if isinstance(reply, tuple):
            return reply[0], "application/json", json.dumps({"error": {"code": reply[0], "message": reply[1]}})
        return 200, "text/event-stream", ": OPENROUTER PROCESSING\n\n" + "".join(
            f"data: {json.dumps(c)}\n\n" for c in reply) + "data: [DONE]\n\n"
    url = serve(handler)
    monkeypatch.setattr(brain_module, "Router", lambda key: openrouter.Router(key, url))
    vault.put("openrouter", "sk-or-v1-test")
    return b


def test_takes_over_when_gemini_is_used_up_and_hands_back(r):
    replies, seen, said, *_ = r.x
    r.down["gemini-helium"] = (429, 0)
    thought = {"type": "reasoning.text", "index": 0}
    r.router_replies += [
        [delta(reasoning_details=[{**thought, "text": "Let me "}]), delta(reasoning_details=[{**thought, "text": "look."}]),
         delta(content="Checking your "), delta(content="reminders. "), *tool("reminder", {"action": "list"})],
        [delta(content="Nothing is set, master."), delta("stop")]]
    r.handle("any reminders?")
    assert " ".join(said) == "Checking your reminders. Nothing is set, master."
    first, second = r.router_seen
    assert first["model"] == "openrouter/auto" and first["plugins"] == [{"id": "auto-router", "cost_tier": "low"}]
    assert first["provider"] == {"data_collection": "deny"} and first["session_id"] == second["session_id"]
    assert first["messages"][0]["role"] == "system" and any(t["function"]["name"] == "reminder" for t in first["tools"])
    asked, answer = second["messages"][-2:]
    assert asked["tool_calls"][0]["function"] == {"name": "reminder", "arguments": '{"action": "list"}'}
    assert asked["reasoning_details"] == [{**thought, "text": "Let me look."}]
    assert answer == {"role": "tool", "tool_call_id": "or1", "content": '{"output": "[]"}'}
    # Gemini works again. It gets the same conversation, and every call in it has a signature.
    r.down.clear()
    r.resting.clear()
    replies.append(([text("Still nothing, master.")], "STOP"))
    r.handle("and now?")
    assert said[-1] == "Still nothing, master." and responses(seen[0])[0]["id"] == "or1" and len(r.router_seen) == 2


def test_gemini_calls_and_pictures_carry_over(r):
    replies, _, said, *_ = r.x
    r.tools["take_screenshot"].run = lambda ctx, **a: b"jpeg"
    replies.append(([call("take_screenshot", {}, id="g1")], "STOP"))
    handled = r._run_calls
    r._run_calls = lambda calls: (r.down.update({"gemini-helium": (429, 0)}), handled(calls))[1]
    r.router_replies.append([delta(content="A blue window, master."), delta("stop")])
    r.handle("what is on my screen?")
    assert said == ["A blue window, master."]
    asked, answer, picture = r.router_seen[0]["messages"][-3:]
    assert asked["tool_calls"][0]["id"] == answer["tool_call_id"] and "attached" in answer["content"]
    assert picture["content"][1]["image_url"]["url"] == "data:image/jpeg;base64,anBlZw=="


def test_costs_nothing_while_gemini_is_only_slow(r, monkeypatch):
    monkeypatch.setattr(brain_module, "HEDGE", 0.1)
    r.late["gemini-helium"] = 0.6
    r.x[0].append(([text("Here, master.")], "STOP"))
    r.handle("tell me about jazz")
    assert r.x[2] == ["Here, master."] and not r.router_seen


def test_openrouter_first_with_gemini_behind_it(r):
    r.cfg["brain"].update(openrouter_first=True, openrouter_spend="high")
    r.router_replies.append((402, "Insufficient credits"))
    r.x[0].append(([text("Here, master.")], "STOP"))
    r.handle("tell me about jazz")
    assert r.x[2] == ["Here, master."] and r.router_seen[0]["plugins"][0]["cost_tier"] == "high"
    assert r._ready() == ["gemini-helium"]      # no use in asking again for a while


@pytest.mark.parametrize("error,said", [((402, "x"), "OpenRouter account is out of credits"), ((429, "x"), "OpenRouter's rate limit"),
                                        ((401, "x"), "OpenRouter rejected my key"), ((503, "x"), "OpenRouter is having trouble")])
def test_only_an_openrouter_key(r, monkeypatch, error, said):
    monkeypatch.setattr(vault, "gemini_key", lambda: None)
    r.client = None
    r.router_replies.append([delta(content="Hello, master."), delta("stop")])
    r.handle("tell me about jazz")
    assert r.x[2] == ["Hello, master."] and not r.opened
    r.router_replies.append(error)
    r.handle("and blues?")
    assert said in r.x[2][-1] and "Gemini" not in r.x[2][-1]


def test_broken_replies_are_asked_for_again(r, monkeypatch):
    monkeypatch.setattr(vault, "gemini_key", lambda: None)
    r.client = None
    r.router_replies += [
        [delta("tool_calls", tool_calls=[{"index": 0, "id": "x", "function": {"name": "reminder", "arguments": '{"act'}}])],
        [delta(content="Fine now, master."), delta("stop")]]
    r.handle("any reminders?")
    assert r.x[2] == ["Fine now, master."]
    # An error in the middle of a reply that began well.
    r.router_replies.append([delta(content="Well, "), {"error": {"code": 502, "message": "gone"}}])
    r.handle("tell me about jazz")
    assert "OpenRouter is having trouble" in r.x[2][-1] and FAILED in r.contents[-1].parts[0].text


def test_lessons_use_openrouter_last(r):
    r.router_replies.append([delta(content='```json\n{"new": []}\n```'), delta("stop")])
    assert r.ask("x", schema={"type": "object"}, background=True).text == "Working on the invoice." and not r.router_seen
    r.client = None
    r._connect_gemini = lambda: False
    r._connect()
    assert r.ask("x", schema={"type": "object"}, background=True).text == '{"new": []}'
    assert r.router_seen[0]["response_format"]["json_schema"]["schema"] == {"type": "object"}


def test_no_key_changes_nothing(b):  # noqa: F811
    b._connect()
    assert b.router is None and b._ready() == ["gemini-helium"]


def test_model_name_is_checked(tmp_path):
    file = tmp_path / "c.toml"
    file.write_text('[brain]\nopenrouter_model = "auto"\n')
    with pytest.raises(ValueError, match="openrouter_model"):
        config.load(file)

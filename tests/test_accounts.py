"""Gmail, Slack, the key store and setup, against local stand-ins for the services."""
import base64
import email
import json
import threading
import time
from types import SimpleNamespace

import pytest
import requests

from solark import config, vault
from solark.tools import mail as mail_module
from solark.tools import slack as slack_module
from solark.tools.registry import ToolError


@pytest.fixture
def ctx():
    c = SimpleNamespace(cancel=threading.Event(), asked=[], answer=True)
    c.approve = lambda action, detail="": (c.asked.append((action, detail)), c.answer)[1]
    return c


def b64(text):
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


# --- Gmail ---
@pytest.fixture
def gmail(serve, monkeypatch):
    box = {f"m{n}": {"id": f"m{n}", "threadId": f"t{n}", "labelIds": ["INBOX", "UNREAD"], "snippet": "Hi &amp; bye",
                     "payload": {"headers": [{"name": "From", "value": f"Shop {n} <s{n}@x.com>"},
                                             {"name": "Subject", "value": f"Sale {n}"},
                                             {"name": "Message-ID", "value": f"<{n}@x>"}]}} for n in range(1203)}
    box["m0"]["payload"].update(mimeType="multipart/mixed", parts=[
        {"mimeType": "multipart/alternative", "parts": [
            {"mimeType": "text/html", "body": {"data": b64("<style>x{}</style><p>Rich</p>")}},
            {"mimeType": "text/plain", "body": {"data": b64("Plain caf\u00e9")}}]},
        {"mimeType": "application/pdf", "filename": "bill.pdf", "body": {"attachmentId": "a"}}])
    sent, batches = [], []

    def handler(method, path, query, body, headers):
        def ok(data):
            return 200, "application/json", json.dumps(data)
        if path == "/messages" and method == "GET":
            ids = [i for i, m in box.items() if "TRASH" not in m["labelIds"]] if query["q"] != "none" else []
            start = int(query.get("pageToken", 0))
            end = start + int(query["maxResults"])
            return ok({"messages": [{"id": i} for i in ids[start:end]],
                       **({"nextPageToken": str(end)} if end < len(ids) else {})})
        if path == "/messages/batchModify":
            assert len(body["ids"]) <= 1000
            batches.append(len(body["ids"]))
            for i in body["ids"]:
                labels = set(box[i]["labelIds"]) | set(body["addLabelIds"])
                box[i]["labelIds"] = sorted(labels - set(body["removeLabelIds"]))
            return 204, "application/json", ""
        if path == "/messages/send":
            sent.append(body)
            return ok({"id": "new"})
        if path.removeprefix("/messages/") in box:
            return ok(box[path.removeprefix("/messages/")])
        return 404, "application/json", json.dumps({"error": {"message": "Not found"}})
    monkeypatch.setattr(mail_module, "BASE", serve(handler))
    monkeypatch.setattr(mail_module.mail, "session", requests.Session)
    return SimpleNamespace(box=box, sent=sent, batches=batches)


def test_mail_search_and_read(gmail, ctx):
    out = mail_module.mail_search(ctx, limit=3)
    assert out.count("id=m") == 3 and "Hi & bye" in out and "UNREAD" in out and "more messages" in out
    assert mail_module.mail_search(ctx, "none") == "No matching mail"
    text = mail_module.mail_read(ctx, "m0")
    assert "Plain caf\u00e9" in text and "Rich" not in text and "bill.pdf" in text
    with pytest.raises(ToolError, match="not a message id"):
        mail_module.mail_read(ctx, "../profile")
    with pytest.raises(ToolError, match="404"):
        mail_module.mail_read(ctx, "zzz")


def test_mail_bulk_delete_states_the_real_count_and_can_be_undone(gmail, ctx):
    ctx.answer = False
    with pytest.raises(ToolError, match="said no"):
        mail_module.mail_delete(ctx, query="category:promotions")
    assert not gmail.batches and "1203 emails" in ctx.asked[0][0] and "Sale 0" in ctx.asked[0][0]
    ctx.answer = True
    assert "Moved 1203" in mail_module.mail_delete(ctx, query="category:promotions")
    assert gmail.batches == [1000, 203] and "TRASH" in gmail.box["m5"]["labelIds"]
    assert "Restored 1203" in mail_module.mail_undo_delete(ctx)
    assert "TRASH" not in gmail.box["m5"]["labelIds"] and "INBOX" in gmail.box["m5"]["labelIds"]
    with pytest.raises(ToolError):
        mail_module.mail_undo_delete(ctx)
    with pytest.raises(ToolError, match="either"):
        mail_module.mail_delete(ctx, ["m1"], "x")
    with pytest.raises(ToolError, match="either"):
        mail_module.mail_delete(ctx, query=" ")   # an empty query would match every email


def test_each_deletion_can_be_undone_in_turn(gmail, ctx):
    mail_module.mail_delete(ctx, ["m1", "m2"])
    mail_module.mail_delete(ctx, ["m3"])
    out = mail_module.mail_undo_delete(ctx)
    assert "Restored 1 " in out and "deletion of 2 email" in out and "TRASH" in gmail.box["m1"]["labelIds"]
    assert mail_module.mail_undo_delete(ctx) == "Restored 2 email(s) to the inbox."


def test_mail_reply_and_update(gmail, ctx):
    mail_module.mail_send(ctx, "Thanks caf\u00e9", reply_to_id="m1")
    message = email.message_from_bytes(base64.urlsafe_b64decode(gmail.sent[0]["raw"]))
    assert message["To"] == "Shop 1 <s1@x.com>" and message["Subject"] == "Re: Sale 1"
    assert message["In-Reply-To"] == "<1@x>" and gmail.sent[0]["threadId"] == "t1"
    assert "s1@x.com" in ctx.asked[0][0] and "Thanks" in ctx.asked[0][1]
    for bad in ("Bob", "a@b.c\nBcc: evil@x.com"):
        with pytest.raises(ToolError):
            mail_module.mail_send(ctx, "x", to=bad)
    assert len(gmail.sent) == 1
    mail_module.mail_update(ctx, "archive", ["m2"])
    assert gmail.box["m2"]["labelIds"] == ["UNREAD"] and len(ctx.asked) == 1


# --- Slack ---
@pytest.fixture
def workspace(serve, monkeypatch):
    now = time.time()
    calls = []
    users = [{"id": "U1", "profile": {"display_name": "me"}}, {"id": "U2", "profile": {"real_name": "Asha Rao"}}]
    channels = [{"id": "C1", "name": "general", "is_channel": True}, {"id": "C2", "name": "ops-alerts", "is_channel": True},
                {"id": "D1", "is_im": True, "user": "U2"}, {"id": "C3", "name": "quiet"},
                {"id": "G1", "is_mpim": True, "name": "mpdm-asha--bob--me-1"}, {"id": "C4", "name": "locked"}]
    history = {
        "C1": [{"ts": f"{now - 50:.6f}", "user": "U2", "text": "<@U1> can you ship <https://x.co|the fix> today? &lt;3"},
               {"ts": f"{now - 60:.6f}", "user": "U2", "subtype": "channel_join", "text": "joined"},
               {"ts": f"{now - 7200:.6f}", "user": "U2", "text": "already read"}],
        "C2": [{"ts": f"{now - 30:.6f}", "username": "PagerBot", "text": "Disk full"}],
        "D1": [{"ts": f"{now - 20:.6f}", "user": "U2", "text": "lunch?"}, {"ts": f"{now - 10:.6f}", "user": "U1", "text": "yes"}],
        "C3": [], "G1": [], "C4": None}

    def handler(method, path, query, body, headers):
        name, args = path.strip("/"), {**query, **body}
        calls.append((name, args))

        def reply(**data):
            return 200, "application/json", json.dumps({"ok": True, **data})
        if name == "auth.test":
            return reply(user_id="U1")
        if name == "users.list":
            page = int(args.get("cursor") or 0)
            return reply(members=[users[page]], response_metadata={"next_cursor": "1" if page == 0 else ""})
        if name == "users.conversations":
            return reply(channels=channels)
        if name == "conversations.info":
            return reply(channel={"id": args["channel"], **({"last_read": f"{now - 3600:.6f}"} if args["channel"] == "C1" else {})})
        if name == "conversations.history":
            found = history[args["channel"]]
            if found is None:
                return 200, "application/json", json.dumps({"ok": False, "error": "not_in_channel"})
            return reply(messages=[m for m in found if float(m["ts"]) > float(args["oldest"])], has_more=False)
        if name == "conversations.replies":
            return reply(messages=[m for m in history[args["channel"]] if m["ts"] == args["ts"]])
        if name in ("chat.postMessage", "chat.delete"):
            return reply()
        return 200, "application/json", json.dumps({"ok": False, "error": "unknown_method"})
    monkeypatch.setattr(slack_module, "slack", slack_module.Slack(serve(handler) + "/"))
    vault.put("slack", "xoxp-test")
    return SimpleNamespace(calls=calls, history=history)


def test_slack_brief(workspace, ctx):
    out = slack_module.slack_catch_up(ctx)
    assert "@me can you ship the fix today? <3" in out and "Asha Rao" in out
    assert "PagerBot: Disk full" in out and "lunch?" in out
    assert "already read" not in out and "joined" not in out and "yes" not in out and "quiet" not in out
    assert "#locked" in out and "could not read" in out
    assert out.index("DM with Asha Rao") < out.index("#general")
    assert "already read" in slack_module.slack_catch_up(ctx, unread_only=False, channels=["#general"])


def test_slack_send_and_delete(workspace, ctx):
    slack_module.slack_send(ctx, "asha", "on my way <now>")
    assert workspace.calls[-1][1]["channel"] == "D1" and workspace.calls[-1][1]["text"] == "on my way &lt;now&gt;"
    assert "Asha Rao" in ctx.asked[0][0] and "on my way" in ctx.asked[0][0]
    theirs, mine = (m["ts"] for m in workspace.history["D1"])
    with pytest.raises(ToolError, match="someone else"):
        slack_module.slack_delete(ctx, "asha", theirs)
    ctx.answer = False
    with pytest.raises(ToolError, match="said no"):
        slack_module.slack_delete(ctx, "asha", mine)
    assert workspace.calls[-1][0] != "chat.delete"
    ctx.answer = True
    slack_module.slack_delete(ctx, "asha", mine)
    assert workspace.calls[-1][0] == "chat.delete"
    find = lambda name: slack_module.slack.resolve(name)["id"]
    assert find("Asha Rao") == find("@asha") == find("DM with Asha Rao") == "D1" and find("bob") == "G1"
    with pytest.raises(ToolError, match=r"id C1"):
        find("l")       # several match, so it lists them with ids
    with pytest.raises(ToolError, match="Give a channel"):
        find("#")
    with pytest.raises(ToolError, match="No conversation"):
        slack_module.slack_send(ctx, "nobody", "x")


def test_not_connected_is_explained(ctx):
    with pytest.raises(ToolError, match="connect_account"):
        mail_module.Mail().session()
    with pytest.raises(ToolError, match="connect_account"):
        slack_module.Slack().client()


def test_vault_is_encrypted_and_persistent():
    vault.put("gemini", "AIza-secret")
    vault.put("slack", "xoxp-secret")
    raw = (config.DATA / "vault.bin").read_bytes()
    assert b"secret" not in raw and vault.gemini_key() == "AIza-secret"
    vault.put("slack", None)
    assert vault.get("slack") is None and vault.get("gemini") == "AIza-secret"


def test_setup_checks_the_gemini_key(serve, monkeypatch, capsys):
    from google import genai
    from google.genai import types
    from solark import connect

    def handler(method, path, query, body, headers):
        key = {k.lower(): v for k, v in headers.items()}["x-goog-api-key"]
        if key != "good":
            return 400, "application/json", json.dumps({"error": {"code": 400, "message": "API key not valid."}})
        return 200, "application/json", json.dumps({"models": [{"name": "models/gemini-helium"}]})
    url, real = serve(handler), genai.Client
    monkeypatch.setattr(genai, "Client", lambda api_key: real(api_key=api_key, http_options=types.HttpOptions(base_url=url)))
    monkeypatch.setattr(connect.webbrowser, "open", lambda u: True)
    typed = iter(["bad", '"good"', ""])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(typed))
    connect.run("gemini")
    assert vault.gemini_key() == "good" and "did not accept" in capsys.readouterr().out


def test_setup_slack_link_and_token(workspace, monkeypatch, capsys):
    import slack_sdk
    from urllib.parse import parse_qs, urlsplit
    from solark import connect
    opened, real = [], slack_sdk.WebClient
    monkeypatch.setattr(slack_sdk, "WebClient", lambda token: real(token, base_url=slack_module.slack.base_url))
    monkeypatch.setattr(connect.webbrowser, "open", opened.append)
    typed = iter(["y", "xoxb-bot", "xoxp-mine", ""])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(typed))
    connect.run("slack")
    manifest = json.loads(parse_qs(urlsplit(opened[0]).query)["manifest_json"][0])
    assert "chat:write" in manifest["oauth_config"]["scopes"]["user"]
    assert vault.get("slack") == "xoxp-mine", capsys.readouterr().out


def test_reading_web_pages(serve, ctx, monkeypatch):
    from solark.tools import web

    def handler(method, path, query, body, headers):
        if path == "/missing":
            return 404, "text/html", "gone"
        if path == "/pdf":
            return 200, "application/pdf", "%PDF"
        return 200, "text/html; charset=utf-8", "<title>T</title><script>var x</script><h1>Goa</h1><p>1.5 million caf\u00e9s</p>" * 9
    url = serve(handler)
    for inside in (url, "http://localhost/x", "http://192.168.1.1/", "http://[::1]/", "file:///C:/x", "nonsense"):
        with pytest.raises(ToolError):
            web.read_web_page(ctx, inside)
    monkeypatch.setattr(web, "_public", lambda u: None)
    out = web.read_web_page(ctx, url + "/page")
    assert "1.5 million caf\u00e9s" in out and "var x" not in out
    for bad, why in (("/missing", "404"), ("/pdf", "not a readable")):
        with pytest.raises(ToolError, match=why):
            web.read_web_page(ctx, url + bad)

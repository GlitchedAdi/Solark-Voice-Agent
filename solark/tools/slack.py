"""Slack, through its official API, acting as the user."""
import html
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from .. import vault
from .registry import Cancelled, Tool, ToolError, b, i, s, strings
from .system import clip

MAX_CONVERSATIONS = 40   # Slack allows about 50 calls a minute per method
NOISE = {"channel_join", "channel_leave", "group_join", "group_leave", "channel_topic", "channel_purpose",
         "channel_name", "channel_archive", "channel_unarchive", "pinned_item"}
NOT_CONNECTED = ("Slack is not connected. Offer to connect it with connect_account, or to read it on screen "
                 "in the Slack app instead.")


class Slack:
    def __init__(self, base_url="https://slack.com/api/"):
        self.base_url = base_url
        self._token = None
        self._lock = threading.Lock()

    def client(self):
        token = vault.get("slack")
        if not token:
            raise ToolError(NOT_CONNECTED)
        if token != self._token:
            from slack_sdk import WebClient
            from slack_sdk.http_retry.builtin_handlers import RateLimitErrorRetryHandler
            self._client = WebClient(token, base_url=self.base_url, timeout=30)
            self._client.retry_handlers.append(RateLimitErrorRetryHandler(max_retry_count=2))
            self._token, self._people, self._channels, self._me = token, None, None, None
        return self._client

    def call(self, method: str, **kwargs):
        from slack_sdk.errors import SlackApiError
        client = self.client()
        try:
            return getattr(client, method)(**kwargs)
        except SlackApiError as e:
            error = e.response.get("error", "unknown") if hasattr(e.response, "get") else str(e.response)
            if error in ("invalid_auth", "token_revoked", "account_inactive", "not_authed", "token_expired"):
                raise ToolError("The Slack sign-in no longer works. Offer to reconnect it.") from e
            if error == "missing_scope":
                raise ToolError(f"The Slack app lacks the permission {e.response.get('needed')}") from e
            raise ToolError(f"Slack error: {error}") from e
        except OSError as e:
            raise ToolError(f"Could not reach Slack: {type(e).__name__}") from e

    def pages(self, method, key, **kwargs):
        cursor = None
        for _ in range(50):
            page = self.call(method, limit=200, **({"cursor": cursor} if cursor else {}), **kwargs)
            yield from page[key]
            cursor = (page.get("response_metadata") or {}).get("next_cursor")
            if not cursor:
                return

    def me(self) -> str:
        self.client()
        if self._me is None:
            self._me = self.call("auth_test")["user_id"]
        return self._me

    def people(self) -> dict[str, str]:
        """User id to display name."""
        self.client()
        with self._lock:
            if self._people is None or time.monotonic() - self._people[0] > 3600:
                names = {}
                for u in self.pages("users_list", "members"):
                    profile = u.get("profile", {})
                    names[u["id"]] = profile.get("display_name") or profile.get("real_name") or u.get("name", u["id"])
                self._people = (time.monotonic(), names)
            return self._people[1]

    def channels(self) -> list[dict]:
        self.client()
        with self._lock:
            if self._channels is None or time.monotonic() - self._channels[0] > 600:
                found = list(self.pages("users_conversations", "channels", exclude_archived=True,
                                        types="public_channel,private_channel,mpim,im"))
                self._channels = (time.monotonic(), found)
            return self._channels[1]

    def title(self, c: dict) -> str:
        if c.get("is_im"):
            return "DM with " + self.people().get(c.get("user"), "someone")
        if c.get("is_mpim"):
            return "group DM " + c.get("name", "").removeprefix("mpdm-").rsplit("-", 1)[0].replace("--", ", ")
        return "#" + c.get("name", c["id"])

    def resolve(self, name: str) -> dict:
        """Find a conversation by id, channel name or person."""
        wanted = name.strip().lstrip("#@").lower().removeprefix("dm with ").strip()
        if not wanted:
            raise ToolError("Give a channel or person")
        channels = self.channels()
        for c in channels:
            if wanted in (c["id"].lower(), c.get("name", "").lower()):
                return c
        people = self.people()
        for c in channels:
            if c.get("is_im") and people.get(c.get("user"), "").lower() == wanted:
                return c
        close = [c for c in channels if wanted and (
            wanted in people.get(c.get("user"), "").lower() if c.get("is_im")
            else wanted.replace(" ", "-") in c.get("name", "").lower())]
        direct = [c for c in close if c.get("is_im")]
        if len(close) == 1 or len(direct) == 1 and all(c.get("is_mpim") for c in close if c not in direct):
            return (direct or close)[0]
        if close:
            raise ToolError(f"{name!r} could be: {', '.join(self.title(c) + ' (id ' + c['id'] + ')' for c in close[:8])}")
        raise ToolError(f"No conversation matches {name!r}. The user must be a member, and a DM must already exist.")

    def plain(self, text: str) -> str:
        people = self.people()
        text = re.sub(r"<@([UW]\w+)(?:\|[^>]*)?>", lambda m: "@" + people.get(m[1], "someone"), text)
        text = re.sub(r"<#(\w+)(?:\|([^>]*))?>", lambda m: "#" + (m[2] or m[1]), text)
        text = re.sub(r"<!subteam\^\w+(?:\|([^>]*))?>", lambda m: m[1] or "@group", text)
        text = re.sub(r"<!date\^[^|>]*\|([^>]*)>", r"\1", text)
        text = re.sub(r"<!(here|channel|everyone)(?:\|[^>]*)?>", r"@\1", text)
        text = re.sub(r"<((?:https?|mailto|tel)[^|>]*)(?:\|([^>]*))?>", lambda m: m[2] or m[1], text)
        return html.unescape(text)

    def render(self, messages: list[dict]) -> str:
        lines = []
        for m in messages:
            if m.get("subtype") in NOISE:
                continue
            who = "you" if m.get("user") == self.me() else \
                self.people().get(m.get("user")) or m.get("username") or "app"
            when = datetime.fromtimestamp(float(m["ts"])).strftime("%a %d %b %H:%M")
            text = self.plain(m.get("text") or "")
            files = f" [files: {', '.join(f.get('name') or 'file' for f in m['files'])}]" if m.get("files") else ""
            replies = f" [{m['reply_count']} replies]" if m.get("reply_count") else ""
            lines.append(f"ts={m['ts']} {when} {who}: {clip(text, 1500)}{files}{replies}")
        return "\n".join(lines)


slack = Slack()


def _history(channel: str, oldest: float, limit: int) -> tuple[list[dict], bool]:
    r = slack.call("conversations_history", channel=channel, oldest=f"{oldest:.6f}", limit=limit)
    return r["messages"][::-1], bool(r.get("has_more"))   # Slack returns newest first


def slack_catch_up(ctx, hours=24, unread_only=True, channels=None):
    start = time.time() - hours * 3600
    order = {"is_im": 0, "is_mpim": 1, "is_private": 2}
    if channels:
        chosen = [slack.resolve(c) for c in channels]
    else:
        chosen = sorted(slack.channels(), key=lambda c: min((n for k, n in order.items() if c.get(k)), default=3))
    skipped = [slack.title(c) for c in chosen[MAX_CONVERSATIONS:]]
    slack.me(), slack.people()

    def look(c):
        if ctx.cancel.is_set():
            return None
        since = start
        if unread_only:
            info = slack.call("conversations_info", channel=c["id"])["channel"]
            since = max(start, float(info.get("last_read") or 0))
        messages, more = _history(c["id"], since, 100)
        if unread_only:   # what the user wrote is not news to them
            messages = [m for m in messages if m.get("user") != slack.me()]
        text = slack.render(messages)
        return f"## {slack.title(c)}\n{clip(text, 6000)}{chr(10) + '[older messages left out]' if more else ''}" \
            if text else None

    def safe(c):
        try:
            return look(c)
        except ToolError as e:
            return f"## {slack.title(c)}\n[could not read: {e}]"

    with ThreadPoolExecutor(4) as pool:
        parts = [p for p in pool.map(safe, chosen[:MAX_CONVERSATIONS]) if p]
    if ctx.cancel.is_set():
        raise Cancelled
    what = "unread messages" if unread_only else "messages"
    result = clip("\n\n".join(parts), 60000) or f"No {what} in the last {hours} hours"
    if skipped:
        result += f"\n\n[Not checked, {len(skipped)} conversations: {', '.join(skipped[:30])}]"
    return result


def slack_read(ctx, channel, hours=72, thread_ts=None):
    c = slack.resolve(channel)
    if thread_ts:
        r = slack.call("conversations_replies", channel=c["id"], ts=thread_ts, limit=200)
        messages, more = r["messages"], bool(r.get("has_more"))
    else:
        messages, more = _history(c["id"], time.time() - hours * 3600, 200)
    return f"## {slack.title(c)}\n{clip(slack.render(messages), 40000) or '(no messages)'}" + \
        ("\n[more messages exist]" if more else "")


def slack_search(ctx, query):
    found = slack.call("search_messages", query=query, count=20, sort="timestamp")["messages"]["matches"]
    return "\n".join(f"#{m.get('channel', {}).get('name', '?')} | " + slack.render([m]) for m in found) or "No matches"


def slack_send(ctx, channel, text, thread_ts=None):
    c = slack.resolve(channel)
    where = slack.title(c).replace("DM with ", "")
    if not ctx.approve(f"send this to {where} on Slack: {clip(text, 160)}", f"{slack.title(c)}\n\n{text}"):
        raise ToolError("The user said no. Nothing was sent.")
    slack.call("chat_postMessage", channel=c["id"], text=html.escape(text, quote=False),
               **({"thread_ts": thread_ts} if thread_ts else {}))
    return f"Sent to {where}"


def slack_delete(ctx, channel, ts):
    c = slack.resolve(channel)
    r = slack.call("conversations_replies", channel=c["id"], ts=ts, limit=1, latest=ts, oldest=ts, inclusive=True)
    message = next((m for m in r["messages"] if m["ts"] == ts), None)
    if message is None:
        raise ToolError("That message was not found")
    if message.get("user") != slack.me():
        raise ToolError("That message was written by someone else. Only the user's own messages can be deleted.")
    text = slack.plain(message.get("text") or "")
    if not ctx.approve(f"permanently delete your Slack message in {slack.title(c)}: {clip(text, 160)}", text):
        raise ToolError("The user said no. Nothing was deleted.")
    slack.call("chat_delete", channel=c["id"], ts=ts)
    return "Deleted"


CHANNEL = s("Channel name, person's name or id")
TOOLS = [
    Tool("slack_catch_up", "Read what is new in the user's Slack channels and DMs, to brief them on it. Lead "
         "with things that need the user: questions to them, decisions, deadlines and problems.",
         {"hours": i("How far back; default 24", minimum=1, maximum=720),
          "unread_only": b("Default true. False includes messages already read"),
          "channels": strings("Only these channels or people")}, slack_catch_up, untrusted=True),
    Tool("slack_read", "Read one Slack conversation, or one thread in it.",
         {"channel": CHANNEL, "hours": i("How far back; default 72", minimum=1, maximum=2160),
          "thread_ts": s("ts of the message that started the thread")}, slack_read, ["channel"], untrusted=True),
    Tool("slack_search", "Search all of the user's Slack. Supports in:channel, from:@name, before: and after:.",
         {"query": s("What to look for")}, slack_search, ["query"], untrusted=True),
    Tool("slack_send", "Send a Slack message as the user. It asks the user for approval itself.",
         {"channel": CHANNEL, "text": s("The message"), "thread_ts": s("To reply in a thread")},
         slack_send, ["channel", "text"]),
    Tool("slack_delete", "Delete a Slack message that the user wrote. It asks for approval itself.",
         {"channel": CHANNEL, "ts": s("The message's ts")}, slack_delete, ["channel", "ts"]),
]

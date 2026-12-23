"""Gmail, through Google's official API.

Deleting moves mail to Trash, where Gmail keeps it for 30 days. The sign-in deliberately does not
include permission to erase mail permanently. What the user is asked to approve is built here from
the real messages, never from the model's description of them.
"""
import base64
import html
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from email.message import EmailMessage
from email.utils import parseaddr

from .. import config, vault
from .registry import Cancelled, Tool, ToolError, i, s, strings
from .system import clip

SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]
BASE = "https://gmail.googleapis.com/gmail/v1/users/me"
MAX_BULK = 5000
NOT_CONNECTED = ("Gmail is not connected. Offer to connect it with connect_account; the user follows a "
                 "short setup window once.")


class Mail:
    def __init__(self):
        self._raw = None
        self._session = None

    def session(self):
        raw = vault.get("gmail")
        if not raw:
            raise ToolError(NOT_CONNECTED)
        if raw != self._raw:
            from google.auth.transport.requests import AuthorizedSession
            from google.oauth2.credentials import Credentials
            self._session = AuthorizedSession(Credentials.from_authorized_user_info(json.loads(raw), SCOPES))
            self._raw = raw
        return self._session

    def call(self, method: str, path: str, **kwargs) -> dict:
        from google.auth.exceptions import RefreshError, TransportError
        import requests
        try:
            r = self.session().request(method, BASE + path, timeout=30, **kwargs)
        except RefreshError as e:
            raise ToolError("The Gmail sign-in has expired. Offer to reconnect it with connect_account.") from e
        except (TransportError, requests.RequestException) as e:
            raise ToolError(f"Could not reach Gmail: {type(e).__name__}") from e
        if r.status_code >= 400:
            try:
                message = r.json()["error"]["message"]
            except (ValueError, KeyError, TypeError):
                message = r.text[:200]
            raise ToolError(f"Gmail error {r.status_code}: {message}")
        return r.json() if r.content else {}

    def find(self, query: str, limit: int, cancel=None) -> tuple[list[str], bool]:
        """Message ids that match, and whether there are more than the limit."""
        ids, token = [], None
        while len(ids) < limit:
            if cancel is not None and cancel.is_set():
                raise Cancelled
            page = self.call("GET", "/messages", params={
                "q": query, "maxResults": min(500, limit - len(ids)), **({"pageToken": token} if token else {})})
            ids += [m["id"] for m in page.get("messages", [])]
            token = page.get("nextPageToken")
            if not token:
                break
        return ids, bool(token)

    def headers(self, ids: list[str]) -> list[dict]:
        def one(message_id):
            m = self.call("GET", f"/messages/{_id(message_id)}", params={
                "format": "metadata", "metadataHeaders": ["From", "Subject", "Date"]})
            h = _headers(m)
            return {"id": m["id"], "from": h.get("from", "?"), "subject": h.get("subject") or "(no subject)",
                    "date": h.get("date", ""), "labels": m.get("labelIds", []),
                    "snippet": html.unescape(m.get("snippet", ""))}
        self.session()  # sign in once before the threads start
        with ThreadPoolExecutor(6) as pool:
            return list(pool.map(one, ids))

    def modify(self, ids: list[str], add=(), remove=()):
        for n in range(0, len(ids), 1000):
            self.call("POST", "/messages/batchModify", json={
                "ids": ids[n:n + 1000], "addLabelIds": list(add), "removeLabelIds": list(remove)})


mail = Mail()


def _id(value: str) -> str:
    if not re.fullmatch(r"[0-9A-Za-z_-]+", value):
        raise ToolError(f"{value!r} is not a message id. Use ids from mail_search.")
    return value


def _headers(message: dict) -> dict:
    return {h["name"].lower(): h["value"] for h in message.get("payload", {}).get("headers", [])}


def sender(value: str) -> str:
    name, address = parseaddr(value)
    return name or address or value


def strip_html(text: str) -> str:
    text = re.sub(r"(?is)<(script|style|head)\b.*?</\1>", " ", text)
    text = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|li|h\d)>", "\n", text)
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    return re.sub(r"\n\s*\n+", "\n\n", re.sub(r"[ \t\xa0\u200c\u034f]+", " ", text)).strip()


def body_of(payload: dict) -> tuple[str, list[str]]:
    """The readable text of a message, and the names of its attachments."""
    plain, rich, files = [], [], []

    def walk(part):
        if part.get("filename"):
            files.append(part["filename"])
            return
        data = part.get("body", {}).get("data")
        if data:
            text = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")
            if part.get("mimeType") == "text/plain":
                plain.append(text)
            elif part.get("mimeType") == "text/html":
                rich.append(strip_html(text))
        for child in part.get("parts", []):
            walk(child)

    walk(payload)
    return "\n".join(t for t in plain if t.strip()) or "\n".join(rich), files


def _line(m: dict) -> str:
    unread = " UNREAD" if "UNREAD" in m["labels"] else ""
    return f"id={m['id']}{unread} | {m['date']} | from {m['from']} | {m['subject']} | {m['snippet'][:140]}"


def mail_search(ctx, query="in:inbox", limit=15):
    ids, more = mail.find(query, limit, ctx.cancel)
    if not ids:
        return "No matching mail"
    return "\n".join(_line(m) for m in mail.headers(ids)) + ("\n[more messages match]" if more else "")


def mail_read(ctx, message_id):
    m = mail.call("GET", f"/messages/{_id(message_id)}", params={"format": "full"})
    h = _headers(m)
    text, files = body_of(m.get("payload", {}))
    head = "\n".join(f"{k.title()}: {h[k]}" for k in ("from", "to", "cc", "date", "subject") if h.get(k))
    return f"{head}\nAttachments: {', '.join(files) or 'none'}\n\n{clip(text or '(no text)', 15000)}"


def _describe(ids: list[str]) -> tuple[str, str]:
    """What the user hears, and the longer list shown on screen."""
    sample = mail.headers(ids[:8])
    first = f"\u201c{sample[0]['subject'][:70]}\u201d from {sender(sample[0]['from'])}"
    spoken = f"the email {first}" if len(ids) == 1 else f"{len(ids)} emails, including {first},"
    shown = "\n".join(f"{sender(m['from'])}: {m['subject']}" for m in sample)
    return spoken, shown + (f"\n\u2026 and {len(ids) - len(sample)} more" if len(ids) > len(sample) else "")


def _targets(ctx, message_ids, query) -> tuple[list[str], str]:
    if bool(message_ids) == bool(query and query.strip()):
        raise ToolError("Give either message_ids or a query, not both")
    if message_ids:
        return [_id(m) for m in dict.fromkeys(message_ids)], ""
    ids, more = mail.find(query, MAX_BULK, ctx.cancel)
    return ids, f" There are more matches; this covers the first {MAX_BULK}. Run it again for the rest." if more else ""


def mail_delete(ctx, message_ids=None, query=None):
    ids, note = _targets(ctx, message_ids, query)
    if not ids:
        return "No matching mail, so nothing was deleted"
    spoken, shown = _describe(ids)
    if not ctx.approve(f"move {spoken} to the trash", (f"Search: {query}\n" if query else "") + shown):
        raise ToolError("The user said no. Nothing was deleted.")
    # Saved first, so a half-finished job can be undone.
    _save_deletions(_deletions() + [{"at": datetime.now().isoformat(timespec="minutes"), "ids": ids}])
    mail.modify(ids, add=["TRASH"])
    return f"Moved {len(ids)} email(s) to Trash, where Gmail keeps them for 30 days.{note}"


def _deletions() -> list[dict]:
    """Deletions that can still be undone, oldest first."""
    try:
        batches = json.loads((config.DATA / "deleted_mail.json").read_text("utf-8"))
    except (FileNotFoundError, ValueError):
        return []
    oldest = (datetime.now() - timedelta(days=30)).isoformat()
    return [b for b in batches if b["at"] > oldest]


def _save_deletions(batches: list[dict]):
    path = config.DATA / "deleted_mail.json"
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(batches[-20:]), "utf-8")
    temp.replace(path)


def mail_undo_delete(ctx):
    batches = _deletions()
    if not batches:
        raise ToolError("There is no recent deletion to undo")
    ids = batches[-1]["ids"]
    mail.modify(ids, add=["INBOX"], remove=["TRASH"])
    _save_deletions(batches[:-1])
    more = f" An earlier deletion of {len(batches[-2]['ids'])} email(s) at {batches[-2]['at'].replace('T', ' ')} can " \
           "also be undone. If the user meant that too, call this again." if len(batches) > 1 else ""
    return f"Restored {len(ids)} email(s) to the inbox.{more}"


ACTIONS = {"archive": ((), ("INBOX",)), "mark_read": ((), ("UNREAD",)), "mark_unread": (("UNREAD",), ()),
           "star": (("STARRED",), ()), "unstar": ((), ("STARRED",))}


def mail_update(ctx, action, message_ids=None, query=None):
    ids, note = _targets(ctx, message_ids, query)
    if not ids:
        return "No matching mail"
    if len(ids) > 20:
        spoken, shown = _describe(ids)
        if not ctx.approve(f"{action.replace('_', ' ')} {spoken}", shown):
            raise ToolError("The user said no. Nothing was changed.")
    add, remove = ACTIONS[action]
    mail.modify(ids, add, remove)
    return f"Done for {len(ids)} email(s).{note}"


def mail_send(ctx, body, to=None, subject=None, cc=None, reply_to_id=None):
    message, thread = EmailMessage(), None
    if reply_to_id:
        original = mail.call("GET", f"/messages/{_id(reply_to_id)}", params={
            "format": "metadata", "metadataHeaders": ["From", "Reply-To", "Subject", "Message-ID", "References"]})
        h = _headers(original)
        thread = original["threadId"]
        to = to or h.get("reply-to") or h.get("from")
        old = h.get("subject", "")
        subject = subject or (old if old.lower().startswith("re:") else f"Re: {old}")
        if h.get("message-id"):
            message["In-Reply-To"] = h["message-id"]
            message["References"] = f"{h.get('references', '')} {h['message-id']}".strip()
    if not to or "@" not in to:
        raise ToolError("A recipient email address is needed. Never guess one; ask or search the user's mail.")
    try:
        message["To"], message["Subject"] = to, subject or ""
        if cc:
            message["Cc"] = cc
    except ValueError as e:
        raise ToolError(f"Bad address or subject: {e}") from e
    message.set_content(body)
    copied = f", copying {cc}" if cc else ""
    if not ctx.approve(f"send an email to {to}{copied}, with the subject \u201c{subject or 'none'}\u201d",
                       f"To: {to}\nCc: {cc or '-'}\nSubject: {subject}\n\n{body}"):
        raise ToolError("The user said no. The email was not sent.")
    raw = base64.urlsafe_b64encode(message.as_bytes()).decode()
    mail.call("POST", "/messages/send", json={"raw": raw, **({"threadId": thread} if thread else {})})
    return f"Sent to {to}"


IDS = strings("Message ids from mail_search")
QUERY = s("Gmail search that selects the messages, such as 'from:news@site.com older_than:30d'")
TOOLS = [
    Tool("mail_search", "Search the user's Gmail and list matching emails, newest first. Uses Gmail search "
         "syntax: is:unread, from:, subject:, newer_than:2d, category:promotions, has:attachment.",
         {"query": s("Default in:inbox"), "limit": i("Default 15", minimum=1, maximum=50)},
         mail_search, untrusted=True),
    Tool("mail_read", "Read one email in full.", {"message_id": s("Its id")}, mail_read, ["message_id"],
         untrusted=True),
    Tool("mail_delete", "Delete emails by moving them to Trash. Give ids, or a query to delete everything it "
         "matches in one go. It asks the user for approval itself, stating the real number of emails.",
         {"message_ids": IDS, "query": QUERY}, mail_delete),
    Tool("mail_undo_delete", "Bring back the emails from the most recent mail_delete.", {}, mail_undo_delete),
    Tool("mail_update", "Archive, star or mark emails, by ids or by query.",
         {"action": s("What to do", enum=list(ACTIONS)), "message_ids": IDS, "query": QUERY},
         mail_update, ["action"]),
    Tool("mail_send", "Send an email or a reply. It asks the user for approval itself. Tell the user the gist "
         "of the message before calling this.",
         {"to": s("Recipient address. Optional for a reply"), "subject": s("Optional for a reply"),
          "body": s("Plain text"), "cc": s("Addresses to copy"), "reply_to_id": s("Id of the email to answer")},
         mail_send, ["body"]),
]

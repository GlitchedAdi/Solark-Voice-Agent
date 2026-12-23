"""Web search, as a separate Gemini call so it works alongside the other tools, and page reading."""
import ipaddress
import socket
import time
from urllib.parse import quote_plus, urljoin, urlsplit

from urllib3.exceptions import HTTPError

from ..safety import odd_link
from .mail import strip_html
from .registry import Tool, ToolError, s
from .system import clip

MAX_PAGE = 3_000_000
BROWSER = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "Accept": "text/html,*/*;q=0.8",
           "Accept-Language": "en"}


_no_search_until = 0.0


def _no_search(query):
    return ToolError(
        "Built-in search is not included in this Gemini key (free keys don't have it). Instead, if you know a page "
        "that should have the answer, such as Wikipedia or an official or news site, use read_web_page on it. "
        f"Otherwise use open on https://www.google.com/search?q={quote_plus(query)} and read it with take_screenshot.")


def web_search(ctx, query):
    global _no_search_until
    from google.genai import errors, types
    if time.monotonic() < _no_search_until:
        raise _no_search(query)
    try:
        r = ctx.ask_gemini(f"Search the web and answer with specific facts, dates and figures: {query}",
                           types.Tool(google_search=types.GoogleSearch()))
    except errors.ClientError as e:
        if e.code == 429:
            _no_search_until = time.monotonic() + 1800   # don't waste time asking again
        raise _no_search(query) from e
    text = r.text or ""
    found = r.candidates[0].grounding_metadata if r.candidates else None
    sources = [c.web.title for c in (found.grounding_chunks or []) if c.web and c.web.title] if found else []
    if not text:
        raise ToolError("The search returned nothing")
    return text + (f"\nSources: {', '.join(dict.fromkeys(sources))}" if sources else
                   "\n[No sources were cited, so treat this as unconfirmed]")


def _public(url: str):
    """Refuse addresses inside the user's own network, which a page could otherwise make Sol explore."""
    if odd_link(url):
        raise ToolError("That address is malformed, so it was not read")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ToolError("Give a full http or https address")
    try:
        found = socket.getaddrinfo(parts.hostname, parts.port or 443, proto=socket.IPPROTO_TCP)
    except OSError as e:
        raise ToolError(f"There is no website at {parts.hostname}, or there is no internet connection") from e
    if not all(ipaddress.ip_address(a[4][0].split("%")[0]).is_global for a in found):
        raise ToolError("That address is on the local network, so it was not read")


def read_web_page(ctx, url):
    import requests
    try:
        for _ in range(6):
            _public(url)
            with requests.get(url, headers=BROWSER, timeout=12, stream=True, allow_redirects=False) as r:
                if r.is_redirect:
                    url = urljoin(url, r.headers["Location"])
                    continue
                kind = r.headers.get("Content-Type", "").split(";")[0]
                if r.status_code >= 400:
                    raise ToolError(f"The site answered with error {r.status_code}. Try another page, or open it.")
                if kind and not kind.startswith("text/") and not kind.endswith(("json", "xml")):
                    raise ToolError(f"That is not a readable page ({kind})")
                raw = r.raw.read(MAX_PAGE, decode_content=True)
                text = raw.decode(r.encoding if "charset" in r.headers.get("Content-Type", "").lower()
                                  and r.encoding else "utf-8", "replace")
                break
        else:
            raise ToolError("The page redirects too many times")
    except (requests.RequestException, HTTPError, LookupError) as e:
        raise ToolError(f"The page could not be read: {type(e).__name__}") from e
    if "html" in kind:
        text = strip_html(text)
    if len(text) < 200:
        text += "\n[Almost no text. The page may need a browser: open it and take a screenshot.]"
    return f"{url}\n{clip(text, 40000)}"


TOOLS = [
    Tool("web_search", "Search the web for anything current or that you are not sure of.",
         {"query": s("What to find out")}, web_search, ["query"], untrusted=True),
    Tool("read_web_page", "Read the text of a public web page. For pages that need a sign-in, open the page and "
         "take a screenshot instead.", {"url": s("Full address")}, read_web_page, ["url"], untrusted=True,
         outlet=lambda a: f"read the web page {a['url'][:120]}"),
]

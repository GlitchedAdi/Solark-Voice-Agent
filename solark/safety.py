"""Decides which actions need a spoken yes, and keeps an audit log.

The patterns catch common destructive commands. They are a safety net, not a
sandbox: the model is also told to flag anything hard to undo itself.
"""
import json
import os
import re
import time
from urllib.parse import urlsplit

from .config import LOGS

RISKY_COMMAND = [re.compile(p, re.I) for p in (
    r"\b(remove-item|rmdir|del|erase|rm|rd|ri|clear-content|clear-recyclebin)\b",
    r"\b(format-volume|clear-disk|initialize-disk|remove-partition|diskpart|cipher)\b",
    r"\bformat(\.com)?\s+[a-z]:",
    r"\b(stop-computer|restart-computer|shutdown|logoff)\b",
    r"\b(stop-process|taskkill|kill|spps|stop-service|remove-service|sc(\.exe)?\s+(delete|stop|config))\b",
    r"\b(reg(\.exe)?\s+(add|delete|import)|(set|new|remove)-itemproperty|bcdedit|vssadmin|wbadmin)\b",
    r"\b(set-executionpolicy|set-mppreference|add-mppreference|set-netfirewall\w*|netsh)\b",
    r"\b(uninstall-\w+|remove-appxpackage|winget\s+(uninstall|remove))\b",
    r"\b(new|set|remove|disable|enable)-localuser\b|\bnet\s+(user|localgroup)\b",
    r"\b(register-scheduledtask|schtasks)\b",
    r"\b(invoke-expression|iex|-enc|-encodedcommand|frombase64string)\b",
    r"\b(move-item|rename-item|mi|move)\b.*-force",
    r"\bgit\s+(push|reset\s+--hard|clean)\b",
    r"-verb\s+runas|\bsend-mailmessage\b",
    r"-method\s+['\"]?(post|put|delete|patch)|\bcurl(\.exe)?\b.*(\s-d|\s--data|\s-F|\s-T|\s-X)\b",
    r"\[(system\.)?io\.(file|directory)\]::(delete|move|writeall)",
    r"\bmsiexec\b",
    r"-outfile\b.*\.(exe|msi|bat|cmd|ps1|vbs|js)\b|\b(set|restart)-service\b|\bdisable-net\w*",
    r"\.delete\(|\bshutil\.rmtree\b|\bos\.(remove|unlink)\b",
)]


# Running something that was downloaded.
DOWNLOADED = re.compile(r"(downloads|\\te?mp|/te?mp|env:te?mp)\b.*\.(exe|msi|bat|cmd|ps1|vbs|js)\b", re.I)
# A command that does nothing but list files.
LISTING = re.compile(r"\s*(get-childitem|gci|dir|ls|test-path)\b[^;&|(){}\n]*"
                     r"(\|\s*(sort|select|measure|format)(-object|-table|-list)?\b[^;&|(){}\n]*)*", re.I)


def is_risky_command(command: str) -> bool:
    # Backticks and carets can split up a word that the patterns look for.
    plain = command.replace("`", "").replace("^", "")
    return any(p.search(plain) for p in RISKY_COMMAND) or \
        DOWNLOADED.search(plain) is not None and not LISTING.fullmatch(plain)


# Ways a command can send something off this PC.
NETWORK = re.compile(r"https?:|ftp|\\\\|\b(iwr|irm|invoke-webrequest|invoke-restmethod|curl|wget|bitsadmin|certutil|"
                     r"start-bitstransfer|nslookup|resolve-dnsname|ping|test-connection|test-netconnection|ssh|scp|"
                     r"start-process)\b|\bnet\.|webclient|httpclient|socket|\bwww\.|(?:^|[;|&({\n])\s*start\s|"
                     r"\bgit\b[^;|&\n]*\s(push|fetch|pull|clone|remote|ls-remote|submodule)\b|"
                     r"(?:^|[;|&({\n])\s*(?:\S*[\\/])?(python3?|py|node)(\.exe)?\s+"
                     r"(?!(--version|-v)\s*(?:$|[;|&\n]))", re.I)


def uses_network(command: str) -> bool:
    return NETWORK.search(command.replace("`", "").replace("^", "")) is not None


# Commands whose output is text from the web, the clipboard or a downloaded file.
OUTSIDE = re.compile(r"https?:|\b(iwr|irm|invoke-webrequest|invoke-restmethod|curl|wget|get-clipboard|gcb)\b|"
                     r"webclient|httpclient|\bgh\s+(issue|pr|api|repo|release|gist|run)\b|\bpdftotext\b|"
                     r"\b(word|outlook|excel|powerpoint)\.application\b|\bpypdf|pdfreader|pdfplumber|\bdocx\b", re.I)
FOREIGN_FOLDER = re.compile(r"\bdownloads\b|[\\/]te?mp\b|env:te?mp\b", re.I)


def reads_outside_text(command: str) -> bool:
    plain = command.replace("`", "").replace("^", "")
    return OUTSIDE.search(plain) is not None or \
        FOREIGN_FOLDER.search(plain) is not None and not LISTING.fullmatch(plain)


def on_share(path: str) -> bool:
    """Whether a path is on another computer. Just opening one tells that computer the path."""
    return re.match(r"[\\/]{2}", os.path.expandvars(path).strip()) is not None


def odd_link(url: str) -> bool:
    """Whether a link is written so that programs may disagree about which site it leads to."""
    url = url.strip()
    if url.lower().startswith("mailto:"):
        return False
    return re.search(r"[\\\s\x00-\x1f]", url) is not None or "@" in urlsplit(url if "//" in url else "//" + url).netloc


# Parts of trusted sites where anyone can put a form or page of their own.
USER_CONTENT = {"docs", "forms", "sites", "script", "storage", "drive", "groups", "gist", "pages"}


def carries_data(url: str) -> bool:
    """Whether a link has room for private text."""
    if odd_link(url):
        return True
    parts = urlsplit(url if "//" in url else "//" + url)
    return bool(parts.query or parts.fragment or parts.username) or len(parts.netloc + parts.path) > 100


def expected_link(url: str, asked: str, seen: list[str]) -> bool:
    """Whether a link is one the user or a page gave as it is, or on a site the user just named.

    Such a link can't have private text worked into it for someone else to collect.
    """
    if odd_link(url):
        return False
    if any(url in text for text in seen):
        return True
    parts = urlsplit(url if "//" in url else "//" + url)
    if parts.hostname == "www.google.com" and parts.path == "/search":
        return True
    site = re.fullmatch(r"(?:(.+)\.)?([a-z0-9-]{3,})\.(?:com|org|net|gov|edu|co\.uk|org\.uk|co\.in|gov\.in|com\.au)",
                        parts.hostname or "")
    if not site or USER_CONTENT & set((site[1] or "").split(".")) or re.match(r"/(url|redirect)\b", parts.path):
        return False
    # The name has to be a whole word the user said, or several in a row ("You Tube").
    words = re.findall(r"[a-z0-9]+", asked.lower())
    return any("".join(words[a:b]) == site[2].replace("-", "")
               for a in range(len(words)) for b in range(a + 1, min(a + 4, len(words)) + 1))


def needs_confirmation(mode: str, risky: bool, changes_pc: bool) -> bool:
    if mode == "never":
        return False
    return risky or (mode == "always" and changes_pc)


def audit(event: str, **details) -> None:
    record = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "event": event, **details}
    with open(LOGS / "actions.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")

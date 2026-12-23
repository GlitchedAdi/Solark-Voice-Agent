"""File tools. Deleting goes to the Recycle Bin."""
import fnmatch
import os
import tempfile
import time
from pathlib import Path

from .registry import Cancelled, Tool, ToolError, i, s
from ..safety import on_share
from .system import RUNNABLE, clip, share_question

SKIP = {"node_modules", ".git", ".venv", "venv", "__pycache__", "$recycle.bin", "appdata", "windows",
        "system volume information"}


def resolve(path: str) -> Path:
    p = Path(os.path.expandvars(path)).expanduser()
    return p if p.is_absolute() else Path.home() / p


def from_outside(path) -> bool:
    """Whether a file probably came from someone else: downloaded, temporary or on a network share."""
    if on_share(path):
        return True
    p = resolve(path).resolve()
    folders = (Path.home() / "Downloads", Path(tempfile.gettempdir()).resolve())
    return any(p.is_relative_to(f) for f in folders) \
        or os.path.exists(f"{p}:Zone.Identifier")


def read_file(ctx, path, start_line=1, max_lines=400):
    p = resolve(path)
    if p.is_dir():
        rows = []
        for e in sorted(os.scandir(p), key=lambda e: (not e.is_dir(), e.name.lower()))[:300]:
            size = "" if e.is_dir() else f"  {e.stat(follow_symlinks=False).st_size:,} bytes"
            rows.append(f"{e.name}{os.sep if e.is_dir() else ''}{size}")
        return "\n".join(rows) or "(empty folder)"
    if not p.is_file():
        raise ToolError(f"{p} does not exist")
    with open(p, "rb") as f:
        head = f.read(4096)
    encoding = "utf-16" if head[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    if b"\0" in head and encoding != "utf-16":
        raise ToolError(f"{p.name} is not a text file. Open it on screen or convert it with PowerShell.")
    lines, more = [], False
    with open(p, encoding=encoding, errors="replace") as f:
        for n, line in enumerate(f, 1):
            if n < start_line:
                continue
            if len(lines) >= max_lines:
                more = True
                break
            lines.append(line.rstrip("\n"))
    text = clip("\n".join(lines), 40000)
    return text + (f"\n[more after line {start_line + max_lines - 1}]" if more else "")


def write_file(ctx, path, content):
    p = resolve(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8", newline="")
    return f"Wrote {len(content):,} characters to {p}"


def _write_risk(args):
    if on_share(args["path"]):
        return share_question(args["path"])    # before looking, which would already contact that computer
    p = resolve(args["path"])
    if p.exists():
        return f"overwrite {p.name} in {p.parent}"
    if "startup" in str(p.parent).lower() and p.suffix.lower() in RUNNABLE:
        return f"add {p.name} to the programs that start with Windows"
    return None


def edit_file(ctx, path, old_text, new_text):
    p = resolve(path)
    if not p.is_file():
        raise ToolError(f"{p} does not exist")
    with open(p, encoding="utf-8", newline="") as f:
        text = f.read()
    if "\r\n" in text and "\r\n" not in old_text:
        old_text, new_text = old_text.replace("\n", "\r\n"), new_text.replace("\n", "\r\n")
    if not old_text or text.count(old_text) != 1:
        raise ToolError(f"old_text must appear exactly once; it appears {text.count(old_text) if old_text else 0} times")
    p.write_text(text.replace(old_text, new_text), encoding="utf-8", newline="")
    return f"Edited {p}"


def find_files(ctx, pattern, folder="~", newest_first=False):
    root = resolve(folder)
    if not root.is_dir():
        raise ToolError(f"{root} is not a folder")
    if not any(c in pattern for c in "*?["):
        pattern = f"*{pattern}*"
    hits, deadline = [], time.monotonic() + 20
    note = ""
    for base, dirs, names in os.walk(root):
        if ctx.cancel.is_set():
            raise Cancelled
        if time.monotonic() > deadline:
            note = "\n[Stopped after 20 seconds; search a narrower folder for more]"
            break
        dirs[:] = [d for d in dirs if d.lower() not in SKIP]
        hits += [os.path.join(base, n) for n in names + dirs if fnmatch.fnmatch(n.lower(), pattern.lower())]
        if len(hits) >= 2000:
            note = "\n[Many matches; use a narrower pattern]"
            break
    if newest_first:
        def modified(h):
            try:
                return os.path.getmtime(h)
            except OSError:
                return 0
        hits.sort(key=modified, reverse=True)
    return ("\n".join(hits[:80]) or "No matches") + note


def recycle(ctx, paths):
    from send2trash import send2trash
    targets = [resolve(p) for p in paths]
    missing = [str(t) for t in targets if not t.exists()]
    if missing:
        raise ToolError(f"Nothing deleted. These do not exist: {missing}")
    for t in targets:
        send2trash(str(t))
    return f"Moved {len(targets)} item(s) to the Recycle Bin"


def _recycle_risk(args):
    names = [Path(p).name for p in args["paths"]]
    what = names[0] if len(names) == 1 else f"{len(names)} items, including {names[0]}" if names else "nothing"
    return f"move {what} to the Recycle Bin"


TOOLS = [
    Tool("read_file", "Read a text file, or list a folder. Relative paths start at the user's home folder.",
         {"path": s("File or folder"), "start_line": i("Default 1", minimum=1),
          "max_lines": i("Default 400", minimum=1, maximum=2000)}, read_file, ["path"],
         untrusted=lambda a: from_outside(a["path"]), outlet=lambda a: share_question(a["path"])),
    Tool("write_file", "Create a text file, or replace all of an existing one. Use edit_file for small changes.",
         {"path": s("Where to save it"), "content": s("The whole file")},
         write_file, ["path", "content"], True, _write_risk,
         guarded=lambda a: f"save a file called {resolve(a['path']).name}",
         outlet=lambda a: share_question(a["path"])),
    Tool("edit_file", "Replace one exact piece of text in a file.",
         {"path": s("The file"), "old_text": s("Text that appears exactly once"), "new_text": s("Its replacement")},
         edit_file, ["path", "old_text", "new_text"], True,
         guarded=lambda a: f"edit {resolve(a['path']).name}", outlet=lambda a: share_question(a["path"])),
    Tool("find_files", "Find files and folders by name.",
         {"pattern": s("Part of the name, or a wildcard such as *.pdf"),
          "folder": s("Where to look; default is the home folder"),
          "newest_first": {"type": "boolean"}}, find_files, ["pattern"],
         outlet=lambda a: share_question(a.get("folder", ""))),
    Tool("recycle", "Delete files or folders by moving them to the Recycle Bin.",
         {"paths": {"type": "array", "items": {"type": "string"}, "minItems": 1}},
         recycle, ["paths"], True, _recycle_risk),
]

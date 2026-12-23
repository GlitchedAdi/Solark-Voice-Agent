"""Shell, apps, windows, volume, media keys, clipboard and PC status."""
import base64
import ctypes
import difflib
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

import psutil
import pyperclip
import win32con
import win32gui
import win32process

from ..safety import is_risky_command, on_share, reads_outside_text, uses_network
from .registry import Cancelled, Tool, ToolError, i, s

NO_WINDOW = subprocess.CREATE_NO_WINDOW
MAX_OUTPUT = 12000
RUNNABLE = {".exe", ".bat", ".cmd", ".ps1", ".msi", ".vbs", ".js", ".jse", ".wsf", ".scr", ".com",
            ".reg", ".hta", ".lnk", ".pif", ".msix", ".appx", ".jar", ".py", ".pyw"}


def clip(text: str, limit=MAX_OUTPUT) -> str:
    if len(text) <= limit:
        return text
    half = limit // 2
    return f"{text[:half]}\n... [{len(text) - limit} characters left out] ...\n{text[-half:]}"


def kill_tree(pid: int):
    try:
        parent = psutil.Process(pid)
        for p in parent.children(recursive=True) + [parent]:
            try:
                p.kill()
            except psutil.Error:
                pass
    except psutil.Error:
        pass


def powershell(command: str, timeout: float = 60, cancel=None) -> str:
    script = ("$ProgressPreference='SilentlyContinue';"
              "[Console]::OutputEncoding=[Text.Encoding]::UTF8;\n" + command)
    encoded = base64.b64encode(script.encode("utf-16-le")).decode()
    if len(encoded) > 30000:
        raise ToolError("Command too long. Write it to a .ps1 file with write_file, then run that.")
    # Output goes to a file, not a pipe: a program the command starts would hold a pipe open.
    with tempfile.TemporaryFile() as out:
        proc = subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-OutputFormat", "Text",
             "-EncodedCommand", encoded],
            stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
            cwd=Path.home(), creationflags=NO_WINDOW)
        deadline = time.monotonic() + timeout
        note = ""
        while proc.poll() is None:
            if cancel is not None and cancel.is_set():
                kill_tree(proc.pid)
                raise Cancelled
            if time.monotonic() > deadline:
                kill_tree(proc.pid)
                proc.wait(5)
                note = f"\n[Stopped after {timeout:g} seconds]"
                break
            time.sleep(0.05)
        out.seek(0)
        text = out.read().decode("utf-8", "replace").strip()
    return clip(text or "(no output)") + (note or f"\n[exit code {proc.returncode}]")


def run_powershell(ctx, command, purpose, hard_to_undo, timeout_seconds=60):
    return powershell(command, timeout_seconds, ctx.cancel)


def _command_risk(args):
    if args["hard_to_undo"] or is_risky_command(args["command"]):
        return args["purpose"]
    return None


def _suspect_command(args):
    """The question to ask when a command may be someone else's idea: facts first, the model's words after."""
    host = re.search(r"https?://([^/\s'\"?#]+)", args["command"], re.I)
    can = []
    if uses_network(args["command"]):
        can.append("go online" + (f" to {host[1][:60]}" if host else ""))
    if args["hard_to_undo"] or is_risky_command(args["command"]):
        can.append("delete things, change settings or run a downloaded program")
    what = "run a command" + (f" that can {' and '.join(can)}" if can else "")
    return f"{what}, described as: {args['purpose']}"


_apps: dict[str, str] = {}


def start_apps() -> dict[str, str]:
    if not _apps:
        out = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command",
             "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
             "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress"],
            capture_output=True, creationflags=NO_WINDOW, timeout=30).stdout
        items = json.loads(out.decode("utf-8", "replace") or "[]")
        for item in [items] if isinstance(items, dict) else items:
            _apps[item["Name"]] = item["AppID"]
    return _apps


def match_app(name: str, apps) -> str | None:
    lower = {a.lower(): a for a in apps}
    q = name.lower().strip()
    if q in lower:
        return lower[q]
    contains = sorted((a for a in lower if q in a and "uninstall" not in a), key=len)
    if contains:
        return lower[contains[0]]
    close = difflib.get_close_matches(q, lower, 1, 0.7)
    return lower[close[0]] if close else None


def _is_url(target):
    return re.match(r"^[a-z][a-z0-9+.-]+:", target, re.I) is not None


def open_target(ctx, target):
    target = target.strip()
    if re.match(r"^www\.", target, re.I):
        target = "https://" + target
    if _is_url(target):    # opened as it is: filling in variables could put private values in a link
        os.startfile(target)
        return f"Opened {target}"
    target = os.path.expandvars(target)
    path = Path(target).expanduser()
    if path.is_absolute():
        if not path.exists():
            raise ToolError(f"{path} does not exist")
        os.startfile(str(path))
        return f"Opened {path}"
    app = match_app(target, start_apps())
    if app is None:
        raise ToolError(f"No installed app matches {target!r}. Closest: "
                        f"{difflib.get_close_matches(target, start_apps(), 5, 0.3)}")
    subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{start_apps()[app]}"])
    return f"Launching {app}"


def _open_risk(args):
    target = args["target"].strip()
    if _is_url(target):
        safe = re.match(r"^(https?|mailto|spotify|ms-settings|ms-windows-store):", target, re.I)
        return None if safe else f"open the link {target[:80]}"
    target = os.path.expandvars(target)
    if Path(target).suffix.lower() in RUNNABLE and Path(target).expanduser().is_absolute():
        return f"run the program {Path(target).name}"
    return None


def _open_outlet(args):
    target = args["target"].strip()
    if on_share(target):
        return share_question(target)
    # Other kinds of link open a local app, such as Settings or Spotify.
    return f"open the link {target[:120]}" if re.match(r"(https?:|mailto:|www\.)", target, re.I) else None


def share_question(path: str) -> str | None:
    """The question for anything on another computer, whose name is the first part of the path."""
    if not on_share(path):
        return None
    computer = re.split(r"[\\/]+", os.path.expandvars(path).strip())[1]
    return f"use a file on the network computer {computer[:60]}"

def visible_windows() -> list[dict]:
    found = []

    def visit(hwnd, _):
        title = win32gui.GetWindowText(hwnd)
        if not title or not win32gui.IsWindowVisible(hwnd):
            return
        if win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE) & win32con.WS_EX_TOOLWINDOW:
            return
        cloaked = ctypes.c_int()
        ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), 4)
        if cloaked.value:
            return
        pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        try:
            process = psutil.Process(pid).name()
        except psutil.Error:
            process = "?"
        found.append({"id": hwnd, "title": title, "process": process,
                      "minimized": bool(win32gui.IsIconic(hwnd)),
                      "active": hwnd == win32gui.GetForegroundWindow()})

    win32gui.EnumWindows(visit, None)
    return found


def windows(ctx, action, window_id=None):
    if action == "list":
        return json.dumps(visible_windows(), ensure_ascii=False)
    if window_id is None or not win32gui.IsWindow(window_id):
        raise ToolError("Give a valid window_id from action 'list'")
    if action == "focus":
        if win32gui.IsIconic(window_id):
            win32gui.ShowWindow(window_id, win32con.SW_RESTORE)
        # Windows only lets a process take focus right after input, so tap Alt first.
        ctypes.windll.user32.keybd_event(0x12, 0, 0, 0)
        try:
            win32gui.SetForegroundWindow(window_id)
        except win32gui.error as e:
            raise ToolError(f"Windows refused to focus it: {e.strerror}") from e
        finally:
            ctypes.windll.user32.keybd_event(0x12, 0, 2, 0)
    elif action == "minimize":
        win32gui.ShowWindow(window_id, win32con.SW_MINIMIZE)
    elif action == "maximize":
        win32gui.ShowWindow(window_id, win32con.SW_MAXIMIZE)
    elif action == "close":
        win32gui.PostMessage(window_id, win32con.WM_CLOSE, 0, 0)
    return "Done"


MEDIA = {"play_pause": 0xB3, "next": 0xB0, "previous": 0xB1, "stop": 0xB2}


def media(ctx, action):
    vk = MEDIA[action]
    ctypes.windll.user32.keybd_event(vk, 0, 1, 0)
    ctypes.windll.user32.keybd_event(vk, 0, 3, 0)
    return "Done"


def volume(ctx, level=None, change=None, mute=None):
    import comtypes
    from pycaw.pycaw import AudioUtilities
    comtypes.CoInitialize()
    vol = AudioUtilities.GetSpeakers().EndpointVolume
    now = round(vol.GetMasterVolumeLevelScalar() * 100)
    if level is not None or change is not None:
        now = max(0, min(100, level if level is not None else now + change))
        vol.SetMasterVolumeLevelScalar(now / 100, None)
    if mute is not None:
        vol.SetMute(int(mute), None)
    return f"Volume {now}%{', muted' if vol.GetMute() else ''}"


def brightness(ctx, level=None, change=None):
    import screen_brightness_control as sbc
    try:
        if change is not None:
            level = max(0, min(100, sbc.get_brightness()[0] + change))
        if level is not None:
            sbc.set_brightness(level)
        return f"Brightness {sbc.get_brightness()}"
    except Exception as e:
        raise ToolError(f"This display doesn't allow brightness control: {e}") from e


def clipboard(ctx, action, text=None):
    if action == "read":
        return clip(pyperclip.paste() or "(the clipboard has no text)")
    pyperclip.copy(text or "")
    return "Copied"


def status(ctx):
    mem, bat = psutil.virtual_memory(), psutil.sensors_battery()
    procs = [p for p in psutil.process_iter(["name", "memory_info"]) if p.pid and p.info["memory_info"]]
    for p in procs:
        try:
            p.cpu_percent()
        except psutil.Error:
            pass
    cpu = psutil.cpu_percent(0.6)
    usage: dict[str, list] = {}
    for p in procs:
        try:
            row = usage.setdefault(p.info["name"], [0.0, 0])
            row[0] += p.cpu_percent() / psutil.cpu_count()
            row[1] += p.info["memory_info"].rss
        except psutil.Error:
            pass
    usage.pop("System Idle Process", None)

    def top(column, fmt):
        rows = sorted(usage.items(), key=lambda r: r[1][column], reverse=True)[:6]
        return ", ".join(f"{name} {fmt(v[column])}" for name, v in rows)

    disks = []
    for d in psutil.disk_partitions():
        try:
            u = psutil.disk_usage(d.mountpoint)
            disks.append(f"{d.device} {u.free / 1e9:.0f} GB free of {u.total / 1e9:.0f}")
        except OSError:
            pass
    up = (time.time() - psutil.boot_time()) / 3600
    return "\n".join([
        f"CPU {cpu:.0f}% | top: {top(0, lambda v: f'{v:.0f}%')}",
        f"RAM {mem.percent:.0f}% of {mem.total / 1e9:.0f} GB | top: {top(1, lambda v: f'{v / 1e6:.0f} MB')}",
        f"Battery {bat.percent:.0f}%{' charging' if bat.power_plugged else ''}" if bat else "No battery",
        "Disks: " + "; ".join(disks), f"Uptime {up:.1f} hours"])


TOOLS = [
    Tool("run_powershell",
         "Run a Windows PowerShell 5.1 command on the user's PC and return its output. Use it for "
         "anything without a dedicated tool: settings, installs with winget, processes, network, "
         "git, scripts, file operations in bulk. It has no console, so it can't answer prompts. "
         "Start long-running programs with Start-Process.",
         {"command": s("The PowerShell to run"),
          "purpose": s("What it does, in plain words that follow 'Shall I', such as 'delete the "
                       "temp folder on your desktop'. The user hears this when asked to approve."),
          "hard_to_undo": {"type": "boolean", "description":
                           "True if it deletes or overwrites data, ends programs, runs a downloaded "
                           "program or installer, changes security, "
                           "system or account settings, sends anything to other people, or spends money"},
          "timeout_seconds": i("Default 60", minimum=1, maximum=1800)},
         run_powershell, ["command", "purpose", "hard_to_undo"], True, _command_risk,
         guarded=_suspect_command,
         outlet=lambda a: _suspect_command(a) if uses_network(a["command"]) else None,
         untrusted=lambda a: reads_outside_text(a["command"])),
    Tool("open", "Open an installed app by name, a website by URL, or a file or folder by full path. "
         "Settings pages work too, such as ms-settings:bluetooth.",
         {"target": s("App name, URL or full path")}, open_target, ["target"], True, _open_risk,
         outlet=_open_outlet),
    Tool("windows", "List open windows, or focus, minimize, maximize or close one.",
         {"action": s("What to do", enum=["list", "focus", "minimize", "maximize", "close"]),
          "window_id": i("The id from 'list'. Needed for everything except 'list'")},
         windows, ["action"]),
    Tool("media", "Control whatever is playing, using the media keys.",
         {"action": s("Media key", enum=list(MEDIA))}, media, ["action"]),
    Tool("volume", "Read or set the speaker volume. With no input it only reads.",
         {"level": i("New volume", minimum=0, maximum=100),
          "change": i("Relative change, such as -10", minimum=-100, maximum=100),
          "mute": {"type": "boolean"}}, volume),
    Tool("brightness", "Read or set the screen brightness.",
         {"level": i("New brightness", minimum=0, maximum=100),
          "change": i("Relative change, such as -10", minimum=-100, maximum=100)}, brightness),
    Tool("clipboard", "Read the clipboard's text, or replace it.",
         {"action": s("What to do", enum=["read", "write"]), "text": s("Text to copy, for 'write'")},
         clipboard, ["action"], untrusted=lambda a: a["action"] == "read"),
    Tool("system_status", "CPU, memory, battery, disks, uptime and the heaviest programs.", {}, status),
]

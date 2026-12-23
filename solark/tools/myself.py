"""Sol herself: her window, her settings, turning herself off, and power for the laptop."""
import ctypes
import json
import os
import subprocess
import threading
from pathlib import Path

from .. import config
from ..textutil import is_hindi
from .registry import Tool, ToolError, i, s

SHUTDOWN = str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "shutdown.exe")
YES = {"true", "yes", "on", "1"}
VOICE_NAMES = ("hf_alpha", "hf_beta", "hm_omega", "hm_psi", "bf_emma", "bf_isabella", "bm_george", "bm_fable",
               "af_heart", "am_michael")
# setting: (section, key, kind or allowed values, what it does)
SETTINGS = {
    "name": ("assistant", "name", str, "your own name, which is also what the user calls to wake you"),
    "call_me": ("assistant", "address_user_as", str, "what you call the user"),
    "reply_language": ("assistant", "reply_language", ("auto", "en", "hi"), "auto = the language the user spoke"),
    "heard_language": ("speech_to_text", "language", ("auto", "en", "hi"), "the language the user speaks"),
    "voice": ("voice", "name", VOICE_NAMES, "your voice for English"),
    "hindi_voice": ("voice", "hindi", VOICE_NAMES[:4], "your voice for Hindi; only the first four voices speak Hindi"),
    "speed": ("voice", "speed", (0.6, 1.8), "how fast you talk; 1.0 is normal"),
    "pause_seconds": ("speech_to_text", "pause_seconds", (0.3, 2.5), "how long the user must be quiet before you answer"),
    "follow_up_seconds": ("assistant", "follow_up_seconds", (0, 120), "how long you keep listening without your name"),
    "learning": ("assistant", "learn", bool, "whether you learn about the user from conversations by yourself"),
    "thinking": ("brain", "thinking", ("low", "medium", "high"), "low answers fastest"),
    "openrouter_first": ("brain", "openrouter_first", bool, "true = think with OpenRouter first, false = only when Gemini fails"),
    "openrouter_spend": ("brain", "openrouter_spend", ("low", "medium", "high"), "how strong and costly the models are that "
                         "OpenRouter picks"),
    "show_orb": ("assistant", "show_orb", bool, "whether you are visible on the screen"),
    "captions": ("assistant", "captions", bool, "whether your words are also shown as text"),
    "ask_before": ("safety", "confirm", ("risky", "always", "never"), "when you ask for a yes before acting"),
    "microphone": ("speech_to_text", "microphone", str, "part of the microphone's name; empty for the Windows default"),
    "speaker": ("voice", "speaker", str, "part of the speaker's name; empty for the Windows default"),
    "start_with_windows": ("", "", bool, "whether you start when the user signs in"),
}


def _parse(setting: str, value: str):
    kind = SETTINGS[setting][2]
    value = value.strip()
    if kind is bool:
        if value.lower() not in YES | {"false", "no", "off", "0"}:
            raise ToolError("Use true or false")
        return value.lower() in YES
    if kind is str:
        if len(value) > 60 or any(ord(c) < 32 for c in value):
            raise ToolError("That is too long")
        if not value and setting in ("name", "call_me"):
            raise ToolError("That can't be empty")
        return value
    if isinstance(kind[0], str):
        if value.lower() not in kind:
            raise ToolError(f"Use one of: {', '.join(kind)}")
        return value.lower()
    try:
        number = float(value)
    except ValueError as e:
        raise ToolError("Use a number") from e
    if not kind[0] <= number <= kind[1]:
        raise ToolError(f"Use a number from {kind[0]} to {kind[1]}")
    return int(number) if isinstance(kind[0], int) else round(number, 2)


def _now(ctx) -> dict:
    now = {name: ctx.cfg[section][key] for name, (section, key, *_) in SETTINGS.items() if section}
    return {**now, "start_with_windows": starts_with_windows()}


def starts_with_windows() -> bool:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
            return bool(winreg.QueryValueEx(key, "Solark")[0])
    except OSError:
        return False


def settings(ctx, action, setting=None, value=None, hindi_spelling=None):
    if action == "read":
        return json.dumps({name: {"now": now, "meaning": SETTINGS[name][3],
                                  **({"allowed": SETTINGS[name][2]} if isinstance(SETTINGS[name][2], tuple) else {})}
                           for name, now in _now(ctx).items()}, ensure_ascii=False)
    if setting is None or value is None:
        raise ToolError("Changing a setting needs setting and value")
    new = _parse(setting, value)
    if setting == "start_with_windows":
        from ..__main__ import set_autostart
        set_autostart(new)
        return "Saved"
    section, key, *_ = SETTINGS[setting]
    changes = [(section, key, new)]
    if setting == "name":
        word = new.lower()
        if not word.isalpha() or not word.isascii() or len(word) < 3:
            raise ToolError("You can only be called by a single word of at least three English letters. "
                            "For a longer name, suggest one word of it")
        # "Sol" keeps working, in case the new name turns out to be hard to hear.
        spelled = [hindi_spelling.strip()] if hindi_spelling and is_hindi(hindi_spelling) else []
        changes.append(("assistant", "wake_words", list(dict.fromkeys([word, *spelled, "sol", "solark"]))))
    if setting in ("microphone", "speaker") and new:
        _check_device(ctx.host, setting, new)
    for change in reversed(changes):        # the wake words first: without them a new name would not work
        try:
            config.save(*change)
        except (OSError, ValueError) as e:
            raise ToolError(f"Could not save it: {e}") from e
        ctx.cfg[change[0]][change[1]] = change[2]
    ctx.host.changed(setting)
    return "Saved, and in use from now on." + (" The user can call you by the old name too." if setting == "name" else "")


def _check_device(host, setting: str, name: str):
    from ..speech import devices, find_device
    kind = "input" if setting == "microphone" else "output"
    if find_device(name, kind) is None:
        host.look_for_devices()     # it may have been plugged in just now
    if find_device(name, kind) is None:
        raise ToolError(f"There is no {setting} with that in its name. Connected: {', '.join(devices(kind)) or 'none'}")


def _settings_risk(a):
    if a["action"] == "change" and a.get("setting") == "ask_before":
        order = ("always", "risky", "never")
        if (a.get("value") or "").strip().lower() in order[1:]:
            return "do things that can't be undone without asking you first" if a["value"].strip().lower() == "never" \
                else "ask you only before risky things"
    return None


def sol(ctx, action):
    host = ctx.host
    if action in ("show", "hide"):
        host.show(action == "show")
        return "Done"
    if action == "play_voices":
        host.play_voices()
        return "All voices are introducing themselves by name now. Say nothing more; the user will pick one."
    if action == "restart":
        try:
            config.load()
        except ValueError as e:         # she would not come back
            raise ToolError(f"There is a mistake in config.toml, so you can't restart until it is corrected: {e}") from e
    planned = " Say that the laptop stays on, because what was planned for it ends with you." if waiting() else ""
    ctx.afterwards = getattr(host, action)
    return {"quit": "You will turn off as soon as you stop speaking. Say a short goodbye." + planned,
            "restart": "You will restart as soon as you stop speaking.",
            "stop_listening": "The microphone goes off as soon as you stop speaking. Tell the user that Control, Alt "
                              "and Space turns it on again."}[action]


def _run_power(ctx, action):
    """Nothing is forced: a program with unsaved work can still hold up a shutdown."""
    if action == "lock":
        ctypes.windll.user32.LockWorkStation()
    elif action == "sleep":
        ctx.host.sleep()
    else:
        options = {"shut_down": ["/s", "/t", "0"], "restart": ["/r", "/t", "0"], "sign_out": ["/l"], "hibernate": ["/h"]}
        subprocess.Popen([SHUTDOWN, *options[action]], creationflags=subprocess.CREATE_NO_WINDOW)


POWER = {"shut_down": "shut down", "restart": "restart", "sign_out": "sign out", "hibernate": "hibernate", "sleep": "sleep",
         "lock": "lock"}
_timers: list[threading.Timer] = []


def waiting() -> bool:
    """Whether the laptop is going to shut down, sleep or the like later."""
    return any(t.is_alive() for t in _timers)


def cancel_planned() -> bool:
    was_waiting = waiting()
    for t in _timers:
        t.cancel()
    _timers.clear()
    return was_waiting


def power(ctx, action, in_minutes=0):
    if action == "cancel":
        # /a also stops a countdown that something else began.
        other = subprocess.run([SHUTDOWN, "/a"], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW).returncode == 0
        about_to, ctx.afterwards = ctx.afterwards, None         # approved, but waiting for you to stop speaking
        return "Cancelled" if cancel_planned() or other or about_to else "Nothing was planned"
    if not in_minutes:
        ctx.afterwards = lambda: _run_power(ctx, action)
        return "It happens as soon as you stop speaking. Say so in a few words."
    cancel_planned()
    if in_minutes > 1:
        _timers.append(threading.Timer(60 * (in_minutes - 1), ctx.host.warn, (POWER[action],)))
    _timers.append(threading.Timer(60 * in_minutes, _run_power, (ctx, action)))
    for t in _timers:
        t.daemon = True
        t.start()
    return f"Planned in {in_minutes} minutes, as long as you keep running. You will warn the user a minute before."


def _power_question(a):
    when = f" in {a['in_minutes']} minutes" if a.get("in_minutes") else ""
    return {"shut_down": f"shut down the laptop{when}", "restart": f"restart the laptop{when}",
            "sign_out": f"sign you out of Windows{when}"}.get(a["action"])


TOOLS = [
    Tool("sol", "Control yourself: appear on the screen, hide, turn yourself off, restart yourself, turn your microphone "
         "off, or let the user hear all your voices. 'Turn yourself off' and 'shut yourself down' mean quit. They never "
         "mean the laptop.",
         {"action": s("What to do", enum=["show", "hide", "quit", "restart", "stop_listening", "play_voices"])},
         sol, ["action"], guarded=lambda a: {"quit": "turn myself off", "restart": "restart myself",
                                             "stop_listening": "stop listening"}.get(a["action"])),
    Tool("settings", "Read or change your own settings when the user asks, such as your voice, speed, language, name or "
         "what you call them. Changes are saved and used at once. The meaning and allowed values are in 'read'.",
         {"action": s("What to do", enum=["read", "change"]), "setting": s("Which one", enum=list(SETTINGS)),
          "value": s("The new value"),
          "hindi_spelling": s("Only for 'name': the new name in Hindi letters")},
         settings, ["action"], risk=_settings_risk,
         guarded=lambda a: f"change my setting {a.get('setting')} to {a.get('value')}" if a["action"] == "change" else None),
    Tool("power", "Shut down, restart, sleep, hibernate, lock or sign out of the laptop, now or later, or cancel a "
         "planned one. It asks for approval itself where that matters. Use this and not run_powershell.",
         {"action": s("What to do", enum=[*POWER, "cancel"]),
          "in_minutes": i("Wait this long first. Leave out for now", minimum=1, maximum=1440)},
         power, ["action"], True, _power_question,
         guarded=lambda a: None if a["action"] == "cancel" else f"{POWER[a['action']]} the laptop"),
]

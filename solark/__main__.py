import argparse
import ctypes
import logging
import logging.handlers
import sys
import threading

from . import config


def set_autostart(on: bool):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run",
                        0, winreg.KEY_SET_VALUE) as key:
        if on:
            launcher = config.ROOT / "start.vbs"
            winreg.SetValueEx(key, "Solark", 0, winreg.REG_SZ, f'wscript.exe "{launcher}"')
        else:
            try:
                winreg.DeleteValue(key, "Solark")
            except FileNotFoundError:
                pass
    if sys.stdout:
        print(f"Start with Windows: {'on' if on else 'off'}")


SIGNALS = ("SolarkShow", "SolarkQuit")      # how a second start talks to the Sol that is already running


def send(signal: str) -> bool:
    """Signal the running Sol. False if there is none."""
    kernel = ctypes.windll.kernel32
    kernel.OpenEventW.restype = ctypes.c_void_p
    handle = kernel.OpenEventW(0x0002, False, signal)
    if not handle:
        return False
    kernel.SetEvent(ctypes.c_void_p(handle))
    kernel.CloseHandle(ctypes.c_void_p(handle))
    return True


def receive(actions: dict):
    """Run actions[signal]() whenever a second start sends that signal."""
    kernel = ctypes.windll.kernel32
    kernel.CreateEventW.restype = ctypes.c_void_p

    def wait(signal, action):
        handle = ctypes.c_void_p(kernel.CreateEventW(None, False, False, signal))
        while kernel.WaitForSingleObject(handle, 0xFFFFFFFF) == 0:
            action()
    for signal, action in actions.items():
        threading.Thread(target=wait, args=(signal, action), daemon=True, name=signal).start()


class TextHost:
    """What Sol can do to herself in the typed version, which has no voice or window."""
    done = False
    ctx = None

    def quit(self):
        self.done = True

    def warn(self, action):
        print(f"\n[The laptop will {action} in one minute. To keep it on, say cancel the shutdown.]")

    def look_for_devices(self):
        """It uses none."""

    def changed(self, setting):
        self.ctx.mode = self.ctx.cfg["safety"]["confirm"]
        self.ctx.fresh_start = True         # what Gemini is told at the start of a session may have changed

    def __getattr__(self, name):
        def missing(*_):
            from .tools.registry import ToolError
            raise ToolError("That needs the voice version")
        return missing


def text_mode(cfg):
    """Type instead of talking. Needs no microphone or speech models."""
    from .brain import Brain, Context
    from .memory import Journal
    from .tools.personal import Reminders, Store, open_setup
    from .tools.registry import ToolError

    def confirm(action, detail):
        print(f"\n  Shall I {action}?" + (f"\n    {detail}" if detail else ""))
        return input("  yes/no> ").strip().lower() in ("y", "yes")

    reminders = Reminders(lambda text: print(f"\n[Reminder] {text}"))
    reminders.start()
    ctx = Context(Store("memory"), reminders, Journal(), confirm, cfg["safety"]["confirm"])
    ctx.host = host = TextHost()
    host.ctx = ctx
    brain = Brain(cfg, ctx,
                  say=lambda t: print(f"{cfg['assistant']['name']}: {t}"),
                  on_tool=lambda label, _: print(f"  ({label})"),
                  on_missing_key=lambda: open_setup("gemini"))
    print("Type a command, or an empty line to quit.")
    while not host.done and (line := input("\nYou: ").strip()):
        brain.handle(line)
        if act := ctx.afterwards:
            ctx.afterwards = None
            try:
                act()
            except ToolError as e:
                print(f"({e})")


def main():
    parser = argparse.ArgumentParser(prog="solark", description="Voice assistant for this PC")
    parser.add_argument("--text", action="store_true", help="type instead of talking")
    parser.add_argument("--devices", action="store_true", help="list microphones and speakers")
    parser.add_argument("--autostart", choices=("on", "off"), help="start with Windows")
    parser.add_argument("--quit", action="store_true", help="turn off the Sol that is running")
    parser.add_argument("--setup", choices=("gemini", "openrouter", "gmail", "slack", "all"), help="connect an account")
    args = parser.parse_args()

    if args.devices:
        import sounddevice
        print(sounddevice.query_devices())
        return
    if args.autostart:
        return set_autostart(args.autostart == "on")
    if args.quit:
        print("Sol is turning off." if send("SolarkQuit") else "Sol isn't running.")
        return
    if args.setup:
        from . import connect
        config.load()
        return connect.run(args.setup)

    # Real pixels, so screenshots and clicks line up on scaled displays.
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    try:
        cfg = config.load()
    except ValueError as e:         # nobody would see it otherwise, because Sol has no window
        message = f"There is a mistake in config.toml, so Sol can't start.\n\n{e}\n\nCorrect it, then start her again."
        if sys.stderr and args.text:
            sys.exit(message)
        ctypes.windll.user32.MessageBoxW(None, message, "Sol", 0x30)
        sys.exit(0)                 # starting again by herself wouldn't help
    config.load_env()
    handlers = [logging.handlers.RotatingFileHandler(config.LOGS / "solark.log", maxBytes=2_000_000,
                                                     backupCount=2, encoding="utf-8")]
    if sys.stderr and not args.text:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=handlers)
    for noisy in ("httpx", "httpx2", "google_genai", "comtypes", "faster_whisper", "phonemizer"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "SolarkAssistant")
    if ctypes.windll.kernel32.GetLastError() == 183:
        # Two copies would overwrite each other's memory.
        if args.text:
            print("Sol is already running. Close her first: start.bat --quit")
        else:
            send("SolarkShow")
        return
    if args.text:
        return text_mode(cfg)

    from PySide6.QtWidgets import QApplication
    from .app import Assistant
    from .hud import HUD, hotkeys
    app = QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)
    hud = HUD(cfg["assistant"]["name"])
    assistant = Assistant(cfg, hud)
    hud.attach(assistant)
    if cfg["assistant"]["show_orb"] or cfg["assistant"]["captions"]:
        hud.visible(True)
    keys = cfg["hotkeys"]
    hotkeys({keys["talk"]: assistant.talk, keys["stop"]: assistant.stop},
            lambda combo: logging.warning("Hotkey %s is taken by another program", combo))
    receive({"SolarkShow": lambda: assistant.show(True), "SolarkQuit": assistant.quit})
    assistant.start()
    code = app.exec()
    assistant.stop()
    del mutex
    sys.exit(code)


if __name__ == "__main__":
    main()

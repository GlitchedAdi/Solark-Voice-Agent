"""Screenshots, mouse and keyboard, through Win32 SendInput.

The model gives positions on a 0-1000 grid over the screen, the convention Gemini is trained on.
"""
import ctypes
import io
import time
from ctypes import wintypes

import mss
from PIL import Image

from .registry import Cancelled, Tool, ToolError, b, i, s

user32 = ctypes.WinDLL("user32", use_last_error=True)
ULONG_PTR = ctypes.c_size_t


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class _U(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]


DOWN = {"left": 0x02, "right": 0x08, "middle": 0x20}
UP = {"left": 0x04, "right": 0x10, "middle": 0x40}
KEYS = {
    "return": 0x0D, "enter": 0x0D, "kp_enter": 0x0D, "tab": 0x09, "escape": 0x1B, "esc": 0x1B,
    "space": 0x20, "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D, "home": 0x24,
    "end": 0x23, "page_up": 0x21, "pageup": 0x21, "prior": 0x21, "page_down": 0x22,
    "pagedown": 0x22, "next": 0x22, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "shift": 0x10, "shift_l": 0x10, "shift_r": 0x10, "ctrl": 0x11, "control": 0x11,
    "control_l": 0x11, "control_r": 0x11, "alt": 0x12, "alt_l": 0x12, "alt_r": 0x12, "super": 0x5B,
    "super_l": 0x5B, "win": 0x5B, "windows": 0x5B, "meta": 0x5B, "cmd": 0x5B, "menu": 0x5D,
    "caps_lock": 0x14, "print": 0x2C, "printscreen": 0x2C, "minus": 0xBD, "plus": 0xBB,
    "equal": 0xBB, "comma": 0xBC, "period": 0xBE, "slash": 0xBF, "backslash": 0xDC,
    "semicolon": 0xBA, "apostrophe": 0xDE, "grave": 0xC0, "bracketleft": 0xDB, "bracketright": 0xDD,
    "xf86audioplay": 0xB3, "xf86audioraisevolume": 0xAF, "xf86audiolowervolume": 0xAE,
    "xf86audiomute": 0xAD, **{f"f{n}": 0x6F + n for n in range(1, 25)},
}
EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B, 0x5D}


def send(*events):
    array = (INPUT * len(events))(*events)
    if user32.SendInput(len(events), array, ctypes.sizeof(INPUT)) != len(events):
        raise ToolError("Windows blocked the input. The window may be running as administrator, "
                        "or the PC may be locked.")


def key_event(vk=0, scan=0, up=False, unicode=False):
    flags = (2 if up else 0) | (4 if unicode else 0) | (1 if vk in EXTENDED else 0)
    return INPUT(1, _U(ki=KEYBDINPUT(vk, scan, flags, 0, 0)))


def mouse_event(flags, data=0, dx=0, dy=0):
    return INPUT(0, _U(mi=MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, 0)))


def parse_keys(combo: str) -> list[int]:
    codes = []
    for part in ["plus" if p == "" else p for p in combo.strip().replace("++", "+plus").split("+")]:
        name = part.strip().lower()
        if name in KEYS:
            codes.append(KEYS[name])
        elif len(name) == 1:
            scan = user32.VkKeyScanW(ord(name))
            if scan & 0xFFFF == 0xFFFF:
                raise ToolError(f"No key for {part!r}")
            if scan & 0x100 and 0x10 not in codes:
                codes.append(0x10)
            codes.append(scan & 0xFF)
        else:
            raise ToolError(f"Unknown key {part!r}")
    return codes


class Computer:
    def __init__(self, width=1600, cancel=None):
        self.max_width = width
        self.cancel = cancel

    # --- screen ---
    def size(self):
        return user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)

    def capture(self) -> Image.Image:
        with mss.mss() as grabber:
            # The primary display is the one at the origin; input coordinates are relative to it.
            monitor = next((m for m in grabber.monitors[1:] if m["left"] == 0 and m["top"] == 0),
                           grabber.monitors[1])
            shot = grabber.grab(monitor)
        return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")

    def _jpeg(self, image: Image.Image) -> bytes:
        scale = min(1.0, self.max_width / image.width)
        if scale < 1:
            image = image.resize((round(image.width * scale), round(image.height * scale)), Image.LANCZOS)
        buf = io.BytesIO()
        image.save(buf, "JPEG", quality=85)
        return buf.getvalue()

    def screenshot(self) -> bytes:
        return self._jpeg(self.capture())

    def zoom(self, left, top, right, bottom) -> bytes:
        image = self.capture()
        x0, x1 = sorted((left, right))
        y0, y1 = sorted((top, bottom))
        box = (int(x0 * image.width / 1000), int(y0 * image.height / 1000),
               int(x1 * image.width / 1000), int(y1 * image.height / 1000))
        if box[2] - box[0] < 4 or box[3] - box[1] < 4:
            raise ToolError("That area is too small")
        part = image.crop(box)
        grow = min(self.max_width / part.width, 4)
        return self._jpeg(part.resize((round(part.width * grow), round(part.height * grow)), Image.LANCZOS))

    # --- mouse ---
    def to_screen(self, x, y) -> tuple[int, int]:
        if not (0 <= x <= 1000 and 0 <= y <= 1000):
            raise ToolError(f"({x}, {y}) is off the screen. Positions run from 0 to 1000.")
        w, h = self.size()
        return min(round(x * w / 1000), w - 1), min(round(y * h / 1000), h - 1)

    def move(self, x, y):
        px, py = self.to_screen(x, y)
        w, h = self.size()
        send(mouse_event(0x8001, 0, round(px * 65535 / (w - 1)), round(py * 65535 / (h - 1))))
        self.pause(0.03)

    def pause(self, seconds):
        deadline = time.monotonic() + seconds
        while (left := deadline - time.monotonic()) > 0:
            if self.cancel is not None and self.cancel.is_set():
                raise Cancelled
            time.sleep(min(0.05, left))

    class _Held:
        def __init__(self, keys):
            self.codes = parse_keys(keys) if keys else []

        def __enter__(self):
            if self.codes:
                send(*[key_event(c) for c in self.codes])

        def __exit__(self, *_):
            if self.codes:
                send(*[key_event(c, up=True) for c in reversed(self.codes)])

    def click(self, x, y, button="left", count=1, hold=None):
        self.move(x, y)
        with self._Held(hold):
            for _ in range(count):
                send(mouse_event(DOWN[button]), mouse_event(UP[button]))
                time.sleep(0.04)

    def drag(self, start_x, start_y, end_x, end_y):
        self.move(start_x, start_y)
        send(mouse_event(DOWN["left"]))
        try:
            for n in range(1, 13):
                self.move(start_x + (end_x - start_x) * n / 12, start_y + (end_y - start_y) * n / 12)
        finally:
            send(mouse_event(UP["left"]))

    def scroll(self, x, y, direction, notches=5):
        self.move(x, y)
        flag = 0x0800 if direction in ("up", "down") else 0x1000
        amount = 120 if direction in ("up", "right") else -120
        for _ in range(notches):
            send(mouse_event(flag, amount))
            time.sleep(0.015)

    # --- keyboard ---
    def type(self, text, press_enter=False):
        for ch in text.replace("\r\n", "\n") + ("\n" if press_enter else ""):
            if self.cancel is not None and self.cancel.is_set():
                raise Cancelled
            if ch in "\n\t":
                vk = 0x0D if ch == "\n" else 0x09
                send(key_event(vk), key_event(vk, up=True))
            else:
                raw = ch.encode("utf-16-le")
                units = [int.from_bytes(raw[n:n + 2], "little") for n in range(0, len(raw), 2)]
                send(*[key_event(scan=u, up=up, unicode=True) for up in (False, True) for u in units])
            time.sleep(0.004)

    def keys(self, keys, repeat=1):
        combos = [parse_keys(c) for c in keys.split()]
        if not combos:
            raise ToolError("No keys given")
        for _ in range(repeat):
            for codes in combos:
                send(*[key_event(c) for c in codes], *[key_event(c, up=True) for c in reversed(codes)])
                self.pause(0.03)


def _act(method):
    """Run a Computer method, then give the interface a moment to react."""
    def run(ctx, **args):
        getattr(ctx.computer, method)(**args)
        ctx.computer.pause(0.5)
        return "Done"
    return run


def _x(what="Position"):
    return i(f"{what}, from 0 at the left edge to 1000 at the right", minimum=0, maximum=1000)


def _y(what="Position"):
    return i(f"{what}, from 0 at the top edge to 1000 at the bottom", minimum=0, maximum=1000)


TOOLS = [
    Tool("take_screenshot", "Look at the user's screen.", {}, lambda ctx: ctx.computer.screenshot(), screen=True),
    Tool("zoom", "Look closely at one area of the screen, to read small text. Positions in the result are not "
         "screen positions; keep using those from the full screenshot.",
         {"left": _x(), "top": _y(), "right": _x(), "bottom": _y()},
         lambda ctx, **a: ctx.computer.zoom(**a), ["left", "top", "right", "bottom"], screen=True),
    Tool("click", "Click the mouse. Screen actions return a new screenshot, so there is no need to ask for one.",
         {"x": _x(), "y": _y(), "button": s("Default left", enum=["left", "right", "middle"]),
          "count": i("2 for a double-click", minimum=1, maximum=3),
          "hold": s("Keys held down meanwhile, such as ctrl or ctrl+shift")},
         _act("click"), ["x", "y"], screen=True),
    Tool("drag", "Press the left button at one point and release it at another.",
         {"start_x": _x(), "start_y": _y(), "end_x": _x(), "end_y": _y()},
         _act("drag"), ["start_x", "start_y", "end_x", "end_y"], screen=True),
    Tool("scroll", "Turn the mouse wheel over a point.",
         {"x": _x(), "y": _y(), "direction": s("Which way", enum=["up", "down", "left", "right"]),
          "notches": i("Default 5", minimum=1, maximum=50)},
         _act("scroll"), ["x", "y", "direction"], screen=True),
    Tool("type_text", "Type text where the keyboard focus is. Click the field first.",
         {"text": s("What to type"), "press_enter": b("Press Enter afterwards")},
         _act("type"), ["text"], screen=True),
    Tool("press_keys", "Press a key or shortcut, such as enter, ctrl+s, alt+tab or win. Several, separated by "
         "spaces, are pressed in turn.",
         {"keys": s("The keys"), "repeat": i("Default 1", minimum=1, maximum=50)},
         _act("keys"), ["keys"], screen=True),
    Tool("wait", "Wait for the screen to change, such as while a page loads.",
         {"seconds": i("How long", minimum=1, maximum=60)},
         lambda ctx, seconds: ctx.computer.pause(seconds) or "Done", ["seconds"], screen=True),
]

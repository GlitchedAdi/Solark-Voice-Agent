import json
import os
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODELS = ROOT / "models"
DATA = ROOT / "data"
LOGS = ROOT / "logs"

DEFAULTS = {
    "assistant": {"name": "Sol", "wake_words": ["sol", "solark"], "address_user_as": "master",
                  "follow_up_seconds": 10, "reply_language": "auto", "learn": True, "show_orb": False,
                  "captions": False},
    "brain": {"model": "gemini-helium", "backups": ["gemini-3.5-flash-lite"], "thinking": "low",
              "max_steps": 60, "session_tokens": 100_000, "openrouter_model": "openrouter/auto",
              "openrouter_spend": "low", "openrouter_first": False, "openrouter_private": True},
    "safety": {"confirm": "risky"},
    "speech_to_text": {"device": "auto", "language": "auto", "pause_seconds": 0.55, "microphone": ""},
    "voice": {"name": "hf_alpha", "hindi": "hf_alpha", "speed": 1.1, "device": "auto", "speaker": ""},
    "screen": {"width": 1536},
    "hotkeys": {"talk": "ctrl+alt+space", "stop": "ctrl+alt+end"},
}


CHOICES = {("brain", "openrouter_spend"): ("low", "medium", "high"),
           ("safety", "confirm"): ("risky", "always", "never"), ("brain", "thinking"): ("low", "medium", "high"),
           ("assistant", "reply_language"): ("auto", "en", "hi"), ("speech_to_text", "language"): ("auto", "en", "hi")}
FILE = ROOT / "config.toml"


def load(path: Path | None = None) -> dict:
    path = path or FILE
    user = tomllib.loads(path.read_text("utf-8-sig")) if path.exists() else {}
    cfg = {section: {**values, **user.get(section, {})} for section, values in DEFAULTS.items()}
    cfg["speech_to_text"]["language"] = cfg["speech_to_text"]["language"] or "auto"    # "" meant this before
    for (section, key), allowed in CHOICES.items():
        if cfg[section][key] not in allowed:
            raise ValueError(f"config.toml: {section}.{key} must be one of {', '.join(allowed)}")
    if "/" not in cfg["brain"]["openrouter_model"]:
        raise ValueError("config.toml: brain.openrouter_model must look like openrouter/auto or google/gemini-3.7-flash")
    for folder in (DATA, LOGS):
        folder.mkdir(exist_ok=True)
    return cfg


def save(section: str, key: str, value, path: Path | None = None) -> None:
    """Change one setting in config.toml, leaving the comments and everything else as they are."""
    path = path or FILE
    text = path.read_text("utf-8-sig") if path.exists() else ""
    line = f"{key} = {json.dumps(value, ensure_ascii=False)}"      # JSON and TOML write these values the same way
    lines = text.splitlines()
    start = next((n for n, row in enumerate(lines) if re.fullmatch(rf"\s*\[{section}\]\s*(#.*)?", row)), None)
    if start is None:
        lines += ["", f"[{section}]", line]
    else:
        end = next((n for n in range(start + 1, len(lines)) if re.match(r"\s*\[", lines[n])), len(lines))
        old = next((n for n in range(start + 1, end) if re.match(rf"\s*{key}\s*=", lines[n])), None)
        if old is not None:
            lines[old] = line
        else:
            while end > start + 1 and not lines[end - 1].strip():
                end -= 1
            lines.insert(end, line)
    new = "\n".join(lines).strip("\n") + "\n"
    if tomllib.loads(new).get(section, {}).get(key) != value:      # never leave a file that can't be read
        raise ValueError(f"could not save {section}.{key}")
    temp = path.with_suffix(".tmp")
    temp.write_text(new, "utf-8")
    temp.replace(path)


def load_env(path: Path = ROOT / ".env") -> None:
    """Read KEY=value lines from .env without overriding real environment variables."""
    if not path.exists():
        return
    for line in path.read_text("utf-8-sig").splitlines():
        key, sep, value = line.strip().partition("=")
        value = value.strip().strip("\"'")
        if sep and value and not key.startswith("#"):
            os.environ.setdefault(key.strip(), value)

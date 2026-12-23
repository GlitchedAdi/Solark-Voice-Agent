"""Memory, reminders, approval and connecting accounts."""
import json
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from ..config import DATA, ROOT
from .registry import Tool, ToolError, i, s


class Store:
    """A small JSON list on disk with incrementing ids."""

    def __init__(self, name):
        self.path = DATA / f"{name}.json"
        self.lock = threading.RLock()
        try:
            self.items = json.loads(self.path.read_text("utf-8"))
        except FileNotFoundError:
            self.items = []
        except ValueError:
            self.path.replace(self.path.with_suffix(".broken.json"))
            self.items = []
        # The highest id so far. None is used twice while Sol runs, or "forget 7" could hit a newer fact.
        self.last = max((x["id"] for x in self.items), default=0)

    def save(self):
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(self.items, ensure_ascii=False, indent=1), "utf-8")
        temp.replace(self.path)

    def add(self, **item):
        with self.lock:
            self.last = max([self.last, *(x["id"] for x in self.items)]) + 1     # tests and lessons add items too
            item = {"id": self.last, **item}
            self.items.append(item)
            self.save()
            return item

    def remove(self, item_id) -> dict | None:
        with self.lock:
            for x in self.items:
                if x["id"] == item_id:
                    self.items.remove(x)
                    self.save()
                    return x
        return None


class Reminders(Store):
    def __init__(self, announce):
        super().__init__("reminders")
        self.announce = announce

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="reminders").start()

    def due(self, now: datetime) -> list[dict]:
        with self.lock:
            ready = [r for r in self.items if datetime.fromisoformat(r["at"]) <= now]
            for r in ready:
                if r.get("repeat") in ("daily", "weekly"):
                    at = datetime.fromisoformat(r["at"])
                    step = timedelta(days=1 if r["repeat"] == "daily" else 7)
                    while at <= now:
                        at += step
                    r["at"] = at.isoformat()
                else:
                    self.items.remove(r)
            if ready:
                self.save()
            return ready

    def _loop(self):
        while True:
            for r in self.due(datetime.now()):
                self.announce(r["text"])
            time.sleep(1)


def remember(ctx, fact):
    return (f"Saved as memory {ctx.memory.add(fact=fact)['id']}. If the user did not ask for this, write [silent] and "
            "nothing else. Otherwise confirm in two or three words, without repeating it.")


def forget(ctx, memory_id):
    if not ctx.memory.remove(memory_id):
        raise ToolError(f"No memory with id {memory_id}")
    return "Forgotten"


def reminder(ctx, action, text=None, at=None, in_seconds=None, repeat="none", reminder_id=None):
    if action == "list":
        return json.dumps(ctx.reminders.items, ensure_ascii=False)
    if action == "cancel":
        if not ctx.reminders.remove(reminder_id):
            raise ToolError(f"No reminder with id {reminder_id}")
        return "Cancelled"
    if not text or (at is None) == (in_seconds is None):
        raise ToolError("Setting a reminder needs text and exactly one of at or in_seconds")
    if at is not None:
        try:
            when = datetime.fromisoformat(at)
        except ValueError as e:
            raise ToolError("at must look like 2026-01-31T17:30:00") from e
        if when.tzinfo:
            when = when.astimezone().replace(tzinfo=None)
    else:
        when = datetime.now() + timedelta(seconds=in_seconds)
    if when <= datetime.now():
        raise ToolError("That time has already passed")
    item = ctx.reminders.add(text=text, at=when.isoformat(timespec="seconds"), repeat=repeat)
    return f"Reminder {item['id']} set for {when:%A %d %B, %H:%M:%S}"


def ask_approval(ctx, action):
    return "The user said yes" if ctx.approve(action) else "The user said no. Do not do it."


def recall(ctx, query="", since=None, until=None):
    for day in (since, until):
        if day:
            try:
                datetime.fromisoformat(day)
            except ValueError as e:
                raise ToolError("Dates must look like 2026-01-31 or 2026-01-31T17:30:00") from e
    return ctx.journal.search(query, since, until) or "Nothing found"


def erase_history(ctx, minutes=None):
    what = f"everything from the last {minutes} minutes" if minutes else "our entire conversation history"
    if not ctx.approve(f"permanently forget {what}"):
        raise ToolError("The user said no. Nothing was erased.")
    count = ctx.journal.erase(minutes)
    # What was learned from those conversations goes with them.
    start = "" if minutes is None else (datetime.now() - timedelta(minutes=minutes)).isoformat(timespec="seconds")
    with ctx.memory.lock:
        for m in list(ctx.memory.items):
            while m.get("before") and m.get("at", "") >= start:     # changed by a lesson: back to what it was
                m["fact"], m["at"] = m["before"].pop()
            if m.get("learned") and m.get("at", "") >= start:
                ctx.memory.items.remove(m)
        ctx.memory.save()
    ctx.fresh_start = True
    return f"Erased {count} entries and what was learned from them. Facts the user asked to save stay; use forget for those."


def open_setup(service: str):
    python = Path(sys.executable).with_name("python.exe")
    subprocess.Popen([str(python), "-m", "solark", "--setup", service], cwd=ROOT,
                     creationflags=subprocess.CREATE_NEW_CONSOLE)


def connect_account(ctx, service):
    open_setup(service)
    return "A setup window is open. Tell the user to follow the steps in it, then ask again."


TOOLS = [
    Tool("remember", "Save a lasting fact about the user or their PC for future conversations. Never "
         "save passwords or keys.", {"fact": s("One self-contained fact")}, remember, ["fact"],
         guarded=lambda a: f"remember this: {a['fact']}"),
    Tool("forget", "Delete a saved memory.", {"memory_id": i("Its id")}, forget, ["memory_id"]),
    Tool("reminder", "Set, list or cancel reminders, alarms and timers. They are spoken aloud when due, "
         "while Solark is running.",
         {"action": s("What to do", enum=["set", "list", "cancel"]),
          "text": s("What to say when it is due"),
          "at": s("Local date and time, such as 2026-01-31T17:30:00"),
          "in_seconds": i("Time from now", minimum=1),
          "repeat": s("Default none", enum=["none", "daily", "weekly"]),
          "reminder_id": i("For cancel")}, reminder, ["action"]),
    Tool("recall", "Search everything said in earlier conversations with the user, and what was done. Use it "
         "whenever the user refers to something you can't see, before saying you don't know. Conversations can be in "
         "English or Hindi, so include the words in both.",
         {"query": s("Words to look for. Leave out to list everything in the date range"),
          "since": s("Earliest date, such as 2026-01-31"), "until": s("Latest date")}, recall),
    Tool("erase_history", "Permanently delete conversation history. It asks for approval itself.",
         {"minutes": i("Only the last so many minutes. Leave out for all of it", minimum=1)}, erase_history),
    Tool("connect_account", "Open the setup window that connects Gmail, Slack, or the Gemini or OpenRouter key.",
         {"service": s("Which one", enum=["gmail", "slack", "gemini", "openrouter"])}, connect_account, ["service"]),
    Tool("ask_approval", "Ask the user out loud for a yes or no and wait for the answer. Use it right "
         "before the final click or key press of anything done through the screen that sends, posts, "
         "buys, deletes or submits. Tools such as run_powershell and recycle ask by themselves.",
         {"action": s("Plain words that follow 'Shall I', such as 'send this message to Sam'")},
         ask_approval, ["action"]),
]

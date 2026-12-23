"""Everything that was said, kept on this PC, so a conversation carries on after a restart.

Three layers go into each new session: saved facts, a running summary of older talk, and the most
recent exchanges word for word. The full log stays searchable through the recall tool.
"""
import sqlite3
import threading
from datetime import datetime, timedelta

from . import config
from .textutil import WORD

RECENT = 40          # log entries repeated word for word in a new session
MAX_ENTRY = 1500     # characters of one entry shown to the model
# These mark replies that may repeat text written by others: read in the same session, or in an earlier one.
OUTSIDE, LATER = "sol, after reading something", "sol, some time after reading something"


class Journal:
    def __init__(self, path=None):
        self.lock = threading.RLock()
        self.epoch = 0   # goes up when history is erased, so a summary in progress can't bring it back
        self.db = sqlite3.connect(path or config.DATA / "memory.db", check_same_thread=False)
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA secure_delete=ON;
            CREATE TABLE IF NOT EXISTS log(id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, who TEXT, text TEXT);
            CREATE INDEX IF NOT EXISTS log_at ON log(at);
            CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
            CREATE VIRTUAL TABLE IF NOT EXISTS words USING fts5(text, content='log', content_rowid='id',
                                                                tokenize='porter unicode61');
            CREATE TRIGGER IF NOT EXISTS log_add AFTER INSERT ON log BEGIN
                INSERT INTO words(rowid, text) VALUES (new.id, new.text); END;
            CREATE TRIGGER IF NOT EXISTS log_del AFTER DELETE ON log BEGIN
                INSERT INTO words(words, rowid, text) VALUES ('delete', old.id, old.text); END;""")

    def add(self, who: str, text: str) -> int | None:
        """Log an entry and return its id. who is 'user', 'sol', 'action' or OUTSIDE."""
        text = text.strip()
        if text:
            with self.lock, self.db:
                return self.db.execute("INSERT INTO log(at, who, text) VALUES (?, ?, ?)",
                                       (datetime.now().isoformat(timespec="seconds"), who, text)).lastrowid

    def drop(self, ids: list[int | None]):
        with self.lock, self.db:
            self.db.executemany("DELETE FROM log WHERE id = ?", [(n,) for n in ids if n])

    def _meta(self, key, default=""):
        row = self.db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else default

    @staticmethod
    def render(rows) -> str:
        return "\n".join(f"[{at.replace('T', ' ')[:16]}] {who}: {text[:MAX_ENTRY]}" for _, at, who, text in rows)

    def read_lately(self) -> bool:
        """Whether the recent entries repeat something written by others."""
        with self.lock:
            return self.db.execute("SELECT 1 FROM (SELECT who FROM log ORDER BY id DESC LIMIT ?) WHERE who = ?",
                                   (RECENT, OUTSIDE)).fetchone() is not None

    def summary(self) -> str:
        with self.lock:
            return self._meta("summary")

    def recent(self) -> str:
        """The latest entries, plus any older ones that the summary doesn't cover yet."""
        with self.lock:
            done = int(self._meta("summarized_to", "0"))
            rows = self.db.execute(
                "SELECT * FROM log WHERE id > ? OR id IN (SELECT id FROM log ORDER BY id DESC LIMIT ?) "
                "ORDER BY id DESC LIMIT 200", (done, RECENT)).fetchall()
        return self.render(reversed(rows))

    def unsummarized(self) -> tuple[int, str, int]:
        """Older entries that are in neither the summary nor the recent part: (count, text, last id)."""
        with self.lock:
            done = int(self._meta("summarized_to", "0"))
            rows = self.db.execute(
                "SELECT * FROM log WHERE id > ? AND id NOT IN (SELECT id FROM log ORDER BY id DESC LIMIT ?) "
                "ORDER BY id LIMIT 400", (done, RECENT)).fetchall()
        return len(rows), self.render(rows), rows[-1][0] if rows else done

    def set_summary(self, text: str, last_id: int, epoch: int):
        with self.lock, self.db:
            if epoch != self.epoch:
                return
            self.db.executemany("INSERT OR REPLACE INTO meta VALUES (?, ?)",
                                (("summary", text), ("summarized_to", str(last_id))))

    def unlearned(self) -> tuple[str, int, bool]:
        """What was said since the last lesson: (text, last id, whether the user said anything)."""
        with self.lock:
            done = int(self._meta("learned_to", "-1"))
            rows = self.db.execute("SELECT * FROM log WHERE id > ? ORDER BY id DESC LIMIT 200", (done,)).fetchall()[::-1]
        # The log of the version before this one doesn't tell which of the replies repeat a mail or a page.
        hidden = (OUTSIDE, LATER) if done >= 0 else (OUTSIDE, LATER, "sol")
        said = [(n, at, "USER" if who == "user" else "assistant",
                 "(read out something written by others)" if who in hidden else text)
                for n, at, who, text in rows if who != "action"]
        return self.render(said), rows[-1][0] if rows else 0, any(who == "USER" for _, _, who, _ in said)

    def skip_lesson(self):
        """Learn nothing from what was said so far."""
        with self.lock, self.db:
            last = self.db.execute("SELECT MAX(id) FROM log").fetchone()[0] or 0
            self.db.execute("INSERT OR REPLACE INTO meta VALUES ('learned_to', ?)", (str(last),))

    def set_learned(self, last_id: int, epoch: int) -> bool:
        with self.lock, self.db:
            if epoch != self.epoch:
                return False
            self.db.execute("INSERT OR REPLACE INTO meta VALUES ('learned_to', ?)", (str(last_id),))
            return True

    def search(self, query="", since=None, until=None, limit=25) -> str:
        where, args = [], []
        if since:
            where.append("log.at >= ?")
            args.append(since)
        if until:
            where.append("log.at <= ?")
            args.append(until if "T" in until else until + "T23:59:59")
        words = WORD.findall(query.replace("'", " "))
        with self.lock:
            if words:
                where.insert(0, "words MATCH ?")
                args.insert(0, " OR ".join(f'"{w}"' for w in words))
                hits = [r[0] for r in self.db.execute(
                    f"SELECT log.id FROM words JOIN log ON log.id = words.rowid WHERE {' AND '.join(where)} "
                    "ORDER BY bm25(words) LIMIT ?", (*args, limit))]
                ids = sorted({n for h in hits for n in (h - 1, h, h + 1)})
                rows = self.db.execute(f"SELECT * FROM log WHERE id IN ({','.join('?' * len(ids))}) ORDER BY id",
                                       ids).fetchall()
            else:
                clause = f"WHERE {' AND '.join(where)}" if where else ""
                rows = self.db.execute(f"SELECT * FROM log {clause} ORDER BY id DESC LIMIT ?",
                                       (*args, limit * 3)).fetchall()[::-1]
        return self.render(rows)

    def erase(self, minutes: int | None) -> int:
        """Forget the last so many minutes, or everything. The summary goes too if it covers any of it."""
        with self.lock, self.db:
            self.epoch += 1
            start = "" if minutes is None else \
                (datetime.now() - timedelta(minutes=minutes)).isoformat(timespec="seconds")
            first = self.db.execute("SELECT MIN(id) FROM log WHERE at >= ?", (start,)).fetchone()[0]
            count = self.db.execute("DELETE FROM log WHERE at >= ?", (start,)).rowcount
            if minutes is None or first is not None and first <= int(self._meta("summarized_to", "0")):
                self.db.execute("DELETE FROM meta WHERE key != 'learned_to'")
        with self.lock:
            self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        return count

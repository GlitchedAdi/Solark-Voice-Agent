"""Learns about the user from finished conversations, in the background.

Only the user's own words count. What Sol said after reading mail, messages, pages or the screen is left
out, so text written by someone else can't plant a "fact".
"""
import json
import logging
import re
from datetime import datetime

log = logging.getLogger("solark.learn")
MAX_FACTS = 150
MAX_NEW = 6
CROWDED = 110       # from here on, lessons also tidy up
DATE = re.compile(r"\b(?:(?:19|20)\d\d-\d\d-\d\d|\d\d-\d\d-(?:19|20)\d\d|(?:19|20)\d\d-(?:19|20)\d\d)\b")
# Nothing that looks like a password, code, card or key is ever saved.
SECRET = re.compile(r"pass(?:word|code|phrase)|\bpin\b|\botp\b|\bcvv\b|\bsecrets?\b|api[ _-]?key|\btokens?\b|पासवर्ड|पिन|ओटीपी|"
                    r"\d(?:[ -]?\d){7,}|\b(?=\w*\d)(?=\w*[a-zA-Z])\w{20,}\b", re.I)
SCHEMA = {"type": "object", "properties": {
    "new": {"type": "array", "items": {"type": "string"}},
    "changed": {"type": "array", "items": {"type": "object", "properties": {
        "id": {"type": "integer"}, "fact": {"type": "string"}}, "required": ["id", "fact"]}},
    "outdated": {"type": "array", "items": {"type": "integer"}}}, "required": ["new", "changed", "outdated"]}
PROMPT = """You keep the long-term memory of a voice assistant called {name}. Below is what it already knows about its \
user, and a conversation that has just ended. Decide what is worth knowing in later conversations.

Save only what the USER said or clearly meant:
- how they want the assistant to behave, talk or do things, above all when they corrected it
- who they are, people in their life, their work, projects, tools, places, routines, likes and dislikes
- decisions, plans and promises, such as "will call the bank himself tomorrow". Write \
a date such as "24 December 2026" instead of "tomorrow".
- answers they gave to the assistant's questions

Do not save: one-off commands (open Chrome, volume up), small talk, general knowledge, guesses, anything already known, \
anything about health, religion, politics or sexuality unless they asked for it to be remembered, and never passwords, \
codes, numbers of cards or accounts, or keys. The assistant's lines are only there to make sense of the user's. Speech \
recognition makes mistakes, so skip what is unclear. Most conversations contain nothing worth saving; then return empty lists.

new: facts to add, each one short sentence in English that makes sense on its own.
changed: a known fact that this conversation corrects or completes, with its id and the full new wording.
outdated: ids of known facts that are now wrong or repeated elsewhere.{tidy}

Now: {now}

KNOWN:
{facts}

CONVERSATION:
{talk}"""


def learn(journal, memory, ask, name: str) -> int:
    """Look at everything said since the last time. Returns how many facts changed."""
    epoch = journal.epoch
    talk, last, own_words = journal.unlearned()
    if not last:
        return 0
    if not own_words:
        journal.set_learned(last, epoch)
        return 0
    facts = "\n".join(f"[{m['id']}] {m['fact']}" for m in memory.items) or "Nothing yet."
    tidy = "" if len(memory.items) < CROWDED else \
        (f" The memory is nearly full, with {len(memory.items)} of {MAX_FACTS} facts, so also list up to {4 * MAX_NEW} that "
         "matter least: plans whose date has passed, trivia, and facts that another one covers.")
    reply = ask(PROMPT.format(name=name, tidy=tidy, now=f"{datetime.now():%A %d %B %Y, %H:%M}", facts=facts, talk=talk))
    try:
        found = json.loads(reply or "{}")
    except ValueError:
        log.warning("The lesson could not be read")
        found = {}
    if not journal.set_learned(last, epoch):
        return 0        # the conversation was erased meanwhile
    return apply(memory, found if isinstance(found, dict) else {})


def apply(memory, found: dict) -> int:
    stamp, count = datetime.now().isoformat(timespec="seconds"), 0

    def usable(fact):
        return isinstance(fact, str) and 5 < len(fact.strip()) <= 240 and not SECRET.search(DATE.sub("", fact))
    with memory.lock:
        known = {m["id"]: m for m in memory.items}
        for change in (found.get("changed") or [])[:MAX_NEW]:
            old = known.get(change.get("id")) if isinstance(change, dict) else None
            if old and usable(change.get("fact")) and old["fact"] != change["fact"].strip():
                old["before"] = [*old.get("before", []), [old["fact"], old.get("at", "")]][-5:]     # for erase_history
                old.update(fact=change["fact"].strip(), at=stamp)
                count += 1
        for number in (found.get("outdated") or [])[:MAX_NEW if len(known) < CROWDED else 4 * MAX_NEW]:
            # What the user asked to have remembered is only ever removed by the user.
            if number in known and known[number].get("learned"):
                memory.items.remove(known.pop(number))
                count += 1
        have = {m["fact"].lower() for m in memory.items}
        for fact in (found.get("new") or [])[:MAX_NEW]:
            if usable(fact) and fact.strip().lower() not in have:
                if len(memory.items) >= MAX_FACTS:
                    learned = [m for m in memory.items if m.get("learned")]
                    if not learned:
                        break       # the user asked for all of them
                    oldest = min(learned, key=lambda m: m.get("at", ""))
                    log.info("Memory is full; dropping fact %s, the oldest one learned", oldest["id"])
                    memory.items.remove(oldest)
                memory.add(fact=fact.strip(), learned=True, at=stamp)
                have.add(fact.strip().lower())
                count += 1
        if count:
            memory.save()
    return count

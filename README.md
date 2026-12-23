# Sol

A voice assistant for Windows, in the spirit of Friday and Jarvis. Say "Sol" and she answers out loud, in English, Hindi
or a mix of both. She can operate the PC, read and clean up Gmail, brief you on Slack, and she learns from and remembers
your conversations. Google Gemini does the thinking. Speech recognition and the voice run on this PC.

## Set up

1. Double-click `start.bat`. The first run installs everything (about 3.5 GB; needs Python 3.11).
2. Sol opens a window that asks for a [Gemini key](https://aistudio.google.com/apikey). Paste it there.
3. Say "Sol, connect my Gmail" or "Sol, connect my Slack". Each opens a window that walks you through it once.
4. To have her always on, say "Sol, start with Windows", or run `start.bat --autostart on`. She then also restarts after a
   crash.

**Turn on billing for the key's project before connecting mail or Slack.** On a free key, Google may use what is sent to
improve its products, and people may review it. Google says not to send personal or confidential information that way.
Free keys also have low daily limits, and no built-in web search, so Sol searches in the browser instead.

For a company account, a Slack or Google Workspace admin may have to approve the connection.

## Use

Sol stays out of sight. Nothing is on the screen until you ask for it.

| Do this | Result |
|---|---|
| "Sol" | She answers and waits for your request |
| "Sol, open Chrome" / "सोल, Chrome खोलो" / "What time is it, Sol?" | Does it straight away |
| Keep talking within 10 seconds of a reply | No name needed |
| "Sol, ..." while she is talking or working | Interrupts her, or adds to the current job |
| "Okay, I'll do it" | She takes note and stays quiet |
| "Stop" / "रुको", or **Ctrl+Alt+End** | Cancels speech and work immediately |
| "Sol, show yourself" / "Sol, hide" | The orb appears until the next start, or goes away. Right-click it to type, mute or quit |
| "Sol, stop listening" | The microphone is ignored until you press **Ctrl+Alt+Space** |
| "Sol, turn yourself off" / "सोल, खुद को बंद करो" | She quits. Start her again with `start.vbs` (no window) or `start.bat` |

Things to try:

- "Where did we leave off?" / "What have you learned about me?" / "Forget what you know about my job."
- "Any important mail today?" / "Delete all promotions older than a month." / "Undo that."
- "Catch me up on Slack." / "Tell Asha on Slack I'm running late."
- "What's slowing my PC down?" / "Look at my screen and explain this error."
- "Remind me at six to call home." / "मुझे छह बजे याद दिलाना।"
- "Turn off the laptop." / "Turn off the laptop in half an hour." / "Cancel the shutdown." / "Lock the laptop."

She asks before she turns the laptop off. When it is planned for later, she warns you a minute before, and then "stop" is
enough to keep it on.

`start.bat --text` is a typed version. `start.bat --devices` lists microphones and speakers. `start.bat --quit` turns her
off.

## OpenRouter, if you want a second brain

Say "Sol, connect OpenRouter" (or run `start.bat --setup openrouter`) and paste a key that starts with `sk-or-`. She uses it
when Gemini hits its limit or doesn't answer. OpenRouter's Auto Router then picks a model for each request: a cheap, quick
one for simple things and a stronger one when it helps. Say "use OpenRouter first" to make it her main brain, or "let
OpenRouter use stronger models" to spend more. It needs credit on your OpenRouter account. Searching the web directly still
needs Gemini; without it Sol searches in the browser.

## Change her

Ask, and she changes it for good: "speak slower", "always answer in Hindi", "play your voices" and then "use the second
one", "wait longer before you answer", "call me boss", "your name is Friday", "stop learning about me", "ask me before
everything". Everything is also in `config.toml`, with an explanation of each setting.

## Speed

Simple requests such as opening an app, volume, time and media keys are done on the PC without asking Gemini. For the
rest, most of the wait is Gemini. A second, quicker model is asked as well when the first takes more than about a second.
With an NVIDIA card, recognition and the voice run on it; set `device = "cpu"` under `[voice]` if a game needs the memory.

## Safety

Sol has the same access to the PC as your Windows account. By default she asks out loud before she deletes, sends,
overwrites, ends programs, turns off the laptop, changes system settings or runs downloaded programs. Start your answer
with yes or no (हाँ or नहीं); a question such as "are you sure?" is never taken as a yes. Change this with `safety.confirm` in
`config.toml`.

- Deleted mail goes to Trash, where Gmail keeps it for 30 days. "Undo that" restores the last batch to the inbox. Say it
  again to undo the batch before that. Sol has no permission to erase mail permanently. Deleting your Slack messages is
  permanent.
- Emails, messages and web pages can contain text written to trick an assistant. After reading one, or looking at the
  screen, Sol asks before running commands, saving files or remembering things in that request. For the rest of the
  session she also asks before opening unfamiliar links that could carry private text away. She learns only from what you
  say yourself, never from what she reads.
- For commands, the check is a list of known-dangerous patterns plus Gemini's own judgment. It is not a sandbox. For
  things done by clicking on the screen, only Gemini's judgment applies.
- Anyone in the room can talk to her, and can say yes. She does not recognize whose voice it is.

She can't control windows that run as administrator, or the lock screen.

## Privacy

**Sent to Google, or to OpenRouter and the model it picks when that is in use:** your transcribed requests, recent conversation, and whatever Sol reads to do the job, including
files, mail, Slack messages and screenshots. After a conversation it is sent once more, to learn from it; say "stop
learning about me" to end that. Audio never leaves the PC. Speech that isn't addressed to Sol is dropped without being
saved.

**Kept on this PC:** `data/memory.db` holds what you and Sol said, and `data/memory.json` what she learned. Say "Sol,
forget the last hour" or "forget everything" to erase it. `data/vault.bin` holds keys and sign-ins, encrypted for your
Windows account. `logs/actions.jsonl` lists every action.

## Code

| File | Job |
|---|---|
| `solark/app.py` | Microphone loop, the name, interruptions, approvals |
| `solark/quick.py` | Requests that are done at once, without Gemini |
| `solark/brain.py` | Gemini agent loop and system prompt |
| `solark/learn.py`, `memory.py` | What she learns, and the conversation log, search and running notes |
| `solark/speech.py`, `voice.py` | Voice detection, Whisper, and the Kokoro voices |
| `solark/phrases.py`, `textutil.py` | Her fixed sentences, and wake words and yes or no, in both languages |
| `solark/connect.py`, `vault.py` | Account setup, and encrypted storage of keys |
| `solark/hud.py` | The orb, tray icon and hotkeys |
| `solark/safety.py` | What needs approval, and the action log |
| `solark/tools/` | What she can do. Add a `Tool(...)` to a `TOOLS` list to teach her something new. |

Run the tests with `.venv\Scripts\python -m pytest`.

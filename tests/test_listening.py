"""The microphone loop with stand-in hearing: each loudness stands for a phrase. Fast, and needs no models."""
import json
import re
import threading
import time

import numpy as np
import pytest

from solark import app, config, quick, vault
from solark.speech import FRAME
from solark.tools import myself
from solark.tools.registry import ToolError
from test_voice import FakeMic, Screen, SilentSpeaker, until

PHRASES: list[str] = []
AGAIN = "Sorry, I missed that, master. Please answer in a few words."


def spoken(phrase, frames=20):
    PHRASES.append(phrase)
    return np.full(FRAME * (frames + 1), 0.1 + len(PHRASES) / 1000, np.float32)


class FakeVAD:
    def reset(self): pass
    def __call__(self, frame): return float(np.abs(frame).mean() > 0.05)


class FakeEars:
    device, delay, language = "cuda", 0.0, "auto"

    def teach(self, names): pass

    def transcribe(self, audio, hint=True, language=None):
        time.sleep(self.delay)
        codes = np.round((audio[::64] - 0.1) * 1000).astype(int)
        heard = dict.fromkeys(c for c in codes if c > 0 and (codes == c).sum() > 40)
        return " ".join(PHRASES[c - 1] for c in heard)

    def guesses(self, audio):
        return [(self.transcribe(audio), -1.0)]


@pytest.fixture
def sol(monkeypatch):
    PHRASES.clear()
    vault.put("gemini", "k")
    ears = FakeEars()
    for name, value in (("Speaker", SilentSpeaker), ("Microphone", FakeMic), ("VAD", FakeVAD),
                        ("Transcriber", lambda *a: ears)):
        monkeypatch.setattr(app, name, value)
    monkeypatch.setattr(app.Assistant, "chime", lambda *a: None)
    a = app.Assistant(json.loads(json.dumps(config.DEFAULTS)), Screen())
    a.ears, a.handled, a.lines, a.release = ears, [], [], threading.Event()

    def work(text):
        a.ctx.cancel.clear()
        a.handled.append(text)
        while not a.release.is_set() and not a.ctx.cancel.is_set():
            time.sleep(0.02)
    a.brain.handle = work
    a._boot()
    a.speaker.wait(5)
    time.sleep(0.4)
    say = a.speaker.say
    a.speaker.say = lambda text: (a.lines.append(text), say(text))
    play = a.speaker._play
    a.speaker._play = lambda *x: (setattr(a, "began", time.monotonic()), play(*x))
    yield a
    a.release.set()
    a.ctx.cancel.set()
    a.set_muted(True)


def busy(sol):
    sol.submit("work")
    assert until(lambda: sol.handled)


def ask(sol, action="delete it"):
    got = []
    threading.Thread(target=lambda: got.append(sol.confirm(action)), daemon=True).start()
    return got


@pytest.mark.parametrize("delay", [0.0, 0.06, 0.12, 0.18, 0.3])
def test_first_word_survives_the_acknowledgement(sol, delay):
    sol.speaker.ready.clear()
    engine = sol.speaker.engine
    sol.speaker.engine = lambda text: (time.sleep(delay), engine(text))[1]
    quiet = np.zeros(FRAME * 24, np.float32)
    sol.mic.hear(np.concatenate([spoken("Sol."), quiet, spoken("open", 7), spoken("the calculator", 20)]))
    assert until(lambda: sol.handled, 5) and sol.handled == ["open the calculator"]


@pytest.mark.parametrize("nth", [1, 2, 3])
def test_first_sound_survives_the_acknowledgement(sol, nth):
    """The acknowledgement starts exactly at the nth frame of the request, whose first sound is too soft to notice."""
    begin, passed, heard = threading.Event(), [], []
    sol.speaker.ready.clear()
    engine, get, transcribe = sol.speaker.engine, sol.mic.get, sol.ears.transcribe
    sol.speaker.engine = lambda text: (begin.wait(5), engine(text))[1]
    sol.ears.transcribe = lambda audio, hint=True: (heard.append(audio), transcribe(audio, hint))[1]
    sol.mic.hear(np.concatenate([spoken("Sol."), np.zeros(FRAME * 30, np.float32)]))
    assert until(lambda: sol._ack, 5)
    request = spoken("open the calculator", 40)

    def deliver(timeout=None):
        frame = get(timeout)
        if frame[0] == request[0]:
            passed.append(1)
            if len(passed) == nth:
                begin.set()
                until(lambda: sol.speaker.recent, 3)
        return frame
    sol.mic.get = deliver
    sol.mic.hear(np.concatenate([np.full(FRAME * 7, 0.04, np.float32), request]))
    assert until(lambda: sol.handled, 5) and sol.handled == ["open the calculator"]
    assert (np.isclose(heard[-1], 0.04)).sum() >= FRAME * 6 and (heard[-1] == request[0]).sum() >= FRAME * 40


@pytest.mark.parametrize("before", [6, 3, 1, 0, -3, -6, -9])
def test_first_sound_survives_the_end_of_the_acknowledgement(sol, before):
    """The acknowledgement ends exactly `before` frames into the request, or that long ahead of it."""
    end, heard, count = threading.Event(), [], []
    get, transcribe = sol.mic.get, sol.ears.transcribe
    sol.speaker._play = lambda *_: end.wait(5)
    sol.ears.transcribe = lambda audio, hint=True: (heard.append(audio), transcribe(audio, hint))[1]
    sol.mic.hear(np.concatenate([spoken("Sol."), np.zeros(FRAME * 30, np.float32)]))
    assert until(lambda: sol.speaker.recent, 5)
    time.sleep(0.4)
    request = spoken("open the calculator", 40)
    lead = 12

    def deliver(timeout=None):
        frame = get(timeout)
        if count or frame[0] == 0.03125:
            count.append(1)
            if len(count) == lead + before:
                end.set()
                until(lambda: not sol.speaker.speaking, 3)
        return frame
    sol.mic.get = deliver
    sol.mic.hear(np.concatenate([np.full(FRAME * lead, 0.03125, np.float32), request]))
    assert until(lambda: sol.handled, 5) and sol.handled == ["open the calculator"]
    assert (heard[-1] == request[0]).sum() >= FRAME * 40


def test_stop_works_while_silent(sol):
    busy(sol)
    sol.mic.hear(spoken("Dinner is ready."))
    sol.mic.hear(np.zeros(FRAME * 30, np.float32))
    assert not until(sol.ctx.cancel.is_set, 1.5)
    sol.mic.hear(spoken("Stop."))
    assert until(sol.ctx.cancel.is_set, 3)


def test_does_not_talk_over_a_request(sol):
    busy(sol)
    sol.mic.hear(np.concatenate([spoken("Sol,", 25), spoken("also check my calendar", 40)]))
    time.sleep(0.7)
    threading.Thread(target=sol.say, args=("One moment.",), daemon=True).start()
    assert until(lambda: not sol.brain.inbox.empty(), 5) and sol.brain.inbox.get() == "also check my calendar"
    assert until(lambda: "One moment." in sol.lines, 3)


def test_speech_from_before_the_question_is_no_answer(sol):
    busy(sol)
    sol.ears.delay = 0.5
    sol.mic.hear(spoken("Yeah, sure.", 12))
    time.sleep(12 * 0.032 + 0.8)            # it is being recognized now
    got = ask(sol, "x")
    assert not until(lambda: got, 2.5) and sol.confirming
    sol.ears.delay = 0
    sol.mic.hear(spoken("Yes.", 12))
    assert until(lambda: got == [True], 4)


def test_early_answers(sol):
    busy(sol)
    got = ask(sol)
    assert until(lambda: sol.speaker.recent)
    assert until(lambda: sol.confirming)
    sol.mic.hear(np.zeros(FRAME * 2, np.float32))
    sol.mic.hear(spoken("Yes.", 45))        # runs past the end of the question
    assert until(lambda: AGAIN in sol.lines, 5) and not got
    assert until(lambda: not sol.speaker.speaking)
    time.sleep(0.5)
    sol.mic.hear(spoken("Yes.", 12))
    assert until(lambda: got == [True], 4)


@pytest.mark.parametrize("start", [-0.2, -0.1, 0.0, 0.1])
def test_quick_yes_is_never_ignored(sol, start):
    busy(sol)
    got = ask(sol)
    assert until(lambda: sol.confirming and sol.speaker.recent)
    # "Master, shall I delete it?" takes a known time with the silent voice; aim at its end.
    end = sol.began + 0.3 + len("Master, shall I delete it?") / 40
    time.sleep(max(0, end + start - time.monotonic()))
    sol.mic.hear(spoken("Yes.", 13))
    assert until(lambda: got == [True] or AGAIN in sol.lines, 4)


def test_question_is_heard_even_when_the_orb_is_clicked(sol):
    busy(sol)
    sol.say("Let me look at those old mails for you first.")
    got = ask(sol)
    assert until(lambda: sol.confirming and sol.speaker.recent)
    sol.lines.clear()
    sol.talk()
    assert sol.lines == ["Master, shall I delete it?"]
    assert until(lambda: not sol.speaker.speaking) and not got
    time.sleep(0.5)
    sol.mic.hear(spoken("Yes, delete all of the old promotions", 12))
    assert until(lambda: AGAIN in sol.lines, 4) and not got


def test_outcome_is_spoken_after_an_approval(sol):
    busy(sol)
    sol._hushed, sol.awake_until = True, time.monotonic() + 10
    got = ask(sol)
    assert until(lambda: sol.confirming)
    sol.answer(True)
    assert until(lambda: got)
    sol.say("Done, but three failed.")
    assert sol.lines[-1] == "Done, but three failed."


def test_speakers_recover_while_muted(sol, monkeypatch):
    calls = []
    monkeypatch.setattr(app, "rescan_devices", lambda *a: calls.append(1) or len(calls) > 1)
    sol.set_muted(True)
    sol.speaker.broken.set()
    assert until(lambda: not sol.speaker.broken.is_set(), 3) and len(calls) == 2


def test_cutting_in_silences_the_rest_of_the_reply(sol):
    busy(sol)
    sol.say("This is a very long answer. " * 6)
    assert until(lambda: sol.speaker.recent)
    sol.mic.hear(spoken("Sol, what is on tomorrow", 70))
    assert until(lambda: sol._hushed, 5)
    sol.lines.clear()
    sol.say("And another thing.")
    assert until(lambda: not sol.brain.inbox.empty(), 6) and sol.brain.inbox.get() == "what is on tomorrow"
    sol.say("One more thing.")
    sol._unhush()                           # Gemini has been given the new request
    sol.say("Tomorrow is free.")
    assert re.sub(r"One more thing\.\|", "", "|".join(sol.lines)) == "Tomorrow is free."


def test_listening_recovers(sol):
    real, failed = sol.ears.transcribe, []
    sol.ears.transcribe = lambda *a, **k: (setattr(sol.ears, "transcribe", real), failed.append(1), 1 / 0)
    sol.mic.hear(spoken("Sol, open the door"))
    assert until(lambda: sol.handled == ["open the door"], 6) and failed


# --- two languages, staying quiet, and controlling herself ---
class Watch(Screen):
    def __init__(self):
        super().__init__()
        self.did = []

    def __getattr__(self, name):
        return lambda *a: self.did.append((name, *a)) if name in ("visible", "leave", "fail", "screen_off") else None


@pytest.mark.parametrize("said,want", [("सोल, मेरे मेल पढ़ो", "मेरे मेल पढ़ो"), ("हे सोल, मौसम कैसा है", "मौसम कैसा है")])
def test_answers_to_her_name_in_hindi(sol, said, want):
    sol.mic.hear(spoken(said, 30))
    assert until(lambda: sol.handled == [want], 5)


def test_name_that_the_hint_swallowed(sol):
    hear = sol.ears.transcribe
    sol.ears.transcribe = lambda audio, hint=True, language=None: \
        hear(audio).replace("Hey Saul, ", "") if hint else hear(audio)
    sol.mic.hear(spoken("Hey Saul, tell me a joke", 30))
    assert until(lambda: sol.handled == ["tell me a joke"], 5)


def test_thinking_sounds_are_no_request(sol):
    sol.awake_until = time.monotonic() + 30
    sol.mic.hear(spoken("Hmm.", 12))
    assert not until(lambda: sol.handled, 2) and sol.awake_until > time.monotonic()
    sol.mic.hear(spoken("tell me a joke", 20))
    assert until(lambda: sol.handled == ["tell me a joke"], 4)


def test_recognition_starts_before_the_pause_is_over(sol):
    begun = []
    hear = sol.ears.transcribe
    sol.ears.transcribe = lambda audio, hint=True, language=None: (begun.append(len(audio)), hear(audio))[1]
    sol.awake_until = time.monotonic() + 30
    sol.mic.hear(np.concatenate([spoken("tell me", 20), np.zeros(FRAME * 9, np.float32), spoken("a joke", 20)]))
    assert until(lambda: sol.handled == ["tell me a joke"], 5)      # going on after a short pause is one request
    assert len(begun) == 2 and begun[0] < begun[1]                  # and the last pass was the early one


def test_early_recognition_does_not_pile_up(sol):
    """A long request with pauses: only the newest sound is worth recognizing."""
    begun, hear = [], sol.ears.transcribe
    sol.ears.transcribe = lambda audio, hint=True, language=None: (begun.append(len(audio)), time.sleep(1.2), hear(audio))[2]
    sol.awake_until = time.monotonic() + 30
    parts = [x for n in range(5) for x in (spoken(f"part {n}", 14), np.zeros(FRAME * 9, np.float32))]
    sol.mic.hear(np.concatenate(parts))
    assert until(lambda: sol.handled, 12) and sol.handled == ["part 0 part 1 part 2 part 3 part 4"]
    assert len(begun) < 5


def test_uncertain_yes_never_approves(sol):
    """An unclear sound that could be a Hindi yes is asked about again. An unclear no counts."""
    busy(sol)
    sol.brain.language = "hi"
    got = ask(sol)
    assert until(lambda: sol.confirming and not sol.speaker.speaking)
    hear = sol.ears.transcribe
    other = {"Hello.": "हाँ", "Now he.": "नहीं"}
    sol.ears.transcribe = lambda audio, hint=True, language=None: \
        other.get(hear(audio), hear(audio)) if language == "hi" else hear(audio)
    time.sleep(0.5)
    sol.mic.hear(spoken("Hello.", 12))
    assert not until(lambda: got, 2)
    sol.mic.hear(spoken("Now he.", 12))
    assert until(lambda: got == [False], 4)


def test_yes_in_hindi(sol):
    busy(sol)
    got = ask(sol)
    assert until(lambda: sol.confirming and not sol.speaker.speaking)
    time.sleep(0.5)
    sol.mic.hear(spoken("हाँ, कर दो", 14))
    assert until(lambda: got == [True], 4)


def test_conversation_ends_when_the_user_rounds_off(sol):
    sol.release.set()
    sol.hud = Watch()

    def handle(text):
        sol.brain.ended = True
    sol.brain.handle = handle
    sol.submit("okay, I'll do it")
    assert until(lambda: sol.hud.states[-1:] == ["idle"], 4) and sol.awake_until == 0


def test_she_turns_off_after_her_goodbye(sol):
    sol.hud = Watch()

    def handle(text):
        sol.ctx.cancel.clear()
        sol.say("Turning myself off. Goodbye, master.")
        sol.ctx.afterwards = lambda: sol.hud.did.append(sol.speaker.speaking) or sol.quit()
    sol.brain.handle = handle
    sol.submit("turn yourself off")
    assert until(lambda: sol.hud.did == [False, ("leave", 0)], 6)
    # "Stop" during the goodbye calls it off.
    sol.hud.did.clear()
    sol.submit("turn yourself off")
    assert until(lambda: sol.speaker.speaking)
    sol.stop()
    assert not until(lambda: sol.hud.did, 1.5)


def test_settings_apply_at_once(sol):
    sol.hud = Watch()
    change = lambda **a: sol.brain.tools["settings"].run(sol.ctx, "change", **a)
    sol.speaker.kokoro = None
    change(setting="hindi_voice", value="hm_omega")
    change(setting="speed", value="1.3")
    change(setting="show_orb", value="true")
    change(setting="name", value="Friday", hindi_spelling="फ्राइडे")
    change(setting="call_me", value="Chief")
    change(setting="pause_seconds", value="1")
    assert sol.speaker.hindi == "hm_omega" and sol.speaker.speed == 1.3 and ("visible", True) in sol.hud.did
    saved = config.load()
    assert saved["voice"]["hindi"] == "hm_omega" and saved["assistant"]["wake_words"] == ["friday", "फ्राइडे", "sol", "solark"]
    assert sol.ctx.fresh_start and "chief" in sol.phrase("I'm here, {u}.").lower()
    sol.mic.hear(spoken("Friday, tell me a joke", 30))
    assert until(lambda: sol.handled == ["tell me a joke"], 5)
    for bad in ({"setting": "speed", "value": "9"}, {"setting": "voice", "value": "nobody"}, {"setting": "name", "value": "x1"}):
        with pytest.raises(ToolError):
            change(**bad)


def test_reminders_and_warnings_are_spoken(sol):
    sol.announce("call home")
    sol.warn("shut down")
    assert sol.lines[0] == "Reminder, master: call home" and "will shut down in one minute" in sol.lines[1]


@pytest.fixture
def plan(sol, monkeypatch):
    """A shutdown that is planned, and about which the user was warned."""
    sol.release.set()
    monkeypatch.setattr(myself.subprocess, "run", lambda *a, **k: type("Done", (), {"returncode": 1}))
    myself._timers.append(threading.Timer(60, lambda: None))
    myself._timers[-1].start()
    sol.warn("shut down")
    yield sol
    myself.cancel_planned()


@pytest.mark.parametrize("said", ["Cancel the shutdown.", "Sol, cancel the shutdown.", "Stop!", "Sol, cancel that.", "शटडाउन रोक दो",
                                  "Sol, stop"])
@pytest.mark.parametrize("while_speaking", [False, True])
def test_shutdown_is_called_off_after_the_warning(plan, said, while_speaking):
    if while_speaking:
        assert until(lambda: plan.speaker.recent)
        if "Stop" not in said and "stop" not in said:
            time.sleep(1.5)     # her own sentence has these words in it, so they count once it is over
    else:
        assert until(lambda: not plan.speaker.speaking)
    plan.mic.hear(spoken(said, 60))
    if "Sol, cancel the" in said:
        assert until(lambda: plan.handled, 7) and quick.match(plan.handled[0]).args == {"action": "cancel"}
    else:
        assert until(lambda: "Cancelled, master." in plan.lines, 7) and not myself.waiting()


def test_other_talk_after_the_warning_changes_nothing(plan):
    assert until(lambda: not plan.speaker.speaking)
    plan.mic.hear(spoken("I have to finish this today", 30))
    assert not until(lambda: not myself.waiting() or plan.handled, 2.5)


def goodbye(sol):
    """Ask her to turn off, up to the moment that she is saying goodbye."""
    sol.hud, done = Watch(), []

    def handle(text):
        sol.ctx.cancel.clear()
        sol.say("Shutting down the laptop now. Goodbye, master, and see you soon.")
        sol.ctx.afterwards = lambda: done.append(1)
    sol.brain.handle = handle
    sol.submit("turn off the laptop")
    assert until(lambda: sol.speaker.recent)
    return done


def test_cutting_in_on_the_goodbye_calls_it_off(sol):
    done = goodbye(sol)
    sol.brain.handle = sol.handled.append
    sol.mic.hear(spoken("Sol, wait, not yet", 60))
    assert until(lambda: sol.handled, 6) and not done and sol.ctx.afterwards is None
    assert "Okay, master. I'll leave it." in sol.lines and sol.brain.notes


def test_talk_key_during_the_goodbye_calls_it_off(sol):
    done = goodbye(sol)
    sol.talk()
    assert not until(lambda: done, 2) and sol.ctx.afterwards is None


def test_name_first_without_a_follow_up_time(sol):
    """With follow_up_seconds at 0 she still has to wait for the request after "Sol"."""
    sol.release.set()
    sol.cfg["assistant"]["follow_up_seconds"] = 0
    sol.mic.hear(spoken("Sol", 12))
    assert until(lambda: sol.lines, 4) and until(lambda: not sol.speaker.speaking, 4)
    time.sleep(0.6)
    sol.mic.hear(spoken("open the calculator", 20))
    assert until(lambda: sol.handled == ["open the calculator"], 4)
    time.sleep(app.REST)
    sol.mic.hear(spoken("I wonder what to cook", 20))
    assert not until(lambda: len(sol.handled) > 1, 2)


def test_a_pause_to_think_does_not_lose_the_rest(sol):
    quiet = np.zeros(FRAME * 28, np.float32)        # 0.9 s
    sol.mic.hear(np.concatenate([spoken("Sol, tell Rahul on Slack", 30), quiet, spoken("that I will be late", 25)]))
    assert until(lambda: not sol.brain.inbox.empty(), 6)
    assert sol.handled == ["tell Rahul on Slack"] and sol.brain.inbox.get() == "that I will be late"
    time.sleep(app.REST)
    sol.mic.hear(spoken("what are we having for dinner", 25))       # by now it is for somebody else
    assert not until(lambda: not sol.brain.inbox.empty(), 2)


def test_her_name_during_a_silent_request_keeps_her_listening(sol):
    """Told something, she decides to say nothing. Meanwhile she is called, so she must still listen after that."""
    def handle(text):
        sol.handled.append(text)
        sol.brain.ended = len(sol.handled) == 1
        while len(sol.handled) == 1 and not sol.release.is_set():
            time.sleep(0.02)
    sol.brain.handle = handle
    sol.submit("okay, my brother comes on Friday")
    assert until(lambda: sol.handled)
    time.sleep(app.REST)
    sol.mic.hear(spoken("Sol", 12))
    assert until(lambda: sol.lines, 4) and until(lambda: not sol.speaker.speaking, 4)
    sol.release.set()
    time.sleep(0.6)
    sol.mic.hear(spoken("open the calculator", 20))
    assert until(lambda: sol.handled[1:] == ["open the calculator"], 4)


def test_hiding_is_kept(sol):
    sol.hud = Watch()
    config.save("assistant", "show_orb", True)
    config.save("assistant", "captions", True)
    sol.show(False)
    saved = config.load()["assistant"]
    assert not saved["show_orb"] and not saved["captions"] and sol.hud.did == [("visible", False)]
    sol.show(True)
    assert not config.load()["assistant"]["show_orb"] and sol.hud.did[-1] == ("visible", True)


def test_headset_plugged_in_later(sol, monkeypatch):
    from solark import speech
    names, looked = ["Speakers"], []

    def look(*users):
        looked.append(users)
        names.append("Jabra Headset")
        return True
    monkeypatch.setattr(app, "rescan_devices", look)
    monkeypatch.setattr(speech, "find_device", lambda name, kind: next((n for n in names if name.lower() in n.lower()), None))
    monkeypatch.setattr(speech, "devices", lambda kind: names)
    change = sol.brain.tools["settings"].run
    assert change(sol.ctx, "change", setting="speaker", value="jabra").startswith("Saved")
    assert looked and looked[0] == (sol.mic, sol.speaker)
    with pytest.raises(ToolError, match="Connected: Speakers, Jabra Headset"):
        change(sol.ctx, "change", setting="microphone", value="Nothing like it")
    with pytest.raises(ToolError, match="single word"):
        change(sol.ctx, "change", setting="name", value="Miss Potts")

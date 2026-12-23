"""End to end without a microphone: made-up speech goes in where the microphone would.

Uses the downloaded models, so it is skipped when they are missing.
"""
import json
import os
import queue
import time

import numpy as np
import pytest

from solark import app, config
from solark.speech import FRAME, RATE, Speaker, Transcriber

pytestmark = pytest.mark.skipif(
    not (config.MODELS / "kokoro-v1.0.onnx").exists()
    or not (config.MODELS / "whisper-small" / "model.bin").exists(), reason="speech models not downloaded")


class FakeMic:
    """Delivers queued audio in real time, and silence otherwise."""
    device, level, alive = None, 0.0, True
    find = staticmethod(lambda: None)

    def __init__(self, *_):
        self.pending = queue.Queue()
        self.frames = self

    def get(self, timeout=None):
        time.sleep(FRAME / RATE)
        try:
            return self.pending.get_nowait()
        except queue.Empty:
            return np.random.default_rng().normal(0, 1e-4, FRAME).astype(np.float32)

    def drain(self): pass
    def open(self): pass
    def close(self): pass

    def hear(self, audio):
        for n in range(0, len(audio) - FRAME, FRAME):
            self.pending.put(audio[n:n + FRAME])


class Screen(app.Null):
    def __init__(self): self.states = []
    def state(self, mode, label): self.states.append(mode)


@pytest.fixture(scope="module")
def engines():
    return Speaker("am_michael", 1.0), Transcriber(os.environ.get("SOL_TEST_DEVICE", "auto"), "auto", ["sol", "solark"])


def voice(engines, text, who=None):
    samples, rate = engines[0].engine(text, who)
    n = int(len(samples) * RATE / rate)
    return np.interp(np.arange(n) * rate / RATE, np.arange(len(samples)), samples).astype(np.float32)


@pytest.fixture
def assistant(engines, monkeypatch):
    monkeypatch.setattr(app, "Speaker", SilentSpeaker)
    monkeypatch.setattr(app, "Microphone", FakeMic)
    monkeypatch.setattr(app, "Transcriber", lambda *a: engines[1])
    monkeypatch.setattr(app.Assistant, "chime", lambda *a: None)
    a = app.Assistant(json.loads(json.dumps(config.DEFAULTS)), Screen())
    a.handled = []
    a.brain.handle = lambda text: (a.ctx.cancel.clear(), a.handled.append(text))
    monkeypatch.setattr(app, "open_setup", lambda service: a.setup.append(service))
    a.setup, a.lines = [], []
    say = SilentSpeaker.say
    monkeypatch.setattr(SilentSpeaker, "say", lambda self, text: (a.lines.append(text), say(self, text))[1])
    a._boot()
    a.speaker.wait(8)
    time.sleep(0.4)
    yield a
    a.set_muted(True)


class SilentSpeaker(Speaker):
    """Takes as long as real speech would, without making a sound."""
    def _load_engine(self):
        return lambda text: (np.zeros(int(24000 * (0.3 + len(text) / 40)), np.float32), 24000)

    def _play(self, gen, samples, rate):
        end = time.monotonic() + len(samples) / rate
        while time.monotonic() < end and gen == self._generation:
            time.sleep(0.02)


def until(check, seconds=12):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.05)
    return False


def test_wake_word_follow_up_and_ignored_speech(assistant, engines):
    assistant.mic.hear(voice(engines, "I think we should have pasta for dinner tonight."))
    assert not until(lambda: assistant.handled, 6)
    assistant.mic.hear(voice(engines, "Hey Sol, open the calculator please."))
    assert until(lambda: assistant.handled)
    assert "calculator" in assistant.handled[0].lower() and "sol" not in assistant.handled[0].lower()
    assert until(lambda: assistant.awake_until > time.monotonic())
    assistant.mic.hear(voice(engines, "What is the battery level?"))   # no wake word needed now
    assert until(lambda: len(assistant.handled) == 2) and "battery" in assistant.handled[1].lower()


@pytest.mark.parametrize("reply,want", [("Yes, go ahead.", True), ("No, don't do that.", False)])
def test_spoken_approval(assistant, engines, reply, want):
    got = []
    assistant.brain.handle = lambda text: (assistant.ctx.cancel.clear(),
                                           got.append(assistant.confirm("delete the old logs")))
    assistant.submit("clean up")
    assert until(lambda: assistant.confirming) and until(lambda: not assistant.speaker.speaking)
    time.sleep(0.5)
    assistant.mic.hear(voice(engines, reply))
    assert until(lambda: got) and got == [want]


def test_interrupting_speech(assistant, engines):
    assistant.brain.handle = lambda text: (assistant.ctx.cancel.clear(), assistant.handled.append(text),
                                           assistant.say("This is a very long answer. " * 30))
    assistant.submit("tell me a story")
    assert until(lambda: assistant.speaker.speaking)
    assistant.mic.hear(voice(engines, "Sol, stop!"))
    assert until(lambda: not assistant.speaker.speaking, 6)
    assert until(assistant.ctx.cancel.is_set) and until(lambda: not assistant.busy.is_set())
    assistant.submit("tell me another")
    assert until(lambda: assistant.speaker.speaking)
    assistant.mic.hear(voice(engines, "Sol, what time is it?"))
    assert until(lambda: any("time" in h.lower() for h in assistant.handled[1:]) or
                 not assistant.brain.inbox.empty(), 15)


def test_asks_for_a_key_once_at_the_start(assistant):
    assert assistant.setup == ["gemini"] and "Gemini key" in assistant.lines[1]
    assistant._open_setup()
    assert assistant.setup == ["gemini"]


def test_answers_to_the_name_then_listens(assistant, engines):
    # The small fallback model can't always tell a lone "Sol" from "So", and then stays quiet.
    assistant.mic.hear(voice(engines, "Sol?" if engines[1].device == "cuda" else "Hey Sol."))
    assert until(lambda: assistant.lines[-1] in [assistant.phrase(a) for a in app.ACKS])
    assert until(lambda: not assistant.speaker.speaking)
    time.sleep(0.6)
    assistant.mic.hear(voice(engines, "Open the calculator."))
    assert until(lambda: assistant.handled) and "calculator" in assistant.handled[0].lower()


@pytest.mark.parametrize("pause", [0.8, 1.2, 1.6])
def test_talking_over_the_acknowledgement(assistant, engines, pause):
    """Nothing is lost when the request comes just before, or during, "I'm listening"."""
    gap = np.zeros(int(pause * RATE), np.float32)
    assistant.mic.hear(np.concatenate([voice(engines, "Hey Sol."), gap, voice(engines, "Open the calculator please.")]))
    assert until(lambda: assistant.handled)
    assert "open" in assistant.handled[0].lower() and "calculator" in assistant.handled[0].lower()
    assert len(assistant.handled) == 1


@pytest.mark.parametrize("n", range(len(app.ACKS)))
def test_own_echo_is_no_request(assistant, engines, n, monkeypatch):
    """The microphone hears the acknowledgement itself, late and with a room tail."""
    chosen = app.ACKS[n]
    monkeypatch.setattr(app.random, "choice", lambda _: chosen)
    ack = assistant.phrase(chosen)
    own = voice(engines, ack)
    n = int(0.25 * RATE)
    tail = np.exp(-np.arange(n) / (0.06 * RATE)) * np.random.default_rng(1).normal(0, 0.05, n)
    echo = (np.convolve(own, np.concatenate([[1], tail])) * 0.4).astype(np.float32)

    def play(gen, samples, rate):
        assistant.mic.hear(np.concatenate([np.zeros(int(0.15 * RATE), np.float32), echo]))
        end = time.monotonic() + len(own) / RATE
        while time.monotonic() < end and gen == assistant.speaker._generation:
            time.sleep(0.01)
    assistant.speaker._play = play
    assistant.mic.hear(voice(engines, "Hey Sol."))
    assert until(lambda: assistant.lines[-1] == ack, 8)
    time.sleep(3.5)
    assert not assistant.handled, assistant.handled
    assistant.mic.hear(voice(engines, "Open the calculator please."))
    assert until(lambda: assistant.handled, 8) and "open" in assistant.handled[0].lower()


# --- Hindi. The small fallback model is not good enough at it, so these need the GPU. ---
def hindi_only_on_gpu(engines):
    if engines[1].device != "cuda":
        pytest.skip("needs the larger model")


@pytest.mark.parametrize("who", ["hf_beta", "hm_omega"])
def test_hindi_request_and_follow_up(assistant, engines, who):
    hindi_only_on_gpu(engines)
    assistant.mic.hear(voice(engines, "सोल, मेरे नए मेल पढ़ कर सुनाओ।", who))
    assert until(lambda: assistant.handled)
    assert "मेल" in assistant.handled[0] and "सोल" not in assistant.handled[0]
    assert until(lambda: assistant.awake_until > time.monotonic())
    assistant.mic.hear(voice(engines, "What is the battery level?"))      # and straight on in English
    assert until(lambda: len(assistant.handled) == 2) and "battery" in assistant.handled[1].lower()


@pytest.mark.parametrize("reply,want", [("हाँ, कर दो।", True), ("नहीं, रहने दो।", False)])
def test_spoken_approval_in_hindi(assistant, engines, reply, want):
    hindi_only_on_gpu(engines)
    got = []
    assistant.brain.language = "hi"
    assistant.brain.handle = lambda text: (assistant.ctx.cancel.clear(), got.append(assistant.confirm("delete the old logs")))
    assistant.submit("clean up")
    assert until(lambda: assistant.confirming and not assistant.speaker.speaking)
    time.sleep(0.5)
    assistant.mic.hear(voice(engines, reply, "hf_beta"))
    assert until(lambda: got) and got == [want]


def test_hindi_talk_that_is_not_for_her_is_ignored(assistant, engines):
    hindi_only_on_gpu(engines)
    assistant.mic.hear(voice(engines, "साल में बारह महीने होते हैं।", "hm_omega"))
    assert not until(lambda: assistant.handled, 6)


def test_hindi_is_spoken_without_language_marks(engines):
    """The marks between languages used to be read aloud as "hi" and "en"."""
    hindi_only_on_gpu(engines)
    kokoro = engines[0].kokoro
    for text in ("क्रोम खोल दिया है, मास्टर।", "Chrome खोल दिया है, master."):
        assert not set("()") & set(kokoro.phonemes(text, "hf_alpha"))
    heard = engines[1].transcribe(voice(engines, "आपके पास तीन नए मेल हैं और एक मीटिंग कल सुबह है।", "hf_alpha"), hint=False)
    assert all(w in heard for w in ("आपके पास", "मेल", "मीटिंग", "कल"))


def test_a_damaged_phrase_is_made_again(engines):
    kokoro = engines[0].kokoro
    first, rate = kokoro.kept("Ready.", "am_michael", 1.0)
    (path,) = (config.DATA / "phrases").glob("*.npz")
    for broken in (b"", b"PK\x03\x04 cut off", path.read_bytes()[:200]):
        path.write_bytes(broken)
        again, _ = kokoro.kept("Ready.", "am_michael", 1.0)
        assert len(again) == len(first) and np.load(path)["rate"] == rate


LONG_HINDI = ("राहुल को एक मेल लिखो और उसे बताओ कि मैं कल सुबह की मीटिंग में नहीं आ पाऊँगा, क्योंकि मुझे डॉक्टर के पास जाना है। "
              "उससे कहो कि वो प्रेज़ेंटेशन तैयार कर ले, और शाम तक मुझे भेज दे। "
              "अगर कोई सवाल हो तो मुझे फ़ोन कर ले, मैं पाँच बजे के बाद घर पर रहूँगा।")


@pytest.mark.parametrize("who", ["hf_beta", "hm_omega"])
def test_long_hindi_request_is_heard_to_the_end(engines, who):
    hindi_only_on_gpu(engines)
    heard = engines[1].transcribe(voice(engines, LONG_HINDI, who))
    assert all(w in heard for w in ("राहुल", "मीटिंग", "शाम", "सवाल", "घर")), heard
    assert 40 < len(heard.split()) < 65, heard

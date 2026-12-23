"""Connects microphone, speech, brain and HUD."""
import collections
import ctypes
import logging
import queue
import random
import re
import threading
import time
from concurrent.futures import Future

import numpy as np
import sounddevice as sd

from . import config, quick, vault
from .brain import NO_KEY, Brain, Context
from .memory import Journal
from .phrases import ACKS, COMMON, phrase
from .speech import AUDIO, FRAME, RATE, Microphone, Segmenter, Speaker, Transcriber, VAD, rescan_devices
from .textutil import (STOP_WORDS, after_name, all_names, as_heard, begins_with_yes, could_be_call, fold, is_filler, is_hindi, is_stop,
                       maybe_name, name_among, spell, strip_wake, without_echo, words, yes_no)
from .tools import myself, system
from .tools.personal import Reminders, Store, open_setup

log = logging.getLogger("solark.app")
QUIT, RESTART = 0, 42       # exit codes that start.vbs acts on
WARNED = 75                 # seconds after the warning before a shutdown in which "stop" cancels it
REST = 2.0                  # seconds after a request in which more speech belongs to it: people pause to think
TIMES_ASKED = 3             # how often an unclear reply to a question is asked about again
# Questions to which "बंद करो" and "turn it off" mean yes. To "shall I delete it?" they mean something else.
ABOUT_OFF = re.compile(r"\b(?:shut down|turn (?:myself |yourself )?off|turn off|sign you out|stop listening|close)\b", re.I)


class Null:
    """Stands in for the HUD in text mode and tests."""
    def __getattr__(self, _):
        return lambda *a, **k: None


class Assistant:
    def __init__(self, cfg, hud=None):
        self.cfg, self.hud = cfg, hud or Null()
        self.wake_words = [w.lower() for w in cfg["assistant"]["wake_words"]]
        self.speaker = None
        self.mic = None
        self.muted = False
        self.awake_until = 0.0
        self.busy = threading.Event()
        self.requests: queue.Queue = queue.Queue()
        self._answer: queue.Queue = queue.Queue()
        self.confirming = False
        self.captions = cfg["assistant"]["captions"]
        self._ack, self._acked = "", 0.0    # the acknowledgement being said, and when it was
        self._barged = 0.0                  # when speech was last interrupted
        self._setup_opened = float("-inf")
        self._warned = float("-inf")        # when the user was told that the laptop is about to turn off
        self._question = 0                  # counts approval questions, so an answer fits only its own
        self._hearing = 0.0                 # when the speech being heard now began, or 0
        self._hushed = False                # drop the rest of a reply that the user cut off
        self.reminders = Reminders(self.announce)
        self.ctx = Context(Store("memory"), self.reminders, Journal(), self.confirm, cfg["safety"]["confirm"])
        self.ctx.host = self
        self._quiet_until = 0.0             # keeps the microphone off while the laptop goes to sleep
        self._reopen_mic = False
        self._look, self._looked = threading.Event(), threading.Event()     # for devices that were plugged in
        self._newest, self._one_early = None, threading.Lock()              # recognition that began early
        self._more_until = 0.0              # until then, speech goes on from the request that was just heard
        self.brain = Brain(cfg, self.ctx, self.say, self._on_tool, on_missing_key=self._open_setup, on_heard=self._unhush)

    # --- start ---
    def start(self):
        threading.Thread(target=self._boot, daemon=True, name="boot").start()

    def _boot(self):
        try:
            self.hud.state("starting", "Loading voice")
            v = self.cfg["voice"]
            stt = self.cfg["speech_to_text"]
            hearing: Future = Future()      # loaded at the same time as the voice, which halves the wait

            def load():
                try:
                    hearing.set_result(Transcriber(stt["device"], stt["language"], self.wake_words))
                except Exception as e:
                    hearing.set_exception(e)
            threading.Thread(target=load, daemon=True, name="load").start()
            self.speaker = Speaker(v["name"], v["speed"], v["speaker"], self._on_speech, self._on_silence, v["hindi"],
                                   v["device"])
            self.speaker.language = self.brain.language
            self.transcriber = hearing.result()
            self.mic = Microphone(stt["microphone"])
        except Exception as e:
            log.exception("Startup failed")
            self.hud.fail(f"Startup failed: {e}")
            return
        threading.Thread(target=self._listen, daemon=True, name="listener").start()
        threading.Thread(target=self._work, daemon=True, name="worker").start()
        self.reminders.start()
        self.tell("{name} online, {u}.", name=self.cfg["assistant"]["name"])
        if not vault.gemini_key() and not vault.openrouter_key():
            self._open_setup()
            self.tell(NO_KEY)
        self.hud.state("idle", "")
        threading.Thread(target=self._get_ready, daemon=True, name="ready").start()

    def _get_ready(self):
        """Work that makes later replies quicker, done while nobody is waiting."""
        self.brain.warm_up()
        self._prepare()
        try:
            system.start_apps()     # takes Windows a few seconds the first time
        except Exception as e:
            log.warning("Could not list the installed apps: %s", e)
        time.sleep(20)
        self.brain.learn_now()      # from a conversation that Sol was turned off right after

    def _prepare(self):
        """Have the sound of common phrases ready."""
        try:
            for language in ("en", "hi"):
                for text in COMMON:
                    if "{x}" not in text and "{action}" not in text:
                        self.speaker.prepare(self.phrase(text, language))
        except Exception:
            log.exception("Could not prepare the common phrases")

    def phrase(self, text, language=None, **values) -> str:
        return phrase(text, language or self.brain.language, self.cfg["assistant"]["address_user_as"], **values)

    def _open_setup(self):
        """Open the window that asks for a Gemini key, but not over and over."""
        if time.monotonic() - self._setup_opened > 120:
            self._setup_opened = time.monotonic()
            open_setup("gemini")

    # --- what Sol can do to herself, on request ---
    def show(self, on: bool):
        """Appearing lasts until the next start. Hiding is kept."""
        a = self.cfg["assistant"]
        a["show_orb"] = on
        if not on:
            self.captions = a["captions"] = False
            try:
                saved = config.load()["assistant"]
                for key in ("show_orb", "captions"):
                    if saved[key]:
                        config.save("assistant", key, False)
            except (OSError, ValueError) as e:
                log.warning("Could not save that Sol is hidden: %s", e)
        self.hud.visible(on)

    def quit(self):
        log.info("Turned off on request")
        self.hud.leave(QUIT)

    def restart(self):
        self.hud.leave(RESTART)

    def stop_listening(self):
        self.set_muted(True)

    def play_voices(self):
        from .voice import VOICES
        for voice, who in VOICES.items():
            name = who.split(",")[0]
            self.speaker.say(f"नमस्ते, मेरी आवाज़ का नाम {name} है।" if voice[0] == "h" else f"Hello, this voice is called {name}.", voice)

    def look_for_devices(self):
        """Notice what was plugged in since the start. The listener does it, because the microphone has to be closed."""
        self._looked.clear()
        self._look.set()
        self._looked.wait(5)

    def warn(self, action: str):
        self._warned = time.monotonic()
        self.chime(880, 1175)
        self.tell("The laptop will {x} in one minute, {u}. To keep it on, say cancel the shutdown.", always=True, x=action)

    def sleep(self):
        """This laptop has no classic sleep. It goes to standby when it is locked and the screen turns off."""
        self._quiet_until = time.monotonic() + 15       # an open microphone could keep it awake
        time.sleep(0.5)
        ctypes.windll.user32.LockWorkStation()
        time.sleep(1)
        self.hud.screen_off()

    def changed(self, setting: str):
        """Put a changed setting to use without a restart."""
        a, v, stt = self.cfg["assistant"], self.cfg["voice"], self.cfg["speech_to_text"]
        if setting in ("voice", "hindi_voice", "speed"):
            self.speaker.voice, self.speaker.hindi, self.speaker.speed = v["name"], v["hindi"], v["speed"]
        elif setting == "speaker":
            self.speaker.device_name = v["speaker"]
            self._look.set()        # once she is silent, or it would cut her off
        elif setting == "microphone":
            self.mic.name = stt["microphone"]
            self._reopen_mic = True
        elif setting == "heard_language":
            self.transcriber.language = stt["language"]
        elif setting == "name":
            self.wake_words = [w.lower() for w in a["wake_words"]]
            self.transcriber.teach(self.wake_words)
        elif setting in ("show_orb", "captions"):
            self.captions = a["captions"]
            self.hud.visible(a["show_orb"] or self.captions)
        elif setting == "ask_before":
            self.ctx.mode = self.cfg["safety"]["confirm"]
        if setting in ("name", "call_me", "thinking"):
            self.ctx.fresh_start = True     # these are part of what Gemini is told at the start
        if setting in ("voice", "hindi_voice", "speed", "call_me"):
            threading.Thread(target=self._prepare, daemon=True, name="ready").start()

    # --- output ---
    def tell(self, text, always=False, **values):
        """Say one of the fixed sentences, in the language of the conversation."""
        self.say(self.phrase(text, **values), always)

    def say(self, text, always=False):
        """Speak, once the user is not in the middle of a sentence. always=True is for questions and reminders."""
        while (began := self._hearing) and time.monotonic() - began < 5 and not self.ctx.cancel.is_set():
            time.sleep(0.05)
        if self._hushed and not always:
            if time.monotonic() < self.awake_until or not self.brain.inbox.empty():
                return
            self._hushed = False    # the user cut in but then said nothing
        if self.speaker:
            self.speaker.language = self.brain.language
            self.speaker.say(text)

    def _unhush(self):
        self._hushed = False

    def _on_speech(self, text):
        if self.captions:
            self.hud.caption(text)
        if not self.confirming:
            self.hud.state("speaking", "")

    def _on_silence(self):
        if self._ack:
            self._ack = ""
            self.awake_until = time.monotonic() + self._patience()
        if self.confirming or self.muted:
            return
        self.hud.state("thinking" if self.busy.is_set() and not self.ctx.cancel.is_set() else
                       "listening" if time.monotonic() < self.awake_until else "idle", "")

    def _patience(self) -> float:
        """How long to wait for the request after the name. Even with no follow-up time there has to be a moment."""
        return max(8, self.cfg["assistant"]["follow_up_seconds"])

    def _on_tool(self, label, computer):
        self.hud.state("acting", label)
        self.hud.passthrough(computer)

    def announce(self, text):
        log.info("Reminder due")
        self.chime(880, 1175)
        self.tell("Reminder, {u}: {x}", always=True, x=text)

    def chime(self, *freqs):
        def play():
            t = np.arange(int(RATE * 0.09)) / RATE
            fade = np.minimum(1, np.minimum(t, t[::-1]) / 0.01)
            tone = np.concatenate([np.sin(2 * np.pi * f * t) * fade for f in freqs]) * 0.12
            try:
                with AUDIO, sd.OutputStream(RATE, channels=1, dtype="float32",
                                            device=self.speaker.device if self.speaker else None) as out:
                    out.write(tone.astype(np.float32).reshape(-1, 1))
            except Exception as e:
                log.warning("Could not play a chime: %s", e)
        threading.Thread(target=play, daemon=True).start()

    # --- controls, called from the HUD, hotkeys and the listener ---
    def stop(self):
        """Silence speech and cancel whatever is running."""
        self.ctx.cancel.set()
        for q in (self.requests, self.brain.inbox):
            while not q.empty():
                try:
                    q.get_nowait()
                except queue.Empty:
                    break
        if self.speaker:
            self.speaker.stop()
        self.awake_until = self._more_until = 0
        if not self.busy.is_set():
            self.hud.state("idle", "")
        if time.monotonic() - self._warned < WARNED and myself.cancel_planned():
            self._warned = float("-inf")
            log.info("The planned shutdown was cancelled")
            self.tell("Cancelled, {u}.", always=True)

    def talk(self):
        """Listen now, without the wake word."""
        if self.muted:
            self.set_muted(False)
        if self.ctx.afterwards:
            self._hushed = True     # the user cut in on the goodbye
        if self.speaker:
            self.speaker.stop()
        if self.confirming:     # the question may have been cut off, and it must be heard before it is answered
            self._ack = ""
            if self.speaker:
                self.speaker.say(self._last_question)
            return
        self._wake()

    def set_muted(self, muted: bool):
        self.muted = muted   # the listener closes the microphone itself
        self.hud.state("muted" if muted else "idle", "")

    def answer(self, yes: bool):
        if self.confirming:
            self._hushed = False    # the user is following again, so they should hear how it went
            self._answer.put(yes)

    def submit(self, text: str, may_answer=True):
        """Take a command from voice or typing. may_answer=False is for speech that began before the open question."""
        text = text.strip()
        if not text:
            return
        if may_answer and self.confirming and (answer := yes_no(text, self._about_off)) is not None:
            self.answer(answer)
        elif is_stop(text):
            idle = not self.busy.is_set()
            self.stop()
            if idle and myself.waiting() and re.search(spell("cancel|कैंसिल|कैंसल"), fold(text)):
                self.requests.put("cancel the shutdown")        # there is nothing else that it could mean
        elif self.busy.is_set() and not self.ctx.cancel.is_set():
            self._heard(text)
            self.brain.inbox.put(text)
        else:
            self._heard(text)
            self.requests.put(text)

    def _heard(self, text):
        if self.captions:
            self.hud.heard(text)

    def _wake(self):
        """Answer to the name alone, then wait for the request."""
        self.awake_until = time.monotonic() + self._patience()
        self.hud.state("listening", "")
        if self.speaker:
            self.speaker.language = self.brain.language
            self._ack, self._acked = self.phrase(random.choice(ACKS)), time.monotonic()
            self._last_ack = self._ack
            self.speaker.say(self._ack)
        self.brain.warm_up()

    # --- approval ---
    def confirm(self, action: str, detail: str = "") -> bool:
        action = re.sub(r"\s+", " ", action).strip().rstrip("?.")[:200]
        self.hud.passthrough(False)
        # Asked aloud first: speech already being recognized must not become the answer.
        question = self.phrase("{u}, shall I {action}?", action=action)
        self.say(question, always=True)
        self._question += 1
        self._last_question = question
        self._asked_again = 0
        self._about_off = ABOUT_OFF.search(action) is not None
        while not self._answer.empty():
            self._answer.get_nowait()
        self.confirming = True
        self.hud.confirm(f"Shall I {action}?", detail)
        self.hud.state("confirming", "Say yes or no")
        try:
            deadline = None
            while not self.ctx.cancel.is_set():
                try:
                    return self._answer.get(timeout=0.1)
                except queue.Empty:
                    pass
                if self.speaker and self.speaker.speaking:
                    deadline = None
                    continue
                deadline = deadline or time.monotonic() + 30
                if time.monotonic() > deadline:
                    self.tell("No answer, so I'll leave it, {u}.", always=True)
                    return False
            return False
        finally:
            self.confirming = False
            self.hud.confirm("", "")
            self.hud.state("thinking", "")

    # --- worker: runs one request at a time ---
    def _work(self):
        while True:
            text = self.requests.get()
            self._hushed = False
            self.busy.set()
            self.awake_until, began = 0, time.monotonic()
            self.hud.state("thinking", "")
            try:
                self.brain.handle(text)
                self.speaker.wait(180)
            except Exception:
                log.exception("Worker failed")
            finally:
                self.busy.clear()
                self.hud.passthrough(False)
            self._finish()
            # Something said just as the last request ended is a new request.
            for late in self.brain.drain_inbox():
                self.requests.put(late)
            called = self._acked > began    # her name was said meanwhile, so a request is coming
            if self.brain.ended and not called and self.requests.empty() and not self.muted:
                self.awake_until = 0    # the user rounded off
                self.hud.state("idle", "")
            elif not self.ctx.cancel.is_set() and self.requests.empty() and not self.muted:
                self.awake_until = max(self.awake_until if called else 0,
                                       time.monotonic() + self.cfg["assistant"]["follow_up_seconds"])
                self.hud.state("listening", "")
            elif self.requests.empty():
                self.hud.state("muted" if self.muted else "idle", "")

    def _finish(self):
        """Do what had to wait until the reply was spoken, such as shutting down, unless the user cut in."""
        if not self.ctx.afterwards:
            return
        while (began := self._hearing) and time.monotonic() - began < 4:
            time.sleep(0.05)        # they are saying something; it may be "wait, don't"
        time.sleep(0.2)
        act, self.ctx.afterwards = self.ctx.afterwards, None
        if act is None or self.ctx.cancel.is_set():
            return
        if self._hushed or not self.brain.inbox.empty() or not self.requests.empty():
            log.info("The user cut in, so it was not done")
            self.brain.notes.append("The user cut in while you were saying goodbye, so you did NOT do it.")
            self.tell("Okay, {u}. I'll leave it.", always=True)
            return
        try:
            act()
        except Exception:
            log.exception("Could not do what was planned for after the reply")

    # --- listener: owns the microphone ---
    def _listen(self):
        """Keep listening whatever happens, since nobody is there to restart it."""
        while True:
            try:
                self._listen_loop()
            except Exception:
                log.exception("Listening failed; starting it again")
                self._hearing = 0.0
                self.mic.close()
                time.sleep(1)

    def _transcribe(self, audio, hint=True, language=None) -> str:
        self.transcriber.expect = self.brain.language
        extra = {"language": language} if language else {}
        try:
            return self.transcriber.transcribe(audio, hint, **extra)
        except Exception:
            # The graphics driver can reset, for example after sleep. Loading again falls back to the CPU.
            log.exception("Speech recognition failed; loading it again")
            stt = self.cfg["speech_to_text"]
            self.transcriber = Transcriber(stt["device"], stt["language"], self.wake_words)
            return self.transcriber.transcribe(audio, hint, **extra)

    def _listen_loop(self):
        seg = Segmenter(VAD(), silence=self.cfg["speech_to_text"]["pause_seconds"], on_pause=self._begin_early)
        echo_vad = VAD()
        window = collections.deque(maxlen=int(2.5 * RATE / FRAME))
        voiced = collections.deque(maxlen=window.maxlen)
        next_check, skip = 0.0, 0
        early = False           # an answer may have begun around the end of our question
        after_ack = False       # the acknowledgement has just ended, and a request may be starting
        was_speaking = False    # False, "reply", "ack", or "barged" once the user has cut in
        silent_mic, mic_lost = 0, False
        while True:
            if (self.speaker.broken.is_set() or self._look.is_set()) and not self.speaker.speaking:
                self.mic.close()              # the speakers may have been unplugged or switched
                self._look.clear()
                if rescan_devices(self.mic, self.speaker):
                    self.speaker.broken.clear()
                    self._looked.set()
                else:
                    self._look.set()
                    time.sleep(0.1)
                continue
            if self._reopen_mic:
                self._reopen_mic = False
                self.mic.close()
                self.mic.find()
            seg.silence = self.cfg["speech_to_text"]["pause_seconds"]
            if self.muted or time.monotonic() < self._quiet_until:
                self._hearing = 0.0
                self.mic.close()
                seg.reset()
                time.sleep(0.1)
                continue
            if not self.mic.alive:
                try:
                    self.mic.drain()
                    self.mic.open()
                    if mic_lost:
                        mic_lost = False
                        log.info("Microphone is back")
                        self.hud.state("idle", "")
                except Exception as e:
                    if not mic_lost:
                        mic_lost = True
                        log.warning("Microphone unavailable: %s", e)
                        self.hud.state("error", "No microphone")
                        self.tell("I can't find a microphone, {u}.", always=True)
                    self.mic.close()
                    time.sleep(3)
                    rescan_devices(self.mic, self.speaker)
                    continue
            try:
                frame = self.mic.frames.get(timeout=1)
                silent_mic = 0
            except queue.Empty:
                silent_mic += 1
                if silent_mic >= 3:   # some drivers go quiet after sleep without reporting it
                    silent_mic = 0
                    log.warning("The microphone stopped sending sound; reopening it")
                    self.mic.close()
                continue
            now = time.monotonic()
            self.hud.level(max(self.mic.level, self.speaker.level))

            acking = bool(self._ack)
            if was_speaking == "barged":
                if not self.speaker.speaking:
                    was_speaking = False    # the rest of our sentence is gone; keep hearing the user
            elif acking and not was_speaking and self.speaker.recent and seg.voiced > 1:
                self.speaker.stop()             # the user began just before the acknowledgement did
                was_speaking = "barged"
            elif self.speaker.speaking and not (acking and not self.speaker.recent):
                self._hearing = 0.0
                # The microphone hears our own voice here, so only a wake word or "stop" counts.
                if not was_speaking:
                    was_speaking = "ack" if acking else "reply"
                    window.clear(), voiced.clear(), echo_vad.reset()
                    if acking:
                        window.extend(seg.frames or seg.pre)   # the user may have just begun
                    next_check = now + 0.8
                window.append(frame)
                voiced.append(echo_vad(frame) > 0.5)
                if not acking and now >= next_check and sum(voiced) > 8:
                    recent = self.speaker.recent
                    kind = self.interruption(np.concatenate(window), recent)
                    cost = time.monotonic() - now
                    next_check = time.monotonic() + max(0.6, 2 * cost)
                    if kind == "stop":
                        self.stop()
                    elif kind == "wake" and not self.confirming:
                        self._hushed = True         # before she stops, or a shutdown could go ahead
                        self.speaker.stop()
                        self._barged = now
                        self.awake_until = now + self.cfg["assistant"]["follow_up_seconds"]
                        self.hud.state("listening", "")
                        self._replay(seg, window)   # so the command isn't lost
                        was_speaking, skip = "barged", 0
                continue
            elif was_speaking:
                talking = sum(list(voiced)[-8:]) >= 4
                if was_speaking == "ack" and talking:
                    self._replay(seg, window)       # the user started before the acknowledgement ended
                else:
                    after_ack = was_speaking == "ack" and not self.confirming
                    early = self.confirming and not (talking and self._early_answer(np.concatenate(window)))
                    seg.reset()
                    skip = 0.3 * RATE / FRAME       # let the room echo fade
                was_speaking = False
            if early or after_ack:
                window.append(frame)
                voiced.append(echo_vad(frame) > 0.5)
            if skip > 0:
                skip -= 1
                if early and skip <= 0:
                    early = sum(list(voiced)[-18:]) >= 4
                if after_ack and skip <= 0:
                    after_ack = False
                    if any(list(voiced)[-4:]):
                        self._replay(seg, window)   # the user started as the acknowledgement ended
                    else:
                        seg.pre = list(window)[-4:]
                continue
            was_active = seg.active
            audio = seg.feed(frame)
            self._hearing = (self._hearing or now) if seg.active else 0.0
            if early and (audio is not None or not self.confirming):
                early = False                       # it was recorded whole
            elif early and not seg.frames:
                early = False
                self._early_answer(np.concatenate(window))
            if audio is not None:
                self._utterance(audio, self._attending(now) or was_active and self._was_awake, seg.ahead)
            elif seg.active and not was_active:
                self._was_awake = self._attending(now)
                if acking and not self.confirming:
                    self.speaker.stop()             # the request is already coming, so don't talk over it
            elif not seg.active and self.awake_until and now > self.awake_until and not self.busy.is_set():
                self.awake_until = 0
                self.hud.state("idle", "")

    _was_awake = False
    _last_ack = ""
    _last_question = ""
    _asked_again = 0
    _about_off = False

    def _attending(self, now: float) -> bool:
        """Whether speech is meant for Sol without her name. Right after a request it is probably the rest of it."""
        return now < self.awake_until or now < self._more_until

    def _replay(self, seg, window):
        seg.reset()
        for frame in list(window):
            if (audio := seg.feed(frame)) is not None:
                self._utterance(audio, True)
        self._was_awake = True

    def _early_answer(self, audio) -> bool:
        """An answer that began before our question ended. A no counts; a yes mixed with our own voice doesn't."""
        own = as_heard(self.speaker.last or self._last_question, self.wake_words)
        new = [w for w in words(self._transcribe(audio, hint=False)) if w not in own]
        answer = yes_no(" ".join(new[-3:]), self._about_off)
        if answer is False:
            self.answer(False)
        elif answer:
            self._ask_again()
        return answer is not None

    def _ask_again(self):
        if self._asked_again < TIMES_ASKED:
            self._asked_again += 1
            # A single short word is easily misheard, so ask for a few. This must not itself contain a yes or a no,
            # which the microphone would hear.
            self.tell("Sorry, I missed that, {u}. Please answer in a few words.", always=True)

    def interruption(self, audio, own_words: str) -> str | None:
        """Whether the user cut in, given that the microphone may also be hearing our own voice."""
        own = as_heard(own_words, self.wake_words)

        def new_words(hint):
            return set(words(self._transcribe(audio, hint))) - own
        heard = new_words(hint=False)
        if heard & STOP_WORDS:
            return "stop"
        if maybe_name(heard, self.wake_words) and new_words(hint=True) & set(all_names(self.wake_words)):
            return "wake"
        return None

    def _begin_early(self, audio):
        """Start recognizing at the first short pause. If that was the end, the text is ready that much sooner."""
        if self.transcriber.device != "cuda":
            return None         # too slow to do anything twice
        result = self._newest = Future()

        def work():
            with self._one_early:
                if result is not self._newest:
                    return      # the user went on talking, so nobody waits for this one
                try:
                    result.set_result(self._understand(audio))
                except Exception as e:
                    result.set_exception(e)
        threading.Thread(target=work, daemon=True, name="early").start()
        return result

    def _understand(self, audio) -> tuple[str, str | None]:
        """What was said, and unless Sol was being listened to anyway, a second opinion on whether it was for her."""
        text = self._transcribe(audio)
        if self.confirming or self._attending(time.monotonic()):
            return text, None
        return text, self._second_opinion(audio, text)

    def _second_opinion(self, audio, text: str) -> str:
        """The same sound, heard without being told to expect the name."""
        if strip_wake(text, self.wake_words) == "":
            return self.wake_words[0] if name_among(self.transcriber.guesses(audio), self.wake_words) else ""
        return self._transcribe(audio, hint=False)

    def _utterance(self, audio, awake: bool, ahead: Future | None = None):
        question = self._question if self.confirming else None   # what was open while this was being said
        try:
            text, plain = ahead.result(10) if ahead else self._understand(audio)
        except Exception:
            log.exception("The early recognition failed")
            text, plain = self._understand(audio)
        if time.monotonic() - self._acked < 8:
            text = without_echo(text, self._last_ack)
        if not awake and not self.confirming:
            plain = plain if plain is not None else self._second_opinion(audio, text)
            if strip_wake(text, self.wake_words) is None:
                # The hint now and then swallows the name instead of helping: "Hey Saul, what time is it".
                if len(words(plain)) > 1 and strip_wake(plain, self.wake_words) is not None:
                    text = plain
            elif not could_be_call(plain, self.wake_words):
                return
        if question is not None and yes_no(text, self._about_off) is None or self.busy.is_set() and not is_stop(text):
            text = self._other_language(audio, text, question is not None)
        if text:
            self.route(text, awake, question)

    def _other_language(self, audio, text: str, asked: bool) -> str:
        """A lone "रुको" can be taken for English. Only a no or a stop is accepted this way, never a yes."""
        if len(audio) > 2.5 * RATE or self.transcriber.language != "auto" or \
                not asked and self.transcriber.device != "cuda":
            return text
        other = self._transcribe(audio, hint=False, language="en" if is_hindi(text) else "hi")
        return other if is_stop(other) or asked and yes_no(other) is False else text

    def route(self, text: str, awake: bool, question: int | None = None):
        """Decide what to do with something that was heard. Unaddressed speech is dropped unlogged."""
        command = strip_wake(text, self.wake_words)
        if self.confirming and question == self._question:
            answer = yes_no(command or text, self._about_off)
            if not answer and is_stop(command or text):
                self.stop()
            elif answer is not None:
                self.answer(answer)
            elif begins_with_yes(command or text):
                self._ask_again()
            return
        if command is None and self.busy.is_set() and is_stop(text):
            self.stop()    # works without the name, even while nothing is being said
            return
        if command is None and time.monotonic() - self._warned < WARNED:
            # She has just said what to say to keep the laptop on, so that works without the name too.
            plan = None if is_stop(text) else quick.match(text)
            if is_stop(text) or plan and plan.args == {"action": "cancel"}:
                self.stop()
                return
        if command is None:
            if not awake or is_filler(text):
                return
            command = text
            if time.monotonic() - self._barged < 15:   # the recording can start with our own voice
                command = after_name(command, self.wake_words)
        self._barged = 0.0
        if not command:
            self._wake()
        else:
            self.awake_until = 0
            self.submit(command, may_answer=False)
            if not is_stop(command):
                self._more_until = time.monotonic() + REST

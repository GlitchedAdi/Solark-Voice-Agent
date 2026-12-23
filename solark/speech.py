"""Local speech: voice detection, speech-to-text and text-to-speech. No audio leaves the PC."""
import logging
import queue
import threading
import time
from pathlib import Path

import numpy as np
import onnxruntime
import sounddevice as sd

from . import add_cuda_dlls
from .config import MODELS
from .textutil import HINDI_NAMES, clean, for_speech, is_hindi

log = logging.getLogger("solark.speech")
RATE = 16000
FRAME = 512  # 32 ms, the size Silero VAD expects
PAUSE = 7    # frames of quiet, about 0.2 s, after which speech may be over
LONG = 10    # seconds of speech above which it is recognized in pieces
LIKE_HINDI = ("hi", "ur", "mr", "ne", "sa", "pa", "gu", "bn")     # what spoken Hindi gets taken for
# Held while a sound plays, because looking for audio devices again would cut it off.
AUDIO = threading.RLock()


def rescan_devices(*users) -> bool:
    """Notice audio devices that were plugged in or removed. Close the microphone first."""
    if not AUDIO.acquire(blocking=False):
        return False
    try:
        try:
            sd._terminate()
        except sd.PortAudioError:
            pass    # it was never started again after an earlier failure
        sd._initialize()
        for user in users:
            user.find()
        return True
    finally:
        AUDIO.release()


def devices(kind: str) -> list[str]:
    """The names of the connected microphones ("input") or speakers ("output")."""
    return list(dict.fromkeys(d["name"] for d in sd.query_devices() if d[f"max_{kind}_channels"] > 0))


def find_device(name: str, kind: str) -> int | None:
    if not name:
        return None
    channels = f"max_{kind}_channels"
    for i, dev in enumerate(sd.query_devices()):
        if name.lower() in dev["name"].lower() and dev[channels] > 0:
            return i
    log.warning("No %s device matches %r; using the Windows default", kind, name)
    return None


class VAD:
    """Streaming Silero VAD, using the model bundled with faster-whisper."""

    def __init__(self):
        import faster_whisper
        path = Path(faster_whisper.__file__).parent / "assets" / "silero_vad_v6.onnx"
        opts = onnxruntime.SessionOptions()
        opts.intra_op_num_threads = opts.inter_op_num_threads = 1
        self.session = onnxruntime.InferenceSession(str(path), opts, providers=["CPUExecutionProvider"])
        self.reset()

    def reset(self):
        self.h = np.zeros((1, 1, 128), np.float32)
        self.c = np.zeros((1, 1, 128), np.float32)
        self.context = np.zeros(64, np.float32)

    def __call__(self, frame: np.ndarray) -> float:
        x = np.concatenate([self.context, frame])[None, :]
        out, self.h, self.c = self.session.run(None, {"input": x, "h": self.h, "c": self.c})
        self.context = frame[-64:]
        return float(np.asarray(out).reshape(-1)[0])


class Segmenter:
    """Groups microphone frames into utterances."""

    def __init__(self, vad, start=0.5, end=0.35, silence=0.75, min_speech=0.2, max_len=30.0, on_pause=None):
        self.vad, self.start, self.end = vad, start, end
        self.silence = silence
        # Called with the sound so far at the first short pause, and its answer is kept in self.ahead. If the
        # speech turns out to be over, the work done meanwhile is already finished.
        self.on_pause = on_pause
        self.min_frames = int(min_speech * RATE / FRAME)
        self.max_frames = int(max_len * RATE / FRAME)
        self.reset()

    @property
    def silence(self) -> float:
        return self.silence_frames * FRAME / RATE

    @silence.setter
    def silence(self, seconds: float):
        self.silence_frames = int(seconds * RATE / FRAME)

    def reset(self):
        self.vad.reset()
        self.pre, self.frames = [], []
        self.voiced = self.quiet = 0
        self._guess = self.ahead = None

    @property
    def active(self) -> bool:
        return bool(self.frames) and self.voiced >= self.min_frames

    def feed(self, frame: np.ndarray) -> np.ndarray | None:
        p = self.vad(frame)
        if not self.frames:
            self.pre = (self.pre + [frame])[-10:]  # keep 0.3 s so the first sound isn't clipped
            if p >= self.start:
                self.frames, self.voiced, self.quiet = list(self.pre), 1, 0
            return None
        self.frames.append(frame)
        if p >= self.end:
            self.voiced += 1
            self.quiet = 0
            self._guess = None
        else:
            self.quiet += 1
            if self.quiet == PAUSE and self.on_pause and self.voiced >= self.min_frames:
                self._guess = self.on_pause(np.concatenate(self.frames))
        if self.quiet < self.silence_frames and len(self.frames) < self.max_frames:
            return None
        audio = np.concatenate(self.frames) if self.voiced >= self.min_frames else None
        self.ahead, self._guess = self._guess, None
        self.pre, self.frames = [], []
        self.voiced = self.quiet = 0
        return audio


def pieces(audio: np.ndarray) -> list[np.ndarray]:
    """Cut long speech where it is quietest. The recognizer writes only so much at a time, and for Hindi that is
    not many words, so the rest of a long request would be missing."""
    if len(audio) <= LONG * RATE:
        return [audio]
    count, step, reach = int(np.ceil(len(audio) / RATE / 8)), RATE // 50, 2 * RATE
    cuts = [0]
    for n in range(1, count):
        start = len(audio) * n // count - reach
        near = audio[start:start + 2 * reach]
        loud = np.square(near[:len(near) // step * step]).reshape(-1, step).mean(1)
        cuts.append(start + (int(np.argmin(np.convolve(loud, np.ones(15), "valid"))) + 7) * step)
    return [audio[a:b] for a, b in zip(cuts, [*cuts[1:], len(audio)])]


class Microphone:
    def __init__(self, name: str = ""):
        self.frames: queue.Queue = queue.Queue(maxsize=600)
        self.level = 0.0
        self.name = name
        self.stream = None
        self.find()

    def find(self):
        self.device = find_device(self.name, "input")

    def _callback(self, data, _frames, _time, _status):
        frame = data[:, 0].copy()
        self.level = float(np.sqrt(np.mean(frame ** 2)))
        try:
            self.frames.put_nowait(frame)
        except queue.Full:
            pass

    def open(self):
        self.close()
        self.stream = sd.InputStream(RATE, FRAME, self.device, 1, "float32", callback=self._callback)
        self.stream.start()

    @property
    def alive(self) -> bool:
        return self.stream is not None and self.stream.active

    def drain(self):
        while not self.frames.empty():
            try:
                self.frames.get_nowait()
            except queue.Empty:
                break

    def close(self):
        if self.stream:
            stream, self.stream = self.stream, None
            stream.close(ignore_errors=True)


class Transcriber:
    # Phrases Whisper tends to invent on noise.
    GHOSTS = {"you", "thank you", "thanks for watching", "thank you for watching", "bye", "",
              "like share subscribe", "please subscribe to my channel", "झाल", "झाल झाल", "खीक है", "देखने के लिए धन्यवाद"}

    def __init__(self, device="auto", language="auto", names=()):
        self.language = language or "auto"
        self.teach(names)
        self.lock = threading.Lock()
        self.model = None
        # Best first. The small model covers a GPU whose memory is mostly in use.
        options = [("large-v3-turbo", "cuda", "int8_float16"), ("small", "cuda", "int8_float16"),
                   ("small", "cpu", "int8")]
        if device != "auto":
            options = [o for o in options if o[1] == device]
        for option in options:
            try:
                self._load(*option)
                return
            except Exception as e:
                self.model = None
                log.warning("Speech recognition can't use %s on %s: %s", *option[:2], e)
        raise RuntimeError("no speech recognition model could be loaded")

    def teach(self, names):
        """Tell the recognizer the name. Never put a command here: it could be "heard" in silence."""
        self.prompts = {}
        if names:
            hindi = next((n for n in names if is_hindi(n)), None) or HINDI_NAMES.get(names[0], (None,))[0]
            name = next((n for n in names if not is_hindi(n)), names[0]).capitalize()
            self.prompts = {"en": f"{name} is listening. Hey {name}. {name}?",
                            "hi": f"{hindi or name} सुन रही है। "
                                  f"हे {hindi or name}। {hindi or name}?"}

    def _load(self, name, device, compute):
        if device == "cuda":
            add_cuda_dlls()
        from faster_whisper import WhisperModel
        local = MODELS / f"whisper-{name}"
        self.model = WhisperModel(str(local) if local.exists() else name, device=device,
                                  compute_type=compute, cpu_threads=6,
                                  download_root=str(MODELS))
        self.device = device
        encode, last = self.model.encode, []

        def encode_once(features):
            """Hearing the same sound again with other settings then costs almost nothing."""
            if not (last and np.array_equal(last[0], features)):
                last[:] = features, encode(features)
            return last[1]
        self.model.encode = encode_once
        self.transcribe(np.zeros(RATE, np.float32))  # fails here if the GPU libraries are bad
        log.info("Speech recognition: %s on %s", name, device)

    expect = "en"       # the language of the conversation, for sounds too short to tell

    def _which(self, audio) -> str:
        """English or Hindi. Any other answer from the recognizer is one of these two misheard."""
        if self.language != "auto":
            return self.language
        from faster_whisper.audio import pad_or_trim
        features = self.model.feature_extractor(audio)
        # Exactly the piece that transcribe() starts with, so it isn't worked out a second time.
        heard = self.model.model.detect_language(self.model.encode(pad_or_trim(features[:, :features.shape[-1] - 1])))
        chance = {token[2:-2]: p for token, p in heard[0]}
        hindi, english = sum(chance.get(x, 0) for x in LIKE_HINDI), chance.get("en", 0)
        if max(hindi, english) < 0.4:
            return self.expect
        return "hi" if hindi > english else "en"

    def guesses(self, audio) -> list[tuple[str, float]]:
        """The likeliest readings of a very short sound when the name is expected, with how likely each is."""
        from faster_whisper.audio import pad_or_trim
        from faster_whisper.tokenizer import Tokenizer
        with self.lock:
            m = self.model
            features = m.feature_extractor(audio)
            tokenizer = Tokenizer(m.hf_tokenizer, m.model.is_multilingual, task="transcribe", language="en")
            expected = tokenizer.encode(" " + self.prompts["en"]) if self.prompts else []
            found = m.model.generate(m.encode(pad_or_trim(features[:, :features.shape[-1] - 1])),
                                     [m.get_prompt(tokenizer, expected, without_timestamps=True)], beam_size=8,
                                     num_hypotheses=8, return_scores=True, max_length=16 + len(expected),
                                     length_penalty=0)[0]
        return [(tokenizer.decode(ids).strip(), score) for ids, score in zip(found.sequences_ids, found.scores)]

    def transcribe(self, audio: np.ndarray, hint=True, language: str | None = None) -> str:
        """hint=False leaves out the name, which otherwise makes similar sounds come out as the name."""
        with self.lock:
            cut, parts = pieces(audio), []
            language = language or self._which(cut[0])
            for piece in cut:
                # A piece goes on from the one before, so that is what the recognizer is told instead of the name.
                before = " ".join(" ".join(parts).split()[-8:]) or (self.prompts.get(language) if hint else None)
                segments, _ = self.model.transcribe(
                    piece, language=language, beam_size=1, without_timestamps=True, temperature=0.0,
                    max_new_tokens=min(320, 60 + 40 * len(piece) // RATE),      # only about half is used
                    condition_on_previous_text=False, initial_prompt=before)
                parts += [s.text.strip() for s in segments
                          if not (s.no_speech_prob > 0.6 and s.avg_logprob < -0.8)]
        text = " ".join(parts).strip()
        return "" if clean(text) in self.GHOSTS else text


class Speaker:
    """Speaks queued sentences. One thread makes audio while the other plays it."""

    def __init__(self, voice="hf_alpha", speed=1.1, device="", on_text=None, on_idle=None, hindi="hf_alpha",
                 run_on="auto"):
        self.voice, self.hindi, self.speed = voice, hindi, speed
        self.language = "en"              # of the conversation, so that one voice carries on through a reply
        self.device_name = device         # the loudspeaker
        self.run_on = run_on              # the processor that makes the voice
        self.find()
        self.broken = threading.Event()   # set when sound could not be played
        self.ready: dict = {}             # phrases prepared in advance
        self.on_text = on_text or (lambda text: None)
        self.on_idle = on_idle or (lambda: None)
        self.level = 0.0
        self.recent = ""         # what is being said, used to ignore our own echo
        self.last = ""           # the same, but kept until something else is said
        self._text: queue.Queue = queue.Queue()
        self._audio: queue.Queue = queue.Queue(maxsize=4)
        self._generation = 0
        self._pending = 0
        self._lock = threading.Lock()
        self._idle = threading.Event()
        self._idle.set()
        self.engine = self._load_engine()
        threading.Thread(target=self._synth_loop, daemon=True, name="tts").start()
        threading.Thread(target=self._play_loop, daemon=True, name="playback").start()

    def find(self):
        self.device = find_device(self.device_name, "output")

    def voice_for(self, text: str) -> str:
        return self.hindi if self.language == "hi" or is_hindi(text) else self.voice

    def prepare(self, *phrases: str):
        """Make the sound for common phrases now, so they can be said at once."""
        for text in phrases:
            voice, speed = self.voice_for(text), self.speed
            if (voice, speed, text) not in self.ready:
                self.ready[voice, speed, text] = self.kokoro.kept(text, voice, speed) if self.kokoro \
                    else self.engine(text)

    kokoro = None

    def _load_engine(self):
        try:
            from .voice import KokoroVoice
            kokoro = KokoroVoice(self.run_on)
            for name in (self.voice, self.hindi):
                if name not in kokoro.known:
                    raise ValueError(f"unknown voice {name!r}")
            self.kokoro = kokoro
            return lambda text, voice=None: kokoro(text, voice or self.voice_for(text), self.speed)
        except Exception as e:
            log.warning("Neural voice unavailable (%s); using the Windows voice", e)
            return self._sapi

    @staticmethod
    def _sapi(text, voice=None):
        import pythoncom
        import win32com.client
        pythoncom.CoInitialize()
        stream = win32com.client.Dispatch("SAPI.SpMemoryStream")
        stream.Format.Type = 22  # 22 kHz, 16-bit, mono
        voice = win32com.client.Dispatch("SAPI.SpVoice")
        voice.AudioOutputStream = stream
        voice.Speak(text)
        return np.frombuffer(bytes(stream.GetData()), np.int16).astype(np.float32) / 32768, 22050

    @property
    def speaking(self) -> bool:
        return not self._idle.is_set()

    def say(self, text: str, voice: str | None = None):
        text = for_speech(text)
        if not any(ch.isalnum() for ch in text):
            return
        with self._lock:
            self._pending += 1
            self._idle.clear()
            self._text.put((self._generation, text, voice))

    def stop(self):
        """Go silent now and drop everything queued."""
        with self._lock:
            self._generation += 1

    def wait(self, timeout=None) -> bool:
        return self._idle.wait(timeout)

    def _done(self):
        with self._lock:
            self._pending -= 1
            idle = self._pending == 0
            if idle:
                self.recent, self.level = "", 0.0
                self._idle.set()
        if idle:
            self.on_idle()

    def _synth_loop(self):
        while True:
            gen, text, voice = self._text.get()
            audio = None
            if gen == self._generation:
                try:
                    audio = self.engine(text, voice) if voice else \
                        self.ready.get((self.voice_for(text), self.speed, text)) or self.engine(text)
                except Exception:
                    log.exception("Could not synthesize speech")
            self._audio.put((gen, text, audio))

    def _play_loop(self):
        while True:
            gen, text, audio = self._audio.get()
            try:
                if audio is not None and gen == self._generation:
                    self.last = self.recent = (self.recent + " " + text)[-400:]
                    self.on_text(text)
                    self._play(gen, *audio)
            except Exception:
                log.exception("Could not play audio")
                self.broken.set()
                time.sleep(0.2)
            finally:
                self._done()

    def _play(self, gen, samples, rate):
        samples = np.asarray(samples, np.float32)
        step = rate // 25
        with AUDIO, sd.OutputStream(rate, step, self.device, 1, "float32") as out:
            for i in range(0, len(samples), step):
                if gen != self._generation:
                    out.abort()
                    return
                chunk = samples[i:i + step]
                self.level = float(np.sqrt(np.mean(chunk ** 2)))
                out.write(np.ascontiguousarray(chunk).reshape(-1, 1))

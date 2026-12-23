"""Sol's voices: Kokoro on this PC, for English, Hindi and sentences that mix the two."""
import hashlib
import logging
import subprocess
import threading

import numpy as np
import onnxruntime
from kokoro_onnx import Kokoro
from phonemizer.backend import EspeakBackend

from . import add_cuda_dlls, config
from .textutil import is_hindi

log = logging.getLogger("solark.voice")
# What each voice is called when talking about it. The first four speak Hindi and English, the rest only English.
VOICES = {"hf_alpha": "Alpha, a Hindi woman", "hf_beta": "Beta, a Hindi woman",
          "hm_omega": "Omega, a Hindi man", "hm_psi": "Psi, a Hindi man",
          "bf_emma": "Emma, a British woman", "bf_isabella": "Isabella, a British woman",
          "bm_george": "George, a British man", "bm_fable": "Fable, a British man",
          "af_heart": "Heart, an American woman", "am_michael": "Michael, an American man"}
HINDI = [v for v in VOICES if v[0] == "h"]
THREADS = 6     # measured on a processor with eight cores: more are no faster
MEMORY = 2300   # MB on the graphics card: about 950 for speech recognition, and up to 1300 for the voice
CUDA = ("CUDAExecutionProvider", {"cudnn_conv_algo_search": "HEURISTIC",       # the usual search is redone for every length
                                  "arena_extend_strategy": "kSameAsRequested"})


def room_on_card() -> bool:
    """Whether the graphics card has room for the voice as well as for speech recognition, which matters more."""
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"], timeout=5,
                             capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW).stdout
        return int(out.split()[0]) >= MEMORY
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        return False


class KokoroVoice:
    def __init__(self, device="auto"):
        """device is "cuda", "cpu", or "auto" for the graphics card if it can be used. The card is about three times
        as fast."""
        self._espeak: dict[str, EspeakBackend] = {}
        self._one_at_a_time = threading.Lock()      # phrases are prepared while replies are spoken
        self.device = "cpu"
        if CUDA[0] in onnxruntime.get_available_providers() and (device == "cuda" or device == "auto" and room_on_card()):
            try:
                self._load("cuda")
                for text in ("Ready when you are.", "मैं तैयार हूँ।"):      # the first run is slow, or fails
                    self.kokoro.create(self.phonemes(text, "hf_alpha"), "hf_alpha", is_phonemes=True)
            except Exception as e:
                log.warning("The voice can't use the graphics card: %s", e)
                self._load("cpu")
        else:
            self._load("cpu")
        self.known = set(self.kokoro.get_voices())
        log.info("Voice: Kokoro on %s", self.device)

    def _load(self, device: str):
        opts = onnxruntime.SessionOptions()
        opts.intra_op_num_threads = THREADS
        opts.log_severity_level = 3
        providers = ["CPUExecutionProvider"]
        if device == "cuda":
            add_cuda_dlls()
            onnxruntime.set_default_logger_severity(3)      # it warns about something harmless every time
            providers.insert(0, CUDA)
        session = onnxruntime.InferenceSession(str(config.MODELS / "kokoro-v1.0.onnx"), opts, providers=providers)
        if device == "cuda" and session.get_providers()[0] != CUDA[0]:
            raise RuntimeError("its libraries could not be loaded")
        self.kokoro = Kokoro.from_session(session, str(config.MODELS / "voices-v1.0.bin"))
        self.device = device

    def phonemes(self, text: str, voice: str) -> str:
        """How to pronounce the text. English words inside Hindi are pronounced as English."""
        lang = "hi" if is_hindi(text) else "en-gb" if voice[0] == "b" else "en-us"
        with self._one_at_a_time:
            return self._phonemes(text, lang)

    def _phonemes(self, text: str, lang: str) -> str:
        if lang not in self._espeak:
            quiet = logging.getLogger("solark.phonemes")
            quiet.setLevel(logging.ERROR)
            # Without remove-flags the marks between languages, "(en)" and "(hi)", are read aloud.
            self._espeak[lang] = EspeakBackend(lang, preserve_punctuation=True, with_stress=True,
                                               language_switch="remove-flags", logger=quiet)
        text = text.replace("\u0964", ".").replace("\u0965", ".")       # the Hindi full stop
        out = self._espeak[lang].phonemize([text])
        return "".join(c for c in (out[0] if out else "") if c in self.kokoro.tokenizer.vocab).strip()

    def __call__(self, text: str, voice: str, speed: float) -> tuple[np.ndarray, int]:
        sounds = self.phonemes(text, voice)
        try:
            return self.kokoro.create(sounds, voice, speed, is_phonemes=True)
        except Exception as e:
            if self.device == "cpu":
                raise
            log.warning("The graphics card failed, so the voice moves to the processor: %s", e)    # its memory is full
            self._load("cpu")
            return self.kokoro.create(sounds, voice, speed, is_phonemes=True)

    def kept(self, text: str, voice: str, speed: float) -> tuple[np.ndarray, int]:
        """The same, remembered on disk. Only for Sol's own fixed phrases, never for replies."""
        folder = config.DATA / "phrases"
        name = hashlib.sha1(f"1|{voice}|{speed}|{text}".encode()).hexdigest()[:20]
        path = folder / f"{name}.npz"
        try:
            with np.load(path) as saved:
                return saved["sound"].astype(np.float32) / 32767, int(saved["rate"])
        except Exception:       # not made yet, or the PC lost power while it was being written
            sound, rate = self(text, voice, speed)
        folder.mkdir(exist_ok=True)
        new = folder / f"{name}.new.npz"
        np.savez(new, sound=(np.clip(sound, -1, 1) * 32767).astype(np.int16), rate=rate)
        new.replace(path)
        return sound, rate

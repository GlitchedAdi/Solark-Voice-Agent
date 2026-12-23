"""Small text helpers for English and Hindi: wake words, yes/no answers, and text for speech."""
import re
import unicodedata

# Python's \w leaves out Hindi vowel signs, so "\w+" would cut नहीं into pieces.
LETTER = r"\w\u0900-\u0963\u0966-\u097f"
WORD = re.compile(rf"[{LETTER}'\u2019]+")
END = rf"(?![{LETTER}'])"      # the end of a whole word; \b is wrong after a vowel sign

# How speech recognition may write a short name. Accepted only after "hey" or on its own.
SOUNDS_LIKE = {"sol": ("saul", "sal", "soul", "sole", "sall", "soll", "saal", "साल", "सौल", "सूल")}
# The same name in Hindi letters. As good as the name itself.
HINDI_NAMES = {"sol": ("सोल", "सॉल", "सोल्"), "solark": ("सोलार्क", "सोलर्क", "सोलारक")}
# What the name turns into when the recognizer hasn't been told to expect it. Measured with six voices.
UNHINTED = {"sol": ("zol", "sul", "saw", "song", "solar", "sound", "psalm", "solle", "sohle", "sile", "hesol")}
GREETINGS = {"hey", "hi", "hello", "ok", "okay", "yo", "हे", "है", "हेय", "हाय", "हेलो", "हैलो", "ओके", "अरे", "सुनो", "ए"}

# A yes can delete things for good, so the whole reply has to be one: "Yeah, hang on a second" is not.
AGREE = ("yes|yeah|yep|yup|confirm|confirmed|affirmative|proceed|correct|sure thing|sure|okay|ok|alright|all right|"
         "absolutely|definitely|do it|do that|please do|go ahead|go for it|of course|that's fine|sounds good|i'm sure|"
         "haan ji|ji haan|haan|ji|theek hai|thik hai|bilkul|zaroor|kar do|kar dijiye|"
         "जी हां|हां जी|हां|हा|जी|ठीक है|बिलकुल|बिल्कुल|जरूर|पक्का|सही है|कर दो|कर दीजिए|कर दीजिये|कर दे|करो|कीजिए|"
         "हटा दो|हटा दीजिए|भेज दो|भेज दीजिए|मिटा दो|डिलीट कर दो|डिलीट कर दीजिए|आगे बढ़ो|"
         "यस|येस|ओके|श्योर|कन्फर्म|डू इट|गो अहेड")
AFTER_YES = ("(?:and )?(?:delete|remove|erase|trash|move|send|post|run|overwrite|close|do|restart|shut down|turn off)|"
             "(?:turn|switch) (?:it|that|yourself) off|shut (?:it|that|yourself) down|you (?:can|may)|i am sure|"
             "कर लो|कर सकती हो|कर सकती हैं|कर सकते हैं|कर सकते हो|भेजो|हटाओ|मिटाओ|डिलीट करो|"
             "please|thanks|thank you|then|boss|sol|solark|it|that|this|them|those|these|all|of|to|the|go|laptop|"
             "computer|pc|master|मास्टर|messages?|e?mails?|files?|folders?|"
             "प्लीज|सोल|इसे|उसे|इन्हें|उन्हें|इनको|उनको|इसको|उसको|ये|यह|वो|वह|सब|सारे|सारी|को|अभी|"
             "मेल|ईमेल|मैसेज|मेसेज|फाइल|फाइलें|फोल्डर|लैपटॉप|कंप्यूटर|पीसी")
# Turning something off is what these mean only when that was the question. Otherwise they can mean "stop this".
OFF = re.compile(r"(?:(?:yes|yeah|yep|ok|okay|sure|please|haan|हां|हा|जी|ठीक है|ओके|प्लीज|इसे|उसे|laptop|लैपटॉप) )*"
                 r"(?:(?:बंद|ऑफ|शटडाउन|band|off) (?:करो|कर दो|कर दीजिए|कर दीजिये|कर दे|कीजिए|कर लो|karo|kar do)|"
                 r"(?:turn|switch) (?:it|the laptop|laptop|yourself) off|shut (?:it|the laptop|laptop|yourself) down|shut down|turn off)")
# A reply that ends in one of these has only begun.
UNFINISHED = {"the", "to", "of", "and", "को", "वो", "ये", "यह", "वह", "इसे", "उसे", "इन्हें", "उन्हें", "इनको", "उनको", "इसको",
              "उसको"}
OPENING = "(?:(?:um|uh|oh|ah|well|please|sol|solark|i said|प्लीज|सोल) )*"
APPROVAL = re.compile(rf"{OPENING}(?:{AGREE})(?: (?:{AGREE}|{AFTER_YES}))*")
BEGINS_WITH_YES = re.compile(rf"{OPENING}(?:{AGREE}){END}")
NO = {"no", "nope", "nah", "don't", "dont", "not", "stop", "cancel", "never", "abort", "wait", "negative", "nahi",
      "nahin", "undo", "hold", "but", "only", "except", "can't", "cannot", "won't", "wouldn't", "isn't", "shouldn't",
      "doesn't", "didn't", "mat", "ruko", "rehne", "chhodo", "नहीं", "नही", "नई", "मत", "नो", "रुको", "रुक", "रुकिए",
      "रुकिये", "रहने", "छोड़ो", "छोड़", "छोड़िए", "कैंसिल", "कैंसल", "स्टॉप", "लेकिन", "मगर", "सिर्फ", "केवल", "ना", "न"}
# "Do it, won't you": polite in Hindi, but too close to a no to delete anything on.
TAG = re.compile(r" (?:ना|न|na)$")
STOP = {"stop", "cancel", "quiet", "shut up", "enough", "be quiet", "stop it", "stop talking",
        "never mind", "nevermind", "abort", "hold on", "stop that", "cancel that",
        "ruko", "ruk jao", "bas", "bas karo", "chup", "chup raho", "chup ho jao", "rehne do", "band karo",
        "रुको", "रुक जाओ", "रुकिए", "रुक जाइए", "बस", "बस करो", "चुप", "चुप रहो", "चुप हो जाओ", "चुप करो", "रहने दो",
        "छोड़ो", "छोड़ दो", "बंद करो", "रोको", "रोक दो", "बस कर", "चुप कर", "स्टॉप", "स्टॉप करो", "कैंसिल", "कैंसिल करो",
        "कैंसिल कर दो", "कैंसल", "कैंसल करो", "कैंसल कर दो", "कांसल", "कांसल करो", "कांसल कर दो"}
# Said around a stop word without changing it: "please stop", "अरे रुको यार".
AROUND_STOP = {"please", "okay", "ok", "now", "just", "no", "oh", "hey", "अरे", "यार", "अब", "अभी", "प्लीज", "नहीं", "ओके", "जरा"}
# Heard over our own voice, these silence it.
STOP_WORDS = {"stop", "cancel", "quiet", "abort", "रुको", "रुक", "चुप", "स्टॉप", "कैंसिल", "कैंसल"}
# Sounds people make while thinking. Not requests.
FILLERS = {"hmm", "hm", "mm", "mmm", "mhm", "mm hmm", "uh", "um", "uh huh", "ah", "oh", "er", "huh",
           "हम्म", "हम", "हूं", "उम", "उम्म", "अम", "आह", "ओह", "अच्छा", "ohh", "hmmm"}


def spell(text: str) -> str:
    """Make the different ways of typing the same Hindi word equal."""
    # NFC writes the dotted letters as a letter and a dot, however they were typed.
    text = unicodedata.normalize("NFC", text.replace("\u2019", "'")).replace("\u0901", "\u0902")    # ँ and ं
    return re.sub("[\u093c\u200b-\u200d\ufeff]", "", text)      # the dot, and invisible marks


def fold(text: str) -> str:
    return spell(text.lower())


def clean(text: str) -> str:
    """Words only, folded, with single spaces."""
    text = re.sub(rf"[^{LETTER}']+", " ", fold(text))
    # The recognizer sometimes hears an extra vowel at the end of these.
    return " ".join(re.sub(rf"(?<![{LETTER}])(दो|करो|खोलो|रखो|बोलो)[एऐ]{END}", r"\1", text).split())


def words(text: str) -> list[str]:
    return WORD.findall(fold(text))


# The lists above are written the usual way; what is heard is folded, so these have to be too.
SOUNDS_LIKE, HINDI_NAMES, UNHINTED = ({k: tuple(map(fold, v)) for k, v in d.items()}
                                      for d in (SOUNDS_LIKE, HINDI_NAMES, UNHINTED))
GREETINGS, NO, STOP, STOP_WORDS, FILLERS, UNFINISHED, AROUND_STOP = ({fold(w) for w in group}
                                            for group in (GREETINGS, NO, STOP, STOP_WORDS, FILLERS, UNFINISHED,
                                                          AROUND_STOP))
APPROVAL, BEGINS_WITH_YES, OFF = (re.compile(spell(p.pattern)) for p in (APPROVAL, BEGINS_WITH_YES, OFF))


def is_hindi(text: str) -> bool:
    return re.search("[\u0900-\u097f]", text) is not None


def language_of(text: str) -> str:
    return "hi" if is_hindi(text) else "en"


def all_names(wake_words: list[str]) -> list[str]:
    """The wake words in both alphabets."""
    return [n for w in wake_words for n in (fold(w), *HINDI_NAMES.get(w, ()))]


# "Is it Friday?", "Did you meet Sol?": about the name, not to it.
MENTIONED = re.compile(r"(?:\b(?:on|this|next|last|by|till|until|before|after|every|since|for|with|to|of|from|about|and|or|"
                       r"met|meet|see|seen|saw|know|like|called|is|who|the|a)[^a-z]+[a-z]+|\b[a-z]+day)\W*$", re.I)


def _strip(text: str, wake_words: list[str]) -> str | None:
    names = "|".join(re.escape(w) for w in sorted(all_names(wake_words), key=len, reverse=True))
    alike = "|".join(a for w in wake_words for a in SOUNDS_LIKE.get(w, ())) or "(?!)"
    # "साल" is also the word for year, so more may only follow it after a pause: "अरे साल भर हो गया" is no call.
    year = "(?![^,!?।]*[^\\W\\d_])" if "sol" in wake_words else ""
    gap = rf"[^{LETTER}]"
    greeting = rf"(?:{'|'.join(sorted(GREETINGS, key=len, reverse=True))}){gap}+"
    m = re.match(rf"{gap}*(?:(?:{greeting})?(?:{names}){END}|{greeting}(?:(?!साल)(?:{alike}){END}|साल{END}{year})|(?:{alike}){gap}*$){gap}*",
                 text, re.I)
    if m:
        return text[m.end():].strip()
    # "What time is it, Sol?" The recognizer leaves the comma out in Hindi, and now and then in a question.
    loose = is_hindi(text) or re.search(r"\?\W*$", text) and not MENTIONED.search(text)
    before = f"{gap}+" if loose else r"\s*,\s*"
    m = re.match(rf"(.*[{LETTER}]){before}(?:{names}){gap}*$", text, re.I | re.S)
    return m[1].strip() if m else None


def strip_wake(text: str, wake_words: list[str]) -> str | None:
    """Return the command after a leading wake word, "" for the name alone, or None."""
    rest = _strip(fold(text), wake_words)
    if not rest:
        return rest
    # Give back the words as they were heard, not in their folded form.
    heard, left = list(WORD.finditer(text)), len(words(rest))
    if words(rest) == [fold(m[0]) for m in heard[-left:]]:
        return text[heard[-left].start():].strip()
    return text[:heard[left - 1].end()].strip()


def after_name(text: str, wake_words: list[str]) -> str:
    """What follows the last mention of the name, or all of it when there is none."""
    names, heard = set(all_names(wake_words)), list(WORD.finditer(text))
    last = max((n for n, m in enumerate(heard) if fold(m[0]) in names), default=-1)
    if last < 0:
        return text
    return text[heard[last + 1].start():] if last + 1 < len(heard) else ""


def near_names(wake_words: list[str]) -> set[str]:
    return {*all_names(wake_words), *(a for w in wake_words for a in SOUNDS_LIKE.get(w, ()) + UNHINTED.get(w, ()))}


# The same word in both alphabets and in the forms it is heard in.
SAME = [{fold(w) for w in group.split()} for group in ("stop स्टॉप stopped", "cancel कैंसिल कैंसल कांसल cancelled canceled",
                                                       "quiet", "abort", "रुको रुक रुकिए", "चुप", "yes यस येस",
                                                       "no नो", "okay ok ओके", "हां हा", "नहीं नही")]


def as_heard(own: str, wake_words: list[str]) -> set[str]:
    """The words of our own speech, with every way in which the microphone may bring them back."""
    said = set(words(own))
    for group in SAME:
        if said & group:
            said |= group
    if said & {*all_names(wake_words), *(a for w in wake_words for a in SOUNDS_LIKE.get(w, ()))}:
        said |= near_names(wake_words) | {"so", fold("सो")}
    return said


def could_be_call(plain: str, wake_words: list[str]) -> bool:
    """Second opinion on a wake word, from text recognized without the hint that the name is likely.

    With the hint, "Salt" or a cough can come out as "Sol". Without it they don't.
    """
    heard = clean(plain).split()
    if len(heard) > 1 and heard[0] in GREETINGS:
        heard = heard[1:]
    last = {*all_names(wake_words), *(a for w in wake_words for a in SOUNDS_LIKE.get(w, ()))}
    return bool(heard) and (heard[0] in near_names(wake_words) or heard[-1] in last or
                            len(heard) > 1 and heard[0] in ("so", "सो") and "sol" in wake_words)


CLEAR = 2.5     # how much likelier than any other word the name must be


def name_among(guesses: list[tuple[str, float]], wake_words: list[str]) -> bool:
    """Whether a single word was the name, given the recognizer's best readings of it and how likely each is.

    Told to expect the name, the recognizer also writes it for "salt" or "so", but then only just. Measured with ten
    voices in rooms and noise that this was not adjusted to, 2.5 finds five calls in six. Of the words that sound
    nearly the same ("so", "cell") three in ten pass, and of other words none.
    """
    name = [score for text, score in guesses if strip_wake(text, wake_words) == ""]
    other = [score for text, score in guesses if strip_wake(text, wake_words) != ""]
    return bool(name) and max(name) - max(other, default=-99) >= CLEAR


# Part of the name, or the name with something of the next word: Zal, Zolf, Solve, Saal.
ROUGHLY = {"sol": re.compile(r"(?:p?s|z)(?:[ao]|aa|au|ou)l\w*")}


def maybe_name(heard: set[str], wake_words: list[str]) -> bool:
    """Whether one of these words may be the name, heard while we were speaking ourselves."""
    return bool(heard & (near_names(wake_words) | {"so", fold("सो")})) or \
        any(ROUGHLY[w].fullmatch(h) for w in wake_words if w in ROUGHLY for h in heard)


def without_echo(text: str, own: str) -> str:
    """Drop our own words from the start of something the microphone heard."""
    ours, heard = words(own), list(WORD.finditer(text))
    if ours and [fold(m[0]) for m in heard[:len(ours)]] == ours:
        return text[heard[len(ours)].start():] if len(heard) > len(ours) else ""
    return text


def is_stop(text: str) -> bool:
    said = " ".join(w for w in clean(text).split() if w not in AROUND_STOP).removeprefix(fold("एक मिनट "))
    twice = re.fullmatch(r"(.+?)(?: \1)+", said)        # "रुको रुको"
    return clean(text) in STOP or (twice[1] if twice else said) in STOP


def is_filler(text: str) -> bool:
    return clean(text) in FILLERS


def yes_no(text: str, off=False) -> bool | None:
    """What a reply means, or None when it isn't clearly an answer. A question is never one.

    off=True when the question was whether to turn something off.
    """
    said = clean(text)
    if off and "?" not in text and OFF.fullmatch(said):
        return True
    if TAG.search(said) and APPROVAL.fullmatch(TAG.sub("", said)):
        return None
    if set(said.split()) & NO or is_stop(text):
        return False
    if "?" in text or not APPROVAL.fullmatch(said):
        return None
    every = said.split()
    begun = every[-1] in UNFINISHED or re.search(r"(?:\.\.|\u2026|,)\s*$", text)         # "Okay, the..."
    laughing = every.count("हा") > 1
    calling = len(every) == 2 and every[0] in GREETINGS and every[1] in all_names(["sol", "solark"])     # "Okay Sol"
    return None if begun or laughing or calling else True


def begins_with_yes(text: str) -> bool:
    """Whether an unclear reply was probably meant for us, so it is worth asking again."""
    return BEGINS_WITH_YES.match(clean(text)) is not None


def for_speech(text: str) -> str:
    """Remove markdown and other things that sound bad when read aloud."""
    text = re.sub(r"```.*?(```|$)", " ", text, flags=re.S)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://(?:www\.)?([^/\s)]+)\S*", r"\1", text)
    text = re.sub(r"^\s*(#+|[-*\u2022]|\d+\.)\s+", "", text, flags=re.M)
    text = re.sub(r"[*_`#|]+", "", text)
    text = re.sub("[\U0001F000-\U0001FAFF\u2600-\u27BF]", "", text)
    return re.sub(r"\s+", " ", text).strip()


class SentenceSplitter:
    """Turns streamed text into sentences so speech can start before the reply ends."""
    END = re.compile(r"(?:(?<=[.!?\u0964])[\"')\]]*\s+|\n+)(?=\S)")     # the very last sentence is left to flush()
    ABBREVIATION = re.compile(r"\b(?:mr|mrs|ms|dr|vs|etc|e\.g|i\.e|st|no)\.$", re.I)
    COMMA = re.compile(r"(?<=[,;:\u2014])\s+")

    def __init__(self):
        self.buffer = ""
        self.started = False

    def feed(self, text: str) -> list[str]:
        self.buffer += text
        out, start = [], 0
        for m in self.END.finditer(self.buffer):
            piece = self.buffer[start:m.end()].strip()
            if "\n" not in m.group() and (len(piece) < 12 or self.ABBREVIATION.search(piece)):
                continue
            start = m.end()
            if piece:
                out.append(piece)
        self.buffer = self.buffer[start:]
        if not self.started and not out:
            # The first few words of a long sentence can be said while the rest is still being made.
            for m in self.COMMA.finditer(self.buffer):
                if m.start() >= 18 and len(self.buffer) - m.end() >= 25:
                    out, self.buffer = [self.buffer[:m.start()].strip()], self.buffer[m.end():]
                    break
        self.started = self.started or bool(out)
        return out

    def flush(self) -> list[str]:
        rest, self.buffer = self.buffer.strip(), ""
        return [rest] if rest else []

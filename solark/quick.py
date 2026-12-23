"""Everyday commands that are done at once, without asking Gemini.

A command is only taken when all of it is understood. Anything else goes to Gemini, so a mistake here
costs nothing but the time Gemini needs.
"""
import re
from dataclasses import dataclass, field
from datetime import datetime

from .textutil import clean, fold, spell

# Politeness and other words that don't change what is asked.
EXTRA = re.compile(spell(
    r"\b(?:can you|could you|would you|will you|you can|you may|please|kindly|for me|for now|right now|just|now|okay|ok|"
    r"hey|sol|solark|master|boss|then|i want you to|i need you to|go ahead and|zara)\b|"
    r"(?<!\S)(?:प्लीज|कृपया|जरा|अभी|अब|तो|सोल|मास्टर|एक बार|मेरे लिए|फिलहाल|ओके|यार)(?!\S)|"
    r"^(?:(?:ठीक है|अच्छा|हां|जी|yes|yeah|alright|all right) )+(?=\S+ \S)"))
# "खोल दो ना" is "do open it", but "ना खोलो" and "मत खोलो" are "don't".
TAG = re.compile(r" (?:ना|na)$")
DONT = re.compile(spell(r"\b(?:don't|dont|do not|not|never|na|mat|nahi|nahin)\b|(?<!\S)(?:ना|न|मत|नहीं|नही)(?!\S)"))
# "Can you speak Hindi?" is a question about her, not an order.
ABLE = re.compile(spell(r"(?:can|could|do|are|will|would) you\b|क्या (?:आप|तुम|तू)|(?:आप|तुम)(?: को)? .* (?:सकती|सकते|आती)"))
LAPTOP = r"(?:the |my |this )?(?:laptop|computer|pc|system|machine|windows)"
LAPTOP_HI = spell(r"(?:मेरा |मेरे |इस |ये |यह )?(?:ल[ैे]प्?ट[ॉाोौ]?प|कंप्यूटर|कम्प्यूटर|पीसी|सिस्टम|laptop|computer|pc|system)")
SELF = r"(?:yourself|your self|you)"
GIVE = spell(r"(?:कर (?:दो|दे|दीजिए|दीजिये|लो)|करो|करें|कीजिए|कर|kar do|karo|kar)")
OPEN_HI = spell(r"(?:खोलो|(?:open|ओपन|start|स्टार्ट) (?:करो|कर दो|कर दीजिए|कीजिए)|खोल (?:दो|दे|दीजिए|दीजिये)|खोलिए|खोलना|चालू (?:करो|कर दो)|"
               r"kholo|khol do|open karo|open kar do)")
SPOKEN = {fold(k): v for k, v in {
    "vs code": "visual studio code", "vscode": "visual studio code", "vlc": "vlc media player", "zoom": "zoom workplace",
    "opera": "opera browser", "explorer": "file explorer", "epic games": "epic games launcher",
    "वीएस कोड": "visual studio code", "जूम": "zoom workplace", "ओपेरा": "opera browser", "टीम्स": "teams", "क्रॉम": "chrome",
    "क्रोम": "chrome", "गूगल क्रोम": "chrome", "क्रम": "chrome", "क्रूम": "chrome", "कैलकुलेटर": "calculator",
    "कैलकुलेटर ऐप": "calculator", "केलकुलेटर": "calculator", "नोटपैड": "notepad", "सेटिंग्स": "settings", "सेटिंग": "settings",
    "स्पॉटिफाई": "spotify", "स्पोटिफाई": "spotify", "व्हाट्सएप": "whatsapp", "वॉट्सऐप": "whatsapp", "व्हाट्सऐप": "whatsapp",
    "यूट्यूब": "youtube", "यूटयूब": "youtube", "जीमेल": "gmail", "गूगल": "google", "फाइल एक्सप्लोरर": "file explorer",
    "टर्मिनल": "terminal", "कैमरा": "camera", "एज": "edge", "स्लैक": "slack", "डिस्कॉर्ड": "discord", "वर्ड": "word",
    "एक्सेल": "excel", "पेंट": "paint", "टास्क मैनेजर": "task manager", "इंस्टाग्राम": "instagram"}.items()}
# "Chrome" is enough for Google Chrome. "The browser" or "my drive" could be anything, so Gemini works those out.
MAKERS = ("google", "microsoft", "mozilla", "windows", "visual studio")
VAGUE = {"tools", "tool", "app", "documentation", "help", "backup", "website"}
SITES = {"youtube": "https://www.youtube.com", "gmail": "https://mail.google.com", "google": "https://www.google.com",
         "instagram": "https://www.instagram.com", "github": "https://github.com", "chatgpt": "https://chatgpt.com",
         "linkedin": "https://www.linkedin.com", "facebook": "https://www.facebook.com", "netflix": "https://www.netflix.com"}
NUMBERS = {fold(k): v for k, v in {
    "zero": 0, "ten": 10, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
    "ninety": 90, "hundred": 100, "a hundred": 100, "one hundred": 100, "half": 50, "full": 100, "maximum": 100, "max": 100,
    "दस": 10, "बीस": 20, "तीस": 30, "चालीस": 40, "पचास": 50, "साठ": 60, "सत्तर": 70, "अस्सी": 80, "नब्बे": 90, "सौ": 100,
    "फुल": 100, "आधा": 50, "आधी": 50}.items()}
NUMBER = rf"(\d{{1,3}}|{'|'.join(sorted(NUMBERS, key=len, reverse=True))})"
PERCENT = spell(r"(?: ?(?:percent|%|प्रतिशत|परसेंट|पर्सेंट))?")
SOUND = spell(r"(?:the |your |my )?(?:volume|sound|आवाज|वॉल्यूम|वल्यूम|साउंड)")
LIGHT = spell(r"(?:the |my )?(?:screen )?(?:brightness|ब्राइटनेस|चमक)")
SONG = spell(r"(?:the |this |next |previous )?(?:music|song|songs|video|track|playback|गाना|गाने|म्यूजिक|वीडियो|it)")


@dataclass
class Quick:
    tool: str                       # which tool does it, or "" for one that only answers
    args: dict = field(default_factory=dict)
    reply: str = ""                 # what to say afterwards, from phrases.py. "" says nothing
    values: dict = field(default_factory=dict)


# Closing words. They are remembered but need no answer.
CLOSERS = [re.compile(spell(p)) for p in (
    r"(?:oh |ah |alright |all right |great |nice |cool |fine |yes |yeah |no |sure |perfect )*"
    r"(?:got it|i got it|understood|i understand|i see|noted|makes sense|sounds good|fair enough|alright|all right|great|nice|"
    r"cool|fine|perfect|good|very good|awesome|amazing|well done|good job|no problem|no worries|never mind then|"
    r"thanks?(?: you)?(?: (?:so|very) much| a lot)?|that is all|that's all|that will be all|that'll be all|that's it|"
    r"nothing(?: else)?|no thanks|goodbye|bye(?: bye)?|good night|see you(?: later)?|talk to you later|go to sleep)"
    r"(?: thanks| thank you| bye| that is all| that's all| that's it)*",
    r"(?:yes |yeah |no |sure |fine |alright )*(?:i will|i'll|i am going to|i'm going to|i can|i have|i've) "
    r"(?:do|handle|take care of|manage|look at|look into|check|see|try|think about|finish|fix|sort|done|did|handled|finished) ?"
    r"(?:it|that|this|them|out|to it|of it|of that|it myself|that myself|it later|that later|about it)?(?: out)?"
    r"(?: later| myself| tomorrow| today| tonight| soon| already| on my own)*",
    # "Let me see it" would be a request to show it.
    r"(?:yes |yeah |no |sure |fine |alright )*let me (?:see|think|try|(?:do|handle|finish|fix|sort|think about) (?:it|that|this))(?: myself| later)?",
    r"(?:हां |अच्छा |जी |चलो |बहुत )*(?:ठीक है|ठीक|समझ गया|समझ गई|समझ आ गया|अच्छा|बढ़िया|सही है|शाबाश|धन्यवाद|शुक्रिया|थैंक यू|थैंक्स|"
    r"बस इतना ही|कोई बात नहीं|कुछ नहीं|बाय|अलविदा|शुभ रात्रि|गुड नाइट)(?: है| धन्यवाद| शुक्रिया)?",
    r"(?:हां |अच्छा |ठीक है |जी |चलो )*(?:मैं |मै |हम )?(?:ये |यह |वो |वह |इसे |उसे |खुद |बाद में |कल |आज )*"
    r"(?:कर|देख|संभाल|सोच|बता|निपटा) (?:लूंगा|लूंगी|लेंगे|दूंगा|दूंगी|लेता हूं|लेती हूं|लिया|लिया है|चुका हूं|चुकी हूं)",
    r"(?:theek hai|thik hai|accha|achha|shukriya|dhanyavaad|samajh gaya|samajh gayi)(?: (?:main |mai )?(?:kar|dekh) (?:lunga|lungi))?",
    r"(?:main |mai )?(?:khud )?(?:kar|dekh) (?:lunga|lungi)",
)]


# These round off, but after an offer they are a go-ahead.
AGREES = re.compile(spell(
    r"(?:(?:oh|ah|yes|yeah|sure|okay|ok|alright|all right|great|nice|cool|fine|perfect|good|very good|awesome|amazing|sounds good|"
    r"makes sense|fair enough|no problem|हां|जी|चलो|बहुत|ठीक है|ठीक|सही है|अच्छा|बढ़िया|ओके|कोई बात नहीं|theek hai|thik hai|accha|"
    r"achha)(?: |$))+(?:है ?)?(?:thanks|thank you|then|sol|master|धन्यवाद|शुक्रिया|थैंक यू|थैंक्स)?"))


def agrees(text: str) -> bool:
    """Whether closing words could also mean "yes, do that"."""
    return AGREES.fullmatch(clean(text)) is not None


def closes(text: str) -> bool:
    """Whether the user is only rounding off, such as "okay, I'll do it"."""
    if "?" in text:
        return False
    said = clean(text)
    plain = " ".join(EXTRA.sub(" ", said).split())
    return said in ("okay", "ok", fold("ओके")) or bool(plain) and any(p.fullmatch(plain) for p in CLOSERS)


ASKING = {fold(w) for w in (
    "what when who whose whom where why how which want need please remind tell show can could will would should "
    "क्या कब कौन किस किसने किसका किसकी कहां क्यों कैसे कैसा कैसी कितना कितने कितनी कौनसा बताओ बताइए चाहिए चाहता चाहती").split()}
TOLD = re.compile(spell(
    r"(?:(?:oh|and|also|so|by the way|okay|ok|well) )*(?:i|i'm|i've|i'll|i'd|my|we|we're|we'll|our|he|he's|she|she's|they|they're|it|it's|"
    r"the|that|that's|this|there|today|tomorrow|yesterday)\b.*|"
    r".* (?:है|हूं|हैं|था|थी|थे|हुआ|गया|गयी|गई|गए|[^ ]+(?:(?:ू|ऊ)ं(?:गा|गी)|(?:े|ए)(?:गा|गी|ंगे|ंगी)))"))


def tells(text: str) -> bool:
    """Whether this sounds like information, not a request. She may well stay silent after it."""
    said = clean(text)
    return "?" not in text and not set(said.split()) & ASKING and TOLD.fullmatch(said) is not None


def _number(word: str) -> int:
    return min(100, NUMBERS[word] if word in NUMBERS else int(word))


def _app(name: str) -> Quick | None:
    from .tools.system import start_apps
    name = SPOKEN.get(name, name)
    if name in SITES and not any(a.lower() == name for a in start_apps()):
        return Quick("open", {"target": SITES[name]}, "Opening {x}, {u}.", {"x": name.capitalize()})
    # The whole name, or that and its maker. Anything less certain goes to Gemini.
    found = [a for a in start_apps() if a.lower() == name] or \
        [a for a in start_apps() if name not in VAGUE and a.lower() in [f"{maker} {name}" for maker in MAKERS]]
    return Quick("open", {"target": found[0]}, "Opening {x}, {u}.", {"x": found[0]}) if len(found) == 1 else None


def _power(action):
    return lambda m: Quick("power", {"action": action})


def _sol(action):
    return lambda m: Quick("sol", {"action": action})


def _language(value, reply):
    return lambda m: Quick("settings", {"action": "change", "setting": "reply_language", "value": value}, reply)


def _time(m):
    now = datetime.now()
    return Quick("", reply="It's {x}, {u}.", values={"x": now.strftime("%I:%M %p").lstrip("0"), "hi_x": _hindi_time(now)})


def _hindi_time(now) -> str:
    hour, minute = now.hour % 12 or 12, now.minute
    if not minute:
        return "एक बजा है" if hour == 1 else f"{hour} बजे हैं"
    return f"{hour} बजकर {minute} मिनट {'हुआ है' if minute == 1 else 'हुए हैं'}"


def _date(m):
    now = datetime.now()
    months = "जनवरी फ़रवरी मार्च अप्रैल मई जून जुलाई अगस्त सितंबर अक्टूबर नवंबर दिसंबर".split()
    days = "सोमवार मंगलवार बुधवार गुरुवार शुक्रवार शनिवार रविवार".split()
    return Quick("", reply="It's {x}, {u}.", values={
        "x": f"{now:%A}, {now.day} {now:%B}", "hi_x": f"आज {days[now.weekday()]}, {now.day} {months[now.month - 1]} है"})


def _battery(m):
    import psutil
    b = psutil.sensors_battery()
    if b is None:
        return None
    return Quick("", reply="Battery at {x} percent and charging, {u}." if b.power_plugged else
                 "Battery at {x} percent, {u}.", values={"x": round(b.percent)})


def _level(tool, reply, sign=0):
    def make(m):
        if sign:
            number = next((g for g in m.groups() if g), None)
            return Quick(tool, {"change": sign * (_number(number) if number else 10)}, reply)
        return Quick(tool, {"level": _number(m[1])}, reply)
    return make


VOL, BRIGHT = "Volume {x} percent, {u}.", "Brightness {x} percent, {u}."
# "Reply in Hindi" alone may be about a message that was just read out.
TALK = r"(?:always )?(?:(?:speak|talk)(?: to me| with me)?|(?:reply|answer|respond) (?:to me|only))(?: only)?"
ANSWER = r"always (?:reply|answer|respond)(?: to me)?(?: only)?"
ALWAYS = r"(?: from (?:now )?on| always)?"       # "now" may be gone already, see EXTRA
UP = r"(?:increase|raise|turn up|louder|up)"
RULES = [(re.compile(spell(p)), make) for p, make in (
    # herself
    (rf"(?:turn|switch|shut|power) {SELF} (?:off|down)|(?:turn|switch|shut) (?:off|down) {SELF}|(?:quit|exit) {SELF}|"
     rf"(?:close|kill) {SELF}|go offline|(?:खुद को|अपने आप को|अपने को) (?:बंद|ऑफ) {GIVE}|(?:(?:आप|तुम|तू|खुद) )?(?:बंद|ऑफ) हो (?:जाओ|जाइए|जा)|"
     r"khud ko band karo|band ho jao", _sol("quit")),
    (rf"(?:restart|reboot) {SELF}|(?:खुद को|अपने आप को) (?:रीस्टार्ट|restart) {GIVE}", _sol("restart")),
    (rf"(?:show|reveal) {SELF}|appear|come (?:on|onto|to) (?:the )?screen|show me {SELF}|show up|show the orb|"
     r"(?:सामने|स्क्रीन पर) (?:आओ|आ जाओ|आइए)|दिखो|दिखाई दो|खुद को दिखाओ|samne aao", _sol("show")),
    (rf"hide|hide {SELF}|disappear|go away from (?:the )?screen|go invisible|hide the orb|"
     r"(?:छुप|छिप|गायब हो) (?:जाओ|जाइए)|खुद को छुपा(?:ओ| लो)|chup jao screen se", _sol("hide")),
    (r"(?:stop|quit) listening(?: to me)?|(?:turn|switch) off (?:the |your )?(?:mic|microphone)|mute (?:the |your )?(?:mic|microphone)|"
     rf"सुनना बंद {GIVE}|(?:माइक|mic|माइक्रोफोन)(?: को)? (?:बंद|ऑफ|म्यूट) {GIVE}", _sol("stop_listening")),
    (rf"{TALK} in hindi(?: only)?{ALWAYS}|{ANSWER} in hindi{ALWAYS}|speak hindi{ALWAYS}|"
     r"(?:हिंदी|हिन्दी) (?:में|मे) (?:बात करो|बात कीजिए|बोलो|बोलिए|जवाब दो)|hindi (?:me|mein) (?:baat karo|bolo)",
     _language("hi", "Speaking Hindi from now on, {u}.")),
    (rf"{TALK} in english(?: only)?{ALWAYS}|{ANSWER} in english{ALWAYS}|speak english{ALWAYS}|"
     r"(?:इंग्लिश|अंग्रेजी|अंग्रेज़ी|english) (?:में|मे) (?:बात करो|बात कीजिए|बोलो|बोलिए|जवाब दो)|english (?:me|mein) (?:baat karo|bolo)",
     _language("en", "Speaking English from now on, {u}.")),
    # the laptop
    (rf"(?:shut ?down|turn off|switch off|power off|power down) {LAPTOP}|(?:turn|switch|shut|power) {LAPTOP} (?:off|down)|shut ?down|"
     rf"{LAPTOP_HI} (?:को )?(?:बंद|ऑफ|शटडाउन|शट डाउन|band|off|shutdown) {GIVE}", _power("shut_down")),
    (rf"(?:restart|reboot) {LAPTOP}|{LAPTOP_HI} (?:को )?(?:रीस्टार्ट|रिस्टार्ट|restart) {GIVE}", _power("restart")),
    (rf"(?:put )?{LAPTOP} (?:to|on|in) sleep(?: mode)?|sleep {LAPTOP}|{LAPTOP_HI} (?:को )?(?:स्लीप|sleep)(?: मोड)?(?: (?:पर|में))? "
     rf"(?:{GIVE}|डाल दो|डालो)", _power("sleep")),
    (rf"lock {LAPTOP}|lock (?:the |my )?screen|{LAPTOP_HI} (?:को )?(?:लॉक|lock) {GIVE}|(?:स्क्रीन|screen) (?:लॉक|lock) {GIVE}",
     _power("lock")),
    (rf"cancel (?:the |that )?(?:shut ?down|restart|sleep)|don't (?:shut ?down|restart)|(?:शटडाउन|शट डाउन|shutdown)(?: को)? (?:(?:कैंसिल|कैंसल|रद्द|cancel) {GIVE}|रोको|रोक दो|रोक दीजिए|मत करो)|"
     rf"{LAPTOP_HI} (?:को )?(?:बंद|शटडाउन) (?:मत|ना|न) (?:करो|करना)", _power("cancel")),
    # sound and light
    (rf"(?:turn (?:up |down )?)?{SOUND} up (?:by )?{NUMBER}{PERCENT}|(?:turn up|increase|raise) {SOUND} (?:by )?{NUMBER}{PERCENT}",
     _level("volume", VOL, 1)),
    (rf"(?:turn )?{SOUND} down (?:by )?{NUMBER}{PERCENT}|(?:turn down|decrease|reduce|lower) {SOUND} (?:by )?{NUMBER}{PERCENT}",
     _level("volume", VOL, -1)),
    (rf"(?:set |turn |put |change )?{SOUND}(?: up to| down to| to| at)? {NUMBER}{PERCENT}|{SOUND} (?:को )?{NUMBER}{PERCENT}(?: पर)? ?(?:{GIVE}|रखो)?",
     lambda m: Quick("volume", {"level": _number(m[1] or m[2])}, VOL)),
    (rf"{UP} {SOUND}|{SOUND} up|louder|(?:make it|speak) louder|turn {SOUND} up|turn it up|{SOUND} (?:थोड़ी |थोड़ा |और )*(?:बढ़ाओ|बढ़ा दो|तेज {GIVE}|ज्यादा {GIVE})|"
     r"(?:awaaz|awaz|volume) (?:badhao|badha do)", _level("volume", VOL, 1)),
    (rf"(?:decrease|reduce|lower|turn down) {SOUND}|{SOUND} down|quieter|(?:make it|speak) (?:quieter|softer)|turn {SOUND} down|turn it down|"
     rf"{SOUND} (?:थोड़ी |थोड़ा |और )*(?:कम {GIVE}|घटाओ|घटा दो|धीमी {GIVE})|(?:awaaz|awaz|volume) (?:kam karo|kam kar do)",
     _level("volume", VOL, -1)),
    (rf"mute(?: (?:the )?(?:volume|sound|{LAPTOP}))?|(?:आवाज|वॉल्यूम|साउंड) (?:बंद|म्यूट) {GIVE}|म्यूट {GIVE}|turn off (?:the )?(?:volume|sound)", lambda m: Quick("volume", {"mute": True})),
    (rf"unmute(?: (?:the )?(?:volume|sound|{LAPTOP}))?|turn on (?:the )?(?:volume|sound)",
     lambda m: Quick("volume", {"mute": False}, VOL)),
    (rf"(?:set |turn |put |change )?{LIGHT}(?: to| at)? {NUMBER}{PERCENT}|{LIGHT} (?:को )?{NUMBER}{PERCENT}(?: पर)? ?(?:{GIVE}|रखो)?",
     lambda m: Quick("brightness", {"level": _number(m[1] or m[2])}, BRIGHT)),
    (rf"{UP} {LIGHT}|{LIGHT} up|turn {LIGHT} up|brighter|{LIGHT} (?:थोड़ी |थोड़ा |और )*(?:बढ़ाओ|बढ़ा दो|ज्यादा {GIVE})", _level("brightness", BRIGHT, 1)),
    (rf"(?:decrease|reduce|lower|turn down) {LIGHT}|{LIGHT} down|turn {LIGHT} down|dimmer|{LIGHT} (?:थोड़ी |थोड़ा |और )*(?:कम {GIVE}|घटाओ|घटा दो)",
     _level("brightness", BRIGHT, -1)),
    # what is playing. Nothing is said, so as not to talk over it.
    (rf"(?:pause|stop|resume) {SONG}|pause|resume|{SONG} (?:रोको|रोक दो|पॉज {GIVE}|बंद {GIVE})|gaana roko|play (?:the |some )?(?:music|song)|"
     rf"(?:गाना|गाने|म्यूजिक|music) (?:चलाओ|चला दो|बजाओ|लगाओ|लगा दो|प्ले {GIVE})", lambda m: Quick("media", {"action": "play_pause"})),
    (r"(?:play |skip to )?(?:the )?next (?:song|track|video|one)|skip(?: this)? (?:song|track)|अगला (?:गाना|वीडियो)(?: (?:चलाओ|चला दो|लगाओ|लगा दो|बजाओ|बजा दो))?",
     lambda m: Quick("media", {"action": "next"})),
    (r"(?:play |go back to )?(?:the )?(?:previous|last) (?:song|track|video)|पिछला (?:गाना|वीडियो)(?: (?:चलाओ|चला दो|लगाओ|लगा दो|बजाओ|बजा दो))?",
     lambda m: Quick("media", {"action": "previous"})),
    # answers
    (r"what(?:'s| is) the time|what time is it|time|tell me the time|(?:टाइम|समय) (?:क्या|कितना) (?:हुआ|हो रहा|है)(?: है)?|"
     r"(?:टाइम|समय) (?:बताओ|बताइए|बता दो)|कितने (?:बजे|बज) (?:हैं|है|रहे हैं|गए|गए हैं)|(?:क्या|कितना) (?:टाइम|समय) (?:हुआ है|हो रहा है|हो गया|है)|(?:time|samay) kya (?:hua|ho raha) hai|kitne baje hain", _time),
    (r"what(?:'s| is) (?:the |today's )?date(?: today)?|what day is it(?: today)?|आज की (?:तारीख|डेट)(?: क्या है| बताओ)?|आज (?:क्या |कौन सी |कौन सा )?(?:तारीख|दिन|डेट)(?: क्या| कौन सी| कौन सा)? है", _date),
    (r"(?:how much |what(?:'s| is) (?:the |my )?)?battery(?: level| percentage| do i have| is left| left)*|"
     r"(?:बैटरी|बेटरी|battery) (?:कितनी|कितना) (?:है|बची है|बची|परसेंट है)|कितनी (?:बैटरी|बेटरी|battery) (?:है|बची है|बची)", _battery),
)]
OPEN = re.compile(rf"(?:open|launch|start|run)(?: up)? (?:the |my )?(.+?)(?: app| application)?|(.+?)(?: को| ऐप| एप)* {OPEN_HI}")


def match(text: str) -> Quick | None:
    whole = " ".join(EXTRA.sub(" ", clean(text)).split())
    said = TAG.sub("", whole)
    if not said or len(said) > 80:
        return None
    for pattern, make in RULES:
        if m := pattern.fullmatch(said):
            plan = make(m)
            order = plan is None or plan.args.get("setting") != "reply_language" or not ABLE.match(clean(text)) and "?" not in text
            return plan if order else None
    if DONT.search(said):
        return None
    if m := OPEN.fullmatch(said):
        return _app(m[1] or m[2])
    return None

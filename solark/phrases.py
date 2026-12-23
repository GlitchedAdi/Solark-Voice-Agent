"""Sol's own fixed sentences, in English and Hindi. {u} is what the user wants to be called."""
from .textutil import is_hindi

HINDI = {
    "I'm here, {u}.": "मैं यहीं हूँ, {u}।",
    "I'm listening, {u}.": "मैं सुन रही हूँ, {u}।",
    "At your service, {u}.": "बोलिए, {u}।",
    "{name} online, {u}.": "{name} तैयार है, {u}।",
    "One moment, {u}.": "एक पल, {u}।",
    "Done, {u}.": "हो गया, {u}।",
    "Say that again, {u}?": "फिर से बोलिए, {u}?",
    "Sorry, I missed that, {u}. Please answer in a few words.": "माफ़ करना {u}, कृपया पूरा जवाब फिर से दें।",
    "No answer, so I'll leave it, {u}.": "जवाब नहीं मिला, इसलिए रहने देती हूँ, {u}।",
    "{u}, shall I {action}?": "{u}, क्या मैं ये कर सकती हूँ: {action}?",
    "Reminder, {u}: {x}": "{u}, याद दिला रही हूँ: {x}",
    "I need a Gemini key before I can think, {u}. I've opened a window to set that up.":
        "{u}, मुझे सोचने के लिए Gemini key चाहिए। मैंने एक window खोल दी है।",
    "Gemini isn't answering right now, {u}. Try again in a moment.":
        "{u}, Gemini अभी जवाब नहीं दे रहा। थोड़ी देर में फिर कहिए।",
    "I can't reach Gemini, {u}. Check the internet connection.":
        "{u}, Gemini से connection नहीं हो रहा। Internet देख लीजिए।",
    "Something went wrong on my side, {u}. The details are in the log.":
        "{u}, मेरी तरफ़ से कुछ गड़बड़ हुई है। Details log में हैं।",
    "Gemini rejected my key, {u}. I've opened a window to enter a new one.":
        "{u}, Gemini ने मेरी key नहीं मानी। नई key के लिए window खोल दी है।",
    "Your Gemini account is out of credits, {u}.": "{u}, आपके Gemini account में credits ख़त्म हो गए हैं।",
    "I've used up today's Gemini allowance for this key, {u}.": "{u}, इस key की आज की Gemini limit ख़त्म हो गई है।",
    "I've hit Gemini's rate limit, {u}. Give me a minute and ask again.":
        "{u}, Gemini की limit आ गई है। एक मिनट बाद फिर कहिए।",
    "This Gemini key isn't allowed to do that, {u}. The details are in the log.":
        "{u}, इस Gemini key को इसकी इजाज़त नहीं है। Details log में हैं।",
    "Gemini doesn't recognise the model in my settings, {u}.": "{u}, मेरी settings वाला model Gemini नहीं पहचानता।",
    "Gemini is having trouble right now, {u}. Try again in a moment.":
        "{u}, Gemini में अभी दिक्कत है। थोड़ी देर में फिर कहिए।",
    "Gemini couldn't process that, {u}, so I've started fresh. Please ask again.":
        "{u}, Gemini वो समझ नहीं पाया, इसलिए मैंने नई शुरुआत की है। फिर से कहिए।",
    "Gemini won't answer that one, {u}.": "{u}, Gemini इसका जवाब नहीं देगा।",
    "I ran out of room there, {u}. Ask me to continue.": "{u}, बात अधूरी रह गई। आगे सुनने के लिए continue कहिए।",
    "I didn't manage to finish that, {u}.": "{u}, वो काम पूरा नहीं हो पाया।",
    "That is taking more steps than I'm allowed, {u}, so I've paused. Say continue to carry on.":
        "{u}, इसमें बहुत ज़्यादा steps लग रहे हैं, इसलिए मैं रुक गई हूँ। आगे बढ़ने के लिए continue कहिए।",
    # Instant commands
    "Opening {x}, {u}.": "{x} खोल रही हूँ, {u}।",
    "It's {x}, {u}.": "{x}, {u}।",
    "Volume {x} percent, {u}.": "आवाज़ {x} percent है, {u}।",
    "Brightness {x} percent, {u}.": "Brightness {x} percent है, {u}।",
    "Battery at {x} percent, {u}.": "Battery {x} percent है, {u}।",
    "Battery at {x} percent and charging, {u}.": "Battery {x} percent है और charge हो रही है, {u}।",
    "Okay, {u}. I'll leave it.": "ठीक है, {u}। रहने देती हूँ।",
    "I'm on screen, {u}.": "मैं सामने आ गई हूँ, {u}।",
    "Going out of sight, {u}. I'm still listening.": "मैं छुप रही हूँ, {u}। सुनती रहूँगी।",
    "Turning myself off. Goodbye, {u}.": "मैं बंद हो रही हूँ। अलविदा, {u}।",
    "Restarting, {u}. Give me a few seconds.": "मैं फिर से शुरू हो रही हूँ, {u}। कुछ सेकंड दीजिए।",
    "Not listening from now on, {u}. Press Control, Alt and Space when you need me.":
        "अब मैं नहीं सुनूँगी, {u}। ज़रूरत हो तो Control, Alt और Space दबाइए।",
    "Shutting down the laptop. Goodbye, {u}.": "Laptop बंद कर रही हूँ। अलविदा, {u}।",
    "Restarting the laptop, {u}.": "Laptop restart कर रही हूँ, {u}।",
    "Putting the laptop to sleep, {u}.": "Laptop को sleep पर डाल रही हूँ, {u}।",
    "Hibernating the laptop, {u}.": "Laptop को hibernate कर रही हूँ, {u}।",
    "Signing you out, {u}.": "आपको sign out कर रही हूँ, {u}।",
    "Locking the laptop, {u}.": "Laptop lock कर रही हूँ, {u}।",
    "Cancelled, {u}.": "Cancel कर दिया, {u}।",
    "Nothing was planned, {u}.": "ऐसा कुछ तय नहीं था, {u}।",
    "The laptop will {x} in one minute, {u}. To keep it on, say cancel the shutdown.":
        "{u}, एक मिनट में laptop {x} होगा। रोकने के लिए कहिए, शटडाउन रोक दो।",
    "Turning myself off, so the laptop will stay on. Goodbye, {u}.":
        "मैं बंद हो रही हूँ, इसलिए laptop चालू रहेगा। अलविदा, {u}।",
    "Speaking English from now on, {u}.": "अब से मैं English में बोलूँगी, {u}।",
    "Speaking Hindi from now on, {u}.": "अब से मैं हिंदी में बोलूँगी, {u}।",
    "I can't find a microphone, {u}.": "{u}, मुझे microphone नहीं मिल रहा।",
}
TITLES = {"master": "मास्टर", "boss": "बॉस", "sir": "सर", "madam": "मैडम", "ma'am": "मैम"}
# Said when only the name is heard. The microphone may hear these too, so none may sound like a yes.
ACKS = ("I'm here, {u}.", "I'm listening, {u}.", "At your service, {u}.")
# Made ready ahead of time, so they start at once.
COMMON = (*ACKS, "One moment, {u}.", "Done, {u}.", "Turning myself off. Goodbye, {u}.", "Volume {x} percent, {u}.",
          "Say that again, {u}?", "Sorry, I missed that, {u}. Please answer in a few words.", "Going out of sight, {u}. I'm still listening.",
          "I'm on screen, {u}.", "Locking the laptop, {u}.")


def title(user: str, language: str) -> str:
    return TITLES.get(user.lower(), user) if language == "hi" else user


def addressed(sentence: str, user: str) -> str:
    """The sentence with the user's title at the end: "It's open." becomes "It's open, master."."""
    body = sentence.rstrip(" .!?\u0964\"')")
    end = sentence[len(body):]
    return f"{body}, {title(user, 'hi' if is_hindi(sentence) else 'en')}{end}" if body else sentence


def phrase(text: str, language: str, user: str, **values) -> str:
    """A fixed sentence in the wanted language, with the user's title and any values filled in."""
    if language == "hi":
        text = HINDI[text]
    out = text.format(u=title(user, language), **values)
    return out[:1].upper() + out[1:]

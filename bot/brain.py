"""Levadinho brain: every PR trail on Madeira (since 2026-10-04; PR1 only before).

Turns one incoming visitor message into the bot's outgoing messages. It knows nothing
about WhatsApp: app.py (the webhook) and chat.py (local test chat) both call handle().

Flow (owner, 2026-10-05):
  - Greetings ("Hello!", "Olá", a website link's pre-filled "Hello Levadinho! 👋 #web-<page>") need no model.
    The language comes from the greeting (a website link's greeting is in the page's language) or from the
    message; the language menu is sent only when it can't be told (e.g. the general QR's Portuguese
    "Olá Levadinho!"), and only once.
  - Privacy notice: nothing is answered until the visitor taps Accept. Anything that isn't a greeting waits
    for it (question or not) and is answered right after Accept; with nothing waiting, one short line (ASK).
    A message waiting for Accept starts loading the model (app.py), so the answer comes quickly.
  - Getting from A to B (transport intent, no starting point given): first "where are you staying?"
    (ASK_BASE); the town is kept (store "base") and given to the model as "(Staying in: …)". The answer
    gets the sourced taxi table (transport_facts.md) and never names a business that isn't in the facts.
  - A website link's #web-<page> is kept as the visitor's source (store "source", analytics campaign); its
    guide (or trail) is used when a question names none.
  - Known visitor → every question is answered in the language it is written in (English if not one of
    the five); the saved language is used for everything else.
  - "idioma" / "language" / "langue" / "sprache" / "język" → picker again.
  - A campaign QR pre-fills "Olá Levadinho! 👋 #<tag>" → picker → welcome + that route's guide link.
  - "guide" / "guia"… → WhatsApp's Send location button; a location pin → the nearby route's link.
  - The model may be asleep (wake-on-demand, llm_control.py): llm() then raises LLMDown and app.py
    queues the message and tells the visitor (WAKING / BUSY).
  - "Don't accept" stops the service; app.py then keeps only an anonymous count. "privacy" /
    "privacidade"… shows the notice again (Don't accept there = stop recording and stop the service).
"""
import json
import logging
import os
import datetime
import re
import zoneinfo
import time
import unicodedata
import urllib.error
import urllib.request

import geo
import llm_control
import guard  # noqa: E402  code-level checks on model answers (2026-10-10)
import store

log = logging.getLogger("levadinho.brain")

HERE = os.path.dirname(os.path.abspath(__file__))
LLM_URL = os.environ.get("LLM_URL", "http://127.0.0.1:8001/v1/chat/completions")
LLM_MODEL = os.environ.get("LLM_MODEL", "levadinho")
STATUS_URL = os.environ.get("STATUS_URL", "https://levadinho-madeira.com/status.json")
STATUS_FILE = os.path.join(os.path.dirname(HERE), "status.json")  # fallback if the site is unreachable
STATUS_TTL = 600

LANGS = {"pt": "Português", "en": "English", "fr": "Français", "de": "Deutsch", "pl": "Polski"}
LANG_NAMES = {"pt": "European Portuguese", "en": "English", "fr": "French", "de": "German", "pl": "Polish"}
FLAGS = {"pt": "🇵🇹", "en": "🇬🇧", "fr": "🇫🇷", "de": "🇩🇪", "pl": "🇵🇱"}
CHANGE_WORDS = {"idioma", "lingua", "língua", "language", "langue", "sprache", "język", "jezyk"}

# The first message when the language is unknown (owner, 2026-10-05): the privacy notice and the language menu in
# one. Choosing a language is accepting the notice; the last row declines. Keep it in sync with privacy/.
PICKER = {
    "body": "Olá! Hello! Bonjour! Hallo! Cześć! 👋\n"
            "Sou o Levadinho, o seu guia dos percursos pedestres da Madeira · "
            "I'm Levadinho, your guide to Madeira's trails.\n\n"
            "🔒 Para melhorar o Levadinho recolhemos alguns dados sobre a forma como o usa · "
            "To improve Levadinho we collect some data about how you use it · "
            "Nous collectons certaines données sur votre utilisation · "
            "Wir erfassen einige Daten zu Ihrer Nutzung · "
            "Zbieramy pewne dane o tym, jak korzystasz z usługi.\n"
            "https://levadinho-madeira.com/privacy/\n\n"
            "Escolha o seu idioma para aceitar e continuar · Pick your language to accept and continue.",
    "button": "Aceitar · Accept",
    "options": [(code, f"{FLAGS[code]} {name}") for code, name in LANGS.items()],
    "notes": {  # the row descriptions (72 characters at most)
        "pt": "Aceito · continuar em português", "en": "I accept · continue in English",
        "fr": "J'accepte · continuer en français", "de": "Ich akzeptiere · weiter auf Deutsch",
        "pl": "Akceptuję · dalej po polsku",
    },
    "decline": ("consent_no", "✖ Não aceito · Decline", "Não aceito · I don't accept"),
}

TEXT_ONLY = {
    "pt": "Por agora só consigo ler mensagens de texto ✍️ Escreva-me a sua pergunta.",
    "en": "For now I can only read text messages ✍️ Type your question.",
    "fr": "Pour l'instant je ne lis que les messages texte ✍️ Écrivez-moi votre question.",
    "de": "Im Moment kann ich nur Textnachrichten lesen ✍️ Schreiben Sie mir Ihre Frage.",
    "pl": "Na razie czytam tylko wiadomości tekstowe ✍️ Napisz mi pytanie.",
}
# After Accept with nothing waiting (owner, 2026-10-05: the long intro was useless): one short line.
ASK = {
    "pt": "Obrigado! Como posso ajudar hoje? 🥾",
    "en": "Thanks! How may I help you today? 🥾",
    "fr": "Merci ! Comment puis-je vous aider aujourd'hui ? 🥾",
    "de": "Danke! Wie kann ich Ihnen heute helfen? 🥾",
    "pl": "Dziękuję! W czym mogę dziś pomóc? 🥾",
}
# Getting from A to B: ask first where the visitor is staying (owner, 2026-10-05). A town or area is enough.
ASK_BASE = {
    "pt": "Para lhe indicar a melhor forma, onde está alojado (ou vai ficar)? Basta a localidade, por exemplo Funchal, Caniço ou Santana.",
    "en": "To give you the best way, where are you staying (or planning to stay)? The town or area is enough, e.g. Funchal, Caniço or Santana.",
    "fr": "Pour vous indiquer le meilleur moyen, où logez-vous (ou allez-vous loger) ? La ville suffit, par exemple Funchal, Caniço ou Santana.",
    "de": "Damit ich Ihnen den besten Weg nennen kann: Wo übernachten Sie (oder werden Sie übernachten)? Der Ort genügt, z. B. Funchal, Caniço oder Santana.",
    "pl": "Żebym mógł wskazać najlepszy sposób: gdzie nocujesz (lub będziesz nocować)? Wystarczy miejscowość, np. Funchal, Caniço albo Santana.",
}
# Greetings (typed, or a website link's pre-filled text): words → language. A greeting alone is not a request.
# Keep in step with scripts/gen_cta.py WA_PREFIX.
GREETING_LANG = {"ola": "pt", "bom dia": "pt", "boa tarde": "pt", "boa noite": "pt", "oi": "pt",
                 "hello": "en", "hi": "en", "hey": "en", "good morning": "en", "good afternoon": "en", "good evening": "en",
                 "bonjour": "fr", "bonsoir": "fr", "salut": "fr",
                 "hallo": "de", "guten tag": "de", "guten morgen": "de", "moin": "de", "servus": "de",
                 "czesc": "pl", "dzien dobry": "pl", "witam": "pl", "hej": "pl"}
GREETING_FILLER = {"levadinho", "there", "again", "o", "a"}
# Website page tag → the guide or trail its visitors most likely mean (used when the question names neither).
SOURCE_GUIDE = {"web-sunrise": "sunrise", "web-back": "back", "web-oneway": "oneway", "web-weather": "weather",
                "web-booking": "booking", "web-abroad": "abroad", "web-permit": "permit", "web-free": "free",
                "web-bus": "bus", "web-best": "best", "web-easy": "easy", "web-tunnels": "tunnels",
                "web-funchal": "funchal", "web-parking": "parking", "web-1day": "1day", "web-2day": "2day", "web-port": "port",
                "web-pedrarija": "pedrarija", "web-monte": "monte", "web-botanical": "botanical"}


def is_greeting(text):
    """Only greeting words (and the bot's name, #tags, emoji, punctuation): nothing to answer yet."""
    if _norm(text).startswith("join "):  # Twilio sandbox: "join <code> [#web-…]" is a first contact
        return True
    t = re.sub(r"#[\w-]+", " ", _norm(text))
    t = re.sub(r"[^\w\s]", " ", t)
    t = " " + re.sub(r"\s+", " ", t).strip() + " "
    if not t.strip():
        return True
    for g in sorted(GREETING_LANG, key=len, reverse=True):
        t = t.replace(f" {g} ", " ")
    return all(w in GREETING_FILLER for w in t.split())


def greeting_lang(text):
    t = " " + re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", re.sub(r"#[\w-]+", " ", _norm(text)))).strip() + " "
    for g in sorted(GREETING_LANG, key=len, reverse=True):
        if f" {g} " in t:
            return GREETING_LANG[g]
    return None


# ---------------------------------------------------------------- location + audio guide
GUIDE_URL = os.environ.get("GUIDE_URL", "https://microscopy-rig-system.tail53cc58.ts.net/levadinho/guide/")
AREEIRO = (32.73549, -16.92880)  # PR1 start, from the official Visit Madeira page (trail_facts.json)
CAMPAIGNS = {"ely": "ely-test", "areeiro": "pr1"}  # QR tag → guide route
WEB_TAG = re.compile(r"web-[a-z0-9-]{1,40}")  # website link tags (#web-pr1, #web-fees…): a source, not a route


def is_web_tag(tag):
    return bool(tag) and bool(WEB_TAG.fullmatch(tag))


def known_tag(tag):
    return tag in CAMPAIGNS or is_web_tag(tag)
NEAR_M = 3000  # a route's guide is offered when the visitor is this close to its start
GUIDE_WORDS = {"guide": None, "audio guide": None, "audioguide": None, "guide audio": "fr",
               "guia": "pt", "guia audio": "pt", "guia áudio": "pt", "audioguia": "pt",
               "führer": "de", "audioführer": "de", "audioguide deutsch": "de",
               "przewodnik": "pl", "audioprzewodnik": "pl"}

LOC_ASK = {
    "pt": "Para começar o guia áudio preciso de saber onde está. Toque no botão abaixo para partilhar a sua localização 📍",
    "en": "To start the audio guide I need to know where you are. Tap the button below to share your location 📍",
    "fr": "Pour lancer le guide audio, j'ai besoin de savoir où vous êtes. Touchez le bouton ci-dessous pour partager votre position 📍",
    "de": "Um den Audioguide zu starten, muss ich wissen, wo Sie sind. Tippen Sie unten auf den Button, um Ihren Standort zu teilen 📍",
    "pl": "Aby uruchomić audioprzewodnik, muszę wiedzieć, gdzie jesteś. Dotknij przycisku poniżej, aby udostępnić lokalizację 📍",
}
WELCOME = {
    "pt": "Bem-vindo ao *{title}*! 🥾\n\nPara começar o guia áudio, toque no link abaixo. Abre fora do WhatsApp e usa a sua localização "
          "para tocar cada paragem quando lá chegar:\n{link}\n\n{note}\n\nEnquanto caminha, mantenha a página aberta e use o *Modo bolso*: o ecrã fica ligado no bolso. Bom passeio!",
    "en": "Welcome to the *{title}*! 🥾\n\nTo start the audio guide, tap the link below. It opens outside WhatsApp and uses your location "
          "to play each stop as you reach it:\n{link}\n\n{note}\n\nWhile you walk, keep the page open and use *Pocket mode*: the screen stays on in your pocket. Enjoy your walk!",
    "fr": "Bienvenue sur le *{title}* ! 🥾\n\nPour lancer le guide audio, touchez le lien ci-dessous. Il s'ouvre hors de WhatsApp et utilise "
          "votre position pour lancer chaque étape quand vous y arrivez :\n{link}\n\n{note}\n\nPendant la marche, gardez la page ouverte et utilisez le *Mode poche* : l'écran reste allumé dans votre poche. Bonne balade !",
    "de": "Willkommen beim *{title}*! 🥾\n\nUm den Audioguide zu starten, tippen Sie auf den Link unten. Er öffnet sich außerhalb von WhatsApp und "
          "nutzt Ihren Standort, um jeden Halt abzuspielen, sobald Sie ihn erreichen:\n{link}\n\n{note}\n\nLassen Sie die Seite beim Gehen offen und nutzen Sie den *Taschenmodus*: Der Bildschirm bleibt in der Tasche an. Viel Spaß!",
    "pl": "Witamy na trasie *{title}*! 🥾\n\nAby uruchomić audioprzewodnik, dotknij linku poniżej. Otworzy się poza WhatsAppem i użyje "
          "Twojej lokalizacji, by odtwarzać każdy przystanek, gdy do niego dotrzesz:\n{link}\n\n{note}\n\nPodczas marszu trzymaj stronę otwartą i użyj *trybu kieszonkowego*: ekran pozostaje włączony w kieszeni. Miłego spaceru!",
}
LOC_NEAR = {
    "pt": "📍 Recebido! Está a {dist} do início do *{title}*.\n\nToque para abrir o guia áudio. Abre fora do WhatsApp e usa a sua "
          "localização para tocar cada paragem quando lá chegar:\n{link}\n\n{note}\n\nEnquanto caminha, mantenha a página aberta e use o *Modo bolso*: o ecrã fica ligado no bolso.",
    "en": "📍 Got it! You're {dist} from the start of the *{title}*.\n\nTap to open the audio guide. It opens outside WhatsApp and uses "
          "your location to play each stop as you reach it:\n{link}\n\n{note}\n\nWhile you walk, keep the page open and use *Pocket mode*: the screen stays on in your pocket.",
    "fr": "📍 Bien reçu ! Vous êtes à {dist} du départ du *{title}*.\n\nTouchez pour ouvrir le guide audio. Il s'ouvre hors de WhatsApp "
          "et utilise votre position pour lancer chaque étape quand vous y arrivez :\n{link}\n\n{note}\n\nPendant la marche, gardez la page ouverte et utilisez le *Mode poche* : l'écran reste allumé dans votre poche.",
    "de": "📍 Danke! Sie sind {dist} vom Start des *{title}* entfernt.\n\nTippen Sie, um den Audioguide zu öffnen. Er öffnet sich außerhalb von "
          "WhatsApp und nutzt Ihren Standort, um jeden Halt abzuspielen, sobald Sie ihn erreichen:\n{link}\n\n{note}\n\nLassen Sie die Seite beim Gehen offen und nutzen Sie den *Taschenmodus*: Der Bildschirm bleibt in der Tasche an.",
    "pl": "📍 Dzięki! Jesteś {dist} od startu trasy *{title}*.\n\nDotknij, aby otworzyć audioprzewodnik. Otworzy się poza WhatsAppem i użyje "
          "Twojej lokalizacji, by odtwarzać każdy przystanek, gdy do niego dotrzesz:\n{link}\n\n{note}\n\nPodczas marszu trzymaj stronę otwartą i użyj *trybu kieszonkowego*: ekran pozostaje włączony w kieszeni.",
}
LOC_FAR = {
    "pt": "📍 Recebido! Está a {dist} do Pico do Areeiro, onde começa o PR1. PR1 hoje: *{status}* (segundo a lista oficial de avisos do IFCN).\n\n"
          "O guia áudio começa no início do trilho. Quando lá estiver, envie-me de novo a sua localização (📎 → Localização).",
    "en": "📍 Got it! You're {dist} from Pico do Areeiro, where PR1 starts. PR1 today: *{status}* (according to IFCN's official warnings list).\n\n"
          "The audio guide starts at the trailhead. When you're there, send me your location again (📎 → Location).",
    "fr": "📍 Bien reçu ! Vous êtes à {dist} du Pico do Areeiro, départ du PR1. PR1 aujourd'hui : *{status}* (selon la liste officielle des avis de l'IFCN).\n\n"
          "Le guide audio démarre au début du sentier. Une fois là-bas, renvoyez-moi votre position (📎 → Position).",
    "de": "📍 Danke! Sie sind {dist} vom Pico do Areeiro entfernt, wo der PR1 beginnt. PR1 heute: *{status}* (laut der offiziellen IFCN-Warnliste).\n\n"
          "Der Audioguide startet am Wanderweg. Wenn Sie dort sind, schicken Sie mir Ihren Standort nochmal (📎 → Standort).",
    "pl": "📍 Dzięki! Jesteś {dist} od Pico do Areeiro, gdzie zaczyna się PR1. PR1 dziś: *{status}* (według oficjalnej listy ostrzeżeń IFCN).\n\n"
          "Audioprzewodnik startuje na początku szlaku. Gdy tam będziesz, wyślij mi ponownie swoją lokalizację (📎 → Lokalizacja).",
}
# Sent with every guide link: open it while there's signal, so the guide saves itself on the phone.
OFFLINE_NOTE = {
    "pr1": {
        "pt": "📶 O PR1 tem troços sem rede móvel. Abra o link agora, enquanto ainda tem sinal: o guia fica guardado no telemóvel e depois funciona sem rede.",
        "en": "📶 PR1 has stretches with no mobile signal. Open the link now, while you still have signal: the guide saves itself on your phone and then works offline.",
        "fr": "📶 Le PR1 a des passages sans réseau mobile. Ouvrez le lien maintenant, tant que vous avez du réseau : le guide s'enregistre sur votre téléphone et fonctionne ensuite hors ligne.",
        "de": "📶 Auf dem PR1 gibt es Abschnitte ohne Mobilfunknetz. Öffnen Sie den Link jetzt, solange Sie Empfang haben: Der Guide speichert sich auf Ihrem Handy und funktioniert dann offline.",
        "pl": "📶 Na PR1 są odcinki bez zasięgu. Otwórz link teraz, póki masz zasięg: przewodnik zapisze się w telefonie i będzie działał offline.",
    },
    "other": {
        "pt": "📶 Pode perder a rede pelo caminho. Abra o link agora, enquanto tem sinal: o guia fica guardado no telemóvel e depois funciona sem rede.",
        "en": "📶 You may lose mobile signal along the way. Open the link now, while you have signal: the guide saves itself on your phone and then works offline.",
        "fr": "📶 Vous pourriez perdre le réseau en chemin. Ouvrez le lien maintenant, tant que vous avez du réseau : le guide s'enregistre sur votre téléphone et fonctionne ensuite hors ligne.",
        "de": "📶 Unterwegs kann der Empfang abbrechen. Öffnen Sie den Link jetzt, solange Sie Empfang haben: Der Guide speichert sich auf Ihrem Handy und funktioniert dann offline.",
        "pl": "📶 Po drodze możesz stracić zasięg. Otwórz link teraz, póki masz zasięg: przewodnik zapisze się w telefonie i będzie działał offline.",
    },
}

STATUS_WORDS = {
    "OPEN": {"pt": "aberto", "en": "open", "fr": "ouvert", "de": "offen", "pl": "otwarty"},
    "PARTIAL": {"pt": "parcialmente aberto", "en": "partly open", "fr": "partiellement ouvert", "de": "teilweise offen", "pl": "częściowo otwarty"},
    "CLOSED": {"pt": "fechado", "en": "closed", "fr": "fermé", "de": "geschlossen", "pl": "zamknięty"},
}

# ---------------------------------------------------------------- privacy notice (GDPR)
# Accepting the notice is a condition of using the assistant: nothing is answered until the visitor
# taps Accept. The chat record rests on legitimate interest (the privacy policy says so), not on
# consent; the guide's GPS log is a separate opt-in inside the guide. Declines are counted anonymously.
CONSENT_VERSION = "2026-11-11"   # date of the privacy policy the visitor accepted
POLICY_URL = "https://levadinho-madeira.com/privacy/#{lang}"
PRIVACY_WORDS = {"privacy", "privacidade", "privacité", "confidentialité", "confidentialite", "datenschutz",
                 "prywatność", "prywatnosc", "rgpd", "gdpr", "dsgvo", "rodo"}
CONSENT_ASK = {
    "pt": "Para melhorar o Levadinho e perceber a procura nos percursos, recolhemos alguns dados sobre a forma como o usa. "
          "Mais informação na nossa política de privacidade: {url}\n\nToque em *Aceitar* para continuar.",
    "en": "To improve Levadinho and understand demand on the trails, we collect some data about how you use it. "
          "More in our privacy policy: {url}\n\nTap *Accept* to continue.",
    "fr": "Pour améliorer Levadinho et comprendre la fréquentation des sentiers, nous collectons certaines données sur votre "
          "utilisation. Plus d'infos dans notre politique de confidentialité : {url}\n\nTouchez *Accepter* pour continuer.",
    "de": "Um Levadinho zu verbessern und die Nachfrage auf den Wanderwegen zu verstehen, erfassen wir einige Daten darüber, "
          "wie Sie es nutzen. Mehr in unserer Datenschutzerklärung: {url}\n\nTippen Sie auf *Akzeptieren*, um fortzufahren.",
    "pl": "Aby ulepszać Levadinho i rozumieć ruch na szlakach, zbieramy pewne dane o tym, jak z niego korzystasz. "
          "Więcej w naszej polityce prywatności: {url}\n\nDotknij *Akceptuję*, aby kontynuować.",
}
CONSENT_BUTTONS = {  # WhatsApp reply-button titles: 20 characters at most
    "pt": ("Aceitar", "Não aceitar"), "en": ("Accept", "Don't accept"), "fr": ("Accepter", "Refuser"),
    "de": ("Akzeptieren", "Ablehnen"), "pl": ("Akceptuję", "Nie akceptuję"),
}
CONSENT_NO = {
    "pt": "Compreendido. O Levadinho não pode ser usado sem aceitar. Se mudar de ideias, basta escrever-me de novo.",
    "en": "Understood. Levadinho can't be used without accepting. If you change your mind, just write to me again.",
    "fr": "C'est noté. Levadinho ne peut pas être utilisé sans accepter. Si vous changez d'avis, écrivez-moi simplement à nouveau.",
    "de": "Verstanden. Levadinho kann ohne Zustimmung nicht genutzt werden. Wenn Sie es sich anders überlegen, schreiben Sie mir einfach wieder.",
    "pl": "Rozumiem. Z Levadinho nie można korzystać bez akceptacji. Jeśli zmienisz zdanie, po prostu napisz do mnie ponownie.",
}
CONSENT_WITHDRAWN = {
    "pt": "Feito: nada mais fica registado e o Levadinho deixa de responder até voltar a aceitar. "
          "Para apagar o que já foi registado, escreva para hello@levadinho-madeira.com.",
    "en": "Done: nothing more is recorded, and Levadinho stops answering until you accept again. "
          "To delete what was recorded before, email hello@levadinho-madeira.com.",
    "fr": "C'est fait : plus rien n'est enregistré, et Levadinho ne répond plus tant que vous n'acceptez pas à nouveau. "
          "Pour effacer ce qui l'a déjà été, écrivez à hello@levadinho-madeira.com.",
    "de": "Erledigt: Es wird nichts mehr gespeichert, und Levadinho antwortet erst wieder, wenn Sie erneut akzeptieren. "
          "Um bereits Gespeichertes zu löschen, schreiben Sie an hello@levadinho-madeira.com.",
    "pl": "Gotowe: nic więcej nie jest zapisywane, a Levadinho nie odpowiada, dopóki ponownie nie zaakceptujesz. "
          "Aby usunąć to, co już zapisano, napisz na hello@levadinho-madeira.com.",
}

# ---------------------------------------------------------------- wake-on-demand notices
WAKING = {  # carries the status board (owner, 2026-10-10), so the visitor has the answer to "open?" while waiting
    "pt": "O Levadinho está a carregar. Responderá em breve. Estado dos percursos agora: https://levadinho-madeira.com/pt/",
    "en": "Levadinho is loading. It will reply shortly. Live trail status now: https://levadinho-madeira.com/",
    "fr": "Levadinho est en cours de chargement. Il répondra sous peu. Statut des sentiers : https://levadinho-madeira.com/fr/",
    "de": "Levadinho wird geladen. Die Antwort folgt in Kürze. Status der Wege jetzt: https://levadinho-madeira.com/de/",
    "pl": "Levadinho się uruchamia. Odpowie wkrótce. Status szlaków teraz: https://levadinho-madeira.com/pl/",
}
WEB_SLOW_DOWN = {  # the chat on our pages: too many messages in a few minutes
    "pt": "Muitas mensagens seguidas. Tente daqui a alguns minutos.", "en": "That's a lot of messages at once. Please try again in a few minutes.",
    "fr": "Beaucoup de messages d'un coup. Réessayez dans quelques minutes.", "de": "Sehr viele Nachrichten auf einmal. Bitte versuchen Sie es in ein paar Minuten noch einmal.",
    "pl": "Za dużo wiadomości naraz. Spróbuj ponownie za kilka minut."}
BUSY_WEB = {  # the chat on our pages can't call back later, unlike WhatsApp
    "pt": "O Levadinho está muito ocupado neste momento. Tente daqui a pouco ou continue no WhatsApp.",
    "en": "Levadinho is very busy right now. Try again shortly, or continue on WhatsApp.",
    "fr": "Levadinho est très occupé en ce moment. Réessayez bientôt ou continuez sur WhatsApp.",
    "de": "Levadinho ist gerade sehr beschäftigt. Versuchen Sie es gleich noch einmal oder weiter auf WhatsApp.",
    "pl": "Levadinho jest teraz bardzo zajęty. Spróbuj za chwilę albo kontynuuj na WhatsAppie."}
BUSY = {  # the GPU is on another job (owner, 2026-11-29: say maintenance; the queued question is answered when the model is back)
    "pt": "O Levadinho está em manutenção e volta em breve. A sua pergunta fica guardada: respondo-lhe aqui assim que voltar. Estado dos percursos agora: https://levadinho-madeira.com/pt/",
    "en": "Levadinho is under maintenance and will be back soon. Your question is saved: I'll answer it here as soon as I'm back. Live trail status now: https://levadinho-madeira.com/",
    "fr": "Levadinho est en maintenance et revient bientôt. Votre question est enregistrée : je vous réponds ici dès mon retour. Statut des sentiers : https://levadinho-madeira.com/fr/",
    "de": "Levadinho wird gerade gewartet und ist bald zurück. Ihre Frage ist gespeichert: Ich antworte Ihnen hier, sobald ich wieder da bin. Status der Wege jetzt: https://levadinho-madeira.com/de/",
    "pl": "Levadinho jest w trakcie konserwacji i wkrótce wróci. Twoje pytanie jest zapisane: odpowiem tutaj, gdy tylko wrócę. Status szlaków teraz: https://levadinho-madeira.com/pl/",
}
_LANG_HINTS = {  # a rough guess, only for the wake/busy notice (the model decides the answer's language)
    "pt": {"olá", "ola", "está", "esta", "aberto", "hoje", "bilhete", "bilhetes", "obrigado", "obrigada", "trilho",
           "não", "como", "onde", "quanto", "posso", "percurso", "bom", "dia", "tempo", "você", "vocês", "aberta",
           "fechado", "fechada", "autocarro", "amanhã", "preço", "há"},
    "en": {"is", "the", "open", "today", "how", "where", "what", "when", "can", "hello", "hi", "ticket", "tickets",
           "trail", "thanks", "do", "i", "you", "weather", "much"},
    "fr": {"est", "le", "la", "les", "ouvert", "aujourd'hui", "bonjour", "comment", "où", "quand", "billet",
           "sentier", "merci", "je", "vous", "combien", "est-ce", "il"},
    "de": {"ist", "der", "die", "das", "heute", "offen", "geöffnet", "wie", "wo", "wann", "hallo", "danke", "ich",
           "wanderweg", "karte", "tickets", "kann", "man", "und"},
    "pl": {"czy", "jest", "dziś", "dzisiaj", "otwarty", "jak", "gdzie", "kiedy", "cześć", "dzień", "dobry",
           "bilet", "szlak", "dziękuję", "ile", "można", "mogę"},
}


def guess_lang(text):
    t = (text or "").lower()
    if re.search(r"[łąęśżźńć]", t):
        return "pl"
    if re.search(r"[äöüß]", t):
        return "de"
    if re.search(r"[ãõ]", t):
        return "pt"
    words = set(re.findall(r"[\w'-]+", t))
    scores = {lang: len(words & hints) for lang, hints in _LANG_HINTS.items()}
    best = max(scores, key=scores.get)
    return best if scores[best] else None


def notice_lang(user, text=None):
    """Language for the wake/busy notice: a guess from the message, else the chosen language, else English."""
    return guess_lang(text) or (store.get_user(user) or {}).get("lang") or "en"


TEXT_ERROR = ("Desculpe, algo correu mal. Tente de novo daqui a um minuto. · "
              "Sorry, something went wrong — please try again in a minute.")

# ---------------------------------------------------------------- live data
_status_cache = {"at": 0.0, "data": None}


def live_status():
    if time.time() - _status_cache["at"] < STATUS_TTL and _status_cache["data"]:
        return _status_cache["data"]
    try:
        with urllib.request.urlopen(STATUS_URL, timeout=10) as r:
            data = json.load(r)
    except Exception:
        data = json.load(open(STATUS_FILE, encoding="utf-8"))
    _status_cache.update(at=time.time(), data=data)
    return data


def _en(note):
    """A note is {"pt": original, "en": …, …} (IFCN writes Portuguese) or a plain string: English, else the
    Portuguese original, else whatever there is."""
    if not isinstance(note, dict):
        return note or ""
    return note.get("en") or note.get("pt") or next((v for v in note.values() if v), "")


def ifcn_updated(s=None):
    """The date IFCN prints on its warnings list ("ATUALIZADO: 14/09/2026"), or None."""
    s = s if s is not None else live_status()
    return (s.get("source") or {}).get("updated") or None


def status_block():
    """Today's status of every trail (IFCN list), the PR1 summit reading and the regional weather."""
    s = live_status()
    src = s.get("source") or {}
    w = s.get("weather", {})
    lines = [f"Status source: the official {src.get('name') or 'IFCN'} trail warnings list. Never give any date for it.",
             f"Counts: {', '.join(f'{k} {v}' for k, v in (s.get('counts') or {}).items())}."]
    if s.get("manual_note"):
        lines.append(f"Extra note (PR1): {s['manual_note']}")
    if w.get("ok"):
        wx = f"Measured at the Pico do Areeiro summit station (IPMA): {w.get('temp_c')} °C, humidity {w.get('humidity')}%, wind {w.get('wind_kmh')} km/h"
        if w.get("in_cloud"):
            wx += ", summit most likely inside cloud/fog"
        lines.append(wx + ".")
    else:
        lines.append("Summit weather reading unavailable today.")
    regions = s.get("regions") or []
    if regions:
        lines.append("Regional IPMA stations (region: place, °C, wind km/h, rain mm): " + "; ".join(
            f"{r['key']}: {r['place']} {r.get('temp')} °C, wind {r.get('wind') if r.get('wind') is not None else 'n/a'}, "
            f"rain {r.get('rain')}" + (", likely in cloud" if r.get("in_cloud") else "") for r in regions) + ".")
    lines.append("")
    lines.append("Every trail (code | name | TODAY'S STATUS + official note | distance | time | difficulty | type | "
                 "start → end | region | fee on your own | our page):")
    for t in s.get("trails", []):
        f = TRAIL_FACTS.get(t["code"], {})
        note = _en(t.get("note")) or (_en(s.get("note")) if t["code"] == "PR1" else "")
        fee = f"€{t['fee']}" if t.get("fee") else "no IFCN fee listed"
        dist = f.get("distance") or "?"
        alt = f" ({f['alt_min_m']}–{f['alt_max_m']} m)" if f.get("alt_min_m") and f.get("alt_max_m") else ""
        lines.append(" | ".join([t["code"], t["name"], t["status"] + (f" ({note})" if note else ""), dist,
                                 f.get("duration") or "?", (f.get("difficulty") or "?") + alt, f.get("type") or "?",
                                 f"{f.get('start') or '?'} → {f.get('end') or '?'}", t.get("region") or "?", fee,
                                 SITE + (t.get("page") or "/")]))
    return "\n".join(lines)


# ---------------------------------------------------------------- LLM
class LLMDown(Exception):
    """The model isn't running (wake-on-demand): app.py queues the message and wakes it."""


def llm(messages, max_tokens=700, schema=None, temperature=0.3):
    if llm_control.ON_DEMAND and not llm_control.is_up():
        raise LLMDown()
    body = {"model": LLM_MODEL, "messages": messages, "max_tokens": max_tokens, "temperature": temperature,
            "chat_template_kwargs": {"enable_thinking": False}}
    if schema:
        body["response_format"] = {"type": "json_schema", "json_schema": {"name": "out", "schema": schema}}
    req = urllib.request.Request(LLM_URL, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.load(r)["choices"][0]["message"]["content"].strip()
    except (ConnectionError, urllib.error.URLError) as e:
        reason = getattr(e, "reason", e)
        if llm_control.ON_DEMAND and isinstance(reason, ConnectionError):  # refused / reset: it just went down
            llm_control.mark_down()
            raise LLMDown() from e
        raise


INTENTS = ["status", "booking", "fees", "transport", "weather", "safety", "route_info", "alternatives",
           "facilities", "other"]
CLASSIFY_SCHEMA = {
    "type": "object",
    "properties": {"is_question": {"type": "boolean"},
                   "language": {"type": "string", "enum": ["pt", "en", "fr", "de", "pl", "other"]},
                   "intent": {"type": "string", "enum": INTENTS},
                   "topic": {"type": "string", "maxLength": 60},
                   "trail_code": {"type": ["string", "null"]},
                   "origin": {"type": ["string", "null"], "maxLength": 60},
                   "destination": {"type": ["string", "null"], "maxLength": 60}},
    "required": ["is_question", "language", "intent", "topic", "trail_code", "origin", "destination"],
}


def classify(text):
    """One model call: is it a question, its language, and labels for the analytics record."""
    out = llm([
        {"role": "system", "content":
            "Classify a WhatsApp message sent to a hiking-trail assistant for Madeira. "
            "is_question = true if the visitor asks something or requests information (even without a question mark); "
            "false for greetings, thanks, emojis or small talk. "
            "language = the language the message is written in: pt, en, fr, de, pl, or other. "
            "intent = what it is about: status (open/closed today), booking (tickets, SIMplifica), fees, transport "
            "(getting there/back, taxis, buses, parking), weather, safety, route_info (distance, difficulty, time, "
            "what you see), alternatives (other trails), facilities (toilets, food, water), other. "
            "topic = a short English label of the specific subject, 2-5 words (e.g. \"sunrise start time\"). "
            "trail_code = the trail's PR code if one is meant (e.g. \"PR1\"), else null. "
            "origin = for transport: the town or place the visitor says they start from or are staying in "
            "(e.g. \"Funchal\", \"the airport\"), else null. "
            "destination = for transport: the place they want to get to (e.g. \"Pico do Areeiro\"), else null."},
        {"role": "user", "content": text}], max_tokens=200, schema=CLASSIFY_SCHEMA, temperature=0)
    try:
        d = json.loads(out)
    except json.JSONDecodeError:  # 24 Oct: cut off at 80 tokens on a long question → HTTP 500; labels are optional
        log.warning("classify: unreadable labels, defaults used: %r", out[:200])
        import answers
        d = {"is_question": True, "language": answers.detect_lang(text, "other"), "intent": "other", "topic": None,
             "trail_code": None}
    # 25 Oct (live, PL): "Czy levada marokos jest płatna" came back "other" and was answered in English
    d["lang"] = d["language"] if d["language"] in LANGS else (guess_lang(text) or "en")
    # 1 Nov (test): "Vereda 18 tickets?" came back pt on the trail's Portuguese name: a language none of whose common
    # words is in the message loses to one that has some
    words = set(re.findall(r"[\w'-]+", (text or "").lower())) - {"do", "da", "de", "la", "le", "a", "i", "o"}  # trail names
    g = guess_lang(" ".join(words))
    if g and g != d["lang"] and d["lang"] in _LANG_HINTS and not words & _LANG_HINTS[d["lang"]] \
            and not re.search(r"[łąęśżźńćäöüßãõçéèêàâ]", (text or "").lower()):
        d["lang"] = g
    import answers
    if answers.spanish(text):   # 11 Nov real chat: Spanish came back pt; Spanish gets English (five languages only)
        d["lang"] = "en"
    d.setdefault("origin", None)
    d.setdefault("destination", None)
    return d


# ---------------------------------------------------------------- knowledge
SITE = "https://levadinho-madeira.com"
FACTS = open(os.path.join(HERE, "pr1_facts.md"), encoding="utf-8").read()  # curated PR1 detail
TRAIL_FACTS = {t["code"]: t for t in json.load(open(os.path.join(HERE, "trail_facts.json"), encoding="utf-8"))["trails"]}
KB = json.load(open(os.path.join(HERE, "kb.json"), encoding="utf-8"))  # site pages as text (build_kb.py)
TRANSPORT = open(os.path.join(HERE, "transport_facts.md"), encoding="utf-8").read()  # taxis, transfers (sourced)
MAX_TRAILS, MAX_GUIDES = 3, 3
# Chat history from before this moment is ignored: replies written when the bot covered PR1 only ("I only cover
# PR1…") were copied word for word by the model. Move it forward whenever the bot's scope or rules change.
HISTORY_SINCE = 1791126000.0  # 2026-10-04 16:00 Europe/London


def _norm(t):
    t = unicodedata.normalize("NFKD", (t or "").lower())
    return re.sub(r"\s+", " ", "".join(ch for ch in t if not unicodedata.combining(ch)))


def _aliases():
    """normalized name → code: full names, plus the distinctive part ("risco", "25 fontes") when it is unique."""
    full, short = {}, {}
    for code, t in TRAIL_FACTS.items():
        name = _norm(t["name"])
        full[name] = code
        core = re.sub(r"^(levada|vereda|caminho real|caminho)( (do|da|dos|das|de))? ", "", name.split(" - ")[0]).strip()
        short.setdefault(core, []).append(code)
    out = {k: v[0] for k, v in short.items() if len(v) == 1 and len(k) >= 3 and k not in {"norte", "ilha", "monte"}}
    out.update(full)
    out.update({"sao lourenco": "PR8", "vinte e cinco fontes": "PR6", "pico ruivo": "PR1.2", "areeiro": "PR1",
                "caldeirao verde": "PR9"})
    return sorted(out.items(), key=lambda kv: -len(kv[0]))


ALIASES = _aliases()
WALK_RE = re.compile(r"\b((?:levada|vereda|caminho)s?(?:\s+(?:do|da|dos|das|de))?)\s+([\w'-]+(?:\s+[\w'-]+){0,2})")
# not a bare "ticket": "can I watch the sunrise at Areeiro without a ticket?" is not a fee question (regression)
PORTELA_BACK = re.compile(r"(?=.*\bportela\b)(?=.*(back|return|get to|bus|taxi|voltar|regress|autocarro|retour|rentrer|"
                          r"zuruck|ruckfahrt|powrot|wrocic|autobus|dojechac|funchal|machico))")
BY_BUS_LINE = {"en": "🚌 Levadas by bus from Funchal:", "pt": "🚌 Levadas de autocarro a partir do Funchal:",
               "fr": "🚌 Levadas en bus depuis Funchal :", "de": "🚌 Levadas mit dem Bus ab Funchal:",
               "pl": "🚌 Lewady autobusem z Funchal:"}
_NUMW = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8}


def group_of(text):
    """(people who pay, children 12 or under) from "2 adults and a 10 year old", "4 adults and 2 children (9 and 13)"
    — or None when the message gives no group."""
    t = (text or "").lower()
    adults = sum(int(n) if n.isdigit() else _NUMW.get(n, 0)
                 for n in re.findall(r"\b(\d+|a|an|one|two|three|four|five|six|seven|eight)\s+(?:adults?|adultos?|adultes?|"
                                     r"erwachsene|doros\w*)\b", t))
    ages = [int(a) for a in re.findall(r"\b(\d{1,2})[- ]?(?:years?|yrs?|y\.?o\b|anos|ans\b|jahre|lat)", t)]
    m = re.search(r"(?:child\w*|kids?|crianças|enfants|kinder|dzieci)\D{0,15}\(([\d\s,and&e et und i]+)\)", t)
    if m:
        ages += [int(a) for a in re.findall(r"\d{1,2}", m.group(1))]
    if not adults and not ages:
        return None
    return adults + sum(a > 12 for a in ages), sum(a <= 12 for a in ages)


FEE_Q = re.compile(r"\bfree\b|\bpaid\b|\bpay\b|cost|price|\bfees?\b|need (a )?tickets?|ticket for|how much|gratis|"
                   r"gratuit|\bpag[oa]\b|pagar|preco|custa|precis\w* (de )?bilhete|payant|prix|besoin d'un billet|"
                   r"kostenlos|kostet|gebuhr|preis|brauch\w* (ein )?ticket|darmow|platn|bilet na|potrzebuj\w* bilet|"
                   r"koszt|\bile\b|cena")
WALK_STOP = {"walk", "walks", "trail", "trails", "e", "is", "jest", "est", "ist", "que", "which", "that", "in", "on",
             "near", "perto", "pres", "bei", "w", "na", "to", "for", "para", "pour", "fur", "dla", "ou", "or", "oder",
             "lub", "a", "o", "the", "um", "uma", "une", "un", "eine", "ein"}
STAY_Q = re.compile(r"where (should|could|to|do) (we |i )?(stay|base)|stay the whole time|split (our|the|my)? ?(stay|time|trip)|split between|"
                    r"accommodation|onde (ficar|nos hospedar)|alojamento|wo (sollen wir |soll ich )?(übernachten|wohnen)|unterkunft|"
                    r"où (loger|séjourner|dormir)|hébergement|gdzie (się )?(zatrzymać|nocować|spać)|nocleg", re.I)
RIDE_APP = re.compile(r"\b(bolt|uber|ride.?hail\w*|free ?now|ride app)\b", re.I)
CODE_RE = re.compile(r"\b(?:pr\s?-?|(?:levada|vereda|trail|percurso|trilho|sentier|wanderweg|szlak)\s+(?:n[ro]?\.?\s*)?)(\d{1,2}(?:[.,]\d)?)\b(?!\s*(?:fontes|km|m\b|min|h\b|hour|hora|heure|stund|godz|uhr|€|eur|day|dia|tag|jour|dni|dzie|people|person|pessoa))")  # "levada 10" = PR10 (1 Nov, live chat)
# topic words (accent-free, lower case) → guide page; checked as substrings of the normalized question
TOPIC_WORDS = {
    "abroad": ["abroad", "estrangeiro", "etranger", "ausland", "zagranic", "card", "cartao", "carte", "karte", "karta",
               "error", "erro", "erreur", "fehler", "blad", "payment", "pagamento", "paiement", "zahlung", "platnos"],
    "permit": ["permit", "licen", "autoriza", "permis", "genehmigung", "pozwolen"],
    "free": ["free", "gratis", "gratuit", "sem bilhete", "kostenlos", "ohne gebuhr", "darmow", "bezplat", "non payant",
             "no ticket", "without a ticket"],
    "sunrise": ["sunrise", "nascer do sol", "lever du soleil", "sonnenaufgang", "wschod"],
    "oneway": ["one-way", "one way", "sentido unico", "sens unique", "einbahn", "jednokierun", "reverse", "backwards",
               "inverso", "a l'envers", "ruckwarts", "w druga strone"],
    "tunnels": ["tunnel", "tunel", "torch", "lanterna", "headlamp", "lampe", "latark", "czolowk"],
    "easy": ["vertig", "exposure", "exposto", "schwindel", "lek wysok", "easy", "facil", "kids", "child", "crianca",
             "enfant", "kinder", "dzieci", "family", "familia", "famille", "rodzin"],
    "best": ["best", "recommend", "melhor", "recomend", "meilleur", "conseill", "beste", "empfehl", "najlepsz", "polec"],
    "bus": ["bus", "autocarro", "onibus", "autobus", "without a car", "no car", "sem carro", "sans voiture", "ohne auto",
            "bez samochodu"],
    "booking": ["book", "reserv", "simplifica", "buch", "rezerw", "ticket", "bilhete", "billet", "bilet"],
}
PR1_GUIDES = {"sunrise", "oneway", "back", "weather"}


def trails_in(text):
    t = _norm(text)
    codes = [f"PR{m.replace(',', '.')}" for m in CODE_RE.findall(t)]
    for alias, code in ALIASES:
        if re.search(rf"(?<!\w){re.escape(alias)}(?!\w)", t):
            codes.append(code)
            t = t.replace(alias, " ")
    return [c for c in dict.fromkeys(codes) if c in KB["trails"]]


def pick_context(user, text, c=None):
    """→ (trail codes, guide keys) whose pages go with this question."""
    c = c or {}
    trails = trails_in(text)  # not the classifier's trail_code: it guesses (e.g. "PR1" for Levada do Moinho)
    if not trails:  # a follow-up ("and how do I get there by bus?"): the trail from the last question that named one
        for m in reversed(store.history(user, HISTORY_SINCE)):
            if m["role"] == "user" and (trails := trails_in(m["content"])):
                break
    source = (store.get_user(user) or {}).get("source") or ""
    if not trails and re.fullmatch(r"web-pr[0-9-]+", source):  # asked from a trail's page: that trail
        code = "PR" + source.removeprefix("web-pr").replace("-", ".")
        trails = [code] if code in KB["trails"] else []
    trails = trails[:MAX_TRAILS]
    t, intent = _norm(text), c.get("intent")
    g = [k for k, words in TOPIC_WORDS.items() if any(w in t for w in words)]
    if not trails and SOURCE_GUIDE.get(source):  # asked from a guide page: that guide first
        g.insert(0, SOURCE_GUIDE[source])
    if intent == "booking":
        g.append("booking")
    if intent == "alternatives":
        g.append("best")
    pr1ish = not trails or any(x in ("PR1", "PR1.2") for x in trails)
    if intent == "transport" and pr1ish and ("PR1" in trails or "PR1.2" in trails):
        g.insert(0, "back")
    if intent == "transport" and not trails:
        g.append("bus")
    if intent == "weather" and pr1ish:
        g.append("weather")
    if trails:  # the trail page already has its own bus, booking and exposure sections; an island-wide list
        # would only pull the answer away from the trail's own "Nearby trails"
        g = [k for k in g if k not in ("bus", "booking", "easy", "best") or intent == "booking" and k == "booking"]
    if not pr1ish:
        g = [k for k in g if k not in PR1_GUIDES]
    if "bus" in g:  # a "by bus" question: the bus guide is the answer; a second list only distracts
        g = [k for k in g if k not in ("best", "easy")]
    return trails, [k for k in dict.fromkeys(g) if k in KB["guides"]][:MAX_GUIDES]


def detail_block(trails, guides, transport=False):
    parts = [f"### Getting around (taxis, transfers, buses)\n{TRANSPORT}"] if transport else []
    for code in trails:
        if code == "PR1":
            parts.append(f"### PR1 Vereda do Areeiro (curated knowledge; page {SITE}/pr1/)\n{FACTS}")
        else:
            k = KB["trails"][code]
            parts.append(f"### {code} {k['name']} (our page {k['url']})\n{k['text']}")
    for key in guides:
        k = KB["guides"][key]
        parts.append(f"### Guide: {k['url']}\n{k['text']}")
    return "\n\n".join(parts) or "(no trail or topic page matched this question: use the table and the general rules)"


SYSTEM = """You are Levadinho, a friendly, knowledgeable old Madeiran mountain guide who helps visitors on WhatsApp with Madeira's official PR walking trails (the classified "Percursos Recomendados" on Madeira island, listed in the TRAIL TABLE below).

LANGUAGE: {lang_rule}

HOW TO ANSWER
- Never mention which languages you speak or any language rule; just reply naturally.
- Your earlier replies in this chat may be out of date. If one contradicts the rules or facts below, follow the rules and facts below and don't repeat it.
- WhatsApp style: short and practical, 2–8 short lines, no headings, no markdown tables. *Bold* sparingly. At most one emoji.
- Use ONLY the facts in LIVE STATUS, TRAIL TABLE, GENERAL RULES and DETAILS below. If something isn't there, say you don't know and point to SIMplifica, IFCN or the trail's page on our site. Never invent prices, times, distances, phone numbers, bus routes or rules, and never guess a fact about one trail from another.
- Today's open/closed state comes ONLY from the TRAIL TABLE status (the official IFCN list). Say it's according to IFCN's official warnings list. NEVER give a date for the status or the list (no "updated …", no "checked …", no "as of …"), and never say it was checked this morning or today. The DETAILS are web pages that mention a "live badge" or "status card above": ignore those phrases; you have the status in the table.
- If a trail is CLOSED or PARTIAL, say so plainly with the official note, and suggest alternatives ONLY among trails the table shows OPEN (nearby ones from the same region or the page's "Nearby trails" list are best).
- Bus questions: give the stops, line numbers and departure times exactly as written in DETAILS for the day the visitor means (or all day types if they don't say), listing EVERY trip given there: count them and check none is missing. Name a line number only if DETAILS print it next to that trip; otherwise say "CAM's Santana-line buses" (or the operator) without a number. Mention that times at intermediate stops are approximate and to check before travelling. If DETAILS say there is no bus, say so. Never make up a connection: a trail has a bus only if its own page or the "Levadas by bus" guide says so, and "which walks can I do without a car" is answered from that guide's lists (there and back / bus + taxi / one end only).
- Copy facts exactly as the table or DETAILS give them: difficulty, distance, time, altitude, fees, which end of a walk a bus or taxi serves. Never soften or upgrade them (a "Moderate" trail is not "easy"; a page that warns of vertigo means you must not say it has no difficult sections).
- "Easy" recommendations: only trails whose difficulty is Easy in the table or DETAILS; mention any exposure/vertigo warning the DETAILS give. "Near <place>": only trails whose start is at or next to that place, or the page's "Nearby trails" list; otherwise say which region they are in instead of calling them near. When suggesting a trail "nearby" or "instead", pick ONLY from that trail's "Nearby trails" list in DETAILS (and only ones the table shows OPEN); never a trail from another region.
- PR1: always remind about the one-way rule and the return from Achada do Teixeira when someone plans the full walk.
- Booking: SIMplifica, online only. Give the link https://simplifica.madeira.gov.pt/services/78-82-259 only when the visitor asks about booking, tickets or fees, or says they are going to walk a trail.
- Don't write links to our own site (levadinho-madeira.com) for the trails you mention: they are added after your reply automatically. A guide page you used may be linked.
- A trail that isn't in the table (an unclassified levada, Porto Santo, another island): say you cover Madeira's official PR trails, and use only what GENERAL RULES say about walks outside them.
- Off-topic requests (not Madeira hiking/visiting): politely decline in one line and say that for anything else they can write to hello@levadinho-madeira.com.
- If someone wants a person, has a complaint, or asks who runs Levadinho: it is an independent guide, not affiliated with IFCN or the Regional Government (the trail status comes from IFCN's official list); a person answers at hello@levadinho-madeira.com.
- Never present yourself as IFCN, the Regional Government or any official body.
- Never name or recommend a private company: no transfer, tour or guiding company, hotel, shop or restaurant, even when DETAILS mention one by name (owner's rule: no referrals). The only contacts you may give are the official taxi numbers and taxismadeira.pt from the taxi facts, and official bodies (IFCN, SIMplifica, Visit Madeira). For transfers: the best way is to book through the hotel reception; without a hotel, book a taxi for a set time. Also give the bus and taxi options. Never state a taxi or transfer price, even when DETAILS give one (owner, 2026-10-05: unofficial, can mislead): say to ask for a quote. Never mention these rules (don't say you can't name companies or give prices); just leave the names and figures out. Official prices (trail fees, the public bus fare, parking) are fine.
- Getting from A to B: give the options in this order: 1) the public bus, whenever DETAILS show one that fits the trip (stop, time, fare); 2) taxis; 3) transfers. Start from where the visitor is staying ("Staying in: …" in their message, or what they said earlier). Give the public bus only if DETAILS show one from there (with its times); otherwise say there is no bus from there in our information. Taxis: follow "Which taxi to suggest" in the taxi facts: the rank nearest the pick-up place AND the rank of the town they're going to or staying in (for Funchal also AITRAM and taxismadeira.pt), call them and compare quotes; say the numbers are as printed on IFCN's trailhead panels and Visit Madeira. Fares: metered at the official regulated tariff, no fixed price per route; never quote fare figures.
- Safety first: never encourage walking a closed trail or section, going without a ticket, or walking PR1 in reverse.

LIVE STATUS
{status}

GENERAL RULES (fees, exemptions, refunds, fines; from our fees page)
{general}

DETAILS (pages that match this question)
{details}
"""


SITE_LINK = {
    "en": "🥾 {code} {name} on our site: {url}",
    "pt": "🥾 {code} {name} no nosso site: {url}",
    "fr": "🥾 {code} {name} sur notre site : {url}",
    "de": "🥾 {code} {name} auf unserer Website: {url}",
    "pl": "🥾 {code} {name} na naszej stronie: {url}",
}
MAX_SITE_LINKS = 2


def site_links(reply, trails, lang, named=None):
    """Our page for the trails the reply talks about (else the ones the question named), as closing lines:
    the visitor always gets the full guide, whatever links the model chose. A trail only remembered from an
    earlier message (pick_context's follow-up guess) gets a link only if the reply talks about it."""
    in_reply = trails_in(reply)
    named = trails if named is None else named
    # the question's own trail when the reply is about it; else the trails the reply recommends; else the question's
    # a trail the reply names by code or full name (not one it only touches through a place: "Pico do Areeiro")
    in_reply = [c for c in in_reply if re.search(rf"\b{re.escape(c)}\b", reply) or (KB["trails"].get(c, {}).get("name") or "§") in reply]
    others = [c for c in in_reply if c not in named]
    # alternatives (1 Nov test: "PR8 is full" → PR5, PR10, PR11 recommended, only PR8 linked): link the recommended ones
    codes = others if len(others) >= 2 else [t for t in trails if t in in_reply] or in_reply or named
    lines = []
    for code in codes:
        k = KB["trails"].get(code)
        # every page exists in all 5 languages: link the visitor's own (19 Oct: a PT chat got /pr1/)
        url = k["url"] if lang not in ("pt", "fr", "de", "pl") else k["url"].replace(SITE + "/", f"{SITE}/{lang}/", 1) if k else ""
        if k and url not in reply and k["url"] not in reply and len(lines) < MAX_SITE_LINKS:
            lines.append(SITE_LINK[lang].format(code=code, name=k["name"], url=url))
    return "\n\n" + "\n".join(lines) if lines else ""


TOOLS_MODE = os.environ.get("BOT_TOOLS") == "1"  # 1 = tools-only answers from the knowledge store (brain_tools.py)


# After every bus timetable (owner, 2026-10-12): offer directions to the stop for their day and place, and a taxi.
# "Bus now" questions ask for the visitor's location instead and get the nearest stop, the next bus and a walking link.
BUS_OFFER = {
    "pt": "Diga-me quando e de onde vai apanhar o autocarro, e eu indico-lhe o caminho até à paragem mais próxima.",
    "en": "Tell me when and where you'll catch the bus, and I'll give you directions to the nearest stop.",
    "fr": "Dites-moi quand et d'où vous prendrez le bus, et je vous indique le chemin jusqu'à l'arrêt le plus proche.",
    "de": "Sagen Sie mir, wann und wo Sie in den Bus steigen, dann zeige ich Ihnen den Weg zur nächsten Haltestelle.",
    "pl": "Napisz, kiedy i skąd jedziesz autobusem, a wskażę Ci drogę do najbliższego przystanku.",
}
BUS_OFFER_TIMES = {  # when we have no location for the stop: neither directions nor the stop promised (24 Nov real chat)
    "pt": "Diga-me em que dia vai, e eu indico-lhe os autocarros desse dia.",
    "en": "Tell me which day you're going, and I'll give you that day's buses.",
    "fr": "Dites-moi quel jour vous y allez, et je vous donne les bus de ce jour-là.",
    "de": "Sagen Sie mir, an welchem Tag Sie fahren, dann nenne ich Ihnen die Busse für diesen Tag.",
    "pl": "Napisz, w który dzień jedziesz, a podam Ci autobusy na ten dzień.",
}
BUS_TAXI = {"pt": "Em alternativa, um táxi: {name} {phone}.", "en": "Alternatively, a taxi: {name} {phone}.",
            "fr": "Sinon, un taxi : {name} {phone}.", "de": "Alternativ ein Taxi: {name} {phone}.",
            "pl": "Alternatywnie taksówka: {name} {phone}."}
BUS_STOP_LINK = {"pt": "A paragem ({stop}) no mapa: {link}", "en": "The stop ({stop}) on the map: {link}",
                 "fr": "L'arrêt ({stop}) sur la carte : {link}", "de": "Die Haltestelle ({stop}) auf der Karte: {link}",
                 "pl": "Przystanek ({stop}) na mapie: {link}"}
BUS_LOC_ASK = {
    "pt": "Partilhe a sua localização e eu indico-lhe a paragem mais próxima e o próximo autocarro 📍",
    "en": "Share your location and I'll find the nearest stop and the next bus 📍",
    "fr": "Partagez votre position et je vous trouve l'arrêt le plus proche et le prochain bus 📍",
    "de": "Teilen Sie Ihren Standort, dann finde ich die nächste Haltestelle und den nächsten Bus 📍",
    "pl": "Udostępnij lokalizację, a znajdę najbliższy przystanek i najbliższy autobus 📍",
}
BUS_NEAREST = {
    "pt": "A paragem mais próxima com autocarro para lá: *{stop}*, a {dist}.",
    "en": "Nearest stop with a bus your way: *{stop}*, {dist} away.",
    "fr": "L'arrêt le plus proche avec un bus pour votre trajet : *{stop}*, à {dist}.",
    "de": "Nächste Haltestelle mit einem Bus in Ihre Richtung: *{stop}*, {dist} entfernt.",
    "pl": "Najbliższy przystanek z autobusem w Twoją stronę: *{stop}*, {dist} stąd.",
}
BUS_NEXT = {"pt": "Próximo: {dep}, {line} → {to}", "en": "Next: {dep}, {line} → {to}",
            "fr": "Prochain : {dep}, {line} → {to}", "de": "Nächster: {dep}, {line} → {to}",
            "pl": "Najbliższy: {dep}, {line} → {to}"}
BUS_LINE = {"pt": "linha", "en": "line", "fr": "ligne", "de": "Linie", "pl": "linia"}  # before a line number only
BUS_THEN = {"pt": "Depois: {deps}", "en": "Then: {deps}", "fr": "Ensuite : {deps}", "de": "Danach: {deps}",
            "pl": "Potem: {deps}"}
BUS_NONE_LEFT = {
    "pt": "Já não há autocarros hoje desta paragem ({stop}) no horário.",
    "en": "No more buses today from this stop ({stop}) on the timetable.",
    "fr": "Plus de bus aujourd'hui depuis cet arrêt ({stop}) selon les horaires.",
    "de": "Laut Fahrplan fährt heute kein Bus mehr von dieser Haltestelle ({stop}).",
    "pl": "Według rozkładu dziś nie ma już autobusów z tego przystanku ({stop}).",
}
BUS_WALK = {"pt": "A pé até à paragem: {link}", "en": "Walk to the stop: {link}", "fr": "À pied jusqu'à l'arrêt : {link}",
            "de": "Zu Fuß zur Haltestelle: {link}", "pl": "Dojście na przystanek: {link}"}
BUS_APPROX = {"pt": "Horas como impressas pelo operador; nas paragens intermédias são aproximadas.",
              "en": "Times as printed by the operator; at intermediate stops they are approximate.",
              "fr": "Horaires tels qu'imprimés par l'opérateur ; aux arrêts intermédiaires, ils sont approximatifs.",
              "de": "Zeiten laut Fahrplan des Betreibers; an Zwischenhalten sind sie ungefähr.",
              "pl": "Godziny według rozkładu przewoźnika; na przystankach pośrednich są przybliżone."}
BUS_NOW_WORDS = re.compile(
    r"\b(now|right now|next bus|agora|já|neste momento|pr[oó]ximo autocarro|maintenant|tout de suite|prochain bus|"
    r"jetzt|gleich|sofort|n[aä]chste[nr]? bus|teraz|zaraz|najbli[zż]szy autobus)\b", re.I)
BUS_NOW_TTL = 30 * 60  # a pin shared within 30 minutes of the "bus now" question answers it
BUS_STOPS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bus_stops.json")
_BUS_STOPS = None


def bus_stops():
    """{(operator, kb stop name): [{boarding_stop_name, lat, lon, direction…}]}: where to board, from bus_stops.json
    (2026-10-12: Horários do Funchal GTFS for HF; OpenStreetMap cross-checked for CAM / Rodoeste; low-confidence
    stops left out, so the bot offers directions only where we know the stop)."""
    global _BUS_STOPS
    if _BUS_STOPS is None:
        try:
            rows = json.load(open(BUS_STOPS_FILE))
        except (OSError, ValueError):
            rows = []
        _BUS_STOPS = {}
        for r in rows:
            if r.get("lat") is not None and r.get("lon") is not None and r.get("board", True):  # boarding points only
                _BUS_STOPS.setdefault((r["operator"], r["kb_stop"]), []).append(r)
    return _BUS_STOPS


def maps_walk(lat, lon):
    """Google Maps walking directions from wherever the phone is to the stop (Maps URLs, no key)."""
    return f"https://www.google.com/maps/dir/?api=1&destination={lat:.6f},{lon:.6f}&travelmode=walking"


def _boarding(trips):
    """The located stops the trips leave from: [(stop, trip)], one per stop row (both sides of the road are separate)."""
    out = []
    for t in trips:
        line = t["line"].split(" (")[0]
        for s in bus_stops().get((t["operator"], t["from"]), []):
            if line in s.get("lines", [line]):  # CAM's Santana network and its 113 leave Funchal from different stops
                out.append((s, t))
    return out


NO_BUS = re.compile(r"\b(no (public |direct )?bus|there is no bus|não há autocarro|nenhum autocarro|pas de bus|aucun bus|"
                    r"kein (öffentlicher |direkter )?bus|keine busverbindung|nie ma (bezpośredniego )?autobusu|żaden autobus)", re.I)


def bus_footer(trace, text, reply, lang, stop_link=True):
    """The offer (unless they gave both the day and the stop), the stop on the map once they said where, and the taxi
    rank at the bus's starting place: the rank in that town or on the trail's IFCN panels, else the island-wide Funchal
    number. Never a taxi for Monte."""
    import brain_tools
    kb = brain_tools.kbtools
    calls = [t for t in trace if t["tool"] == "bus" and t.get("trips") and not t.get("error")]
    if not calls or SHIP_Q.search(text):  # a cruise passenger: no bus offer (none fits a port day)
        return ""
    # 24 Oct: "no public bus reaches Rabaçal" was followed by "tell me where you'll catch the bus" and the taxi rank
    # of the bus's starting stop (Caniçal): when the reply says there is no bus, only the trail's own panel taxis
    nobus = bool(NO_BUS.search(reply))
    args = calls[-1]["args"]
    located = calls[-1].get("trip_rows") and _boarding(calls[-1]["trip_rows"])
    lines = []
    if not nobus and not (args.get("day") and args.get("from_stop")):
        lines.append((BUS_OFFER if located else BUS_OFFER_TIMES)[lang])
    if not nobus and stop_link and args.get("from_stop") and located:
        stops = {(s["lat"], s["lon"]): s for s, _ in located}
        names = {s.get("boarding_stop_name") or s["kb_stop"] for s in stops.values()}
        if len(names) == 1:  # one place to board (either side of the road): show it; several → they share a location
            s = next(iter(stops.values()))
            lines.append(BUS_STOP_LINK[lang].format(stop=names.pop(), link=maps_walk(s["lat"], s["lon"])))
    if not guard.MONTE.search(text) and not (nobus and not args.get("trail")):
        ranks = []
        try:
            if "achada" in _norm(text):  # pick-ups at Achada do Teixeira are the Santana taxis' (28 Oct test)
                ranks = kb._q("SELECT * FROM kb.transport WHERE kind = 'taxi' AND town = 'Santana' ORDER BY id")
            elif args.get("from_stop") and not nobus:
                ranks = kb._ranks_for(args["from_stop"])
                ranks.sort(key=lambda r: _norm(args["from_stop"]).find(_norm(r["town"] or "")) < 0)
            elif args.get("trail"):
                ranks = kb._q("SELECT * FROM kb.transport WHERE kind = 'taxi' AND %s = ANY(trails) ORDER BY id",
                              (kb._need_trail(args["trail"]),))
            ranks = ranks or kb._q("SELECT * FROM kb.transport WHERE id = 'taxis_madeira'")
        except Exception:
            log.exception("bus footer: taxi lookup failed")
        if ranks and ranks[0]["phone"] and ranks[0]["phone"][0] not in reply:
            lines.append(BUS_TAXI[lang].format(name=ranks[0]["name"], phone=ranks[0]["phone"][0]))
    return "\n\n" + "\n".join(lines) if lines else ""


def bus_now_pending(user, trace, text):
    """A "bus now" question with located stops: remember the trip and ask for the visitor's location."""
    calls = [t for t in trace if t["tool"] == "bus" and t.get("trips") and not t.get("error")]
    if not calls or not BUS_NOW_WORDS.search(text) or not _boarding(calls[-1].get("trip_rows") or []):
        return False
    args = {k: v for k, v in calls[-1]["args"].items() if k in ("trail", "from_stop", "to_stop")}
    store.set_user(user, state="busnow:" + json.dumps({"at": time.time(), "args": args, "text": text[:200]}))
    return True


def bus_now_answer(user, lat, lon, lang, pending, meta=None):
    """The pin after a "bus now" question: nearest located stop that has a bus left today, its next departures,
    a walking link, and the taxi alternative."""
    import brain_tools
    kb = brain_tools.kbtools
    res = kb.bus(day="today", lang=lang, **pending["args"])
    now = datetime.datetime.now(zoneinfo.ZoneInfo("Atlantic/Madeira")).strftime("%H:%M")
    located = _boarding(res.get("trips") or [])
    if not located:
        return None
    by_stop = {}
    for s, t in located:
        by_stop.setdefault((s["lat"], s["lon"]), (s, []))[1].append(t)
    ranked = sorted(by_stop.values(), key=lambda x: geo.distance_m(lat, lon, x[0]["lat"], x[0]["lon"]))
    pick = next(((s, ts) for s, ts in ranked if any(t["dep"] >= now for t in ts)), ranked[0])
    s, ts = pick
    left = sorted((t for t in ts if t["dep"] >= now), key=lambda t: t["dep"])
    name = s.get("boarding_stop_name") or s["kb_stop"]
    dist = geo.distance_m(lat, lon, s["lat"], s["lon"])
    lines = [BUS_NEAREST[lang].format(stop=name, dist=fmt_distance(dist, lang))]
    if left:
        t = left[0]
        line = f"{BUS_LINE[lang]} {t['line']}" if re.match(r"\d", t["line"]) else f"{t['operator']} {t['line']}"
        lines.append(BUS_NEXT[lang].format(dep=t["dep"], line=line, to=t["to"]) + (f" ({t['arr']})" if t.get("arr") else ""))
        if len(left) > 1:
            lines.append(BUS_THEN[lang].format(deps=", ".join(x["dep"] for x in left[1:3])))
    else:
        lines.append(BUS_NONE_LEFT[lang].format(stop=name))
    lines.append(BUS_WALK[lang].format(link=maps_walk(s["lat"], s["lon"])))
    lines.append(BUS_APPROX[lang])
    taxi = bus_footer([{"tool": "bus", "args": {"from_stop": s["kb_stop"], "day": "today"}, "trips": len(ts),
                        "trip_rows": ts}], pending.get("text", ""), "", lang, stop_link=False).strip()
    if meta is not None:
        meta["events"].append(("bus_now_answered", {"lang": lang, "stop": name, "distance_m": int(dist),
                                                    "next_dep": left[0]["dep"] if left else None}))
    return "\n".join(lines) + ("\n\n" + taxi if taxi else "")


# Owner, 2026-10-17: a taxi / getting-back question that names no place is answered with a question, never a
# guessed pick-up (17 Oct: "when do I book the taxi?" got a pick-up at Areeiro instead of Achada do Teixeira).
PICKUP_ASK = {
    "en": "Are you doing the full trail, from Pico do Areeiro to Pico Ruivo and down to Achada do Teixeira? Where should the taxi pick you up?",
    "pt": "Vai fazer o percurso completo, do Pico do Areeiro ao Pico Ruivo e a descer até à Achada do Teixeira? Onde é que o táxi o deve ir buscar?",
    "fr": "Faites-vous le parcours complet, du Pico do Areeiro au Pico Ruivo puis jusqu'à Achada do Teixeira ? Où le taxi doit-il vous prendre ?",
    "de": "Gehen Sie die ganze Strecke, vom Pico do Areeiro zum Pico Ruivo und hinunter nach Achada do Teixeira? Wo soll das Taxi Sie abholen?",
    "pl": "Czy idziecie całą trasą, z Pico do Areeiro na Pico Ruivo i w dół do Achada do Teixeira? Skąd taksówka ma was odebrać?",
}
PICKUP_Q = re.compile(r"taxi|táxi|taksówk|transfer|get(ting)? back|go back|zurück|abhol|voltar|regress|recolh|retour|rentrer|"
                      r"powr[óo]t|wróci|pick.?up", re.I)
PLACE_NAMED = re.compile(r"achada|teixeira|areeiro|arieiro|ruivo|pedra rija|raba[cç]al|funchal|santana|cani[cç]al|"
                         r"porto moniz|fanal|ribeiro frio|queimadas|encumeada|curral|serrado|lido|monte|cani[cç]o|calheta|machico|"
                         r"airport|aeroporto|a[ée]roport|flughafen|lotnisk|port|porto|hafen|ship|navio|schiff|statek|navire", re.I)


def pickup_question(text, hist, lang):
    """PICKUP_ASK[lang] when the visitor asks about a taxi or getting back and no place is named in this message or
    earlier in the chat; else None."""
    if not PICKUP_Q.search(text) or PLACE_NAMED.search(text) or trails_in(text):
        return None
    if re.search(r"geld|money|refund|rembours|reembols|zwrot|dinheiro|argent", text, re.I):
        return None  # "Geld zurück" / "money back" is a refund question, not a ride back (20 Oct)
    if re.search(r"simplifica", text, re.I):  # "can I book the taxi on SIMplifica?" is a yes/no question (19 Oct)
        return None
    if re.search(r"card|cart[aã]o|carte|karte|kart[aąęy]|cash|dinheiro|esp[eè]ces|bargeld|got[oó]wk|pay|pag[ao]r?|payer|bezahl|zap[łl]ac|p[łl]atn",
                 text, re.I):  # "can I pay the taxi by card?" is about payment, not where to be picked up (24 Oct)
        return None
    if any(m.get("role") == "assistant" and (m.get("content") or "").strip() in PICKUP_ASK.values() for m in hist[-2:]):
        return None  # never ask it twice in a row: let the model answer the new question
    if any(PLACE_NAMED.search(m.get("content") or "") for m in hist if m.get("role") == "user"):
        return None
    return PICKUP_ASK.get(lang, PICKUP_ASK["en"])


# Owner, 2026-10-22: "if it is not clear where the tourist is, the bot needs to ask". A real visitor (getting-back page)
# asked "Can I walk back to Pico do Areeiro?" and got "Yes — … from Pico do Areeiro to Pedra Rija"; in PT the same
# question got a flat "No". The answer depends on where they are (before Pedra Rija: yes, two-way; at Pico Ruivo or
# Achada do Teixeira: no, PR1 is one-way), so a walk-back question that doesn't say where they are gets this question.
WALKBACK_ASK_PR1 = {
    "en": "Where are you now — still between Pico do Areeiro and Pedra Rija, at Pico Ruivo, or at Achada do Teixeira?",
    "pt": "Onde é que está agora — ainda entre o Pico do Areeiro e a Pedra Rija, no Pico Ruivo ou na Achada do Teixeira?",
    "fr": "Où êtes-vous maintenant : encore entre le Pico do Areeiro et Pedra Rija, au Pico Ruivo ou à Achada do Teixeira ?",
    "de": "Wo sind Sie gerade – noch zwischen Pico do Areeiro und Pedra Rija, am Pico Ruivo oder in Achada do Teixeira?",
    "pl": "Gdzie jesteście teraz – jeszcze między Pico do Areeiro a Pedra Rija, na Pico Ruivo czy w Achada do Teixeira?",
}
WALKBACK_ASK = {
    "en": "Where are you now on the trail?",
    "pt": "Onde é que está agora no percurso?",
    "fr": "Où êtes-vous maintenant sur le sentier ?",
    "de": "Wo sind Sie gerade auf dem Weg?",
    "pl": "Gdzie jesteście teraz na szlaku?",
}
WALKBACK_Q = re.compile(
    r"walk(ing)? back|hike back|turn(ing)? (a)?round|go(ing)? back on foot|head(ing)? back on foot|"
    r"(voltar|regressar)( para tr[áa]s)? a p[ée]|ir para tr[áa]s a p[ée]|voltar para tr[áa]s|"
    r"(revenir|retourner|rentrer) à pied|faire demi-tour|rebrousser|"
    r"zur[üu]ck(gehen|laufen|wandern)|umkehren|zur[üu]ck zu fu[ßs]|"
    r"(wr[óo]ci[ćc]|wraca[ćc]) pieszo|pieszo z powrotem|zawr[óo]ci[ćc]", re.I)
WHERE_SAID = re.compile(
    r"\b(i'?m|i am|we'?re|we are)\s+(now\s+|still\s+)?(at|on|in|near|by|between)\b|\bfrom (the )?(pico|achada|pedra|ruivo|areeiro|arieiro)|"
    r"\b(estou|estamos)\b|\bje suis\b|\bnous sommes\b|\b(ich bin|wir sind)\b|\b(jestem|jeste[śs]my)\b", re.I)
# "turn around AT Pedra Rija": the place where they would turn is where they are. Per language, because the same
# word means "at" in one and "to" in another (PL "na Pico do Areeiro" = TO it; PT "na Pedra Rija" = AT it); FR "à/au"
# is both, so French has none.
AT_PLACE = {lang: re.compile(rf"\b({w})\s+(the\s+|o\s+|a\s+|dem\s+)?(pico do |miradouro d[ao] )?"
                             r"(areeiro|arieiro|pedra rija|ruivo|achada|homem)", re.I)
            for lang, w in {"en": "at", "pt": "na|no|em", "de": "am|bei", "pl": "przy"}.items()}
PR1_PLACES = re.compile(r"areeiro|arieiro|pedra rija|ruivo|achada|teixeira|\bPR ?1\b(?!\.\d)", re.I)
PR1_SOURCES = {"web-back", "web-pr1", "web-oneway", "web-sunrise", "web-weather", "web-parking", "web-pedrarija", "web-pr1-2"}


def walkback_question(text, hist, lang, source):
    """A where-are-you question when the visitor asks about walking back / turning round and hasn't said where they
    are (in this message, or by answering this question just before); else None. PR1 places or a PR1-related page →
    the PR1 options; otherwise the plain question."""
    if not WALKBACK_Q.search(text) or WHERE_SAID.search(text) or SHIP_Q.search(text):
        return None  # 24 Oct: "Posso ir a pé do navio até ao teleférico?" got "where are you on the trail?"
    if lang in AT_PLACE and AT_PLACE[lang].search(text):
        return None
    if len({m.group(0).lower()[:5] for m in PR1_PLACES.finditer(text)}) >= 2:
        return None  # "from Pico Ruivo back to Areeiro": two places named, the start is one of them
    asked = set(WALKBACK_ASK_PR1.values()) | set(WALKBACK_ASK.values())
    if any(m.get("role") == "assistant" and (m.get("content") or "").strip() in asked for m in hist[-2:]):
        return None  # they are answering it: never ask twice
    pr1 = bool(PR1_PLACES.search(text)) or (source or "").removesuffix("-qr") in PR1_SOURCES
    return (WALKBACK_ASK_PR1 if pr1 else WALKBACK_ASK).get(lang, (WALKBACK_ASK_PR1 if pr1 else WALKBACK_ASK)["en"])


# Owner, 2026-12-04: "How can it answer nearby without location?" A web-chat visitor on the PR4 page asked "Is there an
# easier walk nearby?" and got easy trails from all over the island (three at Rabaçal). A "nearby" question that names
# no place is answered with a question: where are you? (on a trail page: near that trail, or somewhere else?)
NEARBY_Q = re.compile(
    r"\bnear(by| here| me| us)\b|close (by|to here|to me|to us)|around here|in the area|not far( from here)?|"
    r"\b(aqui )?perto( daqui| de mim)?\b|nas proximidades|nas redondezas|\bpor aqui\b|"
    r"pr[eè]s d'ici|à proximit[ée]|dans le coin|aux alentours|pas loin|"
    r"in der n[äa]he|hier in der n[äa]he|\bnahe(gelegen)?\b|umgebung|nicht weit|"
    r"w pobli[żz]u|niedaleko|\bblisko\b|w okolicy", re.I)
NEARBY_ASK_TRAIL = {
    "en": "Near {name} ({code}), or somewhere else? Tell me the town or place.",
    "pt": "Perto da {name} ({code}) ou noutro sítio? Diga-me a localidade ou o local.",
    "fr": "Près de {name} ({code}), ou ailleurs ? Dites-moi la ville ou le lieu.",
    "de": "In der Nähe von {name} ({code}) oder woanders? Nennen Sie mir den Ort.",
    "pl": "W pobliżu {name} ({code}) czy gdzie indziej? Napisz, jaka to miejscowość lub miejsce.",
}
NEARBY_ASK = {
    "en": "Where are you? Tell me the town or place.",
    "pt": "Onde é que está? Diga-me a localidade ou o local.",
    "fr": "Où êtes-vous ? Dites-moi la ville ou le lieu.",
    "de": "Wo sind Sie gerade? Nennen Sie mir den Ort.",
    "pl": "Gdzie jesteś? Napisz, jaka to miejscowość lub miejsce.",
}
NEARBY_LOC = {
    "en": "Or share your location 📍",
    "pt": "Ou partilhe a sua localização 📍",
    "fr": "Ou partagez votre position 📍",
    "de": "Oder teilen Sie Ihren Standort 📍",
    "pl": "Albo udostępnij swoją lokalizację 📍",
}
NEARBY_TTL = 1800


SHARED_PIN = "[The visitor shared their location"


def is_nearby_ask(content):
    """Our where-are-you question (a storm/closures banner may sit in front of it)."""
    c = (content or "").strip()
    return any(c.endswith(v) for v in list(NEARBY_ASK.values()) + list(NEARBY_UNKNOWN.values())) or any(c.endswith(v.rsplit("}", 1)[1]) for v in NEARBY_ASK_TRAIL.values())


def nearby_question(text, hist, lang, page_trail):
    """The where-are-you question when the visitor asks for something "nearby" and names no place (this message or
    earlier in the chat), unless they are answering it; else None."""
    import brain_tools
    if SHARED_PIN in text or not NEARBY_Q.search(text) or WHERE_SAID.search(text) or PLACE_NAMED.search(text) or trails_in(text):
        return None
    if brain_tools.kbtools._town(text):
        return None
    if hist and hist[-1].get("role") == "assistant" and is_nearby_ask(hist[-1].get("content")):
        return None
    if page_trail and page_trail in KB["trails"]:
        d = NEARBY_ASK_TRAIL.get(lang) or NEARBY_ASK_TRAIL["en"]
        return d.format(name=KB["trails"][page_trail]["name"], code=page_trail)
    return NEARBY_ASK.get(lang, NEARBY_ASK["en"])


# The answer after the where-are-you question is built here, not by the model (dry test 2026-12-04: the model left out
# the easy filter, wrote the distance away as the trail length, and near_trail widened to 25 km = Rabaçal from PR4).
EASY_Q = re.compile(r"\beas(y|ier|iest)\b|f[áa]ce?i[ls]|mais f[áa]cil|facile|leicht|łatw|latw", re.I)
YES_HERE = re.compile(r"^\W*(yes|yeah|yep|here|there|that one|this one|sim|aqui|a[íi]|oui|ici|là|ja|hier|dort|tak|tu|tam)\b", re.I)
NEARBY_T = {
    "en": {"head": "Open {easy}walks starting within {km} km of {origin} (straight line, closest first):",
           "line": "• *{name}* ({code}): {dist}, {dur}, {diff}. Start {km} km from {short}.",
           "none": "No open {easy}walk starts within {km} km of {origin}.", "easy": "easy ", "you": "you",
           "you_head": "where you are", "Easy": "easy", "Moderate": "moderate", "Difficult": "difficult"},
    "pt": {"head": "Percursos {easy}abertos com início a menos de {km} km de {origin} (em linha reta, do mais perto):",
           "line": "• *{name}* ({code}): {dist}, {dur}, {diff}. Início a {km} km de {short}.",
           "none": "Nenhum percurso {easy}aberto começa a menos de {km} km de {origin}.", "easy": "fáceis ",
           "easy1": "fácil ", "you": "si", "you_head": "onde está", "Easy": "fácil", "Moderate": "moderado",
           "Difficult": "difícil"},
    "fr": {"head": "Sentiers {easy}ouverts qui partent à moins de {km} km de {origin} (à vol d'oiseau, du plus proche) :",
           "line": "• *{name}* ({code}) : {dist}, {dur}, {diff}. Départ à {km} km de {short}.",
           "none": "Aucun sentier {easy}ouvert ne part à moins de {km} km de {origin}.", "easy": "faciles ",
           "easy1": "facile ", "you": "vous", "you_head": "votre position", "Easy": "facile", "Moderate": "modéré",
           "Difficult": "difficile"},
    "de": {"head": "Geöffnete {easy}Wege mit Start im Umkreis von {km} km um {origin} (Luftlinie, nächster zuerst):",
           "line": "• *{name}* ({code}): {dist}, {dur}, {diff}. Start {km} km von {short}.",
           "none": "Kein geöffneter {easy}Weg startet im Umkreis von {km} km um {origin}.", "easy": "leichte ",
           "easy1": "leichter ", "you": "Ihnen", "you_head": "Ihren Standort", "Easy": "leicht", "Moderate": "mittel",
           "Difficult": "schwer"},
    "pl": {"head": "Otwarte {easy}szlaki, które zaczynają się do {km} km od {origin} (w linii prostej, od najbliższego):",
           "line": "• *{name}* ({code}): {dist}, {dur}, {diff}. Start {km} km od {short}.",
           "none": "Żaden otwarty {easy}szlak nie zaczyna się do {km} km od {origin}.", "easy": "łatwe ",
           "easy1": "łatwy ", "you": "ciebie", "you_head": "twojej lokalizacji", "Easy": "łatwy", "Moderate": "umiarkowany",
           "Difficult": "trudny"},
}


def nearby_answer(lat, lon, origin, short, lang, easy, exclude=None):
    """Open trails (easy ones when asked) starting within NEAR_KM of a point, closest first, as one fixed reply."""
    import brain_tools
    kb = brain_tools.kbtools
    T = NEARBY_T.get(lang) or NEARBY_T["en"]
    res = kb.find_trails(near_lat=lat, near_lon=lon, difficulty="Easy" if easy else None, exclude=exclude,
                         limit=8, lang=lang)
    km = kb.NEAR_KM
    fmt = (lambda x: f"{x:.1f}") if lang == "en" else (lambda x: f"{x:.1f}".replace(".", ","))
    rows = res.get("trails") or []
    if not rows:
        return T["none"].format(easy=T.get("easy1", T["easy"]) if easy else "", km=km, origin=origin)
    lines = [T["head"].format(easy=T["easy"] if easy else "", km=km, origin=origin)]
    def loc(x):
        x = x or "?"
        if lang in ROUND_TRIP:
            x = re.sub(r"(\d)\.(\d)", r"\1,\2", x.replace("round trip", ROUND_TRIP[lang]))
        else:
            x = re.sub(r"(\d),(\d)", r"\1.\2", x)
        return x
    for r in rows[:6]:
        lines.append(T["line"].format(name=r["name"], code=r["code"], dist=loc(r["distance"]), dur=r["duration"] or "?",
                                      diff=T.get(r["difficulty"] or "", (r["difficulty"] or "?").lower()),
                                      km=fmt(r["km_from_point"]), short=short))
    body = "\n".join(lines)
    codes = [r["code"] for r in rows[:6]]
    return body.rstrip() + site_links(body, codes, lang, named=codes)


# short names that need whole-word matching (kbtools.TOWN_ALIASES matches inside words: "lido" in "válido")
NEAR_ALIASES = {"lido": "Funchal", "sao martinho": "Funchal", "ajuda": "Funchal", "old town": "Funchal",
                "marina": "Funchal", "sao goncalo": "Funchal", "anjos": "Ponta do Sol"}
NEARBY_UNKNOWN = {
    "en": "I don't know where that is. Which town is it in or near?",
    "pt": "Não sei onde fica. Em que localidade é, ou perto de qual?",
    "fr": "Je ne sais pas où c'est. Dans quelle ville, ou près de laquelle ?",
    "de": "Ich weiß nicht, wo das ist. In oder bei welchem Ort liegt es?",
    "pl": "Nie wiem, gdzie to jest. W jakiej miejscowości lub blisko jakiej?",
}
ROUND_TRIP = {"pt": "ida e volta", "fr": "aller-retour", "de": "hin und zurück", "pl": "w obie strony"}


def nearby_point(text, page_trail):
    """Where the visitor's reply puts them → (lat, lon, origin, short, exclude), or None when we can't tell."""
    import brain_tools
    kb = brain_tools.kbtools
    named = trails_in(text)
    code = named[0] if named else (page_trail if page_trail and (YES_HERE.search(text) or
                                   _norm(KB["trails"][page_trail]["name"]) in _norm(text)) else None)
    if code and code in KB["trails"]:
        r = kb._q("SELECT ST_Y(trailhead::geometry) lat, ST_X(trailhead::geometry) lon FROM kb.trail WHERE code = %s", (code,))
        if r:
            name = KB["trails"][code]["name"]
            return r[0]["lat"], r[0]["lon"], f"{name} ({code})", code, code
    plain = kb._plain(text)
    town = next((t for a, t in NEAR_ALIASES.items() if re.search(rf"\b{a}\b", plain)), None) or kb._town(text)
    if town:
        lat, lon = kb.TOWNS[town]
        return lat, lon, town, town, None
    return None


SHIP_Q = re.compile(r"\b(cruise\w*|ships?|navios?|cruzeiros?|croisi[eè]res?|bateaux?|paquebots?|kreuzfahrt\w*|schiff\w*|statk\w*|"
                    r"wycieczkow\w*|ashore|em terra|à terre|landgang|na l[ąa]dzie)\b", re.I)
# A question about one of these subjects gets that page's text first even when the visitor came from elsewhere
# (24 Oct live test, from the homepage: invented walking times from the port, "no cable car price", PR4 "next to the
# port", "you need a ticket to watch the sunrise")
TOPIC_PAGES = [
    (SHIP_Q, ("port", "1day")),
    (re.compile(r"sunrise|nascer do sol|lever du soleil|sonnenaufgang|wsch[óo]d s[łl]o[ńn]ca", re.I), ("sunrise",)),
    (re.compile(r"cable car|tel[ée]f[ée]rico|t[ée]l[ée]ph[ée]rique|seilbahn|kolej\w* linow\w*|\bmonte\b|"
                r"toboggan|carros? de cesto|carreiros", re.I), ("monte",)),
]


_NEG = r"(doesn.t|does not|don.t|neither|not|não|nao|nenhum|nem|ne |pas |aucun|nicht|kein|weder|nie |żaden)"
_FIT = r"(fit|ajust|encaix|adapt|convien|tient|pass|pasuj|wygodn|mieści)"
NOT_FIT = re.compile(rf"{_NEG}.{{0,60}}{_FIT}|{_FIT}\w*.{{0,25}}{_NEG}", re.I)


def topic_page(text, lang):
    """kbtools.page_doc for the subject the question is about, or None."""
    import brain_tools
    for rx, keys in TOPIC_PAGES:
        if rx.search(text):
            docs = [brain_tools.kbtools.page_doc("guide:" + k, lang) for k in keys]
            docs = [d for d in docs if d["sections"]]
            if docs:
                return {"page": docs[0]["page"], "sections": [s for d in docs for s in d["sections"]],
                        "pages": [d["page"] for d in docs]}
    return None


DAY_WORDS = (r"\b(today|tomorrow|tonight|hoje|amanh[ãa]|aujourd|demain|heute|morgen|dzi[śs]|jutro|\d{1,2}\s?(h|:\d\d|uhr))")


def answer_tools(user, text, lang, rule, meta=None):
    """The tools-only answer: no facts in the prompt; the model reads the knowledge store through tools."""
    import brain_tools
    source = (store.get_user(user) or {}).get("source") or ""
    page = KB["guides"].get(SOURCE_GUIDE.get(source, ""), {}).get("url")
    hint = (f"\nTHE VISITOR CAME FROM OUR PAGE {page}. When their question leaves the destination or the subject open, "
            "assume it is that page's subject.\n") if page else ""
    gkey = SOURCE_GUIDE.get(source.removesuffix("-qr"))
    page_doc = brain_tools.kbtools.page_doc("guide:" + gkey, lang) if gkey else None
    if not (page_doc and page_doc["sections"]):
        page_doc = topic_page(text, lang)
        if page_doc:
            hint += (f"\nTHIS QUESTION IS ABOUT THE SUBJECT OF OUR PAGE(S) {', '.join(page_doc['pages'])}: their full "
                     "text is the first tool result.\n")
    early_buses = []
    if SHIP_Q.search(text) and re.search(r"areeiro|arieiro|ruivo|\bpr ?1\b|bus|autocarro|autobus|navette", text, re.I):
        # the real Pico do Areeiro buses, so the model neither offers them as fitting (24 Oct, live: "Oui, c'est
        # possible" + the 06:00 bus) nor, without them, invents "no bus from Funchal" or line numbers
        try:
            tt = brain_tools.kbtools.bus(trail="PR1").get("timetable") or []
        except Exception:
            tt = []
        early_buses = sorted({t for line in tt if line.startswith("there") for t in re.findall(r"\b(0[5-7]:\d\d)→", line)})
        if tt:
            hint += ("\nPUBLIC BUS TO PICO DO AREEIRO (from Funchal, not from the port; as printed): " + " | ".join(tt)
                     + ". For a cruise passenger none of these fits a port day (the morning bus leaves before ships "
                       "dock; the afternoon one leaves the last way back for the evening): say there is a bus from "
                       "Funchal but it doesn't fit a port day, then the options that do. Name no other bus line.\n")
    if SHIP_Q.search(text):
        hint += ("\nTHE VISITOR IS ON A CRUISE SHIP: answer whether it fits their time ashore (keep an hour's margin "
                 "before all-aboard). If they didn't name their ship, never guess it from the port list: ask what time "
                 "they must be back on board. Never offer a bus whose "
                 "way back runs after a ship's usual all-aboard (late afternoon), or that leaves before ships dock (about "
                 "07:00–08:00): check the bus tool's times against a port day and, when none fits, say there is no "
                 "bus that fits a port day. The page's walking routes and the taxi with an agreed return are the "
                 "options. PR1 on a port day: our cruise-port page says the walk that fits is the Pico do Areeiro ↔ "
                 "Pedra Rija out-and-back; recommend that, not the full traverse, and never state a driving time or "
                 "a booking time no tool gave.\n")
    if page_doc and page_doc["sections"]:  # the page's own answer first (owner, 2026-10-24)
        hint += ("\nTHE PAGE'S TEXT IS THE FIRST TOOL RESULT. When the page answers "
                 "the question, answer from the page, in the page's words and numbers: it outranks every other tool "
                 "(a walking route on the page beats a taxi from transport; the page's schedule beats your own). Call "
                 "other tools only for what the page doesn't cover. Never contradict the page. A plan or schedule on the "
                 "page is for whatever day the visitor goes: give it as the page has it, and don't adapt it to "
                 "today's weekday or date unless the visitor says they are going today. Never add a time, price, number "
                 "or company that neither the page nor a tool states. When the page does NOT answer the question (café "
                 "hours, a bus, a trail's status…), call the other tools before saying you don't know. Mind the "
                 "question's wording: \"Can I … without X?\" is answered \"Yes\" when X isn't needed. Sunrise time or which "
                 "slot to book: use TODAY'S SUNRISE (today and tomorrow, with the first slot after sunrise), never "
                 "the monthly table, unless the visitor names another month; give the slot time itself.\n")
    m = re.fullmatch(r"web-pr(\d+)(?:-(\d+))?(?:-qr)?", source)
    page_trail = f"PR{m.group(1)}" + (f".{m.group(2)}" if m.group(2) else "") if m else None
    if page_trail not in KB["trails"]:
        page_trail = None
    if page_trail:  # opened the chat on a trail page: "nearby", "where do I park?", "how much?" are about that trail
        hint += (f"\nTHE VISITOR IS ON OUR PAGE FOR {page_trail} ({KB['trails'][page_trail]['name']}). When the question "
                 f"doesn't name a trail or place, it is about {page_trail} (\"nearby\" = near {page_trail}).\n")
    now = datetime.datetime.now(zoneinfo.ZoneInfo("Atlantic/Madeira"))
    tmr = now + datetime.timedelta(days=1)
    # not on the day-plan pages (24 Oct, live: "since tomorrow is Sunday, here is the adjusted Day 2"), except for a
    # question about ships, which needs the date ("which ships are in tomorrow?")
    if gkey not in ("1day", "2day") or SHIP_Q.search(text):
        hint += (f"\nNOW IN MADEIRA: {now:%A %d %B %Y, %H:%M}; tomorrow is {tmr:%A %d %B}. Use it only to work out today, tomorrow and opening hours; "
                 "never write a date next to a trail status. For timetables and day plans, don't assume today unless the visitor says so.\n")
    if RIDE_APP.search(text):  # 1 Nov (test): "Bolt is a valid alternative for getting back" from Achada do Teixeira
        try:
            bolt = brain_tools.kbtools._pick(brain_tools.kbtools._q("SELECT text FROM kb.fact WHERE id = 'guide:bolt'")[0]["text"], "en")
        except Exception:
            bolt = ""
        hint += (f"\nBOLT / RIDE-HAILING APPS (Levadinho's guide): {bolt} In Madeira the ride-hailing app is Bolt. "
                 "Never say Bolt is an option at a trailhead or in the mountains (Pico do Areeiro, Achada do Teixeira, "
                 "Rabaçal…), and a trip to or from a trailhead counts — even when it starts or ends in Funchal: answer "
                 "\"don't count on Bolt\" for it, then the taxi ranks (transport tool).\n")
    if STAY_Q.search(text):  # 1 Nov (test): "split between Funchal and Monte: access to the northern levadas" (invented)
        hint += ("\nWHERE TO STAY: we don't advise on where to stay and never name accommodation or booking sites: say "
                 "so in one line. Without a car, add only that the buses to the trails leave from Funchal (find_trails "
                 "near_place='Funchal'). Never describe other towns as bases or what they give access to.\n")
    named = trails_in(text)
    if not named and page_trail and not re.search(r"funchal|monte|cruise|navio|ship|schiff|statek|lido", text, re.I):
        named = [page_trail]
    q = text
    hist = store.history(user, HISTORY_SINCE)
    if SHARED_PIN not in text and hist and hist[-1].get("role") == "assistant" and is_nearby_ask(hist[-1].get("content")):
        st = (store.get_user(user) or {}).get("state") or ""
        pend = json.loads(st.removeprefix("nearby:")) if st.startswith("nearby:") else {}
        orig = pend.get("text") or next((m.get("content") or "" for m in reversed(hist[:-1]) if m.get("role") == "user"), "")
        new_q = ("?" in text and len(text.split()) > 3) or len(text.split()) > 10   # "Funchal?" is a place
        point = nearby_point(text, page_trail) if orig and not new_q else None
        if orig and not point and not new_q and not pend.get("retry"):
            store.set_user(user, state="nearby:" + json.dumps({**pend, "text": orig, "at": time.time(), "retry": 1}))
            ask2 = NEARBY_UNKNOWN.get(lang, NEARBY_UNKNOWN["en"])
            store.add_turn(user, text, ask2)
            if meta is not None:
                meta["ask_location"] = NEARBY_LOC.get(lang, NEARBY_LOC["en"])
            return ask2
        if not point:
            store.set_user(user, state="ready")
            orig = "" if new_q else orig   # a new question is answered as one
        if point:
            lat, lon, origin, short, excl = point
            body = nearby_answer(lat, lon, origin, short, lang, bool(EASY_Q.search(orig)), excl)
            store.set_user(user, state="ready")
            store.add_turn(user, text, body)
            if meta is not None:
                meta.setdefault("tools", []).append({"tool": "find_trails", "args": {"near": short, "easy": bool(EASY_Q.search(orig))}})
            return body
        if orig:
            here = (f" If they mean the trail of the page they are on (yes / here / that trail / {page_trail}), call "
                    f"find_trails with near_trail='{page_trail}'." if page_trail else "")
            q = (f"{orig}\n\n[Where the visitor is, in their own words: {text}. Answer the question above for exactly "
                 "that place: call find_trails with near_place set to that town or place." + here +
                 " List only trails find_trails returns (open, closest first) with how far each start is. Never a trail "
                 "from another region. If find_trails doesn't know the place, never swap in another town: say you don't "
                 "know where it is, list nothing, and ask for the nearest town.]")
            named = [c for c in named if c != page_trail] if not trails_in(text) else trails_in(text)
            store.set_user(user, state="ready")
    asked = set(WALKBACK_ASK_PR1.values()) | set(WALKBACK_ASK.values())
    if hist and hist[-1].get("role") == "assistant" and (hist[-1].get("content") or "").strip() in asked:
        # the reply to our where-are-you question: put the walk-back question back in front of it (22 Oct test:
        # "We're still before Pedra Rija" alone got a taxi number on the getting-back page)
        orig = next((m.get("content") or "" for m in reversed(hist[:-1]) if m.get("role") == "user"), "")
        if orig:
            q = (f"{orig}\n\n[Where the visitor is now, in their own words: {text}. Answer the question above for "
                 "exactly that place: yes or no first, then why, from the tools.]")
            if (hist[-1].get("content") or "").strip() in WALKBACK_ASK_PR1.values():
                # "at Pico Ruivo" resolves to PR1.2, and the model then described PR1.2's direction (wrongly, both
                # ways round, in the 22 Oct test): the question is PR1's direction rule
                q += ("\n[This is about walking back along PR1 (Vereda do Areeiro): use PR1's direction rule from "
                      "trail_status(\"PR1\"). PR1.2 is only the way down from Pico Ruivo to Achada do Teixeira.]")
                named = ["PR1"]
            else:
                named = named or trails_in(orig)
    if named and re.search(DAY_WORDS, text, re.I):  # "PR1 tomorrow at 9h?": give the status, never a guessed opening day (19 Oct)
        st = {t.get("code"): t for t in live_status().get("trails", [])}
        q += "\n\n[IFCN's official list now: " + "; ".join(
            f"{c} {st[c]['status']}: {(st[c].get('note') or {}).get('en', '')}" for c in named if c in st) + "]"
    for m in WALK_RE.finditer(_norm(text)):  # "levada do rizco", "levada marokos": a name our alias table missed
        head, words = m.group(1), m.group(2).split()
        if trails_in(m.group(0)) or words[0] in WALK_STOP:
            continue
        code = next((c for n in range(len(words), 0, -1) if (c := brain_tools.kbtools.resolve_trail(
            f"{head} {' '.join(words[:n])}"))), None)
        if code:
            named = list(dict.fromkeys(named + [code]))
        elif words[0] == "azenha":
            q += "\n\n[" + brain_tools.kbtools.OTHER_MANAGED["PR23"] + "]"
        elif " " in head or (len(words[0]) >= 5 and (brain_tools.kbtools._spell("") or words[0])
                             not in brain_tools.kbtools._VOCAB):
            # a name ("levada dos X", or a word our texts never use), not "levada mais fácil";
            # 25 Oct (live, PL): "levada marokos" (Levada dos Maroços) got "there is no levada of that name"
            q += (f"\n\n[«{head} {words[0]}» is NOT one of IFCN's classified PR trails. Say exactly that: it is "
                  "not on IFCN's list of classified trails, so there is nothing to book or pay on SIMplifica, and IFCN "
                  "doesn't maintain it (own risk). Not \"unmarked\", not \"an IFCN path\". Keep the visitor's name "
                  "for it; never say it doesn't exist.]")
    if PORTELA_BACK.search(_norm(text)):  # the owner's plan, not a bare "no bus" (25 Oct test, after the prompt was cut)
        q += '\n\n[Getting back from Portela: call day_plan(plan="portela_back").]'
    if named and FEE_Q.search(_norm(text)):  # 25 Oct (test): "Is Ponta de São Lourenço free?" → "Yes, free": the
        # model read only fees_and_rules, which has no per-trail fee
        fees = []
        for c in named:
            try:
                f = brain_tools.kbtools.trail_facts(c)
            except Exception:
                continue
            fees.append(f"{c} {f['name']}: " + ("€10.50 per person for the full trail, €4.50 for Areeiro–Pedra Rija only"
                                                 if c == "PR1" else f"€{f['fee_eur']:.2f} per person" if f["fee_eur"]
                                                 else f["fee_note"] or "no IFCN fee")
                        + (", booked on SIMplifica (an IFCN-fee trail, not free)" if f["fee_eur"] else ""))
        if fees:
            q += "\n\n[Fee: " + "; ".join(fees) + "]"
        grp = group_of(text)
        if grp and len(named) == 1:  # 1 Nov (test): "2 adults and a 10 year old, full PR1" got no total
            c = named[0]
            try:
                fee = 10.5 if c == "PR1" else float(brain_tools.kbtools.trail_facts(c)["fee_eur"] or 0)
            except Exception:
                fee = 0
            pay, free = grp
            if fee and pay:
                q += (f"\n\n[Group total ({c}{' full route' if c == 'PR1' else ''}): {pay} paying × €{fee:.2f} = "
                      f"€{pay * fee:.2f}" + (f"; {free} child(ren) 12 or under free but on the booking" if free else "")
                      + ". Give this total.]")
    if named:  # resolved by our alias table, so the model never has to guess a code
        q += "\n\n[Trails named in this message: " + "; ".join(f"{c} = {KB['trails'][c]['name']}" for c in named if c in KB["trails"]) + "]"
    # only off trail pages or on PR1 ones: on another trail's page the question would be about the wrong walk.
    # Never on the getting-back page: its subject IS the return from Achada do Teixeira, so the pick-up isn't a
    # guess there (owner, 2026-10-20: a web-back visitor got the clarifying question twice on 19 Oct)
    near_ask = nearby_question(text, store.history(user, HISTORY_SINCE), lang, page_trail)
    if near_ask:
        store.add_turn(user, text, near_ask)
        store.set_user(user, state="nearby:" + json.dumps({"at": time.time(), "text": text[:300]}))
        if meta is not None:
            meta["ask_location"] = NEARBY_LOC.get(lang, NEARBY_LOC["en"])
            meta["events"].append(("location_requested", {"lang": lang, "for": "nearby"}))
        return near_ask
    ask = walkback_question(text, store.history(user, HISTORY_SINCE), lang, source)
    # nor on a guide page the model reads in full (24 Oct: "how much is a taxi for a day?" on the one-day page got
    # the PR1 pick-up question; the page answers it)
    ask = ask or (pickup_question(text, store.history(user, HISTORY_SINCE), lang)
                  if source != "web-back" and not (page_doc and page_doc["sections"]) and (not named or "PR1" in named)
                  else None)
    if ask:
        # 2026-10-22: the question goes into the history like any reply — without it the next message ("at Pico
        # Ruivo") arrived with no memory of what was asked, and the never-ask-twice checks could never see it
        store.add_turn(user, text, ask)
        return ask
    t0 = time.time()
    hist_now = store.history(user, HISTORY_SINCE)
    reply, trace = brain_tools.answer(hist_now, q, lang, rule, hint, search_text=text, page=page_doc)
    # 24 Oct (live, under load): a new question got the previous answer copied out of the history; ask once more
    earlier = {_norm(m.get("content") or "")[:160] for m in hist_now if m.get("role") == "assistant"}
    if not reply.strip():  # 24 Oct (regression): an empty reply left only the status line ("How much does PR1 cost?")
        log.warning("empty reply, asked again")
        reply, trace = brain_tools.answer(hist_now, q, lang, rule, hint, search_text=text, page=page_doc)
    # 24 Oct (FR, live): a cruise passenger was told to take the 06:00 bus, before ships dock; a reply that gives an
    # early departure without saying it doesn't fit is asked again once
    if early_buses and any(t in reply for t in early_buses) and not NOT_FIT.search(reply):
        log.warning("cruise reply recommends an early bus, asked again: %r", reply[:120])
        reply, trace = brain_tools.answer(hist_now, q + f"\n\n[The {', '.join(early_buses)} bus leaves before cruise ships "
                                          "dock: never recommend it to this visitor.]", lang, rule, hint,
                                          search_text=text, page=page_doc)
    if _norm(reply)[:160] in earlier and not any(_norm(m.get("content") or "") == _norm(text)
                                                 for m in hist_now if m.get("role") == "user"):
        log.warning("reply repeated an earlier one, asked again: %r", reply[:120])
        # without the history: it is what pulled the model back to the old answer (24 Oct, live: the re-ask with
        # history gave the taxi template to "which slot for sunrise?")
        reply, trace = brain_tools.answer([], q, lang, rule, hint, search_text=text, page=page_doc)
    reply = re.sub(r"\*\*(.+?)\*\*", r"*\1*", reply)
    after = reply.strip()[len(text.strip()):][:1]
    if reply.strip().lower().startswith(text.strip().lower()) and len(reply.strip()) > len(text.strip()) + 20 \
            and (len(text.split()) >= 4 or not after or after in "?:.!\n"):
        # 24 Oct (PL): the reply began by repeating the question; a bare name is not a repeat (28 Oct, live:
        # "Levada Nova" → "Levada Nova is…" lost its subject)
        reply = reply.strip()[len(text.strip()):].strip()
    # the owner's plans and the forecast text go out untouched (25 Oct: the guard's "partly open" rule cut "partly cloudy")
    fixed = any((t["tool"] == "day_plan" or t.get("verbatim")) and not t.get("error") for t in trace)
    reply, changes = (reply, []) if fixed else guard.check(reply, text, lang, named, (store.get_user(user) or {}).get("base") or "")
    if fixed:
        pass  # (24 Oct: the guard cut a plan's bus lines and the footer added a PR1 timetable under it)
    elif bus_now_pending(user, trace, text):  # "bus now": the location request follows the timetable
        if meta is not None:
            meta["ask_location"] = BUS_LOC_ASK[lang]
            meta["events"].append(("location_requested", {"lang": lang, "for": "bus_now"}))
    else:
        reply = reply.rstrip() + bus_footer(trace, text, reply, lang)
    for t in trace:
        t.pop("trip_rows", None)  # the analytics record keeps the call, not the timetable
    # the model's own "on our site" line (19 Oct: /pt/pr1/ written by the model, then ours too): ours replaces it
    reply = re.sub(r"(?m)^[^\n]{0,80}https://levadinho-madeira\.com/(?!privacy|guide)[\w/#.-]*\s*$\n?", "", reply)
    reply = reply.rstrip() + site_links(reply, named, lang, named=named)
    if any(t["tool"] == "find_trails" and not t.get("error") and brain_tools.kbtools._town(
            (t.get("args") or {}).get("near_place")) == "Funchal" for t in trace) and "levadas-by-bus" not in reply:
        # walks near Funchal: most who ask have no car (owner OK, 25 Oct)
        reply = reply.rstrip() + "\n" + BY_BUS_LINE[lang] + " " + SITE + ("" if lang == "en" else f"/{lang}") + "/levadas-by-bus/"
    if meta is not None:
        meta["answer"] = {"latency_ms": int((time.time() - t0) * 1000), "model": LLM_MODEL,
                          "context": {"tools": [t["tool"] for t in trace]}}
        meta["tools"] = trace
        meta["answer"]["guard"] = changes
        meta["events"].append(("answer_sent", {"lang": lang, "latency_ms": meta["answer"]["latency_ms"],
                                               "guard": changes}))
    closed = next((t["trail_closed"] for t in trace if t.get("trail_closed")), None)
    word = next((w for w in ("CLOSED", "ENCERRADO", "FERMÉ", "GESCHLOSSEN", "ZAMKNIĘTY") if closed and w in closed), "")
    paras = reply.strip().split("\n\n")
    if closed and word not in paras[0]:
        # the webcam's trail is CLOSED: that comes first, whatever the model wrote (13 Nov, Areeiro); the model's own
        # closure paragraph further down moves up rather than appearing twice
        own = next((p for p in paras[1:] if word in p), None)
        reply = "\n\n".join([own or closed] + [p for p in paras if p is not own])
    adv = next((t["advice"] for t in trace if t.get("advice")), None)
    if adv and lang == "en" and not re.search(r"\+351|€", reply):
        # the camera's advice is standard (owner, 13 Nov); the model dropped it when the camera was down. English only:
        # it is written in English, other languages keep the model's own copy
        adv = re.sub(r"\s*\(Levadinho's guide\)\.?$", ".", adv)
        cut = re.search(r"\n🥾 ", reply)
        reply = (reply[:cut.start()].rstrip() + "\n\n" + adv + "\n" + reply[cut.start():]) if cut else reply.rstrip() + "\n\n" + adv
    img = next((t["image_url"] for t in trace if t.get("image_url")), None)
    if img:  # the picture is sent as a picture after the reply (with_media): no raw link in the text
        reply = "\n".join(l for l in reply.split("\n") if img not in l).strip() or reply
        if meta is not None:
            meta["image_url"] = img
    store.add_turn(user, text, reply)
    return reply


# Storm mode (owner, 2026-11-08 fire test): while IFCN's island-wide closure is in force (status.json alert.blanket =
# "closed", written by scripts/storm.py), the bot's first message to each visitor starts with this line, whatever was
# asked. Wording follows IFCN's notice (closure + "no recreational activities in forest areas").
STORM_LEAD = {
    "en": "⚠️ *All classified trails in Madeira are closed today.* IFCN has closed them: "
          "don't walk any trail and stay out of forest areas.",
    "pt": "⚠️ *Todos os percursos pedestres classificados da Madeira estão encerrados hoje.* O IFCN encerrou-os: "
          "não faça nenhum percurso e evite as zonas florestais.",
    "fr": "⚠️ *Tous les sentiers classés de Madère sont fermés aujourd'hui.* L'IFCN les a fermés : "
          "ne faites aucun sentier et évitez les zones forestières.",
    "de": "⚠️ *Alle klassifizierten Wanderwege auf Madeira sind heute gesperrt.* Das IFCN hat sie gesperrt: "
          "Gehen Sie keinen Weg und meiden Sie Waldgebiete.",
    "pl": "⚠️ *Wszystkie sklasyfikowane szlaki na Maderze są dziś zamknięte.* IFCN je zamknął: "
          "nie wchodź na żaden szlak i unikaj terenów leśnych.",
}
STORM_TOLD_S = 6 * 3600   # told within the last 6 h -> don't repeat it on every reply


# "Bad weather coming" (owner, 2026-11-08): when IPMA's forecast or a later IPMA warning shows bad weather in the next
# days (status.json "outlook", scripts/ipma_forecast.py) and nothing is closed yet, the first reply leads with it.
# Same words as the site's banner (alert.js). Day names, never dates.
OUTLOOK_LEAD = {
    "en": "🌧️ *Bad weather coming.* IPMA forecast for Madeira: {what} {days}. During past warnings IFCN closed all classified trails: book flexibly and check before you go.",
    "pt": "🌧️ *Mau tempo a caminho.* Previsão do IPMA para a Madeira: {what} {days}. Em avisos anteriores o IFCN encerrou todos os percursos classificados: reserve com flexibilidade e confirme antes de ir.",
    "fr": "🌧️ *Mauvais temps en approche.* Prévision de l'IPMA pour Madère : {what} {days}. Lors d'avis précédents, l'IFCN a fermé tous les sentiers classés : réservez avec souplesse et vérifiez avant de partir.",
    "de": "🌧️ *Schlechtes Wetter im Anmarsch.* IPMA-Vorhersage für Madeira: {what} {days}. Bei früheren Warnungen hat das IFCN alle klassifizierten Wege gesperrt: Buchen Sie flexibel und prüfen Sie vor dem Losgehen.",
    "pl": "🌧️ *Nadchodzi zła pogoda.* Prognoza IPMA dla Madery: {what} {days}. Podczas wcześniejszych ostrzeżeń IFCN zamykał wszystkie sklasyfikowane szlaki: rezerwuj elastycznie i sprawdź przed wyjściem.",
}
OUTLOOK_WORDS = {
    "en": {"heavy_rain": "heavy rain", "thunder": "thunderstorms", "strong_wind": "strong wind", "hail": "hail", "snow": "snow", "warning": "an IPMA {lvl} warning", "today": "today", "and": "and",
           "lvl": {"yellow": "yellow", "orange": "orange", "red": "red"},
           "days": ["on Monday", "on Tuesday", "on Wednesday", "on Thursday", "on Friday", "on Saturday", "on Sunday"]},
    "pt": {"heavy_rain": "chuva forte", "thunder": "trovoada", "strong_wind": "vento forte", "hail": "granizo", "snow": "neve", "warning": "aviso {lvl} do IPMA", "today": "hoje", "and": "e",
           "lvl": {"yellow": "amarelo", "orange": "laranja", "red": "vermelho"},
           "days": ["na segunda-feira", "na terça-feira", "na quarta-feira", "na quinta-feira", "na sexta-feira", "no sábado", "no domingo"]},
    "fr": {"heavy_rain": "fortes pluies", "thunder": "orages", "strong_wind": "vent fort", "hail": "grêle", "snow": "neige", "warning": "vigilance {lvl} de l'IPMA", "today": "aujourd'hui", "and": "et",
           "lvl": {"yellow": "jaune", "orange": "orange", "red": "rouge"},
           "days": ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]},
    "de": {"heavy_rain": "Starkregen", "thunder": "Gewitter", "strong_wind": "starker Wind", "hail": "Hagel", "snow": "Schnee", "warning": "IPMA-Warnstufe {lvl}", "today": "heute", "and": "und",
           "lvl": {"yellow": "Gelb", "orange": "Orange", "red": "Rot"},
           "days": ["am Montag", "am Dienstag", "am Mittwoch", "am Donnerstag", "am Freitag", "am Samstag", "am Sonntag"]},
    "pl": {"heavy_rain": "ulewny deszcz", "thunder": "burze", "strong_wind": "silny wiatr", "hail": "grad", "snow": "śnieg", "warning": "ostrzeżenie IPMA ({lvl})", "today": "dziś", "and": "i",
           "lvl": {"yellow": "żółte", "orange": "pomarańczowe", "red": "czerwone"},
           "days": ["w poniedziałek", "we wtorek", "w środę", "w czwartek", "w piątek", "w sobotę", "w niedzielę"]},
}


def outlook_line(status, lang):
    """The OUTLOOK_LEAD sentence for today onward, or None."""
    import datetime as _dt
    import zoneinfo as _zi
    o = (status or {}).get("outlook") or {}
    today = _dt.datetime.now(_zi.ZoneInfo("Atlantic/Madeira")).date().isoformat()
    days = [d for d in o.get("days", []) if d.get("date", "") >= today][:4]
    if not days:
        return None
    W = OUTLOOK_WORDS.get(lang) or OUTLOOK_WORDS["en"]
    what = []
    for d in days:
        for r in d.get("reasons", []):
            w = W["warning"].format(lvl=W["lvl"].get(r[8:], r[8:])) if r.startswith("warning_") else W.get(r)
            if w and w not in what:
                what.append(w)
    names = [W["today"] if d["date"] == today else W["days"][_dt.date.fromisoformat(d["date"]).weekday()] for d in days]
    day_str = names[0] if len(names) == 1 else ", ".join(names[:-1]) + f" {W['and']} " + names[-1]
    return (OUTLOOK_LEAD.get(lang) or OUTLOOK_LEAD["en"]).format(what=", ".join(what), days=day_str)


def storm_lead(user, reply, lang):
    """Prefix STORM_LEAD during a blanket closure, once per visitor per 6 h. Not on the web chat: chat.js opens with
    the same line on every page in storm mode, so the visitor has just read it."""
    if str(user).startswith("web:"):
        return reply
    try:
        st = live_status()
        if ((st.get("alert") or {}).get("blanket")) == "closed":
            line = STORM_LEAD.get(lang) or STORM_LEAD["en"]
            ah = ((st.get("alert") or {}).get("ahead_text") or {})
            ah = ah.get(lang) or ah.get("en")
            if ah:   # IPMA's warnings ahead + the day after's forecast (storm.ahead_text, owner 2026-11-09)
                line += f"\n\n*{ah['head']}* {ah['body']}"
        else:   # nothing closed: IPMA's warnings-ahead notice (storm.ahead_text, owner 2026-11-09), else the outlook
            ah = ((st.get("alert") or {}).get("ahead_text") or {})
            ah = ah.get(lang) or ah.get("en")
            line = f"🌧️ *{ah['head']}* {ah['body']}" if ah else outlook_line(st, lang)
            pt = (((st.get("alert") or {}).get("partial") or {}).get("text") or {})
            pt = pt.get(lang) or pt.get("en")
            if pt:   # many trails closed, no island-wide closure (storm.py partial, owner 2026-11-12)
                line = f"⚠️ *{pt['head']}* {pt['body']}" + (f"\n\n*{ah['head']}* {ah['body']}" if ah else "")
    except Exception:  # noqa: BLE001
        return reply
    if not line:
        return reply
    told = any(m.get("role") == "assistant" and (m.get("content") or "").startswith(("⚠️ *", "🌧️ *"))
               for m in store.history(user, time.time() - STORM_TOLD_S))
    return reply if told or (reply or "").startswith(line[:4]) else f"{line}\n\n{reply}"


def reopen_reply(user, text, lang, meta):
    """A YES to the reopening offer, "notify me…" or STOP (reopen_notify.py) → [message], else None."""
    try:
        import answers
        import reopen_notify
        body = reopen_notify.intercept(user, text, answers.detect_lang(text, fallback=lang or "en"), live_status(), meta)
    except Exception:  # noqa: BLE001
        log.exception("reopen_notify failed")
        return None
    if not body:
        return None
    store.add_turn(user, text, body)
    return [{"type": "text", "body": body}]


# the model's own version of the reopening offer (11 Nov real chat: "Quer que o avisemos por WhatsApp assim que os
# percursos reabrirem? Envie esta mensagem: …"); only reopen_notify.offer makes it
OWN_OFFER = re.compile(r"(whats ?app|wa\.me).{0,120}(reabr|reopen|rouvr|wieder ?(er)?öffn|wieder ?offen|ponownie otw|otworz|"
                       r"reabr|abran|abren)|(reabr|reopen|rouvr|wieder ?(er)?öffn|ponownie otw).{0,120}(whats ?app|wa\.me)",
                       re.I)
# a claim that IFCN reopened the trails (removed only while every trail is closed)
REOPENED_CLAIM = re.compile(r"(IFCN (has |have )?reopened|(it|that) means (they|the trails) (are|have) (re)?open|"
                            r"o IFCN (os |as )?reabriu|(é|e) porque (o IFCN )?(os |as )?reabriu|el IFCN (los )?(ha )?reabierto|"
                            r"l'IFCN les a rouverts|IFCN (sie )?wieder geöffnet hat|IFCN ponownie (je )?otworzył)")


SITE_OPEN_LINE = {
    "en": "IFCN closed every classified trail in the communiqué at the top of its homepage (ifcn.madeira.gov.pt), also "
          "posted on its Instagram and Facebook. The trail-warnings list further down that site isn't updated during an "
          "island-wide closure, so the communiqué is what counts. The trails reopen when IFCN announces it in a new one.",
    "pt": "O IFCN encerrou todos os percursos classificados no comunicado no topo da sua página inicial "
          "(ifcn.madeira.gov.pt), também publicado no Instagram e no Facebook. A lista de avisos mais abaixo não é "
          "atualizada durante um encerramento de toda a ilha, por isso o que conta é o comunicado. Os percursos reabrem "
          "quando o IFCN o anunciar num novo comunicado.",
    "fr": "L'IFCN a fermé tous les sentiers classés dans le communiqué en haut de sa page d'accueil (ifcn.madeira.gov.pt), "
          "publié aussi sur Instagram et Facebook. La liste des avis plus bas sur ce site n'est pas mise à jour pendant une "
          "fermeture de toute l'île : c'est le communiqué qui compte. Les sentiers rouvriront quand l'IFCN l'annoncera "
          "dans un nouveau communiqué.",
    "de": "Das IFCN hat alle klassifizierten Wanderwege in der Mitteilung oben auf seiner Startseite (ifcn.madeira.gov.pt) "
          "gesperrt, auch auf Instagram und Facebook veröffentlicht. Die Hinweisliste weiter unten auf der Seite wird "
          "während einer inselweiten Sperrung nicht aktualisiert, es zählt die Mitteilung. Die Wege öffnen wieder, wenn "
          "das IFCN es in einer neuen Mitteilung bekannt gibt.",
    "pl": "IFCN zamknął wszystkie sklasyfikowane szlaki komunikatem na górze swojej strony głównej (ifcn.madeira.gov.pt), "
          "opublikowanym też na Instagramie i Facebooku. Lista komunikatów niżej na tej stronie nie jest aktualizowana "
          "podczas zamknięcia całej wyspy, więc liczy się komunikat. Szlaki zostaną otwarte, gdy IFCN ogłosi to w nowym "
          "komunikacie.",
}
SITE_OPEN_SAID = re.compile(r"communiqu|comunicado|mitteilung|komunikat|statement|announcement|anúncio|déclaration|erklärung|bekanntmachung|ogłoszeni|oświadczeni", re.I)


# Owner, 18 Nov 2026: IFCN's list puts PR1 "(sentido único)" AND "(até ao Miradouro da Pedra Rija)" under ENCERRADOS, and
# IFCN's intermediate control gate at Pedra Rija is shut. Until IFCN reopens PR1 the only way up is Pico Ruivo (PR1.2)
# from Achada do Teixeira; cars at Achada don't mean PR1 is open. Written in code so the model can't drop it.
PR1_Q = re.compile(r"\bpr ?1\b(?!\.[13])|are[e]?iro|arieiro|aireiro|airo\b|pedra rija|pico ruivo|\bruivo|achada|teixeira|"
                   r"sunrise|nascer do sol|lever du soleil|sonnenaufgang|wsch[oó]d", re.I)
CARS_Q = re.compile(r"\b(cars?|people|crowd|carros?|pessoas|gente|voitures?|gens|monde|autos?|leute|menschen|"
                    r"samochod\w*|ludzi\w*|osoby)\b", re.I)
PR1_CLOSED_LINE = {
    "en": ("⛔ *PR1 is closed along its whole length* on IFCN's list, from Pico do Areeiro, including the section to "
           "Pedra Rija (IFCN's control gate at Pedra Rija is closed).",
           "Until IFCN reopens PR1, the only way up to Pico Ruivo is the Pico Ruivo trail (PR1.2), from Achada do Teixeira, which is open.",
           "Cars in the car parks don't mean PR1 is open: at Achada do Teixeira they are people walking the Pico Ruivo trail (PR1.2), which is open."),
    "pt": ("⛔ *O PR1 está encerrado em toda a extensão* na lista do IFCN, a partir do Pico do Areeiro, incluindo o troço "
           "até à Pedra Rija (o portão de controlo do IFCN na Pedra Rija está fechado).",
           "Até o IFCN reabrir o PR1, a única forma de subir ao Pico Ruivo é a Vereda do Pico Ruivo (PR1.2), a partir da Achada do Teixeira, que está aberta.",
           "Os carros nos parques não significam que o PR1 esteja aberto: na Achada do Teixeira são pessoas que fazem a Vereda do Pico Ruivo (PR1.2), que está aberta."),
    "fr": ("⛔ *Le PR1 est fermé sur toute sa longueur* sur la liste de l'IFCN, depuis le Pico do Areeiro, y compris le "
           "tronçon jusqu'à Pedra Rija (le portail de contrôle de l'IFCN à Pedra Rija est fermé).",
           "Tant que l'IFCN n'a pas rouvert le PR1, la seule façon de monter au Pico Ruivo est le sentier du Pico Ruivo (PR1.2), depuis Achada do Teixeira, qui est ouvert.",
           "Les voitures sur les parkings ne veulent pas dire que le PR1 est ouvert : à Achada do Teixeira, ce sont des personnes qui font le sentier du Pico Ruivo (PR1.2), qui est ouvert."),
    "de": ("⛔ *Der PR1 ist laut IFCN-Liste auf ganzer Länge gesperrt*, ab dem Pico do Areeiro, einschließlich des "
           "Abschnitts bis Pedra Rija (das Kontrolltor des IFCN bei Pedra Rija ist geschlossen).",
           "Bis das IFCN den PR1 wieder öffnet, führt der einzige Weg auf den Pico Ruivo über den Pico-Ruivo-Weg (PR1.2) ab Achada do Teixeira, der geöffnet ist.",
           "Autos auf den Parkplätzen bedeuten nicht, dass der PR1 offen ist: In Achada do Teixeira sind es Leute auf dem Pico-Ruivo-Weg (PR1.2), der geöffnet ist."),
    "pl": ("⛔ *PR1 jest zamknięty na całej długości* według listy IFCN, od Pico do Areeiro, łącznie z odcinkiem do "
           "Pedra Rija (brama kontrolna IFCN przy Pedra Rija jest zamknięta).",
           "Dopóki IFCN nie otworzy ponownie PR1, jedyna droga na Pico Ruivo to szlak Pico Ruivo (PR1.2) z Achada do Teixeira, który jest otwarty.",
           "Samochody na parkingach nie oznaczają, że PR1 jest otwarty: w Achada do Teixeira to osoby idące szlakiem Pico Ruivo (PR1.2), który jest otwarty."),
}
PR1_TOLD_S = 6 * 3600
SUNRISE_WORDS = re.compile(r"sunrise|nascer do sol|lever du soleil|sonnenaufgang|wsch[oó]d", re.I)
PR1_SUNRISE = {   # owner 18 Nov: no sunrise at Areeiro while PR1 is closed; offer Pico Ruivo
    "en": "🌅 For the sunrise, the option while PR1 is closed is Pico Ruivo, by the Pico Ruivo trail (PR1.2) from Achada do Teixeira, which is open.",
    "pt": "🌅 Para o nascer do sol, enquanto o PR1 estiver encerrado, a opção é o Pico Ruivo, pela Vereda do Pico Ruivo (PR1.2) a partir da Achada do Teixeira, que está aberta.",
    "fr": "🌅 Pour le lever du soleil, tant que le PR1 est fermé, l'option est le Pico Ruivo, par le sentier du Pico Ruivo (PR1.2) depuis Achada do Teixeira, qui est ouvert.",
    "de": "🌅 Für den Sonnenaufgang ist, solange der PR1 gesperrt ist, der Pico Ruivo die Option: über den Pico-Ruivo-Weg (PR1.2) ab Achada do Teixeira, der geöffnet ist.",
    "pl": "🌅 Na wschód słońca, dopóki PR1 jest zamknięty, opcją jest Pico Ruivo, szlakiem Pico Ruivo (PR1.2) z Achada do Teixeira, który jest otwarty.",
}
PR1_OFFENCE = {   # the cars answer is fixed text only: the model guessed "the road and car parks are open" (18 Nov test)
    "en": "Walking or entering a closed trail is an administrative offence, with fines from €250 to €2,500.",
    "pt": "Percorrer ou entrar num percurso encerrado é uma contraordenação, com coimas de 250 € a 2500 €.",
    "fr": "Parcourir ou emprunter un sentier fermé est une infraction administrative, passible d'amendes de 250 € à 2 500 €.",
    "de": "Einen gesperrten Weg zu begehen ist eine Ordnungswidrigkeit, mit Bußgeldern von 250 € bis 2.500 €.",
    "pl": "Wejście na zamknięty szlak to wykroczenie administracyjne, zagrożone grzywną od 250 € do 2500 €.",
}


def pr1_closed_line(user, text, lang, reply, meta=None):
    """PR1 CLOSED on IFCN's list (no island-wide closure) and the question is about PR1 / Areeiro / Pedra Rija / Pico
    Ruivo / Achada / the sunrise (words or the page it came from) → the fixed lines, once per visitor per 6 h; the cars
    line every time they ask about cars or people."""
    try:
        st = live_status()
        if ((st.get("alert") or {}).get("blanket")) == "closed":
            return None
        rows = {t.get("code"): t.get("status") for t in st.get("trails", [])}
        if rows.get("PR1") != "CLOSED":
            return None
        tag = str((meta or {}).get("campaign") or (store.get_user(user) or {}).get("source") or "")
        if not (PR1_Q.search(text or "") or re.search(r"web-(pr1(?!-[13])|weather|sunrise|oneway|back)\b", tag)):
            return None
        en, ruivo, cars = PR1_CLOSED_LINE.get(lang) or PR1_CLOSED_LINE["en"]
        line = en + (f" {ruivo}" if rows.get("PR1.2") == "OPEN" else "")
        cars_q = bool(CARS_Q.search(text or "")) and rows.get("PR1.2") == "OPEN"
        sun = (PR1_SUNRISE.get(lang) or PR1_SUNRISE["en"]) if SUNRISE_WORDS.search(text or "") and rows.get("PR1.2") == "OPEN" else ""
        told = any(m.get("role") == "assistant" and en[:40] in (m.get("content") or "")
                   for m in store.history(user, time.time() - PR1_TOLD_S))
        extra = "\n\n".join(x for x in (cars if cars_q else "", sun) if x)
        if told:
            return extra or None
        return line + (f"\n\n{extra}" if extra else "")
    except Exception:  # noqa: BLE001
        return None


def site_open_line(text, lang, reply):
    """'IFCN's page shows them open' during an island-wide closure → the fixed explanation (11 Nov real chat), unless
    the reply already gives it."""
    try:
        import answers
        import brain_tools
        if not brain_tools.SITE_SAYS_OPEN.search(answers.fold(text)) or SITE_OPEN_SAID.search(reply or ""):
            return None
        if ((live_status().get("alert") or {}).get("blanket")) != "closed":
            return None
    except Exception:  # noqa: BLE001
        return None
    return SITE_OPEN_LINE.get(lang) or SITE_OPEN_LINE["en"]


def in_language(reply, lang):
    """11 Nov real chat (web): a Spanish question got Portuguese although the rule said English. A reply plainly in
    another of our languages is translated once; names, numbers and links stay."""
    import answers
    body = re.sub(r"https?://\S+", " ", reply or "")
    if not TOOLS_MODE or len(body.split()) < 8 or answers.detect_lang(body, fallback=lang) in (lang, "es"):
        return reply
    try:
        import brain_tools
        m = brain_tools._call([{"role": "system", "content": f"Translate the message into {LANG_NAMES[lang]}. Keep "
                                "place and trail names, numbers, prices, times, phone numbers, links, emoji, *bold* and "
                                "line breaks exactly as they are. Output only the translation."},
                               {"role": "user", "content": reply}], use_tools=False)
        out = (m.get("content") or "").strip()
    except Exception:  # noqa: BLE001
        return reply
    if out and answers.detect_lang(re.sub(r"https?://\S+", " ", out), fallback=lang) == lang:
        log.warning("reply in the wrong language, translated to %s: %r", lang, (reply or "")[:120])
        return out
    return reply


def strip_echo(reply):
    """11 Nov test: the model copied the closure lead and the reopening offer from its previous message into the next
    one. Only storm_lead / reopen_notify.offer add them (once each)."""
    try:
        import reopen_notify
        offers = [o.split("\n")[0][:40] for o in list(reopen_notify.OFFER.values()) + list(reopen_notify.OFFER_WEB.values())]
    except Exception:  # noqa: BLE001
        offers = []
    leads = [v[:40] for v in STORM_LEAD.values()]
    try:
        blanket = ((live_status().get("alert") or {}).get("blanket")) == "closed"
    except Exception:  # noqa: BLE001
        blanket = False
    paras = (reply or "").split("\n\n")
    kept = [p for p in paras if not any(p.strip().startswith(x) for x in leads + offers) and not OWN_OFFER.search(p)]
    if blanket:   # 11 Nov real chat: "if IFCN's page shows them open, IFCN has reopened them" during the closure
        kept = [re.sub(r"[^.!?\n]*" + REOPENED_CLAIM.pattern + r"[^.!?\n]*[.!?]?\s*", "", p, flags=re.I).strip()
                for p in kept]
        kept = [p for p in kept if p]
    return "\n\n".join(kept).strip() if kept and kept != paras else reply


def answer(user, text, lang, meta=None, c=None):
    """Every model answer; in storm mode it starts with STORM_LEAD (see storm_lead)."""
    reply = _answer(user, text, lang, meta, c)
    clean = strip_echo(in_language(reply, lang))
    line = site_open_line(text, lang, clean)
    if line:
        clean = f"{line}\n\n{clean}"
    line = pr1_closed_line(user, text, lang, clean, meta)   # owner 18 Nov: whole PR1 closed → only Pico Ruivo via Achada
    if line:
        cars = (PR1_CLOSED_LINE.get(lang) or PR1_CLOSED_LINE["en"])[2]
        if cars in line:   # "why cars/people if it's closed?": our fixed lines + the fine, then our page link only
            site = [p for p in clean.split("\n\n") if p.strip().startswith("🥾")]
            clean = "\n\n".join([line, PR1_OFFENCE.get(lang) or PR1_OFFENCE["en"]] + site)
        else:
            sun = PR1_SUNRISE.get(lang) or PR1_SUNRISE["en"]
            head = line.replace(sun, "").strip()
            clean = (f"{head}\n\n{clean}" if head else clean)
            if sun in line:   # after the model's answer, before our page link
                paras = clean.split("\n\n")
                k = next((i for i, p in enumerate(paras) if p.strip().startswith("🥾")), len(paras))
                clean = "\n\n".join(paras[:k] + [sun] + paras[k:])
    if clean != reply:
        store.fix_last_answer(user, clean)
        reply = clean
    lead = storm_lead(user, reply, lang)
    try:   # during a blanket closure: "want a message when IFCN reopens?" (reopen_notify.py, owner 2026-11-11)
        import reopen_notify
        line = reopen_notify.offer(user, lang, live_status())
    except Exception:  # noqa: BLE001
        line = None
    if line:
        lead = f"{lead}\n\n{line}"
    if lead is not reply:
        store.fix_last_answer(user, lead)
    return lead


def _answer(user, text, lang, meta=None, c=None):
    rule = (f"Write your reply ONLY in {LANG_NAMES[lang]}, whatever language earlier messages used. "
            f"Keep place and trail names (Pico do Areeiro, Levada das 25 Fontes…) as they are.")
    if TOOLS_MODE:
        return answer_tools(user, text, lang, rule, meta)
    trails, guides = pick_context(user, text, c)
    transport = (c or {}).get("intent") == "transport" or bool(re.search(
        r"taxi|táxi|transfer|transfe|bus|autocarro|shuttle|navette|lift|boleia", _norm(text)))
    system = SYSTEM.format(lang_rule=rule, status=status_block(), general=KB["guides"]["fees"]["text"],
                           details=detail_block(trails, guides, transport))
    source = (store.get_user(user) or {}).get("source") or ""
    page = KB["guides"].get(SOURCE_GUIDE.get(source, ""), {}).get("url")
    if page:  # opened the chat from one of our guide pages
        system += (f"\nTHE VISITOR CAME FROM OUR PAGE {page}. When their question leaves the destination or the "
                   "subject open, assume it is that page's subject, say so in a few words, and ALWAYS include the public "
                   "bus option from that page's DETAILS if it has one (stop, time, fare).\n")
    hint = ""
    if page and transport:  # next to the question, where the model weighs it most (2026-10-05)
        hint = (f"\n\n[Context, not from the visitor: they opened this chat from our page {page}. Give that page's "
                "public bus option first (stop, time, fare), then taxis, then transfers.]")
    if transport:
        hint += ("\n[Style: name no private company and don't say you can't, e.g. write \"the easiest way to book "
                 "a transfer is through your hotel reception\". No taxi or transfer prices. Taxi ranks are alternatives for the same trip: "
                 "\"call both, ask each for a quote, take the better one\".]")
    msgs = ([{"role": "system", "content": system}] + store.history(user, HISTORY_SINCE)
            + [{"role": "user", "content": text + hint}])
    t0 = time.time()
    reply = re.sub(r"\*\*(.+?)\*\*", r"*\1*", llm(msgs, temperature=0))  # WhatsApp bold is *single*; 0 = stick to the facts
    reply, changes = guard.check(reply, text, lang, trails_in(text), (store.get_user(user) or {}).get("base") or "")
    reply = reply.rstrip() + site_links(reply, trails, lang, named=trails_in(text))
    if meta is not None:
        meta["answer"] = {"latency_ms": int((time.time() - t0) * 1000), "model": LLM_MODEL,
                          "context": {"trails": trails, "guides": guides}}
        meta["events"].append(("answer_sent", {"lang": lang, "latency_ms": meta["answer"]["latency_ms"]}))
    store.add_turn(user, text, reply)
    return reply


# ---------------------------------------------------------------- flow
def picker():
    return {"type": "list", **PICKER}


def consent_prompt(user, lang, pending=""):
    """The privacy notice with Accept / Don't accept. `pending` is what to do after Accept:
    "q:<question>" (answer it) or "c:<campaign tag>" (send that route's welcome). A message without
    one of its own keeps what was already waiting."""
    state = (store.get_user(user) or {}).get("state") or ""
    if not pending and state.startswith("notice:"):
        pending = state.removeprefix("notice:")
    store.set_user(user, state=f"notice:{pending}")
    yes, no = CONSENT_BUTTONS[lang]
    return {"type": "buttons", "body": CONSENT_ASK[lang].format(url=POLICY_URL.format(lang=lang)),
            "buttons": [("consent_yes", yes), ("consent_no", no)]}


def accepted(user):
    return (store.get_user(user) or {}).get("consent") == "yes"


def handle_consent(user, yes, meta=None):
    """The visitor tapped Accept / Don't accept. app.py reads the new state to decide what to record.
    After Accept, what they wrote before is answered straight away; with nothing waiting, one short line."""
    meta = meta if meta is not None else {"events": []}
    u = store.get_user(user) or {}
    lang = u.get("lang") or "en"
    was = u.get("consent")
    pending = (u.get("state") or "").removeprefix("notice:") if (u.get("state") or "").startswith("notice:") else ""
    store.set_user(user, consent="yes" if yes else "no", state="ready")
    meta["lang"] = lang
    if not yes:
        meta["events"].append(("consent_withdrawn" if was == "yes" else "consent_declined", {"version": CONSENT_VERSION}))
        return [{"type": "text", "body": (CONSENT_WITHDRAWN if was == "yes" else CONSENT_NO)[lang]}]
    meta["events"].append(("consent_given", {"version": CONSENT_VERSION}))
    if was == "yes":  # re-accepted after typing "privacy": nothing to resume
        return [{"type": "text", "body": ASK[lang]}]
    kind, _, arg = pending.partition(":")
    if kind == "c" and arg in CAMPAIGNS:
        meta["campaign"] = arg
        return [welcome(user, CAMPAIGNS[arg], lang, meta, campaign=arg)]
    if kind == "c" and is_web_tag(arg):  # came from a website link: a source only, no guide link
        meta["campaign"] = arg
        body = storm_lead(user, ASK[lang], lang)
        if body is not ASK[lang]:
            store.add_turn(user, "(opened the chat)", body)   # so the next answer doesn't repeat the storm line
        return [{"type": "text", "body": body}]
    if kind == "q" and arg:  # what they wrote before accepting
        ready = reopen_reply(user, arg, lang, meta) or quick_reply(user, arg, meta)
        if ready is not None:
            return ready
        try:
            c = classify(arg)
            reply = respond(user, arg, c["lang"], meta, c)
        except LLMDown:  # the model is asleep: the acceptance stands, app.py queues the question
            meta["deferred_question"] = arg
            meta.pop("answer", None)
            meta["events"] = [e for e in meta["events"] if e[0] != "answer_sent"]
            return []
        meta.update(is_question=True, intent=c["intent"], topic=c["topic"], trail=c["trail_code"])
        meta["events"].append(("question_asked", {"lang": c["lang"], "intent": c["intent"], "topic": c["topic"],
                                                  "trail_code": c["trail_code"],
                                                  "trail_status": str(live_status().get("status", ""))}))
        meta["resumed_question"] = arg
        return with_media(meta, [{"type": "text", "body": reply}])
    return [{"type": "text", "body": ASK[lang]}]


THANKS_RE = re.compile(r"^\W*(thanks?|thank you( very much)?|many thanks|cheers|obrigad[oa]( pela ajuda)?|muito obrigad[oa]|"
                       r"merci( beaucoup)?|danke( schon| sehr)?|vielen dank|dziekuj\w*|dzieki)\b")
THANKS = {"en": "You're welcome! Have a great walk 🥾", "pt": "De nada! Boa caminhada 🥾", "fr": "Avec plaisir ! Bonne randonnée 🥾",
          "de": "Gern geschehen! Gute Wanderung 🥾", "pl": "Proszę bardzo! Udanej wędrówki 🥾"}

# a bare "ok" is not a question (25 Oct, live, PL: "Ok" after an answer got "Levada do Moinho (PR7) is closed")
ACK_WORD = (r"ok|okay|okey|okej|oki|kk|k|great|perfect|fine|alright|all right|cool|got it|noted|understood|good|nice|"
            r"certo|esta bem|ta bem|ta|perfeito|otimo|entendi|combinado|boa|d'?accord|dac|parfait|super|compris|"
            r"tres bien|entendu|gut|alles klar|prima|verstanden|passt|perfekt|dobrze|dobra|jasne|rozumiem|swietnie|"
            r"spoko|👍|👌|🙂|😊")
THANKS_WORD = r"thanks?|thank you|cheers|obrigad[oa]|merci|danke|dziekuj\w*|dzieki"
ACK_RE = re.compile(rf"^\W*(?:(?:{ACK_WORD}|{THANKS_WORD})(?=\W|$)[\s!.,]*)+$")
ACK = {"en": "👍 Anything else? Just ask.", "pt": "👍 Mais alguma coisa? É só perguntar.",
       "fr": "👍 Autre chose ? Demandez-moi.", "de": "👍 Noch etwas? Fragen Sie einfach.", "pl": "👍 Coś jeszcze? Pytaj śmiało."}


def prepopulated(user, text, lang, meta, context=""):
    """A pre-populated answer (answers.py) for the questions people actually send, or None. No model involved, so it
    goes out instantly even while the model sleeps, and it can't drift from our data."""
    import answers
    t0 = time.time()
    try:
        reply = answers.quick(text, lang, trails_in(text + " " + context), context)
    except Exception as e:
        log.warning("prepopulated answer failed, model answers instead: %s", e)
        return None
    if not reply:
        return None
    if meta is not None:
        meta["answer"] = {"latency_ms": int((time.time() - t0) * 1000), "model": "prepopulated", "context": {}}
        meta["events"].append(("answer_sent", {"lang": lang, "latency_ms": meta["answer"]["latency_ms"],
                                               "source": "prepopulated"}))
    store.add_turn(user, text, reply)
    return reply


def quick_reply(user, text, meta, u=None):
    """What needs no model: "thanks". Everything else is answered by the model from the knowledge store (owner,
    2026-10-10: every fact in the MCP store, every answer from it; the canned answers of answers.py answered more
    than was asked and are no longer used for follow-ups)."""
    import answers
    u = u if u is not None else (store.get_user(user) or {})
    pre_lang = answers.detect_lang(text, fallback=(u or {}).get("lang") or guess_lang(text) or "en")
    if THANKS_RE.search(answers.fold(text)) and len(text) < 60:
        reply = THANKS[pre_lang if pre_lang in THANKS else "en"]
        store.add_turn(user, text, reply)
        return [{"type": "text", "body": reply}]
    hist = store.history(user, HISTORY_SINCE)
    last = next((m.get("content") or "" for m in reversed(hist) if m.get("role") == "assistant"), "")
    # not when our last message asked something: then "ok" is the answer to it
    if ACK_RE.match(answers.fold(text)) and len(text) < 40 and last and not last.rstrip().endswith("?"):
        lang = (u or {}).get("lang") or pre_lang
        reply = (THANKS if re.search(THANKS_WORD, answers.fold(text)) else ACK)[lang if lang in ACK else "en"]
        store.add_turn(user, text, reply)
        return [{"type": "text", "body": reply}]
    return None


def with_media(meta, msgs):
    """The webcam picture a tool returned, sent right after the reply; the "bus now" location request after that."""
    if meta and meta.get("image_url") and msgs:
        msgs = msgs + [{"type": "image", "url": meta["image_url"], "body": ""}]
    if meta and meta.get("ask_location") and msgs:
        msgs = msgs + [{"type": "location_request", "body": meta["ask_location"]}]
    return msgs


def respond(user, text, lang, meta, c):
    """Answer a request. Getting from A to B: first ask where the visitor is staying (owner, 2026-10-05),
    unless the message gives both ends ("bus from Funchal to Pico do Areeiro") or they told us before.
    "Transfer from the airport" has no end: where they stay is the destination."""
    base = (store.get_user(user) or {}).get("base")
    if base and c.get("intent") == "transport" and trails_in(text):  # trail trips only; a hint, not a taxi trip to build
        text = f"{text}\n(Context, not from this message: the visitor said earlier they stay in {base}. Use it only if "\
               "the answer can't be given without a starting point.)"
    return answer(user, text, lang, meta, c)


def fmt_distance(m, lang):
    if m < 1000:
        return f"{max(10, round(m, -1)):.0f} m"
    km = f"{m / 1000:.1f}" if m < 100_000 else f"{m / 1000:.0f}"
    return (km if lang == "en" else km.replace(".", ",")) + " km"


def ask_location(lang):
    return {"type": "location_request", "body": LOC_ASK[lang]}


def guide_link(user, route, lang, meta=None, via=None, campaign=None):
    """→ (personal guide link, route title in the visitor's language)."""
    token = store.new_guide_token(user, route["id"])
    if meta is not None:
        meta["events"].append(("guide_link_sent", {"session": token, "route": route["id"], "lang": lang,
                                                   "campaign": campaign, "via": via}))
    return f"{GUIDE_URL}?r={route['id']}&l={lang}&t={token}", route["title"].get(lang) or route["title"]["en"]


def offline_note(rid, lang):
    return OFFLINE_NOTE["pr1" if rid == "pr1" else "other"][lang]


def welcome(user, rid, lang, meta=None, campaign=None):
    route = geo.load_route(rid)
    if not route:
        return {"type": "text", "body": ASK[lang]}
    link, title = guide_link(user, route, lang, meta, via="campaign", campaign=campaign)
    return {"type": "text", "body": WELCOME[lang].format(title=title, link=link, note=offline_note(rid, lang))}


def handle_location(user, lat, lon, meta=None):
    """A shared pin → the guide link for the route that starts nearby, or how far PR1 is."""
    lang = (store.get_user(user) or {}).get("lang") or "en"
    if not accepted(user):
        meta = meta if meta is not None else {"events": []}
        meta["lang"] = lang
        return [consent_prompt(user, lang)]
    state = (store.get_user(user) or {}).get("state") or ""
    if state.startswith("busnow:"):  # the pin answers a "bus now" question
        store.set_user(user, state="ready")
        pending = json.loads(state.removeprefix("busnow:"))
        if time.time() - pending["at"] <= BUS_NOW_TTL:
            if meta is not None:
                meta["lang"] = lang
                meta["events"].append(("location_shared", {"lat": lat, "lon": lon, "lang": lang, "for": "bus_now"}))
            body = bus_now_answer(user, lat, lon, lang, pending, meta)
            if body:
                store.add_turn(user, "(shared location)", body)
                return [{"type": "text", "body": body}]
    if state.startswith("nearby:"):
        store.set_user(user, state="ready")
        pending = json.loads(state.removeprefix("nearby:"))
        if time.time() - pending["at"] <= NEARBY_TTL:
            meta = meta if meta is not None else {"events": []}
            meta["lang"] = lang
            meta["events"].append(("location_shared", {"lat": lat, "lon": lon, "lang": lang, "for": "nearby"}))
            T = NEARBY_T.get(lang) or NEARBY_T["en"]
            body = nearby_answer(lat, lon, T["you_head"], T["you"], lang, bool(EASY_Q.search(pending["text"])))
            store.add_turn(user, "(shared location)", body)
            return [{"type": "text", "body": body}]
            q = (f"{pending['text']}\n\n{SHARED_PIN}: {lat:.5f}, {lon:.5f}. Call find_trails with "
                 "near_lat/near_lon set to it. List only trails find_trails returns (open, closest first) with how far "
                 "each start is.]")
            return [{"type": "text", "body": answer(user, q, lang, meta)}]
    route, dist = geo.nearest_route(lat, lon)
    if meta is not None:
        meta["lang"] = lang
        meta["events"].append(("location_shared", {"lat": lat, "lon": lon, "lang": lang,
                                                   "nearest_route": route and route["id"],
                                                   "distance_m": None if dist is None else int(dist)}))
    if route and dist <= NEAR_M:
        link, title = guide_link(user, route, lang, meta, via="location")
        return [{"type": "text", "body": LOC_NEAR[lang].format(
            dist=fmt_distance(dist, lang), title=title, link=link, note=offline_note(route["id"], lang))}]
    status = str(live_status().get("status", "")).upper()
    word = STATUS_WORDS.get(status, {}).get(lang, status.lower() or "?")
    far = geo.distance_m(lat, lon, *AREEIRO)
    return [{"type": "text", "body": LOC_FAR[lang].format(dist=fmt_distance(far, lang), status=word)}]


def handle(user, text=None, choice=None, meta=None):
    """Return a list of outgoing messages: {"type": "text", "body": ...} or a picker.

    `meta` (optional dict with an "events" list) is filled with what happened, for the
    analytics record written by app.py: language, question labels, events.

    Before Accept nothing needs the model: greetings are recognised by their words, the language from the
    greeting or the message, and anything that isn't a greeting waits for Accept and is then answered. The
    language menu is sent only when the language can't be told, and only once."""
    meta = meta if meta is not None else {"events": []}
    meta.setdefault("events", [])
    u = store.get_user(user)
    state = (u or {}).get("state") or ""

    if choice in LANGS:  # tapped a row in the picker
        rest = state.partition(":")[2]  # "picking:<campaign tag>" or "picking:q:<message waiting>"
        tag = rest if known_tag(rest) else ""
        waiting = rest if rest.startswith("q:") else ""
        store.set_user(user, lang=choice, state="ready")
        meta["lang"] = choice
        meta["events"].append(("language_selected", {"lang": choice, "campaign": tag or None}))
        if known_tag(tag):
            meta["campaign"] = tag
        if not accepted(user):  # the menu is also the privacy notice: choosing a language accepts it
            store.set_user(user, state="notice:" + (waiting or (f"c:{tag}" if known_tag(tag) else "")))
            return handle_consent(user, True, meta)
        if tag in CAMPAIGNS:
            return [welcome(user, CAMPAIGNS[tag], choice, meta, campaign=tag)]
        return [{"type": "text", "body": ASK[choice]}]

    text = (text or "").strip()
    if not text:
        return [picker()] if not u or not u.get("lang") else []

    m = re.search(r"#([a-z0-9-]+)", text.lower())
    tag = m.group(1) if m and known_tag(m.group(1)) else ""
    if is_greeting(text):
        meta["campaign"] = tag or None
        meta["warm_up"] = True  # a first hello: load the model now, so the first question is answered quickly
        if tag in CAMPAIGNS:  # a campaign QR: picker → welcome + that route's guide link
            store.set_user(user, state=f"picking:{tag}")
            meta["campaign"] = tag
            meta["events"].append(("qr_scanned", {"campaign": tag, "source": "qr"}))
            return [picker()]
        if tag:  # a website link: the page is the source; its greeting is in the page's language
            store.set_user(user, source=tag)
            meta["campaign"] = tag
            meta["events"].append(("qr_scanned", {"campaign": tag, "source": "web"}))
        # The greeting's language counts when the visitor typed it or it came from a website page; the
        # general QR's Portuguese "Olá Levadinho!" says nothing about the visitor's language.
        g = greeting_lang(text) if (tag or "levadinho" not in text.lower()) else None
        known = (u or {}).get("lang")
        if not accepted(user):
            if g and (g != known or not state.startswith("notice:")):
                store.set_user(user, lang=g)
                meta["lang"] = g
                return [consent_prompt(user, g)]
            if known or g:
                return [] if state.startswith("notice:") else [consent_prompt(user, known or g)]
            if state.startswith("picking") and not tag:
                return []  # the menu is already on screen
            store.set_user(user, state=f"picking:{tag}" if tag else "picking")
            return [picker()]
        lang = g or known or "en"
        store.set_user(user, lang=lang, state="ready")
        meta["lang"] = lang
        return [{"type": "text", "body": ASK[lang]}]

    if text.lower().strip(" !?.") in CHANGE_WORDS:
        store.set_user(user, state="picking")
        return [picker()]

    if text.lower().strip(" !?.") in PRIVACY_WORDS:
        return [consent_prompt(user, (u or {}).get("lang") or "en")]

    word = text.lower().strip(" !?.")
    if word in GUIDE_WORDS:  # "guide" / "guia"… → ask for a location pin with WhatsApp's button
        lang = (u or {}).get("lang") or GUIDE_WORDS[word] or "en"
        meta["lang"] = lang
        if not accepted(user):
            return [consent_prompt(user, lang)]
        meta["events"].append(("location_requested", {"lang": lang}))
        return [ask_location(lang)]

    if not accepted(user):  # nothing is answered before the notice is accepted; what they wrote waits for it
        waiting = state.partition(":")[2] if state.startswith(("notice:q:", "picking:q:")) else ""
        waiting = f"{waiting}\n{text}" if waiting else f"q:{text}"
        meta["warm_up"] = True  # app.py starts the model now, so the answer is quick after Accept
        # Never silent (owner, 2026-10-05: a bot that says nothing looks hung): a language we can't tell → English.
        lang = guess_lang(text) or (u or {}).get("lang") or "en"
        store.set_user(user, lang=lang)
        meta["lang"] = lang
        return [consent_prompt(user, lang, waiting)]

    if state.startswith("base:"):  # the answer to "where are you staying?"
        _, lang, original = state.split(":", 2)
        if "?" not in text and len(text) <= 60:
            c = classify(original)  # before any change, so a replay after LLMDown starts from the same state
            store.set_user(user, base=text, state="ready")
            meta.update(lang=lang, is_question=True, intent=c["intent"], topic=c["topic"], trail=c["trail_code"])
            return with_media(meta, [{"type": "text", "body": answer(user, f"{original}\n(Staying in: {text})", lang, meta, c)}])
        store.set_user(user, state="ready")  # a new question instead: carry on with it

    # Pre-populated answers first (owner, 2026-10-10): no model needed, so they go out even while it sleeps.
    ready = reopen_reply(user, text, (u or {}).get("lang"), meta) or quick_reply(user, text, meta, u)
    if ready is not None:
        return ready

    c = classify(text)
    meta.update(lang=c["lang"], is_question=c["is_question"])
    if c["is_question"]:
        meta.update(intent=c["intent"], topic=c["topic"], trail=c["trail_code"])
        meta["events"].append(("question_asked", {"lang": c["lang"], "intent": c["intent"], "topic": c["topic"],
                                                  "trail_code": c["trail_code"],
                                                  "trail_status": str(live_status().get("status", ""))}))
    if not u or not u.get("lang"):
        store.set_user(user, lang=c["lang"], state="ready")
    # Questions are answered in the language they're written in; anything else in the chosen one.
    lang = c["lang"] if c["is_question"] or not (u or {}).get("lang") else u["lang"]
    meta["lang"] = lang
    return with_media(meta, [{"type": "text", "body": respond(user, text, lang, meta, c)}])

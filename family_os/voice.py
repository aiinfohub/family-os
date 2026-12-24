"""One spoken turn: a small local speech model hears the question, picks a lookup, and speaks the result.

The speech model is ears, router and mouth only. Every household fact that is spoken comes from a
Family OS lookup, never from the model's own words, so it cannot invent where something is.
It runs in llama.cpp on this computer (scripts/start_voice.ps1); nothing leaves the house.
"""
import base64
import io
import json
import os
import re
import urllib.error
import urllib.request
import wave

from .brief import ask, evening_brief
from .providers import ProviderError

URL = os.environ.get('FAMILY_OS_VOICE_URL', 'http://127.0.0.1:8090')
VOICE = os.environ.get('FAMILY_OS_VOICE_NAME', 'female')
HELP = 'I can tell you where something was last seen, what is on tomorrow, or remember something you tell me.'
SYSTEM = ('You route requests for a family home assistant. Call exactly one tool. '
          'A question about where an item is: where_is. A question about plans, the calendar or tomorrow: plans. '
          'A statement telling you where something is, or about a plan, need or chore: remember, with the statement in the speaker\'s own words. '
          'Never answer from your own knowledge. Examples: '
          '"Where are my glasses?" -> where_is(item="glasses"). "I can\'t find the charger." -> where_is(item="charger"). '
          '"What do we have tomorrow?" -> plans(). '
          '"The glasses are on the desk." -> remember(note="The glasses are on the desk."). '
          '"I left the charger in the kitchen." -> remember(note="I left the charger in the kitchen."). '
          '"Sam has football on Thursday at five." -> remember(note="Sam has football on Thursday at five."). '
          '"We need more bread." -> remember(note="We need more bread.").')
TOOLS = [{'type': 'function', 'function': {'name': name, 'description': description, 'parameters': {'type': 'object', 'properties': properties, 'required': list(properties)}}}
         for name, description, properties in (
    ('where_is', 'Look up where a household item was last seen.', {'item': {'type': 'string', 'description': 'the item, for example keys'}}),
    ('plans', "Get tomorrow's plans and heavy days from the family calendar.", {}),
    ('remember', 'Save a statement the person makes, such as where an item is now.', {'note': {'type': 'string', 'description': "the person's statement in their own words"}}),
)]


def _post(path, body, raw=False):
    request = urllib.request.Request(URL + path, json.dumps(body).encode(), {'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.read() if raw else json.load(response)
    except (OSError, ValueError) as error:  # URLError and timeouts are OSError
        raise ProviderError(f'The voice model is not answering ({error}). Start it with scripts/start_voice.ps1, or type your question.')


def available():
    try:
        with urllib.request.urlopen(URL + '/health', timeout=2) as response:
            return response.status == 200
    except OSError:
        return False


def to_16k(wav):
    """Phone-quality (8 kHz) audio is misheard badly by the model (word error 0.43 vs 0.00 once upsampled to 16 kHz); other audio is left alone.
    ponytail: only upsampling, no high-pass or loudness step: they changed nothing in tests. Needs numpy, else the audio goes as it is."""
    try:
        import numpy as np
        with wave.open(io.BytesIO(wav)) as f:
            rate, width, channels = f.getframerate(), f.getsampwidth(), f.getnchannels()
            frames = f.readframes(f.getnframes())
        if not (rate < 16000 and width == 2 and channels == 1): return wav
        x = np.frombuffer(frames, dtype=np.int16).astype(np.float64)
        y = np.interp(np.arange(len(x) * 16000 // rate) * rate / 16000, np.arange(len(x)), x).astype(np.int16)
        out = io.BytesIO()
        with wave.open(out, 'wb') as f:
            f.setnchannels(1); f.setsampwidth(2); f.setframerate(16000); f.writeframes(y.tobytes())
        return out.getvalue()
    except (ImportError, wave.Error, EOFError, ValueError):
        return wav


def hear(wav):
    wav = to_16k(wav)
    audio = {'type': 'input_audio', 'input_audio': {'data': base64.b64encode(wav).decode(), 'format': 'wav'}}
    out = _post('/v1/chat/completions', {'temperature': 0, 'max_tokens': 200, 'messages': [
        {'role': 'system', 'content': 'Perform ASR in English.'}, {'role': 'user', 'content': [audio]}]})
    return ' '.join(str(out['choices'][0]['message'].get('content') or '').split())


# Sentences the small model kept misfiling are settled here in plain code; it only sorts real questions.
# ponytail: word lists, English only. Extend them from real misroutes in the voice log rather than retuning the prompt.
# A leading "um", "so" or "hey" does not hide a question; "what's" is a question, "can't" is not.
ASKING = re.compile(r"^((um|uh|so|hey|hi|okay|ok|and|oh)[ ,]+)*(where|what|which|who|when|how|is|are|do|does|did|have|has|can|could|will|should|any|anything|give|read|tell|show|help|find)\b(?!'t)"
                    r"|\b(can't find|cannot find|can not find|looking for|lost|seen|where|missing|wonder|wondering|locate|vanished|disappeared|misplaced|nowhere|gone)\b")
# Small talk only counts when nothing else is said: "Hello, I left the keys in the kitchen" is a statement.
PHRASE = re.compile(r"^(hi|hello|hey|how are you( doing)?|how's it going|good (morning|afternoon|evening|night)|thanks|thank you|cheers|bye|goodbye|see you( \w+)?|take care|okay|ok|alright|all right|sounds good|great|wonderful|"
                    r"perfect|lovely|cool|nice|awesome|sure|fine|got it|no problem|not a problem|no worries|never mind|that is all|that's all|you're welcome|you are welcome)\b[ ,.!]*")
FILLER = re.compile(r"^(there|everyone|everybody|all|so much|a lot|very much|again|now|for now|at all|that is perfect|that's perfect|that's great|mate|buddy)\b[ ,.!]*")
CHATTY = re.compile(r"^(you are|you're|testing)\b")
REPLY = (('thank', "You're welcome."), ('cheers', "You're welcome."), ('bye', 'Bye.'), ('see you', 'Bye.'), ('take care', 'Bye.'), ('good night', 'Good night.'),
         ('hello', 'Hello.'), ('hi', 'Hello.'), ('hey', 'Hello.'), ('good', 'Hello.'))


def _plain(text):
    return ' '.join(text.casefold().replace('’', "'").split()).lstrip(' ,.')


def small_talk(plain):
    """True for greetings, thanks and goodbyes with nothing else said."""
    if CHATTY.match(plain): return True
    seen = False
    while plain:
        step = PHRASE.match(plain) or (FILLER.match(plain) if seen else None)
        if not step: return False
        seen, plain = True, plain[step.end():]
    return seen


def chat_reply(text):
    """A short friendly line for small talk, or None when the sentence is something else."""
    plain = _plain(text)
    if not small_talk(plain): return None
    return next((line for start, line in REPLY if plain.startswith(start)), 'Okay.')


def plain_route(text):
    """The routing for a sentence that needs no model, or None when the model should sort it."""
    plain = _plain(text)
    if re.search(r"\bbrief\b", plain) and not re.search(r"\b(is|are|was)\b.*\bbrief\b|\bthe brief (is|was|will|has)\b", plain): return [('plans', {})]
    if small_talk(plain): return []  # first: "how are you?" is chat, not a question about the house
    if '?' in plain or ASKING.search(plain): return None
    if len(plain.split()) < 2: return []
    return [('remember', {'note': text.strip()})]


def route(text):
    """The tool calls for this sentence, as (name, arguments) pairs. Empty when none applies."""
    quick = plain_route(text)
    if quick is not None:
        return quick
    out = _post('/v1/chat/completions', {'temperature': 0, 'max_tokens': 200, 'tools': TOOLS, 'messages': [
        {'role': 'system', 'content': SYSTEM}, {'role': 'user', 'content': text}]})
    calls = []
    for call in out['choices'][0]['message'].get('tool_calls') or []:
        try:
            arguments = json.loads(call['function'].get('arguments') or '{}')
        except ValueError:
            continue
        if isinstance(arguments, dict):
            calls.append((call['function'].get('name'), arguments))
    return calls


def say(text):
    return _post('/v1/audio/speech', {'input': text, 'voice': VOICE}, raw=True)


def converse(app, text, calls):
    """The answer to speak. `calls` is the model's routing; the facts come from the lookups below."""
    notes = [str(a.get('note') or '').strip() for name, a in calls if name == 'remember']
    notes = [n for n in notes if n]
    if notes:  # a statement: save it and say nothing else, even if the model also asked for a lookup
        for note in notes:
            app.capture_soon(note[:500])
        return 'Noted. ' + ' '.join(notes)
    if not calls and chat_reply(text):  # small talk: a friendly word, no lookup
        return chat_reply(text)
    answers = []
    for name, arguments in calls:
        if name == 'where_is' and str(arguments.get('item') or '').strip():
            answers.append(ask(app.store, app.visual_memory, str(arguments['item'])[:200])['answer'])
        elif name == 'plans':
            answers.append(' '.join(evening_brief(app.store, app.visual_memory)['say']))
    if answers:
        return ' '.join(dict.fromkeys(answers))
    # The model chose nothing usable: fall back to the plain word lookup, and to a fixed line, never to the model's own text.
    looked = ask(app.store, app.visual_memory, text[:200])
    return looked['answer'] if looked['found'] else HELP


def typed(app, text):
    """The Ask box, typed or dictated: a statement is saved as a note like a spoken one; a question is looked up (no model)."""
    text = str(text or '').strip()
    calls = plain_route(text)
    if calls:
        return {'answer': converse(app, text[:500], calls), 'noted': calls[0][0] == 'remember'}
    return ask(app.store, app.visual_memory, text)


def speech(payload):
    """Text the page already shows (the brief, a typed answer), spoken in the model's voice."""
    text = str(payload.get('text') or '').strip()
    if not 0 < len(text) <= 2000:
        raise ValueError('Give up to 2000 characters to read aloud')
    return {'audio': base64.b64encode(say(text)).decode()}


def turn(app, payload):
    try:
        wav = base64.b64decode(str(payload.get('audio') or ''), validate=True)
    except ValueError:
        raise ValueError('The recording could not be read')
    if not 1000 < len(wav) <= 4 * 1024 * 1024:
        raise ValueError('Record a question of up to about a minute')
    heard = hear(wav)
    if not heard:
        return {'heard': '', 'answer': 'I did not catch that.', 'audio': None}
    answer = converse(app, heard, route(heard))
    return {'heard': heard, 'answer': answer, 'audio': base64.b64encode(say(answer)).decode()}

import base64
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from family_os import voice
from family_os.brief import PHOTO_ASK
from family_os.providers import ProviderError
from family_os.server import App

NOW = datetime(2026, 11, 15, 19, tzinfo=ZoneInfo('America/New_York'))
WAV = base64.b64encode(b'RIFF' + b'\0' * 2000).decode()


class VoiceTest(unittest.TestCase):
    """The speech model is replaced by fixed answers; these check what Family OS does with its routing."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        with patch('family_os.server.provider_from_environment', return_value=None):
            self.app = App(Path(self.tmp.name) / 'fictional.db')
        self.app.visual_memory.add_item('keys', 'bunch of keys', '')

    def tearDown(self):
        self.app.store.connection.close()
        self.tmp.cleanup()

    def turn(self, heard, calls):
        with patch.object(voice, 'hear', return_value=heard), patch.object(voice, 'route', return_value=calls), patch.object(voice, 'say', return_value=b'sound') as say:
            reply = voice.turn(self.app, {'audio': WAV})
        return reply, say

    def test_a_question_is_answered_from_the_lookup_and_spoken(self):
        reply, say = self.turn('Where are my keys?', [('where_is', {'item': 'keys'})])
        self.assertEqual(reply['answer'], 'I have no recorded place for the keys yet. ' + PHOTO_ASK)
        say.assert_called_once_with(reply['answer'])
        self.assertEqual(base64.b64decode(reply['audio']), b'sound')

    def test_a_statement_is_saved_as_a_note_and_any_stray_lookup_is_dropped(self):
        reply, _ = self.turn('The keys are in the car.', [('where_is', {'item': 'keys'}), ('remember', {'note': 'The keys are in the car.'})])
        self.assertEqual(reply['answer'], 'Noted. The keys are in the car.')
        self.assertIn('The keys are in the car.', [row['raw_text'] for row in self.app.store.active()])

    def test_the_model_never_supplies_the_facts(self):
        # No tool chosen: the plain word lookup answers, and small talk gets a fixed line.
        self.assertEqual(self.turn('keys please', [])[0]['answer'], 'I have no recorded place for the keys yet. ' + PHOTO_ASK)
        self.assertEqual(self.turn('x', [('where_is', {'item': ''}), ('made_up', {})])[0]['answer'], voice.HELP)
        self.assertIn('Nothing is on the calendar for tomorrow.', self.turn('Plans?', [('plans', {})])[0]['answer'])

    def test_the_ask_box_saves_a_typed_statement_and_answers_a_question(self):
        with patch.object(voice, '_post', side_effect=AssertionError('model must not run')):
            self.assertEqual(voice.typed(self.app, 'The screwdriver is near the door.')['answer'], 'Noted. The screwdriver is near the door.')
            self.assertIn('The screwdriver is near the door.', [row['raw_text'] for row in self.app.store.active()])
            self.assertFalse(voice.typed(self.app, 'Where is the umbrella?')['found'])

    def test_statements_greetings_and_the_brief_are_routed_without_the_model(self):
        with patch.object(voice, '_post', side_effect=AssertionError('model must not run')):
            self.assertEqual(voice.route('Swimming is cancelled this week.'), [('remember', {'note': 'Swimming is cancelled this week.'})])
            self.assertEqual(voice.route('Grandma is visiting next Saturday.')[0][0], 'remember')
            self.assertEqual(voice.route('Good morning.'), [])
            self.assertEqual(voice.route('Read me the evening brief.'), [('plans', {})])
        for question in ('Where are my keys?', "I can't find the charger.", 'Hey, have you seen the wallet', 'Do we have swimming tomorrow?', 'Help me find the umbrella.'):
            self.assertIsNone(voice.plain_route(question), question)  # these still go to the model

    def test_missing_wondering_and_cant_are_sorted_correctly(self):
        for question in ('The umbrella is missing.', 'I wonder where the bike helmet is.', "I'm wondering where my glasses are.", 'Nobody can locate the lunchbox.'):
            self.assertIsNone(voice.plain_route(question), question)  # a lookup: the model sorts it
        self.assertEqual(voice.plain_route("Can't make it to yoga on Friday.")[0][0], 'remember')

    def test_small_talk_gets_a_friendly_word_and_no_action(self):
        for hello in ('Cheers, thanks.', 'See you later.', 'No problem.', 'Thanks', 'Take care.', 'Alright, see you tomorrow.', 'Hello there'):
            self.assertEqual(voice.plain_route(hello), [], hello)
        self.assertEqual(self.turn('Thanks', [])[0]['answer'], "You're welcome.")
        self.assertEqual(self.turn('See you later.', [])[0]['answer'], 'Bye.')
        self.assertEqual(self.turn('Hello there', [])[0]['answer'], 'Hello.')
        self.assertEqual(self.app.store.active(), [])

    def test_a_greeting_does_not_swallow_a_statement_and_brief_must_be_a_word(self):
        for statement in ('Hello, I left the keys in the kitchen', 'Thanks, the keys are in the car', 'My briefcase is in the car'):
            self.assertEqual(voice.plain_route(statement), [('remember', {'note': statement})], statement)
        self.assertEqual(voice.plain_route('Run through the brief for tonight.'), [('plans', {})])

    def test_phone_audio_is_upsampled_to_16k_and_other_audio_is_left_alone(self):
        import io, wave
        def make(rate):
            out = io.BytesIO()
            with wave.open(out, 'wb') as f:
                f.setnchannels(1); f.setsampwidth(2); f.setframerate(rate); f.writeframes(b'\x01\x00' * rate)
            return out.getvalue()
        with wave.open(io.BytesIO(voice.to_16k(make(8000)))) as f:
            self.assertEqual((f.getframerate(), f.getnframes() // 16000), (16000, 1))
        clean = make(24000)
        self.assertEqual(voice.to_16k(clean), clean)
        self.assertEqual(voice.to_16k(b'RIFF' + b'\0' * 2000), b'RIFF' + b'\0' * 2000)  # not a readable wav: untouched

    def test_shown_text_is_read_aloud_in_the_model_voice(self):
        with patch.object(voice, 'say', return_value=b'sound') as say:
            self.assertEqual(base64.b64decode(voice.speech({'text': ' Tomorrow is busy. '})['audio']), b'sound')
        say.assert_called_once_with('Tomorrow is busy.')
        for bad in ('', 'x' * 2001):
            with self.assertRaises(ValueError): voice.speech({'text': bad})

    def test_silence_bad_audio_and_a_stopped_model_are_handled(self):
        reply, say = self.turn('', [])
        self.assertEqual((reply['answer'], reply['audio']), ('I did not catch that.', None))
        say.assert_not_called()
        for bad in ('', 'not base64!', base64.b64encode(b'tiny').decode()):
            with self.assertRaises(ValueError): voice.turn(self.app, {'audio': bad})
        with patch.object(voice, 'URL', 'http://127.0.0.1:9'):  # nothing listens here
            self.assertFalse(voice.available())
            with self.assertRaises(ProviderError): voice.turn(self.app, {'audio': WAV})


if __name__ == '__main__':
    unittest.main()

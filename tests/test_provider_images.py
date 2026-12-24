import base64
import io
import json
import unittest
from unittest.mock import Mock, patch

from family_os.providers import LocalChatProvider, ProviderError


class ProviderImageTests(unittest.TestCase):
    # Transport fixtures only; deliberately not presented as decoded image tests.
    png = b'\x89PNG\r\n\x1a\ntransport-test'
    jpeg = b'\xff\xd8\xfftransport-test'

    def request(self, kind, images=()):
        response = {'message': {'content': '{"objects": []}'}} if kind == 'ollama' else {
            'choices': [{'message': {'content': '{"objects": []}'}}]}
        preflight = Mock()
        with patch('family_os.providers.urlopen', return_value=io.BytesIO(json.dumps(response).encode())) as http:
            result = LocalChatProvider(kind=kind, preflight=preflight).complete(
                system='Inspect visible evidence only.', user='Describe this scene.',
                schema={'type': 'object'}, images=images)
        preflight.assert_called_once()
        self.assertEqual(result, {'objects': []})
        return json.loads(http.call_args.args[0].data)

    def test_ollama_image_bytes_and_order(self):
        payload = self.request('ollama', (self.png, self.jpeg))
        message = payload['messages'][1]
        self.assertEqual(message['content'], 'Describe this scene.')
        self.assertEqual([base64.b64decode(x) for x in message['images']], [self.png, self.jpeg])
        self.assertFalse(payload['think'])
        self.assertEqual(payload['keep_alive'], '2m')

    def test_lmstudio_mime_and_content_parts(self):
        parts = self.request('lmstudio', (self.png, self.jpeg))['messages'][1]['content']
        self.assertEqual(parts[0], {'type': 'text', 'text': 'Describe this scene.'})
        for part, mime, raw in zip(parts[1:], ['image/png', 'image/jpeg'], [self.png, self.jpeg]):
            prefix, encoded = part['image_url']['url'].split(',')
            self.assertEqual(prefix, 'data:' + mime + ';base64')
            self.assertEqual(base64.b64decode(encoded), raw)

    def test_text_only_requests_keep_original_shape(self):
        for kind in ['ollama', 'lmstudio']:
            self.assertEqual(self.request(kind)['messages'][1],
                             {'role': 'user', 'content': 'Describe this scene.'})

    def test_invalid_or_oversize_inputs_never_call_backend(self):
        for images in [(b'not an image',), ('C:/private.png',), (None,),
                       (self.png,) * 5, (self.png + b'x' * (20 * 1024 * 1024),)]:
            with self.subTest(images_type=str(type(images[0]))):
                preflight = Mock()
                with patch('family_os.providers.urlopen') as http:
                    with self.assertRaises(ProviderError):
                        LocalChatProvider(preflight=preflight).complete(
                            system='', user='', schema={}, images=images)
                http.assert_not_called()
                preflight.assert_not_called()

    def test_resource_guard_blocks_vision_request(self):
        with patch('family_os.providers.urlopen') as http:
            with self.assertRaisesRegex(RuntimeError, 'VRAM'):
                LocalChatProvider(preflight=Mock(side_effect=RuntimeError('VRAM unavailable'))).complete(
                    system='', user='', schema={}, images=(self.png,))
            http.assert_not_called()

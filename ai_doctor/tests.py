import io
import json
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from PIL import Image

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings

from baghbaan.storage import bootstrap_storage, resolve_storage_paths
from .models import AISetting, ChatSession, Diagnosis
from .services import AIDoctorService


def _make_valid_image_bytes(fmt='JPEG', color=(34, 139, 34), size=(16, 16), pad_to_bytes=0):
    buf = io.BytesIO()
    Image.new('RGB', size, color=color).save(buf, format=fmt)
    data = buf.getvalue()
    if pad_to_bytes and len(data) < pad_to_bytes:
        data = data + (b'\x00' * (pad_to_bytes - len(data)))
    return data

User = get_user_model()


class StorageBootstrapTests(TestCase):
    def test_resolve_storage_paths_defaults_and_volume(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop('DATA_DIR', None)
                os.environ.pop('RAILWAY_VOLUME_MOUNT_PATH', None)
                os.environ.pop('SQLITE_PATH', None)
                os.environ.pop('MEDIA_ROOT', None)
                db_path, media_root = resolve_storage_paths(base)
                self.assertEqual(db_path, base / 'db.sqlite3')
                self.assertEqual(media_root, base / 'media')

            vol = base / 'volume'
            with patch.dict(os.environ, {'RAILWAY_VOLUME_MOUNT_PATH': str(vol)}):
                db_path, media_root = resolve_storage_paths(base)
                self.assertEqual(db_path, vol / 'db.sqlite3')
                self.assertEqual(media_root, vol / 'media')

    def test_bootstrap_storage_seeds_once_without_overwriting(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / 'app'
            vol = Path(tmp) / 'data'
            (base / 'media' / 'sample').mkdir(parents=True)
            (base / 'db.sqlite3').write_bytes(b'seed-db')
            (base / 'media' / 'sample' / 'leaf.jpg').write_bytes(b'seed-img')

            with patch.dict(os.environ, {'RAILWAY_VOLUME_MOUNT_PATH': str(vol)}):
                first = bootstrap_storage(base)
                self.assertTrue(first['db_seeded'])
                self.assertEqual(first['media_copied'], 1)
                self.assertEqual((vol / 'db.sqlite3').read_bytes(), b'seed-db')
                self.assertEqual((vol / 'media' / 'sample' / 'leaf.jpg').read_bytes(), b'seed-img')

                # Simulate live runtime edits on persistent volume; next boot must preserve them
                (vol / 'db.sqlite3').write_bytes(b'live-db-updated')
                (vol / 'media' / 'sample' / 'leaf.jpg').write_bytes(b'live-img-updated')
                (base / 'media' / 'sample' / 'new_bundled.jpg').write_bytes(b'new-bundled')

                second = bootstrap_storage(base)
                self.assertFalse(second['db_seeded'])
                self.assertEqual(second['media_copied'], 1)
                self.assertEqual((vol / 'db.sqlite3').read_bytes(), b'live-db-updated')
                self.assertEqual((vol / 'media' / 'sample' / 'leaf.jpg').read_bytes(), b'live-img-updated')
                self.assertEqual((vol / 'media' / 'sample' / 'new_bundled.jpg').read_bytes(), b'new-bundled')


class GeminiIntegrationTests(TestCase):
    def setUp(self):
        self._media_tmp = tempfile.TemporaryDirectory()
        self._media_override = override_settings(MEDIA_ROOT=self._media_tmp.name)
        self._media_override.enable()
        self.user = User.objects.create_user(username='ai_tester', password='password123', city='Lahore')

    def tearDown(self):
        self._media_override.disable()
        self._media_tmp.cleanup()

    def _sample_image(self, color=(34, 139, 34), name='leaf.jpg', fmt='JPEG', pad_to_bytes=0):
        content_type = 'image/png' if fmt == 'PNG' else 'image/jpeg'
        return SimpleUploadedFile(name, _make_valid_image_bytes(fmt=fmt, color=color, pad_to_bytes=pad_to_bytes), content_type=content_type)

    def test_diagnose_image_uses_live_gemini_when_key_configured(self):
        payload = {
            'is_plant': True,
            'species_en': 'Rose',
            'species_ur': 'گلاب',
            'scientific_name': 'Rosa',
            'disease_en': 'Black Spot',
            'disease_ur': 'کالا دھبہ',
            'confidence': 91.5,
            'symptoms': 'Dark spots on leaves',
            'advice_ur': 'متاثرہ پتے ہٹا کر نیم کا تیل اسپرے کریں۔',
            'advice_roman': 'Mutasira pattay hata kar neem oil spray karein.',
            'advice_en': 'Prune affected leaves and apply neem oil spray.',
        }
        mock_client = MagicMock()
        mock_client.models.generate_content.return_value = SimpleNamespace(text=json.dumps(payload))

        with patch.dict(os.environ, {'GEMINI_API_KEY': 'test-live-key', 'GEMINI_MODEL': 'gemini-3.6-flash'}):
            with patch('google.genai.Client', return_value=mock_client):
                diag = AIDoctorService.diagnose_image(self.user, self._sample_image(), language='ur', city='Lahore')

        self.assertEqual(diag.provider_used, 'GEMINI_VISION')
        self.assertAlmostEqual(diag.confidence, 91.5)
        self.assertIn('Rose', diag.detected_species)
        self.assertIn('Black Spot', diag.detected_disease)
        mock_client.models.generate_content.assert_called_once()

    def test_diagnose_image_raises_value_error_for_non_plant(self):
        mock_client = MagicMock()
        mock_client.models.generate_content.return_value = SimpleNamespace(text=json.dumps({'is_plant': False}))

        with patch.dict(os.environ, {'GEMINI_API_KEY': 'test-live-key'}):
            with patch('google.genai.Client', return_value=mock_client):
                with self.assertRaises(ValueError):
                    AIDoctorService.diagnose_image(self.user, self._sample_image(color=(10, 20, 30)))

    def test_diagnose_image_retries_fallback_model_on_404(self):
        class ModelNotFoundError(Exception):
            code = 404

        payload = {
            'is_plant': True,
            'species_en': 'Mint',
            'species_ur': 'پودینہ',
            'disease_en': 'Healthy',
            'disease_ur': 'تندرست',
            'confidence': 95.0,
            'advice_ur': 'پودا صحت مند ہے۔',
            'advice_roman': 'Podha sehatmand hai.',
            'advice_en': 'Plant looks healthy.',
        }
        mock_client = MagicMock()
        mock_client.models.generate_content.side_effect = [
            ModelNotFoundError('404 models/custom-missing is not found'),
            SimpleNamespace(text=json.dumps(payload)),
        ]

        with patch.dict(os.environ, {'GEMINI_API_KEY': 'test-live-key', 'GEMINI_MODEL': 'custom-missing'}):
            with patch('google.genai.Client', return_value=mock_client):
                diag = AIDoctorService.diagnose_image(self.user, self._sample_image(color=(40, 120, 60)))

        self.assertEqual(diag.provider_used, 'GEMINI_VISION')
        self.assertEqual(mock_client.models.generate_content.call_count, 2)

    def test_diagnose_image_retries_fallback_model_on_503(self):
        class ModelBusyError(Exception):
            code = 503

        payload = {
            'is_plant': True,
            'species_en': 'Tomato',
            'species_ur': 'ٹماٹر',
            'disease_en': 'Early Blight',
            'disease_ur': 'ابتدائی جھلساؤ',
            'confidence': 89.0,
            'advice_ur': 'متاثرہ پتے ہٹا دیں۔',
            'advice_roman': 'Mutasira pattay hata dein.',
            'advice_en': 'Remove infected leaves.',
        }
        mock_client = MagicMock()
        mock_client.models.generate_content.side_effect = [
            ModelBusyError('503 UNAVAILABLE'),
            SimpleNamespace(text=json.dumps(payload)),
        ]

        with patch.dict(os.environ, {'GEMINI_API_KEY': 'test-live-key', 'GEMINI_MODEL': 'gemini-3.8-flash'}):
            with patch('google.genai.Client', return_value=mock_client):
                diag = AIDoctorService.diagnose_image(self.user, self._sample_image(color=(180, 40, 40)))

        self.assertEqual(diag.provider_used, 'GEMINI_VISION')
        self.assertEqual(mock_client.models.generate_content.call_count, 2)

    def test_chatbot_uses_live_gemini_and_falls_back_gracefully(self):
        session = ChatSession.objects.create(user=self.user)
        mock_client = MagicMock()
        mock_client.models.generate_content.return_value = SimpleNamespace(
            text='Lahore mein gulab ko rozana subah pani dein.'
        )

        with patch.dict(os.environ, {'GEMINI_API_KEY': 'test-live-key'}):
            with patch('google.genai.Client', return_value=mock_client):
                reply = AIDoctorService.ask_chatbot(self.user, session.id, 'Gulab ko pani kab dein?')

        self.assertEqual(reply, 'Lahore mein gulab ko rozana subah pani dein.')

        mock_client.models.generate_content.side_effect = RuntimeError('quota exceeded')
        with patch.dict(os.environ, {'GEMINI_API_KEY': 'test-live-key'}):
            with patch('google.genai.Client', return_value=mock_client):
                fallback_reply = AIDoctorService.ask_chatbot(self.user, session.id, 'Rose care tips')

        self.assertIn('Rose', fallback_reply)

    def test_tc06_upload_validation_boundaries_double_extension_and_random_name(self):
        # 4.9 MB & exact 5.0 MB accepted; 5.1 MB rejected
        f_49 = self._sample_image(color=(1, 2, 3), name='leaf49.jpg', pad_to_bytes=4_900_000)
        f_50 = self._sample_image(color=(4, 5, 6), name='leaf50.png', fmt='PNG', pad_to_bytes=5 * 1024 * 1024)
        f_51 = self._sample_image(color=(7, 8, 9), name='leaf51.jpg', pad_to_bytes=5 * 1024 * 1024 + 1024)

        norm_49 = AIDoctorService.validate_and_normalize_image(f_49)
        self.assertNotEqual(norm_49.name, 'leaf49.jpg')
        self.assertTrue(norm_49.name.endswith('.jpg'))
        norm_50 = AIDoctorService.validate_and_normalize_image(f_50)
        self.assertTrue(norm_50.name.endswith('.png'))

        with self.assertRaises(ValueError):
            AIDoctorService.validate_and_normalize_image(f_51)

        # Double extension & corrupt payload rejected
        double_ext = self._sample_image(name='evil.php.jpg')
        with self.assertRaises(ValueError):
            AIDoctorService.validate_and_normalize_image(double_ext)
        corrupt = SimpleUploadedFile('bad.jpg', b'not-actually-an-image', content_type='image/jpeg')
        with self.assertRaises(ValueError):
            AIDoctorService.validate_and_normalize_image(corrupt)

    def test_tc07_plantid_combined_and_failure_fallback_and_daily_quota(self):
        payload = {
            'is_plant': True,
            'species_en': 'Rose',
            'species_ur': 'گلاب',
            'scientific_name': 'Rosa',
            'disease_en': 'Black Spot',
            'disease_ur': 'کالا دھبہ',
            'confidence': 84.0,
            'advice_ur': 'نیم کا تیل استعمال کریں۔',
            'advice_roman': 'Neem oil spray karein.',
            'advice_en': 'Use neem oil.',
        }
        mock_client = MagicMock()
        mock_client.models.generate_content.return_value = SimpleNamespace(text=json.dumps(payload))

        # 1. Both Plant.id and Gemini active -> PLANT_ID+GEMINI
        pid_resp = MagicMock()
        pid_resp.status_code = 200
        pid_resp.json.return_value = {
            'result': {
                'is_plant': {'binary': True, 'probability': 0.96},
                'classification': {'suggestions': [{'name': 'Rosa chinensis', 'probability': 0.90}]},
                'health_assessment': {'diseases': [{'name': 'Black spot', 'probability': 0.86}]},
            }
        }
        with patch.dict(os.environ, {'GEMINI_API_KEY': 'g-key', 'PLANT_ID_API_KEY': 'p-key'}):
            with patch('google.genai.Client', return_value=mock_client):
                with patch('ai_doctor.services.requests.post', return_value=pid_resp):
                    diag = AIDoctorService.diagnose_image(self.user, self._sample_image(color=(11, 22, 33)))
        self.assertEqual(diag.provider_used, 'PLANT_ID+GEMINI')

        # 2. Plant.id configured but fails -> GEMINI_ONLY_FALLBACK with lower-confidence notice (TC-07)
        with patch.dict(os.environ, {'GEMINI_API_KEY': 'g-key', 'PLANT_ID_API_KEY': 'p-key'}):
            with patch('google.genai.Client', return_value=mock_client):
                with patch('ai_doctor.services.requests.post', side_effect=RuntimeError('Plant.id 503')):
                    diag_pid_fail = AIDoctorService.diagnose_image(self.user, self._sample_image(color=(44, 55, 66)))
        self.assertEqual(diag_pid_fail.provider_used, 'GEMINI_ONLY_FALLBACK')
        self.assertIn('lower-confidence', diag_pid_fail.advice_en)

        # 3. Daily quota limit reached -> routes to OFFLINE_KNOWLEDGE_BASE (FR-X2 / TC-08)
        AISetting.objects.create(daily_quota_limit=2, confidence_threshold=60.0, provider_priority='PLANT_ID_THEN_GEMINI', is_active=True)
        with patch.dict(os.environ, {'GEMINI_API_KEY': 'g-key', 'PLANT_ID_API_KEY': 'p-key'}):
            diag_quota = AIDoctorService.diagnose_image(self.user, self._sample_image(color=(77, 88, 99)))
        self.assertEqual(diag_quota.provider_used, 'OFFLINE_KNOWLEDGE_BASE')


class AIDoctorWebViewsAndChatbotTests(TestCase):
    def setUp(self):
        from plants.models import Plant, Disease
        self._media_tmp = tempfile.TemporaryDirectory()
        self._media_override = override_settings(MEDIA_ROOT=self._media_tmp.name)
        self._media_override.enable()
        self.user = User.objects.create_user(username='ai_web_user', password='password123', city='Lahore')
        self.other_user = User.objects.create_user(username='ai_other_user', password='password123', city='Karachi')
        self.plant = Plant.objects.create(
            name_en='Rose', name_ur='گلاب', scientific_name='Rosa test',
            description_en='d', description_ur='d'
        )
        self.disease = Disease.objects.create(
            name_en='Whitefly', name_ur='سفید مکھی', scientific_name='Bemisia test',
            symptoms_en='s', symptoms_ur='s'
        )
        self.disease.plants.add(self.plant)

    def tearDown(self):
        self._media_override.disable()
        self._media_tmp.cleanup()

    def test_diagnose_web_flow_cache_oversize_and_history_isolation(self):
        from django.urls import reverse
        from .models import Diagnosis

        self.client.login(username='ai_web_user', password='password123')
        resp_get = self.client.get(reverse('diagnose'))
        self.assertEqual(resp_get.status_code, 200)

        # Missing image redirects back cleanly
        resp_no_img = self.client.post(reverse('diagnose'), {})
        self.assertRedirects(resp_no_img, reverse('diagnose'))

        # Valid image with offline knowledge base fallback (empty API key)
        valid_bytes = _make_valid_image_bytes(fmt='JPEG', color=(50, 160, 50))
        img1 = SimpleUploadedFile('leaf1.jpg', valid_bytes, content_type='image/jpeg')
        with patch.dict(os.environ, {'GEMINI_API_KEY': ''}):
            with override_settings(GEMINI_API_KEY=''):
                resp_post = self.client.post(reverse('diagnose'), {'image': img1, 'language': 'ur', 'plant_hint': 'Rose'})
        self.assertEqual(resp_post.status_code, 302)
        diag = Diagnosis.objects.latest('id')
        self.assertRedirects(resp_post, reverse('diagnosis-result', args=[diag.id]))
        self.assertEqual(diag.provider_used, 'OFFLINE_KNOWLEDGE_BASE')

        # Identical image hits 24-hr image_hash cache
        img_dup = SimpleUploadedFile('leaf1_copy.jpg', valid_bytes, content_type='image/jpeg')
        with patch.dict(os.environ, {'GEMINI_API_KEY': ''}):
            with override_settings(GEMINI_API_KEY=''):
                resp_dup = self.client.post(reverse('diagnose'), {'image': img_dup, 'language': 'en'})
        self.assertRedirects(resp_dup, reverse('diagnosis-result', args=[diag.id]))

        # Diagnosis history isolates user
        resp_hist = self.client.get(reverse('diagnosis-history'))
        self.assertContains(resp_hist, diag.detected_disease)
        self.client.logout()
        self.client.login(username='ai_other_user', password='password123')
        resp_other_hist = self.client.get(reverse('diagnosis-history'))
        self.assertNotContains(resp_other_hist, diag.detected_disease)

    def test_chatbot_multilingual_rules_domain_guard_ajax_and_clear(self):
        from django.urls import reverse

        self.client.login(username='ai_web_user', password='password123')
        with patch.dict(os.environ, {'GEMINI_API_KEY': ''}):
            with override_settings(GEMINI_API_KEY=''):
                # English AJAX
                r_en = self.client.post(reverse('chatbot'), {
                    'message': 'How to prepare neem oil spray?',
                    'language': 'en',
                    'ajax': '1',
                }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
                self.assertEqual(r_en.status_code, 200)
                self.assertIn('neem oil', r_en.json()['reply'].lower())

                # Urdu script auto-detect
                r_ur = self.client.post(reverse('chatbot'), {
                    'message': 'گلاب کی دیکھ بھال کیسے کریں؟',
                    'ajax': '1',
                }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
                self.assertEqual(r_ur.status_code, 200)
                self.assertIn('گلاب', r_ur.json()['reply'])

                # Roman Urdu auto-detect
                r_ro = self.client.post(reverse('chatbot'), {
                    'message': 'gamla mein khad kaise lagaye?',
                    'ajax': '1',
                }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
                self.assertEqual(r_ro.status_code, 200)
                self.assertTrue(len(r_ro.json()['reply']) > 20)

                # Non-gardening rejection
                r_off = self.client.post(reverse('chatbot'), {
                    'message': 'Write python javascript code for me',
                    'language': 'en',
                    'ajax': '1',
                }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
                self.assertEqual(r_off.status_code, 200)
                self.assertIn('gardening', r_off.json()['reply'].lower())

        # Clear history
        r_clr = self.client.get(reverse('chatbot-clear'))
        self.assertRedirects(r_clr, reverse('chatbot'))
        session = ChatSession.objects.get(user=self.user)
        self.assertEqual(session.messages.count(), 0)

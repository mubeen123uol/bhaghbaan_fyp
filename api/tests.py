from decimal import Decimal
import io
import os
import tempfile
from unittest.mock import patch
from PIL import Image
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import User, SellerProfile
from plants.models import Plant, Disease
from services.models import Garden, GardenMember, Task
from marketplace.models import Product, Order, CommissionSetting
from community.models import Group, ChatRoom
from notifications.models import Notification


class APITests(APITestCase):
    def setUp(self):
        self._media_tmp = tempfile.TemporaryDirectory()
        self._media_override = override_settings(MEDIA_ROOT=self._media_tmp.name)
        self._media_override.enable()

        self.admin = User.objects.create_user(
            username='api_admin', password='password123', role='ADMIN', is_staff=True, is_superuser=True, city='Lahore'
        )
        self.homeowner = User.objects.create_user(
            username='api_tester', password='testpassword123', role='HOMEOWNER', city='Lahore',
            latitude=Decimal('31.5204'), longitude=Decimal('74.3587')
        )
        self.gardener = User.objects.create_user(
            username='api_mali', password='password123', role='GARDENER', city='Lahore',
            latitude=Decimal('31.5210'), longitude=Decimal('74.3590'), is_verified_professional=True
        )
        self.supervisor = User.objects.create_user(
            username='api_sup', password='password123', role='SUPERVISOR', city='Lahore',
            is_verified_professional=True
        )
        self.seller = User.objects.create_user(
            username='api_seller', password='password123', role='SELLER', city='Lahore'
        )
        self.seller_profile = SellerProfile.objects.create(
            user=self.seller,
            business_name='API Nursery',
            shop_address='Gulberg',
            contact_phone='03001112233',
            verification_status='VERIFIED',
        )
        self.outsider = User.objects.create_user(
            username='api_outsider', password='password123', role='HOMEOWNER', city='Karachi'
        )
        self.plant = Plant.objects.create(
            name_en="Mint", name_ur="پودینہ", scientific_name="Mentha spicata test",
            description_en="Fresh mint", description_ur="تازہ پودینہ",
            watering_interval_days=1, fertilizer_interval_days=15,
        )
        self.disease = Disease.objects.create(
            name_en="Powdery Mildew", name_ur="پاؤڈری ملڈیو",
            scientific_name="Erysiphe test", symptoms_en="White dust", symptoms_ur="سفید پاؤڈر",
        )
        self.disease.plants.add(self.plant)
        self.product = Product.objects.create(
            seller=self.seller_profile,
            title="Neem Oil",
            category='PESTICIDE',
            description='Pure neem',
            price=Decimal('500.00'),
            stock_quantity=10,
            status='APPROVED',
        )
        CommissionSetting.objects.get_or_create(id=1, defaults={'commission_percentage': 5.0, 'is_active': True})

    def tearDown(self):
        cache.clear()
        self._media_override.disable()
        self._media_tmp.cleanup()

    def test_jwt_register_refresh_profile_device_token_and_schema(self):
        # Register new user via API
        reg_resp = self.client.post(reverse('api:auth-register'), {
            'username': 'api_new_user', 'password': 'password123', 'role': 'HOMEOWNER', 'city': 'Lahore', 'preferred_language': 'en'
        })
        self.assertEqual(reg_resp.status_code, status.HTTP_201_CREATED)

        # Obtain JWT
        tok_resp = self.client.post(reverse('api:token_obtain_pair'), {'username': 'api_tester', 'password': 'testpassword123'})
        self.assertEqual(tok_resp.status_code, status.HTTP_200_OK)
        self.assertIn('access', tok_resp.data)
        self.assertIn('refresh', tok_resp.data)

        # Refresh JWT
        ref_resp = self.client.post(reverse('api:token_refresh'), {'refresh': tok_resp.data['refresh']})
        self.assertEqual(ref_resp.status_code, status.HTTP_200_OK)

        # Auth with Bearer header
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {tok_resp.data['access']}")
        prof = self.client.get(reverse('api:auth-profile'))
        self.assertEqual(prof.status_code, status.HTTP_200_OK)
        self.assertEqual(prof.data['username'], 'api_tester')

        dev_resp = self.client.post(reverse('api:auth-device-token'), {'token': 'fcm-tok-123', 'platform': 'android'})
        self.assertEqual(dev_resp.status_code, status.HTTP_200_OK)

        # Schema & Swagger & Redoc
        self.assertEqual(self.client.get(reverse('api:schema')).status_code, status.HTTP_200_OK)
        self.assertEqual(self.client.get(reverse('api:swagger-ui')).status_code, status.HTTP_200_OK)
        self.assertEqual(self.client.get(reverse('api:redoc')).status_code, status.HTTP_200_OK)

    def test_plants_diseases_weather_ai_diagnosis_and_chatbot_api(self):
        # Public endpoints
        self.assertEqual(self.client.get(reverse('api:plant-list'), {'search': 'پودینہ'}).data['count'], 1)
        self.assertGreaterEqual(self.client.get(reverse('api:disease-list')).data['count'], 1)
        self.assertEqual(self.client.get(reverse('api:live-weather'), {'city': 'Lahore'}).status_code, 200)

        # Unauthenticated blocked from chatbot & diagnoses POST
        self.assertEqual(self.client.post(reverse('api:chatbot-message'), {'message': 'hi'}).status_code, 401)
        self.assertEqual(self.client.post(reverse('api:diagnosis-list'), {}).status_code, 401)

        # Authenticated AI calls
        self.client.force_authenticate(user=self.homeowner)
        buf = io.BytesIO()
        Image.new('RGB', (16, 16), color=(20, 140, 20)).save(buf, format='JPEG')
        img = SimpleUploadedFile('leaf.jpg', buf.getvalue(), content_type='image/jpeg')
        with patch.dict(os.environ, {'GEMINI_API_KEY': '', 'PLANT_ID_API_KEY': ''}):
            with override_settings(GEMINI_API_KEY='', PLANT_ID_API_KEY=''):
                d_resp = self.client.post(reverse('api:diagnosis-list'), {'image': img, 'language': 'en'}, format='multipart')
        self.assertEqual(d_resp.status_code, status.HTTP_201_CREATED)
        diag_id = d_resp.data['id']

        esc_resp = self.client.post(reverse('api:diagnosis-escalate', args=[diag_id]))
        self.assertEqual(esc_resp.status_code, status.HTTP_200_OK)
        self.assertTrue(esc_resp.data['is_escalated'])

        with patch.dict(os.environ, {'GEMINI_API_KEY': '', 'PLANT_ID_API_KEY': ''}):
            with override_settings(GEMINI_API_KEY='', PLANT_ID_API_KEY=''):
                c_resp = self.client.post(reverse('api:chatbot-message'), {'message': 'Rose care tips'})
        self.assertEqual(c_resp.status_code, status.HTTP_200_OK)
        self.assertIn('reply', c_resp.data)

    def test_care_services_marketplace_community_and_notifications_api_rbac(self):
        # 1. Care: UserPlant + complete CareTask
        self.client.force_authenticate(user=self.homeowner)
        up_resp = self.client.post(reverse('api:userplant-list'), {
            'nickname': 'API Rose', 'plant_template': self.plant.id, 'watering_interval_days': 2
        })
        self.assertEqual(up_resp.status_code, status.HTTP_201_CREATED)
        up_id = up_resp.data['id']
        tasks_resp = self.client.get(reverse('api:caretask-list'))
        self.assertGreater(tasks_resp.data['count'], 0)
        task_id = tasks_resp.data['results'][0]['id']
        self.assertEqual(self.client.post(reverse('api:caretask-complete', args=[task_id])).status_code, 200)

        # 2. Services: Garden, Add member, Tasks, Expenses & cross-user RBAC
        g_resp = self.client.post(reverse('api:garden-list'), {
            'name': 'API Garden', 'location_address': 'DHA Lahore', 'city': 'Lahore', 'total_budget': '10000.00'
        })
        self.assertEqual(g_resp.status_code, status.HTTP_201_CREATED)
        garden_id = g_resp.data['id']
        self.assertEqual(
            self.client.post(reverse('api:garden-members', args=[garden_id]), {'user_id': self.gardener.id, 'role': 'GARDENER'}).status_code,
            200
        )
        self.client.post(reverse('api:garden-members', args=[garden_id]), {'user_id': self.supervisor.id, 'role': 'SUPERVISOR'})

        t_resp = self.client.post(reverse('api:task-list'), {
            'garden': garden_id, 'title': 'Prune', 'description': 'Trim branches', 'assigned_to': self.gardener.id, 'state': 'ASSIGNED'
        })
        self.assertEqual(t_resp.status_code, status.HTTP_201_CREATED)
        srv_task_id = t_resp.data['id']

        exp_resp = self.client.post(reverse('api:expense-list'), {
            'garden': garden_id, 'title': 'Fertilizer', 'category': 'FERTILIZER', 'amount': '500.00', 'expense_date': '2026-12-01'
        })
        self.assertEqual(exp_resp.status_code, status.HTTP_201_CREATED)

        # Outsider MUST NOT access another user's garden tasks/expenses via ?garden= filter!
        self.client.force_authenticate(user=self.outsider)
        self.assertEqual(self.client.get(reverse('api:task-list'), {'garden': garden_id}).data['count'], 0)
        self.assertEqual(self.client.get(reverse('api:expense-list'), {'garden': garden_id}).data['count'], 0)
        self.assertEqual(
            self.client.post(reverse('api:expense-list'), {
                'garden': garden_id, 'title': 'Tamper', 'category': 'OTHER', 'amount': '500.00', 'expense_date': '2026-12-01'
            }).status_code,
            status.HTTP_403_FORBIDDEN
        )

        # Mali starts and submits via API -> Supervisor approves
        self.client.force_authenticate(user=self.gardener)
        self.assertEqual(self.client.post(reverse('api:task-transition', args=[srv_task_id]), {'state': 'IN_PROGRESS'}).status_code, 200)
        self.assertEqual(self.client.post(reverse('api:task-transition', args=[srv_task_id]), {'state': 'SUBMITTED', 'notes': 'Finished'}).status_code, 200)
        self.client.force_authenticate(user=self.supervisor)
        self.assertEqual(self.client.post(reverse('api:task-transition', args=[srv_task_id]), {'state': 'APPROVED', 'notes': 'Good'}).status_code, 200)

        # 3. Marketplace: Seller creates product (Homeowner blocked), Homeowner orders, Seller updates status
        self.client.force_authenticate(user=self.homeowner)
        self.assertEqual(self.client.post(reverse('api:product-list'), {'title': 'Hack', 'category': 'POTS', 'description': 'x', 'price': '100', 'stock_quantity': 1}).status_code, 403)
        o_resp = self.client.post(reverse('api:order-list'), {
            'shipping_address': 'Street 1', 'shipping_city': 'Lahore', 'contact_phone': '0300',
            'items': [{'product_id': self.product.id, 'quantity': 2}]
        }, format='json')
        self.assertEqual(o_resp.status_code, status.HTTP_201_CREATED)
        order_id = o_resp.data['id']

        self.client.force_authenticate(user=self.seller)
        self.assertEqual(self.client.patch(reverse('api:order-status', args=[order_id]), {'status': 'CONFIRMED'}, format='json').status_code, 200)

        # 4. Community & Notifications
        self.client.force_authenticate(user=self.homeowner)
        grp_resp = self.client.post(reverse('api:group-list'), {'name': 'Lahore API Club', 'description': 'Test club', 'city': 'Lahore'})
        self.assertEqual(grp_resp.status_code, status.HTTP_201_CREATED)
        room = ChatRoom.objects.get(group_id=grp_resp.data['id'])
        self.assertEqual(self.client.post(reverse('api:room-messages', args=[room.id]), {'content': 'API chat hello'}).status_code, 201)

        notifs = self.client.get(reverse('api:notification-list')).data
        self.assertGreater(notifs['count'], 0)
        n_id = notifs['results'][0]['id']
        self.assertEqual(self.client.post(reverse('api:notification-read', args=[n_id])).status_code, 200)

        # Nearby APIs
        self.assertEqual(self.client.get(reverse('api:nearby-professionals'), {'city': 'Lahore'}).status_code, 200)
        self.assertEqual(self.client.get(reverse('api:nearby-groups'), {'city': 'Lahore'}).status_code, 200)

    def test_tc02_login_throttle_role_escalation_block_and_report_aliases(self):
        # 1. Privilege escalation guard: register & PATCH /me/ must NOT allow ADMIN escalation
        reg_resp = self.client.post(reverse('api:auth-register'), {
            'username': 'hacker_reg', 'password': 'password123', 'role': 'ADMIN', 'city': 'Lahore'
        })
        self.assertEqual(reg_resp.status_code, status.HTTP_400_BAD_REQUEST)

        self.client.force_authenticate(user=self.homeowner)
        patch_resp = self.client.patch(reverse('api:me-profile'), {'role': 'ADMIN', 'city': 'Islamabad'}, format='json')
        self.assertEqual(patch_resp.status_code, 200)
        self.homeowner.refresh_from_db()
        self.assertEqual(self.homeowner.role, 'HOMEOWNER')
        self.assertEqual(self.homeowner.city, 'Islamabad')

        # 2. Report Table p.19 endpoint aliases & actions
        self.assertEqual(self.client.post(reverse('api:me-devices'), {'token': 'fcm-alias-1', 'platform': 'android'}).status_code, 200)
        with patch.dict(os.environ, {'GEMINI_API_KEY': '', 'PLANT_ID_API_KEY': ''}):
            with override_settings(GEMINI_API_KEY='', PLANT_ID_API_KEY=''):
                self.assertEqual(self.client.post(reverse('api:chatbot-messages'), {'message': 'Rose care tips'}).status_code, 200)
        sessions_resp = self.client.get(reverse('api:chatbot-sessions'))
        self.assertEqual(sessions_resp.status_code, 200)
        self.assertGreaterEqual(len(sessions_resp.data), 1)

        up_resp = self.client.post(reverse('api:userplant-list'), {
            'nickname': 'Alias Rose', 'plant_template': self.plant.id, 'watering_interval_days': 2
        })
        self.assertEqual(up_resp.status_code, 201)
        self.assertEqual(self.client.get(reverse('api:userplant-care-plan', args=[up_resp.data['id']])).status_code, 200)

        g_resp = self.client.post(reverse('api:garden-list'), {'name': 'Alias Garden', 'location_address': 'DHA', 'city': 'Lahore', 'total_budget': '5000.00'})
        gid = g_resp.data['id']
        t_resp = self.client.post(reverse('api:garden-tasks', args=[gid]), {'title': 'Watering', 'description': 'Daily water', 'assigned_to': self.gardener.id, 'state': 'ASSIGNED'})
        self.assertEqual(t_resp.status_code, 201)
        tid = t_resp.data['id']
        self.assertEqual(self.client.get(reverse('api:garden-tasks', args=[gid])).status_code, 200)
        self.assertEqual(self.client.post(reverse('api:garden-expenses', args=[gid]), {'title': 'Pot', 'category': 'TOOLS', 'amount': '200.00', 'expense_date': '2026-12-01'}).status_code, 201)

        self.client.force_authenticate(user=self.gardener)
        self.assertEqual(self.client.post(reverse('api:task-transition', args=[tid]), {'state': 'IN_PROGRESS'}).status_code, 200)
        self.assertEqual(self.client.post(reverse('api:task-report', args=[tid]), {'notes': 'Done report'}).status_code, 201)

        # 3. TC-02 Login brute-force throttling (5/minute on /api/v1/auth/token/)
        self.client.force_authenticate(user=None)
        cache.clear()
        for _ in range(5):
            r = self.client.post(reverse('api:token_obtain_pair'), {'username': 'api_tester', 'password': 'wrong'})
            self.assertEqual(r.status_code, status.HTTP_401_UNAUTHORIZED)
        r_throttled = self.client.post(reverse('api:token_obtain_pair'), {'username': 'api_tester', 'password': 'wrong'})
        self.assertEqual(r_throttled.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

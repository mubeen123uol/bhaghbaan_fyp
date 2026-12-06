from django.test import TestCase


class WebsiteVsAppViewTests(TestCase):
    ANDROID_CHROME_UA = (
        'Mozilla/5.0 (Linux; Android 14; Pixel 7) AppleWebKit/537.36 '
        '(KHTML, like Gecko) Chrome/130.0.0.0 Mobile Safari/537.36'
    )
    ANDROID_WEBVIEW_UA = (
        'Mozilla/5.0 (Linux; Android 14; Pixel 7 Build/AP2A.240805.005; wv) '
        'AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/130.0.0.0 Mobile Safari/537.36'
    )

    def test_android_chrome_browser_renders_website_view(self):
        resp = self.client.get('/', HTTP_USER_AGENT=self.ANDROID_CHROME_UA)
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.context['is_app_view'])
        self.assertNotContains(resp, 'class="app-view"')

    def test_android_apk_webview_renders_app_view(self):
        resp = self.client.get('/', HTTP_USER_AGENT=self.ANDROID_WEBVIEW_UA)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.context['is_app_view'])
        self.assertContains(resp, 'class="app-view"')

    def test_android_package_header_enables_app_view_but_xhr_does_not(self):
        resp_apk = self.client.get(
            '/',
            HTTP_USER_AGENT=self.ANDROID_CHROME_UA,
            HTTP_X_REQUESTED_WITH='com.baghbaan.ai',
        )
        self.assertTrue(resp_apk.context['is_app_view'])

        resp_xhr = self.client.get(
            '/',
            HTTP_USER_AGENT=self.ANDROID_CHROME_UA,
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertFalse(resp_xhr.context['is_app_view'])

    def test_explicit_query_toggle_persists_and_clears_app_view(self):
        resp_on = self.client.get('/?app=1', HTTP_USER_AGENT=self.ANDROID_CHROME_UA)
        self.assertTrue(resp_on.context['is_app_view'])

        resp_next = self.client.get('/plants/', HTTP_USER_AGENT=self.ANDROID_CHROME_UA)
        self.assertTrue(resp_next.context['is_app_view'])

        resp_off = self.client.get('/?app=0', HTTP_USER_AGENT=self.ANDROID_CHROME_UA)
        self.assertFalse(resp_off.context['is_app_view'])

    def test_apk_download_cta_hidden_in_app_view_and_served_in_website_view(self):
        resp_web = self.client.get('/', HTTP_USER_AGENT=self.ANDROID_CHROME_UA)
        self.assertContains(resp_web, '/download/apk/')

        resp_app = self.client.get('/', HTTP_USER_AGENT=self.ANDROID_WEBVIEW_UA)
        self.assertNotContains(resp_app, '/download/apk/')

    def test_download_apk_endpoint_serves_valid_apk(self):
        resp = self.client.get('/download/apk/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'application/vnd.android.package-archive')
        self.assertIn('baghbaan-ai.apk', resp['Content-Disposition'])
        body = b''.join(resp.streaming_content)
        self.assertTrue(body.startswith(b'PK\x03\x04'))
        self.assertGreater(len(body), 10_000)


class AuthRolesAndAdminPortalTests(TestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model
        from accounts.models import SellerProfile
        from plants.models import Plant, Disease
        from marketplace.models import Product, CommissionSetting

        User = get_user_model()
        self.admin = User.objects.create_user(
            username='t_admin', password='admin123', role='ADMIN',
            is_staff=True, is_superuser=True, city='Lahore'
        )
        self.homeowner = User.objects.create_user(
            username='t_homeowner', password='password123', role='HOMEOWNER', city='Lahore', phone='03001000001'
        )
        self.gardener = User.objects.create_user(
            username='t_mali', password='password123', role='GARDENER',
            is_verified_professional=True, city='Lahore', phone='03001000002'
        )
        self.supervisor = User.objects.create_user(
            username='t_sup', password='password123', role='SUPERVISOR',
            is_verified_professional=True, city='Lahore', phone='03001000003'
        )
        self.seller = User.objects.create_user(
            username='t_seller', password='password123', role='SELLER', city='Lahore', phone='03001000004'
        )
        self.seller_profile = SellerProfile.objects.create(
            user=self.seller,
            business_name='Green Nursery',
            shop_address='Gulberg Lahore',
            contact_phone='03001000004',
            verification_status='VERIFIED',
        )
        Plant.objects.create(name_en='Rose', name_ur='گلاب', scientific_name='Rosa test', description_en='d', description_ur='d')
        Disease.objects.create(name_en='Spot', name_ur='داغ', scientific_name='Spot sp', symptoms_en='s', symptoms_ur='s')
        CommissionSetting.objects.get_or_create(id=1, defaults={'commission_percentage': 5.0, 'is_active': True})

    def test_guest_redirected_from_protected_pages_and_can_view_public_pages(self):
        from django.urls import reverse
        for url_name in ('home', 'login', 'register', 'plant-list', 'marketplace-products', 'cart', 'gardener-directory'):
            resp = self.client.get(reverse(url_name))
            self.assertEqual(resp.status_code, 200, f"Public route {url_name} failed")

        for protected in ('dashboard', 'profile', 'seller-apply', 'my-plants', 'care-calendar', 'garden-list', 'checkout', 'order-list', 'seller-dashboard', 'community-home', 'notifications', 'chatbot', 'diagnosis-history'):
            resp = self.client.get(reverse(protected))
            self.assertEqual(resp.status_code, 302, f"Protected route {protected} should redirect guest")
            self.assertIn('/login/', resp.url)

    def test_register_login_profile_language_and_logout_flow(self):
        from django.urls import reverse
        from accounts.models import User

        # Duplicate username fails gracefully
        resp_dup = self.client.post(reverse('register'), {
            'username': 't_homeowner', 'password': 'password123', 'role': 'HOMEOWNER', 'city': 'Lahore', 'phone': '03009999999'
        })
        self.assertEqual(resp_dup.status_code, 200)

        # Fresh registration succeeds
        resp_reg = self.client.post(reverse('register'), {
            'username': 'new_gardener_pk', 'email': 'ng@example.com', 'password': 'password123',
            'role': 'GARDENER', 'city': 'Islamabad', 'phone': '03119998877', 'preferred_language': 'en'
        })
        self.assertRedirects(resp_reg, reverse('dashboard'))
        user = User.objects.get(username='new_gardener_pk')
        self.assertEqual(user.role, 'GARDENER')
        self.assertEqual(user.preferred_language, 'en')

        # Language switch ur / en
        self.client.get(reverse('set-language', args=['ur']))
        user.refresh_from_db()
        self.assertEqual(user.preferred_language, 'ur')

        # Update profile
        self.client.post(reverse('profile'), {
            'first_name': 'Zain', 'last_name': 'Ali', 'phone': '03119998877',
            'city': 'Rawalpindi', 'preferred_language': 'en', 'bio': 'Gardener bio'
        })
        user.refresh_from_db()
        self.assertEqual(user.city, 'Rawalpindi')
        self.assertEqual(user.first_name, 'Zain')

        # Logout
        resp_out = self.client.get(reverse('logout'))
        self.assertRedirects(resp_out, reverse('home'))

    def test_every_user_role_renders_dashboard_cleanly_in_english_and_urdu(self):
        from django.urls import reverse
        for uname, pwd in [
            ('t_admin', 'admin123'),
            ('t_homeowner', 'password123'),
            ('t_mali', 'password123'),
            ('t_sup', 'password123'),
            ('t_seller', 'password123'),
        ]:
            self.client.logout()
            logged_in = self.client.login(username=uname, password=pwd)
            self.assertTrue(logged_in, f"Login failed for {uname}")
            for lang in ('en', 'ur'):
                self.client.get(reverse('set-language', args=[lang]))
                resp = self.client.get(reverse('dashboard'))
                self.assertEqual(resp.status_code, 200, f"Dashboard failed for {uname} in {lang}")

    def test_seller_application_and_admin_portal_access_and_actions(self):
        from django.urls import reverse
        from accounts.models import SellerProfile

        # Non-admin users cannot access Django Admin
        for uname in ('t_homeowner', 't_mali', 't_sup', 't_seller'):
            self.client.logout()
            self.client.login(username=uname, password='password123')
            resp_adm = self.client.get('/admin/')
            self.assertIn(resp_adm.status_code, (302, 403), f"{uname} should not enter /admin/")

        # Homeowner applies to become seller -> PENDING
        self.client.logout()
        self.client.login(username='t_homeowner', password='password123')
        resp_apply = self.client.post(reverse('seller-apply'), {
            'business_name': 'Model Town Seeds',
            'cnic_number': '35202-0000000-1',
            'shop_address': 'Model Town Lahore',
            'contact_phone': '03001000001'
        })
        self.assertRedirects(resp_apply, reverse('dashboard'))
        sp = SellerProfile.objects.get(user=self.homeowner)
        self.assertEqual(sp.verification_status, 'PENDING')

        # Admin logs into /admin/ and tests all registered changelist pages + approve_sellers action
        self.client.logout()
        self.client.login(username='t_admin', password='admin123')
        admin_models = [
            '/admin/',
            '/admin/accounts/user/',
            '/admin/accounts/sellerprofile/',
            '/admin/accounts/devicetoken/',
            '/admin/plants/plant/',
            '/admin/plants/disease/',
            '/admin/plants/treatment/',
            '/admin/ai_doctor/aisetting/',
            '/admin/ai_doctor/diagnosis/',
            '/admin/ai_doctor/chatsession/',
            '/admin/care/userplant/',
            '/admin/care/caretask/',
            '/admin/care/weathersnapshot/',
            '/admin/services/garden/',
            '/admin/services/task/',
            '/admin/services/expense/',
            '/admin/marketplace/product/',
            '/admin/marketplace/order/',
            '/admin/marketplace/commissionsetting/',
            '/admin/marketplace/commissionledger/',
            '/admin/community/group/',
            '/admin/community/chatroom/',
            '/admin/community/message/',
            '/admin/notifications/notification/',
        ]
        for path in admin_models:
            r = self.client.get(path)
            self.assertEqual(r.status_code, 200, f"Admin page failed: {path}")

        # Approve seller via admin action
        resp_act = self.client.post('/admin/accounts/sellerprofile/', {
            'action': 'approve_sellers',
            '_selected_action': [str(sp.id)],
        })
        self.assertEqual(resp_act.status_code, 302)
        sp.refresh_from_db()
        self.assertEqual(sp.verification_status, 'VERIFIED')

    def test_tc02_web_login_throttle_registration_role_guard_and_admin_suspend(self):
        from django.core.cache import cache
        from django.urls import reverse
        from accounts.models import User

        # 1. Public web registration clamps forbidden ADMIN role to HOMEOWNER
        self.client.logout()
        self.client.post(reverse('register'), {
            'username': 'web_role_test',
            'email': 'role@test.pk',
            'password': 'password123',
            'role': 'ADMIN',
            'city': 'Lahore',
            'preferred_language': 'ur',
        })
        u = User.objects.get(username='web_role_test')
        self.assertEqual(u.role, 'HOMEOWNER')
        self.client.logout()

        # 2. Brute-force 5-attempt web login throttle (TC-02)
        cache.clear()
        for _ in range(5):
            r_fail = self.client.post(reverse('login'), {'username': 'web_role_test', 'password': 'wrong'})
            self.assertEqual(r_fail.status_code, 200)
        r_lock = self.client.post(reverse('login'), {'username': 'web_role_test', 'password': 'wrong'})
        self.assertEqual(r_lock.status_code, 429)
        cache.clear()

        # 3. Admin suspend_users disables user (FR-M3)
        self.client.login(username='t_admin', password='admin123')
        self.client.post('/admin/accounts/user/', {
            'action': 'suspend_users',
            '_selected_action': [str(u.id)],
        })
        u.refresh_from_db()
        self.assertFalse(u.is_active)


class SeedCommandEndToEndTests(TestCase):
    def test_seed_db_populates_all_roles_plants_linked_diseases_and_products(self):
        from django.core.management import call_command
        from plants.models import Plant, Disease
        from marketplace.models import Product
        from accounts.models import User

        call_command('seed_db')
        self.assertEqual(Plant.objects.count(), 65)
        self.assertEqual(Disease.objects.count(), 16)
        self.assertEqual([d.name_en for d in Disease.objects.all() if d.plants.count() == 0], [])
        self.assertEqual(Product.objects.count(), 23)
        for uname in ('admin', 'ahmed', 'ali_mali', 'tariq_supervisor', 'bilal_nursery'):
            self.assertTrue(User.objects.filter(username=uname).exists())


class MediaOptimizationTests(TestCase):
    def test_optimize_catalog_media_shrinks_oversized_jpeg_and_is_idempotent(self):
        import random
        import tempfile
        from pathlib import Path
        from PIL import Image
        from accounts.management.commands.optimize_media import optimize_catalog_media

        with tempfile.TemporaryDirectory() as tmp:
            products_dir = Path(tmp) / 'products'
            plants_dir = Path(tmp) / 'plants'
            products_dir.mkdir(parents=True, exist_ok=True)
            plants_dir.mkdir(parents=True, exist_ok=True)

            oversized_path = products_dir / 'oversized.jpg'
            rng = random.Random(42)
            noise_bytes = bytes(rng.randrange(256) for _ in range(3 * 256 * 256))
            noisy_tile = Image.frombytes('RGB', (256, 256), noise_bytes)
            large_img = noisy_tile.resize((2400, 2400), Image.Resampling.BILINEAR)
            large_img.save(oversized_path, format='JPEG', quality=98)
            orig_size = oversized_path.stat().st_size
            self.assertGreater(orig_size, 450_000)

            small_path = plants_dir / 'small.jpg'
            Image.new('RGB', (64, 64), color=(34, 139, 34)).save(small_path, format='JPEG', quality=85)

            res1 = optimize_catalog_media(tmp, max_bytes=450_000, max_dim=1200, quality=82)
            self.assertEqual(res1['optimized'], 1)
            self.assertGreater(res1['bytes_saved'], 0)

            new_size = oversized_path.stat().st_size
            self.assertLess(new_size, orig_size)
            self.assertLessEqual(new_size, 450_000)
            with Image.open(oversized_path) as verified:
                verified.verify()
            with Image.open(oversized_path) as reopened:
                self.assertLessEqual(max(reopened.size), 1200)

            res2 = optimize_catalog_media(tmp, max_bytes=450_000, max_dim=1200, quality=82)
            self.assertEqual(res2['optimized'], 0)

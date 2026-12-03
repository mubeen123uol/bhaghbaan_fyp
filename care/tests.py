from django.test import TestCase
from datetime import date, timedelta
from accounts.models import User
from plants.models import Plant
from care.models import UserPlant, CareTask, WeatherSnapshot
from care.services import CareCalendarService

class CareAndWeatherTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='care_user', password='password123', city='Lahore')
        self.plant_tpl = Plant.objects.create(
            name_en="Tomato",
            name_ur="ٹماٹر",
            scientific_name="Solanum lycopersicum test",
            watering_interval_days=2,
            fertilizer_interval_days=20
        )
        self.user_plant = UserPlant.objects.create(
            user=self.user,
            plant_template=self.plant_tpl,
            nickname="Test Tomato",
            watering_interval_days=2,
            is_indoor=False
        )

    def test_care_schedule_generation(self):
        count = CareCalendarService.generate_care_schedule(self.user_plant, days=30)
        self.assertGreater(count, 0)
        tasks = CareTask.objects.filter(user_plant=self.user_plant)
        self.assertTrue(tasks.filter(task_type='WATER').exists())
        self.assertTrue(tasks.filter(task_type='FERTILIZE').exists())

    def test_rain_weather_postponement_rule(self):
        # Create a watering task due today
        today = date.today()
        task = CareTask.objects.create(
            user_plant=self.user_plant,
            task_type='WATER',
            scheduled_date=today,
            status='PENDING'
        )

        # Mock weather snapshot with 8mm rain in 24 hours
        WeatherSnapshot.objects.update_or_create(
            city='Lahore',
            defaults={
                'temperature': 22.0,
                'precipitation_mm': 2.0,
                'forecast_24h_rain_mm': 8.5,
                'weather_condition': 'Heavy Rain'
            }
        )

        # Run weather adjustment
        CareCalendarService.apply_weather_rules(self.user)

        task.refresh_from_db()
        # Task should now be postponed to tomorrow
        self.assertEqual(task.status, 'POSTPONED')
        self.assertEqual(task.scheduled_date, today + timedelta(days=1))
        self.assertIn("بارش", task.weather_note)

    def test_care_web_workflow_indoor_exemption_and_cross_user_isolation(self):
        from django.urls import reverse
        from django.core.management import call_command
        from django.core.files.uploadedfile import SimpleUploadedFile
        from notifications.models import Notification

        other_user = User.objects.create_user(username='other_care_user', password='password123', city='Lahore')

        self.client.login(username='care_user', password='password123')

        # 1. Pre-fill query params on add-user-plant (?plant=...)
        resp_get = self.client.get(reverse('add-user-plant'), {'plant': self.plant_tpl.id, 'nickname': 'My Balcony Tomato'})
        self.assertEqual(resp_get.status_code, 200)
        self.assertContains(resp_get, f'value="{self.plant_tpl.id}" selected', html=False)

        # 2. Create an indoor plant via POST
        resp_post = self.client.post(reverse('add-user-plant'), {
            'plant_template': self.plant_tpl.id,
            'nickname': 'Indoor Mint Pot',
            'location_description': 'Living Room',
            'is_indoor': 'on',
            'watering_interval_days': 3,
        })
        self.assertEqual(resp_post.status_code, 302)
        indoor_plant = UserPlant.objects.get(nickname='Indoor Mint Pot')
        self.assertTrue(indoor_plant.is_indoor)
        self.assertGreater(CareTask.objects.filter(user_plant=indoor_plant).count(), 0)

        # 3. Heavy rain postponement does NOT postpone indoor plant's today WATER task
        today = date.today()
        outdoor_task = CareTask.objects.create(user_plant=self.user_plant, task_type='WATER', scheduled_date=today, status='PENDING')
        indoor_task = CareTask.objects.filter(user_plant=indoor_plant, task_type='WATER', scheduled_date=today).first()
        WeatherSnapshot.objects.update_or_create(
            city='Lahore',
            defaults={'temperature': 21.0, 'precipitation_mm': 5.0, 'forecast_24h_rain_mm': 12.0, 'weather_condition': 'Rainy'}
        )
        resp_cal = self.client.get(reverse('care-calendar'))
        self.assertEqual(resp_cal.status_code, 200)
        outdoor_task.refresh_from_db()
        self.assertEqual(outdoor_task.status, 'POSTPONED')
        if indoor_task:
            indoor_task.refresh_from_db()
            self.assertEqual(indoor_task.status, 'PENDING')

        # 4. Toggle task via AJAX
        resp_toggle = self.client.post(
            reverse('toggle-task', args=[outdoor_task.id]),
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(resp_toggle.status_code, 200)
        self.assertEqual(resp_toggle.json()['status'], 'COMPLETED')

        # 5. Growth timeline photo upload
        img = SimpleUploadedFile('growth.jpg', b'\xff\xd8\xff\xe0test', content_type='image/jpeg')
        resp_photo = self.client.post(reverse('add-plant-photo', args=[indoor_plant.id]), {'photo': img, 'note': 'Sprouting well'})
        self.assertRedirects(resp_photo, reverse('user-plant-detail', args=[indoor_plant.id]))
        self.assertEqual(indoor_plant.health_photos.count(), 1)

        # 6. send_reminders idempotency
        call_command('send_reminders')
        first_count = Notification.objects.filter(recipient=self.user, notification_type='CARE_REMINDER').count()
        call_command('send_reminders')
        second_count = Notification.objects.filter(recipient=self.user, notification_type='CARE_REMINDER').count()
        self.assertEqual(first_count, second_count)

        # 7. Cross-user isolation
        self.client.logout()
        self.client.login(username='other_care_user', password='password123')
        resp_other_detail = self.client.get(reverse('user-plant-detail', args=[indoor_plant.id]))
        self.assertEqual(resp_other_detail.status_code, 404)
        resp_other_toggle = self.client.post(reverse('toggle-task', args=[outdoor_task.id]))
        self.assertEqual(resp_other_toggle.status_code, 404)

    def test_tc11_heat_frost_rules_and_email_reminder_channels(self):
        from django.core import mail
        from django.core.management import call_command
        from django.test import override_settings
        from notifications.models import Notification

        self.user.email = 'care_user@test.pk'
        self.user.save()

        today = date.today()
        t_today = CareTask.objects.create(user_plant=self.user_plant, task_type='WATER', scheduled_date=today, status='PENDING')
        t_future = CareTask.objects.create(user_plant=self.user_plant, task_type='WATER', scheduled_date=today + timedelta(days=3), status='PENDING')

        # Extreme heat >= 38 C shortens upcoming watering schedule
        WeatherSnapshot.objects.update_or_create(
            city='Lahore',
            defaults={'temperature': 41.0, 'precipitation_mm': 0.0, 'forecast_24h_rain_mm': 0.0, 'weather_condition': 'Heatwave'}
        )
        CareCalendarService.apply_weather_rules(self.user)
        t_today.refresh_from_db()
        t_future.refresh_from_db()
        self.assertIn("شدید گرمی", t_today.weather_note)
        self.assertEqual(t_future.scheduled_date, today + timedelta(days=2))

        # Freezing <= 4 C injects frost protection note
        WeatherSnapshot.objects.update_or_create(
            city='Lahore',
            defaults={'temperature': 2.0, 'precipitation_mm': 0.0, 'forecast_24h_rain_mm': 0.0, 'weather_condition': 'Frost'}
        )
        CareCalendarService.apply_weather_rules(self.user)
        t_today.refresh_from_db()
        self.assertIn("کورا", t_today.weather_note)

        # TC-11: In-app Notification + Email sent cleanly once without duplicates
        with override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend'):
            mail.outbox.clear()
            call_command('send_reminders')
            self.assertEqual(len(mail.outbox), 1)
            self.assertEqual(Notification.objects.filter(recipient=self.user, notification_type='CARE_REMINDER').count(), 1)
            call_command('send_reminders')
            self.assertEqual(len(mail.outbox), 1)
            self.assertEqual(Notification.objects.filter(recipient=self.user, notification_type='CARE_REMINDER').count(), 1)

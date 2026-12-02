from django.test import TestCase
from django.urls import reverse
from accounts.models import User
from notifications.models import Notification


class NotificationCenterTests(TestCase):
    def setUp(self):
        self.user1 = User.objects.create_user(username='notif_u1', password='password123', role='HOMEOWNER')
        self.user2 = User.objects.create_user(username='notif_u2', password='password123', role='GARDENER')
        self.n1 = Notification.objects.create(
            recipient=self.user1,
            notification_type='CARE_REMINDER',
            title='Water Rose',
            body='Water your rose today.',
            target_url='/plants/',
            is_read=False,
        )
        self.n2 = Notification.objects.create(
            recipient=self.user1,
            notification_type='SYSTEM',
            title='Budget Warning',
            body='Budget exceeded.',
            is_read=False,
        )
        self.n_other = Notification.objects.create(
            recipient=self.user2,
            notification_type='TASK_UPDATE',
            title='Private Mali Alert',
            body='For user 2 only.',
            is_read=False,
        )

    def test_notification_list_and_context_badge_count(self):
        self.client.login(username='notif_u1', password='password123')
        resp = self.client.get(reverse('notifications'))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['unread_notifications_count'], 2)
        self.assertContains(resp, 'Water Rose')
        self.assertNotContains(resp, 'Private Mali Alert')

    def test_mark_read_redirects_to_target_and_blocks_other_user(self):
        self.client.login(username='notif_u1', password='password123')
        resp = self.client.get(reverse('notification-read', args=[self.n1.id]))
        self.assertRedirects(resp, '/plants/', fetch_redirect_response=False)
        self.n1.refresh_from_db()
        self.assertTrue(self.n1.is_read)

        # User 1 cannot read or modify user 2's notification
        resp_forbidden = self.client.get(reverse('notification-read', args=[self.n_other.id]))
        self.assertEqual(resp_forbidden.status_code, 404)
        self.n_other.refresh_from_db()
        self.assertFalse(self.n_other.is_read)

    def test_mark_all_read(self):
        self.client.login(username='notif_u1', password='password123')
        resp = self.client.get(reverse('notification-mark-all-read'))
        self.assertRedirects(resp, reverse('notifications'))
        self.assertEqual(Notification.objects.filter(recipient=self.user1, is_read=False).count(), 0)
        # User 2 remains untouched
        self.assertEqual(Notification.objects.filter(recipient=self.user2, is_read=False).count(), 1)

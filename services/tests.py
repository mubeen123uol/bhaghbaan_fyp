from django.test import TestCase
from django.core.exceptions import ValidationError
from decimal import Decimal
from datetime import date
from accounts.models import User
from services.models import Garden, GardenMember, Task, Expense
from services.services import GardenService

class TaskStateMachineTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username='test_owner', password='password123', role='HOMEOWNER')
        self.gardener = User.objects.create_user(username='test_gardener', password='password123', role='GARDENER')
        self.supervisor = User.objects.create_user(username='test_supervisor', password='password123', role='SUPERVISOR')
        self.other_user = User.objects.create_user(username='test_other', password='password123', role='HOMEOWNER')

        self.garden = Garden.objects.create(
            owner=self.owner,
            name="Test Garden",
            location_address="Model Town, Lahore",
            total_budget=Decimal('20000.00')
        )
        GardenMember.objects.create(garden=self.garden, user=self.gardener, role='GARDENER')
        GardenMember.objects.create(garden=self.garden, user=self.supervisor, role='SUPERVISOR')

    def test_valid_task_lifecycle_transitions(self):
        # 1. Create Task (CREATED)
        task = Task.objects.create(
            garden=self.garden,
            title="Prune Rose Bush",
            description="Remove dead wood",
            created_by=self.owner,
            state='CREATED'
        )
        self.assertEqual(task.state, 'CREATED')

        # 2. Transition CREATED -> ASSIGNED
        task.assigned_to = self.gardener
        updated = GardenService.transition_task_state(task, 'ASSIGNED', self.owner)
        self.assertEqual(updated.state, 'ASSIGNED')

        # 3. Transition ASSIGNED -> IN_PROGRESS by gardener
        updated = GardenService.transition_task_state(task, 'IN_PROGRESS', self.gardener)
        self.assertEqual(updated.state, 'IN_PROGRESS')

        # 4. Transition IN_PROGRESS -> SUBMITTED by gardener with report
        updated = GardenService.transition_task_state(task, 'SUBMITTED', self.gardener, notes="Finished pruning.")
        self.assertEqual(updated.state, 'SUBMITTED')
        self.assertTrue(hasattr(updated, 'report'))
        self.assertEqual(updated.report.notes, "Finished pruning.")

        # 5. Transition SUBMITTED -> APPROVED by supervisor/owner
        updated = GardenService.transition_task_state(task, 'APPROVED', self.supervisor, notes="Great job.")
        self.assertEqual(updated.state, 'APPROVED')

    def test_invalid_task_transition_rejected(self):
        task = Task.objects.create(
            garden=self.garden,
            title="Irrigation check",
            description="Fix pipes",
            created_by=self.owner,
            state='CREATED'
        )
        # Attempt illegal jump CREATED directly to APPROVED
        with self.assertRaises(ValidationError):
            GardenService.transition_task_state(task, 'APPROVED', self.owner)

    def test_unauthorized_user_transition_rejected(self):
        task = Task.objects.create(
            garden=self.garden,
            title="Fertilizing",
            description="Add compost",
            created_by=self.owner,
            state='ASSIGNED',
            assigned_to=self.gardener
        )
        # Unrelated user cannot start gardener's task
        with self.assertRaises(ValidationError):
            GardenService.transition_task_state(task, 'IN_PROGRESS', self.other_user)

    def test_expense_and_budget_tracking(self):
        exp1 = GardenService.record_expense(
            garden=self.garden,
            title="Fertilizer bags",
            category="FERTILIZER",
            amount=Decimal('5000.00'),
            user=self.owner,
            expense_date=date.today()
        )
        self.assertEqual(self.garden.total_expenses(), 5000.00)
        self.assertEqual(self.garden.remaining_budget(), 15000.00)

    def test_garden_rbac_web_5_state_workflow_notification_urls_and_budget_alert(self):
        from django.urls import reverse
        from notifications.models import Notification
        from django.core.files.uploadedfile import SimpleUploadedFile

        # Create another gardener not on this garden + another supervisor not on this garden
        other_sup = User.objects.create_user(username='other_sup', password='password123', role='SUPERVISOR', city='Karachi')

        # 1. Outsider cannot view garden detail, task detail, or add expense
        self.client.login(username='test_other', password='password123')
        self.assertRedirects(self.client.get(reverse('garden-detail', args=[self.garden.id])), reverse('garden-list'))

        # Create task as owner via UI
        self.client.logout()
        self.client.login(username='test_owner', password='password123')
        resp_create = self.client.post(reverse('task-create', args=[self.garden.id]), {
            'title': 'Neem Spray Task',
            'description': 'Spray neem oil on roses.',
            'assigned_to': self.gardener.id,
        })
        self.assertRedirects(resp_create, reverse('garden-detail', args=[self.garden.id]))
        task = Task.objects.get(title='Neem Spray Task')
        self.assertEqual(task.state, 'ASSIGNED')

        # Verify outsider cannot access task_detail or add_expense
        self.client.logout()
        self.client.login(username='test_other', password='password123')
        self.assertEqual(self.client.get(reverse('task-detail', args=[task.id])).status_code, 302)
        self.assertEqual(self.client.post(reverse('add-expense', args=[self.garden.id]), {
            'title': 'Hack Expense', 'category': 'OTHER', 'amount': '999.00'
        }).status_code, 302)
        self.assertFalse(Expense.objects.filter(title='Hack Expense').exists())

        # Unrelated supervisor not a member cannot approve someone else's task
        self.client.logout()
        self.client.login(username='other_sup', password='password123')
        self.assertEqual(self.client.get(reverse('task-detail', args=[task.id])).status_code, 302)

        # 2. Assigned Gardener starts task -> submits completion report with photo proof
        self.client.logout()
        self.client.login(username='test_gardener', password='password123')
        self.client.post(reverse('task-detail', args=[task.id]), {'action': 'start'})
        task.refresh_from_db()
        self.assertEqual(task.state, 'IN_PROGRESS')

        proof = SimpleUploadedFile('proof.jpg', b'\xff\xd8\xff\xe0proof', content_type='image/jpeg')
        self.client.post(reverse('task-detail', args=[task.id]), {
            'action': 'submit_report',
            'notes': 'Done carefully.',
            'photo_proof': proof,
        })
        task.refresh_from_db()
        self.assertEqual(task.state, 'SUBMITTED')

        # Notification sent to owner must have a resolvable target_url!
        owner_notif = Notification.objects.filter(recipient=self.owner, notification_type='TASK_UPDATE').latest('id')
        self.client.logout()
        self.client.login(username='test_owner', password='password123')
        self.assertEqual(self.client.get(owner_notif.target_url).status_code, 200)

        # Owner in SUBMITTED state should NOT see "Start Task" form
        resp_owner_task = self.client.get(reverse('task-detail', args=[task.id]))
        self.assertNotContains(resp_owner_task, 'value="start"')

        # 3. Garden Supervisor rejects first, then approves after re-submit
        self.client.logout()
        self.client.login(username='test_supervisor', password='password123')
        self.client.post(reverse('task-detail', args=[task.id]), {'action': 'reject', 'notes': 'Please spray leaf undersides too.'})
        task.refresh_from_db()
        self.assertEqual(task.state, 'IN_PROGRESS')

        self.client.logout()
        self.client.login(username='test_gardener', password='password123')
        self.client.post(reverse('task-detail', args=[task.id]), {'action': 'submit_report', 'notes': 'Sprayed undersides too.'})

        self.client.logout()
        self.client.login(username='test_supervisor', password='password123')
        self.client.post(reverse('task-detail', args=[task.id]), {'action': 'approve', 'notes': 'Verified and approved.'})
        task.refresh_from_db()
        self.assertEqual(task.state, 'APPROVED')

        # Check Mali notification target_url is also valid (HTTP 200)
        mali_notif = Notification.objects.filter(recipient=self.gardener, notification_type='TASK_UPDATE').latest('id')
        self.client.logout()
        self.client.login(username='test_gardener', password='password123')
        self.assertEqual(self.client.get(mali_notif.target_url).status_code, 200)

        # 4. Budget overrun triggers SYSTEM notification for owner
        self.client.logout()
        self.client.login(username='test_owner', password='password123')
        self.client.post(reverse('add-expense', args=[self.garden.id]), {
            'title': 'Large Irrigation Overhaul', 'category': 'TOOLS', 'amount': '25000.00'
        })
        self.assertTrue(Notification.objects.filter(recipient=self.owner, notification_type='SYSTEM').exists())
        self.assertLess(self.garden.remaining_budget(), 0)

    def test_gardener_directory_proximity_filter(self):
        from django.urls import reverse
        resp = self.client.get(reverse('gardener-directory'), {'city': 'Lahore', 'role': 'GARDENER'})
        self.assertEqual(resp.status_code, 200)

    def test_add_garden_member_via_web_ui(self):
        from django.urls import reverse
        new_mali = User.objects.create_user(username='new_mali_u', password='password123', role='GARDENER', city='Lahore')
        # Outsider blocked
        self.client.login(username='test_other', password='password123')
        self.client.post(reverse('add-garden-member', args=[self.garden.id]), {'user_id': new_mali.id, 'role': 'GARDENER'})
        self.assertFalse(GardenMember.objects.filter(garden=self.garden, user=new_mali).exists())

        # Owner succeeds
        self.client.logout()
        self.client.login(username='test_owner', password='password123')
        resp = self.client.post(reverse('add-garden-member', args=[self.garden.id]), {'user_id': new_mali.id, 'role': 'GARDENER'})
        self.assertRedirects(resp, reverse('garden-detail', args=[self.garden.id]))
        self.assertTrue(GardenMember.objects.filter(garden=self.garden, user=new_mali, role='GARDENER').exists())

import json
from decimal import Decimal
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from channels.testing import WebsocketCommunicator
from channels.routing import URLRouter
from channels.auth import AuthMiddlewareStack
from django.contrib.auth import SESSION_KEY, BACKEND_SESSION_KEY, HASH_SESSION_KEY
from asgiref.sync import sync_to_async

from accounts.models import User
from services.models import Garden, GardenMember
from community.models import Group, GroupMembership, ChatRoom, Message
from community.consumers import ChatConsumer
import community.routing


class CommunityWebTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            username='comm_owner', password='password123', role='HOMEOWNER',
            city='Lahore', latitude=Decimal('31.5204'), longitude=Decimal('74.3587')
        )
        self.gardener = User.objects.create_user(
            username='comm_mali', password='password123', role='GARDENER',
            city='Lahore', latitude=Decimal('31.5210'), longitude=Decimal('74.3590')
        )
        self.outsider = User.objects.create_user(
            username='comm_outsider', password='password123', role='HOMEOWNER',
            city='Karachi', latitude=Decimal('24.8607'), longitude=Decimal('67.0011')
        )
        self.garden = Garden.objects.create(owner=self.owner, name='Team Garden', location_address='Model Town')
        GardenMember.objects.create(garden=self.garden, user=self.gardener, role='GARDENER')

        self.group = Group.objects.create(
            name='Lahore Rooftop Club',
            description='Kitchen gardening in Lahore',
            city='Lahore',
            latitude=Decimal('31.5200'),
            longitude=Decimal('74.3580'),
            creator=self.owner,
        )
        self.comm_room = ChatRoom.objects.create(room_type='COMMUNITY', group=self.group, name='Community Chat')
        self.team_room = ChatRoom.objects.create(room_type='GARDEN_TEAM', garden=self.garden, name='Garden Team Chat')
        self.direct_room = ChatRoom.objects.create(
            room_type='DIRECT', participant_one=self.owner, participant_two=self.gardener, name='Direct Chat'
        )

    def test_community_home_and_group_join(self):
        # Lahore user sees nearby Lahore club
        self.client.login(username='comm_owner', password='password123')
        resp_lhr = self.client.get(reverse('community-home'))
        self.assertEqual(resp_lhr.status_code, 200)
        self.assertContains(resp_lhr, 'Lahore Rooftop Club')

        # Karachi user (>1000km) does not see Lahore in proximity list, but can join directly
        self.client.logout()
        self.client.login(username='comm_outsider', password='password123')
        resp_khi = self.client.get(reverse('community-home'))
        self.assertEqual(resp_khi.status_code, 200)
        self.assertNotContains(resp_khi, 'Lahore Rooftop Club')

        join_resp = self.client.post(reverse('group-detail', args=[self.group.id]), {'join_group': '1'})
        self.assertRedirects(join_resp, reverse('group-detail', args=[self.group.id]))
        self.assertTrue(GroupMembership.objects.filter(group=self.group, user=self.outsider).exists())

    def test_chat_room_rbac_and_http_post_fallback(self):
        # Owner can post to team_room
        self.client.login(username='comm_owner', password='password123')
        resp_post = self.client.post(reverse('chat-room', args=[self.team_room.id]), {'content': 'Hello team!'})
        self.assertRedirects(resp_post, reverse('chat-room', args=[self.team_room.id]))
        self.assertTrue(Message.objects.filter(room=self.team_room, content='Hello team!').exists())

        # Outsider is blocked from GARDEN_TEAM and DIRECT rooms
        self.client.login(username='comm_outsider', password='password123')
        resp_team = self.client.get(reverse('chat-room', args=[self.team_room.id]))
        self.assertRedirects(resp_team, reverse('community-home'))
        resp_direct = self.client.get(reverse('chat-room', args=[self.direct_room.id]))
        self.assertRedirects(resp_direct, reverse('community-home'))

        # Outsider CAN access COMMUNITY room
        resp_comm = self.client.get(reverse('chat-room', args=[self.comm_room.id]))
        self.assertEqual(resp_comm.status_code, 200)

    def test_start_direct_chat_prevents_self_chat(self):
        self.client.login(username='comm_owner', password='password123')
        resp_self = self.client.get(reverse('start-direct-chat', args=[self.owner.id]))
        self.assertRedirects(resp_self, reverse('community-home'))

        resp_valid = self.client.get(reverse('start-direct-chat', args=[self.outsider.id]))
        self.assertEqual(resp_valid.status_code, 302)
        self.assertIn('/community/rooms/', resp_valid.url)


class ChatWebSocketTests(TransactionTestCase):
    async def test_websocket_chat_permissions_and_messaging(self):
        owner = await sync_to_async(User.objects.create_user)(
            username='ws_owner', password='password123', role='HOMEOWNER'
        )
        mali = await sync_to_async(User.objects.create_user)(
            username='ws_mali', password='password123', role='GARDENER'
        )
        stranger = await sync_to_async(User.objects.create_user)(
            username='ws_stranger', password='password123', role='HOMEOWNER'
        )
        direct_room = await sync_to_async(ChatRoom.objects.create)(
            room_type='DIRECT', participant_one=owner, participant_two=mali, name='WS Direct'
        )

        # 1. Anonymous user rejected
        comm_anon = WebsocketCommunicator(ChatConsumer.as_asgi(), f'/ws/chat/{direct_room.id}/')
        comm_anon.scope['url_route'] = {'kwargs': {'room_id': str(direct_room.id)}}
        connected_anon, _ = await comm_anon.connect()
        self.assertFalse(connected_anon)

        # 2. Unauthorized user rejected
        comm_stranger = WebsocketCommunicator(ChatConsumer.as_asgi(), f'/ws/chat/{direct_room.id}/')
        comm_stranger.scope['url_route'] = {'kwargs': {'room_id': str(direct_room.id)}}
        comm_stranger.scope['user'] = stranger
        connected_stranger, _ = await comm_stranger.connect()
        self.assertFalse(connected_stranger)

        # 3. Authorized users connect, send message, receive broadcast
        comm_owner = WebsocketCommunicator(ChatConsumer.as_asgi(), f'/ws/chat/{direct_room.id}/')
        comm_owner.scope['url_route'] = {'kwargs': {'room_id': str(direct_room.id)}}
        comm_owner.scope['user'] = owner

        comm_mali = WebsocketCommunicator(ChatConsumer.as_asgi(), f'/ws/chat/{direct_room.id}/')
        comm_mali.scope['url_route'] = {'kwargs': {'room_id': str(direct_room.id)}}
        comm_mali.scope['user'] = mali

        c1, _ = await comm_owner.connect()
        c2, _ = await comm_mali.connect()
        self.assertTrue(c1)
        self.assertTrue(c2)

        await comm_owner.send_json_to({'message': 'Salam Ali Mali!'})
        recv1 = await comm_owner.receive_json_from()
        recv2 = await comm_mali.receive_json_from()
        self.assertEqual(recv1['content'], 'Salam Ali Mali!')
        self.assertEqual(recv2['content'], 'Salam Ali Mali!')
        self.assertEqual(recv2['sender_id'], owner.id)

        exists = await sync_to_async(Message.objects.filter(room=direct_room, content='Salam Ali Mali!').exists)()
        self.assertTrue(exists)

        await comm_owner.disconnect()
        await comm_mali.disconnect()

    async def test_websocket_jwt_auth_typing_and_read_receipts(self):
        from channels.routing import URLRouter
        from django.urls import re_path
        from rest_framework_simplejwt.tokens import AccessToken
        from baghbaan.asgi import JWTAuthMiddleware

        owner = await sync_to_async(User.objects.create_user)(username='jwt_ws_owner', password='password123', role='HOMEOWNER')
        mali = await sync_to_async(User.objects.create_user)(username='jwt_ws_mali', password='password123', role='GARDENER')
        room = await sync_to_async(ChatRoom.objects.create)(
            room_type='DIRECT', participant_one=owner, participant_two=mali, name='JWT WS Room'
        )
        mali_token = str(AccessToken.for_user(mali))
        ws_app = JWTAuthMiddleware(URLRouter([re_path(r'ws/chat/(?P<room_id>\d+)/$', ChatConsumer.as_asgi())]))

        comm_mali = WebsocketCommunicator(ws_app, f'/ws/chat/{room.id}/?token={mali_token}')
        comm_owner = WebsocketCommunicator(ws_app, f'/ws/chat/{room.id}/?token={str(AccessToken.for_user(owner))}')
        c1, _ = await comm_mali.connect()
        c2, _ = await comm_owner.connect()
        self.assertTrue(c1)
        self.assertTrue(c2)

        # Message + typing indicator + read receipt
        await comm_owner.send_json_to({'type': 'typing', 'is_typing': True})
        typ_evt = await comm_mali.receive_json_from()
        self.assertEqual(typ_evt['type'], 'typing')
        self.assertTrue(typ_evt['is_typing'])
        _ = await comm_owner.receive_json_from()

        await comm_owner.send_json_to({'message': 'JWT Hello Mali'})
        _ = await comm_owner.receive_json_from()
        _ = await comm_mali.receive_json_from()

        await comm_mali.send_json_to({'type': 'read_receipt'})
        rcpt = await comm_owner.receive_json_from()
        self.assertEqual(rcpt['type'], 'read_receipt')
        self.assertEqual(rcpt['marked_count'], 1)

        await comm_owner.disconnect()
        await comm_mali.disconnect()

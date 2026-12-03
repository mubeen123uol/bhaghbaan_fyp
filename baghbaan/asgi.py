import os
from urllib.parse import parse_qs
from django.core.asgi import get_asgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'baghbaan.settings')
django_asgi_app = get_asgi_application()

from channels.db import database_sync_to_async
from channels.routing import ProtocolTypeRouter, URLRouter
from channels.auth import AuthMiddlewareStack
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
import community.routing


@database_sync_to_async
def _get_user_from_jwt(token_str):
    from rest_framework_simplejwt.tokens import AccessToken
    try:
        access = AccessToken(token_str)
        user_id = access.get('user_id')
        return get_user_model().objects.get(id=user_id, is_active=True)
    except Exception:
        return AnonymousUser()


class JWTAuthMiddleware:
    """Authenticate WebSocket connections via ?token=<jwt> or Bearer header if session is anonymous."""
    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        user = scope.get('user')
        if not user or not getattr(user, 'is_authenticated', False):
            token_str = ''
            query_string = scope.get('query_string', b'').decode('utf-8', errors='ignore')
            qs = parse_qs(query_string)
            if 'token' in qs and qs['token']:
                token_str = qs['token'][0].strip()
            else:
                for hdr_name, hdr_val in scope.get('headers', []):
                    if hdr_name == b'authorization':
                        val = hdr_val.decode('utf-8', errors='ignore')
                        if val.lower().startswith('bearer '):
                            token_str = val[7:].strip()
                            break
            if token_str:
                scope['user'] = await _get_user_from_jwt(token_str)
        return await self.inner(scope, receive, send)


application = ProtocolTypeRouter({
    "http": django_asgi_app,
    "websocket": AuthMiddlewareStack(
        JWTAuthMiddleware(
            URLRouter(
                community.routing.websocket_urlpatterns
            )
        )
    ),
})

import logging
import os
from django.conf import settings
from django.core.mail import send_mail
from accounts.models import DeviceToken
from .models import Notification

logger = logging.getLogger(__name__)


def dispatch_notification_channels(recipient, title, body, notification_type='CARE_REMINDER', target_url=''):
    """
    Deliver a notification across all available channels:
    1. In-app Notification database record.
    2. Email via Django mail backend if recipient has an email address.
    3. Push notification to registered FCM DeviceTokens when firebase_admin is configured.
    """
    notif = Notification.objects.create(
        recipient=recipient,
        notification_type=notification_type,
        title=title,
        body=body,
        target_url=target_url,
    )

    if getattr(recipient, 'email', ''):
        try:
            send_mail(
                subject=title,
                message=body,
                from_email=getattr(settings, 'DEFAULT_FROM_EMAIL', 'noreply@baghbaan.pk'),
                recipient_list=[recipient.email],
                fail_silently=True,
            )
        except Exception as exc:
            logger.warning(f"Email notification skipped for user {recipient.id}: {exc}")

    # Optional Push Delivery via Firebase Cloud Messaging when SDK + credentials are configured
    tokens = list(DeviceToken.objects.filter(user=recipient).values_list('token', flat=True))
    if tokens and os.getenv('FIREBASE_CREDENTIALS_JSON', '').strip():
        try:
            import firebase_admin
            from firebase_admin import messaging

            if firebase_admin._apps:
                for token in tokens:
                    msg = messaging.Message(
                        notification=messaging.Notification(title=title, body=body),
                        token=token,
                    )
                    messaging.send(msg)
        except Exception as exc:
            logger.warning(f"FCM push skipped for user {recipient.id}: {exc}")

    return notif

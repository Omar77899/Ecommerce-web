import logging

from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone

from apps.notifications.models import EmailLog, Notification
from apps.notifications.realtime import push_notification_update

logger = logging.getLogger(__name__)

EVENT_CONTENT = {
    Notification.Event.ORDER_PLACED: ("Order placed successfully", "Your order #{order_id} has been placed successfully.", "Order received"),
    Notification.Event.ORDER_CONFIRMED: ("Order confirmed", "Your order #{order_id} has been confirmed.", "Order confirmed"),
    Notification.Event.ORDER_PROCESSING: ("Order is processing", "We have started processing your order #{order_id}.", "Order processing"),
    Notification.Event.ORDER_SHIPPED: ("Order shipped", "Your order #{order_id} has been shipped.", "Order shipped"),
    Notification.Event.ORDER_DELIVERED: ("Order delivered", "Your order #{order_id} has been delivered.", "Order delivered"),
    Notification.Event.ORDER_CANCELLED: ("Order cancelled", "Your order #{order_id} has been cancelled.", "Order cancelled"),
}


def _create_user_notification(user, order, event, title, message):
    notification = Notification.objects.create(
        user=user, order=order, event=event, title=title, message=message
    )
    push_notification_update(user, notification)
    return notification


def _send_notification_email(user, order, subject, message):
    recipient = user.email
    if not recipient:
        return

    email_log = EmailLog.objects.create(
        user=user, order=order, email=recipient, subject=subject,
        status=EmailLog.Status.FAILED,
    )
    try:
        sent_count = send_mail(
            subject=subject,
            message=message,
            from_email=getattr(settings, "DEFAULT_FROM_EMAIL", None),
            recipient_list=[recipient],
            fail_silently=False,
        )
        if sent_count == 1:
            email_log.status = EmailLog.Status.SENT
            email_log.sent_at = timezone.now()
        else:
            email_log.error_message = "Email backend did not confirm acceptance."
    except Exception as exc:
        email_log.error_message = str(exc)
        logger.exception("Notification email failed for order %s", order.pk)
    email_log.save(update_fields=["status", "sent_at", "error_message", "updated_at"])


def create_order_notification(order, event):
    """Create customer notification; alert staff about newly placed/cancelled orders."""
    title, message_template, email_subject = EVENT_CONTENT[event]
    message = message_template.format(order_id=order.pk)

    customer_notification = _create_user_notification(
        order.user, order, event, title, message
    )
    _send_notification_email(order.user, order, email_subject, message)

    # Staff receive operational alerts for new orders and customer cancellations.
    if event in (Notification.Event.ORDER_PLACED, Notification.Event.ORDER_CANCELLED):
        from django.contrib.auth import get_user_model
        User = get_user_model()
        staff_users = User.objects.filter(is_staff=True, is_active=True).exclude(pk=order.user_id)
        for staff_user in staff_users.iterator():
            _create_user_notification(
                staff_user,
                order,
                event,
                f"{title} (Admin)",
                f"Order #{order.pk} by {order.user.get_username()}: {message}",
            )

    return customer_notification

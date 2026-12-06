from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.orders.models import Order, OrderItem
from apps.products.models import ProductVariant, StockHistory

RESERVATION_MINUTES = 15


@transaction.atomic
def expire_reservations():
    """Release reservations whose 15-minute window has elapsed."""
    now = timezone.now()
    expired = Order.objects.select_for_update().filter(
        reservation_status=Order.ReservationStatus.RESERVED,
        reservation_expires_at__lte=now,
    )
    count = expired.count()
    expired.update(
        reservation_status=Order.ReservationStatus.EXPIRED,
        status=Order.Status.EXPIRED,
        updated_at=now,
    )
    return count


@transaction.atomic
def confirm_paid_order(order_id):
    """Call only after a trusted payment gateway confirms payment."""
    order = Order.objects.select_for_update().get(pk=order_id)
    if order.payment_status == Order.PaymentStatus.PAID:
        return order
    if order.reservation_status != Order.ReservationStatus.RESERVED:
        raise ValidationError("This stock reservation is no longer active.")
    if not order.reservation_expires_at or order.reservation_expires_at <= timezone.now():
        expire_reservations()
        raise ValidationError("The stock reservation has expired.")

    items = list(order.items.select_related("variant").all())
    variants = {
        variant.pk: variant
        for variant in ProductVariant.objects.select_for_update().filter(
            pk__in=[item.variant_id for item in items if item.variant_id]
        ).order_by("pk")
    }
    for item in items:
        if item.variant_id is None or item.variant_id not in variants:
            raise ValidationError("A product variant is no longer available.")
        variant = variants[item.variant_id]
        if variant.stock < item.quantity:
            raise ValidationError("Insufficient physical stock to complete this order.")

    for item in items:
        variant = variants[item.variant_id]
        previous = variant.stock
        variant.stock -= item.quantity
        variant.save(update_fields=["stock", "updated_at"])
        StockHistory.objects.create(
            variant=variant,
            movement_type=StockHistory.MovementType.SALE,
            quantity=item.quantity,
            previous_stock=previous,
            new_stock=variant.stock,
            note=f"Order #{order.pk}",
        )

    order.payment_status = Order.PaymentStatus.PAID
    order.reservation_status = Order.ReservationStatus.CONFIRMED
    order.status = Order.Status.CONFIRMED
    order.save(update_fields=[
        "payment_status", "reservation_status", "status", "updated_at"
    ])
    return order


@transaction.atomic
def release_order_reservation(order, *, expired=False):
    order = Order.objects.select_for_update().get(pk=order.pk)
    if order.reservation_status != Order.ReservationStatus.RESERVED:
        return order
    order.reservation_status = (
        Order.ReservationStatus.EXPIRED if expired
        else Order.ReservationStatus.RELEASED
    )
    order.status = Order.Status.EXPIRED if expired else Order.Status.CANCELLED
    order.save(update_fields=["reservation_status", "status", "updated_at"])
    return order


@transaction.atomic
def mark_payment_failed(order_id):
    """Mark a failed payment and immediately release its active reservation."""
    order = Order.objects.select_for_update().get(pk=order_id)
    if order.payment_status == Order.PaymentStatus.PAID:
        raise ValidationError("A paid order cannot be marked as failed.")
    order.payment_status = Order.PaymentStatus.FAILED
    order.save(update_fields=["payment_status", "updated_at"])
    return release_order_reservation(order)

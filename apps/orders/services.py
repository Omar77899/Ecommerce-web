from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.cart.models import Cart
from apps.orders.models import Order, OrderItem
from apps.products.models import ProductVariant, StockHistory
from apps.products.services import get_reserved_quantity

RESERVATION_MINUTES = 15


@transaction.atomic
def expire_reservations():
    """Release reservations whose payment window has elapsed."""
    from apps.payments.models import Payment

    now = timezone.now()
    ids = list(
        Order.objects.select_for_update().filter(
            reservation_status=Order.ReservationStatus.RESERVED,
            reservation_expires_at__lte=now,
        ).values_list("pk", flat=True)
    )
    if not ids:
        return 0
    Payment.objects.filter(
        order_id__in=ids,
        status__in=[Payment.Status.AWAITING_TRX, Payment.Status.SUBMITTED],
    ).update(status=Payment.Status.CANCELLED, updated_at=now)
    Order.objects.filter(pk__in=ids).update(
        reservation_status=Order.ReservationStatus.EXPIRED,
        status=Order.Status.EXPIRED,
        updated_at=now,
    )
    return len(ids)


def _deduct_stock(order):
    """Lock the order's variants, check physical stock and subtract it."""
    items = list(order.items.all())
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


@transaction.atomic
def confirm_paid_order(order_id):
    """Call only after a trusted payment (gateway or admin check) confirms payment."""
    order = Order.objects.select_for_update().get(pk=order_id)
    if order.payment_status == Order.PaymentStatus.PAID:
        return order
    if order.reservation_status != Order.ReservationStatus.RESERVED:
        raise ValidationError("This stock reservation is no longer active.")
    if not order.reservation_expires_at or order.reservation_expires_at <= timezone.now():
        raise ValidationError("The stock reservation has expired.")

    _deduct_stock(order)

    order.payment_status = Order.PaymentStatus.PAID
    order.reservation_status = Order.ReservationStatus.CONFIRMED
    order.status = Order.Status.CONFIRMED
    order.save(update_fields=[
        "payment_status", "reservation_status", "status", "updated_at"
    ])
    return order


@transaction.atomic
def confirm_cod_order(order_id):
    """Cash on Delivery: confirm now and take the stock; payment stays unpaid."""
    order = Order.objects.select_for_update().get(pk=order_id)
    if order.reservation_status != Order.ReservationStatus.RESERVED:
        raise ValidationError("This order can no longer be confirmed.")

    _deduct_stock(order)

    order.reservation_status = Order.ReservationStatus.CONFIRMED
    order.reservation_expires_at = None
    order.status = Order.Status.CONFIRMED
    order.save(update_fields=[
        "reservation_status", "reservation_expires_at", "status", "updated_at"
    ])
    return order


@transaction.atomic
def restore_order_stock(order, note=""):
    """Put the order's stock back (used when a confirmed COD order is cancelled)."""
    items = list(order.items.all())
    variants = {
        variant.pk: variant
        for variant in ProductVariant.objects.select_for_update().filter(
            pk__in=[item.variant_id for item in items if item.variant_id]
        ).order_by("pk")
    }
    for item in items:
        variant = variants.get(item.variant_id)
        if variant is None:
            continue
        previous = variant.stock
        variant.stock += item.quantity
        variant.save(update_fields=["stock", "updated_at"])
        StockHistory.objects.create(
            variant=variant,
            movement_type=StockHistory.MovementType.RETURN,
            quantity=item.quantity,
            previous_stock=previous,
            new_stock=variant.stock,
            note=note or f"Order #{order.pk} cancelled",
        )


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



# ---------------------------------------------------------------------------
# Checkout and cancellation
# ---------------------------------------------------------------------------
@transaction.atomic
def place_order(*, user, payment_method, address):
    """Turn the user's cart into an order with the chosen payment method.

    bKash: order stays pending and stock is reserved until the customer
    submits a TrxID and an admin approves it.
    COD:   order is confirmed immediately and stock is taken.
    """
    from apps.payments.services import create_payment

    cart = get_object_or_404(Cart, user=user)
    cart_items = list(cart.items.all())
    if not cart_items:
        return None

    # One query for every variant (and its product), locked in a fixed order.
    variants = {
        variant.pk: variant
        for variant in ProductVariant.objects.select_for_update(of=("self",))
        .select_related("product")
        .filter(pk__in=[item.variant_id for item in cart_items])
        .order_by("pk")
    }

    lines = []
    total_amount = Decimal("0.00")
    for cart_item in cart_items:
        variant = variants[cart_item.variant_id]
        name = variant.product.name
        if not variant.is_active or variant.product.status != "active":
            raise ValidationError({"cart": [f"{name} is no longer available."]})
        available = max(variant.stock - get_reserved_quantity(variant), 0)
        if cart_item.quantity > available:
            raise ValidationError({
                "cart": [f"Only {available} left in stock for {name}."]
            })
        price = variant.get_price()
        subtotal = price * cart_item.quantity
        total_amount += subtotal
        lines.append((variant, cart_item.quantity, price, subtotal))

    is_bkash = payment_method == Order.PaymentMethod.BKASH
    order = Order.objects.create(
        user=user,
        total_amount=total_amount,
        payment_method=payment_method,
        reservation_expires_at=(
            timezone.now() + timedelta(minutes=settings.BKASH_PAYMENT_WINDOW_MINUTES)
            if is_bkash else None
        ),
        shipping_full_name=address.full_name,
        shipping_phone=address.phone,
        shipping_address_line=address.address_line,
        shipping_city=address.city,
        shipping_postal_code=address.postal_code,
    )
    OrderItem.objects.bulk_create([
        OrderItem(
            order=order,
            variant=variant,
            product_name=variant.product.name,
            variant_details=str(variant),
            sku=variant.sku,
            price=price,
            quantity=quantity,
            subtotal=subtotal,
        )
        for variant, quantity, price, subtotal in lines
    ])
    create_payment(order, payment_method)
    if not is_bkash:
        order = confirm_cod_order(order.pk)

    cart.items.all().delete()
    return order


@transaction.atomic
def cancel_order_by_customer(order):
    """Cancel an order the customer no longer wants. Returns the updated order."""
    from apps.payments.services import cancel_payment

    order = Order.objects.select_for_update().get(pk=order.pk)
    payment = getattr(order, "payment", None)

    if order.status == Order.Status.PENDING:
        if payment and payment.status == "submitted":
            raise ValidationError(
                "Your payment is being verified. Please contact support to cancel."
            )
        release_order_reservation(order)
    elif (
        order.status == Order.Status.CONFIRMED
        and payment
        and payment.method == "cod"
        and payment.status == "cod_pending"
    ):
        restore_order_stock(order)
        order.status = Order.Status.CANCELLED
        order.save(update_fields=["status", "updated_at"])
    else:
        raise ValidationError("This order can no longer be cancelled.")

    if payment:
        cancel_payment(payment)
    order.refresh_from_db()
    return order

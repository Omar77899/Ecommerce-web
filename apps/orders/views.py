from decimal import Decimal

from django.db import transaction
from django.shortcuts import get_object_or_404

from rest_framework import generics, status
from rest_framework.permissions import IsAuthenticated, IsAdminUser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.cart.models import Cart
from apps.orders.models import Order, OrderItem
from apps.orders.serializers import OrderSerializer, OrderStatusSerializer
from apps.notifications.models import Notification
from apps.notifications.services import create_order_notification


class PlaceOrderView(APIView):
    permission_classes = [IsAuthenticated]

    @transaction.atomic
    def post(self, request):
        cart = get_object_or_404(
            Cart.objects.prefetch_related("items__variant__product"),
            user=request.user,
        )
        cart_items = list(cart.items.all())

        if not cart_items:
            return Response(
                {"error": "Your cart is empty."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        order = Order.objects.create(user=request.user)
        total_amount = Decimal("0.00")

        for item in cart_items:
            variant = item.variant
            price = variant.price if variant.price is not None else variant.product.price
            subtotal = price * item.quantity

            OrderItem.objects.create(
                order=order,
                variant=variant,
                product_name=variant.product.name,
                variant_details=str(variant),
                sku=variant.sku,
                price=price,
                quantity=item.quantity,
                subtotal=subtotal,
            )
            total_amount += subtotal

        order.total_amount = total_amount
        order.save(update_fields=["total_amount", "updated_at"])
        cart.items.all().delete()

        # Send notification only after the order transaction commits.
        transaction.on_commit(
            lambda: create_order_notification(
                order,
                Notification.Event.ORDER_PLACED,
            )
        )

        return Response(
            OrderSerializer(order).data,
            status=status.HTTP_201_CREATED,
        )


class MyOrderListView(generics.ListAPIView):
    serializer_class = OrderSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return (
            Order.objects.filter(user=self.request.user)
            .prefetch_related("items")
            .order_by("-created_at")
        )


class OrderDetailView(generics.RetrieveAPIView):
    serializer_class = OrderSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        queryset = Order.objects.prefetch_related("items")
        if self.request.user.is_staff:
            return queryset
        return queryset.filter(user=self.request.user)


class CancelOrderView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        order = get_object_or_404(Order, pk=pk, user=request.user)

        if order.status != Order.Status.PENDING:
            return Response(
                {"error": "Only pending orders can be cancelled."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        order.status = Order.Status.CANCELLED
        order.save(update_fields=["status", "updated_at"])

        create_order_notification(
            order,
            Notification.Event.ORDER_CANCELLED,
        )

        return Response(
            OrderSerializer(order).data,
            status=status.HTTP_200_OK,
        )


class AdminOrderListView(generics.ListAPIView):
    queryset = (
        Order.objects.select_related("user")
        .prefetch_related("items")
        .order_by("-created_at")
    )
    serializer_class = OrderSerializer
    permission_classes = [IsAdminUser]


class AdminOrderStatusUpdateView(generics.UpdateAPIView):
    queryset = Order.objects.all()
    serializer_class = OrderStatusSerializer
    permission_classes = [IsAdminUser]
    http_method_names = ["patch"]

    def perform_update(self, serializer):
        old_status = serializer.instance.status
        order = serializer.save()

        if old_status == order.status:
            return

        event_by_status = {
            Order.Status.CONFIRMED: Notification.Event.ORDER_CONFIRMED,
            Order.Status.PROCESSING: Notification.Event.ORDER_PROCESSING,
            Order.Status.SHIPPED: Notification.Event.ORDER_SHIPPED,
            Order.Status.DELIVERED: Notification.Event.ORDER_DELIVERED,
            Order.Status.CANCELLED: Notification.Event.ORDER_CANCELLED,
        }
        event = event_by_status.get(order.status)
        if event:
            create_order_notification(order, event)

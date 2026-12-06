from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone

from rest_framework import generics, status
from rest_framework.permissions import IsAuthenticated, IsAdminUser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.cart.models import Cart
from apps.orders.models import Order, OrderItem
from apps.orders.serializers import OrderSerializer, OrderStatusSerializer
from apps.orders.services import (
    RESERVATION_MINUTES,
    expire_reservations,
    release_order_reservation,
)
from apps.products.services import get_available_stock


class PlaceOrderView(APIView):
    permission_classes = [IsAuthenticated]

    @transaction.atomic
    def post(self, request):
        # Expire old reservations before checking current availability.
        expire_reservations()
        cart = get_object_or_404(
            Cart.objects.prefetch_related("items__variant__product"),
            user=request.user,
        )
        cart_items = list(cart.items.all())
        if not cart_items:
            return Response({"error": "Your cart is empty."}, status=400)

        # Validate every variant before creating the order.
        for item in cart_items:
            variant = item.variant
            if not variant.is_active or variant.product.status != "active":
                return Response({"error": f"{variant.sku} is unavailable."}, status=400)
            available = get_available_stock(variant)
            if item.quantity > available:
                return Response({
                    "error": "Insufficient stock.",
                    "variant_id": variant.pk,
                    "requested": item.quantity,
                    "available": available,
                }, status=400)

        order = Order.objects.create(
            user=request.user,
            reservation_expires_at=timezone.now() + timedelta(minutes=RESERVATION_MINUTES),
        )
        total_amount = Decimal("0.00")
        for item in cart_items:
            variant = item.variant
            price = variant.get_price()
            subtotal = price * item.quantity
            details = " / ".join(value for value in [variant.color, variant.size] if value)
            OrderItem.objects.create(
                order=order,
                variant=variant,
                product_name=variant.product.name,
                variant_details=details,
                sku=variant.sku,
                price=price,
                quantity=item.quantity,
                subtotal=subtotal,
            )
            total_amount += subtotal

        order.total_amount = total_amount
        order.save(update_fields=["total_amount", "updated_at"])
        cart.items.all().delete()
        return Response(OrderSerializer(order).data, status=status.HTTP_201_CREATED)


class MyOrderListView(generics.ListAPIView):
    serializer_class = OrderSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        expire_reservations()
        return Order.objects.filter(user=self.request.user).prefetch_related("items").order_by("-created_at")


class OrderDetailView(generics.RetrieveAPIView):
    serializer_class = OrderSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        expire_reservations()
        queryset = Order.objects.prefetch_related("items")
        return queryset if self.request.user.is_staff else queryset.filter(user=self.request.user)


class CancelOrderView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        order = get_object_or_404(Order, pk=pk, user=request.user)
        if order.status != Order.Status.PENDING:
            return Response({"error": "Only pending orders can be cancelled."}, status=400)
        order = release_order_reservation(order)
        return Response(OrderSerializer(order).data, status=200)


class AdminOrderListView(generics.ListAPIView):
    queryset = Order.objects.select_related("user").prefetch_related("items").order_by("-created_at")
    serializer_class = OrderSerializer
    permission_classes = [IsAdminUser]


class AdminOrderStatusUpdateView(generics.UpdateAPIView):
    queryset = Order.objects.all()
    serializer_class = OrderStatusSerializer
    permission_classes = [IsAdminUser]
    http_method_names = ["patch"]

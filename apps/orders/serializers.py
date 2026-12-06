from rest_framework import serializers

from apps.orders.models import Order, OrderItem


class OrderItemSerializer(serializers.ModelSerializer):

    class Meta:
        model = OrderItem
        fields = [
            "id",
            "variant",
            "product_name",
            "variant_details",
            "sku",
            "price",
            "quantity",
            "subtotal",
        ]


class OrderSerializer(serializers.ModelSerializer):

    items = OrderItemSerializer(many=True, read_only=True)

    class Meta:
        model = Order
        fields = [
            "id",
            "order_number",
            "status",
            "total_amount",
            "payment_status",
            "reservation_status",
            "reservation_expires_at",
            "items",
            "created_at",
            "updated_at",
        ]


class OrderStatusSerializer(serializers.ModelSerializer):

    class Meta:
        model = Order
        fields = ["status"]

    def validate_status(self, value):
        order = self.instance
        if value in [Order.Status.CONFIRMED, Order.Status.CANCELLED, Order.Status.EXPIRED]:
            raise serializers.ValidationError(
                "This status is managed by the payment/reservation workflow."
            )
        if order and order.payment_status != Order.PaymentStatus.PAID:
            raise serializers.ValidationError(
                "An unpaid order cannot move to fulfillment."
            )
        return value

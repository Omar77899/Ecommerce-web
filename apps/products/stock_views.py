from rest_framework import status
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.products.models import ProductVariant, StockHistory
from apps.products.services import adjust_stock, get_available_stock
from apps.products.stock_serializers import StockAdjustmentSerializer


class StockAdjustmentView(APIView):
    permission_classes = [IsAdminUser]

    def post(self, request):
        serializer = StockAdjustmentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        movement = (
            StockHistory.MovementType.IN if data["change"] > 0
            else StockHistory.MovementType.OUT
        )
        try:
            variant = adjust_stock(
                variant_id=data["variant"],
                quantity=data["change"],
                movement_type=movement,
                note=data.get("note", ""),
            )
        except ProductVariant.DoesNotExist:
            return Response({"error": "Variant not found."}, status=404)
        except ValueError as exc:
            return Response({"error": str(exc)}, status=400)
        return Response({
            "variant": variant.pk,
            "sku": variant.sku,
            "physical_stock": variant.stock,
            "available_stock": get_available_stock(variant),
        }, status=status.HTTP_200_OK)

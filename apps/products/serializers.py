
from django.db import transaction
from rest_framework import serializers

from .models import (
    Category,
    Product,
    ProductImage,
    ProductVariant,
    Attribute,
    CategoryAttribute,
    ProductAttributeValue,
)


# --------------------------------------------------
# Category Serializer
# --------------------------------------------------

class CategorySerializer(serializers.ModelSerializer):

    class Meta:
        model = Category
        fields = [
            "id",
            "name",
            "slug",
            "description",
            "is_active",
        ]


# --------------------------------------------------
# Product Image Serializer
# --------------------------------------------------

class ProductImageSerializer(serializers.ModelSerializer):

    class Meta:
        model = ProductImage
        fields = [
            "id",
            "image",
            "alt_text",
            "is_primary",
        ]
        read_only_fields = fields


# --------------------------------------------------
# Product Variant Serializer
# --------------------------------------------------

class ProductVariantSerializer(serializers.ModelSerializer):

    final_price = serializers.SerializerMethodField()

    class Meta:
        model = ProductVariant
        fields = [
            "id",
            "product",
            "size",
            "color",
            "sku",
            "price",
            "final_price",
            "stock",
            "is_default",
            "is_active",
        ]

    def get_final_price(self, obj):
        return obj.get_price()

    def validate(self, attrs):
        product = attrs.get(
            "product",
            getattr(self.instance, "product", None)
        )

        is_default = attrs.get(
            "is_default",
            getattr(self.instance, "is_default", False)
        )

        if product and is_default:
            existing = ProductVariant.objects.filter(
                product=product,
                is_default=True
            )

            if self.instance:
                existing = existing.exclude(pk=self.instance.pk)

            if existing.exists():
                raise serializers.ValidationError({
                    "is_default": "This product already has a default variant."
                })

        return attrs


# --------------------------------------------------
# Dynamic Product Attribute Serializer
# --------------------------------------------------

class ProductAttributeValueSerializer(serializers.ModelSerializer):

    attribute_name = serializers.CharField(
        source="attribute.name",
        read_only=True
    )

    class Meta:
        model = ProductAttributeValue
        fields = [
            "id",
            "attribute",
            "attribute_name",
            "value",
        ]

    def validate(self, attrs):
        product = self.context.get("product")

        attribute = attrs.get(
            "attribute",
            getattr(self.instance, "attribute", None)
        )

        if product and attribute:
            allowed = CategoryAttribute.objects.filter(
                category=product.category,
                attribute=attribute
            ).exists()

            if not allowed:
                raise serializers.ValidationError(
                    "This attribute is not allowed for this category."
                )

        return attrs


# --------------------------------------------------
# Product Read Serializer
# --------------------------------------------------

class ProductReadSerializer(serializers.ModelSerializer):

    category = CategorySerializer(read_only=True)

    images = ProductImageSerializer(
        many=True,
        read_only=True
    )

    variants = ProductVariantSerializer(
        many=True,
        read_only=True
    )

    attribute_values = ProductAttributeValueSerializer(
        many=True,
        read_only=True
    )

    class Meta:
        model = Product
        fields = [
            "id",
            "category",
            "name",
            "slug",
            "description",
            "sku",
            "price",
            "status",
            "images",
            "variants",
            "attribute_values",
            "created_at",
            "updated_at",
        ]


# --------------------------------------------------
# Product Write Serializer
# --------------------------------------------------

class ProductWriteSerializer(serializers.ModelSerializer):

    attribute_values = ProductAttributeValueSerializer(
        many=True,
        required=False
    )

    class Meta:
        model = Product
        fields = [
            "id",
            "category",
            "name",
            "slug",
            "description",
            "sku",
            "price",
            "status",
            "attribute_values",
        ]

    def validate_attribute_values(self, values):
        product = self.instance

        category = self.initial_data.get(
            "category",
            product.category_id if product else None
        )

        if category:
            allowed_attributes = set(
                CategoryAttribute.objects.filter(
                    category_id=category
                ).values_list("attribute_id", flat=True)
            )

            submitted_attributes = [
                item["attribute"].id for item in values
            ]

            if len(submitted_attributes) != len(set(submitted_attributes)):
                raise serializers.ValidationError(
                    "Duplicate attributes are not allowed."
                )

            for attribute_id in submitted_attributes:
                if attribute_id not in allowed_attributes:
                    raise serializers.ValidationError(
                        "An attribute does not belong to this category."
                    )

        return values

    @transaction.atomic
    def create(self, validated_data):
        attributes = validated_data.pop("attribute_values", [])

        product = Product.objects.create(**validated_data)

        for item in attributes:
            ProductAttributeValue.objects.create(
                product=product,
                **item
            )

        return product

    @transaction.atomic
    def update(self, instance, validated_data):
        attributes = validated_data.pop("attribute_values", None)

        for key, value in validated_data.items():
            setattr(instance, key, value)

        instance.save()

        if attributes is not None:
            instance.attribute_values.all().delete()

            for item in attributes:
                ProductAttributeValue.objects.create(
                    product=instance,
                    **item
                )

        return instance


class AttributeSerializer(serializers.ModelSerializer):
    class Meta:
        model = Attribute
        fields = "__all__"


class CategoryAttributeSerializer(serializers.ModelSerializer):
    class Meta:
        model = CategoryAttribute
        fields = "__all__"
        read_only_fields = ["category"]

    def validate(self, attrs):
        attribute = attrs.get(
            "attribute",
            self.instance.attribute if self.instance else None
        )

        if self.instance:
            category_id = self.instance.category_id
        else:
            category_id = self.context["view"].kwargs.get("category_id")

        if CategoryAttribute.objects.filter(
            category_id=category_id,
            attribute=attribute
        ).exclude(
            pk=self.instance.pk if self.instance else None
        ).exists():
            raise serializers.ValidationError(
                "This attribute is already assigned to this category."
            )

        return attrs
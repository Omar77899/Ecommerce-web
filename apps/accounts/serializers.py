from django.contrib.auth import authenticate
from django.contrib.auth.password_validation import validate_password
from rest_framework import serializers
from .models import User,Address

class RegisterSerializer(serializers.ModelSerializer):
    password=serializers.CharField(write_only=True,validators=[validate_password])
    class Meta: model=User; fields=("email","first_name","last_name","password")
    def create(self,data): return User.objects.create_user(**data)

class LoginSerializer(serializers.Serializer):
    email=serializers.EmailField(); password=serializers.CharField(write_only=True)
    def validate(self,attrs):
        user=authenticate(request=self.context.get("request"),email=attrs["email"],password=attrs["password"])
        if not user: raise serializers.ValidationError("Invalid email or password.")
        if not user.is_active: raise serializers.ValidationError("Account is inactive.")
        if not user.is_verified: raise serializers.ValidationError("Please verify your email first.")
        attrs["user"]=user; return attrs
        
class OTPSerializer(serializers.Serializer): email=serializers.EmailField(); code=serializers.RegexField(regex=r"^\d{6}$")
class EmailSerializer(serializers.Serializer): email=serializers.EmailField()
class ResetPasswordSerializer(serializers.Serializer):
    email=serializers.EmailField(); code=serializers.RegexField(regex=r"^\d{6}$"); new_password=serializers.CharField(write_only=True,validators=[validate_password])
class ChangePasswordSerializer(serializers.Serializer): old_password=serializers.CharField(write_only=True); new_password=serializers.CharField(write_only=True,validators=[validate_password])
class ProfileSerializer(serializers.ModelSerializer):
    class Meta: model=User; fields=("email","first_name","last_name"); read_only_fields=("email",)
class AddressSerializer(serializers.ModelSerializer):
    class Meta: model=Address; fields=("id","label","full_name","phone","address_line","city","postal_code","is_default"); read_only_fields=("id",)

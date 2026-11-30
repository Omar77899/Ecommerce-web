from rest_framework import generics, permissions
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import RefreshToken
from .models import User, EmailOTP, Address
from .serializers import (
    RegisterSerializer,
    LoginSerializer,
    OTPSerializer,
    EmailSerializer,
    ResetPasswordSerializer,
    ChangePasswordSerializer,
    ProfileSerializer,
    AddressSerializer,
)
from .services import create_and_send_otp


class RegisterView(generics.CreateAPIView):
    serializer_class = RegisterSerializer
    permission_classes = [permissions.AllowAny]

    def perform_create(self, s):
        create_and_send_otp(s.save(), "verify")


class VerifyAccountView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        s = OTPSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        user = User.objects.filter(email=s.validated_data["email"]).first()
        otp = (
            EmailOTP.objects.filter(user=user, purpose="verify")
            .order_by("-created_at")
            .first()
            if user
            else None
        )
        if (
            not otp
            or otp.is_expired()
            or otp.attempts >= 5
            or otp.code != s.validated_data["code"]
        ):
            if otp and not otp.is_expired():
                otp.attempts += 1
                otp.save(update_fields=["attempts"])
            return Response({"detail": "Invalid or expired code."}, status=400)
        user.is_verified = True
        user.save(update_fields=["is_verified"])
        otp.delete()
        return Response({"detail": "Account verified."})


class ResendVerificationView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        s = EmailSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        user = User.objects.filter(
            email=s.validated_data["email"], is_verified=False
        ).first()
        if user:
            create_and_send_otp(user, "verify")
        return Response({"detail": "If an unverified account exists, a code was sent."})


class LoginView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        s = LoginSerializer(data=request.data, context={"request": request})
        s.is_valid(raise_exception=True)
        user = s.validated_data["user"]
        token = RefreshToken.for_user(user)
        return Response(
            {
                "access": str(token.access_token),
                "refresh": str(token),
                "user": {
                    "email": user.email,
                    "first_name": user.first_name,
                    "last_name": user.last_name,
                    "role": user.role,
                },
            }
        )


class LogoutView(APIView):
    def post(self, request):
        try:
            RefreshToken(request.data.get("refresh")).blacklist()
        except Exception:
            return Response({"detail": "Invalid refresh token."}, status=400)
        return Response({"detail": "Logged out."})


class ForgotPasswordView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        s = EmailSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        user = User.objects.filter(
            email=s.validated_data["email"], is_active=True
        ).first()
        if user:
            create_and_send_otp(user, "reset")
        return Response({"detail": "If the account exists, a reset code was sent."})


class ResetPasswordView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        s = ResetPasswordSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        user = User.objects.filter(email=s.validated_data["email"]).first()
        otp = (
            EmailOTP.objects.filter(user=user, purpose="reset")
            .order_by("-created_at")
            .first()
            if user
            else None
        )
        if (
            not otp
            or otp.is_expired()
            or otp.attempts >= 5
            or otp.code != s.validated_data["code"]
        ):
            if otp and not otp.is_expired():
                otp.attempts += 1
                otp.save(update_fields=["attempts"])
            return Response({"detail": "Invalid or expired code."}, status=400)
        user.set_password(s.validated_data["new_password"])
        user.save(update_fields=["password"])
        otp.delete()
        return Response({"detail": "Password reset successfully."})


class ChangePasswordView(APIView):
    def post(self, request):
        s = ChangePasswordSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        if not request.user.check_password(s.validated_data["old_password"]):
            return Response({"detail": "Old password is incorrect."}, status=400)
        request.user.set_password(s.validated_data["new_password"])
        request.user.save(update_fields=["password"])
        return Response({"detail": "Password changed successfully."})


class ProfileView(generics.RetrieveUpdateAPIView):
    serializer_class = ProfileSerializer

    def get_object(self):
        return self.request.user


class AddressListCreateView(generics.ListCreateAPIView):
    serializer_class = AddressSerializer

    def get_queryset(self):
        return Address.objects.filter(user=self.request.user)

    def perform_create(self, s):
        if s.validated_data.get("is_default"):
            Address.objects.filter(user=self.request.user, is_default=True).update(
                is_default=False
            )
        s.save(user=self.request.user)


class AddressDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = AddressSerializer

    def get_queryset(self):
        return Address.objects.filter(user=self.request.user)

    def perform_update(self, s):
        if s.validated_data.get("is_default"):
            Address.objects.filter(user=self.request.user, is_default=True).update(
                is_default=False
            )
        s.save()

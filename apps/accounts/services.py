import secrets
from django.core.mail import send_mail
from django.conf import settings
from .models import EmailOTP
def create_and_send_otp(user,purpose):
    code=f"{secrets.randbelow(1000000):06d}" #randbelow(1000000) মানে হলো এটি 0 থেকে শুরু করে 999,999 এর মধ্যে যেকোনো একটি সংখ্যা লটারি করার মতো র্যান্ডমলি বেছে নেবে।
    EmailOTP.objects.filter(user=user,purpose=purpose).delete()
    EmailOTP.objects.create(user=user,code=code,purpose=purpose,expires_at=EmailOTP.expiry())
    send_mail("Your verification code",f"Your code is {code}. It expires in 10 minutes.",getattr(settings,"DEFAULT_FROM_EMAIL",None),[user.email],fail_silently=False)

from functools import wraps
from urllib.parse import quote

from django.http import JsonResponse
from django.shortcuts import redirect

from .models import User


class AnonymousUser:
    id = None
    email = ""
    first_name = ""
    last_name = ""
    full_name = ""
    is_authenticated = False
    is_staff = False
    is_active = False

    def __str__(self):
        return "AnonymousUser"


class SimpleAuthMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        uid = request.session.get("user_id")
        if uid:
            user = User.objects.filter(pk=uid, is_active=True).first()
            request.user = user if user is not None else AnonymousUser()
        else:
            request.user = AnonymousUser()
        return self.get_response(request)


def user_context(request):
    return {"user": getattr(request, "user", AnonymousUser())}


def login_user(request, user: User) -> None:
    request.session["user_id"] = user.id
    request.user = user


def logout_user(request) -> None:
    request.session.flush()
    request.user = AnonymousUser()


def authenticate_user(email: str, password: str) -> User | None:
    norm_email = (email or "").strip().lower()
    if not norm_email or not password:
        return None
    user = User.objects.filter(email=norm_email, is_active=True).first()
    if user and user.check_password(password):
        return user
    return None


def require_login(view_func):
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not getattr(request, "user", None) or not request.user.is_authenticated:
            next_path = quote(request.get_full_path())
            return redirect(f"/login/?next={next_path}")
        return view_func(request, *args, **kwargs)

    return _wrapped


def require_staff_page(view_func):
    @require_login
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_staff:
            return redirect("index")
        return view_func(request, *args, **kwargs)

    return _wrapped


def require_api_login(view_func):
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not getattr(request, "user", None) or not request.user.is_authenticated:
            return JsonResponse(
                {"updated": False, "auth_required": True, "error": "Connexion requise"},
                status=401,
            )
        return view_func(request, *args, **kwargs)

    return _wrapped


def require_admin_api(view_func):
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not getattr(request, "user", None) or not request.user.is_authenticated:
            return JsonResponse({"error": "Connexion requise"}, status=401)
        if not request.user.is_staff:
            return JsonResponse({"error": "Accès réservé aux administrateurs"}, status=403)
        return view_func(request, *args, **kwargs)

    return _wrapped

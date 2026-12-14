from contextlib import contextmanager
import json
import sqlite3
import uuid
from pathlib import Path

from django.conf import settings
from django.db import IntegrityError
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_POST

from .auth import (
    authenticate_user,
    login_user,
    logout_user,
    require_admin_api,
    require_api_login,
    require_login,
    require_staff_page,
)
from .forms import LoginForm, SignupForm
from .ml_recommender import (
    discover_events,
    get_saved_events,
    invalidate_model_cache,
    recommend_events,
)
from .models import Event, Interaction, Theme, User, ensure_default_themes


def _parse_int(raw, default: int, lo: int, hi: int | None = None) -> int:
    try:
        val = max(lo, int(default if raw is None else raw))
    except (TypeError, ValueError):
        return default
    return min(hi, val) if hi is not None else val


def _parse_event_filters(request) -> dict:
    raw_tags: list[str] = []
    for key in ("tags", "tag"):
        val = request.GET.get(key, "")
        if val:
            raw_tags.extend(val.split(","))
    seen: set[str] = set()
    tags: list[str] = []
    for item in raw_tags:
        cleaned = item.strip()
        low = cleaned.lower()
        if cleaned and low not in seen:
            seen.add(low)
            tags.append(cleaned)

    return {
        "q": request.GET.get("q"),
        "tags": tags,
        "date_preset": (request.GET.get("date_preset") or "").strip().lower() or None,
        "date_from": (request.GET.get("date_from") or "").strip() or None,
        "date_to": (request.GET.get("date_to") or "").strip() or None,
        "time_slot": (request.GET.get("time_slot") or "").strip().lower() or None,
    }


def _parse_json_body(request) -> tuple[dict | None, JsonResponse | None]:
    try:
        return json.loads(request.body.decode("utf-8") or "{}"), None
    except json.JSONDecodeError:
        return None, JsonResponse({"error": "JSON invalide"}, status=400)


def _normalize_event_tags(raw_tags) -> str:
    if isinstance(raw_tags, list):
        parts = [str(t).strip() for t in raw_tags if str(t).strip()]
    else:
        parts = [t.strip() for t in str(raw_tags or "").split(",") if t.strip()]
    canonical = {name.lower(): name for name in Theme.objects.values_list("name", flat=True)}
    seen: set[str] = set()
    cleaned: list[str] = []
    for p in parts:
        key = p.lower()
        if key not in seen:
            seen.add(key)
            cleaned.append(canonical.get(key, p))
    return ",".join(cleaned or ["Technologie"])


def _recompute_event_attendees(event_ids: list[int] | set[int]) -> dict[int, int]:
    counts: dict[int, int] = {}
    for ev in Event.objects.filter(pk__in=event_ids):
        real_count = (
            Interaction.objects.filter(event=ev, action=Interaction.ACTION_REGISTER)
            .values("user_id")
            .distinct()
            .count()
        )
        if ev.attendee_count != real_count:
            ev.attendee_count = real_count
            ev.save(update_fields=["attendee_count"])
        counts[ev.id] = real_count
    return counts


def _extract_event_fields(data: dict, default_time: str = "") -> tuple[dict | None, JsonResponse | None]:
    name = str(data.get("name", "")).strip()
    if not name:
        return None, JsonResponse({"error": "Le titre de l'événement est requis."}, status=400)
    return {
        "name": name[:300],
        "organisateur": str(data.get("organisateur", "") or "Communauté Tech").strip()[:200],
        "date": str(data.get("date", "") or "").strip()[:50],
        "time": str(data.get("time", "") or default_time).strip()[:30],
        "link": str(data.get("link", "") or "").strip()[:500],
        "description": str(data.get("description", "") or "").strip()[:2000],
        "image_url": str(data.get("image_url", "") or "").strip()[:500],
        "tags": _normalize_event_tags(data.get("tags", ""))[:300],
    }, None


def _validate_user_payload(
    data: dict, request_user, target: User | None = None
) -> tuple[dict | None, JsonResponse | None]:
    first_name = str(data.get("first_name", "")).strip()
    last_name = str(data.get("last_name", "")).strip()
    email = str(data.get("email", "")).strip().lower()
    password = str(data.get("password", ""))
    is_staff = bool(data.get("is_staff", target.is_staff if target else False))
    is_active = bool(data.get("is_active", target.is_active if target else True))

    if not first_name:
        return None, JsonResponse({"error": "Le prénom est requis."}, status=400)
    if not last_name:
        return None, JsonResponse({"error": "Le nom est requis."}, status=400)
    if not email or "@" not in email:
        return None, JsonResponse({"error": "Adresse email invalide."}, status=400)

    dup_qs = User.objects.filter(email__iexact=email)
    if target is not None:
        dup_qs = dup_qs.exclude(pk=target.id)
    if dup_qs.exists():
        msg = (
            "Cet email est déjà utilisé par un autre compte."
            if target is not None
            else "Un utilisateur existe déjà avec cet email (même inactif)."
        )
        return None, JsonResponse({"error": msg}, status=400)

    if target is not None and target.id == request_user.id and (not is_staff or not is_active):
        return None, JsonResponse(
            {"error": "Vous ne pouvez pas retirer vos propres droits admin ou désactiver votre compte."},
            status=400,
        )
    if target is None and len(password) < 6:
        return None, JsonResponse(
            {"error": "Le mot de passe doit contenir au moins 6 caractères."}, status=400
        )
    if target is not None and password and len(password) < 6:
        return None, JsonResponse(
            {"error": "Le nouveau mot de passe doit contenir au moins 6 caractères."}, status=400
        )

    return {
        "first_name": first_name[:80],
        "last_name": last_name[:80],
        "email": email,
        "password": password,
        "is_staff": is_staff,
        "is_active": is_active,
    }, None


def _sync_theme_in_events(old_name: str, new_name: str | None = None) -> bool:
    old_lower = old_name.lower()
    changed = False
    for ev in Event.objects.all():
        tags = ev.tag_list()
        if any(t.lower() == old_lower for t in tags):
            if new_name is not None:
                updated = list(dict.fromkeys(new_name if t.lower() == old_lower else t for t in tags))
            else:
                updated = [t for t in tags if t.lower() != old_lower] or ["Technologie"]
            ev.tags = ",".join(updated)[:300]
            ev.save(update_fields=["tags"])
            changed = True
    if changed:
        invalidate_model_cache()
    return changed


@contextmanager
def _ro_sqlite():
    db_path = settings.DATABASES["default"]["NAME"]
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        yield con
    finally:
        con.close()


def _get_sqlite_tables(con: sqlite3.Connection) -> list[str]:
    rows = con.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name NOT LIKE 'sqlite_%' AND name != 'django_migrations' ORDER BY name"
    ).fetchall()
    return [r[0] for r in rows]


@require_login
def index_view(request):
    ensure_default_themes()
    themes = list(Theme.objects.all().order_by("name"))
    return render(request, "events/index.html", {"themes": themes})


@require_staff_page
def admin_dashboard_view(request):
    return render(request, "events/admin_dashboard.html")


@require_staff_page
def db_viewer_view(request):
    return render(request, "events/db_viewer.html")


def signup_view(request):
    if request.user.is_authenticated:
        return redirect("index")

    if request.method == "POST":
        form = SignupForm(request.POST)
        if form.is_valid():
            try:
                user = User.objects.create_user(
                    email=form.cleaned_data["email"],
                    first_name=form.cleaned_data["first_name"],
                    last_name=form.cleaned_data["last_name"],
                    password=form.cleaned_data["password"],
                )
            except IntegrityError:
                form.add_error("email", "Un compte existe déjà avec cet email.")
            else:
                login_user(request, user)
                return redirect("index")
    else:
        form = SignupForm()

    return render(request, "events/signup.html", {"form": form})


def login_view(request):
    if request.user.is_authenticated:
        return redirect("index")

    error = None
    next_url = request.POST.get("next") or request.GET.get("next") or ""
    if request.method == "POST":
        form = LoginForm(request.POST)
        if form.is_valid():
            user = authenticate_user(
                email=form.cleaned_data["email"].strip().lower(),
                password=form.cleaned_data["password"],
            )
            if user is not None:
                login_user(request, user)
                if next_url and url_has_allowed_host_and_scheme(
                    next_url, allowed_hosts={request.get_host()}
                ):
                    return redirect(next_url)
                return redirect("index")
            error = "Email ou mot de passe incorrect."
    else:
        form = LoginForm()

    return render(
        request,
        "events/login.html",
        {"form": form, "error": error, "next": next_url},
    )


def logout_view(request):
    logout_user(request)
    return redirect("login")


@require_GET
@require_api_login
def api_recommendations(request):
    top_k = _parse_int(request.GET.get("top_k"), 12, 1, 50)
    filters = _parse_event_filters(request)
    items = recommend_events(request.user, top_k=top_k, **filters)
    return JsonResponse({"user": request.user.email, "recommendations": items})


@require_GET
@require_api_login
def api_discover(request):
    top_k = _parse_int(request.GET.get("top_k"), 250, 1, 250)
    filters = _parse_event_filters(request)
    return JsonResponse(discover_events(top_k=top_k, user=request.user, **filters), safe=False)


@require_GET
@require_api_login
def api_saved_events(request):
    return JsonResponse(get_saved_events(request.user, **_parse_event_filters(request)))


@require_POST
@require_api_login
def api_feedback(request):
    data, err = _parse_json_body(request)
    if err:
        return err

    raw_event_id = str(data.get("event_id", "")).strip()
    action = str(data.get("action", Interaction.ACTION_REGISTER)).strip().lower()
    if action not in {Interaction.ACTION_CLICK, Interaction.ACTION_REGISTER, "unregister"}:
        action = Interaction.ACTION_REGISTER

    numeric_id = raw_event_id.lstrip("Ee0") if raw_event_id.upper().startswith("E") else raw_event_id
    if not numeric_id.isdigit():
        return JsonResponse({"updated": False, "error": "event_id invalide"}, status=400)

    event = Event.objects.filter(pk=int(numeric_id)).first()
    if not event:
        return JsonResponse({"updated": False, "error": "Événement introuvable"}, status=404)

    if action == "unregister":
        Interaction.objects.filter(
            user=request.user, event=event, action=Interaction.ACTION_REGISTER
        ).delete()
    elif action == Interaction.ACTION_REGISTER:
        if not Interaction.objects.filter(
            user=request.user, event=event, action=Interaction.ACTION_REGISTER
        ).exists():
            Interaction.objects.create(
                user=request.user, event=event, action=Interaction.ACTION_REGISTER
            )
    else:
        Interaction.objects.create(user=request.user, event=event, action=Interaction.ACTION_CLICK)

    is_saved = Interaction.objects.filter(
        user=request.user, event=event, action=Interaction.ACTION_REGISTER
    ).exists()
    real_count = _recompute_event_attendees([event.id])[event.id]
    total_saved = (
        Interaction.objects.filter(user=request.user, action=Interaction.ACTION_REGISTER)
        .values("event_id")
        .distinct()
        .count()
    )

    return JsonResponse(
        {
            "updated": True,
            "event_id": f"E{event.id:04d}",
            "action": action,
            "saved": is_saved,
            "attendee_count": real_count,
            "total_saved": total_saved,
        }
    )


@require_GET
@require_admin_api
def api_admin_overview(request):
    events_data = [ev.to_dict() for ev in Event.objects.all().order_by("id")]

    users_qs = User.objects.all().annotate(
        saved_count=Count(
            "interactions__event",
            filter=Q(interactions__action=Interaction.ACTION_REGISTER),
            distinct=True,
        ),
        interaction_count=Count("interactions", distinct=True),
    ).order_by("-date_joined")
    users_data = [
        {
            "id": u.id,
            "first_name": u.first_name,
            "last_name": u.last_name,
            "full_name": u.full_name,
            "email": u.email,
            "is_staff": u.is_staff,
            "is_active": u.is_active,
            "date_joined": u.date_joined.date().isoformat() if u.date_joined else "",
            "saved_count": u.saved_count,
            "interaction_count": u.interaction_count,
        }
        for u in users_qs
    ]

    interactions_data = [
        {
            "id": inter.id,
            "user_id": inter.user_id,
            "user_name": inter.user.full_name,
            "user_email": inter.user.email,
            "event_id": inter.event_id,
            "event_code": f"E{inter.event_id:04d}",
            "event_name": inter.event.name,
            "action": inter.action,
            "created_at": inter.created_at.strftime("%Y-%m-%d %H:%M"),
        }
        for inter in Interaction.objects.select_related("user", "event").order_by("-created_at")
    ]

    ensure_default_themes()
    theme_counts: dict[str, int] = {}
    for ev in events_data:
        for t in ev.get("extracted_tags", []):
            key = t.lower()
            theme_counts[key] = theme_counts.get(key, 0) + 1
    themes_data = [
        t.to_dict(event_count=theme_counts.get(t.name.lower(), 0))
        for t in Theme.objects.all().order_by("name")
    ]

    return JsonResponse(
        {
            "stats": {
                "total_events": len(events_data),
                "total_users": len(users_data),
                "total_interactions": len(interactions_data),
                "total_themes": len(themes_data),
            },
            "events": events_data,
            "users": users_data,
            "interactions": interactions_data,
            "themes": themes_data,
        }
    )


@require_POST
@require_admin_api
def api_admin_create_event(request):
    data, err = _parse_json_body(request)
    if err:
        return err
    fields, field_err = _extract_event_fields(data, default_time="18:00")
    if field_err:
        return field_err

    ev = Event.objects.create(**fields, attendee_count=0)
    invalidate_model_cache()
    return JsonResponse({"created": True, "event": ev.to_dict()}, status=201)


@require_POST
@require_admin_api
def api_admin_update_event(request, event_id: int):
    ev = Event.objects.filter(pk=event_id).first()
    if not ev:
        return JsonResponse({"error": "Événement introuvable."}, status=404)

    data, err = _parse_json_body(request)
    if err:
        return err
    fields, field_err = _extract_event_fields(data)
    if field_err:
        return field_err

    for attr, val in fields.items():
        setattr(ev, attr, val)
    ev.save()
    invalidate_model_cache()
    return JsonResponse({"updated": True, "event": ev.to_dict()})


@require_POST
@require_admin_api
def api_admin_upload_image(request):
    uploaded = request.FILES.get("image")
    if not uploaded:
        return JsonResponse({"error": "Aucun fichier image fourni."}, status=400)
    if uploaded.size > 5 * 1024 * 1024:
        return JsonResponse({"error": "L'image ne doit pas dépasser 5 Mo."}, status=400)

    ext = Path(uploaded.name or "").suffix.lower()
    if ext not in {".jpg", ".jpeg", ".png", ".webp", ".gif"}:
        return JsonResponse(
            {"error": "Format non supporté (utilisez JPG, PNG, WEBP ou GIF)."}, status=400
        )

    dest_dir = Path(settings.MEDIA_ROOT) / "events"
    dest_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid.uuid4().hex}{ext}"
    with (dest_dir / filename).open("wb+") as f:
        for chunk in uploaded.chunks():
            f.write(chunk)

    return JsonResponse({"url": f"/media/events/{filename}"}, status=201)


@require_POST
@require_admin_api
def api_admin_delete_event(request, event_id: int):
    ev = Event.objects.filter(pk=event_id).first()
    if not ev:
        return JsonResponse({"error": "Événement introuvable."}, status=404)
    ev.delete()
    invalidate_model_cache()
    return JsonResponse({"deleted": True, "id": event_id})


@require_POST
@require_admin_api
def api_admin_create_user(request):
    data, err = _parse_json_body(request)
    if err:
        return err
    fields, field_err = _validate_user_payload(data, request.user)
    if field_err:
        return field_err

    try:
        u = User.objects.create_user(**fields)
    except IntegrityError:
        return JsonResponse(
            {"error": "Un utilisateur existe déjà avec cet email (même inactif)."}, status=400
        )

    return JsonResponse(
        {
            "created": True,
            "user": {
                "id": u.id,
                "first_name": u.first_name,
                "last_name": u.last_name,
                "full_name": u.full_name,
                "email": u.email,
                "is_staff": u.is_staff,
                "is_active": u.is_active,
            },
        },
        status=201,
    )


@require_POST
@require_admin_api
def api_admin_update_user(request, user_id: int):
    target = User.objects.filter(pk=user_id).first()
    if not target:
        return JsonResponse({"error": "Utilisateur introuvable."}, status=404)

    data, err = _parse_json_body(request)
    if err:
        return err
    fields, field_err = _validate_user_payload(data, request.user, target=target)
    if field_err:
        return field_err

    target.first_name = fields["first_name"]
    target.last_name = fields["last_name"]
    target.email = fields["email"]
    target.is_staff = fields["is_staff"]
    target.is_active = fields["is_active"]
    if fields["password"]:
        target.set_password(fields["password"])
    try:
        target.save()
    except IntegrityError:
        return JsonResponse({"error": "Cet email est déjà utilisé par un autre compte."}, status=400)
    return JsonResponse({"updated": True, "id": target.id})


@require_POST
@require_admin_api
def api_admin_delete_user(request, user_id: int):
    if user_id == request.user.id:
        return JsonResponse({"error": "Impossible de supprimer votre propre compte."}, status=400)
    target = User.objects.filter(pk=user_id).first()
    if not target:
        return JsonResponse({"error": "Utilisateur introuvable."}, status=404)

    affected_event_ids = list(
        Interaction.objects.filter(user=target, action=Interaction.ACTION_REGISTER)
        .values_list("event_id", flat=True)
        .distinct()
    )
    target.delete()
    if affected_event_ids:
        _recompute_event_attendees(affected_event_ids)
    return JsonResponse({"deleted": True, "id": user_id})


@require_POST
@require_admin_api
def api_admin_delete_interaction(request, interaction_id: int):
    inter = Interaction.objects.filter(pk=interaction_id).first()
    if not inter:
        return JsonResponse({"error": "Interaction introuvable."}, status=404)
    event_id = inter.event_id
    inter.delete()
    _recompute_event_attendees([event_id])
    return JsonResponse({"deleted": True, "id": interaction_id})


@require_POST
@require_admin_api
def api_admin_create_theme(request):
    data, err = _parse_json_body(request)
    if err:
        return err

    name = str(data.get("name", "")).strip()
    if not name:
        return JsonResponse({"error": "Le nom du thème est requis."}, status=400)
    if Theme.objects.filter(name__iexact=name).exists():
        return JsonResponse({"error": "Ce thème existe déjà."}, status=400)

    theme = Theme.objects.create(name=name[:80])
    return JsonResponse({"created": True, "theme": theme.to_dict(0)}, status=201)


@require_POST
@require_admin_api
def api_admin_update_theme(request, theme_id: int):
    theme = Theme.objects.filter(pk=theme_id).first()
    if not theme:
        return JsonResponse({"error": "Thème introuvable."}, status=404)

    data, err = _parse_json_body(request)
    if err:
        return err

    name = str(data.get("name", "")).strip()
    if not name:
        return JsonResponse({"error": "Le nom du thème est requis."}, status=400)
    if Theme.objects.filter(name__iexact=name).exclude(pk=theme.id).exists():
        return JsonResponse({"error": "Un autre thème porte déjà ce nom."}, status=400)

    old_name = theme.name
    theme.name = name[:80]
    theme.save(update_fields=["name"])
    if old_name != theme.name:
        _sync_theme_in_events(old_name, new_name=theme.name)

    return JsonResponse({"updated": True, "theme": theme.to_dict()})


@require_POST
@require_admin_api
def api_admin_delete_theme(request, theme_id: int):
    theme = Theme.objects.filter(pk=theme_id).first()
    if not theme:
        return JsonResponse({"error": "Thème introuvable."}, status=404)
    _sync_theme_in_events(theme.name, new_name=None)
    theme.delete()
    return JsonResponse({"deleted": True, "id": theme_id})


@require_GET
@require_admin_api
def api_admin_db_tables(request):
    with _ro_sqlite() as con:
        tables = [
            {"name": tname, "rows": con.execute(f'SELECT COUNT(*) FROM "{tname}"').fetchone()[0]}
            for tname in _get_sqlite_tables(con)
        ]
    return JsonResponse({"db_file": "db.sqlite3", "tables": tables})


@require_GET
@require_admin_api
def api_admin_db_table_rows(request, table_name: str):
    q = (request.GET.get("q") or "").strip().lower()
    limit = _parse_int(request.GET.get("limit"), 100, 1, 500)
    offset = _parse_int(request.GET.get("offset"), 0, 0)

    with _ro_sqlite() as con:
        if table_name not in set(_get_sqlite_tables(con)):
            return JsonResponse({"error": "Table introuvable"}, status=404)

        columns = [
            {"name": c[1], "type": c[2] or "TEXT"}
            for c in con.execute(f'PRAGMA table_info("{table_name}")').fetchall()
        ]
        total_rows = con.execute(f'SELECT COUNT(*) FROM "{table_name}"').fetchone()[0]

        if q:
            all_rows = con.execute(f'SELECT * FROM "{table_name}"').fetchall()
            filtered = [
                ["" if v is None else str(v) for v in row]
                for row in all_rows
                if any(q in ("" if v is None else str(v)).lower() for v in row)
            ]
            filtered_rows = len(filtered)
            page_rows = filtered[offset : offset + limit]
        else:
            filtered_rows = total_rows
            raw_rows = con.execute(
                f'SELECT * FROM "{table_name}" LIMIT ? OFFSET ?', (limit, offset)
            ).fetchall()
            page_rows = [["" if v is None else str(v) for v in row] for row in raw_rows]

    return JsonResponse(
        {
            "table": table_name,
            "columns": columns,
            "total_rows": total_rows,
            "filtered_rows": filtered_rows,
            "limit": limit,
            "offset": offset,
            "rows": page_rows,
        }
    )

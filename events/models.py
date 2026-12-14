from django.contrib.auth.hashers import check_password, make_password
from django.db import models

DEFAULT_THEMES = [
    "Machine Learning & IA",
    "Data Science",
    "Programmation",
    "Microservices",
    "DevOps",
    "Cybersécurité",
    "Agile",
    "Business & Produit",
    "Technologie",
]


def ensure_default_themes() -> None:
    if Theme.objects.count() == 0:
        for name in DEFAULT_THEMES:
            Theme.objects.get_or_create(name=name)


class UserManager(models.Manager):
    def create_user(
        self,
        email: str,
        first_name: str,
        last_name: str = "",
        password: str | None = None,
        **extra_fields,
    ):
        if not email:
            raise ValueError("L'adresse email est obligatoire.")
        norm_email = email.strip().lower()
        user = self.model(
            email=norm_email,
            first_name=first_name.strip(),
            last_name=last_name.strip(),
            password=make_password(password),
            **extra_fields,
        )
        user.save(using=self._db)
        return user

    def create_superuser(
        self,
        email: str,
        first_name: str,
        last_name: str = "",
        password: str | None = None,
        **extra_fields,
    ):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_active", True)
        return self.create_user(email, first_name, last_name, password, **extra_fields)


class User(models.Model):
    email = models.EmailField(unique=True)
    password = models.CharField(max_length=128)
    first_name = models.CharField(max_length=80)
    last_name = models.CharField(max_length=80, blank=True, default="")
    is_staff = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    date_joined = models.DateTimeField(auto_now_add=True)

    objects = UserManager()

    class Meta:
        db_table = "users"

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()

    @property
    def is_authenticated(self) -> bool:
        return True

    def set_password(self, raw_password: str) -> None:
        self.password = make_password(raw_password)

    def check_password(self, raw_password: str) -> bool:
        return check_password(raw_password, self.password)

    def __str__(self):
        return f"{self.full_name} ({self.email})"


class Event(models.Model):
    name = models.CharField(max_length=300)
    organisateur = models.CharField(max_length=200, blank=True, default="")
    date = models.CharField(max_length=50, blank=True, default="")
    time = models.CharField(max_length=30, blank=True, default="")
    link = models.URLField(max_length=500, blank=True, default="")
    description = models.TextField(blank=True, default="")
    image_url = models.CharField(max_length=500, blank=True, default="")
    attendee_count = models.PositiveIntegerField(default=0)
    tags = models.CharField(max_length=300, blank=True, default="")

    class Meta:
        db_table = "events"

    def tag_list(self) -> list[str]:
        return [t.strip() for t in self.tags.split(",") if t.strip()]

    def doc_text(self) -> str:
        return f"{self.name} {self.organisateur} {self.description} {self.tags.replace(',', ' ')}".lower()

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "event_id": f"E{self.id:04d}",
            "name": self.name,
            "organisateur": self.organisateur,
            "date": self.date,
            "time": self.time,
            "links": self.link,
            "description": self.description,
            "image_url": self.image_url,
            "attendee_count": self.attendee_count,
            "tags": self.tags,
            "extracted_tags": self.tag_list(),
            "doc_text": self.doc_text(),
        }

    def __str__(self):
        return f"E{self.id:04d} - {self.name}"


class Interaction(models.Model):
    ACTION_CLICK = "click"
    ACTION_REGISTER = "register"
    ACTION_CHOICES = [
        (ACTION_CLICK, "Click"),
        (ACTION_REGISTER, "Register"),
    ]

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="interactions",
    )
    event = models.ForeignKey(
        Event,
        on_delete=models.CASCADE,
        related_name="interactions",
    )
    action = models.CharField(
        max_length=20,
        choices=ACTION_CHOICES,
        default=ACTION_REGISTER,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "interactions"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.user.email} -> {self.event.name} ({self.action})"


class Theme(models.Model):
    name = models.CharField(max_length=80, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "themes"
        ordering = ["name"]

    def to_dict(self, event_count: int = 0) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "event_count": event_count,
        }

    def __str__(self):
        return self.name

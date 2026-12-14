import warnings

import joblib
from django.core.management import call_command
from django.core.management.base import BaseCommand
from sklearn.exceptions import InconsistentVersionWarning

from events.ml_trainer import ARTIFACT_PATH, train_and_save_model
from events.models import Event, Theme, User, ensure_default_themes


class Command(BaseCommand):
    help = "Idempotently initialize default themes, accounts, events, and the AI recommendation model."

    def add_arguments(self, parser):
        parser.add_argument(
            "--skip-ml",
            action="store_true",
            help="Initialize themes, default users, and events without checking or training the ML model.",
        )
        parser.add_argument(
            "--only-ml",
            action="store_true",
            help="Verify or train the ML recommendation model only.",
        )

    def _setup_data(self) -> None:
        ensure_default_themes()
        self.stdout.write(self.style.SUCCESS(f"Themes ready ({Theme.objects.count()} themes)."))

        user_count = User.objects.count()
        if user_count == 0:
            User.objects.create_superuser(
                email="admin@pulseevents.com",
                first_name="Admin",
                last_name="Pulse",
                password="admin1234",
            )
            User.objects.create_user(
                email="demo@pulseevents.com",
                first_name="Demo",
                last_name="User",
                password="demo1234",
            )
            self.stdout.write(
                self.style.SUCCESS(
                    "Created default accounts: admin@pulseevents.com / admin1234 and demo@pulseevents.com / demo1234."
                )
            )
        else:
            self.stdout.write(f"Users already configured ({user_count} users).")

        event_count = Event.objects.count()
        if event_count == 0:
            self.stdout.write("Importing sample events from data/sample.xlsx...")
            call_command("import_events", stdout=self.stdout, stderr=self.stderr)
        else:
            self.stdout.write(f"Events already loaded ({event_count} events).")

    def _setup_ml(self) -> None:
        event_ids = list(Event.objects.order_by("id").values_list("id", flat=True))
        if not event_ids:
            self.stdout.write(self.style.WARNING("No events found; skipping ML model training."))
            return

        if ARTIFACT_PATH.exists():
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("error", InconsistentVersionWarning)
                    loaded = joblib.load(ARTIFACT_PATH)
                if loaded.get("event_ids") == event_ids:
                    self.stdout.write(
                        self.style.SUCCESS(
                            f"ML recommendation model already up to date ({len(event_ids)} events)."
                        )
                    )
                    return
            except Exception:
                pass

        self.stdout.write("Training AI recommendation model (TF-IDF + SVD + KMeans)...")
        bundle = train_and_save_model()
        m = bundle["metrics"]
        self.stdout.write(
            self.style.SUCCESS(
                f"ML model ready on {m['n_events']} events | Precision@6={m['precision_at_6']:.2%} -> {ARTIFACT_PATH}"
            )
        )

    def handle(self, *args, **options):
        only_ml = options.get("only_ml", False)
        skip_ml = options.get("skip_ml", False)

        if not only_ml:
            self._setup_data()
        if not skip_ml:
            self._setup_ml()

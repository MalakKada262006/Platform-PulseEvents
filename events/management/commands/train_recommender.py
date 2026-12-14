from django.core.management.base import BaseCommand

from events.ml_trainer import ARTIFACT_PATH, train_and_save_model


class Command(BaseCommand):
    help = "Train and evaluate the Scikit-Learn hybrid event recommender model."

    def handle(self, *args, **options):
        bundle = train_and_save_model()
        m = bundle["metrics"]
        self.stdout.write(
            self.style.SUCCESS(
                f"Model trained on {m['n_events']} events | "
                f"vocab={m['vocab_size']} | svd_dims={m['svd_components']} "
                f"(var={m['svd_explained_variance']:.2%}) | "
                f"clusters={m['n_clusters']} | "
                f"Precision@6={m['precision_at_6']:.2%} ({m['evaluated_events']} eval events)\n"
                f"Saved artifact to: {ARTIFACT_PATH}"
            )
        )

import csv
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
from django.conf import settings
from scipy.sparse import hstack
from sklearn.cluster import KMeans
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS, TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
from sklearn.preprocessing import Normalizer, normalize

from .models import DEFAULT_THEMES, Event, Theme

ARTIFACT_PATH = Path(settings.BASE_DIR) / "ml_artifacts" / "recommender_model.joblib"

EVENT_BOILERPLATE_STOP_WORDS = {
    "online",
    "webinar",
    "meetup",
    "virtual",
    "workshop",
    "event",
    "session",
    "part",
    "free",
    "live",
    "series",
    "2020",
    "2026",
    "stay",
    "home",
    "intro",
    "introduction",
    "using",
    "new",
    "day",
    "week",
    "month",
    "join",
    "talk",
    "talks",
    "conference",
    "training",
    "edition",
    "group",
    "community",
    "learning",
}

CUSTOM_STOP_WORDS = sorted(set(ENGLISH_STOP_WORDS) | EVENT_BOILERPLATE_STOP_WORDS)

CANONICAL_TOPICS = DEFAULT_THEMES

COURSE_TAG_BRIDGE: dict[str, list[str]] = {
    "machine_learning": ["Machine Learning & IA"],
    "deep_learning": ["Machine Learning & IA"],
    "artificial_intelligence": ["Machine Learning & IA"],
    "data_science": ["Data Science"],
    "statistics": ["Data Science"],
    "calculus": ["Data Science"],
    "algebra": ["Data Science"],
    "mathematics": ["Data Science"],
    "programming": ["Programmation"],
    "algorithms": ["Programmation", "Machine Learning & IA"],
    "computer_science": ["Programmation", "Machine Learning & IA", "DevOps"],
    "systems": ["DevOps", "Microservices", "Cybersécurité"],
    "cloud": ["DevOps", "Microservices"],
    "security": ["Cybersécurité"],
    "web": ["Programmation", "Microservices"],
    "business": ["Business & Produit", "Agile"],
    "management": ["Business & Produit", "Agile"],
}


def _split_tags(text: str) -> list[str]:
    return [t.strip().lower() for t in text.split(",") if t.strip()]


def _learn_cross_topic_affinity(data_dir: Path) -> tuple[list[str], np.ndarray]:
    """Learn cross-topic co-occurrence affinity from courses.csv and interactions.csv."""
    topics = list(CANONICAL_TOPICS)
    lower_set = {t.lower() for t in topics}
    for name in Theme.objects.values_list("name", flat=True):
        if name.lower() not in lower_set:
            topics.append(name)
            lower_set.add(name.lower())

    n_topics = len(topics)
    topic_idx = {t.lower(): i for i, t in enumerate(topics)}
    affinity = np.eye(n_topics, dtype=np.float64)

    courses_path = data_dir / "courses.csv"
    interactions_path = data_dir / "interactions.csv"
    if not courses_path.exists() or not interactions_path.exists():
        return topics, affinity

    course_topics: dict[str, set[int]] = {}
    with courses_path.open("r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            cid = row["course_id"].strip()
            raw_tokens = [t.strip().lower().replace(" ", "_") for t in row.get("tags", "").split(",") if t.strip()]
            cat = row.get("category", "").strip().lower().replace(" ", "_")
            if cat:
                raw_tokens.append(cat)

            mapped: set[int] = set()
            for tok in raw_tokens:
                if tok in topic_idx:
                    mapped.add(topic_idx[tok])
                for target in COURSE_TAG_BRIDGE.get(tok, []):
                    t_low = target.lower()
                    if t_low in topic_idx:
                        mapped.add(topic_idx[t_low])
            if mapped:
                course_topics[cid] = mapped

    user_topic_weights: dict[str, np.ndarray] = {}
    action_w = {"complete": 2.0, "enroll": 1.5, "attempt_quiz": 1.0, "watch_video": 0.8, "click": 0.4}

    with interactions_path.open("r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            uid = row["user_id"].strip()
            cid = row["course_id"].strip()
            t_set = course_topics.get(cid)
            if not t_set:
                continue
            w = action_w.get(row.get("action", "").strip().lower(), 0.5)
            vec = user_topic_weights.get(uid)
            if vec is None:
                vec = np.zeros(n_topics, dtype=np.float64)
                user_topic_weights[uid] = vec
            for idx in t_set:
                vec[idx] += w

    if len(user_topic_weights) >= 2:
        mat = np.vstack(list(user_topic_weights.values()))
        # Topic x User cosine similarity
        topic_sim = cosine_similarity(mat.T)
        np.fill_diagonal(topic_sim, 1.0)
        affinity = np.clip(topic_sim, 0.0, 1.0)

    return topics, affinity


def _evaluate_leave_one_out(
    events: list[Event],
    X_combined,
    X_svd: np.ndarray,
    topic_list: list[str],
    topic_affinity: np.ndarray,
    top_k: int = 6,
) -> dict:
    """Leave-one-out Precision@6 on events sharing a non-generic theme tag."""
    topic_idx = {t.lower(): i for i, t in enumerate(topic_list)}
    event_specific_tags: list[set[str]] = []
    for ev in events:
        specific = {t.lower() for t in ev.tag_list() if t.lower() not in {"technologie", "technology"}}
        event_specific_tags.append(specific)

    tag_counts: dict[str, int] = {}
    for tags in event_specific_tags:
        for t in tags:
            tag_counts[t] = tag_counts.get(t, 0) + 1

    # Evaluate on events that have at least 6 peers sharing a specific theme tag
    eval_indices = [
        i
        for i, tags in enumerate(event_specific_tags)
        if any(tag_counts.get(t, 0) > top_k for t in tags)
    ]
    if not eval_indices:
        return {"precision_at_6": 0.0, "evaluated_events": 0}

    precisions: list[float] = []
    sim_comb_all = cosine_similarity(X_combined)
    sim_svd_all = X_svd @ X_svd.T

    # Precompute topic vectors for each event
    ev_topic_vecs = np.zeros((len(events), len(topic_list)), dtype=np.float64)
    for i, ev in enumerate(events):
        for t in ev.tag_list():
            t_low = t.lower()
            if t_low in topic_idx:
                ev_topic_vecs[i, topic_idx[t_low]] = 1.0

    for seed_idx in eval_indices:
        seed_tags = event_specific_tags[seed_idx]
        seed_topic_pref = ev_topic_vecs[seed_idx] @ topic_affinity
        topic_scores = ev_topic_vecs @ seed_topic_pref
        if topic_scores.max() > 0:
            topic_scores = topic_scores / topic_scores.max()

        scores = 0.50 * sim_comb_all[seed_idx] + 0.35 * sim_svd_all[seed_idx] + 0.15 * topic_scores
        scores[seed_idx] = -1.0
        top_recs = np.argsort(scores)[::-1][:top_k]
        hits = sum(1 for r_idx in top_recs if event_specific_tags[r_idx] & seed_tags)
        precisions.append(hits / top_k)

    return {
        "precision_at_6": round(float(np.mean(precisions)), 4),
        "evaluated_events": len(eval_indices),
    }


def train_and_save_model() -> dict:
    events = list(Event.objects.all().order_by("id"))
    if not events:
        raise ValueError("Aucun événement dans la base de données pour entraîner le modèle.")

    n_events = len(events)
    event_ids = [ev.id for ev in events]

    # 1. Text TF-IDF + Tag TF-IDF
    text_corpus = [f"{ev.name} {ev.organisateur}" for ev in events]
    text_vectorizer = TfidfVectorizer(
        ngram_range=(1, 2),
        sublinear_tf=True,
        max_features=1500,
        stop_words=CUSTOM_STOP_WORDS,
        token_pattern=r"(?u)\b[a-zA-Z][a-zA-Z0-9_+#]{1,}\b",
    )
    X_text = text_vectorizer.fit_transform(text_corpus)

    tag_corpus = [ev.tags for ev in events]
    tag_vectorizer = TfidfVectorizer(
        tokenizer=_split_tags,
        token_pattern=None,
        lowercase=True,
    )
    X_tags = tag_vectorizer.fit_transform(tag_corpus)

    X_combined = normalize(hstack([X_text, 1.8 * X_tags]).tocsr())

    # 2. Latent Semantic Analysis (TruncatedSVD)
    n_components = min(40, max(2, min(X_combined.shape) - 1))
    svd = TruncatedSVD(n_components=n_components, random_state=42)
    X_svd_raw = svd.fit_transform(X_combined)
    X_svd = Normalizer(copy=False).fit_transform(X_svd_raw)
    explained_variance = round(float(svd.explained_variance_ratio_.sum()), 4)

    # 3. KMeans Clustering for Cold-Start Diversity
    n_clusters = min(8, n_events)
    kmeans = KMeans(n_clusters=n_clusters, n_init=10, random_state=42)
    cluster_labels = kmeans.fit_predict(X_svd)

    # 4. Cross-topic affinity from courses.csv + interactions.csv
    data_dir = Path(settings.BASE_DIR) / "data"
    if not data_dir.exists():
        data_dir = Path(settings.BASE_DIR).parent / "data"
    topic_list, topic_affinity = _learn_cross_topic_affinity(data_dir)

    # 5. Offline leave-one-out evaluation
    eval_metrics = _evaluate_leave_one_out(
        events, X_combined, X_svd, topic_list, topic_affinity, top_k=6
    )
    metrics = {
        "n_events": n_events,
        "vocab_size": len(text_vectorizer.vocabulary_),
        "svd_components": n_components,
        "svd_explained_variance": explained_variance,
        "n_clusters": n_clusters,
        **eval_metrics,
    }

    bundle = {
        "event_ids": event_ids,
        "text_vectorizer": text_vectorizer,
        "tag_vectorizer": tag_vectorizer,
        "X_combined": X_combined,
        "X_svd": X_svd,
        "cluster_labels": cluster_labels,
        "topic_list": topic_list,
        "topic_affinity": topic_affinity,
        "metrics": metrics,
        "trained_at": datetime.now(timezone.utc).isoformat(),
    }

    ARTIFACT_PATH.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(bundle, ARTIFACT_PATH)
    return bundle

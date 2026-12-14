from dataclasses import dataclass
import datetime as dt
import re
import unicodedata
import warnings

import joblib
import numpy as np
from sklearn.exceptions import InconsistentVersionWarning
from sklearn.linear_model import Ridge
from sklearn.metrics.pairwise import cosine_similarity

from .ml_trainer import ARTIFACT_PATH, train_and_save_model
from .models import Event, Interaction

SEARCH_SYNONYMS: dict[str, tuple[str, ...]] = {
    "ia": ("ai", "machine_learning", "artificial intelligence", "deep learning", "nlp"),
    "ml": ("machine_learning", "machine learning", "ai"),
    "donnees": ("data", "data_science", "analytics"),
    "donnee": ("data", "data_science", "analytics"),
    "programmation": ("programming", "python", "java", "javascript", "developer", "coding", "software"),
    "developpement": ("development", "developer", "programming", "software"),
    "securite": ("security", "cybersecurity", "infosec", "ciso", "hacker"),
    "cybersecurite": ("cybersecurity", "security", "infosec", "ciso", "hacker"),
    "produit": ("product", "pm", "business", "startup"),
    "entreprise": ("business", "startup", "enterprise", "management"),
    "cloud": ("cloud", "aws", "azure", "gcp", "devops", "kubernetes", "docker"),
    "agilite": ("agile", "scrum", "kanban", "safe"),
}

_GENERIC_TAGS = {"technologie", "technology"}
_TIME_SLOTS = {
    "morning": lambda h: 5 <= h < 12,
    "afternoon": lambda h: 12 <= h < 18,
    "evening": lambda h: h >= 18 or h < 5,
}

_MODEL_CACHE: dict | None = None


def _normalize_text(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()


def _parse_iso_date(val: str | None) -> dt.date | None:
    if not val:
        return None
    try:
        return dt.date.fromisoformat(str(val).strip()[:10])
    except ValueError:
        return None


def _parse_hour(val: str | None) -> int | None:
    m = re.match(r"^\s*(\d{1,2}):\d{2}", str(val or ""))
    if not m:
        return None
    hour = int(m.group(1))
    return hour if 0 <= hour <= 23 else None


def _specific_tags(ev: Event) -> list[str]:
    return [t for t in ev.tag_list() if t.lower() not in _GENERIC_TAGS]


@dataclass(frozen=True)
class EventFilter:
    q_norm: str
    tokens: tuple[str, ...]
    tags_norm: tuple[str, ...]
    date_preset: str | None
    date_from: dt.date | None
    date_to: dt.date | None
    time_slot: str | None
    has_date_filter: bool
    today: dt.date

    @classmethod
    def from_params(
        cls,
        q: str | None = None,
        tags: list[str] | None = None,
        date_preset: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        time_slot: str | None = None,
    ) -> "EventFilter":
        q_norm = _normalize_text(q or "").strip()
        tokens = tuple(re.findall(r"[a-z0-9_+#]+", q_norm)) if q_norm else ()
        tags_norm = tuple(_normalize_text(t) for t in (tags or []) if _normalize_text(t))
        return cls(
            q_norm=q_norm,
            tokens=tokens,
            tags_norm=tags_norm,
            date_preset=date_preset,
            date_from=_parse_iso_date(date_from),
            date_to=_parse_iso_date(date_to),
            time_slot=time_slot,
            has_date_filter=bool(date_preset or date_from or date_to),
            today=dt.date.today(),
        )

    @property
    def has_query(self) -> bool:
        return bool(self.q_norm)

    def _matches_date(self, raw_date: str | None) -> bool:
        ev_date = _parse_iso_date(raw_date)
        if ev_date is None:
            return False
        if self.date_preset == "week" and not (self.today <= ev_date <= self.today + dt.timedelta(days=7)):
            return False
        if self.date_preset == "month" and (ev_date.year, ev_date.month) != (self.today.year, self.today.month):
            return False
        if self.date_preset == "next_month":
            next_ym = (self.today.year + 1, 1) if self.today.month == 12 else (self.today.year, self.today.month + 1)
            if (ev_date.year, ev_date.month) != next_ym:
                return False
        if self.date_from is not None and ev_date < self.date_from:
            return False
        if self.date_to is not None and ev_date > self.date_to:
            return False
        return True

    def _search_score(self, ev: Event) -> float:
        if not self.tokens:
            return 1.0
        name_norm = _normalize_text(ev.name)
        group_norm = _normalize_text(ev.organisateur)
        tags_raw = " ".join(ev.tag_list())
        tags_norm = _normalize_text(f"{tags_raw} {tags_raw.replace('_', ' ')}")

        total = 3.0 if self.q_norm in name_norm else 0.0
        for tok in self.tokens:
            tok_score = 0.0
            for cand in (tok, *SEARCH_SYNONYMS.get(tok, ())):
                s = (
                    (2.0 if cand in name_norm else 0.0)
                    + (1.5 if cand in tags_norm else 0.0)
                    + (1.0 if cand in group_norm else 0.0)
                )
                if s > tok_score:
                    tok_score = s
            if tok_score == 0.0:
                return 0.0
            total += tok_score
        return total

    def match_score(self, ev: Event) -> float | None:
        if self.tags_norm:
            ev_tags = {_normalize_text(t) for t in ev.tag_list()}
            if any(t not in ev_tags for t in self.tags_norm):
                return None
        if self.has_date_filter and not self._matches_date(ev.date):
            return None
        if self.time_slot:
            hour = _parse_hour(ev.time)
            check = _TIME_SLOTS.get(self.time_slot)
            if hour is None or (check is not None and not check(hour)):
                return None
        if not self.q_norm:
            return 0.0
        score = self._search_score(ev)
        return score if score > 0.0 else None


def _minmax_norm(arr: np.ndarray) -> np.ndarray:
    if arr.size == 0:
        return arr
    lo, hi = float(arr.min()), float(arr.max())
    return np.zeros_like(arr, dtype=np.float64) if hi - lo < 1e-9 else (arr - lo) / (hi - lo)


def _short_title(title: str, max_len: int = 44) -> str:
    title = title.strip()
    return title if len(title) <= max_len else title[: max_len - 1].rstrip() + "…"


def _get_trained_bundle(current_event_ids: list[int]) -> dict:
    global _MODEL_CACHE
    if _MODEL_CACHE is not None and _MODEL_CACHE.get("event_ids") == current_event_ids:
        return _MODEL_CACHE

    if ARTIFACT_PATH.exists():
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", InconsistentVersionWarning)
                loaded = joblib.load(ARTIFACT_PATH)
            if loaded.get("event_ids") == current_event_ids:
                _MODEL_CACHE = loaded
                return _MODEL_CACHE
        except Exception:
            pass

    _MODEL_CACHE = train_and_save_model()
    return _MODEL_CACHE


def invalidate_model_cache() -> None:
    global _MODEL_CACHE
    _MODEL_CACHE = None
    if ARTIFACT_PATH.exists():
        try:
            ARTIFACT_PATH.unlink()
        except OSError:
            pass


def _score_personalized(
    all_events: list[Event],
    candidate_indices: list[int],
    raw_q_scores: dict[int, float],
    has_query: bool,
    max_q_score: float,
    bundle: dict,
    ev_topic_mat: np.ndarray,
    collab_scores: np.ndarray,
    pop_scores: np.ndarray,
    event_weights: dict[int, float],
    top_k: int,
) -> list[tuple[float, int, str]]:
    n_events = len(all_events)
    X_combined = bundle["X_combined"]
    X_svd = bundle["X_svd"]
    topic_affinity = bundle["topic_affinity"]

    y = np.zeros(n_events, dtype=np.float64)
    sample_weight = np.full(n_events, 0.25, dtype=np.float64)
    for e_idx, w in event_weights.items():
        y[e_idx] = 1.0 if w >= 3.0 else 0.55
        sample_weight[e_idx] = w

    ridge_model = Ridge(alpha=1.5).fit(X_svd, y, sample_weight=sample_weight)
    ridge_scores = _minmax_norm(ridge_model.predict(X_svd))

    pos_indices = list(event_weights.keys())
    pos_weights = np.array([event_weights[i] for i in pos_indices], dtype=np.float64)
    pos_weights_norm = pos_weights / pos_weights.sum()

    sim_comb_to_pos = cosine_similarity(X_combined, X_combined[pos_indices])
    sim_svd_to_pos = X_svd @ X_svd[pos_indices].T
    direct_semantic = _minmax_norm(
        0.65 * (sim_comb_to_pos @ pos_weights_norm) + 0.35 * (sim_svd_to_pos @ pos_weights_norm)
    )

    user_topic_vec = np.zeros(ev_topic_mat.shape[1], dtype=np.float64)
    for e_idx, w in event_weights.items():
        user_topic_vec += w * ev_topic_mat[e_idx]
    topic_scores = (
        _minmax_norm(ev_topic_mat @ (user_topic_vec @ topic_affinity))
        if user_topic_vec.sum() > 0
        else np.zeros(n_events, dtype=np.float64)
    )

    user_specific_tags = {t.lower() for idx in pos_indices for t in _specific_tags(all_events[idx])}
    scored: list[tuple[float, int, str]] = []
    for i in candidate_indices:
        ev = all_events[i]
        q_boost = 0.25 * (raw_q_scores[i] / max_q_score) if has_query else 0.0
        score = round(
            float(
                0.40 * direct_semantic[i]
                + 0.30 * ridge_scores[i]
                + 0.15 * topic_scores[i]
                + 0.10 * collab_scores[i]
                + 0.05 * pop_scores[i]
                + q_boost
            ),
            3,
        )

        best_pos_k = int(np.argmax(sim_comb_to_pos[i]))
        ref_ev = all_events[pos_indices[best_pos_k]]
        best_sim = float(sim_comb_to_pos[i, best_pos_k])
        ev_tags = _specific_tags(ev)
        shared_tags = [t for t in ev_tags if t.lower() in user_specific_tags]

        if shared_tags:
            reason = f"Parce que vous aimez {', '.join(shared_tags[:2])} · proche de « {_short_title(ref_ev.name)} »"
        elif best_sim >= 0.15:
            reason = f"Proche de « {_short_title(ref_ev.name)} »"
        elif ev_tags and topic_scores[i] > 0.2:
            reason = f"Complémentaire à vos thèmes ({', '.join(ev_tags[:2])})"
        else:
            reason = f"Suggéré pour vous · par {ev.organisateur}"
        scored.append((score, i, reason))

    scored.sort(key=lambda item: item[0], reverse=True)
    return scored[:top_k]


def _score_cold_start(
    all_events: list[Event],
    candidate_indices: list[int],
    raw_q_scores: dict[int, float],
    has_query: bool,
    max_q_score: float,
    cluster_labels: np.ndarray,
    global_collab_norm: np.ndarray,
    pop_scores: np.ndarray,
    top_k: int,
) -> list[tuple[float, int, str]]:
    by_cluster: dict[int, list[tuple[float, int]]] = {}
    for i in candidate_indices:
        richness = len(_specific_tags(all_events[i]))
        q_boost = 0.25 * (raw_q_scores[i] / max_q_score) if has_query else 0.0
        base_score = 0.50 * pop_scores[i] + 0.30 * global_collab_norm[i] + 0.20 * min(1.0, richness / 2.0) + q_boost
        by_cluster.setdefault(int(cluster_labels[i]), []).append((base_score, i))

    for items in by_cluster.values():
        items.sort(key=lambda x: x[0], reverse=True)

    chosen: list[tuple[float, int, str]] = []
    cluster_ids = sorted(by_cluster)
    pos = 0
    while len(chosen) < top_k and any(pos < len(by_cluster[cid]) for cid in cluster_ids):
        for cid in cluster_ids:
            if pos < len(by_cluster[cid]):
                sc, idx = by_cluster[cid][pos]
                ev_tags = _specific_tags(all_events[idx])
                topic_hint = f" · {ev_tags[0]}" if ev_tags else ""
                reason = f"Découverte{topic_hint} · cliquez sur « Ça m'intéresse » pour affiner vos suggestions"
                chosen.append((round(float(sc), 3), idx, reason))
                if len(chosen) >= top_k:
                    break
        pos += 1
    return chosen


def recommend_events(
    user,
    top_k: int = 12,
    q: str | None = None,
    tags: list[str] | None = None,
    date_preset: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    time_slot: str | None = None,
) -> list[dict]:
    all_events = list(Event.objects.all().order_by("id"))
    if not all_events:
        return []

    n_events = len(all_events)
    event_ids = [ev.id for ev in all_events]
    event_idx_by_id = {eid: i for i, eid in enumerate(event_ids)}
    bundle = _get_trained_bundle(event_ids)
    topic_list = bundle["topic_list"]
    topic_idx = {t.lower(): i for i, t in enumerate(topic_list)}

    ev_topic_mat = np.zeros((n_events, len(topic_list)), dtype=np.float64)
    for i, ev in enumerate(all_events):
        for t in ev.tag_list():
            idx = topic_idx.get(t.lower())
            if idx is not None:
                ev_topic_mat[i, idx] = 1.0

    attendees = np.array([ev.attendee_count for ev in all_events], dtype=np.float64)
    max_log_att = float(np.log1p(attendees).max()) if attendees.size else 1.0
    pop_scores = np.log1p(attendees) / max_log_att if max_log_att > 0 else np.zeros(n_events)

    all_interactions = list(Interaction.objects.values_list("user_id", "event_id", "action"))
    user_ids = sorted({uid for uid, _, _ in all_interactions})
    user_idx_by_id = {uid: i for i, uid in enumerate(user_ids)}

    global_collab = np.zeros(n_events, dtype=np.float64)
    R = np.zeros((len(user_ids), n_events), dtype=np.float64)
    for uid, eid, action in all_interactions:
        e_idx = event_idx_by_id.get(eid)
        if e_idx is None:
            continue
        w = 1.5 if action == Interaction.ACTION_REGISTER else 0.5
        R[user_idx_by_id[uid], e_idx] += w
        global_collab[e_idx] += w
    global_collab_norm = _minmax_norm(global_collab)

    is_auth = getattr(user, "is_authenticated", False)
    user_interactions = (
        list(Interaction.objects.filter(user=user).values_list("event_id", "action"))
        if is_auth
        else []
    )
    registered_event_ids = {eid for eid, act in user_interactions if act == Interaction.ACTION_REGISTER}

    collab_scores = global_collab_norm.copy()
    if is_auth and user.id in user_idx_by_id and len(user_ids) > 1:
        u_row = user_idx_by_id[user.id]
        sims = cosine_similarity(R[u_row : u_row + 1], R).ravel()
        sims[u_row] = 0.0
        if float(sims.max()) > 0:
            collab_scores = _minmax_norm(sims @ R)

    flt = EventFilter.from_params(
        q=q, tags=tags, date_preset=date_preset, date_from=date_from, date_to=date_to, time_slot=time_slot
    )
    candidate_indices: list[int] = []
    raw_q_scores: dict[int, float] = {}
    for i, ev in enumerate(all_events):
        if ev.id in registered_event_ids:
            continue
        q_score = flt.match_score(ev)
        if q_score is not None:
            candidate_indices.append(i)
            raw_q_scores[i] = q_score
    if not candidate_indices:
        return []

    max_q_score = max(raw_q_scores.values(), default=1.0) or 1.0
    event_weights: dict[int, float] = {}
    if is_auth:
        for eid, action in user_interactions:
            e_idx = event_idx_by_id.get(eid)
            if e_idx is not None:
                w = 3.0 if action == Interaction.ACTION_REGISTER else 1.0
                event_weights[e_idx] = max(event_weights.get(e_idx, 0.0), w)

    if is_auth and event_weights:
        chosen = _score_personalized(
            all_events,
            candidate_indices,
            raw_q_scores,
            flt.has_query,
            max_q_score,
            bundle,
            ev_topic_mat,
            collab_scores,
            pop_scores,
            event_weights,
            top_k,
        )
    else:
        chosen = _score_cold_start(
            all_events,
            candidate_indices,
            raw_q_scores,
            flt.has_query,
            max_q_score,
            bundle["cluster_labels"],
            global_collab_norm,
            pop_scores,
            top_k,
        )

    return [
        {**all_events[i].to_dict(), "score": score, "reason": reason, "is_interested": False}
        for score, i, reason in chosen
    ]


def discover_events(
    top_k: int = 250,
    q: str | None = None,
    tags: list[str] | None = None,
    user=None,
    date_preset: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    time_slot: str | None = None,
) -> list[dict]:
    events = Event.objects.all().order_by("-attendee_count", "date", "id")
    is_auth = getattr(user, "is_authenticated", False)
    registered_ids = (
        set(
            Interaction.objects.filter(
                user=user, action=Interaction.ACTION_REGISTER
            ).values_list("event_id", flat=True)
        )
        if is_auth
        else set()
    )

    flt = EventFilter.from_params(
        q=q, tags=tags, date_preset=date_preset, date_from=date_from, date_to=date_to, time_slot=time_slot
    )
    matched: list[tuple[float, int, str, int, Event]] = []
    for ev in events:
        s_score = flt.match_score(ev)
        if s_score is not None:
            matched.append((-s_score, -ev.attendee_count, ev.date, ev.id, ev))

    matched.sort(key=lambda item: item[:4])
    return [{**ev.to_dict(), "is_interested": ev.id in registered_ids} for _, _, _, _, ev in matched[:top_k]]


def get_saved_events(
    user,
    q: str | None = None,
    tags: list[str] | None = None,
    date_preset: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    time_slot: str | None = None,
) -> dict:
    interactions = (
        Interaction.objects.filter(user=user, action=Interaction.ACTION_REGISTER)
        .select_related("event")
        .order_by("-created_at")
    )
    seen_ids: set[int] = set()
    saved_events: list[Event] = []
    for inter in interactions:
        if inter.event_id not in seen_ids:
            seen_ids.add(inter.event_id)
            saved_events.append(inter.event)

    flt = EventFilter.from_params(
        q=q, tags=tags, date_preset=date_preset, date_from=date_from, date_to=date_to, time_slot=time_slot
    )
    filtered_items = [
        {**ev.to_dict(), "is_interested": True}
        for ev in saved_events
        if flt.match_score(ev) is not None
    ]
    return {"total_saved": len(saved_events), "events": filtered_items}

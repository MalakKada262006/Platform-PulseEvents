import datetime as dt
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from events.models import Event, Interaction

TAG_KEYWORDS: dict[str, tuple[str, ...]] = {
    "Machine Learning & IA": (
        "machine learning",
        "deep learning",
        "artificial intelligence",
        "neural",
        "nlp",
        "llm",
        "computer vision",
        "tensorflow",
        "pytorch",
        "reinforcement learning",
        "ai ",
        " ai",
    ),
    "Data Science": (
        "data science",
        "data scientist",
        "data scientists",
        "data analysis",
        "analytics",
        "big data",
        "power bi",
        "tableau",
        "sql",
        "statistics",
        "visualization",
        "pandas",
        "spark",
        "cassandra",
        "data ",
    ),
    "Programmation": (
        "programming",
        "python",
        "java",
        "javascript",
        "typescript",
        "c++",
        "c#",
        "golang",
        "rust",
        "coding",
        "software",
        "developer",
        "web development",
        "react",
        "angular",
        "node",
        "spring",
        "android",
        "ios",
        "kotlin",
    ),
    "Microservices": (
        "microservice",
        "microservices",
        "microprofile",
        "api",
        "rest",
        "graphql",
        "grpc",
        "distributed",
        "event-driven",
        "kafka",
    ),
    "DevOps": (
        "devops",
        "docker",
        "kubernetes",
        "k8s",
        "ci/cd",
        "cloud",
        "aws",
        "azure",
        "gcp",
        "terraform",
        "ansible",
        "linux",
        "sre",
        "openshift",
    ),
    "Cybersécurité": (
        "cybersecurity",
        "security",
        "infosec",
        "pentest",
        "zero trust",
        "owasp",
        "vulnerability",
        "encryption",
        "privacy",
        "ciso",
        "ethical hacker",
    ),
    "Agile": (
        "agile",
        "scrum",
        "kanban",
        "sprint",
        "retrospective",
        "lean",
        "safe",
    ),
    "Business & Produit": (
        "startup",
        "product manager",
        "product management",
        "pm ",
        "entrepreneur",
        "marketing",
        "leadership",
        "strategy",
        "finance",
        "founder",
        "career",
    ),
}

ACRONYMS = {"ibm", "ai", "sf", "aws", "nlp", "api", "iot", "uk", "nyc", "dc", "ml", "devops", "php", "ios"}


def _col_index(cell_ref: str) -> int:
    col = "".join(ch for ch in cell_ref if ch.isalpha())
    idx = 0
    for ch in col:
        idx = idx * 26 + (ord(ch.upper()) - ord("A") + 1)
    return idx - 1


def _groupname_from_link(link: str) -> str:
    m = re.search(r"meetup\.com/([^/]+)/events", str(link or ""), re.IGNORECASE)
    if not m:
        return "Communauté Tech"
    slug = m.group(1)
    # Split camelCase if slug has no hyphens (e.g. DataScienceforGood -> Data Science for Good)
    if "-" not in slug and "_" not in slug:
        slug = re.sub(r"([a-z])([A-Z])", r"\1 \2", slug)
    parts = re.split(r"[-_\s]+", slug)
    formatted: list[str] = []
    for p in parts:
        if not p:
            continue
        low = p.lower()
        if low in ACRONYMS:
            formatted.append(low.upper() if low != "devops" else "DevOps")
        elif low in {"for", "and", "of", "the", "in", "by", "on"} and formatted:
            formatted.append(low)
        else:
            formatted.append(p.capitalize())
    return " ".join(formatted) or "Communauté Tech"


def _parse_excel_serial_date(val: str) -> dt.date | None:
    try:
        serial = float(val)
        if 20000 < serial < 80000:
            return dt.date(1899, 12, 30) + dt.timedelta(days=int(serial))
    except (ValueError, TypeError):
        pass
    return None


def _clean_time_str(val: str) -> str:
    raw = str(val or "").replace(";", " ").strip()
    if not raw or raw == "0":
        return "18:00"
    try:
        frac = float(raw)
        if 0 < frac < 1:
            total_minutes = round(frac * 24 * 60)
            hours, minutes = divmod(total_minutes, 60)
            return f"{hours % 24:02d}:{minutes:02d}"
    except ValueError:
        pass

    m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*(AM|PM)?\s*$", raw, re.IGNORECASE)
    if m:
        hour = int(m.group(1))
        minute = int(m.group(2))
        ampm = (m.group(3) or "").upper()
        if ampm == "PM" and hour < 12:
            hour += 12
        elif ampm == "AM" and hour == 12:
            hour = 0
        return f"{hour % 24:02d}:{minute:02d}"

    return raw[:30]


def _extract_tags(name: str, organisateur: str) -> str:
    text = f" {name} {organisateur} ".lower()
    tags: list[str] = []
    for tag, keywords in TAG_KEYWORDS.items():
        if any(kw in text for kw in keywords):
            tags.append(tag)
    return ",".join(tags or ["Technologie"])


def parse_xlsx_events(path: Path) -> list[dict]:
    ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(path) as zf:
        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in ss_root.findall("s:si", ns):
                shared_strings.append(
                    "".join(
                        t.text or ""
                        for t in si.iter("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t")
                    )
                )

        sheet_root = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
        raw_rows: list[list[str]] = []
        for row_el in sheet_root.findall(".//s:row", ns):
            row_map: dict[int, str] = {}
            max_col = 0
            for cell in row_el.findall("s:c", ns):
                ref = cell.attrib.get("r", "")
                col_idx = _col_index(ref) if ref else max_col
                max_col = max(max_col, col_idx + 1)
                c_type = cell.attrib.get("t")
                v_el = cell.find("s:v", ns)
                val = v_el.text if v_el is not None and v_el.text is not None else ""
                if c_type == "s" and val != "":
                    val = shared_strings[int(val)]
                row_map[col_idx] = val
            if row_map:
                raw_rows.append([row_map.get(i, "") for i in range(max_col)])

    if not raw_rows:
        return []

    headers = [h.strip().lower() for h in raw_rows[0]]
    raw_records: list[dict] = []
    parsed_dates: list[dt.date] = []

    for row in raw_rows[1:]:
        rec = {
            headers[i]: (row[i].strip() if i < len(row) else "")
            for i in range(len(headers))
        }
        if not rec.get("name"):
            continue
        d = _parse_excel_serial_date(rec.get("date", ""))
        if d:
            parsed_dates.append(d)
        raw_records.append(rec)

    min_date = min(parsed_dates) if parsed_dates else None
    max_date = max(parsed_dates) if parsed_dates else None
    span_days = max(1, (max_date - min_date).days) if (min_date and max_date) else 1
    base_upcoming = dt.date(2026, 12, 12)

    parsed: list[dict] = []
    seen: set[str] = set()

    for idx, rec in enumerate(raw_records):
        name = rec.get("name", "")
        link = rec.get("links", "")
        raw_group = rec.get("groupname", "")

        if not raw_group or raw_group.strip().lower() == name.strip().lower():
            organisateur = _groupname_from_link(link)
        else:
            organisateur = raw_group

        dedup_key = f"{name.lower()}|{organisateur.lower()}"
        if dedup_key in seen:
            continue
        seen.add(dedup_key)

        d = _parse_excel_serial_date(rec.get("date", ""))
        if d and min_date:
            rel = (d - min_date).days / span_days
            shifted_date = (base_upcoming + dt.timedelta(days=round(rel * 42) + (idx % 3))).isoformat()
        else:
            shifted_date = (base_upcoming + dt.timedelta(days=idx % 45)).isoformat()

        parsed.append(
            {
                "name": name[:300],
                "organisateur": organisateur[:200],
                "date": shifted_date[:50],
                "time": _clean_time_str(rec.get("time", ""))[:30],
                "link": link[:500],
                "attendee_count": 0,
                "tags": _extract_tags(name, organisateur)[:300],
            }
        )
    return parsed


class Command(BaseCommand):
    help = "Import or clean events from data/sample.xlsx with real attendee counts."

    def add_arguments(self, parser):
        parser.add_argument(
            "--clean",
            action="store_true",
            help="Update existing Event records in-place (clean organisateur, times, dates, tags, and sync real attendee counts).",
        )

    def handle(self, *args, **options):
        xlsx_path = settings.BASE_DIR / "data" / "sample.xlsx"
        if not xlsx_path.exists():
            xlsx_path = settings.BASE_DIR.parent / "data" / "sample.xlsx"
        if not xlsx_path.exists():
            self.stderr.write(self.style.ERROR(f"File not found: {xlsx_path}"))
            return

        rows = parse_xlsx_events(xlsx_path)
        do_clean = options.get("clean", False)

        existing_by_link: dict[str, Event] = {}
        existing_by_name: dict[str, Event] = {}
        for ev in Event.objects.all():
            if ev.link:
                existing_by_link[ev.link.strip().lower()] = ev
            existing_by_name[ev.name.strip().lower()] = ev

        created_count = 0
        updated_count = 0
        to_create: list[Event] = []

        for item in rows:
            link_key = item["link"].strip().lower()
            name_key = item["name"].strip().lower()
            existing_ev = existing_by_name.get(name_key) or existing_by_link.get(link_key)

            if existing_ev is not None:
                if do_clean:
                    existing_ev.organisateur = item["organisateur"]
                    existing_ev.date = item["date"]
                    existing_ev.time = item["time"]
                    existing_ev.tags = item["tags"]
                    existing_ev.save(
                        update_fields=["organisateur", "date", "time", "tags"]
                    )
                    updated_count += 1
            else:
                to_create.append(Event(**item))

        if to_create:
            Event.objects.bulk_create(to_create)
            created_count = len(to_create)

        # Always sync real attendee_count from actual Interaction rows
        for ev in Event.objects.all():
            real_count = (
                Interaction.objects.filter(event=ev, action=Interaction.ACTION_REGISTER)
                .values("user_id")
                .distinct()
                .count()
            )
            if ev.attendee_count != real_count:
                ev.attendee_count = real_count
                ev.save(update_fields=["attendee_count"])

        self.stdout.write(
            self.style.SUCCESS(
                f"Created: {created_count}, Cleaned/Updated: {updated_count}. Total events: {Event.objects.count()}"
            )
        )

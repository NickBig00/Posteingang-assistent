"""Evaluation of the pipeline against the labelled sample set (SPEC section 8).

Runs import + pipeline in a throw-away in-memory database and compares the
classification and the extracted fields with `labels.json`.
"""

import json
import tempfile
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from pydantic import JsonValue
from sqlmodel import Session, select

from app.core.db import make_engine
from app.core.migrations import migrate
from app.inbox.ingest.service import import_samples
from app.inbox.llm.client import LLMClient
from app.inbox.models import Classification, Extraction, InboxItem
from app.inbox.pipeline import process_new_items
from app.inbox.profiles import Profile
from app.inbox.relevance import RELEVANCE_ORDER, assess_item, local_date

TARGET_ACCURACY = 0.9


@dataclass
class FieldResult:
    name: str
    expected: JsonValue
    actual: JsonValue
    hit: bool


@dataclass
class ItemResult:
    file: str
    expected_type: str
    predicted_type: str | None
    confidence: float | None
    status: str
    reason: str | None
    difficulty: str
    fields: list[FieldResult] = field(default_factory=list)
    # Overview categorisation (M19); None where the label has no expectation.
    expected_category: str | None = None
    predicted_category: str | None = None
    expected_subcategory: str | None = None
    predicted_subcategory: str | None = None
    expected_relevance: str | None = None
    relevance: str | None = None
    relevance_reason: str | None = None

    @property
    def type_correct(self) -> bool:
        return self.predicted_type == self.expected_type

    @property
    def category_correct(self) -> bool:
        return self.expected_category is None or self.predicted_category == self.expected_category

    @property
    def subcategory_correct(self) -> bool:
        return self.category_correct and self.predicted_subcategory == self.expected_subcategory

    @property
    def relevance_correct(self) -> bool:
        return self.expected_relevance is None or self.relevance == self.expected_relevance

    @property
    def deviates(self) -> bool:
        return (
            not self.type_correct
            or not all(f.hit for f in self.fields)
            or not self.category_correct
            or not self.relevance_correct
        )


@dataclass
class TypeStats:
    total: int = 0
    correct: int = 0

    @property
    def accuracy(self) -> float:
        return self.correct / self.total if self.total else 0.0


@dataclass
class Report:
    profile: str
    provider: str
    model: str
    created_at: str
    items: list[ItemResult]

    @property
    def accuracy(self) -> float:
        return sum(i.type_correct for i in self.items) / len(self.items) if self.items else 0.0

    @property
    def per_type(self) -> dict[str, TypeStats]:
        stats: dict[str, TypeStats] = {}
        for item in self.items:
            entry = stats.setdefault(item.expected_type, TypeStats())
            entry.total += 1
            entry.correct += item.type_correct
        return dict(sorted(stats.items()))

    @property
    def field_results(self) -> list[FieldResult]:
        return [f for item in self.items for f in item.fields]

    @property
    def field_hit_rate(self) -> float:
        results = self.field_results
        return sum(f.hit for f in results) / len(results) if results else 0.0

    @property
    def per_field(self) -> dict[str, TypeStats]:
        stats: dict[str, TypeStats] = {}
        for item in self.items:
            for result in item.fields:
                entry = stats.setdefault(f"{item.expected_type}.{result.name}", TypeStats())
                entry.total += 1
                entry.correct += result.hit
        return dict(sorted(stats.items()))

    def _share(self, attribute: str, labelled: str) -> float:
        items = [i for i in self.items if getattr(i, labelled) is not None]
        return sum(getattr(i, attribute) for i in items) / len(items) if items else 0.0

    @property
    def category_accuracy(self) -> float:
        return self._share("category_correct", "expected_category")

    @property
    def subcategory_accuracy(self) -> float:
        return self._share("subcategory_correct", "expected_category")

    @property
    def relevance_accuracy(self) -> float:
        return self._share("relevance_correct", "expected_relevance")

    @property
    def has_categorisation(self) -> bool:
        return any(i.expected_category is not None for i in self.items)

    @property
    def relevance_matrix(self) -> dict[tuple[str, str], int]:
        """(expected, computed) → count, for items labelled with a relevance."""
        return dict(
            Counter(
                (i.expected_relevance, i.relevance or "–")
                for i in self.items
                if i.expected_relevance is not None
            )
        )

    @property
    def statuses(self) -> Counter[str]:
        return Counter(item.status for item in self.items)


def normalize_value(value: JsonValue) -> JsonValue:
    """Comparable form: trimmed case-insensitive strings, amounts as exact decimals."""
    if isinstance(value, str):
        text = " ".join(value.split()).lower()
        try:
            return str(Decimal(text).quantize(Decimal("0.01")))
        except InvalidOperation:
            return text or None
    if isinstance(value, list):
        return [normalize_value(item) for item in value]
    return value


def compare_fields(
    expected: dict[str, JsonValue], actual: dict[str, JsonValue]
) -> list[FieldResult]:
    """Compare every labelled field; a missing extraction counts as `null` for each field."""
    return [
        FieldResult(
            name,
            value,
            actual.get(name),
            normalize_value(value) == normalize_value(actual.get(name)),
        )
        for name, value in expected.items()
    ]


def evaluate(profile: Profile, client: LLMClient, samples_dir: Path) -> Report:
    labels = json.loads((samples_dir / "labels.json").read_text(encoding="utf-8"))
    if labels.get("profile") != profile.key:
        raise ValueError(f"labels.json belongs to profile {labels.get('profile')!r}")
    engine = make_engine("sqlite://")
    migrate(engine)
    with tempfile.TemporaryDirectory() as raw_dir, Session(engine) as session:
        import_samples(session, samples_dir, Path(raw_dir))
        results = {r.item_id: r for r in process_new_items(session, profile, client)}
        items = {i.filename: i for i in session.exec(select(InboxItem)).all()}
        evaluated = []
        for label in labels["items"]:
            item = items[label["file"]]
            classification = session.exec(
                select(Classification).where(Classification.item_id == item.id)
            ).first()
            extraction = session.exec(
                select(Extraction).where(Extraction.item_id == item.id)
            ).first()
            result = results.get(item.id or 0)
            # Relevance as on the day of receipt, so the report does not depend on the date
            # the evaluation runs.
            _, assessment = assess_item(item, classification, profile, local_date(item.received_at))
            evaluated.append(
                ItemResult(
                    file=label["file"],
                    expected_type=label["expected_type"],
                    predicted_type=classification.document_type if classification else None,
                    confidence=classification.confidence if classification else None,
                    status=item.status.value,
                    reason=result.reason if result else None,
                    difficulty=label.get("difficulty", "normal"),
                    fields=compare_fields(
                        label["expected_fields"], extraction.fields if extraction else {}
                    ),
                    expected_category=label.get("expected_category"),
                    predicted_category=classification.category if classification else None,
                    expected_subcategory=label.get("expected_subcategory"),
                    predicted_subcategory=classification.subcategory if classification else None,
                    expected_relevance=label.get("expected_relevance"),
                    relevance=assessment.relevance.value if assessment else None,
                    relevance_reason=assessment.reason if assessment else None,
                )
            )
    model = getattr(client.provider, "model", client.provider.name)
    return Report(
        profile=profile.key,
        provider=client.provider.name,
        model=str(model),
        created_at=datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
        items=evaluated,
    )


def _pct(value: float) -> str:
    return f"{value * 100:.1f} %"


def _cell(value: JsonValue) -> str:
    return "–" if value is None else str(value).replace("|", "\\|")


def render_markdown(report: Report) -> str:
    target = "erreicht" if report.accuracy >= TARGET_ACCURACY else "nicht erreicht"
    lines = [
        f"# Evaluationsbericht – Profil `{report.profile}`",
        "",
        f"- Anbieter: `{report.provider}`, Modell: `{report.model}`",
        f"- Erstellt: {report.created_at}",
        f"- Eingänge: {len(report.items)}",
        f"- **Klassifizierungsgenauigkeit: {_pct(report.accuracy)}** "
        f"(Ziel ≥ {_pct(TARGET_ACCURACY)}: {target})",
        f"- **Feld-Trefferquote: {_pct(report.field_hit_rate)}** "
        f"({sum(f.hit for f in report.field_results)}/{len(report.field_results)} Felder)",
        "- Status: "
        + ", ".join(f"{status} {count}" for status, count in sorted(report.statuses.items())),
    ]
    if report.has_categorisation:
        lines += [
            f"- **Kategorie (Überblick): {_pct(report.category_accuracy)}**, "
            f"mit Unterkategorie {_pct(report.subcategory_accuracy)}",
            f"- **Relevanz am Eingangstag: {_pct(report.relevance_accuracy)}** "
            "(harte Dringlichkeit per Regel, Kategorie und Ton von der KI)",
        ]
    lines += [
        "",
        "## Genauigkeit je Typ",
        "",
        "| Typ | Eingänge | korrekt | Genauigkeit |",
        "|---|---:|---:|---:|",
    ]
    lines += [
        f"| {key} | {s.total} | {s.correct} | {_pct(s.accuracy)} |"
        for key, s in report.per_type.items()
    ]
    lines += [
        "",
        "## Trefferquote je Feld",
        "",
        "| Feld | Werte | Treffer | Quote |",
        "|---|---:|---:|---:|",
    ]
    lines += [
        f"| {key} | {s.total} | {s.correct} | {_pct(s.accuracy)} |"
        for key, s in report.per_field.items()
    ]
    if report.has_categorisation:
        levels = [r.value for r in RELEVANCE_ORDER] + ["–"]
        matrix = report.relevance_matrix
        lines += [
            "",
            "## Relevanz: erwartet (Zeile) gegen berechnet (Spalte)",
            "",
            "| erwartet | " + " | ".join(levels) + " |",
            "|---|" + "---:|" * len(levels),
        ]
        lines += [
            f"| {expected} | "
            + " | ".join(str(matrix.get((expected, level), 0)) for level in levels)
            + " |"
            for expected in levels[:-1]
        ]
    lines += ["", "## Fehlerliste", ""]
    errors = [i for i in report.items if i.deviates]
    if not errors:
        lines.append("Keine Abweichungen.")
    for item in errors:
        heading = f"### {item.file}"
        if item.difficulty == "hard":
            heading += " (schwieriger Fall)"
        lines += [heading, ""]
        if not item.type_correct:
            lines.append(
                f"- Typ: erwartet `{item.expected_type}`, erkannt `{item.predicted_type}` "
                f"(Konfidenz {_cell(item.confidence)})"
            )
        if not item.category_correct:
            lines.append(
                f"- Kategorie: erwartet `{item.expected_category}`, "
                f"erkannt `{item.predicted_category}`"
            )
        if not item.relevance_correct:
            lines.append(
                f"- Relevanz: erwartet `{item.expected_relevance}`, berechnet "
                f"`{item.relevance}` ({_cell(item.relevance_reason)})"
            )
        lines.append(f"- Status: `{item.status}`" + (f" – {item.reason}" if item.reason else ""))
        misses = [f for f in item.fields if not f.hit]
        if misses:
            lines += ["", "| Feld | erwartet | extrahiert |", "|---|---|---|"]
            lines += [f"| {f.name} | {_cell(f.expected)} | {_cell(f.actual)} |" for f in misses]
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def write_report(report: Report, out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{report.profile}_{report.provider}"
    markdown = out_dir / f"{stem}.md"
    data = out_dir / f"{stem}.json"
    markdown.write_text(render_markdown(report), encoding="utf-8")
    summary = {
        "profile": report.profile,
        "provider": report.provider,
        "model": report.model,
        "created_at": report.created_at,
        "accuracy": report.accuracy,
        "field_hit_rate": report.field_hit_rate,
        "category_accuracy": report.category_accuracy,
        "subcategory_accuracy": report.subcategory_accuracy,
        "relevance_accuracy": report.relevance_accuracy,
        "per_type": {k: asdict(v) for k, v in report.per_type.items()},
        "items": [asdict(i) for i in report.items],
    }
    data.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return markdown, data

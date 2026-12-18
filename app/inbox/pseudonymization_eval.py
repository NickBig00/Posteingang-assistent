"""Evaluation of the pseudonymisation (M18): detection rate and false alarms per type.

Runs fully offline on the labelled synthetic set `samples/pseudonymization/cases.json`.
An expected value counts as found if it no longer appears in the pseudonymised text and
was replaced as the expected type. Every replaced value that is not expected is a false
alarm. The report never contains the texts, only case ids and counts; the expected values
are synthetic anyway.
"""

import json
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from app.core.pseudonymization import EntityType, Pseudonymizer

DEFAULT_CASES = Path("samples/pseudonymization/cases.json")


class ExpectedEntity(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: EntityType
    value: str


class Case(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    text: str
    entities: list[ExpectedEntity]


class CaseSet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    synthetic: bool
    description: str = ""
    member_names: list[str] = []
    cases: list[Case]


@dataclass
class TypeScore:
    expected: int = 0
    found: int = 0
    false_alarms: int = 0

    @property
    def detection_rate(self) -> float:
        return self.found / self.expected if self.expected else 1.0


@dataclass
class CaseResult:
    case_id: str
    missed: list[str] = field(default_factory=list)  # "TYPE" of each missed value
    false_alarms: list[str] = field(default_factory=list)  # "TYPE" of each false alarm


@dataclass
class PseudonymizationReport:
    scores: dict[EntityType, TypeScore]
    cases: list[CaseResult]

    @property
    def total(self) -> TypeScore:
        total = TypeScore()
        for score in self.scores.values():
            total.expected += score.expected
            total.found += score.found
            total.false_alarms += score.false_alarms
        return total

    @property
    def cases_with_leak(self) -> int:
        return sum(1 for case in self.cases if case.missed)


def load_cases(path: Path) -> CaseSet:
    case_set = CaseSet.model_validate_json(path.read_text(encoding="utf-8"))
    if not case_set.synthetic:
        raise ValueError("only synthetic data may be evaluated (CLAUDE.md)")
    return case_set


def evaluate_pseudonymization(
    case_set: CaseSet, pseudonymizer: Pseudonymizer | None = None
) -> PseudonymizationReport:
    base = pseudonymizer or Pseudonymizer()
    tool = base.with_member_names(case_set.member_names)
    scores = {entity_type: TypeScore() for entity_type in EntityType}
    results: list[CaseResult] = []
    for case in case_set.cases:
        pseudo = tool.pseudonymize(case.text)
        sent = pseudo.texts[0]
        replaced = {
            (placeholder[1:].split("_")[0], value) for placeholder, value in pseudo.mapping.items()
        }
        result = CaseResult(case.id)
        expected_keys = set()
        for entity in case.entities:
            key = (entity.type.value, entity.value)
            expected_keys.add(key)
            scores[entity.type].expected += 1
            if key in replaced and not _still_visible(entity.value, sent):
                scores[entity.type].found += 1
            else:
                result.missed.append(entity.type.value)
        for type_name, value in sorted(replaced - expected_keys):
            # A part of an expected value (e.g. the first name of an expected full name) is
            # not counted as a false alarm.
            if any(value in expected for _, expected in expected_keys):
                continue
            scores[EntityType(type_name)].false_alarms += 1
            result.false_alarms.append(type_name)
        results.append(result)
    return PseudonymizationReport(scores, results)


def _still_visible(value: str, text: str) -> bool:
    return value in text


def _percent(value: float) -> str:
    return f"{value:.1%}".replace(".", ",")


def write_pseudonymization_report(
    report: PseudonymizationReport, out_dir: Path, cases_path: Path
) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    total = report.total
    data = {
        "cases": len(report.cases),
        "cases_with_leak": report.cases_with_leak,
        "detection_rate": round(total.detection_rate, 4),
        "false_alarms": total.false_alarms,
        "by_type": {
            t.value: {
                "expected": s.expected,
                "found": s.found,
                "detection_rate": round(s.detection_rate, 4),
                "false_alarms": s.false_alarms,
            }
            for t, s in report.scores.items()
        },
        "case_results": [
            {"id": c.case_id, "missed": c.missed, "false_alarms": c.false_alarms}
            for c in report.cases
        ],
    }
    json_path = out_dir / "pseudonymisierung.json"
    json_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    lines = [
        "# Evaluation Pseudonymisierung (M18)",
        "",
        f"Testsatz: `{cases_path.as_posix()}` ({len(report.cases)} synthetische Fälle). "
        "Erzeugt mit `python -m app.cli evaluate-pseudonymization`, ohne KI-Aufruf.",
        "",
        "Gefunden heißt: Der Wert steht nicht mehr im Text, der an die KI ginge, und wurde als "
        "der erwartete Typ ersetzt. Fehlalarm heißt: ersetzt, obwohl kein personenbezogener Wert.",
        "",
        "| Typ | erwartet | gefunden | Erkennungsrate | Fehlalarme |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for entity_type, score in report.scores.items():
        lines.append(
            f"| {entity_type.value} | {score.expected} | {score.found} | "
            f"{_percent(score.detection_rate)} | {score.false_alarms} |"
        )
    lines.append(
        f"| **gesamt** | {total.expected} | {total.found} | "
        f"**{_percent(total.detection_rate)}** | {total.false_alarms} |"
    )
    lines += [
        "",
        f"Fälle, in denen mindestens ein Wert nicht ersetzt wurde: {report.cases_with_leak} "
        f"von {len(report.cases)}.",
        "",
        "## Fälle mit Abweichung",
        "",
    ]
    deviations = [c for c in report.cases if c.missed or c.false_alarms]
    if not deviations:
        lines.append("Keine.")
    for case in deviations:
        parts = []
        if case.missed:
            parts.append("nicht ersetzt: " + ", ".join(case.missed))
        if case.false_alarms:
            parts.append("Fehlalarm: " + ", ".join(case.false_alarms))
        lines.append(f"- `{case.case_id}`: {'; '.join(parts)}")
    lines += [
        "",
        "## Einordnung",
        "",
        "Die Pseudonymisierung ist die zweite Sicherung nach dem Gesundheits-Vorfilter (M17). "
        "Muster (E-Mail, Telefon, IBAN) erkennt sie per Regeln; Namen über die Mitgliederliste "
        "und eine lokale, regelbasierte Namenserkennung (Anrede, Vorstellung, Absender, "
        "Formularfeld, Grußformel). Namen ohne solchen Kontext im Fließtext erkennt sie nur, "
        "wenn sie in der Mitgliederliste stehen. Ein statistisches lokales Modell kann über "
        "das Interface `NameRecognizer` ergänzt werden (offene Frage in "
        "`docs/ENTSCHEIDUNGEN.md` 8.8).",
        "",
    ]
    md_path = out_dir / "pseudonymisierung.md"
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return md_path, json_path

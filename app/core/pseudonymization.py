"""Pseudonymisation of personal data before any text goes to an LLM (second safeguard, M18).

Patterns (e-mail address, phone number, IBAN) are found by rules. Names are found by a
local name recogniser (`NameRecognizer`, runs in the application, never at the LLM provider)
plus an exact match against the member list. Every finding is replaced by a placeholder
such as `[NAME_1]`; the mapping back to the original stays in memory of the application
and is only used to restore the LLM answer (`Pseudonymization.restore`). Nothing of the
mapping is logged or stored.
"""

import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol

from pydantic import JsonValue


class EntityType(StrEnum):
    NAME = "NAME"
    EMAIL = "EMAIL"
    TELEFON = "TELEFON"
    IBAN = "IBAN"


# Order matters: earlier types win when two findings overlap (an e-mail address contains a
# name-like part, an IBAN contains digit groups like a phone number).
_TYPE_PRIORITY = (EntityType.EMAIL, EntityType.IBAN, EntityType.TELEFON, EntityType.NAME)

PLACEHOLDER_PATTERN = re.compile(r"\[(?:NAME|EMAIL|TELEFON|IBAN)_\d+\]")

_EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}(?![\w-])")
# Two letters, two check digits, then 11-30 alphanumerics, optionally in groups of four.
_IBAN = re.compile(r"(?<![A-Za-z0-9])[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){2,7}(?:[ ]?[A-Z0-9]{1,3})?\b")
# German numbers: +49 / 0049 / leading 0, area code, subscriber number; separators space,
# slash, hyphen; optional "(0)". Not preceded by letters, digits or hyphens, so member numbers
# (M-10001), dates (2026-10-31) and invoice numbers (RE-0042) do not match.
_PHONE = re.compile(
    r"(?<![\w\-/.,])(?:(?:\+|00)49[ ]?(?:\(0\)[ ]?)?|0)[1-9]\d{1,4}"
    r"(?:[ ]?[/-][ ]?|[ ])?\d{2,}(?:[ -]?\d{2,})*(?!\d|[.,]\d)"
)
_MIN_PHONE_DIGITS = 7

_NAME_WORD = r"[A-ZÄÖÜ][a-zäöüß]+(?:-[A-ZÄÖÜ][a-zäöüß]+)?"
_NAME_PART = rf"(?:{_NAME_WORD}|(?:von|van|de|zu)(?= ))"
_FULL_NAME = rf"{_NAME_WORD}(?: {_NAME_PART}){{0,2}}(?: {_NAME_WORD})?"


class NameRecognizer(Protocol):
    """Local recogniser for person names. Runs inside the application, never at the LLM."""

    def find_names(self, text: str) -> list[str]:
        """Return the names found in `text` (each exactly as written)."""
        ...


# Words that start a sentence or a line but are not names.
_NOT_NAMES = frozenset(
    {
        "Damen",
        "Herren",
        "Team",
        "Studio",
        "Grüße",
        "Gruß",
        "Ihr",
        "Ihre",
        "Ihrem",
        "Ihren",
        "Euer",
        "Eure",
        "Dein",
        "Deine",
        "Sie",
        "Du",
        "Ich",
        "Wir",
        "Kundenservice",
        "Service",
        "Support",
        "Büro",
        "Verwaltung",
        "Buchhaltung",
        "Rechnung",
        "Mitgliedschaft",
        "Kündigung",
        "Anfrage",
        "Danke",
        "Vielen",
        "Bitte",
        "Hallo",
        "Liebe",
        "Lieber",
        "Sehr",
        "Geehrte",
        "Geehrter",
        "Mit",
        "Freundlichen",
        "Viele",
        "Beste",
        "Herzliche",
        "Schöne",
        "Und",
        "Im",
        "Am",
        "Auftrag",
        "Alle",
    }
)
_COMPANY_MARKERS = re.compile(
    r"\b(?:GmbH|AG|KG|OHG|UG|e\.\s?V\.|eG|GbR|Inc|Ltd|Studio|Team|Service|Verwaltung|"
    r"Buchhaltung|Kundenservice|Support|Praxis|Firma|Handwerk|Sanitär|Elektro)\b"
)

_GREETING_LINE = re.compile(
    r"^(?:mit )?(?:freundlichen|besten|herzlichen|lieben|vielen|sportlichen|schönen)? ?"
    r"(?:grüßen|gruß|grüße|dank)(?: zurück)?,?$|^(?:lg|vg|mfg|beste grüße|viele grüße|"
    r"liebe grüße|herzliche grüße|gruß|ciao|tschüss|danke)!?,?$",
    re.IGNORECASE,
)
_TITLE_NAME = re.compile(rf"\b(?:Herrn?|Frau|Hr\.|Fr\.)(?: Dr\.)? ({_FULL_NAME})")
_INTRO_NAME = re.compile(
    rf"\b(?:[Mm]ein Name ist|[Ii]ch heiße|[Ii]ch bin(?: die| der)?|[Hh]ier ist|[Hh]ier spricht) "
    rf"({_NAME_WORD}(?: {_NAME_WORD}){{0,2}})"
)
_SALUTATION_NAME = re.compile(
    rf"^(?:Hallo|Hi|Hey|Liebe|Lieber|Moin|Guten Tag|Servus)(?: Frau| Herr)? "
    rf"({_NAME_WORD}(?: {_NAME_WORD}){{0,2}})\s*[,!]",
    re.MULTILINE,
)
_HEADER_NAME = re.compile(
    rf"^(?:Von|From|An|To|Cc): \"?({_NAME_WORD}(?: {_NAME_PART}){{0,2}} {_NAME_WORD})\"? <",
    re.MULTILINE,
)
_FORM_NAME = re.compile(
    rf"^(?:Name|Vorname und Name|Ansprechpartner(?:in)?|Kontakt(?:person)?):[ \t]*"
    rf"({_NAME_WORD}(?: {_NAME_PART}){{0,2}}(?: {_NAME_WORD})?)[ \t]*$",
    re.MULTILINE,
)
_SIGNATURE_NAME = re.compile(rf"^({_NAME_WORD}(?: {_NAME_PART}){{0,2}} {_NAME_WORD})$")
_SINGLE_NAME = re.compile(rf"^({_NAME_WORD})$")


def _plausible(name: str) -> bool:
    words = name.split()
    return (
        bool(words)
        and not any(w in _NOT_NAMES for w in words)
        and not _COMPANY_MARKERS.search(name)
    )


class RuleBasedNameRecognizer:
    """Offline name recogniser from typical positions of names in German business mail.

    Looks at salutation (`Herr`/`Frau`), self-introduction, greeting line, sender header,
    form fields and the signature after a closing formula. It is the local model of this
    demo; a statistical model can replace it behind the `NameRecognizer` protocol.
    """

    def find_names(self, text: str) -> list[str]:
        found: list[str] = []
        for pattern in (_TITLE_NAME, _INTRO_NAME, _SALUTATION_NAME, _HEADER_NAME, _FORM_NAME):
            found.extend(m.group(1) for m in pattern.finditer(text))
        found.extend(self._signature_names(text))
        return [name for name in dict.fromkeys(found) if _plausible(name)]

    @staticmethod
    def _signature_names(text: str) -> list[str]:
        lines = [line.strip() for line in text.splitlines()]
        names: list[str] = []
        for index, line in enumerate(lines):
            if not _GREETING_LINE.match(line):
                continue
            following = [candidate for candidate in lines[index + 1 : index + 4] if candidate]
            if not following:
                continue
            candidate = following[0]
            match = _SIGNATURE_NAME.match(candidate) or _SINGLE_NAME.match(candidate)
            if match:
                names.append(match.group(1))
        return names


@dataclass
class Pseudonymization:
    """Result of one pseudonymisation: the texts to send and the mapping back (memory only)."""

    texts: list[str]
    # placeholder -> original value. Never logged, never stored.
    mapping: dict[str, str] = field(repr=False)

    @property
    def counts(self) -> dict[str, int]:
        """Number of replaced values per type (for the audit trail, without content)."""
        counter = Counter(p[1:].split("_")[0] for p in self.mapping)
        return {t.value: counter[t.value] for t in EntityType if counter[t.value]}

    def restore(self, text: str) -> str:
        """Put the original values back into an LLM answer (only inside the application)."""
        return PLACEHOLDER_PATTERN.sub(lambda m: self.mapping.get(m.group(0), m.group(0)), text)

    def restore_json(self, value: JsonValue) -> JsonValue:
        """Restore every string in a parsed JSON value."""
        if isinstance(value, str):
            return self.restore(value)
        if isinstance(value, list):
            return [self.restore_json(v) for v in value]
        if isinstance(value, dict):
            return {k: self.restore_json(v) for k, v in value.items()}
        return value

    def unknown_placeholders(self, text: str) -> list[str]:
        """Placeholders in an LLM answer that were not sent (the model made them up)."""
        return [p for p in PLACEHOLDER_PATTERN.findall(text) if p not in self.mapping]


@dataclass(frozen=True)
class Finding:
    start: int
    end: int
    type: EntityType
    value: str


def _phone_ok(value: str) -> bool:
    return sum(c.isdigit() for c in value) >= _MIN_PHONE_DIGITS


class Pseudonymizer:
    """Replace e-mail addresses, phone numbers, IBANs and names by placeholders."""

    def __init__(
        self,
        member_names: Iterable[str] = (),
        name_recognizer: NameRecognizer | None = None,
    ) -> None:
        self.member_names = [n.strip() for n in member_names if n.strip()]
        self.name_recognizer = name_recognizer or RuleBasedNameRecognizer()

    def with_member_names(self, member_names: Iterable[str]) -> "Pseudonymizer":
        return Pseudonymizer(member_names, self.name_recognizer)

    def find(self, text: str) -> list[Finding]:
        """All findings in `text`, without overlaps, in text order."""
        candidates: list[Finding] = []
        for match in _EMAIL.finditer(text):
            candidates.append(Finding(match.start(), match.end(), EntityType.EMAIL, match.group()))
        for match in _IBAN.finditer(text):
            value = match.group().rstrip()
            if len(re.sub(r"\s", "", value)) >= 15:
                candidates.append(
                    Finding(match.start(), match.start() + len(value), EntityType.IBAN, value)
                )
        for match in _PHONE.finditer(text):
            value = match.group().rstrip(" -/")
            if _phone_ok(value):
                candidates.append(
                    Finding(match.start(), match.start() + len(value), EntityType.TELEFON, value)
                )
        names = set(self.member_names) | set(self.name_recognizer.find_names(text))
        # Longest first, so "Erika Beispiel" wins over a single "Erika".
        for name in sorted(names, key=len, reverse=True):
            for match in re.finditer(rf"(?<![\wÄÖÜäöüß]){re.escape(name)}(?![\wÄÖÜäöüß])", text):
                candidates.append(Finding(match.start(), match.end(), EntityType.NAME, name))
        return _without_overlaps(candidates)

    def pseudonymize(self, *texts: str) -> Pseudonymization:
        """Pseudonymise several texts of one LLM call with one shared mapping.

        The same value gets the same placeholder in all texts (e.g. template and document).
        """
        mapping: dict[str, str] = {}
        by_value: dict[tuple[EntityType, str], str] = {}
        counters: Counter[EntityType] = Counter()
        # Names found in one text are replaced in all texts (e.g. the signature name in the
        # document also in the reply template).
        shared_names = [f.value for t in texts for f in self.find(t) if f.type == EntityType.NAME]
        recognizer = Pseudonymizer([*self.member_names, *shared_names], self.name_recognizer)
        result: list[str] = []
        for text in texts:
            parts: list[str] = []
            position = 0
            for finding in recognizer.find(text):
                key = (finding.type, finding.value)
                placeholder = by_value.get(key)
                if placeholder is None:
                    counters[finding.type] += 1
                    placeholder = f"[{finding.type.value}_{counters[finding.type]}]"
                    by_value[key] = placeholder
                    mapping[placeholder] = finding.value
                parts.append(text[position : finding.start])
                parts.append(placeholder)
                position = finding.end
            parts.append(text[position:])
            result.append("".join(parts))
        return Pseudonymization(result, mapping)


def _without_overlaps(candidates: Sequence[Finding]) -> list[Finding]:
    priority = {t: i for i, t in enumerate(_TYPE_PRIORITY)}
    chosen: list[Finding] = []
    for finding in sorted(
        candidates, key=lambda f: (priority[f.type], -(f.end - f.start), f.start)
    ):
        if all(finding.end <= c.start or finding.start >= c.end for c in chosen):
            chosen.append(finding)
    return sorted(chosen, key=lambda f: f.start)

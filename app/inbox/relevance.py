"""Relevance of an inbox item for the overview (ROADMAP M19).

Relevance levels: today / this week / info only / unimportant. Hard urgency (deadlines,
dunning letters) is deterministic code in this module; the AI only contributes the
category and the tone of a message (stored on `Classification`). The AI can never lower a
hard urgency, and on its own it can raise an item at most to "this week".

Relevance is computed when it is shown, from the stored text and classification, so that a
deadline moves from "this week" to "today" without reprocessing. Nothing here changes,
deletes or moves an item.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from zoneinfo import ZoneInfo

from app.inbox.models import Classification, InboxItem, ItemStatus
from app.inbox.profiles import CategorySpec, Profile

# Local time zone of the operator: "today" and receipt dates are local calendar days.
LOCAL_TZ = ZoneInfo("Europe/Berlin")


class Relevance(StrEnum):
    TODAY = "heute"
    WEEK = "woche"
    INFO = "info"
    UNIMPORTANT = "unwichtig"


RELEVANCE_LABELS: dict[Relevance, str] = {
    Relevance.TODAY: "Heute",
    Relevance.WEEK: "Diese Woche",
    Relevance.INFO: "Nur Info",
    Relevance.UNIMPORTANT: "Unwichtig",
}

RELEVANCE_TONES: dict[Relevance, str] = {
    Relevance.TODAY: "error",
    Relevance.WEEK: "warning",
    Relevance.INFO: "info",
    Relevance.UNIMPORTANT: "neutral",
}

# Most urgent first; used to take the stricter of two levels.
RELEVANCE_ORDER: tuple[Relevance, ...] = (
    Relevance.TODAY,
    Relevance.WEEK,
    Relevance.INFO,
    Relevance.UNIMPORTANT,
)

# A deadline at most this many days ahead (or already passed) makes an item "today";
# one within a week makes it "this week".
TODAY_DAYS = 1
WEEK_DAYS = 7

# Items in these states are finished: they get no relevance.
CLOSED_STATUSES = frozenset({ItemStatus.REJECTED, ItemStatus.DONE})

_DUNNING = re.compile(
    r"\b(?:\d\.\s*)?(?:mahnung\w*|zahlungserinnerung\w*|mahnbescheid\w*|mahnverfahren\w*"
    r"|inkasso\w*|letzte\s+erinnerung|zwangsvollstreckung\w*|vollstreckungs\w*)\b",
    re.IGNORECASE,
)

_MONTHS = {
    "januar": 1,
    "jan": 1,
    "jänner": 1,
    "februar": 2,
    "feb": 2,
    "märz": 3,
    "mär": 3,
    "maerz": 3,
    "april": 4,
    "apr": 4,
    "mai": 5,
    "juni": 6,
    "jun": 6,
    "juli": 7,
    "jul": 7,
    "august": 8,
    "aug": 8,
    "september": 9,
    "sep": 9,
    "sept": 9,
    "oktober": 10,
    "okt": 10,
    "november": 11,
    "nov": 11,
    "dezember": 12,
    "dez": 12,
}

_NUMERIC_DATE = re.compile(r"(?<![\d.])(\d{1,2})\.(\d{1,2})\.(\d{4}|\d{2})(?![\d])")
_WORD_DATE = re.compile(
    r"(?<!\d)(\d{1,2})\.\s*("
    + "|".join(sorted(_MONTHS, key=len, reverse=True))
    + r")\.?\s+(\d{4})",
    re.IGNORECASE,
)

# Words that make a following date a deadline (within the same sentence, shortly before).
_DEADLINE_TRIGGER = re.compile(
    r"(?:spätestens|fällig\w*|frist(?!gerecht|los)\w*|zahlbar|zahlen|zahlung|überweis\w*|begleich\w*"
    r"|rückmeld\w*|antwort\w*|einreich\w*|nachreich\w*|einspruch|widerspruch|vorzulegen"
    r"|ausgleich\w*)",
    re.IGNORECASE,
)
# How far before a date the trigger word may stand.
_TRIGGER_WINDOW = 60

_RELATIVE = re.compile(
    r"(?:innerhalb|binnen)\s+(?:von\s+)?(\d{1,3})\s+(tag\w*|werktag\w*|woche\w*)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class HardUrgency:
    """Urgency found by deterministic code (never by the AI)."""

    relevance: Relevance
    reason: str
    deadline: date | None = None


@dataclass(frozen=True)
class Assessment:
    relevance: Relevance
    reason: str
    # True if the level comes from code (deadline, dunning, manual review), False if it
    # follows the AI's category or tone (shown with the AI label).
    by_code: bool
    # True if it follows a category or tone corrected by a person (M20), not the AI.
    by_human: bool = False

    @property
    def label(self) -> str:
        return RELEVANCE_LABELS[self.relevance]

    @property
    def tone(self) -> str:
        return RELEVANCE_TONES[self.relevance]


def _to_date(day: str, month: int, year: str) -> date | None:
    full_year = int(year) + 2000 if len(year) == 2 else int(year)
    try:
        return date(full_year, month, int(day))
    except ValueError:
        return None


def _sentence_before(text: str, start: int) -> str:
    """Up to `_TRIGGER_WINDOW` characters before `start`, cut at a line or sentence end."""
    window = text[max(0, start - _TRIGGER_WINDOW) : start]
    cut = max(window.rfind("\n"), window.rfind(". "), window.rfind("! "), window.rfind("? "))
    return window[cut + 1 :] if cut >= 0 else window


def _sentence_of(text: str, start: int, end: int) -> str:
    """The text around a match, from the previous to the next line or sentence end."""
    before = _sentence_before(text, start)
    after = re.split(r"(?:\n|[.!?](?:\s|$))", text[end:], maxsplit=1)[0]
    return before + text[start:end] + after


_PAST_REFERENCE = re.compile(r"\b(?:vom|seit|datiert)\s*$", re.IGNORECASE)


def _refers_to_past(text: str, start: int) -> bool:
    """ "Ihre Rechnung vom 01.10.2026": a date that names a document, not a deadline."""
    return _PAST_REFERENCE.search(text[max(0, start - 12) : start]) is not None


def find_deadlines(text: str, received_on: date) -> list[date]:
    """Deadlines named in the text, sorted.

    Absolute: a date (`31.12.2026`, `31.12.26`, `31. Dezember 2026`) shortly after a trigger
    word such as "spätestens", "fällig", "Frist" or "zahlbar". Relative: "innerhalb von
    14 Tagen" / "binnen 2 Wochen" in a sentence with such a trigger word, counted from the
    receipt date (working days are counted as calendar days, the earlier and therefore
    stricter date).
    """
    found: set[date] = set()
    for match in _NUMERIC_DATE.finditer(text):
        if _DEADLINE_TRIGGER.search(_sentence_before(text, match.start())):
            day = _to_date(match.group(1), int(match.group(2)), match.group(3))
            if day is not None and not _refers_to_past(text, match.start()):
                found.add(day)
    for match in _WORD_DATE.finditer(text):
        if _DEADLINE_TRIGGER.search(_sentence_before(text, match.start())):
            day = _to_date(match.group(1), _MONTHS[match.group(2).lower()], match.group(3))
            if day is not None and not _refers_to_past(text, match.start()):
                found.add(day)
    for match in _RELATIVE.finditer(text):
        if not _DEADLINE_TRIGGER.search(_sentence_of(text, match.start(), match.end())):
            continue
        amount = int(match.group(1))
        days = amount * 7 if match.group(2).lower().startswith("woche") else amount
        found.add(received_on + timedelta(days=days))
    return sorted(found)


def is_dunning(text: str) -> bool:
    """Dunning letter or payment reminder (word list, no AI)."""
    return _DUNNING.search(text) is not None


def urgent_keyword(text: str, keywords: Sequence[str]) -> str | None:
    """First profile keyword (e.g. "Notfall") found in the text as a whole word."""
    for keyword in keywords:
        if re.search(rf"(?<!\w){re.escape(keyword)}(?!\w)", text, re.IGNORECASE):
            return keyword
    return None


def hard_urgency(
    text: str, received_on: date, today: date, urgent_keywords: Sequence[str] = ()
) -> HardUrgency | None:
    """Deterministic urgency: dunning letters, urgent profile keywords and deadlines."""
    if is_dunning(text):
        return HardUrgency(Relevance.TODAY, "Mahnung oder Zahlungserinnerung erkannt")
    keyword = urgent_keyword(text, urgent_keywords)
    if keyword is not None:
        return HardUrgency(Relevance.TODAY, f"Stichwort „{keyword}“")
    deadlines = find_deadlines(text, received_on)
    if not deadlines:
        return None
    deadline = deadlines[0]
    shown = deadline.strftime("%d.%m.%Y")
    days_left = (deadline - today).days
    if days_left < 0:
        return HardUrgency(Relevance.TODAY, f"Frist am {shown} abgelaufen", deadline)
    if days_left <= TODAY_DAYS:
        return HardUrgency(Relevance.TODAY, f"Frist am {shown}", deadline)
    if days_left <= WEEK_DAYS:
        return HardUrgency(Relevance.WEEK, f"Frist am {shown}", deadline)
    return None


def stricter(first: Relevance, second: Relevance) -> Relevance:
    return min(first, second, key=RELEVANCE_ORDER.index)


def _from_ai(category: CategorySpec | None, tone: str | None) -> Assessment | None:
    if category is not None and category.advertising:
        return Assessment(Relevance.UNIMPORTANT, "Werbung oder Newsletter", by_code=False)
    match tone:
        case "werbung":
            return Assessment(Relevance.UNIMPORTANT, "werblicher Ton", by_code=False)
        case "dringlich":
            return Assessment(Relevance.WEEK, "dringlich formuliert", by_code=False)
        case "anliegen":
            return Assessment(Relevance.WEEK, "Antwort oder Handlung erbeten", by_code=False)
        case "info":
            return Assessment(Relevance.INFO, "reine Mitteilung", by_code=False)
    return None


def assess(
    *,
    text: str | None,
    received_on: date,
    today: date,
    status: ItemStatus,
    category: CategorySpec | None,
    tone: str | None,
    urgent_keywords: Sequence[str] = (),
) -> Assessment | None:
    """Relevance of an open item; None for finished items (rejected, done).

    Order: hard urgency from code wins; otherwise the AI's category and tone; an item that
    waits for a human (manual review, not yet processed or not categorised) is at least
    "this week", so nothing that needs attention ends up under "info" or "unimportant".
    """
    if status in CLOSED_STATUSES:
        return None
    hard = hard_urgency(text or "", received_on, today, urgent_keywords)
    if hard is not None and hard.relevance == Relevance.TODAY:
        return Assessment(hard.relevance, hard.reason, by_code=True)
    ai = _from_ai(category, tone)
    floor: Assessment | None = None
    if hard is not None:
        floor = Assessment(hard.relevance, hard.reason, by_code=True)
    elif status == ItemStatus.NEEDS_MANUAL_REVIEW:
        floor = Assessment(Relevance.WEEK, "manuelle Prüfung nötig", by_code=True)
    elif status == ItemStatus.NEW:
        floor = Assessment(Relevance.WEEK, "noch nicht verarbeitet", by_code=True)
    elif ai is None:
        floor = Assessment(Relevance.WEEK, "nicht eingestuft", by_code=True)
    if floor is None:
        return ai
    if ai is None or stricter(floor.relevance, ai.relevance) == floor.relevance:
        return floor
    return ai


def in_advertising_view(category: CategorySpec | None, assessment: Assessment | None) -> bool:
    """Advertising view: advertising category and nothing that raises it (deadline, review)."""
    return (
        category is not None
        and category.advertising
        and assessment is not None
        and assessment.relevance == Relevance.UNIMPORTANT
    )


def local_date(moment: datetime) -> date:
    """Local calendar day of a stored timestamp (stored in UTC, naive on SQLite)."""
    aware = moment if moment.tzinfo else moment.replace(tzinfo=UTC)
    return aware.astimezone(LOCAL_TZ).date()


def local_today() -> date:
    return datetime.now(LOCAL_TZ).date()


def assess_item(
    item: InboxItem, classification: Classification | None, profile: Profile, today: date
) -> tuple[CategorySpec | None, Assessment | None]:
    """Category (AI suggestion, resolved against the profile) and relevance of an item."""
    category = profile.category(classification.category if classification else None)
    assessment = assess(
        text=item.text,
        received_on=local_date(item.received_at),
        today=today,
        status=item.status,
        category=category,
        tone=classification.tone if classification else None,
        urgent_keywords=profile.urgent_keywords,
    )
    return category, assessment

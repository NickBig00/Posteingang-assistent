"""What makes one post differ from the last ones (ENTSCHEIDUNGEN 8.14). Deterministic code.

For every briefing the code picks, before the LLM is called:

- a few background facts of the business from the brand profile, best match for the briefing
  first, leaving out those a recent post of the same area already used,
- the opening sentences of the recent posts, so the new one starts differently,
- an angle for the opening, rotating from briefing to briefing.

Only opening sentences without any named person are sent (data minimisation).
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from sqlmodel import Session, col, select

from app.social.facts import BriefingFacts
from app.social.models import Briefing, PostDraft, PostStatus
from app.social.profiles import BackgroundFact, SocialConfig
from app.social.sensitive import check_persons

# Recent briefings of the same brand and area that are compared.
RECENT_BRIEFINGS = 8
MAX_OPENINGS = 5
MAX_OPENING_LENGTH = 160
# Offered to the LLM; the prompt allows at most one of them in the post.
MAX_BACKGROUND_FACTS = 3
# Share of the words of a background fact a post must contain to count as "already used".
USED_SHARE = 0.5

ANGLES: tuple[str, ...] = (
    "Beginne mit einer konkreten Situation aus dem Alltag der Zielgruppe.",
    "Beginne direkt mit der Neuigkeit oder dem Kern des Beitrags, ohne Frage.",
    "Beginne mit einer kurzen, ungewöhnlichen Frage zum Thema.",
    "Beginne damit, was die Leserinnen und Leser vor Ort konkret erwartet.",
    "Beginne mit einem typischen Zögern oder Vorurteil zum Thema und entkräfte es freundlich.",
    "Beginne mit einem kleinen, alltagstauglichen Gedanken oder Tipp zum Thema.",
)

_WORD = re.compile(r"[a-zäöüß]{5,}|\d+(?:[.,]\d+)*")
_SENTENCE_END = re.compile(r"(?<=[.!?…])\s|\n")
_PREFIX = 5
# Too common to say anything about the topic (compared by prefix, so "train" covers "Training").
_COMMON = (
    "train", "unser", "euer", "eurer", "deine", "ihrem", "ihren", "ihrer", "diese", "jeder",
    "jedes", "einem", "einen", "einer", "nicht", "durch", "sowie", "neuer", "neues", "neuen",
    "haben", "werde", "könne", "dabei", "gemei",
)  # fmt: skip


@dataclass(frozen=True)
class DraftVariety:
    angle: str
    background: list[str] = field(default_factory=list)
    recent_openings: list[str] = field(default_factory=list)


def _words(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if not w.startswith(_COMMON)}


def _same(a: str, b: str) -> bool:
    """Same word up to its ending or a compound ("Kurse"/"Kursen", "Rücken"/"Rückentraining")."""
    if a[0].isdigit() or b[0].isdigit():
        return a == b
    return a[:_PREFIX] == b[:_PREFIX]


def _matches(words: set[str], other: set[str]) -> int:
    return sum(1 for w in words if any(_same(w, o) for o in other))


def is_used(fact: str, text: str) -> bool:
    """True if the text already tells the background fact (by its distinctive words)."""
    words = _words(fact)
    return bool(words) and _matches(words, _words(text)) / len(words) >= USED_SHARE


def opening(text: str) -> str:
    """First sentence of a post, cut at a word boundary."""
    first = _SENTENCE_END.split(text.strip(), maxsplit=1)[0].strip()
    if len(first) <= MAX_OPENING_LENGTH:
        return first
    return first[:MAX_OPENING_LENGTH].rsplit(" ", 1)[0] + " …"


def select_background(
    facts: Sequence[BackgroundFact], *, area: str, topic: str, recent: Sequence[str], turn: int
) -> list[str]:
    """Background facts to offer: unused ones, best match with the topic first.

    Equal matches rotate with `turn`, so posts on the same topic get different facts. If all
    were used recently, none is offered: better no background than the same one again.
    """
    fresh = [
        f.text
        for f in facts
        if (not f.areas or area in f.areas) and not any(is_used(f.text, t) for t in recent)
    ]
    if not fresh:
        return []
    start = turn % len(fresh)
    rotated = fresh[start:] + fresh[:start]
    topic_words = _words(topic)
    rotated.sort(key=lambda text: _matches(_words(text), topic_words), reverse=True)
    return rotated[:MAX_BACKGROUND_FACTS]


def recent_texts(session: Session, briefing: Briefing) -> list[list[str]]:
    """Texts of the latest other briefings of the same brand and area, newest first."""
    briefing_ids = session.exec(
        select(Briefing.id)
        .where(Briefing.brand_key == briefing.brand_key)
        .where(Briefing.area == briefing.area)
        .where(Briefing.id != briefing.id)
        .where(
            select(PostDraft.id)
            .where(PostDraft.briefing_id == Briefing.id)
            .where(PostDraft.text != "")
            .where(PostDraft.status != PostStatus.REJECTED)
            .exists()
        )
        .order_by(col(Briefing.id).desc())
        .limit(RECENT_BRIEFINGS)
    ).all()
    result = []
    for briefing_id in briefing_ids:
        drafts = session.exec(
            select(PostDraft)
            .where(PostDraft.briefing_id == briefing_id)
            .where(PostDraft.status != PostStatus.REJECTED)
            .order_by(col(PostDraft.id))
        ).all()
        # `has_post_text`: old stories may still have a stored text that is no longer shown.
        texts = [d.text for d in drafts if d.has_post_text and d.text.strip()]
        if texts:
            result.append(texts)
    return result


def draft_variety(
    session: Session, config: SocialConfig, briefing: Briefing, member_names: Sequence[str]
) -> DraftVariety:
    recent = recent_texts(session, briefing)
    openings = [opening(texts[0]) for texts in recent]
    safe = [o for o in openings if not check_persons(o, member_names)]
    turn = briefing.id or 0
    topic = f"{briefing.notes} {BriefingFacts.from_json(briefing.facts).titel or ''}"
    return DraftVariety(
        angle=ANGLES[turn % len(ANGLES)],
        background=select_background(
            config.brand.background_facts,
            area=briefing.area,
            topic=topic,
            recent=[text for texts in recent for text in texts],
            turn=turn,
        ),
        recent_openings=list(dict.fromkeys(safe))[:MAX_OPENINGS],
    )

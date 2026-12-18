"""Suggested responsibility for an inbox item: owner or office (ROADMAP M20).

The suggestion is deterministic code: the profile maps categories and subcategories to
"inhaber" or "buero", and a dunning letter found by code always goes to the owner. The
category itself is an AI suggestion (or a human correction), so the suggestion is shown as
such; a human can correct it. Nothing is assigned, sent or moved automatically.
"""

from dataclasses import dataclass
from enum import StrEnum

from app.inbox.profiles import CategorySpec, Profile


class Responsible(StrEnum):
    OWNER = "inhaber"
    OFFICE = "buero"


RESPONSIBLE_LABELS: dict[Responsible, str] = {
    Responsible.OWNER: "Inhaber",
    Responsible.OFFICE: "Büro",
}


@dataclass(frozen=True)
class Responsibility:
    responsible: Responsible
    reason: str
    # "code": dunning rule; "kategorie": profile mapping of the (AI or corrected) category;
    # "standard": profile default; "mensch": corrected by a person.
    source: str

    @property
    def label(self) -> str:
        return RESPONSIBLE_LABELS[self.responsible]

    @property
    def corrected(self) -> bool:
        return self.source == "mensch"


def parse_responsible(value: str | None) -> Responsible | None:
    """ "inhaber"/"buero" → Responsible; anything else → None."""
    cleaned = (value or "").strip().lower()
    return next((r for r in Responsible if r.value == cleaned), None)


def suggest_responsible(
    profile: Profile,
    category: CategorySpec | None,
    subcategory: str | None,
    dunning: bool,
) -> Responsibility:
    """Owner or office, from the dunning rule, the subcategory, the category or the default."""
    if dunning:
        return Responsibility(Responsible.OWNER, "Mahnung erkannt (Regel)", "code")
    if category is not None:
        sub = next((s for s in category.subcategories if s.key == subcategory), None)
        if sub is not None and sub.responsible is not None:
            return Responsibility(
                Responsible(sub.responsible), f"Unterkategorie {sub.label}", "kategorie"
            )
        if category.responsible is not None:
            return Responsibility(
                Responsible(category.responsible), f"Kategorie {category.label}", "kategorie"
            )
    return Responsibility(
        Responsible(profile.default_responsible), "Standard des Profils", "standard"
    )

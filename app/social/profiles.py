"""Industry and brand profile of the social media module (docs/SPEC_social.md, section 4).

- Industry profile: section `social:` in `profiles/<industry>.yaml` (env `PROFILE`).
- Brand profile: `<BRAND_PROFILES_DIR>/<BRAND_PROFILE>.yaml`. The directory defaults to
  `profiles/brand/` (fictitious demo profiles only); profiles of real customers are kept
  outside the repository and selected via `BRAND_PROFILES_DIR`.
"""

import os
import re
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from app.core.profiles import (
    KEY_PATTERN,
    PROFILES_DIR,
    ProfileError,
    active_profile_path,
    load_yaml_profile,
)
from app.social.facts import FactKey
from app.social.models import Channel
from app.social.textscan import find_dates, find_phones, find_prices, find_times

SECTION = "social"
DEFAULT_BRAND_PROFILE = "demo"
DEFAULT_BRAND_PROFILES_DIR = PROFILES_DIR / "brand"
HASHTAG_PATTERN = r"^#\w+$"
# Calls to action a person can choose from per post (ENTSCHEIDUNGEN 8.2).
MAX_CALLS_TO_ACTION = 5
MAX_CALL_TO_ACTION_LENGTH = 300


def _one_or_many(value: object) -> object:
    """`call_to_action` may be a single text (as before) or a list of texts."""
    return [value] if isinstance(value, str) else value


def _check_calls_to_action(values: list[str]) -> list[str]:
    if any(not v.strip() for v in values):
        raise ValueError("empty call to action")
    duplicates = _duplicates(values)
    if duplicates:
        raise ValueError(f"duplicate calls to action: {', '.join(duplicates)}")
    return values


# One text or a list of texts; the first one is preselected when creating a post.
CallsToAction = Annotated[
    list[Annotated[str, Field(min_length=1, max_length=MAX_CALL_TO_ACTION_LENGTH)]],
    BeforeValidator(_one_or_many),
    Field(min_length=1, max_length=MAX_CALLS_TO_ACTION),
]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _duplicates(values: list[str]) -> list[str]:
    return sorted({v for v in values if values.count(v) > 1})


# --- industry profile (section `social:`) ---


class OccasionType(_Strict):
    key: str = Field(pattern=KEY_PATTERN)
    label: str = Field(min_length=1)
    # Facts the briefing form asks for; a briefing without them is rejected.
    required_facts: list[FactKey] = Field(default_factory=list)
    # Further facts the form offers for this occasion (text facts such as "Kursleitung" only
    # appear in the form where an occasion type lists them as required or optional).
    optional_facts: list[FactKey] = Field(default_factory=list)

    @property
    def form_facts(self) -> list[FactKey]:
        return list(dict.fromkeys([*self.required_facts, *self.optional_facts]))


class HealthClaimRules(_Strict):
    """Health claims in advertising: terms give a warning that must be confirmed;
    `certain_terms` are unambiguous healing promises (error in sensitive areas)."""

    terms: list[str] = Field(min_length=1)
    certain_terms: list[str] = Field(default_factory=list)
    # Terms that only count with a health context in the same sentence (e.g. "Garantie":
    # "Bestpreis-Garantie" is no health claim, "garantiert weniger Schmerzen" is one).
    context_only_terms: list[str] = Field(default_factory=list)
    # Words that make up such a health context (besides `terms` and `certain_terms`).
    context_terms: list[str] = Field(default_factory=list)


class TermRule(_Strict):
    """Industry-specific term list, e.g. before/after depictions."""

    key: str = Field(pattern=KEY_PATTERN)
    label: str = Field(min_length=1)
    terms: list[str] = Field(min_length=1)
    outcome: Literal["warning", "error"] = "warning"
    reason: str = Field(min_length=1)


class PhraseRule(_Strict):
    """If a fact is given, the post must contain one of the phrases (e.g. price incl. VAT)."""

    key: str = Field(pattern=KEY_PATTERN)
    label: str = Field(min_length=1)
    when_fact: FactKey
    phrases: list[str] = Field(min_length=1)
    outcome: Literal["warning", "error"] = "warning"
    reason: str = Field(min_length=1)


class CampaignStep(_Strict):
    """Step of a campaign plan, dated relative to the occasion (e.g. 7 days before)."""

    key: str = Field(pattern=KEY_PATTERN)
    label: str = Field(min_length=1)
    offset_days: int = Field(ge=-120, le=0)
    # Hint for the draft, e.g. "Erinnerung, die Anmeldung läuft noch".
    instruction: str = Field(min_length=1)


class IndustrySocial(_Strict):
    occasion_types: list[OccasionType] = Field(min_length=1)
    health_claims: HealthClaimRules | None = None
    term_rules: list[TermRule] = Field(default_factory=list)
    phrase_rules: list[PhraseRule] = Field(default_factory=list)
    # Area categories with stricter checks for healing promises (e.g. physio, reha).
    sensitive_areas: list[str] = Field(default_factory=list)
    # Plan of a campaign (S7); empty: no campaigns for this industry.
    campaign_steps: list[CampaignStep] = Field(default_factory=list)

    @model_validator(mode="after")
    def _unique_keys(self) -> Self:
        for kind, keys in (
            ("occasion type", [o.key for o in self.occasion_types]),
            ("campaign step", [s.key for s in self.campaign_steps]),
            ("rule", [r.key for r in self.term_rules] + [r.key for r in self.phrase_rules]),
        ):
            duplicates = _duplicates(keys)
            if duplicates:
                raise ValueError(f"duplicate {kind} keys: {', '.join(duplicates)}")
        return self

    def occasion_type(self, key: str) -> OccasionType:
        for occasion in self.occasion_types:
            if occasion.key == key:
                return occasion
        raise KeyError(key)


# --- brand profile ---


class AddressForm(StrEnum):
    DU = "du"
    SIE = "sie"


ADDRESS_FORM_LABELS: dict[AddressForm, str] = {AddressForm.DU: "du", AddressForm.SIE: "Sie"}


class EmojiPolicy(_Strict):
    allowed: bool
    max: int = Field(default=0, ge=0, le=10)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if not self.allowed and self.max:
            raise ValueError("max must be 0 if emojis are not allowed")
        if self.allowed and not self.max:
            raise ValueError("max must be at least 1 if emojis are allowed")
        return self


class Contact(_Strict):
    address: str = Field(min_length=1)
    phone: str = Field(min_length=1)
    email: str = Field(min_length=3)
    website: str = Field(min_length=1)


class ImageStyle(_Strict):
    """Look of AI images for an area (SPEC_social 13.4). Never names, never people."""

    colors: str = Field(min_length=1, max_length=200)
    mood: str = Field(min_length=1, max_length=200)
    motifs: str = Field(min_length=1, max_length=300)
    exclusions: list[str] = Field(default_factory=list)


class Area(_Strict):
    key: str = Field(pattern=KEY_PATTERN)
    label: str = Field(min_length=1)
    # Category for industry rules (e.g. `physio` is a sensitive area); default: the key.
    category: str | None = Field(default=None, pattern=KEY_PATTERN)
    address_form: AddressForm
    tone: str = Field(min_length=1)
    channels: list[Channel] = Field(min_length=1)
    emojis: EmojiPolicy
    hashtags: list[str] = Field(default_factory=list)
    # Replaces the brand's calls to action for this area (one text or a list).
    call_to_action: CallsToAction | None = None
    examples: list[str] = Field(min_length=2, max_length=3)
    # Optional: style of AI images (only used when image generation is switched on).
    image_style: ImageStyle | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        duplicates = _duplicates([c.value for c in self.channels])
        if duplicates:
            raise ValueError(f"duplicate channels: {', '.join(duplicates)}")
        _check_hashtags(self.hashtags)
        if self.call_to_action is not None:
            _check_calls_to_action(self.call_to_action)
        return self

    @property
    def rule_category(self) -> str:
        return self.category or self.key


def _check_hashtags(hashtags: list[str]) -> None:
    invalid = [tag for tag in hashtags if not re.fullmatch(HASHTAG_PATTERN, tag)]
    if invalid:
        raise ValueError(f"invalid hashtags (expected '#Wort'): {', '.join(invalid)}")


class BrandDesign(_Strict):
    """Colours and font of graphics from templates (SPEC_social 14)."""

    primary_color: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")
    accent_color: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")
    font: Literal["inter"] = "inter"
    # Optional logo (PNG with transparency or JPG): file name next to the brand profile.
    # Only a file name, no path, so a profile can never point outside its directory.
    logo: str | None = Field(default=None, pattern=r"^[\w-]+(?:\.[\w-]+)*\.(?:png|jpg|jpeg)$")


class BackgroundFact(_Strict):
    """Something true about the business that a post may mention, e.g. taken from its website
    and confirmed by a person (ENTSCHEIDUNGEN 8.14). Per post the code offers a few of them.

    Dates, times, prices and phone numbers are not allowed here: they change and belong into
    the briefing, where the code checks them word for word.
    """

    text: str = Field(min_length=1, max_length=300)
    # Areas the fact fits; empty: all.
    areas: list[str] = Field(default_factory=list)
    # Where it comes from (e.g. page of the website); for people, never sent to the LLM.
    source: str | None = Field(default=None, max_length=300)

    @model_validator(mode="after")
    def _no_briefing_facts(self) -> Self:
        for kind, found in (
            ("date", find_dates(self.text)),
            ("time", find_times(self.text)),
            ("price", find_prices(self.text)),
            ("phone number", find_phones(self.text)),
        ):
            if found:
                raise ValueError(f"background fact contains a {kind}: {self.text!r}")
        return self


class BrandSocial(_Strict):
    """Per-brand overrides of the industry rules (SPEC_social 4.3): occasion types with their
    required facts and the campaign plan. Each list replaces the industry list as a whole;
    left out, the industry profile applies."""

    occasion_types: list[OccasionType] | None = Field(default=None, min_length=1)
    campaign_steps: list[CampaignStep] | None = None


class BrandProfile(_Strict):
    key: str = Field(pattern=KEY_PATTERN)
    name: str = Field(min_length=1)
    description: str = Field(min_length=1)
    # Industry profile the brand belongs to (must match env `PROFILE`).
    industry: str = Field(pattern=KEY_PATTERN)
    hashtags: list[str] = Field(default_factory=list)
    # Brand limit for hashtags per post (warning above it; platform limits give errors).
    max_hashtags: int = Field(ge=1, le=30)
    # One text or a list of texts to choose from per post.
    call_to_action: CallsToAction
    contact: Contact
    forbidden_terms: list[str] = Field(default_factory=list)
    # Optional: colours and font of graphics from templates (default: neutral design).
    design: BrandDesign | None = None
    areas: list[Area] = Field(min_length=1)
    # Optional: facts about the business that posts may use, one at a time.
    background_facts: list[BackgroundFact] = Field(default_factory=list, max_length=60)
    # Optional: occasion types and campaign plan of this business (instead of the industry's).
    # Not called `social:` – that name marks module sections of an industry profile.
    industry_overrides: BrandSocial | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        duplicates = _duplicates([a.key for a in self.areas])
        if duplicates:
            raise ValueError(f"duplicate areas: {', '.join(duplicates)}")
        _check_hashtags(self.hashtags)
        _check_calls_to_action(self.call_to_action)
        area_keys = {a.key for a in self.areas}
        for fact in self.background_facts:
            unknown = sorted(set(fact.areas) - area_keys)
            if unknown:
                raise ValueError(f"background fact with unknown areas: {', '.join(unknown)}")
        for area in self.areas:
            total = len(self.hashtags) + len(area.hashtags)
            if total > self.max_hashtags:
                raise ValueError(
                    f"area '{area.key}': {total} fixed hashtags exceed max_hashtags "
                    f"({self.max_hashtags})"
                )
        return self

    def area(self, key: str) -> Area:
        for area in self.areas:
            if area.key == key:
                return area
        raise KeyError(key)

    def address_form(self, area_key: str) -> AddressForm:
        return self.area(area_key).address_form

    def channels(self, area_key: str) -> list[Channel]:
        return list(self.area(area_key).channels)

    def fixed_hashtags(self, area_key: str) -> list[str]:
        return [*self.hashtags, *self.area(area_key).hashtags]

    def calls_to_action(self, area_key: str) -> list[str]:
        """Calls to action to choose from in an area; the first one is the default."""
        return list(self.area(area_key).call_to_action or self.call_to_action)

    def call_to_action_for(self, area_key: str, chosen: str | None = None) -> str:
        """The call to action chosen for a post, or the area's default.

        A stored choice is kept even if the profile no longer lists it: a person chose it.
        """
        return chosen or self.calls_to_action(area_key)[0]


# --- loading ---


@dataclass(frozen=True)
class SocialConfig:
    """Industry rules and brand profile that belong together."""

    industry_key: str
    industry: IndustrySocial
    brand: BrandProfile
    # Directory of the brand profile (logo files live next to it).
    brand_dir: Path | None = None

    @property
    def logo_path(self) -> Path | None:
        design = self.brand.design
        if design is None or design.logo is None or self.brand_dir is None:
            return None
        return self.brand_dir / design.logo

    def is_sensitive(self, area_key: str) -> bool:
        return self.brand.area(area_key).rule_category in self.industry.sensitive_areas


def load_industry_social(path: Path) -> IndustrySocial:
    return load_yaml_profile(path, IndustrySocial, section=SECTION)


def load_brand_profile(path: Path) -> BrandProfile:
    return load_yaml_profile(path, BrandProfile)


def brand_profiles_dir() -> Path:
    return Path(os.environ.get("BRAND_PROFILES_DIR") or DEFAULT_BRAND_PROFILES_DIR)


def active_brand_key() -> str:
    return os.environ.get("BRAND_PROFILE") or DEFAULT_BRAND_PROFILE


def active_brand_path() -> Path:
    key = active_brand_key()
    if not re.fullmatch(KEY_PATTERN, key):
        raise ProfileError(f"Ungültiger Name des Markenprofils: {key!r}")
    return brand_profiles_dir() / f"{key}.yaml"


_COLOR_CACHE: dict[tuple[str, int], str | None] = {}


def profile_brand_color() -> str | None:
    """Primary colour of the active brand profile for the interface (None if unavailable).

    Cached per file and modification time, because it is read on every page.
    """
    try:
        path = active_brand_path()
        key = (str(path), path.stat().st_mtime_ns)
    except (ProfileError, OSError):
        return None
    if key not in _COLOR_CACHE:
        try:
            design = load_brand_profile(path).design
        except ProfileError:
            design = None
        _COLOR_CACHE[key] = design.primary_color if design else None
    return _COLOR_CACHE[key]


def apply_brand_overrides(
    industry: IndustrySocial, brand: BrandProfile, brand_path: Path
) -> IndustrySocial:
    """The industry rules with the brand's own occasion types and campaign plan.

    Health claim rules, term rules and sensitive areas always stay those of the industry.
    """
    overrides = brand.industry_overrides
    if overrides is None:
        return industry
    data = industry.model_dump()
    if overrides.occasion_types is not None:
        data["occasion_types"] = [o.model_dump() for o in overrides.occasion_types]
    if overrides.campaign_steps is not None:
        data["campaign_steps"] = [s.model_dump() for s in overrides.campaign_steps]
    try:
        return IndustrySocial.model_validate(data)
    except ValueError as error:
        raise ProfileError(
            f"Markenprofil '{brand_path}', Abschnitt industry_overrides: {error}"
        ) from error


def load_social_config(
    industry_path: Path | None = None, brand_path: Path | None = None
) -> SocialConfig:
    """Load the active industry and brand profile and check that they fit together."""
    industry_path = industry_path or active_profile_path()
    brand_path = brand_path or active_brand_path()
    industry = load_industry_social(industry_path)
    brand = load_brand_profile(brand_path)
    industry_key = industry_path.stem
    if brand.industry != industry_key:
        raise ProfileError(
            f"Markenprofil '{brand_path}' gehört zur Branche '{brand.industry}', "
            f"aktiv ist das Branchenprofil '{industry_key}'"
        )
    industry = apply_brand_overrides(industry, brand, brand_path)
    config = SocialConfig(
        industry_key=industry_key, industry=industry, brand=brand, brand_dir=brand_path.parent
    )
    if config.logo_path is not None and not config.logo_path.is_file():
        raise ProfileError(
            f"Markenprofil '{brand_path}': Logo-Datei '{config.logo_path.name}' fehlt "
            "(erwartet neben dem Markenprofil)"
        )
    return config

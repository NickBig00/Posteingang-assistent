"""Web routes of the inbox module (start page `/`, detail views under `/items/`)."""

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from sqlmodel import Session, col, select

from app.core.approval import DECISION_LABELS, ReviewDecision
from app.core.audit import audit_outputs
from app.core.auth import current_user
from app.core.db import get_session
from app.core.llm.factory import get_provider
from app.core.profiles import active_profile_key
from app.core.retention import retention_days
from app.core.storage import get_storage_dir
from app.core.web import NavEntry, module_templates, require_demo_features
from app.inbox.ingest.imap import (
    ALLOWED_MAILBOX_NAMES,
    ImapConfig,
    ImapNotConfiguredError,
    fetch_all_mailboxes,
    imap_configs_from_env,
    mailbox_label,
    report_lines,
)
from app.inbox.ingest.normalize import SUPPORTED_SUFFIXES, UnsupportedFileTypeError
from app.inbox.ingest.service import (
    MAX_UPLOAD_BYTES,
    import_samples,
    ingest_file,
    samples_dir_for,
)
from app.inbox.llm.client import LLMClient
from app.inbox.models import (
    STATUS_LABELS,
    STATUS_TONES,
    Classification,
    InboxItem,
    ItemSource,
    ItemStatus,
    RuleResult,
)
from app.inbox.pipeline import process_new_items
from app.inbox.profiles import CategorySpec, Profile, load_active_profile
from app.inbox.relevance import (
    RELEVANCE_LABELS,
    RELEVANCE_ORDER,
    RELEVANCE_TONES,
    Assessment,
    Relevance,
    assess_item,
    in_advertising_view,
    local_today,
)
from app.inbox.retention import delete_item
from app.inbox.review import (
    ItemDetails,
    ReviewNotAllowedError,
    audit_trail,
    execute_item,
    final_text,
    load_details,
    reopen_item,
    reprocess_item,
    review_item,
    traffic_light,
)
from app.inbox.rules import validate_profile_rules

TEMPLATES_DIR = Path(__file__).parent / "templates"


NAV_ENTRY = NavEntry(
    module="inbox", label="Posteingang", path="/inbox", icon="inbox", prefixes=("/items",)
)

router = APIRouter()
templates = module_templates(TEMPLATES_DIR, NAV_ENTRY.module)
templates.env.globals["status_labels"] = STATUS_LABELS
templates.env.globals["status_tones"] = STATUS_TONES
templates.env.globals["decision_labels"] = DECISION_LABELS
templates.env.globals["mailbox_label"] = mailbox_label
templates.env.globals["relevance_labels"] = RELEVANCE_LABELS
templates.env.globals["relevance_tones"] = RELEVANCE_TONES


def get_samples_dir() -> Path:
    return samples_dir_for(active_profile_key())


def get_llm_client() -> LLMClient:
    return LLMClient(get_provider())


def get_today() -> date:
    """Today in local time; relevance of deadlines is measured against it."""
    return local_today()


def get_profile() -> Profile:
    profile = load_active_profile()
    validate_profile_rules(profile)
    return profile


@dataclass(frozen=True)
class MailboxSetup:
    """Configured mailboxes, or why the configuration is unusable (shown on fetch)."""

    configs: tuple[ImapConfig, ...] = ()
    error: str | None = None

    @property
    def enabled(self) -> bool:
        return bool(self.configs) or self.error is not None


def get_mailbox_setup() -> MailboxSetup:
    try:
        return MailboxSetup(configs=tuple(imap_configs_from_env()))
    except ImapNotConfiguredError as error:
        return MailboxSetup(error=str(error))


SessionDep = Annotated[Session, Depends(get_session)]
UserDep = Annotated[str, Depends(current_user)]
MailboxDep = Annotated[MailboxSetup, Depends(get_mailbox_setup)]
ClientDep = Annotated[LLMClient, Depends(get_llm_client)]
ProfileDep = Annotated[Profile, Depends(get_profile)]
StorageDep = Annotated[Path, Depends(get_storage_dir)]
SamplesDep = Annotated[Path, Depends(get_samples_dir)]
TodayDep = Annotated[date, Depends(get_today)]


def parse_status_filter(raw: str | None) -> list[ItemStatus]:
    """`?status=new,processed` → statuses; unknown values are ignored."""
    values = {v.strip() for v in (raw or "").split(",") if v.strip()}
    return [status for status in ItemStatus if status.value in values]


def parse_mailbox_filter(raw: str | None) -> str | None:
    """`?mailbox=info` → "info"; anything that is not an approved mailbox name is ignored."""
    value = (raw or "").strip().lower()
    return value if value in ALLOWED_MAILBOX_NAMES else None


def parse_relevance_filter(raw: str | None) -> Relevance | None:
    """`?relevanz=heute` → Relevance.TODAY; unknown values are ignored."""
    value = (raw or "").strip().lower()
    return next((r for r in Relevance if r.value == value), None)


def parse_category_filter(raw: str | None, profile: Profile) -> str | None:
    """`?kategorie=finanzen` → "finanzen" if the profile knows the category."""
    value = (raw or "").strip().lower()
    return value if profile.category(value) is not None else None


ADVERTISING_VIEW = "werbung"


@dataclass(frozen=True)
class InboxRow:
    """One line of the inbox list with its category (AI) and relevance (computed)."""

    item: InboxItem
    classification: Classification | None
    light: str | None
    category: CategorySpec | None
    subcategory_label: str | None
    assessment: Assessment | None
    advertising: bool


def inbox_row(
    item: InboxItem,
    classification: Classification | None,
    light: str | None,
    profile: Profile,
    today: date,
) -> InboxRow:
    category, assessment = assess_item(item, classification, profile, today)
    sub_label = None
    if category is not None and classification and classification.subcategory:
        sub_label = next(
            (s.label for s in category.subcategories if s.key == classification.subcategory),
            None,
        )
    return InboxRow(
        item=item,
        classification=classification,
        light=light,
        category=category,
        subcategory_label=sub_label,
        assessment=assessment,
        advertising=in_advertising_view(category, assessment),
    )


def _inbox_items(
    session: Session,
    profile: Profile,
    today: date,
    statuses: list[ItemStatus] | None = None,
    mailbox: str | None = None,
) -> list[InboxRow]:
    statement = (
        select(InboxItem, Classification)
        .join(Classification, isouter=True)
        .order_by(InboxItem.id.desc())  # type: ignore[union-attr]
    )
    if statuses:
        statement = statement.where(col(InboxItem.status).in_(statuses))
    if mailbox:
        statement = statement.where(InboxItem.mailbox == mailbox)
    rules: dict[int, list[RuleResult]] = {}
    for result in session.exec(select(RuleResult)).all():
        rules.setdefault(result.item_id, []).append(result)
    return [
        inbox_row(item, classification, traffic_light(rules.get(item.id or 0, [])), profile, today)
        for item, classification in session.exec(statement).all()
    ]


@dataclass(frozen=True)
class ListView:
    """Rows of the selected view plus the counts for the view and relevance switches."""

    rows: list[InboxRow]
    advertising_count: int
    relevance_counts: dict[Relevance, int]


def select_view(
    rows: list[InboxRow],
    advertising_view: bool,
    relevance: Relevance | None,
    category: str | None,
) -> ListView:
    """Split off advertising (own view, nothing is deleted or moved) and apply filters."""
    advertising_count = sum(row.advertising for row in rows)
    in_view = [row for row in rows if row.advertising == advertising_view]
    if category:
        in_view = [row for row in in_view if row.category and row.category.key == category]
    counts = dict.fromkeys(RELEVANCE_ORDER, 0)
    for row in in_view:
        if row.assessment is not None:
            counts[row.assessment.relevance] += 1
    if relevance is not None:
        in_view = [
            row for row in in_view if row.assessment and row.assessment.relevance == relevance
        ]
    return ListView(in_view, advertising_count, counts)


def filter_url(params: dict[str, str], **changes: str) -> str:
    """`/inbox` with the current filters, some of them changed ("" removes a filter)."""
    merged = {**params, **changes}
    query = "&".join(f"{key}={value}" for key, value in merged.items() if value)
    return "/inbox" + (f"?{query}" if query else "")


def _mailbox_options(session: Session, mailboxes: MailboxSetup) -> list[str]:
    """Mailboxes for the filter: configured ones plus those that delivered items."""
    stored = session.exec(
        select(InboxItem.mailbox).where(col(InboxItem.mailbox).is_not(None)).distinct()
    ).all()
    names = {c.name for c in mailboxes.configs} | {n for n in stored if n}
    return sorted(names)


def _render_inbox(
    request: Request, session: Session, message: str | None = None, error: bool = False
) -> HTMLResponse:
    rows = _inbox_items(session, get_profile(), get_today())
    view = select_view(rows, advertising_view=False, relevance=None, category=None)
    return templates.TemplateResponse(
        request,
        "_inbox.html",
        {"items": view.rows, "message": message, "error": error},
    )


@router.get("/inbox", response_class=HTMLResponse)
def index(
    request: Request,
    session: SessionDep,
    mailboxes: MailboxDep,
    profile: ProfileDep,
    today: TodayDep,
    status: str | None = None,
    mailbox: str | None = None,
    relevanz: str | None = None,
    kategorie: str | None = None,
    ansicht: str | None = None,
) -> HTMLResponse:
    """Render the inbox list, filtered by status, mailbox, relevance and category.

    Advertising and newsletters are shown in their own view (`?ansicht=werbung`).
    """
    statuses = parse_status_filter(status)
    mailbox_filter = parse_mailbox_filter(mailbox)
    relevance_filter = parse_relevance_filter(relevanz)
    category_filter = parse_category_filter(kategorie, profile)
    advertising_view = (ansicht or "").strip().lower() == ADVERTISING_VIEW
    rows = _inbox_items(session, profile, today, statuses, mailbox_filter)
    view = select_view(rows, advertising_view, relevance_filter, category_filter)
    params = {
        "status": ",".join(s.value for s in statuses),
        "mailbox": mailbox_filter or "",
        "relevanz": relevance_filter.value if relevance_filter else "",
        "kategorie": category_filter or "",
        "ansicht": ADVERTISING_VIEW if advertising_view else "",
    }
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "items": view.rows,
            "view": view,
            "advertising_view": advertising_view,
            "relevance_filter": relevance_filter,
            "category_filter": category_filter,
            "categories": [c for c in profile.categories if not c.advertising],
            "has_advertising": any(c.advertising for c in profile.categories),
            "filter_params": params,
            "filter_url": lambda **changes: filter_url(params, **changes),
            "status_filter": statuses,
            "status_param": ",".join(s.value for s in statuses),
            "mailbox_filter": mailbox_filter,
            "mailbox_options": _mailbox_options(session, mailboxes),
            "message": None,
            "error": False,
            "accepted_suffixes": ",".join(sorted(SUPPORTED_SUFFIXES)),
            "retention_days": retention_days(),
            "imap_enabled": mailboxes.enabled,
        },
    )


@router.post(
    "/samples/import", response_class=HTMLResponse, dependencies=[Depends(require_demo_features)]
)
def import_sample_data(
    request: Request, session: SessionDep, samples_dir: SamplesDep, raw_dir: StorageDep
) -> HTMLResponse:
    """Demo mode: import all synthetic sample files."""
    summary = import_samples(session, samples_dir, raw_dir)
    message = (
        f"{summary.imported} Beispiel-Eingänge importiert, {summary.skipped} bereits vorhanden."
    )
    return _render_inbox(request, session, message)


@router.post("/items/upload", response_class=HTMLResponse)
async def upload_item(
    request: Request, session: SessionDep, raw_dir: StorageDep, file: UploadFile
) -> HTMLResponse:
    """Upload a single .eml, PDF, PNG or JPG file."""
    content = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        return _render_inbox(request, session, "Datei ist zu groß (max. 10 MB).", error=True)
    try:
        result = ingest_file(
            session, file.filename or "upload", content, ItemSource.UPLOAD, raw_dir
        )
    except UnsupportedFileTypeError:
        message = "Dateityp nicht unterstützt. Erlaubt: .eml, .pdf, .png, .jpg"
        return _render_inbox(request, session, message, error=True)
    message = "Datei hochgeladen." if result.created else "Datei ist bereits im Posteingang."
    return _render_inbox(request, session, message)


@router.post("/items/process", response_class=HTMLResponse)
def process_items(
    request: Request, session: SessionDep, client: ClientDep, profile: ProfileDep
) -> HTMLResponse:
    """Classify and extract all new items. Nothing is executed or sent."""
    results = process_new_items(session, profile, client)
    review = sum(r.status == "needs_manual_review" for r in results)
    message = f"{len(results)} Eingänge verarbeitet, davon {review} zur manuellen Prüfung."
    return _render_inbox(request, session, message)


def _details_or_404(session: Session, item_id: int) -> ItemDetails:
    details = load_details(session, item_id)
    if details is None:
        raise HTTPException(status_code=404, detail="Eingang nicht gefunden")
    return details


def _render_detail(
    request: Request, session: Session, item_id: int, error: str | None = None, status: int = 200
) -> HTMLResponse:
    details = _details_or_404(session, item_id)
    row = inbox_row(
        details.item, details.classification, details.traffic_light, get_profile(), get_today()
    )
    return templates.TemplateResponse(
        request,
        "detail.html",
        {
            "d": details,
            "row": row,
            "error": error,
            "final_text": final_text(session, details.item),
        },
        status_code=status,
    )


@router.get("/items/{item_id}", response_class=HTMLResponse)
def item_detail(request: Request, session: SessionDep, item_id: int) -> HTMLResponse:
    """Detail view: original left, fields, rule results and suggestion right."""
    return _render_detail(request, session, item_id)


@router.get("/items/{item_id}/audit", response_class=HTMLResponse)
def item_audit(request: Request, session: SessionDep, item_id: int) -> HTMLResponse:
    """Chronological trail of all AI steps for one item."""
    details = _details_or_404(session, item_id)
    entries = audit_trail(session, item_id)
    outputs = audit_outputs(session, [e.id for e in entries if e.id is not None])
    return templates.TemplateResponse(
        request, "audit.html", {"item": details.item, "entries": entries, "outputs": outputs}
    )


@router.post("/items/{item_id}/review", response_model=None)
def item_review(
    request: Request,
    session: SessionDep,
    user: UserDep,
    item_id: int,
    decision: Annotated[ReviewDecision, Form()],
    edited_text: Annotated[str | None, Form()] = None,
) -> HTMLResponse | RedirectResponse:
    """Human decision: approve (optionally with edited text) or reject."""
    item = _details_or_404(session, item_id).item
    try:
        review_item(session, item, decision, edited_text, reviewer=user)
    except ReviewNotAllowedError as error:
        return _render_detail(request, session, item_id, str(error), status=409)
    return RedirectResponse(f"/items/{item_id}", status_code=303)


@router.post("/items/{item_id}/execute", response_model=None)
def item_execute(
    request: Request, session: SessionDep, item_id: int
) -> HTMLResponse | RedirectResponse:
    """Demo execution after approval: set status to done (reply becomes exportable)."""
    item = _details_or_404(session, item_id).item
    try:
        execute_item(session, item)
    except ReviewNotAllowedError as error:
        return _render_detail(request, session, item_id, str(error), status=409)
    return RedirectResponse(f"/items/{item_id}", status_code=303)


@router.get("/items/{item_id}/export", response_class=PlainTextResponse)
def item_export(session: SessionDep, item_id: int) -> PlainTextResponse:
    """Download the released reply text – only for executed (approved) items."""
    item = _details_or_404(session, item_id).item
    if item.status != ItemStatus.DONE:
        raise HTTPException(status_code=409, detail="Export erst nach Freigabe und Ausführung")
    text = final_text(session, item)
    if not text:
        raise HTTPException(status_code=404, detail="Kein Antworttext vorhanden")
    return PlainTextResponse(
        text, headers={"Content-Disposition": f'attachment; filename="antwort-{item_id}.txt"'}
    )


@router.post("/items/{item_id}/delete")
def item_delete(session: SessionDep, item_id: int) -> RedirectResponse:
    """Delete an item with all content; the audit trail keeps only hashes and metadata."""
    if not delete_item(session, item_id):
        raise HTTPException(status_code=404, detail="Eingang nicht gefunden")
    return RedirectResponse("/inbox", status_code=303)


@router.post("/mail/fetch", response_class=HTMLResponse)
def mail_fetch(
    request: Request, session: SessionDep, raw_dir: StorageDep, mailboxes: MailboxDep
) -> HTMLResponse:
    """Fetch new messages from every configured mailbox without changing them (M14, M15)."""
    if mailboxes.error:
        return _render_inbox(request, session, mailboxes.error, error=True)
    if not mailboxes.configs:
        return _render_inbox(request, session, "Kein IMAP-Postfach konfiguriert.", error=True)
    report = fetch_all_mailboxes(session, list(mailboxes.configs), raw_dir)
    message = "Postfächer abgerufen – " + "; ".join(report_lines(report))
    return _render_inbox(request, session, message, error=bool(report.failed))


_ORIGINAL_MEDIA_TYPES = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".eml": "text/plain; charset=utf-8",
}


@router.get("/items/{item_id}/original", response_model=None)
def item_original(session: SessionDep, item_id: int) -> Response:
    """The stored original file, e.g. to compare an OCR transcription with the image."""
    item = _details_or_404(session, item_id).item
    path = Path(item.raw_content_ref)
    media_type = _ORIGINAL_MEDIA_TYPES.get(path.suffix.lower())
    if media_type is None or not path.is_file():
        raise HTTPException(status_code=404, detail="Originaldatei nicht vorhanden")
    return Response(
        path.read_bytes(),
        media_type=media_type,
        headers={"Content-Disposition": "inline", "X-Content-Type-Options": "nosniff"},
    )


@router.post("/items/{item_id}/reprocess", response_model=None)
def item_reprocess(
    request: Request,
    session: SessionDep,
    client: ClientDep,
    profile: ProfileDep,
    user: UserDep,
    item_id: int,
) -> HTMLResponse | RedirectResponse:
    """Run the AI pipeline again for an item in manual review (recorded in the audit trail)."""
    item = _details_or_404(session, item_id).item
    try:
        reprocess_item(session, item, profile, client, actor=user)
    except ReviewNotAllowedError as error:
        return _render_detail(request, session, item_id, str(error), status=409)
    return RedirectResponse(f"/items/{item_id}", status_code=303)


@router.post("/items/{item_id}/reopen", response_model=None)
def item_reopen(
    request: Request, session: SessionDep, user: UserDep, item_id: int
) -> HTMLResponse | RedirectResponse:
    """Reopen a rejected item for a new decision (recorded in the audit trail)."""
    item = _details_or_404(session, item_id).item
    try:
        reopen_item(session, item, actor=user)
    except ReviewNotAllowedError as error:
        return _render_detail(request, session, item_id, str(error), status=409)
    return RedirectResponse(f"/items/{item_id}", status_code=303)

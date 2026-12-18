"""Web routes of the inbox module (start page `/`, detail views under `/items/`)."""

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
    ImapConfig,
    ImapFetchError,
    ImapNotConfiguredError,
    fetch_new_mail,
    imap_config_from_env,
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
from app.inbox.profiles import Profile, load_active_profile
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


def get_samples_dir() -> Path:
    return samples_dir_for(active_profile_key())


def get_llm_client() -> LLMClient:
    return LLMClient(get_provider())


def get_profile() -> Profile:
    profile = load_active_profile()
    validate_profile_rules(profile)
    return profile


def get_imap_config() -> ImapConfig | None:
    try:
        return imap_config_from_env()
    except ImapNotConfiguredError:
        return None


SessionDep = Annotated[Session, Depends(get_session)]
UserDep = Annotated[str, Depends(current_user)]
ImapDep = Annotated[ImapConfig | None, Depends(get_imap_config)]
ClientDep = Annotated[LLMClient, Depends(get_llm_client)]
ProfileDep = Annotated[Profile, Depends(get_profile)]
StorageDep = Annotated[Path, Depends(get_storage_dir)]
SamplesDep = Annotated[Path, Depends(get_samples_dir)]


def parse_status_filter(raw: str | None) -> list[ItemStatus]:
    """`?status=new,processed` → statuses; unknown values are ignored."""
    values = {v.strip() for v in (raw or "").split(",") if v.strip()}
    return [status for status in ItemStatus if status.value in values]


def _inbox_items(
    session: Session, statuses: list[ItemStatus] | None = None
) -> list[tuple[InboxItem, Classification | None, str | None]]:
    statement = (
        select(InboxItem, Classification)
        .join(Classification, isouter=True)
        .order_by(InboxItem.id.desc())  # type: ignore[union-attr]
    )
    if statuses:
        statement = statement.where(col(InboxItem.status).in_(statuses))
    rules: dict[int, list[RuleResult]] = {}
    for result in session.exec(select(RuleResult)).all():
        rules.setdefault(result.item_id, []).append(result)
    return [
        (item, classification, traffic_light(rules.get(item.id or 0, [])))
        for item, classification in session.exec(statement).all()
    ]


def _render_inbox(
    request: Request, session: Session, message: str | None = None, error: bool = False
) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "_inbox.html",
        {"items": _inbox_items(session), "message": message, "error": error},
    )


@router.get("/inbox", response_class=HTMLResponse)
def index(
    request: Request, session: SessionDep, imap: ImapDep, status: str | None = None
) -> HTMLResponse:
    """Render the inbox list, optionally filtered by status (links from the overview)."""
    statuses = parse_status_filter(status)
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "items": _inbox_items(session, statuses),
            "status_filter": statuses,
            "message": None,
            "error": False,
            "accepted_suffixes": ",".join(sorted(SUPPORTED_SUFFIXES)),
            "retention_days": retention_days(),
            "imap_enabled": imap is not None,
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
    return templates.TemplateResponse(
        request,
        "detail.html",
        {"d": details, "error": error, "final_text": final_text(session, details.item)},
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
    request: Request, session: SessionDep, raw_dir: StorageDep, imap: ImapDep
) -> HTMLResponse:
    """Fetch new messages from the configured mailbox without changing it (M14)."""
    if imap is None:
        return _render_inbox(request, session, "Kein IMAP-Postfach konfiguriert.", error=True)
    try:
        summary = fetch_new_mail(session, imap, raw_dir)
    except ImapFetchError as error:
        return _render_inbox(request, session, str(error), error=True)
    message = f"{summary.imported} neue E-Mails abgerufen"
    if summary.duplicates or summary.skipped:
        message += f" ({summary.duplicates} bereits vorhanden, {summary.skipped} übersprungen)"
    return _render_inbox(request, session, message + ".")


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

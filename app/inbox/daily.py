"""Daily overview over all connected mailboxes (ROADMAP M20).

Every figure links to the inbox list with exactly the filters that produce it, and is
computed with the same functions as that list (`app.inbox.triage`), so the overview and
the list always agree. Only open items count (finished items have no relevance).
"""

from dataclasses import dataclass
from datetime import date

from app.inbox.relevance import RELEVANCE_ORDER, Relevance
from app.inbox.responsibility import Responsible
from app.inbox.triage import NO_MAILBOX, InboxRow, select_view

LIST_PATH = "/inbox"


@dataclass(frozen=True)
class Figure:
    count: int
    href: str


@dataclass(frozen=True)
class FigureRow:
    """One line of a table: a label and one figure per relevance level."""

    key: str
    cells: dict[Relevance, Figure]


@dataclass(frozen=True)
class DailyOverview:
    day: date
    totals: dict[Relevance, Figure]
    by_mailbox: list[FigureRow]
    by_responsible: list[FigureRow]
    advertising: Figure
    # Items for today (main view), owner first, oldest first.
    today_rows: list[InboxRow]


def list_href(**params: str) -> str:
    query = "&".join(f"{key}={value}" for key, value in params.items() if value)
    return LIST_PATH + (f"?{query}" if query else "")


def _row_figures(rows: list[InboxRow], key: str, **params: str) -> FigureRow:
    view = select_view(rows, advertising_view=False, relevance=None, category=None)
    return FigureRow(
        key=key,
        cells={
            r: Figure(view.relevance_counts[r], list_href(**params, relevanz=r.value))
            for r in RELEVANCE_ORDER
        },
    )


def daily_overview(rows: list[InboxRow], day: date, mailboxes: list[str]) -> DailyOverview:
    """Figures for all mailboxes, per mailbox and per responsibility.

    `rows` are all items (unfiltered list); `mailboxes` the mailbox names to show (configured
    ones and those that delivered items). Items without a mailbox (uploads) get their own
    line if there are any.
    """
    main = select_view(rows, advertising_view=False, relevance=None, category=None)
    totals = {
        r: Figure(main.relevance_counts[r], list_href(relevanz=r.value)) for r in RELEVANCE_ORDER
    }
    names = list(mailboxes)
    if any(row.item.mailbox is None and row.assessment is not None for row in rows):
        names.append(NO_MAILBOX)
    by_mailbox = [
        _row_figures(
            [row for row in rows if (row.item.mailbox or NO_MAILBOX) == name],
            name,
            mailbox=name,
        )
        for name in names
    ]
    by_responsible = [
        _row_figures(
            [
                row
                for row in rows
                if row.responsibility and row.responsibility.responsible == responsible
            ],
            responsible.value,
            zustaendig=responsible.value,
        )
        for responsible in Responsible
    ]
    today_rows = sorted(
        (
            row
            for row in main.rows
            if row.assessment and row.assessment.relevance == Relevance.TODAY
        ),
        key=lambda row: (
            row.responsibility.responsible != Responsible.OWNER if row.responsibility else True,
            row.item.received_at,
            row.item.id or 0,
        ),
    )
    return DailyOverview(
        day=day,
        totals=totals,
        by_mailbox=by_mailbox,
        by_responsible=by_responsible,
        advertising=Figure(main.advertising_count, list_href(ansicht="werbung")),
        today_rows=today_rows,
    )

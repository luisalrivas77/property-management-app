"""Emergency Folder (Notfallordner): summary query, notes persistence and German A4 PDF export.

Privacy & security rules:
- Account rows never read `*_hmac` columns; only masked IBANs / external refs leave the table.
- Wallet rows read ONLY `account_id`, `chain`, `address_masked`, `label` (NEVER plaintext
  `wallet_address.address` or `address_hmac`).
- Erased tenants (`erased_at IS NOT NULL`) and ended/future tenancies are excluded.
- Audit event `workspace.emergency_folder_updated` records changed field names only, never raw
  contacts or notes text.
"""

import io
from collections import defaultdict
from datetime import date
from decimal import Decimal
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy import Connection, exists, or_, select, update

from hausbuch.db.tables import account as account_table
from hausbuch.db.tables import account_extra_iban as extra_iban_table
from hausbuch.db.tables import household_scenario as scenario_table
from hausbuch.db.tables import loan as loan_table
from hausbuch.db.tables import property_ as property_table
from hausbuch.db.tables import tenancy as tenancy_table
from hausbuch.db.tables import tenancy_tenant as tenancy_tenant_table
from hausbuch.db.tables import tenant as tenant_table
from hausbuch.db.tables import unit as unit_table
from hausbuch.db.tables import wallet_address as wallet_address_table
from hausbuch.db.tables import workspace as workspace_table
from hausbuch.rules.categories import CATEGORY_LABEL
from hausbuch.schemas.emergency_folder import (
    EmergencyAccountItem,
    EmergencyContractItem,
    EmergencyFolderField,
    EmergencyFolderSummary,
    EmergencyFolderUpdated,
    EmergencyLoanItem,
    EmergencyPropertyItem,
    EmergencyTenantContact,
    EmergencyWalletItem,
)
from hausbuch.schemas.enums import AccountKind, AccountPurpose
from hausbuch.schemas.events import EventType
from hausbuch.schemas.plan import HouseholdLevers

from .context import CommandContext
from .events import append_event
from .household_scenarios import default_scenario

_BANK_KINDS = frozenset(
    {AccountKind.BANK_CURRENT, AccountKind.BANK_SAVINGS, AccountKind.CREDIT_CARD}
)
_CRYPTO_KINDS = frozenset({AccountKind.EXCHANGE, AccountKind.WALLET})

_KIND_LABEL = {
    AccountKind.BANK_CURRENT: "Girokonto",
    AccountKind.BANK_SAVINGS: "Sparkonto / Tagesgeld",
    AccountKind.CREDIT_CARD: "Kreditkarte",
    AccountKind.DEPOT: "Depot",
    AccountKind.EXCHANGE: "Börse (Krypto)",
    AccountKind.WALLET: "Krypto-Wallet",
}
_PURPOSE_LABEL = {
    AccountPurpose.RENTAL: "Vermietung",
    AccountPurpose.PRIVATE: "Privat",
}
_CHAIN_LABEL = {
    "bitcoin": "Bitcoin",
    "ethereum": "Ethereum",
    "arbitrum": "Arbitrum",
    "bsc": "BNB Smart Chain",
    "solana": "Solana",
    "hyperevm": "HyperEVM",
}


def _latest_in_force_scenario_levers(conn: Connection) -> HouseholdLevers | None:
    """Default in-force scenario levers, else newest in-force scenario levers if no default."""
    default = default_scenario(conn)
    if default is not None:
        return default.levers
    later = scenario_table.alias("later")
    row = conn.execute(
        select(scenario_table.c.levers)
        .where(
            scenario_table.c.withdrawn.is_(False),
            ~exists().where(later.c.supersedes_id == scenario_table.c.id),
        )
        .order_by(scenario_table.c.created_at.desc(), scenario_table.c.id)
        .limit(1)
    ).one_or_none()
    if row is None:
        return None
    return HouseholdLevers.model_validate(row.levers)


def get_emergency_folder(conn: Connection, today: date) -> EmergencyFolderSummary:
    """Read the current workspace's masked Emergency Folder overview for `today`."""
    ws = conn.execute(
        select(
            workspace_table.c.name,
            workspace_table.c.emergency_contacts,
            workspace_table.c.emergency_notes,
        )
    ).one()

    account_rows = conn.execute(
        select(
            account_table.c.id,
            account_table.c.label,
            account_table.c.bank,
            account_table.c.kind,
            account_table.c.purpose,
            account_table.c.provider,
            account_table.c.iban_masked,
            account_table.c.external_ref_masked,
            account_table.c.payment_iban_masked,
        ).order_by(account_table.c.kind, account_table.c.label, account_table.c.id)
    ).all()

    extra_rows = conn.execute(
        select(extra_iban_table.c.account_id, extra_iban_table.c.iban_masked)
        .where(extra_iban_table.c.removed_at.is_(None))
        .order_by(extra_iban_table.c.created_at, extra_iban_table.c.id)
    ).all()
    extras_by_account: dict = defaultdict(list)
    for row in extra_rows:
        if row.iban_masked:
            extras_by_account[row.account_id].append(row.iban_masked)

    accounts: list[EmergencyAccountItem] = []
    accounts_by_id: dict = {}
    for row in account_rows:
        candidates = (row.iban_masked, row.external_ref_masked, row.payment_iban_masked)
        identifier_masked = next((val for val in candidates if val), None)
        item = EmergencyAccountItem(
            id=row.id,
            label=row.label,
            bank=row.bank,
            kind=AccountKind(row.kind),
            purpose=AccountPurpose(row.purpose),
            provider=row.provider,
            identifier_masked=identifier_masked,
            extra_ibans_masked=extras_by_account.get(row.id, []),
        )
        accounts.append(item)
        accounts_by_id[row.id] = item

    # SECURITY: select ONLY masked/non-secret columns; never wallet_address.address or address_hmac.
    wallet_rows = conn.execute(
        select(
            wallet_address_table.c.account_id,
            wallet_address_table.c.chain,
            wallet_address_table.c.address_masked,
            wallet_address_table.c.label,
        )
        .where(wallet_address_table.c.active.is_(True))
        .order_by(
            wallet_address_table.c.account_id,
            wallet_address_table.c.chain,
            wallet_address_table.c.label,
            wallet_address_table.c.id,
        )
    ).all()
    wallets: list[EmergencyWalletItem] = []
    for row in wallet_rows:
        acct = accounts_by_id.get(row.account_id)
        if acct is None:
            continue
        wallets.append(
            EmergencyWalletItem(
                account_id=row.account_id,
                account_label=acct.label,
                provider=acct.provider,
                chain=row.chain,
                address_masked=row.address_masked,
                label=row.label,
            )
        )
    wallets.sort(
        key=lambda w: (
            w.account_label.casefold(),
            w.chain,
            (w.label or "").casefold(),
            w.address_masked,
        )
    )

    prop_rows = conn.execute(
        select(
            property_table.c.id,
            property_table.c.label,
            property_table.c.street,
            property_table.c.house_number,
            property_table.c.postal_code,
            property_table.c.city,
        )
        .where(property_table.c.ownership_ended_on.is_(None))
        .order_by(property_table.c.label, property_table.c.id)
    ).all()

    units_by_prop: dict = defaultdict(list)
    tenants_by_prop: dict = defaultdict(list)
    loans_by_prop: dict = defaultdict(list)

    if prop_rows:
        prop_ids = [r.id for r in prop_rows]

        unit_rows = conn.execute(
            select(unit_table.c.property_id, unit_table.c.label)
            .where(unit_table.c.property_id.in_(prop_ids))
            .order_by(unit_table.c.label, unit_table.c.id)
        ).all()
        for row in unit_rows:
            units_by_prop[row.property_id].append(row.label)

        loan_rows = conn.execute(
            select(
                loan_table.c.id,
                loan_table.c.property_id,
                loan_table.c.lender,
                loan_table.c.contract_number,
                loan_table.c.principal,
                loan_table.c.nominal_rate,
                loan_table.c.monthly_payment,
                loan_table.c.fixed_until,
                loan_table.c.account_iban_masked,
            )
            .where(loan_table.c.property_id.in_(prop_ids))
            .order_by(loan_table.c.lender, loan_table.c.contract_number, loan_table.c.id)
        ).all()
        for row in loan_rows:
            loans_by_prop[row.property_id].append(
                EmergencyLoanItem(
                    id=row.id,
                    lender=row.lender,
                    contract_number=row.contract_number,
                    principal=row.principal,
                    nominal_rate=row.nominal_rate,
                    monthly_payment=row.monthly_payment,
                    fixed_until=row.fixed_until,
                    account_iban_masked=row.account_iban_masked,
                )
            )

        tenant_rows = conn.execute(
            select(
                unit_table.c.property_id,
                tenant_table.c.id.label("tenant_id"),
                tenant_table.c.full_name,
                tenant_table.c.email,
                tenant_table.c.phone,
            )
            .select_from(
                tenancy_table.join(unit_table, unit_table.c.id == tenancy_table.c.unit_id)
                .join(
                    tenancy_tenant_table,
                    tenancy_tenant_table.c.tenancy_id == tenancy_table.c.id,
                )
                .join(tenant_table, tenant_table.c.id == tenancy_tenant_table.c.tenant_id)
            )
            .where(
                unit_table.c.property_id.in_(prop_ids),
                tenancy_table.c.start_date <= today,
                or_(tenancy_table.c.end_date.is_(None), tenancy_table.c.end_date >= today),
                tenant_table.c.erased_at.is_(None),
                tenant_table.c.full_name.is_not(None),
            )
            .order_by(
                unit_table.c.label,
                tenancy_tenant_table.c.role,
                tenant_table.c.full_name,
                tenant_table.c.id,
            )
        ).all()
        seen_tenants_by_prop: dict = defaultdict(set)
        for row in tenant_rows:
            if row.tenant_id in seen_tenants_by_prop[row.property_id]:
                continue
            seen_tenants_by_prop[row.property_id].add(row.tenant_id)
            tenants_by_prop[row.property_id].append(
                EmergencyTenantContact(
                    full_name=row.full_name,
                    email=row.email,
                    phone=row.phone,
                )
            )

    properties = [
        EmergencyPropertyItem(
            id=row.id,
            label=row.label,
            address=f"{row.street} {row.house_number}, {row.postal_code} {row.city}",
            units=units_by_prop.get(row.id, []),
            active_tenants=tenants_by_prop.get(row.id, []),
            loans=loans_by_prop.get(row.id, []),
        )
        for row in prop_rows
    ]

    contracts: list[EmergencyContractItem] = []
    levers = _latest_in_force_scenario_levers(conn)
    if levers is not None and levers.budget is not None:
        kept = [f for f in levers.budget.fixed if not f.cancelled]
        kept.sort(key=lambda f: (-f.monthly, f.label.casefold(), f.label))
        contracts = [
            EmergencyContractItem(
                category=CATEGORY_LABEL.get(f.category, f.category.value),
                label=f.label,
                monthly=f.monthly,
            )
            for f in kept
        ]

    bank_accounts_count = sum(1 for a in accounts if a.kind in _BANK_KINDS)
    depots_count = sum(1 for a in accounts if a.kind is AccountKind.DEPOT)
    crypto_accounts_count = sum(1 for a in accounts if a.kind in _CRYPTO_KINDS)
    properties_count = len(properties)
    loans_count = sum(len(p.loans) for p in properties)
    contracts_count = len(contracts)

    return EmergencyFolderSummary(
        generated_on=today,
        workspace_name=ws.name,
        accounts=accounts,
        wallets=wallets,
        properties=properties,
        contracts=contracts,
        emergency_contacts=ws.emergency_contacts or "",
        emergency_notes=ws.emergency_notes or "",
        bank_accounts_count=bank_accounts_count,
        depots_count=depots_count,
        crypto_accounts_count=crypto_accounts_count,
        properties_count=properties_count,
        loans_count=loans_count,
        contracts_count=contracts_count,
    )


def update_emergency_notes(
    ctx: CommandContext,
    today: date,
    *,
    emergency_contacts: str | None = None,
    emergency_notes: str | None = None,
) -> EmergencyFolderSummary:
    """Persist passed Emergency Folder text fields; empty strings clear to NULL.

    Appends one `workspace.emergency_folder_updated` event naming the changed fields (never
    their text) only when at least one value actually changed.
    """
    current = ctx.conn.execute(
        select(
            workspace_table.c.emergency_contacts,
            workspace_table.c.emergency_notes,
        )
        .where(workspace_table.c.id == ctx.workspace_id)
        .with_for_update()
    ).one()

    requested = {
        EmergencyFolderField.EMERGENCY_CONTACTS: emergency_contacts,
        EmergencyFolderField.EMERGENCY_NOTES: emergency_notes,
    }
    updates: dict[str, str | None] = {}
    changed_fields: list[EmergencyFolderField] = []
    for field, raw_value in requested.items():
        if raw_value is None:
            continue
        normalized = raw_value.strip() or None
        if getattr(current, field.value) != normalized:
            updates[field.value] = normalized
            changed_fields.append(field)

    if updates:
        ctx.conn.execute(
            update(workspace_table)
            .where(workspace_table.c.id == ctx.workspace_id)
            .values(**updates)
        )
        append_event(
            ctx,
            EventType.WORKSPACE_EMERGENCY_FOLDER_UPDATED,
            ctx.workspace_id,
            EmergencyFolderUpdated(fields=changed_fields),
        )

    return get_emergency_folder(ctx.conn, today)


# --- PDF Rendering ---------------------------------------------------------------------------

_ACCENT = colors.HexColor("#1f6f54")
_ACCENT_TINT = colors.HexColor("#e8f2ee")
_INK = colors.HexColor("#111111")
_MUTED = colors.HexColor("#555555")
_RULE = colors.HexColor("#cccccc")

_STYLES = getSampleStyleSheet()
_TITLE = ParagraphStyle(
    "ef-title",
    parent=_STYLES["Heading1"],
    fontName="Helvetica-Bold",
    fontSize=15,
    leading=18,
    textColor=_INK,
    spaceAfter=2,
)
_SUBTITLE = ParagraphStyle(
    "ef-subtitle",
    parent=_STYLES["BodyText"],
    fontName="Helvetica",
    fontSize=8.5,
    leading=11,
    textColor=_MUTED,
    spaceAfter=0,
)
_META = ParagraphStyle(
    "ef-meta",
    parent=_SUBTITLE,
    alignment=TA_RIGHT,
)
_H2 = ParagraphStyle(
    "ef-h2",
    parent=_STYLES["Heading2"],
    fontName="Helvetica-Bold",
    fontSize=10.5,
    leading=13,
    textColor=_ACCENT,
    spaceBefore=10,
    spaceAfter=4,
)
_H3 = ParagraphStyle(
    "ef-h3",
    parent=_STYLES["Heading3"],
    fontName="Helvetica-Bold",
    fontSize=9,
    leading=12,
    textColor=_INK,
    spaceBefore=6,
    spaceAfter=2,
)
_BODY = ParagraphStyle(
    "ef-body",
    parent=_STYLES["BodyText"],
    fontName="Helvetica",
    fontSize=8.5,
    leading=11.5,
    textColor=_INK,
)
_SMALL = ParagraphStyle(
    "ef-small",
    parent=_BODY,
    fontSize=8,
    leading=10.5,
    textColor=_MUTED,
)
_CELL = ParagraphStyle(
    "ef-cell",
    parent=_BODY,
    fontSize=8,
    leading=10,
)
_NUM = ParagraphStyle("ef-num", parent=_CELL, alignment=TA_RIGHT)
_TH = ParagraphStyle("ef-th", parent=_CELL, fontName="Helvetica-Bold", textColor=_ACCENT)
_TH_NUM = ParagraphStyle("ef-th-num", parent=_TH, alignment=TA_RIGHT)

_TABLE_STYLE = TableStyle(
    [
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BACKGROUND", (0, 0), (-1, 0), _ACCENT_TINT),
        ("LINEBELOW", (0, 0), (-1, 0), 0.75, _ACCENT),
        ("LINEBELOW", (0, 1), (-1, -1), 0.25, _RULE),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]
)


def _p(text: str, style: ParagraphStyle = _CELL) -> Paragraph:
    return Paragraph(escape(text), style)


def _multiline_p(text: str, style: ParagraphStyle = _BODY) -> Paragraph:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return Paragraph(escape(normalized).replace("\n", "<br/>"), style)


def _day(value: date | None) -> str:
    return "–" if value is None else value.strftime("%d.%m.%Y")


def _money(value: Decimal) -> str:
    formatted = f"{value:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
    return f"{formatted} €"


def _rate_pct(value: Decimal) -> str:
    pct = (value * Decimal("100")).quantize(Decimal("0.01"))
    return f"{format(pct, 'f').replace('.', ',')} %"


def _table(
    headers: list[str],
    rows: list[list[str]],
    widths: list[float],
    numeric: set[int] = frozenset(),
) -> Table:
    data = [
        [_p(h, _TH_NUM if i in numeric else _TH) for i, h in enumerate(headers)],
        *[
            [_p(cell, _NUM if i in numeric else _CELL) for i, cell in enumerate(row)]
            for row in rows
        ],
    ]
    tbl = Table(data, colWidths=widths, repeatRows=1)
    tbl.setStyle(_TABLE_STYLE)
    return tbl


def _masked_identifiers(account: EmergencyAccountItem) -> str:
    parts = [p for p in (account.identifier_masked, *account.extra_ibans_masked) if p]
    return ", ".join(parts) if parts else "–"


def render_emergency_folder_pdf(summary: EmergencyFolderSummary) -> bytes:
    """Render a deterministic, print-ready German A4 PDF of the Emergency Folder."""
    title = f"Notfallordner · {summary.workspace_name}"
    header_table = Table(
        [
            [
                [
                    _p(title, _TITLE),
                    _p(
                        "Vertraulich aufbewahren · Enthält keine PINs, Passwörter "
                        "oder Seed-Phrasen",
                        _SUBTITLE,
                    ),
                ],
                _p(f"Stand: {_day(summary.generated_on)} · Erstellt aus Hausbuch", _META),
            ]
        ],
        colWidths=[122 * mm, 58 * mm],
    )
    header_table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LINEBELOW", (0, 0), (-1, -1), 1.5, _ACCENT),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )

    story: list = [header_table, Spacer(1, 4)]

    # 1. Bankkonten & Kreditkarten
    story.append(_p("1. Bankkonten & Kreditkarten", _H2))
    bank_accounts = [a for a in summary.accounts if a.kind in _BANK_KINDS]
    if bank_accounts:
        story.append(
            _table(
                ["Konto", "Bank", "Kennung (gekürzt)", "Zweck"],
                [
                    [
                        a.label,
                        a.bank,
                        _masked_identifiers(a),
                        f"{_KIND_LABEL[a.kind]} · {_PURPOSE_LABEL[a.purpose]}",
                    ]
                    for a in bank_accounts
                ],
                [48 * mm, 40 * mm, 52 * mm, 40 * mm],
            )
        )
    else:
        story.append(_p("Keine Bankkonten oder Kreditkarten erfasst.", _SMALL))

    # 2. Depots, Börsen & Krypto-Wallets
    story.append(_p("2. Depots, Börsen & Krypto-Wallets", _H2))
    investment_rows: list[list[str]] = []
    wallet_accounts_with_addresses = {w.account_id for w in summary.wallets}
    for a in summary.accounts:
        if a.kind is AccountKind.DEPOT or a.kind is AccountKind.EXCHANGE:
            investment_rows.append(
                [
                    a.label,
                    a.provider or a.bank or "–",
                    _masked_identifiers(a),
                    _KIND_LABEL[a.kind],
                ]
            )
        elif a.kind is AccountKind.WALLET and a.id not in wallet_accounts_with_addresses:
            ident = _masked_identifiers(a)
            hint = f"{ident} · Seed separat" if ident != "–" else "Seed separat"
            investment_rows.append(
                [
                    a.label,
                    a.provider or a.bank or "–",
                    hint,
                    _KIND_LABEL[a.kind],
                ]
            )
    for w in summary.wallets:
        chain_name = _CHAIN_LABEL.get(w.chain, w.chain)
        konto = f"{w.account_label} · {w.label}" if w.label else w.account_label
        investment_rows.append(
            [
                konto,
                w.provider or "–",
                f"{chain_name}: {w.address_masked} · Seed separat",
                "Krypto-Wallet",
            ]
        )

    if investment_rows:
        story.append(
            _table(
                ["Konto", "Anbieter", "Kennung / Hinweis", "Art"],
                investment_rows,
                [46 * mm, 36 * mm, 66 * mm, 32 * mm],
            )
        )
    else:
        story.append(_p("Keine Depots, Börsen oder Krypto-Wallets erfasst.", _SMALL))

    # 3. Immobilien, Darlehen & Mieter
    story.append(_p("3. Immobilien, Darlehen & Mieter", _H2))
    if summary.properties:
        for prop in summary.properties:
            block: list = [
                _p(f"{prop.label} — {prop.address}", _H3),
                _p(f"Einheiten: {', '.join(prop.units) if prop.units else '–'}", _BODY),
            ]
            if prop.active_tenants:
                tenant_parts = []
                for t in prop.active_tenants:
                    contacts = [c for c in (t.email, t.phone) if c]
                    if contacts:
                        tenant_parts.append(f"{t.full_name} ({' · '.join(contacts)})")
                    else:
                        tenant_parts.append(t.full_name)
                block.append(_p(f"Aktive Mieter: {'; '.join(tenant_parts)}", _BODY))
            else:
                block.append(_p("Aktive Mieter: Keine aktiven Mietverhältnisse", _SMALL))

            if prop.loans:
                block.append(Spacer(1, 3))
                loan_rows = []
                for loan in prop.loans:
                    contract_bits = [
                        b for b in (loan.contract_number, loan.account_iban_masked) if b
                    ]
                    contract_text = " · ".join(contract_bits) if contract_bits else "–"
                    loan_rows.append(
                        [
                            loan.lender,
                            contract_text,
                            _money(loan.principal),
                            _rate_pct(loan.nominal_rate),
                            _money(loan.monthly_payment),
                            _day(loan.fixed_until),
                        ]
                    )
                block.append(
                    _table(
                        [
                            "Darlehensgeber",
                            "Vertragsnr. / IBAN",
                            "Betrag",
                            "Zins",
                            "Monatsrate",
                            "Zinsbindung bis",
                        ],
                        loan_rows,
                        [40 * mm, 42 * mm, 28 * mm, 18 * mm, 26 * mm, 26 * mm],
                        numeric={2, 3, 4},
                    )
                )
            else:
                block.append(_p("Darlehen: Keine Darlehen erfasst", _SMALL))
            block.append(Spacer(1, 4))
            if len(prop.loans) <= 8:
                story.append(KeepTogether(block))
            else:
                story.extend(block)
    else:
        story.append(_p("Keine aktiven Immobilien erfasst.", _SMALL))

    # 4. Laufende Versicherungen & Verträge
    story.append(_p("4. Laufende Versicherungen & Verträge", _H2))
    if summary.contracts:
        story.append(
            _table(
                ["Bezeichnung", "Kategorie", "Monatsbetrag"],
                [[c.label, c.category, _money(c.monthly)] for c in summary.contracts],
                [80 * mm, 64 * mm, 36 * mm],
                numeric={2},
            )
        )
    else:
        story.append(_p("Keine laufenden Versicherungen oder Verträge hinterlegt.", _SMALL))

    # 5. Notfallkontakte & Ablageorte
    if summary.emergency_contacts or summary.emergency_notes:
        notes_block: list = [_p("5. Notfallkontakte & Ablageorte", _H2)]
        if summary.emergency_contacts:
            notes_block.append(_p("Notfallkontakte", _H3))
            notes_block.append(_multiline_p(summary.emergency_contacts, _BODY))
        if summary.emergency_notes:
            notes_block.append(_p("Ablageorte & Hinweise", _H3))
            notes_block.append(_multiline_p(summary.emergency_notes, _BODY))
        story.append(KeepTogether(notes_block))

    footer_left = f"Notfallordner · {summary.workspace_name} · Stand {_day(summary.generated_on)}"

    def on_page(canvas, doc) -> None:
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(_MUTED)
        canvas.drawString(15 * mm, 10 * mm, footer_left[:95])
        canvas.drawRightString(A4[0] - 15 * mm, 10 * mm, f"Seite {doc.page}")
        canvas.restoreState()

    buffer = io.BytesIO()
    SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=15 * mm,
        rightMargin=15 * mm,
        topMargin=15 * mm,
        bottomMargin=16 * mm,
        title=title,
        author="Hausbuch",
        creator="Hausbuch",
        subject="Notfallordner",
        invariant=1,
    ).build(story, onFirstPage=on_page, onLaterPages=on_page)
    return buffer.getvalue()

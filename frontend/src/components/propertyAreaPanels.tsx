"use client";

// The flat's panels on the Immobilien list (phase 10 §7.38, D521–D533; mockup 35d frames 2–4,
// 6–10, 23–27b): the flat's own panel, a tenancy's and an owner's, and one panel per area of
// „Zur Wohnung“, each opened from its row and closing back to the list. An item inside an area
// (a unit, a cost row, a split, the Kauf milestones) is a panel on that panel (`useChildLink`).
// Each panel keeps every card, field and button of the area page it replaces: the forms and
// corrections are the same components with the same request bodies. The list page
// (app/(app)/properties/page.tsx) is the one place that renders a panel; every figure is a
// served one (the card read D535, the purchase summary, the checklist, the flat-rate check, the
// loan summary); only rows are counted here.
import { type FormEvent, type ReactNode, useCallback, useState } from "react";

import { api, ok } from "@/api/client";
import type { AcquisitionCost, Owner, PriceSplit, PropertyKind, RelatedDocument, Unit } from "@/api/schemas";
import { DateCorrectionForm } from "@/components/corrections";
import { DetailPanel, useChildLink, useDetail } from "@/components/DetailPanel";
import { documentKind, documentLabel, LinkedDocuments } from "@/components/documents";
import { currentTenancy, partyNames } from "@/components/entities";
import { formatShare, formatSharePercent, todayIso } from "@/components/format";
import { correctedFrom, findMilestone, HistoryTimeline, AuditTrail } from "@/components/history";
import { Button, Buttons, Card, CardHead, Chip, FigureRow, Fold, LinkRow, OneLine, PanelBody, PanelHead, PanelNote, RowList } from "@/components/kit";
import { useKitFormat } from "@/components/kit/format";
import { collector, Field, FormBanner, Submit, useFormErrors } from "@/components/form";
import { decimalInput, toDecimalString, toYear } from "@/components/input";
import { ACQUISITION_COST_KIND, ALLOCATION_CATEGORY, EVENT_TYPE, options, PRICE_SPLIT_SOURCE, PROPERTY_KIND, STATE_CODE } from "@/components/labels";
import { useLineLink } from "@/components/monthOneOffs";
import { historySubject } from "@/components/propertyContext";
import { FlatRatePanelBody } from "@/components/propertyFlatRatePanels";
import { SheetDialog } from "@/components/SheetDialog";
import { taxFreeFrom } from "@/components/tax";
import { taxFormHref } from "@/components/taxYear";
import { ActionDialog, CorrectedNote, Loading } from "@/components/ui";
import { useLoad } from "@/components/useLoad";
import { useFormat, useT } from "@/i18n";
import { owners as ownersText } from "@/i18n/owners";
import { properties as listText } from "@/i18n/properties";
import { propertyAreas } from "@/i18n/propertyAreas";
import { propertyPage } from "@/i18n/propertyPage";

import { ChecklistTab } from "@/app/(app)/properties/[id]/ChecklistTab";
import { OwnershipTab } from "@/app/(app)/properties/[id]/OwnershipTab";
import { AfaFigures, CostForm, DocumentRef, loadDocuments, SplitForm, usePurchaseSummary } from "@/app/(app)/properties/[id]/PurchaseTabs";

import { type AreaKey, areaId } from "./propertyAreas";
import { AreaRow, checklistMissing, type Flat, type FlatExtras, type FlatFolded, Letter, ZurWohnung } from "./propertyAreaRows";
import { DOCUMENT, useRecordLink } from "@/components/RecordPanels";

/** A panel's title row and eyebrow: the flat's name over the area's title (frames 6–27b). */
function AreaFrame({ flat, title, onClose, children }: { flat: Flat; title: string; onClose: () => void; children: ReactNode }) {
  const l = useT(listText);
  return (
    <DetailPanel title={title} backLabel={l.title} onClose={onClose}>
      <PanelHead eyebrow={flat.property.label} />
      {children}
    </DetailPanel>
  );
}

// --- The flat's own panel (frame 2, D521) --------------------------------------------------

export function FlatPanel({
  flat,
  owners,
  extras,
  folded,
  onOpenFold,
  onClose,
}: {
  flat: Flat;
  owners: Owner[];
  extras: FlatExtras | undefined;
  folded: FlatFolded | undefined;
  onOpenFold: () => void;
  onClose: () => void;
}) {
  const t = useT(propertyAreas);
  const l = useT(listText);
  const k = useKitFormat();
  const { property, card } = flat;
  // §7.43 (b), D605 and D607: the main figure is the running year's cash before tax ÷ the months
  // the flat is held in it (served, never counted here); in a purchase or sale year one muted
  // line names the month; this month as the forecast expects it is the row „Diesen Monat erwartet“.
  // §7.46 (5), D632: the average runs from the first whole month held („seit November“); until
  // that month has begun (`average_starts`) this month's expected figure is the main figure.
  const plan = card.month_plan ?? null;
  const average = card.month_average ?? null;
  const waiting = average === null && plan !== null && card.average_starts ? card.average_starts : null;
  const main = average ? average.per_month : waiting && plan ? plan.net_cash : null;
  const deficit = main !== null && main.startsWith("-");
  const f = useFormat();
  const surplusLink = useChildLink(useDetail("ueberschuss"));
  const held = average
    ? [
        average.handover ? t.heldSince(f.monthName(average.from_month)) : null,
        average.ownership_end ? t.heldUntil(f.monthName(average.through_month)) : null,
      ].filter(Boolean)
    : [];
  return (
    <DetailPanel title={property.label} backLabel={l.title} onClose={onClose}>
      <PanelHead
        eyebrow={l.title}
        number={<span className={deficit ? "pa-deficit" : undefined}>{main !== null ? k.signedEuro(main) : "–"}</span>}
        tone="kb"
        chips={
          <>
            <Chip neutral>{waiting ? t.expectedThisMonth : t.surplusAverage(average?.year ?? Number(card.as_of.slice(0, 4)))}</Chip>
            <Chip neutral>{t.coldRentChip(k.euro(card.cold_rent_today))}</Chip>
            {plan && Number(plan.loan_payments) > 0 ? <Chip neutral>{t.rateChip(k.euro(plan.loan_payments))}</Chip> : null}
          </>
        }
        sub={t.kindYear(l.kind(property.kind), property.build_year)}
      >
        {held.length > 0 ? <OneLine>{held.join(" · ")}</OneLine> : null}
        {waiting ? <OneLine>{t.noFullMonth(f.monthName(Number(waiting.slice(5, 7))))}</OneLine> : null}
        {plan && !waiting ? (
          <RowList label={t.expectedThisMonth}>
            {average && (average.parts ?? []).length > 0 ? (
              <LinkRow link={surplusLink(property.id)} label={t.surplusParts} figure={k.signedEuro(average.per_month)} />
            ) : null}
            <FigureRow label={t.expectedThisMonth} figure={k.signedEuro(plan.net_cash)} />
          </RowList>
        ) : null}
        <FlatFacts flat={flat} folded={folded} />
      </PanelHead>
      <PanelBody>
        <EditButton propertyId={property.id} />
        <Card variant="top" tone="kb" label={t.tenanciesHead}>
          <CardHead icon={<Letter tone="m">M</Letter>}>{t.tenanciesHead}</CardHead>
          <TenancyRows flat={flat} child />
          <NewTenancyRow flat={flat} />
        </Card>
        <OwnerShares flat={flat} owners={owners} />
        <Card variant="top" tone="kb" link={{ href: "/assets?tab=immobilie" }}>
          <CardHead icon="↗" more>
            {t.howTitle}
          </CardHead>
          <OneLine>{t.howSub}</OneLine>
        </Card>
        <ZurWohnung flat={flat} owners={owners} extras={extras} folded={folded} onOpen={onOpenFold} child />
        <FlatPersons flat={flat} />
      </PanelBody>
    </DetailPanel>
  );
}

/** The top card's detail rows (frames 2, 2b): four shown, the rest behind „Alle N Angaben ▾“,
 * the address last. The fold's AfA basis and tax-free date are their own reads, asked only when
 * the fold opens. A corrected date names its original from the folded history read. */
function FlatFacts({ flat, folded }: { flat: Flat; folded: FlatFolded | undefined }) {
  const t = useT(propertyAreas);
  const f = useFormat();
  const kaufLink = useChildLink(useDetail("area"));
  const [open, setOpen] = useState(false);
  const { property } = flat;
  const history = folded?.history ?? undefined;
  const notarizedFrom = correctedFrom(findMilestone(history, "property.purchase_notarized", property.id), property.notarized_on);
  const possessionFrom = correctedFrom(findMilestone(history, "property.possession_transferred", property.id), property.purchase_date);
  const total = 7 + (property.ownership_ended_on ? 1 : 0);
  return (
    <div className="pa-facts">
      <RowList label={t.facts}>
        <FigureRow label={t.livingArea} figure={f.area(property.living_area_m2)} />
        <LinkRow link={kaufLink(areaId(property.id, "kauf"))} label={t.price} sub={t.priceLink} figure={f.money(property.purchase_price)} />
        <FigureRow
          label={t.notarized}
          figure={
            <>
              {f.date(property.notarized_on)}
              {notarizedFrom ? <CorrectedNote original={f.date(notarizedFrom)} /> : null}
            </>
          }
        />
        <FigureRow
          label={t.possession}
          figure={
            <>
              {f.date(property.purchase_date)}
              {possessionFrom ? <CorrectedNote original={f.date(possessionFrom)} /> : null}
            </>
          }
        />
      </RowList>
      <details className="k-fold" onToggle={(event) => setOpen((event.currentTarget as HTMLDetailsElement).open)}>
        <summary className="k-fold-toggle">
          <span className="k-fold-o">{t.allFacts(total)}</span>
          <span className="k-fold-c">{t.fewer}</span>
        </summary>
        {open ? <FoldedFacts flat={flat} /> : null}
      </details>
    </div>
  );
}

function FoldedFacts({ flat }: { flat: Flat }) {
  const t = useT(propertyAreas);
  const f = useFormat();
  const { property } = flat;
  const splits = useSplits(property.id);
  const taxFree = useTaxFree(property.id);
  const selected = splits.data?.find((split) => split.id === property.selected_price_split_id);
  const a = property.address;
  return (
    <RowList label={t.facts}>
      <FigureRow
        label={t.afaBasis}
        figure={!splits.data ? "…" : selected ? t.afaSelected(PRICE_SPLIT_SOURCE[selected.source], f.percent(selected.building_share)) : t.afaNone}
      />
      <FigureRow label={t.taxFreeFrom} figure={taxFree === undefined ? "…" : f.date(taxFree)} />
      {property.ownership_ended_on ? <FigureRow label={t.ownershipEnded} figure={f.date(property.ownership_ended_on)} /> : null}
      <div className="k-row pa-address">
        <span className="pa-address-label">{t.address}</span>
        <span className="pa-address-value">
          {a.street} {a.house_number}, {a.postal_code} {a.city}
        </span>
      </div>
    </RowList>
  );
}

/** „+ Mietverhältnis“ under the tenancies: for the first empty unit, else the first unit. */
function NewTenancyRow({ flat }: { flat: Flat }) {
  const l = useT(listText);
  const rented = new Set(flat.card.tenancies.map((entry) => entry.unit_id));
  const unit = flat.units.find((u) => !rented.has(u.id)) ?? flat.units[0];
  if (!unit) return null;
  return (
    <RowList>
      <LinkRow link={{ href: `/tenancies/new?unit=${unit.id}` }} label={<span className="pa-add-row">{l.addTenancy}</span>} />
    </RowList>
  );
}

/** Eigentümer · Anteile (frame 2): each owner's share, a row to the owner's panel. */
function OwnerShares({ flat, owners }: { flat: Flat; owners: Owner[] }) {
  const t = useT(propertyAreas);
  const l = useT(listText);
  const f = useFormat();
  const ownerLink = useChildLink(useDetail("owner"));
  const areaLink = useChildLink(useDetail("area"));
  const { property } = flat;
  const name = new Map(owners.map((owner) => [owner.id, owner.full_name]));
  const shares = flat.ownership?.shares ?? [];
  const today = todayIso();
  return (
    <Card variant="top" tone="kb" label={t.ownersHead}>
      <CardHead icon={<Letter tone="o">E</Letter>}>{t.ownersHead}</CardHead>
      {shares.length === 0 ? (
        <RowList>
          <LinkRow link={areaLink(areaId(property.id, "anteile"))} label={t.sharesNone} />
        </RowList>
      ) : (
        <RowList label={t.ownersHead}>
          {shares.map((share) => {
            const ownerName = name.get(share.owner_id) ?? "–";
            return (
              <AreaRow
                key={share.owner_id}
                link={ownerLink(share.owner_id)}
                letter={ownerName.slice(0, 1).toUpperCase()}
                tone="o"
                title={ownerName}
                line={property.purchase_date && property.purchase_date <= today ? l.since(f.date(property.purchase_date)) : undefined}
                figure={formatSharePercent(share.share)}
              />
            );
          })}
        </RowList>
      )}
    </Card>
  );
}

/** Personen inside the flat (Q-O378, „Inside each flat“): this flat's owners and tenants, each
 * with its count, to their own pages. */
function FlatPersons({ flat }: { flat: Flat }) {
  const t = useT(propertyAreas);
  const owners = flat.ownership?.shares.length ?? 0;
  const shown = new Set(flat.card.tenancies.map((entry) => entry.tenancy_id));
  const tenants = new Set(flat.tenancies.filter((x) => shown.has(x.id)).flatMap((x) => x.parties.map((party) => party.tenant_id))).size;
  return (
    <Card variant="top" tone="cmo" label={t.persons}>
      <CardHead icon="P">{t.persons}</CardHead>
      <RowList label={t.persons}>
        <AreaRow link={{ href: "/owners" }} letter="E" tone="o" title={t.personsOwners} line={t.personsOwnersLine} figure={String(owners)} />
        <AreaRow link={{ href: "/tenants" }} letter="M" tone="e" title={t.personsTenants} line={t.personsTenantsLine} figure={String(tenants)} />
      </RowList>
    </Card>
  );
}

/** „Bearbeiten“ (frame 2c): a panel on the flat's panel with the editable facts (PATCH
 * /properties/{id}) and the two dates, each changed date its own correcting event (principle 4).
 * Kaufpreis and AfA-Basis change in Kauf & Nebenkosten. Only what changed is sent. */
/** „Bearbeiten“: a child of the flat's panel (inside it, so „‹ Wohnung“ and a save return to it). */
function EditButton({ propertyId }: { propertyId: string }) {
  const t = useT(propertyAreas);
  const editLink = useChildLink(useDetail("bearbeiten"));
  return (
    <Buttons>
      <Button link={editLink(propertyId)}>{t.edit}</Button>
    </Buttons>
  );
}

export function FlatEditPanel({ flat, reload, onClose, onBack }: { flat: Flat; reload: () => void; onClose: () => void; onBack: () => void }) {
  const t = useT(propertyAreas);
  return (
    <DetailPanel title={t.edit} backLabel={flat.property.label} onClose={onClose}>
      <PanelHead eyebrow={flat.property.label} />
      <PanelBody>
        {/* No key on the stored row: a save that fails half-way reloads the flat, and the form keeps
            what was typed and the message of what failed. */}
        <FlatEditForm flat={flat} reload={reload} onDone={onBack} />
      </PanelBody>
    </DetailPanel>
  );
}

const EDIT_KEYS = [
  "label",
  "kind",
  "address.street",
  "address.house_number",
  "address.postal_code",
  "address.city",
  "address",
  "build_year",
  "living_area_m2",
  "notarized_on",
  "purchase_date",
] as const;

function FlatEditForm({ flat, reload, onDone }: { flat: Flat; reload: () => void; onDone: () => void }) {
  const t = useT(propertyAreas);
  const p = useT(propertyPage);
  const l = useT(listText);
  const { property } = flat;
  const [label, setLabel] = useState(property.label);
  const [kind, setKind] = useState<PropertyKind>(property.kind);
  const [street, setStreet] = useState(property.address.street);
  const [houseNumber, setHouseNumber] = useState(property.address.house_number);
  const [postalCode, setPostalCode] = useState(property.address.postal_code);
  const [city, setCity] = useState(property.address.city);
  const [buildYear, setBuildYear] = useState(String(property.build_year));
  const [area, setArea] = useState(decimalInput(property.living_area_m2));
  const [notarizedOn, setNotarizedOn] = useState(property.notarized_on);
  const [purchaseDate, setPurchaseDate] = useState(property.purchase_date);
  const [busy, setBusy] = useState(false);
  const form = useFormErrors(EDIT_KEYS);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = collector();
    const year = values.take("build_year", toYear(buildYear));
    const livingArea = values.optional("living_area_m2", area, (raw) => toDecimalString(raw, 2));
    if (!notarizedOn) values.messages.notarized_on = [p.pfNotarizedMissing];
    if (!purchaseDate) values.messages.purchase_date = [p.pfPossessionMissing];
    if (!values.ok || year === undefined || livingArea === undefined) return form.invalid(values.messages);
    const address = { street: street.trim(), house_number: houseNumber.trim(), postal_code: postalCode.trim(), city: city.trim(), country_code: "DE" };
    const a = property.address;
    const addressChanged =
      address.street !== a.street || address.house_number !== a.house_number || address.postal_code !== a.postal_code || address.city !== a.city;
    const patch = {
      ...(label.trim() !== property.label ? { label: label.trim() } : {}),
      ...(kind !== property.kind ? { kind } : {}),
      ...(addressChanged ? { address } : {}),
      ...(year !== property.build_year ? { build_year: year } : {}),
      ...(!sameDecimal(livingArea, property.living_area_m2) ? { living_area_m2: livingArea } : {}),
    };
    const path = { params: { path: { property_id: property.id } } };
    const steps: (() => Promise<unknown>)[] = [];
    if (Object.keys(patch).length > 0) steps.push(() => ok(api.PATCH("/api/properties/{property_id}", { ...path, body: patch })));
    const notarized = () => ok(api.POST("/api/properties/{property_id}/corrections/notarized-on", { ...path, body: { new_date: notarizedOn } }));
    const possession = () => ok(api.POST("/api/properties/{property_id}/corrections/purchase-date", { ...path, body: { new_date: purchaseDate } }));
    const dates: (() => Promise<unknown>)[] = [];
    if (notarizedOn !== property.notarized_on) dates.push(notarized);
    if (purchaseDate !== property.purchase_date) dates.push(possession);
    // The Notartermin never lies after the Übergang: moving both later corrects the Übergang first.
    if (dates.length === 2 && notarizedOn > property.purchase_date) dates.reverse();
    steps.push(...dates);
    if (steps.length === 0) return form.invalid({ label: [t.nothingChanged] });
    setBusy(true);
    form.clear();
    let saved = false;
    try {
      for (const step of steps) {
        await step();
        saved = true;
      }
      reload();
      onDone();
    } catch (error) {
      if (saved) reload(); // what was saved stays saved; the form shows what failed
      form.fail(error);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="stack" onSubmit={submit} noValidate>
      <Card variant="top" tone="kb" label={t.editFacts}>
        <CardHead icon={<Letter tone="st">A</Letter>}>{t.editFacts}</CardHead>
        <Field id="flat-label" label={t.editName} errors={form.of("label")}>
          <input type="text" value={label} onChange={(e) => setLabel(e.target.value)} required autoComplete="off" />
        </Field>
        <Field id="flat-kind" label={t.editKind} errors={form.of("kind")}>
          <select value={kind} onChange={(e) => setKind(e.target.value as PropertyKind)}>
            {options(PROPERTY_KIND).map(([value]) => (
              <option key={value} value={value}>
                {l.kind(value)}
              </option>
            ))}
          </select>
        </Field>
        <Field id="flat-area" label={t.editArea} description={t.editAreaDesc} errors={form.of("living_area_m2")}>
          <input type="text" inputMode="decimal" value={area} onChange={(e) => setArea(e.target.value)} autoComplete="off" />
        </Field>
        <Field id="flat-year" label={t.editYear} errors={form.of("build_year")}>
          <input type="text" inputMode="numeric" value={buildYear} onChange={(e) => setBuildYear(e.target.value)} required maxLength={4} />
        </Field>
        <Field id="flat-street" label={p.pfStreet} errors={form.of("address.street")}>
          <input type="text" value={street} onChange={(e) => setStreet(e.target.value)} required autoComplete="address-line1" />
        </Field>
        <Field id="flat-house" label={p.pfHouseNumber} errors={form.of("address.house_number")}>
          <input type="text" value={houseNumber} onChange={(e) => setHouseNumber(e.target.value)} required autoComplete="off" />
        </Field>
        <Field id="flat-postal" label={p.pfPostalCode} errors={form.of("address.postal_code")}>
          <input
            type="text"
            inputMode="numeric"
            value={postalCode}
            onChange={(e) => setPostalCode(e.target.value)}
            required
            maxLength={5}
            autoComplete="postal-code"
          />
        </Field>
        <Field id="flat-city" label={p.pfCity} errors={form.of("address.city")}>
          <input type="text" value={city} onChange={(e) => setCity(e.target.value)} required autoComplete="address-level2" />
        </Field>
      </Card>
      <Card variant="top" tone="kb" label={t.editDates}>
        <CardHead icon={<Letter tone="k">M</Letter>}>{t.editDates}</CardHead>
        <Field id="flat-notarized" label={t.editNotarized} errors={form.of("notarized_on")}>
          <input type="date" value={notarizedOn} onChange={(e) => setNotarizedOn(e.target.value)} required />
        </Field>
        <Field id="flat-possession" label={t.editPossession} errors={form.of("purchase_date")}>
          <input type="date" value={purchaseDate} onChange={(e) => setPurchaseDate(e.target.value)} required />
        </Field>
        <PanelNote>{t.editCorrection}</PanelNote>
        <PanelNote>{t.editPriceElsewhere}</PanelNote>
      </Card>
      <Buttons>
        <Submit busy={busy}>{t.save}</Submit>
        <Button secondary onClick={onDone}>
          {t.cancel}
        </Button>
      </Buttons>
      <FormBanner errors={form.errors} />
    </form>
  );
}

/** Whether two decimal strings name the same number ("64" and "64.00"); null only equals null. */
function sameDecimal(a: string | null, b: string | null | undefined): boolean {
  if (a === null || b === null || b === undefined) return a === (b ?? null);
  return Number(a) === Number(b);
}

// --- A tenancy and an owner (frames 3, 4, 38) ----------------------------------------------

export function TenancyPanel({ flat, tenancyId, onClose }: { flat: Flat; tenancyId: string; onClose: () => void }) {
  const t = useT(propertyAreas);
  const l = useT(listText);
  const f = useFormat();
  const tenancy = flat.tenancies.find((x) => x.id === tenancyId);
  const entry = flat.card.tenancies.find((x) => x.tenancy_id === tenancyId);
  if (!tenancy) return null;
  const unit = flat.units.find((u) => u.id === tenancy.unit_id);
  const names = partyNames(tenancy, flat.tenants);
  const primary = tenancy.parties.find((p) => p.role === "primary") ?? tenancy.parties[0];
  const rent = entry?.rent ?? null;
  const upcoming = entry?.upcoming ?? tenancy.start_date > todayIso();
  const term = tenancy.end_date ? l.ended(f.date(tenancy.end_date)) : tenancy.fixed_term_until ? l.fixedUntil(f.date(tenancy.fixed_term_until)) : l.open;
  return (
    <DetailPanel title={`${unit?.label ?? "–"} · ${names}`} backLabel={l.title} onClose={onClose}>
      <PanelHead
        eyebrow={t.tenancyEyebrow(flat.property.label)}
        number={rent ? f.money(rent.cold_rent) : "–"}
        tone="kf"
        chips={
          <>
            <Chip neutral>{l.coldRent}</Chip>
            <Chip neutral>{upcoming ? t.from(f.date(tenancy.start_date)) : t.running}</Chip>
          </>
        }
        sub={`${upcoming ? l.startsOn(f.date(tenancy.start_date)) : l.since(f.date(tenancy.start_date))} · ${names}`}
      />
      <PanelBody>
        {tenancy.operating_costs_terms !== "included" ? (
          <Card variant="top" tone="kf" label={t.costsCardTitle}>
            <CardHead icon={<Letter tone="n">N</Letter>}>{t.costsCardTitle}</CardHead>
            <p className="k-big2 pa-num">{rent ? f.money(rent.operating_costs_prepayment) : "–"}</p>
            <PanelNote>{l.terms(tenancy.operating_costs_terms)}</PanelNote>
          </Card>
        ) : null}
        <Card variant="top" tone="kf" label={t.contract}>
          <CardHead icon={<Letter tone="v">V</Letter>}>{t.contract}</CardHead>
          <RowList label={t.contract}>
            <FigureRow label={l.rentModel} figure={l.model(tenancy.rent_model)} />
            <FigureRow label={l.operatingCosts} figure={l.terms(tenancy.operating_costs_terms)} />
            {tenancy.rent_due_day ? <FigureRow label={l.dueDay} figure={l.dueDayValue(tenancy.rent_due_day)} /> : null}
            <FigureRow label={l.deposit} figure={tenancy.deposit_form === "none" ? l.noDeposit : f.money(tenancy.deposit_amount)} />
            <FigureRow label={t.contract} figure={term} />
          </RowList>
        </Card>
        <RecentRentsCard tenancyId={tenancy.id} />
        <Card>
          <RowList>
            {primary ? <LinkRow link={{ href: `/tenants/${primary.tenant_id}` }} label={t.tenantRow} sub={t.tenantRowSub} figure={names} /> : null}
            {unit ? <LinkRow link={{ href: `/units/${unit.id}` }} label={t.unitRow} sub={t.unitRowSub} figure={unit.label} /> : null}
          </RowList>
        </Card>
        <Buttons>
          <Button link={{ href: `/tenancies/${tenancy.id}` }}>{l.openTenancy}</Button>
        </Buttons>
      </PanelBody>
    </DetailPanel>
  );
}

export function OwnerPanel({ flat, owner, onClose }: { flat: Flat; owner: Owner; onClose: () => void }) {
  const t = useT(propertyAreas);
  const l = useT(listText);
  const o = useT(ownersText);
  const f = useFormat();
  const share = flat.ownership?.shares.find((s) => s.owner_id === owner.id);
  if (!share) return null;
  const purchase = flat.property.purchase_date;
  return (
    <DetailPanel title={owner.full_name} backLabel={l.title} onClose={onClose}>
      <PanelHead
        eyebrow={t.ownerEyebrow(flat.property.label)}
        number={formatSharePercent(share.share)}
        tone="cmo"
        chips={<Chip neutral>{t.ownerShareIn(flat.property.label)}</Chip>}
        sub={purchase && purchase <= todayIso() ? l.since(f.date(purchase)) : undefined}
      />
      <PanelBody>
        <Card variant="top" tone="cmo" label={t.forTax}>
          <CardHead icon={<Letter tone="s">S</Letter>}>{t.forTax}</CardHead>
          <PanelNote>{l.ownerTaxHint}</PanelNote>
        </Card>
        <Card variant="top" tone="cmo" label={t.person}>
          <CardHead icon={<Letter tone="p">P</Letter>}>{t.person}</CardHead>
          <RowList label={t.person}>
            {owner.tax_id_ref ? <FigureRow label={o.colTaxIdRef} figure={owner.tax_id_ref} /> : null}
            <FigureRow label={o.colChurchTax} figure={owner.church_tax ? o.churchTaxYes(owner.tax_state ? STATE_CODE[owner.tax_state] : "–") : o.churchTaxNo} />
            {owner.tax_state ? <FigureRow label={o.state} figure={STATE_CODE[owner.tax_state]} /> : null}
          </RowList>
        </Card>
        <Buttons>
          <Button link={{ href: taxFormHref("angaben", { year: new Date().getFullYear(), propertyId: null, ownerId: owner.id }) }}>
            {l.ownerTaxLink.replace(" ›", "")}
          </Button>
          <Button secondary link={{ href: "/owners" }}>
            {l.ownerPage}
          </Button>
        </Buttons>
      </PanelBody>
    </DetailPanel>
  );
}

// --- The area panels (D525–D533) -----------------------------------------------------------

export function AreaPanel({
  flat,
  area,
  owners,
  extras,
  folded,
  reload,
  onClose,
}: {
  flat: Flat;
  area: AreaKey;
  owners: Owner[];
  extras: FlatExtras | undefined;
  folded: FlatFolded | undefined;
  reload: () => void;
  onClose: () => void;
}) {
  const t = useT(propertyAreas);
  const title = t[area];
  const body = (() => {
    switch (area) {
      case "stammdaten":
        return null; // §7.41 (b): the facts are the flat's own panel; the list opens that instead
      case "anteile":
        return <Anteile flat={flat} owners={owners} reload={reload} />;
      case "einheiten":
        return <Einheiten flat={flat} />;
      case "mietverhaeltnisse":
        return <Mietverhaeltnisse flat={flat} />;
      case "pauschalen":
        return <FlatRatePanelBody propertyId={flat.property.id} label={flat.property.label} />;
      case "kauf":
        return <Kauf flat={flat} extras={extras} reload={reload} />;
      case "checkliste":
        return <Checkliste flat={flat} extras={extras} reload={reload} />;
      case "dokumente":
        return <Dokumente flat={flat} folded={folded} reload={reload} />;
      case "verlauf":
        return <Verlauf flat={flat} />;
      case "protokoll":
        return <Protokoll flat={flat} />;
    }
  })();
  return (
    <AreaFrame flat={flat} title={title} onClose={onClose}>
      {body}
    </AreaFrame>
  );
}

function useTaxFree(propertyId: string) {
  const load = useCallback(() => taxFreeFrom(propertyId), [propertyId]);
  return useLoad(load).data;
}

function useSplits(propertyId: string) {
  const load = useCallback(() => ok(api.GET("/api/properties/{property_id}/price-splits", { params: { path: { property_id: propertyId } } })), [propertyId]);
  return useLoad(load);
}

/** The two milestone corrections (Notartermin, Übergang); each a correcting event. */
function MilestoneButtons({ flat, changed }: { flat: Flat; changed: () => void }) {
  const p = useT(propertyPage);
  const { property } = flat;
  const path = { params: { path: { property_id: property.id } } };
  return (
    <>
      <ActionDialog label={p.correctNotarized} title={p.correctNotarized}>
        {(close) => (
          <DateCorrectionForm
            idPrefix="notarized"
            label={p.rightNotarized}
            current={property.notarized_on}
            currentPrice={property.purchase_price}
            onSubmit={(values) => ok(api.POST("/api/properties/{property_id}/corrections/notarized-on", { ...path, body: values }))}
            onDone={() => {
              close();
              changed();
            }}
          />
        )}
      </ActionDialog>
      <ActionDialog label={p.correctPossession} title={p.correctPossession}>
        {(close) => (
          <DateCorrectionForm
            idPrefix="possession"
            label={p.rightPossession}
            current={property.purchase_date}
            onSubmit={(values) => ok(api.POST("/api/properties/{property_id}/corrections/purchase-date", { ...path, body: { new_date: values.new_date } }))}
            onDone={() => {
              close();
              changed();
            }}
          />
        )}
      </ActionDialog>
    </>
  );
}

/** Eigentümer & Anteile (frame 7, D526): the shares as the main card, today's form as a card. */
function Anteile({ flat, owners, reload }: { flat: Flat; owners: Owner[]; reload: () => void }) {
  const t = useT(propertyAreas);
  const shares = flat.ownership?.shares ?? [];
  const name = new Map(owners.map((owner) => [owner.id, owner.full_name]));
  return (
    <>
      <PanelHead
        number={shares.length > 0 ? "100 %" : "–"}
        tone="cmo"
        chips={shares.map((share) => (
          <Chip key={share.owner_id} neutral>
            {name.get(share.owner_id) ?? "–"} {formatSharePercent(share.share)}
          </Chip>
        ))}
        sub={shares.length > 0 ? t.sharesTotal : t.sharesNone}
      />
      <PanelBody>
        <Card label={t.sharesForm}>
          <CardHead icon={<Letter tone="o">A</Letter>}>{t.sharesForm}</CardHead>
          <OwnershipTab propertyId={flat.property.id} justCreated={false} onSaved={reload} />
        </Card>
      </PanelBody>
    </>
  );
}

/** "20 m² · 1 Zimmer · MEA 40/1000", leaving out what the unit has not. */
function unitParts(unit: Unit, f: ReturnType<typeof useFormat>, t: { roomsChip: (rooms: string) => string; meaChip: (mea: string) => string }): string[] {
  return [f.area(unit.floor_area_m2), unit.rooms ? t.roomsChip(f.decimal(unit.rooms)) : null, unit.mea ? t.meaChip(formatShare(unit.mea)) : null].filter(
    (part): part is string => Boolean(part),
  );
}

/** Einheiten (frame 8, D527): every unit as a row opening its panel on this one. */
function Einheiten({ flat }: { flat: Flat }) {
  const t = useT(propertyAreas);
  const p = useT(propertyPage);
  const l = useT(listText);
  const f = useFormat();
  const unitLink = useChildLink(useDetail("unit"));
  const rented = flat.card.tenancies.filter((entry) => !entry.upcoming).map((entry) => entry.unit_id);
  const vacant = flat.units.length - rented.length;
  return (
    <>
      <PanelHead
        number={String(flat.units.length)}
        tone="kf"
        chips={
          <>
            <Chip neutral>{t.unitsMain(flat.units.length)}</Chip>
            <Chip neutral>{t.rentedChip(rented.length)}</Chip>
            <Chip neutral>{t.vacantChip(vacant)}</Chip>
          </>
        }
        sub={t.and(flat.units.map((unit) => unit.label))}
      />
      <PanelBody>
        <Card variant="top" tone="kf" label={t.allUnits}>
          <CardHead icon={<Letter tone="e">E</Letter>} aside={String(flat.units.length)}>
            {t.allUnits}
          </CardHead>
          {flat.units.length === 0 ? (
            <PanelNote>{p.noUnits}</PanelNote>
          ) : (
            <RowList label={t.allUnits}>
              {flat.units.map((unit, index) => (
                <AreaRow
                  key={unit.id}
                  link={unitLink(unit.id)}
                  letter={String(index + 1)}
                  tone="e"
                  title={unit.label}
                  line={t.unitSub([...unitParts(unit, f, t), ...(rented.includes(unit.id) ? [] : [l.vacant])])}
                />
              ))}
            </RowList>
          )}
        </Card>
        <Buttons>
          <Button link={{ href: `/properties/${flat.property.id}/units/new` }}>{t.addUnit}</Button>
        </Buttons>
      </PanelBody>
    </>
  );
}

/** A unit (frame 9, D527): opens over Einheiten. */
export function UnitPanel({ flat, unit, onClose }: { flat: Flat; unit: Unit; onClose: () => void }) {
  const t = useT(propertyAreas);
  const l = useT(listText);
  const f = useFormat();
  const tenancies = flat.tenancies.filter((tenancy) => tenancy.unit_id === unit.id);
  const today = todayIso();
  return (
    <DetailPanel title={unit.label} backLabel={l.title} onClose={onClose}>
      <PanelHead
        eyebrow={`${flat.property.label} · ${t.unitRow}`}
        number={f.area(unit.floor_area_m2)}
        tone="kf"
        chips={
          <>
            {unit.rooms ? <Chip neutral>{t.roomsChip(f.decimal(unit.rooms))}</Chip> : null}
            {unit.mea ? <Chip neutral>{t.meaChip(formatShare(unit.mea))}</Chip> : null}
          </>
        }
        sub={unit.label}
      />
      <PanelBody>
        <MarketRentCard flat={flat} unit={unit} />
        <Card variant="top" tone="kf" label={t.unitTenancies}>
          <CardHead icon={<Letter tone="m">M</Letter>} aside={String(tenancies.length)}>
            {t.unitTenancies}
          </CardHead>
          <RowList label={t.unitTenancies}>
            {tenancies.map((tenancy) => {
              const state =
                tenancy.start_date > today ? t.from(f.date(tenancy.start_date)) : tenancy.end_date && tenancy.end_date < today ? t.ended(f.date(tenancy.end_date)) : t.running;
              // The cold rent the list's card shows for this tenancy (today's, or at its start).
              const rent = flat.card.tenancies.find((x) => x.tenancy_id === tenancy.id)?.rent ?? null;
              return (
                <LinkRow
                  key={tenancy.id}
                  link={{ href: `/tenancies/${tenancy.id}` }}
                  label={partyNames(tenancy, flat.tenants)}
                  sub={`${l.since(f.date(tenancy.start_date))} · ${state}`}
                  figure={rent ? f.money(rent.cold_rent) : undefined}
                />
              );
            })}
            <LinkRow link={{ href: `/tenancies/new?unit=${unit.id}` }} label={t.addTenancyHere} />
          </RowList>
        </Card>
        <UnitDocumentsCard unit={unit} />
        <Buttons>
          <Button link={{ href: `/units/${unit.id}/edit` }} secondary>
            {t.editUnit}
          </Button>
          <Button link={{ href: `/units/${unit.id}` }}>{t.openUnit}</Button>
        </Buttons>
      </PanelBody>
    </DetailPanel>
  );
}

// --- The left-outs of §7.38 in the tenancy's and the unit's panels (§7.41 (d)) ------------

/** „Letzte Mieten“ (frame 3, D584): the last three months, newest first, what came in against
 * what the rent schedule asked; one read, GET /tenancies/{id}/recent-rents. */
function RecentRentsCard({ tenancyId }: { tenancyId: string }) {
  const t = useT(propertyAreas);
  const f = useFormat();
  const load = useCallback(
    () => ok(api.GET("/api/tenancies/{tenancy_id}/recent-rents", { params: { path: { tenancy_id: tenancyId } } })),
    [tenancyId],
  );
  const state = useLoad(load);
  if (state.data && state.data.rows.length === 0) return null;
  return (
    <Card variant="top" tone="kf" label={t.recentRents}>
      <CardHead icon={<Letter tone="m">M</Letter>}>{t.recentRents}</CardHead>
      <Loading state={state}>
        {(data) => (
          <RowList label={t.recentRents}>
            {data.rows.map((row) => (
              <FigureRow
                key={row.month}
                label={f.month(row.month)}
                sub={!row.paid_in_full && row.due ? t.rentDue(f.money(row.due)) : undefined}
                figure={row.paid_in_full ? t.rentPaid(f.money(row.received)) : f.money(row.received)}
              />
            ))}
          </RowList>
        )}
      </Loading>
    </Card>
  );
}

/** „Ortsübliche Miete“ (frame 9, D582): the newest value in force, the flat's for a flat or a
 * house, the unit's for an MFH (D61, D71); with none stored, what is missing and its button. One
 * read, GET /properties/{id}/tax-inputs?kind=market_rent. */
function MarketRentCard({ flat, unit }: { flat: Flat; unit: Unit }) {
  const t = useT(propertyAreas);
  const f = useFormat();
  const propertyId = flat.property.id;
  const scope = flat.property.kind === "mfh" ? unit.id : null;
  const load = useCallback(
    () =>
      ok(api.GET("/api/properties/{property_id}/tax-inputs", { params: { path: { property_id: propertyId }, query: { kind: "market_rent" } } })),
    [propertyId],
  );
  const state = useLoad(load);
  const href = `/units/${unit.id}#ortsuebliche-miete`;
  return (
    <Card variant="top" tone="kf" label={t.marketRent}>
      <CardHead icon={<Letter tone="o">O</Letter>}>{t.marketRent}</CardHead>
      <Loading state={state}>
        {(rows) => {
          const values = rows
            .filter((row) => (row.unit_id ?? null) === scope)
            .map((row) => row.value as { cold_rent_per_m2: string; valid_from: string; source: "mietspiegel" | "gutachten" | "portal" | "other" })
            .sort((a, b) => (a.valid_from < b.valid_from ? 1 : -1));
          const newest = values[0];
          return newest ? (
            <>
              <p className="k-big2 pa-num">{t.perM2(f.money(newest.cold_rent_per_m2))}</p>
              <OneLine>{t.marketRentLine(t.marketSource(newest.source))}</OneLine>
            </>
          ) : (
            <>
              <PanelNote>{t.marketRentMissing}</PanelNote>
              <Buttons>
                <Button link={{ href }}>{t.marketRentEnter}</Button>
              </Buttons>
            </>
          );
        }}
      </Loading>
    </Card>
  );
}

/** „Dokumente und Verlauf“ of a unit (frame 9, D583): the unit's documents with their count
 * (GET /units/{id}/documents, one read) and its history, both on the unit's page. */
function UnitDocumentsCard({ unit }: { unit: Unit }) {
  const t = useT(propertyAreas);
  const load = useCallback(() => ok(api.GET("/api/units/{unit_id}/documents", { params: { path: { unit_id: unit.id } } })), [unit.id]);
  const documents = useLoad(load);
  return (
    <Card variant="top" tone="kf" label={t.unitDocsCard}>
      <CardHead icon={<Letter tone="doc">D</Letter>}>{t.unitDocsCard}</CardHead>
      <RowList label={t.unitDocsCard}>
        <LinkRow
          link={{ href: `/units/${unit.id}#dokumente` }}
          label={t.dokumente}
          sub={t.unitDocsSub}
          figure={documents.data ? String(documents.data.length) : undefined}
        />
        <LinkRow link={{ href: `/units/${unit.id}#verlauf` }} label={t.verlauf} sub={t.unitHistorySub} />
      </RowList>
    </Card>
  );
}

/** The tenancies' rows of the list's card and of Mietverhältnisse: per unit the tenancy in force
 * today (else the next), else „leer“, each opening the tenancy's panel. */
export function TenancyRows({ flat, child = false }: { flat: Flat; child?: boolean }) {
  const t = useT(propertyAreas);
  const l = useT(listText);
  const f = useFormat();
  const detail = useDetail("tenancy");
  const childLink = useChildLink(detail);
  const link = (id: string) => (child ? childLink(id) : detail.linkProps(id));
  const unitDetail = useDetail("unit");
  const unitChild = useChildLink(unitDetail);
  const today = todayIso();
  // Let units first, the empty ones after them (frame 1); otherwise the units' own order.
  const rented = new Set(flat.card.tenancies.map((x) => x.unit_id));
  const units = [...flat.units].sort((a, b) => Number(!rented.has(a.id)) - Number(!rented.has(b.id)));
  return (
    <RowList label={t.tenanciesHead}>
      {units.map((unit, index) => {
        const entry = flat.card.tenancies.find((x) => x.unit_id === unit.id);
        const tenancy = entry ? flat.tenancies.find((x) => x.id === entry.tenancy_id) : currentTenancy(flat.tenancies.filter((x) => x.unit_id === unit.id), today)?.tenancy;
        if (!entry || !tenancy) {
          return (
            <AreaRow key={unit.id} link={child ? unitChild(unit.id) : unitDetail.linkProps(unit.id)} letter={String(index + 1)} tone="e" title={unit.label} line={l.vacant} />
          );
        }
        const names = partyNames(tenancy, flat.tenants);
        const since = entry.upcoming ? l.startsOn(f.date(tenancy.start_date)) : l.since(f.date(tenancy.start_date));
        const costs = entry.rent && tenancy.operating_costs_terms !== "included" ? f.money(entry.rent.operating_costs_prepayment) : null;
        return (
          <AreaRow
            key={unit.id}
            link={link(tenancy.id)}
            letter={String(index + 1)}
            tone="e"
            title={`${unit.label} · ${names}`}
            line={t.tenancySub(since, costs ? l.terms(tenancy.operating_costs_terms).replace(/^./, (c) => c.toUpperCase()) : null, costs)}
            figure={entry.rent ? f.money(entry.rent.cold_rent) : "–"}
          />
        );
      })}
    </RowList>
  );
}

/** The rent's terms word for the main card's chip: all flat rates, all prepayments, or mixed. */
export function costsTerms(flat: Flat): "flat_rate" | "prepayment" | "mixed" {
  const terms = new Set(
    flat.card.tenancies
      .filter((entry) => !entry.upcoming)
      .map((entry) => flat.tenancies.find((x) => x.id === entry.tenancy_id)?.operating_costs_terms)
      .filter((term) => term && term !== "included"),
  );
  if (terms.size === 1) return terms.has("flat_rate") ? "flat_rate" : "prepayment";
  return "mixed";
}

/** Mietverhältnisse (frame 10, D528). */
function Mietverhaeltnisse({ flat }: { flat: Flat }) {
  const t = useT(propertyAreas);
  const f = useFormat();
  const running = flat.card.tenancies.filter((entry) => !entry.upcoming);
  const unitLabel = new Map(flat.units.map((unit) => [unit.id, unit.label]));
  const first = flat.units[0];
  return (
    <>
      <PanelHead
        number={f.money(flat.card.cold_rent_today)}
        tone="kf"
        chips={
          <>
            <Chip neutral>{t.coldRentMonth}</Chip>
            <Chip neutral>{t.runningChip(running.length)}</Chip>
          </>
        }
        sub={`${t.plusCosts(f.money(flat.card.operating_costs_today), costsTerms(flat))} · ${t.and(running.map((entry) => unitLabel.get(entry.unit_id) ?? "–"))}`}
      />
      <PanelBody>
        <Card variant="top" tone="kf" label={t.current}>
          <CardHead icon={<Letter tone="m">M</Letter>}>{t.current}</CardHead>
          <TenancyRows flat={flat} child />
        </Card>
        {first ? (
          <Buttons>
            <Button link={{ href: `/tenancies/new?unit=${first.id}` }}>{t.addTenancyHere}</Button>
          </Buttons>
        ) : null}
      </PanelBody>
    </>
  );
}

// --- Kauf & Nebenkosten (frames 23, 24, D531) ------------------------------------------------

function useCosts(propertyId: string) {
  const load = useCallback(
    () => ok(api.GET("/api/properties/{property_id}/acquisition-costs", { params: { path: { property_id: propertyId } } })),
    [propertyId],
  );
  return useLoad(load);
}

function Kauf({ flat, extras, reload }: { flat: Flat; extras: FlatExtras | undefined; reload: () => void }) {
  const t = useT(propertyAreas);
  const p = useT(propertyPage);
  const f = useFormat();
  const { property } = flat;
  const costs = useCosts(property.id);
  const splits = useSplits(property.id);
  const summary = usePurchaseSummary(property.id);
  const costLink = useChildLink(useDetail("cost"));
  const splitLink = useChildLink(useDetail("split"));
  const milestones = useChildLink(useDetail("kaufmeilen"));
  const purchase = summary.data ?? extras?.purchase ?? null;
  function changed() {
    costs.reload();
    splits.reload();
    summary.reload();
    reload();
  }
  return (
    <>
      <PanelBody>
        <Card tone="kp" variant="top" link={milestones(property.id)} className="k-maincard">
          <CardHead icon={<Letter tone="k">K</Letter>} more>
            {t.kaufCard}
          </CardHead>
          <span className="k-xl">{f.money(property.purchase_price)}</span>
          <span className="k-chips k-main-chips">
            <Chip neutral>{t.price}</Chip>
            {purchase && purchase.acquisition_cost_count > 0 ? <Chip neutral>{t.plusCostsChip(f.money(purchase.acquisition_costs_total))}</Chip> : null}
          </span>
          <span className="k-one">{t.kaufSub(f.date(property.notarized_on), f.date(property.purchase_date))}</span>
        </Card>
        <Card variant="top" tone="kp" label={t.costsCard}>
          <CardHead icon={<Letter tone="n">N</Letter>} aside={purchase && purchase.acquisition_cost_count > 0 ? f.money(purchase.acquisition_costs_total) : undefined}>
            {t.costsCard}
          </CardHead>
          <Loading state={costs}>
            {(list) =>
              list.length === 0 ? (
                <PanelNote>{p.noCosts}</PanelNote>
              ) : (
                <RowList label={p.tabCosts}>
                  {list.map((cost) => (
                    <LinkRow
                      key={cost.id}
                      link={costLink(`${property.id}.${cost.id}`)}
                      label={ACQUISITION_COST_KIND[cost.kind]}
                      sub={t.costSub([cost.document_id ? p.rowWithReceipt : p.rowWithoutReceipt, ...(cost.paid_on ? [p.rowPaid(f.date(cost.paid_on))] : [])])}
                      figure={f.money(cost.amount)}
                    />
                  ))}
                </RowList>
              )
            }
          </Loading>
        </Card>
        <Card variant="top" tone="kp" label={t.splitsCard}>
          <CardHead icon={<Letter tone="k">A</Letter>}>{t.splitsCard}</CardHead>
          <Loading state={splits}>
            {(list) =>
              list.length === 0 ? (
                <PanelNote>{p.noSplit}</PanelNote>
              ) : (
                <RowList label={p.splitsList}>
                  {list.map((split) => (
                    <LinkRow
                      key={split.id}
                      link={splitLink(`${property.id}.${split.id}`)}
                      label={PRICE_SPLIT_SOURCE[split.source]}
                      sub={t.splitSub(property.selected_price_split_id === split.id)}
                      figure={f.percent(split.building_share)}
                    />
                  ))}
                </RowList>
              )
            }
          </Loading>
          {summary.data ? <AfaFigures summary={summary.data} property={property} /> : null}
        </Card>
        <Buttons>
          <ActionDialog label={p.addCost} title={p.addCostTitle} buttonClass="">
            {(close) => (
              <CostForm
                propertyId={property.id}
                onDone={() => {
                  close();
                  changed();
                }}
              />
            )}
          </ActionDialog>
          <ActionDialog label={p.addSplit} title={p.addSplitTitle}>
            {(close) => (
              <SplitForm
                propertyId={property.id}
                onDone={() => {
                  close();
                  changed(); // D133: the first split becomes the AfA basis on its own
                }}
              />
            )}
          </ActionDialog>
        </Buttons>
      </PanelBody>
    </>
  );
}

/** The Kauf milestones (frame 24): opens over Kauf & Nebenkosten. */
// --- The flat's surplus, row by row (§7.47 8, D641) ----------------------------------------

type Average = NonNullable<Flat["card"]["month_average"]>;
type AveragePart = NonNullable<Average["parts"]>[number];

/** „Überschuss im Monat“ row by row (D641): each row of the average's basis with its monthly
 * share (served, they add up to the figure), the months counted and the first; each opens its
 * bookings. Nothing is computed here. */
export function SurplusPanel({ flat, onClose }: { flat: Flat; onClose: () => void }) {
  const t = useT(propertyAreas);
  const l = useT(listText);
  const k = useKitFormat();
  const f = useFormat();
  const partLink = useChildLink(useDetail("ueberschussteil"));
  const average = flat.card.month_average;
  if (!average) return null;
  return (
    <DetailPanel title={t.surplusAverage(average.year)} backLabel={l.title} onClose={onClose}>
      <PanelHead
        eyebrow={flat.property.label}
        number={<span className={average.per_month.startsWith("-") ? "pa-deficit" : undefined}>{k.signedEuro(average.per_month)}</span>}
        tone="kb"
        chips={
          <>
            <Chip neutral>{t.surplusMonths(average.months)}</Chip>
            <Chip neutral>{t.heldSince(f.monthName(average.from_month))}</Chip>
          </>
        }
      />
      <PanelBody>
        <Card variant="top" tone="kb" label={t.surplusParts}>
          <CardHead icon={<Letter tone="m">Ø</Letter>}>{t.surplusParts}</CardHead>
          <RowList label={t.surplusParts}>
            {(average.parts ?? []).map((part) => (
              <LinkRow
                key={part.key}
                link={partLink(`${flat.property.id}.${part.key}`)}
                label={t.surplusPart(part.key)}
                sub={t.surplusPartYear(k.signedEuro(part.year_amount), Number(part.forecast) !== 0 ? k.signedEuro(part.forecast) : null)}
                figure={k.signedEuro(part.per_month)}
              />
            ))}
          </RowList>
        </Card>
      </PanelBody>
    </DetailPanel>
  );
}

/** One row of the surplus (D641): its booked rows, each opening its bank line, and the
 * forecast's share of the months left. */
export function SurplusPartPanel({ flat, partKey, onClose }: { flat: Flat; partKey: string; onClose: () => void }) {
  const t = useT(propertyAreas);
  const k = useKitFormat();
  const f = useFormat();
  const lineLink = useLineLink();
  const average = flat.card.month_average;
  const part: AveragePart | undefined = average?.parts?.find((p) => p.key === partKey);
  if (!average || !part) return null;
  const rows = part.bookings ?? [];
  const row = (b: (typeof rows)[number]) => {
    const label = b.counterparty || (ALLOCATION_CATEGORY[b.category as keyof typeof ALLOCATION_CATEGORY] ?? b.category);
    const sub = [f.date(b.booking_date), b.account_label].filter(Boolean).join(" · ");
    return b.transaction_id ? (
      <LinkRow key={b.allocation_id} link={lineLink(b.transaction_id, label)} label={label} sub={sub} figure={k.signedEuro(b.amount)} />
    ) : (
      <FigureRow key={b.allocation_id} label={label} sub={sub} figure={k.signedEuro(b.amount)} />
    );
  };
  return (
    <DetailPanel title={t.surplusPart(part.key)} backLabel={t.surplusAverage(average.year)} onClose={onClose}>
      <PanelHead
        eyebrow={`${flat.property.label} · ${t.surplusAverage(average.year)}`}
        number={k.signedEuro(part.per_month)}
        tone="kb"
        chips={<Chip neutral>{t.surplusPartYear(k.signedEuro(part.year_amount), null)}</Chip>}
      />
      <PanelBody>
        <Card variant="top" tone="kb" label={t.surplusBookings}>
          <CardHead icon={<Letter tone="m">U</Letter>}>{t.surplusBookings}</CardHead>
          {rows.length === 0 ? <OneLine>{t.surplusNoBookings}</OneLine> : null}
          <Fold
            more={rows.length > 5 ? <RowList label={t.surplusBookings}>{rows.slice(5).map(row)}</RowList> : undefined}
            openLabel={t.surplusMore(rows.length)}
            closeLabel={t.fewer}
          >
            <RowList label={t.surplusBookings}>
              {rows.slice(0, 5).map(row)}
              {Number(part.forecast) !== 0 ? <FigureRow label={t.surplusForecast} figure={k.signedEuro(part.forecast)} /> : null}
            </RowList>
          </Fold>
        </Card>
      </PanelBody>
    </DetailPanel>
  );
}

export function KaufMilestonesPanel({ flat, reload, onClose }: { flat: Flat; reload: () => void; onClose: () => void }) {
  const t = useT(propertyAreas);
  const l = useT(listText);
  const f = useFormat();
  const { property } = flat;
  const taxFree = useTaxFree(property.id) ?? null;
  return (
    <DetailPanel title={t.kaufCard} backLabel={l.title} onClose={onClose}>
      <PanelHead
        eyebrow={`${property.label} · ${t.kauf}`}
        number={f.money(property.purchase_price)}
        tone="kp"
        chips={
          <>
            <Chip neutral>{t.price}</Chip>
            <Chip neutral>{t.buildYear(property.build_year)}</Chip>
          </>
        }
        sub={taxFree ? `${t.taxFreeFrom} ${f.date(taxFree)}` : undefined}
      />
      <PanelBody>
        <Card variant="top" tone="kp" label={t.milestones}>
          <CardHead icon={<Letter tone="k">M</Letter>}>{t.milestones}</CardHead>
          <RowList label={t.milestones}>
            <FigureRow label={t.notarized} figure={f.date(property.notarized_on)} />
            <FigureRow label={t.possessionLong} figure={f.date(property.purchase_date)} />
          </RowList>
          <PanelNote>{t.milestonesNote}</PanelNote>
        </Card>
        <Buttons>
          <MilestoneButtons flat={flat} changed={reload} />
        </Buttons>
      </PanelBody>
    </DetailPanel>
  );
}

/** A cost row (frame 23's rows): opens over Kauf & Nebenkosten; today's fields and buttons. */
export function CostPanel({
  flat,
  costId,
  reload,
  onClose,
  onBack,
}: {
  flat: Flat;
  costId: string;
  reload: () => void;
  onClose: () => void;
  /** After a removal: back to Kauf & Nebenkosten, which no longer lists the row. */
  onBack: () => void;
}) {
  const p = useT(propertyPage);
  const l = useT(listText);
  const f = useFormat();
  const costs = useCosts(flat.property.id);
  const documents = useLoad(loadDocuments);
  const [removing, setRemoving] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const cost: AcquisitionCost | undefined = costs.data?.find((c) => c.id === costId);
  if (!cost) return null;
  async function remove(row: AcquisitionCost) {
    const what = p.costWhat(ACQUISITION_COST_KIND[row.kind], f.money(row.amount));
    if (!window.confirm(p.removeConfirm(what))) return;
    setRemoving(true);
    setError(null);
    try {
      await ok(api.DELETE("/api/acquisition-costs/{cost_id}", { params: { path: { cost_id: row.id } } }));
      reload();
      onBack();
    } catch (caught) {
      setError(caught);
    } finally {
      setRemoving(false);
    }
  }
  return (
    <DetailPanel title={ACQUISITION_COST_KIND[cost.kind]} backLabel={l.title} onClose={onClose}>
      <PanelHead eyebrow={`${flat.property.label} · ${p.tabCosts}`} number={f.money(cost.amount)} tone="kp" chips={<Chip neutral>{ACQUISITION_COST_KIND[cost.kind]}</Chip>} />
      <PanelBody>
        <Card label={p.tabCosts}>
          <RowList label={p.tabCosts}>
            <FigureRow label={p.paidOn} figure={f.date(cost.paid_on)} />
            <FigureRow label={p.receipt} figure={<DocumentRef id={cost.document_id} documents={documents.data} />} />
            <FigureRow label={p.note} figure={cost.note ?? "–"} />
          </RowList>
        </Card>
        {error ? <p className="error">{String((error as Error).message ?? error)}</p> : null}
        <Buttons>
          <SheetDialog label={p.edit} title={p.editCostTitle}>
            {(close) => (
              <CostForm
                key={cost.id}
                propertyId={flat.property.id}
                cost={cost}
                onDone={() => {
                  close();
                  costs.reload();
                  reload();
                }}
              />
            )}
          </SheetDialog>
          <button type="button" className="link" onClick={() => void remove(cost)} disabled={removing}>
            {removing ? p.removing : p.remove}
          </button>
        </Buttons>
      </PanelBody>
    </DetailPanel>
  );
}

/** A split (frame 23's rows): opens over Kauf & Nebenkosten; „als AfA-Basis wählen“. */
export function SplitPanel({ flat, splitId, reload, onClose }: { flat: Flat; splitId: string; reload: () => void; onClose: () => void }) {
  const p = useT(propertyPage);
  const l = useT(listText);
  const f = useFormat();
  const splits = useSplits(flat.property.id);
  const documents = useLoad(loadDocuments);
  const [selecting, setSelecting] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const split: PriceSplit | undefined = splits.data?.find((s) => s.id === splitId);
  if (!split) return null;
  const selected = flat.property.selected_price_split_id === split.id;
  async function select() {
    setSelecting(true);
    setError(null);
    try {
      await ok(
        api.POST("/api/properties/{property_id}/price-splits/{split_id}/select", {
          params: { path: { property_id: flat.property.id, split_id: splitId } },
        }),
      );
      reload();
    } catch (caught) {
      setError(caught);
    } finally {
      setSelecting(false);
    }
  }
  return (
    <DetailPanel title={PRICE_SPLIT_SOURCE[split.source]} backLabel={l.title} onClose={onClose}>
      <PanelHead
        eyebrow={`${flat.property.label} · ${p.tabSplit}`}
        number={f.percent(split.building_share)}
        tone="kp"
        chips={<Chip neutral>{selected ? p.afaBadge : p.buildingShare}</Chip>}
      />
      <PanelBody>
        <Card label={p.tabSplit}>
          <RowList label={p.tabSplit}>
            <FigureRow label={p.source} figure={PRICE_SPLIT_SOURCE[split.source]} />
            <FigureRow label={p.evidence} figure={<DocumentRef id={split.evidence_document_id} documents={documents.data} />} />
            <FigureRow label={p.note} figure={split.note ?? "–"} />
            <FigureRow label={p.recorded} figure={f.dateTime(split.recorded_at)} />
          </RowList>
        </Card>
        {error ? <p className="error">{String((error as Error).message ?? error)}</p> : null}
        {selected ? null : (
          <Buttons>
            <Button onClick={() => void select()} disabled={selecting}>
              {selecting ? p.choosing : p.choose}
            </Button>
          </Buttons>
        )}
      </PanelBody>
    </DetailPanel>
  );
}

// --- Steuer-Checkliste, Dokumente, Verlauf, Protokoll (frames 25–27b, D532–D533) ----------

function Checkliste({ flat, extras, reload }: { flat: Flat; extras: FlatExtras | undefined; reload: () => void }) {
  const t = useT(propertyAreas);
  // A change inside the checklist (a deposit booked from its to-do, an upload) reloads the page,
  // whose answer carries the head's count, and the checklist itself (its `refresh`).
  const [refresh, setRefresh] = useState(0);
  const changed = useCallback(() => {
    reload();
    setRefresh((n) => n + 1);
  }, [reload]);
  const checklist = extras?.checklist;
  const counts = checklist ? checklistMissing(checklist) : null;
  return (
    <>
      {checklist && counts ? (
        <PanelHead
          number={t.checklistMain(counts.missing.length)}
          tone={counts.missing.length > 0 ? "warn" : "up"}
          icon={<Letter tone="s">S</Letter>}
          label={`${t.checkliste} ${checklist.tax_year}`}
          chips={<Chip neutral>{t.checklistOf(counts.present, checklist.items.length)}</Chip>}
          sub={t.checklistFor(checklist.tax_year)}
        />
      ) : null}
      <PanelBody>
        <ChecklistTab propertyId={flat.property.id} refresh={refresh} onChanged={changed} />
      </PanelBody>
    </>
  );
}

function Dokumente({ flat, folded, reload }: { flat: Flat; folded: FlatFolded | undefined; reload: () => void }) {
  const t = useT(propertyAreas);
  const documents = folded?.documents;
  const record = useRecordLink();
  // Newest first (received), as „zuletzt“ on the row of „Zur Wohnung“ counts it.
  const sorted = documents ? [...documents].sort((a, b) => (a.document.received_at < b.document.received_at ? 1 : -1)) : [];
  const row = (entry: RelatedDocument) => (
    <LinkRow
      key={entry.document.id}
      link={record(DOCUMENT, entry.document.id, documentLabel(entry.document))}
      lead={<Letter tone="doc">{documentLabel(entry.document).slice(0, 1).toUpperCase()}</Letter>}
      label={documentLabel(entry.document)}
      sub={documentKind(entry.document)}
    />
  );
  return (
    <>
      <PanelHead
        number={documents ? String(documents.length) : "…"}
        tone="accent"
        chips={
          <>
            <Chip neutral>{t.documentsMain}</Chip>
            {sorted[0] ? <Chip neutral>{t.latest(documentLabel(sorted[0].document))}</Chip> : null}
          </>
        }
        sub={t.documentsFor}
      />
      <PanelBody>
        <Card variant="top" tone="accent" label={t.dokumente}>
          <CardHead icon={<Letter tone="doc">D</Letter>}>{t.dokumente}</CardHead>
          {/* Rule 10: more than 5 rows show 4 and fold the rest. */}
          <Fold
            openLabel={t.allDocuments(sorted.length)}
            closeLabel={t.fewer}
            more={sorted.length > 5 ? <RowList label={t.allDocuments(sorted.length)}>{sorted.slice(4).map(row)}</RowList> : null}
          >
            <RowList label={t.dokumente}>{(sorted.length > 5 ? sorted.slice(0, 4) : sorted).map(row)}</RowList>
          </Fold>
        </Card>
        {/* Today's table: linking another document and unlinking one stay here (D533). */}
        <details className="k-fold">
          <summary className="k-fold-toggle">
            <span className="k-fold-o">{t.documentsManage}</span>
            <span className="k-fold-c">{t.documentsManageClose}</span>
          </summary>
          <LinkedDocuments targetType="property" targetId={flat.property.id} onChanged={reload} />
        </details>
      </PanelBody>
    </>
  );
}

function Verlauf({ flat }: { flat: Flat }) {
  const t = useT(propertyAreas);
  const p = useT(propertyPage);
  const [unitId, setUnitId] = useState("");
  const load = useCallback(
    () =>
      ok(
        api.GET("/api/properties/{property_id}/history", {
          params: { path: { property_id: flat.property.id }, query: unitId ? { unit_id: unitId } : {} },
        }),
      ),
    [flat.property.id, unitId],
  );
  const history = useLoad(load);
  const f = useFormat();
  const latest = history.data?.length ? [...history.data].sort((x, y) => (x.effective_date < y.effective_date ? 1 : -1))[0] : undefined;
  const context = { units: flat.units, loans: flat.loans, tenancies: flat.tenancies, tenants: flat.tenants };
  return (
    <>
      <PanelHead
        number={history.data ? String(history.data.length) : "…"}
        tone="kf"
        chips={<Chip neutral>{t.historyMain}</Chip>}
        sub={latest ? t.latest(`${EVENT_TYPE[latest.type]} · ${f.date(latest.effective_date)}`) : undefined}
      />
      <PanelBody>
        <Card variant="top" tone="kf" label={t.verlauf}>
          <CardHead icon={<Letter tone="v">V</Letter>}>{t.verlauf}</CardHead>
          <PanelNote>{p.historyIntro}</PanelNote>
          {flat.units.length > 1 ? (
            <label className="pa-select">
              {p.historyUnit}
              <select value={unitId} onChange={(e) => setUnitId(e.target.value)}>
                <option value="">{p.allUnits}</option>
                {flat.units.map((unit) => (
                  <option key={unit.id} value={unit.id}>
                    {unit.label}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
          <Loading state={history}>
            {(entries) => (
              // Rule 10: more than 5 entries show 4 and fold the rest.
              <Fold
                openLabel={t.allEvents(entries.length)}
                closeLabel={t.fewer}
                more={entries.length > 5 ? <HistoryTimeline entries={entries.slice(4)} subject={historySubject(context)} /> : null}
              >
                <HistoryTimeline entries={entries.length > 5 ? entries.slice(0, 4) : entries} subject={historySubject(context)} />
              </Fold>
            )}
          </Loading>
        </Card>
      </PanelBody>
    </>
  );
}

function Protokoll({ flat }: { flat: Flat }) {
  const t = useT(propertyAreas);
  const p = useT(propertyPage);
  const load = useCallback(() => ok(api.GET("/api/properties/{property_id}/events", { params: { path: { property_id: flat.property.id } } })), [flat.property.id]);
  const events = useLoad(load);
  return (
    <>
      <PanelHead
        number={events.data ? String(events.data.length) : "…"}
        tone="cmo"
        chips={<Chip neutral>{t.auditMain}</Chip>}
      />
      <PanelBody>
        <Card variant="top" tone="cmo" label={t.protokoll}>
          <CardHead icon={<Letter tone="p">P</Letter>}>{t.protokoll}</CardHead>
          <PanelNote>{p.auditIntro}</PanelNote>
          <Loading state={events}>
            {(list) => {
              // Rule 10: more than 5 entries show the first 4, cut where a request's group ends.
              let cut = list.length;
              if (list.length > 5) {
                cut = 4;
                while (cut < list.length && list[cut]?.correlation_id === list[cut - 1]?.correlation_id) cut += 1;
              }
              return (
                <Fold openLabel={t.allEntries(list.length)} closeLabel={t.fewer} more={cut < list.length ? <AuditTrail events={list.slice(cut)} /> : null}>
                  <AuditTrail events={list.slice(0, cut)} />
                </Fold>
              );
            }}
          </Loading>
        </Card>
      </PanelBody>
    </>
  );
}


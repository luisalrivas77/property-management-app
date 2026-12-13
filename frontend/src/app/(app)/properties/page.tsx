"use client";

// Immobilien (phase 10 §7.38 and §7.41, D520–D533, D579–D581; mockup 35d frames 1, 2–2d, 34):
// one card per flat, its cold rent today; a tap opens the flat's panel, which starts with the
// flat's monthly surplus (the served month_plan) and its facts, then its tenancies, its owners'
// shares, „Wie rechnet sich die Wohnung?“, „Zur Wohnung“ with the flat's areas as rows, and the
// flat's Personen. Each area row opens the area as a side panel; an item inside an area is a
// panel on that panel, and „Darlehen“ goes to the loan's own page. This page is the one place
// that renders a panel (only the top panel of the stack is in the hash).
//
// Reads: the first view is one request, GET /properties/page (every flat's units, loans,
// tenancies, shares, card figures, purchase summary and checklist, with the owners and the
// tenants); the reads of the folded rows (Nebenkostenpauschalen, Dokumente, Verlauf, Protokoll)
// only when the fold or the flat's panel opens.
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";

import { api, ok } from "@/api/client";
import type { Owner, Tenant } from "@/api/schemas";
import { DetailLayout, DetailPanel, useDetail } from "@/components/DetailPanel";
import { Card, CardHead, Chip, LinkCard, LinkRow, PanelBody, RowList } from "@/components/kit";
import {
  AreaPanel,
  SurplusPanel,
  SurplusPartPanel,
  CostPanel,
  costsTerms,
  FlatEditPanel,
  FlatPanel,
  KaufMilestonesPanel,
  OwnerPanel,
  SplitPanel,
  TenancyPanel,
  UnitPanel,
} from "@/components/propertyAreaPanels";
import { PlanSharePanel } from "@/components/propertyFlatRatePanels";
import {
  type Flat,
  type FlatExtras,
  type FlatFolded,
} from "@/components/propertyAreaRows";
import { parseAreaId, splitId } from "@/components/propertyAreas";
import { Breadcrumbs, Loading } from "@/components/ui";
import { useLoad } from "@/components/useLoad";
import { useFormat, useT } from "@/i18n";
import { properties as messages } from "@/i18n/properties";
import { propertyAreas } from "@/i18n/propertyAreas";

import "./properties.css";

interface Data {
  flats: Flat[];
  owners: Owner[];
  tenants: Tenant[];
  /** Per flat, the purchase summary and the checklist the visible rows show. */
  extras: Record<string, FlatExtras>;
}

/** The whole first view in one request (GET /properties/page): per flat its units, loans, every
 * unit's tenancies, shares, card figures, purchase summary and checklist, with the owners and
 * the tenants. */
async function loadData(): Promise<Data> {
  const page = await ok(api.GET("/api/properties/page"));
  const flats = page.flats.map(
    ({ property, units, loans, tenancies, card, ownership }): Flat => ({
      property,
      units,
      loans,
      tenancies,
      tenants: page.tenants,
      card,
      ownership: ownership ?? null,
    }),
  );
  const extras = Object.fromEntries(
    page.flats.map((flat) => [
      flat.property.id,
      { purchase: flat.purchase, checklist: flat.checklist },
    ]),
  );
  return { flats, owners: page.owners, tenants: page.tenants, extras };
}

async function loadFolded(propertyId: string): Promise<FlatFolded> {
  const path = { params: { path: { property_id: propertyId } } };
  const [flatRate, documents, history, events] = await Promise.all([
    ok(api.GET("/api/properties/{property_id}/flat-rate-check", path)).catch(
      () => null,
    ),
    ok(api.GET("/api/properties/{property_id}/documents", path)).catch(
      () => null,
    ),
    ok(api.GET("/api/properties/{property_id}/history", path)).catch(
      () => null,
    ),
    ok(api.GET("/api/properties/{property_id}/events", path)).catch(() => null),
  ]);
  return { flatRate, documents, history, events };
}

/** Per flat, a read asked once and kept until `reload`. */
function useByFlat<T>(read: (propertyId: string) => Promise<T>) {
  const [values, setValues] = useState<Record<string, T>>({});
  const asked = useRef(new Set<string>());
  const ask = useCallback(
    (propertyId: string, again = false) => {
      if (asked.current.has(propertyId) && !again) return;
      asked.current.add(propertyId);
      void read(propertyId).then((value) =>
        setValues((before) => ({ ...before, [propertyId]: value })),
      );
    },
    [read],
  );
  return { values, ask };
}

export default function PropertiesPage() {
  const t = useT(messages);
  const state = useLoad(loadData);
  const folded = useByFlat(loadFolded);
  const askFolded = folded.ask;
  const flats = state.data?.flats;

  const reload = useCallback(() => {
    state.reload();
    for (const flat of flats ?? []) askFolded(flat.property.id, true);
  }, [state, flats, askFolded]);

  return (
    <section>
      <Breadcrumbs items={[{ label: t.more }, { label: t.title }]} />
      <div className="page-head">
        <h1>{t.title}</h1>
        <span className="spacer" />
        <Link href="/properties/new" className="button-link secondary">
          {t.add}
        </Link>
      </div>
      <Loading state={state}>
        {(data) => (
          <List
            data={data}
            extras={data.extras}
            folded={folded.values}
            askFolded={(id) => askFolded(id)}
            reload={reload}
          />
        )}
      </Loading>
    </section>
  );
}

function List({
  data,
  extras,
  folded,
  askFolded,
  reload,
}: {
  data: Data;
  extras: Record<string, FlatExtras>;
  folded: Record<string, FlatFolded>;
  askFolded: (propertyId: string) => void;
  reload: () => void;
}) {
  const t = useT(messages);
  const { flats, owners } = data;
  const property = useDetail("property");
  const tenancy = useDetail("tenancy");
  const owner = useDetail("owner");
  const area = useDetail("area");
  const unit = useDetail("unit");
  const cost = useDetail("cost");
  const split = useDetail("split");
  const milestones = useDetail("kaufmeilen");
  const planShare = useDetail("plananteil");
  const surplus = useDetail("ueberschuss"); // §7.47 8 (D641)
  const surplusPart = useDetail("ueberschussteil");
  const edit = useDetail("bearbeiten");
  const persons = useDetail("personen");

  // The flat whose open panel needs the folded reads (its rows' lines, Dokumente's count).
  const byId = (id: string | null | undefined) =>
    flats.find((flat) => flat.property.id === id);
  const areaOpen = parseAreaId(area.id);
  const panelFlat = byId(property.id) ?? byId(areaOpen?.propertyId);
  const panelFlatId = panelFlat?.property.id;
  useEffect(() => {
    if (panelFlatId) askFolded(panelFlatId);
  }, [panelFlatId, askFolded]);

  let panel = null;
  const costOpen = splitId(cost.id);
  const splitOpen = splitId(split.id);
  // An old link to the flat's Stammdaten opens the flat's panel (§7.41 (b)).
  const flatOpen =
    byId(property.id) ??
    (areaOpen?.area === "stammdaten" ? byId(areaOpen.propertyId) : undefined);
  if (flatOpen) {
    panel = (
      <FlatPanel
        flat={flatOpen}
        owners={owners}
        extras={extras[flatOpen.property.id]}
        folded={folded[flatOpen.property.id]}
        onOpenFold={() => askFolded(flatOpen.property.id)}
        onClose={property.id ? property.close : area.close}
      />
    );
  } else if (edit.id && byId(edit.id)) {
    panel = (
      <FlatEditPanel
        flat={byId(edit.id)!}
        reload={reload}
        onClose={edit.close}
        onBack={edit.back}
      />
    );
  } else if (areaOpen && byId(areaOpen.propertyId)) {
    const flat = byId(areaOpen.propertyId)!;
    panel = (
      <AreaPanel
        key={area.id}
        flat={flat}
        area={areaOpen.area}
        owners={owners}
        extras={extras[flat.property.id]}
        folded={folded[flat.property.id]}
        reload={reload}
        onClose={area.close}
      />
    );
  } else if (tenancy.id) {
    const flat = flats.find((f) =>
      f.tenancies.some((x) => x.id === tenancy.id),
    );
    if (flat)
      panel = (
        <TenancyPanel
          flat={flat}
          tenancyId={tenancy.id}
          onClose={tenancy.close}
        />
      );
  } else if (owner.id) {
    const found = owners.find((o) => o.id === owner.id);
    const flat = flats.find((f) =>
      f.ownership?.shares.some((s) => s.owner_id === owner.id),
    );
    if (found && flat)
      panel = <OwnerPanel flat={flat} owner={found} onClose={owner.close} />;
  } else if (unit.id) {
    const flat = flats.find((f) => f.units.some((u) => u.id === unit.id));
    const found = flat?.units.find((u) => u.id === unit.id);
    if (flat && found)
      panel = <UnitPanel flat={flat} unit={found} onClose={unit.close} />;
  } else if (costOpen && byId(costOpen.propertyId)) {
    panel = (
      <CostPanel
        key={cost.id}
        flat={byId(costOpen.propertyId)!}
        costId={costOpen.rest}
        reload={reload}
        onClose={cost.close}
        onBack={cost.back}
      />
    );
  } else if (splitOpen && byId(splitOpen.propertyId)) {
    panel = (
      <SplitPanel
        key={split.id}
        flat={byId(splitOpen.propertyId)!}
        splitId={splitOpen.rest}
        reload={reload}
        onClose={split.close}
      />
    );
  } else if (milestones.id && byId(milestones.id)) {
    panel = (
      <KaufMilestonesPanel
        flat={byId(milestones.id)!}
        reload={reload}
        onClose={milestones.close}
      />
    );
  } else if (persons.id) {
    panel = <PersonsPanel owners={data.owners.length} tenants={data.tenants.length} onClose={persons.close} />;
  } else if (surplusPart.id && splitId(surplusPart.id) && byId(splitId(surplusPart.id)!.propertyId)) {
    const open = splitId(surplusPart.id)!;
    panel = <SurplusPartPanel flat={byId(open.propertyId)!} partKey={open.rest} onClose={surplusPart.close} />;
  } else if (surplus.id && byId(surplus.id)) {
    panel = <SurplusPanel flat={byId(surplus.id)!} onClose={surplus.close} />;
  } else if (planShare.id && byId(planShare.id)) {
    panel = (
      <PlanSharePanel
        propertyId={planShare.id}
        label={byId(planShare.id)!.property.label}
        reload={reload}
        onClose={planShare.close}
      />
    );
  }

  return (
    <DetailLayout panel={panel}>
      <div className="pa-wrap">
        <div className="pa-list">
          {flats.length === 0 ? <p className="muted">{t.none}</p> : null}
          {flats.map((flat) => (
            <FlatCard key={flat.property.id} flat={flat} />
          ))}
          {/* §7.44 (d): one quiet row to the people lists, which no flat's card holds any more. */}
          <LinkCard link={persons.linkProps("alle")} label={t.allPersons} sub={t.allPersonsLine} />
        </div>
      </div>
    </DetailLayout>
  );
}

/** One flat (frame 1): its cold rent today and the Pauschalen or prepayments in force; the card
 * opens the flat's panel (frame 2). */
function FlatCard({ flat }: { flat: Flat }) {
  const a = useT(propertyAreas);
  const f = useFormat();
  const detail = useDetail("property");
  const { property, card } = flat;
  const hasCosts = Number(card.operating_costs_today) > 0;
  return (
    <Card
      variant="top"
      tone="kb"
      className="k-maincard pa-flat"
      link={detail.linkProps(property.id)}
    >
      <CardHead icon="W" more>
        {property.label}
      </CardHead>
      <span className="k-xl">{f.money(card.cold_rent_today)}</span>
      <span className="k-chips k-main-chips">
        <Chip neutral>{a.coldRentMonth}</Chip>
        {hasCosts ? (
          <Chip neutral>
            {a.plusCosts(f.money(card.operating_costs_today), costsTerms(flat))}
          </Chip>
        ) : null}
      </span>
    </Card>
  );
}

/** „Alle Personen“: the two people lists, each with its count (§7.44 (d)). */
function PersonsPanel({ owners, tenants, onClose }: { owners: number; tenants: number; onClose: () => void }) {
  const t = useT(messages);
  return (
    <DetailPanel title={t.allPersons} backLabel={t.title} onClose={onClose}>
      <PanelBody>
        <Card variant="top" tone="kb" label={t.allPersons}>
          <CardHead icon="P">{t.allPersons}</CardHead>
          <RowList>
            <LinkRow link={{ href: "/owners", "data-back": "none" }} label={t.ownersRow} figure={String(owners)} />
            <LinkRow link={{ href: "/tenants", "data-back": "none" }} label={t.tenantsRow} figure={String(tenants)} />
          </RowList>
        </Card>
      </PanelBody>
    </DetailPanel>
  );
}

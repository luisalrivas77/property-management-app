"use client";

// Immobilien (phase 10 §7.38, D520–D533; mockup 35d frames 1–10, 23–27b, 34–38): one card per
// flat with its rent today, its tenancies and its owners' shares, „Wie rechnet sich die
// Wohnung?“, „Zur Wohnung“ with the flat's areas as rows, and Personen. The flat has no page of
// its own any more: its card's „›“ opens the flat's panel, each area row opens the area as a
// side panel that closes back to this list, an item inside an area is a panel on that panel, and
// „Darlehen“ goes to the loan's own page. This page is the one place that renders a panel (only
// the top panel of the stack is in the hash).
//
// Reads: the list, the owners and the tenants once; per flat its units, loans, tenancies (one per
// unit, as every property screen reads them), shares and the card figures (D535, which replace
// the former one rent read per tenancy). The purchase summary and the checklist of the visible
// rows are asked after the cards; the reads of the folded rows (Nebenkostenpauschalen,
// Dokumente, Verlauf, Protokoll) only when the fold or the flat's panel opens.
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";

import { api, ok } from "@/api/client";
import { ApiError } from "@/api/errors";
import type { Owner, Property, PropertyOwnership, Tenant } from "@/api/schemas";
import { DetailLayout, useDetail } from "@/components/DetailPanel";
import { formatSharePercent, todayIso } from "@/components/format";
import {
  Card,
  CardHead,
  Chip,
  LinkRow,
  OneLine,
  RowList,
} from "@/components/kit";
import {
  AreaPanel,
  CostPanel,
  costsTerms,
  FlatPanel,
  KaufMilestonesPanel,
  OwnerPanel,
  SplitPanel,
  TenancyPanel,
  TenancyRows,
  UnitPanel,
} from "@/components/propertyAreaPanels";
import { PlanSharePanel } from "@/components/propertyFlatRatePanels";
import {
  AreaRow,
  type Flat,
  type FlatExtras,
  type FlatFolded,
  ZurWohnung,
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
}

async function loadFlat(property: Property, tenants: Tenant[]): Promise<Flat> {
  const path = { params: { path: { property_id: property.id } } };
  const [units, loans, card, ownership] = await Promise.all([
    ok(api.GET("/api/properties/{property_id}/units", path)),
    ok(api.GET("/api/properties/{property_id}/loans", path)),
    ok(api.GET("/api/properties/{property_id}/card", path)),
    ok(api.GET("/api/properties/{property_id}/ownership", path)).catch(
      (error: unknown): PropertyOwnership | null => {
        if (error instanceof ApiError && error.status === 404) return null; // no shares set yet
        throw error;
      },
    ),
  ]);
  const tenancies = (
    await Promise.all(
      units.map((unit) =>
        ok(
          api.GET("/api/units/{unit_id}/tenancies", {
            params: { path: { unit_id: unit.id } },
          }),
        ),
      ),
    )
  ).flat();
  return { property, units, loans, tenancies, tenants, card, ownership };
}

async function loadData(): Promise<Data> {
  const [list, owners, tenants] = await Promise.all([
    ok(api.GET("/api/properties")),
    ok(api.GET("/api/owners")),
    ok(api.GET("/api/tenants")),
  ]);
  const flats = await Promise.all(
    list.map((property) => loadFlat(property, tenants)),
  );
  return { flats, owners, tenants };
}

async function loadExtras(propertyId: string): Promise<FlatExtras> {
  const path = { params: { path: { property_id: propertyId } } };
  const [purchase, checklist] = await Promise.all([
    ok(api.GET("/api/properties/{property_id}/purchase-summary", path)).catch(
      () => null,
    ),
    ok(
      api.GET("/api/properties/{property_id}/checklist", {
        params: { path: { property_id: propertyId }, query: {} },
      }),
    ).catch(() => null),
  ]);
  return { purchase, checklist };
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
  const extras = useByFlat(loadExtras);
  const folded = useByFlat(loadFolded);
  const askExtras = extras.ask;
  const askFolded = folded.ask;
  const flats = state.data?.flats;

  useEffect(() => {
    for (const flat of flats ?? []) askExtras(flat.property.id);
  }, [flats, askExtras]);

  const reload = useCallback(() => {
    state.reload();
    for (const flat of flats ?? []) {
      askExtras(flat.property.id, true);
      askFolded(flat.property.id, true);
    }
  }, [state, flats, askExtras, askFolded]);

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
            extras={extras.values}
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
  const { flats, owners, tenants } = data;
  const property = useDetail("property");
  const tenancy = useDetail("tenancy");
  const owner = useDetail("owner");
  const area = useDetail("area");
  const unit = useDetail("unit");
  const cost = useDetail("cost");
  const split = useDetail("split");
  const milestones = useDetail("kaufmeilen");
  const planShare = useDetail("plananteil");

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
  if (property.id && byId(property.id)) {
    const flat = byId(property.id)!;
    panel = (
      <FlatPanel
        flat={flat}
        owners={owners}
        extras={extras[flat.property.id]}
        folded={folded[flat.property.id]}
        onOpenFold={() => askFolded(flat.property.id)}
        onClose={property.close}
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
  } else if (planShare.id && byId(planShare.id)) {
    panel = (
      <PlanSharePanel
        propertyId={planShare.id}
        label={byId(planShare.id)!.property.label}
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
            <FlatCards
              key={flat.property.id}
              flat={flat}
              owners={owners}
              extras={extras[flat.property.id]}
              folded={folded[flat.property.id]}
              onOpenFold={() => askFolded(flat.property.id)}
            />
          ))}
          <div className="pa-col-b">
            <Persons owners={owners.length} tenants={tenants.length} />
          </div>
        </div>
      </div>
    </DetailLayout>
  );
}

/** One flat: its card (frame 1), „Wie rechnet sich die Wohnung?“ and „Zur Wohnung“. */
function FlatCards({
  flat,
  owners,
  extras,
  folded,
  onOpenFold,
}: {
  flat: Flat;
  owners: Owner[];
  extras: FlatExtras | undefined;
  folded: FlatFolded | undefined;
  onOpenFold: () => void;
}) {
  const a = useT(propertyAreas);
  const t = useT(messages);
  const f = useFormat();
  const detail = useDetail("property");
  const ownerDetail = useDetail("owner");
  const { property, card } = flat;
  const name = new Map(owners.map((owner) => [owner.id, owner.full_name]));
  const shares = flat.ownership?.shares ?? [];
  const today = todayIso();
  const rented = new Set(card.tenancies.map((entry) => entry.unit_id));
  const newTenancyUnit =
    flat.units.find((u) => !rented.has(u.id)) ?? flat.units[0];
  const hasCosts = Number(card.operating_costs_today) > 0;
  return (
    <>
      <div className="pa-col-a">
        <Card
          variant="top"
          tone="kb"
          className="k-maincard pa-flat"
          label={property.label}
        >
          <CardHead icon="W" link={detail.linkProps(property.id)}>
            {property.label}
          </CardHead>
          <span className="k-xl">{f.money(card.cold_rent_today)}</span>
          <span className="k-chips k-main-chips">
            <Chip neutral>{a.coldRentMonth}</Chip>
            {hasCosts ? (
              <Chip neutral>
                {a.plusCosts(
                  f.money(card.operating_costs_today),
                  costsTerms(flat),
                )}
              </Chip>
            ) : null}
          </span>
          <p className="k-slab-h">{a.tenanciesHead}</p>
          <TenancyRows flat={flat} />
          {newTenancyUnit ? (
            <RowList>
              <LinkRow
                link={{ href: `/tenancies/new?unit=${newTenancyUnit.id}` }}
                label={<span className="pa-add-row">{t.addTenancy}</span>}
              />
            </RowList>
          ) : null}
          <p className="k-slab-h">{a.ownersHead}</p>
          {shares.length === 0 ? (
            <RowList>
              <LinkRow
                link={{
                  href: `/properties#d-area-${encodeURIComponent(`${property.id}.anteile`)}`,
                }}
                label={a.sharesNone}
              />
            </RowList>
          ) : (
            <RowList label={a.ownersHead}>
              {shares.map((share) => {
                const ownerName = name.get(share.owner_id) ?? "–";
                return (
                  <AreaRow
                    key={share.owner_id}
                    link={ownerDetail.linkProps(share.owner_id)}
                    letter={ownerName.slice(0, 1).toUpperCase()}
                    tone="o"
                    title={ownerName}
                    line={
                      property.purchase_date && property.purchase_date <= today
                        ? t.since(f.date(property.purchase_date))
                        : undefined
                    }
                    figure={formatSharePercent(share.share)}
                  />
                );
              })}
            </RowList>
          )}
        </Card>
        <Card variant="top" tone="kb" link={{ href: "/assets?tab=immobilie" }}>
          <CardHead icon="↗" more>
            {a.howTitle}
          </CardHead>
          <OneLine>{a.howSub}</OneLine>
        </Card>
      </div>
      <div className="pa-col-b">
        <ZurWohnung
          flat={flat}
          owners={owners}
          extras={extras}
          folded={folded}
          onOpen={onOpenFold}
        />
      </div>
    </>
  );
}

/** Personen (frame 1): Eigentümer and Mieter, each with its count, to their own pages. */
function Persons({ owners, tenants }: { owners: number; tenants: number }) {
  const a = useT(propertyAreas);
  const t = useT(messages);
  return (
    <Card variant="top" tone="cmo" label={a.persons}>
      <CardHead icon="P">{a.persons}</CardHead>
      <RowList label={a.persons}>
        <AreaRow
          link={{ href: "/owners" }}
          letter="E"
          tone="o"
          title={t.owners}
          line={t.ownersHint}
          figure={String(owners)}
        />
        <AreaRow
          link={{ href: "/tenants" }}
          letter="M"
          tone="e"
          title={t.tenants}
          line={t.tenantsHint}
          figure={String(tenants)}
        />
      </RowList>
    </Card>
  );
}

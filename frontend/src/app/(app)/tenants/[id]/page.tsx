"use client";

// Mieter (§9.1): contact data (IBAN write-only, mask shown), the tenancies they are a party
// of (GET /tenants/{id}/tenancies, with property, unit and role), documents, and erasure
// (GDPR). Erasure is refused with 409 retention_hold while the data must still be kept; the
// page then says until when, or why no date can be given yet.
//
// Phase 10 §7.38 (mockup 35d frame 32): a head card (the cold rent of the tenancy in force, the
// tenancy's status and unit as chips, one line), then the cards Kontakt, Mietverhältnisse (rows
// that open the rest in the detail panel), Dokumente (four rows, the rest folded; linking and
// unlinking folded behind „Verknüpfen und lösen ▾“) and „Daten löschen“ (one line, the rest in
// its dialog), then „Bearbeiten“ and „Daten löschen …“ full width.
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useState } from "react";

import { api, ok } from "@/api/client";
import { ApiError } from "@/api/errors";
import type { Property, RetentionResult, Tenancy, Tenant, Unit } from "@/api/schemas";
import { DocumentRowsCard } from "@/components/linkedDocumentRows";
import { isRunning, tenancyStatus, tenantName } from "@/components/entities";
import { DetailLayout, DetailPanel, useDetail, type Detail } from "@/components/DetailPanel";
import { todayIso } from "@/components/format";
import { RETENTION_CLASS, RETENTION_HOLD, TENANCY_ROLE } from "@/components/labels";
import { SheetDialog } from "@/components/SheetDialog";
import { Card, CardHead, Chip, FigureRow, LinkRow, OneLine, PanelHead, RowList } from "@/components/kit";
import { ActionDialog, Breadcrumbs, Facts, Loading, Notice } from "@/components/ui";
import { useLoad, type Loaded } from "@/components/useLoad";
import { formatter, translate, useFormat, useT } from "@/i18n";
import { tenants } from "@/i18n/tenants";
import { ErrorNotice } from "@/lib/ErrorNotice";

import "@/components/pageRows.css";
import "./tenant.css";

import { flatHref } from "@/components/propertyAreas";
import { Letter } from "@/components/propertyAreaRows";
import { IbanProposal } from "@/components/tenantIbanProposal";

import { TenantForm } from "../TenantForm";

export default function TenantPage() {
  const { id } = useParams<{ id: string }>();
  const t = useT(tenants);
  const f = useFormat();
  const load = useCallback(() => ok(api.GET("/api/tenants/{tenant_id}", { params: { path: { tenant_id: id } } })), [id]);
  const tenant = useLoad(load);
  const loadRows = useCallback(() => loadTenantTenancies(id), [id]);
  const rows = useLoad(loadRows);
  const detail = useDetail("tenancy");
  const [saved, setSaved] = useState(false);

  const open = detail.id ? rows.data?.find((row) => row.tenancy.id === detail.id) : undefined;
  const panel = open ? <TenancyPanel row={open} tenantId={id} onClose={detail.close} /> : null;

  return (
    <section>
      <DetailLayout panel={panel}>
        <Loading state={tenant}>
          {(data) => (
            <>
              <Breadcrumbs items={[{ href: "/tenants", label: t.list }, { label: tenantName(data) }]} />
              <div className="page-head">
                <h1>{tenantName(data)}</h1>
              </div>
              {data.erased_at ? (
                <Notice>{t.erased(f.dateTime(data.erased_at))}</Notice>
              ) : (
                <>
                  {saved ? <Notice>{t.saved}</Notice> : null}
                  <TenantHead tenant={data} rows={rows.data} />
                  {/* §7.45 1: asked for every tenant, also one with an IBAN (a rent from a second account). */}
                  <IbanProposal tenantId={data.id} onTaken={tenant.reload} />
                  <Card variant="top" tone="kf" label={t.contact}>
                    <CardHead icon={<Letter tone="n">K</Letter>}>{t.contact}</CardHead>
                    <RowList>
                      <FigureRow label={t.email} figure={data.email ?? t.notEntered} />
                      <FigureRow label={t.phone} figure={data.phone ?? t.notEntered} />
                      <FigureRow label={t.iban} figure={data.iban_masked ?? t.notEntered} />
                    </RowList>
                  </Card>
                </>
              )}
              <Card variant="top" tone="kf" label={t.tenancies}>
                <CardHead icon={<Letter tone="n">M</Letter>} aside={rows.data ? String(rows.data.length) : undefined}>
                  {t.tenancies}
                </CardHead>
                <TenantTenancies rows={rows} tenantId={data.id} detail={detail} />
              </Card>
              <DocumentRowsCard target="tenant" id={data.id} />
              {data.erased_at ? null : (
                <>
                  <Card variant="top" tone="kp" label={t.erase}>
                    <CardHead icon={<Letter tone="kp">!</Letter>}>{t.erase}</CardHead>
                    <OneLine>{t.eraseLine}</OneLine>
                  </Card>
                  <div className="tn-actions">
                    <SheetDialog label={t.edit} title={t.editTitle} buttonClass="k-btn k-full">
                      {(close) => (
                        <TenantForm
                          tenant={data}
                          onIbansChanged={() => tenant.reload()}
                          onSaved={() => {
                            close();
                            setSaved(true);
                            tenant.reload();
                          }}
                        />
                      )}
                    </SheetDialog>
                    <EraseTenant tenant={data} onErased={tenant.reload} />
                  </div>
                </>
              )}
            </>
          )}
        </Loading>
      </DetailLayout>
    </section>
  );
}

interface TenancyRow {
  tenancy: Tenancy;
  unit: Unit | undefined;
  property: Property | undefined;
}

/** The tenant's tenancies with their unit and property: one call per distinct unit and
 * property, a handful at this scale. */
async function loadTenantTenancies(tenantId: string): Promise<TenancyRow[]> {
  const tenancies = await ok(api.GET("/api/tenants/{tenant_id}/tenancies", { params: { path: { tenant_id: tenantId } } }));
  const units = await Promise.all(
    [...new Set(tenancies.map((t) => t.unit_id))].map((unitId) =>
      ok(api.GET("/api/units/{unit_id}", { params: { path: { unit_id: unitId } } })),
    ),
  );
  const properties = await Promise.all(
    [...new Set(units.map((u) => u.property_id))].map((propertyId) =>
      ok(api.GET("/api/properties/{property_id}", { params: { path: { property_id: propertyId } } })),
    ),
  );
  const unitById = new Map(units.map((unit) => [unit.id, unit]));
  const propertyById = new Map(properties.map((property) => [property.id, property]));
  return tenancies.map((tenancy) => {
    const unit = unitById.get(tenancy.unit_id);
    return { tenancy, unit, property: unit && propertyById.get(unit.property_id) };
  });
}

function roleOf(row: TenancyRow, tenantId: string): string {
  const role = row.tenancy.parties.find((party) => party.tenant_id === tenantId)?.role;
  return role ? TENANCY_ROLE[role] : "–";
}

/** The tenancies as rows: the unit, then property, role and move-in, and the status; the rest
 * (links to the property and the unit, the move-out) in the panel. */
function TenantTenancies({ rows, tenantId, detail }: { rows: Loaded<TenancyRow[]>; tenantId: string; detail: Detail }) {
  const t = useT(tenants);
  const f = useFormat();
  const today = todayIso();
  return (
    <Loading state={rows}>
      {(list) =>
        list.length === 0 ? (
          <p className="muted">{t.noTenancy}</p>
        ) : (
          <RowList label={t.tenancies}>
            {list.map((row) => (
              <LinkRow
                key={row.tenancy.id}
                link={detail.linkProps(row.tenancy.id)}
                label={`${row.unit?.label ?? "–"} · ${row.property?.label ?? "–"}`}
                sub={t.rowSubShort(roleOf(row, tenantId), f.date(row.tenancy.start_date))}
                figure={tenancyStatus(row.tenancy, today)}
              />
            ))}
          </RowList>
        )
      }
    </Loading>
  );
}

function TenancyPanel({ row, tenantId, onClose }: { row: TenancyRow; tenantId: string; onClose: () => void }) {
  const t = useT(tenants);
  const f = useFormat();
  const { tenancy, unit, property } = row;
  return (
    <DetailPanel title={unit?.label ?? t.tenancies} backLabel={t.tenancies} onClose={onClose}>
      <Facts
        rows={[
          [t.property, property ? <Link href={flatHref(property.id)}>{property.label}</Link> : "–"],
          [t.unit, unit ? <Link href={`/units/${unit.id}`}>{unit.label}</Link> : "–"],
          [t.role, roleOf(row, tenantId)],
          [t.moveIn, f.date(tenancy.start_date)],
          [t.moveOut, f.date(tenancy.end_date)],
          [t.status, <Link key="status" href={`/tenancies/${tenancy.id}`}>{tenancyStatus(tenancy, todayIso())}</Link>],
        ]}
      />
    </DetailPanel>
  );
}

function retentionExplanation(result: RetentionResult): string {
  const t = translate(tenants);
  const f = formatter();
  const kind = result.retention_class ? t.retainClass(RETENTION_CLASS[result.retention_class]) : "";
  if (result.retain_until) return t.retainUntil(f.date(result.retain_until), kind);
  if (result.hold) return t.retainHold(RETENTION_HOLD[result.hold], kind);
  return t.retainRunning(kind);
}

function EraseTenant({ tenant, onErased }: { tenant: Tenant; onErased: () => void }) {
  const t = useT(tenants);
  return (
    <>
      <ActionDialog label={t.eraseButton} title={t.eraseTitle} buttonClass="k-btn k-sec k-full tn-danger">
        {(close) => (
          <EraseForm
            tenant={tenant}
            onDone={() => {
              close();
              onErased();
            }}
          />
        )}
      </ActionDialog>
    </>
  );
}

function EraseForm({ tenant, onDone }: { tenant: Tenant; onDone: () => void }) {
  const t = useT(tenants);
  const [onRequest, setOnRequest] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function erase() {
    setBusy(true);
    setError(null);
    try {
      await ok(api.POST("/api/tenants/{tenant_id}/erase", { params: { path: { tenant_id: tenant.id } }, body: { on_request: onRequest } }));
      onDone();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  // Mockup 35d frame 33 (§7.44 (c)): the question as one card, the reason it cannot be done yet as
  // a warning card, the one red button under them; the same request, the same checkbox.
  const hold = error instanceof ApiError && error.kind === "retention_hold" ? error.body?.result : null;
  return (
    <div className="k-stack">
      <Card variant="top" tone="down" label={t.eraseTitle}>
        <CardHead>{t.eraseTitle}</CardHead>
        <OneLine>{t.eraseConfirm(tenantName(tenant))}</OneLine>
        <OneLine>{t.eraseIntro}</OneLine>
        <label className="inline">
          <input type="checkbox" checked={onRequest} onChange={(e) => setOnRequest(e.target.checked)} />
          {t.onRequest}
        </label>
      </Card>
      {hold ? (
        <div className="notice notice-warn" role="alert">
          <p>{t.notYet(retentionExplanation(hold))}</p>
        </div>
      ) : (
        <ErrorNotice error={error} />
      )}
      <button type="button" className="k-btn k-full tn-erase" onClick={() => void erase()} disabled={busy}>
        {busy ? t.erasing : t.eraseNow}
      </button>
    </div>
  );
}

/** The head card: the cold rent of the tenancy in force today (else the first listed), its
 * status and unit as chips, the name, role and move-in in one line. */
function TenantHead({ tenant, rows }: { tenant: Tenant; rows: TenancyRow[] | undefined }) {
  const t = useT(tenants);
  const f = useFormat();
  const today = todayIso();
  const row = rows?.find((r) => isRunning(r.tenancy, today)) ?? rows?.[0];
  const tenancyId = row?.tenancy.id;
  const load = useCallback(
    () =>
      tenancyId
        ? ok(api.GET("/api/tenancies/{tenancy_id}/rent", { params: { path: { tenancy_id: tenancyId }, query: { at: today } } }))
        : Promise.resolve(null),
    [tenancyId, today],
  );
  const rent = useLoad(load);
  if (!row) return <PanelHead number="–" tone="kf" sub={t.noTenancy} />;
  return (
    <PanelHead
      number={rent.data ? f.money(rent.data.cold_rent) : "–"}
      tone="kf"
      chips={
        <>
          <Chip neutral>{t.tenancyChip(tenancyStatus(row.tenancy, today))}</Chip>
          {row.unit ? <Chip neutral>{row.unit.label}</Chip> : null}
        </>
      }
      sub={t.headSub(tenantName(tenant), roleOf(row, tenant.id), f.date(row.tenancy.start_date))}
    />
  );
}

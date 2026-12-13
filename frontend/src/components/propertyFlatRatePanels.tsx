"use client";

// Nebenkostenpauschalen as a side panel of the Immobilien list (phase 10 §7.38, D529–D530;
// mockup 35d frames 11, 12a). Frame 11: what rose for the whole flat as the main number, the open
// job (a Wirtschaftsplan's recoverable share, „Anteil prüfen“), what rose per category, one
// „Pro Zimmer“ card per room with the new Pauschale, the earliest start, the 12-month check, and
// „Schreiben erstellen“ / „Mietänderung“. Every figure stands once and is the server's
// (GET …/flat-rate-check, its `new_pauschale` per room; the year's coverage from GET
// …/performance/actuals); the full table of the costs and their sources (the former card,
// components/planning.tsx FlatRateCard) stays behind „Kosten und Quellen“ for traceability.
// Frame 12a: a plan's recoverable share with where it came from (D530: read from the plan's
// lines or its printed „davon umlagefähig“, or typed by hand), the plan as a link, and the hand
// entry as the fallback; nothing is extracted here.
import { useCallback, useRef, useState } from "react";

import { api, ok } from "@/api/client";
import type { FlatRateCheck, FlatRatePlan, TenancyFlatRate, YearFigures } from "@/api/schemas";
import { DetailPanel, useChildLink, useDetail } from "@/components/DetailPanel";
import { blockingGroups, groupName, LetterForm, PassableButton, planName, rentChangeHref } from "@/components/flatRate";
import { Button, Buttons, Card, CardHead, Chip, FigureRow, LinkRow, PanelBody, PanelHead, PanelNote, RowList } from "@/components/kit";
import { ALLOCATION_CATEGORY } from "@/components/labels";
import { FlatRateCard, percentText, shownYear, signedMoney } from "@/components/planning";
import { ActionDialog, Loading } from "@/components/ui";
import { useLoad } from "@/components/useLoad";
import { useFormat, useT } from "@/i18n";
import { flatRateText } from "@/i18n/flatRate";
import { properties as listText } from "@/i18n/properties";
import { propertyAreas } from "@/i18n/propertyAreas";

import { Letter } from "./propertyAreaRows";
import { DOCUMENT, useRecordLink } from "./RecordPanels";

const BETRKV_SHOWN = (category: string) => category !== "electricity";

function useFlatRate(propertyId: string) {
  const load = useCallback(async () => {
    const [check, actuals] = await Promise.all([
      ok(api.GET("/api/properties/{property_id}/flat-rate-check", { params: { path: { property_id: propertyId } } })),
      // The 12-month check only; refused (no rule set) or failed, the panel shows without it.
      ok(api.GET("/api/properties/{property_id}/performance/actuals", { params: { path: { property_id: propertyId } } })).catch(() => null),
    ]);
    return { check, years: actuals?.years };
  }, [propertyId]);
  return useLoad(load);
}

/** The one date every Pauschale was set on, or null when they differ. */
function commonSetOn(tenancies: TenancyFlatRate[]): string | null {
  const dates = new Set(tenancies.map((t) => t.set_on));
  return dates.size === 1 ? (tenancies[0]?.set_on ?? null) : null;
}

/** The body of the Nebenkostenpauschalen panel (frame 11). */
export function FlatRatePanelBody({ propertyId, label }: { propertyId: string; label: string }) {
  const state = useFlatRate(propertyId);
  return <Loading state={state}>{({ check, years }) => <FlatRateBody check={check} years={years} propertyId={propertyId} label={label} />}</Loading>;
}

function FlatRateBody({ check, years, propertyId }: { check: FlatRateCheck; years: YearFigures[] | undefined; propertyId: string; label: string }) {
  const t = useT(propertyAreas);
  const fr = useT(flatRateText);
  const f = useFormat();
  const share = useChildLink(useDetail("plananteil"));
  const sources = useRef<HTMLDetailsElement>(null);
  // The rooms in name order (Zimmer 1, Zimmer 2, …), as the mockup lists them.
  const tenancies = [...(check.tenancies ?? [])].sort((a, b) => a.unit_label.localeCompare(b.unit_label, "de", { numeric: true }));
  if (tenancies.length === 0) {
    return (
      <PanelBody>
        <PanelNote>{t.frNone}</PanelNote>
      </PanelBody>
    );
  }
  const raise = tenancies.filter((x) => x.verdict === "raise");
  const lower = tenancies.filter((x) => x.verdict === "lower");
  const unknown = tenancies.filter((x) => x.verdict === "unknown");
  const acting = [...raise, ...lower];
  const setOn = commonSetOn(tenancies);
  const first = tenancies[0]!;
  // The flat's rise is one figure only when every Pauschale was set on the same day.
  const flatRise = setOn ? first.flat_rise : null;
  const verdictChip = raise.length > 0 ? t.frRaise : lower.length > 0 ? t.frLower : unknown.length > 0 ? t.frOpen : t.frFits;
  const tone = raise.length > 0 ? "warn" : lower.length > 0 ? "up" : unknown.length > 0 ? "muted" : "up";
  const earliest = raise[0]?.earliest_start ?? null;
  const sub = !setOn
    ? t.frSubMixed
    : flatRise === null
      ? t.frSubOpen
      : raise.length > 0
        ? t.frSubRaise(f.date(setOn))
        : lower.length > 0
          ? t.frSubLower(f.date(setOn))
          : t.frSubNone(f.date(check.as_of));
  const blocking = blockingGroups(check);
  const changes = setOn ? first.changes.filter((c) => BETRKV_SHOWN(c.category) && c.change !== null && Number(c.change) !== 0) : [];
  const year = years ? shownYear(years) : undefined;
  const gap = year?.flat_rate_gap_monthly ?? null;
  return (
    <>
      <PanelHead
        // D529: the flat's rise when a Pauschale can rise or must fall; today's Pauschalen
        // total when every one fits; „–“ while the rise is unknown.
        number={
          raise.length > 0 || lower.length > 0
            ? flatRise !== null
              ? signedMoney(flatRise)
              : String(acting.length)
            : unknown.length > 0
              ? "–"
              : f.money(check.pauschalen_total)
        }
        tone={tone}
        chips={
          <>
            <Chip tone={tone}>{verdictChip}</Chip>
            {earliest ? <Chip neutral>{t.frFrom(f.date(earliest))}</Chip> : null}
          </>
        }
        sub={sub}
      />
      <PanelBody>
        <Card variant="top" tone="kf" label={t.frCard}>
          <CardHead icon={<Letter tone="n">N</Letter>}>{t.frCard}</CardHead>
          {raise.length > 0 || lower.length > 0 ? (
            <span className="k-chips">
              <Chip tone={raise.length > 0 ? "warn" : "up"}>{raise.length > 0 ? t.frOverChip : t.frUnderChip}</Chip>
            </span>
          ) : null}
          <div className="fr-job">
            {blocking.map((plans) => (
              <p key={plans[0]?.valid_from} className="fr-job-text">
                {t.frCheckShare(groupName(plans))}
              </p>
            ))}
            {blocking.length > 0 ? (
              <Buttons>
                <Button link={share(propertyId)}>{t.frCheckButton}</Button>
              </Buttons>
            ) : null}
          </div>
        </Card>
        {changes.length > 0 && setOn ? (
          <Card label={raise.length > 0 ? t.frRose : t.frChanged}>
            <CardHead>{raise.length > 0 ? t.frRose : t.frChanged}</CardHead>
            <RowList label={raise.length > 0 ? t.frRose : t.frChanged}>
              {changes.map((change) => (
                <FigureRow
                  key={change.category}
                  label={ALLOCATION_CATEGORY[change.category]}
                  sub={t.frRoseSub(f.date(setOn))}
                  figure={signedMoney(change.change)}
                />
              ))}
            </RowList>
            <PanelNote>{t.frRoseNote}</PanelNote>
          </Card>
        ) : null}
        <p className="k-slab">{t.frPerRoom}</p>
        {tenancies.map((tenancy, index) => (
          <RoomCard key={tenancy.tenancy_id} tenancy={tenancy} index={index} />
        ))}
        {earliest ? <PanelNote>{t.frEarliest(f.date(earliest), f.month(check.as_of))}</PanelNote> : null}
        {year && gap !== null ? (
          <Card label={t.frYearCheck(year.year)}>
            <CardHead>{t.frYearCheck(year.year)}</CardHead>
            <RowList label={t.frYearCheck(year.year)}>
              <FigureRow label={t.frCosts} figure={f.money(year.umlagen_out)} />
              <FigureRow label={t.frPauschalen} figure={f.money(year.flat_rate_in)} />
              <FigureRow label={t.frGap} figure={t.frPerMonth(signedMoney(gap))} />
            </RowList>
          </Card>
        ) : null}
        <PanelNote>{t.frLaw}</PanelNote>
        {acting.length > 0 ? (
          <div className="fr-actions">
            <LetterButton rooms={acting} />
            {acting.length === 1 ? (
              <Button secondary className="k-full" link={{ href: rentChangeHref(acting[0]!.tenancy_id) }}>
                {fr.rentChange}
              </Button>
            ) : (
              <ActionDialog label={fr.rentChange} title={fr.rentChange} buttonClass="k-btn k-sec k-full">
                {() => (
                  <RowList label={t.frWhichRoom}>
                    {acting.map((tenancy) => (
                      <LinkRow key={tenancy.tenancy_id} link={{ href: rentChangeHref(tenancy.tenancy_id) }} label={tenancy.unit_label} />
                    ))}
                  </RowList>
                )}
              </ActionDialog>
            )}
          </div>
        ) : null}
        <details className="k-fold fr-sources" ref={sources}>
          <summary className="k-fold-toggle">
            <span className="k-fold-o">{t.frSourcesFold}</span>
            <span className="k-fold-c">{t.frSourcesClose}</span>
          </summary>
          <FlatRateCard check={check} actualYears={years} propertyId={propertyId} />
        </details>
      </PanelBody>
    </>
  );
}

/** One room (frame 11 „Pro Zimmer“): the room as title, the new Pauschale as the number, one line
 * with the old amount, the rise and the share. */
function RoomCard({ tenancy, index }: { tenancy: TenancyFlatRate; index: number }) {
  const t = useT(propertyAreas);
  const f = useFormat();
  const recorded = tenancy.recorded_pauschale ?? null;
  const number = recorded ?? tenancy.new_pauschale ?? tenancy.pauschale;
  const line =
    recorded !== null && tenancy.recorded_from
      ? t.frRoomRecorded(f.date(tenancy.recorded_from))
      : tenancy.rise === null
        ? t.frRoomOpen
        : t.frRoomLine(f.money(tenancy.pauschale), signedMoney(tenancy.rise), tenancy.share_percent != null ? percentText(tenancy.share_percent) : null);
  return (
    <Card variant="top" tone="kf" label={tenancy.unit_label}>
      <CardHead icon={<Letter tone="e">{String(index + 1)}</Letter>}>{tenancy.unit_label}</CardHead>
      <span className="k-big2">{f.money(number)}</span>
      <span className="k-one">{line}</span>
    </Card>
  );
}

// --- 12a: a Wirtschaftsplan's recoverable share ------------------------------------------------

/** The plan 12a shows: the first one whose share is missing, else the latest. */
function shownPlan(check: FlatRateCheck): { plan: FlatRatePlan; group: FlatRatePlan[] } | null {
  const plans = check.plans ?? [];
  const blocking = blockingGroups(check)[0];
  const plan = blocking?.[0] ?? [...plans].sort((a, b) => (a.valid_from < b.valid_from ? 1 : -1))[0];
  if (!plan) return null;
  return { plan, group: plans.filter((p) => p.valid_from === plan.valid_from) };
}

export function PlanSharePanel({
  propertyId,
  label,
  reload,
  onClose,
}: {
  propertyId: string;
  label: string;
  /** The page's reload: the list's „Nebenkostenpauschalen“ row counts the open jobs. */
  reload: () => void;
  onClose: () => void;
}) {
  const t = useT(propertyAreas);
  const l = useT(listText);
  const load = useCallback(
    () => ok(api.GET("/api/properties/{property_id}/flat-rate-check", { params: { path: { property_id: propertyId } } })),
    [propertyId],
  );
  const state = useLoad(load);
  return (
    <DetailPanel title={t.psTitle} backLabel={l.title} onClose={onClose}>
      <Loading state={state}>
        {(check) => {
          const shown = shownPlan(check);
          if (!shown) {
            return (
              <PanelBody>
                <PanelNote>{t.psNoPlan}</PanelNote>
              </PanelBody>
            );
          }
          return (
            <PlanShare
              label={label}
              plan={shown.plan}
              group={shown.group}
              reload={() => {
                state.reload();
                reload();
              }}
            />
          );
        }}
      </Loading>
    </DetailPanel>
  );
}

function PlanShare({ label, plan, group, reload }: { label: string; plan: FlatRatePlan; group: FlatRatePlan[]; reload: () => void }) {
  const t = useT(propertyAreas);
  const f = useFormat();
  const known = plan.passable_monthly != null && !plan.conflicting;
  const read = plan.passable_from === "cost_lines" || plan.passable_from === "printed";
  const name = planName(plan);
  const record = useRecordLink();
  return (
    <>
      <PanelHead
        eyebrow={`${label} · ${name}`}
        number={plan.total_monthly != null ? f.money(plan.total_monthly) : "–"}
        tone="kf"
        chips={
          <>
            <Chip neutral>{t.psHausgeld}</Chip>
            <Chip neutral>{t.psValidFrom(f.date(plan.valid_from))}</Chip>
          </>
        }
        sub={name}
      />
      <PanelBody>
        <Card variant="top" tone="kf" label={t.psTitle}>
          <CardHead icon={<Letter tone="e">U</Letter>}>{t.psTitle}</CardHead>
          <span className="k-big2">{known ? f.money(plan.passable_monthly) : t.psMissing}</span>
          <span className="k-chips">
            {known ? <Chip tone={read ? "up" : "muted"}>{read ? t.psRead : t.psHand}</Chip> : null}
            <Chip neutral>{t.psPerMonth}</Chip>
          </span>
          <RowList>
            <LinkRow
              link={record(DOCUMENT, plan.document_id, name)}
              label={name}
              sub={plan.document_date ? f.date(plan.document_date) : undefined}
            />
          </RowList>
          <PanelNote>{t.psRule}</PanelNote>
        </Card>
        <Card label={t.psNotInPlan}>
          <CardHead>{t.psNotInPlan}</CardHead>
          <p className="fr-step">{t.psStep1}</p>
          <p className="fr-step">{t.psStep2}</p>
          <p className="fr-step">{t.psStep3}</p>
          <PanelNote>{t.psAsk}</PanelNote>
        </Card>
        <div className="fr-share">
          <Buttons>
            <PassableButton plans={group} onSaved={reload} label={known ? t.psOtherButton : t.psHandButton} withPlanLinks={false} />
          </Buttons>
        </div>
      </PanelBody>
    </>
  );
}

/** „Schreiben erstellen“ for the flat: the letter of the one room that can change, or, with
 * several, the room chosen first (one letter per tenancy, as the server writes it). */
function LetterButton({ rooms }: { rooms: TenancyFlatRate[] }) {
  const t = useT(propertyAreas);
  const fr = useT(flatRateText);
  return (
    <ActionDialog label={fr.writeLetter} title={fr.letterTitle} buttonClass="k-btn k-full">
      {() => <LetterFor rooms={rooms} label={t.frWhichRoom} />}
    </ActionDialog>
  );
}

function LetterFor({ rooms, label }: { rooms: TenancyFlatRate[]; label: string }) {
  const [chosen, setChosen] = useState<string | null>(rooms.length === 1 ? rooms[0]!.tenancy_id : null);
  if (chosen) return <LetterForm tenancyId={chosen} />;
  return (
    <RowList label={label}>
      {rooms.map((room) => (
        <button key={room.tenancy_id} type="button" className="k-row fr-room-pick" onClick={() => setChosen(room.tenancy_id)}>
          <span className="k-label">{room.unit_label}</span>
          <span className="k-more" aria-hidden="true">
            ›
          </span>
        </button>
      ))}
    </RowList>
  );
}

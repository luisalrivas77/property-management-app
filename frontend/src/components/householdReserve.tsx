"use client";

// Haushalt › Reserve (phase 10 §7.14, mockup 33d version 5): the reserve against its target as
// the main card, the accounts that count, the monthly buffer, and either the ways to the target
// (below it) or one slim link to Ziel (above it). Every euro is the server's (D269); the display
// decisions sit in reserveView.ts. The side panels and both forms are in householdReservePanels.

import { useRouter } from "next/navigation";
import { useEffect, type ReactNode } from "react";

import type { components } from "@/api/types";
import { useT } from "@/i18n";
import { planning } from "@/i18n/planning";
import { reserveText } from "@/i18n/reserve";
import { RESERVE_DETAIL, reserveOldHashTarget } from "@/lib/planningRoutes";

import { DetailLayout, useDetail, type Detail } from "./DetailPanel";
import { DirtyNotice, PlannedChanges, PlanTodos, type PlanReady, TooFewMonths, usePlan } from "./householdPlan";
import { ReservePanels } from "./householdReservePanels";
import { Bar, Button, Card, CardHead, Chip, OneLine, type Tone } from "./kit";
import { usePlanFormat } from "./planFormat";
import { barFill, reserveLevel, type ReserveLevel, staleTodos } from "./reserveView";
import { Loading } from "./ui";

import "./householdReserve.css";

type Reserve = components["schemas"]["Reserve"];

/** The main card's edge: green while the target is met or passed, amber when money is missing
 * or a counted balance is old, the app's green before any account is chosen (33d v5 frames 1–5). */
function edgeTone(level: ReserveLevel, stale: boolean): Tone {
  if (level === "none") return "accent";
  if (level === "below" || stale) return "warn";
  return "up";
}

/** "6.0" → de „6,0“, en "6.0": the reserve's months with their one decimal, as the mockup writes
 * them (the plan format's `short` drops a trailing ",0"). */
export function oneDecimal(value: string | null | undefined, locale: string): string {
  if (value == null || value === "") return "–";
  const [int = "0", frac = "0"] = value.split(".");
  const text = `${int}.${(frac + "0").slice(0, 1)}`;
  return locale === "de" ? text.replace(".", ",") : text;
}

export function HouseholdReserveTab() {
  const { state, ready, panel: planPanel } = usePlan();
  const detail = useDetail(RESERVE_DETAIL);
  const router = useRouter();

  // The anchors and card panels of the tab before 33d v5 (`#reserve-ziel`, `#puffer`,
  // `#d-reservekarte-…`) open the panel that holds them now.
  useEffect(() => {
    const follow = () => {
      const target = reserveOldHashTarget(window.location.hash);
      if (!target) return;
      const [path] = target.split("#", 1);
      if (path === window.location.pathname + window.location.search) {
        window.location.replace(target);
      } else {
        router.replace(target, { scroll: false });
      }
    };
    follow();
    window.addEventListener("hashchange", follow);
    return () => window.removeEventListener("hashchange", follow);
  }, [router]);

  const reservePanel = ready && detail.id ? <ReservePanels id={detail.id} ready={ready} detail={detail} /> : null;
  return (
    <DetailLayout panel={reservePanel ?? planPanel}>
      <Loading state={state}>
        {(loaded) =>
          ready ? (
            <div className="stack planning" key={ready.epoch}>
              <ReserveScreen ready={ready} detail={detail} />
            </div>
          ) : (
            <TooFewMonths data={loaded} onChanged={state.reload} />
          )
        }
      </Loading>
    </DetailLayout>
  );
}

function ReserveScreen({ ready, detail }: { ready: PlanReady; detail: Detail }) {
  const t = useT(planning);
  const { shown, onChanged } = ready;
  const plan = shown.plan;
  const reserve = plan.reserve ?? null;
  const todos = (plan.todos ?? []).filter((todo) => todo.code !== "rate_missing" && todo.code !== "balance_stale");
  const level: ReserveLevel = reserve ? reserveLevel(reserve, plan.above_target) : "none";
  return (
    <>
      <PlannedChanges levers={ready.data.plan.levers} />
      <PlanTodos todos={todos} onChanged={onChanged} />
      <DirtyNotice text={t.dirtyNotice} />
      <div className="reserve-cols">
        <ReserveMainCard reserve={reserve} level={level} detail={detail} />
      </div>
    </>
  );
}

/** R, „Eure Reserve“ (frames 1–5): the reserve, its state against the target as chips, the bar,
 * its months of needs against the target's; before any account is chosen, the target and the
 * button that opens the accounts' panel. */
function ReserveMainCard({ reserve, level, detail }: { reserve: Reserve | null; level: ReserveLevel; detail: Detail }) {
  const r = useT(reserveText);
  const f = usePlanFormat();
  const stale = reserve ? staleTodos(reserve).length > 0 : false;
  const tone = edgeTone(level, stale);
  if (!reserve || level === "none") {
    return (
      <Card variant="top" tone={tone} className="k-maincard reserve-main" label={r.reserveTitle}>
        <CardHead icon="R">{r.reserveTitle}</CardHead>
        <span className="k-big2">{r.noAccounts}</span>
        <OneLine>{r.noAccountsLine(f.short(reserve?.target_months ?? "6"), f.euro(reserve?.target))}</OneLine>
        <div className="reserve-setup">
          <Button link={detail.linkProps("konten")}>{r.chooseAccounts}</Button>
        </div>
      </Card>
    );
  }
  let state: ReactNode;
  if (stale) state = <Chip tone="warn">{r.checkStand}</Chip>;
  else if (level === "below") state = <Chip tone="warn">{r.missing(f.euro(reserve.gap))}</Chip>;
  else if (level === "above") state = <Chip tone="up">{r.above}</Chip>;
  else state = <Chip tone="up">{r.reached}</Chip>;
  return (
    <Card variant="top" tone={tone} link={detail.linkProps("reserve")} className="k-maincard reserve-main">
      <CardHead icon="R" more>
        {r.reserveTitle}
      </CardHead>
      <span className="k-xl" data-testid="reserve-amount">
        {f.euro(reserve.amount)}
      </span>
      <span className="k-chips k-main-chips">
        {state}
        <Chip nb>{r.ofTarget(f.euro(reserve.target))}</Chip>
      </span>
      <span className="reserve-bar">
        <Bar tone={tone} fill={barFill(reserve.amount, reserve.target)} />
      </span>
      <span className="k-foot">
        <span>{r.monthsOfNeeds(oneDecimal(reserve.months, f.locale))}</span>
        <span>{r.targetMonths(f.short(reserve.target_months))}</span>
      </span>
    </Card>
  );
}

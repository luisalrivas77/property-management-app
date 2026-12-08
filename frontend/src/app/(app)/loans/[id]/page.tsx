"use client";

// Darlehen (§9.1): terms, the Tilgungsplan (year totals and every payment, as the API
// computes them), and the linked documents (Darlehensvertrag, Zinsbescheinigungen). The payout
// (Auszahlung: date and Darlehenssumme) is a milestone, so it changes through "Auszahlung
// korrigieren", a correcting event, never through Bearbeiten; the Tilgungsplan follows it.
//
// Phase 10 §7.38 (mockup 35d frames 13, 14, 36; D534): the loan's own page in the card style.
// The „Darlehen“ row of the Immobilien list comes straight here. A main card with Restschuld
// heute and the anfängliche Tilgung (GET /loans/{id}/summary, loaded on its own); the year
// totals as rows (4, the rest folded); the terms as two cards; the Tilgungsplan as periods
// (components/loanPeriods.ts: one row where the rate, the interest rate or the Zinsbindung
// changes, with how many months it lasts), every instalment behind „Alle Raten ▾“; a year, a
// period or an instalment opens the detail panel; the documents; „Bearbeiten“ slides the loan
// form in (the PATCH body is LoanForm's, unchanged; /loans/{id}/edit stays for a direct link).
import { useParams } from "next/navigation";
import { type ReactNode, useCallback } from "react";

import { api, ok } from "@/api/client";
import type { Loan, LoanSchedule, LoanSummary, Property } from "@/api/schemas";
import { DateCorrectionForm } from "@/components/corrections";
import { DetailLayout, useDetail, type Detail } from "@/components/DetailPanel";
import { LinkedDocuments } from "@/components/documents";
import { correctedFrom, findMilestone } from "@/components/history";
import { Buttons, Card, CardHead, Chip, FigureRow, Fold, LinkRow, MainCard, RowList } from "@/components/kit";
import { loanPeriods, monthYear } from "@/components/loanPeriods";
import { EntryRows, scheduleRowOpen, SchedulePanel, useBalanceText, useLoanSchedule, useLoanSummary } from "@/components/loans";
import { SheetDialog } from "@/components/SheetDialog";
import { ActionDialog, Breadcrumbs, CorrectedNote, Loading } from "@/components/ui";
import { useLoad } from "@/components/useLoad";
import { useFormat, useT } from "@/i18n";
import { loans } from "@/i18n/loans";

import { LoanForm } from "../LoanForm";

/** How many year rows and facts show before their fold (rule 10). */
const SHOWN = 4;

export default function LoanPage() {
  const { id } = useParams<{ id: string }>();
  const t = useT(loans);
  const load = useCallback(async () => {
    const loan = await ok(api.GET("/api/loans/{loan_id}", { params: { path: { loan_id: id } } }));
    const path = { params: { path: { property_id: loan.property_id } } };
    const [property, history] = await Promise.all([
      ok(api.GET("/api/properties/{property_id}", path)),
      ok(api.GET("/api/properties/{property_id}/history", path)),
    ]);
    return { loan, property, history };
  }, [id]);
  const data = useLoad(load);
  const schedule = useLoanSchedule(id);
  const summary = useLoanSummary(id);
  const rates = useDetail("rate");
  const years = useDetail("loanyear");

  function corrected() {
    data.reload();
    schedule.reload();
    summary.reload();
  }

  const panel =
    schedule.data && scheduleRowOpen(schedule.data, rates, years) ? <SchedulePanel schedule={schedule.data} rates={rates} years={years} backLabel={t.schedule} /> : null;

  return (
    <section className="loan-page">
      <DetailLayout panel={panel}>
        <Loading state={data}>
          {({ loan, property, history }) => {
            const payout = findMilestone(history, "loan.disbursed", loan.id);
            return (
              <div className="k-stack">
                <Breadcrumbs items={[{ href: "/properties", label: t.crumbProperties }, { label: property.label }]} />
                <div className="page-head">
                  <h1>{t.pageTitle(loan.lender, loan.contract_number)}</h1>
                </div>
                <LoanMain loan={loan} property={property} summary={summary.data} />
                <Loading state={schedule}>{(plan) => <YearsCard schedule={plan} years={years} />}</Loading>
                <TermsCard loan={loan} payoutFrom={correctedFrom(payout, loan.terms.disbursed_on)} summary={summary.data} />
                <FixedCard loan={loan} />
                <Loading state={schedule}>{(plan) => <PeriodsCard schedule={plan} rates={rates} />}</Loading>
                <Card variant="top" tone="kc" label={t.documents}>
                  <CardHead>{t.documents}</CardHead>
                  <LinkedDocuments targetType="loan" targetId={id} />
                </Card>
                <Buttons>
                  <SheetDialog label={t.edit} title={t.editTitle}>
                    {(close) => (
                      <LoanForm
                        propertyId={loan.property_id}
                        loan={loan}
                        onDone={() => {
                          close();
                          corrected();
                        }}
                        onCancel={close}
                      />
                    )}
                  </SheetDialog>
                  <ActionDialog label={t.correctPayout} title={t.correctPayout}>
                    {(close) => (
                      <DateCorrectionForm
                        idPrefix="disbursement"
                        label={t.correctPayoutLabel}
                        current={loan.terms.disbursed_on}
                        currentPrice={loan.terms.principal}
                        priceLabel={t.correctPayoutPrice}
                        priceHint={t.correctPayoutHint}
                        onSubmit={(values) =>
                          ok(
                            api.POST("/api/loans/{loan_id}/corrections/disbursement", {
                              params: { path: { loan_id: loan.id } },
                              body: { new_date: values.new_date, principal: values.purchase_price ?? null },
                            }),
                          )
                        }
                        onDone={() => {
                          close();
                          corrected();
                        }}
                      />
                    )}
                  </ActionDialog>
                </Buttons>
                <Card>
                  <LinkRow link={{ href: `/loans/new?property=${loan.property_id}` }} label={t.addAnother} />
                </Card>
              </div>
            );
          }}
        </Loading>
      </DetailLayout>
    </section>
  );
}

function LoanMain({ loan, property, summary }: { loan: Loan; property: Property; summary: LoanSummary | undefined }) {
  const t = useT(loans);
  const f = useFormat();
  const balanceText = useBalanceText();
  return (
    <MainCard
      title={property.label}
      icon="D"
      tone="kc"
      number={summary ? balanceText(summary) : "…"}
      chips={
        <>
          <Chip neutral>{t.balanceToday}</Chip>
          {summary?.initial_repayment_rate ? <Chip neutral>{t.repaymentChip(f.percent(summary.initial_repayment_rate))}</Chip> : null}
        </>
      }
      sub={t.loanOf(loan.lender)}
    />
  );
}

function YearsCard({ schedule, years }: { schedule: LoanSchedule; years: Detail }) {
  const t = useT(loans);
  const f = useFormat();
  const rows = schedule.years.map((year) => (
    <LinkRow
      key={year.year}
      link={years.linkProps(String(year.year))}
      label={String(year.year)}
      sub={t.yearSub(f.money(year.interest), f.money(year.principal))}
      figure={f.money(year.closing_balance)}
      figureSub={t.closingShort}
    />
  ));
  return (
    <Card variant="top" tone="kc" label={t.yearsTitle}>
      <CardHead icon="T">{t.yearsTitle}</CardHead>
      <Fold
        openLabel={t.allYears(rows.length)}
        closeLabel={t.fewer}
        more={rows.length > SHOWN + 1 ? <RowList>{rows.slice(SHOWN)}</RowList> : undefined}
      >
        <RowList label={t.years}>{rows.length > SHOWN + 1 ? rows.slice(0, SHOWN) : rows}</RowList>
      </Fold>
    </Card>
  );
}

function TermsCard({ loan, payoutFrom, summary }: { loan: Loan; payoutFrom: string | null; summary: LoanSummary | undefined }) {
  const t = useT(loans);
  const f = useFormat();
  const facts: [string, ReactNode][] = [
    [t.principal, f.money(loan.terms.principal)],
    [t.nominalRate, f.percent(loan.terms.nominal_rate)],
    [t.paymentMonth, f.money(loan.terms.monthly_payment)],
    [
      t.payout,
      <>
        {f.date(loan.terms.disbursed_on)}
        {payoutFrom ? <CorrectedNote original={f.date(payoutFrom)} /> : null}
      </>,
    ],
    [t.firstPayment, f.date(loan.terms.first_payment_on)],
    [t.beforeFirst, loan.terms.interest_only_before_first_payment ? t.interestOnly : "–"],
    ...(summary?.initial_repayment_rate ? [[t.initialRepayment, f.percent(summary.initial_repayment_rate)] as [string, string]] : []),
    ...(loan.contract_number ? [[t.contractNumber, loan.contract_number] as [string, string]] : []),
  ];
  const rows = facts.map(([label, value]) => <FigureRow key={label} label={label} figure={value} />);
  return (
    <Card variant="top" tone="kc" label={t.termsTitle}>
      <CardHead icon="K">{t.termsTitle}</CardHead>
      <Fold openLabel={t.allFacts(rows.length)} closeLabel={t.fewer} more={rows.length > SHOWN ? <RowList>{rows.slice(SHOWN)}</RowList> : undefined}>
        <RowList label={t.termsTitle}>{rows.slice(0, SHOWN)}</RowList>
      </Fold>
    </Card>
  );
}

function FixedCard({ loan }: { loan: Loan }) {
  const t = useT(loans);
  const f = useFormat();
  return (
    <Card variant="top" tone="kc" label={t.fixedTitle}>
      <CardHead icon="Z">{t.fixedTitle}</CardHead>
      <RowList label={t.fixedTitle}>
        <FigureRow label={t.fixedUntil} figure={loan.terms.fixed_until ? f.date(loan.terms.fixed_until) : "–"} />
        <FigureRow
          label={t.followUp}
          figure={loan.terms.follow_up_rate ? t.assumed(f.percent(loan.terms.follow_up_rate)) : t.followUpNone}
        />
        <FigureRow label={t.account} figure={loan.account_iban_masked ?? "–"} />
      </RowList>
    </Card>
  );
}

/** The Tilgungsplan as periods (D534); every instalment behind „Alle Raten ▾“. */
function PeriodsCard({ schedule, rates }: { schedule: LoanSchedule; rates: Detail }) {
  const t = useT(loans);
  const f = useFormat();
  const periods = loanPeriods(schedule.entries);
  return (
    <Card variant="top" tone="kc" label={t.periodsTitle}>
      <CardHead icon="T">{t.periodsTitle}</CardHead>
      <RowList label={t.periodsTitle}>
        {periods.map((period) => (
          <LinkRow
            key={period.first.number}
            link={rates.linkProps(String(period.first.number))}
            label={period.final ? t.periodFinal(monthYear(period.first.due_on)) : t.periodFrom(monthYear(period.first.due_on), f.money(period.payment))}
            sub={
              period.final
                ? t.periodFinalSub(f.percent(period.rate))
                : t.periodSub(period.months, monthYear(period.last.due_on), f.percent(period.rate), period.afterFixed)
            }
            figure={period.final ? f.money(period.payment) : undefined}
          />
        ))}
      </RowList>
      <details className="k-fold">
        <summary className="k-fold-toggle">
          <span className="k-fold-o">{t.allRatesFold}</span>
          <span className="k-fold-c">{t.fewer}</span>
        </summary>
        <p className="k-note">{t.scheduleHint}</p>
        <EntryRows schedule={schedule} detail={rates} />
      </details>
      <p className="k-note">{t.periodsNote}</p>
    </Card>
  );
}

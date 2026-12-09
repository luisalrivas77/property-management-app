// The Tilgungsplan as periods (phase 10 §7.38, D534; mockup 35d frames 13 and 14; Luis: „Instead
// of repeating the same thing over and over you can only show when it changes.“). Pure and
// import-free, so `npm run test:unit` checks it without a browser (loanPeriods.test.ts).
//
// A period is a run of the served schedule's instalments with the same Rate (`payment`), the
// same interest rate (`rate`) and the same side of the Zinsbindung's end (`follow_up_days` 0, or
// not: the first instalment with days at the follow-up rate starts the period after it). A
// change of any of the three starts a new period: a special repayment is a different payment, so
// it starts one, and so does the last, smaller instalment. The served strings are compared as
// they are; nothing is summed or rounded here (principle 1).

/** The fields of a served ScheduleEntry the grouping reads. */
export interface PeriodEntry {
  number: number;
  due_on: string;
  rate: string;
  payment: string;
  follow_up_days: number;
}

export interface LoanPeriod<E extends PeriodEntry = PeriodEntry> {
  first: E;
  last: E;
  /** How many instalments the period has. */
  months: number;
  payment: string;
  rate: string;
  /** The period starts after the Zinsbindung ended (the follow-up rate applies). */
  afterFixed: boolean;
  /** The loan's final instalment alone, when it differs from the one before it. */
  final: boolean;
}

export function loanPeriods<E extends PeriodEntry>(entries: readonly E[]): LoanPeriod<E>[] {
  const periods: LoanPeriod<E>[] = [];
  for (const entry of entries) {
    const afterFixed = entry.follow_up_days > 0;
    const open = periods[periods.length - 1];
    if (open && open.payment === entry.payment && open.rate === entry.rate && open.afterFixed === afterFixed) {
      open.last = entry;
      open.months += 1;
      continue;
    }
    periods.push({ first: entry, last: entry, months: 1, payment: entry.payment, rate: entry.rate, afterFixed, final: false });
  }
  const end = periods[periods.length - 1];
  if (end && periods.length > 1 && end.months === 1 && end.last === entries[entries.length - 1]) end.final = true;
  return periods;
}

/** „11.2026“ for an ISO day „2026-11-30“. */
export function monthYear(iso: string): string {
  const [year, month] = iso.split("-");
  return `${month}.${year}`;
}

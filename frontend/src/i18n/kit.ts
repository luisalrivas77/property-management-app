// The card kit's own words (components/kit/, phase 10 §7.14): short month names, a day with its
// short month, „in N Jahren“ and the few labels every kit component carries. German first,
// English beside it (glossary.md). Owned by the kit; a screen's own texts stay in its catalogue.
import { defineMessages } from "./core";

export const kitText = defineMessages({
  de: {
    // The short months of mockups 33a–33k: „Okt.“, but „März“, „Mai“, „Juni“, „Juli“ in full.
    months: "Jan.|Feb.|März|Apr.|Mai|Juni|Juli|Aug.|Sep.|Okt.|Nov.|Dez.",
    /** „29. Nov.“ */
    day: (day: number, month: string) => `${day}. ${month}`,
    numDay: (day: string, month: string) => `${day}.${month}.`,
    /** „Stand 29. Nov.“ */
    asOf: (day: string) => `Stand ${day}`,
    inYears: (years: number) => (years <= 0 ? "dieses Jahr" : years === 1 ? "in 1 Jahr" : `in ${years} Jahren`),
    today: "heute",
    more: "Mehr dazu",
    back: "Zurück",
    // A calculation's operators, read out before the row's label (the drawn sign is hidden).
    opPlus: "plus",
    opMinus: "minus",
    opTimes: "mal",
    opDivided: "geteilt durch",
    opEquals: "gleich",
  },
  en: {
    months: "Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec",
    day: (day: number, month: string) => `${day} ${month}`,
    numDay: (day: string, month: string) => `${day}/${month}`,
    asOf: (day: string) => `As of ${day}`,
    inYears: (years: number) => (years <= 0 ? "this year" : years === 1 ? "in 1 year" : `in ${years} years`),
    today: "today",
    more: "More",
    back: "Back",
    opPlus: "plus",
    opMinus: "minus",
    opTimes: "times",
    opDivided: "divided by",
    opEquals: "equals",
  },
});

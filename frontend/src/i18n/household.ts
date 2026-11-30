// Haushalt (mockup 19, step 4b); routes /household. German first, English beside it
// (glossary.md). Category and group names come from components/labels.ts and stay German until
// one shared category catalogue carries them (they are shared with Zu prüfen and Konten).
import { defineMessages } from "./core";

const de = {
  title: "Haushalt",
  subtitle: "Wohin das Geld geht",
  // the four tabs (phase 10 §7.9 (a), D288; Durchspielen §7.10 (a), D299; Budget into Monat §7.14)
  tabs: "Bereiche",
  tabMonth: "Monat",
  tabGoal: "Ziel",
  tabReserve: "Reserve",
  tabPlay: "Durchspielen",
  month: "Monat",
  running: " (läuft noch)",
  changed: "seit dem Abschluss geändert",
  changedTitle: "Seit dem Abschluss geändert",
  changedText: (month: string) =>
    `Seit dem Abschluss von ${month} hat sich eine Buchung des Monats geändert. Die festgehaltenen Kennzahlen bleiben, wie sie waren; diese Seite zeigt den Monat, wie er heute gebucht ist.`,
  figure: "Zahl",
  atClosing: "Beim Abschluss",
  today: "Heute",
  incomeWithFlat: "Einnahmen mit der Wohnung",
  saved: "Gespart",

  income: "Einnahmen",
  spending: "Ausgaben",
  savingsRate: "Sparquote",
  // Haushalt › Monat's budget card, its own read (Monat never waits for it; §7.14, mockup 33a)
  budgetReading: "wird gelesen …",
  budgetReadingAria: "Budget: wird gelesen, öffnet euer Budget",
  budgetFailed: "nicht lesbar",
  budgetFailedAria: "Budget: konnte nicht gelesen werden, öffnet euer Budget",
  openLines: (n: number) => (n === 1 ? "1 Umsatz" : `${n} Umsätze`),
  mean: (n: number) => `Ø ${n} ${n === 1 ? "Monat" : "Monate"}`,
  basis: (n: number, range: string) => `Basis der Durchschnitte: ${n} abgeschlossene Monate, ${range}.`,
  noMeansTitle: "Noch keine Durchschnitte",
  noMeansText: (n: number) =>
    `Die Durchschnitte erscheinen ab 3 abgeschlossenen Monaten in Folge; bisher ${n === 1 ? "ist es 1" : `sind es ${n}`}.`,


  differencesTitle: "Was diesen Monat anders ist",
  differencesNoneSoFar: "Bisher nichts Auffälliges",
  differencesNone: "Nichts Auffälliges",
  differenceNoPayments: "Keine einzelne Zahlung in diesem Monat.",

  under: " unter ",
  planningBudget: "Haushalt › Budget",
  noSpending: "In diesem Monat ist keine Ausgabe bestätigt.",
  category: "Kategorie",
  share: "Anteil",
  soFar: " bisher",
  planned: "Geplant",
  difference: "Unterschied",
  sum: "Summe",
  plannedCount: (n: number) => `${n} geplant`,
  showAllGroups: (n: number) => `Alle ${n} anzeigen`,
  showLess: "Weniger anzeigen",
  oneOffBadge: "Einmalig",
  withoutOneOffs: "Ohne Einmaliges",
  codePayments: (name: string) => `${name}: Zahlungen anzeigen`,
  notFinal:
    "Der Monat ist noch nicht abgeschlossen: „bisher“ zählt die bestätigten Umsätze bis heute. Der Vergleich mit „Geplant“ ist erst nach dem Monatsabschluss endgültig.",
  waiting: (lines: string, n: number) => `${lines} ${n === 1 ? "wartet" : "warten"} in Zu prüfen`,

  selectedCategory: "Ausgewählte Kategorie",
  meanOver: (n: number, range: string) => `Ø ${n} ${n === 1 ? "Monat" : "Monate"} (${range})`,
  subcategories: "Unterkategorien",
  plannedLine: (amount: string, text: string) => `Geplant ${amount} · ${text}`,
  savedTitle: "Gespart, nicht ausgegeben",
  savedText: "Überweisungen an eigene Konten zählen nicht als Ausgaben.",
  savedAmount: (amount: string) => ` Auf Spar-, Depot- und Börsenkonten und in Geldanlagen gingen ${amount}.`,
  stayed: (surplus: string, stayed: string) => `Vom Überschuss (${surplus}) sind ${stayed} auf den Girokonten geblieben.`,
  overInvested: (amount: string) => `Es wurde ${amount} mehr angelegt, als in diesem Monat übrig blieb.`,
};

type Messages = typeof de;

const en: Messages = {
  title: "Household",
  subtitle: "Where the money goes",
  tabs: "Sections",
  tabMonth: "Month",
  tabGoal: "Goal",
  tabReserve: "Reserve",
  tabPlay: "What if",
  month: "Month",
  running: " (still running)",
  changed: "changed since closing",
  changedTitle: "Changed since closing",
  changedText: (month) =>
    `Since ${month} was closed, one of the month's bookings has changed. The recorded key figures stay as they were; this page shows the month as it is booked today.`,
  figure: "Figure",
  atClosing: "At closing",
  today: "Today",
  incomeWithFlat: "Income with the flat",
  saved: "Saved",

  income: "Income",
  spending: "Spending",
  savingsRate: "Savings rate",
  budgetReading: "reading …",
  budgetReadingAria: "Budget: reading, opens your budget",
  budgetFailed: "could not be read",
  budgetFailedAria: "Budget: could not be read, opens your budget",
  openLines: (n) => (n === 1 ? "1 transaction" : `${n} transactions`),
  mean: (n) => `Ø ${n} ${n === 1 ? "month" : "months"}`,
  basis: (n, range) => `Basis of the averages: ${n} closed months, ${range}.`,
  noMeansTitle: "No averages yet",
  noMeansText: (n) => `The averages appear from 3 closed months in a row; so far there ${n === 1 ? "is 1" : `are ${n}`}.`,


  differencesTitle: "What is different this month",
  differencesNoneSoFar: "Nothing unusual so far",
  differencesNone: "Nothing unusual",
  differenceNoPayments: "No single payment in this month.",

  under: " under ",
  planningBudget: "Household › Budget",
  noSpending: "No spending is confirmed in this month.",
  category: "Category",
  share: "Share",
  soFar: " so far",
  planned: "Planned",
  difference: "Difference",
  sum: "Total",
  plannedCount: (n) => `${n} planned`,
  showAllGroups: (n) => `Show all ${n}`,
  showLess: "Show less",
  oneOffBadge: "One-off",
  withoutOneOffs: "Without one-offs",
  codePayments: (name) => `${name}: show payments`,
  notFinal:
    "The month is not closed yet: „so far“ counts the transactions confirmed up to today. The comparison with „Planned“ is final only after the month's closing.",
  waiting: (lines, n) => `${lines} ${n === 1 ? "is" : "are"} waiting in To review`,

  selectedCategory: "Selected category",
  meanOver: (n, range) => `Ø ${n} ${n === 1 ? "month" : "months"} (${range})`,
  subcategories: "Subcategories",
  plannedLine: (amount, text) => `Planned ${amount} · ${text}`,
  savedTitle: "Saved, not spent",
  savedText: "Transfers to your own accounts do not count as spending.",
  savedAmount: (amount) => ` ${amount} went to savings, depot and exchange accounts and into investments.`,
  stayed: (surplus, stayed) => `Of the surplus (${surplus}), ${stayed} stayed on the current accounts.`,
  overInvested: (amount) => `${amount} more was invested than was left over this month.`,
};

export const household = defineMessages({ de, en });

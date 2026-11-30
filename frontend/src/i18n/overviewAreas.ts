// Übersicht's card „Eure Bereiche“ (phase 10 §7.14, mockup 33k frames 1, 3, 4, 12, 14): one row
// per section, each with its figure, jumping straight to its tab. German first, English beside it
// (glossary.md); every figure is the server's.
import { defineMessages } from "./core";

export const overviewAreas = defineMessages({
  de: {
    title: "Eure Bereiche",
    /** „Monatsbudget Nov.“ */
    budget: (month: string) => `Monatsbudget ${month}`,
    budgetPlace: "Haushalt › Monat",
    /** „357 € übrig“ */
    budgetLeft: (amount: string) => `${amount} übrig`,
    /** More spent than the budget: „120 € über Budget“. */
    budgetOver: (amount: string) => `${amount} über Budget`,
    noBudget: "kein Budget",
    goal: "Ziel",
    /** „Ziel 250.000 € · 2031“ */
    goalTarget: (target: string, year: string) => `Ziel ${target} · ${year}`,
    /** A reserve goal: „Ziel 6 Mon. Reserve · 2031“ */
    goalReserve: (months: string, year: string) => `Ziel ${months} Mon. Reserve · ${year}`,
    goalPlace: "Haushalt › Ziel",
    reserve: "Reserve",
    reservePlace: "Haushalt › Reserve",
    reserveReached: "erreicht",
    /** „noch 4.800 €“ */
    reserveGap: (amount: string) => `noch ${amount}`,
    assets: "Eure Anlagen",
    assetsPlace: "Anlagen › Übersicht",
    /** „Bankkonten · 3“ */
    banks: (count: number) => `Bankkonten · ${count}`,
    banksPlace: "Mehr › Konten",
    /** Zu prüfen's number: „7 offen“ */
    reviewOpen: (count: string) => `${count} offen`,
  },
  en: {
    title: "Your areas",
    budget: (month: string) => `Budget ${month}`,
    budgetPlace: "Household › Month",
    budgetLeft: (amount: string) => `${amount} left`,
    budgetOver: (amount: string) => `${amount} over budget`,
    noBudget: "no budget",
    goal: "Goal",
    goalTarget: (target: string, year: string) => `Goal ${target} · ${year}`,
    goalReserve: (months: string, year: string) => `Goal ${months} mo. reserve · ${year}`,
    goalPlace: "Household › Goal",
    reserve: "Reserve",
    reservePlace: "Household › Reserve",
    reserveReached: "reached",
    reserveGap: (amount: string) => `${amount} to go`,
    assets: "Your investments",
    assetsPlace: "Investments › Overview",
    banks: (count: number) => `Bank accounts · ${count}`,
    banksPlace: "More › Accounts",
    reviewOpen: (count: string) => `${count} open`,
  },
});

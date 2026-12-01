// The running month's forecast on Haushalt › Monat (phase 10 §7.14, D319): the chip on the
// cards and the words of its side panels. German first, English beside it (glossary.md). Every
// figure is the server's (BudgetRunning.forecast); these are the words around it.
import { defineMessages, type Translation } from "./core";

const de = {
  chip: "Prognose",
  soFarChip: (value: string) => `bisher ${value}`,
  soFar: (value: string) => `bisher ${value}`,
  usual: (value: string) => `üblich ${value}`,
  stepIncome: "Einkommen bis Monatsende",
  stepSpending: "Ausgaben bis Monatsende",
  stepFree: "Was voraussichtlich frei wird",
  incomeLine: "Einkommen (Prognose)",
  spendingLine: "Ausgaben (Prognose)",
  oneOffs: "Einmaliges, wie gebucht",
  flatNet: "Mietkonto (netto)",
  incomeNote:
    "Was diesen Monat schon eingegangen ist, zählt so, wie es gebucht ist (bisher). Was noch nicht da ist, zählt mit eurem üblichen Monat, dem Schnitt der abgeschlossenen Monate (üblich).",
  spendingNote:
    "Jede Gruppe zählt das Höhere von bisher ausgegeben und eurem üblichen Monat. Einmaliges zählt nur, wie es gebucht ist.",
  finalNote: "Eine Prognose: erst nach dem Monatsende steht fest, was ihr anlegen könnt.",
};

const en: Translation<typeof de> = {
  chip: "Forecast",
  soFarChip: (value) => `so far ${value}`,
  soFar: (value) => `so far ${value}`,
  usual: (value) => `usual ${value}`,
  stepIncome: "Income by the month's end",
  stepSpending: "Spending by the month's end",
  stepFree: "What will likely be free",
  incomeLine: "Income (forecast)",
  spendingLine: "Spending (forecast)",
  oneOffs: "One-offs, as booked",
  flatNet: "Rental account (net)",
  incomeNote:
    "What has already arrived this month counts as booked (so far). What has not arrived yet counts with your usual month, the mean of the closed months (usual).",
  spendingNote:
    "Each group counts the higher of what was spent so far and your usual month. One-offs count only as booked.",
  finalNote: "A forecast: only after the month ends is it certain what you can invest.",
};

export const forecastText = defineMessages({ de, en });

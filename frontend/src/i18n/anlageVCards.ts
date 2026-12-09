// Steuern › Anlage V in the card style (phase 10 §7.39, D546, D547; mockup 35e frames 18–21):
// the main card, the line rows and a line's panel. German first, English beside it; the form's
// names (Anlage V, Zeile, Werbungskosten) stay German.
import { defineMessages } from "./core";

export const anlageVCards = defineMessages({
  de: {
    loss: "Verlust",
    surplus: "Überschuss",
    formNotPublished: (year: number) => `Formular ${year} noch nicht veröffentlicht`,
    incomeTotal: "Summe Einnahmen",
    costsTotal: "Summe Werbungs­kosten",
    owners: "Eigen­tümer",
    allLines: (n: number) => `Alle ${n} Zeilen ▾`,
    fewer: "Weniger ▴",
    allOf: (n: number) => `Alle ${n} ▾`,
    allPoints: (n: number) => `Alle ${n} Punkte ▾`,
    zeile: (n: number) => `Zeile ${n}`,
    sources: (n: number) => (n === 1 ? "1 Quelle" : `${n} Quellen`),
    receiptsMissing: (n: number) => (n === 1 ? "1 Beleg fehlt" : `${n} Belege fehlen`),
    taxYear: (year: number) => `Steuerjahr ${year}`,
    calculated: "So gerechnet",
    receipts: "Belege und Quellen",
    noSources: "Keine Belege zu dieser Zeile.",
  },
  en: {
    loss: "loss",
    surplus: "surplus",
    formNotPublished: (year: number) => `form ${year} not published yet`,
    incomeTotal: "Income in total",
    costsTotal: "Werbungskosten in total",
    owners: "Owners",
    allLines: (n: number) => `All ${n} lines ▾`,
    fewer: "Fewer ▴",
    allOf: (n: number) => `All ${n} ▾`,
    allPoints: (n: number) => `All ${n} points ▾`,
    zeile: (n: number) => `Line ${n}`,
    sources: (n: number) => (n === 1 ? "1 source" : `${n} sources`),
    receiptsMissing: (n: number) => (n === 1 ? "1 receipt missing" : `${n} receipts missing`),
    taxYear: (year: number) => `tax year ${year}`,
    calculated: "How it is calculated",
    receipts: "Receipts and sources",
    noSources: "No receipts for this line.",
  },
});

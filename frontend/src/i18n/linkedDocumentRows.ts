// A record's „Dokumente“ card (components/documentRows.tsx; phase 10 §7.38, mockup 35d).
import { defineMessages } from "./core";

export const documentRowsText = defineMessages({
  de: {
    documents: "Dokumente",
    none: "Noch keine Dokumente.",
    all: (n: number) => `Alle ${n} Dokumente ▾`,
    fewer: "Weniger anzeigen ▴",
    manage: "Verknüpfen und lösen ▾",
    manageClose: "Weniger ▴",
  },
  en: {
    documents: "Documents",
    none: "No documents yet.",
    all: (n: number) => `All ${n} documents ▾`,
    fewer: "Show less ▴",
    manage: "Link and unlink ▾",
    manageClose: "Less ▴",
  },
});

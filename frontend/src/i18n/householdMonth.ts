// Haushalt › Monat in the redesign (phase 10 §7.14, mockup 33a): its cards and their side
// panels, the budget's panel included (Budget is no longer a tab). German first, English beside
// it (glossary.md). Every figure is the server's; these are the words around it.
import { defineMessages, type Translation } from "./core";

const de = {
  budgetPanelTitle: "Euer Budget",
};

const en: Translation<typeof de> = {
  budgetPanelTitle: "Your budget",
};

export const monthText = defineMessages({ de, en });

// „Welcher Betrag gilt?“: the question a budget write asks when a lasting spending change plans a
// category the budget has a line for (phase 10 §7.15 ruling 3, household_scenario.budget_collision).
// German first, English beside it (glossary.md). Every figure is the server's (BudgetCollision).
import { defineMessages, type Translation } from "./core";

const de = {
  title: "Welcher Betrag gilt?",
  lead: "Für diese Kategorien plant das Budget einen Betrag und eine eurer Änderungen in Durchspielen einen anderen. Wählt je Kategorie, welcher gilt.",
  budget: "Budget",
  change: "Änderung",
  budgetOption: (value: string) => `Budget · ${value}`,
  changeOption: (value: string) => `Änderung · ${value}`,
  save: "Speichern",
  cancel: "Abbrechen",
  saving: "Wird gespeichert …",
};

const en: Translation<typeof de> = {
  title: "Which amount applies?",
  lead: "For these categories the budget plans one amount and one of your changes in What if another. Choose which applies for each category.",
  budget: "Budget",
  change: "Change",
  budgetOption: (value) => `Budget · ${value}`,
  changeOption: (value) => `Change · ${value}`,
  save: "Save",
  cancel: "Cancel",
  saving: "Saving …",
};

export const budgetCollision = defineMessages({ de, en });

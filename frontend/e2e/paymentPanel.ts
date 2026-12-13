// The payment panel's category picker (phase 10 §7.57 2, D663): the category is a field that
// opens a sheet on top; the specs search it and tap the category, as a person does.
import type { Locator } from "@playwright/test";

import { expect } from "./support";

/** Chooses `label` in the category picker of `row` (a „Zeile N“ group or the panel). */
export async function pickCategory(row: Locator, label: string): Promise<void> {
  await row.getByRole("button", { name: /^Kategorie\b/ }).click();
  const sheet = row.page().getByRole("dialog", { name: "Kategorie wählen" });
  await sheet.getByRole("searchbox", { name: "Kategorie suchen" }).fill(label);
  await sheet.getByRole("button", { name: label, exact: true }).click();
  await expect(sheet).toHaveCount(0);
}

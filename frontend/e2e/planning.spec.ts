// The property's Planung, on Anlagen › Immobilie since phase 10 §7.6 (phase-4.md §9, §11 step 3): it shows the projection the API computes, a
// lever (Wertsteigerung) changes only the URL and the screen recalculates through the API,
// and "Szenario speichern" writes a scenario row with the levers in force. A property whose
// purchase year has no rule set gets a plain notice instead of figures. Synthetic data only.
import { apiCall, expect, navigateTo, test } from "./support";

type Projection = { scenario: { sale_year: number; value_growth: string }; sale: { value: string } };
type Scenario = { name: string; levers: { value_growth: string } };

const address = { street: "Teststraße", house_number: "7", postal_code: "10115", city: "Berlin", country_code: "DE" };

/** "365698.33" → "365.698 €", the way the screen formats whole euros (the kit's format). */
function euro(value: string): string {
  const grouped = String(Math.round(Math.abs(Number(value)))).replace(/\B(?=(\d{3})+(?!\d))/g, ".");
  return `${Number(value) < 0 ? "-" : ""}${grouped} €`;
}

test("the projection renders, a lever recalculates and a scenario is saved", async ({ page, signedIn }) => {
  void signedIn;
  const property = await apiCall<{ id: string }>(page, "POST", "/api/properties", {
    label: "Wohnung Planung",
    kind: "etw",
    address,
    build_year: 1994,
    notarized_on: "2026-03-10",
    purchase_date: "2026-07-01",
    purchase_price: "300000.00",
  });
  await apiCall(page, "POST", "/api/loans", {
    property_id: property.id,
    lender: "Sparkasse Musterstadt",
    principal: "240000.00",
    nominal_rate: "0.0365",
    monthly_payment: "1130.00",
    disbursed_on: "2026-06-15",
    first_payment_on: "2026-07-30",
    fixed_until: "2034-04-30",
  });
  const projectionPath = `/api/properties/${property.id}/performance/projection`;
  const before = await apiCall<Projection>(page, "GET", projectionPath);
  const saleYear = before.scenario.sale_year;
  // A property without saved assumptions shows „Noch keine Annahmen“ (mockup 33j frame 2), so the
  // household's assumptions are saved first, at the projection's own defaults.
  await apiCall(page, "POST", `/api/properties/${property.id}/scenarios`, {
    property_id: property.id,
    name: "Standard",
    is_default: true,
    levers: { sale_year: saleYear },
  });

  // Planung left the menu in phase 10 wave 3 (a) (D288): an old link lands on the budget (Monat's
  // budget panel since §7.14, mockup 33a), and the property's Planung is Anlagen › Immobilie (§7.6).
  await page.goto("/planning");
  await expect(page).toHaveURL("/household#d-monatsbudget-offen");
  await navigateTo(page, "Anlagen");
  await page.getByRole("link", { name: "Immobilie", exact: true }).click();
  await expect(page).toHaveURL("/assets?tab=immobilie");
  // The page's cards (mockup 33j): the sale in its year, equity, money back, the assumptions.
  await expect(page.getByTestId("sale-year")).toHaveText(String(saleYear));
  await expect(page.getByTestId("sale-profit")).toBeVisible();
  await expect(page.getByText("Eine Planungsschätzung, keine Steuer- oder Anlageberatung.")).toBeVisible();

  // „So rechnen wir“ opens the sale's panel (in the hash): the sale price of the year is in it.
  await page.getByRole("link", { name: /^So rechnen wir/ }).click();
  await expect(page).toHaveURL(/#d-immobilie-verkauf$/);
  // The sale in figures sits in the panel's fold „Mehr zum Verkauf“ (mockup 33j frame 6).
  await page.getByText("Mehr zum Verkauf", { exact: true }).click();
  await expect(page.getByText(`Verkaufspreis ${saleYear}`).first()).toBeVisible();
  await expect(page.getByText(euro(before.sale.value)).first()).toBeVisible();

  // No household income yet: the tax effect asks for it instead of guessing, on Steuern ›
  // Eure Angaben of the year it is for (phase 10 D281), from the year's panel.
  await page.getByRole("link", { name: /^\d{4}( bisher)? / }).click();
  await expect(page).toHaveURL(/#d-immobilie-jahr$/);
  await expect(page.getByRole("link", { name: "Einkommen eintragen" }).first()).toHaveAttribute(
    "href",
    /^\/tax\/\d{4}\?tab=angaben#arbeitslohn$/,
  );

  // One step up on Wertsteigerung, in the assumptions' panel: only the URL changes, the API
  // recalculates and the panel shows the saved result against the changed one.
  await page.getByRole("link", { name: /^Eure Annahmen/ }).click();
  await expect(page).toHaveURL(/#d-immobilie-annahmen$/);
  await expect(page.getByRole("group", { name: "Wertsteigerung pro Jahr" })).toContainText("2,0 %");
  await page.getByRole("button", { name: "Wertsteigerung erhöhen" }).click();
  await expect(page).toHaveURL(/wertsteigerung=0\.025/);
  await expect(page.getByRole("group", { name: "Wertsteigerung pro Jahr" })).toContainText("2,5 %");
  const after = await apiCall<Projection>(page, "GET", `${projectionPath}?value_growth=0.025`);
  expect(after.sale.value).not.toBe(before.sale.value);
  const compare = page.getByRole("table", { name: "Was sich beim Verkauf ändert" });
  await expect(compare).toContainText(euro(before.sale.value));
  await expect(compare).toContainText(euro(after.sale.value));
  await expect(page.getByText("Annahmen geändert, nicht gespeichert.").first()).toBeVisible();

  // Saving records the levers in force as a scenario row.
  await page.getByRole("button", { name: "Szenario speichern" }).click();
  const dialog = page.getByRole("dialog", { name: "Szenario speichern" });
  await dialog.getByLabel("Name").fill("Mehr Wertsteigerung");
  await dialog.getByRole("button", { name: "Speichern" }).click();
  await expect(dialog).toBeHidden();
  await expect(page.getByText("Szenario „Mehr Wertsteigerung“ gespeichert.")).toBeVisible();
  const scenarios = await apiCall<Scenario[]>(page, "GET", `/api/properties/${property.id}/scenarios`);
  expect(scenarios).toHaveLength(2);
  const saved = scenarios.find((scenario) => scenario.name === "Mehr Wertsteigerung");
  expect(saved?.levers.value_growth).toBe("0.025");
  // The scenario's panel lists it with its levers.
  await page.getByRole("link", { name: /^Szenario/ }).click();
  await expect(page.getByRole("listitem").filter({ hasText: "Mehr Wertsteigerung" })).toContainText("2,5 %");

  // A second property bought in a year without a rule set: a notice, no figures.
  await apiCall(page, "POST", "/api/properties", {
    label: "Wohnung Altbestand",
    kind: "etw",
    address: { ...address, house_number: "9" },
    build_year: 1972,
    notarized_on: "2024-03-15",
    purchase_date: "2024-05-01",
    purchase_price: "210000.00",
  });
  await page.goto("/assets?tab=immobilie");
  await page.getByRole("combobox", { name: /^Immobilie/ }).selectOption({ label: "Wohnung Altbestand" });
  await expect(page.getByText(/Für das Kaufjahr dieser Immobilie gibt es noch kein Regelwerk\./)).toBeVisible();
  await expect(page.getByTestId("sale-profit")).toHaveCount(0);
});

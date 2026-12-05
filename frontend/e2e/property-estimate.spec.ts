// „Schätzung ändern“ on Anlagen › Immobilie (phase 10 §7.14, mockup 33j frame 9; review of
// 4 Dec 2026): saving the value today supersedes the default scenario with its own levers and
// only „Wert heute“ changed; without a scenario it records „Standard“ from the app's default
// levers, never from what-if levers in the URL; a sale year not after this year is said in words
// with the way to „Eure Annahmen“, and Save stays off. Synthetic data only.
import type { Page } from "@playwright/test";

import { apiCall, expect, test } from "./support";
import { berlinYear } from "./berlin";

type Levers = Record<string, unknown> & { sale_year: number; today_value?: string | null };
type Scenario = { id: string; name: string; is_default: boolean; levers: Levers };
type Projection = { scenario: Levers };

const address = { street: "Teststraße", house_number: "3", postal_code: "10115", city: "Berlin", country_code: "DE" };

async function flat(page: Page): Promise<string> {
  const property = await apiCall<{ id: string }>(page, "POST", "/api/properties", {
    label: "Wohnung Schätzung",
    kind: "etw",
    address,
    build_year: 1994,
    notarized_on: "2026-03-10",
    purchase_date: "2026-07-01",
    purchase_price: "300000.00",
  });
  return property.id;
}

type Body = { supersedes_id: string | null; is_default: boolean; name: string; levers: Levers };

/** The body of the next scenario POST, read where the browser sends it; the POST goes on. */
function posted(page: Page, id: string): Promise<Body> {
  return new Promise((resolve) => {
    void page.route(`**/api/properties/${id}/scenarios`, async (route) => {
      if (route.request().method() === "POST") resolve(JSON.parse(route.request().postData() ?? "null") as Body);
      await route.continue();
    });
  });
}

async function open(page: Page, query = ""): Promise<void> {
  await page.goto(`/assets?tab=immobilie${query}#d-immobilie-schaetzung`);
  await expect(page.getByRole("heading", { name: "Schätzung ändern" })).toBeVisible();
}

test("the estimate supersedes the default scenario with only „Wert heute“ changed", async ({ page, signedIn }) => {
  void signedIn;
  const id = await flat(page);
  const projection = await apiCall<Projection>(page, "GET", `/api/properties/${id}/performance/projection`);
  const saleYear = projection.scenario.sale_year;
  await apiCall(page, "POST", `/api/properties/${id}/scenarios`, {
    property_id: id,
    name: "Unser Plan",
    is_default: true,
    levers: { sale_year: saleYear, value_growth: "0.03", rent_growth: "0.025" },
  });
  const [standard] = (await apiCall<Scenario[]>(page, "GET", `/api/properties/${id}/scenarios`)).filter((s) => s.is_default);
  expect(standard).toBeDefined();

  // What-if levers in the URL do not reach the saved default.
  await open(page, "&wertsteigerung=0.05");
  await expect(page.getByText("Gespeichert im Szenario „Unser Plan“", { exact: false })).toBeVisible();
  await page.getByLabel("Wert heute").fill("320000");
  const request = posted(page, id);
  await page.getByRole("button", { name: "Speichern" }).click();
  const body = await request;
  expect(body.supersedes_id).toBe(standard!.id);
  expect(body.is_default).toBe(true);
  expect(body.name).toBe("Unser Plan");
  const { today_value: typed, ...rest } = body.levers;
  const { today_value: _before, ...kept } = standard!.levers;
  void _before;
  expect(Number(typed)).toBe(320000);
  expect(rest).toEqual(kept);
  await expect(page.getByText("Schätzung gespeichert.")).toBeVisible();
});

test("the first estimate records „Standard“ from the app's default levers, and says the sale year", async ({ page, signedIn }) => {
  void signedIn;
  const id = await flat(page);
  const projection = await apiCall<Projection>(page, "GET", `/api/properties/${id}/performance/projection`);
  const defaults = projection.scenario;

  await open(page, "&wertsteigerung=0.05");
  await expect(page.getByText(`Ab dann zählt die Wohnung im Ziel und im Plan als ${defaults.sale_year} verkauft.`)).toBeVisible();
  await page.getByLabel("Wert heute").fill("310000");
  const request = posted(page, id);
  await page.getByRole("button", { name: "Speichern" }).click();
  const body = await request;
  expect(body.supersedes_id).toBeNull();
  expect(body.is_default).toBe(true);
  expect(body.name).toBe("Standard");
  const { today_value: typed, ...rest } = body.levers;
  const { today_value: _none, ...expected } = defaults;
  void _none;
  expect(Number(typed)).toBe(310000);
  expect(rest).toEqual(expected);
  expect(rest.value_growth).not.toBe("0.05");
  await expect(page.getByText("Schätzung gespeichert.")).toBeVisible();
  const scenarios = await apiCall<Scenario[]>(page, "GET", `/api/properties/${id}/scenarios`);
  expect(scenarios.filter((s) => s.is_default)).toHaveLength(1);
});

test("a default whose sale year is not after this year: Save stays off, the reason in words and „Eure Annahmen“", async ({ page, signedIn }) => {
  void signedIn;
  const id = await flat(page);
  const thisYear = berlinYear();
  // A default saved in an earlier year whose sale year has come: served as the list reads it.
  await page.route(`**/api/properties/${id}/scenarios`, async (route) => {
    if (route.request().method() !== "GET") return route.continue();
    await route.fulfill({
      json: [{ id: "00000000-0000-4000-8000-0000000000e1", property_id: id, name: "Alt", is_default: true, levers: { sale_year: thisYear }, recorded_at: "2025-03-01T10:00:00Z" }],
    });
  });
  await open(page);
  const alert = page.getByRole("alert").filter({ hasText: `Das Verkaufsjahr ${thisYear} liegt nicht nach dem laufenden Jahr` });
  await expect(alert).toBeVisible();
  await expect(page.getByRole("button", { name: "Speichern" })).toBeDisabled();
  await alert.getByRole("link", { name: /Eure Annahmen/ }).click();
  await expect(page).toHaveURL(/#d-immobilie-annahmen$/);
});

// Haushalt › Hauskauf (Build 2): Eigenheim & Kapitalanlage calculator, Bundesbank mortgage-rate
// tracker + refresh, and refinancing / Sondertilgung check for an active property loan.
import { apiCall, expect, test } from "./support";

test("Hauskauf tab simulates Eigenheim & Kapitalanlage, switches Bundesbank rates and refreshes", async ({
  page,
  signedIn,
}) => {
  void signedIn;

  await page.goto("/household");
  const tabs = page.getByRole("navigation", { name: "Bereiche" });
  const purchaseTab = tabs.getByRole("link", { name: "Hauskauf" });
  await expect(purchaseTab).toBeVisible();
  await purchaseTab.click();
  await expect(page).toHaveURL(/\/household\?tab=hauskauf$/);

  const calcCard = page.getByTestId("purchase-calculator-card");
  await expect(calcCard).toBeVisible();
  await expect(calcCard.getByText("NW · 6,5 % GrESt")).toBeVisible();
  await expect(calcCard.getByText("4,03 % Bundesbank")).toBeVisible();
  await expect(page.getByTestId("purchase-hero-figure")).toHaveText("0,00 €");

  const ratesCard = page.getByTestId("purchase-rates-card");
  await expect(page.getByTestId("purchase-rates-subtitle")).toContainText(
    "Deutsche Bundesbank · MFI-Zinsstatistik · Stand Oktober 2026 (Referenzdaten)",
  );
  await expect(
    ratesCard.getByRole("img", { name: "Verlauf der deutschen Bauzinsen der letzten 24 Monate" }),
  ).toBeVisible();

  // Fill Equity & Monthly budget in Eigenheim mode and switch Bundesland to Bayern (3.5% GrESt).
  await calcCard.getByLabel("Eigenkapital (€)").fill("120000");
  await calcCard.getByLabel("Monatsbudget (€)").fill("2100");
  const simBy = page.waitForResponse(
    (r) => r.url().endsWith("/api/household-purchase/simulate") && r.request().method() === "POST",
  );
  await calcCard.getByLabel("Bundesland").selectOption("BY");
  expect((await simBy).status()).toBe(200);

  await expect(calcCard.getByText("BY · 3,5 % GrESt")).toBeVisible();
  // (120000 + 2100*12/0.0603) / (1 + 0.035 + 0.015 + 0.005 + 0.0357) = 493,000.00 €
  await expect(page.getByTestId("purchase-hero-figure")).toHaveText("493.000,00 €");
  await expect(page.getByTestId("home-closing-costs")).toHaveText("44.715,10 €");

  // Click Bundesbank 1–5 Jahre card (4,34 %) -> updates calculator interest rate & hero figure.
  const simRate = page.waitForResponse(
    (r) => r.url().endsWith("/api/household-purchase/simulate") && r.request().method() === "POST",
  );
  await page.getByTestId("rate-box-1_5y").click();
  expect((await simRate).status()).toBe(200);
  await expect(calcCard.getByLabel("Zinssatz (% p. a.)")).toHaveValue("4,34");
  await expect(calcCard.getByText("4,34 % Bundesbank")).toBeVisible();
  await expect(page.getByTestId("purchase-hero-figure")).toHaveText("474.000,00 €");

  // Switch to Kapitalanlage mode and adjust Kaltmiete -> server recalculates yield & cashflow.
  await calcCard.getByRole("radio", { name: "Kapitalanlage" }).click();
  await expect(calcCard.getByText("Bruttomietrendite")).toBeVisible();
  await expect(page.getByTestId("rental-gross-yield")).toHaveText("4,6 %");

  const simRent = page.waitForResponse(
    (r) => r.url().endsWith("/api/household-purchase/simulate") && r.request().method() === "POST",
  );
  await calcCard.getByLabel("Kaltmiete (€ / Monat)").fill("1500");
  expect((await simRent).status()).toBe(200);
  await expect(page.getByTestId("rental-gross-yield")).toHaveText("6 %");

  // Select 5–10 Jahre again and mock Bundesbank refresh cleanly.
  const sim5_10 = page.waitForResponse(
    (r) => r.url().endsWith("/api/household-purchase/simulate") && r.request().method() === "POST",
  );
  await page.getByTestId("rate-box-5_10y").click();
  expect((await sim5_10).status()).toBe(200);

  await page.route("**/api/household-purchase/rates/refresh", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        source: "Deutsche Bundesbank (MFI-Zinsstatistik)",
        is_fallback: false,
        as_of: "2026-11",
        source_updated_at: "02.12.2026",
        fetched_at: "2026-12-17T10:00:00Z",
        series: [
          {
            series_key: "1_5y",
            bundesbank_key: "BBIM1.M.DE.B.A2C.I.R.A.2250.EUR.N",
            latest_period: "2026-11",
            latest_rate: "0.044500",
            previous_rate: "0.043400",
            delta: "0.001100",
            provisional: true,
            points: [
              { period: "2026-10", rate: "0.043400", provisional: false },
              { period: "2026-11", rate: "0.044500", provisional: true },
            ],
          },
          {
            series_key: "5_10y",
            bundesbank_key: "BBIM1.M.DE.B.A2C.O.R.A.2250.EUR.N",
            latest_period: "2026-11",
            latest_rate: "0.042500",
            previous_rate: "0.040300",
            delta: "0.002200",
            provisional: true,
            points: [
              { period: "2026-10", rate: "0.040300", provisional: false },
              { period: "2026-11", rate: "0.042500", provisional: true },
            ],
          },
          {
            series_key: "over_10y",
            bundesbank_key: "BBIM1.M.DE.B.A2C.P.R.A.2250.EUR.N",
            latest_period: "2026-11",
            latest_rate: "0.044000",
            previous_rate: "0.043000",
            delta: "0.001000",
            provisional: true,
            points: [
              { period: "2026-10", rate: "0.043000", provisional: false },
              { period: "2026-11", rate: "0.044000", provisional: true },
            ],
          },
        ],
      }),
    });
  });

  const refreshSim = page.waitForResponse(
    (r) => r.url().endsWith("/api/household-purchase/simulate") && r.request().method() === "POST",
  );
  await ratesCard.getByRole("button", { name: "Aktualisieren" }).click();
  expect((await refreshSim).status()).toBe(200);

  await expect(page.getByTestId("purchase-rates-subtitle")).toContainText(
    "Deutsche Bundesbank · MFI-Zinsstatistik · Stand November 2026",
  );
  await expect(page.getByTestId("rate-box-5_10y")).toContainText("4,25 %");
  await expect(calcCard.getByLabel("Zinssatz (% p. a.)")).toHaveValue("4,25");
});

test("Hauskauf shows Anschlussfinanzierung and Sondertilgung for an existing property loan", async ({
  page,
  signedIn,
}) => {
  void signedIn;

  const property = await apiCall<{ id: string }>(page, "POST", "/api/properties", {
    label: "Altbau Eimsbüttel",
    kind: "etw",
    address: {
      street: "Osterstraße",
      house_number: "12",
      postal_code: "20259",
      city: "Hamburg",
      country_code: "DE",
    },
    build_year: 1912,
    notarized_on: "2022-03-10",
    purchase_date: "2022-06-01",
    purchase_price: "360000.00",
  });

  await apiCall(page, "POST", "/api/loans", {
    property_id: property.id,
    lender: "HASPA",
    principal: "280000.00",
    nominal_rate: "0.0180",
    monthly_payment: "900.00",
    disbursed_on: "2022-06-01",
    first_payment_on: "2022-07-01",
    fixed_until: "2032-06-30",
  });

  await page.goto("/household?tab=hauskauf");
  const refiCard = page.getByTestId("purchase-refinancing-card");
  await expect(refiCard).toBeVisible();
  await expect(refiCard).toContainText("Anschlussfinanzierung · Altbau Eimsbüttel");
  await expect(refiCard).toContainText("Zinsbindung bis 06/2032");

  const initialSaved = await page.getByTestId("refi-interest-saved").innerText();
  const simExtra = page.waitForResponse(
    (r) => r.url().endsWith("/api/household-purchase/simulate") && r.request().method() === "POST",
  );
  await refiCard.getByLabel("Sondertilgung (€)").fill("25000");
  expect((await simExtra).status()).toBe(200);

  const updatedSaved = await page.getByTestId("refi-interest-saved").innerText();
  expect(updatedSaved).not.toBe(initialSaved);
});

// Dokumente as section cards (phase 10 §7.37, mockup 35c): the cards in their order with their
// counts, the fold of a long card, the search, the old `?bereich=` link, the upload panel and no
// sideways scroll on a phone. The world is real: documents uploaded and typed through the API.
import type { Page } from "@playwright/test";

import { apiCall, expect, test } from "./support";

async function upload(page: Page, name: string): Promise<string> {
  const origin = new URL(page.url()).origin;
  const response = await page.request.post("/api/documents", {
    multipart: { file: { name, mimeType: "application/pdf", buffer: Buffer.from(`%PDF-1.4\n% ${name}\n%%EOF\n`) } },
    headers: { Origin: origin },
  });
  expect(response.status()).toBe(201);
  const body = (await response.json()) as { id?: string; document?: { id: string } };
  return body.document?.id ?? (body.id as string);
}

async function typed(page: Page, name: string, type: string, subtype: string, title: string, day: string, taxYear: number): Promise<void> {
  const id = await upload(page, name);
  await apiCall(
    page,
    "PUT",
    `/api/documents/${id}/typing`,
    { typing: { type, subtype, title, document_date: day, tax_year: taxYear }, fields: null },
    200,
  );
}

async function seed(page: Page): Promise<void> {
  for (let n = 1; n <= 6; n += 1) {
    await typed(page, `rechnung-${n}.pdf`, "invoice", "utility_bill", `Rechnung Stadtwerke ${n}`, `2026-0${n}-10`, 2026);
  }
  await typed(page, "bescheid.pdf", "bescheid", "einkommensteuerbescheid", "Einkommensteuerbescheid 2024", "2025-06-20", 2024);
  await upload(page, "Scan-ohne-Art.pdf");
}

test("Dokumente: section cards, the fold, the search and the old section link", async ({ page, signedIn }) => {
  void signedIn;
  await page.goto("/documents");
  await expect(page.getByText("Noch keine Dokumente")).toBeVisible();
  await seed(page);
  await page.goto("/documents");

  // The main card counts them all (D282 order below it: Immobilie first).
  await expect(page.getByRole("heading", { name: "Dokumente", level: 2 })).toBeVisible();
  // The chip „offen“ counts the document nothing typed yet.
  await expect(page.getByText("1 offen")).toBeVisible();

  // A card with nothing waiting starts folded; opening it is one click on its heading.
  await page.getByRole("button", { name: "Immobilie aufklappen" }).click();
  const property = page.getByRole("region", { name: /Immobilie/ });
  await expect(property).toBeVisible();

  // Six rows fold: four show, the rest wait behind „Alle 6 Dokumente“.
  const rows = property.getByRole("list", { name: "Immobilie" }).getByRole("link");
  await expect(rows).toHaveCount(4);
  await property.getByRole("button", { name: /Alle 6 Dokumente/ }).click();
  await expect(rows).toHaveCount(6);
  await property.getByRole("button", { name: /Weniger/ }).click();
  await expect(rows).toHaveCount(4);

  // A document without a tax year says so on its row.
  await expect(page.getByText("ohne Jahr")).toBeVisible();

  // The search runs in the server and leaves one card with its hits.
  await page.getByRole("searchbox", { name: "Dokumente suchen" }).fill("Einkommensteuerbescheid");
  await expect(page.getByRole("link", { name: /Einkommensteuerbescheid 2024/ })).toBeVisible();
  await expect(page.getByRole("link", { name: /Rechnung Stadtwerke 1/ })).toHaveCount(0);
  await expect(page).toHaveURL(/q=Einkommensteuerbescheid/);

  // The old „?bereich=“ link (Anlagen › ETF) now opens that card instead of filtering.
  await page.goto("/documents?bereich=steuern");
  await expect(page.getByRole("link", { name: /Einkommensteuerbescheid 2024/ })).toBeVisible();
  await expect(page.getByText("ohne Jahr")).toBeVisible();
});

test("Dokumente: the upload panel opens from the head and the page never scrolls sideways", async ({ page, signedIn }) => {
  void signedIn;
  await page.goto("/documents");
  await expect(page.getByRole("heading", { name: "Dokumente", level: 1 })).toBeVisible();
  await seed(page);
  const sideways = () => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  // Measured with the cards open (a search opens every card with hits) and with a panel open.
  for (const width of [320, 360, 390]) {
    await page.setViewportSize({ width, height: 800 });
    await page.goto("/documents?q=Rechnung");
    await expect(page.getByRole("link", { name: /Rechnung Stadtwerke 6/ })).toBeVisible();
    expect(await sideways(), `sideways scroll at ${width}px`).toBeLessThanOrEqual(0);
    await page.getByRole("link", { name: /Rechnung Stadtwerke 6/ }).click();
    await expect(page.getByRole("dialog")).toBeVisible();
    expect(await sideways(), `sideways scroll with a panel at ${width}px`).toBeLessThanOrEqual(0);
  }
  // The top bar's „Hochladen“ opens the upload box, also from a cold load of its address.
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto("/documents#d-hochladen-neu");
  await expect(page.getByLabel("Datei hochladen")).toBeAttached();
  await page.goto("/documents");
  await page.getByRole("link", { name: "Hochladen", exact: true }).click();
  await expect(page.getByLabel("Datei hochladen")).toBeAttached();
  await page.setViewportSize({ width: 390, height: 800 });
  await page.goto("/documents");
  await page.getByRole("button", { name: "Dokumente hochladen" }).click();
  await expect(page.getByLabel("Datei hochladen")).toBeAttached();
  await expect(page.getByLabel("Automatisch auslesen")).toBeVisible();

  // The capture page reached from here goes back to Dokumente.
  await page.goto("/capture?von=dokumente");
  await expect(page.getByRole("link", { name: /‹ Dokumente/ })).toBeVisible();
  const over = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(over, "sideways scroll on the capture page").toBeLessThanOrEqual(0);
});

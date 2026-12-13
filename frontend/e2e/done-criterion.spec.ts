// Flow 2 (§10.3): the phase 1 done criterion through the UI. An ETW with a flat and a
// parking space, its loan, a tenant and a tenancy with rent, the lease uploaded as a PDF and
// linked to the tenancy, then the move-in corrected. The property's Verlauf (History) must
// show purchase → financing → possession → move-in (marked corrected) → rent, in that order.
// The dates are those of the timeline.yaml scenario (backend/tests/fixtures/phase1).
import { expect, navigateTo, test } from "./support";

const LEASE_PDF = Buffer.from(
  "%PDF-1.4\n1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n" +
    "2 0 obj << /Type /Pages /Kids [] /Count 0 >> endobj\n" +
    "trailer << /Root 1 0 R >>\n%%EOF\n",
);

test("the done criterion: ETW, loan, tenancy, lease, corrected move-in, History in order", async ({ page, signedIn }) => {
  void signedIn;
  let propertyUrl = "";

  await test.step("the property: an ETW bought in 2024", async () => {
    await page.getByRole("link", { name: "Immobilie anlegen" }).click();
    await page.getByLabel("Bezeichnung").fill("Wohnung Lindenstraße");
    await page.getByLabel("Art", { exact: true }).selectOption({ label: "Eigentumswohnung (ETW)" });
    await page.getByLabel("Straße").fill("Lindenstraße");
    await page.getByLabel("Hausnummer").fill("12");
    await page.getByLabel("PLZ").fill("10115");
    await page.getByLabel("Ort").fill("Berlin");
    await page.getByLabel("Baujahr").fill("1994");
    await page.getByLabel("Kaufpreis (€)").fill("289.000");
    await page.getByLabel("Notartermin").fill("2024-03-15");
    await page.getByLabel("Übergang Besitz, Nutzen und Lasten").fill("2024-05-01");
    await page.getByRole("button", { name: "Immobilie anlegen" }).click();
    // Phase 10 §7.38: a new property opens its shares as a panel on Immobilien (D524). The old
    // page's URL stays the way in (an old link redirects to the area it names).
    await expect(page).toHaveURL(/^[^#]*\/properties#d-area-[0-9a-f-]{36}\.anteile$/);
    await expect(page.getByRole("heading", { level: 1, name: "Immobilien" })).toBeVisible();
    const id = /d-area-([0-9a-f-]{36})\./.exec(page.url())?.[1];
    propertyUrl = `/properties/${id}`;
  });

  await test.step("two units: the flat and a parking space", async () => {
    for (const unit of [
      { label: "WE 3", area: "68,40", rooms: "2,5", mea: "85/1000" },
      { label: "TG-Stellplatz 12", area: "12,50", rooms: "", mea: "" },
    ]) {
      await page.goto(`${propertyUrl}?tab=einheiten`);
      // Phase 10 §7.38: the old ?tab=einheiten opens the Einheiten panel on Immobilien.
      await page.getByRole("complementary", { name: "Einheiten" }).getByRole("link", { name: "Einheit anlegen" }).click();
      await expect(page.getByRole("heading", { name: "Einheit anlegen" })).toBeVisible();
      await page.getByLabel("Bezeichnung").fill(unit.label);
      await page.getByLabel("Fläche (m²)").fill(unit.area);
      await page.getByLabel("Zimmer (optional)").fill(unit.rooms);
      if (unit.mea) {
        // The "i" next to the label opens what the field means; the label itself stays the input's name.
        const info = page.getByRole("button", { name: "Erklärung: MEA (optional)" });
        await expect(info).toHaveAttribute("aria-expanded", "false");
        await info.click();
        await expect(info).toHaveAttribute("aria-expanded", "true");
        await expect(page.getByText("Ihr Anteil am gemeinschaftlichen Eigentum der WEG")).toBeVisible();
      }
      await page.getByLabel("MEA (optional)").fill(unit.mea);
      await page.getByRole("button", { name: "Einheit anlegen" }).click();
      // Saving goes back to the Einheiten panel: the units are rows that open their own panel.
      await expect(page.getByRole("list", { name: "Alle Einheiten" }).getByRole("link").filter({ hasText: unit.label })).toBeVisible();
    }
    await expect(page.getByRole("list", { name: "Alle Einheiten" }).getByRole("link")).toHaveCount(2);
    // A share is shown with its percentage.
    await expect(page.getByRole("list", { name: "Alle Einheiten" }).getByRole("link").filter({ hasText: "WE 3" })).toContainText(
      "85/1000 (8,5 %)",
    );
  });

  await test.step("the loan", async () => {
    // The flat's panel: „Zur Wohnung“ offers „Darlehen anlegen“ while there is no loan.
    await page.goto(propertyUrl);
    await page.getByRole("complementary", { name: "Wohnung Lindenstraße" }).getByRole("link", { name: /Darlehen anlegen/ }).click();
    await expect(page.getByRole("heading", { name: "Darlehen anlegen" })).toBeVisible();
    await page.getByLabel("Bank").fill("Sparkasse Musterstadt");
    await page.getByLabel("Darlehenssumme (€)").fill("240.000");
    await page.getByLabel("Nominalzins (% p. a.)").fill("3,65");
    await page.getByLabel("Rate (€ / Monat)").fill("1.130");
    await page.getByLabel("Auszahlung am").fill("2024-04-30");
    await page.getByLabel("Erste Rate am").fill("2024-05-30");
    await page.getByLabel("Zinsbindung bis (optional)").fill("2034-04-30");
    await page.getByRole("button", { name: "Darlehen anlegen" }).click();
    await expect(page).toHaveURL(/\/loans\/[0-9a-f-]{36}$/);
    await expect(page.getByText("Sparkasse Musterstadt").first()).toBeVisible();
  });

  let tenancyUrl = "";
  await test.step("a tenant and the tenancy of the flat, with its initial rent", async () => {
    await page.goto(`${propertyUrl}?tab=einheiten`);
    // The unit's row opens its panel on top of Einheiten, which links to the unit's page.
    await page.getByRole("list", { name: "Alle Einheiten" }).getByRole("link").filter({ hasText: "WE 3" }).click();
    await page.getByRole("complementary", { name: "WE 3" }).getByRole("link", { name: "Einheit öffnen" }).click();
    // Übersicht also shows „Mietverhältnis anlegen“ per vacant unit: wait for the unit's page.
    await expect(page).toHaveURL(/\/units\/[0-9a-f-]{36}$/);
    await page.getByRole("link", { name: "Mietverhältnis anlegen" }).click();
    await expect(page.getByRole("heading", { name: "Mietverhältnis anlegen" })).toBeVisible();

    await page.getByRole("button", { name: "Mieter anlegen" }).click();
    const dialog = page.getByRole("dialog", { name: "Mieter anlegen" });
    await dialog.getByLabel("Name").fill("Max Muster");
    await dialog.getByLabel("IBAN (optional)").fill("DE89 3704 0044 0532 0130 00");
    await dialog.getByRole("button", { name: "Mieter anlegen" }).click();
    await expect(dialog).toHaveCount(0);
    // The tenant created in the dialog is chosen as the first party at once.
    await expect(page.getByLabel("Mieter 1").getByRole("option", { name: "Max Muster", selected: true })).toBeAttached();

    await page.getByLabel("Einzug", { exact: true }).fill("2024-07-15"); // a typo, corrected below
    await page.getByLabel("Art", { exact: true }).selectOption({ label: "Barkaution / Kautionskonto" });
    await page.getByLabel("Betrag (€)").fill("2.850");
    await page.getByLabel("Kaltmiete (€ / Monat)").fill("950");
    await page.getByLabel("NK-Vorauszahlung (€ / Monat)").fill("220");
    await page.getByRole("button", { name: "Mietverhältnis anlegen" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Mietverhältnis WE 3" })).toBeVisible();
    tenancyUrl = new URL(page.url()).pathname;
    expect(tenancyUrl).toMatch(/^\/tenancies\/[0-9a-f-]{36}$/);
  });

  await test.step("upload the lease as a PDF, type it and link it to the tenancy", async () => {
    await navigateTo(page, "Dokumente");
    // §7.37: „Dokumente hochladen“ opens the upload box in a panel.
    await page.getByRole("button", { name: "Dokumente hochladen" }).click();
    await page.getByLabel("Datei hochladen").setInputFiles({
      name: "Mietvertrag-WE3.pdf",
      mimeType: "application/pdf",
      buffer: LEASE_PDF,
    });
    const uploaded = page.getByRole("status").filter({ hasText: "Hochgeladen:" });
    await expect(uploaded).toBeVisible();
    // The upload's link opens the document on top (phase 10 §7.58); typing is on its own page.
    await uploaded.getByRole("link", { name: "Mietvertrag-WE3.pdf" }).click();
    await page.getByRole("link", { name: "Ganze Seite öffnen ›" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Mietvertrag-WE3.pdf" })).toBeVisible();

    await page.getByLabel("Typ", { exact: true }).selectOption({ label: "Vertrag" });
    await page.getByLabel("Untertyp (optional)").selectOption({ label: "Mietvertrag" });
    await page.getByLabel("Titel (optional)").fill("Mietvertrag WE 3");
    await page.getByLabel("Datum des Dokuments (optional)").fill("2024-06-10");
    await page.getByRole("button", { name: "Typisierung speichern" }).click();
    await expect(page.getByRole("status").filter({ hasText: "Typisierung gespeichert." })).toBeVisible();
    await expect(page.getByRole("heading", { level: 1, name: "Mietvertrag WE 3" })).toBeVisible();

    await page.getByLabel("Verknüpfen mit").selectOption({ label: "Mietverhältnis" });
    await page.getByLabel("Mietverhältnis", { exact: true }).selectOption({ label: "WE 3: Max Muster (ab 15.07.2024)" });
    await page.getByRole("button", { name: "Verknüpfen", exact: true }).click();
    await expect(page.getByRole("listitem").filter({ hasText: "Mietverhältnis:" })).toContainText("WE 3: Max Muster");
  });

  await test.step("correct the move-in date", async () => {
    await page.goto(tenancyUrl);
    // The lease is listed among the tenancy's documents.
    await expect(page.getByRole("link", { name: "Mietvertrag WE 3" })).toBeVisible();
    // The corrections sit under the „Korrigieren (N)“ fold of the card „Ändern“ (§7.44 (c)).
    await page.getByText(/^Korrigieren \(\d+\)/).click();
    await page.getByRole("button", { name: "Einzug korrigieren" }).click();
    const dialog = page.getByRole("dialog", { name: "Einzugsdatum korrigieren" });
    await dialog.getByLabel("Richtiges Einzugsdatum").fill("2024-07-01");
    await dialog.getByRole("button", { name: "Korrektur speichern" }).click();
    await expect(dialog).toHaveCount(0);
    await expect(page.getByText("korrigiert, ursprünglich 15.07.2024")).toBeVisible();
  });

  await test.step("the property shows who rents each unit, the tenant shows their tenancy", async () => {
    // Phase 10 §7.41 (mockup 35d frames 2, 3): the flat's panel lists each unit's tenancy with
    // its cold rent; the row opens the tenancy's panel; a vacant unit reads „leer“.
    await page.goto(propertyUrl);
    const tenancies = page.getByRole("list", { name: "Mietverhältnisse" });
    const flatRow = tenancies.getByRole("link").filter({ hasText: "WE 3 · Max Muster" });
    await expect(flatRow).toContainText("seit 01.07.2024"); // the corrected move-in
    await expect(flatRow).toContainText("950,00 €");
    await expect(tenancies.getByRole("link").filter({ hasText: "TG-Stellplatz 12" })).toContainText("leer");
    await flatRow.click();
    const flat = page.getByRole("complementary", { name: "WE 3 · Max Muster" });
    await expect(flat.getByText("950,00 €", { exact: true }).first()).toBeVisible();
    await expect(flat.getByText("220,00 €", { exact: true })).toBeVisible();
    await expect(flat).toContainText("2.850,00 €");
    await expect(flat).toContainText("unbefristet");
    await expect(flat.getByRole("link", { name: "Mietverhältnis öffnen" })).toHaveAttribute("href", tenancyUrl);

    // Einheiten: each unit is a row; its panel links the tenancy.
    await page.goto(`${propertyUrl}?tab=einheiten`);
    const rows = page.getByRole("list", { name: "Alle Einheiten" }).getByRole("link");
    await expect(rows.filter({ hasText: "TG-Stellplatz 12" })).toContainText("leer");
    await rows.filter({ hasText: "WE 3" }).click();
    await expect(
      page.getByRole("complementary", { name: "WE 3" }).getByRole("link", { name: "Max Muster" }).first(),
    ).toHaveAttribute("href", tenancyUrl);

    // Mieter left the menu (phase 10 D266): Immobilien leads to it.
    await navigateTo(page, "Immobilien");
    await page.getByRole("link", { name: /^Wohnung Lindenstraße/ }).click();
    await page.getByRole("complementary", { name: "Wohnung Lindenstraße" }).getByRole("link", { name: /^Mieter\b/ }).click();
    // Wait for the list: Immobilien itself has a „Max Muster“ link (a tenancy row opening its
    // panel), which a click made before the navigation lands would hit instead.
    await expect(page.getByRole("heading", { level: 1, name: "Mieter" })).toBeVisible();
    await page.getByRole("link", { name: "Max Muster" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Max Muster" })).toBeVisible();
    // Phase 10 (mockup 25): a tenancy is a row that opens its details beside the list.
    const tenancy = page.getByRole("list", { name: "Mietverhältnisse" }).getByRole("link").filter({ hasText: "WE 3" });
    await expect(tenancy).toContainText("Wohnung Lindenstraße");
    await expect(tenancy).toContainText("Hauptmieter");
    await expect(tenancy).toContainText("01.07.2024");
    await expect(tenancy).toContainText("läuft");
    await tenancy.click();
    const tenancyPanel = page.getByRole("complementary", { name: "WE 3" });
    await expect(tenancyPanel.getByRole("link", { name: "läuft" })).toHaveAttribute("href", tenancyUrl);
  });

  await test.step("Verlauf: purchase → financing → possession → move-in (corrected) → rent", async () => {
    await page.goto(`${propertyUrl}?tab=verlauf`);
    const entries = page.getByRole("list", { name: "Verlauf" }).getByRole("listitem");
    await expect(entries).toHaveText([
      /^15\.03\.2024\s*Kaufvertrag beurkundet\s*Kaufpreis 289\.000,00 €$/,
      /^30\.04\.2024\s*Darlehen ausgezahlt · Sparkasse Musterstadt\s*240\.000,00 €$/,
      /^01\.05\.2024\s*Übergang Besitz, Nutzen und Lasten/,
      /^01\.07\.2024\s*Einzug · WE 3, Max Muster\s*korrigiert, ursprünglich 15\.07\.2024$/,
      // Luis, 5 Nov 2026: correcting the move-in also moves the first rent row, so the rent
      // starts on the corrected date and History marks it corrected (design §10.8 item 6).
      /^01\.07\.2024\s*Miete · WE 3, Max Muster\s*korrigiert, ursprünglich 15\.07\.2024\s*Korrektur: 950,00 € kalt \+ 220,00 € NK-Vorauszahlung/,
    ]);
  });
});

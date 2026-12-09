// Immobilien's flat panel and the tenant's IBAN list (phase 10 §7.41 (b), (c); mockup 35d frames 2,
// 2c, 19). Invented names, IBANs and figures only.
//
// - „Bearbeiten“ saves the changed facts as one PATCH and a changed date as its correction: the
//   panel shows the new name and the date with „korrigiert, ursprünglich …“.
// - The tenant form lists every IBAN in force with its own „Entfernen“ and adds another; removing
//   one keeps the form open.
import { apiCall, expect, test } from "./support";

const address = { street: "Musterstraße", house_number: "12", postal_code: "12345", city: "Musterstadt", country_code: "DE" };

test("Bearbeiten saves the facts and corrects a date on the record", async ({ page, signedIn }) => {
  void signedIn;
  const property = await apiCall<{ id: string }>(page, "POST", "/api/properties", {
    label: "Wohnung Edit",
    kind: "etw",
    address,
    build_year: 1994,
    notarized_on: "2024-03-15",
    purchase_date: "2024-05-01",
    purchase_price: "289000.00",
  });
  await page.goto(`/properties#d-property-${property.id}`);
  const flat = page.getByRole("complementary", { name: "Wohnung Edit" });
  await expect(flat).toContainText("Überschuss im Monat");
  await flat.getByRole("link", { name: "Bearbeiten" }).click();

  const edit = page.getByRole("complementary", { name: "Bearbeiten" });
  await edit.getByLabel("Name", { exact: true }).fill("Wohnung Neu");
  await edit.getByLabel("Wohnfläche (m²)").fill("64");
  await edit.getByLabel("Übergang (Besitz, Nutzen, Lasten)").fill("2024-05-15");
  await edit.getByRole("button", { name: "Speichern" }).click();

  const saved = page.getByRole("complementary", { name: "Wohnung Neu" });
  await expect(saved).toContainText("64,00 m²");
  await expect(saved).toContainText("15.05.2024");
  await expect(saved).toContainText("korrigiert, ursprünglich 01.05.2024");
});

test("the tenant form lists the IBANs, adds one and removes one", async ({ page, signedIn }) => {
  void signedIn;
  const tenant = await apiCall<{ id: string }>(page, "POST", "/api/tenants", {
    full_name: "Mieterin Beispiel",
    iban: "DE89 3704 0044 0532 0130 00",
  });
  await page.goto(`/tenants/${tenant.id}`);
  await page.getByRole("button", { name: "Bearbeiten" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("list", { name: "IBANs" }).getByRole("listitem")).toHaveCount(1);
  await dialog.getByLabel("Weitere IBAN hinzufügen (optional)").fill("AT61 1904 3002 3457 3201");
  await dialog.getByRole("button", { name: "Speichern" }).click();
  await expect(dialog).toBeHidden();

  await page.getByRole("button", { name: "Bearbeiten" }).click();
  const again = page.getByRole("dialog");
  const rows = again.getByRole("list", { name: "IBANs" }).getByRole("listitem");
  await expect(rows).toHaveCount(2);
  await again.getByRole("button", { name: "IBAN DE89 **** 3000 entfernen" }).click();
  await expect(rows).toHaveCount(1);
  await expect(rows.first()).toContainText("AT61 **** 3201");
  await expect(again).toBeVisible(); // removing one keeps the form open
});

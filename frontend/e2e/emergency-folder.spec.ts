// Einstellungen › Notfallordner (Build 1): open panel, edit & save emergency contacts/notes,
// persist across reload, auto-save dirty edits before PDF download and verify PDF response.
import { apiCall, expect, navigateTo, test } from "./support";

test("Notfallordner saves contacts and notes across reloads and downloads the PDF", async ({ page, signedIn }) => {
  void signedIn;
  await navigateTo(page, "Einstellungen");

  const row = page.getByRole("link", { name: /^Notfallordner/ });
  await expect(row).toContainText("Bereit");
  await row.click();

  await expect(page).toHaveURL(/\/settings#d-setting-emergency_folder$/);
  const panel = page.getByRole("complementary", { name: "Notfallordner" });
  await expect(panel.getByRole("heading", { name: "Notfallordner", level: 2 })).toBeVisible();
  await expect(panel.getByText("Ohne PINs & Seeds")).toBeVisible();

  const contacts = panel.getByLabel("Notfallkontakte (optional)");
  const notes = panel.getByLabel("Ablageorte & Hinweise (keine Passwörter, PINs oder Seeds)");

  await contacts.fill("Steuerberater Mustermann, Tel 030 123456");
  await notes.fill("Wichtige Verträge im grünen Ordner im Arbeitszimmer.");

  const saved = page.waitForResponse(
    (r) => r.url().endsWith("/api/emergency-folder/notes") && r.request().method() === "PATCH",
  );
  await panel.getByRole("button", { name: "Speichern" }).click();
  expect((await saved).status()).toBe(200);
  await expect(panel.getByText("Gespeichert")).toBeVisible();

  await page.reload();
  const reloadedPanel = page.getByRole("complementary", { name: "Notfallordner" });
  await expect(reloadedPanel.getByLabel("Notfallkontakte (optional)")).toHaveValue(
    "Steuerberater Mustermann, Tel 030 123456",
  );
  await expect(reloadedPanel.getByLabel("Ablageorte & Hinweise (keine Passwörter, PINs oder Seeds)")).toHaveValue(
    "Wichtige Verträge im grünen Ordner im Arbeitszimmer.",
  );

  // Dirty note auto-saves before PDF download, then GET /api/emergency-folder/pdf triggers download.
  await reloadedPanel
    .getByLabel("Ablageorte & Hinweise (keine Passwörter, PINs oder Seeds)")
    .fill("Grüner Ordner im Arbeitszimmer + Tresor-Schlüssel bei Anna.");

  const autoSave = page.waitForResponse(
    (r) => r.url().endsWith("/api/emergency-folder/notes") && r.request().method() === "PATCH",
  );
  const pdfResponse = page.waitForResponse(
    (r) => r.url().endsWith("/api/emergency-folder/pdf") && r.request().method() === "GET",
  );
  const downloadPromise = page.waitForEvent("download");

  await reloadedPanel.getByRole("button", { name: "PDF herunterladen" }).click();

  expect((await autoSave).status()).toBe(200);
  const pdf = await pdfResponse;
  expect(pdf.status()).toBe(200);
  expect(pdf.headers()["content-type"]).toContain("application/pdf");
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toMatch(/^Notfallordner_\d{4}-\d{2}-\d{2}\.pdf$/);

  const events = await apiCall<{ type: string; payload: { fields?: string[] } }[]>(
    page,
    "GET",
    "/api/events?entity_type=workspace",
  );
  const updatedEvents = events.filter((e) => e.type === "workspace.emergency_folder_updated");
  expect(updatedEvents.map((e) => e.payload)).toEqual([
    { fields: ["emergency_contacts", "emergency_notes"] },
    { fields: ["emergency_notes"] },
  ]);
});

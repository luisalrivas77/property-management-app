// Einstellungen › Handy-Push E2E tests:
// 1. Real backend persistence of show_amounts, quiet_hours_enabled, and category toggles across reload.
// 2. Mocked ServiceWorker/PushManager subscribe + Test senden flow.
import { expect, navigateTo, test } from "./support";

const FAKE_VAPID_PUB =
  "BP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A8";
const FAKE_SUB_ENDPOINT = "https://fcm.googleapis.com/fcm/send/e2e-device";
const FAKE_P256DH =
  "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4";
const FAKE_AUTH = "BTBZMqHH6r4Tts7J_aSIgg";

test("handy-push preferences persist across reload", async ({ page, signedIn }) => {
  void signedIn;
  await navigateTo(page, "Einstellungen");
  await page.getByRole("link", { name: /^Handy-Push/ }).click();
  await expect(page).toHaveURL(/\/settings#d-setting-push$/);
  await expect(page.getByRole("heading", { name: "Handy-Push", level: 2 })).toBeVisible();

  const showAmounts = page.getByRole("switch", { name: "Beträge anzeigen" });
  const quietHours = page.getByRole("switch", { name: "Ruhezeit 22:00–07:00 Uhr" });
  const cryptoAlerts = page.getByRole("switch", { name: "Krypto-Hinweise" });

  await expect(showAmounts).not.toBeChecked();
  await expect(quietHours).toBeChecked();
  await expect(cryptoAlerts).toBeChecked();

  const patch1 = page.waitForResponse(
    (r) => r.url().endsWith("/api/push/preferences") && r.request().method() === "PATCH"
  );
  await showAmounts.click();
  expect((await patch1).status()).toBe(200);
  await expect(showAmounts).toBeChecked();

  const patch2 = page.waitForResponse(
    (r) => r.url().endsWith("/api/push/preferences") && r.request().method() === "PATCH"
  );
  await quietHours.click();
  expect((await patch2).status()).toBe(200);
  await expect(quietHours).not.toBeChecked();

  const patch3 = page.waitForResponse(
    (r) => r.url().endsWith("/api/push/preferences") && r.request().method() === "PATCH"
  );
  await cryptoAlerts.click();
  expect((await patch3).status()).toBe(200);
  await expect(cryptoAlerts).not.toBeChecked();

  await page.reload();
  await expect(page.getByRole("switch", { name: "Beträge anzeigen" })).toBeChecked();
  await expect(page.getByRole("switch", { name: "Ruhezeit 22:00–07:00 Uhr" })).not.toBeChecked();
  await expect(page.getByRole("switch", { name: "Krypto-Hinweise" })).not.toBeChecked();
  await expect(page.getByText("Ereignisse (10 aktiv)")).toBeVisible();
});

test("handy-push subscribes via mocked PushManager and sends a test push", async ({ page, signedIn }) => {
  void signedIn;

  await page.addInitScript(
    ({ endpoint, p256dh, auth }) => {
      let currentSub: null | {
        endpoint: string;
        toJSON: () => { endpoint: string; keys: { p256dh: string; auth: string } };
        unsubscribe: () => Promise<boolean>;
      } = null;

      const registration = {
        pushManager: {
          getSubscription: async () => currentSub,
          subscribe: async () => {
            currentSub = {
              endpoint,
              toJSON: () => ({ endpoint, keys: { p256dh, auth } }),
              unsubscribe: async () => {
                currentSub = null;
                return true;
              },
            };
            return currentSub;
          },
        },
      };

      Object.defineProperty(window, "Notification", {
        configurable: true,
        value: {
          permission: "granted",
          requestPermission: async () => "granted",
        },
      });
      Object.defineProperty(window, "PushManager", {
        configurable: true,
        value: class FakePushManager {},
      });
      Object.defineProperty(navigator, "serviceWorker", {
        configurable: true,
        value: {
          register: async () => registration,
          getRegistration: async () => registration,
        },
      });
    },
    { endpoint: FAKE_SUB_ENDPOINT, p256dh: FAKE_P256DH, auth: FAKE_AUTH }
  );

  await page.route("**/api/push/config", async (route) => {
    const response = await route.fetch();
    const json = (await response.json()) as Record<string, unknown>;
    await route.fulfill({
      response,
      json: {
        ...json,
        configured: true,
        vapid_public_key: FAKE_VAPID_PUB,
      },
    });
  });

  await page.route("**/api/push/test", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ sent: 1, failed: 0, revoked: 0 }),
    });
  });

  await page.goto("/settings");
  await page.getByRole("link", { name: /^Handy-Push/ }).click();
  await expect(page.getByRole("heading", { name: "Handy-Push", level: 2 })).toBeVisible();

  const deviceToggle = page.getByRole("switch", { name: "Push auf diesem Gerät" });
  await expect(deviceToggle).not.toBeChecked();

  const registerResp = page.waitForResponse(
    (r) => r.url().endsWith("/api/push/subscriptions") && r.request().method() === "POST"
  );
  await deviceToggle.click();
  expect((await registerResp).status()).toBe(201);
  await expect(deviceToggle).toBeChecked();
  await expect(page.getByText("1 Gerät verbunden")).toBeVisible();

  const testBtn = page.getByRole("button", { name: "Test senden" });
  await expect(testBtn).toBeEnabled();
  await testBtn.click();
  await expect(page.getByTestId("push-test-note")).toContainText(
    "Test-Benachrichtigung an 1 Gerät gesendet."
  );
});

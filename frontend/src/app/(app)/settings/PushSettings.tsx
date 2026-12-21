"use client";

// Einstellungen › Handy-Push (native RFC 8291/8292 Web Push notifications).
import { useEffect, useState, useSyncExternalStore } from "react";

import { api, ok } from "@/api/client";
import type { PushCategory, PushConfigResponse, PushPreferencesPatch } from "@/api/schemas";
import { Button, Chip, PanelBody, PanelHead, Toggle } from "@/components/kit";
import { Loading } from "@/components/ui";
import type { Loaded } from "@/components/useLoad";
import { useT } from "@/i18n";
import { pushCategoryCopy, pushSettingsMessages } from "@/i18n/pushSettings";
import { ErrorNotice } from "@/lib/ErrorNotice";

import { Panel } from "./parts";

export const PUSH_CATEGORY_ORDER: readonly PushCategory[] = [
  "bank_sync_and_statements",
  "salary_and_rent",
  "inbox_items",
  "invest_budget_ready",
  "budget_crossed",
  "goal_plan_moved",
  "crypto_alerts",
  "deductible_found",
  "deadlines",
  "flat_rate_shortfall",
  "mortgage_rate_move",
];

function urlBase64ToUint8Array(base64Url: string): Uint8Array<ArrayBuffer> {
  const padding = "=".repeat((4 - (base64Url.length % 4)) % 4);
  const base64 = (base64Url + padding).replaceAll("-", "+").replaceAll("_", "/");
  const raw = window.atob(base64);
  const buffer = new ArrayBuffer(raw.length);
  const out = new Uint8Array(buffer);
  for (let i = 0; i < raw.length; i += 1) {
    out[i] = raw.charCodeAt(i);
  }
  return out;
}

function detectDeviceLabel(): string {
  const ua = typeof navigator === "undefined" ? "" : navigator.userAgent;
  if (/iPhone/i.test(ua)) return "iPhone";
  if (/iPad/i.test(ua)) return "iPad";
  if (/Android/i.test(ua)) return "Android";
  if (/Mac/i.test(ua)) return "Mac";
  if (/Windows/i.test(ua)) return "Windows";
  return "Browser";
}

function isIosNonStandalone(): boolean {
  if (typeof window === "undefined" || typeof navigator === "undefined") return false;
  const ios = /iPhone|iPad|iPod/i.test(navigator.userAgent);
  const standalone =
    window.matchMedia?.("(display-mode: standalone)").matches ||
    (navigator as Navigator & { standalone?: boolean }).standalone === true;
  return ios && !standalone;
}

function pushSupported(): boolean {
  return (
    typeof window !== "undefined" &&
    "serviceWorker" in navigator &&
    "PushManager" in window &&
    "Notification" in window
  );
}

async function hashEndpoint(endpoint: string): Promise<string> {
  const encoded = new TextEncoder().encode(endpoint);
  const digest = await crypto.subtle.digest("SHA-256", encoded);
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
}

function noopSubscribe() {
  return () => {};
}

function readNotificationPermission(): NotificationPermission {
  return pushSupported() ? Notification.permission : "default";
}

export function activePushCategoryCount(config: PushConfigResponse): number {
  return PUSH_CATEGORY_ORDER.filter((cat) => config.preferences.enabled_categories[cat] !== false).length;
}

export function PushSettings({
  config,
  onChanged,
}: {
  config: Loaded<PushConfigResponse>;
  onChanged: (next: PushConfigResponse) => void;
}) {
  const t = useT(pushSettingsMessages);
  const [busy, setBusy] = useState(false);
  const [testBusy, setTestBusy] = useState(false);
  const [testNote, setTestNote] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [devicesOpen, setDevicesOpen] = useState(false);
  const [browserEndpointHash, setBrowserEndpointHash] = useState<string | null>(null);
  const supported = useSyncExternalStore(noopSubscribe, pushSupported, () => true);
  const iosNeedsHomeScreen = useSyncExternalStore(noopSubscribe, isIosNonStandalone, () => false);
  const initialPermission = useSyncExternalStore(noopSubscribe, readNotificationPermission, () => "default");
  const [permissionOverride, setPermissionOverride] = useState<NotificationPermission | null>(null);
  const permission = permissionOverride ?? initialPermission;

  useEffect(() => {
    if (!supported) return;
    let cancelled = false;
    void navigator.serviceWorker
      .getRegistration("/sw.js")
      .then((reg) => reg?.pushManager.getSubscription())
      .then(async (sub) => {
        if (!sub?.endpoint) return null;
        return hashEndpoint(sub.endpoint);
      })
      .then((digest) => {
        if (!cancelled) setBrowserEndpointHash(digest);
      })
      .catch(() => {
        if (!cancelled) setBrowserEndpointHash(null);
      });
    return () => {
      cancelled = true;
    };
  }, [supported]);

  async function patchPrefs(current: PushConfigResponse, patch: PushPreferencesPatch) {
    setBusy(true);
    setError(null);
    try {
      const preferences = await ok(api.PATCH("/api/push/preferences", { body: patch }));
      onChanged({ ...current, preferences });
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  async function toggleThisDevice(current: PushConfigResponse, enable: boolean) {
    if (!pushSupported()) return;
    setBusy(true);
    setError(null);
    setTestNote(null);
    try {
      if (enable) {
        if (!current.configured || !current.vapid_public_key) return;
        const perm = await Notification.requestPermission();
        setPermissionOverride(perm);
        if (perm !== "granted") return;

        const registration = await navigator.serviceWorker.register("/sw.js", {
          scope: "/",
          updateViaCache: "none",
        });
        const existing = await registration.pushManager.getSubscription();
        const subscription =
          existing ??
          (await registration.pushManager.subscribe({
            userVisibleOnly: true,
            applicationServerKey: urlBase64ToUint8Array(current.vapid_public_key),
          }));
        const serialized = subscription.toJSON();
        const p256dh = serialized.keys?.p256dh ?? "";
        const auth = serialized.keys?.auth ?? "";
        const created = await ok(
          api.POST("/api/push/subscriptions", {
            body: {
              endpoint: subscription.endpoint,
              p256dh,
              auth,
              device_label: detectDeviceLabel(),
            },
          })
        );
        setBrowserEndpointHash(created.endpoint_hash);
        const subs = current.subscriptions ?? [];
        const existingIds = new Set(subs.map((s) => s.id));
        const subscriptions = existingIds.has(created.id)
          ? subs.map((s) => (s.id === created.id ? created : s))
          : [created, ...subs];
        onChanged({ ...current, subscriptions });
      } else {
        const subs = current.subscriptions ?? [];
        const matched = browserEndpointHash
          ? subs.find((s) => s.endpoint_hash === browserEndpointHash)
          : undefined;
        const registration = await navigator.serviceWorker.getRegistration("/sw.js");
        const subscription = await registration?.pushManager.getSubscription();
        if (subscription) {
          await subscription.unsubscribe();
        }
        setBrowserEndpointHash(null);
        if (matched) {
          await ok(
            api.DELETE("/api/push/subscriptions/{subscription_id}", {
              params: { path: { subscription_id: matched.id } },
            })
          );
          onChanged({
            ...current,
            subscriptions: subs.filter((s) => s.id !== matched.id),
          });
        }
      }
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  async function removeDevice(current: PushConfigResponse, id: string) {
    setBusy(true);
    setError(null);
    try {
      const subs = current.subscriptions ?? [];
      const matched = browserEndpointHash
        ? subs.find((s) => s.endpoint_hash === browserEndpointHash)
        : undefined;
      await ok(
        api.DELETE("/api/push/subscriptions/{subscription_id}", {
          params: { path: { subscription_id: id } },
        })
      );
      if (matched?.id === id) {
        if (pushSupported()) {
          const registration = await navigator.serviceWorker.getRegistration("/sw.js");
          const subscription = await registration?.pushManager.getSubscription();
          if (subscription) {
            await subscription.unsubscribe();
          }
        }
        setBrowserEndpointHash(null);
      }
      onChanged({
        ...current,
        subscriptions: subs.filter((s) => s.id !== id),
      });
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  async function sendTest() {
    setTestBusy(true);
    setError(null);
    setTestNote(null);
    try {
      const result = await ok(api.POST("/api/push/test"));
      if (result.sent > 0) {
        setTestNote(t.testSent(result.sent));
      } else if (result.failed === 0 && result.revoked === 0) {
        setTestNote(t.testNoDevice);
      } else {
        setTestNote(t.testFailed(result.failed, result.revoked));
      }
      if (result.revoked > 0) {
        config.reload();
      }
    } catch (caught) {
      setError(caught);
    } finally {
      setTestBusy(false);
    }
  }

  return (
    <Loading state={config}>
      {(current) => {
        const subs = current.subscriptions ?? [];
        const deviceCount = subs.length;
        const activeCount = activePushCategoryCount(current);
        const matchedSub = browserEndpointHash
          ? subs.find((s) => s.endpoint_hash === browserEndpointHash)
          : undefined;
        const deviceOn = Boolean(matchedSub);

        return (
          <>
            <PanelHead
              eyebrow={t.eyebrow}
              tone="ckl"
              number={deviceCount > 0 ? t.statusOn : t.statusOff}
              chips={
                current.configured ? (
                  <Chip tone={deviceCount > 0 ? "accent" : undefined}>{t.devicesChip(deviceCount)}</Chip>
                ) : (
                  <Chip tone="warn">{t.serverUnconfiguredChip}</Chip>
                )
              }
            />
            <PanelBody>
              {!current.configured ? (
                <Panel tone="warn" letter="!" title={t.serverUnconfiguredChip}>
                  <p className="st-text">{t.serverUnconfiguredText}</p>
                </Panel>
              ) : null}

              <Panel tone="ckl" letter="B" title={t.deviceCardTitle}>
                <div className="st-switch-row">
                  <div>
                    <strong>{t.deviceToggleLabel}</strong>
                    <p className="st-plain">{t.deviceToggleHint}</p>
                  </div>
                  <Toggle
                    on={deviceOn}
                    label={t.deviceToggleLabel}
                    tone="ckl"
                    disabled={busy || !supported || !current.configured}
                    onChange={(value) => void toggleThisDevice(current, value)}
                  />
                </div>
                {iosNeedsHomeScreen ? <p className="st-plain">{t.iosHint}</p> : null}
                {!supported ? <p className="st-plain">{t.unsupportedHint}</p> : null}
                {supported && permission === "denied" ? <p className="st-plain">{t.deniedHint}</p> : null}
                <div className="st-full">
                  <Button
                    disabled={testBusy || busy || !current.configured || deviceCount === 0}
                    onClick={() => void sendTest()}
                  >
                    {testBusy ? t.sendingTest : t.sendTest}
                  </Button>
                  {deviceCount > 0 ? (
                    <Button secondary onClick={() => setDevicesOpen((open) => !open)}>
                      {t.devicesFold(deviceCount)}
                    </Button>
                  ) : null}
                </div>
                {testNote ? (
                  <p className="st-text" data-testid="push-test-note">
                    {testNote}
                  </p>
                ) : null}
                {devicesOpen && deviceCount > 0 ? (
                  <div className="st-items">
                    {subs.map((sub) => (
                      <div key={sub.id} className="st-item">
                        <p className="st-item-title">{sub.device_label || t.unnamedDevice}</p>
                        <p className="st-item-meta">{sub.endpoint_host}</p>
                        <div className="k-btns">
                          <Button secondary disabled={busy} onClick={() => void removeDevice(current, sub.id)}>
                            {t.removeDevice}
                          </Button>
                        </div>
                      </div>
                    ))}
                  </div>
                ) : null}
              </Panel>

              <Panel tone="ckl" letter="S" title={t.lockscreenCardTitle}>
                <div className="st-items">
                  <div className="st-item">
                    <div className="st-switch-row">
                      <div>
                        <strong>{t.showAmountsLabel}</strong>
                        <p className="st-plain">{t.showAmountsHint}</p>
                      </div>
                      <Toggle
                        on={current.preferences.show_amounts}
                        label={t.showAmountsLabel}
                        tone="ckl"
                        disabled={busy}
                        onChange={(value) => void patchPrefs(current, { show_amounts: value })}
                      />
                    </div>
                  </div>
                  <div className="st-item">
                    <div className="st-switch-row">
                      <div>
                        <strong>{t.quietHoursLabel}</strong>
                        <p className="st-plain">{t.quietHoursHint}</p>
                      </div>
                      <Toggle
                        on={current.preferences.quiet_hours_enabled}
                        label={t.quietHoursLabel}
                        tone="ckl"
                        disabled={busy}
                        onChange={(value) =>
                          void patchPrefs(current, { quiet_hours_enabled: value })
                        }
                      />
                    </div>
                  </div>
                </div>
              </Panel>

              <Panel tone="ckl" letter="E" title={t.eventsCardTitle(activeCount)}>
                <div className="st-items">
                  {PUSH_CATEGORY_ORDER.map((category) => {
                    const copy = pushCategoryCopy(t, category);
                    const enabled = current.preferences.enabled_categories[category] !== false;
                    return (
                      <div key={category} className="st-item">
                        <div className="st-switch-row">
                          <div>
                            <strong>{copy.label}</strong>
                            <p className="st-plain">{copy.hint}</p>
                          </div>
                          <Toggle
                            on={enabled}
                            label={copy.label}
                            tone="ckl"
                            disabled={busy}
                            onChange={(value) =>
                              void patchPrefs(current, {
                                enabled_categories: { [category]: value },
                              })
                            }
                          />
                        </div>
                      </div>
                    );
                  })}
                </div>
              </Panel>

              <ErrorNotice error={error} />
            </PanelBody>
          </>
        );
      }}
    </Loading>
  );
}

// Strings for Einstellungen › Handy-Push (DE + EN).
import type { PushCategory } from "@/api/schemas";
import { defineMessages } from "./core";

export const pushSettingsMessages = defineMessages({
  de: {
    rowTitle: "Handy-Push",
    rowHint: "Ereignisse & Konten direkt aufs Handy",
    rowStateOff: "aus",
    rowState: (devices: number, activeEvents: number): string =>
      `${devices} ${devices === 1 ? "Gerät" : "Geräte"} · ${activeEvents}`,
    eyebrow: "Benachrichtigungen",
    statusOn: "Aktiv",
    statusOff: "Aus",
    devicesChip: (count: number): string => `${count} ${count === 1 ? "Gerät" : "Geräte"} verbunden`,
    serverUnconfiguredChip: "Server nicht eingerichtet",
    serverUnconfiguredText:
      "Auf diesem Server fehlen die VAPID-Schlüssel (HAUSBUCH_VAPID_PUBLIC_KEY und HAUSBUCH_VAPID_PRIVATE_KEY). Einstellungen werden trotzdem gespeichert.",
    deviceCardTitle: "Dieses Gerät",
    deviceToggleLabel: "Push auf diesem Gerät",
    deviceToggleHint: "Sendet Benachrichtigungen direkt an diesen Browser.",
    unsupportedHint: "Dieser Browser unterstützt keine Web-Push-Benachrichtigungen.",
    iosHint: "Auf dem iPhone: Safari → Teilen → Zum Home-Bildschirm, dann hier aktivieren.",
    deniedHint:
      "Benachrichtigungen sind im Browser blockiert. Bitte in den Website-Einstellungen erlauben.",
    sendTest: "Test senden",
    sendingTest: "Sende …",
    testSent: (count: number): string =>
      count === 1
        ? "Test-Benachrichtigung an 1 Gerät gesendet."
        : `Test-Benachrichtigung an ${count} Geräte gesendet.`,
    testNoDevice: "Kein aktives Gerät registriert.",
    testFailed: (failed: number, revoked: number): string =>
      revoked > 0
        ? `Nicht zugestellt (${failed} fehlgeschlagen, ${revoked} entfernt).`
        : `Test konnte nicht zugestellt werden (${failed} fehlgeschlagen).`,
    devicesFold: (count: number): string => `Geräte (${count})`,
    removeDevice: "Entfernen",
    unnamedDevice: "Gerät",
    lockscreenCardTitle: "Sperrbildschirm & Ruhezeit",
    showAmountsLabel: "Beträge anzeigen",
    showAmountsHint: "Aus: keine Euro-Beträge auf dem Sperrbildschirm.",
    quietHoursLabel: "Ruhezeit 22:00–07:00 Uhr",
    quietHoursHint: "Meldungen nachts werden bis 07:00 Uhr zurückgehalten.",
    eventsCardTitle: (activeCount: number): string => `Ereignisse (${activeCount} aktiv)`,
    cat_bank_sync_and_statements_label: "Konten & Auszüge",
    cat_bank_sync_and_statements_hint: "Veraltete Bankverbindungen und fehlende Kontoauszüge",
    cat_salary_and_rent_label: "Gehalt & Miete",
    cat_salary_and_rent_hint: "Neue Eingänge sowie offene erwartete Mietzahlungen",
    cat_inbox_items_label: "Zu prüfen",
    cat_inbox_items_hint: "Tägliche Übersicht neuer offener Einträge",
    cat_invest_budget_ready_label: "Anlage-Budget bereit",
    cat_invest_budget_ready_hint: "Sobald das monatliche Anlage-Budget freigegeben ist",
    cat_budget_crossed_label: "Wünsche-Budget überschritten",
    cat_budget_crossed_hint: "Wenn laufende Wünsche-Ausgaben über dem Budget liegen",
    cat_goal_plan_moved_label: "Zielplan verschoben",
    cat_goal_plan_moved_hint: "Wenn sich die Grundlagen des übernommenen Plans ändern",
    cat_crypto_alerts_label: "Krypto-Hinweise",
    cat_crypto_alerts_hint: "Steuerfrei verkaufbare Coins und >10 % unter Ø Kaufpreis",
    cat_deductible_found_label: "Absetzbares gefunden",
    cat_deductible_found_hint: "Neue offene Steuer-Hinweise für das laufende Jahr",
    cat_deadlines_label: "Fristen & Erinnerungen",
    cat_deadlines_hint: "Morgendliche Zusammenfassung anstehender Termine",
    cat_flat_rate_shortfall_label: "Pauschale zu niedrig",
    cat_flat_rate_shortfall_hint: "Wenn Nebenkosten-Pauschalen unter den Kosten liegen",
    cat_mortgage_rate_move_label: "Bauzinsen bewegt",
    cat_mortgage_rate_move_hint: "Deutliche Bewegung beim 5–10-Jahres-Bauzins (Bundesbank)",
  },
  en: {
    rowTitle: "Phone push",
    rowHint: "Events & accounts directly to your phone",
    rowStateOff: "off",
    rowState: (devices: number, activeEvents: number): string =>
      `${devices} ${devices === 1 ? "device" : "devices"} · ${activeEvents}`,
    eyebrow: "Notifications",
    statusOn: "Active",
    statusOff: "Off",
    devicesChip: (count: number): string => `${count} ${count === 1 ? "device" : "devices"} connected`,
    serverUnconfiguredChip: "Server not configured",
    serverUnconfiguredText:
      "VAPID keys (HAUSBUCH_VAPID_PUBLIC_KEY and HAUSBUCH_VAPID_PRIVATE_KEY) are missing on this server. Preferences are still saved.",
    deviceCardTitle: "This device",
    deviceToggleLabel: "Push on this device",
    deviceToggleHint: "Delivers notifications directly to this browser.",
    unsupportedHint: "This browser does not support Web Push notifications.",
    iosHint: "On iPhone: Safari → Share → Add to Home Screen, then enable here.",
    deniedHint: "Notifications are blocked by the browser. Please allow them in site settings.",
    sendTest: "Send test",
    sendingTest: "Sending …",
    testSent: (count: number): string =>
      count === 1
        ? "Test notification sent to 1 device."
        : `Test notification sent to ${count} devices.`,
    testNoDevice: "No active device registered.",
    testFailed: (failed: number, revoked: number): string =>
      revoked > 0
        ? `Delivery failed (${failed} failed, ${revoked} removed).`
        : `Could not deliver test (${failed} failed).`,
    devicesFold: (count: number): string => `Devices (${count})`,
    removeDevice: "Remove",
    unnamedDevice: "Device",
    lockscreenCardTitle: "Lock screen & quiet hours",
    showAmountsLabel: "Show amounts",
    showAmountsHint: "Off: no euro amounts on the lock screen.",
    quietHoursLabel: "Quiet hours 22:00–07:00",
    quietHoursHint: "Night-time alerts are held until 07:00 Berlin time.",
    eventsCardTitle: (activeCount: number): string => `Events (${activeCount} active)`,
    cat_bank_sync_and_statements_label: "Accounts & statements",
    cat_bank_sync_and_statements_hint: "Stale bank connections and missing statements",
    cat_salary_and_rent_label: "Salary & rent",
    cat_salary_and_rent_hint: "New incoming payments and overdue expected rent",
    cat_inbox_items_label: "Review queue",
    cat_inbox_items_hint: "Daily digest of open review items",
    cat_invest_budget_ready_label: "Invest budget ready",
    cat_invest_budget_ready_hint: "When this month's investable budget unlocks",
    cat_budget_crossed_label: "Wants budget crossed",
    cat_budget_crossed_hint: "When current wants spending exceeds the budget",
    cat_goal_plan_moved_label: "Goal plan moved",
    cat_goal_plan_moved_hint: "When inputs behind the adopted goal plan shift",
    cat_crypto_alerts_label: "Crypto alerts",
    cat_crypto_alerts_hint: "Tax-free sell-ready coins and >10% below average cost",
    cat_deductible_found_label: "Deductible found",
    cat_deductible_found_hint: "New open tax deduction hints for this year",
    cat_deadlines_label: "Deadlines & reminders",
    cat_deadlines_hint: "Morning summary of upcoming deadlines",
    cat_flat_rate_shortfall_label: "Flat-rate shortfall",
    cat_flat_rate_shortfall_hint: "When flat-rate utility advances fall short of costs",
    cat_mortgage_rate_move_label: "Mortgage rate move",
    cat_mortgage_rate_move_hint: "Notable move in 5–10 year rates (Bundesbank)",
  },
});

export function pushCategoryCopy(
  t: (typeof pushSettingsMessages)["de"],
  category: PushCategory
): { label: string; hint: string } {
  return {
    label: t[`cat_${category}_label`],
    hint: t[`cat_${category}_hint`],
  };
}

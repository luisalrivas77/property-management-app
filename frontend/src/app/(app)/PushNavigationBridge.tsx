"use client";

// Bridges Service Worker `notificationclick` navigation messages (`hausbuch:navigate`) into
// Next.js client navigation (essential on iOS Safari PWAs where WindowClient.navigate() rejects)
// and quietly triggers an update check on an already-registered `/sw.js` Service Worker.
import { useRouter } from "next/navigation";
import { useEffect } from "react";

function safeRelativePath(raw: unknown): string | null {
  if (typeof raw !== "string" || !raw.startsWith("/") || raw.startsWith("//")) return null;
  if (/[\x00-\x20\x7f\\]/.test(raw)) return null;
  try {
    const parsed = new URL(raw, window.location.origin);
    if (parsed.origin !== window.location.origin) return null;
    return `${parsed.pathname}${parsed.search}${parsed.hash}`;
  } catch {
    return null;
  }
}

export function PushNavigationBridge() {
  const router = useRouter();

  useEffect(() => {
    if (typeof window === "undefined" || !("serviceWorker" in navigator)) return;
    const sw = navigator.serviceWorker;

    function onMessage(event: MessageEvent) {
      const data = event.data as { type?: unknown; url?: unknown } | null;
      if (!data || data.type !== "hausbuch:navigate") return;
      const target = safeRelativePath(data.url);
      if (target) {
        router.push(target);
      }
    }

    if (typeof sw.addEventListener === "function") {
      sw.addEventListener("message", onMessage);
    }
    if (typeof sw.getRegistration === "function") {
      void sw
        .getRegistration("/")
        .then((reg) => (typeof reg?.update === "function" ? reg.update() : undefined))
        .catch(() => {});
    }

    return () => {
      if (typeof sw.removeEventListener === "function") {
        sw.removeEventListener("message", onMessage);
      }
    };
  }, [router]);

  return null;
}

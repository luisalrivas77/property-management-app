// Minimal Service Worker serving Web Push events and safe notification clicks.
export const dynamic = "force-static";

const SERVICE_WORKER_SOURCE = `function safeRelativeUrl(raw) {
  if (typeof raw !== "string" || !raw.startsWith("/") || raw.startsWith("//")) {
    return "/";
  }
  if (/[\\x00-\\x20\\x7f\\\\]/.test(raw)) {
    return "/";
  }
  try {
    const parsed = new URL(raw, self.location.origin);
    if (parsed.origin !== self.location.origin) {
      return "/";
    }
    return parsed.pathname + parsed.search + parsed.hash;
  } catch {
    return "/";
  }
}

self.addEventListener("install", () => {
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(self.clients.claim());
});

self.addEventListener("push", (event) => {
  let payload = {};
  if (event.data) {
    try {
      payload = event.data.json();
    } catch {
      payload = { body: event.data.text() };
    }
  }
  const title = typeof payload.title === "string" && payload.title ? payload.title : "Hausbuch";
  const body = typeof payload.body === "string" ? payload.body : "";
  const url = safeRelativeUrl(payload.url);
  const tag = typeof payload.tag === "string" && payload.tag ? payload.tag : "hausbuch-push";

  event.waitUntil(
    self.registration.showNotification(title, {
      body,
      icon: "/icons/192",
      badge: "/icons/192",
      tag,
      data: { url },
    })
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const rawUrl = event.notification && event.notification.data ? event.notification.data.url : "/";
  const safePath = safeRelativeUrl(rawUrl);
  const targetUrl = new URL(safePath, self.location.origin).href;

  event.waitUntil(
    (async () => {
      try {
        const windowClients = await self.clients.matchAll({
          type: "window",
          includeUncontrolled: true,
        });
        let matched = null;
        for (const client of windowClients) {
          try {
            if (new URL(client.url).origin === self.location.origin) {
              matched = client;
              if (client.focused) break;
            }
          } catch {
            // Ignore malformed client URLs.
          }
        }
        if (matched) {
          try {
            // Focus FIRST while the notification-click user activation is fresh.
            if (typeof matched.focus === "function") {
              await matched.focus();
            }
            const needsNav = new URL(matched.url).href !== targetUrl;
            if (needsNav) {
              let navigated = false;
              try {
                if (typeof matched.navigate === "function") {
                  const navigatedClient = await matched.navigate(targetUrl);
                  navigated = Boolean(navigatedClient);
                }
              } catch {
                navigated = false;
              }
              if (!navigated && typeof matched.postMessage === "function") {
                matched.postMessage({ type: "hausbuch:navigate", url: safePath });
              }
            }
            return;
          } catch {
            // focus() rejected (e.g. frozen tab) — fall through to openWindow.
          }
        }
      } catch {
        // matchAll() failed — fall through to openWindow.
      }
      if (typeof self.clients.openWindow === "function") {
        await self.clients.openWindow(targetUrl);
      }
    })()
  );
});
`;

export function GET() {
  return new Response(SERVICE_WORKER_SOURCE, {
    headers: {
      "Content-Type": "application/javascript; charset=utf-8",
      "Cache-Control": "no-cache",
      "Service-Worker-Allowed": "/",
    },
  });
}

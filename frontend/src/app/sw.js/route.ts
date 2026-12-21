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
    clients.matchAll({ type: "window", includeUncontrolled: true }).then((windowClients) => {
      for (const client of windowClients) {
        let sameOrigin = false;
        try {
          sameOrigin = new URL(client.url).origin === self.location.origin;
        } catch {
          sameOrigin = false;
        }
        if (sameOrigin && "focus" in client) {
          if ("navigate" in client) {
            return client.navigate(targetUrl).then((navigated) => (navigated || client).focus());
          }
          return client.focus();
        }
      }
      if (clients.openWindow) {
        return clients.openWindow(targetUrl);
      }
      return undefined;
    })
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

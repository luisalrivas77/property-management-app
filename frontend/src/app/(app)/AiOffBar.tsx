"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState, type MouseEvent } from "react";

import { api, ok } from "@/api/client";
import { AI_SETTINGS_ANCHOR } from "@/components/labels";
import { useT } from "@/i18n";
import { shell } from "@/i18n/shell";

import { aiOffReason, type AiHealthFacts, type AiOffReason } from "./aiOff";

// Phase 10 §7.59 4 (D668): one line at the top of every page while the AI keeps failing
// („KI ist aus: Guthaben oder Grenze erreicht“), with „Einstellungen ›“ to the AI settings. The
// health is asked once per page (on load and on each navigation), after the page has painted,
// never on a timer: GET /api/ai/health reads one row. Nothing shows until it answered, and a
// failed read shows nothing (the page itself says when the server is gone).
export function AiOffBar() {
  const t = useT(shell);
  const pathname = usePathname();
  const [health, setHealth] = useState<AiHealthFacts | null>(null);

  useEffect(() => {
    let cancelled = false;
    ok(api.GET("/api/ai/health")).then(
      (answer) => {
        if (!cancelled) setHealth(answer);
      },
      () => {
        if (!cancelled) setHealth(null);
      },
    );
    return () => {
      cancelled = true;
    };
  }, [pathname]);

  // On Einstellungen itself the router's same-page push fires no hashchange, which is what opens
  // the AI group's panel there: set the hash the browser's way instead.
  function onSettings(event: MouseEvent<HTMLAnchorElement>) {
    if (pathname !== "/settings") return;
    event.preventDefault();
    window.location.hash = AI_SETTINGS_ANCHOR;
  }

  const reason = aiOffReason(health);
  if (reason === null) return null;
  const reasons: Record<AiOffReason, string> = {
    limit: t.aiOffLimit,
    auth: t.aiOffAuth,
    unreachable: t.aiOffUnreachable,
    error: t.aiOffError,
  };
  return (
    <p className="ai-off-bar" role="status" data-testid="ai-off-bar">
      <span className="ai-off-text">{t.aiOff(reasons[reason])}</span>
      <Link href={`/settings#${AI_SETTINGS_ANCHOR}`} className="ai-off-link" onClick={onSettings}>
        {t.aiOffSettings}
      </Link>
    </p>
  );
}

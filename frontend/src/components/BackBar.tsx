"use client";

// „‹ Zurück zu <Ort>“ under the header (phase 10 §7.58, D664; lib/backTrail.ts): one listener on
// the document notices every jump to another page or tab and keeps the place it left from; the
// bar shows on the new place and brings the old one back, with its open panels and its scroll.
// Mounted once in the app layout, so it lives across navigations.
import "./backBar.css";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect } from "react";

import { useT } from "@/i18n";
import { shell } from "@/i18n/shell";
import { clearTrail, finishReturn, jumpOf, markJump, originAt, rememberOrigin, returnTo, settleTrail, useBackOrigin } from "@/lib/backTrail";
import { Icon } from "@/lib/icons";

/** The click listener: in the capture phase, before Next's Link navigates. */
function useJumpListener(go: (url: string) => void): void {
  useEffect(() => {
    function onClick(event: MouseEvent) {
      if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      const anchor = event.target instanceof Element ? event.target.closest("a[href]") : null;
      if (!(anchor instanceof HTMLAnchorElement)) return;
      // The menu and the brand start fresh; a page's tabs, filters and breadcrumbs (a <nav>)
      // move within the place the bar already leads back from; marked places stay as they are.
      if (anchor.closest(".appbar")) {
        clearTrail();
        return;
      }
      if (anchor.closest("nav, [data-back='none']")) return;
      const target = jumpOf(anchor);
      if (!target) return;
      // A link to where the bar would go („Abbrechen“ on a form) is the bar itself.
      const back = originAt(target);
      if (back) {
        event.preventDefault();
        event.stopPropagation();
        returnTo(back, go);
        return;
      }
      rememberOrigin(anchor);
      markJump(event);
    }
    document.addEventListener("click", onClick, true);
    return () => document.removeEventListener("click", onClick, true);
  }, [go]);
}

function Bar() {
  const t = useT(shell);
  const router = useRouter();
  const pathname = usePathname();
  const search = useSearchParams().toString();
  const url = search ? `${pathname}?${search}` : pathname;
  const origin = useBackOrigin(url);
  const go = useCallback((url: string) => router.push(url, { scroll: false }), [router]);
  useJumpListener(go);

  // Every shown URL: a place reached again leaves the trail; a return opens its panels again.
  useEffect(() => {
    settleTrail(url);
    finishReturn(url);
  }, [url]);

  if (!origin) return null;
  return (
    <button type="button" className="back-bar" onClick={() => returnTo(origin, go)}>
      <Icon name="chevronLeft" size={18} />
      <span>{origin.label ? t.backTo(origin.label) : t.panelBack}</span>
    </button>
  );
}

export function BackBar() {
  // useSearchParams needs a Suspense boundary in a layout.
  return (
    <Suspense fallback={null}>
      <Bar />
    </Suspense>
  );
}

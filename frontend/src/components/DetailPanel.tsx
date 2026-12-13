"use client";

// The detail panel (phase 10 D267): a tapped row or card opens its details beside the list
// without leaving the page. From 1100 px the panel is a column on the right of the list; below
// that it slides in from the right over the dimmed page (a modal <dialog>). Its state is the URL
// hash `#d-<kind>-<id>` (lib/detailHash.ts), so the browser's back button closes it, a reload
// or a shared link opens it again, and „Zurück“, ✕, Escape and a swipe to the right close it.
// Focus moves to the panel's title when it opens and back to the row when it closes.
//
// Usage on a screen (one kind per list):
//
//   const detail = useDetail("tenancy");                    // hash #d-tenancy-<id>
//   const selected = rows.find((row) => row.id === detail.id);
//   <DetailLayout
//     panel={selected ? (
//       <DetailPanel title={selected.label} backLabel={t.title} onClose={detail.close}>
//         … the details, and a link to the full page …
//       </DetailPanel>
//     ) : null}
//   >
//     {rows.map((row) => <a key={row.id} {...detail.linkProps(row.id)} className="…">{row.label}</a>)}
//   </DetailLayout>
//
// A row is a real link (`href="#d-tenancy-<id>"`), so it opens in a new tab too; linkProps adds
// the click handler that opens the panel without a scroll jump and marks the open row
// (aria-current). Render the panel only when its record has loaded; the layout keeps the list
// full width until then.
//
// A panel opened from inside an open panel stacks on it (phase 10 §7.14, 30 Nov 2026): its links
// come from `useChildLink(detail)` called inside the parent panel's body, so its „‹ …“ names the
// parent panel's title and returns to it, as the browser's back button does; ✕, Escape, a tap
// beside the sheet and a swipe close the whole stack (lib/detailHash.ts).
import { useRouter } from "next/navigation";
import {
  createContext,
  type MouseEvent,
  type ReactNode,
  type TouchEvent,
  useEffect,
  useId,
  useContext,
  useLayoutEffect,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";

import { useT } from "@/i18n";
import { shell } from "@/i18n/shell";
import { returnTo, useBackOrigin } from "@/lib/backTrail";
import {
  backDetail,
  closeDetail,
  detailHref,
  detailIdOf,
  openChildDetail,
  openDetail,
  useDetailDepth,
  useDetailHash,
} from "@/lib/detailHash";
import { Icon } from "@/lib/icons";

import "./detailPanel.css";

/** Where the panel becomes a column beside the list (D267). */
const WIDE = "(min-width: 1100px)";

function subscribeWide(listener: () => void): () => void {
  const query = window.matchMedia(WIDE);
  query.addEventListener("change", listener);
  return () => query.removeEventListener("change", listener);
}

function useWide(): boolean {
  return useSyncExternalStore(
    subscribeWide,
    () => window.matchMedia(WIDE).matches,
    () => true,
  );
}

export interface DetailLinkProps {
  href: string;
  onClick: (event: MouseEvent<HTMLAnchorElement>) => void;
  "aria-current": "true" | undefined;
}

export interface Detail {
  /** The id of the open record of this kind, or null. */
  id: string | null;
  open(id: string): void;
  /** Close the whole stack of panels. */
  close(): void;
  /** Back to the parent panel when this one was opened from a panel; otherwise close. */
  back(): void;
  href(id: string): string;
  /** Props for the row's <a>: the hash link, the click that opens the panel, aria-current. */
  linkProps(id: string): DetailLinkProps;
  /** The same for a row inside an open panel: the panel opens on top of that one. Call it
   * through useChildLink, which knows the open panel's title. */
  childLinkProps(id: string, parentTitle: string | null): DetailLinkProps;
}

function linkPropsOf(kind: string, next: string, current: string | null, open: () => void): DetailLinkProps {
  return {
    href: detailHref(kind, next),
    onClick: (event) => {
      // A new tab or window (Ctrl, ⌘, Shift, middle click) keeps the browser's own handling.
      if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      open();
    },
    "aria-current": current === next ? "true" : undefined,
  };
}

/** The panel's state for one kind of record; `kind` is lower-case letters and digits. */
export function useDetail(kind: string): Detail {
  const id = detailIdOf(useDetailHash(), kind);
  return {
    id,
    open: (next) => openDetail(kind, next),
    close: closeDetail,
    back: backDetail,
    href: (next) => detailHref(kind, next),
    linkProps: (next) => linkPropsOf(kind, next, id, () => openDetail(kind, next)),
    childLinkProps: (next, parentTitle) => linkPropsOf(kind, next, id, () => openChildDetail(kind, next, parentTitle)),
  };
}

/** The open panel's title, for the panels opened from inside it (null when its title is not
 * plain text; undefined outside a panel). */
const PanelTitle = createContext<string | null | undefined>(undefined);

/** The place above the panel's title where its eyebrow („Haushalt · Nov. 2026“) is shown, as
 * 33a v12 draws it; null until it is mounted, undefined outside a panel. */
export const PanelEyebrowSlot = createContext<HTMLElement | null | undefined>(undefined);

/** The open panel's title inside its body (null when not plain text), undefined outside a panel:
 * what a link opening a record on top names as its parent (components/RecordPanels.tsx). */
export function usePanelTitle(): string | null | undefined {
  return useContext(PanelTitle);
}

/** Inside a panel's body: links that open a panel on top of this one, so its „‹ …“ names this
 * panel. Outside a panel (the same component on the page) they are plain `linkProps`. */
export function useChildLink(detail: Detail): (id: string) => DetailLinkProps {
  const title = useContext(PanelTitle);
  if (title === undefined) return detail.linkProps;
  return (id) => detail.childLinkProps(id, title);
}

/** The element that opened the first panel of a stack, which gets the focus back when the
 * whole stack closes; a panel opened from a panel does not replace it. */
let pageReturnTarget: HTMLElement | null = null;

function insidePanel(element: Element): boolean {
  return element.closest(".detail-panel, .detail-sheet") !== null;
}

/** Whether a touch starts inside something that scrolls sideways (a wide table, a chart): its
 * swipe is the content's, never the sheet's close. */
function scrollsSideways(target: EventTarget | null, stop: Element): boolean {
  let node = target instanceof Element ? target : null;
  while (node && node !== stop) {
    if (node.scrollWidth > node.clientWidth + 1) {
      const overflow = window.getComputedStyle(node).overflowX;
      if (overflow === "auto" || overflow === "scroll") return true;
    }
    node = node.parentElement;
  }
  return false;
}

/** The list and, when `panel` is given, the panel beside it (on the computer). */
export function DetailLayout({ panel, children }: { panel: ReactNode; children: ReactNode }) {
  return (
    <div className="detail-layout" data-open={panel ? "" : undefined}>
      <div className="detail-main">{children}</div>
      {panel}
    </div>
  );
}

export function DetailPanel({
  title,
  backLabel,
  onClose,
  children,
}: {
  title: ReactNode;
  /** The list's name for „‹ …“ on the phone, e.g. „Übersicht“; „Zurück“ without it. */
  backLabel?: string;
  onClose: () => void;
  children: ReactNode;
}) {
  const t = useT(shell);
  const wide = useWide();
  const hash = useDetailHash();
  const { depth, parentTitle, landed } = useDetailDepth();
  const child = depth > 1;
  // Phase 10 §7.58: a panel that came with a jump from another place covers the back bar on the
  // phone, so its own „‹“ leads back to that place instead of only closing.
  const router = useRouter();
  const trail = useBackOrigin();
  const leadBack = landed && trail !== null;
  const innerRef = useRef<HTMLDivElement>(null);
  const titleId = useId();
  const titleRef = useRef<HTMLHeadingElement>(null);
  const [eyebrowSlot, setEyebrowSlot] = useState<HTMLElement | null>(null);
  const dialogRef = useRef<HTMLDialogElement>(null);
  const onCloseRef = useRef(onClose);
  const swipe = useRef<{ x: number; y: number } | null>(null);

  useLayoutEffect(() => {
    onCloseRef.current = onClose;
  });

  // The row on the page that opened the panel gets the focus back when the whole stack closes
  // (a panel opened from a panel keeps the page's row as the one to return to).
  useLayoutEffect(() => {
    const active = document.activeElement;
    if (active instanceof HTMLElement && active !== document.body && !insidePanel(active)) pageReturnTarget = active;
    return () => {
      // After the commit: while the modal sheet is still in the document the page under it is
      // inert and would refuse the focus. While another panel of the stack is open, nothing.
      queueMicrotask(() => {
        if (window.location.hash.startsWith("#d-")) return;
        const target = pageReturnTarget;
        pageReturnTarget = null;
        if (target?.isConnected) target.focus({ preventScroll: true });
      });
    };
  }, []);

  // Open: the dialog on the phone, then the focus on the title; a panel replacing another in
  // the same sheet (a row of a panel opened, or back to the parent) starts at its top.
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!wide && dialog && !dialog.open) dialog.showModal();
    if (innerRef.current) innerRef.current.scrollTop = 0;
    titleRef.current?.focus({ preventScroll: wide });
  }, [wide, hash]);

  // The phone: the page under the sheet does not scroll.
  useEffect(() => {
    if (wide) return;
    const root = document.documentElement;
    const previous = root.style.overflow;
    root.style.overflow = "hidden";
    return () => {
      root.style.overflow = previous;
    };
  }, [wide]);

  // The computer: Escape closes the panel, unless something over it handled the key first (the
  // menu prevents it) or a dialog is open over it. A component with its own Escape over the
  // panel calls event.preventDefault().
  useEffect(() => {
    if (!wide) return;
    function onKeyDown(event: KeyboardEvent) {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      if (document.querySelector("dialog[open]")) return;
      onCloseRef.current();
    }
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [wide]);

  function onTouchStart(event: TouchEvent) {
    const touch = event.touches[0];
    const sideways = scrollsSideways(event.target, event.currentTarget);
    swipe.current = event.touches.length === 1 && touch && !sideways ? { x: touch.clientX, y: touch.clientY } : null;
  }

  function onTouchEnd(event: TouchEvent) {
    const start = swipe.current;
    const touch = event.changedTouches[0];
    swipe.current = null;
    if (!start || !touch) return;
    const dx = touch.clientX - start.x;
    const dy = Math.abs(touch.clientY - start.y);
    if (dx > 80 && dy < dx / 2) onCloseRef.current();
  }

  const body = (
    <>
      <div className="detail-head">
        {child ? (
          <button type="button" className="detail-back" onClick={backDetail}>
            <Icon name="chevronLeft" size={18} />
            {parentTitle || t.panelBack}
          </button>
        ) : !wide && leadBack ? (
          <button type="button" className="detail-back" onClick={() => returnTo(trail, (url) => router.push(url, { scroll: false }))}>
            <Icon name="chevronLeft" size={18} />
            {trail.label || t.panelBack}
          </button>
        ) : !wide ? (
          <button type="button" className="detail-back" onClick={onClose}>
            <Icon name="chevronLeft" size={18} />
            {backLabel ?? t.panelBack}
          </button>
        ) : null}
        <button type="button" className="detail-close" onClick={onClose} aria-label={t.panelClose}>
          <Icon name="close" size={18} />
        </button>
      </div>
      <div ref={setEyebrowSlot} className="detail-eyebrow" />
      <h2 id={titleId} ref={titleRef} tabIndex={-1} className="detail-title">
        {title}
      </h2>
      <div className="detail-body">
        <PanelEyebrowSlot.Provider value={eyebrowSlot}>
          <PanelTitle.Provider value={typeof title === "string" ? title : null}>{children}</PanelTitle.Provider>
        </PanelEyebrowSlot.Provider>
      </div>
    </>
  );

  if (wide) {
    return (
      <aside className="detail-panel" aria-labelledby={titleId}>
        {body}
      </aside>
    );
  }
  return (
    <dialog
      ref={dialogRef}
      className="detail-sheet"
      aria-labelledby={titleId}
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
      onClose={() => onCloseRef.current()}
      onClick={(event) => {
        // A tap on the dimmed page beside the sheet (the dialog's own box, outside its content).
        if (event.target === event.currentTarget) onClose();
      }}
      onTouchStart={onTouchStart}
      onTouchEnd={onTouchEnd}
    >
      <div ref={innerRef} className="detail-sheet-inner">
        {body}
      </div>
    </dialog>
  );
}

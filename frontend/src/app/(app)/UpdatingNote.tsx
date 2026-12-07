"use client";

import { usePathname } from "next/navigation";
import { useEffect, useSyncExternalStore } from "react";

import { clearUpdating, isUpdating, subscribeUpdating } from "@/api/updating";
import { useT } from "@/i18n";
import { common } from "@/i18n/common";

// Phase 10 §7.34 (b), D447: one small line while a page shows the last figures because the
// household's background jobs (an import's matching, a wallet sync) are still writing. The
// next load of the page after they are done shows the current figures and no line.
export function UpdatingNote() {
  const t = useT(common);
  const pathname = usePathname();
  const updating = useSyncExternalStore(subscribeUpdating, isUpdating, () => false);
  useEffect(() => clearUpdating(), [pathname]);
  if (!updating) return null;
  return (
    <p className="muted updating-note" role="status" data-testid="updating-note">
      {t.updating}
    </p>
  );
}

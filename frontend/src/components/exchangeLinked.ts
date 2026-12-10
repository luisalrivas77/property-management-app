// What an answered exchange movement a transfer link holds says (phase 10 §7.43 review, D606
// amended; §7.46 (4), D631), apart from the screen so that it is tested without a browser:
// `npm run test:unit`. Only the movement row's served fields are read.

/** The part of a movement row this reads (an `ExchangeMovementRow`). */
export interface LinkedFacts {
  linked?: boolean;
  link_releasable?: boolean;
  linked_account_id?: string | null;
  linked_account_name?: string | null;
}

/** None: no link holds it. `release`: „Verknüpfung lösen“ below can end the link. `fixed`: the
 * link cannot be ended here, said with the other side's account (name and page) when known. */
export type LinkedLine = null | { kind: "release" } | { kind: "fixed"; name: string | null; href: string | null };

export function linkedLine(row: LinkedFacts): LinkedLine {
  if (!row.linked) return null;
  if (row.link_releasable) return { kind: "release" };
  const known = row.linked_account_name && row.linked_account_id;
  return {
    kind: "fixed",
    name: known ? (row.linked_account_name ?? null) : null,
    href: known ? `/accounts/${row.linked_account_id}` : null,
  };
}

"use client";

// A wallet account (phase 7 step 1, §4, D179): its addresses, read by public address only.
// Every address is shown masked; „kopieren“ asks the API for the full address (GET
// .../plain, never cached, audited as wallet.address_revealed) and writes it straight to the
// clipboard, so no page ever renders it and no state keeps it. „Adresse hinzufügen“ takes the
// chain and the pasted address, and for an Ethereum address offers „Auch auf Arbitrum und BNB
// Smart Chain lesen“ (one row per chain). A label can be changed, an address retired
// („Adresse stilllegen“, its movements stay) and reactivated. Each address shows its last
// read in plain words with what to do (wallet screens, §13); the holdings, „Jetzt abrufen“,
// the transactions to confirm or answer and the hidden spam tokens are in ./wallet-cards.
import { useId, useState, type FormEvent } from "react";

import { api, ok } from "@/api/client";
import type { Chain, WalletAddress, WalletAddressStatus } from "@/api/schemas";
import { translate, useT } from "@/i18n";
import { common } from "@/i18n/common";
import { accountCards } from "@/i18n/accountCards";
import { wallet } from "@/i18n/wallet";
import { ErrorNotice } from "@/lib/ErrorNotice";

import { collector, Field, FormBanner, Submit, useFormErrors } from "./form";
import { ADDRESS_KIND, CHAIN } from "./labels";
import { CardIcon } from "./cardIcon";
import { Card, CardHead, Chip } from "./kit";
import { Notice } from "./ui";
import { STATE_BADGE } from "./wallet-cards";

/** The chains a 0x address is read on with one click besides Ethereum (D179 (2)). */
const EVM_EXTRA: Chain[] = ["arbitrum", "bsc"];

/** What an address of each chain looks like, as rules/chain/address.EXPECTED_SHAPE says it. */
function shapeOf(chain: Chain, t: typeof wallet.de): string {
  const shapes: Record<Chain, string> = {
    bitcoin: t.shapeBitcoin,
    ethereum: t.shapeEvm,
    arbitrum: t.shapeEvm,
    bsc: t.shapeEvm,
    solana: t.shapeSolana,
    hyperevm: t.shapeEvm,
  };
  return shapes[chain];
}

/** „4 Chains · 5 Adressen“ over the active addresses (Konten, mockup 08); retired ones are
 * not read and not counted. */
export function walletSummary(addresses: WalletAddress[]): string {
  const t = translate(wallet);
  const active = addresses.filter((address) => address.active);
  if (active.length === 0) return t.noAddressYet;
  const chains = new Set(active.map((address) => address.chain)).size;
  return `${t.chainCount(chains)} · ${t.addressCount(active.length)}`;
}

/** The active chains in registry order, for the pills on Konten. */
export function walletChains(addresses: WalletAddress[]): Chain[] {
  const order = Object.keys(CHAIN) as Chain[];
  const present = new Set(addresses.filter((address) => address.active).map((address) => address.chain));
  return order.filter((chain) => present.has(chain));
}

/** One address in the panel opened from its row (mockup 35b frame 23): the last read in plain words
 * with what to do, and the actions „Bezeichnung ändern“, „Adresse kopieren“ and „Adresse
 * stilllegen“ / „Wieder aktivieren“. The full address goes from the answer straight to the
 * clipboard: it is never put into state or the page. */
export function AddressManage({
  accountId,
  address,
  status,
  onChanged,
}: {
  accountId: string;
  address: WalletAddress;
  status: WalletAddressStatus | undefined;
  onChanged: () => void;
}) {
  const t = useT(wallet);
  const c = useT(accountCards);
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [copied, setCopied] = useState<"ok" | "blocked" | null>(null);
  const path = { params: { path: { account_id: accountId, address_id: address.id } } };

  async function setActive(active: boolean) {
    setBusy(true);
    setError(null);
    try {
      await ok(api.PATCH("/api/wallets/{account_id}/addresses/{address_id}", { ...path, body: { active } }));
      onChanged();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  // Safari allows a clipboard write only within the click itself, so where the browser has
  // ClipboardItem the write starts at once with the address still being fetched; elsewhere
  // the address is written once it has arrived. If the browser refuses the clipboard, the
  // address is not shown instead.
  async function copy() {
    setBusy(true);
    setError(null);
    setCopied(null);
    const plain = ok(api.GET("/api/wallets/{account_id}/addresses/{address_id}/plain", path)).then((answer) => answer.address);
    try {
      if (typeof ClipboardItem !== "undefined" && typeof navigator.clipboard?.write === "function") {
        const blob = plain.then((text) => new Blob([text], { type: "text/plain" }));
        await navigator.clipboard.write([new ClipboardItem({ "text/plain": blob })]);
      } else {
        await navigator.clipboard.writeText(await plain);
      }
      setCopied("ok");
    } catch {
      // Either the request failed (its error is shown) or the clipboard refused.
      await plain.then(
        () => setCopied("blocked"),
        (caught: unknown) => setError(caught),
      );
    } finally {
      setBusy(false);
    }
  }

  const badge = status ? STATE_BADGE[status.state] : null;
  const tone = badge?.className.includes("danger") ? "down" : badge?.className.includes("warn") ? "warn" : status?.state === "reconciled" ? "up" : undefined;
  return (
    <>
      <Card variant="top" tone="cre">
        <CardHead icon={<CardIcon name="key" />}>
          {CHAIN[address.chain]} · {address.address_masked}
        </CardHead>
        <span className="k-one">
          {address.label ? `${address.label} · ` : ""}
          {ADDRESS_KIND[address.kind]}
          {address.active ? "" : ` · ${t.retiredTag}`}
        </span>
        {status ? (
          <>
            <span className="k-chips">
              <Chip tone={tone} neutral={tone === undefined}>
                {badge?.label}
              </Chip>
            </span>
            <span className="k-one">{status.text}</span>
            {status.todo ? <span className="k-one">{t.whatToDo(status.todo)}</span> : null}
            {status.setting ? (
              <span className="k-one">
                {t.keySetting} <code>{status.setting}</code>
              </span>
            ) : null}
          </>
        ) : (
          <span className="k-one">{address.active ? "…" : t.notRead}</span>
        )}
      </Card>
      <Card variant="top" tone="cfe">
        <CardHead icon={<CardIcon name="pencil" />}>{c.manageAddressTitle}</CardHead>
        {editing ? (
          <LabelForm
            accountId={accountId}
            address={address}
            onDone={() => {
              setEditing(false);
              onChanged();
            }}
            onCancel={() => setEditing(false)}
          />
        ) : (
          <div className="k-rows">
            <button type="button" className="wallet-action" onClick={() => setEditing(true)} disabled={busy}>
              <span>{t.changeLabel}</span>
              <span aria-hidden="true">›</span>
            </button>
            <button type="button" className="wallet-action" onClick={() => void copy()} disabled={busy}>
              <span>
                {c.copyAddress}
                <span className="k-sub">{c.copySub}</span>
              </span>
            </button>
            <button type="button" className="wallet-action" onClick={() => void setActive(!address.active)} disabled={busy}>
              <span>
                {address.active ? t.retireAddress : t.reactivate}
                <span className="k-sub">{address.active ? c.retireSub : c.reactivateSub}</span>
              </span>
            </button>
          </div>
        )}
        {copied === "ok" ? <span className="k-one">{t.copiedToClipboard}</span> : null}
        {copied === "blocked" ? <span className="k-one">{t.clipboardBlocked}</span> : null}
        <ErrorNotice error={error} />
      </Card>
    </>
  );
}

function LabelForm({
  accountId,
  address,
  onDone,
  onCancel,
}: {
  accountId: string;
  address: WalletAddress;
  onDone: () => void;
  onCancel: () => void;
}) {
  const t = useT(wallet);
  const c = useT(common);
  const id = useId();
  const [label, setLabel] = useState(address.label ?? "");
  const [busy, setBusy] = useState(false);
  const form = useFormErrors(["label"]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    form.clear();
    try {
      await ok(
        api.PATCH("/api/wallets/{account_id}/addresses/{address_id}", {
          params: { path: { account_id: accountId, address_id: address.id } },
          body: { label: label.trim() || null },
        }),
      );
      onDone();
    } catch (error) {
      form.fail(error);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="stack" onSubmit={submit} noValidate>
      <Field id={`${id}-label`} label={t.label} hint={t.labelEmptyHint} errors={form.of("label")}>
        <input type="text" value={label} onChange={(e) => setLabel(e.target.value)} maxLength={100} autoComplete="off" />
      </Field>
      <div className="k-btns">
        <Submit busy={busy} className="k-btn">
          {c.save}
        </Submit>
        <button type="button" className="k-btn k-sec" onClick={onCancel}>
          {c.cancel}
        </button>
      </div>
      <FormBanner errors={form.errors} />
    </form>
  );
}

export function AddAddress({ accountId, onAdded }: { accountId: string; onAdded: () => void }) {
  const t = useT(wallet);
  const [chain, setChain] = useState<Chain>("ethereum");
  const [address, setAddress] = useState("");
  const [label, setLabel] = useState("");
  const [alsoEvm, setAlsoEvm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [added, setAdded] = useState<Chain[] | null>(null);
  const form = useFormErrors(["chain", "address", "label", "also_on"], { "wallet.": "address" });

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = collector();
    if (address.trim() === "") values.messages.address = [t.pasteAddress];
    if (!values.ok) return form.invalid(values.messages);
    setBusy(true);
    setAdded(null);
    form.clear();
    try {
      const rows = await ok(
        api.POST("/api/wallets/{account_id}/addresses", {
          params: { path: { account_id: accountId } },
          body: { chain, address: address.trim(), label: label.trim() || null, also_on: chain === "ethereum" && alsoEvm ? EVM_EXTRA : [] },
        }),
      );
      setAddress("");
      setLabel("");
      setAdded(rows.map((row) => row.chain));
      onAdded();
    } catch (error) {
      form.fail(error);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="k-card k-top k-tone-cre stack" onSubmit={submit} noValidate>
      <span className="k-head">
        <span className="k-title">
          <span className="k-ic" aria-hidden="true">
            <CardIcon name="plus" />
          </span>
          {t.addAddress}
        </span>
      </span>
      <div className="stack">
        <Field
          id="wallet-chain"
          label={t.colChain}
          description={t.chainDescription}
          errors={form.of("chain")}
        >
          <select value={chain} onChange={(e) => setChain(e.target.value as Chain)}>
            {(Object.keys(CHAIN) as Chain[]).map((value) => (
              <option key={value} value={value}>
                {CHAIN[value]}
              </option>
            ))}
          </select>
        </Field>
        <Field
          id="wallet-address"
          label={t.publicAddress}
          hint={shapeOf(chain, t)}
          description={t.publicAddressDescription}
          errors={form.of("address")}
        >
          <input
            type="text"
            value={address}
            onChange={(e) => setAddress(e.target.value)}
            autoComplete="off"
            spellCheck={false}
            required
          />
        </Field>
        <Field
          id="wallet-label"
          label={t.labelOptional}
          hint={t.labelExample}
          description={t.labelDescription}
          errors={form.of("label")}
        >
          <input type="text" value={label} onChange={(e) => setLabel(e.target.value)} maxLength={100} autoComplete="off" />
        </Field>
      </div>
      {chain === "ethereum" ? (
        <div className="field">
          <label className="inline" htmlFor="wallet-also-evm">
            <input id="wallet-also-evm" type="checkbox" checked={alsoEvm} onChange={(e) => setAlsoEvm(e.target.checked)} />{" "}
            {t.alsoEvm}
          </label>
          <p className="muted hint">{t.alsoEvmHint}</p>
        </div>
      ) : null}
      <Submit busy={busy} className="k-btn k-full">
        {t.addAddress}
      </Submit>
      {added !== null ? <Notice>{t.addedFor(added.map((value) => CHAIN[value]).join(", "))}</Notice> : null}
      <FormBanner errors={form.errors} />
    </form>
  );
}

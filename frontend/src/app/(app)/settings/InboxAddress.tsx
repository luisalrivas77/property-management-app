"use client";

// Posteingang-Adresse (docs/phases/phase-5.md §5.2, §11; D121; phase 10 §7.40 D560, mockup 35f
// frames 8a and 8b): the token address members forward documents to, with a copy button and the
// three sentences of §5.2. GET /inbound-mail/address returns it only once the four inbox values
// are set (typed under Zugangsschlüssel, phase 6 D260, or the HAUSBUCH_INBOX_* variables); the
// IMAP login and the app password never reach the browser. Not set up: the status card „Offen“,
// the warning card and the way to „Zugangsschlüssel“.
import { useState } from "react";

import type { InboxAddressRead } from "@/api/schemas";
import { Button, Buttons, Chip, PanelBody, PanelHead, type CardLink } from "@/components/kit";
import { Loading } from "@/components/ui";
import type { Loaded } from "@/components/useLoad";
import { useT } from "@/i18n";
import { settingsForms } from "@/i18n/settingsForms";

import { Panel } from "./parts";

export function InboxAddress({ inbox, secretsLink }: { inbox: Loaded<InboxAddressRead>; secretsLink: CardLink }) {
  const t = useT(settingsForms);
  return (
    <Loading state={inbox}>
      {(address) =>
        address.configured && address.address ? (
          <ConfiguredAddress address={address.address} label={address.label ?? "Hausbuch"} />
        ) : (
          <>
            <PanelHead
              eyebrow={t.eyebrowMail}
              tone="warn"
              number={t.inboxOpen}
              chips={<Chip nb>{t.inboxNotSetState}</Chip>}
              sub={t.inboxNotSetLine}
            />
            <PanelBody>
              <Panel tone="warn" letter="!" title={t.inboxNotSetTitle}>
                <p className="st-text" data-testid="inbox-not-set">
                  {t.inboxNotSet}
                </p>
              </Panel>
              <div className="st-full">
                <Button link={secretsLink}>{t.openSecrets}</Button>
              </div>
            </PanelBody>
          </>
        )
      }
    </Loading>
  );
}

function ConfiguredAddress({ address, label }: { address: string; label: string }) {
  const t = useT(settingsForms);
  const [copied, setCopied] = useState<boolean | null>(null);

  async function copy() {
    try {
      await navigator.clipboard.writeText(address);
      setCopied(true);
    } catch {
      setCopied(false); // e.g. no clipboard permission: the address can still be selected
    }
  }

  return (
    <>
      <PanelHead eyebrow={t.eyebrowMail} tone="up" number={t.inboxSetUp} chips={<Chip tone="up">{t.inboxLabelChip(label)}</Chip>} sub={t.inboxForward} />
      <PanelBody>
        <Panel tone="ckl" letter="A" title={t.inboxAddressTitle}>
          <p className="st-link" data-testid="inbox-address">
            {address}
          </p>
          <div className="st-small-btns">
            <Buttons>
              <Button onClick={() => void copy()}>{t.copyAddress}</Button>
            </Buttons>
          </div>
          {copied === true ? <p className="st-plain">{t.copied}</p> : null}
          {copied === false ? <p className="st-plain">{t.copyAddressFailed}</p> : null}
        </Panel>
        <Panel tone="ckl" letter="W" title={t.inboxWhat}>
          <p className="st-text">{t.inboxNote(label)}</p>
        </Panel>
      </PanelBody>
    </>
  );
}

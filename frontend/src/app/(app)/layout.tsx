import type { ReactNode } from "react";

import { AuthGate } from "@/auth/AuthGate";
import { AnswerSavingNote } from "@/components/answerSaving";
import { BackBar } from "@/components/BackBar";
import { DeductionPanels } from "@/components/deductions";
import { ElsterPanels } from "@/components/elster";
import { RecordPanels } from "@/components/RecordPanels";

import { AiOffBar } from "./AiOffBar";
import { AppNav } from "./AppNav";
import { PushNavigationBridge } from "./PushNavigationBridge";
import { UpdatingNote } from "./UpdatingNote";

// Every signed-in screen (§9.2, phase 10 D266): the AuthGate resolves the session first, then
// the menu (a bar at the top on the computer, at the bottom on the phone) and the content, with
// the bar „KI ist aus“ above it while the AI keeps failing (phase 10 §7.59 4, D668).
// Phase 10 §7.58: the back bar after a jump, and a payment or document opened on top anywhere;
// phase 11 step 4: the panel „Absetzbares“ on top of Eure Angaben or Zu prüfen; phase 12 step 5:
// the panels of „Über ELSTER abgeben“ and Einstellungen › ELSTER's forms on top.
export default function AppLayout({ children }: { children: ReactNode }) {
  return (
    <AuthGate>
      <PushNavigationBridge />
      <div className="shell">
        <AppNav />
        <main className="content">
          <div className="content-inner">
            <AiOffBar />
            <BackBar />
            <UpdatingNote />
            <AnswerSavingNote place="page" />
            {children}
            <RecordPanels />
            <DeductionPanels />
            <ElsterPanels />
          </div>
        </main>
      </div>
    </AuthGate>
  );
}

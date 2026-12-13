import type { ReactNode } from "react";

import { AuthGate } from "@/auth/AuthGate";
import { AnswerSavingNote } from "@/components/answerSaving";

import { AiOffBar } from "./AiOffBar";
import { AppNav } from "./AppNav";
import { UpdatingNote } from "./UpdatingNote";

// Every signed-in screen (§9.2, phase 10 D266): the AuthGate resolves the session first, then
// the menu (a bar at the top on the computer, at the bottom on the phone) and the content, with
// the bar „KI ist aus“ above it while the AI keeps failing (phase 10 §7.59 4, D668).
export default function AppLayout({ children }: { children: ReactNode }) {
  return (
    <AuthGate>
      <div className="shell">
        <AppNav />
        <main className="content">
          <div className="content-inner">
            <AiOffBar />
            <UpdatingNote />
            <AnswerSavingNote place="page" />
            {children}
          </div>
        </main>
      </div>
    </AuthGate>
  );
}

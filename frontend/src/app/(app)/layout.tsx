import type { ReactNode } from "react";

import { AuthGate } from "@/auth/AuthGate";
import { AnswerSavingNote } from "@/components/answerSaving";

import { AppNav } from "./AppNav";
import { UpdatingNote } from "./UpdatingNote";

// Every signed-in screen (§9.2, phase 10 D266): the AuthGate resolves the session first, then
// the menu (a bar at the top on the computer, at the bottom on the phone) and the content.
export default function AppLayout({ children }: { children: ReactNode }) {
  return (
    <AuthGate>
      <div className="shell">
        <AppNav />
        <main className="content">
          <div className="content-inner">
            <UpdatingNote />
            <AnswerSavingNote place="page" />
            {children}
          </div>
        </main>
      </div>
    </AuthGate>
  );
}

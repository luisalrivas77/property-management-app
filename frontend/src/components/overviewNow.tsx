"use client";

// Übersicht's „Jetzt dran“ and „Nächste Termine“ (phase 10 §7.14, mockup 33k frames 1, 9, 10, 11,
// 14). „Jetzt dran“ shows the first three of the household's to-dos (components/overviewTodos.tsx)
// with their buttons and „Alle N ansehen“ for the rest; each to-do's „›“ opens its own panel with
// what it is about, its explanation (the text that sat behind „Warum?“ until then) and its
// buttons again, so a button works on the card without opening it. „Nächste Termine“ shows the
// next three reminders by due day (GET /reminders, components/reminders.tsx) and opens a panel
// with every one of the next 90 days, each with what to do and the link to the page that settles
// it, an `action` reminder with „Erledigt“, and the row to the reminder emails' switch. No euro
// figure is computed here: a to-do's figures are in its server-written title and text, a
// reminder's dates are the API's.
import Link from "next/link";
import { useEffect, useRef } from "react";

import { api, ok } from "@/api/client";

import { DetailPanel, useChildLink, type Detail } from "@/components/DetailPanel";
import {
  Buttons,
  Card,
  CardHead,
  Count,
  FigureRow,
  LinkCard,
  PanelBody,
  PanelHead,
  PanelNote,
  PanelStep,
  RowList,
  TodoList,
  TodoRow,
  useKitFormat,
} from "@/components/kit";
import type { OverviewTodosState } from "@/components/overviewTodos";
import { ReminderDone, reminderLabel, reminderLink, upcomingReminders, type Reminder } from "@/components/reminders";
import { reminderTodo, type TodoEntry } from "@/components/todos";
import { useLoad, type Loaded } from "@/components/useLoad";
import { useT } from "@/i18n";
import { common } from "@/i18n/common";
import { overview } from "@/i18n/overview";
import { overviewNow as catalogue } from "@/i18n/overviewNow";
import { remindersText } from "@/i18n/reminders";
import { todosText } from "@/i18n/todos";

/** The panels of this file (Übersicht's detail kind „kachel“): every to-do, one to-do, every date. */
export const NOW_ID = "jetztdran";
export const DATES_ID = "termine";
const TODO_PREFIX = "todo-";

/** How many rows each card shows (33k frame 1). */
const CARD_ROWS = 3;

export function todoPanelId(key: string): string {
  return `${TODO_PREFIX}${key}`;
}

export function isNowPanelId(id: string | null): id is string {
  return id === NOW_ID || id === DATES_ID || (id !== null && id.startsWith(TODO_PREFIX) && id.length > TODO_PREFIX.length);
}

const CHECK = (
  <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
    <rect x="4" y="4" width="16" height="16" rx="3" />
    <path d="M8.5 12l2.5 2.5 4.5-5" />
  </svg>
);

const CALENDAR = (
  <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
    <rect x="4" y="5.5" width="16" height="14" rx="2.5" />
    <path d="M4 10h16M9 3.5v4M15 3.5v4" />
  </svg>
);

/** One to-do as a row: its title, its property or owner under it, its buttons, „›“ to its panel. */
function NowRow({ entry, detail }: { entry: TodoEntry; detail: Detail }) {
  // Inside the panel of every to-do, a to-do's panel opens on top of it (back returns to it).
  const link = useChildLink(detail);
  return <TodoRow link={link(todoPanelId(entry.key))} title={entry.title} sub={entry.context} action={entry.action} />;
}

/** The line a list shows instead of its rows: loading, failed, or nothing open. */
function NowState({ todos }: { todos: OverviewTodosState }) {
  const c = useT(common);
  const td = useT(todosText);
  if (todos.loading) return <span className="k-one">{c.loading}</span>;
  return <span className="k-one">{todos.failed ? td.loadFailed : td.nothingOpen}</span>;
}

/** „Jetzt dran“ (33k frame 1): the count, the first three to-dos, „Alle N ansehen“. */
export function NowCard({ todos, detail, className }: { todos: OverviewTodosState; detail: Detail; className?: string }) {
  const t = useT(catalogue);
  const { entries } = todos;
  return (
    <Card variant="top" tone="warn" label={t.now} className={className}>
      <CardHead icon={CHECK}>
        {t.now} {!todos.loading && entries.length > 0 ? <Count>{entries.length}</Count> : null}
      </CardHead>
      {todos.loading || entries.length === 0 ? (
        <NowState todos={todos} />
      ) : (
        <TodoList label={t.now}>
          {entries.slice(0, CARD_ROWS).map((entry) => (
            <NowRow key={entry.key} entry={entry} detail={detail} />
          ))}
        </TodoList>
      )}
      {!todos.loading && entries.length > CARD_ROWS ? <LinkCard link={detail.linkProps(NOW_ID)} label={t.showAll(entries.length)} /> : null}
    </Card>
  );
}

/** Every to-do (33k frame 10), each with its buttons and its „›“. */
function AllPanel({ todos, detail }: { todos: OverviewTodosState; detail: Detail }) {
  const t = useT(catalogue);
  const o = useT(overview);
  const { entries } = todos;
  return (
    <>
      <PanelHead eyebrow={o.title} tone="warn" icon={CHECK} label={t.now} number={todos.loading ? undefined : t.open(entries.length)} />
      <PanelBody>
        <PanelStep title={t.stepAll}>
          {todos.loading || entries.length === 0 ? (
            <NowState todos={todos} />
          ) : (
            <TodoList label={t.now}>
              {entries.map((entry) => (
                <NowRow key={entry.key} entry={entry} detail={detail} />
              ))}
            </TodoList>
          )}
        </PanelStep>
        <PanelNote>{t.allNote}</PanelNote>
      </PanelBody>
    </>
  );
}

/** One to-do (33k frame 9): what it is about, why it is due, its buttons. When the to-do is gone
 * (done, or no longer due), the panel goes back (to every to-do when it was opened from there,
 * else it closes); while the list loads it waits. */
function TodoPanel({ entryKey, todos, detail }: { entryKey: string; todos: OverviewTodosState; detail: Detail }) {
  const t = useT(catalogue);
  const o = useT(overview);
  const c = useT(common);
  const td = useT(todosText);
  const entry = todos.entries.find((candidate) => candidate.key === entryKey);
  const gone = !todos.loading && !todos.failed && entry === undefined;
  const closed = useRef(false);
  const close = detail.back;
  useEffect(() => {
    if (gone && !closed.current) {
      closed.current = true;
      close();
    }
  }, [gone, close]);

  if (entry === undefined) {
    return (
      <DetailPanel title={t.now} backLabel={o.title} onClose={detail.close}>
        <p className="muted">{todos.failed ? td.loadFailed : c.loading}</p>
      </DetailPanel>
    );
  }
  let step = 0;
  return (
    <DetailPanel title={entry.title} backLabel={o.title} onClose={detail.close}>
      <PanelHead eyebrow={t.nowEyebrow} />
      <PanelBody>
        {entry.context ? (
          <PanelStep title={t.stepAbout(++step)}>
            <RowList>
              <FigureRow label={t.concerns} figure={entry.context} />
            </RowList>
          </PanelStep>
        ) : null}
        {entry.text ? (
          <PanelStep title={t.stepWhy(++step)}>
            <p className="k-text">{entry.text}</p>
          </PanelStep>
        ) : null}
        <PanelStep title={t.stepDo(++step)}>
          <Buttons>{entry.action}</Buttons>
        </PanelStep>
        <PanelNote>{t.oneNote}</PanelNote>
      </PanelBody>
    </DetailPanel>
  );
}

/** The panels of „Jetzt dran“ and „Nächste Termine“, by id; null for any other id. */
export function NowPanel({
  id,
  todos,
  reminders,
  detail,
}: {
  id: string;
  todos: OverviewTodosState;
  reminders: Loaded<Reminder[]>;
  detail: Detail;
}) {
  const t = useT(catalogue);
  const o = useT(overview);
  const r = useT(remindersText);
  if (id === NOW_ID) {
    return (
      <DetailPanel title={t.now} backLabel={o.title} onClose={detail.close}>
        <AllPanel todos={todos} detail={detail} />
      </DetailPanel>
    );
  }
  if (id === DATES_ID) {
    return (
      <DetailPanel title={r.nextDates} backLabel={o.title} onClose={detail.close}>
        <DatesPanel reminders={reminders} />
      </DetailPanel>
    );
  }
  if (id.startsWith(TODO_PREFIX)) return <TodoPanel key={id} entryKey={id.slice(TODO_PREFIX.length)} todos={todos} detail={detail} />;
  return null;
}

/** While the reminders are on their way „…“, after an error „–“. */
function waiting(state: Loaded<unknown>): string {
  return state.error ? "–" : "…";
}

/** „Nächste Termine“ (33k frame 1): the next three dates; tapped, every date. */
export function DatesCard({ reminders, detail, className }: { reminders: Loaded<Reminder[]>; detail: Detail; className?: string }) {
  const r = useT(remindersText);
  const kf = useKitFormat();
  const rows = reminders.data === undefined ? undefined : upcomingReminders(reminders.data);
  return (
    <Card variant="top" tone="kc" link={detail.linkProps(DATES_ID)} className={className}>
      <CardHead icon={CALENDAR} more>
        {r.nextDates}
      </CardHead>
      {rows === undefined ? (
        <span className="k-one">{waiting(reminders)}</span>
      ) : rows.length === 0 ? (
        <span className="k-one">{r.noDates}</span>
      ) : (
        <RowList>
          {rows.slice(0, CARD_ROWS).map((reminder) => (
            <FigureRow key={reminder.id} label={reminderLabel(reminder)} figure={kf.shortDay(reminder.due_on)} />
          ))}
        </RowList>
      )}
    </Card>
  );
}

const loadSettings = () => ok(api.GET("/api/workspace/settings"));

/** A date row in the panel: its label, its day and what to do (REMINDER_GUIDE), the link to the
 * page that settles it and, for an `action` reminder, „Erledigt“ (as Nächste Termine had them). */
function DateRow({ reminder, onDone }: { reminder: Reminder; onDone: () => void }) {
  const kf = useKitFormat();
  const link = reminderLink(reminder);
  const todo = reminderTodo(reminder);
  return (
    <TodoRow
      title={reminderLabel(reminder)}
      sub={
        <>
          <strong>{kf.shortDay(reminder.due_on)}</strong>
          {todo ? <span className="k-sub">{todo}</span> : null}
        </>
      }
      action={
        <>
          {link ? <Link href={link.href}>{link.label}</Link> : null}
          {reminder.severity === "action" ? <ReminderDone reminder={reminder} onDone={onDone} /> : null}
        </>
      }
    />
  );
}

/** Every date of the next 90 days (33k frame 11; GET /reminders' window): the first as the main
 * figure, every one with its link, and where the reminder emails are switched. The settings are
 * read only when the panel opens. */
function DatesPanel({ reminders }: { reminders: Loaded<Reminder[]> }) {
  const t = useT(catalogue);
  const c = useT(common);
  const r = useT(remindersText);
  const o = useT(overview);
  const kf = useKitFormat();
  const settings = useLoad(loadSettings);
  const emails = settings.data === undefined ? null : settings.data.reminder_emails ? t.on : t.off;
  const settingsCard = (
    <LinkCard link={{ href: "/settings" }} label={t.emails} sub={emails ? `${t.emailsPlace} · ${emails}` : t.emailsPlace} />
  );
  if (reminders.data === undefined) return <p className="muted">{reminders.error ? "–" : c.loading}</p>;
  const rows = upcomingReminders(reminders.data);
  const first = rows[0];
  if (first === undefined) {
    return (
      <>
        <PanelHead eyebrow={o.title} />
        <p className="muted">{r.noDates}</p>
        {settingsCard}
      </>
    );
  }
  return (
    <>
      <PanelHead eyebrow={o.title} tone="kc" icon={CALENDAR} label={r.nextDates} number={kf.shortDay(first.due_on)} sub={reminderLabel(first)} />
      <PanelBody>
        <PanelStep title={t.stepSoon}>
          <TodoList label={t.stepSoon}>
            {rows.map((reminder) => (
              <DateRow key={reminder.id} reminder={reminder} onDone={reminders.reload} />
            ))}
          </TodoList>
          {settingsCard}
        </PanelStep>
      </PanelBody>
    </>
  );
}

/* Mission ideas of a Studio project (backend: studio/force_ideas.py): a conversation with one of this host's agent
   CLIs about what one task force should do. Send discusses; Draft missions asks the agent for mission drafts (an
   objective and a detailed task graph each) for the team as it is now. Each draft is edited and saved on its own and
   launched by you, once, as it was saved; no agent launches anything. Conversations and drafts are kept in the
   project. Unsaved draft edits and unsent words stay while the panel is open: a conflict reads the conversation again
   and keeps them, and edits of a draft replaced or launched elsewhere stay as a read-only copy until discarded. A read
   answered after a newer read or a change of the same conversation (or list) is dropped. A conversation read against
   other task forces than the ones shown (saved elsewhere) is read-only until both are read again. */
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "../../api";
import { writeClipboard } from "../../clipboard";
import { timeAgo } from "../../time";
import { confirmAction } from "../Confirm";
import { requestId, sget, spost } from "../agentStudioApi";
import { type AgentConfig, AgentPicker, AgentReceipt } from "../AgentPreferences";
import { answeringWith, useStudioAgent } from "./AgentCliChoice";
import { cap, errText } from "./common";
import { STALE_GENERATION, cleanSpec, setForceDirty, type Catalog, type Force, type Spec } from "./forceApi";
import { PlanEditor, canonical, validatePlan } from "./ForceDesigner";
import { MODE_LABEL, flowOf } from "./ForceBoard";
import "./ForceIdeas.css";

/** The server's limits (force_ideas.TEXT_LIMIT, force_idea_agent.OBJECTIVE_LIMIT). */
export const IDEA_LIMITS = { text: 8000, objective: 16000 } as const;

interface Row { id: string; title: string; forceId: string; provider: string; model: string; variant: string; updated: number }
interface IdeaDraft { id: string; objective: string; tasks: Spec[]; mission?: string }
interface Thread extends Row {
  version: number; generation: number;
  /** the team changed since the drafts were made (they cannot launch) */
  stale?: boolean;
  /** the agent is answering this conversation (e.g. for another tab) */
  busy?: boolean;
  /** the instructions the conversation was started with (agent preferences or the choice at Start) */
  instructions?: string;
  messages: { role: "user" | "assistant"; text: string; agent?: AgentConfig }[];
  drafts: IdeaDraft[];
}
interface Status { available: boolean; reason: string | null; providers: string[]; behaviour: Record<string, unknown>; threads: Row[] }
interface Snap { objective: string; tasks: Spec[] }
/** Unsaved edits of a draft, with the saved draft they were made on (`base`): when the saved draft changes elsewhere
    meanwhile, saving waits until you choose which to keep. */
interface Edit extends Snap { base: Snap }
/** Unsaved edits of a draft that was replaced or launched elsewhere: kept read-only until discarded. */
interface Orphan { key: string; draft: string; why: "replaced" | "launched"; mission?: string; edit: Edit }
type Edits = Record<string, Record<string, Edit>>;
type Orphans = Record<string, Orphan[]>;
type Problem = { text: string; retry?: () => void } | null;
type Busy = null | "start" | "discuss" | "plan" | "save" | "launch" | "load" | "delete";

const keyOfSnap = (s: Snap) => canonical({ objective: s.objective, tasks: s.tasks });
const sameAs = (e: Snap, d: Snap) => keyOfSnap(e) === keyOfSnap(d);
const snapOf = (d: IdeaDraft): Snap => ({ objective: d.objective, tasks: d.tasks });
const cleanTasks = (tasks: Spec[]): Spec[] => tasks.map(cleanSpec);
const rowOf = (t: Thread): Row => ({ id: t.id, title: t.title, forceId: t.forceId, provider: t.provider, model: t.model, variant: t.variant, updated: t.updated });
const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
/** Refusals after which the conversation is read again (edits stay); only stale_version is a version conflict, the
    others are shown with their reason. */
const RELOAD = new Set(["draft_launched", "draft_missing", "idea_busy", "stale_team", "force_missing", "workflow_fixed_plan"]);
/** Refusals that also mean this tab's task forces are out of date (the team changed, went, or now runs a fixed
    workflow while this tab still shows it planned): the catalog is read again too. */
const RELOAD_CATALOG = new Set(["stale_team", "force_missing", "workflow_fixed_plan"]);
/** Characters as the server counts them (code points, not UTF-16 units). */
const chars = (v: string) => Array.from(v).length;
const n16 = IDEA_LIMITS.objective.toLocaleString("en");
const n8 = IDEA_LIMITS.text.toLocaleString("en");

/** A failed POST may already have committed: the same body is sent again with the same request id. */
function useRetryPost() {
  const last = useRef<{ key: string; id: string } | null>(null);
  return useCallback(async <T,>(path: string, body: object): Promise<T> => {
    const key = JSON.stringify([path, body]);
    const id = last.current?.key === key ? last.current.id : requestId("force-idea");
    last.current = { key, id };
    const r = await spost<T>(path, { ...body, requestId: id });
    if (last.current?.id === id) last.current = null;
    return r;
  }, []);
}

export function ForceIdeas({ base, catalog, active, openMission, refreshMissions, reloadCatalog, initialForceId, teamDirty = false, openLaunch }: {
  base: string; catalog: Catalog; active: boolean;
  openMission: (id: string) => void; refreshMissions: () => void; reloadCatalog: () => void;
  initialForceId?: string;
  /** the Designer has unsaved team edits: drafting and launching wait until they are saved or discarded */
  teamDirty?: boolean;
  /** Open the Launch tab of a force (a fixed-workflow team launches there: its tasks are its stages). Absent: the
      conversation only says where to go. */
  openLaunch?: (forceId: string) => void;
}) {
  const path = `${base}/ideas`;
  const post = useRetryPost();
  const [status, setStatus] = useState<Status | null>(null);
  const [thread, setThread] = useState<Thread | null>(null);
  // the conversation wanted on screen: undefined until chosen (the newest is opened), null for the start form
  const want = useRef<string | null | undefined>(undefined);
  // the same choice as state, so changing it renders (the ref is read by answers that arrive later)
  const [selected, setSelected] = useState<string | null | undefined>(undefined);
  const choose = useCallback((id: string | null) => { want.current = id; setSelected(id); }, []);
  // edits and orphans live in refs too, so a thread answer is reconciled with what is there now
  const [edits, setEditsState] = useState<Edits>({});
  const editsRef = useRef<Edits>({});
  const setEdits = useCallback((f: (all: Edits) => Edits) => { editsRef.current = f(editsRef.current); setEditsState(editsRef.current); }, []);
  const [orphans, setOrphansState] = useState<Orphans>({});
  const orphansRef = useRef<Orphans>({});
  const setOrphans = useCallback((f: (all: Orphans) => Orphans) => { orphansRef.current = f(orphansRef.current); setOrphansState(orphansRef.current); }, []);
  const [texts, setTexts] = useState<Record<string, string>>({});
  // the agent of the next conversation: this action's own choice over the Studio agent preferences
  const [agent, setAgent] = useState<AgentConfig>({});
  const chosen = useStudioAgent(agent, status?.providers);
  const [pickedForce, setPickedForce] = useState(initialForceId ?? "");
  const [busy, setBusy] = useState<Busy>(null);
  const running = useRef(false);
  const [problem, setProblem] = useState<Problem>(null);
  const [conflict, setConflict] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; setForceDirty(false, "ideas"); }; }, []);
  const log = useRef<HTMLDivElement | null>(null);

  // freshness: the newest version of each thread seen, the newest read issued per thread and of the list, and a
  // sequence bumped by every change (a read started before it is older than what the change answered)
  const seen = useRef(new Map<string, number>());
  const reads = useRef(new Map<string, number>());
  const listRead = useRef(0);
  const listEpoch = useRef(0);
  const deleted = useRef(new Set<string>());
  // the rows of every conversation seen (a title for local words or edits whose conversation is gone)
  const known = useRef(new Map<string, Row>());
  // conversations deleted elsewhere while you had unsent words or unsaved edits in them: kept here until discarded
  const [gone, setGone] = useState<Record<string, Row>>({});
  const textsRef = useRef<Record<string, string>>({});
  textsRef.current = texts;

  const hasLocal = (id: string, e: Edits = edits, o: Orphans = orphans, t: Record<string, string> = texts) =>
    Object.keys(e[id] ?? {}).length > 0 || (o[id] ?? []).length > 0 || (t[id] ?? "").trim() !== "";
  const dirty = Object.values(edits).some((m) => Object.keys(m).length > 0) || Object.values(orphans).some((l) => l.length > 0)
    || Object.values(texts).some((t) => t.trim() !== "");
  useEffect(() => { setForceDirty(dirty, "ideas"); }, [dirty]);

  /** Take a thread as the server answered it (unless a newer version was seen already). Edits equal to their saved
      draft are dropped; edits of a draft that is gone or launched become orphans (kept read-only). */
  const show = useCallback((t: Thread, fromWrite: boolean) => {
    if (!alive.current || deleted.current.has(t.id)) return false;
    if ((seen.current.get(t.id) ?? -1) > t.version) return false;
    seen.current.set(t.id, t.version);
    if (fromWrite) listEpoch.current++;
    known.current.set(t.id, rowOf(t));
    setStatus((s) => s && { ...s, threads: [rowOf(t), ...s.threads.filter((r) => r.id !== t.id)].sort((a, b) => b.updated - a.updated) });
    const mine = editsRef.current[t.id];
    if (mine && Object.keys(mine).length) {
      const kept: Record<string, Edit> = {};
      const lost: Orphan[] = [];
      for (const [id, e] of Object.entries(mine)) {
        const d = t.drafts.find((x) => x.id === id);
        if (!d || d.mission) lost.push({ key: `${id}:${t.version}`, draft: id, why: d ? "launched" : "replaced", mission: d?.mission, edit: e });
        else if (!sameAs(e, d)) kept[id] = e;
      }
      setEdits((all) => ({ ...all, [t.id]: kept }));
      if (lost.length) {
        setOrphans((all) => ({ ...all, [t.id]: [...(all[t.id] ?? []), ...lost] }));
        setNotice(`${plural(lost.length, "draft")} you were editing ${lost.length === 1 ? "was" : "were"} replaced or launched elsewhere. Your edits are kept below as a read-only copy until you discard them.`);
      }
    }
    if (want.current === t.id) setThread(t);
    return true;
  }, [setEdits, setOrphans]);
  /** The conversation is not in the project any more (deleted elsewhere). Unsent words and unsaved edits in it stay,
      read-only, under its last known title until you copy and discard them. */
  const markGone = useCallback((id: string) => {
    if (!alive.current) return;
    deleted.current.add(id);
    seen.current.delete(id);
    setStatus((st) => st && { ...st, threads: st.threads.filter((r) => r.id !== id) });
    const local = hasLocal(id, editsRef.current, orphansRef.current, textsRef.current);
    if (local) {
      const row = known.current.get(id) ?? { id, title: "A deleted conversation", forceId: "", provider: "", model: "", variant: "", updated: 0 };
      setGone((g) => ({ ...g, [id]: row }));
    }
    if (want.current === id) {
      setThread(null);
      if (!local) choose(null);
      setNotice(local ? "This conversation was deleted elsewhere. Your unsent words and unsaved edits are kept here to copy." : "This conversation was deleted elsewhere.");
    }
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const loadThread = useCallback(async (id: string) => {
    if (deleted.current.has(id)) { markGone(id); return; }
    const n = (reads.current.get(id) ?? 0) + 1;
    reads.current.set(id, n);
    let t: Thread;
    try { t = await sget<Thread>(`${path}/${cap(id)}`); } catch (e) {
      if (e instanceof ApiError && e.status === 404 && reads.current.get(id) === n) { markGone(id); return; }
      throw e;
    }
    // a newer read (or a change) of this thread was issued meanwhile: this answer is older
    if (reads.current.get(id) !== n) return;
    show(t, false);
  }, [path, show, markGone]);
  const loadStatus = useCallback(async () => {
    const n = ++listRead.current, epoch = listEpoch.current;
    try {
      const got = await sget<Status>(path);
      if (!alive.current || n !== listRead.current) return;
      const s = { ...got, threads: got.threads.filter((r) => !deleted.current.has(r.id)) };
      for (const r of s.threads) known.current.set(r.id, r);
      // a change answered meanwhile already put its thread in the list: keep those rows
      setStatus((prev) => (epoch !== listEpoch.current && prev ? { ...s, threads: combineRows(prev.threads, s.threads) } : s));
      if (want.current === undefined) {
        const first = s.threads.find((r) => r.forceId === initialForceId) ?? s.threads[0];
        choose(first ? first.id : null);
        if (first) await loadThread(first.id);
      } else if (want.current) await loadThread(want.current);
    } catch (e) {
      if (alive.current && n === listRead.current) setProblem({ text: `The mission ideas could not be read: ${errText(e)}`, retry: () => void loadStatus() });
    }
  }, [path, initialForceId, loadThread]);
  // read afresh each time the tab becomes active (no polling: answers come back with the request)
  useEffect(() => { if (active) void loadStatus(); }, [active]); // eslint-disable-line react-hooks/exhaustive-deps
  // the task forces changed (saved here or elsewhere): whether the drafts are stale is read again
  const gen = useRef(catalog.generation);
  useEffect(() => {
    if (gen.current === catalog.generation) return;
    gen.current = catalog.generation;
    if (active && want.current) void reread(want.current, "The task forces changed.");
  }, [catalog.generation, active]); // eslint-disable-line react-hooks/exhaustive-deps

  const count = thread?.messages.length ?? 0;
  useEffect(() => { log.current?.scrollTo?.({ top: log.current.scrollHeight }); }, [count, thread?.id, busy]);

  /** Read the thread again after a refusal; a failed read is reported with a retry that does the same. */
  const reread = useCallback(async (id: string, why: string) => {
    try { await loadThread(id); } catch (err) {
      if (alive.current && want.current === id) setProblem({ text: `${why} The conversation could not be read again: ${errText(err)}`, retry: () => void reread(id, why) });
    }
  }, [loadThread]);

  /** Run one change of a thread. stale_version (changed elsewhere) reads it again and says so; other refusals of the
      thread's state are shown with their reason and read it again too; unsaved edits and words always stay. A stale
      generation reads the task forces again. */
  const run = async <T,>(kind: NonNullable<Busy>, id: string | null, fn: () => Promise<T>, after: (r: T) => void, what: string) => {
    if (running.current) return false;
    running.current = true; setBusy(kind); setProblem(null); setConflict(null); setNotice(null);
    // reads of this thread issued before (or during) the change are older than its answer
    const bump = () => { if (id) reads.current.set(id, (reads.current.get(id) ?? 0) + 1); };
    bump();
    try {
      const r = await fn();
      bump();
      if (alive.current) after(r);
      return true;
    } catch (e) {
      if (!alive.current) return false;
      const code = e instanceof ApiError ? e.code : "";
      if (id && code === "not_found" && e instanceof ApiError && e.status === 404) {
        markGone(id);
        setProblem({ text: `${what}: this conversation is no longer in the project.` });
      } else if (id && code === "stale_version") {
        setConflict(`${what}: this conversation was changed elsewhere (another tab or window). It was read again; your unsaved edits and words are kept — check it and try again.`);
        await reread(id, `${what}.`);
      } else if (id && RELOAD.has(code)) {
        setProblem({ text: `${what}: ${(e as ApiError).message}` });
        await reread(id, `${what}: ${(e as ApiError).message}`);
        if (RELOAD_CATALOG.has(code)) reloadCatalog();
      } else if (code === STALE_GENERATION) {
        setProblem({ text: `${what}: the task forces of this project changed elsewhere. They are read again; try again once they are (your words and edits are kept).` });
        reloadCatalog();
        if (id) await reread(id, `${what}.`);
      } else setProblem({ text: `${what}: ${errText(e)}` });
      return false;
    } finally { running.current = false; if (alive.current) setBusy(null); }
  };

  const open = (id: string) => {
    choose(id); setProblem(null); setConflict(null); setNotice(null);
    if (thread?.id !== id) setThread(null);
    setBusy((b) => b ?? "load");
    loadThread(id).catch((e) => { if (want.current === id) setProblem({ text: `The conversation could not be read: ${errText(e)}`, retry: () => open(id) }); })
      .finally(() => { if (alive.current) setBusy((b) => (b === "load" ? null : b)); });
  };
  const newConversation = () => { choose(null); setThread(null); setProblem(null); setConflict(null); setNotice(null); };

  const forceOf = (id: string): Force | null => catalog.forces.find((f) => f.id === id) ?? null;
  const startForce = forceOf(pickedForce) ? pickedForce : forceOf(initialForceId ?? "") ? initialForceId! : catalog.forces[0]?.id ?? "";
  const start = () => run("start", null, () => post<Thread>(path, { forceId: startForce, generation: catalog.generation, agent }),
    (t) => { choose(t.id); show(t, true); setAgent({}); }, "The conversation could not start");  // the choice was for that one

  const tid = thread?.id ?? "";
  const text = texts[tid] ?? "";
  const setText = (v: string) => setTexts((all) => ({ ...all, [tid]: v }));
  const textLong = chars(text) > IDEA_LIMITS.text;
  const force = thread ? forceOf(thread.forceId) : null;
  const mode = force ? flowOf(force).mode : "manager";
  // the server says whether the team changed since the drafts were made (it is read again when the catalog changes)
  const stale = thread?.stale === true;
  // the conversation was read against task forces saved after the ones read here (or before them): its drafts may
  // name pools or checkouts this tab shows differently, so they are neither edited nor launched until both agree
  const behind = !!thread && thread.generation !== catalog.generation && !(stale && thread.generation < catalog.generation);
  const caught = useRef("");
  useEffect(() => {
    if (!behind || !thread) return;
    const k = `${thread.id}:${thread.generation}:${catalog.generation}`;
    if (caught.current === k) return;
    caught.current = k;
    if (thread.generation > catalog.generation) reloadCatalog(); else void reread(thread.id, "The task forces changed.");
  }, [behind, thread?.id, thread?.generation, catalog.generation]); // eslint-disable-line react-hooks/exhaustive-deps
  const latest = useRef({ thread, behind });
  latest.current = { thread, behind };
  const myEdits = edits[tid] ?? {};
  const myOrphans = orphans[tid] ?? [];
  const unlaunched = thread?.drafts.filter((d) => !d.mission) ?? [];

  /** Only what was sent leaves the box: words typed while it was on its way stay. */
  const sentOff = (id: string, sent: string) => setTexts((all) => {
    const cur = all[id] ?? "";
    return { ...all, [id]: cur === sent ? "" : cur.startsWith(sent) ? cur.slice(sent.length).trimStart() : cur };
  });
  const discuss = () => {
    if (!thread || !force || thread.busy || !text.trim() || textLong || busy) return;
    const id = thread.id, sent = text;
    return run("discuss", id, () => post<Thread>(`${path}/${cap(id)}`, { version: thread.version, action: "discuss", generation: catalog.generation, text: sent.trim() }),
      (t) => { sentOff(id, sent); show(t, true); }, "The message could not be sent");
  };
  const plan = async () => {
    if (!thread || !force || mode === "workflow" || thread.busy || teamDirty || textLong || busy || (!text.trim() && !thread.messages.length)) return;
    const id = thread.id, sent = text;
    const replaced = unlaunched.map((d) => d.id);
    if (replaced.length) {
      const edited = unlaunched.filter((d) => myEdits[d.id]).length;
      if (!await confirmAction({ title: "Replace the unlaunched drafts?", confirmLabel: "Replace drafts", danger: true,
        message: `The agent drafts new missions for the team as it is now. The ${plural(replaced.length, "draft")} not launched yet ${replaced.length === 1 ? "is" : "are"} replaced${edited ? `, with your unsaved edits to ${edited} of them` : ""}. Launched missions and the conversation are kept.` })) return;
    }
    return run("plan", id, () => post<Thread>(`${path}/${cap(id)}`, { version: thread.version, action: "plan", generation: catalog.generation, ...(sent.trim() ? { text: sent.trim() } : {}) }),
      (t) => {
        sentOff(id, sent);
        // you agreed to replace these drafts: their edits go with them (no orphans)
        setEdits((all) => { const mine = { ...(all[id] ?? {}) }; for (const d of replaced) delete mine[d]; return { ...all, [id]: mine }; });
        show(t, true);
        const k = t.drafts.filter((d) => !d.mission).length;
        setNotice(`The agent drafted ${plural(k, "mission")}. Review, edit and save each, then launch the ones you want.`);
      }, "The missions could not be drafted");
  };
  /** Edit a draft; the saved draft the first edit was made on is kept as its base. */
  const editDraft = (d: IdeaDraft, e: Snap) => setEdits((all) => {
    const mine = { ...(all[tid] ?? {}) };
    const base = mine[d.id]?.base ?? snapOf(d);
    if (sameAs(e, d) && sameAs(base, d)) delete mine[d.id]; else mine[d.id] = { objective: e.objective, tasks: e.tasks, base };
    return { ...all, [tid]: mine };
  });
  const revert = (d: IdeaDraft) => setEdits((all) => { const mine = { ...(all[tid] ?? {}) }; delete mine[d.id]; return { ...all, [tid]: mine }; });
  /** The saved draft changed elsewhere: keep your edits and save them over it (your choice), taking it as the base. */
  const keepMine = (d: IdeaDraft) => setEdits((all) => {
    const mine = { ...(all[tid] ?? {}) };
    if (mine[d.id]) mine[d.id] = { ...mine[d.id], base: snapOf(d) };
    return { ...all, [tid]: mine };
  });
  const discardStale = async (d: IdeaDraft) => {
    if (!await confirmAction({ title: "Discard these edits?", confirmLabel: "Discard edits", danger: true,
      message: "The team changed, so this draft cannot be saved any more. Your unsaved edits to it are removed; copy them first to reuse them." })) return;
    revert(d);
  };
  const remove = async () => {
    if (!thread || busy) return;
    const id = thread.id;
    const edited = Object.keys(myEdits).length + myOrphans.length;
    const launchedCount = thread.drafts.filter((d) => d.mission).length;
    const unsent = text.trim() !== "";
    const lose = [unsent ? "your unsent message" : "", edited ? `your unsaved edits to ${plural(edited, "draft")}` : ""].filter(Boolean).join(" and ");
    if (!await confirmAction({ title: "Delete this conversation?", confirmLabel: "Delete conversation", danger: true,
      message: `“${thread.title || "Untitled conversation"}” is deleted for good: its ${plural(thread.messages.length, "message")} and ${plural(unlaunched.length, "unlaunched draft")}${lose ? `, with ${lose},` : ""} cannot be brought back. ${launchedCount ? `The ${plural(launchedCount, "mission")} launched from it ${launchedCount === 1 ? "stays" : "stay"} on the Board.` : "No mission was launched from it."}` })) return;
    return run("delete", id, () => post<{ deleted: string }>(`${path}/${cap(id)}`, { version: thread.version, action: "delete" }),
      () => {
        deleted.current.add(id);
        listEpoch.current++;
        seen.current.delete(id);
        setEdits((all) => { const { [id]: _e, ...rest } = all; return rest; });
        setOrphans((all) => { const { [id]: _o, ...rest } = all; return rest; });
        setTexts((all) => { const { [id]: _t, ...rest } = all; return rest; });
        setStatus((st) => st && { ...st, threads: st.threads.filter((r) => r.id !== id) });
        if (want.current === id) { choose(null); setThread(null); }
        setNotice("Conversation deleted. Missions launched from it are kept.");
      }, "The conversation could not be deleted");
  };
  const dropOrphan = async (o: Orphan) => {
    if (!await confirmAction({ title: "Discard these edits?", confirmLabel: "Discard edits", danger: true,
      message: "The unsaved copy of this draft is removed. Copy it first if you want to reuse its objective or tasks." })) return;
    setOrphans((all) => ({ ...all, [tid]: (all[tid] ?? []).filter((x) => x.key !== o.key) }));
  };
  const save = (d: IdeaDraft) => {
    const e = myEdits[d.id];
    if (!thread || !e || behind) return;
    const id = thread.id;
    return run("save", id, () => post<Thread>(`${path}/${cap(id)}`, { version: thread.version, action: "save", draft: d.id, objective: e.objective.trim(), tasks: cleanTasks(e.tasks) }),
      (t) => {
        // edits made while saving stay unsaved
        setEdits((all) => { const mine = { ...(all[id] ?? {}) }; if (mine[d.id] === e) delete mine[d.id]; return { ...all, [id]: mine }; });
        show(t, true); setNotice("Draft saved.");
      }, "The draft could not be saved");
  };
  const launch = async (d: IdeaDraft) => {
    if (!thread || !force || busy || behind) return;
    if (!await confirmAction({ title: "Launch this mission?", confirmLabel: "Launch mission", danger: false,
      message: `${force.name} starts working on “${d.objective.slice(0, 200)}${d.objective.length > 200 ? "…" : ""}” with the ${plural(d.tasks.length, "saved task")}. A draft is launched once.` })) return;
    const id = thread.id, version = thread.version;
    // the conversation or the task forces changed while you were confirming: what you confirmed is not what is shown
    const now = latest.current;
    if (!alive.current || now.thread?.id !== id || now.thread.version !== version || now.thread.stale || now.behind) {
      if (alive.current) setNotice("The conversation or its task force changed while you were confirming. Check the draft and launch it again.");
      return;
    }
    return run("launch", id, () => post<Thread & { mission?: string }>(`${path}/${cap(id)}`, { version, action: "launch", draft: d.id }),
      (t) => { show(t, true); refreshMissions(); setNotice("Mission launched. Open it from its draft to follow it."); }, "The mission could not be launched");
  };

  const rows = status?.threads ?? [];
  // conversations with local words or edits that the list does not show: deleted elsewhere, or not in the list read
  const localRows = [...new Set([...Object.keys(edits), ...Object.keys(orphans), ...Object.keys(texts)])]
    .filter((id) => id && hasLocal(id) && !rows.some((r) => r.id === id))
    .map((id) => gone[id] ?? known.current.get(id) ?? { id, title: "A conversation not in the list", forceId: "", provider: "", model: "", variant: "", updated: 0 });
  const goneId = selected && gone[selected] && !thread ? selected : null;
  const forceName = (id: string) => forceOf(id)?.name ?? "a task force that is gone";
  const discardLocal = async (id: string) => {
    if (!await confirmAction({ title: "Discard your unsent words and edits?", confirmLabel: "Discard", danger: true,
      message: "The conversation they belong to was deleted. Your unsent words and unsaved draft edits kept here are removed for good; copy them first to reuse them." })) return;
    setEdits((all) => { const { [id]: _e, ...rest } = all; return rest; });
    setOrphans((all) => { const { [id]: _o, ...rest } = all; return rest; });
    setTexts((all) => { const { [id]: _t, ...rest } = all; return rest; });
    setGone((g) => { const { [id]: _g, ...rest } = g; return rest; });
    if (want.current === id) choose(null);
    setNotice(null);
  };
  const pick = (id: string) => {
    if (gone[id]) { choose(id); setThread(null); setProblem(null); setConflict(null); setNotice(null); return; }
    open(id);
  };
  const rowButton = (r: Row, local: boolean) => <li key={r.id}><button type="button" className={`fidea-thread${r.id === (tid || goneId) ? " active" : ""}${gone[r.id] ? " gone" : ""}`}
    aria-current={r.id === (tid || goneId) ? "true" : undefined} disabled={!!busy} onClick={() => pick(r.id)}
    data-testid="fi-idea-thread" data-id={r.id} data-force={r.forceId} data-gone={gone[r.id] ? "true" : "false"} data-local={local ? "true" : "false"}>
    <span className="fidea-thread-title">{r.title || "Untitled conversation"}</span>
    {gone[r.id] ? <span className="small warn">deleted elsewhere · your words and edits are kept</span>
      : <span className="small muted">{r.forceId ? forceName(r.forceId) : ""}{r.updated ? ` · ${timeAgo(new Date(r.updated * 1000).toISOString())}` : ""}</span>}
    {hasLocal(r.id) && !gone[r.id] && <span className="small warn">unsaved</span>}
  </button></li>;
  const sidebar = (
    <aside className="fidea-side" aria-label="Mission idea conversations">
      <button type="button" className="btn small" onClick={newConversation} disabled={!!busy || (thread === null && selected === null)} data-testid="fi-idea-new">+ New conversation</button>
      {rows.length || localRows.length ? <ul className="fidea-threads" data-testid="fi-idea-threads">
        {rows.map((r) => rowButton(r, false))}
        {localRows.map((r) => rowButton(r, true))}
      </ul> : <p className="small muted">No conversations yet.</p>}
    </aside>
  );

  const state = !status ? "loading" : thread ? "thread" : goneId ? "gone" : !status.available ? "unavailable" : "start";
  const banners = <>
    {problem && <div className="banner warn small fidea-banner" role="alert" data-testid="fi-idea-error">
      <span>{problem.text}</span><span className="spacer" />
      {problem.retry && <button type="button" className="btn small" onClick={() => { const r = problem.retry; setProblem(null); r?.(); }} data-testid="fi-idea-error-retry">Try again</button>}
      <button type="button" className="btn small" onClick={() => setProblem(null)} data-testid="fi-idea-error-dismiss">Dismiss</button>
    </div>}
    {conflict && <div className="banner warn small fidea-banner" role="alert" data-testid="fi-idea-conflict"><span>{conflict}</span><span className="spacer" />
      <button type="button" className="btn small" onClick={() => setConflict(null)} data-testid="fi-idea-conflict-dismiss">Dismiss</button></div>}
    {notice && <div className="small muted fidea-notice" role="status" data-testid="fi-idea-notice">{notice}</div>}
  </>;

  let main: React.ReactNode;
  if (!status) main = <p className="small muted">{problem ? "" : "Loading…"}</p>;
  else if (goneId) {
    main = <GoneView row={gone[goneId]} text={texts[goneId] ?? ""} edits={Object.values(edits[goneId] ?? {})} orphans={orphans[goneId] ?? []}
      force={forceOf(gone[goneId].forceId)} onDiscard={() => void discardLocal(goneId)} />;
  } else if (!thread) {
    main = selected ? <p className="small muted">Opening the conversation…</p> : (
      <form className="fidea-start" data-testid="fi-idea-start-form" onSubmit={(e) => { e.preventDefault(); if (startForce && chosen.ok && !busy) void start(); }}>
        <strong>Talk through a mission with an agent</strong>
        {(() => {
          const f = forceOf(startForce);
          const k = f ? flowOf(f).mode : "manager";
          return <p className="small muted" data-testid="fi-idea-intro" data-mode={k}>Discuss what you want done with one of this host&apos;s agent CLIs.{" "}
            {k === "workflow" ? <>When it is clear, launch the objective from <b>Launch a mission</b>: this team runs its fixed workflow, so there is no plan to draft here.</>
              : k === "hybrid" ? <>When it is clear, choose <b>Draft missions</b>: the agent proposes one or more missions, each with an objective and tasks within the
                team&apos;s stages. You edit and save each draft, and only you launch it — once.</>
              : <>When it is clear, choose <b>Draft missions</b>: the agent proposes one or more missions, each with an objective and a detailed task graph for the
                team&apos;s pools. You edit and save each draft, and only you launch it — once.</>}</p>;
        })()}
        {!status.available ? <div className="small error-text" role="alert" data-testid="fi-idea-unavailable">Mission ideas are unavailable: {status.reason}{rows.length ? " Earlier conversations stay readable on the left." : ""}</div>
          : !catalog.forces.length ? <div className="small muted" data-testid="fi-idea-no-teams">This project has no saved task force yet. Make and save one under Task forces, then come back to plan its missions.{rows.length ? " Earlier conversations stay available on the left." : ""}</div>
            : <>
              <div className="fidea-row">
                <label className="small">Team{" "}
                  <select value={startForce} onChange={(e) => setPickedForce(e.target.value)} disabled={!!busy} data-testid="fi-idea-force" aria-label="Task force to plan for">
                    {catalog.forces.map((f) => <option key={f.id} value={f.id}>{f.name} (v{f.version})</option>)}
                  </select>
                </label>
                <span className="small">Answered by</span>
                <AgentPicker feature="studio" value={agent} onChange={setAgent} disabled={!!busy} />
                <button className="btn small primary" disabled={!startForce || !chosen.ok || !!busy || teamDirty} data-testid="fi-idea-start">{busy === "start" ? "Starting…" : "Start"}</button>
              </div>
              {(() => {
                const f = forceOf(startForce);
                const k = f ? flowOf(f).mode : "manager";
                return k === "manager" ? null : <p className="small muted" data-testid="fi-idea-start-mode" data-mode={k}>
                  {MODE_LABEL[k]}: {k === "workflow" ? "you can discuss the objective here; there is no plan to draft, so the mission is launched from Launch a mission and runs the team's stages as defined."
                    : "the agent drafts tasks within the team's stages; the stages and their gates are fixed."}</p>;
              })()}
              {teamDirty && <p className="small warn" data-testid="fi-idea-team-dirty">The task forces have unsaved edits in Task forces: save or discard them first.</p>}
              {chosen.problem && <p className="small muted" data-testid="fi-idea-agent-problem">{chosen.problem}</p>}
              {chosen.ok && !!status.behaviour[chosen.provider] && <p className="small muted" data-testid="fi-idea-behaviour">{String(status.behaviour[chosen.provider])}</p>}
              <p className="small muted">By starting, you opt in to sending each message you send — with the conversation so far and the team&apos;s organisation — to the agent CLI you choose, on this host. The conversation is kept in this project.</p>
            </>}
      </form>
    );
  } else {
    const t = thread;
    const answering = !!t.busy && !busy;
    const planBlock = teamDirty ? "Save or discard the task force edits first." : behind ? "The task forces are being read again." : !force ? "The team of this conversation is gone."
      : mode === "workflow" ? "This team follows a fixed workflow: launch the objective from the Launch tab." : null;
    main = <div className="fidea-view">
      <div className="fidea-who small" data-testid="fi-idea-who" data-generation={t.generation} data-catalog={catalog.generation}>
        <span><b>{t.title || "Untitled conversation"}</b> · team <b>{force?.name ?? "gone"}</b> · answered by {answeringWith(t)}{t.instructions ? <span title={t.instructions} data-testid="fi-idea-instructions"> · with your instructions</span> : null}</span>
        <span className="spacer" />
        <button type="button" className="btn small danger" onClick={() => void remove()} disabled={!!busy || answering} data-testid="fi-idea-delete"
          title="Delete this conversation and its unlaunched drafts (launched missions are kept)">Delete conversation…</button>
      </div>
      {behind && <div className="banner warn small fidea-banner" role="status" data-testid="fi-idea-catalog-behind">
        <span>The task forces were saved elsewhere (another tab or window) since this tab read them. They are read again; until then the drafts are shown read-only and cannot be saved or launched (your edits are kept).</span>
        <span className="spacer" />
        <button type="button" className="btn small" onClick={() => { caught.current = ""; if (t.generation > catalog.generation) reloadCatalog(); else void reread(t.id, "The task forces changed."); }}
          data-testid="fi-idea-catalog-reload">Read again</button>
      </div>}
      {force && mode === "workflow" && <div className="banner small fidea-banner fidea-flow" role="note" data-testid="fi-idea-workflow">
        <span><b>{MODE_LABEL.workflow}.</b> {force.name} runs the {plural(flowOf(force).stages.length, "stage")} its team workflow defines, so there is no plan to draft here.
          Talk the objective through, then launch it from <b>Launch a mission</b>.{t.drafts.some((d) => !d.mission) ? " The drafts below were made before; they stay readable but cannot be saved or launched." : ""}</span>
        <span className="spacer" />
        {openLaunch ? <button type="button" className="btn small" onClick={() => openLaunch(force.id)} disabled={!!busy} data-testid="fi-idea-open-launch">Launch a mission…</button> : null}
      </div>}
      {force && mode === "hybrid" && <div className="banner small fidea-banner fidea-flow" role="note" data-testid="fi-idea-hybrid">
        <span><b>{MODE_LABEL.hybrid}.</b> Drafts plan one or more tasks inside each of the team&apos;s {plural(flowOf(force).stages.length, "stage")}: every task keeps its stage,
          its pool and any pinned worker or Git target; the stages, their order and their gates stay as the team defines them.</span>
      </div>}
      {!force && !behind && <div className="banner warn small fidea-banner" role="alert" data-testid="fi-idea-team-gone">The task force of this conversation is no longer in the project. The conversation and its drafts stay readable; nothing can be drafted or launched for it.</div>}
      {force && !behind && stale && mode !== "workflow" && unlaunched.length > 0 && <div className="banner warn small fidea-banner" role="alert" data-testid="fi-idea-stale">
        <span>The team changed since these drafts were made, so they cannot be launched. Draft them again for the team as it is now (launched missions are kept).</span>
        <span className="spacer" />
        <button type="button" className="btn small" onClick={() => void plan()} disabled={!!busy || !!planBlock || answering || textLong} data-testid="fi-idea-replan">Draft again</button>
      </div>}
      {teamDirty && <div className="banner warn small fidea-banner" role="alert" data-testid="fi-idea-team-dirty">The task forces have unsaved edits in Task forces. Save or discard them before drafting or launching, so missions run the team you see.</div>}
      {answering && <div className="banner small fidea-banner" role="status" data-testid="fi-idea-remote-busy">
        <span>The agent is answering this conversation elsewhere (another tab or window).</span><span className="spacer" />
        <button type="button" className="btn small" onClick={() => open(t.id)} data-testid="fi-idea-reload">Check again</button>
      </div>}
      <div className="fidea-log" ref={log} data-testid="fi-idea-log" aria-label="Conversation">
        {!t.messages.length && <p className="small muted" data-testid="fi-idea-empty-log">Say what you want the team to achieve: the goal, constraints and what done looks like. The agent answers and asks about what is unclear.</p>}
        {t.messages.map((m, i) => <div key={i} className={`fidea-msg ${m.role}`} data-testid="fi-idea-msg" data-role={m.role}>
          <b className="small">{m.role === "user" ? "You" : "Agent"}</b>
          <div className="fidea-pre" data-testid="fi-idea-msg-text">{m.text}</div>
          {m.role === "assistant" && m.agent && <div className="small muted" data-testid="fi-idea-answered-with">Answered with <AgentReceipt config={m.agent} /></div>}
        </div>)}
        {(busy === "discuss" || busy === "plan") && <div className="fidea-msg assistant small muted" role="status" data-testid="fi-idea-waiting">{busy === "plan" ? "The agent is drafting missions…" : "The agent is answering…"}</div>}
      </div>
      <form className="fidea-compose" onSubmit={(e) => { e.preventDefault(); void discuss(); }}>
        <textarea rows={3} value={text} onChange={(e) => setText(e.target.value)} disabled={busy === "discuss" || busy === "plan" || busy === "delete"} aria-label="Message to the agent" data-testid="fi-idea-text"
          aria-invalid={textLong || undefined}
          placeholder={t.messages.length ? (mode === "workflow" ? "Reply or add details…" : "Reply, add details, or say what the drafts should change…") : "e.g. Add CSV export to the reports page, with tests and docs."}
          onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); void discuss(); } }} />
        {textLong && <span className="small error-text" role="alert" data-testid="fi-idea-text-limit">A message is text of at most {n8} characters (now {chars(text).toLocaleString("en")}).</span>}
        <div className="fidea-row">
          <button className="btn small" disabled={!!busy || answering || !force || !text.trim() || textLong} data-testid="fi-idea-discuss" title="Send this message; the agent answers (no drafts yet). Ctrl+Enter">Send</button>
          {mode !== "workflow" && <button type="button" className="btn small primary" disabled={!!busy || answering || !!planBlock || textLong || (!text.trim() && !t.messages.length)} onClick={() => void plan()} data-testid="fi-idea-plan"
            title={planBlock ?? "Ask the agent for mission drafts from this conversation (with this message, if any). Unlaunched drafts are replaced."}>Draft missions</button>}
          {planBlock && <span className="small muted">{planBlock}</span>}
          {!force && text !== "" && <>
            <button type="button" className="btn small" onClick={() => void writeClipboard(text).then((ok) => setNotice(ok ? "Your words were copied." : "Couldn’t copy your words."))} data-testid="fi-idea-text-copy">Copy my words</button>
            <button type="button" className="btn small" onClick={() => setText("")} disabled={!!busy} data-testid="fi-idea-text-clear">Clear</button>
          </>}
        </div>
      </form>
      <section className="fidea-drafts" aria-label="Mission drafts" data-testid="fi-idea-drafts">
        <strong>Mission drafts</strong>
        {!t.drafts.length && !myOrphans.length && <p className="small muted" data-testid="fi-idea-drafts-empty">{mode === "workflow"
          ? "This team has no drafts: when the objective is clear, launch it from Launch a mission." : "No drafts yet. When the idea is clear, choose Draft missions."}</p>}
        {t.drafts.map((d, n) => <DraftCard key={d.id} n={n + 1} draft={d} edit={myEdits[d.id]} force={force} stale={stale} behind={behind} teamDirty={teamDirty} busy={!!busy || answering}
          onEdit={(e) => editDraft(d, e)} onRevert={() => revert(d)} onKeepMine={() => keepMine(d)} onDiscardStale={() => void discardStale(d)} onSave={() => void save(d)} onLaunch={() => void launch(d)} openMission={openMission}
          openLaunch={openLaunch && force ? () => openLaunch(force.id) : undefined} />)}
        {myOrphans.map((o) => <OrphanCard key={o.key} o={o} force={force} openMission={openMission} onDiscard={() => void dropOrphan(o)} />)}
      </section>
    </div>;
  }

  return (
    <div className="fidea" data-testid="fi-idea" data-state={state} data-busy={busy ? "true" : "false"} data-thread={tid}>
      {sidebar}
      <div className="fidea-main">{banners}{main}</div>
    </div>
  );
}

/** The list a read answered, with the rows a change answered meanwhile when they are newer. */
function combineRows(mine: Row[], read: Row[]): Row[] {
  const by = new Map(read.map((r) => [r.id, r]));
  for (const r of mine) { const o = by.get(r.id); if (!o || o.updated < r.updated) by.set(r.id, r); }
  return [...by.values()].sort((a, b) => b.updated - a.updated);
}

function DraftCard({ n, draft, edit, force, stale, behind, teamDirty, busy, onEdit, onRevert, onKeepMine, onDiscardStale, onSave, onLaunch, openMission, openLaunch }: {
  n: number; draft: IdeaDraft; edit?: Edit; force: Force | null; stale: boolean; behind: boolean; teamDirty: boolean; busy: boolean;
  onEdit: (e: Snap) => void; onRevert: () => void; onKeepMine: () => void; onDiscardStale: () => void; onSave: () => void; onLaunch: () => void;
  openMission: (id: string) => void;
  /** open the Launch tab for the draft's team (a fixed workflow launches there) */
  openLaunch?: () => void;
}) {
  const launched = !!draft.mission;
  const mode = force ? flowOf(force).mode : "manager";
  // a fixed workflow has no plan to draft: a draft made before the team switched to it is only read (and copied)
  const fixed = mode === "workflow";
  const cur: Snap = edit ?? snapOf(draft);
  // a stale draft cannot be saved or launched: it is shown read-only (your edits too, to copy) until drafted again
  // while the task forces here are older or newer than the conversation's, it is read-only too (see `behind`)
  const editable = !launched && !!force && !stale && !behind && !fixed;
  // the saved draft changed elsewhere since you started editing: choose before saving
  const remote = !!edit && !sameAs(edit.base, draft);
  const issues = force && editable ? validatePlan(cur.tasks, force) : [];
  const objectiveIssue = !editable ? null : !cur.objective.trim() ? "Write the objective."
    : chars(cur.objective) > IDEA_LIMITS.objective ? `The objective is text of at most ${n16} characters (now ${chars(cur.objective).toLocaleString("en")}).` : null;
  const problems = issues.length + (objectiveIssue ? 1 : 0);
  const savedBad = !!force && !launched && !behind && (validatePlan(draft.tasks, force).length > 0 || !draft.objective.trim() || chars(draft.objective) > IDEA_LIMITS.objective);
  const why = launched ? null : behind ? "The task forces are being read again (they were saved elsewhere)." : !force ? "Its team is gone."
    : fixed ? "Its team now runs a fixed workflow: this draft cannot be saved or launched; launch the objective from Launch a mission." : stale ? "The team changed since this draft was made: draft again."
    : teamDirty ? "Save or discard the task force edits first." : edit ? "Save your edits first (the saved draft is what launches)."
      : savedBad ? "The saved draft has problems: fix and save it." : null;
  const state = launched ? "launched" : behind ? "behind" : !force ? "blocked" : fixed ? "fixed" : stale ? "stale" : remote ? "remote-changed" : edit ? "edited" : teamDirty ? "blocked" : "saved";
  const [copied, setCopied] = useState<null | boolean>(null);
  const copy = async () => setCopied(await writeClipboard(JSON.stringify({ objective: cur.objective, tasks: cleanTasks(cur.tasks) }, null, 2)));
  return (
    <article className={`fidea-draft s-${state}`} data-testid="fi-idea-draft" data-id={draft.id} data-state={state} aria-label={`Draft ${n}`}>
      <div className="fidea-row fidea-draft-head">
        <b>Draft {n}</b>
        {launched && <span className="small fidea-launched" data-testid="fi-idea-launched">launched</span>}
        {stale && !launched && !behind && <span className="small warn" data-testid="fi-idea-draft-stale">made for an earlier team</span>}
        {edit && <span className="small warn" data-testid="fi-idea-unsaved">unsaved edits</span>}
        <span className="small muted">{plural(cur.tasks.length, "task")}</span>
      </div>
      {remote && editable && <div className="banner warn small fidea-banner" role="alert" data-testid="fi-idea-remote-changed">
        <span>This draft was saved elsewhere after you started editing it. Choose what to keep before saving.</span>
        <details className="fidea-remote"><summary>The draft as saved now</summary>
          <div className="fidea-pre" data-testid="fi-idea-remote-objective">{draft.objective}</div>
          <TaskView tasks={draft.tasks} force={force} />
        </details>
        <span className="spacer" />
        <button type="button" className="btn small" onClick={onKeepMine} disabled={busy} data-testid="fi-idea-keep-mine" title="Keep your edits; Save then replaces the version saved elsewhere">Keep my edits</button>
        <button type="button" className="btn small" onClick={onRevert} disabled={busy} data-testid="fi-idea-take-saved" title="Drop your edits and use the version saved elsewhere">Use the saved version</button>
      </div>}
      {editable && force ? <>
        <label className="tf-field"><span>Objective</span>
          <textarea rows={3} value={cur.objective} disabled={busy} onChange={(e) => onEdit({ ...cur, objective: e.target.value })} aria-invalid={!!objectiveIssue || undefined} data-testid="fi-idea-objective" />
          {objectiveIssue && <span className="small error-text" data-testid="fi-idea-objective-error">{objectiveIssue}</span>}
        </label>
        <fieldset className="fidea-plan" disabled={busy}>
          <legend className="small">Task graph</legend>
          {mode === "hybrid" ? <StageCoverage tasks={cur.tasks} force={force} /> : null}
          <PlanEditor force={force} tasks={cur.tasks} onChange={(tasks) => onEdit({ ...cur, tasks })} issues={issues} />
        </fieldset>
        {problems > 0 && <div className="small error-text" data-testid="fi-idea-draft-issues" data-count={problems}>{plural(problems, "problem")} to fix before saving.</div>}
        <div className="fidea-row">
          <button type="button" className="btn small" onClick={onSave} disabled={busy || !edit || problems > 0 || remote} data-testid="fi-idea-save"
            title={remote ? "Choose Keep my edits or Use the saved version first" : undefined}>Save draft</button>
          <button type="button" className="btn small" onClick={onRevert} disabled={busy || !edit} data-testid="fi-idea-revert">Discard edits</button>
          <button type="button" className="btn small primary" onClick={onLaunch} disabled={busy || !!why} data-testid="fi-idea-launch">Launch mission…</button>
          {why && <span className="small muted" data-testid="fi-idea-launch-hint">{why}</span>}
        </div>
      </> : <>
        <div className="fidea-pre" data-testid="fi-idea-objective-view">{cur.objective}</div>
        <TaskView tasks={cur.tasks} force={force} />
        {launched ? <div className="fidea-row small">
          <span className="muted">Launched as a mission; this draft can no longer change.</span>
          <button type="button" className="btn small" onClick={() => openMission(draft.mission!)} data-testid="fi-idea-open-mission" data-mission={draft.mission}>Open mission</button>
        </div> : <div className="fidea-row small">
          {why && <span className="muted" data-testid="fi-idea-launch-hint">{why}</span>}
          {fixed && openLaunch ? <button type="button" className="btn small" onClick={openLaunch} disabled={busy} data-testid="fi-idea-draft-open-launch">Launch a mission…</button> : null}
          <button type="button" className="btn small" onClick={() => void copy()} data-testid="fi-idea-copy">Copy as JSON</button>
          {edit && !behind && <button type="button" className="btn small danger" onClick={onDiscardStale} disabled={busy} data-testid="fi-idea-revert">Discard edits…</button>}
          {copied !== null && <span className={copied ? "muted" : "error-text"} role="status">{copied ? "Copied." : "Couldn’t copy."}</span>}
        </div>}
      </>}
    </article>
  );
}

/** What was left here of a conversation deleted elsewhere: unsent words and unsaved edits, to copy, then discard. */
function GoneView({ row, text, edits, orphans, force, onDiscard }: { row: Row; text: string; edits: Edit[]; orphans: Orphan[]; force: Force | null; onDiscard: () => void }) {
  const [copied, setCopied] = useState<string | null>(null);
  const copy = async (what: string, v: string) => setCopied((await writeClipboard(v)) ? `${what} copied.` : "Couldn’t copy.");
  const all: Snap[] = [...edits, ...orphans.map((o) => o.edit)];
  return (
    <section className="fidea-view" data-testid="fi-idea-gone" data-thread={row.id} aria-label="A conversation deleted elsewhere">
      <div className="banner warn small fidea-banner" role="alert"><span><b>{row.title || "Untitled conversation"}</b> was deleted elsewhere (another tab or window).
        Missions launched from it are kept on the Board. What you had not sent or saved is kept below until you discard it.</span></div>
      {text.trim() !== "" && <div className="fidea-draft s-orphan">
        <b className="small">Your unsent words</b>
        <div className="fidea-pre" data-testid="fi-idea-gone-text">{text}</div>
        <div className="fidea-row"><button type="button" className="btn small" onClick={() => void copy("Your words", text)} data-testid="fi-idea-gone-copy-text">Copy my words</button></div>
      </div>}
      {all.map((e, i) => <div key={i} className="fidea-draft s-orphan" data-testid="fi-idea-gone-draft">
        <b className="small">Your unsaved draft edits</b>
        <div className="fidea-pre">{e.objective}</div>
        <TaskView tasks={e.tasks} force={force} />
        <div className="fidea-row"><button type="button" className="btn small" onClick={() => void copy("The draft", JSON.stringify({ objective: e.objective, tasks: cleanTasks(e.tasks) }, null, 2))} data-testid="fi-idea-gone-copy">Copy as JSON</button></div>
      </div>)}
      <div className="fidea-row">
        <button type="button" className="btn small danger" onClick={onDiscard} data-testid="fi-idea-gone-discard">Discard all of it…</button>
        {copied && <span className="small muted" role="status">{copied}</span>}
      </div>
    </section>
  );
}

/** Edits of a draft replaced or launched elsewhere: read-only, to copy from, until discarded. */
function OrphanCard({ o, force, openMission, onDiscard }: { o: Orphan; force: Force | null; openMission: (id: string) => void; onDiscard: () => void }) {
  const [copied, setCopied] = useState<null | "objective" | "all" | "failed">(null);
  const copy = async (what: "objective" | "all") => {
    const ok = await writeClipboard(what === "objective" ? o.edit.objective : JSON.stringify({ objective: o.edit.objective, tasks: cleanTasks(o.edit.tasks) }, null, 2));
    setCopied(ok ? what : "failed");
  };
  return (
    <article className="fidea-draft s-orphan" data-testid="fi-idea-orphan" data-draft={o.draft} data-why={o.why} aria-label="Unsaved edits of a draft that changed elsewhere">
      <div className="fidea-row fidea-draft-head">
        <b>Your unsaved edits</b>
        <span className="small warn">{o.why === "launched" ? "this draft was launched elsewhere, as it was saved" : "this draft was replaced elsewhere"}</span>
      </div>
      <div className="fidea-pre">{o.edit.objective}</div>
      <TaskView tasks={o.edit.tasks} force={force} />
      <div className="fidea-row small">
        <button type="button" className="btn small" onClick={() => void copy("objective")} data-testid="fi-idea-orphan-copy-objective">Copy objective</button>
        <button type="button" className="btn small" onClick={() => void copy("all")} data-testid="fi-idea-orphan-copy">Copy as JSON</button>
        {o.mission && <button type="button" className="btn small" onClick={() => openMission(o.mission!)} data-testid="fi-idea-orphan-mission">Open the launched mission</button>}
        <button type="button" className="btn small danger" onClick={onDiscard} data-testid="fi-idea-orphan-discard">Discard…</button>
        {copied && <span className={copied === "failed" ? "error-text" : "muted"} role="status">{copied === "failed" ? "Couldn’t copy." : "Copied."}</span>}
      </div>
    </article>
  );
}

/** How a hybrid draft covers the team's stages: each needs at least one task (the plan check names the problems). */
function StageCoverage({ tasks, force }: { tasks: Spec[]; force: Force }) {
  const stages = flowOf(force).stages;
  const loose = tasks.filter((t) => !t.stage || !stages.some((s) => s.id === t.stage)).length;
  return (
    <div className="fidea-coverage small" data-testid="fi-idea-stage-coverage">
      <ol className="fidea-stages">
        {stages.map((s) => {
          const n = tasks.filter((t) => t.stage === s.id).length;
          return <li key={s.id} data-testid="fi-idea-stage" data-stage={s.id} data-count={n} data-ok={n > 0 ? "true" : "false"}>
            <code>{s.id}</code> {s.title} <span className={n ? "muted" : "warn"}>· {n ? plural(n, "task") : "no task yet"}</span>
            {s.approval ? <span className="muted"> · your approval</span> : null}
          </li>;
        })}
      </ol>
      {loose ? <span className="warn" data-testid="fi-idea-stage-missing">{plural(loose, "task")} without a stage of this team.</span> : null}
      <span className="muted">Tasks wait for every task of the stages before theirs (added when the mission starts).</span>
    </div>
  );
}

function TaskView({ tasks, force }: { tasks: Spec[]; force: Force | null }) {
  const poolName = (id: string) => force?.pools.find((p) => p.id === id)?.name ?? id;
  const structured = !!force && flowOf(force).structured;
  return (
    <ol className="fidea-tasks" data-testid="fi-idea-tasks-view">
      {tasks.map((t, i) => <li key={`${i}:${t.id}`} data-testid="fi-idea-task-view" data-id={t.id} data-stage={t.stage}>
        <div><code className="small">{t.id}</code> <span className="small muted">{structured || t.stage ? `· stage ${t.stage ?? "none"} ` : ""}· {poolName(t.pool)}{t.worker ? ` · ${t.worker}` : ""}{t.target ? ` · in ${t.target}` : ""}{t.dependsOn.length ? ` · after ${t.dependsOn.join(", ")}` : ""}</span></div>
        <div className="fidea-pre">{t.title}</div>
        {t.criteria && <div className="small muted fidea-pre">Done when: {t.criteria}</div>}
      </li>)}
    </ol>
  );
}

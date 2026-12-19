/** Engineering: the owner's top-level workspace from backlog to reviewed change. The Engineering API is answered by
 * a fake held in each test (page.route): no GitHub, agent or Git call happens, and every test makes its own state. */
import { expect, test, Page, Route } from "@playwright/test";
import { createHash } from "node:crypto";
import { nextStep } from "../../frontend/src/components/engineeringNotices";
import type { Item, Repo } from "../../frontend/src/components/engineeringApi";

test.beforeEach(async ({ page }) => {
  const state: Json = {};
  await page.route("**/api/v1/ui-state**", async (route) => {
    if (route.request().method() === "PUT") Object.assign(state, route.request().postDataJSON().state);
    await route.fulfill({ json: { state } });
  });
});

async function login(page: Page) {
  await page.goto("/");
  await page.getByTestId("login-github").click();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
}

type Json = Record<string, any>;
const repo = (over: Json = {}): Json => ({
  id: "r1", slug: "acme/widgets", path: "/srv/widgets", base: "main", studio_store: "", project_id: "", team_id: "", setup: "", mode: "assisted",
  paused: false, concurrency: 1, max_attempts: 3, token_limit: 0, labels: [], auto_sync: false, error: "", synced_at: "", ...over,
});
const SHA = "abc".padEnd(40, "1"), BASE = "b".repeat(40), OTHER = "def".padEnd(40, "2");
const item = (over: Json = {}): Json => ({
  revision_instructions: "", marker: "<!-- server marker -->", candidates: [], feedback_oversized: 0,
  launching: false, publication_pending: false, abandoned_prs: [], feedback_omitted: 0, issue_closed: over.status === "closed",
  reason_code: over.status === "failed" ? "mission_failed" : over.status === "held" ? "owner_hold" : over.status === "closed" ? "issue_closed" : "",
  missions: [], run_key: "", source: "github", held_from: "", intent: "", published_sha: "", created_at: "", updated_at: "", merge_queued: false, pr_base: "",
  id: "i1", repo_id: "r1", title: "Fix the widget", body: "", number: 1, url: "https://github.com/acme/widgets/issues/1", labels: [],
  priority: "medium", depends_on: [], conflicts: [], status: "backlog", detail: "", mission_id: "", attempt: 0,
  commit: over.pr_number || over.publication_pending || over.status === "verified" ? SHA : "",
  branch: over.pr_number || over.publication_pending || over.status === "verified" ? `eng/${over.id ?? "i1"}` : "",
  base_sha: over.pr_number || over.publication_pending || over.commit || over.status === "verified" ? BASE : "",
  evidence: "", pr_number: null, pr_url: "", pr_state: "", ci: "", feedback: "", head_sha: "", approved: false, ...over,
});

interface Fake { state: Json; reads: string[]; calls: { method: string; path: string; body: any }[]; fail: Map<string, { status: number; message: string; code?: string; candidates?: Json[]; marker?: string; persisted?: Json }> }

const conditions = ["head_changed", "head_unverified", "target_changed", "pr_closed", "closed_head_changed", "merge_disputed",
  "identity_unconfirmed", "candidate_confirmation", "confirmation_pending", "github_error", "revision_read_failed", "finished_read_failed",
  "observation_changed", "observation_stale", "operation_uncertain", "merge_queued", "publication_pending", "absence_unconfirmed", "branch_only"];
function token(i: Json) {
  return i.confirmation ? createHash("sha256").update(JSON.stringify([i.id, i.attempt, i.branch, i.commit, i.confirmation])).digest("hex") : "";
}

// Project each read and mutation afresh. The simulated journal stays server-side.
function project(row: Json, r = repo()) {
  const result = admitted(row, r);
  result.actions = result.actions.filter(action => offered(row, r, action));
  const text = nextStep(result as Item, r as Repo) ?? "";
  // Check the pure notice on every simulated projection. The operation name in a progress report isn't a next step.
  const advice = text.startsWith("GitHub: ") ? text.slice(text.indexOf("Once the action")) : text;
  const steps: Json = { Refresh: "refresh", Release: "queue", Queue: "queue", Retry: "retry", Publish: "publish", Abandon: "abandon", "Release launch": "release-launch", "Mark ready": "ready", Merge: "merge", Revise: "revise", "Request revision": "revise", Hold: "hold" };
  for (const label of advice.match(/\b(?:Release launch|Mark ready|Refresh|Release|Queue|Retry|Publish|Abandon|Merge(?! pending)|Revise|Request revision|Hold)\b/g) ?? [])
    expect(result.actions, `${row.id}: ${text}`).toContain(steps[label]);
  return result;
}

// Admission still permits idempotent calls and live policy checks on direct writes.
function offered(i: Json, r: Json, action: string) {
  if (action === "queue") return i.status !== "queued";
  if (action === "hold") return i.status !== "held";
  if (action === "refresh") return i.status === "running" ? !!i.mission_id || i.attempt > 0 || i.reason_code !== "attempt_unknown"
    : i.status !== "merged" && !!(i.pr_number || i.proof || i.publication_pending || i.intent === "publish");
  if (["publish", "ready", "merge"].includes(action) && i.pr_base && i.pr_base !== r.base) return false;
  if (action === "publish") return i.pr_state !== "closed" && (i.pr_state !== "merged" || i.head_sha === i.commit);
  if (action === "merge") return i.ci === "passed" && !i.feedback && (r.mode !== "automatic" || i.approved);
  return true;
}

function admitted(row: Json, r: Json) {
  const { confirmation, proof, busy, detaching, ...i } = row;
  const actions: string[] = [];
  const attempts_left = Math.max(0, Math.min(20, r.max_attempts) - i.attempt);
  const observation_data = confirmation ? JSON.parse(confirmation) : {};
  const result = { ...i, actions, attempts_left, observation_data, observation: token(row) };
  if (busy || i.launching) return result;
  const held = i.status === "held", finished = ["closed", "merged"].includes(i.status);
  const work = i.branch || i.commit || i.pr_number || i.intent || i.publication_pending || ["verified", "review"].includes(i.status);
  const detach = held && i.held_from !== "merged" && (i.candidates.length || i.reason_code === "identity_unconfirmed" || ["closed", "merged"].includes(i.pr_state));
  actions.push("refresh");
  if (work && !finished && i.status !== "running" && (!i.pr_number || detach)) actions.push("abandon");
  if (i.intent || i.publication_pending) return result;
  if (i.status === "running" && !i.mission_id && i.attempt) actions.push("release-launch");
  if (!finished && i.status !== "running") actions.push("hold");
  if (i.merge_queued) return result;
  actions.push("edit");
  const accept = held && i.held_from === "merged" && confirmation;
  if (accept) actions.push("queue");
  const absent = ["observation_changed", "observation_stale"].includes(i.reason_code) && observation_data.absent && observation_data.remote_head === null;
  if (!absent && conditions.includes(i.reason_code)) return result;
  const attempt = attempts_left && !i.issue_closed && !finished;
  if (!accept && !(held && ["closed", "merged"].includes(i.pr_state)) && (i.status === "queued" || (held && ["review", "verified"].includes(i.held_from)) || (attempt && ["held", "backlog", "failed"].includes(i.status)))) actions.push("queue");
  if (attempt && (i.status === "failed" || (held && i.held_from === "failed"))) actions.push("retry");
  if (attempt && ["held", "review", "verified", "failed"].includes(i.status) && (i.branch || i.pr_number) && !["closed", "merged"].includes(i.pr_state)) actions.push("revise");
  if ((i.verified_base ?? r.base) !== r.base) return result;
  if (i.status === "verified" && i.branch) actions.push("publish");
  if (i.status === "review" && i.pr_number && i.commit && i.commit === i.published_sha && i.commit === i.head_sha) {
    if (i.pr_state === "draft") actions.push("ready");
    if (i.pr_state === "open") actions.push("merge");
  }
  return result;
}

const staleMessage = "The GitHub observation changed since it was shown or was not supplied. Inspect the current observation before confirming.";

function staleToken(i: Json, observation?: string) {
  if (token(i) === (observation ?? "")) return false;
  Object.assign(i, { reason_code: "observation_stale", detail: staleMessage });
  return true;
}

function changed(i: Json, field: string) {
  hold(i, "observation_changed", `GitHub observation changed: ${field}. ${i.detail}`);
}

function interrupted(intent: "ready" | "merge" | "publish", message: string, first = false) {
  return { status: "held", held_from: intent === "publish" ? "verified" : "review", reason_code: "operation_uncertain", intent,
    publication_pending: first, merge_queued: intent === "merge", approved: false, ci: "unknown",
    detail: `${intent} outcome unknown (${message}); refresh to reconcile with GitHub` };
}

function fresh(it: Json) {
  delete it.confirmation;
  delete it.proof;
  Object.assign(it, {
    publication_pending: false, intent: "", feedback_omitted: 0, feedback_oversized: 0, candidates: [],
    run_key: "", mission_id: "", commit: "", branch: "", base_sha: "", evidence: "", pr_number: null, pr_url: "", pr_state: "", ci: "",
    head_sha: "", approved: false, published_sha: "", feedback: "", revision_instructions: "", merge_queued: false, pr_base: "",
  });
}

function queue(it: Json, remote: Json, base: string, observation?: string) {
  if (it.held_from === "merged") {
    if (staleToken(it, observation)) return;
    const before = invalidate(it);
    reconcile(it, remote, base);
    if (it.held_from === "merged" && before && before === it.confirmation) {
      Object.assign(it, { status: "merged", held_from: "", detail: "Merged", reason_code: "", published_sha: it.commit });
      delete it.confirmation;
      delete it.proof;
    } else if (before && it.confirmation) changed(it, "payload");
    return;
  }
  if (it.status === "held" && ["review", "verified"].includes(it.held_from)) {
    Object.assign(it, { status: it.held_from, held_from: "", detail: "Released", reason_code: "" });
    return;
  }
  if (it.status === "queued") return;
  if (it.status === "backlog" || it.reason_code === "branch_taken") fresh(it);
  retire(it);
  Object.assign(it, { status: "queued", held_from: "", detail: "Queued", reason_code: "" });
}

function retire(it: Json) {
  delete it.proof;
  delete it.confirmation;
  it.candidates = [];
  it.intent = "";
  it.publication_pending = false;
}

function hold(it: Json, reason_code: string, detail: string) {
  if (it.status !== "held") it.held_from = it.status;
  Object.assign(it, { status: "held", reason_code, detail, approved: false, ci: "unknown" });
}

// The test supplies GitHub's next observation separately from the saved overview.
function identity({ pr_number, pr_url, pr_state, head_sha, pr_base }: Json) {
  return { pr_number, pr_url, pr_state, head_sha, pr_base };
}

function invalidate(it: Json) {
  const before = it.confirmation;
  delete it.confirmation;
  delete it.detaching;
  it.candidates = [];
  if (it.held_from === "merged") Object.assign(it, { held_from: "review", reason_code: "confirmation_pending", detail: "Previous confirmation withdrawn; refresh to confirm the pull request" });
  return before;
}

function clearWork(it: Json, candidates = it.pr_number ? [it.confirmation ? JSON.parse(it.confirmation) : identity(it)] : []) {
  for (const pr of candidates) it.abandoned_prs.push({ ...pr, attempt: it.attempt, detail: it.detail });
  fresh(it);
  Object.assign(it, { status: "held", held_from: "backlog", reason_code: "abandoned", detail: "Abandoned" });
}

function reconcile(it: Json, observation: Json, base: string) {
  const previous = it.pr_state, op = it.intent;
  const discover = it.publication_pending || op === "publish" || it.proof;
  const { complete, remote_head, absent, changed_payload, ...pr } = observation;
  if (discover && !pr.pr_number) {
    if (!absent || it.pr_number || !("remote_head" in observation)) return hold(it, "absence_unconfirmed", "Publication unresolved; GitHub did not confirm the absence of pull requests");
    it.publication_pending = !!remote_head;
    it.intent = remote_head ? "publish" : "";
    it.proof = true;
    it.confirmation = JSON.stringify({ absent: true, remote_head });
    hold(it, remote_head ? "branch_only" : "publication_absent", `No PR found for ${it.branch} (branch ${remote_head || "missing"}); ` + (remote_head ? "refresh or abandon after checking GitHub" : "release to publish or abandon"));
    it.held_from = "verified";
    return;
  }
  it.intent = "";
  it.candidates = [];
  if (!pr.pr_state) throw new Error("Provide the observed PR state or simulate a failed read");
  if (discover) Object.assign(it, { pr_number: pr.pr_number, pr_url: pr.pr_url });
  Object.assign(it, { pr_state: pr.pr_state, pr_base: pr.pr_base ?? "", head_sha: pr.head_sha ?? "", approved: !!pr.approved,
    merge_queued: !!pr.merge_queued, ci: pr.ci ?? "unknown", feedback: pr.feedback ?? "", feedback_omitted: pr.feedback_omitted ?? 0, feedback_oversized: pr.feedback_oversized ?? 0 });
  if (["closed", "merged"].includes(it.pr_state)) {
    it.merge_queued = false;
    if (it.pr_base && it.head_sha) it.confirmation = JSON.stringify({ ...identity(it), marked: true, remote_head, payload: pr.payload });
  }
  if (it.merge_queued) it.approved = false;
  if (discover) {
    it.publication_pending = false;
    it.proof = !complete || it.pr_state === "merged";
    if (changed_payload && it.pr_state === "merged" && it.head_sha === it.commit && it.pr_base === base) {
      it.confirmation = JSON.stringify({ ...identity(it), marked: true, remote_head, payload: changed_payload });
      hold(it, "merge_description_changed", "Verified merge found; the description was changed on GitHub. Release to accept the merge");
      it.held_from = "merged";
      return;
    }
    if (complete && it.commit && it.head_sha === it.commit && it.pr_base === base) {
      Object.assign(it, { status: "held", held_from: "review", reason_code: "publication_found", published_sha: it.commit, detail: `PR #${it.pr_number} was found; release to continue, or close it on GitHub before abandoning` });
    } else {
      hold(it, "publication_incomplete", `Publication incomplete: expected ${it.commit}, branch ${remote_head || "missing"}, PR head ${it.head_sha || "missing"}; inspect GitHub before release`);
      it.held_from = "verified";
      return;
    }
  }
  if (!it.pr_number) return;
  if (it.pr_state === "closed") {
    hold(it, it.head_sha !== it.published_sha ? "closed_head_changed" : "pr_closed", it.head_sha !== it.published_sha ? `PR #${it.pr_number} closed without merging; head ${it.head_sha} differs from published ${it.published_sha || "unknown"}; inspect GitHub before abandoning` : "The pull request was closed without merging; reopen and refresh or abandon it");
    if (it.held_from === "queued" && it.commit === it.published_sha) it.held_from = ["failed", "released"].includes(it.missions.at(-1)?.status) ? "failed" : "review";
  } else if (it.pr_base !== base) hold(it, "target_changed", `PR targets ${it.pr_base || "an unknown base"}; verified for ${base}. Restore the base and refresh`);
  else if (it.pr_state === "merged" && it.commit !== it.published_sha) hold(it, "merge_disputed", `Publication unresolved at merge: expected ${it.commit}, PR head ${it.head_sha}; inspect GitHub before abandoning`);
  else if (!it.published_sha || it.published_sha !== it.head_sha) hold(it, "head_changed", "GitHub does not confirm the published commit as the pull request head; check the branch");
  else if (it.pr_state === "merged" && it.status === "held") Object.assign(it, { held_from: "merged", reason_code: "merge_confirmed", detail: "Verified merge found; release to accept the merge" });
  else if (it.pr_state === "merged") {
    retire(it);
    Object.assign(it, { status: "merged", held_from: "", reason_code: "", detail: "Merged" });
  }
  else if (it.merge_queued) {
    it.reason_code = "merge_queued";
    if (it.status === "queued") hold(it, "merge_queued", "Queued to merge on GitHub; awaiting confirmation");
    it.detail = "Queued to merge on GitHub; awaiting confirmation";
  }
  else if (previous === "closed" && it.status === "held") Object.assign(it, { reason_code: "pr_reopened", detail: "Pull request reopened" });
  else if (it.status === "held" && conditions.includes(it.reason_code)) Object.assign(it, { reason_code: "pr_restored", detail: "Pull request matches the verified work again" });
  else if (it.status === "review") Object.assign(it, { reason_code: "", detail: `Pull request: CI ${it.ci}${it.approved ? ", approved" : ""}` });
  if (["merge", "ready"].includes(op) && it.status === "held" && ["open", "draft", "conflict"].includes(it.pr_state) && it.pr_base === base && it.commit === it.published_sha && it.published_sha === it.head_sha) {
    if (!it.merge_queued) Object.assign(it, op === "ready" && it.pr_state === "open" ? { reason_code: "ready_confirmed", detail: "Ready for review; release to continue" } : { reason_code: "operation_unconfirmed", detail: `GitHub has not confirmed ${op}; inspect it before releasing` });
  }
}

/** The Engineering API of one test: GET answers `state`; POSTs are recorded and change it like the server would. */
async function fake(page: Page, state: Json): Promise<Fake> {
  const f: Fake = { state: { recovery_failed: false, repos: [], items: [], teams: [], ...state }, reads: [], calls: [], fail: new Map() };
  const view = (i: Json) => project(f.state.recovery_failed ? { ...i, busy: true } : i, f.state.repos.find((r: Json) => r.id === i.repo_id));
  await page.route("**/api/v1/engineering**", async (route: Route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname.replace(/^\/api\/v1/, "");
    const body = req.postDataJSON?.() ?? null;
    if (req.method() !== "GET") f.calls.push({ method: req.method(), path, body });
    else f.reads.push(path);
    if (req.method() !== "GET" && f.state.recovery_failed) return route.fulfill({ status: 503, json: { error: {
      code: "ENG_RECOVERY_FAILED", message: "Engineering recovery failed. Scheduling and changes are disabled until restart.", details: {} } } });
    const failure = f.fail.get(`${req.method()} ${path}`);
    const write = path.match(/^\/engineering\/items\/([^/]+)\/(publish|ready|merge)$/);
    if (write) {
      const it = f.state.items.find((i: Json) => i.id === write[1]);
      const full = (s: string) => /^[a-f0-9]{40}$/.test(s);
      if (!/^[a-zA-Z0-9._/][a-zA-Z0-9._/-]*$/.test(it.branch) || it.branch.includes("..") || !full(it.commit) || !full(it.base_sha) || (it.published_sha && !full(it.published_sha)))
        return route.fulfill({ status: 400, json: { error: { code: "ENG_GH_INPUT", message: "Invalid item branch or full commit SHA", details: {} } } });
    }
    if (failure) {
      const row = f.state.items.find((i: Json) => i.id === path.split("/")[3]);
      if (failure.persisted) Object.assign(row, failure.persisted);
      if (failure.candidates?.length) {
        const abandon = path.endsWith("/abandon");
        if (abandon && staleToken(row, body.observation)) return route.fulfill({ json: view(row) });
        const wasPending = row.detaching;
        const before = invalidate(row);
        row.candidates = structuredClone(failure.candidates).sort((a, b) => a.pr_number - b.pr_number);
        row.confirmation = JSON.stringify({ candidates: row.candidates });
        const pending = abandon || (wasPending && before === row.confirmation);
        if (!row.pr_number) row.publication_pending = true;
        hold(row, pending ? "candidate_confirmation" : "identity_unconfirmed", failure.message + (pending ? ". Inspect every candidate; abandon again to detach without changing GitHub" : ""));
        if (before && before !== row.confirmation) {
          const saved = JSON.parse(before);
          const old: Json[] = saved.candidates ?? [];
          const deltas: string[] = [];
          for (const c of failure.candidates) {
            const prev = old.find(p => p.pr_number === c.pr_number);
            if (!prev) deltas.push(`candidate #${c.pr_number} added`);
            else for (const key of Object.keys(c)) if (prev[key] !== c[key]) deltas.push(`candidate #${c.pr_number} ${key}`);
          }
          for (const c of old) if (!failure.candidates.some(p => p.pr_number === c.pr_number)) deltas.push(`candidate #${c.pr_number} removed`);
          changed(row, deltas.join(", "));
        } else if (abandon && wasPending && before === row.confirmation) clearWork(row, failure.candidates);
        row.detaching = pending && !!row.confirmation;
        if (abandon || wasPending) return route.fulfill({ json: view(row) });
      }
      await route.fulfill({ status: failure.status, json: { error: { code: failure.code ?? "FAKE", message: failure.message, details: { candidates: failure.candidates, marker: failure.marker } } } });
      return;
    }
    if (path.endsWith("/usage")) return route.fulfill({ json: { items: state.usage?.[path.split("/")[3]] ?? {} } });
    // `workspaces`: the projects of other Studio workspaces than the configured one (`options`)
    const optionsOf = (store: string) => state.workspaces?.[store] ?? state.options;
    if (path.endsWith("/projects")) return route.fulfill({ json: optionsOf(new URL(req.url()).searchParams.get("store") ?? "") });
    if (path.endsWith("/teams")) {
      const team = { store: body.store, project_id: body.project_id, team_id: `team${f.state.teams.length}`, name: body.name ?? "Engineering issues", description: "Engineer and independent QA",
        rehearsal: !body.provider, provider: body.provider ?? "", project_name: optionsOf(body.store).projects.find((p: Json) => p.project_id === body.project_id).name };
      f.state.teams.push(team);
      return route.fulfill({ json: team });
    }
    if (path.endsWith("/triage")) return route.fulfill({ json: { suggestions: state.suggestions } });
    if (path.endsWith("/dispatch")) {
      const skipped = (state.skipped ?? []).filter((s: Json) => body.ids.includes(s.id));
      for (const i of f.state.items.filter((i: Json) => body.ids.includes(i.id))) {
        if (body.observation?.[i.id] && body.observation[i.id] !== token(i)) {
          if (i.status === "held" && i.confirmation) staleToken(i, body.observation[i.id]);
          skipped.push({ id: i.id, code: "observation_stale", message: staleMessage });
        } else if (i.publication_pending) skipped.push({ id: i.id, code: "PUBLICATION_PENDING", message: "Publication unresolved; refresh or abandon before changing this item" });
        else if (i.issue_closed && !["merged", "verified", "review"].includes(i.held_from)) skipped.push({ id: i.id, code: "ISSUE_CLOSED", message: "Issue closed; reopen the issue on GitHub and sync" });
        else if (i.pr_state === "merged" && !i.confirmation) skipped.push({ id: i.id, code: "ENG_GH_MERGED", message: "Merge unconfirmed; refresh before accepting or abandoning it" });
        else if (i.intent) skipped.push({ id: i.id, code: "ITEM_BUSY", message: "a run or GitHub action of this item is in progress" });
        else if (i.pr_state === "closed") skipped.push({ id: i.id, code: "ENG_GH_CLOSED", message: "Reopen and refresh this pull request or explicitly abandon it" });
      }
      const queued: string[] = [], merged: string[] = [], released: string[] = [], statuses: Json = {};
      for (const id of body.ids) {
        const i = f.state.items.find((i: Json) => i.id === id);
        if (!i) { statuses[id] = null; skipped.push({ id, code: "NOT_FOUND", message: "Item not found" }); continue; }
        const prior = statuses[id] = i.status;
        if (skipped.some((s: Json) => s.id === id)) continue;
        const repository = f.state.repos.find((r: Json) => r.id === i.repo_id);
        if (!admitted(i, repository).actions.includes("queue")) { skipped.push({ id, code: "BAD_STATUS", message: "Refresh to resolve the GitHub condition before continuing" }); continue; }
        queue(i, f.state.remote?.[id], repository.base, body.observation?.[id]);
        statuses[id] = i.status;
        if (i.status === prior || i.status === "held") skipped.push({ id, code: i.reason_code, message: i.detail });
        else (i.status === "merged" ? merged : i.status === "queued" ? queued : released).push(id);
      }
      return route.fulfill({ json: { queued, released, merged, skipped, statuses } });
    }
    if (req.method() === "GET") {
      const { repos, items, teams, errors, default_store = "default", stores = [{ name: default_store, ready: true }] } = f.state;
      return route.fulfill({ json: { recovery_failed: f.state.recovery_failed, repos, items: items.map(view), default_store, stores,
        teams: teams.map((t: Json) => ({ store: default_store, ...t })), errors } });
    }
    if (req.method() === "DELETE") {
      const id = path.split("/")[3];
      f.state.repos = f.state.repos.filter((r: Json) => r.id !== id);
      f.state.items = f.state.items.filter((i: Json) => i.repo_id !== id);
      return route.fulfill({ json: { ok: true } });
    }
    let m: RegExpMatchArray | null;
    if (path === "/engineering/repos") {
      const created = repo({ id: `r${f.state.repos.length + 1}`, ...body });
      f.state.repos.push(created);
      return route.fulfill({ json: created });
    } else if ((m = path.match(/^\/engineering\/repos\/([^/]+)(?:\/replace-checkout)?$/))) {
      const updated = Object.assign(f.state.repos.find((r: Json) => r.id === m![1]), body);
      return route.fulfill({ json: updated });
    } else if ((m = path.match(/^\/engineering\/repos\/([^/]+)\/tasks$/))) {
      const created = item({ id: `t${f.state.items.length + 1}`, repo_id: m[1], number: null, url: "", source: "manual", status: body.queue === false ? "backlog" : "queued", title: body.title, body: body.body });
      f.state.items.push(created);
      return route.fulfill({ json: view(created) });
    }
    else if ((m = path.match(/^\/engineering\/items\/([^/]+)\/([\w-]+)$/))) {
      const it = f.state.items.find((i: Json) => i.id === m![1]);
      const repository = f.state.repos.find((r: Json) => r.id === it.repo_id);
      if (["queue", "abandon"].includes(m[2]) && body.observation && body.observation !== token(it) && (!it.confirmation || it.status !== "held"))
        return route.fulfill({ json: { ...view(it), reason_code: "observation_stale", detail: staleMessage } });
      const refuse = (code: string, message: string) => route.fulfill({ status: 409, json: { error: { code, message, details: {} } } });
      if (it.publication_pending && !["refresh", "abandon"].includes(m[2])) return refuse("PUBLICATION_PENDING", "Publication unresolved; refresh or abandon before changing this item");
      if ((m[2] === "retry" || (m[2] === "queue" && !["merged", "verified", "review"].includes(it.held_from))) && it.issue_closed) return refuse("ISSUE_CLOSED", "Issue closed; reopen the issue on GitHub and sync");
      if (m[2] === "queue" && it.pr_state === "merged" && (it.held_from !== "merged" || !it.confirmation)) return refuse("ENG_GH_MERGED", "Merge unconfirmed; refresh before accepting or abandoning it");
      if (m[2] === "abandon" && !view(it).actions.includes("abandon"))
        return refuse("BAD_STATUS", "Abandon requires idle unpublished work or a held closed pull request");
      if (m[2] === "abandon" && staleToken(it, body.observation)) return route.fulfill({ json: view(it) });
      if (conditions.includes(it.reason_code) && !view(it).actions.includes(m[2])) return refuse("BAD_STATUS", "Refresh to resolve the GitHub condition before continuing");
      if (m[2] === "release-launch") {
        if (it.launching) return refuse("ITEM_BUSY", "Launch still in progress");
        if (it.status !== "running" || it.mission_id) return refuse("BAD_STATUS", "Only a launch without a mission id can be released");
        if (!it.attempt) {
          Object.assign(it, { reason_code: "attempt_unknown", detail: "Cannot establish the launch attempt; repair the reservation before checking Studio" });
          return refuse("LAUNCH_UNKNOWN", it.detail);
        }
        if (f.state.recoveredMission) return refuse("MISSION_EXISTS", "Studio has this mission; refresh to resume inspection");
        if (it.missions.length) Object.assign(it.missions.at(-1), { status: "released", detail: it.detail, finished_at: new Date().toISOString() });
        Object.assign(it, { status: "held", held_from: "failed", reason_code: "launch_released", detail: "Launch released after Studio confirmed no mission" });
      } else if (m[2] === "refresh" || m[2] === "abandon") {
        const abandon = m[2] === "abandon", remote = f.state.remote?.[it.id];
        if (body?.pr_number != null) {
          if (abandon || !it.publication_pending || !Number.isInteger(body.pr_number) || body.pr_number <= 0) return refuse("BAD_STATUS", "Choose a positive PR number only when refreshing an unidentified publication");
          if (remote?.pr_number !== body.pr_number) return refuse("ENG_GH_NOT_OURS", "Pull request changed or closed; refresh it");
        }
        const before = invalidate(it);
        if (it.status === "running" && it.mission_id) {
          const result = state.inspections?.[it.id];
          if (result?.status === "verified" && result.base_sha === it.base_sha && result.commit) Object.assign(it, result, { reason_code: "" });
          else if (result?.status === "failed") Object.assign(it, { status: "failed", reason_code: "mission_failed", detail: result.detail });
          if (it.status !== "running" && it.pr_number) reconcile(it, remote, repository.base);
        } else if (it.status === "running" && !it.mission_id) {
          if (!it.attempt) Object.assign(it, { reason_code: "attempt_unknown", detail: "Cannot establish the launch attempt; repair the reservation before checking Studio" });
          else if (f.state.recoveredMission) {
            Object.assign(it, { run_key: it.run_key || `${it.id}:${it.attempt}`, mission_id: f.state.recoveredMission, reason_code: "", detail: "Running" });
            if (it.missions.length) Object.assign(it.missions.at(-1), { mission_id: it.mission_id, status: "running", detail: "" });
          } else if (!it.run_key) Object.assign(it, { reason_code: "recovery_blocked", detail: "Launch recovery blocked; inspect Studio and release the missing mission" });
        } else if (it.publication_pending || it.intent === "publish" || it.proof || it.pr_number) {
          reconcile(it, remote ?? {}, repository.base);
          if (abandon && before && before === it.confirmation && it.held_from !== "merged") clearWork(it);
          else if (before && it.confirmation && before !== it.confirmation) {
            const head = (value: string) => {
              const data = JSON.parse(value);
              return "remote_head" in data ? data.remote_head ?? "absent" : "unread";
            };
            changed(it, head(before) !== head(it.confirmation) ? `remote_head ${head(before)} → ${head(it.confirmation)}` : "pr_state");
          }
        } else if (abandon && !it.pr_number) clearWork(it);
      }
      else if (it.intent) return refuse("ITEM_BUSY", `a ${it.intent} of this item is in progress or was interrupted`);
      else if (it.merge_queued && ["publish", "merge", "ready", "revise", "edit"].includes(m[2])) return refuse("ENG_GH_MERGE_QUEUED", "Awaiting merge confirmation; refresh first");
      else if (m[2] === "edit") Object.assign(it, body);
      else if (it.pr_state === "closed" && m[2] === "queue") return refuse("ENG_GH_CLOSED", "Reopen and refresh this pull request or explicitly abandon it");
      else if (["ready", "merge"].includes(m[2]) && (!it.commit || it.commit !== it.published_sha || it.commit !== it.head_sha)) {
        hold(it, "head_unverified", "Verified commit, published commit and PR head must match; refresh before continuing");
        return refuse("UNVERIFIED_WORK", it.detail);
      }
      else if (m[2] === "revise") Object.assign(it, { status: "queued", held_from: "", reason_code: "", detail: "Revision queued", revision_instructions: body.feedback });
      else if (m[2] === "publish") Object.assign(it, { status: "review", reason_code: "", proof: false, pr_number: it.pr_number ?? 77, pr_base: repository.base, pr_state: "draft", ci: "unknown", approved: false,
        pr_url: `https://github.com/${repository.slug}/pull/${it.pr_number ?? 77}`,
        head_sha: it.commit, published_sha: it.commit, feedback: "", detail: `Pull request #${it.pr_number ?? 77} ${it.pr_number ? "updated" : "opened"}` });
      else if (m[2] === "ready") Object.assign(it, { pr_state: "open", reason_code: "", detail: "Pull request marked ready for review" });
      else if (m[2] === "merge" && f.state.queueMerge) Object.assign(it, { merge_queued: true, approved: false, reason_code: "merge_queued", detail: "Queued to merge on GitHub; awaiting confirmation" });
      else if (m[2] === "merge") Object.assign(it, { status: "merged", pr_state: "merged", reason_code: "", detail: "Merged" });
      else if (m[2] === "queue") queue(it, f.state.remote?.[it.id], repository.base, body.observation);
      else if (m[2] === "hold" && it.status !== "held") Object.assign(it, { held_from: it.status, status: "held", reason_code: "owner_hold", detail: "Held by you" });
      else if (m[2] === "retry") Object.assign(it, { status: "queued", held_from: "", reason_code: "", detail: `Retry queued (attempt ${it.attempt + 1} of ${repository.max_attempts})` });
      if (it.status === "queued" && ["revise", "retry"].includes(m[2])) retire(it);
      return route.fulfill({ json: view(it) });
    }
    await route.fulfill({ json: { ok: true } });
  });
  return f;
}

async function open(page: Page, section?: string) {
  await page.getByTestId("activity-engineering").click();
  await expect(page.getByTestId("engineering")).toBeVisible();
  if (section) await page.getByTestId(`eng-nav-${section}`).click();
}
const posted = (f: Fake, path: string) => f.calls.filter((c) => c.path === path);

// Stop a single request before the per-test adapter, with no timing assumptions.
async function intercept(page: Page, path: string) {
  let receive!: (route: Route) => void;
  const pending = new Promise<Route>(resolve => { receive = resolve; });
  await page.route(`**/api/v1/engineering${path}`, route => receive(route), { times: 1 });
  return { pending };
}

// The model list of a live provider (GET /providers/{name}/models), or the HTTP status of a read that fails.
async function modelList(page: Page, provider: string, list: Json | number) {
  await page.route(`**/api/v1/providers/${provider}/models`, (route) => typeof list === "number"
    ? route.fulfill({ status: list, json: { error: { code: "PROVIDER_FAILED", message: `${provider} is not answering`, details: {} } } })
    : route.fulfill({ json: { provider, models: [], variants: [], can_select_model: true, default_model: null, default_variant: null, note: null, ...list } }));
}

test("Engineering meaningful actions drive overview, bulk eligibility and GitHub policy notices", async ({ page }) => {
  const pr = { status: "review", pr_number: 9, pr_state: "open", pr_base: "main", head_sha: SHA, published_sha: SHA, ci: "passed", approved: true };
  const items = [item({ id: "queued", status: "queued" }), item({ id: "held", status: "held", number: 2, held_from: "queued" }),
    ...[{}, { ci: "failed" }, { feedback: "Unresolved" }, { approved: false }, { pr_base: "other" }, { pr_base: "other", pr_state: "draft" },
      { status: "verified", pr_base: "other" }, { status: "verified" }, { status: "merged", pr_state: "merged" },
      { status: "verified", pr_state: "closed" }, { status: "verified", pr_state: "merged", head_sha: OTHER }]
      .map((over, n) => item({ ...pr, ...over, number: n + 3, pr_number: n + 10, id: `p${n}` }))];
  await fake(page, { repos: [repo({ mode: "automatic" })], items });
  await login(page);
  await open(page, "overview");
  await expect(page.getByTestId("eng-overview-cards").getByRole("button", { name: /Ready to publish/ })).toHaveText("1Ready to publish");
  await page.getByTestId("eng-nav-backlog").click();
  for (const id of ["queue-queued", "hold-held", "refresh-held", "refresh-queued", "refresh-p8"]) await expect(page.getByTestId(`eng-${id}`)).toHaveCount(0);
  await page.getByTestId("eng-select-all").check();
  await expect(page.getByTestId("eng-bulk-queue")).toHaveText("Queue 1");
  await expect(page.getByTestId("eng-bulk-hold")).toHaveText("Hold 11");
  await page.getByTestId("eng-nav-prs").click();
  await expect(page.getByTestId("eng-merge-p0")).toBeVisible();
  for (const id of ["merge-p1", "merge-p2", "merge-p3", "merge-p4", "ready-p5", "publish-p6", "publish-p9", "publish-p10"]) await expect(page.getByTestId(`eng-${id}`)).toHaveCount(0);
  await expect(page.getByTestId("eng-pr-p3")).toContainText("current approval");
});

test("Engineering recovery failure preserves the 503 and disables all writes across sections", async ({ page }) => {
  const f = await fake(page, { repos: [repo()], items: [item()] });
  await login(page);
  await open(page, "repos");
  const id = (key: string) => page.getByTestId(`eng-${key}`);
  await id("repo-edit-r1").click();
  await id("settings-base").fill("trunk");
  await expect(id("settings-save")).toBeEnabled();
  const response = page.waitForResponse(r => r.url().endsWith("/repos/r1/sync"));
  f.state.recovery_failed = true;
  await id("sync-r1").click();
  const message = "Engineering recovery failed. Scheduling and changes are disabled until restart.";
  expect((await response).status()).toBe(503);
  expect((await (await response).json()).error).toMatchObject({ code: "ENG_RECOVERY_FAILED", message });
  await expect(id("notice").locator("span")).toHaveText(message);
  await id("notice").getByRole("button").click();
  await expect(id("recovery-failed")).toHaveText(message);
  for (const key of ["settings-save", "connect-open", "repo-edit-r1", "replace-r1", "sync-r1"]) await expect(id(key)).toBeDisabled();
  await expect(page.getByRole("button", { name: "Remove repository" })).toBeDisabled();
  await id("nav-teams").click();
  await expect(page.getByRole("button", { name: "Create a ready-made team" })).toBeDisabled();
  await expect(id("team-save-r1")).toBeDisabled();
  await id("nav-automation").click();
  await expect(id("pause-r1")).toBeDisabled();
  await expect(id("auto-save-r1")).toBeDisabled();
  await id("nav-backlog").click();
  await id("select-all").check();
  for (const key of ["task-open", "bulk-priority", "bulk-hold", "bulk-queue"]) await expect(id(key)).toBeDisabled();
  await expect(page.getByTestId("triage-run")).toBeDisabled();
  await expect(id("item-i1")).not.toContainText("Another operation");
  await expect(id("bulk")).not.toContainText("Waiting for");
  await expect(id("queue-i1")).toHaveCount(0);
  await id("reload").click();
  await expect(id("recovery-failed")).toHaveText(message);
  expect(f.calls).toHaveLength(1);
});

test("Engineering pending owner instructions survive Refresh, a revision read failure and restored access", async ({ page }) => {
  const pr = { pr_number: 8, pr_state: "open", pr_base: "main", head_sha: SHA, published_sha: SHA };
  const row = item({ ...pr, status: "review", feedback: "Original review" });
  const f = await fake(page, { repos: [repo()], items: [row], remote: { i1: { ...pr, feedback: "Updated review" } } });
  await login(page);
  await open(page, "prs");
  const card = page.getByTestId("eng-pr-i1"), text = page.getByTestId("eng-revise-text-i1");
  await page.getByTestId("eng-revise-open-i1").click();
  await expect(text).toHaveValue("");
  await text.fill("Keep the API stable");
  await page.getByTestId("eng-revise-submit-i1").click();
  await expect(card).toContainText("Pending revision instructions");
  await expect(card).toContainText("Original review");
  await page.getByTestId("eng-refresh-i1").click();
  await expect(card).toContainText("Updated review");
  await expect(card).toContainText("Keep the API stable");
  hold(row, "revision_read_failed", "Cannot confirm the pull request: unavailable");
  await page.getByTestId("eng-reload").click();
  await expect(card).toContainText("Your revision instructions are saved.");
  await page.getByTestId("eng-refresh-i1").click();
  await page.getByTestId("eng-revise-open-i1").click();
  await expect(text).toHaveValue("Keep the API stable");
  expect(f.calls[0].body).toEqual({ feedback: "Keep the API stable" });
});

test("Engineering confirmations and abandoned history distinguish PR, live branch and payload evidence", async ({ page }) => {
  const pr = { pr_number: 8, pr_url: "https://github.com/acme/widgets/pull/8", pr_state: "closed", head_sha: SHA, pr_base: "main" };
  const remote = { ...pr, remote_head: OTHER, payload: "digest-1" };
  const row = item({ ...pr, status: "held", held_from: "review", published_sha: SHA, reason_code: "pr_closed", attempt: 1,
    confirmation: JSON.stringify({ ...identity(pr), marked: true, remote_head: OTHER, payload: remote.payload }) });
  await fake(page, { repos: [repo()], items: [row], remote: { i1: remote } });
  await login(page);
  await open(page, "prs");
  await page.getByTestId("eng-abandon-i1").click();
  for (const text of [pr.pr_url, `head ${SHA}`, `branch head def22222 (${OTHER})`, "Payload digest: digest-1"]) await expect(page.getByTestId("confirm-dialog")).toContainText(text);
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Abandoned work");
  await page.getByTestId("eng-nav-missions").click();
  const card = page.getByTestId("eng-mission-i1");
  await card.getByText(/Attempt history/).click();
  await expect(card.getByTitle(OTHER)).toHaveText("branch head def22222");
  await expect(card).toContainText("Payload digest: digest-1");
});

test("Engineering stale confirmation reports the unchanged queued status without replacing its diagnostic", async ({ page }) => {
  const row = item({ status: "held", held_from: "verified", proof: true, branch: "fix", reason_code: "publication_absent",
    confirmation: JSON.stringify({ absent: true, remote_head: null }) });
  await fake(page, { repos: [repo()], items: [row] });
  await login(page);
  await open(page, "backlog");
  await page.getByTestId("eng-queue-i1").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("branch absent");
  retire(row);
  Object.assign(row, { status: "queued", held_from: "", reason_code: "dependency", detail: "Waiting on another task" });
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Nothing changed yet. Queued: The GitHub observation changed");
  await expect(page.getByTestId("eng-item-i1")).toContainText("Waiting on another task");
  expect(row.status).toBe("queued");
});

test("Engineering renewed positive absence after a branch change still offers Release and revision", async ({ page }) => {
  const row = item({ status: "held", held_from: "verified", publication_pending: true, branch: "fix", reason_code: "branch_only",
    confirmation: JSON.stringify({ absent: true, remote_head: SHA }) });
  await fake(page, { repos: [repo()], items: [row], remote: { i1: { absent: true, remote_head: null } } });
  await login(page);
  await open(page, "prs");
  await page.getByTestId("eng-refresh-i1").click();
  await expect(page.getByTestId("eng-notice")).toContainText(`remote_head ${SHA} → absent`);
  await expect(page.getByTestId("eng-pr-i1")).toContainText("Choose Release to restore verified status or Request revision");
  await expect(page.getByTestId("eng-revise-open-i1")).toBeVisible();
  await page.getByTestId("eng-queue-i1").click();
  for (const text of ["No PR found.", "branch absent"]) await expect(page.getByTestId("confirm-dialog")).toContainText(text);
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Release: #1");
});

test("Engineering changed Refresh candidates reset owner detachment after a disputed publication retry", async ({ page }) => {
  const row = item({ status: "verified", proof: true, branch: "fix" });
  const f = await fake(page, { repos: [repo()], items: [row] });
  const candidate = { pr_number: 9, pr_url: "https://github.com/acme/widgets/pull/9", pr_state: "open", head_sha: SHA, pr_base: "main", marked: false };
  const failure = { status: 409, code: "ENG_GH_AMBIGUOUS", message: "Identity disputed", candidates: [candidate] };
  for (const op of ["refresh", "abandon", "publish"]) f.fail.set(`POST /engineering/items/i1/${op}`, failure);
  await login(page);
  await open(page, "prs");
  const card = page.getByTestId("eng-pr-i1");
  await page.getByTestId("eng-publish-i1").click();
  await page.getByTestId("confirm-ok").click();
  await expect(card).toContainText("Only an owner can start detachment");
  expect(row.reason_code).toBe("identity_unconfirmed");
  const abandon = async () => {
    await page.getByTestId("eng-abandon-i1").click();
    await expect(page.getByTestId("confirm-dialog")).toContainText("branch not checked");
    await expect(page.getByTestId("confirm-dialog")).toContainText(candidate.pr_url);
    await page.getByTestId("confirm-ok").click();
  };
  await abandon();
  await expect(card).toContainText("before choosing Abandon again");
  candidate.head_sha = OTHER;
  await page.getByTestId("eng-refresh-i1").click();
  await expect(card).toContainText("candidate #9 head_sha");
  expect(row.detaching).toBe(false);
  await abandon();
  await expect(card).toContainText("before choosing Abandon again");
  expect(row.reason_code).toBe("candidate_confirmation");
  await abandon();
  await expect(page.getByTestId("eng-notice")).toContainText("Abandoned work");
});

test("Engineering Ready and Merge identity disputes require owner inspection before detachment", async ({ page }) => {
  const rows = ["ready", "merge"].map((id, n) => item({ id, number: n + 1, status: "review", pr_number: 8 + n,
    pr_state: n ? "open" : "draft", pr_url: `https://github.com/acme/widgets/pull/${8 + n}`, pr_base: "main", ci: "passed", published_sha: SHA, head_sha: SHA }));
  const f = await fake(page, { repos: [repo()], items: rows });
  await login(page);
  await open(page, "prs");
  for (const row of rows) {
    f.fail.set(`POST /engineering/items/${row.id}/${row.id}`, { status: 409, code: "ENG_GH_NOT_OURS", message: "Marker missing", candidates: [{ ...identity(row), marked: false }] });
    await page.getByTestId(`eng-${row.id}-${row.id}`).click();
    await page.getByTestId("confirm-ok").click();
    const card = page.getByTestId(`eng-pr-${row.id}`);
    await expect(card).toContainText("Only an owner can start detachment");
    await expect(card).not.toContainText("Abandon again");
    await expect(page.getByTestId(`eng-abandon-${row.id}`)).toBeEnabled();
    expect(row.reason_code).toBe("identity_unconfirmed");
  }
});

test("Engineering notices name admitted steps and GitHub holds require Refresh before work resumes", async ({ page }) => {
  const rows = conditions.map((reason_code, index) => item({ id: reason_code, number: index + 1, status: "held", held_from: "review", reason_code,
    pr_number: index + 20, pr_state: ["pr_closed", "closed_head_changed"].includes(reason_code) ? "closed" : reason_code === "merge_disputed" ? "merged" : "open",
    pr_base: reason_code === "target_changed" ? "other" : "main", head_sha: SHA, published_sha: SHA }));
  const states = ["backlog", "running", "failed", "queued", "verified", "review"];
  rows.push(...states.map((status, index) => item({ id: status, status, number: 50 + index, attempt: 1,
    ...(status === "review" ? { pr_number: 90, pr_state: "open", pr_base: "main", published_sha: SHA, head_sha: SHA, ci: "failed" } : {}) })));
  const f = await fake(page, { repos: [repo()], items: rows, remote: { head_changed: { pr_state: "open", head_sha: SHA, pr_base: "main" } } });
  await login(page);
  await open(page, "backlog");
  for (const row of rows) {
    const card = page.getByTestId(`eng-item-${row.id}`);
    await expect(card.locator('[data-label="Status"] .warn')).toHaveText(nextStep(project(row) as Item, repo() as Repo)!);
    if (conditions.includes(row.reason_code)) await expect(page.getByTestId(`eng-queue-${row.id}`)).toHaveCount(0);
  }
  await page.getByTestId("eng-select-all").check();
  await expect(page.getByTestId("eng-bulk")).toContainText("Cannot queue: #1");
  await page.getByTestId("eng-nav-prs").click();
  for (const code of conditions) for (const a of ["queue", "retry", "revise-open", "publish", "ready", "merge"]) await expect(page.getByTestId(`eng-${a}-${code}`)).toHaveCount(0);
  await expect(page.getByTestId("eng-merge-review")).toHaveCount(0);
  await page.getByTestId("eng-refresh-head_changed").click();
  await expect(page.getByTestId("eng-queue-head_changed")).toHaveText("Release");
  await expect(page.getByTestId("eng-revise-open-head_changed")).toBeVisible();
  expect(f.state.items[0].reason_code).toBe("pr_restored");
});

test("Engineering Refresh survives an absent publication read failure and Release sends the recovered token", async ({ page }) => {
  const row = item({ status: "held", held_from: "verified", reason_code: "publication_absent", branch: "fix", commit: SHA, proof: true, confirmation: JSON.stringify({ absent: true, remote_head: null }) });
  const f = await fake(page, { repos: [repo()], items: [row], remote: { i1: { absent: true, remote_head: null } } });
  const path = "/engineering/items/i1/refresh";
  f.fail.set(`POST ${path}`, { status: 503, code: "GH_UNAVAILABLE", message: "Unavailable", persisted: { reason_code: "github_error", publication_pending: true, detail: "Unavailable", confirmation: null } });
  await login(page);
  await open(page, "prs");
  await page.getByTestId("eng-refresh-i1").click();
  await expect(page.getByTestId("eng-pr-i1")).toContainText("Publication unresolved");
  await expect(page.getByTestId("eng-pr-number-i1")).toBeVisible();
  await expect(page.getByTestId("eng-queue-i1")).toHaveCount(0);
  f.fail.clear();
  await page.getByTestId("eng-refresh-i1").click();
  await page.getByTestId("eng-queue-i1").click();
  const observation = token(row);
  expect(observation).not.toBe("");
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-publish-i1")).toBeVisible();
  expect(f.calls.at(-1)?.body).toEqual({ observation });
});

test("Engineering stale merge acceptance sends the displayed observation and requires a new dialog", async ({ page }) => {
  const pr = { pr_number: 7, pr_state: "merged", pr_base: "main", head_sha: SHA, pr_url: "https://github.com/acme/widgets/pull/7" };
  const row = item({ ...pr, status: "held", held_from: "merged", reason_code: "merge_confirmed", published_sha: SHA, confirmation: JSON.stringify({ payload: "earlier" }) });
  const f = await fake(page, { repos: [repo()], items: [row], remote: { i1: pr } });
  await login(page);
  await open(page, "prs");
  const first = token(row);
  await page.getByTestId("eng-queue-i1").click();
  row.confirmation = JSON.stringify({ ...identity(pr), marked: true });
  const next = token(row);
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Nothing changed yet. Held: The GitHub observation changed since it was shown");
  expect(row.status).toBe("held");
  await page.getByTestId("eng-queue-i1").click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-pr-i1")).toContainText("Merged");
  expect(f.calls.map(c => c.body)).toEqual([{ observation: first }, { observation: next }]);
});

test("Engineering tokenless Queue cannot accept an unseen merge and a poll invalidates the next confirmation", async ({ page }) => {
  const row = item({ status: "held", held_from: "queued" });
  const f = await fake(page, { repos: [repo()], items: [row] });
  await login(page);
  await page.clock.install();
  await open(page, "backlog");
  const queue = page.getByTestId("eng-queue-i1");
  await queue.click();
  Object.assign(row, { pr_number: 5, pr_state: "merged", pr_base: "main", head_sha: SHA, published_sha: SHA, commit: SHA, branch: "fix",
    held_from: "merged", reason_code: "merge_confirmed", confirmation: JSON.stringify({ payload: "seen" }) });
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Nothing changed yet. Held: The GitHub observation changed");
  expect(f.calls.map(c => c.body)).toEqual([{}]);
  await queue.click();
  await expect(page.getByTestId("confirm-ok")).toHaveText("Release to accept merge");
  await expect(page.getByTestId("confirm-dialog")).toContainText(`head ${SHA}, base main`);
  row.confirmation = JSON.stringify({ payload: "superseded" });
  await page.clock.fastForward(15100);
  await expect(page.getByTestId("confirm-dialog")).toHaveCount(0);
  expect(row.status).toBe("held");
  expect(f.calls).toHaveLength(1);
});

test("Engineering bulk Queue reports queued, released, accepted, unchanged and deleted directly when overview fails", async ({ page }) => {
  const pr = { pr_number: 7, pr_state: "merged", pr_base: "main", head_sha: SHA, pr_url: "https://github.com/acme/widgets/pull/7" };
  const merge = item({ ...pr, id: "c", number: 3, status: "held", held_from: "merged", reason_code: "merge_confirmed", published_sha: SHA, confirmation: JSON.stringify({ ...identity(pr), marked: true }) });
  const observation = { c: token(merge) };
  const f = await fake(page, { repos: [repo()], items: [item({ id: "a" }), item({ id: "b", number: 2, status: "held", held_from: "verified", branch: "fix", commit: SHA }), merge,
    item({ id: "d", number: 4 }), item({ id: "e", number: 5 })], remote: { c: pr } });
  await login(page);
  await open(page, "backlog");
  await page.getByTestId("eng-select-all").check();
  await page.getByTestId("eng-bulk-queue").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("rechecks PR #7");
  Object.assign(f.state.items[3], { status: "queued", detail: "Queued" });
  f.state.items.pop();
  f.fail.set("GET /engineering", { status: 503, message: "Read unavailable" });
  const reads = f.reads.length;
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Queued 1. Released 1. Merged 1. Skipped: #4: Queued; #5: Deleted. Item not found");
  await expect(page.getByTestId("eng-load-error")).toContainText("Read unavailable");
  expect(f.reads.length).toBe(reads + 1);
  expect(f.calls[0].body).toEqual({ ids: ["a", "b", "c", "d", "e"], observation });
});

test("Engineering keeps the other two suggestions after Apply and rejects only a changed schedule", async ({ page }) => {
  const ids = ["a", "b", "c"];
  const f = await fake(page, { repos: [repo()], items: ids.map((id, n) => item({ id, number: n + 1 })),
    suggestions: ids.map(id => ({ id, priority: "high", depends_on: [], conflicts: [], reason: `Priority of ${id}` })) });
  await login(page);
  await open(page, "backlog");
  await page.getByTestId("eng-select-all").check();
  await page.getByTestId("triage-run").click();
  await page.getByTestId("confirm-ok").click();
  await page.getByTestId("triage-item-a").getByTestId("triage-apply").click();
  await expect(page.getByTestId("eng-item-a")).toContainText("high");
  await expect(page.getByTestId("triage-apply-all")).toHaveText("Apply all (2)");
  f.state.items[1].conflicts = ["changed"];
  await page.getByTestId("eng-reload").click();
  await expect(page.getByTestId("triage-item-b")).toContainText("Item changed");
  await page.getByTestId("triage-item-c").getByTestId("triage-apply").click();
  await expect(page.getByTestId("eng-item-c")).toContainText("high");
  expect(f.calls.map(c => c.body)).toEqual([{ ids }, { priority: "high" }, { priority: "high" }]);
});

test("Engineering Apply all survives polling between writes and reports partial completion", async ({ page }) => {
  const ids = ["a", "b", "c"];
  const f = await fake(page, { repos: [repo()], items: ids.map((id, n) => item({ id, number: n + 1 })),
    suggestions: ids.map(id => ({ id, priority: "low", depends_on: [], conflicts: [id] })) });
  await login(page);
  await open(page, "backlog");
  await page.getByTestId("eng-select-all").check();
  await page.getByTestId("triage-run").click();
  await page.getByTestId("confirm-ok").click();
  const second = await intercept(page, "/items/b/edit");
  f.fail.set("POST /engineering/items/b/edit", { status: 409, code: "ITEM_BUSY", message: "Busy" });
  await page.getByTestId("triage-apply-all").click();
  const route = await second.pending;
  await expect(page.getByTestId("eng-bulk-priority")).toBeDisabled();
  await expect(page.getByTestId("eng-hold-c")).toBeDisabled();
  f.state.items[2].title = "Polled during Apply all";
  await page.getByTestId("eng-reload").click();
  await expect(page.getByTestId("eng-item-c")).toContainText("Polled during Apply all");
  await route.fallback();
  await expect(page.getByTestId("engineering-triage")).toContainText("Applied 2 of 3");
  await expect(page.getByTestId("triage-item-b")).toContainText("Busy");
  await expect(page.getByTestId("triage-item-c")).toContainText("Applied");
  f.fail.clear();
  await page.getByTestId("triage-apply").click();
  await expect(page.getByTestId("triage-item-b")).toContainText("Applied");
  expect(f.calls.filter(c => c.path.endsWith("/triage"))).toHaveLength(1);
});

test("Engineering Apply all skips an externally edited row even as applied rows leave the priority filter", async ({ page }) => {
  const ids = ["a", "b", "c"];
  const f = await fake(page, { repos: [repo()], items: ids.map((id, n) => item({ id, number: n + 1 })),
    suggestions: ids.map(id => ({ id, priority: "high", depends_on: [], conflicts: [id] })) });
  await login(page);
  await open(page, "backlog");
  await page.getByTestId("eng-filter-priority").selectOption("medium");
  await page.getByTestId("eng-select-all").check();
  await page.getByTestId("triage-run").click();
  await page.getByTestId("confirm-ok").click();
  const gate = await intercept(page, "/items/a/edit");
  await page.getByTestId("triage-apply-all").click();
  const first = await gate.pending;
  f.state.items[1].depends_on = ["a"];
  await page.getByTestId("eng-reload").click();
  await expect(page.getByTestId("triage-item-b")).toContainText("Item changed");
  await first.fallback();
  await expect(page.getByTestId("engineering-triage")).toContainText("Applied 2 of 3");
  await expect(page.getByTestId("eng-item-b")).toContainText("after #1");
  expect(f.calls.map(c => c.path)).toEqual(["/engineering/repos/r1/triage", "/engineering/items/a/edit", "/engineering/items/c/edit"]);
});

test("Engineering locks a selected recovery against repeats, bulk actions and triage through a failed read", async ({ page }) => {
  const f = await fake(page, { repos: [repo()], items: [item({ status: "failed", branch: "work", attempt: 1 }), item({ id: "b", number: 2 })],
    suggestions: [{ id: "i1", priority: "high", depends_on: [], conflicts: [] }] });
  await login(page);
  await open(page, "backlog");
  await page.getByTestId("eng-select-all").check();
  await page.getByTestId("triage-run").click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("triage-apply")).toBeVisible();
  const abandon = page.getByTestId("eng-abandon-i1"), gate = await intercept(page, "/items/i1/abandon");
  await abandon.click();
  await page.getByTestId("confirm-ok").click();
  const route = await gate.pending;
  await expect(page.getByTestId("eng-bulk")).toContainText("Waiting for: #1");
  for (const id of ["eng-bulk-priority", "eng-bulk-hold", "eng-bulk-queue", "triage-apply", "eng-abandon-i1", "eng-retry-i1"]) await expect(page.getByTestId(id)).toBeDisabled();
  await abandon.evaluate((b: HTMLButtonElement) => b.click());
  f.fail.set("GET /engineering", { status: 502, message: "Read unavailable" });
  await route.fallback();
  await expect(page.getByTestId("eng-load-error")).toContainText("Read unavailable");
  await expect(abandon).toHaveCount(0);
  await expect(page.getByTestId("eng-item-i1")).toContainText("Abandoned");
  await expect(page.getByTestId("triage-apply")).toBeEnabled();
  expect(posted(f, "/engineering/items/i1/abandon")).toHaveLength(1);
  expect(f.calls).toHaveLength(2);
});

test("Engineering installs a released launch before the delayed overview and rejects an older read", async ({ page }) => {
  const f = await fake(page, { repos: [repo()], items: [item({ status: "running", attempt: 1, run_key: "i1:1" })] });
  await login(page);
  await open(page, "missions");
  const release = page.getByTestId("eng-release-launch-i1");
  await expect(release).toBeVisible();
  const old = structuredClone(f.state), before = await intercept(page, "");
  await page.getByTestId("eng-reload").click();
  const stale = await before.pending;
  const after = await intercept(page, "");
  await release.click();
  await page.getByTestId("confirm-ok").click();
  const fresh = await after.pending;
  await expect(release).toHaveCount(0);
  await expect(page.getByTestId("eng-retry-i1")).toBeVisible();
  await stale.fulfill({ json: old });
  await fresh.fulfill({ status: 502, json: { error: { code: "READ_FAILED", message: "Delayed failure" } } });
  await expect(page.getByTestId("eng-load-error")).toContainText("Delayed failure");
  await expect(release).toHaveCount(0);
  await expect(page.getByTestId("eng-mission-i1")).toContainText("Launch released");
});

test("Engineering keeps an uncertain merge locked until a successful overview read", async ({ page }) => {
  const f = await fake(page, { repos: [repo()], items: [item({ status: "held", held_from: "merged", reason_code: "merge_confirmed", pr_state: "merged", pr_number: 3, confirmation: JSON.stringify({ payload: "seen" }) })] });
  await login(page);
  await open(page, "backlog");
  const release = page.getByTestId("eng-queue-i1");
  await release.click();
  f.fail.set("POST /engineering/items/i1/queue", { code: "REFRESH_FAILED", status: 502, message: "No confirmation",
    persisted: { held_from: "review", confirmation: null, reason_code: "github_error", detail: "No confirmation" } });
  f.fail.set("GET /engineering", { status: 502, message: "Offline" });
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-load-error")).toContainText("Offline");
  await expect(release).toBeDisabled();
  f.fail.clear();
  await page.getByTestId("eng-reload").click();
  await expect(release).toHaveCount(0);
  await expect(page.getByTestId("eng-refresh-i1")).toBeEnabled();
});

test("Engineering Overview links recovery holds and blocked launches without flagging an owner hold", async ({ page }) => {
  const reasons = ["publication_pending", "candidate_confirmation", "merge_confirmed", "budget", "owner_hold"];
  await fake(page, { repos: [repo({ team_id: "t", project_id: "p" })], teams: [{ project_id: "p", team_id: "t", name: "Team" }],
    items: [...reasons.map((reason_code, k) => item({ id: `r${k}`, number: k + 1, status: "held", reason_code, detail: `Diagnostic ${k}`, publication_pending: k < 2,
      candidates: k === 1 ? [{ pr_number: 7, pr_url: "https://github.com/acme/widgets/pull/7", pr_state: "open", pr_base: "main", head_sha: SHA, marked: false }] : [],
      confirmation: k === 1 || k === 2 ? JSON.stringify({ payload: "seen" }) : null, held_from: k === 2 ? "merged" : "queued", pr_number: k === 2 ? 3 : null, pr_state: k === 2 ? "merged" : "" })),
      item({ status: "running", number: 6, run_key: "i1:1", attempt: 1, reason_code: "recovery_blocked" })] });
  await login(page);
  await open(page, "overview");
  const list = page.getByTestId("eng-attention");
  await expect(list.locator("li")).toHaveCount(5);
  for (const step of ["Publication unresolved", "Inspect every candidate", "accept the verified merge", "Check usage", "Automatic replay has stopped"]) await expect(list).toContainText(step);
  await expect(list).not.toContainText("Diagnostic 4");
  await list.getByText("Open Missions").click();
  await expect(page.getByTestId("eng-mission-i1")).toContainText("Automatic replay has stopped");
});

test("Engineering invalidates single and bulk confirmations when the item changes under the dialog", async ({ page }) => {
  const f = await fake(page, { repos: [repo()], items: [item({ status: "held", held_from: "queued", reason_code: "blocked" })] });
  await login(page);
  await page.clock.install();
  await open(page, "backlog");
  const dialog = page.getByTestId("confirm-dialog");
  await page.getByTestId("eng-select-all").check();
  await page.getByTestId("eng-bulk-queue").click();
  await expect(dialog).toBeVisible();
  Object.assign(f.state.items[0], { held_from: "merged", pr_number: 8, pr_state: "merged", reason_code: "merge_confirmed", head_sha: SHA, confirmation: JSON.stringify({ payload: "seen" }) });
  await page.clock.fastForward(15100);
  await expect(dialog).toHaveCount(0);
  await page.getByTestId("eng-queue-i1").click();
  await expect(dialog).toContainText("rechecks PR #8");
  f.state.items[0].head_sha = OTHER;
  await page.clock.fastForward(15100);
  await expect(dialog).toHaveCount(0);
  expect(f.calls).toHaveLength(0);
});

test("Engineering recovery dialog describes the action, traps Tab and restores focus on Escape and Cancel", async ({ page }) => {
  await fake(page, { repos: [repo()], items: [item({ status: "failed", branch: "work" })] });
  await login(page);
  await open(page, "backlog");
  const trigger = page.getByTestId("eng-abandon-i1"), cancel = page.getByTestId("confirm-cancel"), ok = page.getByTestId("confirm-ok");
  await trigger.click();
  await expect(page.getByRole("alertdialog")).toHaveAccessibleDescription(/Engineering forgets/);
  await expect(cancel).toBeFocused();
  for (const [key, target] of [["Shift+Tab", ok], ["Tab", cancel], ["Tab", ok]] as const) {
    await page.keyboard.press(key);
    await expect(target).toBeFocused();
  }
  await page.keyboard.press("Escape");
  await expect(trigger).toBeFocused();
  await trigger.click();
  await cancel.click();
  await expect(trigger).toBeFocused();
});

test("Engineering uses reason codes with rewritten diagnostics and independent closure flags", async ({ page }) => {
  const cases = [
    ["settings_changed", "Review repository settings"], ["blocked", "Check capacity"], ["base_fetch_failed", "No attempt was used"],
    ["dispatch_closed", "Resolve the hold reason"], ["future_code", "Resolve the hold reason"], ["budget", "Check usage"],
    ["team_unavailable", "Choose an available team"], ["authority_changed", "authorize a new launch"], ["base_unknown", "Choose Queue for fresh verification"],
  ];
  await fake(page, { repos: [repo()], items: [...cases.map(([reason_code], index) => item({ id: `x${index}`, number: index + 1, status: "held", held_from: "queued", reason_code, detail: `Changed wording ${index}` })),
    item({ id: "failed", number: 11, status: "failed", issue_closed: true, branch: "work", detail: "Refused by studio" }),
    item({ id: "target", number: 12, status: "held", held_from: "review", pr_number: 9, pr_base: "", reason_code: "target_changed", detail: "New wording" }),
    item({ id: "launch", number: 13, status: "running", reason_code: "recovery_blocked", attempt: 1, run_key: "x", detail: "Review in Studio" }),
  ] });
  await login(page);
  await open(page, "backlog");
  for (const [index, [, step]] of cases.entries()) {
    const row = page.getByTestId(`eng-item-x${index}`);
    await expect(row).toContainText(`Changed wording ${index}`);
    await expect(row).toContainText(step);
    await expect(page.getByTestId(`eng-queue-x${index}`)).toBeVisible();
  }
  for (const action of ["retry-failed", "queue-failed", "queue-target"]) await expect(page.getByTestId(`eng-${action}`)).toHaveCount(0);
  await expect(page.getByTestId("eng-item-target")).toContainText("an unknown base");
  await expect(page.getByTestId("eng-item-launch")).toContainText("Automatic replay has stopped");
  await expect(page.getByTestId("eng-release-launch-launch")).toBeVisible();
});

test("Engineering distinguishes refused publication from a branch taken before any send", async ({ page }) => {
  const f = await fake(page, { repos: [repo()], items: [item({ status: "verified", branch: "fix", attempt: 1, commit: SHA })] });
  await login(page);
  await open(page, "prs");
  for (const [code, message, action] of [["ENG_GH_REMOTE", "Remote unavailable", "Release"], ["ENG_GH_BRANCH_TAKEN", "Existing branch", "Queue"]]) {
    f.fail.set("POST /engineering/items/i1/publish", { status: 409, code, message, persisted: action === "Release"
      ? { status: "held", held_from: "verified", reason_code: "publication_refused", detail: message }
      : { status: "held", held_from: "queued", reason_code: "branch_taken", detail: `Branch name taken by GitHub history. ${message}` } });
    await page.getByTestId("eng-publish-i1").click();
    await page.getByTestId("confirm-ok").click();
    await expect(page.getByTestId("eng-pr-i1")).toContainText(message);
    await expect(page.getByTestId("eng-pr-number-i1")).toHaveCount(0);
    await expect(page.getByTestId("eng-abandon-i1")).toBeVisible();
    await expect(page.getByTestId("eng-queue-i1")).toHaveText(action);
    await page.getByTestId("eng-queue-i1").click();
    if (action === "Queue") await expect(page.getByTestId("confirm-dialog")).toContainText("fresh attempt on a new branch");
    await page.getByTestId("confirm-ok").click();
    await expect(page.getByTestId("eng-notice")).toContainText(`${action}: #1`);
  }
  expect(f.state.items[0]).toMatchObject({ status: "queued", attempt: 1, branch: "", commit: "", reason_code: "" });
});

test("Engineering interrupted Ready and Merge detach by number after identical candidate reads and keep dependants blocked", async ({ page }) => {
  const rows = ["ready", "merge"].map((intent, n) => item({ id: intent, number: n + 1, status: "held", held_from: "review", intent,
    reason_code: "identity_unconfirmed", pr_number: n + 7, pr_state: n ? "open" : "draft", head_sha: SHA, published_sha: SHA, pr_base: "main",
    pr_url: `https://github.com/acme/widgets/pull/${n + 7}`, detail: "Ownership lost", conflicts: [intent] }));
  const f = await fake(page, { repos: [repo({ paused: true })], items: [...rows, item({ id: "peer", number: 3, status: "queued", depends_on: ["ready", "merge"] })] });
  await login(page);
  await open(page, "missions");
  for (const row of rows) {
    const path = `/engineering/items/${row.id}`, card = page.getByTestId(`eng-mission-${row.id}`);
    const candidates = [{ ...identity(row), marked: false }];
    const loss = { status: 409, code: "ENG_GH_NOT_OURS", message: "Ownership lost", candidates };
    f.fail.set(`POST ${path}/abandon`, loss);
    f.fail.set(`POST ${path}/refresh`, loss);
    const abandon = page.getByTestId(`eng-abandon-${row.id}`);
    await abandon.click();
    await expect(page.getByTestId("confirm-dialog")).toContainText("Dependent items stay blocked");
    await page.getByTestId("confirm-ok").click();
    await expect(card).toContainText("Inspect every candidate before choosing Abandon again");
    const observation = token(row);
    expect(observation).not.toBe("");
    await page.getByTestId(`eng-refresh-${row.id}`).click();
    await expect(page.getByTestId("eng-notice")).toContainText("Nothing changed yet");
    expect(token(row)).toBe(observation);
    await expect(card.getByRole("button", { name: /Use #/ })).toHaveCount(0);
    await abandon.click();
    await expect(page.getByTestId("confirm-dialog")).toContainText(`head ${SHA}`);
    await page.getByTestId("confirm-ok").click();
    await expect(card).toContainText("Abandoned");
    expect(posted(f, `${path}/abandon`).map(c => c.body)).toEqual([{}, { observation }]);
    expect(row).toMatchObject({ status: "held", reason_code: "abandoned", intent: "", candidates: [], pr_number: null });
  }
  await expect(page.getByTestId("eng-mission-peer")).toContainText("waits for #1 to merge");
});

test("Engineering reload uses saved candidates and the server marker even with no links or error details", async ({ page }) => {
  const candidates = [{ pr_number: 87, pr_url: "https://github.com/acme/widgets/pull/87", pr_state: "open", pr_base: "main", head_sha: OTHER, marked: false }];
  const row = item({ status: "held", held_from: "verified", reason_code: "identity_unconfirmed", publication_pending: true, marker: "<!-- custom:remote -->",
    candidates, confirmation: JSON.stringify({ candidates }), detail: "Ownership unknown" });
  const f = await fake(page, { repos: [repo()], items: [row] });
  await login(page);
  await open(page, "prs");
  const card = page.getByTestId("eng-pr-i1");
  await expect(card.locator("code")).toHaveText(row.marker);
  await expect(card.getByRole("link", { name: "#87" })).toHaveAttribute("href", candidates[0].pr_url);
  await card.getByRole("button", { name: "Use #87 for Refresh" }).click();
  f.fail.set("POST /engineering/items/i1/refresh", { status: 409, code: "ENG_GH_NOT_OURS", message: "Ownership changed", marker: "<!-- diagnostic marker -->" });
  await page.getByTestId("eng-refresh-i1").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Expected marker: <!-- diagnostic marker -->");
  expect(f.calls[0].body).toEqual({ pr_number: 87 });
  await page.reload();
  if (await page.getByTestId("activity-engineering").getAttribute("aria-pressed") !== "true") await open(page);
  await page.getByTestId("eng-nav-prs").click();
  await expect(card.getByRole("button", { name: "Use #87 for Refresh" })).toBeVisible();
  await expect(page.getByTestId("eng-pr-number-i1")).toHaveValue("");
});

test("Engineering ordinary edits to a published description land directly and replacement work retires earlier evidence", async ({ page }) => {
  const pr = { pr_number: 6, pr_state: "open", pr_base: "main", head_sha: SHA, published_sha: SHA, pr_url: "https://github.com/acme/widgets/pull/6" };
  const rows = ["revise", "retry", "queue"].map((id, n) => item({ id, number: n + 2, status: "held", held_from: n === 1 ? "failed" : n ? "queued" : "verified",
    reason_code: n ? "owner_hold" : "publication_absent", confirmation: JSON.stringify({ payload: "old" }), proof: true, branch: `old-${id}`, commit: SHA }));
  await fake(page, { repos: [repo()], items: [item({ ...pr, status: "review" }), ...rows], remote: { i1: { ...pr, pr_state: "merged", changed_payload: "edited" } } });
  await login(page);
  await open(page, "prs");
  await page.getByTestId("eng-refresh-i1").click();
  await expect(page.getByTestId("eng-pr-i1")).toContainText("Merged");
  await expect(page.getByTestId("eng-queue-i1")).toHaveCount(0);
  await expect(page.getByTestId("eng-refresh-i1")).toHaveCount(0);
  await page.getByTestId("eng-revise-open-revise").click();
  await page.getByTestId("eng-revise-text-revise").fill("Replace the result");
  await page.getByTestId("eng-revise-submit-revise").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Asked for a revision");
  await page.getByTestId("eng-nav-backlog").click();
  for (const row of rows) {
    if (row.id !== "revise") {
      await page.getByTestId(`eng-${row.id}-${row.id}`).click();
      await page.getByTestId("confirm-ok").click();
    }
    const card = page.getByTestId(`eng-item-${row.id}`);
    await expect(card).toContainText("Queued");
    await expect(page.getByTestId(`eng-refresh-${row.id}`)).toHaveCount(0);
    expect(project(row)).toMatchObject({ status: "queued", observation: "", pr_number: null, candidates: [] });
    await expect(card).not.toContainText("PR #6");
  }
});

test("Engineering owner admission races surface the current 409 diagnostics and lock busy items", async ({ page }) => {
  const row = item({ status: "failed", attempt: 1, branch: "work" });
  const f = await fake(page, { repos: [repo()], items: [row] });
  await login(page);
  await open(page, "backlog");
  for (const [action, code, message, persisted] of [
    ["queue", "BAD_STATUS", "Refresh to resolve the GitHub condition before continuing", { reason_code: "github_error" }],
    ["hold", "BAD_STATUS", "a running item cannot be held", { status: "running", mission_id: "running", reason_code: "" }],
    ["refresh", "ITEM_BUSY", "Another operation is in progress", { busy: true }],
  ] as const) {
    f.fail.set(`POST /engineering/items/i1/${action}`, { status: 409, code, message, persisted });
    await page.getByTestId(`eng-${action}-i1`).click();
    if (action === "queue") await page.getByTestId("confirm-ok").click();
    await expect(page.getByTestId("eng-notice")).toContainText(message);
    await expect(page.getByTestId("eng-queue-i1")).toHaveCount(0);
  }
  await expect(page.getByTestId("eng-item-i1")).toContainText("Another operation is in progress. Wait for it to finish.");
  Object.assign(row, { busy: false, status: "failed" });
  await page.getByTestId("eng-reload").click();
  f.fail.set("POST /engineering/items/i1/retry", { status: 409, code: "ATTEMPTS_EXHAUSTED", message: "all 3 attempts are used (3 made)", persisted: { attempt: 3 } });
  await page.getByTestId("eng-retry-i1").click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-notice")).toContainText("all 3 attempts are used (3 made)");
  await expect(page.getByTestId("eng-item-i1")).toContainText("Attempt limit reached");
});

test("Engineering detaches only a stable set of candidates and retains marked history", async ({ page }) => {
  const f = await fake(page, { repos: [repo()], items: [item({ status: "held", held_from: "verified", reason_code: "publication_pending", publication_pending: true, attempt: 2, branch: "fix" })] });
  await login(page);
  await open(page, "prs");
  const candidates = [7, 9].map(n => ({ pr_number: n, pr_url: `https://github.com/acme/widgets/pull/${n}`, pr_base: "main", pr_state: "closed", marked: n === 7, head_sha: SHA }));
  for (const [index, sha] of [SHA, OTHER, OTHER].entries()) {
    candidates[1].head_sha = sha;
    const message = `Cannot identify the PR for fix: ${candidates.map(c => `#${c.pr_number} ${c.pr_url} (closed, head ${c.head_sha})`).join(", ")}. Expected marker: <!-- waw-engineering-item: i1 -->`;
    f.fail.set("POST /engineering/items/i1/abandon", { status: 409, code: "ENG_GH_AMBIGUOUS", message, candidates });
    await page.getByTestId("eng-abandon-i1").click();
    const observation = token(f.state.items[0]);
    if (index) await expect(page.getByTestId("confirm-dialog")).toContainText("detaches only an unchanged, previously observed set");
    await page.getByTestId("confirm-ok").click();
    if (index < 2) {
      await expect(page.getByTestId("eng-notice")).toContainText(index ? "Nothing changed yet. Held: GitHub observation changed: candidate #9 head_sha" : `Nothing was abandoned. ${message}`);
      await expect(page.getByTestId("eng-pr-i1").getByRole("link", { name: "#9", exact: true })).toHaveAttribute("href", candidates[1].pr_url);
      await expect(page.getByTestId("eng-pr-i1")).toContainText(`head ${sha}`);
    }
    await expect.poll(() => f.calls[index]?.body).toEqual(index ? { observation } : {});
  }
  await expect(page.getByTestId("eng-notice")).toContainText("Abandoned work on #1");
  await page.getByTestId("eng-nav-missions").click();
  const card = page.getByTestId("eng-mission-i1");
  await card.locator("summary").click();
  for (const text of ["Abandoned PR #7", "marker and branch match", "Abandoned PR #9", "ownership unconfirmed", "head def"]) await expect(card).toContainText(text);
});

test("Engineering rechecks edited merges on Release and bulk Queue and withdraws failed confirmations", async ({ page }) => {
  const remote = { i1: { pr_number: 5, pr_url: "https://github.com/acme/widgets/pull/5", pr_state: "merged", head_sha: SHA, pr_base: "main", changed_payload: "edit1" } };
  const f = await fake(page, { repos: [repo()], items: [item({ status: "held", held_from: "verified", reason_code: "publication_pending", publication_pending: true, commit: SHA, branch: "fix" })], remote });
  await login(page);
  await open(page, "backlog");
  const row = page.getByTestId("eng-item-i1"), notice = page.getByTestId("eng-notice"), release = page.getByTestId("eng-queue-i1");
  await page.getByTestId("eng-refresh-i1").click();
  await expect(row).toContainText("Inspect the edited title and body");
  const accept = async () => {
    await release.click();
    await expect(page.getByTestId("confirm-dialog")).toContainText("The title or body was changed on GitHub. The merged commit is the verified one.");
    await page.getByTestId("confirm-ok").click();
  };
  remote.i1.changed_payload = "edit2";
  await accept();
  await expect(notice).toContainText("Nothing changed yet. Held: GitHub observation changed: payload");
  await row.getByRole("checkbox").check();
  await page.getByTestId("eng-bulk-queue").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("accepts the verified merge only if the observation is unchanged");
  await expect(page.getByTestId("confirm-dialog")).toContainText("Payload digest: edit2");
  remote.i1.changed_payload = "edit3";
  await page.getByTestId("confirm-ok").click();
  await expect(notice).toContainText("Queued 0. Released 0. Merged 0. Skipped: #1: Nothing changed yet. Held: GitHub observation changed: payload");
  await row.getByRole("checkbox").check();
  await page.getByTestId("eng-bulk-queue").click();
  invalidate(f.state.items[0]); // Another reader consumed the confirmation while the dialog was open.
  await page.getByTestId("confirm-ok").click();
  await expect(notice).toContainText(`Skipped: #1: Nothing changed yet. Held: ${staleMessage}`);
  await expect(row).toContainText("Previous confirmation withdrawn");
  await page.getByTestId("eng-refresh-i1").click();
  await expect(release).toHaveText("Release to accept merge");
  for (const [status, code, message] of [[502, "REFRESH_FAILED", "GitHub unavailable"], [409, "ENG_GH_MERGED", "Merge unconfirmed; refresh before accepting or abandoning it"]] as const) {
    f.fail.set("POST /engineering/items/i1/queue", { status, code, message,
      persisted: { held_from: "review", confirmation: null, reason_code: status === 502 ? "github_error" : "confirmation_pending", detail: message } });
    await accept();
    await expect(notice).toContainText(message);
    await expect(release).toHaveCount(0);
    await expect(row).toContainText("Choose Refresh to confirm the merge again");
    await page.getByTestId("eng-refresh-i1").click();
    await expect(release).toHaveText("Release to accept merge");
  }
  f.fail.clear();
  await accept();
  await expect(notice).toContainText("Release to accept merge: #1");
  expect(f.state.items[0].status).toBe("merged");
});

test("Engineering explains changed feedback and prevents edits during protected GitHub operations", async ({ page }) => {
  const pr = { status: "held", held_from: "review", pr_number: 2, pr_state: "open", pr_base: "main", commit: SHA, published_sha: SHA, head_sha: SHA, attempt: 1 };
  await fake(page, { repos: [repo()], items: [item({ ...pr, reason_code: "feedback_changed", detail: "Selection expired", missions: [{ attempt: 1, kind: "revision", status: "released", reselect: true }] }),
    item({ ...pr, id: "changed", number: 2, pr_number: 3, held_from: "queued", reason_code: "revision_changed" }),
    item({ ...pr, id: "queued", number: 3, pr_number: 4, merge_queued: true, reason_code: "merge_queued" }),
    item({ ...pr, id: "active", number: 4, pr_number: 5, intent: "ready", reason_code: "operation_uncertain" }),
    item({ ...pr, id: "withdrawn", number: 5, pr_number: 6, pr_state: "merged", reason_code: "confirmation_pending", detail: "Previous confirmation withdrawn; refresh to confirm the pull request" }),
    item({ id: "sending", number: 6, status: "verified", branch: "fix", intent: "publish", busy: true }),
    item({ ...pr, id: "spent", number: 7, pr_number: 7, held_from: "failed", reason_code: "mission_failed", attempt: 20 }),
  ] });
  await login(page);
  await open(page, "backlog");
  for (const id of ["queued", "active"]) {
    await page.getByTestId(`eng-item-${id}`).locator(".eng-title").click();
    await page.getByTestId("eng-triage-conflicts").fill("key");
    await expect(page.getByTestId("eng-triage-save")).toBeDisabled();
  }
  await expect(page.getByTestId("eng-item-withdrawn")).toContainText("Choose Refresh to confirm the merge again");
  await expect(page.getByTestId("eng-abandon-withdrawn")).toBeVisible();
  await expect(page.getByTestId("eng-item-changed")).toContainText("Restore the PR and access");
  await expect(page.getByTestId("eng-item-sending")).toContainText("Another operation is in progress");
  await expect(page.getByTestId("eng-item-spent")).toContainText("Close the PR on GitHub, then choose Refresh to check its state");
  for (const action of ["refresh-sending", "abandon-sending", "retry-spent", "queue-spent"]) await expect(page.getByTestId(`eng-${action}`)).toHaveCount(0);
  await page.getByTestId("eng-nav-missions").click();
  const card = page.getByTestId("eng-mission-i1");
  await expect(card).toContainText("Inspect the PR and choose Refresh before Release");
  await card.locator("summary").click();
  await expect(card).toContainText("Feedback was not delivered");
});

test("Engineering waits for launching attempts and checks Studio even without a key", async ({ page }) => {
  const f = await fake(page, { repos: [repo()], recoveredMission: "restored", items: [item({ status: "running", attempt: 1, launching: true, run_key: "i1:1" }),
    item({ id: "lost", number: 2, attempt: 2, status: "running" }), item({ id: "found", number: 3, attempt: 1, status: "running" }),
    item({ id: "broken", number: 4, status: "running" })] });
  await login(page);
  await open(page, "missions");
  await expect(page.getByTestId("eng-mission-i1")).toContainText("Launching in Studio");
  for (const action of ["refresh-i1", "release-launch-i1"]) await expect(page.getByTestId(`eng-${action}`)).toHaveCount(0);
  await page.getByTestId("eng-refresh-broken").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("Refresh records that the attempt is unknown.");
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-mission-broken")).toContainText("Cannot establish the launch attempt; repair the reservation before checking Studio");
  await expect(page.getByTestId("eng-refresh-broken")).toHaveCount(0);
  await expect(page.getByTestId("eng-release-launch-broken")).toHaveCount(0);
  await page.getByTestId("eng-release-launch-found").click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Studio has this mission");
  await page.getByTestId("eng-refresh-found").click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-mission-found")).toContainText("restored");
  f.state.recoveredMission = "";
  await page.getByTestId("eng-refresh-lost").click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-mission-lost")).toContainText("Launch recovery blocked");
  await page.getByTestId("eng-release-launch-lost").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("Studio confirms there is no mission");
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-mission-lost")).toContainText("Launch released after Studio confirmed no mission");
  await expect(page.getByTestId("eng-retry-lost")).toBeVisible();
});

test("Engineering allows an owner to override labels while closed and unavailable issues need sync", async ({ page }) => {
  const reasons = ["Issue labels no longer match automatic selection",
    "Automatic selection changed",
    "Issue closed during dispatch; reopen the issue on GitHub and sync", "Closed on GitHub",
    "Issue is closed, locked or unavailable here; reopen the issue on GitHub and sync, or restore access in this repository"];
  const codes = ["issue_labels", "selection_changed", "dispatch_closed", "dispatch_closed", "issue_unavailable"];
  const f = await fake(page, { repos: [repo()], items: reasons.map((detail, i) => item({ id: `s${i}`, number: i + 1, status: "held", held_from: "queued", reason_code: codes[i], issue_closed: i >= 2, detail })) });
  await login(page);
  await open(page, "backlog");
  for (const [i, reason] of reasons.entries()) {
    const row = page.getByTestId(`eng-item-s${i}`);
    await expect(row).toContainText(reason);
    await expect(page.getByTestId(`eng-queue-s${i}`)).toHaveCount(i < 2 ? 1 : 0);
    if (i >= 2) await expect(row).toContainText("Sync issues");
  }
  await page.getByTestId("eng-queue-s0").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("Closed, locked or transferred issues cannot start");
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-item-s0")).toContainText("Queued");
  expect(f.calls.map(c => c.path)).toEqual(["/engineering/items/s0/queue"]);
});

test("Engineering holds an incomplete update to a known PR until explicit Release", async ({ page }) => {
  const url = "https://github.com/acme/widgets/pull/9";
  const f = await fake(page, { repos: [repo()], items: [item({ status: "verified", branch: "fix", commit: SHA, published_sha: OTHER, pr_number: 9, pr_url: url, pr_base: "main", pr_state: "open" })],
    remote: { i1: { pr_number: 9, pr_url: url, pr_state: "open", pr_base: "main", head_sha: SHA, remote_head: SHA, complete: false } } });
  const message = `Publication incomplete on PR #9 ${url}; inspect GitHub and refresh`;
  f.fail.set("POST /engineering/items/i1/publish", { status: 409, code: "ENG_GH_INCOMPLETE", message, persisted: interrupted("publish", message) });
  await login(page);
  await open(page, "prs");
  await page.getByTestId("eng-publish-i1").click();
  await page.getByTestId("confirm-ok").click();
  const card = page.getByTestId("eng-pr-i1");
  await expect(page.getByTestId("eng-notice")).toContainText(message);
  await expect(card.getByRole("button")).toHaveText(["Refresh"]);
  await expect(card.getByRole("textbox")).toHaveCount(0);
  await page.getByTestId("eng-refresh-i1").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Held: Publication incomplete: expected abc");
  await expect(page.getByTestId("eng-queue-i1")).toHaveText("Release");
  await expect(page.getByTestId("eng-publish-i1")).toHaveCount(0);
});

test("Engineering keeps an unidentified publication frozen until an owner selects the marked PR", async ({ page }) => {
  const url = "https://github.com/acme/widgets/pull/9";
  const f = await fake(page, { repos: [repo()], items: [item({ status: "held", held_from: "verified", reason_code: "publication_pending", branch: "fix", commit: SHA, publication_pending: true })],
    remote: { i1: { pr_number: 9, pr_url: url, pr_state: "draft", pr_base: "main", head_sha: SHA, remote_head: SHA, complete: false } } });
  await login(page);
  await open(page, "prs");
  const card = page.getByTestId("eng-pr-i1"), input = page.getByTestId("eng-pr-number-i1"), refresh = page.getByTestId("eng-refresh-i1");
  const candidates = [{ pr_number: 9, pr_url: url, pr_state: "open", head_sha: SHA, pr_base: "main", marked: false }];
  for (const [code, message] of [["ENG_GH_CHANGED", `PR #9 ${url} changed during confirmation (head); inspect GitHub and refresh`],
    ["ENG_GH_AMBIGUOUS", `Cannot identify the PR for fix: #9 ${url} (open, head ${SHA}). Expected marker: <!-- waw-engineering-item: i1 -->`]]) {
    f.fail.set("POST /engineering/items/i1/refresh", { status: 409, code, message, candidates: code === "ENG_GH_AMBIGUOUS" ? candidates : undefined,
      persisted: { reason_code: "identity_unconfirmed", detail: message } });
    await refresh.click();
    await expect(card).toContainText(message);
    await expect(page.getByTestId("eng-abandon-i1")).toBeVisible();
    await expect(page.getByTestId("eng-notice")).toContainText(message);
  }
  await expect(input).toHaveValue("");
  await input.fill("0");
  await expect(refresh).toBeDisabled();
  await expect(card.locator("code")).toHaveText("<!-- server marker -->");
  await expect(card.getByRole("link", { name: "#9" })).toHaveAttribute("href", url);
  await card.getByRole("button", { name: "Use #9 for Refresh" }).click();
  await expect(input).toHaveValue("9");
  f.fail.set("POST /engineering/items/i1/refresh", { status: 409, code: "ENG_GH_NOT_OURS", message: "Marker unconfirmed", candidates,
    persisted: { reason_code: "identity_unconfirmed", detail: "Marker unconfirmed" } });
  await refresh.click();
  await expect(card).toContainText("Marker unconfirmed");
  f.fail.clear();
  await refresh.click();
  await expect(card).toContainText("Publication incomplete: expected abc");
  await expect(input).toHaveCount(0);
  await expect(page.getByTestId("eng-queue-i1")).toHaveText("Release");
  expect(f.calls.map(c => c.body)).toEqual([{}, {}, { pr_number: 9 }, { pr_number: 9 }]);
});

test("Engineering abandons branch-only publication only on a stable observation", async ({ page }) => {
  const f = await fake(page, { repos: [repo()], items: [item({ status: "held", held_from: "verified", reason_code: "operation_uncertain", publication_pending: true, branch: "fix", commit: SHA, intent: "publish" })], remote: { i1: {} } });
  await login(page);
  await open(page, "prs");
  const abandon = async () => {
    await page.getByTestId("eng-abandon-i1").click();
    await expect(page.getByTestId("confirm-dialog")).toContainText("Abandon again to confirm");
    await page.getByTestId("confirm-ok").click();
  };
  for (const head of [null, SHA, OTHER]) {
    if (head) f.state.remote.i1 = { absent: true, remote_head: head };
    await abandon();
    await expect(page.getByTestId("eng-notice")).toContainText(head === OTHER ? "GitHub observation changed: remote_head" : head ? `Nothing was abandoned. No PR found for fix (branch ${head})` : "Nothing was abandoned. Publication unresolved");
    await expect(page.getByTestId("eng-pr-i1").getByRole("button")).toHaveText(["Refresh", "Abandon"]);
  }
  await abandon();
  await expect(page.getByTestId("eng-notice")).toHaveText(/Abandoned work on #1/);
  await expect(page.getByTestId("eng-pr-i1")).toHaveCount(0);
});

test("Engineering requires informed confirmation after a closed head changes or a disputed merge appears", async ({ page }) => {
  const f = await fake(page, { repos: [repo()], items: [item({ status: "held", held_from: "review", attempt: 2, pr_number: 7, pr_state: "closed", pr_base: "main", head_sha: SHA, commit: SHA, published_sha: SHA })],
    remote: { i1: { pr_state: "closed", pr_base: "main", head_sha: OTHER } } });
  await login(page);
  await open(page, "prs");
  for (const [head, state, reason] of [[SHA, "closed", `head ${OTHER} differs from published ${SHA}`], [OTHER, "merged", "GitHub does not confirm"], [OTHER, "merged", "Abandoned work on #1"]]) {
    f.state.remote.i1.pr_state = state;
    await page.getByTestId("eng-abandon-i1").click();
    await expect(page.getByTestId("confirm-dialog")).toContainText(`head ${head}, base main`);
    await page.getByTestId("confirm-ok").click();
    await expect(page.getByTestId("eng-notice")).toContainText(reason);
  }
  expect(f.state.items[0].abandoned_prs).toMatchObject([{ attempt: 2, head_sha: OTHER, pr_state: "merged" }]);
});

test("Engineering shows omitted feedback and blocks dependants until the owner accepts the verified merge", async ({ page }) => {
  const url = "https://github.com/acme/widgets/pull/2";
  const f = await fake(page, { repos: [repo()], items: [item({ status: "held", held_from: "review", pr_state: "open", pr_base: "main", pr_number: 2, pr_url: url,
    commit: SHA, published_sha: SHA, head_sha: SHA, reason_code: "feedback_oversized", feedback_omitted: 3, feedback_oversized: 2, feedback: "Review", detail: `Feedback event exceeds the revision budget; review ${url}` }),
    item({ id: "wait", number: 3, status: "queued", depends_on: ["i1"] })], remote: { i1: { pr_state: "merged", pr_base: "main", head_sha: SHA } } });
  await login(page);
  await open(page, "prs");
  for (const section of ["prs", "missions"]) {
    await page.getByTestId(`eng-nav-${section}`).click();
    await expect(page.getByText("3 feedback observations omitted", { exact: true })).toBeVisible();
    await expect(page.getByText(/2 oversized feedback events/)).toBeVisible();
    await expect(page.getByRole("link", { name: "Review feedback on GitHub" })).toHaveAttribute("href", url);
    await expect(page.getByText(/Feedback event exceeds/)).toBeVisible();
  }
  await page.getByTestId("eng-refresh-i1").click();
  await expect(page.getByTestId("eng-mission-i1")).toContainText("Choose Release to accept the verified merge");
  await expect(page.getByTestId("eng-mission-wait")).toContainText("waits for #1 to merge");
  await page.getByTestId("eng-queue-i1").click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-mission-wait")).not.toContainText("waits for #1 to merge");
  expect(f.state.items[0].status).toBe("merged");
});

test("Engineering releases a missing launch only after Studio confirms absence and retains diagnostics", async ({ page }) => {
  const f = await fake(page, { repos: [repo({ paused: true })], items: [
    item({ status: "running", attempt: 2, run_key: "i1:2", branch: "keep", conflicts: ["api"], reason_code: "snapshot_missing", detail: "Launch recovery blocked: frozen input unavailable; inspect Studio",
      missions: [{ attempt: 2, kind: "revision", status: "recovery_blocked", authority: "retry", run_key: "i1:2", mission_id: "" }] }),
    item({ id: "other", number: 2, status: "queued", conflicts: ["api"] }),
  ] });
  await login(page);
  await open(page, "missions");
  const card = page.getByTestId("eng-mission-i1"), release = page.getByTestId("eng-release-launch-i1");
  await expect(card).toContainText("Release launch if there is none");
  await expect(page.getByTestId("eng-abandon-i1")).toHaveCount(0);
  await release.click();
  for (const text of ["Studio confirms there is no mission", "attempt stays counted", "History and diagnostics are kept", "Retry starts the next attempt"]) await expect(page.getByTestId("confirm-dialog")).toContainText(text);
  await page.getByTestId("confirm-cancel").click();
  expect(f.calls).toHaveLength(0);
  const path = "/engineering/items/i1/release-launch";
  for (const [status, code, message] of [[409, "ITEM_BUSY", "Launch still in progress"], [503, "LAUNCH_UNKNOWN", "Cannot confirm launch in Studio: unavailable"]] as const) {
    f.fail.set(`POST ${path}`, { status, code, message, persisted: status === 503 ? { reason_code: "studio_unavailable", detail: message } : undefined });
    await release.click();
    await page.getByTestId("confirm-ok").click();
    await expect(page.getByTestId("eng-notice")).toContainText(message);
    await expect(card).toContainText("Running");
  }
  f.fail.clear();
  await release.click();
  await page.getByTestId("confirm-ok").click();
  await expect(card).toContainText("Choose Retry to start the next attempt");
  expect(posted(f, path).map(c => c.body)).toEqual([null, null, null]);
  await expect(release).toHaveCount(0);
  await card.locator("summary").click();
  for (const text of ["Attempt 2 · revision · released", "Authorized by: automatic retry", "Cannot confirm launch in Studio: unavailable", "keep"]) await expect(card).toContainText(text);
  await expect(page.getByTestId("eng-mission-other")).toContainText("shares “api”");
  await page.getByTestId("eng-retry-i1").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("Attempts remaining: 1.");
  await page.getByTestId("confirm-ok").click();
  await expect(card).toContainText("Retry queued (attempt 3 of 3)");
});

test("Engineering abandons unpublished results at the hard limit without losing history or promising another Queue", async ({ page }) => {
  const f = await fake(page, { repos: [repo({ max_attempts: 20 })], items: [
    item({ status: "failed", attempt: 20, branch: "feature", commit: SHA, conflicts: ["db"], missions: [
      { attempt: 20, status: "failed", run_key: "i1:20", kind: "revision", candidate: OTHER, authority: "owner" }] }),
    item({ id: "q", number: 2, status: "queued", branch: "existing", conflicts: ["db"] }),
    item({ id: "v", number: 3, status: "verified", branch: "ready", commit: SHA }),
    item({ id: "h", number: 4, status: "held", held_from: "failed", attempt: 20, commit: SHA }),
    item({ id: "no", number: 5, status: "failed", attempt: 20 }),
    item({ id: "done", number: 6, status: "merged", branch: "old" }),
    item({ id: "busy", number: 7, status: "held", branch: "busy", intent: "publish", pr_number: 9 }),
  ] });
  await login(page);
  await open(page, "backlog");
  await page.getByTestId("eng-filter-status").selectOption("all");
  for (const id of ["q", "v", "h", "i1"]) await expect(page.getByTestId(`eng-abandon-${id}`)).toBeVisible();
  for (const id of ["no", "done", "busy"]) await expect(page.getByTestId(`eng-abandon-${id}`)).toHaveCount(0);
  await page.getByTestId("eng-nav-missions").click();
  const card = page.getByTestId("eng-mission-i1");
  await card.locator("summary").click();
  await expect(card).toContainText(`Unverified candidate: ${OTHER}`);
  await expect(card.locator("dl")).toContainText(SHA.slice(0, 8));
  await expect(card.locator("dl")).not.toContainText(OTHER.slice(0, 8));
  await page.getByTestId("eng-abandon-i1").click();
  const dialog = page.getByTestId("confirm-dialog");
  for (const text of ["Abandon unpublished work on #1?", "forgets the verified or failed result", "Nothing is deleted", "Attempt limit reached", "finish the work manually"]) await expect(dialog).toContainText(text);
  await expect(dialog).not.toContainText("next Queue");
  await page.getByTestId("confirm-ok").click();
  await expect(card).toContainText("Abandoned");
  await expect(card).toContainText("Attempt limit reached");
  await expect(card).toContainText(`Unverified candidate: ${OTHER}`);
  await expect(page.getByTestId("eng-queue-i1")).toHaveCount(0);
  await expect(page.getByTestId("eng-mission-q")).not.toContainText("shares “db”");
  expect(f.state.items[0]).toMatchObject({ status: "held", attempt: 20, commit: "", branch: "" });
});

test("Engineering preserves a closed PR discovered during abandonment and separates a disputed merge from landing", async ({ page }) => {
  const f = await fake(page, { repos: [repo()], items: [
    item({ status: "held", held_from: "verified", reason_code: "publication_pending", publication_pending: true, commit: SHA, branch: "work" }),
    item({ id: "merged", number: 2, status: "verified", commit: SHA, published_sha: OTHER, pr_number: 22, pr_state: "open", pr_base: "main", branch: "other" }),
    item({ id: "wait", number: 3, status: "queued", depends_on: ["merged"] }),
  ], remote: { i1: { pr_number: 21, pr_state: "closed", pr_url: "https://github.com/acme/widgets/pull/21", pr_base: "main", head_sha: SHA, complete: true },
    merged: { pr_state: "merged", pr_base: "main", head_sha: OTHER } } });
  await login(page);
  await open(page, "prs");
  await page.getByTestId("eng-abandon-i1").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("keeps any PR it finds");
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Kept PR #21");
  await expect(page.getByTestId("eng-pr-i1")).toContainText("Reopen it on GitHub");
  await expect(page.getByTestId("eng-queue-i1")).toHaveCount(0);
  await page.getByTestId("eng-refresh-merged").click();
  await expect(page.getByTestId("eng-pr-merged")).toContainText("Inspect the disputed merge on GitHub");
  await expect(page.getByTestId("eng-queue-merged")).toHaveCount(0);
  await page.getByTestId("eng-abandon-merged").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("does not undo the merge on GitHub or satisfy dependent items");
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Abandoned work on #2");
  await page.getByTestId("eng-nav-missions").click();
  await expect(page.getByTestId("eng-mission-wait")).toContainText("waits for #2 to merge");
  expect(f.state.items[1]).toMatchObject({ status: "held", pr_number: null });
});

test("Engineering validates a replacement beside locked settings and keeps server refusals next to the path", async ({ page }) => {
  const f = await fake(page, { repos: [repo({ error: "Checkout missing" })], items: [item({ status: "verified", commit: SHA })] });
  await login(page);
  await open(page, "repos");
  await page.getByTestId("eng-repo-edit-r1").click();
  await expect(page.getByTestId("eng-repo-r1")).toContainText("choose Replace checkout");
  await page.getByTestId("eng-replace-r1").click();
  await page.getByTestId("eng-replace-path-r1").fill("/srv/second");
  const path = "/engineering/repos/r1/replace-checkout";
  for (const [code, message] of [["ENG_GH_COMMIT", `Replacement checkout lacks commit ${SHA}`], ["ENG_GH_COMMIT", `commit ${SHA} is not built on base ${BASE}; deepen a shallow clone and try again`], ["REPO_BUSY", "Outstanding work changed; validate the replacement again"]]) {
    f.fail.set(`POST ${path}`, { status: 409, code, message });
    await page.getByTestId("eng-replace-save-r1").click();
    await expect(page.getByTestId("eng-replace-error-r1")).toHaveText(message);
    await expect(page.getByTestId("eng-replace-path-r1")).toHaveValue("/srv/second");
  }
  f.fail.clear();
  await page.getByTestId("eng-replace-save-r1").click();
  await expect(page.getByTestId("eng-settings-path")).toHaveValue("/srv/second");
  await expect(page.getByTestId("eng-settings-base")).toBeDisabled();
  expect(posted(f, path).at(-1)?.body).toEqual({ path: "/srv/second" });
});

test("Engineering refresh records a closed PR from the first publication before confirming abandonment", async ({ page }) => {
  const f = await fake(page, { repos: [repo()], items: [item({ status: "held", held_from: "verified", reason_code: "operation_uncertain", publication_pending: true, intent: "publish", branch: "fix", commit: SHA })],
    remote: { i1: { pr_number: 42, pr_state: "closed", pr_url: "https://github.com/acme/widgets/pull/42", pr_base: "main", head_sha: SHA, complete: true } } });
  await login(page);
  await open(page, "prs");
  const card = page.getByTestId("eng-pr-i1");
  await expect(card.getByRole("button")).toHaveText(["Refresh", "Abandon"]);
  await page.getByTestId("eng-refresh-i1").click();
  await expect(card.getByRole("link", { name: "#42" })).toHaveAttribute("href", f.state.remote.i1.pr_url);
  await expect(card).toContainText("Reopen it on GitHub and choose Refresh");
  await expect(card).not.toContainText("Release and Publish again");
  await expect(page.getByTestId("eng-queue-i1")).toHaveCount(0);
  await page.getByTestId("eng-abandon-i1").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("Abandon PR #42?");
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Abandoned work on #1.");
  await expect(card).toHaveCount(0);
});

test("Engineering Ready and Merge recheck verification at POST and Refresh clears a missing head", async ({ page }) => {
  const f = await fake(page, { repos: [repo()], items: ["ready", "merge"].map((id, n) => item({ id, number: n + 1,
    status: "review", pr_number: n + 4, pr_base: "main", pr_state: n ? "open" : "draft", ci: "passed", approved: true, published_sha: SHA, head_sha: SHA })),
    remote: { merge: { pr_state: "open", pr_base: "main", ci: "passed" } } });
  await login(page);
  await open(page, "prs");
  for (const id of ["ready", "merge"]) {
    const button = page.getByTestId(`eng-${id}-${id}`);
    await button.click();
    const row = f.state.items.find((i: Json) => i.id === id);
    row.head_sha = OTHER;
    const response = page.waitForResponse(r => r.url().endsWith(`/items/${id}/${id}`));
    await page.getByTestId("confirm-ok").click();
    expect((await (await response).json()).error.code).toBe("UNVERIFIED_WORK");
    await expect(button).toHaveCount(0);
    expect(row).toMatchObject({ status: "held", held_from: "review", reason_code: "head_unverified" });
    await expect(page.getByTestId(`eng-pr-${id}`)).toContainText("Restore the published head");
    for (const a of ["queue", "revise-open"]) await expect(page.getByTestId(`eng-${a}-${id}`)).toHaveCount(0);
  }
  await page.getByTestId("eng-refresh-merge").click();
  await expect(page.getByTestId("eng-pr-merge")).toContainText("GitHub does not confirm");
  expect(f.state.items[1]).toMatchObject({ head_sha: "", approved: false, reason_code: "head_changed" });
});

test("Engineering inspects running missions after a transient error and reports verification and failure", async ({ page }) => {
  const f = await fake(page, { repos: [repo()], items: ["ok", "bad"].map((id, n) => item({ id, number: n + 1, status: "running", mission_id: `m-${id}`, attempt: 1, base_sha: BASE, branch: `work/${id}` })),
    inspections: { ok: { status: "verified", commit: SHA, base_sha: BASE, evidence: "Tests green", detail: "Verified" }, bad: { status: "failed", detail: "QA rejected the result" } } });
  await login(page);
  await open(page, "missions");
  f.fail.set("POST /engineering/items/ok/refresh", { status: 502, code: "REFRESH_FAILED", message: "Studio unavailable" });
  await page.getByTestId("eng-refresh-ok").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Studio unavailable");
  await expect(page.getByTestId("eng-mission-ok")).toContainText("Running");
  f.fail.clear();
  await page.getByTestId("eng-refresh-ok").click();
  await expect(page.getByTestId("eng-publish-ok")).toBeEnabled();
  await page.getByTestId("eng-evidence-ok").locator("summary").click();
  await expect(page.getByTestId("eng-evidence-ok")).toContainText("Tests green");
  await page.getByTestId("eng-refresh-bad").click();
  await expect(page.getByTestId("eng-mission-bad")).toContainText("QA rejected the result");
  await expect(page.getByTestId("eng-retry-bad")).toBeEnabled();
});

test("Engineering exhausted failed revision releases conflicts only after close, Refresh and Abandon", async ({ page }) => {
  const f = await fake(page, { repos: [repo()], items: [item({ status: "failed", reason_code: "mission_failed", attempt: 3, pr_number: 4, pr_base: "main", pr_state: "open", published_sha: SHA, head_sha: SHA, conflicts: ["api"],
    missions: [{ attempt: 3, kind: "revision", status: "failed", mission_id: "revision3", run_key: "i1:3" }] }), item({ id: "peer", number: 2, status: "queued", conflicts: ["api"] })],
    remote: { i1: { pr_state: "closed", pr_base: "main", head_sha: SHA } } });
  await login(page);
  await open(page, "missions");
  const card = page.getByTestId("eng-mission-i1"), peer = page.getByTestId("eng-mission-peer");
  await expect(card).toContainText("Close the PR on GitHub, then choose Refresh to check its state");
  await expect(page.getByTestId("eng-abandon-i1")).toHaveCount(0);
  await page.getByTestId("eng-refresh-i1").click();
  await expect(peer).toContainText("shares “api”");
  await page.getByTestId("eng-abandon-i1").click();
  await page.getByTestId("confirm-ok").click();
  await expect(card).toContainText("Abandoned");
  await expect(card).not.toContainText("queue to start over");
  await expect(peer).not.toContainText("shares “api”");
  await expect(page.getByTestId("eng-queue-i1")).toHaveCount(0);
  expect(f.state.items[0]).toMatchObject({ attempt: 3, pr_number: null, abandoned_prs: [{ pr_number: 4 }] });
});

test("Engineering oversized feedback can be shortened into a manual revision", async ({ page }) => {
  const feedback = "Oversized feedback event; review the original on GitHub";
  const f = await fake(page, { repos: [repo()], items: [item({ status: "held", held_from: "review", reason_code: "feedback_oversized", pr_number: 4, pr_base: "main", pr_state: "open", published_sha: SHA, head_sha: SHA, feedback, feedback_omitted: 1, feedback_oversized: 1 })] });
  await login(page);
  await open(page, "prs");
  await expect(page.getByText("1 oversized feedback event", { exact: true })).toBeVisible();
  await expect(page.getByTestId("eng-pr-i1")).toContainText("Revise manually");
  await page.getByTestId("eng-revise-open-i1").click();
  await expect(page.getByTestId("eng-revise-text-i1")).toHaveValue("");
  await page.getByTestId("eng-revise-text-i1").fill("Handle empty input");
  await page.getByTestId("eng-revise-submit-i1").click();
  await expect(page.getByTestId("eng-pr-i1")).toContainText("Queued");
  expect(f.calls.map(c => c.body)).toEqual([{ feedback: "Handle empty input" }]);
});

test("Engineering bulk dispatch queues dependencies and waits at capacity before the next launch", async ({ page }) => {
  const f = await fake(page, { repos: [repo({ team_id: "t", project_id: "p", concurrency: 1 })], teams: [{ project_id: "p", team_id: "t", name: "Team" }],
    items: [item({ id: "a" }), item({ id: "b", number: 2, depends_on: ["a"] }), item({ id: "c", number: 3, status: "running", mission_id: "current", attempt: 1 })] });
  await login(page);
  await open(page, "backlog");
  await page.getByTestId("eng-select-all").check();
  await page.getByTestId("eng-bulk-queue").click();
  for (const text of ["concurrency limit", "1 wait for prerequisites", "Skipped: #3"]) await expect(page.getByTestId("confirm-dialog")).toContainText(text);
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Queued 2. Released 0. Merged 0.");
  await page.getByTestId("eng-nav-missions").click();
  const a = page.getByTestId("eng-mission-a"), b = page.getByTestId("eng-mission-b");
  await expect(a).toContainText("Queued");
  await expect(b).toContainText("waits for #1 to merge");
  const [first, next, current] = f.state.items;
  Object.assign(current, { status: "failed" });
  Object.assign(first, { status: "running", mission_id: "first", attempt: 1 });
  await page.getByTestId("eng-reload").click();
  await expect(a).toContainText("Running");
  await expect(b).toContainText("Queued");
  Object.assign(first, { status: "merged" });
  Object.assign(next, { status: "running", mission_id: "next", attempt: 1 });
  await page.getByTestId("eng-reload").click();
  await expect(b).toContainText("Running");
  await expect(b).not.toContainText("waits for #1");
});

test("Engineering requires three matching commits and sends unknown bases through fresh verification", async ({ page }) => {
  const f = await fake(page, { repos: [repo()], items: [
    item({ status: "verified", commit: SHA, branch: "work", attempt: 1 }),
    item({ id: "draft", number: 2, status: "review", pr_number: 12, pr_state: "draft", commit: SHA, head_sha: SHA }),
    item({ id: "open", number: 3, status: "review", pr_number: 13, pr_state: "open", commit: SHA, published_sha: SHA, ci: "passed" }),
    item({ id: "closed", number: 4, status: "held", held_from: "queued", issue_closed: true, reason_code: "dispatch_closed", detail: "Issue closed during dispatch; reopen the issue on GitHub and sync" }),
    item({ id: "auto", number: 5, status: "held", held_from: "queued", reason_code: "authority_changed", detail: "Automatic launch no longer authorized" }),
    item({ id: "feedback", number: 6, status: "review", pr_number: 16, pr_state: "open", commit: SHA, published_sha: SHA, head_sha: SHA, reason_code: "feedback_withdrawn", detail: "No new feedback remains; revision cancelled" }),
  ] });
  f.fail.set("POST /engineering/items/i1/publish", { status: 409, code: "UNVERIFIED_WORK", message: "Verified base unknown",
    persisted: { status: "held", held_from: "queued", reason_code: "base_unknown", detail: "Verified base unknown" } });
  await login(page);
  await open(page, "prs");
  await expect(page.getByTestId("eng-pr-feedback")).toContainText("Review the PR on GitHub before requesting another revision");
  await expect(page.getByTestId("eng-pr-draft")).toContainText("verified commit, published commit and PR head must match");
  await expect(page.getByTestId("eng-ready-draft")).toHaveCount(0);
  await expect(page.getByTestId("eng-merge-open")).toHaveCount(0);
  await page.getByTestId("eng-publish-i1").click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-pr-i1")).toContainText("Choose Queue for fresh verification");
  await expect(page.getByTestId("eng-queue-i1")).toHaveText("Queue");
  await page.getByTestId("eng-queue-i1").click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Queue: #1");
  await page.getByTestId("eng-nav-backlog").click();
  await expect(page.getByTestId("eng-item-i1")).toContainText("Queued");
  await expect(page.getByTestId("eng-item-closed")).toContainText("choose Sync issues");
  await expect(page.getByTestId("eng-queue-closed")).toHaveCount(0);
  await expect(page.getByTestId("eng-item-auto")).toContainText("Choose Queue to authorize a new launch yourself");
});

test("Engineering closed PRs reserve conflicts until confirmed abandonment and keep attempt history", async ({ page }) => {
  const f = await fake(page, { repos: [repo()], remote: { i1: { pr_state: "closed", head_sha: SHA, pr_base: "main" } }, items: [
    item({ status: "review", pr_state: "open", pr_base: "main", pr_number: 12, pr_url: "https://github.com/acme/widgets/pull/12", commit: SHA, published_sha: SHA, branch: "fix", attempt: 1, conflicts: ["api"],
      missions: [{ attempt: 1, run_key: "i1:1", mission_id: "first", status: "verified", kind: "run" }] }),
    item({ id: "peer", number: 2, status: "queued", conflicts: ["api"] }),
  ] });
  await login(page);
  await open(page, "prs");
  await page.getByTestId("eng-refresh-i1").click();
  await expect(page.getByTestId("eng-pr-i1")).toContainText("Reopen it on GitHub and choose Refresh, or choose Abandon");
  for (const action of ["queue", "retry", "revise-open", "merge"]) await expect(page.getByTestId(`eng-${action}-i1`)).toHaveCount(0);
  await page.getByTestId("eng-nav-backlog").click();
  await expect(page.getByTestId("eng-item-peer")).toContainText("blocked");
  await page.getByTestId("eng-item-i1").getByRole("checkbox").check();
  await expect(page.getByTestId("eng-bulk-queue")).toBeDisabled();
  await page.getByTestId("eng-abandon-i1").click();
  for (const text of ["Abandon PR #12?", "stays closed on GitHub", "forgets the branch and PR", "Attempt history and the attempt count are kept", "a new branch", "a new PR"]) await expect(page.getByTestId("confirm-dialog")).toContainText(text);
  await page.getByTestId("confirm-cancel").click();
  expect(posted(f, "/engineering/items/i1/abandon")).toHaveLength(0);
  await page.getByTestId("eng-abandon-i1").click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-item-i1")).toContainText("Choose Queue to start a new attempt");
  await expect(page.getByTestId("eng-item-peer")).not.toContainText("blocked");
  await page.getByTestId("eng-nav-missions").click();
  const card = page.getByTestId("eng-mission-i1");
  await card.getByText("Attempt history (1)").click();
  await expect(card).toContainText("first");
  await expect(card.getByRole("link", { name: "#12" })).toHaveAttribute("href", "https://github.com/acme/widgets/pull/12");
  await expect(card).toContainText(`closed · head ${SHA} · base main`);
  await expect(card).toContainText("The pull request was closed without merging");
  await expect(page.getByTestId("eng-queue-i1")).toHaveText("Queue");
  await page.getByTestId("eng-queue-i1").click();
  await page.getByTestId("confirm-ok").click();
  await expect(card).toContainText("Queued");
  await expect(card).toContainText("Abandoned PR #12");
  expect(f.state.items[0]).toMatchObject({ attempt: 1, branch: "", pr_number: null });
});

test("Engineering rechecks abandonment and requires restoring a changed PR base before Release", async ({ page }) => {
  const remote = { i1: { pr_state: "open", pr_base: "main", head_sha: SHA } };
  await fake(page, { repos: [repo()], remote, items: [item({ status: "held", held_from: "review", pr_state: "closed", pr_number: 5, pr_base: "main", commit: SHA, published_sha: SHA, head_sha: SHA })] });
  await login(page);
  await open(page, "prs");
  const card = page.getByTestId("eng-pr-i1");
  await page.getByTestId("eng-abandon-i1").click();
  await page.getByTestId("confirm-ok").click();
  await expect(card).toContainText("Pull request reopened");
  await expect(page.getByTestId("eng-abandon-i1")).toHaveCount(0);
  remote.i1.pr_base = "other";
  await page.getByTestId("eng-refresh-i1").click();
  await expect(card).toContainText("Restore the base to main on GitHub, then choose Refresh");
  await expect(page.getByTestId("eng-queue-i1")).toHaveCount(0);
  await expect(page.getByTestId("eng-revise-open-i1")).toHaveCount(0);
  remote.i1.pr_base = "main";
  await page.getByTestId("eng-refresh-i1").click();
  await expect(page.getByTestId("eng-queue-i1")).toHaveText("Release");
  await expect(card).not.toContainText("Restore the base");
  await expect(card).toContainText("Pull request matches the verified work again");
  await expect(card).toContainText("Choose Release to resume work");
  await page.getByTestId("eng-queue-i1").click();
  await page.getByTestId("confirm-ok").click();
  await expect(card).toContainText("Released");
});

test("Engineering reconciles an interrupted first publication before any writes, even without a PR number", async ({ page }) => {
  const f = await fake(page, { repos: [repo()], remote: { i1: {} }, items: [item({ status: "verified", branch: "work", commit: SHA, attempt: 1 })] });
  const message = "Publication did not confirm the expected pull request and commit";
  f.fail.set("POST /engineering/items/i1/publish", { persisted: interrupted("publish", message, true), status: 502, code: "GH_UNCERTAIN", message });
  await login(page);
  await open(page, "prs");
  await page.getByTestId("eng-publish-i1").click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Publication did not confirm the expected pull request and commit");
  const card = page.getByTestId("eng-pr-i1");
  await expect(card).toContainText("Publication unresolved");
  await expect(card.getByRole("button")).toHaveText(["Refresh", "Abandon"]);
  await page.getByTestId("eng-nav-backlog").click();
  const row = page.getByTestId("eng-item-i1");
  await row.getByRole("checkbox").check();
  for (const field of ["bulk-priority", "bulk-queue", "bulk-hold"]) await expect(page.getByTestId(`eng-${field}`)).toBeDisabled();
  await expect(page.getByTestId("triage-run")).toBeDisabled();
  await row.locator(".eng-title").click();
  await page.getByTestId("eng-triage-conflicts").fill("new");
  await expect(page.getByTestId("eng-triage-save")).toBeDisabled();
  await page.getByTestId("eng-refresh-i1").click();
  await expect(row).toContainText("GitHub did not confirm the absence of pull requests");
  await expect(page.getByTestId("eng-queue-i1")).toHaveCount(0);
  f.state.remote.i1 = { absent: true, remote_head: null };
  await page.getByTestId("eng-refresh-i1").click();
  await expect(page.getByTestId("eng-queue-i1")).toHaveText("Release");
  await expect(row).toContainText("Release to restore verified status");
  expect(f.calls.map(c => c.path)).toEqual(["/engineering/items/i1/publish", "/engineering/items/i1/refresh", "/engineering/items/i1/refresh"]);
});

test("Engineering reconciles restart, ready and merge outcomes and preserves GitHub errors", async ({ page }) => {
  const f = await fake(page, { repos: [repo()], items: [item({ status: "held", held_from: "verified", reason_code: "operation_uncertain", publication_pending: true, intent: "publish", branch: "fix", commit: SHA, detail: "publish outcome unknown (interrupted by restart); refresh to reconcile with GitHub" })],
    remote: { i1: { pr_number: 11, pr_url: "https://github.com/acme/widgets/pull/11", pr_base: "main", pr_state: "draft", complete: true, head_sha: SHA, remote_head: SHA, ci: "passed" } } });
  await login(page);
  await open(page, "prs");
  const card = page.getByTestId("eng-pr-i1"), refresh = page.getByTestId("eng-refresh-i1");
  await refresh.click();
  await expect(card).toContainText("#11");
  await expect(card).toContainText("PR #11 was found; release to continue");
  await expect(page.getByTestId("eng-ready-i1")).toHaveCount(0);
  await page.getByTestId("eng-queue-i1").click();
  await page.getByTestId("confirm-ok").click();
  for (const [status, code, message] of [[409, "ITEM_BUSY", "a run or GitHub action of this item is in progress"], [503, "GH_UNAVAILABLE", "GitHub unavailable"], [504, "GH_TIMEOUT", "Ready timed out"]] as const) {
    f.fail.set("POST /engineering/items/i1/ready", { status, code, message, persisted: status === 504 ? interrupted("ready", message)
      : status === 503 ? { reason_code: "ready_failed", detail: `Marking ready failed: ${message}` } : undefined });
    await page.getByTestId("eng-ready-i1").click();
    await page.getByTestId("confirm-ok").click();
    await expect(page.getByTestId("eng-notice")).toContainText(message);
  }
  await expect(card).toContainText("ready outcome unknown");
  await expect(card.getByRole("button")).toHaveText(["Refresh"]);
  f.state.remote.i1.pr_state = "open";
  await refresh.click();
  await expect(card).toContainText("Ready for review; release to continue");
  await expect(page.getByTestId("eng-merge-i1")).toHaveCount(0);
  await page.getByTestId("eng-queue-i1").click();
  await page.getByTestId("confirm-ok").click();
  f.fail.set("POST /engineering/items/i1/merge", { persisted: interrupted("merge", "Merge timed out"), status: 504, code: "GH_TIMEOUT", message: "Merge timed out" });
  await page.getByTestId("eng-merge-i1").click();
  await page.getByTestId("confirm-ok").click();
  await expect(card).toContainText("merge outcome unknown");
  await expect(card.getByRole("button")).toHaveText(["Refresh"]);
  f.state.remote.i1.merge_queued = true;
  await refresh.click();
  await expect(card).toContainText("Merge pending");
  await expect(card.getByRole("button")).toHaveText(["Refresh"]);
  f.state.remote.i1.pr_state = "merged";
  await refresh.click();
  await expect(card).toContainText("Verified merge found; release to accept the merge");
  await expect(page.getByTestId("eng-abandon-i1")).toHaveCount(0);
  await page.getByTestId("eng-queue-i1").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("Engineering rechecks PR #11");
  await page.getByTestId("confirm-ok").click();
  await expect(card).toContainText("Merged");
  await expect(refresh).toHaveCount(0);
});

test("Engineering remote fetch holds cost no attempt and blocked launches recover the same attempt", async ({ page }) => {
  const f = await fake(page, { repos: [repo()], recoveredMission: "original-mission", items: [
    item({ status: "held", held_from: "queued", reason_code: "base_fetch_failed", detail: "Cannot fetch remote base main: unavailable" }),
    item({ id: "run", number: 2, status: "running", reason_code: "replay_failed", attempt: 1, run_key: "run:1", detail: "Launch recovery blocked; inspect Studio and refresh: busy",
      missions: [{ run_key: "run:1", attempt: 1, status: "recovery_blocked", kind: "run", project_id: "original" }] }),
    item({ id: "lost", number: 3, status: "running", reason_code: "snapshot_missing", attempt: 1, run_key: "lost:1", detail: "Launch recovery blocked: frozen input unavailable; inspect Studio" }),
  ] });
  await login(page);
  await open(page, "missions");
  await expect(page.getByTestId("eng-mission-i1")).toContainText("No attempt was used");
  await expect(page.getByTestId("eng-queue-i1")).toHaveText("Queue");
  await expect(page.getByTestId("eng-refresh-lost")).toBeVisible();
  await expect(page.getByTestId("eng-release-launch-lost")).toBeVisible();
  const run = page.getByTestId("eng-mission-run");
  await expect(run).toContainText("Inspect Studio, then choose Refresh");
  await expect(run.getByText("Open in Studio")).toBeVisible();
  await run.locator("summary").click();
  await expect(run.locator("details")).toContainText("recovery blocked");
  await page.getByTestId("eng-release-launch-run").click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Studio has this mission; refresh to resume inspection");
  await page.getByTestId("eng-refresh-run").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("It does not use another attempt");
  await page.getByTestId("confirm-ok").click();
  await expect(run).toContainText("original-mission");
  await expect(run).not.toContainText("recovery blocked");
  await expect(page.getByTestId("eng-release-launch-run")).toHaveCount(0);
  expect(f.state.items[1].attempt).toBe(1);
});

test("Engineering locks checkout and base for unlanded work but setup remains editable", async ({ page }) => {
  const f = await fake(page, { repos: [repo()], items: [item({ status: "held", commit: SHA })] });
  await login(page);
  await open(page, "repos");
  await page.getByTestId("eng-repo-edit-r1").click();
  await expect(page.getByText(/Land or abandon outstanding work/)).toBeVisible();
  for (const field of ["path", "base"]) await expect(page.getByTestId(`eng-settings-${field}`)).toBeDisabled();
  f.state.items[0] = item({ status: "running", mission_id: "m1" });
  const loaded = page.waitForResponse("**/api/v1/engineering");
  await page.getByTestId("eng-reload").click();
  await loaded;
  await page.getByTestId("eng-settings-setup").fill("make init");
  await page.getByTestId("eng-settings-save").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("Queued and future missions use the new setup.");
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Saved acme/widgets");
  expect(f.calls[0].body).toEqual({ setup: "make init" });
  await page.getByTestId("eng-replace-r1").click();
  await page.getByTestId("eng-replace-path-r1").fill("/srv/replacement");
  await expect(page.getByTestId("eng-replace-save-r1")).toBeDisabled();
  await expect(page.getByTestId("eng-repo-r1")).toContainText("Wait for running missions");
});

test("Engineering confirms wider labels and spending without a policy change", async ({ page }) => {
  const f = await fake(page, { repos: [repo({ mode: "maintenance", labels: ["bug"], token_limit: 1000 })] });
  await login(page);
  await open(page, "automation");
  const labels = page.getByTestId("eng-labels-r1"), attempts = page.getByTestId("eng-attempts-r1"), tokens = page.getByLabel(/Token limit per issue/);
  for (const [field, value, scope, detail] of [
    [labels, "", "every open issue", "1000"], [labels, "bug, docs", "bug, docs", "1000"],
    [attempts, "4", "labels: bug", "Attempts per item: 4"], [tokens, "1200", "labels: bug", "Token limit per issue: 1200"],
    [tokens, "0", "labels: bug", "Token limit per issue: none"],
  ] as const) {
    await field.fill(value);
    await page.getByTestId("eng-auto-save-r1").click();
    for (const text of [scope, detail, "Issue text goes to the team's model provider"]) await expect(page.getByTestId("confirm-dialog")).toContainText(text);
    await page.getByTestId("confirm-cancel").click();
    await page.getByText("Discard changes").click();
  }
  expect(f.calls).toEqual([]);
});

test("Engineering keeps dirty drafts on refresh and invalidates suggestions after a manual scheduling edit", async ({ page }) => {
  const f = await fake(page, { repos: [repo()], items: [item(), item({ id: "peer", number: 2 })],
    suggestions: [{ id: "i1", priority: "high", depends_on: [], conflicts: ["api"], reason: "Regression" }] });
  await login(page);
  await open(page, "automation");
  const attempts = page.getByTestId("eng-attempts-r1");
  const reload = page.getByRole("button", { name: "Reload saved values" });
  await attempts.fill("4");
  f.state.repos[0].max_attempts = 5;
  await page.getByTestId("eng-reload").click();
  await expect(reload).toBeVisible();
  await expect(attempts).toHaveValue("4");
  await reload.click();
  await expect(attempts).toHaveValue("5");
  await page.getByTestId("eng-nav-backlog").click();
  const row = page.getByTestId("eng-item-i1");
  await row.locator(".eng-title").click();
  const keys = page.getByTestId("eng-triage-conflicts");
  await keys.fill("manual");
  f.state.items[0].priority = "low";
  await page.getByTestId("eng-reload").click();
  await expect(reload).toBeVisible();
  await expect(keys).toHaveValue("manual");
  await reload.click();
  await expect(page.getByTestId("eng-triage-priority")).toHaveValue("low");
  await row.getByRole("checkbox").check();
  await page.getByTestId("triage-run").click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("triage-apply")).toBeVisible();
  await keys.fill("manual");
  await page.getByTestId("eng-triage-dep-peer").check();
  await page.getByTestId("eng-triage-save").click();
  await expect(row).toContainText("apart: manual");
  await expect(row).toContainText("after #2");
  await expect(page.getByTestId("triage-apply")).toHaveCount(0);
});

test("Engineering manual priority draft preserves concurrent prerequisites and conflicts", async ({ page }) => {
  const f = await fake(page, { repos: [repo()], items: [item(), item({ id: "peer", number: 2 })] });
  await login(page);
  await open(page, "backlog");
  const row = page.getByTestId("eng-item-i1");
  await row.locator(".eng-title").click();
  await page.getByTestId("eng-triage-priority").selectOption("high");
  Object.assign(f.state.items[0], { depends_on: ["peer"], conflicts: ["schema"] });
  await page.getByTestId("eng-reload").click();
  await expect(page.getByTestId("eng-triage-i1")).toContainText("Review your changes before saving");
  await page.getByTestId("eng-triage-save").click();
  await expect(row).toContainText("high");
  await expect(row).toContainText("after #2");
  await expect(row).toContainText("apart: schema");
  expect(f.calls.map(c => c.body)).toEqual([{ priority: "high" }]);
});

test("Engineering settings distinguish queued inputs from running work and surface a refusal", async ({ page }) => {
  const f = await fake(page, { repos: [repo()], items: [item({ status: "queued" })] });
  f.fail.set("POST /engineering/repos/r1", { status: 409, code: "REPO_BUSY", message: "Land or abandon outstanding work before changing the base or checkout" });
  await login(page);
  await open(page, "repos");
  await page.getByTestId("eng-repo-edit-r1").click();
  await page.getByTestId("eng-settings-base").fill("trunk");
  await page.getByTestId("eng-settings-save").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("Running missions keep their original inputs. Queued and future missions use the new checkout, base and setup.");
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Land or abandon outstanding work before changing the base or checkout");
});

test("Engineering explains missing stores and empty projects and links to the default workspace", async ({ page }) => {
  await studio(page);
  const f = await fake(page, { repos: [repo()], default_store: "personal", options: { projects: [], providers: [], live_enabled: false } });
  f.fail.set("GET /engineering/projects", { status: 404, code: "store_missing", message: "store not initialized" });
  await login(page);
  await open(page, "teams");
  const panel = page.getByTestId("eng-team-r1"), create = panel.getByText("Create a ready-made team");
  await create.click();
  await expect(panel).toContainText("set up the default workspace");
  await create.click();
  f.fail.clear();
  await create.click();
  await expect(panel).toContainText("No project yet");
  await panel.getByText("Open Agent Studio").click();
  await expect(page.getByTestId("as-view")).toHaveAttribute("data-store", "personal");
  await expect(page.getByTestId("as-section")).toHaveValue("projects");
});

test("Engineering PRs reconcile bases, preview local revisions and restrict GitHub links", async ({ page }) => {
  const f = await fake(page, { repos: [repo({ base: "trunk" })], items: [
    item({ pr_base: "main", status: "review", attempt: 1, pr_number: 18, pr_state: "open", ci: "passed", commit: SHA, published_sha: SHA, head_sha: SHA, url: "http://github.com/acme/widgets/issues/1", pr_url: "https://github.com.example/pull/18" }),
    item({ id: "local", number: null, source: "manual", status: "verified", branch: "fix", pr_number: 19, pr_state: "open", approved: true,
      commit: SHA, published_sha: OTHER, head_sha: OTHER, body: "Private notes\n".repeat(120), evidence: "42 checks passed", pr_url: "https://github.com/acme/widgets/pull/19" }),
  ] });
  await login(page);
  await open(page, "prs");
  const card = page.getByTestId("eng-pr-i1"), local = page.getByTestId("eng-pr-local");
  await expect(card).toContainText("This PR targets main. Restore the base to trunk on GitHub, then choose Refresh.");
  await expect(card.getByRole("link")).toHaveCount(0);
  await expect(card).toContainText("#18");
  await expect(page.getByTestId("eng-merge-i1")).toHaveCount(0);
  await expect(local).toContainText("Verified revision awaiting publication");
  await expect(local).not.toContainText("head changed");
  await expect(local.getByRole("link")).toHaveAttribute("href", "https://github.com/acme/widgets/pull/19");
  await page.getByTestId("eng-publish-local").click();
  for (const text of ["local task's title and description on GitHub", "Private notes", "42 checks passed"]) await expect(page.getByTestId("confirm-dialog")).toContainText(text);
  await expect(page.getByTestId("confirm-ok")).toBeInViewport();
  await page.getByTestId("confirm-ok").click();
  for (const text of ["draft", "CI unknown", "not approved"]) await expect(local).toContainText(text);
  f.state.items[0].pr_base = "";
  await page.getByTestId("eng-reload").click();
  await page.getByTestId("eng-merge-i1").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("PR's base branch (unknown)");
  await page.getByTestId("confirm-cancel").click();
  await page.getByTestId("eng-nav-missions").click();
  await expect(page.getByTestId("eng-mission-i1")).toContainText("#18");
  await expect(page.getByTestId("eng-mission-i1").getByRole("link")).toHaveCount(0);
});

test("Engineering slow polls settle before another starts and explicit refresh wins", async ({ page }) => {
  const f = await fake(page, { repos: [repo({ max_attempts: 20 })], items: [item({ status: "queued" })] });
  await login(page);
  await page.clock.install();
  await open(page, "backlog");
  const row = page.getByTestId("eng-item-i1");
  await expect(row).toContainText("Queued");
  const pending: Route[] = [];
  await page.route("**/api/v1/engineering", (route) => { pending.push(route); });
  await page.clock.fastForward(4100);
  await expect.poll(() => pending.length).toBe(1);
  await page.clock.fastForward(12000);
  await pending[0].fulfill({ json: { ...f.state, items: [project(item({ status: "running" }))] } });
  await expect(row).toContainText("Running");
  expect(pending).toHaveLength(1);
  await page.clock.fastForward(4100);
  await expect.poll(() => pending.length).toBe(2);
  await page.getByTestId("eng-reload").click();
  await expect.poll(() => pending.length).toBe(3);
  await pending[2].fulfill({ json: { ...f.state, items: [project(item({ status: "failed", attempt: 20 }))] } });
  await expect(row).toContainText("Attempt limit reached");
  await pending[1].fulfill({ json: { ...f.state, items: f.state.items.map((i: Json) => project(i)) } });
  await expect(row).toContainText("finish the work manually");
  await expect(row).not.toContainText("Raise Attempts");
});

test("Engineering: a top-level view; connect a repository after checks and a confirmation; load errors offer a retry", async ({ page }) => {
  const f = await fake(page, {});
  f.fail.set("GET /engineering", { status: 500, message: "database is locked" });
  await login(page);
  await open(page);
  await expect(page.getByTestId("eng-load-error")).toContainText("database is locked");
  f.fail.clear();
  await page.getByTestId("eng-load-error").getByRole("button", { name: "Retry" }).click();
  await expect(page.getByTestId("eng-load-error")).toHaveCount(0);
  await page.getByTestId("eng-overview-connect").click();

  const form = page.getByTestId("eng-connect-form");
  await page.getByTestId("eng-connect-slug").fill("not a slug");
  await page.getByTestId("eng-connect-path").fill("relative/path");
  await page.getByTestId("eng-connect-submit").click();
  await expect(form).toContainText("Use owner/repository.");
  await expect(page.getByTestId("eng-connect-path")).toHaveAttribute("aria-invalid", "true");
  expect(f.calls).toEqual([]);

  await page.getByTestId("eng-connect-slug").fill("acme/widgets");
  await page.getByTestId("eng-connect-path").fill("/srv/widgets");
  await page.getByTestId("eng-connect-base").fill("trunk");
  await page.getByTestId("eng-connect-submit").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("does not start an agent");
  await page.getByTestId("confirm-cancel").click();
  expect(f.calls).toEqual([]);
  await page.getByTestId("eng-connect-submit").click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Connected acme/widgets");
  expect(posted(f, "/engineering/repos").map((c) => c.body)).toEqual([{ slug: "acme/widgets", path: "/srv/widgets", base: "trunk" }]);
  await expect(page.getByTestId("eng-repo-r1")).toContainText("/srv/widgets · trunk");
  await expect(page.getByRole("button", { name: "Remove repository" })).toBeEnabled();

  // a failed sync names the reason; the view keeps working
  f.fail.set("POST /engineering/repos/r1/sync", { status: 502, message: "gh: authentication required" });
  await page.getByTestId("eng-sync-r1").click();
  await expect(page.getByTestId("eng-notice")).toHaveAttribute("role", "alert");
  await expect(page.getByTestId("eng-notice")).toContainText("gh: authentication required");

  // the view stays after a reload
  await page.reload();
  await expect(page.getByTestId("engineering")).toBeVisible({ timeout: 15000 });
  await expect(page.getByTestId("eng-repo-r1")).toBeVisible();
});

test("Engineering backlog: filter, bulk queue the eligible items, describe a task in words and triage an item", async ({ page }) => {
  const f = await fake(page, {
    repos: [repo({ team_id: "t", project_id: "p" })],
    teams: [{ project_id: "p", team_id: "t", name: "Fixers", description: "" }],
    items: [
      item({ id: "a", number: 11, title: "Crash on empty input", priority: "high", labels: ["bug"] }),
      item({ id: "b", number: 12, title: "Faster ranking", priority: "low" }),
      item({ id: "c", number: 13, title: "Already running", status: "running", attempt: 1 }),
      item({ id: "d", number: 14, title: "Old work", status: "merged" }),
    ],
  });
  await login(page);
  await open(page, "backlog");
  const rows = page.getByTestId("eng-backlog-table").locator("tbody > tr");
  await expect(rows).toHaveCount(3); // open items only, high priority first
  await expect(rows.first()).toContainText("Crash on empty input");
  await page.getByTestId("eng-filter-label").selectOption("bug");
  await expect(rows).toHaveCount(1);
  await page.getByRole("button", { name: "Clear filters" }).click();
  await page.getByTestId("eng-filter-q").fill("#12");
  await expect(rows).toHaveCount(1);
  await page.getByTestId("eng-filter-q").fill("");

  await page.getByTestId("eng-select-all").check();
  await expect(page.getByTestId("eng-bulk")).toContainText("3 selected");
  await expect(page.getByTestId("eng-bulk-queue")).toHaveText("Queue 2");
  await page.getByTestId("eng-bulk-queue").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("Skipped: #13.");
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Queued 2. Released 0. Merged 0.");
  expect(f.calls).toEqual([{ method: "POST", path: "/engineering/repos/r1/dispatch", body: { ids: ["a", "b"], observation: {} } }]);
  await expect(page.getByTestId("eng-bulk")).toHaveCount(0);

  // a local task from plain words: first line the title, the rest the description
  await page.getByTestId("eng-task-open").click();
  await page.getByTestId("eng-task-text").fill("Reject non-Boolean feasibility values\n\nStrings, null and numbers raise an error.");
  await expect(page.getByTestId("eng-task-title")).toHaveValue("Reject non-Boolean feasibility values");
  await page.getByTestId("eng-task-submit").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Added a local task to acme/widgets");
  expect(posted(f, "/engineering/repos/r1/tasks").map((c) => c.body)).toEqual([{ title: "Reject non-Boolean feasibility values", body: "Strings, null and numbers raise an error.", queue: false }]);
  await expect(page.getByTestId("eng-item-t5")).toContainText("local");

  // triage: priority, a prerequisite and a conflict key
  await page.getByTestId("eng-item-t5").locator(".eng-title").click();
  const tri = page.getByTestId("eng-triage-t5");
  await tri.getByTestId("eng-triage-priority").selectOption("high");
  await tri.getByTestId("eng-triage-dep-a").check();
  await tri.getByTestId("eng-triage-conflicts").fill("migrations, migrations , schema");
  await tri.getByTestId("eng-triage-save").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Saved triage");
  expect(posted(f, "/engineering/items/t5/edit").map((c) => c.body)).toEqual([{ priority: "high", depends_on: ["a"], conflicts: ["migrations", "schema"] }]);
  await expect(page.getByTestId("eng-item-t5")).toContainText("apart: migrations, schema");
});

test("Engineering triage refuses a dependency cycle; bulk priority keeps the order fields", async ({ page }) => {
  const f = await fake(page, {
    repos: [repo()],
    items: [item({ id: "a", number: 1, title: "First", depends_on: ["b"], conflicts: ["k"] }), item({ id: "b", number: 2, title: "Second" }), item({ id: "c", number: 3, title: "Prerequisite" })],
  });
  await login(page);
  await open(page, "backlog");
  await page.getByTestId("eng-item-b").locator(".eng-title").click();
  await page.getByTestId("eng-triage-b").getByTestId("eng-triage-dep-a").check();
  await expect(page.getByTestId("eng-triage-b").getByRole("alert")).toContainText("cycle");
  await expect(page.getByTestId("eng-triage-save")).toBeDisabled();

  await page.getByTestId("eng-item-a").getByRole("checkbox").check();
  await page.getByTestId("eng-item-b").getByRole("checkbox").check();
  const first = await intercept(page, "/items/a/edit");
  await page.getByTestId("eng-bulk-priority").selectOption("low");
  const route = await first.pending;
  Object.assign(f.state.items[1], { depends_on: ["c"], conflicts: ["external"] });
  await route.fallback();
  await expect(page.getByTestId("triage-run")).toHaveText("Suggest triage (2)");
  await expect(page.getByTestId("eng-notice")).toContainText("Set low priority on 2 items");
  expect(f.calls.map(c => c.body)).toEqual([{ priority: "low" }, { priority: "low" }]);
  await expect(page.getByTestId("eng-item-b")).toContainText("after #3");
  await expect(page.getByTestId("eng-item-b")).toContainText("apart: external");
});

/** Agent Studio with the workspaces `names` (the first is the configured one, with the project proj1; the others have
    the project old), each project with the Task Forces force0 and force1. */
async function studio(page: Page, names = ["personal", "other"]) {
  await page.route("**/api/v1/studio/stores**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    const stores = names.map(name => ({ name, exists: true, ready: true, default: name === names[0] }));
    if (path.endsWith("/stores")) return route.fulfill({ json: { default: names[0], stores } });
    if (path.endsWith("/projects")) return route.fulfill({ json: { projects: [path.includes(`/${names[0]}/`)
      ? { project: "proj1", name: "Widgets" } : { project: "old", name: "Previous" }] } });
    if (path.endsWith("/catalog")) return route.fulfill({ json: { definitions: [] } });
    if (path.endsWith("/task-forces")) {
      const forces = ["First", "Bug squad"].map((name, i) => ({ id: `force${i}`, name, version: 1, manager: "eng", pools: [],
        concurrency: 2, budget: 8, maxTasks: 8, maxAttempts: 2, review: false, failFast: false }));
      return route.fulfill({ json: { roles: [], workflows: [], templates: [], forces, generation: 1 } });
    }
    return route.fulfill({ json: { missions: [] } });
  });
}

test("Engineering teams: choose a Studio team, guard unsaved changes and open the right workspace, project and force", async ({ page }) => {
  await studio(page);
  const f = await fake(page, {
    repos: [repo()], default_store: "personal", stores: [{ name: "personal", ready: true }, { name: "other", ready: true }],
    teams: [{ project_id: "proj1", team_id: "force1", name: "Bug squad", description: "Implementer and QA", provider: "local, other", rehearsal: false, project_name: "Widgets" }],
  });
  await login(page);
  await page.getByTestId("activity-agentstudio").click();
  await page.getByTestId("as-section").selectOption("projects");
  await page.getByTestId("as-store").selectOption("other");
  await page.getByTestId("as-picker-project").selectOption("old");
  await page.getByTestId("as-tab-forces").click();
  await page.getByTestId("tf-force-name").fill("Unsaved force");
  await expect(page.getByTestId("tf-dirty")).toBeVisible();
  await open(page);
  await expect(page.getByTestId("eng-attention")).toContainText("acme/widgets has no team");
  await page.getByTestId("eng-nav-teams").click();
  await expect(page.getByTestId("eng-team-save-r1")).toBeDisabled();
  expect(f.reads).not.toContain("/engineering/projects");
  await expect(page.getByTestId("eng-team-store-r1")).toHaveValue("personal");
  await expect(page.getByTestId("eng-team-project-r1")).toHaveValue("proj1");
  await page.getByTestId("eng-team-select-r1").selectOption({ label: "Bug squad · local, other" });
  await page.getByTestId("eng-team-save-r1").click();
  await expect(page.getByTestId("eng-notice")).toContainText("now works with Bug squad");
  expect(posted(f, "/engineering/repos/r1").map((c) => c.body)).toEqual([{ studio_store: "personal", project_id: "proj1", team_id: "force1" }]);
  await page.getByTestId("eng-team-design-r1").click();
  await page.getByTestId("confirm-cancel").click();
  await expect(page.getByTestId("as-view")).toHaveAttribute("data-project", "old");
  await expect(page.getByTestId("tf-force-name")).toHaveValue("Unsaved force");
  await open(page, "teams");
  await page.getByRole("button", { name: "Open in Studio" }).click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("as-view")).toHaveAttribute("data-store", "personal");
  await expect(page.getByTestId("as-view")).toHaveAttribute("data-project", "proj1");
  await expect(page.getByTestId("tf-force-name")).toHaveValue("Bug squad");
  await expect(page.getByTestId("view-agentstudio")).toBeVisible();
  await expect(page.getByTestId("activity-agentstudio")).toHaveAttribute("aria-pressed", "true");
  await page.getByTestId("activity-engineering").click();
  await expect(page.getByTestId("eng-team-r1")).toBeVisible();
});

test("Engineering teams come from any Studio workspace: missions stay in theirs and a new team goes to the chosen one", async ({ page }) => {
  await studio(page, ["default", "lab"]);
  const f = await fake(page, {
    stores: ["default", "lab", "spare"].map((name) => ({ name, ready: true })),
    repos: [repo({ project_id: "proj1", team_id: "force1" })],
    teams: [
      { project_id: "proj1", team_id: "force1", name: "Bug squad", description: "", provider: "local", project_name: "Widgets" },
      { store: "lab", project_id: "old", team_id: "force0", name: "First", description: "", rehearsal: true, project_name: "Previous" },
      { store: "lab", project_id: "old", team_id: "force1", name: "Bug squad", description: "", provider: "other", project_name: "Previous" },
    ],
    items: [item({ status: "running", attempt: 1, mission_id: "m1", run_key: "i1:1",
      missions: [{ attempt: 1, run_key: "i1:1", store: "default", project_id: "proj1", mission_id: "m1", kind: "run", status: "running" }] })],
    workspaces: { spare: { projects: [{ project_id: "s1", name: "Spare project" }], providers: [], live_enabled: false } },
  });
  await login(page);
  await open(page, "teams");
  const panel = page.getByTestId("eng-team-r1"), save = page.getByTestId("eng-team-save-r1");
  const store = page.getByTestId("eng-team-store-r1"), project = page.getByTestId("eng-team-project-r1"), team = page.getByTestId("eng-team-select-r1");
  // a repository from before the choice has the team of the configured workspace
  await expect(store.locator("option")).toHaveText(["Personal", "lab", "spare"]);
  await expect(store).toHaveValue("default");
  await expect(project).toHaveValue("proj1");
  await expect(team).toHaveValue("force1");
  await expect(save).toBeDisabled();
  // the same team ID in another workspace is another team; the first one there is proposed
  await store.selectOption("lab");
  await expect(project.locator("option")).toHaveText(["Previous"]);
  await expect(team.locator("option")).toHaveText(["First · Rehearsal (simulated)", "Bug squad · other"]);
  await expect(team).toHaveValue("force0");
  await expect(save).toBeEnabled();
  // back in the saved workspace, the saved team again
  await store.selectOption("default");
  await expect(team).toHaveValue("force1");
  await expect(save).toBeDisabled();
  await store.selectOption("lab");
  await team.selectOption("force1");
  await save.click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("Running missions keep their team and workspace. Queued and future missions use Bug squad · lab / Previous · other.");
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-notice")).toContainText("acme/widgets now works with Bug squad · lab / Previous · other.");
  expect(posted(f, "/engineering/repos/r1").map((c) => c.body)).toEqual([{ studio_store: "lab", project_id: "old", team_id: "force1" }]);
  await expect(store).toHaveValue("lab");
  await expect(save).toBeDisabled();
  const users = page.getByTestId("eng-team-list").locator("li").filter({ hasText: "Works on acme/widgets" });
  await expect(users).toHaveCount(1);
  await expect(users).toContainText("Bug squad · lab / Previous · other");
  // the running mission is still in the workspace it started in
  await page.getByTestId("eng-nav-missions").click();
  await page.getByTestId("eng-mission-i1").getByRole("button", { name: "Open in Studio" }).click();
  await expect(page.getByTestId("as-view")).toHaveAttribute("data-store", "default");
  await expect(page.getByTestId("as-view")).toHaveAttribute("data-project", "proj1");
  await open(page, "repos");
  await expect(page.getByTestId("eng-team-link-r1")).toHaveText("Bug squad · lab / Previous · other");
  await page.getByTestId("eng-team-link-r1").click();
  await expect(page.getByTestId("as-view")).toHaveAttribute("data-store", "lab");
  await expect(page.getByTestId("as-view")).toHaveAttribute("data-project", "old");
  await expect(page.getByTestId("tf-force-name")).toHaveValue("Bug squad");
  // a workspace without a team: create one there
  await open(page, "teams");
  await store.selectOption("spare");
  await expect(project).toBeDisabled();
  await expect(team).toBeDisabled();
  await expect(team.locator("option:checked")).toHaveText("No team yet");
  await expect(save).toBeDisabled();
  await expect(page.getByTestId("eng-team-empty-r1")).toContainText("The spare workspace has no team yet");
  await panel.getByRole("button", { name: "Create a ready-made team" }).click();
  await expect(panel).toContainText("Create an engineer and independent QA in the spare workspace");
  await expect(panel.getByRole("combobox", { name: "Studio project" })).toHaveValue("s1");
  await page.getByLabel("Team name").fill("Spare team");
  await page.getByRole("button", { name: "Create and use team" }).click();
  await expect(page.getByTestId("eng-notice")).toContainText("acme/widgets now uses a simulated rehearsal team.");
  expect(posted(f, "/engineering/teams").map((c) => c.body)).toEqual([{ store: "spare", project_id: "s1", name: "Spare team" }]);
  expect(posted(f, "/engineering/repos/r1").map((c) => c.body).slice(1)).toEqual([{ studio_store: "spare", project_id: "s1", team_id: "team3" }]);
  await expect(store).toHaveValue("spare");
  await expect(team.locator("option:checked")).toHaveText("Spare team · Rehearsal (simulated)");
  await expect(page.getByTestId("eng-team-empty-r1")).toHaveCount(0);
  // removed meanwhile in Studio: its project list is gone with it
  await page.getByTestId("eng-team-design-r1").click();
  await expect(page.getByTestId("as-msg")).toHaveText("Workspace spare no longer exists");
  await expect(page.getByTestId("as-view")).toHaveAttribute("data-store", "default");
  await expect(page.getByTestId("as-view")).not.toHaveAttribute("data-project", "s1");
});

test("Engineering missions and pull requests: evidence, publish and merge after confirmations, revision feedback", async ({ page }) => {
  const f = await fake(page, {
    repos: [repo({ project_id: "p", team_id: "t" })],
    teams: [{ project_id: "p", team_id: "t", name: "Fixers", description: "" }],
    items: [
      item({ id: "v", number: 21, title: "Verified fix", status: "verified", attempt: 1, mission_id: "m-1", commit: SHA, branch: "eng/21", evidence: "pytest -q: 14 passed" }),
      item({ id: "x", number: 22, title: "Broken one", status: "failed", attempt: 1, detail: "QA: test_rank failed" }),
      item({ id: "p", number: 23, title: "In review", status: "held", held_from: "review", pr_number: 9, pr_state: "open", pr_base: "main", pr_url: "https://github.com/acme/widgets/pull/9", ci: "passed", published_sha: SHA, commit: SHA, head_sha: OTHER, reason_code: "head_changed" }),
    ],
  });
  await login(page);
  await open(page, "missions");
  await page.getByTestId("eng-evidence-v").locator("summary").click();
  await expect(page.getByTestId("eng-evidence-v")).toContainText("14 passed");
  await expect(page.getByTestId("eng-mission-x")).toContainText("QA: test_rank failed");
  await page.getByTestId("eng-retry-x").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("Attempts remaining: 2.");
  await page.getByTestId("confirm-ok").click();
  await expect.poll(() => posted(f, "/engineering/items/x/retry").length).toBe(1);

  await page.getByTestId("eng-nav-prs").click();
  await page.getByTestId("eng-publish-v").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("eng/21");
  await expect(page.getByTestId("confirm-dialog")).toContainText("pytest -q: 14 passed");
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-pr-v")).toContainText("#77");

  const pr = page.getByTestId("eng-pr-p");
  await expect(pr).toContainText("head changed since publication");
  await expect(page.getByTestId("eng-merge-p")).toHaveCount(0);
  expect(posted(f, "/engineering/items/p/merge")).toEqual([]);
  await expect(page.getByTestId("eng-revise-open-p")).toHaveCount(0);
  f.state.remote = { p: { pr_state: "open", pr_base: "main", head_sha: SHA } };
  await page.getByTestId("eng-refresh-p").click();
  await expect(pr).toContainText("Pull request matches the verified work again");
  await page.getByTestId("eng-revise-open-p").click();
  await expect(page.getByTestId("eng-revise-submit-p")).toBeDisabled();
  await page.getByTestId("eng-revise-text-p").fill("Rename the flag to strict_bool.");
  f.fail.set("POST /engineering/items/p/revise", { status: 409, code: "ITEM_BUSY", message: "a run or GitHub action of this item is in progress" });
  await page.getByTestId("eng-revise-submit-p").click();
  await expect(page.getByTestId("eng-notice")).toContainText("a run or GitHub action of this item is in progress");
  await expect(page.getByTestId("eng-revise-text-p")).toHaveValue("Rename the flag to strict_bool.");
  f.fail.clear();
  await page.getByTestId("eng-revise-submit-p").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Asked for a revision");
  const queued = f.state.items.find((i: Json) => i.id === "p");
  expect(queued.status).toBe("queued");
  reconcile(queued, { pr_state: "open", pr_base: "main", head_sha: OTHER }, "main");
  await page.getByTestId("eng-reload").click();
  await expect(pr).toContainText("GitHub does not confirm the published commit");
  expect(queued).toMatchObject({ held_from: "queued", reason_code: "head_changed" });
  expect(posted(f, "/engineering/items/p/revise").map((c) => c.body)).toEqual([{ feedback: "Rename the flag to strict_bool." }, { feedback: "Rename the flag to strict_bool." }]);
});

test("Engineering automation: a wider policy asks first, limits are checked, pause and resume; analytics count the items", async ({ page }) => {
  const f = await fake(page, {
    repos: [repo()],
    items: [item({ id: "m1", status: "merged", attempt: 1 }), item({ id: "m2", status: "merged", attempt: 3 }), item({ id: "f1", status: "failed", attempt: 3 }), item({ id: "q1", status: "queued" })],
  });
  await login(page);
  await open(page, "automation");
  const card = page.getByTestId("eng-auto-r1");
  await page.getByTestId("eng-concurrency-r1").fill("0");
  await expect(card).toContainText("1 to 16");
  await expect(page.getByTestId("eng-auto-save-r1")).toBeDisabled();
  await page.getByTestId("eng-concurrency-r1").fill("2");
  await page.getByTestId("eng-mode-r1-automatic").check();
  await page.getByTestId("eng-labels-r1").fill("bug, good first issue");
  await page.getByTestId("eng-auto-save-r1").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("without you");
  await page.getByTestId("confirm-cancel").click();
  expect(f.calls).toEqual([]);
  await page.getByTestId("eng-auto-save-r1").click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Saved the automation");
  expect(posted(f, "/engineering/repos/r1").map((c) => c.body)).toEqual([{ mode: "automatic", concurrency: 2, labels: ["bug", "good first issue"] }]);
  await expect(page.getByTestId("eng-auto-save-r1")).toBeDisabled();

  await page.getByTestId("eng-pause-r1").click();
  await expect(card).toContainText("paused");
  await page.getByTestId("eng-pause-r1").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("1 queued item may start");
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-pause-r1")).toHaveText("Pause");
  expect(posted(f, "/engineering/repos/r1").slice(1).map((c) => c.body)).toEqual([{ paused: true }, { paused: false }]);

  await page.getByTestId("eng-nav-analytics").click();
  await expect(page.getByTestId("eng-merge-rate")).toHaveText("67%");
  await expect(page.getByTestId("eng-analytics")).toContainText("unknown");
});

test("Engineering at a narrow width: the sections scroll in a row and the backlog becomes cards", async ({ page }) => {
  await fake(page, { repos: [repo()], items: [item({ id: "a", title: "A long title that has to wrap on a narrow screen without overflowing" })] });
  await page.setViewportSize({ width: 1000, height: 800 });
  await login(page);
  await open(page, "backlog");
  await page.setViewportSize({ width: 620, height: 800 });
  const nav = page.locator(".eng-nav");
  await expect.poll(() => nav.evaluate((n) => getComputedStyle(n).flexDirection)).toBe("row");
  await expect(page.locator(".eng-backlog thead")).toBeHidden();
  await page.getByTestId("eng-select-all").check();
  await expect(page.getByTestId("triage-run")).toBeVisible();
  const overflow = await page.locator(".eng-main").evaluate((m) => m.scrollWidth - m.clientWidth);
  expect(overflow).toBeLessThanOrEqual(1);
  await page.getByTestId("eng-nav-analytics").focus();
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("eng-nav-analytics")).toHaveAttribute("aria-current", "page");
});

test("Engineering AI triage: one repository, at most forty, titles and explicit application", async ({ page }) => {
  const f = await fake(page, {
    repos: [repo(), repo({ id: "r2", slug: "acme/tools" })],
    items: [...Array.from({ length: 41 }, (_, n) => item({ id: `a${n}`, number: n + 1, title: `Task ${n}` })), item({ repo_id: "r2" })],
    suggestions: [{ id: "a0", priority: "high", depends_on: ["a1"], conflicts: ["schema"], category: "bug", complexity: "small", duplicate_of: "a2", reason: "Regression" }],
  });
  await login(page);
  await open(page, "backlog");
  await page.getByTestId("eng-select-all").check();
  await expect(page.getByTestId("eng-backlog")).toContainText("one repository for AI triage");
  await page.getByTestId("eng-repo-filter").selectOption("r1");
  await expect(page.getByTestId("eng-backlog")).toContainText("at most 40");
  await expect(page.getByTestId("triage-run")).toHaveCount(0);
  await page.getByTestId("eng-select-all").uncheck();
  for (const id of ["a0", "a1", "a2"]) await page.getByTestId(`eng-item-${id}`).getByRole("checkbox").check();
  await page.getByTestId("triage-run").click();
  expect(f.calls).toEqual([]);
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("triage-list")).toContainText("Depends on: Task 1");
  await expect(page.getByTestId("triage-duplicate")).toContainText("Task 2");
  expect(f.calls).toEqual([{ method: "POST", path: "/engineering/repos/r1/triage", body: { ids: ["a0", "a1", "a2"] } }]);
  await page.getByTestId("triage-apply").click();
  await expect(page.getByTestId("eng-item-a0")).toContainText("apart: schema");
  await expect(page.getByTestId("eng-item-a0")).toContainText("after #2");
  expect(posted(f, "/engineering/items/a0/edit")[0].body).toEqual({ priority: "high", depends_on: ["a1"], conflicts: ["schema"] });
});

test("Engineering dispatch groups repositories and reports skips; removal handles cancellation and busy state", async ({ page }) => {
  const f = await fake(page, { repos: [repo(), repo({ id: "r2", slug: "acme/tools" })],
    items: [item(), item({ id: "skip", number: 2 }), item({ id: "other", repo_id: "r2" })],
    skipped: [{ id: "skip", code: "ITEM_BUSY", message: "Already launching" }] });
  await login(page);
  await open(page, "backlog");
  await page.getByTestId("eng-select-all").check();
  await page.getByTestId("eng-bulk-queue").click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Queued 2. Released 0. Merged 0. Skipped: #2: Already launching");
  expect(f.calls.map((c) => [c.path, c.body.ids])).toEqual([["/engineering/repos/r1/dispatch", ["i1", "skip"]], ["/engineering/repos/r2/dispatch", ["other"]]]);
  await page.getByTestId("eng-nav-repos").click();
  const remove = page.getByTestId("eng-repo-r1").getByRole("button", { name: "Remove repository" });
  await remove.click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("local tasks");
  await page.getByTestId("confirm-cancel").click();
  expect(f.calls).toHaveLength(2);
  f.fail.set("DELETE /engineering/repos/r1", { status: 409, message: "GitHub action in progress" });
  await remove.click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-notice")).toContainText("GitHub action in progress");
  f.fail.clear();
  await remove.click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-repo-r1")).toHaveCount(0);
  await expect(page.getByTestId("eng-repo-r2")).toBeVisible();
});

test("Engineering PRs: draft readiness, queued merge, GitHub intent and release before republishing", async ({ page }) => {
  const f = await fake(page, { repos: [repo()], items: [
    item({ status: "review", pr_number: 4, pr_state: "draft", ci: "passed", approved: true, pr_base: "main", commit: SHA, published_sha: SHA, head_sha: SHA }),
    item({ id: "lock", status: "verified", branch: "fix", publication_pending: true, intent: "publish" }),
    item({ id: "held", status: "held", held_from: "verified", reason_code: "publication_incomplete", branch: "work", commit: SHA, pr_number: 7, pr_state: "open", attempt: 3, detail: `Publication incomplete: expected ${SHA}, branch missing, PR head missing; inspect GitHub before release` }),
    item({ id: "conflict", status: "review", pr_state: "conflict", pr_number: 8, ci: "failed" }),
  ] });
  f.state.queueMerge = true;
  await login(page);
  await open(page, "prs");
  await expect(page.getByTestId("eng-merge-conflict")).toHaveCount(0);
  await expect(page.getByTestId("eng-ready-conflict")).toHaveCount(0);
  await expect(page.getByTestId("eng-pr-conflict")).toContainText("CI failed");
  await expect(page.getByTestId("eng-merge-i1")).toHaveCount(0);
  await page.getByTestId("eng-ready-i1").click();
  await expect(page.getByTestId("confirm-ok")).toHaveText("Mark ready for review");
  await page.getByTestId("confirm-ok").click();
  await page.getByTestId("eng-merge-i1").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("merge into main");
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-pr-i1")).toContainText("Merge pending");
  await expect(page.getByTestId("eng-pr-i1")).toContainText("not approved");
  await expect(page.getByTestId("eng-merge-i1")).toHaveCount(0);
  await expect(page.getByTestId("eng-revise-open-i1")).toHaveCount(0);
  await expect(page.getByTestId("eng-refresh-i1")).toBeVisible();
  await expect(page.getByTestId("eng-pr-i1")).toContainText("In review");
  await expect(page.getByTestId("eng-pr-lock")).toContainText("Publication unresolved");
  await expect(page.getByTestId("eng-publish-lock")).toHaveCount(0);
  await expect(page.getByTestId("eng-pr-held")).toContainText("Inspect the branch and PR on GitHub");
  await expect(page.getByTestId("eng-queue-held")).toHaveText("Release");
  await page.getByTestId("eng-queue-held").click();
  await page.getByTestId("confirm-ok").click();
  await page.getByTestId("eng-publish-held").click();
  await expect(page.getByTestId("confirm-ok")).toHaveText("Update PR");
  await expect(page.getByTestId("confirm-dialog")).toContainText("replace an edited PR title and body and return the PR to draft");
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-pr-held")).toContainText("CI unknown");
  await expect(page.getByTestId("eng-pr-held")).toContainText("draft");
  expect(f.calls.map((c) => c.path)).toEqual(["/engineering/items/i1/ready", "/engineering/items/i1/merge", "/engineering/items/held/queue", "/engineering/items/held/publish"]);
});

test("Engineering item actions respect branches, holds, closed PRs and exhausted attempts", async ({ page }) => {
  await fake(page, { repos: [repo()], items: [
    item({ status: "closed" }), item({ id: "fail", status: "failed", branch: "fix", attempt: 1 }),
    item({ id: "stop", status: "held", held_from: "failed", pr_number: 3, pr_state: "closed", reason_code: "pr_closed" }),
    item({ id: "spent", status: "failed", attempt: 3, branch: "spent" }),
    item({ id: "missing", status: "verified", branch: "", attempt: 1 }), item({ id: "run", status: "running", mission_id: "m1" }),
    item({ id: "review", status: "review", pr_number: 9, pr_state: "open", ci: "unknown" }),
  ] });
  await login(page);
  await open(page, "backlog");
  await page.getByTestId("eng-filter-status").selectOption("all");
  await expect(page.getByTestId("eng-queue-i1")).toHaveCount(0);
  await expect(page.getByTestId("eng-item-i1")).toContainText("Reopen the issue on GitHub, then choose Sync issues");
  for (const action of ["queue-fail", "abandon-stop", "hold-missing", "hold-review"]) await expect(page.getByTestId(`eng-${action}`)).toBeVisible();
  for (const action of ["queue-stop", "retry-stop", "abandon-review"]) await expect(page.getByTestId(`eng-${action}`)).toHaveCount(0);
  await page.getByTestId("eng-item-i1").locator(".eng-title").click();
  await expect(page.getByTestId("eng-triage-i1")).toBeVisible();
  await page.getByTestId("eng-nav-missions").click();
  await expect(page.getByTestId("eng-refresh-run")).toBeVisible();
  await expect(page.getByTestId("eng-mission-spent")).toContainText("Attempt limit reached");
  for (const action of ["hold-run", "retry-spent", "queue-spent", "publish-missing"]) await expect(page.getByTestId(`eng-${action}`)).toHaveCount(0);
  await page.getByTestId("eng-nav-prs").click();
  await expect(page.getByTestId("eng-revise-open-fail")).toBeVisible();
  for (const action of ["revise-open-spent", "revise-open-stop", "merge-review"]) await expect(page.getByTestId(`eng-${action}`)).toHaveCount(0);
});

test("Engineering limits and cumulative modes; lazy mission history and partial usage totals", async ({ page }) => {
  const f = await fake(page, { repos: [repo()], items: [item({ attempt: 2, status: "running", missions: [
    { attempt: 1, kind: "run", status: "failed", mission_id: "original", run_key: "a", started_at: "2026-01-01T10:00Z", finished_at: "2026-01-01T11:00Z", detail: "QA found a regression" },
    { attempt: 2, kind: "revision", status: "running", mission_id: "second", run_key: "b", started_at: "2026-01-02T10:00Z", finished_at: "" },
  ] }), item({ id: "opaque", attempt: 1, status: "failed" })], usage: { r1: {
    i1: { tokens: 541, tokens_complete: true, cost_usd: 0.0123, complete: true, reasons: [] },
    opaque: { tokens: null, tokens_complete: false, cost_usd: null, complete: false, reasons: ["CLI reports no counts"] },
  } } });
  await login(page);
  await open(page, "automation");
  const input = page.getByLabel(/Token limit per issue/);
  await expect(page.getByTestId("eng-auto-r1")).toContainText("holds the issue if usage cannot be measured");
  await input.fill("-1");
  await expect(page.getByTestId("eng-auto-save-r1")).toBeDisabled();
  await input.fill("2000");
  await page.getByTestId("eng-mode-r1-automatic").check();
  await page.getByTestId("eng-auto-save-r1").click();
  for (const text of ["Refreshes PR status", "updates PRs", "retries failed runs", "current approval"]) await expect(page.getByTestId("confirm-dialog")).toContainText(text);
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Saved");
  expect(f.calls[0].body).toEqual({ token_limit: 2000, mode: "automatic" });
  const reads = () => f.reads.filter((s) => s.endsWith("/usage")).length;
  expect(reads()).toBe(0);
  await page.getByTestId("eng-nav-missions").click();
  await page.getByText("Attempt history (2)").click();
  const card = page.getByTestId("eng-mission-i1");
  await expect(card).toContainText("QA found a regression");
  await expect(card).toContainText("revision · running · second");
  await expect(card).toContainText("Tokens: 541 · Cost: $0.0123");
  await expect(page.getByTestId("eng-mission-opaque")).toContainText("Tokens: unknown · Cost: unknown");
  await expect(page.getByTestId("eng-mission-opaque")).toContainText("CLI reports no counts");
  f.state.items[0].detail = "Fresh status";
  await page.getByTestId("eng-reload").click();
  await expect(card).toContainText("Fresh status");
  expect(reads()).toBe(1);
  await page.getByTestId("eng-nav-analytics").click();
  await expect(page.getByTestId("eng-analytics")).toContainText("$0.0123 (partial)");
  await expect(page.getByTestId("eng-analytics")).toContainText("541 (partial)");
  f.state.usage.r1.opaque = { tokens: 9, tokens_complete: true, cost_usd: 0, complete: true, reasons: [] };
  await page.getByRole("button", { name: "Refresh usage" }).click();
  await expect(page.getByTestId("eng-analytics")).toContainText("550");
  await expect(page.getByTestId("eng-analytics")).not.toContainText("partial");
});

test("Engineering creates and assigns simulated and live Studio teams", async ({ page }) => {
  const f = await fake(page, { repos: [repo()], items: [item(), item({ id: "retry", number: 2, status: "failed", attempt: 1 })], options: { projects: [{ project_id: "p", name: "Widgets" }], live_enabled: true, providers: ["local", "other"] } });
  await login(page);
  await open(page, "teams");
  const create = page.getByRole("button", { name: "Create a ready-made team" });
  await create.click();
  await expect(page.getByTestId("eng-team-r1")).toContainText("replies are simulated");
  await page.getByLabel("Team name").fill("Practice");
  await page.getByRole("button", { name: "Create and use team" }).click();
  await expect(page.getByTestId("eng-team-project-r1")).toHaveValue("p");
  await expect(page.getByTestId("eng-team-select-r1")).toHaveValue("team0");
  await expect(page.getByTestId("eng-team-select-r1").locator("option:checked")).toHaveText("Practice · Rehearsal (simulated)");
  // one Studio workspace: nothing to choose there
  await expect(page.getByTestId("eng-team-store-r1")).toHaveCount(0);
  await page.getByTestId("eng-nav-repos").click();
  await expect(page.getByTestId("eng-team-link-r1")).toHaveText("Practice · Widgets · Rehearsal (simulated)");
  await page.getByTestId("eng-nav-backlog").click();
  await page.getByTestId("eng-select-all").check();
  for (const action of ["queue-i1", "retry-retry", "bulk-queue"]) {
    await page.getByTestId(`eng-${action}`).click();
    await expect(page.getByTestId("confirm-dialog")).toContainText("changes no code, so this run cannot produce a verified commit or a PR");
    await page.getByTestId("confirm-cancel").click();
  }
  await page.getByTestId("eng-nav-teams").click();
  expect(f.calls.map((c) => c.body)).toEqual([{ store: "default", project_id: "p", name: "Practice" }, { studio_store: "default", project_id: "p", team_id: "team0" }]);
  await modelList(page, "local", { models: [{ id: "small", label: "Small" }] });
  await modelList(page, "other", { models: [{ id: "fast", label: "Fast" }] });
  await create.click();
  await page.getByLabel("Team type").selectOption("live");
  const provider = page.getByTestId("eng-team-r1").getByRole("combobox", { name: "Provider" });
  await expect(provider).toBeVisible();
  await provider.selectOption("other");
  await page.getByTestId("eng-team-r1").getByRole("combobox", { name: "Model" }).selectOption("Fast");
  await page.getByRole("button", { name: "Create and use team" }).click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("send issue text and code to other");
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-team-select-r1")).toHaveValue("team1");
  await expect(page.getByTestId("eng-team-select-r1").locator("option:checked")).toHaveText("Engineering issues · other");
  expect(f.calls.slice(2).map((c) => c.body)).toEqual([{ store: "default", project_id: "p", provider: "other", model: "fast", timeoutSeconds: 3500 }, { studio_store: "default", project_id: "p", team_id: "team1" }]);
});

test("Engineering live teams take a model from the provider's list, its default or a typed ID", async ({ page }) => {
  const f = await fake(page, { repos: [repo()], options: { projects: [{ project_id: "p", name: "Widgets" }], live_enabled: true, providers: ["local", "quiet", "other"] } });
  await modelList(page, "local", { default_model: "local/a", models: [{ id: "local/a", label: "Local A", default: true }, { id: "local/b", label: "Local B" }] });
  await modelList(page, "quiet", { note: "The provider did not return a model list; type a model id manually." });
  await modelList(page, "other", 502);
  let release!: () => void;
  const held = new Promise<void>((resolve) => { release = resolve; });
  await page.route("**/api/v1/providers/local/models", async (route) => { await held; await route.fallback(); });
  await login(page);
  await open(page, "teams");
  const panel = page.getByTestId("eng-team-r1");
  await page.getByRole("button", { name: "Create a ready-made team" }).click();
  await page.getByLabel("Team type").selectOption("live");
  const provider = panel.getByRole("combobox", { name: "Provider" });
  const model = panel.getByRole("combobox", { name: "Model" });
  await expect(model).toBeDisabled();
  await expect(model.locator("option:checked")).toHaveText("Loading models…");
  release();
  await expect(model).toBeEnabled();
  await expect(model.locator("option")).toHaveText(["Provider default (local/a)", "Local A", "Local B", "Other…"]);
  await model.selectOption("Local B");
  // another provider starts again from its default, with its own list
  await provider.selectOption("quiet");
  await expect(model).toHaveValue("");
  await expect(model.locator("option")).toHaveText(["Provider default", "Other…"]);
  await expect(panel.getByRole("status")).toHaveText("The provider did not return a model list; type a model id manually.");
  // a list that cannot be read still offers the default and a typed ID
  await provider.selectOption("other");
  await expect(panel.getByRole("status")).toContainText("Couldn’t load the models of other (other is not answering)");
  await expect(model).toBeEnabled();
  await expect(model.locator("option")).toHaveText(["Provider default", "Other…"]);
  await model.selectOption("Other…");
  await panel.getByRole("textbox", { name: "Model ID" }).fill("custom/model-1");
  await page.getByRole("button", { name: "Create and use team" }).click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-team-select-r1")).toHaveValue("team0");
  expect(f.calls.map((c) => c.body)).toEqual([{ store: "default", project_id: "p", provider: "other", model: "custom/model-1", timeoutSeconds: 3500 }, { studio_store: "default", project_id: "p", team_id: "team0" }]);
});

test("Engineering live teams take a reasoning level the chosen model offers", async ({ page }) => {
  const f = await fake(page, { repos: [repo()], options: { projects: [{ project_id: "p", name: "Widgets" }], live_enabled: true, providers: ["local", "other"] } });
  await modelList(page, "local", { default_model: "local/a", default_variant: "medium", variants: ["low", "medium", "high"],
    models: [{ id: "local/a", label: "Local A", default: true }, { id: "local/b", label: "Local B", variants: ["fast", "deep"] }] });
  await modelList(page, "other", { models: [{ id: "fast", label: "Fast" }] });
  await login(page);
  await open(page, "teams");
  const panel = page.getByTestId("eng-team-r1");
  await page.getByRole("button", { name: "Create a ready-made team" }).click();
  await page.getByLabel("Team type").selectOption("live");
  const provider = panel.getByRole("combobox", { name: "Provider" });
  const model = panel.getByRole("combobox", { name: "Model" });
  const level = panel.getByRole("combobox", { name: "Reasoning level" });
  // the provider default's levels, its own level named
  await expect(level.locator("option")).toHaveText(["Default (medium)", "low", "medium", "high"]);
  await expect(level).toHaveValue("");
  await level.selectOption("high");
  await model.selectOption("Local A");
  await expect(level).toHaveValue("high");
  // a model with levels of its own offers those; a level it lacks goes back to the default
  await model.selectOption("Local B");
  await expect(level.locator("option")).toHaveText(["Default (medium)", "fast", "deep"]);
  await expect(level).toHaveValue("");
  await level.selectOption("deep");
  await model.selectOption("Other…");
  await panel.getByRole("textbox", { name: "Model ID" }).fill("custom/x");
  await expect(level.locator("option")).toHaveText(["Default (medium)", "low", "medium", "high"]);
  await expect(level).toHaveValue("");
  await level.selectOption("low");
  // a provider without levels offers none; another provider starts again from its default level
  await provider.selectOption("other");
  await expect(model.locator("option")).toHaveText(["Provider default", "Fast", "Other…"]);
  await expect(level).toBeHidden();
  await provider.selectOption("local");
  await expect(level).toHaveValue("");
  await model.selectOption("Local B");
  await level.selectOption("deep");
  await page.getByRole("button", { name: "Create and use team" }).click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-team-select-r1")).toHaveValue("team0");
  expect(f.calls.map((c) => c.body)).toEqual([{ store: "default", project_id: "p", provider: "local", model: "local/b", variant: "deep", timeoutSeconds: 3500 }, { studio_store: "default", project_id: "p", team_id: "team0" }]);
});

test("Engineering live teams take the time limit of each agent call", async ({ page }) => {
  const f = await fake(page, { repos: [repo()], options: { projects: [{ project_id: "p", name: "Widgets" }], live_enabled: true, providers: ["local"] } });
  await modelList(page, "local", { models: [{ id: "small", label: "Small" }] });
  await login(page);
  await open(page, "teams");
  const panel = page.getByTestId("eng-team-r1");
  await page.getByRole("button", { name: "Create a ready-made team" }).click();
  const limit = panel.getByRole("spinbutton", { name: "Time limit per call" });
  await expect(limit).toBeHidden();  // a rehearsal makes no agent call
  await page.getByLabel("Team type").selectOption("live");
  await expect(limit).toHaveValue("3500");
  const submit = page.getByRole("button", { name: "Create and use team" });
  for (const bad of ["9", "3501", "12.5", ""]) {
    await limit.fill(bad);
    await expect(limit).toHaveAttribute("aria-invalid", "true");
    await expect(panel).toContainText("10 to 3500 seconds");
    await expect(submit).toBeDisabled();
  }
  await limit.fill("600");
  await expect(limit).toHaveAttribute("aria-invalid", "false");
  await submit.click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-team-select-r1")).toHaveValue("team0");
  expect(f.calls.map((c) => c.body)).toEqual([{ store: "default", project_id: "p", provider: "local", timeoutSeconds: 600 }, { studio_store: "default", project_id: "p", team_id: "team0" }]);
});

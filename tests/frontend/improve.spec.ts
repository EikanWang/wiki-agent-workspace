/* Validate & Improve (the /api/v1/improve routes and the shared ValidatePanel): real cases with criteria and holdouts,
   baseline evaluations on real runs, a durable discussion with the agent CLI (find-gaps and its suggested cases), the
   bounded improvement sessions (Discuss, Assisted, Autopilot) on an isolated candidate, the regression and stale
   checks, and the explicit Apply — on a shared workflow (Studio → Workflows), a Studio project workflow and a task
   force. The agent is the isolated fake opencode: each test queues its answers (POST /e2e/agent-replies; the object
   entries of tests/fakes/fake-opencode fail, delay or echo the prompt). Runs are real: the test release `test@1`
   (tests/frontend/start_server.py, no fixture: its handlers run in a bare synthetic world with the case's inputs) for
   the shared workflow, the deterministic `core.*` handlers in Studio.

   The panel's test ids are `<prefix>-…` (wf-validate, as-validate, as-force-vi); the result rows (`vi-result`), the
   badges (`vi-holdout`, `vi-fixture`) and the gap lists (`vi-gaps`) are shared. Each test makes its own workflows,
   projects and targets. */
import { expect, test, type Locator, type Page } from "@playwright/test";
import { blankProject, catalog, components, login, openStudio, type Call } from "./agentstudio_helpers";

test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });
// the fake opencode's queued answers a test did not use would answer the next spec's turns on this server
test.afterEach(async ({ request }) => { await request.post("/e2e/agent-replies", { data: [], maxRetries: 2 }); });

/** a fake opencode answer; `expectPrompt` / `rejectPrompt` fail the turn unless its prompt holds / lacks these texts */
type Reply = string | { text?: string; sleep?: number; fail?: string; echoPrompt?: boolean; expectPrompt?: string[]; rejectPrompt?: string[] };
const queue = async (page: Page, replies: Reply[]) => {
  const r = await page.request.post("/e2e/agent-replies", { data: replies });
  expect(r.ok()).toBe(true);
};
const uid = () => Date.now().toString(36) + Math.floor(Math.random() * 1296).toString(36);

// ---- the agent's answers as backend/app/improve_agent.py reads them: one JSON object (here in a ```json block)
const fenced = (prose: string, obj: unknown) => `${prose}\n\n\`\`\`json\n${JSON.stringify(obj, null, 2)}\n\`\`\``;
type Gap = { title: string; detail: string; caseIds?: string[]; severity: "high" | "medium" | "low" };
const gapsReply = (reply: string, gaps: Gap[], suggestedCases: unknown[] = []) => fenced("Here is what I found.", { reply, gaps, suggestedCases });
const proposal = (definition: unknown, summary: string, gaps: Gap[] = []) =>
  fenced("My proposal:", { reply: `The failing cases point at one step. ${summary}`, gaps, summary, rationale: `Because: ${summary}`, definition });

// ---- a shared workflow of the test release: count = start + 1 (add_one) or + 2 (add_two)
const countFlow = (id: string, handler = "test.add_one", max = 1) => ({
  schemaVersion: 2, id, registry: "test@1", entry: "loop",
  nodes: {
    loop: { kind: "loop", entry: "step", maxIterations: max, carry: ["count"],
      nodes: { step: { kind: "task", handler, next: { done: { exit: "complete" } } } },
      next: { complete: "end", budget_exhausted: "end" } },
    end: { kind: "end", handler: "test.result" },
  },
});
/** The input of a test@1 case: its release ships no fixture, so the run is the bare synthetic world with these inputs. */
const countInput = (start: number) => ({ mode: "native", inputs: { start, limit: 99 } });
const countIs = (expected: number, op = "equals", id = "count") => ({ id, kind: "output", path: "count", op, expected });
const completed = { id: "status", kind: "status", expected: "completed" };

async function sharedWorkflow(call: Call, id: string) {
  const r = await call("PUT", `/workflows/${id}`, { definition: countFlow(id), layout: {} });
  expect(r.status, JSON.stringify(r.body)).toBe(200);
}
const workflow = async (call: Call, id: string) => (await call("GET", `/workflows/${id}`)).body;
const revisions = async (call: Call, id: string) => (await workflow(call, id)).revisions as unknown[];
const stepHandler = (d: any) => d.definition.nodes.loop.nodes.step.handler as string;
/** Cases run on a scratch engine: the workflow's own run list stays empty. */
async function noRuns(call: Call, id: string) {
  const r = await call("GET", `/workflows/runs/list?workflow=${encodeURIComponent(id)}&children=true`);
  expect(r.status).toBe(200);
  expect(r.body.runs, `runs of ${id}`).toEqual([]);
}

async function openTarget(call: Call, ref: Record<string, string>): Promise<any> {
  const r = await call("POST", "/improve/targets", { ref });
  expect(r.status, JSON.stringify(r.body)).toBe(200);
  return r.body;
}
async function addCase(call: Call, target: string, draft: Record<string, unknown>): Promise<any> {
  const r = await call("POST", `/improve/targets/${target}/cases`, { enabled: true, notes: "", holdout: false, ...draft });
  expect(r.status, JSON.stringify(r.body)).toBe(201);
  return r.body;
}
const casesOf = async (call: Call, target: string) => (await call("GET", `/improve/targets/${target}/cases`)).body.cases as any[];
const FINISHED = ["completed", "stopped", "failed", "stale"];
async function sessionReaches(call: Call, id: string, statuses: string[], timeout = 60_000): Promise<any> {
  let s: any = null;
  await expect.poll(async () => { s = (await call("GET", `/improve/sessions/${id}`)).body; return s?.status; },
    { timeout, message: `session ${id}` }).toMatch(new RegExp(`^(${statuses.join("|")})$`));
  return s;
}
/** The id of the target's newest session once it is not `before` (the one the UI just started). */
async function newSession(call: Call, target: string, before: string | null): Promise<string> {
  let id = "";
  await expect.poll(async () => {
    id = ((await call("GET", `/improve/targets/${target}/sessions`)).body.sessions ?? [])[0]?.id ?? "";
    return id && id !== before ? id : "";
  }, { timeout: 15_000 }).not.toBe("");
  return id;
}

// ---- the panel
const panel = (scope: Page | Locator, prefix: string) => {
  const root = scope.getByTestId(prefix);
  const id = (s: string) => root.getByTestId(`${prefix}-${s}`);
  return {
    prefix, root, id,
    tab: (v: "discuss" | "cases" | "evaluate" | "improve" | "history") => id(`tab-${v}`).click(),
    pane: (v: "discuss" | "cases" | "evaluate" | "improve" | "history") => id(`pane-${v}`),
    /** an element of one view (the Evaluate and Improve views each show a session) */
    in: (v: "evaluate" | "improve", s: string) => id(`pane-${v}`).getByTestId(`${prefix}-${s}`),
    /** the discussion's agent replies (not the session notes) */
    replies: root.locator(`[data-testid="${prefix}-message"][data-role="agent"]:not([data-mode="session"])`),
    caseRow: (c: string) => root.locator(`[data-testid="${prefix}-case"][data-case="${c}"]`),
    result: (v: "evaluate" | "improve", c: string) => id(`pane-${v}`).locator(`[data-testid="vi-result"][data-case="${c}"]`),
    iteration: (n: number) => root.locator(`[data-testid="${prefix}-iteration"][data-n="${n}"]`),
    candidateRow: (c: string) => root.locator(`[data-testid="${prefix}-candidate-row"][data-candidate="${c}"]`),
    history: (kind: string) => root.locator(`[data-testid="${prefix}-history-entry"][data-kind="${kind}"]`),
  };
};
type Panel = ReturnType<typeof panel>;

async function opened(p: Panel) {
  await expect(p.root).toHaveAttribute("data-state", "open", { timeout: 15_000 });
  await expect(p.root).toHaveAttribute("data-shown", "true");
}

async function openSharedValidate(page: Page, id: string): Promise<Panel> {
  await openStudio(page, "workflows");
  await page.locator(`[data-testid="wf-item"][data-wf="${id}"]`).click();
  const view = page.getByTestId("wf-view");
  await expect(view.getByTestId("wf-title")).toHaveText(id);
  await view.getByTestId("wf-tab-validate").click();
  const p = panel(view, "wf-validate");
  await opened(p);
  return p;
}

/** A case written in the Cases view: title, the workflow's run inputs, its one criterion an output value. */
async function caseInUi(p: Panel, c: { title: string; mode?: "native" | "fixture"; inputs: unknown; path: string; op: string; expected: string; holdout?: boolean }) {
  await p.tab("cases");
  await p.id("case-new").click();
  const form = p.id("case-editor");
  await expect(form).toBeVisible();
  await p.id("case-title").fill(c.title);
  await p.id("case-mode").selectOption(c.mode ?? "native");
  if (c.mode === "fixture") await expect(p.id("case-fixture")).toHaveValue(""); // the workflow's default fixture
  await p.id("case-inputs").fill(JSON.stringify(c.inputs));
  const crit = form.getByTestId(`${p.prefix}-criterion`);
  await expect(crit).toHaveCount(1); // a new case starts with "the run completes"
  await p.id("criterion-kind").selectOption("output");
  await expect(crit).toHaveAttribute("data-kind", "output");
  await p.id("criterion-path").fill(c.path);
  await p.id("criterion-op").selectOption(c.op);
  await p.id("criterion-expected").fill(c.expected);
  if (c.holdout) await p.id("case-holdout-edit").check();
  await expect(p.id("case-problem")).toHaveCount(0);
  await p.id("case-save").click();
  await expect(form).toBeHidden();
}

/** Answer the shared confirmation dialog titled `title` (its text first checked against `says`). Apply asks in turns
    (the confirmation, then the server's objection), so a dialog is told from the next one by its title. */
async function dialog(page: Page, title: string, says?: RegExp): Promise<Locator> {
  const dlg = page.locator(`[data-testid="confirm-dialog"][aria-label="${title}"]`);
  await expect(dlg).toBeVisible({ timeout: 15_000 });
  if (says) await expect(dlg).toContainText(says);
  return dlg;
}
async function answer(dlg: Locator, button = "confirm-ok") {
  await dlg.getByTestId(button).click();
  await expect(dlg).toBeHidden();
}
const confirm = async (page: Page, title: string, says?: RegExp, button = "confirm-ok") => answer(await dialog(page, title, says), button);
const APPLY = "Apply this candidate?", RISK = "Apply an unverified candidate?", CHANGED = "The design changed";

/** Open the Sum workflow of the store's Blank project in the Designer (after a reload: it was made through the API). */
async function openSum(page: Page, store: string): Promise<Locator> {
  await page.reload();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15_000 });
  if (!(await page.getByTestId("as-panel").isVisible())) await page.getByTestId("activity-agentstudio").click();
  await page.getByTestId("as-store").selectOption(store);
  await page.getByTestId("as-picker-project").selectOption({ label: "Blank" });
  const v = page.getByTestId("as-view");
  await components(v);
  await v.locator('[data-testid="as-item"][data-kind="workflow"][data-name="Sum"]').click();
  return v.getByTestId("as-workflow");
}

// =====================================================================================================================

test("Shared workflow: cases with criteria and a holdout, a baseline on real runs, and a durable discussion that never sees holdouts", async ({ page }) => {
  test.setTimeout(180_000);
  const WF = `vi-count-discuss-${uid()}`;
  const { call, errs } = await login(page);
  await sharedWorkflow(call, WF);
  const p = await openSharedValidate(page, WF);
  await expect(p.id("target")).toContainText(WF);
  await expect(p.id("version")).toHaveAttribute("data-version", "1");
  await expect(p.id("execution")).toContainText(/bare world/);
  await expect(p.id("candidate")).toHaveAttribute("data-state", "none");

  // the panel opened the target; opening it again is idempotent
  const target = await openTarget(call, { kind: "workflow", wfId: WF });
  await expect(p.root).toHaveAttribute("data-target-id", target.id);
  expect(target).toMatchObject({ exists: true, ref: { kind: "workflow", wfId: WF }, current: { version: "1", label: "revision 1", draftPending: false } });
  expect(target.execution).toMatchObject({ available: true, kind: "workflow-fixture" });
  expect(target.agent.providers).toContain("opencode");
  const listed = (await call("GET", "/improve/targets?kind=workflow")).body.targets as { id: string }[];
  expect(listed.filter((t) => t.id === target.id)).toHaveLength(1);

  // two cases written in the UI (native inputs; the default fixture, here the release's bare world), a holdout
  // through the API
  await caseInUi(p, { title: "One becomes three", inputs: { start: 1, limit: 99 }, path: "count", op: "equals", expected: "3" });
  await expect.poll(async () => (await casesOf(call, target.id)).length).toBe(1);
  const one = (await casesOf(call, target.id))[0];
  expect(one).toMatchObject({ title: "One becomes three", holdout: false, enabled: true, source: { kind: "user" }, input: countInput(1) });
  expect(one.criteria).toEqual([expect.objectContaining({ kind: "output", path: "count", op: "equals" })]);
  const held = await addCase(call, target.id, { title: "HOLDOUT-five-becomes-seven", input: countInput(5), criteria: [countIs(7)], holdout: true });
  await caseInUi(p, { title: "Zero becomes one", mode: "fixture", inputs: { start: 0, limit: 99 }, path: "count", op: "equals", expected: "1" });
  await expect.poll(async () => (await casesOf(call, target.id)).length).toBe(3);
  const fine = (await casesOf(call, target.id)).find((x) => x.title === "Zero becomes one");
  expect(fine.input).toEqual({ mode: "fixture", inputs: { start: 0, limit: 99 } }); // no fixture name is stored
  await expect(p.root.getByTestId("wf-validate-case")).toHaveCount(3);
  await expect(p.caseRow(held.id)).toHaveAttribute("data-holdout", "true");
  await expect(p.caseRow(held.id).getByTestId("vi-holdout")).toBeVisible();
  await expect(p.caseRow(one.id)).toHaveAttribute("data-holdout", "false");
  await expect(p.caseRow(one.id).getByTestId("vi-holdout")).toHaveCount(0);
  await expect(p.id("tab-cases")).toContainText("(3)");

  // an edit needs the generation it read
  const stale = await call("PUT", `/improve/cases/${fine.id}`, { notes: "x", generation: fine.generation + 7 });
  expect(stale.status).toBe(409);
  expect(stale.body.error.code).toBe("stale_case");

  // the baseline: real (synthetic-world) runs scored against the criteria; holdouts are left out unless asked for
  await p.tab("evaluate");
  await p.id("evaluate").click();
  const evalId = await newSession(call, target.id, null);
  const ev = await sessionReaches(call, evalId, FINISHED);
  expect(ev, JSON.stringify(ev)).toMatchObject({ mode: "evaluate", trigger: "user", status: "completed", holdoutIds: [] });
  expect(ev.baseline.training).toMatchObject({ pass: 1, fail: 1, error: 0, total: 2 });
  const byCase = Object.fromEntries((ev.baseline.results as any[]).map((r) => [r.caseId, r]));
  expect(byCase[one.id]).toMatchObject({ verdict: "fail", subject: "baseline", synthetic: true, execution: { status: "completed" } });
  expect(byCase[one.id].criteria[0]).toMatchObject({ verdict: "fail", basis: "deterministic" });
  expect(byCase[one.id].criteria[0].detail).toContain("2");
  expect(byCase[fine.id].verdict).toBe("pass");
  expect(byCase[held.id]).toBeUndefined();
  await noRuns(call, WF);
  await expect(p.in("evaluate", "session")).toHaveAttribute("data-session", evalId);
  await expect(p.in("evaluate", "session")).toHaveAttribute("data-status", "completed");
  await expect(p.result("evaluate", one.id)).toHaveAttribute("data-verdict", "fail");
  await expect(p.result("evaluate", fine.id)).toHaveAttribute("data-verdict", "pass");
  await expect(p.result("evaluate", one.id).getByTestId("vi-fixture")).toBeVisible();
  await expect(p.result("evaluate", one.id).locator('li[data-verdict="fail"]')).toHaveCount(1);
  await expect(p.result("evaluate", held.id)).toHaveCount(0);
  // the latest baseline is kept on the case
  expect((await casesOf(call, target.id)).find((c) => c.id === one.id).last.verdict).toBe("fail");
  await p.tab("cases");
  await expect(p.caseRow(one.id).getByTestId("wf-validate-case-verdict")).toHaveAttribute("data-verdict", "fail");

  // discuss: the agent's prompt holds the training cases and their results, never a holdout
  await p.tab("discuss");
  await queue(page, [{ text: "The count is one short.", echoPrompt: true }]);
  await p.id("text").fill("Why does one not become three?");
  await p.id("send").click();
  await expect(p.replies).toHaveCount(1);
  await expect(p.replies.first()).toHaveAttribute("data-status", "done", { timeout: 30_000 });
  await expect(p.replies.first()).toContainText("The count is one short.");
  await expect(p.id("log")).toHaveAttribute("data-pending", "false");
  const msgs = (await call("GET", `/improve/targets/${target.id}/messages`)).body;
  expect(msgs.pending).toBe(false);
  const said = (msgs.messages as any[]).find((m) => m.role === "agent" && m.mode === "discuss");
  expect(said).toMatchObject({ status: "done", agent: { provider: "opencode" } });
  expect(said.text).toContain("One becomes three");
  expect(said.text).toContain("Why does one not become three?");
  expect(said.text).not.toContain("HOLDOUT-five-becomes-seven");

  // find gaps: the gaps and a suggested case, added as a case of the agent
  const suggestion = { title: "Zero becomes two", input: countInput(0), criteria: [countIs(2)], notes: "" };
  await queue(page, [gapsReply("The step adds one where two are expected.",
    [{ title: "Adds one instead of two", detail: "count is start + 1", caseIds: [one.id], severity: "high" }], [suggestion])]);
  await p.id("say-gaps").click();
  await expect(p.id("say-gaps")).toHaveAttribute("aria-checked", "true");
  await p.id("send").click(); // an empty box: the latest results
  await expect(p.replies).toHaveCount(2);
  const gapMsg = p.replies.nth(1);
  await expect(gapMsg).toHaveAttribute("data-status", "done", { timeout: 30_000 });
  await expect(gapMsg).toHaveAttribute("data-mode", "find-gaps");
  await expect(gapMsg).toContainText("The step adds one where two are expected.");
  await expect(gapMsg.getByTestId("vi-gaps")).toContainText("Adds one instead of two");
  await expect(gapMsg.getByTestId("vi-gaps")).toContainText("One becomes three");
  await expect(gapMsg.getByTestId("wf-validate-suggestion")).toContainText("Zero becomes two");
  await gapMsg.getByTestId("wf-validate-adopt").click();
  await expect.poll(async () => (await casesOf(call, target.id)).length).toBe(4);
  const adopted = (await casesOf(call, target.id)).find((c) => c.title === "Zero becomes two");
  expect(adopted).toMatchObject({ holdout: false, source: { kind: "agent", messageId: await gapMsg.getAttribute("data-message") } });
  await p.tab("cases");
  await expect(p.caseRow(adopted.id)).toContainText("suggested by the agent");

  // a failed reply is shown as failed and retried
  await p.tab("discuss");
  await p.id("say-discuss").click();
  await queue(page, [{ fail: "model overloaded" }, "Now it answers."]);
  await p.id("text").fill("Try again?");
  await p.id("send").click();
  await expect(p.replies).toHaveCount(3);
  const failed = p.replies.nth(2);
  await expect(failed).toHaveAttribute("data-status", "failed", { timeout: 30_000 });
  await failed.getByTestId("wf-validate-retry").click();
  await expect(p.replies.nth(2)).toHaveAttribute("data-status", "done", { timeout: 30_000 });
  await expect(p.replies.nth(2)).toContainText("Now it answers.");
  await expect(p.replies).toHaveCount(3);

  // the discussion and the cases survive a reload; history lists the evaluation
  await page.reload();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15_000 });
  const again = await openSharedValidate(page, WF);
  await again.tab("discuss");
  await expect(again.replies).toHaveCount(3);
  await again.tab("history");
  await expect(again.history("session").first()).toBeVisible();
  await expect(again.id("tab-cases")).toContainText("(4)");
  expect(errs).toEqual([]);
});

// e2e shard split
test("Autopilot fixes the failing case in an isolated candidate, holdouts pass, nothing changes until Apply makes a new revision", async ({ page }) => {
  test.setTimeout(180_000);
  const WF = `vi-count-autopilot-${uid()}`;
  const { call, errs } = await login(page);
  await sharedWorkflow(call, WF);
  const target = await openTarget(call, { kind: "workflow", wfId: WF });
  const one = await addCase(call, target.id, { title: "One becomes three", input: countInput(1), criteria: [countIs(3), completed] });
  const zero = await addCase(call, target.id, { title: "Zero ends at most at two", input: countInput(0), criteria: [countIs(2, "lte")] });
  const held = await addCase(call, target.id, { title: "Five becomes seven", input: countInput(5), criteria: [countIs(7)], holdout: true });
  const p = await openSharedValidate(page, WF);

  await queue(page, [proposal(countFlow(WF, "test.add_two"), "Add two in the step instead of one.",
    [{ title: "Adds one", detail: "count = start + 1", caseIds: [one.id], severity: "high" }])]);
  await p.tab("improve");
  await expect(p.id("iterations-empty")).toBeVisible();
  await p.id("mode-autopilot").click();
  await expect(p.id("mode-autopilot")).toHaveAttribute("aria-checked", "true");
  await p.id("iterations").fill("3");
  await p.id("improve-start").click();
  const sid = await newSession(call, target.id, null);
  await expect(p.in("improve", "session")).toHaveAttribute("data-session", sid);
  const s = await sessionReaches(call, sid, FINISHED, 120_000);
  expect(s, JSON.stringify(s)).toMatchObject({ mode: "autopilot", status: "completed", maxIterations: 3, holdoutIds: [held.id], outcome: { verdict: "improved" } });
  expect([...s.caseIds].sort()).toEqual([one.id, zero.id].sort());
  expect(s.baseline.training).toMatchObject({ pass: 1, fail: 1, total: 2 });
  expect(s.baseline.holdout).toMatchObject({ pass: 0, fail: 1, total: 1 });
  expect(s.iterations).toHaveLength(1); // every training case passed: it stopped by itself
  expect(s.iterations[0]).toMatchObject({ n: 1, status: "done", candidateId: s.bestCandidateId });
  await expect(p.in("improve", "session")).toHaveAttribute("data-status", "completed", { timeout: 15_000 });
  await expect(p.iteration(1)).toHaveAttribute("data-status", "done");
  await expect(p.in("improve", "session-outcome")).toHaveAttribute("data-verdict", "improved");

  const cand = (await call("GET", `/improve/candidates/${s.bestCandidateId}`)).body;
  expect(cand).toMatchObject({ state: "recommended", sessionId: sid, iteration: 1, base: { digest: target.current.digest }, regressions: [], applied: null });
  expect(cand.fixed).toEqual(expect.arrayContaining([one.id, held.id]));
  expect(cand.final.holdout).toMatchObject({ pass: 1, total: 1 });
  expect(stepHandler(cand)).toBe("test.add_two");
  expect(cand.diff).toEqual(expect.arrayContaining([expect.objectContaining({ path: "nodes.loop.nodes.step.handler", op: "change", before: "test.add_one", after: "test.add_two" })]));
  // isolated: the workflow itself is untouched, no draft was written, no run was added to it
  expect(await revisions(call, WF)).toHaveLength(1);
  const now = await workflow(call, WF);
  expect(stepHandler(now)).toBe("test.add_one");
  expect(now.draft).toBeFalsy();
  await noRuns(call, WF);
  // the agent's analysis is in the discussion, as a session reply
  const notes = ((await call("GET", `/improve/targets/${target.id}/messages`)).body.messages as any[]).filter((m) => m.mode === "session" && m.sessionId === sid);
  expect(notes.some((m) => m.role === "agent" && m.text.includes("Add two in the step instead of one."))).toBe(true);

  // the candidate bar recommends it; its review shows the change and the final check
  await expect(p.id("candidate")).toHaveAttribute("data-state", "recommended");
  await expect(p.id("candidate")).toHaveAttribute("data-candidate", cand.id);
  await p.id("candidate-review").click();
  const view = p.root.locator(`[data-testid="wf-validate-candidate-view"][data-candidate="${cand.id}"]`);
  await expect(view).toBeVisible();
  await expect(view.getByTestId("wf-validate-candidate-diff")).toContainText("test.add_two");
  await expect(view.getByTestId("wf-validate-candidate-fixed")).toContainText("One becomes three");
  await expect(view.getByTestId("wf-validate-candidate-regressions")).toHaveCount(0);
  await expect(view.getByTestId("wf-validate-candidate-final")).toBeVisible();

  // Apply: a new saved revision; the candidate is applied, the target moves on
  await p.id("apply").click();
  await confirm(page, APPLY, /made from revision 1/);
  await expect(p.id("msg")).toContainText(`Applied: ${WF} is now at revision 2`, { timeout: 15_000 });
  await expect(p.id("msg")).toHaveAttribute("data-error", "false");
  await expect(p.id("version")).toHaveAttribute("data-version", "2");
  // an applied candidate leaves the bar (it shows open candidates only) and is listed as applied
  await expect(p.id("candidate")).toHaveAttribute("data-state", "none");
  await expect(p.candidateRow(cand.id)).toHaveAttribute("data-state", "applied");
  expect(await revisions(call, WF)).toHaveLength(2);
  expect(stepHandler(await workflow(call, WF))).toBe("test.add_two");
  await noRuns(call, WF);
  const after = (await call("GET", `/improve/targets/${target.id}`)).body;
  expect(after.current).toMatchObject({ version: "2", label: "revision 2" });
  expect(after.current.digest).not.toBe(target.current.digest);
  expect((await call("GET", `/improve/candidates/${cand.id}`)).body).toMatchObject({ state: "applied", applied: { version: "2", label: "revision 2", acceptedRisk: false } });

  // applying the same candidate again: its base is no longer current
  const twice = await call("POST", `/improve/candidates/${cand.id}/apply`, { expectedDigest: cand.base.digest, overwriteDraft: false });
  expect(twice.status).toBe(409);
  expect(twice.body.error.code).toBe("stale_target");

  // history: the session and the apply; the case's trend: the baseline fail, the candidate pass
  await p.tab("history");
  await expect(p.history("session").first()).toBeVisible();
  await expect(p.history("applied").first()).toContainText("revision 2");
  const hist = (await call("GET", `/improve/targets/${target.id}/history`)).body.entries as any[];
  expect(hist.map((e) => e.kind)).toEqual(expect.arrayContaining(["session", "applied"]));
  const trend = (await call("GET", `/improve/cases/${one.id}/results`)).body.results as any[];
  expect(trend.map((r) => `${r.subject}:${r.verdict}`)).toEqual(expect.arrayContaining(["baseline:fail", "candidate:pass"]));
  expect(errs).toEqual([]);
});

// e2e shard split
test("Assisted pauses after each round: a regression is shown and never recommended, guidance continues, a regressed candidate needs an accepted risk", async ({ page }) => {
  test.setTimeout(180_000);
  const WF = `vi-count-assisted-${uid()}`;
  const { call, errs } = await login(page);
  await sharedWorkflow(call, WF);
  const target = await openTarget(call, { kind: "workflow", wfId: WF });
  const one = await addCase(call, target.id, { title: "One becomes three", input: countInput(1), criteria: [countIs(3)] });
  const ten = await addCase(call, target.id, { title: "Ten stays at most eleven", input: countInput(10), criteria: [countIs(11, "lte")] });
  const p = await openSharedValidate(page, WF);

  // round 1 fixes one case and breaks the other
  const guidance = `Do not break the ten case (${WF}).`;
  // the goal reaches the agent; the guidance (not given yet) does not
  await queue(page, [{ text: proposal(countFlow(WF, "test.add_two"), "Add two."), expectPrompt: ["Make one become three."], rejectPrompt: [guidance] }]);
  await p.tab("improve");
  await p.id("mode-assisted").click();
  await p.id("iterations").fill("2");
  await p.id("goal").fill("Make one become three.");
  await p.id("improve-start").click();
  const sid = await newSession(call, target.id, null);
  let s = await sessionReaches(call, sid, ["awaiting_user", ...FINISHED], 120_000);
  expect(s, JSON.stringify(s)).toMatchObject({ mode: "assisted", status: "awaiting_user", iteration: 1, maxIterations: 2, goal: "Make one become three." });
  const first = s.iterations[0].candidateId as string;
  const c1 = (await call("GET", `/improve/candidates/${first}`)).body;
  expect(c1).toMatchObject({ state: "evaluated", fixed: [one.id], regressions: [ten.id] });
  expect(s.bestCandidateId).toBeFalsy(); // a regression is never kept as the best
  // an awaiting session is refreshed by its event, not by polling
  await expect(p.in("improve", "session")).toHaveAttribute("data-status", "awaiting_user", { timeout: 15_000 });
  await expect(p.iteration(1)).toContainText("regressions");
  await expect(p.in("improve", "session-continue")).toBeEnabled();
  await expect(p.id("improve-start")).toBeDisabled();
  await expect(p.id("improve-blocked")).toContainText("under way");
  await expect(p.candidateRow(first)).toContainText("1 regression");

  // a second session is refused while this one waits
  const second = await call("POST", `/improve/targets/${target.id}/sessions`, { mode: "autopilot", maxIterations: 1 });
  expect(second.status).toBe(409);
  expect(second.body.error.code).toBe("session_active");

  // continue with guidance: round 2 changes the loop bound only (no fix, no regression), then the round limit ends it
  // (the round-2 answer is given only to a prompt that holds the typed guidance, next to the goal and round 1)
  await queue(page, [{ text: proposal(countFlow(WF, "test.add_one", 2), "Keep adding one; allow a second iteration."),
    expectPrompt: [guidance, "Make one become three.", "Add two."] }]);
  await p.in("improve", "session-guidance").fill(guidance);
  await p.in("improve", "session-continue").click();
  s = await sessionReaches(call, sid, FINISHED, 120_000);
  expect(s, JSON.stringify(s)).toMatchObject({ status: "completed", iteration: 2, outcome: { verdict: "no-improvement" } });
  expect(s.iterations).toHaveLength(2);
  expect(s.iterations[1], JSON.stringify(s.iterations[1])).toMatchObject({ n: 2, status: "done", candidateId: expect.any(String) });
  const said = ((await call("GET", `/improve/targets/${target.id}/messages`)).body.messages as any[]).filter((m) => m.sessionId === sid);
  expect(said.filter((m) => m.role === "agent").map((m) => m.status)).toEqual(["done", "done"]);
  await expect(p.in("improve", "session")).toHaveAttribute("data-status", "completed", { timeout: 15_000 });
  await expect(p.iteration(2)).toHaveAttribute("data-status", "done");
  await expect(p.in("improve", "session-outcome")).toHaveAttribute("data-verdict", "no-improvement");
  const cands = (await call("GET", `/improve/targets/${target.id}/candidates`)).body.candidates as any[];
  expect(cands).toHaveLength(2);
  expect(cands.filter((c) => c.state === "recommended")).toEqual([]);
  const other = cands.find((c) => c.id !== first)!;

  // a regressed candidate is applied only with an accepted risk: in the UI, a second confirmation; cancelled
  await p.candidateRow(first).getByTestId("wf-validate-candidate-open").click();
  const view = p.root.locator(`[data-testid="wf-validate-candidate-view"][data-candidate="${first}"]`);
  await expect(view.getByTestId("wf-validate-candidate-regressions")).toContainText("Ten stays at most eleven");
  await view.getByTestId("wf-validate-candidate-apply").click();
  await confirm(page, APPLY, /1 case that passed before no longer passe?s? on it.*breaks 1 case/);
  await confirm(page, RISK, /no longer pass on it \(fail, error or unknown\): Ten stays at most eleven\./, "confirm-cancel");
  expect(await revisions(call, WF)).toHaveLength(1);
  const refused = await call("POST", `/improve/candidates/${first}/apply`, { expectedDigest: c1.base.digest, overwriteDraft: false });
  expect(refused.status).toBe(409);
  expect(refused.body.error).toMatchObject({ code: "not_verified", details: { regressions: [ten.id] } });
  expect(await revisions(call, WF)).toHaveLength(1);

  // accepted: revision 2, and the other candidate of the same base is stale
  await view.getByTestId("wf-validate-candidate-apply").click();
  await confirm(page, APPLY);
  await confirm(page, RISK, /Ten stays at most eleven/);
  await expect(p.id("msg")).toContainText("revision 2", { timeout: 15_000 });
  expect(await revisions(call, WF)).toHaveLength(2);
  expect((await call("GET", `/improve/candidates/${first}`)).body).toMatchObject({ state: "applied", applied: { label: "revision 2", acceptedRisk: true } });
  expect((await call("GET", `/improve/candidates/${other.id}`)).body.state).toBe("stale");
  await expect(p.candidateRow(other.id)).toHaveAttribute("data-state", "stale");
  await noRuns(call, WF);
  expect(errs).toEqual([]);
});

// e2e shard split
test("Discuss proposes without executing; a workflow changed elsewhere makes Apply stale and offers to evaluate; a running session stops", async ({ page }) => {
  test.setTimeout(180_000);
  const WF = `vi-count-stale-${uid()}`;
  const { call, errs } = await login(page);
  await sharedWorkflow(call, WF);
  const target = await openTarget(call, { kind: "workflow", wfId: WF });
  await addCase(call, target.id, { title: "One becomes three", input: countInput(1), criteria: [countIs(3)] });
  const p = await openSharedValidate(page, WF);

  // discuss: the analysis and one proposed change, nothing executed beyond the baseline
  await queue(page, [proposal(countFlow(WF, "test.add_two"), "Add two.")]);
  await p.tab("improve");
  await p.id("mode-discuss").click();
  await expect(p.id("iterations")).toHaveCount(0);
  await p.id("improve-start").click();
  const sid = await newSession(call, target.id, null);
  const s = await sessionReaches(call, sid, FINISHED, 120_000);
  expect(s, JSON.stringify(s)).toMatchObject({ mode: "discuss", status: "completed", maxIterations: 1, outcome: { verdict: "proposed" } });
  const cand = (await call("GET", `/improve/candidates/${s.iterations[0].candidateId}`)).body;
  expect(cand).toMatchObject({ state: "proposed", score: null, final: null });
  await expect(p.id("candidate")).toHaveAttribute("data-state", "proposed", { timeout: 15_000 });
  await expect(p.in("improve", "session-outcome")).toHaveAttribute("data-verdict", "proposed");

  // never executed: Apply asks twice; cancelling the risk leaves the workflow as it was
  await p.id("apply").click();
  await confirm(page, APPLY, /not verified: it has not had a complete final check/);
  await confirm(page, RISK, /Nothing shows that this candidate works/, "confirm-cancel");
  expect(await revisions(call, WF)).toHaveLength(1);

  // the workflow moves on elsewhere while the user is confirming an Apply: the server refuses it as stale, and the
  // panel offers to evaluate the current version
  await p.id("apply").click();
  const asking = await dialog(page, APPLY, /made from revision 1; the current version is revision 1/);
  const moved = await call("PUT", `/workflows/${WF}`, { definition: countFlow(WF, "test.add_one", 3), baseRevision: 1 });
  expect(moved.status, JSON.stringify(moved.body)).toBe(200);
  await answer(asking);
  await confirm(page, CHANGED, /now revision 2/, "confirm-evaluate");
  expect(await revisions(call, WF)).toHaveLength(2);
  expect(stepHandler(await workflow(call, WF))).toBe("test.add_one"); // revision 2 is the outside change, not the candidate
  expect((await call("GET", `/improve/candidates/${cand.id}`)).body.state).toBe("stale");
  const r = await call("POST", `/improve/candidates/${cand.id}/apply`, { expectedDigest: cand.base.digest, overwriteDraft: false, acceptRisk: true });
  expect(r.status).toBe(409);
  expect(r.body.error.code).toBe("stale_target");
  expect(r.body.error.details.current).toMatchObject({ version: "2", label: "revision 2" });
  const reeval = await newSession(call, target.id, sid);
  const ev = await sessionReaches(call, reeval, FINISHED, 60_000);
  expect(ev).toMatchObject({ mode: "evaluate", status: "completed", base: { version: "2" } });
  await expect(p.pane("evaluate")).toBeVisible();
  await expect(p.pane("evaluate").getByTestId("wf-validate-session")).toHaveAttribute("data-session", reeval);
  await expect(p.id("version")).toHaveAttribute("data-version", "2");
  expect(await revisions(call, WF)).toHaveLength(2);

  // a pending draft: the target says so
  const draft = await call("PUT", `/workflows/${WF}/draft`, { definition: countFlow(WF, "test.add_one", 4), layout: {}, baseRevision: 2, token: null });
  expect(draft.status, JSON.stringify(draft.body)).toBe(200);
  // (a target is read through a snapshot kept for up to 2 s)
  const pending = async () => (await call("GET", `/improve/targets/${target.id}`)).body.current.draftPending;
  await expect.poll(pending, { timeout: 10_000 }).toBe(true);
  // a draft saved elsewhere sends no Validate & Improve event: the panel reads it again when it is shown again
  const reshow = async () => {
    await page.getByTestId("wf-view").getByTestId("wf-tab-runs").click();
    await page.getByTestId("wf-view").getByTestId("wf-tab-validate").click();
    await expect(p.root).toHaveAttribute("data-shown", "true");
  };
  await reshow();
  await expect(p.id("draft")).toContainText("There are unsaved edits", { timeout: 15_000 });
  await expect(p.id("draft")).toContainText("revision 2");
  await call("DELETE", `/workflows/${WF}/draft`);
  await expect.poll(pending, { timeout: 10_000 }).toBe(false);
  await reshow();
  await expect(p.id("draft")).toHaveCount(0, { timeout: 15_000 });

  // a running session stops (the agent is still thinking); what was recorded is kept
  await queue(page, [{ sleep: 60, text: proposal(countFlow(WF, "test.add_two"), "Slow.") }]);
  await p.tab("improve");
  await p.id("mode-autopilot").click();
  await p.id("improve-start").click();
  const slow = await newSession(call, target.id, reeval);
  await expect.poll(async () => (await call("GET", `/improve/sessions/${slow}`)).body.phase, { timeout: 60_000 }).toBe("analysing");
  await expect(p.in("improve", "session")).toHaveAttribute("data-session", slow);
  await expect(p.in("improve", "session")).toHaveAttribute("data-status", "running");
  await p.in("improve", "session-stop").click();
  await confirm(page, "Stop this session?", /What was recorded so far is kept/);
  const stopped = await sessionReaches(call, slow, FINISHED, 30_000);
  expect(stopped.status).toBe("stopped");
  expect(stopped.baseline.training.total).toBe(1);
  await expect(p.in("improve", "session")).toHaveAttribute("data-status", "stopped", { timeout: 15_000 });
  await expect(p.id("improve-start")).toBeEnabled();
  await noRuns(call, WF);
  expect(await revisions(call, WF)).toHaveLength(2);
  expect(errs).toEqual([]);
});

// e2e shard split
test("Requests are idempotent, live effects and bad bounds are refused, and a schedule is shown in History", async ({ page }) => {
  const WF = `vi-count-api-${uid()}`;
  const { call, errs } = await login(page);
  await sharedWorkflow(call, WF);
  const target = await openTarget(call, { kind: "workflow", wfId: WF });
  const draft = { title: "Once", input: countInput(1), criteria: [countIs(2)], requestId: `vi-api-case-${WF}` };
  const a = await call("POST", `/improve/targets/${target.id}/cases`, draft);
  const b = await call("POST", `/improve/targets/${target.id}/cases`, draft);
  expect([a.status, b.status]).toEqual([201, 201]);
  expect(b.body.id).toBe(a.body.id);
  const clash = await call("POST", `/improve/targets/${target.id}/cases`, { ...draft, title: "Other" });
  expect(clash.status).toBe(409);
  expect(clash.body.error.code).toBe("request_conflict");
  expect(await casesOf(call, target.id)).toHaveLength(1);

  const live = await call("POST", `/improve/targets/${target.id}/cases`, { title: "Live", input: { mode: "live", inputs: { start: 1, limit: 9 } }, criteria: [completed] });
  expect(live.status).toBe(400);
  expect(live.body.error.code).toBe("effects_not_isolated");
  expect((await call("POST", `/improve/targets/${target.id}/cases`, { title: "Empty", input: countInput(1), criteria: [] })).status).toBe(400);
  expect((await call("POST", `/improve/targets/${target.id}/cases`, { title: "Bad op", input: countInput(1), criteria: [countIs(2, "lte"), { kind: "output", path: "count", op: "gte", expected: "x" }] })).status).toBe(400);
  expect((await call("POST", "/improve/targets", { ref: { kind: "nothing" } })).status).toBe(400);

  const provider = await call("PUT", `/improve/targets/${target.id}/agent`, { provider: "no-such-cli", model: "", variant: "" });
  expect(provider.status).toBe(400);
  expect(provider.body.error.code).toBe("provider_unavailable");
  const chosen = await call("PUT", `/improve/targets/${target.id}/agent`, { provider: "opencode", model: "fake/beta", variant: "" });
  expect(chosen.status).toBe(200);
  expect(chosen.body.agent.settings).toMatchObject({ provider: "opencode", model: "fake/beta" });

  expect((await call("PUT", `/improve/targets/${target.id}/schedule`, { enabled: true, everyHours: 0, mode: "evaluate" })).status).toBe(400);
  expect((await call("PUT", `/improve/targets/${target.id}/schedule`, { enabled: true, everyHours: 721, mode: "evaluate" })).status).toBe(400);
  expect((await call("PUT", `/improve/targets/${target.id}/schedule`, { enabled: true, everyHours: 24, mode: "assisted" })).status).toBe(400);
  const sched = await call("PUT", `/improve/targets/${target.id}/schedule`, { enabled: true, everyHours: 24, mode: "evaluate" });
  expect(sched.status).toBe(200);
  expect(sched.body.schedule).toMatchObject({ enabled: true, everyHours: 24, mode: "evaluate", nextAt: expect.any(Number) });

  // the panel: the chosen model and the schedule; the schedule is changed and removed there
  const p = await openSharedValidate(page, WF);
  await expect(p.id("cli-model")).toHaveValue("fake/beta");
  await p.tab("history");
  await expect(p.id("schedule")).toHaveAttribute("data-enabled", "true");
  await expect(p.id("schedule")).toContainText("every 24 h");
  await p.id("schedule-edit").click();
  await p.id("schedule-hours").fill("48");
  await p.id("schedule-save").click();
  await expect(p.id("schedule")).toContainText("every 48 h");
  expect((await call("GET", `/improve/targets/${target.id}`)).body.schedule.everyHours).toBe(48);
  await expect(p.history("schedule").first()).toBeVisible();
  await p.id("schedule-remove").click();
  await expect(p.id("schedule")).toHaveAttribute("data-enabled", "false");
  expect((await call("GET", `/improve/targets/${target.id}`)).body.schedule).toBeNull();

  // a session without training cases is refused; too many rounds too
  const tooMany = await call("POST", `/improve/targets/${target.id}/sessions`, { mode: "autopilot", maxIterations: 6 });
  expect(tooMany.status).toBe(400);
  await call("DELETE", `/improve/cases/${a.body.id}`);
  expect(await casesOf(call, target.id)).toHaveLength(0);
  const none = await call("POST", `/improve/targets/${target.id}/sessions`, { mode: "autopilot", maxIterations: 1 });
  expect(none.status).toBe(409);
  expect(none.body.error.code).toBe("no_cases");
  await p.tab("improve");
  await expect(p.id("improve-start")).toBeDisabled();
  await expect(p.id("improve-blocked")).toContainText("training case");
  await noRuns(call, WF);
  // the check sees a real run of this workflow: one started on the Workflows API is listed
  const real = await call("POST", `/workflows/${WF}/runs?wait=true`, { mode: "fixture", inputs: { start: 1, limit: 99 } });
  expect(real.status, JSON.stringify(real.body)).toBe(201);
  await expect.poll(async () => ((await call("GET", `/workflows/runs/list?workflow=${WF}`)).body.runs as unknown[]).length).toBe(1);
  expect(errs).toEqual([]);
});

// ---- Studio: a project workflow Sum (left = a + b) run by the deterministic core handlers

const sumGraph = (handler = "core.add@1") => ({
  schemaVersion: 4, registry: "studio@1", entry: "Sum", returns: ["completed"],
  data: { a: { type: "Integer", input: "a" }, b: { type: "Integer", input: "b" }, value: { type: "Integer" }, r_left: { type: "Integer" } },
  nodes: {
    Sum: { kind: "task", handler, in: { left: "a", right: "b" }, out: { value: "value" }, next: { done: { node: "Done" } } },
    Done: { kind: "end", handler: "core.project@1", in: { left: "value" }, out: { left: "r_left" } },
  },
});
/** The Sum workflow's result: the end node's `left` output port. */
const sumIs = (expected: number) => ({ id: "left", kind: "output", path: "left", op: "equals", expected });

// e2e shard split
test("Studio project workflow: Validate in the Designer, cases on isolated Studio runs, and Apply freezes a new revision", async ({ page }) => {
  test.setTimeout(240_000);
  const { call, errs } = await login(page);
  const store = `vi-${uid()}`;
  const { project } = await blankProject(page, store);
  const api = `/studio/stores/${store}`;
  const d = await call("POST", `${api}/drafts`, { project, kind: "workflow", name: "Sum", body: sumGraph(), requestId: `d-${store}` });
  expect(d.status, JSON.stringify(d.body)).toBe(201);
  const cur = (await call("GET", `${api}/drafts/${d.body.draft}`)).body;
  const f = await call("POST", `${api}/drafts/${d.body.draft}/freeze`, { generation: cur.generation, requestId: `f-${store}` });
  expect(f.status, JSON.stringify(f.body)).toBe(201);
  const item = async () => (await catalog(call, store, project)).find((x) => x.name === "Sum")!;
  const defId = (await item()).definition;
  const runsBefore = JSON.stringify((await call("GET", `${api}/projects/${project}/runs`)).body);

  const wf = await openSum(page, store);
  await expect(wf).toHaveAttribute("data-saved", "1");
  await wf.getByTestId("as-tab-validate").click();
  const p = panel(wf, "as-validate");
  await opened(p);
  await expect(p.root).toHaveAttribute("data-kind", "studio-workflow");
  await expect(p.id("version")).toContainText("revision 1");

  const target = await openTarget(call, { kind: "studio-workflow", store, project, defId });
  await expect(p.root).toHaveAttribute("data-target-id", target.id);
  expect(target.execution).toMatchObject({ available: true, kind: "studio-run" });
  expect(target.title).toBe("Sum");

  // a case written in the Designer: its inputs are the run's input ports
  await p.tab("cases");
  await p.id("case-new").click();
  await p.id("case-title").fill("Two and three give three");
  await p.id("case-inputs").fill(JSON.stringify({ a: 2, b: 3 }));
  await p.id("criterion-kind").selectOption("output");
  await p.id("criterion-path").fill("left");
  await p.id("criterion-expected").fill("3");
  await p.id("case-save").click();
  await expect(p.id("case-editor")).toBeHidden();
  await expect.poll(async () => (await casesOf(call, target.id)).length).toBe(1);
  const small = (await casesOf(call, target.id))[0];
  expect(small).toMatchObject({ title: "Two and three give three", input: { inputs: { a: 2, b: 3 } } });
  const same = await addCase(call, target.id, { title: "Zeros give zero", input: { inputs: { a: 0, b: 0 } }, criteria: [sumIs(0), { id: "ok", kind: "no-errors" }] });
  const held = await addCase(call, target.id, { title: "Seven and one give seven", input: { inputs: { a: 7, b: 1 } }, criteria: [sumIs(7)], holdout: true });

  // the baseline: real Studio runs of the frozen revision on a copy of the store (no fixture badge)
  await p.tab("evaluate");
  await p.id("evaluate-holdouts").check();
  await p.id("evaluate").click();
  const ev = await sessionReaches(call, await newSession(call, target.id, null), FINISHED, 120_000);
  expect(ev, JSON.stringify(ev)).toMatchObject({ status: "completed", holdoutIds: [held.id] });
  const res = Object.fromEntries((ev.baseline.results as any[]).map((r) => [r.caseId, r]));
  expect(res[small.id], JSON.stringify(res[small.id])).toMatchObject({ verdict: "fail", synthetic: false, output: { left: 5 }, execution: { kind: "studio-run", status: "completed" } });
  expect(res[same.id].verdict).toBe("pass");
  expect(res[held.id]).toMatchObject({ verdict: "fail", holdout: true });
  await expect(p.result("evaluate", small.id)).toHaveAttribute("data-verdict", "fail");
  await expect(p.result("evaluate", small.id).getByTestId("vi-fixture")).toHaveCount(0);
  await expect(p.result("evaluate", held.id).getByTestId("vi-holdout")).toBeVisible();
  // isolated: no run was added to the project
  expect(JSON.stringify((await call("GET", `${api}/projects/${project}/runs`)).body)).toBe(runsBefore);

  // autopilot: the larger of a and b passes every case and the holdout
  const revsBefore = (await item()).revisions.length;
  await queue(page, [proposal(sumGraph("core.max@1"), "Take the larger of the two inputs.")]);
  await p.tab("improve");
  await p.id("mode-autopilot").click();
  await p.id("iterations").fill("2");
  await p.id("improve-start").click();
  const s = await sessionReaches(call, await newSession(call, target.id, ev.id), FINISHED, 150_000);
  expect(s, JSON.stringify(s)).toMatchObject({ status: "completed", outcome: { verdict: "improved" }, holdoutIds: [held.id] });
  const cand = (await call("GET", `/improve/candidates/${s.bestCandidateId}`)).body;
  expect(cand).toMatchObject({ state: "recommended", regressions: [] });
  expect(cand.final.holdout).toMatchObject({ pass: 1, total: 1 });
  // the Studio catalog is untouched until Apply
  expect((await item()).revisions).toHaveLength(revsBefore);

  await expect(p.id("candidate")).toHaveAttribute("data-state", "recommended", { timeout: 15_000 });
  await p.id("apply").click();
  await confirm(page, APPLY, /made from revision 1/);
  await expect(p.id("msg")).toContainText("Applied: Sum is now at revision 2", { timeout: 15_000 });
  await expect(p.id("candidate")).toHaveAttribute("data-state", "none");
  await expect(p.candidateRow(cand.id)).toHaveAttribute("data-state", "applied");
  const revs = (await item()).revisions;
  expect(revs).toHaveLength(revsBefore + 1);
  const body = (await call("GET", `${api}/revisions/${revs[revs.length - 1].revision}`)).body;
  expect(JSON.stringify(body)).toContain("core.max@1");
  expect(body.note).toContain("Validate & Improve");
  // the Designer follows: the saved revision is the applied one
  await expect(wf).toHaveAttribute("data-saved", "2", { timeout: 15_000 });
  expect(errs).toEqual([]);
});

// e2e shard split
test("Task force: Validate is offered for a saved force and says its cases are checked on the manager's plan only", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `vi-tf-${uid()}`;
  const { view, project } = await blankProject(page, store, "Forces");
  const base = `/studio/stores/${store}/projects/${project}/task-forces`;
  expect((await call("POST", `${base}/starter`, { generation: 0, requestId: `starter-${store}` })).status).toBe(200);
  const force = (await call("GET", base)).body.forces[0];
  await view.getByTestId("as-tab-forces").click();
  await view.getByTestId("as-force-tab-validate").click();
  const host = view.getByTestId("as-force-validate");
  await expect(host).toHaveAttribute("data-force", force.id);
  const p = panel(host, "as-force-vi");
  await opened(p);
  await expect(p.root).toHaveAttribute("data-kind", "task-force");

  const target = await openTarget(call, { kind: "task-force", store, project, forceId: force.id });
  await expect(p.root).toHaveAttribute("data-target-id", target.id);
  expect(target).toMatchObject({ exists: true, title: force.name, execution: { kind: "force-plan" } });
  expect(target.execution.notes.join(" ")).toMatch(/never launched/);
  await expect(p.id("execution")).toContainText(/never launched/);

  // a case is an objective (written in the panel), checked by a criterion
  await p.tab("cases");
  await p.id("case-new").click();
  await expect(p.id("case-editor")).toContainText("Workers are never launched");
  await p.id("case-title").fill("Plans a release check");
  await expect(p.id("case-problem")).toContainText("objective");
  await p.id("case-objective").fill("Verify the release settings.");
  await p.id("criterion-kind").selectOption("judge");
  await p.id("criterion-text").fill("The plan assigns a QA step.");
  await p.id("case-save").click();
  await expect(p.id("case-editor")).toBeHidden();
  await expect.poll(async () => (await casesOf(call, target.id)).length).toBe(1);
  const c = (await casesOf(call, target.id))[0];
  expect(c).toMatchObject({ input: { objective: "Verify the release settings." }, criteria: [expect.objectContaining({ kind: "judge", text: "The plan assigns a QA step." })] });
  await expect(p.caseRow(c.id)).toContainText("Plans a release check");
  // an objective is required for a task force case
  const bad = await call("POST", `/improve/targets/${target.id}/cases`, { title: "No objective", input: {}, criteria: [completed] });
  expect(bad.status).toBe(400);
  expect(errs).toEqual([]);
});

/* Validate & Improve agent preferences (ValidatePanel's header, backend improve_agent.choice): the shared agent
   picker (feature "studio", one agent CLI) shows what the next agent action runs with before it is sent — the Agent
   Studio preferences, a target's existing saved CLI over them, then a one-off choice for the next action only. The
   choice is sent with that action alone and frozen on what it made: the message, the session (through every
   continued round) and the judged results keep the agent they ran with. An existing saved CLI is reset to the
   preferences in one step, and the schedule says it uses the settings current when it runs.

   Each test makes its own shared workflow and target and only changes that target (never a preference layer, which
   other specs read); the fake opencode answers are queued per test and checked against the instructions chosen. */
import { expect, test, type Page } from "@playwright/test";
import { login, openStudio, type Call } from "./agentstudio_helpers";

test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });
test.afterEach(async ({ request }) => { await request.post("/e2e/agent-replies", { data: [], maxRetries: 2 }); });

type Reply = string | { text?: string; sleep?: number; fail?: string; expectPrompt?: string[]; rejectPrompt?: string[] };
const queue = async (page: Page, replies: Reply[]) => {
  const r = await page.request.post("/e2e/agent-replies", { data: replies });
  expect(r.ok()).toBe(true);
};
const uid = () => Date.now().toString(36) + Math.floor(Math.random() * 1296).toString(36);
const fenced = (prose: string, obj: unknown) => `${prose}\n\n\`\`\`json\n${JSON.stringify(obj, null, 2)}\n\`\`\``;

const countFlow = (id: string, handler = "test.add_one", max = 1) => ({
  schemaVersion: 2, id, registry: "test@1", entry: "loop",
  nodes: {
    loop: { kind: "loop", entry: "step", maxIterations: max, carry: ["count"],
      nodes: { step: { kind: "task", handler, next: { done: { exit: "complete" } } } },
      next: { complete: "end", budget_exhausted: "end" } },
    end: { kind: "end", handler: "test.result" },
  },
});
const countInput = (start: number) => ({ mode: "native", inputs: { start, limit: 99 } });
const proposal = (definition: unknown, summary: string) =>
  fenced("My proposal:", { reply: `One step. ${summary}`, gaps: [], summary, rationale: `Because: ${summary}`, definition });
const FINISHED = ["completed", "stopped", "failed", "stale"];

async function setup(page: Page, tag: string) {
  const WF = `vi-prefs-${tag}-${uid()}`;
  const { call, errs } = await login(page);
  const put = await call("PUT", `/workflows/${WF}`, { definition: countFlow(WF), layout: {} });
  expect(put.status, JSON.stringify(put.body)).toBe(200);
  const opened = await call("POST", "/improve/targets", { ref: { kind: "workflow", wfId: WF } });
  expect(opened.status, JSON.stringify(opened.body)).toBe(200);
  return { WF, call, errs, target: opened.body };
}
async function addCase(call: Call, target: string, draft: Record<string, unknown>) {
  const r = await call("POST", `/improve/targets/${target}/cases`, { enabled: true, notes: "", holdout: false, ...draft });
  expect(r.status, JSON.stringify(r.body)).toBe(201);
  return r.body;
}
async function sessionReaches(call: Call, id: string, statuses: string[], timeout = 90_000): Promise<any> {
  let s: any = null;
  await expect.poll(async () => { s = (await call("GET", `/improve/sessions/${id}`)).body; return s?.status; },
    { timeout, message: `session ${id}` }).toMatch(new RegExp(`^(${statuses.join("|")})$`));
  return s;
}
async function newSession(call: Call, target: string): Promise<string> {
  let id = "";
  await expect.poll(async () => {
    id = ((await call("GET", `/improve/targets/${target}/sessions`)).body.sessions ?? [])[0]?.id ?? "";
    return id;
  }, { timeout: 15_000 }).not.toBe("");
  return id;
}
const messagesOf = async (call: Call, target: string) => (await call("GET", `/improve/targets/${target}/messages`)).body.messages as any[];

async function openPanel(page: Page, WF: string) {
  await openStudio(page, "workflows");
  await page.locator(`[data-testid="wf-item"][data-wf="${WF}"]`).click();
  const view = page.getByTestId("wf-view");
  await expect(view.getByTestId("wf-title")).toHaveText(WF);
  await view.getByTestId("wf-tab-validate").click();
  const root = view.getByTestId("wf-validate");
  await expect(root).toHaveAttribute("data-state", "open", { timeout: 15_000 });
  const id = (s: string) => root.getByTestId(`wf-validate-${s}`);
  return { root, id, effective: id("agent-effective"), picker: root.getByTestId("agent-picker") };
}
type Panel = Awaited<ReturnType<typeof openPanel>>;

/** A one-off choice in the shared picker: opencode with `model` and `instructions` (closed again). */
async function chooseOnce(p: Panel, model: string, instructions?: string) {
  await p.picker.getByTestId("agent-picker-button").click();
  const pop = p.picker.getByTestId("agent-picker-popover");
  await expect(pop).toBeVisible();
  await pop.getByTestId("agent-picker-edit-provider").selectOption("opencode");
  await pop.getByTestId("agent-picker-edit-model").selectOption(model);
  if (instructions !== undefined) await pop.getByTestId("agent-picker-edit-instructions").fill(instructions);
  await p.root.page().keyboard.press("Escape");
  await expect(pop).toHaveCount(0);
  await expect(p.effective).toHaveAttribute("data-source", "action");
  await expect(p.effective).toHaveAttribute("data-provider", "opencode");
  await expect(p.effective).toHaveAttribute("data-model", model);
}

test("A one-off agent choice is shown before sending, answers one message only and stays on that message", async ({ page }) => {
  test.setTimeout(120_000);
  const { WF, call, errs, target } = await setup(page, "once");
  const p = await openPanel(page, WF);
  expect(target.agent.custom).toBe(false);
  await expect(p.picker).toHaveAttribute("data-feature", "studio");
  await expect(p.picker).toHaveAttribute("data-single", "1");
  await expect(p.id("agent")).toHaveAttribute("data-custom", "false");
  await expect(p.id("agent-reset")).toHaveCount(0);
  await expect(p.effective).toHaveAttribute("data-source", "preferences");
  await expect(p.effective).toHaveAttribute("data-provider", /.+/);
  const before = { provider: await p.effective.getAttribute("data-provider"), model: await p.effective.getAttribute("data-model") };

  const note = `Answer as validator ${uid()}.`;
  await chooseOnce(p, "other/gamma", note);
  await expect(p.effective).toHaveAttribute("data-instructions", "true");
  await expect(p.effective.getByTestId("agent-receipt-instructions")).toBeVisible();

  // the first message carries the choice (its instructions reach the prompt); the second follows the settings again
  await queue(page, [{ text: "First answer.", expectPrompt: [note] }, { text: "Second answer.", rejectPrompt: [note] }]);
  await p.id("text").fill("Why did the count stop at two?");
  await p.id("send").click();
  const replies = p.root.locator('[data-testid="wf-validate-message"][data-role="agent"]');
  await expect(replies.first()).toHaveAttribute("data-status", "done", { timeout: 30_000 });
  await expect(p.effective).toHaveAttribute("data-source", "preferences");
  await expect(p.effective).toHaveAttribute("data-model", before.model ?? "");
  await expect(p.picker.getByTestId("agent-picker-button")).not.toHaveClass(/overridden/);
  await expect(replies.first().getByTestId("wf-validate-message-agent").getByTestId("agent-receipt-model")).toHaveText("gamma");

  await p.id("text").fill("And the next one?");
  await p.id("send").click();
  await expect(replies).toHaveCount(2);
  await expect(replies.nth(1)).toHaveAttribute("data-status", "done", { timeout: 30_000 });
  const said = (await messagesOf(call, target.id)).filter((m) => m.role === "agent");
  expect(said.map((m) => m.status)).toEqual(["done", "done"]);
  expect(said[0].agent).toMatchObject({ provider: "opencode", model: "other/gamma", instructions: note });
  expect(said[1].agent).toMatchObject({ provider: before.provider, model: before.model ?? "" });
  expect(said[1].agent.instructions ?? "").not.toBe(note);
  // the message keeps the agent it ran with
  await page.reload();
  const again = await openPanel(page, WF);
  await expect(again.root.locator('[data-testid="wf-validate-message"][data-role="agent"]').first()
    .getByTestId("wf-validate-message-agent").getByTestId("agent-receipt-model")).toHaveText("gamma");
  expect(errs).toEqual([]);
});

test("An existing saved CLI is shown over the preferences, kept by a one-off choice and reset in one step", async ({ page }) => {
  const { WF, call, errs, target } = await setup(page, "saved");
  const saved = await call("PUT", `/improve/targets/${target.id}/agent`, { provider: "opencode", model: "fake/beta", variant: "" });
  expect(saved.status, JSON.stringify(saved.body)).toBe(200);
  expect(saved.body.agent).toMatchObject({ custom: true, settings: { provider: "opencode", model: "fake/beta" } });
  const p = await openPanel(page, WF);
  await expect(p.id("agent")).toHaveAttribute("data-custom", "true");
  await expect(p.id("cli-model")).toHaveValue("fake/beta");
  await expect(p.effective).toHaveAttribute("data-source", "target");
  await expect(p.effective).toHaveAttribute("data-model", "fake/beta");

  // a one-off choice is over it, and leaving it again shows the saved one
  await chooseOnce(p, "other/gamma");
  await p.picker.getByTestId("agent-picker-button").click();
  await p.picker.getByTestId("agent-picker-reset").click();
  await page.keyboard.press("Escape");
  await expect(p.effective).toHaveAttribute("data-source", "target");
  await expect(p.effective).toHaveAttribute("data-model", "fake/beta");
  expect((await call("GET", `/improve/targets/${target.id}`)).body.agent.custom).toBe(true);

  // reset: the preferences apply again (one request), the saved controls go
  const resets: unknown[] = [];
  page.on("request", (r) => { if (r.method() === "PUT" && r.url().endsWith(`/improve/targets/${target.id}/agent`)) resets.push(r.postDataJSON()); });
  await p.id("agent-reset").click();
  await expect(p.id("agent")).toHaveAttribute("data-custom", "false");
  await expect(p.id("cli-model")).toHaveCount(0);
  await expect(p.id("agent-reset")).toHaveCount(0);
  await expect(p.effective).toHaveAttribute("data-source", "preferences");
  const now = (await call("GET", `/improve/targets/${target.id}`)).body.agent;
  expect(now.custom).toBe(false);
  expect(resets).toHaveLength(1);
  expect(Object.keys(resets[0] as object).filter((k) => k !== "requestId")).toEqual([]);
  expect(errs).toEqual([]);
});

test("Sessions freeze the agent they started with through every continued round; judged results keep their judge", async ({ page }) => {
  test.setTimeout(240_000);
  const { WF, call, errs, target } = await setup(page, "frozen");
  const judged = await addCase(call, target.id, { title: "One grows", input: countInput(1),
    criteria: [{ id: "status", kind: "status", expected: "completed" }, { id: "grew", kind: "judge", text: "The count is larger than the start." }] });
  const p = await openPanel(page, WF);

  // Evaluate with a one-off judge: the judge turn gets its instructions; the result and the session keep it
  const judgeNote = `Judge strictly ${uid()}.`;
  await chooseOnce(p, "fake/beta", judgeNote);
  await queue(page, [{ text: fenced("Verdicts:", { verdicts: [{ id: "grew", verdict: "pass", detail: "2 > 1" }] }), expectPrompt: [judgeNote] }]);
  await p.id("tab-evaluate").click();
  await p.id("evaluate").click();
  const evalId = await newSession(call, target.id);
  const ev = await sessionReaches(call, evalId, FINISHED);
  expect(ev.status, JSON.stringify(ev)).toBe("completed");
  expect(ev.agent).toMatchObject({ provider: "opencode", model: "fake/beta", instructions: judgeNote });
  const res = (ev.baseline.results as any[]).find((r) => r.caseId === judged.id);
  expect(res.criteria.find((c: any) => c.id === "grew")).toMatchObject({ basis: "agent", verdict: "pass" });
  expect(res.agent).toMatchObject({ provider: "opencode", model: "fake/beta", instructions: judgeNote });
  await expect(p.effective).toHaveAttribute("data-source", "preferences");
  const evaluate = p.id("pane-evaluate");
  await expect(evaluate.getByTestId("wf-validate-session")).toHaveAttribute("data-session", evalId);
  await expect(evaluate.getByTestId("wf-validate-session-agent").getByTestId("agent-receipt-model")).toHaveText("beta");
  const row = evaluate.locator(`[data-testid="vi-result"][data-case="${judged.id}"]`).first();
  await row.locator(":scope > summary").click();
  await expect(row.getByTestId("vi-result-judge").getByTestId("agent-receipt-model")).toHaveText("beta");

  // the judged case is replaced by a plain one, so the session's turns are its rounds only
  expect((await call("DELETE", `/improve/cases/${judged.id}`)).status).toBe(200);
  await addCase(call, target.id, { title: "One becomes three", input: countInput(1), criteria: [{ id: "count", kind: "output", path: "count", op: "equals", expected: 3 }] });

  // an Assisted session started with a one-off choice (neither round fixes the case, so it waits after round 1):
  // round 1 and the continued round 2 both use it, even with
  // another one-off choice made meanwhile (a continue sends none: that choice stays for the next action)
  const roundNote = `Fix carefully ${uid()}.`;
  await chooseOnce(p, "other/gamma", roundNote);
  await queue(page, [{ text: proposal(countFlow(WF, "test.add_one", 2), "Allow a second iteration."), expectPrompt: [roundNote] }]);
  await p.id("tab-improve").click();
  await p.id("mode-assisted").click();
  await p.id("iterations").fill("2");
  await p.id("improve-start").click();
  let sid = "";
  await expect.poll(async () => {
    sid = ((await call("GET", `/improve/targets/${target.id}/sessions`)).body.sessions as any[]).find((x) => x.mode === "assisted")?.id ?? "";
    return sid;
  }, { timeout: 15_000 }).not.toBe("");
  let s = await sessionReaches(call, sid, ["awaiting_user", ...FINISHED]);
  expect(s.status, JSON.stringify(s)).toBe("awaiting_user");
  expect(s.agent).toMatchObject({ provider: "opencode", model: "other/gamma", instructions: roundNote });
  await expect(p.effective).toHaveAttribute("data-source", "preferences");
  const improve = p.id("pane-improve");
  await expect(improve.getByTestId("wf-validate-session")).toHaveAttribute("data-status", "awaiting_user", { timeout: 15_000 });
  await expect(improve.getByTestId("wf-validate-session-agent").getByTestId("agent-receipt-model")).toHaveText("gamma");

  await chooseOnce(p, "fake/beta");
  const continues: any[] = [];
  page.on("request", (r) => { if (r.method() === "POST" && r.url().endsWith(`/improve/sessions/${sid}/continue`)) continues.push(r.postDataJSON()); });
  await queue(page, [{ text: proposal(countFlow(WF, "test.add_one", 3), "Allow a third iteration."), expectPrompt: [roundNote] }]);
  await improve.getByTestId("wf-validate-session-continue").click();
  s = await sessionReaches(call, sid, FINISHED);
  expect(s.status, JSON.stringify(s)).toBe("completed");
  expect(s.iterations).toHaveLength(2);
  expect(s.agent).toMatchObject({ provider: "opencode", model: "other/gamma", instructions: roundNote });
  expect(continues).toHaveLength(1);
  expect(continues[0].agent).toBeUndefined();
  const rounds = (await messagesOf(call, target.id)).filter((m) => m.sessionId === sid && m.role === "agent");
  expect(rounds).toHaveLength(2);
  for (const m of rounds) expect(m.agent).toMatchObject({ provider: "opencode", model: "other/gamma", instructions: roundNote });
  // the choice made meanwhile is still the next action's
  await expect(p.effective).toHaveAttribute("data-source", "action");
  await expect(p.effective).toHaveAttribute("data-model", "fake/beta");

  // a schedule uses the settings current when it runs: shown with them, never with the one-off choice
  await p.picker.getByTestId("agent-picker-button").click();
  await p.picker.getByTestId("agent-picker-reset").click();
  await page.keyboard.press("Escape");
  await expect(p.effective).toHaveAttribute("data-source", "preferences");
  const sched = await call("PUT", `/improve/targets/${target.id}/schedule`, { enabled: true, everyHours: 24, mode: "evaluate" });
  expect(sched.status).toBe(200);
  await p.id("tab-history").click();
  await expect(p.id("schedule")).toHaveAttribute("data-enabled", "true", { timeout: 15_000 });
  await expect(p.id("schedule-agent")).toContainText("current at the time");
  await expect(p.id("schedule-agent")).toHaveAttribute("data-provider", (await p.effective.getAttribute("data-provider")) ?? "");
  expect((await call("DELETE", `/improve/targets/${target.id}/schedule`)).status).toBe(200);
  expect(errs).toEqual([]);
});

test("A saved CLI that differs from the preferences is what the picker inherits; an unlisted model stays editable; the configured default clears it", async ({ page }) => {
  test.setTimeout(120_000);
  const { WF, call, errs, target } = await setup(page, "base");
  const MODEL = `vendor/unlisted-${uid()}`;
  const saved = await call("PUT", `/improve/targets/${target.id}/agent`, { provider: "opencode", model: MODEL, variant: "" });
  expect(saved.status, JSON.stringify(saved.body)).toBe(200);
  expect(saved.body.agent).toMatchObject({ custom: true, settings: { provider: "opencode", model: MODEL } });
  // (differs from what the preferences alone give: no preference names this model)
  expect(target.agent.settings.model).not.toBe(MODEL);
  const configured: string = saved.body.agent.configuredProvider ?? "";
  const p = await openPanel(page, WF);
  await expect(p.effective).toHaveAttribute("data-source", "target");
  await expect(p.effective).toHaveAttribute("data-model", MODEL);

  // the saved model ID the list does not offer: Other… with the ID, also once the list has loaded
  await expect(p.id("cli-model")).toBeEnabled({ timeout: 15_000 });
  await expect(p.id("cli-model")).toHaveValue("__custom__");
  await expect(p.id("cli-model-id")).toHaveValue(MODEL);

  // the picker's button, its summary and its inherited fields name the target's agent, not the preferences alone
  await expect(p.picker.getByTestId("agent-picker-button")).toContainText(MODEL.split("/").pop()!);
  await p.picker.getByTestId("agent-picker-button").click();
  const pop = p.picker.getByTestId("agent-picker-popover");
  await expect(pop.getByTestId("agent-picker-effective-model")).toHaveAttribute("data-value", MODEL);
  await expect(pop.getByTestId("agent-picker-effective-model")).toHaveAttribute("data-source", "target");
  await expect(pop.getByTestId("agent-picker-effective-provider")).toHaveAttribute("data-value", "opencode");

  // the configured default for this action: its provider, without the inherited model and level
  await pop.getByTestId("agent-picker-edit-provider").selectOption("");
  await expect(pop.getByTestId("agent-picker-effective-model")).toHaveAttribute("data-value", "");
  await page.keyboard.press("Escape");
  await expect(p.effective).toHaveAttribute("data-source", "action");
  await expect(p.effective).toHaveAttribute("data-provider", configured);
  await expect(p.effective).toHaveAttribute("data-model", "");
  await expect(p.effective).toHaveAttribute("data-variant", "");
  if (configured) {
    await queue(page, ["With the configured default."]);
    await p.id("text").fill("Which agent answers?");
    await p.id("send").click();
    const reply = p.root.locator('[data-testid="wf-validate-message"][data-role="agent"]').first();
    await expect(reply).toHaveAttribute("data-status", "done", { timeout: 30_000 });
    const said = (await messagesOf(call, target.id)).find((m) => m.role === "agent");
    expect(said.agent.provider).toBe(configured);
    expect(said.agent.model ?? "").not.toBe(MODEL);
    await expect(p.effective).toHaveAttribute("data-source", "target");
  } else {
    await expect(p.id("agent-problem")).toBeVisible();
  }

  // the saved ID is edited in place and saved (another unlisted one)
  const NEXT = `${MODEL}-2`;
  await p.id("cli-model-id").fill(NEXT);
  await expect.poll(async () => (await call("GET", `/improve/targets/${target.id}`)).body.agent.settings.model, { timeout: 10_000 }).toBe(NEXT);
  await expect(p.id("cli-model-id")).toHaveValue(NEXT);
  await expect(p.effective).toHaveAttribute("data-model", NEXT);
  expect(errs).toEqual([]);
});

test("Retry shows and uses the failed reply's agent, or a one-off choice over the settings; the retried reply is read until it is done", async ({ page }) => {
  test.setTimeout(150_000);
  const { WF, call, errs, target } = await setup(page, "retry");
  const p = await openPanel(page, WF);
  const replies = p.root.locator('[data-testid="wf-validate-message"][data-role="agent"]');
  const own: string[] = [];
  page.on("request", (r) => { if (r.method() === "GET" && r.url().includes(`/improve/targets/${target.id}/messages?`) && r.url().includes("after=")) own.push(r.url()); });

  // sent with a one-off choice, failed: Retry names (and uses) that frozen agent, not the settings now
  const sentNote = `Sent with ${uid()}.`;
  await chooseOnce(p, "other/gamma", sentNote);
  await queue(page, [{ fail: "model overloaded" }]);
  await p.id("text").fill("Why one?");
  await p.id("send").click();
  await expect(replies.first()).toHaveAttribute("data-status", "failed", { timeout: 30_000 });
  await expect(p.effective).toHaveAttribute("data-source", "preferences");
  const first = replies.first();
  const firstAgent = first.getByTestId("wf-validate-retry-agent");
  await expect(firstAgent).toHaveAttribute("data-source", "message");
  await expect(firstAgent).toHaveAttribute("data-model", "other/gamma");
  const seq = (await messagesOf(call, target.id)).find((m) => m.role === "agent").seq;
  await queue(page, [{ text: "Answered on retry.", sleep: 2, expectPrompt: [sentNote] }]);
  await first.getByTestId("wf-validate-retry").click();
  await expect(first).toHaveAttribute("data-status", "done", { timeout: 30_000 });
  // the retried reply was read on its own (it may be older than the latest page)
  expect(own.some((u) => new URL(u).searchParams.get("after") === String(seq - 1) && new URL(u).searchParams.get("limit") === "1"), own.join("\n")).toBe(true);
  let said = (await messagesOf(call, target.id)).filter((m) => m.role === "agent");
  expect(said[0]).toMatchObject({ status: "done", agent: { provider: "opencode", model: "other/gamma", instructions: sentNote } });

  // sent with the settings, failed: a one-off choice made since is what Retry shows and uses
  await queue(page, [{ fail: "model overloaded" }]);
  await p.id("text").fill("And two?");
  await p.id("send").click();
  await expect(replies).toHaveCount(2);
  const second = replies.nth(1);
  await expect(second).toHaveAttribute("data-status", "failed", { timeout: 30_000 });
  await expect(second.getByTestId("wf-validate-retry-agent")).toHaveAttribute("data-source", "message");
  const retryNote = `Retried with ${uid()}.`;
  await chooseOnce(p, "fake/beta", retryNote);
  await expect(second.getByTestId("wf-validate-retry-agent")).toHaveAttribute("data-source", "action");
  await expect(second.getByTestId("wf-validate-retry-agent")).toHaveAttribute("data-model", "fake/beta");
  await queue(page, [{ text: "Answered by beta.", expectPrompt: [retryNote] }]);
  await second.getByTestId("wf-validate-retry").click();
  await expect(second).toHaveAttribute("data-status", "done", { timeout: 30_000 });
  await expect(p.effective).toHaveAttribute("data-source", "preferences");
  said = (await messagesOf(call, target.id)).filter((m) => m.role === "agent");
  expect(said[1]).toMatchObject({ status: "done", agent: { provider: "opencode", model: "fake/beta", instructions: retryNote } });
  await expect(second.getByTestId("wf-validate-message-agent").getByTestId("agent-receipt-model")).toHaveText("beta");
  expect(errs).toEqual([]);
});

test("A saved CLI this host no longer enables falls back to the preferences; the schedule shows its own workspace's settings", async ({ page }) => {
  const { WF, call, errs, target } = await setup(page, "off");
  const inherited = target.agent.settings;
  // (the server refuses to save a CLI it does not enable: an older saved one is what the target says it has)
  await page.route("**/api/v1/improve/targets**", async (route) => {
    const res = await route.fetch();
    const body = await res.json().catch(() => null);
    if (body?.id !== target.id || !body.agent) { await route.fulfill({ response: res }); return; }
    body.agent = { ...body.agent, custom: true, saved: { provider: "retired-cli", model: "retired/model", variant: "" } };
    await route.fulfill({ response: res, json: body });
  });
  const p = await openPanel(page, WF);
  await expect(p.id("cli-provider")).toHaveValue("retired-cli");
  await expect(p.id("cli-provider").locator('option[value="retired-cli"]')).toContainText("not enabled");
  await expect(p.id("agent-saved-off")).toContainText("retired-cli");
  await expect(p.effective).toHaveAttribute("data-source", "preferences");
  await expect(p.effective).toHaveAttribute("data-provider", inherited.provider);
  await expect(p.effective).toHaveAttribute("data-model", inherited.model);
  await expect(p.id("agent-reset")).toBeVisible();

  const sched = await call("PUT", `/improve/targets/${target.id}/schedule`, { enabled: true, everyHours: 24, mode: "evaluate" });
  expect(sched.status).toBe(200);
  const expected = sched.body.agent.scheduleSettings ?? sched.body.agent.settings;
  await p.id("tab-history").click();
  await expect(p.id("schedule")).toHaveAttribute("data-enabled", "true", { timeout: 15_000 });
  await expect(p.id("schedule-agent")).toHaveAttribute("data-provider", expected.provider);
  await expect(p.id("schedule-agent")).toHaveAttribute("data-model", expected.model);
  await expect(p.id("schedule-agent")).toHaveAttribute("data-source", sched.body.agent.scheduleSettings ? "schedule" : "target");
  await expect(p.id("schedule-agent")).not.toContainText("saved for this target");
  expect((await call("DELETE", `/improve/targets/${target.id}/schedule`)).status).toBe(200);
  expect(errs).toEqual([]);
});

/** Saving a choice as a default from the picker, answered with the preferences as they are (nothing is written: other
 *  specs read the shared layers). The PUT bodies are returned. */
async function fakePrefsSave(page: Page) {
  const puts: any[] = [];
  let lastGet = "";
  page.on("request", (r) => { if (r.method() === "GET" && /\/api\/v1\/agent-preferences\?/.test(r.url()) && r.url().includes("feature=studio")) lastGet = r.url(); });
  await page.route("**/api/v1/agent-preferences**", async (route) => {
    if (route.request().method() !== "PUT") { await route.fallback(); return; }
    puts.push(route.request().postDataJSON());
    expect(lastGet).not.toBe("");
    const headers = Object.fromEntries(Object.entries(route.request().headers()).filter(([k]) => !/^content-/i.test(k)));
    await route.fulfill({ response: await page.request.get(lastGet, { headers }) });
  });
  return puts;
}

test("A saved configured default (provider \"\") keeps its editor, is previewed with the configured CLI's defaults and is saved again explicitly", async ({ page }) => {
  const { WF, call, errs, target } = await setup(page, "dflt");
  const saved = await call("PUT", `/improve/targets/${target.id}/agent`, { provider: "", model: "", variant: "" });
  expect(saved.status, JSON.stringify(saved.body)).toBe(200);
  expect(saved.body.agent).toMatchObject({ custom: true, saved: { provider: "", model: "", variant: "" } });
  const configured: string = saved.body.agent.configuredProvider ?? "";
  const p = await openPanel(page, WF);
  await expect(p.id("cli-provider")).toHaveValue("");
  await expect(p.id("cli-provider").locator('option[value=""]')).toContainText("configured default");
  await expect(p.id("cli-model")).toHaveCount(0);
  await expect(p.effective).toHaveAttribute("data-source", "target");
  await expect(p.effective).toHaveAttribute("data-cli-source", "target");
  await expect(p.effective).toHaveAttribute("data-provider", configured);
  await expect(p.effective).toHaveAttribute("data-model", "");
  await expect(p.effective).toHaveAttribute("data-variant", "");

  // another CLI, then the configured default again: both saved (the empty provider is an explicit choice)
  const puts: any[] = [];
  page.on("request", (r) => { if (r.method() === "PUT" && r.url().endsWith(`/improve/targets/${target.id}/agent`)) puts.push(r.postDataJSON()); });
  await p.id("cli-provider").selectOption("opencode");
  await p.id("cli-model").selectOption("other/gamma");
  await expect.poll(async () => (await call("GET", `/improve/targets/${target.id}`)).body.agent.saved, { timeout: 10_000 })
    .toMatchObject({ provider: "opencode", model: "other/gamma" });
  await expect(p.effective).toHaveAttribute("data-model", "other/gamma");
  await p.id("cli-provider").selectOption("");
  // shown at once: the configured CLI with its default model and level
  await expect(p.effective).toHaveAttribute("data-provider", configured);
  await expect(p.effective).toHaveAttribute("data-model", "");
  await expect.poll(async () => (await call("GET", `/improve/targets/${target.id}`)).body.agent.saved, { timeout: 10_000 })
    .toEqual({ provider: "", model: "", variant: "" });
  expect(puts[puts.length - 1]).toMatchObject({ provider: "", model: "", variant: "" });
  await expect(p.id("cli-provider")).toHaveValue("");
  await expect(p.id("agent")).toHaveAttribute("data-custom", "true");
  await expect(p.effective).toHaveAttribute("data-source", "target");
  expect(errs).toEqual([]);
});

test("Instructions saved alone (even empty) are the target's while the CLI follows the preferences, in the header, picker and schedule", async ({ page }) => {
  const { WF, call, errs, target } = await setup(page, "ins");
  const saved = await call("PUT", `/improve/targets/${target.id}/agent`, { instructions: "" });
  expect(saved.status, JSON.stringify(saved.body)).toBe(200);
  expect(saved.body.agent).toMatchObject({ custom: true, saved: { instructions: "" } });
  expect(saved.body.agent.saved.provider).toBeUndefined();
  const puts = await fakePrefsSave(page);
  const p = await openPanel(page, WF);
  await expect(p.id("agent")).toHaveAttribute("data-custom", "true");
  await expect(p.id("cli-provider")).toHaveCount(0);
  await expect(p.id("agent-reset")).toBeVisible();
  await expect(p.effective).toHaveAttribute("data-source", "target");
  await expect(p.effective).toHaveAttribute("data-cli-source", "preferences");
  await expect(p.effective).toHaveAttribute("data-instructions-source", "target");
  await expect(p.effective).toHaveAttribute("data-instructions", "false");
  await expect(p.effective).toContainText("instructions saved for this target");
  await p.picker.getByTestId("agent-picker-button").click();
  const pop = p.picker.getByTestId("agent-picker-popover");
  await expect(pop.getByTestId("agent-picker-effective-instructions")).toHaveAttribute("data-source", "target");
  await expect(pop.getByTestId("agent-picker-effective-model")).toHaveAttribute("data-source", "preferences");

  // a model saved as the Agent Studio default: nothing of the target's wins over it, so the choice is done
  await pop.getByTestId("agent-picker-edit-provider").selectOption("opencode");
  await pop.getByTestId("agent-picker-edit-model").selectOption("other/gamma");
  await pop.getByTestId("agent-picker-save-feature").click();
  await expect(pop.getByTestId("agent-picker-note")).toHaveText(/^Saved as the default for [^.]+\.$/);
  expect(puts).toHaveLength(1);
  expect(puts[0]).toMatchObject({ feature: "studio", scope: "feature" });
  await expect(p.picker.getByTestId("agent-picker-button")).not.toHaveClass(/overridden/);
  await page.keyboard.press("Escape");
  await expect(p.effective).toHaveAttribute("data-source", "target");

  const sched = await call("PUT", `/improve/targets/${target.id}/schedule`, { enabled: true, everyHours: 24, mode: "evaluate" });
  expect(sched.status).toBe(200);
  await p.id("tab-history").click();
  await expect(p.id("schedule")).toHaveAttribute("data-enabled", "true", { timeout: 15_000 });
  await expect(p.id("schedule-agent")).toHaveAttribute("data-cli-source", "preferences");
  await expect(p.id("schedule-agent")).toHaveAttribute("data-instructions-source", "target");
  await expect(p.id("schedule-agent")).toContainText("instructions saved for this target");
  expect((await call("DELETE", `/improve/targets/${target.id}/schedule`)).status).toBe(200);
  expect(errs).toEqual([]);
});

test("A one-off choice saved as a default stays for the next action when the target's saved CLI still wins over it; the note goes once it is reset or used", async ({ page }) => {
  test.setTimeout(120_000);
  const { WF, call, errs, target } = await setup(page, "keep");
  expect((await call("PUT", `/improve/targets/${target.id}/agent`, { provider: "opencode", model: "fake/beta", variant: "" })).status).toBe(200);
  const puts = await fakePrefsSave(page);
  const p = await openPanel(page, WF);
  await expect(p.effective).toHaveAttribute("data-cli-source", "target");
  const pop = p.picker.getByTestId("agent-picker-popover");
  const keep = async () => {
    await chooseOnce(p, "other/gamma");
    await p.picker.getByTestId("agent-picker-button").click();
    await pop.getByTestId("agent-picker-save-feature").click();
    await expect(pop.getByTestId("agent-picker-note")).toContainText("This target's own");
    await expect(pop.getByTestId("agent-picker-note")).toContainText("kept for the next action");
    await expect(p.picker.getByTestId("agent-picker-button")).toHaveClass(/overridden/);
  };

  // kept, then reset: the note goes with the choice
  await keep();
  expect(puts).toHaveLength(1);
  expect(puts[0]).toMatchObject({ feature: "studio", scope: "feature", config: { model: "other/gamma" } });
  await pop.getByTestId("agent-picker-reset").click();
  await expect(pop.getByTestId("agent-picker-note")).toHaveCount(0);
  await expect(p.picker.getByTestId("agent-picker-button")).not.toHaveClass(/overridden/);
  await page.keyboard.press("Escape");
  await expect(p.effective).toHaveAttribute("data-source", "target");

  // kept again, then used: the next message runs with it, the one after with the target's saved CLI
  await keep();
  expect(puts).toHaveLength(2);
  await page.keyboard.press("Escape");
  await expect(p.effective).toHaveAttribute("data-source", "action");
  await expect(p.effective).toHaveAttribute("data-model", "other/gamma");
  expect((await call("GET", `/improve/targets/${target.id}`)).body.agent.saved).toMatchObject({ provider: "opencode", model: "fake/beta" });
  const replies = p.root.locator('[data-testid="wf-validate-message"][data-role="agent"]');
  await queue(page, ["With the kept choice.", "With the saved CLI."]);
  await p.id("text").fill("First?");
  await p.id("send").click();
  await expect(replies.first()).toHaveAttribute("data-status", "done", { timeout: 30_000 });
  await expect(p.effective).toHaveAttribute("data-source", "target");
  await expect(p.effective).toHaveAttribute("data-model", "fake/beta");
  await p.picker.getByTestId("agent-picker-button").click();
  await expect(pop).toBeVisible();
  await expect(pop.getByTestId("agent-picker-note")).toHaveCount(0);
  await page.keyboard.press("Escape");
  await p.id("text").fill("Second?");
  await p.id("send").click();
  await expect(replies).toHaveCount(2);
  await expect(replies.nth(1)).toHaveAttribute("data-status", "done", { timeout: 30_000 });
  const said = (await messagesOf(call, target.id)).filter((m) => m.role === "agent");
  expect(said.map((m) => m.agent?.model)).toEqual(["other/gamma", "fake/beta"]);
  expect(said.every((m) => m.agent?.provider === "opencode")).toBe(true);
  // Removing the target's own settings also removes the reason for the notice.
  await keep();
  await page.keyboard.press("Escape");
  await p.id("agent-reset").click();
  await expect(p.id("agent-reset")).toHaveCount(0);
  await p.picker.getByTestId("agent-picker-button").click();
  await expect(pop).toBeVisible();
  await expect(pop.getByTestId("agent-picker-note")).toHaveCount(0);
  expect(errs).toEqual([]);
});

test("A one-off choice that matches the target's saved CLI, saved as a default, is done like any other save", async ({ page }) => {
  const { WF, call, errs, target } = await setup(page, "same");
  expect((await call("PUT", `/improve/targets/${target.id}/agent`, { provider: "opencode", model: "fake/beta", variant: "" })).status).toBe(200);
  const puts = await fakePrefsSave(page);
  const p = await openPanel(page, WF);
  await expect(p.effective).toHaveAttribute("data-cli-source", "target");
  // the same agent and model as the target's, chosen explicitly
  await p.picker.getByTestId("agent-picker-button").click();
  const pop = p.picker.getByTestId("agent-picker-popover");
  await pop.getByTestId("agent-picker-edit-provider").selectOption("opencode");
  await pop.getByTestId("agent-picker-edit-model").selectOption("fake/beta");
  await expect(p.picker.getByTestId("agent-picker-button")).toHaveClass(/overridden/);
  await expect(p.effective).toHaveAttribute("data-source", "action");
  await expect(p.effective).toHaveAttribute("data-model", "fake/beta");
  await pop.getByTestId("agent-picker-save-feature").click();
  await expect(pop.getByTestId("agent-picker-note")).toHaveText(/^Saved as the default for [^.]+\.$/);
  expect(puts).toHaveLength(1);
  expect(puts[0]).toMatchObject({ feature: "studio", scope: "feature", config: { provider: "opencode", model: "fake/beta" } });
  await expect(p.picker.getByTestId("agent-picker-button")).not.toHaveClass(/overridden/);
  // (a regular save's note stays shown)
  await expect(pop.getByTestId("agent-picker-note")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(p.effective).toHaveAttribute("data-source", "target");
  await expect(p.effective).toHaveAttribute("data-model", "fake/beta");
  expect(errs).toEqual([]);
});

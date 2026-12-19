/** The Interaction Panel in the Designer's dock (Messages tab): the browser clauses of NL/RT-01, RT-03, RT-13 and
 * RT-14. Each test adds its own store with blank projects; the components (a text Agent, the deterministic intake
 * interpreter, the Prepare task child of the intake pack and the graphs around them) are written into the blank
 * project through the ordinary draft and freeze API, then every message, answer and navigation goes through the
 * panel. The service clauses of the same rows are tests/backend/test_studio_intake.py. */
import { expect, test, type Locator, type Page } from "@playwright/test";
import { type Call, components, login } from "./agentstudio_helpers";

test.use({ viewport: { width: 1680, height: 1100 } });
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

const S = (store: string) => `/studio/stores/${store}`;
let n = 0;
const key = (p: string) => `${p}-${Date.now()}-${++n}`;

async function ok(call: Call, method: string, url: string, body?: unknown) {
  const r = await call(method, url, body);
  expect(r.status, `${method} ${url}: ${JSON.stringify(r.body)}`).toBeLessThan(300);
  return r.body;
}

/** A store with blank projects (made through the API; the UI opens them below). */
async function stores(call: Call, store: string, names: string[]) {
  await ok(call, "POST", `${S(store)}/init`);
  await ok(call, "POST", `${S(store)}/packs`, { packs: ["intake"] });
  const out: string[] = [];
  for (const name of names) out.push((await ok(call, "POST", `${S(store)}/projects`, { name, requestId: key("p") })).project);
  return out;
}

/** Freeze a component drafted in a project: { revision, definition, number }. */
async function component(call: Call, store: string, project: string, kind: string, name: string, body: unknown) {
  const d = await ok(call, "POST", `${S(store)}/drafts`, { project, kind, name, body, layout: {}, requestId: key("d") });
  const v = await ok(call, "POST", `${S(store)}/drafts/${d.draft}/validate`, {});
  expect(v.diagnostics.filter((x: any) => x.severity !== "warning"), `${name}: ${JSON.stringify(v.diagnostics)}`).toEqual([]);
  return ok(call, "POST", `${S(store)}/drafts/${d.draft}/freeze`, { generation: d.generation, requestId: key("f") });
}

/** The next revision of a workflow: a draft from `rev` with `change` applied, frozen. */
async function edit(call: Call, store: string, project: string, rev: string, change: (g: any) => void) {
  const d = await ok(call, "POST", `${S(store)}/drafts`, { project, fromRevision: rev, requestId: key("d") });
  change(d.body);
  const u = await ok(call, "PUT", `${S(store)}/drafts/${d.draft}`, { generation: d.generation, body: d.body, layout: d.layout });
  return ok(call, "POST", `${S(store)}/drafts/${d.draft}/freeze`, { generation: u.generation, requestId: key("f") });
}

async function agent(call: Call, store: string, project: string, name: string, iface: unknown, skillText: string, provider = "provider.expr@1", settings: Record<string, unknown> = {}) {
  const root = (/^name:\s*(.+)$/m.exec(skillText) ?? /"name":"([^"]+)"/.exec(skillText))![1].trim();
  const sk = await component(call, store, project, "skill", `${name} skill`, { root, files: { "SKILL.md": { text: skillText } } });
  const mo = await component(call, store, project, "model", `${name} model`, { provider, settings });
  const ag = await component(call, store, project, "agent", name, { interface: iface, instructions: `You are ${name}.`, model: mo.revision, skill: sk.revision, tools: [], policy: null });
  return ag.revision as string;
}

// ------------------------------------------------------------------ the author's components (from blank)
const TEXT_IFACE = { inputs: { request: "UserMessage" }, outputs: { text: "Text" }, outcomes: { done: ["text"] } };
const TEXT_SKILL = `---
name: echo-text
description: Answers with the text it was sent.
parameters: [request]
outputs:
  text: 'concat("Received: ", request.text)'
---
# Echo
`;
const textGraph = (rev: string) => ({
  schemaVersion: 4, registry: "studio@1", entry: "Reply", returns: ["completed"],
  data: { request: { type: "UserMessage", input: "request" }, said: { type: "Text" }, text: { type: "Text" } },
  nodes: {
    Reply: { kind: "agent", handler: `agent.${rev}`, in: { request: "request" }, out: { text: "said" }, next: { done: { node: "Out" } } },
    Out: { kind: "end", handler: "core.text-end@1", in: { text: "said" }, out: { text: "text" } },
  },
});

const PLATFORM = { windows: "Windows", linux: "Linux" };
const INQUIRY = { support: "support", "compatible with": "support", ci: "ciVerification", "continuous integration": "ciVerification" };
const field = (id: string, label: string, extra: Record<string, unknown> = {}) =>
  ({ id, label, kind: "text", required: true, values: [], aliases: {}, pattern: null, unit: null, units: {}, corrections: [], ...extra });
const CONTRACT = {
  taskType: "wiki.review", revision: "wiki.task@1", maxReplies: 3, windowSeconds: 900, profileFields: [],
  fields: [field("kernel", "the kernel", { pattern: "[A-Z][A-Za-z0-9_-]*" }),
           field("platform", "the platform", { values: Object.values(PLATFORM), aliases: PLATFORM }),
           field("release", "the release", { pattern: "R[0-9]+" }),
           field("inquiries", "what to check", { kind: "set", values: ["support", "ciVerification"], aliases: INQUIRY })],
};
// the front matter is YAML; its JSON form is valid YAML
const INTERP_SKILL = `---
${JSON.stringify({
  name: "review-intake", description: "Proposes review task fields from the request and the answers.", taskType: "wiki.review",
  fields: { kernel: ["(?i:kernel)\\s+(?P<v>[A-Z][A-Za-z0-9_-]*)"], platform: ["\\b(?P<v>(?i:windows|linux))\\b"],
            release: ["\\b(?P<v>R[0-9]+)\\b"], inquiries: ["\\b(?P<v>(?i:support|compatible with|ci|continuous integration))\\b"] },
  values: { platform: PLATFORM, inquiries: INQUIRY },
})}
---
# Intake
Propose candidates with their exact spans; never decide.
`;
const INTERP_IFACE = { inputs: { history: "MessageHistory", contract: "IntakeContract" }, outputs: { proposal: "TaskProposal" }, outcomes: { done: ["proposal"] } };
const REQUEST = "Does kernel K support Windows, and did CI verify it?";

const task = (handler: string, ins: object, outs: object, next: object) => ({ kind: "task", handler, in: ins, out: outs, next: { done: next } });
function prepareGraph(interp: string) {
  const exits = ["ready", "clarification_limit", "profile_unavailable", "clarification_timeout", "budget_exhausted"];
  const pub: Record<string, string> = { ready: "r_seal", clarification_limit: "r_limit", profile_unavailable: "r_unav", clarification_timeout: "r_exp", budget_exhausted: "a_fallback" };
  const data: Record<string, string> = { round: "Iteration", S: "IntakeSlot", o_state: "IntakeState", o_hist: "MessageHistory", proposal: "TaskProposal", report: "ValidationReport", disp: "Disposition", key: "Text", case: "Text", answer: "Answer", a_next: "IntakeSlot", a_fallback: "IntakeResult", r_seal: "IntakeResult", r_limit: "IntakeResult", r_unav: "IntakeResult", r_exp: "IntakeResult" };
  return {
    schemaVersion: 4, registry: "studio@1", entry: "Intake", returns: ["completed", "partial"],
    data: { request: { type: "UserMessage", input: "request" }, contract: { type: "IntakeContract", literal: CONTRACT },
            profiles: { type: "TaskProfiles", literal: [] }, init: { type: "IntakeSlot", literal: { tag: "uninitialized", state: null } },
            result: { type: "IntakeResult" }, why: { type: "ExitReason" }, ready_o: { type: "Boolean" }, result_o: { type: "IntakeResult" } },
    nodes: {
      Intake: {
        kind: "loop", entry: "Open", maxIterations: CONTRACT.maxReplies + 1, iteration: "round",
        slots: { slot: { initial: "init", current: "S", feedback: { Open: "a_next" } } },
        data: Object.fromEntries(Object.entries(data).map(([k, t]) => [k, { type: t }])),
        nodes: {
          Open: task("intake.open@1", { request: "request", slot: "S", contract: "contract" }, { state: "o_state", history: "o_hist" }, { node: "Interpret" }),
          Interpret: { kind: "agent", handler: `agent.${interp}`, in: { history: "o_hist", contract: "contract" }, out: { proposal: "proposal" }, next: { done: { node: "Validate" } } },
          Validate: task("intake.validate@1", { state: "o_state", proposal: "proposal", contract: "contract", profiles: "profiles" }, { report: "report", disposition: "disp", key: "key" }, { node: "Choose" }),
          Choose: { kind: "branch", in: { selector: "disp" }, out: { selected: "case" }, next: { ready: { node: "Seal" }, ask: { node: "Ask" }, limit: { node: "Limit" }, unavailable: { node: "Unavailable" } } },
          Seal: task("intake.seal@1", { report: "report" }, { result: "r_seal" }, { exit: "ready" }),
          Limit: task("intake.limit@1", { report: "report" }, { result: "r_limit" }, { exit: "clarification_limit" }),
          Unavailable: task("intake.unavailable@1", { report: "report" }, { result: "r_unav" }, { exit: "profile_unavailable" }),
          Ask: { kind: "wait", handler: "intake.ask@1", in: { key: "key", report: "report" }, out: { answer: "answer" }, next: { answered: { node: "Append" }, timeout: { node: "Expire" } } },
          Expire: task("intake.expire@1", { report: "report" }, { result: "r_exp" }, { exit: "clarification_timeout" }),
          Append: task("intake.append@1", { state: "o_state", report: "report", answer: "answer" }, { next: "a_next", fallback: "a_fallback" }, { repeat: "Open" }),
        },
        publish: Object.fromEntries(exits.map((e) => [e, { result: pub[e] }])),
        out: { result: "result", reason: "why" }, next: Object.fromEntries(exits.map((e) => [e, "End"])),
      },
      End: { kind: "end", handler: "intake.end@1", in: { result: "result", reason: "why" }, out: { ready: "ready_o", result: "result_o" } },
    },
  };
}
/** The intake child in one arm of a Fork and an approval Wait in the other: one question, one separately scoped
 * approval, in the same run. */
const forkGraph = (prepare: { definition: string; number: number }) => ({
  schemaVersion: 4, registry: "studio@1", entry: "Fork", returns: ["completed"],
  data: { request: { type: "UserMessage", input: "request" }, subject: { type: "Text", literal: "Publish the summary" },
          opened: { type: "ArmList" }, arrived: { type: "ArmList" }, p_ready: { type: "Boolean" }, p_result: { type: "IntakeResult" },
          reviewer: { type: "Text" }, text: { type: "Text" } },
  nodes: {
    Fork: { kind: "fork", arms: [{ id: "intake", node: "Prepare" }, { id: "review", node: "Approve" }], out: { openedArms: "opened" }, join: "Join" },
    Prepare: { kind: "workflowAgent", workflow: { id: prepare.definition, revision: prepare.number }, in: { request: "request" },
               out: { ready: "p_ready", result: "p_result" }, next: { completed: { node: "Join" }, partial: { node: "Join" } } },
    Approve: { kind: "wait", handler: "core.approval@1", in: { subject: "subject" }, out: { reviewer: "reviewer" },
               next: { approved: { node: "Join" }, refused: { node: "Join" }, timeout: { node: "Join" } } },
    Join: { kind: "join", fork: "Fork", in: { ready: "p_ready" }, out: { completedArms: "arrived" }, next: { done: { node: "Out" } } },
    Out: { kind: "end", handler: "core.text-end@1", in: { text: "subject" }, out: { text: "text" } },
  },
});

// ------------------------------------------------------------------ the UI
async function openStudio(page: Page, store: string) {
  await page.getByTestId("activity-agentstudio").click();
  const panel = page.getByTestId("as-panel");
  await expect(panel).toBeVisible();
  await panel.getByTestId("as-store").selectOption(store);
  await expect(panel.getByTestId("as-picker-project")).toBeEnabled();
  return panel;
}
/** Open a project's workflow and its Interact dock. */
async function messages(page: Page, project: string, workflow: string): Promise<{ wf: Locator; ip: Locator }> {
  await page.getByTestId("as-picker-project").selectOption({ label: project });
  const view = page.getByTestId("as-view");
  await components(view);
  await view.locator(`[data-testid="as-item"][data-name="${workflow}"]`).click();
  const wf = view.getByTestId("as-workflow");
  await expect(wf.getByTestId("as-title")).toHaveText(workflow);
  await wf.getByRole("tab", { name: "Interact" }).click();
  const ip = wf.getByTestId("as-interaction");
  await expect(ip).toBeVisible();
  return { wf, ip };
}
async function send(ip: Locator, text: string) {
  await ip.getByTestId("as-ip-text").fill(text);
  await ip.getByRole("button", { name: "Start run", exact: true }).click();
  await expect(ip.getByTestId("as-ip-text")).toHaveValue("");
}
const runsOf = async (call: Call, store: string, project: string) => (await ok(call, "GET", `${S(store)}/projects/${project}/runs`)).runs as { run: string; revision: string }[];

test("Interaction Panel: each send from the composer is one run with the exact text and a result linked to its End operation", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = key("ip1").replace(/-/g, "");
  const [project] = await stores(call, store, ["Direct"]);
  const echo = await agent(call, store, project, "Reply", TEXT_IFACE, TEXT_SKILL);
  await component(call, store, project, "workflow", "Direct text", textGraph(echo));
  await openStudio(page, store);
  const { wf, ip } = await messages(page, "Direct", "Direct text");
  await expect(ip.getByTestId("as-ip-design")).toBeDisabled();
  await expect(ip.getByTestId("as-ip-runtime")).toHaveAttribute("aria-pressed", "true");
  const texts = ["内核 K 是否支持 Windows？请确认。", "Does kernel K support Windows?\nAnd did CI verify it…", "“Quoted” — dash, ellipsis… and emoji 🙂 «guillemets»"];
  const seen: string[] = [];
  for (const text of texts) {
    await send(ip, text);
    await expect(ip.getByTestId("as-ip-t-message")).toHaveCount(1);
    await expect.poll(() => ip.getByTestId("as-ip-t-message").locator(".as-pre").textContent()).toBe(text);
    await expect(ip.getByTestId("as-ip-result")).toContainText("completed");
    expect(JSON.parse((await ip.getByTestId("as-ip-result").locator("pre").textContent())!)).toEqual({ text: "Received: " + text });
    const rows = await runsOf(call, store, project);
    expect(rows).toHaveLength(seen.length + 1); // one intentional send, one run
    const rid = rows.map((r) => r.run).find((r) => !seen.includes(r))!;
    seen.push(rid);
    const ends = (await ok(call, "GET", `${S(store)}/runs/${rid}/events?after=0`)).events.filter((e: any) => e.kind === "end");
    expect(ends).toHaveLength(1);
    const op = ip.getByTestId("as-ip-result-op");
    await expect(op).toHaveAttribute("data-op", ends[0].op);
    await expect(op).toHaveAttribute("data-cursor", String(ends[0].cursor));
    await expect(op).toHaveAttribute("data-node", "Out");
  }
  // the displayed result opens its run on the End operation's node
  await ip.getByTestId("as-ip-result-op").click();
  await expect(wf).toHaveAttribute("data-selection", "run");
  await expect(wf.getByTestId("as-tab-runs")).toHaveAttribute("aria-selected", "true");
  await expect(wf.getByTestId("as-run")).toHaveAttribute("data-run", seen[seen.length - 1]);
  await expect(wf.getByTestId("as-run").locator('[data-testid="as-event"][data-kind="end"]')).toHaveCount(1);
  const ins = wf.getByTestId("ncv-replay-inspector");
  await expect(ins).toHaveAttribute("data-node", "Out");
  await expect(ins).toHaveAttribute("data-state", "ran");
  expect(errs).toEqual([]);
});

test("Interaction Panel: a run that ends while the panel reads it still shows its result", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = key("ipend").replace(/-/g, "");
  const [project] = await stores(call, store, ["Direct"]);
  await component(call, store, project, "workflow", "Direct text", textGraph(await agent(call, store, project, "Reply", TEXT_IFACE, TEXT_SKILL)));
  await openStudio(page, store);
  const { ip } = await messages(page, "Direct", "Direct text");
  // The run ends while the panel's first read of it is on its way: that read is answered once the run has finished,
  // and a transcript the panel asked for before that answer arrived is answered as one read before the end (no
  // result yet). The test itself reads nothing of the run from here on: its calls go through the page and would be
  // routed too.
  const runs = `/api/v1${S(store)}/runs/`;
  let held = false, finished = false;
  await page.route((u) => u.pathname.startsWith(runs) && !u.pathname.slice(runs.length).includes("/"), async (route) => {
    if (route.request().method() !== "GET" || held) return route.fallback();
    held = true;
    let run: any;
    await expect.poll(async () => (run = await (await route.fetch()).json()).status, { timeout: 20000 }).toBe("completed");
    finished = true;
    await route.fulfill({ json: run });
  });
  await page.route((u) => u.pathname.startsWith(runs) && u.pathname.endsWith("/transcript"), async (route) => {
    if (finished) return route.fallback();
    await route.fulfill({ json: { ...(await (await route.fetch()).json()), result: null } });
  });
  await send(ip, "Finished meanwhile");
  await expect(ip.getByTestId("as-ip-result")).toContainText("completed", { timeout: 20000 });
  expect(JSON.parse((await ip.getByTestId("as-ip-result").locator("pre").textContent())!)).toEqual({ text: "Received: Finished meanwhile" });
  expect(held).toBe(true);
  expect(errs).toEqual([]);
});

test("Interaction Panel: an answer given while the panel reads the run is read after that read, never beside it", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = key("ipread").replace(/-/g, "");
  const [project] = await stores(call, store, ["Intake"]);
  const interp = await agent(call, store, project, "Interpret", INTERP_IFACE, INTERP_SKILL, "provider.intake-local@1");
  await component(call, store, project, "workflow", "Prepare task", prepareGraph(interp));
  await openStudio(page, store);
  const { ip } = await messages(page, "Intake", "Prepare task");
  await send(ip, REQUEST);
  const q = ip.getByTestId("as-ip-question");
  await expect(q).toHaveCount(1);
  // the most transcript reads the page ever has on their way at once, counted as they start (a read that lands
  // after a later one could show an older state of the run as its last)
  await page.evaluate(() => {
    const w = window as unknown as { __reads: number; __most: number };
    w.__reads = 0; w.__most = 0;
    const real = window.fetch.bind(window);
    window.fetch = (input, init) => {
      if (!String(input instanceof Request ? input.url : input).endsWith("/transcript")) return real(input, init);
      w.__most = Math.max(w.__most, ++w.__reads);
      return real(input, init).finally(() => { w.__reads--; });
    };
  });
  // the panel's next transcript read is held while the question is answered
  let release!: () => void, holding!: () => void;
  const released = new Promise<void>((r) => { release = r; }), held = new Promise<void>((r) => { holding = r; });
  let once = false;
  await page.route((u) => u.pathname.startsWith(`/api/v1${S(store)}/runs/`) && u.pathname.endsWith("/transcript"), async (route) => {
    if (once) return route.fallback();
    once = true;
    holding();
    await released;
    await route.fallback();
  });
  await held;
  try {
    await q.getByTestId("as-ip-answer").fill("R2");
    await q.getByRole("button", { name: "Answer", exact: true }).click();
    // answered in the page: its receipt, or (should a read have gone beside the held one) the answer in the transcript
    await expect(q.getByTestId("as-ip-receipt").or(ip.getByTestId("as-ip-t-answer")).first()).toBeVisible();
  } finally {
    release();
  }
  await expect(ip.getByTestId("as-ip-t-answer")).toContainText("R2");
  await expect(ip.getByTestId("as-ip-question")).toHaveCount(0);
  await expect(ip.getByTestId("as-ip-result")).toContainText("completed", { timeout: 20000 });
  expect(await page.evaluate(() => (window as unknown as { __most: number }).__most)).toBe(1);
  expect(errs).toEqual([]);
});

test("Interaction Panel: a run that fails shows that as its result, linked to the step that failed", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = key("ipfail").replace(/-/g, "");
  const [project] = await stores(call, store, ["Intake"]);
  // the interpreter's test double answers with a malformed proposal: the step fails (invalid_output)
  const interp = await agent(call, store, project, "Interpret", INTERP_IFACE, INTERP_SKILL, "provider.intake-double@1", { malformed: true });
  await component(call, store, project, "workflow", "Prepare task", prepareGraph(interp));
  await openStudio(page, store);
  const { wf, ip } = await messages(page, "Intake", "Prepare task");
  await send(ip, REQUEST);
  const result = ip.getByTestId("as-ip-result");
  await expect(result).toContainText("failed (invalid_output)");
  const [{ run: rid }] = await runsOf(call, store, project);
  const fails = (await ok(call, "GET", `${S(store)}/runs/${rid}/events?after=0`)).events.filter((e: any) => e.run === rid && e.kind === "fail");
  expect(fails).toHaveLength(1);
  expect(fails[0].op).toBeTruthy();
  const op = ip.getByTestId("as-ip-result-op");
  await expect(op).toHaveText(`operation ${fails[0].op}`);
  await expect(op).toHaveAttribute("data-cursor", String(fails[0].cursor));
  await expect(op).toHaveAttribute("data-node", "Intake/Interpret"); // the step's path in its Loop
  await expect(result.locator("pre")).toContainText("Intake/Interpret"); // the error names the step
  await expect(ip.getByTestId("as-ip-question")).toHaveCount(0);
  // the displayed result opens its run on the step that failed
  await op.click();
  await expect(wf).toHaveAttribute("data-selection", "run");
  await expect(wf.getByTestId("as-tab-runs")).toHaveAttribute("aria-selected", "true");
  await expect(wf.getByTestId("as-run")).toHaveAttribute("data-run", rid);
  await expect(wf.getByTestId("as-run-status")).toHaveText("failed");
  await expect(wf.getByTestId("as-run").locator('[data-testid="as-event"][data-kind="fail"]')).toHaveCount(1);
  const ins = wf.getByTestId("ncv-replay-inspector");
  await expect(ins).toHaveAttribute("data-node", "Intake/Interpret");
  await expect(ins).toHaveAttribute("data-state", "failed");
  expect(errs).toEqual([]);
});

test("Interaction Panel: a run cancelled while it waits for an answer shows that as its result", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = key("ipstop").replace(/-/g, "");
  const [project] = await stores(call, store, ["Intake"]);
  const interp = await agent(call, store, project, "Interpret", INTERP_IFACE, INTERP_SKILL, "provider.intake-local@1");
  await component(call, store, project, "workflow", "Prepare task", prepareGraph(interp));
  await openStudio(page, store);
  const { wf, ip } = await messages(page, "Intake", "Prepare task");
  await send(ip, REQUEST);
  await expect(ip.getByTestId("as-ip-question")).toHaveCount(1);
  const [{ run: rid }] = await runsOf(call, store, project);
  // from here on the panel's reads of the questions are answered as if read just before the end: beside the run read
  // as ended they still offer nothing to answer
  const asked = await ok(call, "GET", `${S(store)}/runs/${rid}/questions`);
  expect(asked.questions).toHaveLength(1);
  await page.route((u) => u.pathname === `/api/v1${S(store)}/runs/${rid}/questions`, (route) => route.fulfill({ json: asked }));
  await ok(call, "POST", `${S(store)}/runs/${rid}/cancel`);
  expect((await ok(call, "GET", `${S(store)}/runs/${rid}`)).waits).toEqual([]); // its end closed the wait
  // ended between its steps, at no operation of its own: the result opens the run at the wait where it stopped
  await expect(ip.getByTestId("as-ip-result")).toContainText("failed (cancelled)");
  const open = ip.getByTestId("as-ip-result-op");
  await expect(open).toHaveText("open run");
  await expect(open).toHaveAttribute("data-op", "");
  await expect(open).toHaveAttribute("data-node", "Intake/Ask");
  await expect(ip.getByTestId("as-ip-question")).toHaveCount(0);
  await expect(ip.getByTestId("as-ip-other")).toHaveCount(0);
  await expect(ip.getByTestId("as-ip-t-question")).toHaveCount(1); // the conversation stays
  await open.click();
  await expect(wf).toHaveAttribute("data-selection", "run");
  await expect(wf.getByTestId("as-tab-runs")).toHaveAttribute("aria-selected", "true");
  await expect(wf.getByTestId("as-run")).toHaveAttribute("data-run", rid);
  await expect(wf.getByTestId("as-run-status")).toHaveText("failed");
  await expect(wf.getByTestId("ncv-replay-inspector")).toHaveAttribute("data-node", "Intake/Ask");
  expect(errs).toEqual([]);
});

test("Interaction Panel: a buffer survives a project switch, is never offered to another target, and an older revision runs as itself", async ({ page }, info) => {
  const { call, errs } = await login(page);
  const store = key("ip3").replace(/-/g, "");
  const [a, b] = await stores(call, store, ["Alpha", "Beta"]);
  const r1 = await component(call, store, a, "workflow", "Direct text", textGraph(await agent(call, store, a, "Reply", TEXT_IFACE, TEXT_SKILL)));
  const r2 = await edit(call, store, a, r1.revision, (g) => { g.data.note = { type: "Text", literal: "v2" }; });
  await component(call, store, b, "workflow", "Other text", textGraph(await agent(call, store, b, "Reply", TEXT_IFACE, TEXT_SKILL)));
  const catalog = async (p: string) => JSON.stringify((await ok(call, "GET", `${S(store)}/projects/${p}/catalog`)).definitions.map((d: any) => [d.definition, d.revisions.map((r: any) => r.revision)]));
  const heads = async () => [await catalog(a), await catalog(b), (await runsOf(call, store, a)).length, (await runsOf(call, store, b)).length];
  const before = await heads();
  await openStudio(page, store);
  let { ip } = await messages(page, "Alpha", "Direct text");
  // the newest revision is preselected; the older one stays selectable
  await expect(ip.getByTestId("as-ip-revision")).toHaveValue(r2.revision);
  await ip.getByTestId("as-ip-text").fill("Run the older");
  // switch projects while typing: Beta's composer is its own, empty; nothing is sent anywhere
  ({ ip } = await messages(page, "Beta", "Other text"));
  await expect(ip.getByTestId("as-ip-text")).toHaveValue("");
  await expect(ip.getByTestId("as-ip-send")).toBeDisabled();
  ({ ip } = await messages(page, "Alpha", "Direct text"));
  await expect(ip.getByTestId("as-ip-text")).toHaveValue("Run the older");
  expect(await heads()).toEqual(before);
  // Design Time is shown and refused (the service refuses it too); no proposal, revision or run is made
  await expect(ip.getByTestId("as-ip-design")).toBeDisabled();
  const design = await call("POST", `${S(store)}/messages`, { target: "design", project: a, revision: r1.revision, requestId: key("dt"),
                                                            message: { text: "Add a step that reviews the release notes.", attachmentRefs: [], contextRefs: [] } });
  expect([design.status, design.body?.error?.code]).toEqual([422, "design_time_unavailable"]);
  expect(await heads()).toEqual(before);
  // the older revision, selected explicitly, is the run's revision
  await ip.getByTestId("as-ip-revision").selectOption(r1.revision);
  await page.getByTestId("as-tab-diagnostics").click();
  await expect(ip).toBeHidden();
  await page.getByTestId("as-tab-interact").click();
  await page.getByTestId("as-dock-toggle").click();
  await expect(ip).toBeHidden();
  await page.getByTestId("as-tab-interact").click();
  await expect(ip.getByTestId("as-ip-revision")).toHaveValue(r1.revision);
  await expect(ip.getByTestId("as-ip-target")).toContainText("Direct text");
  await expect(ip.getByTestId("as-ip-target")).toContainText("Draft edits are excluded");
  await expect(ip.getByTestId("as-ip-text")).toHaveValue("Run the older");
  for (const width of [1366, 1024]) {
    await page.setViewportSize({ width, height: 768 });
    expect(parseInt(await page.getByTestId("ncv-zoom").innerText())).toBeGreaterThanOrEqual(75);
    for (const id of ["as-ip-revision", "as-ip-text", "as-ip-send"]) await expect(ip.getByTestId(id)).toBeInViewport({ ratio: 1 });
    await page.screenshot({ path: info.outputPath(`interact-${width}.png`) });
  }
  await ip.getByTestId("as-ip-text").focus();
  await page.keyboard.press("Control+End");
  await page.keyboard.type(" revision.");
  await page.keyboard.press("Control+Enter");
  await expect(ip.getByTestId("as-ip-result")).toContainText("completed");
  await expect(ip.getByTestId("as-ip-t-message").locator(".as-pre")).toHaveText("Run the older revision.");
  const rows = await runsOf(call, store, a);
  expect(rows).toHaveLength(1);
  expect((await ok(call, "GET", `${S(store)}/runs/${rows[0].run}`)).revision).toBe(r1.revision);
  expect(await runsOf(call, store, b)).toHaveLength(0);
  expect(errs).toEqual([]);
});

test("Interaction Panel: a question has its own answer box, an approval of the same run is listed apart and plain text only supplies data", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = key("ip13").replace(/-/g, "");
  const [project] = await stores(call, store, ["Intake"]);
  const interp = await agent(call, store, project, "Interpret", INTERP_IFACE, INTERP_SKILL, "provider.intake-local@1");
  const prep = await component(call, store, project, "workflow", "Prepare task", prepareGraph(interp));
  await component(call, store, project, "workflow", "Ask and approve", forkGraph(prep));
  await openStudio(page, store);
  const { ip } = await messages(page, "Intake", "Ask and approve");
  await send(ip, REQUEST);
  const q = ip.getByTestId("as-ip-question");
  await expect(q).toHaveCount(1);
  await expect(q).toContainText("fields release");
  await expect(ip.getByTestId("as-ip-t-question")).toHaveCount(1);
  // the approval is a separately scoped action: named with its grant, no answer box, not in the questions
  const others = ip.getByTestId("as-ip-other-actions");
  await expect(others.getByTestId("as-ip-other")).toHaveCount(1);
  await expect(others.getByTestId("as-ip-other")).toHaveAttribute("data-node", "Approve");
  await expect(others.getByTestId("as-ip-other")).toHaveAttribute("data-grant", "approve");
  await expect(others.locator("input, textarea")).toHaveCount(0);
  const [{ run }] = await runsOf(call, store, project);
  const waits = (await ok(call, "GET", `${S(store)}/runs/${run}/waits`)).waits as any[];
  const approval = waits.find((w) => w.node === "Approve");
  const asked = (await ok(call, "GET", `${S(store)}/runs/${run}/questions`)).questions as any[];
  expect(asked.map((x) => x.wait)).not.toContain(approval.wait);
  // free text at the approval is the wrong purpose; nothing is admitted
  const wrong = await call("POST", `${S(store)}/runs/${run}/waits/${approval.wait}/answers`, {
    requestId: key("tx"), questionId: "q1", expectedWaitRevision: 1, subjectDigest: "x", answer: { text: "approved", attachmentRefs: [] } });
  expect([wrong.status, wrong.body?.error?.code]).toEqual([422, "wrong_purpose"]);
  await expect(others.getByTestId("as-ip-other")).toHaveAttribute("data-node", "Approve");
  // a plain-text "approval" in the question's box is only the release; the approval stays pending
  await q.getByTestId("as-ip-answer").fill("Approved, go ahead: R2.");
  await page.getByTestId("as-tab-runs").click();
  await expect(q).toBeHidden();
  await page.getByTestId("as-tab-interact").click();
  await expect(q.getByTestId("as-ip-answer")).toHaveValue("Approved, go ahead: R2.");
  await q.getByRole("button", { name: "Answer", exact: true }).click();
  await expect(ip.getByTestId("as-ip-t-answer")).toContainText("Approved, go ahead: R2.");
  await expect(ip.getByTestId("as-ip-question")).toHaveCount(0); // answered: its box is gone
  await expect(others.getByTestId("as-ip-other")).toHaveAttribute("data-node", "Approve");
  const after = (await ok(call, "GET", `${S(store)}/runs/${run}`));
  expect(after.status).toBe("waiting");
  expect(((await ok(call, "GET", `${S(store)}/runs/${run}/waits`)).waits as any[]).map((w) => w.wait)).toEqual([approval.wait]);
  expect(errs).toEqual([]);
});

test("Interaction Panel: access revoked during a wait clears the transcript and question and shows no stale copy", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = key("ip14").replace(/-/g, "");
  const [project] = await stores(call, store, ["Intake"]);
  const interp = await agent(call, store, project, "Interpret", INTERP_IFACE, INTERP_SKILL, "provider.intake-local@1");
  await component(call, store, project, "workflow", "Prepare task", prepareGraph(interp));
  await openStudio(page, store);
  const { ip } = await messages(page, "Intake", "Prepare task");
  await send(ip, REQUEST);
  await expect(ip.getByTestId("as-ip-question")).toHaveCount(1);
  await expect(ip.getByTestId("as-ip-t-message")).toContainText(REQUEST);
  const [{ run }] = await runsOf(call, store, project);
  const [question] = (await ok(call, "GET", `${S(store)}/runs/${run}/questions`)).questions as any[];
  const me = (await ok(call, "GET", `${S(store)}/whoami`)).principal;
  await ok(call, "POST", `${S(store)}/projects/${project}/grants`, { principal: me, capability: "read", granted: false });
  // the next refresh is refused: what was shown is dropped, not kept as a stale copy
  await expect(ip.getByTestId("as-ip-error")).toContainText("access_denied", { timeout: 15000 });
  await expect(ip.getByTestId("as-ip-t-message")).toHaveCount(0);
  await expect(ip.getByTestId("as-ip-question")).toHaveCount(0);
  await expect(ip.getByTestId("as-ip-transcript")).toBeEmpty();
  // the service refuses the same reader everything about the waiting run, the answer included
  for (const path of [`/runs/${run}/transcript`, `/runs/${run}/questions`, `/runs/${run}`]) expect((await call("GET", `${S(store)}${path}`)).status).toBe(403);
  const answer = await call("POST", `${S(store)}/runs/${run}/waits/${question.wait}/answers`, {
    requestId: key("a"), questionId: question.questionId, expectedWaitRevision: question.revision, subjectDigest: question.subjectDigest,
    answer: { text: "R2", attachmentRefs: [] } });
  expect(answer.status).toBe(403);
  await ok(call, "POST", `${S(store)}/projects/${project}/grants`, { principal: me, capability: "read", granted: true });
  expect((await ok(call, "GET", `${S(store)}/runs/${run}`)).status).toBe("waiting"); // nothing was admitted
  expect(errs).toEqual([]);
});

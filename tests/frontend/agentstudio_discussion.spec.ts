/** The Designer's discussion (StudioDiscussion.tsx, backend studio/discussion.py): the app's standard discussion —
 * the same messages (MessageView), composer, agent / model / reasoning picker (ModelChoice), Cancel and Retry — about
 * the workflow open in a Designer. A new project opens its blank workflow with ✦ Discuss suggested; with no setup step
 * the author describes the wiki task in plain words, discusses it, and generates the workflow (the fake opencode's
 * first design is invalid and is repaired). The preview lists the Agents and the changes; Apply puts the graph into
 * the working copy as one undoable change. A selected step is then refined; an Undo makes that proposal stale
 * (refused, Regenerate offered) and a Redo makes it applicable again. A failed answer is reported and retried. Another
 * agent (Codex), model and reasoning level answer the next message, and the CLI is run with them. A design that
 * cannot be previewed shows its problems and is fixed; an Apply whose reply is lost is recovered with Put into
 * working copy (nothing frozen twice). A child workflow opened with Edit child has its own discussion. The CLIs are
 * the fakes (replies queued with /e2e/agent-replies): no provider is called. */
import { expect, test, type Locator, type Page } from "@playwright/test";
import { type Call, components, login, newStore, op, selectNode } from "./agentstudio_helpers";

test.use({ viewport: { width: 1600, height: 1100 } });
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });
// the fake agents' queued answers a test did not use would answer the next spec's turns on this server
test.afterEach(async ({ request }) => {
  for (const q of ["", "?provider=codex"]) await request.post(`/e2e/agent-replies${q}`, { data: [], maxRetries: 2 });
});

const WIKI = "I want to ask questions about our wiki. Show me where the answer came from. If the documents disagree, tell me. Have somebody double-check the facts and the wording before I see it.";
const block = (x: unknown) => "```json\n" + JSON.stringify(x) + "\n```";
const ANSWERER = { name: "Answerer", instructions: "Answer the question from the pasted documents only. Name the document behind each claim. Say where they disagree.",
  interface: { inputs: { question: "Text", documents: "Text" }, outputs: { answer: "Text", sources: "Text", disagreements: "Text" }, outcomes: { done: ["answer", "sources", "disagreements"] } } };
const CHECKER = { name: "Fact checker", instructions: "Check every claim of the answer against the documents.",
  interface: { inputs: { answer: "Text", documents: "Text" }, outputs: { verdict: "Text", ok: "Boolean" }, outcomes: { done: ["verdict", "ok"] } } };
const EDITOR = { name: "Editor", instructions: "Improve the wording without changing the facts.",
  interface: { inputs: { answer: "Text", verdict: "Text" }, outputs: { final: "Text" }, outcomes: { done: ["final"] } } };
const graph = () => ({
  schemaVersion: 4, registry: "studio@1", entry: "Answer", returns: ["completed"],
  data: { question: { type: "Text", input: "question" }, documents: { type: "Text", input: "documents" }, answer: { type: "Text" }, sources: { type: "Text" },
    disagreements: { type: "Text" }, verdict: { type: "Text" }, ok: { type: "Boolean" }, final: { type: "Text" },
    r_answer: { type: "Text" }, r_sources: { type: "Text" }, r_disagreements: { type: "Text" } },
  nodes: {
    Answer: { kind: "agent", handler: "agent:Answerer", in: { question: "question", documents: "documents" }, out: { answer: "answer", sources: "sources", disagreements: "disagreements" }, next: { done: { node: "Check" } } },
    Check: { kind: "agent", handler: "agent:Fact checker", in: { answer: "answer", documents: "documents" }, out: { verdict: "verdict", ok: "ok" }, next: { done: { node: "Edit" } } } as Record<string, unknown>,
    Edit: { kind: "agent", handler: "agent:Editor", in: { answer: "answer", verdict: "verdict" }, out: { final: "final" }, next: { done: { node: "End" } } } as Record<string, unknown>,
    End: { kind: "end", handler: "core.project@1", in: { answer: "final", sources: "sources", disagreements: "disagreements" }, out: { answer: "r_answer", sources: "r_sources", disagreements: "r_disagreements" } },
  } as Record<string, Record<string, unknown>>,
});

const last = (dc: Locator) => dc.locator('[data-testid="as-dc-msg"][data-role="agent"]').last();
async function answered(dc: Locator) {
  await expect(dc).toHaveAttribute("data-state", "ready", { timeout: 30000 });
  await expect(last(dc)).not.toHaveAttribute("data-status", "pending");
  return last(dc);
}
async function say(dc: Locator, text: string) {
  await dc.getByTestId("chat-input").fill(text);
  await dc.getByTestId("chat-send").click();
}

test("a blank project is designed from plain words, refined at a selected step, and a stale proposal is refused", async ({ page, request }) => {
  const { errs } = await login(page);
  const { panel, view } = await newStore(page, "discuss1");
  await panel.getByTestId("as-project-new").click();
  await panel.getByTestId("as-new-project").fill("Wiki answers");
  await panel.getByTestId("as-new-project-go").click();
  const wf = view.getByTestId("as-workflow").first();
  await expect(wf.getByTestId("as-title")).toHaveText("Wiki answers");
  // the blank workflow suggests the discussion (the side panel shows the inspector until it is chosen)
  await expect(wf.getByTestId("as-d-discuss")).toHaveAttribute("data-suggested", "true");
  await expect(wf.getByTestId("as-dock")).toHaveAttribute("data-tab", "inspector");
  await wf.getByTestId("as-d-discuss").click();
  await expect(wf.getByTestId("as-dock")).toHaveAttribute("data-tab", "discussion");
  const cp = wf.getByTestId("as-dc");
  await expect(cp.getByTestId("as-dc-intro")).toContainText("in your own words");
  // no setup step: the standard composer and picker are there at once, on the app's default agent
  await expect(cp).toHaveAttribute("data-state", "ready");
  await expect(cp).toHaveClass(/chat-view/);
  await expect(cp.getByTestId("model-choice-provider")).toHaveValue("opencode");
  await expect(cp.getByTestId("model-choice-model")).toBeVisible();
  await expect(cp.getByTestId("as-dc-scope")).toContainText("the project's Agents");
  await expect(cp).not.toContainText("Copilot");
  await expect(cp.getByTestId("chat-send")).toBeDisabled();

  // discuss: plain words, no workflow; the limits are said and a question asked
  await request.post("/e2e/agent-replies", { data: [block({ reply: "I can design that. The Agents cannot search your wiki themselves: you paste the relevant pages when you run it.", questions: ["Who should double-check: another Agent, or you?"], ready: false })] });
  await expect(cp.getByTestId("chat-input")).toHaveAttribute("placeholder", /ask questions about our documents/);
  await say(cp, WIKI);
  let a = await answered(cp);
  // the answer is shown as every discussion's is: "Agent", its time, the model and reasoning it ran with
  await expect(a.getByTestId("message-agent")).toHaveAttribute("data-status", "completed");
  await expect(a.getByTestId("message-agent")).toContainText("cannot search your wiki");
  await expect(a.getByTestId("msg-model")).toContainText("Reasoning");
  await expect(cp.locator('[data-testid="as-dc-msg"][data-role="author"] [data-testid="message-user"]').first()).toContainText("ask questions about our wiki");
  await expect(a.getByTestId("as-dc-questions")).toContainText("Who should double-check");

  // generate from the conversation: an invalid first design is repaired by the server's round trip
  const broken = graph();
  delete broken.nodes.Edit.next;
  const design = { reply: "Three steps: an Answerer, a Fact checker and an Editor. You paste the documents when you run it.", assumptions: ["the documents are pasted as text"], design: { agents: [ANSWERER, CHECKER, EDITOR], workflow: graph() } };
  await request.post("/e2e/agent-replies", { data: [block({ ...design, design: { ...design.design, workflow: broken } }), block(design)] });
  await expect(cp.getByTestId("as-dc-propose")).toHaveText("Generate workflow");
  await cp.getByTestId("as-dc-propose").click();
  a = await answered(cp);
  const prop = a.getByTestId("as-dc-proposal");
  await expect(prop).toHaveAttribute("data-valid", "true");
  await expect(prop.locator('[data-testid="as-dc-agent"][data-change="new"]')).toHaveCount(3);
  await expect(prop.getByTestId("as-dc-diff")).toContainText("Add Answer: Agent Answerer r1 (done → Check)");
  await expect(a.getByTestId("as-dc-assumptions")).toContainText("pasted as text");
  await expect(op(wf, "Answer")).toHaveCount(0); // nothing changes before Apply

  await prop.getByTestId("as-dc-apply").click();
  await expect(prop).toHaveAttribute("data-status", "applied");
  for (const n of ["Answer", "Check", "Edit", "End"]) await expect(op(wf, n)).toBeVisible();
  await expect(wf).toHaveAttribute("data-unsaved", "true");
  await expect(wf.getByTestId("ncv-diagnostics")).toHaveAttribute("data-count", "0");
  await expect(wf.getByTestId("as-msg").first()).toContainText("3 new Agents");
  // one undoable change
  await wf.getByTestId("as-d-undo").click();
  await expect(op(wf, "Answer")).toHaveCount(0);
  await wf.getByTestId("as-d-redo").click();
  await expect(op(wf, "Answer")).toBeVisible();

  // refine the selected step: the Fact checker gets stricter instructions (its next revision)
  await selectNode(wf, "Check");
  await wf.getByTestId("as-d-discuss").click();
  await expect(cp.getByTestId("as-dc-about")).toBeChecked();
  await expect(cp.getByTestId("as-dc-propose")).toHaveText("Propose change");
  const stricter = { ...CHECKER, instructions: "Check every claim; quote the sentence of the document that supports it." };
  await request.post("/e2e/agent-replies", { data: [block({ reply: "The Fact checker now quotes its evidence.", design: { agents: [stricter], workflow: graph() } })] });
  await cp.getByTestId("chat-input").fill("make this stricter: it should quote its evidence");
  await cp.getByTestId("as-dc-propose").click();
  a = await answered(cp);
  const p2 = a.getByTestId("as-dc-proposal");
  await expect(p2.locator('[data-testid="as-dc-agent"][data-name="Fact checker"]')).toContainText("changed (instructions), r1 → r2");
  await expect(cp.locator('[data-testid="as-dc-msg"][data-role="author"]').last()).toContainText("about Check");

  // the working copy changes (Undo): the proposal is stale and refused; Redo makes it the base again
  await wf.getByTestId("as-d-undo").click();
  await p2.getByTestId("as-dc-apply").click();
  await expect(cp.getByTestId("as-dc-error")).toContainText("stale_proposal");
  await expect(p2.getByTestId("as-dc-regenerate")).toBeVisible();
  await wf.getByTestId("as-d-redo").click();
  await p2.getByTestId("as-dc-apply").click();
  await expect(p2).toHaveAttribute("data-status", "applied");
  await expect(wf.getByTestId("as-msg").first()).toContainText("1 Agent changed");

  // a failed answer is reported as in any discussion, with Retry
  await say(cp, "one more thing [[fail:the provider is down]]");
  a = await answered(cp);
  await expect(a.getByTestId("message-agent")).toHaveAttribute("data-status", "failed");
  await expect(a).toContainText("the provider is down");
  await expect(a.getByTestId("retry-job")).toBeVisible();
  expect(errs).toEqual([]);
});

const CHILD = {
  schemaVersion: 4, registry: "studio@1", entry: "Add", returns: ["completed"],
  data: { x: { type: "Integer", input: "x" }, y: { type: "Integer" }, r: { type: "Integer" } },
  nodes: { Add: { kind: "task", handler: "core.add@1", in: { left: "x", right: "x" }, out: { value: "y" }, next: { done: { node: "End" } } },
    End: { kind: "end", handler: "core.value-end@1", in: { value: "y" }, out: { value: "r" } } },
};

async function frozen(call: Call, store: string, project: string, name: string, body: unknown): Promise<string> {
  const api = `/studio/stores/${store}`;
  const d = await call("POST", `${api}/drafts`, { project, kind: "workflow", name, body, layout: {}, requestId: `d-${name}-${store}` });
  expect(d.status, JSON.stringify(d.body)).toBe(201);
  const cur = (await call("GET", `${api}/drafts/${d.body.draft}`)).body;
  const f = await call("POST", `${api}/drafts/${d.body.draft}/freeze`, { generation: cur.generation, requestId: `f-${name}-${store}` });
  expect(f.status, JSON.stringify(f.body)).toBe(201);
  return d.body.definition;
}

async function openFlow(page: Page, view: Locator, store: string, name: string) {
  await page.reload();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  if (!(await page.getByTestId("as-panel").isVisible())) await page.getByTestId("activity-agentstudio").click();
  await page.getByTestId("as-store").selectOption(store);
  await page.getByTestId("as-picker-project").selectOption({ label: "Blank" });
  await components(view);
  await view.locator(`[data-testid="as-item"][data-kind="workflow"][data-name="${name}"]`).click();
  const wf = view.getByTestId("as-workflow").first();
  await expect(wf.getByTestId("as-title").first()).toHaveText(name);
  return wf;
}

test("a child workflow opened with Edit child has its own discussion", async ({ page, request }) => {
  const { call, errs } = await login(page);
  const { panel, view } = await newStore(page, "discuss2");
  await panel.getByTestId("as-project-new").click();
  await panel.getByTestId("as-new-project").fill("Blank");
  await panel.getByTestId("as-new-project-go").click();
  await expect(view.getByTestId("as-workflow").getByTestId("as-title")).toHaveText("Blank");
  const project = (await view.getAttribute("data-project"))!;
  const child = await frozen(call, "discuss2", project, "Doubler", CHILD);
  await frozen(call, "discuss2", project, "Caller", {
    schemaVersion: 4, registry: "studio@1", entry: "A", returns: ["completed"],
    data: { x: { type: "Integer", input: "x" }, a: { type: "Integer" }, r: { type: "Integer" } },
    nodes: { A: { kind: "workflowAgent", workflow: { id: child, revision: 1 }, in: { x: "x" }, out: { value: "a" }, next: { completed: { node: "End" } } },
      End: { kind: "end", handler: "core.value-end@1", in: { value: "a" }, out: { value: "r" } } },
  });
  const wf = await openFlow(page, view, "discuss2", "Caller");
  await selectNode(wf, "A");
  await wf.getByTestId("as-d-call-edit").click();
  const c = wf.locator(`[data-testid="as-child-slot"][data-definition="${child}"] > [data-testid="as-workflow"]`);
  await expect(c.getByTestId("as-child-bar")).toBeVisible();
  await c.getByTestId("as-d-discuss").click();
  const cp = c.getByTestId("as-dc");
  await expect(cp.getByTestId("as-dc-intro")).toContainText("Discuss Doubler");
  await request.post("/e2e/agent-replies", { data: [block({ reply: "It doubles the number it is given.", questions: [], ready: true })] });
  await say(cp, "what does this do?");
  const a = await answered(cp);
  await expect(a.getByTestId("message-agent")).toContainText("doubles");
  await expect(a.getByTestId("as-dc-ready")).toBeVisible();
  const t = (await call("GET", `/studio/stores/discuss2/workflows/${child}/discussions`)).body;
  expect(t.threads.length).toBe(1); // the discussion belongs to the child workflow
  expect(errs).toEqual([]);
});

test("a design that cannot be previewed is shown with its problems, and a lost Apply reply is recovered", async ({ page, request }) => {
  const { call, errs } = await login(page);
  const { panel, view } = await newStore(page, "discuss3");
  await panel.getByTestId("as-project-new").click();
  await panel.getByTestId("as-new-project").fill("Recover");
  await panel.getByTestId("as-new-project-go").click();
  const wf = view.getByTestId("as-workflow").first();
  await expect(wf.getByTestId("as-title")).toHaveText("Recover");
  await wf.getByTestId("as-d-discuss").click();
  const cp = wf.getByTestId("as-dc");
  // every attempt names an Agent without ports: no preview, the problems are listed with a fix
  const { interface: _i, ...noPorts } = ANSWERER;
  void _i;
  const bad = block({ reply: "Three steps.", design: { agents: [noPorts, CHECKER, EDITOR], workflow: graph() } });
  await request.post("/e2e/agent-replies", { data: [bad, bad, bad] });
  await cp.getByTestId("chat-input").fill(WIKI);
  await cp.getByTestId("as-dc-propose").click();
  let a = await answered(cp);
  const un = a.getByTestId("as-dc-unrealised");
  await expect(un.locator('[data-code="missing_interface"]')).toBeVisible();
  await request.post("/e2e/agent-replies", { data: [block({ reply: "Fixed: the Answerer has its ports.", design: { agents: [ANSWERER, CHECKER, EDITOR], workflow: graph() } })] });
  await un.getByTestId("as-dc-fix").click();
  a = await answered(cp);
  const prop = a.getByTestId("as-dc-proposal");
  await expect(prop).toHaveAttribute("data-valid", "true");
  // the Agents are frozen but the reply is lost: the graph is not placed, the proposal offers to place it
  await page.route("**/discussions/messages/*/apply", async (route) => { await route.fetch(); await route.abort(); }, { times: 1 });
  await prop.getByTestId("as-dc-apply").click();
  await expect(cp.getByTestId("as-dc-error")).toBeVisible();
  await expect(prop).toHaveAttribute("data-status", "applied");
  await expect(op(wf, "Answer")).toHaveCount(0);
  const project = (await view.getAttribute("data-project"))!;
  const agents = async () => (await call("GET", `/studio/stores/discuss3/projects/${project}/catalog`)).body;
  const before = JSON.stringify(await agents());
  await prop.getByTestId("as-dc-place").click();
  for (const n of ["Answer", "Check", "Edit", "End"]) await expect(op(wf, n)).toBeVisible();
  await expect(wf.getByTestId("as-msg").first()).toContainText("were frozen when it was applied");
  await expect(prop.getByTestId("as-dc-place")).toHaveCount(0); // the working copy is no longer its base
  expect(JSON.stringify(await agents())).toBe(before); // nothing frozen again
  expect(errs.filter((e) => !/Failed to fetch|ERR_FAILED|NetworkError/.test(e))).toEqual([]);
});

test("each message chooses its agent, model and reasoning level, as in every discussion, and the CLI runs with them", async ({ page, request }) => {
  const { errs } = await login(page);
  const { panel, view } = await newStore(page, "discuss4");
  await panel.getByTestId("as-project-new").click();
  await panel.getByTestId("as-new-project").fill("Switch");
  await panel.getByTestId("as-new-project-go").click();
  const wf = view.getByTestId("as-workflow").first();
  await expect(wf.getByTestId("as-title")).toHaveText("Switch");
  await wf.getByTestId("as-d-discuss").click();
  const dc = wf.getByTestId("as-dc");
  const lastRun = async () => (await (await request.get("/e2e/agent-last")).json());

  // OpenCode, another model and a reasoning level: the turn is run with exactly that
  await dc.getByTestId("model-choice-model").selectOption("fake/beta");
  await dc.getByTestId("model-choice-effort").selectOption("high");
  await request.post("/e2e/agent-replies", { data: [block({ reply: "Beta, thinking hard.", questions: [] })] });
  await say(dc, "Who answers?");
  let a = await answered(dc);
  await expect(a.getByTestId("message-agent")).toContainText("Beta, thinking hard.");
  await expect(a.getByTestId("msg-model")).toContainText("fake/beta");
  await expect(a.getByTestId("msg-model")).toContainText("high");
  let run = await lastRun();
  expect(`${run.opencode.model}${run.opencode.variant ?? ""}`).toContain("fake/beta");
  expect(`${run.opencode.model}${run.opencode.variant ?? ""}`).toContain("high");
  // the session now runs with it: the picker's default shows it, the next message keeps it
  await expect(dc.getByTestId("model-choice-model")).toHaveValue("");
  await expect(dc.getByTestId("model-choice-model").locator("option").first()).toContainText("beta");

  // another agent: Codex, with its own model and reasoning effort
  await dc.getByTestId("model-choice-provider").selectOption("codex");
  await dc.getByTestId("model-choice-model").selectOption("gpt-5-codex");
  await dc.getByTestId("model-choice-effort").selectOption("medium");
  await request.post("/e2e/agent-replies?provider=codex", { data: [block({ reply: "Codex here; I read what Beta said.", questions: [] })] });
  await say(dc, "And you?");
  a = await answered(dc);
  await expect(a.getByTestId("message-agent")).toContainText("Codex here");
  await expect(a.getByTestId("message-agent")).toContainText("codex");
  run = await lastRun();
  expect(run.codex.model).toBe("gpt-5-codex");
  expect(run.codex.effort).toBe("medium");
  expect(run.codex.sandbox).toBe("read-only");
  await expect(dc.getByTestId("model-choice-provider")).toHaveValue("codex"); // the discussion's agent now

  // a failed answer is retried with another reasoning level (the same answer, not a new question)
  await request.post("/e2e/agent-replies?provider=codex", { data: ["{ not json", "{ still not json"] });
  await say(dc, "Once more.");
  a = await answered(dc);
  await expect(a.getByTestId("message-agent")).toHaveAttribute("data-status", "failed");
  await dc.getByTestId("model-choice-effort").selectOption("low");
  await request.post("/e2e/agent-replies?provider=codex", { data: [block({ reply: "Now in low effort.", questions: [] })] });
  const n = await dc.getByTestId("as-dc-msg").count();
  await a.getByTestId("retry-job").click();
  a = await answered(dc);
  await expect(a.getByTestId("message-agent")).toContainText("Now in low effort.");
  await expect(dc.getByTestId("as-dc-msg")).toHaveCount(n);
  expect((await lastRun()).codex.effort).toBe("low");

  // a running answer is cancelled as in any discussion
  await dc.getByTestId("chat-input").fill("Think long [[sleep:6]]");
  await dc.getByTestId("chat-send").click();
  await expect(dc).toHaveAttribute("data-state", "answering");
  await expect(dc.getByTestId("chat-send")).toHaveText("Agent is answering…");
  await last(dc).getByTestId("cancel-job").click();
  a = await answered(dc);
  await expect(a.getByTestId("message-agent")).toHaveAttribute("data-status", "cancelled");
  expect(errs).toEqual([]);
});

async function discussion(page: Page, store: string, title: string) {
  const { errs, call } = await login(page);
  const { panel, view } = await newStore(page, store);
  await panel.getByTestId("as-project-new").click();
  await panel.getByTestId("as-new-project").fill(title);
  await panel.getByTestId("as-new-project-go").click();
  const wf = view.getByTestId("as-workflow").first();
  await expect(wf.getByTestId("as-title")).toHaveText(title);
  await wf.getByTestId("as-d-discuss").click();
  const dc = wf.getByTestId("as-dc");
  await expect(dc).toHaveAttribute("data-state", "ready");
  return { errs, call, wf, dc };
}
const focus = (page: Page) => page.evaluate(() => window.dispatchEvent(new Event("focus")));

test("only the agents the app can start now are offered, and with none nothing can be sent", async ({ page }) => {
  // what the discussion's options say can answer now: first Codex is not installed, then every CLI is logged out
  let down: string[] = ["codex", "antigravity"];
  await page.route("**/studio/stores/discuss5/discussions", async (route) => {
    const r = await route.fetch(); const b = await r.json();
    for (const p of b.providers) if (down.includes(p.name)) { p.available = false; p.reason = `${p.name} is not installed`; }
    await route.fulfill({ response: r, json: b });
  });
  const { errs, dc } = await discussion(page, "discuss5", "Offer");
  // one agent can answer: no agent menu, its models are offered
  await expect(dc.getByTestId("model-choice-model")).toBeVisible();
  await expect(dc.getByTestId("model-choice-provider")).toHaveCount(0);
  await dc.getByTestId("chat-input").fill("hello");
  await expect(dc.getByTestId("chat-send")).toBeEnabled();
  down = ["codex", "antigravity", "opencode"];
  await focus(page);
  await expect(dc).toHaveAttribute("data-state", "unavailable");
  await expect(dc.getByTestId("as-dc-unavailable")).toContainText("opencode is not installed");
  await expect(dc.getByTestId("model-choice-provider").locator("option")).toHaveText(["opencode (unavailable)"]);
  await expect(dc.getByTestId("chat-send")).toBeDisabled();
  await expect(dc.getByTestId("as-dc-propose")).toBeDisabled();
  expect(errs).toEqual([]);
});

test("the agent button's agent decides who answers, and its choice stays with its own discussion", async ({ page, request }) => {
  await page.route("**/studio/stores/discuss12/discussions", async (route) => {
    const r = await route.fetch(); const b = await r.json();
    for (const p of b.providers) if (p.name === "codex") { p.available = false; p.reason = "codex is logged out"; }
    await route.fulfill({ response: r, json: b });
  });
  const { errs, dc } = await discussion(page, "discuss12", "Picker");
  await request.post("/e2e/agent-replies", { data: [block({ reply: "OpenCode answered.", questions: [] })] });
  await say(dc, "First question");
  await expect((await answered(dc)).getByTestId("message-agent")).toContainText("OpenCode answered.");
  // the agent button names Codex, which cannot answer now: the discussion says so (the model menu still says opencode)
  const picker = dc.getByTestId("agent-picker");
  await expect(picker).toHaveAttribute("data-feature", "studio");
  await picker.getByTestId("agent-picker-button").click();
  await picker.getByTestId("agent-picker-edit-provider").selectOption("codex");
  await picker.getByTestId("agent-picker-button").click();
  await expect(dc.getByTestId("as-dc-chosen-unavailable")).toContainText("codex is unavailable");
  await dc.getByTestId("chat-input").fill("Second question");
  await expect(dc.getByTestId("chat-send")).toBeDisabled();
  // a new discussion does not carry that choice over; back in the first one, it is still there
  await dc.getByTestId("as-dc-new").click();
  await expect(dc.getByTestId("as-dc-chosen-unavailable")).toHaveCount(0);
  await expect(picker.getByTestId("agent-picker-button")).not.toContainText("codex");
  const first = await dc.getByTestId("as-dc-threads").locator("option").nth(1).getAttribute("value");
  await dc.getByTestId("as-dc-threads").selectOption(first!);
  await expect(picker.getByTestId("agent-picker-button")).toContainText("codex");
  await expect(dc.getByTestId("as-dc-chosen-unavailable")).toContainText("codex is unavailable");
  expect(errs).toEqual([]);
});

test("a retry still running when another discussion is selected clears its choice only in its own discussion", async ({ page, request }) => {
  const { errs, dc } = await discussion(page, "discuss13", "Retry here");
  await request.post("/e2e/agent-replies", { data: [block({ reply: "Hi.", questions: [] })] });
  await say(dc, "First question");
  await expect((await answered(dc)).getByTestId("message-agent")).toContainText("Hi.");
  await say(dc, "Second [[fail:the provider is down]]");
  const a = await answered(dc);
  await expect(a.getByTestId("message-agent")).toHaveAttribute("data-status", "failed");
  // the retry's reply is held until another discussion is selected and given its own reasoning level
  let release!: () => void;
  const held = new Promise<void>((r) => { release = r; });
  await page.route("**/discussions/messages/*/retry", async (route) => { await held; await route.continue(); });
  await dc.getByTestId("model-choice-model").selectOption("fake/alpha");
  await a.getByTestId("retry-job").click();
  await dc.getByTestId("as-dc-new").click();
  await expect(dc.getByTestId("as-dc-msg")).toHaveCount(0);
  await dc.getByTestId("model-choice-model").selectOption("fake/beta");
  await dc.getByTestId("model-choice-effort").selectOption("high");
  const retried = page.waitForResponse((r) => r.url().includes("/retry"));
  release();
  await retried;
  // the new discussion keeps what was chosen in it; no error of the other discussion is shown here
  await expect(dc.getByTestId("model-choice-model")).toHaveValue("fake/beta");
  await expect(dc.getByTestId("model-choice-effort")).toHaveValue("high");
  await expect(dc.getByTestId("as-dc-msg")).toHaveCount(0);
  await expect(dc.getByTestId("as-dc-error")).toHaveCount(0);
  expect(errs).toEqual([]);
});

test("when the discussion's agent becomes unavailable and one other can answer, the author switches to it", async ({ page, request }) => {
  let down: string[] = [];
  await page.route("**/studio/stores/discuss8/discussions", async (route) => {
    const r = await route.fetch(); const b = await r.json();
    for (const p of b.providers) if (down.includes(p.name)) { p.available = false; p.reason = `${p.name} is logged out`; }
    await route.fulfill({ response: r, json: b });
  });
  const { errs, dc } = await discussion(page, "discuss8", "Fallback");
  await request.post("/e2e/agent-replies", { data: [block({ reply: "OpenCode answered.", questions: [] })] });
  await say(dc, "First question");
  await expect((await answered(dc)).getByTestId("message-agent")).toContainText("OpenCode answered.");
  // OpenCode logs out (seen when the window is focused again) and only Codex can answer: the discussion says so
  // and sends nothing to it
  down = ["opencode", "antigravity"];
  await focus(page);
  await expect(dc.getByTestId("as-dc-chosen-unavailable")).toContainText("opencode is unavailable (opencode is logged out)");
  await dc.getByTestId("chat-input").fill("Second question");
  await expect(dc.getByTestId("chat-send")).toBeDisabled();
  // the agent menu is there although only Codex can answer: the gone agent is marked, Codex can be chosen
  const menu = dc.getByTestId("model-choice-provider");
  await expect(menu.locator("option")).toHaveText(["opencode (unavailable)", "codex"]);
  await expect(menu).toHaveValue("opencode");
  await menu.selectOption("codex");
  await expect(dc.getByTestId("as-dc-chosen-unavailable")).toHaveCount(0);
  await request.post("/e2e/agent-replies?provider=codex", { data: [block({ reply: "Codex took over.", questions: [] })] });
  await dc.getByTestId("chat-send").click();
  const a = await answered(dc);
  await expect(a.getByTestId("message-agent")).toContainText("Codex took over.");
  // Codex is now the discussion's agent, and the only one that can answer: no menu, nothing unavailable
  await expect(dc.getByTestId("as-dc-chosen-unavailable")).toHaveCount(0);
  await expect(menu).toHaveCount(0);
  expect(errs).toEqual([]);
});

test("discussions are kept apart: switching keeps each one's messages, draft and agent choice, and a late answer never shows in another", async ({ page, request }) => {
  const { errs, dc } = await discussion(page, "discuss6", "Threads");
  const threads = dc.getByTestId("as-dc-threads");
  const log = dc.getByTestId("as-dc-log");
  // the first discussion: a message answered by fake/beta
  await dc.getByTestId("model-choice-model").selectOption("fake/beta");
  await request.post("/e2e/agent-replies", { data: [block({ reply: "One: answered.", questions: [] })] });
  await say(dc, "Question of discussion one");
  await answered(dc);
  const one = await dc.getAttribute("data-thread");
  expect(one).toBeTruthy();
  await expect(threads.locator(`option[value="${one}"]`)).toHaveText(/^Question of discussion one — opencode · fake\/beta · 2 messages$/);
  // an unsent draft and another reasoning level, for this discussion only
  await dc.getByTestId("chat-input").fill("draft of one");
  await dc.getByTestId("model-choice-effort").selectOption("high");

  // a new discussion starts empty: no message, no draft, no choice carried over
  await dc.getByTestId("as-dc-new").click();
  await expect(dc).toHaveAttribute("data-thread", "");
  await expect(dc.getByTestId("as-dc-msg")).toHaveCount(0);
  await expect(dc.getByTestId("chat-input")).toHaveValue("");
  await expect(dc.getByTestId("model-choice-model")).toHaveValue("");
  await expect(dc.getByTestId("model-choice-effort")).toHaveValue("");
  await expect(threads).toHaveValue("");
  // its answer takes a while; meanwhile the author goes back to the first discussion
  await request.post("/e2e/agent-replies", { data: [block({ reply: "Two: late answer.", questions: [] })] });
  await say(dc, "Question of discussion two [[sleep:3]]");
  await expect(dc).toHaveAttribute("data-state", "answering");
  const two = await dc.getAttribute("data-thread");
  expect(two).toBeTruthy();
  expect(two).not.toBe(one);
  await threads.selectOption(one!);
  await expect(dc).toHaveAttribute("data-thread", one!);
  await expect(dc).toHaveAttribute("data-state", "ready");
  await expect(log).toContainText("Question of discussion one");
  await expect(dc.getByTestId("chat-input")).toHaveValue("draft of one");
  await expect(dc.getByTestId("model-choice-effort")).toHaveValue("high");
  // the second discussion's answer finishes: nothing of it appears here, now or later
  await page.waitForTimeout(4500);
  await expect(dc).toHaveAttribute("data-thread", one!);
  await expect(log).not.toContainText("discussion two");
  await expect(log).not.toContainText("late answer");
  await expect(dc.getByTestId("as-dc-msg")).toHaveCount(2);
  // the picker tells them apart, with their first words, agent and length kept up to date
  await expect(threads.locator(`option[value="${two}"]`)).toContainText("Question of discussion two");
  await request.post("/e2e/agent-replies", { data: [block({ reply: "One: again.", questions: [] })] });
  await dc.getByTestId("chat-send").click();
  await answered(dc);
  await expect(dc.getByTestId("chat-input")).toHaveValue("");
  await expect(threads.locator(`option[value="${one}"]`)).toContainText("· 4 messages");
  // back in the second discussion: its own answer, its own (empty) draft
  await threads.selectOption(two!);
  await expect(dc).toHaveAttribute("data-thread", two!);
  await expect(last(dc).getByTestId("message-agent")).toContainText("Two: late answer.");
  await expect(log).not.toContainText("discussion one");
  await expect(dc.getByTestId("chat-input")).toHaveValue("");
  await expect(threads.locator(`option[value="${two}"]`)).toContainText("· 2 messages");
  expect(errs).toEqual([]);
});

test("each proposal answers live with its own agent, follows the host's live setting without a reload, and a stale live choice is refused", async ({ page, request }) => {
  test.setTimeout(180_000);
  const { errs, call, wf, dc } = await discussion(page, "discuss7", "Live");
  try {
    // two proposals on the same base, from two agents
    await request.post("/e2e/agent-replies", { data: [block({ reply: "With OpenCode.", assumptions: [], design: { agents: [ANSWERER, CHECKER, EDITOR], workflow: graph() } })] });
    await dc.getByTestId("chat-input").fill(WIKI);
    await dc.getByTestId("as-dc-propose").click();
    await answered(dc);
    const g2 = graph();
    g2.nodes.Answer.handler = "agent:Reader";
    await dc.getByTestId("model-choice-provider").selectOption("codex");
    await dc.getByTestId("model-choice-model").selectOption("gpt-5-codex");
    await request.post("/e2e/agent-replies?provider=codex", { data: [block({ reply: "With Codex.", assumptions: [], design: { agents: [{ ...ANSWERER, name: "Reader" }, CHECKER, EDITOR], workflow: g2 } })] });
    await dc.getByTestId("chat-input").fill("Or with a Reader.");
    await dc.getByTestId("as-dc-propose").click();
    await answered(dc);
    const cards = dc.getByTestId("as-dc-proposal");
    await expect(cards).toHaveCount(2);
    const first = cards.nth(0), second = cards.nth(1);
    await expect(dc).toHaveAttribute("data-live", "true");
    await expect(first.getByTestId("as-dc-agents").locator("option").first()).toHaveText("opencode (live)");
    await expect(second.getByTestId("as-dc-agents").locator("option").first()).toHaveText("codex · gpt-5-codex (live)");
    await first.getByTestId("as-dc-agents").selectOption("local");
    await expect(second.getByTestId("as-dc-agents")).toHaveValue("live"); // each proposal its own choice

    // the owner switches live calls off in Runs & history: the open discussion follows at once
    const toggle = wf.getByRole("checkbox", { name: "Live model calls" });
    await wf.getByTestId("as-tab-runs").click();
    await toggle.click(); // checked state follows the server response
    await expect(toggle).not.toBeChecked();
    await wf.getByTestId("as-tab-discussion").click();
    await expect(dc).toHaveAttribute("data-live", "false");
    await expect(dc.getByTestId("as-dc-live")).toContainText("Live model calls are off");
    await expect(first.getByTestId("as-dc-agents-local")).toContainText("live model calls are off");
    await expect(second.getByTestId("as-dc-agents-local")).toBeVisible();
    await expect(dc.getByTestId("as-dc-agents")).toHaveCount(0);
    // and on again: each proposal shows its own agent, and the first keeps the local choice made for it
    await wf.getByTestId("as-tab-runs").click();
    await toggle.click();
    await expect(toggle).toBeChecked();
    await wf.getByTestId("as-tab-discussion").click();
    await expect(dc).toHaveAttribute("data-live", "true");
    await expect(first.getByTestId("as-dc-agents")).toHaveValue("local");
    await expect(second.getByTestId("as-dc-agents")).toHaveValue("live");

    // switched off elsewhere (no event reaches this tab): Apply with the live choice shown is refused, nothing is
    // frozen, and the card then says the new Agents use the local test model; Apply again binds them so
    expect((await call("POST", "/studio/live", { live: false })).status).toBe(200);
    await second.getByTestId("as-dc-apply").click();
    await expect(dc.getByTestId("as-dc-error")).toContainText(/live model calls are off/i);
    await expect(second).toHaveAttribute("data-status", "open");
    await expect(second.getByTestId("as-dc-agents-local")).toBeVisible();
    const applied = page.waitForResponse((r) => r.url().includes("/discussions/messages/") && r.url().endsWith("/apply") && r.status() === 201);
    await second.getByTestId("as-dc-apply").click();
    const body = await (await applied).json();
    await expect(second).toHaveAttribute("data-status", "applied");
    const reader = body.agents.find((a: { name: string }) => a.name === "Reader");
    expect((await call("GET", `/studio/stores/discuss7/agents/${reader.definition}`)).body.liveModel).toBeNull();

    // live again: the first proposal, still open, is stale now (the graph changed) — but its card still offers its
    // own agent, never the Codex one of the applied proposal
    expect((await call("POST", "/studio/live", { live: true })).status).toBe(200);
    await focus(page);
    await wf.getByTestId("as-tab-runs").click();
    await expect(toggle).toBeChecked();
    await wf.getByTestId("as-tab-discussion").click();
    await expect(first.getByTestId("as-dc-agents").locator("option").first()).toHaveText("opencode (live)");
  } finally {
    await call("POST", "/studio/live", { live: true });
  }
  expect(errs).toEqual([]);
});

test("several nodes marked on the canvas are discussed and refined together", async ({ page, request }) => {
  const { errs, wf, dc } = await discussion(page, "discuss9", "Together");
  await request.post("/e2e/agent-replies", { data: [block({ reply: "Three steps.", assumptions: [], design: { agents: [ANSWERER, CHECKER, EDITOR], workflow: graph() } })] });
  await dc.getByTestId("chat-input").fill(WIKI);
  await dc.getByTestId("as-dc-propose").click();
  let a = await answered(dc);
  await a.getByTestId("as-dc-apply").click();
  await expect(a.getByTestId("as-dc-proposal")).toHaveAttribute("data-status", "applied");
  await expect(wf.getByTestId("as-d-discuss-sel")).toHaveCount(0); // nothing marked yet

  // Shift+click and Ctrl+click mark two nodes; the design bar offers to discuss them
  await op(wf, "Check").locator("rect").first().click({ modifiers: ["Shift"] });
  await op(wf, "Edit").locator("rect").first().click({ modifiers: ["Control"] });
  for (const n of ["Check", "Edit"]) await expect(op(wf, n)).toHaveAttribute("data-marked", "true");
  await expect(wf.getByTestId("as-d-discuss-sel")).toHaveText("💬 Discuss 2 selected");
  await wf.getByTestId("as-d-discuss-sel").click();
  await expect(wf.getByTestId("as-dock")).toHaveAttribute("data-tab", "discussion");
  await expect(dc.getByTestId("as-dc-about")).toBeChecked();
  await expect(dc.getByTestId("as-dc-about-list")).toHaveText("2 selected: Check, Edit");

  // Review design: a discussion about both, nothing proposed
  await request.post("/e2e/agent-replies", { data: [block({ reply: "The Editor never sees why the Fact checker objected.", questions: ["Should the Editor fix what the checker found?"], ready: true })] });
  await dc.getByTestId("as-dc-ask-review").click();
  a = await answered(dc);
  await expect(a.getByTestId("message-agent")).toContainText("never sees why");
  const author = () => dc.locator('[data-testid="as-dc-msg"][data-role="author"]').last();
  await expect(author().getByTestId("as-dc-asked")).toContainText("about Check, Edit");
  await expect(author()).toContainText("Review the design of these steps");

  // Refine with a typed message: one proposal changes both Agents; Apply freezes their next revisions
  const stricter = { ...CHECKER, instructions: "Check every claim; quote the supporting sentence." };
  const fixer = { ...EDITOR, instructions: "Fix what the verdict found, then improve the wording." };
  await request.post("/e2e/agent-replies", { data: [block({ reply: "Both refined.", assumptions: [], design: { agents: [stricter, fixer], workflow: graph() } })] });
  await dc.getByTestId("chat-input").fill("the Editor should fix what the checker found");
  await dc.getByTestId("as-dc-ask-refine").click();
  a = await answered(dc);
  const p = a.getByTestId("as-dc-proposal");
  await expect(p.locator('[data-testid="as-dc-agent"][data-change="changed"]')).toHaveCount(2);
  await expect(author().getByTestId("as-dc-asked")).toContainText("Asked for a design");
  await expect(author()).toContainText("the Editor should fix what the checker found");
  await expect(dc.getByTestId("chat-input")).toHaveValue("");
  await p.getByTestId("as-dc-apply").click();
  await expect(p).toHaveAttribute("data-status", "applied");
  await expect(wf.getByTestId("as-msg").first()).toContainText("2 Agents changed");

  // ✕ unmarks all
  await wf.getByTestId("as-d-unmark").click();
  await expect(wf.getByTestId("as-d-discuss-sel")).toHaveCount(0);
  await expect(op(wf, "Check")).toHaveAttribute("data-marked", "false");

  // holding the left button on the background drags a selection rectangle: the nodes wholly inside are marked
  await lasso(page, wf, ["Check", "Edit"]);
  for (const n of ["Check", "Edit"]) await expect(op(wf, n)).toHaveAttribute("data-marked", "true");
  await expect(op(wf, "Answer")).toHaveAttribute("data-marked", "false");
  await expect(wf.getByTestId("ncv-marquee")).toHaveCount(0); // gone when the button is released
  await expect(wf.getByTestId("as-d-discuss-sel")).toHaveText("💬 Discuss 2 selected");
  // with Shift held, a second rectangle adds to the marks; without, it replaces them
  await lasso(page, wf, ["Answer"], true);
  await expect(wf.getByTestId("as-d-discuss-sel")).toHaveText("💬 Discuss 3 selected");
  await lasso(page, wf, ["End"]);
  await expect(wf.getByTestId("as-d-discuss-sel")).toHaveText("💬 Discuss 1 selected");
  await expect(op(wf, "Check")).toHaveAttribute("data-marked", "false");

  // the canvas past the diagram starts a rectangle too: zoomed out, a drag from the empty space below and right of it takes every node
  for (let i = 0; i < 4; i++) await wf.getByTestId("ncv-zoom-out").click();
  const area = (await wf.getByTestId("ncv-box").boundingBox())!, sheet = (await wf.getByTestId("dat-graph").boundingBox())!;
  const past = { x: Math.min(sheet.x + sheet.width + 30, area.x + area.width - 30), y: Math.min(sheet.y + sheet.height + 30, area.y + area.height - 30) };
  expect(past.x > sheet.x + sheet.width || past.y > sheet.y + sheet.height, "there is canvas past the diagram").toBe(true);
  await drag(page, past, { x: sheet.x + 1, y: sheet.y + 1 }, wf);
  await expect(wf.getByTestId("as-d-discuss-sel")).toHaveText("💬 Discuss 4 selected");
  for (let i = 0; i < 4; i++) await wf.getByTestId("ncv-zoom-in").click();

  // an open Loop moves by its title bar; a drag on its body draws a rectangle around the nodes inside it
  await lasso(page, wf, ["Check", "Edit"]);
  await wf.getByTestId("as-more").click();
  await wf.getByTestId("ncv-group").click();
  const loop = wf.locator('[data-testid="dat-op"][data-kind="loop"]');
  await expect(loop).toHaveCount(1);
  const L = (await loop.getAttribute("data-node"))!;
  const at0 = await loop.getAttribute("transform");
  await lasso(page, wf, [`${L}/Check`], false, 3);
  await expect(op(wf, `${L}/Check`)).toHaveAttribute("data-marked", "true");
  await expect(op(wf, `${L}/Edit`)).toHaveAttribute("data-marked", "false");
  await expect(wf.getByTestId("as-d-discuss-sel")).toHaveText("💬 Discuss 1 selected");
  await expect(loop).toHaveAttribute("transform", at0!); // the Loop stayed where it was
  const head = (await loop.locator("> rect").boundingBox())!;
  await drag(page, { x: head.x + 60, y: head.y + 10 }, { x: head.x + 60, y: head.y + 90 });
  await expect(loop).not.toHaveAttribute("transform", at0!);
  expect(errs).toEqual([]);
});

async function drag(page: Page, from: { x: number; y: number }, to: { x: number; y: number }, marquee?: Locator) {
  await page.mouse.move(from.x, from.y);
  await page.mouse.down();
  await page.mouse.move((from.x + to.x) / 2, (from.y + to.y) / 2, { steps: 4 });
  if (marquee) await expect(marquee.getByTestId("ncv-marquee")).toBeVisible();
  await page.mouse.move(to.x, to.y, { steps: 4 });
  await page.mouse.up();
}

/** Drag a rectangle from just outside the boxes of `nodes` on the empty background or a Loop's body (a margin with no node in it). */
async function lasso(page: Page, wf: Locator, nodes: string[], shift = false, margin = 6) {
  const boxes = await Promise.all(nodes.map(async (n) => (await op(wf, n).locator("rect").first().boundingBox())!));
  const x0 = Math.min(...boxes.map((b) => b.x)) - margin, y0 = Math.min(...boxes.map((b) => b.y)) - margin;
  const x1 = Math.max(...boxes.map((b) => b.x + b.width)) + margin, y1 = Math.max(...boxes.map((b) => b.y + b.height)) + margin;
  const free = await page.evaluate(([x, y]) => { const t = document.elementFromPoint(x, y); return !!t && (t.classList.contains("ncv-body") || !t.closest(".wf-node, .ncv-port")); }, [x0, y0]);
  expect(free, "the rectangle starts on the background").toBe(true);
  if (shift) await page.keyboard.down("Shift");
  await page.mouse.move(x0, y0);
  await page.mouse.down();
  await page.mouse.move((x0 + x1) / 2, (y0 + y1) / 2, { steps: 4 });
  await expect(wf.getByTestId("ncv-marquee")).toBeVisible();
  await page.mouse.move(x1, y1, { steps: 4 });
  await page.mouse.up();
  if (shift) await page.keyboard.up("Shift");
}

/** The Designer's Copilot (StudioCopilot.tsx, backend studio/copilot.py). A new project opens its blank workflow
 * with ✦ Copilot suggested; the author opts in to the host's agent CLI, describes the wiki task in plain words,
 * discusses it, and generates the workflow (the fake opencode's first design is invalid and is repaired). The
 * preview lists the Agents and the changes; Apply puts the graph into the working copy as one undoable change. A
 * selected step is then refined; an Undo makes that proposal stale (refused, Regenerate offered) and a Redo makes it
 * applicable again. A failed answer is reported. A design that cannot be previewed shows its problems and is fixed; an
 * Apply whose reply is lost is recovered with Put into working copy (nothing frozen twice). A child workflow opened with Edit child has its own Copilot. The CLI
 * is the fake opencode (replies queued with /e2e/agent-replies): no provider is called. */
import { expect, test, type Locator, type Page } from "@playwright/test";
import { type Call, components, login, newStore, op, selectNode } from "./agentstudio_helpers";

test.use({ viewport: { width: 1600, height: 1100 } });
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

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

async function optIn(cp: Locator) {
  await expect(cp).toHaveAttribute("data-state", "choose");
  await expect(cp.getByTestId("as-cp-start")).toBeDisabled(); // nothing is chosen for the author
  await cp.getByTestId("as-cp-provider").selectOption("opencode");
  // what is sent, and what the chosen CLI itself may do (OpenCode: its own permissions, no sandbox claimed)
  await expect(cp.getByTestId("as-cp-scope")).toContainText("the project's Agents");
  await expect(cp.getByTestId("as-cp-behaviour")).toContainText("its own configured permissions");
  await expect(cp).not.toContainText("read-only");
  await cp.getByTestId("as-cp-model").selectOption("fake/beta");
  await cp.getByTestId("as-cp-variant").selectOption("high");
  await cp.getByTestId("as-cp-start").click();
  await expect(cp).toHaveAttribute("data-state", "ready");
  await expect(cp.getByTestId("as-cp-who")).toContainText("opencode · fake/beta · Reasoning: high");
}
const last = (cp: Locator) => cp.locator('[data-testid="as-cp-msg"][data-role="copilot"]').last();
async function answered(cp: Locator) {
  await expect(cp).toHaveAttribute("data-state", "ready", { timeout: 30000 });
  await expect(last(cp)).not.toHaveAttribute("data-status", "pending");
  return last(cp);
}

test("a blank project is designed from plain words, refined at a selected step, and a stale proposal is refused", async ({ page, request }) => {
  const { errs } = await login(page);
  const { panel, view } = await newStore(page, "copilot1");
  await panel.getByTestId("as-project-new").click();
  await panel.getByTestId("as-new-project").fill("Wiki answers");
  await panel.getByTestId("as-new-project-go").click();
  const wf = view.getByTestId("as-workflow").first();
  await expect(wf.getByTestId("as-title")).toHaveText("Wiki answers");
  // the blank workflow suggests the Copilot (the side panel shows the inspector until it is chosen)
  await expect(wf.getByTestId("as-d-copilot")).toHaveAttribute("data-suggested", "true");
  await expect(wf.getByTestId("as-dock")).toHaveAttribute("data-tab", "inspector");
  await wf.getByTestId("as-d-copilot").click();
  await expect(wf.getByTestId("as-dock")).toHaveAttribute("data-tab", "copilot");
  const cp = wf.getByTestId("as-cp");
  await expect(cp.getByTestId("as-cp-intro")).toContainText("in your own words");
  await optIn(cp);

  // discuss: plain words, no workflow; the limits are said and a question asked
  await request.post("/e2e/agent-replies", { data: [block({ reply: "I can design that. The Agents cannot search your wiki themselves: you paste the relevant pages when you run it.", questions: ["Who should double-check: another Agent, or you?"], ready: false })] });
  await expect(cp.getByTestId("as-cp-text")).toHaveAttribute("placeholder", /ask questions about our documents/);
  await cp.getByTestId("as-cp-text").fill(WIKI);
  await cp.getByTestId("as-cp-discuss").click();
  let a = await answered(cp);
  await expect(a.getByTestId("as-cp-reply")).toContainText("cannot search your wiki");
  await expect(a.getByTestId("as-cp-questions")).toContainText("Who should double-check");

  // generate from the conversation: an invalid first design is repaired by the server's round trip
  const broken = graph();
  delete broken.nodes.Edit.next;
  const design = { reply: "Three steps: an Answerer, a Fact checker and an Editor. You paste the documents when you run it.", assumptions: ["the documents are pasted as text"], design: { agents: [ANSWERER, CHECKER, EDITOR], workflow: graph() } };
  await request.post("/e2e/agent-replies", { data: [block({ ...design, design: { ...design.design, workflow: broken } }), block(design)] });
  await expect(cp.getByTestId("as-cp-propose")).toHaveText("Generate workflow");
  await cp.getByTestId("as-cp-propose").click();
  a = await answered(cp);
  const prop = a.getByTestId("as-cp-proposal");
  await expect(prop).toHaveAttribute("data-valid", "true");
  await expect(prop.locator('[data-testid="as-cp-agent"][data-change="new"]')).toHaveCount(3);
  await expect(prop.getByTestId("as-cp-diff")).toContainText("Add Answer: Agent Answerer r1 (done → Check)");
  await expect(a.getByTestId("as-cp-assumptions")).toContainText("pasted as text");
  await expect(op(wf, "Answer")).toHaveCount(0); // nothing changes before Apply

  await prop.getByTestId("as-cp-apply").click();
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
  await wf.getByTestId("as-d-copilot").click();
  await expect(cp.getByTestId("as-cp-about")).toBeChecked();
  await expect(cp.getByTestId("as-cp-propose")).toHaveText("Propose change");
  const stricter = { ...CHECKER, instructions: "Check every claim; quote the sentence of the document that supports it." };
  await request.post("/e2e/agent-replies", { data: [block({ reply: "The Fact checker now quotes its evidence.", design: { agents: [stricter], workflow: graph() } })] });
  await cp.getByTestId("as-cp-text").fill("make this stricter: it should quote its evidence");
  await cp.getByTestId("as-cp-propose").click();
  a = await answered(cp);
  const p2 = a.getByTestId("as-cp-proposal");
  await expect(p2.locator('[data-testid="as-cp-agent"][data-name="Fact checker"]')).toContainText("changed (instructions), r1 → r2");
  await expect(cp.locator('[data-testid="as-cp-msg"][data-role="author"]').last()).toContainText("about Check");

  // the working copy changes (Undo): the proposal is stale and refused; Redo makes it the base again
  await wf.getByTestId("as-d-undo").click();
  await p2.getByTestId("as-cp-apply").click();
  await expect(cp.getByTestId("as-cp-error")).toContainText("stale_proposal");
  await expect(p2.getByTestId("as-cp-regenerate")).toBeVisible();
  await wf.getByTestId("as-d-redo").click();
  await p2.getByTestId("as-cp-apply").click();
  await expect(p2).toHaveAttribute("data-status", "applied");
  await expect(wf.getByTestId("as-msg").first()).toContainText("1 Agent changed");

  // a failed answer is reported (and the conversation goes on)
  await cp.getByTestId("as-cp-text").fill("one more thing [[fail:the provider is down]]");
  await cp.getByTestId("as-cp-discuss").click();
  a = await answered(cp);
  await expect(a.getByTestId("as-cp-failed")).toContainText("the provider is down");
  expect(errs).toEqual([]);
});

test("several nodes marked on the canvas are discussed and refined together with the Copilot", async ({ page, request }) => {
  const { errs } = await login(page);
  const { panel, view } = await newStore(page, "copilot4");
  await panel.getByTestId("as-project-new").click();
  await panel.getByTestId("as-new-project").fill("Together");
  await panel.getByTestId("as-new-project-go").click();
  const wf = view.getByTestId("as-workflow").first();
  await expect(wf.getByTestId("as-title")).toHaveText("Together");
  await wf.getByTestId("as-d-copilot").click();
  const cp = wf.getByTestId("as-cp");
  await optIn(cp);
  await request.post("/e2e/agent-replies", { data: [block({ reply: "Three steps.", design: { agents: [ANSWERER, CHECKER, EDITOR], workflow: graph() } })] });
  await cp.getByTestId("as-cp-text").fill(WIKI);
  await cp.getByTestId("as-cp-propose").click();
  let a = await answered(cp);
  await a.getByTestId("as-cp-apply").click();
  await expect(a.getByTestId("as-cp-proposal")).toHaveAttribute("data-status", "applied");
  await expect(wf.getByTestId("as-d-discuss-sel")).toHaveCount(0); // nothing marked yet

  // Shift+click and Ctrl+click mark two nodes; the design bar offers to discuss them
  await op(wf, "Check").locator("rect").first().click({ modifiers: ["Shift"] });
  await op(wf, "Edit").locator("rect").first().click({ modifiers: ["Control"] });
  for (const n of ["Check", "Edit"]) await expect(op(wf, n)).toHaveAttribute("data-marked", "true");
  await expect(wf.getByTestId("as-d-discuss-sel")).toHaveText("💬 Discuss 2 selected");
  await wf.getByTestId("as-d-discuss-sel").click();
  await expect(wf.getByTestId("as-dock")).toHaveAttribute("data-tab", "copilot");
  await expect(cp.getByTestId("as-cp-about")).toBeChecked();
  await expect(cp.getByTestId("as-cp-about-list")).toHaveText("2 selected: Check, Edit");

  // Review design: a discussion about both, nothing proposed
  await request.post("/e2e/agent-replies", { data: [block({ reply: "The Editor never sees why the Fact checker objected.", questions: ["Should the Editor fix what the checker found?"], ready: true })] });
  await cp.getByTestId("as-cp-ask-review").click();
  a = await answered(cp);
  await expect(a.getByTestId("as-cp-reply")).toContainText("never sees why");
  const author = cp.locator('[data-testid="as-cp-msg"][data-role="author"]').last();
  await expect(author).toContainText("about Check, Edit");
  await expect(author).toContainText("Review the design of these steps");

  // Refine: one proposal changes both Agents; Apply freezes their next revisions
  const stricter = { ...CHECKER, instructions: "Check every claim; quote the supporting sentence." };
  const fixer = { ...EDITOR, instructions: "Fix what the verdict found, then improve the wording." };
  await request.post("/e2e/agent-replies", { data: [block({ reply: "Both refined.", design: { agents: [stricter, fixer], workflow: graph() } })] });
  await cp.getByTestId("as-cp-text").fill("the Editor should fix what the checker found");
  await cp.getByTestId("as-cp-ask-refine").click();
  a = await answered(cp);
  const p = a.getByTestId("as-cp-proposal");
  await expect(p.locator('[data-testid="as-cp-agent"][data-change="changed"]')).toHaveCount(2);
  const asked = cp.locator('[data-testid="as-cp-msg"][data-role="author"]').last();
  await expect(asked).toContainText("asked for a design");
  await expect(asked).toContainText("the Editor should fix what the checker found");
  await expect(cp.getByTestId("as-cp-text")).toHaveValue("");
  await p.getByTestId("as-cp-apply").click();
  await expect(p).toHaveAttribute("data-status", "applied");
  await expect(wf.getByTestId("as-msg").first()).toContainText("2 Agents changed");

  // ✕ unmarks all; the selection left is the clicked node only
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

test("a child workflow opened with Edit child has its own Copilot conversation", async ({ page, request }) => {
  const { call, errs } = await login(page);
  const { panel, view } = await newStore(page, "copilot2");
  await panel.getByTestId("as-project-new").click();
  await panel.getByTestId("as-new-project").fill("Blank");
  await panel.getByTestId("as-new-project-go").click();
  await expect(view.getByTestId("as-workflow").getByTestId("as-title")).toHaveText("Blank");
  const project = (await view.getAttribute("data-project"))!;
  const child = await frozen(call, "copilot2", project, "Doubler", CHILD);
  await frozen(call, "copilot2", project, "Caller", {
    schemaVersion: 4, registry: "studio@1", entry: "A", returns: ["completed"],
    data: { x: { type: "Integer", input: "x" }, a: { type: "Integer" }, r: { type: "Integer" } },
    nodes: { A: { kind: "workflowAgent", workflow: { id: child, revision: 1 }, in: { x: "x" }, out: { value: "a" }, next: { completed: { node: "End" } } },
      End: { kind: "end", handler: "core.value-end@1", in: { value: "a" }, out: { value: "r" } } },
  });
  const wf = await openFlow(page, view, "copilot2", "Caller");
  await selectNode(wf, "A");
  await wf.getByTestId("as-d-call-edit").click();
  const c = wf.locator(`[data-testid="as-child-slot"][data-definition="${child}"] > [data-testid="as-workflow"]`);
  await expect(c.getByTestId("as-child-bar")).toBeVisible();
  await c.getByTestId("as-d-copilot").click();
  const cp = c.getByTestId("as-cp");
  await expect(cp.getByTestId("as-cp-intro")).toContainText("Describe what Doubler should do");
  await optIn(cp);
  await request.post("/e2e/agent-replies", { data: [block({ reply: "It doubles the number it is given.", questions: [], ready: true })] });
  await cp.getByTestId("as-cp-text").fill("what does this do?");
  await cp.getByTestId("as-cp-discuss").click();
  const a = await answered(cp);
  await expect(a.getByTestId("as-cp-reply")).toContainText("doubles");
  const t = (await call("GET", `/studio/stores/copilot2/workflows/${child}/copilot`)).body;
  expect(t.threads.length).toBe(1); // the conversation belongs to the child workflow
  expect(errs).toEqual([]);
});

test("a design that cannot be previewed is shown with its problems, and a lost Apply reply is recovered", async ({ page, request }) => {
  const { call, errs } = await login(page);
  const { panel, view } = await newStore(page, "copilot3");
  await panel.getByTestId("as-project-new").click();
  await panel.getByTestId("as-new-project").fill("Recover");
  await panel.getByTestId("as-new-project-go").click();
  const wf = view.getByTestId("as-workflow").first();
  await expect(wf.getByTestId("as-title")).toHaveText("Recover");
  await wf.getByTestId("as-d-copilot").click();
  const cp = wf.getByTestId("as-cp");
  await optIn(cp);
  // every attempt names an Agent without ports: no preview, the problems are listed with a fix
  const { interface: _i, ...noPorts } = ANSWERER;
  void _i;
  const bad = block({ reply: "Three steps.", design: { agents: [noPorts, CHECKER, EDITOR], workflow: graph() } });
  await request.post("/e2e/agent-replies", { data: [bad, bad, bad] });
  await cp.getByTestId("as-cp-text").fill(WIKI);
  await cp.getByTestId("as-cp-propose").click();
  let a = await answered(cp);
  const un = a.getByTestId("as-cp-unrealised");
  await expect(un.locator('[data-code="missing_interface"]')).toBeVisible();
  await request.post("/e2e/agent-replies", { data: [block({ reply: "Fixed: the Answerer has its ports.", design: { agents: [ANSWERER, CHECKER, EDITOR], workflow: graph() } })] });
  await un.getByTestId("as-cp-fix").click();
  a = await answered(cp);
  const prop = a.getByTestId("as-cp-proposal");
  await expect(prop).toHaveAttribute("data-valid", "true");
  // the Agents are frozen but the reply is lost: the graph is not placed, the proposal offers to place it
  await page.route("**/copilot/messages/*/apply", async (route) => { await route.fetch(); await route.abort(); }, { times: 1 });
  await prop.getByTestId("as-cp-apply").click();
  await expect(cp.getByTestId("as-cp-error")).toBeVisible();
  await expect(prop).toHaveAttribute("data-status", "applied");
  await expect(op(wf, "Answer")).toHaveCount(0);
  const project = (await view.getAttribute("data-project"))!;
  const agents = async () => (await call("GET", `/studio/stores/copilot3/projects/${project}/catalog`)).body;
  const before = JSON.stringify(await agents());
  await prop.getByTestId("as-cp-place").click();
  for (const n of ["Answer", "Check", "Edit", "End"]) await expect(op(wf, n)).toBeVisible();
  await expect(wf.getByTestId("as-msg").first()).toContainText("were frozen when it was applied");
  await expect(prop.getByTestId("as-cp-place")).toHaveCount(0); // the working copy is no longer its base
  expect(JSON.stringify(await agents())).toBe(before); // nothing frozen again
  expect(errs.filter((e) => !/Failed to fetch|ERR_FAILED|NetworkError/.test(e))).toEqual([]);
});

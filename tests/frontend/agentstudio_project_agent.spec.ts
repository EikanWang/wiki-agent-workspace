/** New Project / Agent (StudioProjectAgent.tsx, backend studio/planner.py). The two-line button opens the Project
 * Agent; the author opts in to the host's agent CLI, describes a project, answers its clarifying questions by picking
 * choices and typing their own answer, and asks for the plan. The plan (two workflows sharing Agents) is previewed;
 * Create project makes the project and opens its first workflow in the Designer. The CLI is the fake opencode
 * (replies queued with /e2e/agent-replies): no provider is called. Also: answers chosen in the questions go with
 * whichever button or key sends; a send is never doubled; a late read never replaces the conversation the author
 * chose; words typed during a slow send stay; failed reads of a pending answer (and of Retry now) keep it waiting
 * and are retried; a plan's Fix is offered only on the agent's last answer and
 * the other plans close once one is created. */
import { expect, test, type Locator } from "@playwright/test";
import { login, newStore } from "./agentstudio_helpers";

test.use({ viewport: { width: 1600, height: 1100 } });
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

const block = (x: unknown) => "```json\n" + JSON.stringify(x) + "\n```";
const ANSWERER = { name: "Answerer", instructions: "Answer the question from the pasted documents only.",
  interface: { inputs: { question: "Text", documents: "Text" }, outputs: { answer: "Text" }, outcomes: { done: ["answer"] } } };
const CHECKER = { name: "Reply checker", instructions: "Check the reply against the documents.",
  interface: { inputs: { reply: "Text", documents: "Text" }, outputs: { problems: "Text", ok: "Boolean" }, outcomes: { done: ["problems", "ok"] } } };
const answerGraph = {
  schemaVersion: 4, registry: "studio@1", entry: "Answer", returns: ["completed"],
  data: { question: { type: "Text", input: "question" }, documents: { type: "Text", input: "documents" }, answer: { type: "Text" }, r_answer: { type: "Text" } },
  nodes: {
    Answer: { kind: "agent", handler: "agent:Answerer", in: { question: "question", documents: "documents" }, out: { answer: "answer" }, next: { done: { node: "End" } } },
    End: { kind: "end", handler: "core.project@1", in: { answer: "answer" }, out: { answer: "r_answer" } },
  },
};
const checkGraph = {
  schemaVersion: 4, registry: "studio@1", entry: "Check", returns: ["completed"],
  data: { reply: { type: "Text", input: "reply" }, documents: { type: "Text", input: "documents" }, problems: { type: "Text" }, ok: { type: "Boolean" },
    r_problems: { type: "Text" }, r_ok: { type: "Boolean" } },
  nodes: {
    Check: { kind: "agent", handler: "agent:Reply checker", in: { reply: "reply", documents: "documents" }, out: { problems: "problems", ok: "ok" }, next: { done: { node: "End" } } },
    End: { kind: "end", handler: "core.project@1", in: { problems: "problems", ok: "ok" }, out: { problems: "r_problems", ok: "r_ok" } },
  },
};

const plan = (name: string) => ({ reply: `The project ${name}: Answer questions and Check a reply.`,
  assumptions: ["documents are pasted as text"], project: { name, summary: "Answers and checks replies." },
  agents: [ANSWERER, CHECKER],
  workflows: [{ name: "Answer questions", purpose: "Answer from the documents.", workflow: answerGraph },
    { name: "Check a reply", purpose: "Check a draft reply.", workflow: checkGraph }] });
const QUESTIONS = block({ reply: "I can build that. You paste the documents when you run it.",
  questions: [{ question: "Who checks the reply?", choices: ["Another agent", "Me"], multiple: false },
    { question: "What should the answer include?", choices: ["Sources", "A summary"], multiple: true }], ready: false });
const NEEDS = "Answer customer questions from our documents, and check draft replies before they are sent.";
const agentMsgs = (pa: Locator) => pa.locator('[data-testid="as-pa-msg"][data-role="agent"]');

async function open(panel: Locator) {
  await panel.getByTestId("as-project-agent").click();
  const pa = panel.getByTestId("as-pa");
  await expect(pa).toHaveAttribute("data-state", "choose");
  return pa;
}
/** Choose the agent CLI of the next conversation for this action (over the Studio agent preferences). */
async function pickAgent(pa: Locator, provider = "opencode") {
  await pa.getByTestId("agent-picker-button").click();
  await pa.getByTestId("agent-picker-edit-provider").selectOption(provider);
  await pa.page().keyboard.press("Escape");
  await expect(pa.getByTestId("agent-picker-popover")).toHaveCount(0);
}
async function startThread(pa: Locator) {
  await pickAgent(pa);
  await pa.getByTestId("as-pa-start").click();
  await expect(pa).toHaveAttribute("data-state", "ready");
}
async function answered(pa: Locator, n: number) {
  await expect(agentMsgs(pa)).toHaveCount(n, { timeout: 30000 });
  await expect(pa).toHaveAttribute("data-state", /ready|created/, { timeout: 30000 });
  return agentMsgs(pa).last();
}

test("a project is planned from requirements and answers sent with Plan project, fixed, then created; its other plan closes", async ({ page, request }) => {
  const { errs } = await login(page);
  const { panel, view } = await newStore(page, "projagent1");
  const button = panel.getByTestId("as-project-agent");
  await expect(button.locator("span")).toHaveText(["New Project", "Agent"]);
  const pa = await open(panel);
  await expect(pa.getByTestId("agent-picker")).toHaveAttribute("data-feature", "studio");
  await startThread(pa);

  // requirements: questions with choices come back
  await request.post("/e2e/agent-replies", { data: [QUESTIONS] });
  await pa.getByTestId("as-pa-text").fill(NEEDS);
  await pa.getByTestId("as-pa-discuss").click();
  const first = await answered(pa, 1);
  await expect(first.getByTestId("as-pa-answered-with").getByTestId("agent-receipt-provider")).toHaveText("opencode");
  const qs = pa.getByTestId("as-pa-questions");
  await expect(qs.locator('[data-question="q1"] input[type=radio]')).toHaveCount(2);
  await expect(qs.locator('[data-question="q2"] input[type=checkbox]')).toHaveCount(2);

  // answers chosen and typed, words in the message box, then the main Plan project: everything is sent. The agent's
  // plan stays wrong (two workflows of one name), so it is kept with its problems and Fix is offered.
  const dup = plan("Support desk");
  dup.workflows[1].name = "Answer questions";
  await request.post("/e2e/agent-replies", { data: [block(dup), block(dup), block(dup)] });
  await qs.locator('[data-question="q1"] [data-choice="Another agent"]').check();
  await qs.locator('[data-question="q2"] [data-choice="Sources"]').check();
  await qs.locator('[data-question="q2"] [data-testid="as-pa-custom"]').fill("the date");
  await pa.getByTestId("as-pa-text").fill("Keep answers short.");
  await expect(pa.getByTestId("as-pa-with-answers")).toHaveText("with your 2 answers");
  await pa.getByTestId("as-pa-propose").click();
  let a = await answered(pa, 2);
  const mine = pa.locator('[data-testid="as-pa-msg"][data-role="author"]').last();
  await expect(mine).toContainText("Who checks the reply? → Another agent");
  await expect(mine).toContainText("Sources; the date");
  await expect(mine).toContainText("Keep answers short.");
  await expect(pa.getByTestId("as-pa-questions")).toHaveCount(0); // answered questions are no longer asked
  await expect(a.getByTestId("as-pa-unrealised")).toContainText("listed twice");
  await a.getByTestId("as-pa-fix").click();
  await expect(pa.getByTestId("as-pa-text")).toHaveValue(/Fix these problems.*listed twice/);

  // the fix: a valid plan; the older answer no longer offers Fix (the agent would not see that design)
  await request.post("/e2e/agent-replies", { data: [block(plan("Support desk"))] });
  await pa.getByTestId("as-pa-propose").click();
  a = await answered(pa, 3);
  await expect(a.getByTestId("as-pa-plan")).toHaveAttribute("data-valid", "true");
  await expect(pa.getByTestId("as-pa-fix")).toHaveCount(0);
  await expect(a.getByTestId("as-pa-workflow")).toHaveCount(2);

  // a second plan: both are open and can be created until one is
  await request.post("/e2e/agent-replies", { data: [block(plan("Support desk two"))] });
  await pa.getByTestId("as-pa-text").fill("Another take, please.");
  await pa.getByTestId("as-pa-propose").click();
  a = await answered(pa, 4);
  await expect(pa.getByTestId("as-pa-create")).toHaveCount(2);
  await expect(panel.getByTestId("as-picker-project").locator("option[data-name]")).toHaveCount(0); // nothing made yet

  // create the newest: it opens on its first workflow; the earlier plan is closed
  await a.getByTestId("as-pa-agents-model").selectOption("local");
  await a.getByTestId("as-pa-create").click();
  await expect(pa).toHaveCount(0);
  await expect(view).toHaveAttribute("data-project", /.+/);
  await expect(panel.getByTestId("as-picker-project").locator('option[data-name="Support desk two"]')).toHaveCount(1);
  await expect(view.getByTestId("as-workflow").first().getByTestId("as-title")).toHaveText("Answer questions");

  // The generated draft has its own Designer discussion, separate from the project brief.
  const workflow = view.getByTestId("as-workflow").first();
  await workflow.getByTestId("as-d-discuss").click();
  const discussion = workflow.getByTestId("as-dc");
  await expect(discussion.getByTestId("as-dc-msg")).toHaveCount(0);
  await request.post("/e2e/agent-replies", { data: [block({ reply: "The Answerer reads pasted documents." })] });
  await discussion.getByTestId("chat-input").fill("What does the Answerer read?");
  await discussion.getByTestId("chat-send").click();
  await expect(discussion.getByTestId("as-dc-msg").last()).toContainText("The Answerer reads pasted documents.", { timeout: 15000 });

  // the conversation is kept and names its project; opened again, no plan of it offers Create or Fix
  await open(panel);
  const row = pa.getByTestId("as-pa-thread");
  await expect(row).toHaveAttribute("data-project", /.+/);
  await expect(pa.getByTestId("as-pa-thread-info")).toContainText("8 messages, project created");
  await row.click();
  await expect(pa).toHaveAttribute("data-state", "created");
  await expect(pa.getByTestId("as-pa-create")).toHaveCount(0);
  await expect(pa.getByTestId("as-pa-fix")).toHaveCount(0);
  await expect(agentMsgs(pa).nth(2).getByTestId("as-pa-closed")).toHaveText("Not used: another plan of this conversation was created.");
  expect(errs).toEqual([]);
});

test("lost start and turn responses retry the original requests, then identical new messages get fresh IDs", async ({ page, request }) => {
  const { call } = await login(page);
  const { panel } = await newStore(page, "projagentretry");
  const pa = await open(panel);
  const starts: string[] = [], turns: string[] = [];
  for (const [pattern, ids] of [["**/planner/threads", starts], ["**/planner/threads/*/messages", turns]] as const) {
    await page.route(pattern, async route => {
      ids.push(route.request().postDataJSON().requestId);
      const response = await route.fetch();
      if (ids.length === 1 || ids.length === 3) await route.fulfill({ status: 502, json: { error: { code: "lost", message: "Lost reply" } } });
      else await route.fulfill({ response });
    });
  }
  await pickAgent(pa);
  await pa.getByTestId("as-pa-start").click();
  await expect(pa.getByTestId("as-pa-error")).toContainText("Lost reply");
  await pa.getByTestId("as-pa-start").click();
  await expect(pa).toHaveAttribute("data-state", "ready");
  expect(starts).toEqual([starts[0], starts[0]]);
  await request.post("/e2e/agent-replies", { data: [QUESTIONS, block({ reply: "Second turn." }), block({ reply: "Third turn." })] });
  await pa.getByTestId("as-pa-text").fill(NEEDS);
  await pa.getByTestId("as-pa-discuss").click();
  await expect(pa.getByTestId("as-pa-error")).toContainText("Lost reply");
  await pa.getByTestId("as-pa-discuss").click();
  await answered(pa, 1);
  expect(turns).toEqual([turns[0], turns[0]]);
  await pa.getByTestId("as-pa-text").fill(NEEDS);
  await pa.getByTestId("as-pa-discuss").click();
  await expect(pa.getByTestId("as-pa-error")).toContainText("Lost reply");
  await pa.getByTestId("as-pa-new").click();
  // the choice was for the started conversation: a second one starts from the preferences again
  await pa.getByTestId("agent-picker-button").click();
  await expect(pa.getByTestId("agent-picker-reset")).toHaveCount(0);
  await expect(pa.getByTestId("agent-picker-edit-provider")).toHaveValue("__inherit");
  await pa.page().keyboard.press("Escape");
  await pa.getByTestId("as-pa-thread").click();
  await expect(await answered(pa, 2)).toContainText("Second turn.");
  expect(turns[2]).not.toBe(turns[0]);
  await pa.getByTestId("as-pa-text").fill(NEEDS);
  await pa.getByTestId("as-pa-discuss").click();
  await expect(await answered(pa, 3)).toContainText("Third turn.");
  expect(turns[3]).not.toBe(turns[2]);
  const history = await call("GET", "/studio/stores/projagentretry/planner");
  expect(history.body.threads).toHaveLength(1);
  expect(history.body.threads[0].messages).toBe(6);
});

for (const leave of ["close", "switch"]) test(`a delayed create cannot navigate after planner ${leave}`, async ({ page, request }) => {
  const { call, errs } = await login(page);
  const store = `projagent${leave}`;
  const { panel, view } = await newStore(page, store);
  const pa = await open(panel);
  await startThread(pa);
  await request.post("/e2e/agent-replies", { data: [block(plan("Delayed project"))] });
  await pa.getByTestId("as-pa-text").fill(NEEDS);
  await pa.getByTestId("as-pa-propose").click();
  await answered(pa, 1);
  let release!: () => void, created!: (id: string) => void;
  const hold = new Promise<void>(resolve => { release = resolve; });
  const committed = new Promise<string>(resolve => { created = resolve; });
  await page.route("**/planner/messages/*/create", async route => {
    const response = await route.fetch();
    created((await response.json()).project);
    await hold;
    await route.fulfill({ response });
  });
  await pa.getByTestId("as-pa-create").click();
  const id = await committed;
  if (leave === "close") await pa.getByTestId("as-pa-close").click();
  else await panel.getByTestId("as-store").selectOption("default");
  await expect(pa).toHaveCount(0);
  const received = page.waitForResponse(response => response.url().endsWith("/create"));
  release();
  await received;
  if (leave === "close") {
    await expect(panel.getByTestId("as-picker-project").locator(`option[value="${id}"]`)).toHaveCount(1);
    const removed = await call("POST", `/studio/stores/${store}/projects/${id}/remove`, { confirm: id });
    expect(removed.status).toBe(200);
  } else {
    await expect(view).toHaveAttribute("data-store", "default");
    await expect(panel.getByTestId("as-project-new")).toBeEnabled();
  }
  await expect(view).toHaveAttribute("data-project", "");
  if (leave === "close") {
    await open(panel);
    await pa.getByTestId("as-pa-thread").click();
    await expect(pa.getByTestId("as-pa-done")).toContainText("project was removed");
    await expect(pa.getByTestId("as-pa-open")).toBeDisabled();
    await expect(pa.getByTestId("as-pa-open-plan")).toBeDisabled();
  }
  expect(errs).toEqual([]);
});

test("Ctrl+Enter in an answer sends the answers once, and the list of conversations follows", async ({ page, request }) => {
  const { errs } = await login(page);
  const { panel } = await newStore(page, "projagent2");
  const pa = await open(panel);
  await startThread(pa);
  await request.post("/e2e/agent-replies", { data: [QUESTIONS] });
  await pa.getByTestId("as-pa-text").fill(NEEDS);
  await pa.getByTestId("as-pa-text").press("Control+Enter");
  await answered(pa, 1);
  const posts: string[] = [];
  page.on("request", (r) => { if (r.method() === "POST" && r.url().endsWith("/messages")) posts.push(r.url()); });
  await request.post("/e2e/agent-replies", { data: [block({ reply: "Thanks.", questions: [], ready: true })] });
  const custom = pa.locator('[data-question="q1"] [data-testid="as-pa-custom"]');
  await custom.fill("A colleague");
  await custom.evaluate((el) => {
    for (let i = 0; i < 2; i++) el.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", ctrlKey: true, bubbles: true }));
  });
  await answered(pa, 2);
  await expect(pa.locator('[data-testid="as-pa-msg"][data-role="author"]').last()).toContainText("Who checks the reply? → A colleague");
  await expect(pa.getByTestId("as-pa-ready")).toBeVisible();
  expect(posts).toHaveLength(1);
  // keys do nothing while the agent answers or with nothing to send
  await pa.getByTestId("as-pa-text").press("Control+Enter");
  expect(posts).toHaveLength(1);
  await pa.getByTestId("as-pa-new").click();
  await expect(pa.getByTestId("as-pa-thread")).toHaveText(NEEDS.slice(0, 60) + "…");
  await expect(pa.getByTestId("as-pa-thread-info")).toContainText("4 messages");
  expect(errs).toEqual([]);
});

test("a late read never replaces the conversation the author chose; words typed while sending stay; failed reads of an answer are retried", async ({ page, request }) => {
  const { call, errs } = await login(page);
  const { panel } = await newStore(page, "projagent3");
  const old = await call("POST", "/studio/stores/projagent3/planner/threads", { provider: "opencode", model: "", requestId: "old-1" });
  expect(old.status).toBe(201);
  // the newest open conversation is resumed: hold that read until the author has started another one
  let release!: () => void;
  const held = new Promise<void>((r) => { release = r; });
  await page.route(`**/planner/threads/${old.body.thread}`, async (route) => { await held; await route.continue(); });
  const pa = await open(panel);
  await startThread(pa);
  const mine = await pa.getAttribute("data-thread");
  expect(mine).not.toBe(old.body.thread);
  release();
  await page.waitForTimeout(500);
  await expect(pa).toHaveAttribute("data-thread", mine!);
  await page.unroute(`**/planner/threads/${old.body.thread}`);

  // a slow send: words typed meanwhile stay in the box. Then the reads of the answer fail (the one right after the
  // send, and a Retry now): said, the draft kept, still waiting; once the server answers again it recovers by itself.
  let releasePost!: () => void;
  const posted = new Promise<void>((r) => { releasePost = r; });
  await page.route(`**/planner/threads/${mine}/messages`, async (route) => { await posted; await route.continue(); });
  let failing = true;
  await page.route(`**/planner/threads/${mine}`, async (route) => {
    if (failing) await route.fulfill({ status: 500, json: { error: { code: "boom", message: "boom" } } }); else await route.continue();
  });
  await request.post("/e2e/agent-replies", { data: [QUESTIONS] });
  const box = pa.getByTestId("as-pa-text");
  await box.fill(NEEDS);
  await pa.getByTestId("as-pa-discuss").click();
  await expect(pa.getByTestId("as-pa-discuss")).toBeDisabled();
  await box.fill("A draft typed while sending");
  releasePost();
  await expect(pa.getByTestId("as-pa-poll-failed")).toBeVisible();
  await expect(pa).toHaveAttribute("data-state", "answering");
  await expect(box).toHaveValue("A draft typed while sending");
  const failed = page.waitForResponse((r) => r.url().endsWith(`/planner/threads/${mine}`) && r.status() === 500);
  await pa.getByTestId("as-pa-poll-retry").click();
  await failed;
  await expect(pa.getByTestId("as-pa-poll-failed")).toBeVisible();
  await expect(pa).toHaveAttribute("data-state", "answering");
  await expect(box).toHaveValue("A draft typed while sending");
  await expect(pa.getByTestId("as-pa-msg")).toHaveCount(0); // the shown thread is still the one before the send
  failing = false;
  await answered(pa, 1);
  await expect(pa.getByTestId("as-pa-poll-failed")).toHaveCount(0);
  await expect(pa.getByTestId("as-pa-questions")).toBeVisible();
  await expect(pa.locator('[data-testid="as-pa-msg"][data-role="author"]')).toContainText(NEEDS);
  await expect(box).toHaveValue("A draft typed while sending");
  expect(errs).toEqual([]);
});

test("a project created while Task Forces edits are unsaved is shown as created even when opening it is declined", async ({ page, request }) => {
  const { errs } = await login(page);
  const { panel, view } = await newStore(page, `projagent-keep-${Date.now().toString(36)}`);
  await panel.getByTestId("as-project-new").click();
  await panel.getByTestId("as-new-project").fill("Current");
  await panel.getByTestId("as-new-project-go").click();
  await expect(view.getByTestId("as-workflow").getByTestId("as-title")).toHaveText("Current");
  const current = await view.getAttribute("data-project");
  await view.getByTestId("as-tab-forces").click();
  await view.getByTestId("tf-tab-library").click();
  await view.getByTestId("tf-template-add").click();
  await expect(view.getByTestId("tf-dirty")).toBeVisible();

  const pa = await open(panel);
  await startThread(pa);
  await request.post("/e2e/agent-replies", { data: [block(plan("Planned desk"))] });
  await pa.getByTestId("as-pa-text").fill(NEEDS);
  await pa.getByTestId("as-pa-propose").click();
  const a = await answered(pa, 1);
  await a.getByTestId("as-pa-agents-model").selectOption("local");
  await a.getByTestId("as-pa-create").click();
  await expect(page.getByTestId("confirm-dialog")).toBeVisible();
  await page.getByTestId("confirm-cancel").click();

  // the project exists and the conversation says so; the open project and its unsaved edits stay
  await expect(pa).toHaveAttribute("data-state", "created");
  await expect(pa.getByTestId("as-pa-create")).toHaveCount(0);
  await expect(panel.getByTestId("as-picker-project").locator('option[data-name="Planned desk"]')).toHaveCount(1);
  await expect(panel.getByTestId("as-msg")).toContainText("Planned desk created");
  await expect(view).toHaveAttribute("data-project", current!);
  await expect(view.getByTestId("tf-dirty")).toBeVisible();

  // opening it later still asks, then opens it
  await pa.getByTestId("as-pa-open").click();
  await page.getByTestId("confirm-ok").click();
  await expect(view.getByTestId("as-designer-slot")).toBeVisible();
  await expect(view.getByTestId("as-workflow").first().getByTestId("as-title")).toHaveText("Answer questions");
  expect(errs).toEqual([]);
});

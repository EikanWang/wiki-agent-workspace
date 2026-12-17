/** Build the five-role reading workflow from a blank Project. No imported graph, generated routing or API writes. */
import { expect, test, type Locator } from "@playwright/test";
import { readFileSync, writeFileSync } from "node:fs";
import { components, create, input, login, newStore, rename, selectNode, stencil } from "./agentstudio_helpers";

// Live validation is opt-in; never include private questions or wiki text in the suite or a trace.
const liveCase = process.env.WAW_REAL_AGENT && process.env.READER_CASE_FILE;
const sample: { question: string; evidence: string; model: string } | undefined = liveCase
  ? JSON.parse(readFileSync(liveCase, "utf8")) : undefined;
test.use({ viewport: { width: 1680, height: 1100 }, ...(sample ? { trace: "off" as const } : {}) });

async function agent(wf: Locator, name: string, instructions: string, bindings: Record<string, string>, review = false) {
  await wf.getByTestId("ncv-new-agent").click();
  const form = wf.getByTestId("as-d-agent-edit");
  await expect(form.getByTestId("as-d-agent-name")).toHaveValue(/^Agent( \d+)?$/);
  await form.getByTestId("as-d-agent-name").fill(name);
  await form.getByTestId("as-d-agent-instructions").fill(instructions);
  if (sample) {
    await form.getByTestId("as-d-agent-model").selectOption("__live");
    await form.getByTestId("as-d-agent-live-provider").selectOption("opencode");
    await form.getByTestId("as-d-agent-live-model").fill(sample.model);
  }
  for (const port of Object.keys(bindings)) {
    await form.getByTestId("as-agent-inputs-name").fill(port);
    await form.getByTestId("as-agent-inputs-type").selectOption("Text");
    await form.getByTestId("as-agent-inputs-add").click();
  }
  if (review) {
    await form.getByTestId("as-agent-outcome-name").fill("revise");
    await form.getByTestId("as-agent-outcome-add").click();
  }
  await form.getByTestId("as-d-agent-apply").click();
  await expect(form).toHaveAttribute("data-dirty", "false");
  await expect(form.getByTestId("as-d-agent-name")).toHaveValue(name);
  if (sample) await expect(form.getByTestId("as-d-agent-live-now")).toContainText(sample.model);
  if (await wf.getByTestId("ncv-name").inputValue() !== name) await rename(wf, "ncv-name", name);
  for (const [port, data] of Object.entries(bindings)) await wf.getByTestId(`ncv-in-${port}`).selectOption(data);
  const out = await wf.getByTestId("ncv-out-result").inputValue();
  expect(out).toBeTruthy();
  return out;
}

async function route(wf: Locator, kind: string, target: string, outcome = "done") {
  await wf.getByTestId(`ncv-route-kind-${outcome}`).selectOption(kind);
  await wf.getByTestId(`ncv-route-target-${outcome}`).selectOption(target);
}

async function finish(wf: Locator, answer: string, stage?: string) {
  await stencil(wf, "core.text-end@1").click();
  await wf.getByTestId("ncv-in-text").selectOption(answer);
  if (stage) {
    const end = await wf.getByTestId("ncv-name").inputValue();
    await selectNode(wf, stage);
    for (const reason of ["approved", "budget_exhausted"]) await wf.getByTestId(`ncv-exit-next-${reason}`).selectOption(end);
  }
  await wf.getByTestId("as-d-validate").click();
  await expect(wf.getByTestId("as-design-bar").getByTestId("as-msg")).toHaveText("valid");
  await wf.getByTestId("as-d-freeze").click();
  await expect(wf).toHaveAttribute("data-draft", "false");
}

async function reviewLoop(view: Locator, stage: string, author: string, critic: string, product: string, sources: Record<string, string>) {
  const wf = await create(view, "workflow", stage);
  for (const port of Object.keys(sources)) await input(wf, port, "Text");
  await stencil(wf, "loop").click();
  await rename(wf, "ncv-name", stage);
  await wf.getByTestId("ncv-loop-max").fill("3");
  await wf.getByTestId("ncv-slots").getByTestId("ncv-new-type").selectOption("Text");
  await wf.getByTestId("ncv-slot-new").fill("feedback");
  await wf.getByTestId("ncv-slot-add").click();
  await wf.getByTestId("ncv-slot-initial-feedback").selectOption("question");
  const feedback = await wf.getByTestId("ncv-slot-current-feedback").inputValue();
  await wf.getByTestId("ncv-results").getByTestId("ncv-new-type").selectOption("Text");
  await wf.getByTestId("ncv-result-new").fill(product);
  await wf.getByTestId("ncv-result-add").click();
  await wf.getByTestId("ncv-exit-new").fill("approved");
  await wf.getByTestId("ncv-exit-add").click();
  await wf.getByTestId("ncv-place-scope").selectOption(stage);
  const proposal = await agent(wf, author, author === "Researcher"
    ? "Find relevant facts in the supplied sources, with exact citations. Evaluate each requested case independently. Label deductions and conflicting claims. Address any feedback."
    : "Write a clear answer based on the research and evidence. Distinguish inference and cite sources. Address feedback.",
  { ...sources, feedback });
  const report = await agent(wf, critic, "Check each claim against the source text and question. Compare every explicit inclusion with exclusions such as 'only' in other sources. Use done for a supported answer, revise for errors, omitted conflicts, or unlabeled inferences, including in the opening sentence. Check each requested case separately. Include the proposal and any corrections in your report.",
    { ...sources, proposal }, true);
  await route(wf, "exit", "approved");
  await route(wf, "repeat", author, "revise");
  await selectNode(wf, `${stage}/${author}`);
  await route(wf, "node", critic);
  await selectNode(wf, stage);
  await wf.getByTestId(`ncv-slot-feedback-feedback-${author}`).selectOption(report);
  await wf.getByTestId(`ncv-publish-approved-${product}`).selectOption(report);
  await wf.getByTestId(`ncv-publish-budget_exhausted-${product}`).selectOption(report);
  await wf.getByTestId("ncv-place-scope").selectOption("");
  await finish(wf, product, stage);
}

async function placeCall(wf: Locator, stage: string, bindings: Record<string, string>) {
  await wf.locator(`[data-testid="ncv-def"][data-name="${stage}"]`).getByTestId("ncv-stencil").click();
  if (await wf.getByTestId("ncv-name").inputValue() !== stage) await rename(wf, "ncv-name", stage);
  for (const [port, data] of Object.entries(bindings)) await wf.getByTestId(`ncv-in-${port}`).selectOption(data);
  return wf.getByTestId("ncv-out-text").inputValue();
}

test("Projects: WIKI READER built with Data, Agent, review Loops and Text End from a blank project", async ({ page, request }, info) => {
  test.setTimeout(sample ? 2_100_000 : 120_000);
  page.setDefaultTimeout(10000);
  expect((await request.post("/e2e/reset-ui-state")).status()).toBe(200);
  const { errs, call } = await login(page);
  const store = `read-${Date.now().toString(36)}`;
  const { panel, view } = await newStore(page, store);
  await panel.getByTestId("as-project-new").click();
  await panel.getByTestId("as-new-project").fill("WIKI READER");
  await panel.getByTestId("as-new-project-go").click();
  const wf = view.getByTestId("as-workflow");
  await expect(wf.getByTestId("as-title")).toHaveText("WIKI READER");
  const sources = { question: "question", evidence: "evidence" };
  await reviewLoop(view, "Research", "Researcher", "ResearchReviewer", "findings", sources);
  await reviewLoop(view, "Writing", "Writer", "Reviewer1", "reviewed", { ...sources, findings: "findings" });
  await components(view);
  await view.locator('[data-testid="as-item"][data-kind="workflow"][data-name="WIKI READER"]').click();
  await expect(wf.getByTestId("as-title")).toHaveText("WIKI READER");
  await input(wf, "question", "Text");
  await input(wf, "evidence", "Text");
  const findings = await placeCall(wf, "Research", sources);
  const reviewed = await placeCall(wf, "Writing", { ...sources, findings });
  const answer = await agent(wf, "Lead", "Answer only the requested cases in under 250 words. Qualify inferences in the opening sentence itself. For each case distinguish direct evidence from inference. Compare the scope of each source's claims, especially restrictive wording like 'only', against other sources' explicit lists. Quote both sides of any conflict and leave it unresolved. Cite files and paragraph numbers. Omit review commentary.",
    { ...sources, findings, reviewed });
  await route(wf, "node", "End");
  for (const [stage, next] of [["Research", "Writing"], ["Writing", "Lead"]]) {
    await selectNode(wf, stage);
    await route(wf, "node", next, "completed");
  }
  await finish(wf, answer);
  if (sample) {
    const project = await view.getAttribute("data-project");
    const bundle = await call("GET", `/studio/stores/${store}/projects/${project}/export`);
    expect(bundle.status).toBe(200);
    writeFileSync(info.outputPath("project.json"), JSON.stringify(bundle.body), { mode: 0o600 });
  }
  await wf.getByTestId("as-d-run").click();
  const values = sample ? { question: sample.question, evidence: sample.evidence }
    : { question: "Where is the guide?", evidence: "Index.md § Guides: see Compiler.md" };
  for (const [port, value] of Object.entries(values)) await wf.locator(`[data-testid="as-run-input"][data-port="${port}"]`).fill(value);
  await wf.getByTestId("as-launch-go").click();
  const run = wf.getByTestId("as-run");
  await expect(run).toHaveAttribute("data-status", /^(completed|failed|blocked|cancelled)$/, { timeout: sample ? 2_000_000 : 20000 });
  await expect(run).toHaveAttribute("data-status", "completed");
  const body = await run.getByTestId("as-run-outputs").innerText();
  const answerText = JSON.parse(body).outputs.text;
  expect(typeof answerText).toBe("string");
  expect(answerText.trim().length).toBeGreaterThan(0);
  if (sample) {
    writeFileSync(info.outputPath("answer.json"), body, { mode: 0o600 });
    const id = await run.getAttribute("data-run");
    const result = await call("GET", `/studio/stores/${store}/runs/${id}`);
    expect(result.status).toBe(200);
    const { invocations, status, budget } = result.body;
    writeFileSync(info.outputPath("run.json"), JSON.stringify({ id, invocations, status, budget }), { mode: 0o600 });
    expect(invocations).toHaveLength(2);
    for (const child of invocations) expect(child.status).toBe("completed");
  } else {
    for (const text of ["Lead", "Writer", "Reviewer1", "Researcher", "ResearchReviewer", ...Object.values(values)]) {
      expect(answerText).toContain(text);
    }
    await page.getByTestId("activity-files").click();
    const guide = page.getByTestId("tree-file-docs/guide.md");
    if (!(await guide.count())) await page.locator(".tree-row.dir", { hasText: "docs" }).locator(".chev").click();
    await guide.click();
    await page.getByTestId("ask-whole-document").click();
    const picker = page.getByTestId("selection-popover").getByTestId("model-choice-provider");
    await picker.selectOption({ label: `▣ WIKI READER · ${store}` });
    await page.getByTestId("selection-question").fill("What does TorchDynamo capture?");
    await page.getByTestId("selection-send").click();
    const answer = page.locator('[data-testid="message-agent"][data-status="completed"]').filter({ hasText: "WIKI READER" });
    await expect(answer.getByTestId("msg-agent-system")).toContainText("Studio run", { timeout: 30000 });
    await expect(answer).toContainText("captures PyTorch operations");
    const target = (await answer.getByTestId("msg-agent-system").getAttribute("title"))!.split(" · ").pop()!;
    await answer.getByTestId("msg-open-run").click();
    await expect(page.getByTestId("as-run")).toHaveAttribute("data-run", target, { timeout: 15000 });
  }
  expect(errs).toEqual([]);
});

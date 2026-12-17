/** Gates A, B, D and E: Studio Teams. WIKI READER is a synthetic saved team, not
 * a shipped template. Only the provider CLIs are fake; the designer, jobs, wiki and run store are real. */
import { randomUUID } from "node:crypto";
import { expect, test, type Page, type TestInfo } from "@playwright/test";
import { login, newStore, openStudio, personalReady, reopenStudio, selectNode, stencil } from "./agentstudio_helpers";

test.use({ viewport: { width: 1366, height: 768 } });
test.skip(!!process.env.WAW_REAL_AGENT, "The reader baseline requires the fake-provider e2e server");

const instructions = "Read the guide. Cite the section and separate evidence from inference.";

async function savedReader(page: Page) {
  // Require the temporary server's test-only route before signing in or creating fixtures.
  const reset = await page.request.post("/e2e/reset-ui-state");
  expect(reset.status()).toBe(200);
  expect(await reset.json()).toHaveProperty("removed");
  const { call, errs } = await login(page);
  const tag = randomUUID().slice(0, 8);
  const name = `WIKI READER ${tag}`, skill = `cite-guide-${tag}`;
  const created = await call("POST", "/agent-system-skills", {
    name: skill, description: "Cite wiki evidence", instructions: "Include the file name and section heading.",
  });
  expect(created.status).toBe(201);
  const team = await call("POST", "/agent-systems", { template: "blank", name });
  expect(team.status).toBe(201);
  const path = `/agent-systems/${team.body.id}`;
  const saved = await call("PUT", path, {
    name, description: "Answer questions about the compiler guide using cited evidence.", entry: "reader",
    limits: { max_turns: 9, max_rounds: 2 },
    agents: [
      { id: "reader", name: "Reader", role: "Wiki researcher", instructions, provider: "opencode", model: "fake/alpha",
        read_only: true, skills: [created.body.skill.path], x: 35, y: 75 },
      { id: "checker", name: "Checker", role: "Evidence reviewer", instructions: "Check the citations against the guide.",
        provider: "codex", read_only: true, x: 315, y: 75 },
    ],
    edges: [{ source: "reader", target: "checker", kind: "review", note: "Check every answer" }],
  });
  expect(saved.status).toBe(200);
  const get = async (url: string) => {
    const r = await call("GET", url);
    expect(r.status).toBe(200);
    return r.body;
  };
  const design = async () => {
    const { id, name, description, entry, agents, edges, limits } = await get(path);
    return { id, name, description, entry, agents, edges, limits };
  };
  const open = async () => {
    await openStudio(page, "teams");
    await page.getByTestId("agentsys-item").filter({ hasText: name }).click();
    await expect(page.getByTestId("agentsys-name")).toHaveValue(name);
  };
  return { name, skill, path, open, design, get, call, original: await design(), errs };
}

async function capture(page: Page, info: TestInfo, state: string) {
  for (const width of [1366, 1024]) {
    await page.setViewportSize({ width, height: 768 });
    await page.screenshot({ path: info.outputPath(`${state}-${width}.png`) });
  }
}

test("WIKI READER: open a saved team, edit limits and instructions, preserve model, skill and review settings", async ({ page }, info) => {
  const team = await savedReader(page);
  await team.open();
  const view = page.getByTestId("agentsys-view");
  await expect(view.getByTestId("agentsys-entry")).toHaveValue("reader");
  await expect(view.getByLabel("Review rounds, at most")).toHaveValue("2");
  await expect(view.getByTestId("agentsys-max-turns")).toHaveValue("9");
  await view.getByTestId("agentsys-max-turns").fill("12");
  const reader = view.locator('[data-testid="agentsys-node"][data-agent="reader"]');
  await reader.click();
  const form = view.getByTestId("agentsys-agent-form");
  const prompt = form.getByTestId("agentsys-agent-instructions");
  await expect(prompt).toHaveValue(instructions);
  await expect(form.getByTestId("agentsys-agent-role")).toHaveValue("Wiki researcher");
  await expect(form.getByTestId("model-choice-provider")).toHaveValue("opencode");
  await expect(form.getByLabel("read only")).toBeChecked();
  await expect(form.getByLabel("web search")).not.toBeChecked();
  const edited = `${instructions} Include a short summary.`;
  await prompt.fill(edited);
  await expect(view.getByTestId("agentsys-save")).toHaveText("saved");
  const expected = structuredClone(team.original);
  expected.agents[0].instructions = edited;
  expected.limits.max_turns = 12;
  await expect.poll(team.design).toEqual(expected);
  await page.reload();
  await expect(page.getByTestId("as-section")).toHaveValue("teams");
  await expect(view.getByTestId("agentsys-name")).toHaveValue(team.name);
  await expect(view.getByTestId("agentsys-max-turns")).toHaveValue("12");
  await reader.click();
  await expect(prompt).toHaveValue(edited);
  await expect(form.getByTestId("model-choice-model")).toHaveValue("fake/alpha");
  await expect(form.getByLabel("read only")).toBeChecked();
  await capture(page, info, "saved-reader");
  await expect(form.locator(`[data-testid="agentsys-skill"][data-skill="${team.skill}"]`)).toBeChecked();
  await expect(await team.design()).toEqual(expected);
  expect(team.errs).toEqual([]);
});

// e2e shard split
test("WIKI READER: deploy, approve the review, reopen two distinct results and the original snapshot after reload", async ({ page }, info) => {
  const team = await savedReader(page);
  await team.open();
  const view = page.getByTestId("agentsys-view");
  await view.locator('[data-testid="agentsys-node"][data-agent="checker"]').click();
  await view.getByTestId("agentsys-agent-approval").check();
  await expect(view.getByTestId("agentsys-save")).toHaveText("saved");
  const configured = structuredClone(team.original);
  configured.agents[1].approval = true;
  await expect.poll(team.design).toEqual(configured);
  await view.getByTestId("agentsys-tab-runs").click();
  const result = view.getByTestId("agentsys-result"), rows = view.getByTestId("agentsys-run-item");
  const tasks = ["Summarize the Capture section of docs/guide.md", "Explain Lowering in docs/guide.md"];
  const ids: string[] = [];
  const results: string[] = [];
  for (const task of tasks) {
    await view.getByTestId("agentsys-task").fill(task);
    const started = page.waitForResponse((r) => r.request().method() === "POST" && r.url().endsWith(`${team.path}/runs`));
    await view.getByTestId("agentsys-run").click();
    const response = await started;
    expect(response.status()).toBe(201);
    const id = (await response.json()).id;
    ids.push(id);
    const pending = view.getByTestId("agentsys-waiting");
    await expect(pending).toContainText("Checker", { timeout: 30000 });
    await expect(view.getByTestId("agentsys-run-status")).toHaveText("waiting");
    await expect(result).toHaveCount(0);
    await pending.locator("summary").click();
    await expect(pending.locator("pre")).toContainText(task);
    if (ids.length === 1) await capture(page, info, "approval");
    await pending.getByTestId("agentsys-approve").click();
    await expect(view.getByTestId("agentsys-run-status")).toHaveText("completed", { timeout: 30000 });
    const run = await team.get(`/agent-runs/${id}`);
    expect(run.system.id).toBe(configured.id);
    expect(run.system.agents).toEqual(configured.agents);
    expect(run.result).toBe(run.steps[0].text);
    expect(run.result).toContain(task);
    results.push(run.result);
    await expect(result).toContainText(run.result);
  }
  expect(new Set(ids).size).toBe(2);
  expect(await team.design()).toEqual(configured);
  // Distinguish an immutable run snapshot from a graph reconstructed using today's team.
  await view.getByTestId("agentsys-tab-design").click();
  await view.locator('[data-testid="agentsys-node"][data-agent="checker"]').click();
  await view.getByTestId("agentsys-agent-name").fill("Citation editor");
  await expect(view.getByTestId("agentsys-save")).toHaveText("saved");
  configured.agents[1].name = "Citation editor";
  await expect.poll(team.design).toEqual(configured);
  await page.reload();
  await team.open();
  await expect(view.locator('[data-testid="agentsys-node"][data-agent="checker"]')).toContainText("Citation editor");
  await view.getByTestId("agentsys-tab-runs").click();
  await expect(rows).toHaveCount(2);
  for (const i of [0, 1]) {
    await rows.filter({ hasText: tasks[i] }).click();
    await expect(result).toContainText(results[i]);
    await expect(result).not.toContainText(tasks[1 - i]);
    const steps = view.getByTestId("agentsys-step");
    await expect(steps).toHaveCount(2);
    await expect(steps.first()).toHaveAttribute("data-agent", "reader");
    await expect(steps.last()).toHaveAttribute("data-kind", "review");
    await expect(steps.last()).toHaveAttribute("data-agent", "checker");
    await expect(steps.last()).toContainText("Checker");
    await expect(view.locator('[data-testid="agentsys-node"][data-agent="checker"]')).toContainText("Checker");
    await expect(steps.last()).toContainText(tasks[i]);
    if (!i) {
      await capture(page, info, "history");
      await steps.last().locator("summary").click();
      await steps.last().scrollIntoViewIfNeeded();
      await view.getByRole("button", { name: "Result", exact: true }).click();
      await expect(result).toBeInViewport({ ratio: 1 });
      await capture(page, info, "result");
    }
  }
  expect((await team.get(`${team.path}/runs`)).runs.map((r: { id: string }) => r.id)).toEqual([...ids].reverse());
  expect(await team.design()).toEqual(configured);
  expect(team.errs).toEqual([]);
});

// e2e shard split
test("WIKI READER: ask about the synthetic wiki and open the saved discussion answer's run", async ({ page }, info) => {
  const team = await savedReader(page);
  const guide = page.getByTestId("tree-file-docs/guide.md");
  if (!(await guide.count())) await page.locator(".tree-row.dir", { hasText: "docs" }).locator(".chev").click();
  await guide.click();
  await expect(page.getByTestId("markdown-body")).toContainText("TorchDynamo");
  await page.getByTestId("ask-whole-document").click();
  const picker = page.getByTestId("selection-popover").getByTestId("model-choice-provider");
  await picker.focus();
  await picker.selectOption({ label: `▣ ${team.name}` });
  const question = "What does TorchDynamo capture?";
  await page.getByTestId("selection-question").fill(question);
  await capture(page, info, "wiki-question");
  await page.getByTestId("selection-send").click();
  const answer = page.locator('[data-testid="message-agent"][data-status="completed"]').filter({ hasText: team.name });
  await expect(answer.getByTestId("msg-agent-system")).toContainText(team.name, { timeout: 30000 });
  await expect(answer).toContainText(question);
  await page.reload();
  await expect(answer).toContainText(question);
  await answer.getByTestId("msg-open-run").click();
  await expect(page.getByTestId("as-section")).toHaveValue("teams");
  await expect(page.getByTestId("agentsys-name")).toHaveValue(team.name);
  await expect(page.getByTestId("agentsys-run-discussion")).toContainText("docs/guide.md");
  await expect(page.getByTestId("agentsys-result")).toContainText(question);
  await expect(page.getByTestId("agentsys-run-item")).toContainText(question);
  const { runs } = await team.get(`${team.path}/runs`);
  expect(runs).toHaveLength(1);
  await expect(page.getByTestId("agentsys-run-view")).toHaveAttribute("data-run", runs[0].id);
  const run = await team.get(`/agent-runs/${runs[0].id}`);
  expect(run.discussion.document_path).toContain("docs/guide.md");
  expect(run.task).toContain(question);
  expect(run.task).toContain("docs/guide.md");
  expect(await team.design()).toEqual(team.original);
  expect(team.errs).toEqual([]);
});

// e2e shard split
test("WIKI READER: settings survive overlapping autosaves, workspace switches and reopening Studio", async ({ page }, info) => {
  const team = await savedReader(page);
  const teams = await inStudio(page, team);
  await teams.getByLabel("Find agent").selectOption("reader");
  const prompt = page.getByTestId("agentsys-agent-instructions");
  await expect(prompt).toHaveValue(instructions);
  await expect(teams.getByTestId("model-choice-model")).toHaveValue("fake/alpha");
  await expect(teams.locator(`[data-testid="agentsys-skill"][data-skill="${team.skill}"]`)).toBeChecked();
  // Hold the first real write while unmounting and reopening the team editor.
  let release!: () => void;
  const barrier = new Promise<void>((resolve) => { release = resolve; });
  await page.route(`**${team.path}`, async (route) => {
    if (route.request().method() === "PUT") await barrier;
    await route.continue();
  });
  const saving = page.waitForRequest((r) => r.method() === "PUT" && r.url().endsWith(team.path));
  await prompt.fill("First revision");
  await saving;
  const revised = "Cite the guide twice and verify both links.";
  await prompt.fill(revised);
  await openStudio(page, "workflows");
  await expect(teams).toHaveCount(0);
  await openStudio(page, "teams");
  release();
  await page.locator('[data-testid="agentsys-node"][data-agent="reader"]').click();
  await expect(prompt).toHaveValue(revised);
  await page.getByTestId("agentsys-agent-approval").check();
  await reopenStudio(page, "teams");
  await expect(teams.getByTestId("agentsys-name")).toHaveValue(team.name);
  await teams.getByLabel("Find agent").selectOption("reader");
  await expect(teams.getByTestId("agentsys-agent-approval")).toBeChecked();
  await expect(prompt).toHaveValue(revised);
  await prompt.scrollIntoViewIfNeeded();
  await capture(page, info, "teams-reader");
  const expected = structuredClone(team.original);
  Object.assign(expected.agents[0], { instructions: revised, approval: true });
  await page.reload();
  await expect(page.getByTestId("as-section")).toHaveValue("teams");
  await expect(teams.getByTestId("agentsys-name")).toHaveValue(team.name);
  expect(await team.design()).toEqual(expected);
  expect(team.errs).toEqual([]);
});

// e2e shard split
test("WIKI READER: create a team without a Studio store and reach distant nodes at narrow width", async ({ page }, info) => {
  const team = await savedReader(page);
  const writes: string[] = [];
  page.on("request", (r) => { if (r.url().includes("/api/v1/studio/") && r.method() !== "GET") writes.push(r.url()); });
  // Other shards can have initialized the default. Present a workspace that needs an update (never set up by
  // itself) on this page only.
  await page.route("**/studio/stores", (route) => route.fulfill({ json: { default: "unused", stores: [{ name: "unused", exists: true, ready: false, problem: "migration required" }] } }));
  await page.getByTestId("activity-agentstudio").click();
  await expect(page.getByTestId("as-setup")).toBeVisible();
  await page.getByRole("button", { name: /Open Teams/ }).click();
  const teams = page.getByTestId("as-teams");
  await expect(teams.getByTestId("agentsys-item").filter({ hasText: team.name })).toBeVisible();
  await capture(page, info, "teams-list");
  await teams.getByTestId("agentsys-template").selectOption("critic");
  await teams.getByTestId("agentsys-create").click();
  const title = teams.getByTestId("agentsys-name");
  await expect(title).toHaveValue("Writer and critic");
  const name = `Notes ${team.name.slice(-8)}`;
  await title.fill(name);
  await teams.getByTestId("agentsys-item").filter({ hasText: team.name }).click();
  await expect(title).toHaveValue(team.name);
  await teams.getByLabel("Find agent").selectOption("checker");
  const checker = teams.locator('[data-testid="agentsys-node"][data-agent="checker"]');
  await expect(checker).toBeInViewport({ ratio: 0.99 });
  // the graph fits its box: no part of the team is clipped and nothing needs scrolling
  const graph = teams.getByRole("region", { name: "Team graph" });
  await expect(graph).toHaveAttribute("data-fit", "true");
  expect(await graph.evaluate((el) => el.scrollWidth <= el.clientWidth && el.scrollHeight <= el.clientHeight)).toBe(true);
  await page.screenshot({ path: info.outputPath("teams-fit-1024.png") });
  await expect(teams.getByTestId("agentsys-agent-role")).toHaveValue("Evidence reviewer");
  await page.getByTestId("as-team-list").click();
  await expect(teams.getByTestId("agentsys-panel")).toHaveCount(0);
  await expect(checker).toBeInViewport({ ratio: 0.99 });
  await capture(page, info, "teams-graph");
  await reopenStudio(page, "teams");
  await expect(title).toHaveValue(team.name);
  // the folded list is remembered; the header button shows it again
  await expect(teams.getByTestId("agentsys-panel")).toHaveCount(0);
  await page.getByTestId("as-team-list").click();
  await page.getByTestId("agentsys-item").filter({ hasText: name }).click();
  await expect(page.getByTestId("agentsys-name")).toHaveValue(name);
  await expect(page.getByTestId("agentsys-tab-runs")).toBeVisible();
  expect(await team.design()).toEqual(team.original);
  expect(writes).toEqual([]);
  expect(team.errs).toEqual([]);
});

// e2e shard split
test("WIKI READER: project draft, selection and viewport survive Teams without a hidden team editor", async ({ page }, info) => {
  const team = await savedReader(page);
  await page.setViewportSize({ width: 1024, height: 768 });
  const { panel, view } = await newStore(page, `wiki-${team.name.slice(-8)}`);
  await panel.getByTestId("as-project-new").click();
  await panel.getByTestId("as-new-project").fill("Reading notes");
  await panel.getByTestId("as-new-project-go").click();
  const wf = view.getByTestId("as-workflow"), workspace = panel.getByTestId("as-section");
  await stencil(wf, "core.add@1").click();
  await selectNode(wf, "End");
  await wf.getByTestId("ncv-zoom-in").click();
  const viewport = () => wf.getByTestId("ncv-box").evaluate((e) => [e.scrollLeft, e.scrollTop, e.clientWidth, e.clientHeight]);
  const zoom = await wf.getByTestId("ncv-zoom").innerText();
  const before = await viewport();
  await workspace.selectOption("teams");
  await expect(wf).toBeHidden();
  await view.getByTestId("agentsys-item").filter({ hasText: team.name }).click();
  await view.getByTestId("agentsys-max-turns").fill("17");
  await workspace.selectOption("projects");
  await expect(page.getByTestId("agentsys-view")).toHaveCount(0);
  await expect(wf).toHaveAttribute("data-unsaved", "true");
  await expect(wf.getByTestId("as-d-undo")).toBeEnabled();
  await expect(wf.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "End");
  await expect(wf.getByTestId("ncv-zoom")).toHaveText(zoom);
  await expect.poll(viewport).toEqual(before);
  await page.screenshot({ path: info.outputPath("projects-return-1024.png") });
  await workspace.selectOption("teams");
  await expect(view.getByTestId("agentsys-max-turns")).toHaveValue("17");
  expect((await team.design()).limits.max_turns).toBe(17);
  expect(team.errs).toEqual([]);
});

// e2e shard split
test("WIKI READER: recover an invalid pending design after reopening Studio without replacing the saved record", async ({ page }) => {
  const team = await savedReader(page);
  const teams = await inStudio(page, team);
  await teams.getByTestId("agentsys-name").fill(""); // required by the real API
  await teams.getByTestId("agentsys-max-turns").fill("23");
  await reopenStudio(page, "teams");
  await expect(page.getByTestId("agentsys-save")).toContainText("Unsaved:");
  await expect(page.getByTestId("agentsys-max-turns")).toHaveValue("23");
  expect(await team.design()).toEqual(team.original);
  await page.getByTestId("agentsys-name").fill(team.name);
  await expect(page.getByTestId("agentsys-save")).toHaveText("saved");
  const expected = structuredClone(team.original);
  expected.limits.max_turns = 23;
  expect(await team.design()).toEqual(expected);
  expect(team.errs).toEqual([]);
});

type Reader = Awaited<ReturnType<typeof savedReader>>;
async function inStudio(page: Page, team: Reader) {
  await team.open();
  const teams = page.getByTestId("as-teams");
  await expect(teams).toBeVisible();
  return teams;
}
const row = (page: Page, id: string) => page.locator(`[data-testid="agentsys-run-item"][data-run="${id}"]`);
async function launch(page: Page, team: Reader, task: string) {
  await page.getByTestId("agentsys-task").fill(task);
  const started = page.waitForResponse((r) => r.request().method() === "POST" && r.url().endsWith(`${team.path}/runs`));
  await page.getByTestId("agentsys-run").click();
  const response = await started;
  expect(response.status()).toBe(201);
  const id: string = (await response.json()).id;
  await expect(page.getByTestId("agentsys-run-view")).toHaveAttribute("data-run", id);
  return id;
}
async function completed(page: Page, team: Reader, id: string, task: string) {
  await expect(page.getByTestId("agentsys-run-view")).toHaveAttribute("data-run", id);
  await expect(page.getByTestId("agentsys-run-status")).toHaveText("completed", { timeout: 30000 });
  const run = await team.get(`/agent-runs/${id}`);
  expect(run.result).toContain(task);
  expect(run.steps.map((s: { agent: string }) => s.agent)).toEqual(["reader", "checker"]);
  await expect(page.getByTestId("agentsys-result")).toContainText(run.result);
  return run;
}

// e2e shard split
test("WIKI READER: Studio launch drains overlapping edits once and history retains the snapshot after reload", async ({ page }, info) => {
  const team = await savedReader(page);
  await personalReady(team.call);
  const writes: string[] = [], launches: string[] = [];
  page.on("request", (r) => {
    if (r.method() !== "GET" && r.url().includes("/api/v1/studio/")) writes.push(r.url());
    if (r.method() === "POST" && r.url().endsWith(`${team.path}/runs`)) launches.push(r.url());
  });
  const teams = await inStudio(page, team);
  await expect(page.getByTestId("as-view")).toHaveAttribute("data-project", "");
  await teams.getByLabel("Find agent").selectOption("reader");
  const prompt = teams.getByTestId("agentsys-agent-instructions");
  let release!: () => void;
  const barrier = new Promise<void>((resolve) => { release = resolve; });
  await page.route(`**${team.path}`, async (route) => {
    if (route.request().method() === "PUT") await barrier;
    await route.continue();
  });
  const put = page.waitForRequest((r) => r.method() === "PUT" && r.url().endsWith(team.path));
  await prompt.fill("First version");
  await teams.getByTestId("agentsys-tab-runs").click();
  await put;
  const latest = "Cite the Capture heading and the page name.";
  await prompt.fill(latest);
  release();
  const task = "Read the Capture section of docs/guide.md";
  const input = teams.getByTestId("agentsys-task");
  await input.fill(task);
  await page.route(`**${team.path}/runs`, async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    const response = await route.fetch();
    await expect(teams.getByTestId("agentsys-run")).toBeDisabled();
    await route.fulfill({ response });
  });
  await input.evaluate((el) => {
    for (let i = 0; i < 2; i++) el.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", ctrlKey: true, bubbles: true }));
  });
  await expect(teams.getByTestId("agentsys-run-item")).toHaveCount(1);
  const id = (await team.get(`${team.path}/runs`)).runs[0].id;
  const run = await completed(page, team, id, task);
  const expected = structuredClone(team.original);
  expected.agents[0].instructions = latest;
  expect(run.system).toMatchObject(expected);
  await capture(page, info, "studio-completed");
  await teams.getByTestId("agentsys-tab-design").click();
  await teams.getByLabel("Find agent").selectOption("checker");
  await teams.getByTestId("agentsys-agent-name").fill("Updated reviewer");
  await expect(teams.getByTestId("agentsys-save")).toHaveText("saved");
  await page.reload();
  await team.open();
  await expect(page.locator('[data-agent="checker"][data-testid="agentsys-node"]')).toContainText("Updated reviewer");
  await page.getByTestId("agentsys-tab-runs").click();
  await row(page, id).click();
  expect((await completed(page, team, id, task)).system).toEqual(run.system);
  await expect(page.getByTestId("agentsys-step").last()).toContainText("Checker");
  expect(launches).toHaveLength(1);
  expect(writes).toEqual([]);
  expect(team.errs).toEqual([]);
});

// e2e shard split
test("WIKI READER: Studio history reopens two results and their frozen graphs in reverse order after reload", async ({ page }, info) => {
  const team = await savedReader(page);
  await team.open();
  await page.getByTestId("agentsys-tab-runs").click();
  const tasks = ["Explain Capture in the guide", "Summarize the Lowering section"];
  const ids: string[] = [];
  for (const task of tasks) {
    const id = await launch(page, team, task);
    ids.push(id);
    await completed(page, team, id, task);
  }
  await page.getByTestId("agentsys-tab-design").click();
  await page.locator('[data-agent="reader"][data-testid="agentsys-node"]').click();
  await page.getByTestId("agentsys-agent-name").fill("New reader");
  await expect(page.getByTestId("agentsys-save")).toHaveText("saved");
  await page.reload();
  const teams = await inStudio(page, team);
  await expect(teams.locator('[data-agent="reader"][data-testid="agentsys-node"]')).toContainText("New reader");
  await teams.getByTestId("agentsys-tab-runs").click();
  await expect(teams.getByTestId("agentsys-run-item")).toHaveCount(2);
  for (const i of [1, 0]) {
    await row(page, ids[i]).click();
    const run = await completed(page, team, ids[i], tasks[i]);
    expect(run.system).toMatchObject(team.original);
    await expect(teams.getByTestId("agentsys-result")).not.toContainText(tasks[1 - i]);
    await expect(teams.locator('[data-agent="reader"][data-testid="agentsys-node"]')).toContainText("Reader");
  }
  await page.getByTestId("as-section").selectOption("workflows");
  await page.getByTestId("as-section").selectOption("teams");
  await expect(teams.getByTestId("agentsys-run-view")).toHaveAttribute("data-run", ids[0]);
  const nav = teams.getByRole("navigation", { name: "Run navigation" });
  for (const width of [1366, 1024]) {
    await page.setViewportSize({ width, height: 768 });
    await expect(row(page, ids[0])).toBeInViewport({ ratio: 1 });
    await page.screenshot({ path: info.outputPath(`studio-history-${width}.png`) });
    await nav.getByRole("button", { name: "Result" }).click();
    await expect(teams.getByTestId("agentsys-result")).toBeInViewport({ ratio: 1 });
    await page.screenshot({ path: info.outputPath(`studio-result-${width}.png`) });
    await nav.getByRole("button", { name: "Steps" }).click();
    await expect(teams.getByTestId("agentsys-step").last()).toBeInViewport();
    await teams.getByTestId("agentsys-history").click();
    await nav.getByRole("button", { name: "Graph" }).click();
    await expect(teams.getByRole("region", { name: "Team graph" })).toBeFocused();
    await expect(teams.locator('[data-agent="checker"][data-testid="agentsys-node"]')).toBeInViewport({ ratio: 0.99 });
    await page.screenshot({ path: info.outputPath(`studio-graph-${width}.png`) });
    await teams.getByTestId("agentsys-history").click();
  }
  expect((await team.get(`${team.path}/runs`)).runs.map((r: { id: string }) => r.id)).toEqual([...ids].reverse());
  expect(team.errs).toEqual([]);
});

// e2e shard split
test("WIKI READER: waiting approval follows the same live run across workspaces and reopening Studio", async ({ page }, info) => {
  const team = await savedReader(page);
  const teams = await inStudio(page, team);
  await teams.getByLabel("Find agent").selectOption("checker");
  await teams.getByTestId("agentsys-agent-approval").check();
  await teams.getByTestId("agentsys-tab-runs").click();
  const task = "Check the guide citations before answering";
  const id = await launch(page, team, task);
  const waiting = page.getByTestId("agentsys-waiting");
  await expect(waiting).toContainText("Checker", { timeout: 30000 });
  await expect(row(page, id)).toHaveAttribute("data-status", "waiting");
  await openStudio(page, "projects");
  await expect(waiting).toHaveCount(0);
  await openStudio(page, "teams");
  await expect(page.getByTestId("agentsys-run-view")).toHaveAttribute("data-run", id);
  await expect(waiting).toContainText("Checker");
  await expect(page.getByTestId("agentsys-result")).toHaveCount(0);
  await reopenStudio(page, "teams");
  await teams.getByTestId("agentsys-tab-runs").click();
  await expect(teams.getByTestId("agentsys-run-view")).toHaveAttribute("data-run", id);
  await waiting.locator("summary").click();
  await expect(waiting.locator("pre")).toContainText(task);
  await waiting.locator("input").fill("Verify both references");
  for (const width of [1366, 1024]) {
    await page.setViewportSize({ width, height: 768 });
    await teams.getByRole("button", { name: /Approvals/ }).click();
    await expect(waiting.getByTestId("agentsys-approve")).toBeInViewport({ ratio: 1 });
    await page.screenshot({ path: info.outputPath(`studio-approval-${width}.png`) });
  }
  await waiting.getByTestId("agentsys-approve").click();
  const run = await completed(page, team, id, task);
  expect(run.system.agents[1].approval).toBe(true);
  expect((await team.get(`${team.path}/runs`)).runs).toHaveLength(1);
  await page.reload();
  await expect(teams.getByTestId("agentsys-name")).toHaveValue(team.name);
  await page.getByTestId("agentsys-tab-runs").click();
  expect((await completed(page, team, id, task)).result).toEqual(run.result);
  expect(team.errs).toEqual([]);
});

// e2e shard split
test("WIKI READER: refusal in Studio stops a pending approval after reload and records the reason", async ({ page }) => {
  const team = await savedReader(page);
  await team.open();
  const name = page.getByTestId("agentsys-name");
  await name.fill("");
  await page.getByTestId("agentsys-tab-runs").click();
  await expect(page.getByTestId("agentsys-save")).toContainText("Unsaved:");
  await expect(page.getByTestId("agentsys-run")).toHaveCount(0);
  await name.fill(team.name);
  await page.locator('[data-testid="agentsys-node"][data-agent="checker"]').click();
  await page.getByTestId("agentsys-agent-approval").check();
  await page.getByTestId("agentsys-tab-runs").click();
  const id = await launch(page, team, "Review the guide");
  await expect(page.getByTestId("agentsys-waiting")).toContainText("Checker", { timeout: 30000 });
  await page.reload();
  await expect(name).toHaveValue(team.name);
  const teams = await inStudio(page, team);
  await teams.getByTestId("agentsys-tab-runs").click();
  await expect(teams.getByTestId("agentsys-run-view")).toHaveAttribute("data-run", id);
  const waiting = teams.getByTestId("agentsys-waiting");
  const reason = "The section reference needs correction";
  await waiting.locator("input").fill(reason);
  await waiting.getByRole("button", { name: "Stop the run" }).click();
  await expect(teams.getByTestId("agentsys-run-status")).toHaveText("cancelled", { timeout: 30000 });
  await expect(teams.getByTestId("agentsys-run-error")).toContainText(reason);
  await expect(teams.getByTestId("agentsys-result")).toHaveCount(0);
  expect((await team.get(`${team.path}/runs`)).runs).toHaveLength(1);
  expect(team.errs).toEqual([]);
});

// e2e shard split
test("WIKI READER: blocked launch retains the task, corrected settings launch and Studio stops a live run", async ({ page }, info) => {
  const team = await savedReader(page);
  const teams = await inStudio(page, team);
  await teams.getByTestId("agentsys-tab-runs").click();
  const launches: string[] = [];
  page.on("request", (r) => { if (r.method() === "POST" && r.url().endsWith(`${team.path}/runs`)) launches.push(r.url()); });
  const task = "Check the guide [[sleep:30]]";
  await teams.getByTestId("agentsys-task").fill(task);
  await teams.getByTestId("agentsys-name").fill("");
  await teams.getByTestId("agentsys-run").click();
  await expect(teams.getByRole("alert")).toContainText("Run not started");
  await expect(teams.getByTestId("agentsys-task")).toHaveValue(task);
  expect(launches).toHaveLength(0);
  expect(await team.design()).toEqual(team.original);
  const name = `${team.name} revised`;
  await teams.getByTestId("agentsys-name").fill(name);
  const id = await launch(page, team, task);
  await expect(teams.getByTestId("agentsys-step").first()).toContainText("working");
  await expect(teams.getByTestId("agentsys-run-status")).toHaveText("running");
  await capture(page, info, "studio-live");
  await teams.getByTestId("agentsys-stop").click();
  await expect(teams.getByTestId("agentsys-run-status")).toHaveText("cancelled", { timeout: 30000 });
  await expect(teams.getByTestId("agentsys-result")).toHaveCount(0);
  expect((await team.get(`/agent-runs/${id}`)).system.name).toBe(name);
  await reopenStudio(page, "teams");
  await expect(teams.getByTestId("agentsys-name")).toHaveValue(name);
  await page.getByTestId("agentsys-item").filter({ hasText: name }).click();
  await page.getByTestId("agentsys-tab-runs").click();
  await expect(row(page, id)).toHaveAttribute("data-status", "cancelled");
  expect(launches).toHaveLength(1);
  expect(team.errs).toEqual([]);
});

// e2e shard split
test("WIKI READER: discussion link opens the exact older Studio run and history reopens its answer after reload", async ({ page }, info) => {
  const team = await savedReader(page);
  // The discussion target must override both the last Studio section and the newest run.
  await openStudio(page, "components");
  await expect(page.getByTestId("as-shared-library")).toBeVisible();
  await page.getByTestId("activity-files").click();
  await expect(page.getByTestId("as-view")).toBeHidden();
  const guide = page.getByTestId("tree-file-docs/guide.md");
  if (!(await guide.count())) await page.locator(".tree-row.dir", { hasText: "docs" }).locator(".chev").click();
  await guide.click();
  await expect(page.getByTestId("markdown-body")).toContainText("TorchDynamo");
  await page.getByTestId("ask-whole-document").click();
  await page.getByTestId("selection-popover").getByTestId("model-choice-provider").selectOption({ label: `▣ ${team.name}` });
  const question = "Which guide section explains TorchDynamo capture?";
  await page.getByTestId("selection-question").fill(question);
  await page.getByTestId("selection-send").click();
  const answer = page.locator('[data-testid="message-agent"][data-status="completed"]').filter({ hasText: team.name });
  await expect(answer).toContainText(question, { timeout: 30000 });
  const { runs } = await team.get(`${team.path}/runs`);
  expect(runs).toHaveLength(1);
  const id = runs[0].id;
  // A discussion link must take priority even when it isn't the newest history entry.
  const later = await team.call("POST", `${team.path}/runs`, { task: "Check the appendix separately" });
  expect(later.status).toBe(201);
  await expect.poll(async () => (await team.get(`/agent-runs/${later.body.id}`)).status, { timeout: 30000 }).toBe("completed");
  await page.reload();
  await answer.getByTestId("msg-open-run").click();
  await expect(page.getByTestId("activity-agentstudio")).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByTestId("as-section")).toHaveValue("teams");
  await expect(row(page, id)).toHaveClass(/selected/);
  await expect(page.getByTestId("agentsys-run-view")).toHaveAttribute("data-run", id);
  await expect(page.getByTestId("agentsys-result")).toContainText(question);
  const original = await page.getByTestId("agentsys-result").innerText();
  await page.reload();
  await expect(page.getByTestId("as-section")).toHaveValue("teams");
  await expect(page.getByTestId("agentsys-name")).toHaveValue(team.name);
  const teams = page.getByTestId("as-teams");
  await teams.getByTestId("agentsys-tab-runs").click();
  await row(page, id).click();
  await expect(teams.getByTestId("agentsys-run-view")).toHaveAttribute("data-run", id);
  await expect(teams.getByTestId("agentsys-run-discussion")).toContainText("docs/guide.md");
  await expect(teams.getByTestId("agentsys-result")).toHaveText(original, { useInnerText: true });
  await teams.getByTestId("agentsys-run-discussion").scrollIntoViewIfNeeded();
  await capture(page, info, "studio-discussion");
  expect((await team.get(`${team.path}/runs`)).runs.map((r: { id: string }) => r.id)).toEqual([later.body.id, id]);
  expect(team.errs).toEqual([]);
});

// e2e shard split
test("WIKI READER: deleted Studio selection falls back to remaining history then to an empty list", async ({ page, browser, baseURL }) => {
  const team = await savedReader(page);
  const teams = await inStudio(page, team);
  await teams.getByTestId("agentsys-tab-runs").click();
  const ids: string[] = [];
  for (const task of ["First answer", "Second answer"]) {
    const id = await launch(page, team, task);
    await completed(page, team, id, task);
    ids.push(id);
  }
  const other = await browser.newPage({ baseURL });
  try {
    const { errs } = await login(other);
    await openStudio(other, "teams");
    await other.getByTestId("agentsys-item").filter({ hasText: team.name }).click();
    await other.getByTestId("agentsys-tab-runs").click();
    const missing: string[] = [];
    page.on("response", (r) => { if (r.url().includes("/agent-runs/") && r.status() === 404) missing.push(r.url()); });
    for (const id of ids.reverse()) {
      await expect(teams.getByTestId("agentsys-run-view")).toHaveAttribute("data-run", id);
      await page.getByTestId("as-section").selectOption("projects");
      await row(other, id).click();
      await expect(other.getByTestId("agentsys-run-view")).toHaveAttribute("data-run", id);
      await other.getByRole("button", { name: "Delete the run" }).click();
      await expect(row(other, id)).toHaveCount(0);
      await page.getByTestId("as-section").selectOption("teams");
      await expect(teams.getByTestId("agentsys-runs")).toBeVisible();
      if (id === ids[0]) await expect(teams.getByTestId("agentsys-result")).toContainText("First answer");
    }
    await expect(teams.getByTestId("agentsys-run-list")).toHaveText("No run yet.");
    await expect(teams.getByTestId("agentsys-run-view")).toHaveCount(0);
    await expect(teams.getByRole("alert")).toHaveCount(0);
    expect(missing).toEqual([]);
    expect(errs).toEqual([]);
  } finally { await other.close(); }
  expect(team.errs).toEqual([]);
});

// e2e shard split
test("WIKI READER: folded history remains accessible after reopening Studio and a late list cannot undo a launch", async ({ page }) => {
  const team = await savedReader(page);
  const teams = await inStudio(page, team);
  await teams.getByTestId("agentsys-tab-runs").click();
  const first = await launch(page, team, "Older answer");
  await completed(page, team, first, "Older answer");
  await page.getByTestId("as-section").selectOption("projects");
  let release!: () => void, captured!: () => void;
  const barrier = new Promise<void>((resolve) => { release = resolve; });
  const ready = new Promise<void>((resolve) => { captured = resolve; });
  await page.route(`**${team.path}/runs`, async (route) => {
    const response = await route.fetch();
    captured();
    await barrier;
    await route.fulfill({ response });
  }, { times: 1 });
  await page.getByTestId("as-section").selectOption("teams");
  await ready;
  const second = await launch(page, team, "Newer answer");
  release();
  await completed(page, team, second, "Newer answer");
  await row(page, first).click();
  await completed(page, team, first, "Older answer");
  await teams.getByTestId("agentsys-history").click();
  await expect(teams.getByTestId("agentsys-run-list")).toHaveCount(0);
  await reopenStudio(page, "teams");
  await page.getByTestId("agentsys-tab-runs").click();
  const show = teams.getByRole("button", { name: "Show history" });
  await expect(show).toBeInViewport();
  await show.click();
  await row(page, first).click();
  await completed(page, team, first, "Older answer");
  await expect(page.getByTestId("agentsys-run-item")).toHaveCount(2);
  expect(team.errs).toEqual([]);
});

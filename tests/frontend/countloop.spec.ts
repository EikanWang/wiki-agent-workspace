/** The schema-2 workflow editor, authoring from nothing (requirements V7, Engine CFG-02 and CAN-12): a new workflow is
 * an unpublished draft until its graph is valid; the count loop is drawn on the canvas with the test-only release
 * `test@1` (tests/frontend/start_server.py registers it), saved as revisions and run with typed inputs; and the two
 * shipped schema-2 workflows keep their definition when they are only moved and exported.
 *
 * Everything is done through the editor. The API is used to clean up before a test (the database outlives a test)
 * and to confirm what the editor stored. */
import { expect, test, type Locator, type Page } from "@playwright/test";
import { openStudio } from "./agentstudio_helpers";
import fs from "fs";
import path from "path";

const TOKEN = "test-access-token-0123456789abcdef";
const TEMPLATES = path.join(__dirname, "..", "..", "backend", "app", "workflows", "templates");

test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

type Call = (method: string, url: string, body?: unknown) => Promise<{ status: number; body: any }>;
interface Ctx { view: Locator; call: Call; errs: string[]; /** The next browser dialog whose text has `text` is accepted (any other dialog fails the test). */ accept: (text: string) => void }

/** Log in and show Studio Workflows; the workflows named are deleted first (with their drafts). */
async function open(page: Page, ...clean: string[]): Promise<Ctx> {
  const errs: string[] = [];
  const expected: string[] = [];
  page.on("pageerror", (e) => errs.push(String(e)));
  page.on("dialog", (d) => {
    const i = expected.findIndex((t) => d.message().includes(t));
    if (i < 0) { errs.push(`a browser dialog opened: ${d.message()}`); void d.dismiss(); return; }
    expected.splice(i, 1);
    void d.accept();
  });
  await page.goto("/");
  await page.getByTestId("login-token").fill(TOKEN);
  await page.getByTestId("login-token").press("Enter");
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  const call: Call = (method, url, body) => page.evaluate(async ([method, url, body]) => {
    const csrf = (await (await fetch("/api/v1/bootstrap")).json()).csrf_token;
    const r = await fetch(`/api/v1${url}`, { method, headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
    return { status: r.status, body: await r.json().catch(() => null) };
  }, [method, url, body] as const);
  for (const id of clean) {
    await call("DELETE", `/workflows/${id}`);
    await call("DELETE", `/workflows/${id}/draft`);
  }
  await openStudio(page, "workflows");
  await expect(page.getByTestId("wf-list")).toBeVisible();
  return { view: page.getByTestId("wf-view"), call, errs, accept: (text) => { expected.push(text); } };
}

const item = (page: Page, id: string) => page.locator(`[data-testid="wf-item"][data-wf="${id}"]`);
const box = (view: Locator, key: string) => view.locator(`[data-testid="wf-canvas"] [data-testid="wf-node"][data-node="${key}"]`);
/** Select a node on the design canvas (a loop by its header: its body is covered by its nodes). */
const pick = (view: Locator, key: string) => box(view, key).locator("> rect").click({ position: { x: 60, y: 8 }, force: true });
const none = (view: Locator) => view.getByTestId("wf-canvas").click({ position: { x: 5, y: 5 } });
const add = (view: Locator, what: string) => view.getByTestId("wf-add-node").selectOption(what);

/** Draw the route of `outcome` of the selected node: to the next node, to a repeat destination or to a loop exit. */
async function route(page: Page, outcome: string, kind: "node" | "repeat" | "exit", target: string) {
  const row = page.locator(`[data-testid="wf-route"][data-outcome="${outcome}"]`);
  await row.getByLabel(`Route kind for ${outcome}`).selectOption(kind);
  await row.getByTestId("wf-route-target").selectOption(target);
}

async function newWorkflow(page: Page, id: string, release: string) {
  await page.getByTestId("wf-new").click();
  await page.getByTestId("wf-new-id").fill(id);
  await page.getByTestId("wf-new-release").selectOption(release);
}

const runsOf = async (call: Call, wf: string) => (await call("GET", `/workflows/runs/list?workflow=${wf}`)).body.runs as { id: string; revision: number }[];

/** Start a run with typed inputs on the Runs tab and wait until THAT run is shown as ended: its id. */
async function runWith(view: Locator, call: Call, wf: string, inputs: string): Promise<string> {
  await view.getByTestId("wf-tab-runs").click();
  const before = (await runsOf(call, wf)).map((r) => r.id);
  await view.getByTestId("wf-run-inputs").fill(inputs);
  await view.getByTestId("wf-start-inputs").click();
  let id = "";
  await expect.poll(async () => { id = (await runsOf(call, wf)).find((r) => !before.includes(r.id))?.id ?? ""; return id; }, { timeout: 30000 }).not.toBe("");
  await expect(view.getByTestId("wf-run")).toContainText(id.slice(0, 8));
  await expect(view.getByTestId("wf-run-status")).toHaveText("completed", { timeout: 30000 });
  return id;
}

/** The loop's nodes each iteration ran, in order, as the iteration trace of the run view shows them. */
async function iterations(view: Locator): Promise<string[]> {
  return view.getByTestId("wf-iteration").evaluateAll((els) => els.filter((e) => e.getAttribute("data-iteration") !== "0").map((e) =>
    [...e.querySelectorAll('[data-testid="wf-transition"]')].filter((r) => ["node", "repeat", "exit"].includes(r.getAttribute("data-kind") ?? ""))
      .map((r) => r.querySelector("td:nth-child(3) code")?.textContent ?? "?").join(" ")));
}

test("CFG-02: the count loop is authored from an empty graph, kept as a draft while incomplete, saved, run, and re-routed by one edit", async ({ page }) => {
  test.setTimeout(240_000);
  const WF = "cfg02-count-ui";
  const { view, call, errs } = await open(page, WF);
  const earlier = await runsOf(call, WF);

  // ---- a new workflow of the test release: schema 2, an unpublished draft with an empty canvas
  await newWorkflow(page, WF, "test@1");
  await expect(page.getByTestId("wf-new-schema")).toHaveValue("2");
  await expect(page.getByTestId("wf-new-schema").locator("option")).toHaveCount(1);
  await page.getByTestId("wf-new-create").click();
  await expect(view.getByTestId("wf-title")).toHaveText(WF);
  await expect(view.getByTestId("wf-release")).toContainText("test@1");
  await expect(view.getByTestId("wf-draft-banner")).toContainText("unpublished draft");
  await expect(view.getByTestId("wf-draft-banner")).toContainText("not published yet");
  await expect(item(page, WF).getByTestId("wf-item-draft")).toBeVisible();
  await expect(item(page, WF)).toContainText("not published yet");
  await expect(view.getByTestId("wf-canvas")).toBeVisible();
  await expect(view.getByTestId("wf-node")).toHaveCount(0);
  await expect(view.getByTestId("wf-save")).toBeDisabled();
  let got = (await call("GET", `/workflows/${WF}`)).body;
  expect(got.definition).toBeNull();
  expect(got.draft.definition).toEqual({ schemaVersion: 2, id: WF, registry: "test@1", entry: "", nodes: {} });
  expect(got.draft.baseRevision).toBeNull();

  // ---- the loop and its three tasks; the end node beside it
  await add(view, "__loop");
  await expect(page.getByTestId("wf-loop-form")).toBeVisible();
  await expect(page.getByTestId("wf-loop-max")).toHaveValue("1");
  await expect(page.getByTestId("wf-loop-entry")).toHaveValue("");
  await add(view, "test.add_one");
  await expect(page.getByTestId("wf-node-form")).toContainText("loop.add_one");
  await add(view, "test.add_two");
  await add(view, "test.compare");
  await expect(page.getByTestId("wf-node-form")).toContainText("loop.compare");
  await none(view);
  await expect(page.getByTestId("wf-form")).toBeVisible();
  await add(view, "test.result");
  await expect(page.getByTestId("wf-node-form")).toContainText("result");
  await expect(view.locator('[data-testid="wf-canvas"] [data-testid="wf-node"]')).toHaveCount(5);
  for (const k of ["loop", "loop.add_one", "loop.add_two", "loop.compare", "result"]) await expect(box(view, k)).toBeVisible();

  // ---- incomplete (no entry, no routes): it cannot be saved as a revision, but it is kept as a draft
  await expect(view.getByTestId("wf-problem").first()).toBeVisible();
  await expect(view.getByTestId("wf-save")).toBeDisabled();
  await expect(view.getByTestId("wf-save-draft")).toBeEnabled();
  await view.getByTestId("wf-save-draft").click();
  await expect(view.getByTestId("wf-msg")).toContainText("draft saved");
  await expect(view.getByTestId("wf-save-draft")).toBeDisabled();
  got = (await call("GET", `/workflows/${WF}`)).body;
  expect(got.definition).toBeNull();
  expect(got.draft.valid).toBe(false);
  expect(Object.keys(got.draft.definition.nodes.loop.nodes)).toEqual(["add_one", "add_two", "compare"]);
  expect(got.draft.definition.nodes.loop).toMatchObject({ kind: "loop", entry: "", maxIterations: 1, carry: [], next: { budget_exhausted: "" } });

  // it does not run: the Runs tab says why, and the server refuses
  await view.getByTestId("wf-tab-runs").click();
  await expect(view.getByTestId("wf-run-blocked")).toContainText("unpublished draft");
  await expect(view.getByTestId("wf-run-blocked")).toContainText("only a saved, valid revision runs");
  await expect(view.getByTestId("wf-start-inputs")).toBeDisabled();
  const refused = await call("POST", `/workflows/${WF}/runs`, { mode: "fixture", inputs: { start: 0, limit: 6 } });
  expect([refused.status, refused.body.error.code]).toEqual([409, "DRAFT_ONLY"]);
  expect(await runsOf(call, WF)).toEqual(earlier);

  // it survives a reload of the page
  await page.reload();
  await expect(page.getByTestId("wf-list")).toBeVisible({ timeout: 15000 }); // the panel and the workflow shown are remembered
  await expect(view.getByTestId("wf-title")).toHaveText(WF);
  await expect(view.getByTestId("wf-draft-banner")).toContainText("not published yet");
  await expect(view.locator('[data-testid="wf-canvas"] [data-testid="wf-node"]')).toHaveCount(5);
  await expect(view.getByTestId("wf-save-draft")).toBeDisabled();
  await pick(view, "result"); // looking at a node is not a change of the draft
  await expect(page.getByTestId("wf-node-form")).toContainText("result");
  await expect(view.getByTestId("wf-save-draft")).toBeDisabled();
  await none(view);

  // ---- the rest of the graph: entries, the bound, the carried field, every route and both loop exits
  await expect(page.getByTestId("wf-entry")).toHaveValue("");
  await page.getByTestId("wf-entry").selectOption("loop");
  await pick(view, "loop");
  await page.getByTestId("wf-loop-entry").selectOption("add_one");
  await page.getByTestId("wf-loop-max").fill("3");
  await page.getByTestId("wf-loop-carry").getByLabel("count").check();
  await page.getByTestId("wf-loop-exit-new").fill("complete");
  await page.getByTestId("wf-loop-exit-add").click();
  for (const reason of ["complete", "budget_exhausted"]) {
    await page.locator(`[data-testid="wf-loop-exit"][data-reason="${reason}"]`).getByTestId("wf-loop-exit-target").selectOption("result");
  }
  await pick(view, "loop.add_one");
  await route(page, "done", "node", "add_two");
  await pick(view, "loop.add_two");
  await route(page, "done", "node", "compare");
  await pick(view, "loop.compare");
  await route(page, "below", "repeat", "add_one");
  await route(page, "reached", "exit", "complete");
  await expect(view.locator('[data-testid="wf-edge"][data-edge="loop.compare:below"]')).toContainText("↻ below");
  await expect(view.locator('[data-testid="wf-exit"][data-edge="loop.compare:reached"]')).toHaveText("⇥ reached → exit complete");

  // ---- Save: revision 1, no diagnostics, no draft left
  await expect(view.getByTestId("wf-problems")).toHaveCount(0);
  await expect(view.getByTestId("wf-save")).toBeEnabled();
  await view.getByTestId("wf-save").click();
  await expect(view.getByTestId("wf-msg")).toHaveText("saved as revision 1");
  await expect(view.getByTestId("wf-revision")).toHaveValue("1");
  await expect(view.getByTestId("wf-draft-banner")).toHaveCount(0);
  await expect(view.getByTestId("wf-problems")).toHaveCount(0);
  await expect(item(page, WF)).toContainText("revision 1");
  await expect(item(page, WF).getByTestId("wf-item-draft")).toHaveCount(0);
  got = (await call("GET", `/workflows/${WF}`)).body;
  expect([got.draft, got.errors, got.warnings]).toEqual([null, [], []]);
  expect(got.definition).toEqual({
    schemaVersion: 2, id: WF, revision: 1, registry: "test@1", entry: "loop",
    nodes: {
      loop: {
        kind: "loop", entry: "add_one", maxIterations: 3, carry: ["count"],
        nodes: {
          add_one: { kind: "task", handler: "test.add_one", next: { done: { node: "add_two" } } },
          add_two: { kind: "task", handler: "test.add_two", next: { done: { node: "compare" } } },
          compare: { kind: "task", handler: "test.compare", next: { below: { repeat: "add_one" }, reached: { exit: "complete" } } },
        },
        next: { budget_exhausted: "result", complete: "result" },
      },
      result: { kind: "end", handler: "test.result" },
    },
  });

  // ---- revision 1 with start 0, limit 6: A B C / A B C, count 6
  await view.getByTestId("wf-tab-runs").click();
  await expect(view.getByTestId("wf-run-blocked")).toHaveCount(0);
  await expect(view.getByTestId("wf-run-inputs")).toHaveValue(/"start": 0,\s+"limit": 0/);
  const run1 = await runWith(view, call, WF, '{"start": 0, "limit": 6}');
  await expect(view.getByTestId("wf-run-exit")).toHaveText("complete");
  expect(await iterations(view)).toEqual(["add_one add_two compare", "add_one add_two compare"]);
  await expect(view.locator('[data-testid="wf-transition"][data-kind="repeat"]')).toHaveCount(1);
  expect(JSON.parse(await view.getByTestId("wf-output").innerText())).toMatchObject({ count: 6, status: "completed", exitReason: "complete" });

  // ---- the only edit: the repeat destination → revision 2: A B C / B C / B C, count 7
  await view.getByTestId("wf-tab-design").click();
  await pick(view, "loop.compare");
  await page.locator('[data-testid="wf-route"][data-outcome="below"]').getByTestId("wf-route-target").selectOption("add_two");
  await expect(view.getByTestId("wf-msg")).toHaveText("unsaved changes");
  await view.getByTestId("wf-save").click();
  await expect(view.getByTestId("wf-msg")).toHaveText("saved as revision 2");
  await expect(view.getByTestId("wf-revision")).toHaveValue("2");
  const run2 = await runWith(view, call, WF, '{"start": 0, "limit": 6}');
  await expect(view.getByTestId("wf-run-exit")).toHaveText("complete");
  expect(await iterations(view)).toEqual(["add_one add_two compare", "add_two compare", "add_two compare"]);
  await expect(view.locator('[data-testid="wf-transition"][data-kind="repeat"]')).toHaveCount(2);
  expect(JSON.parse(await view.getByTestId("wf-output").innerText())).toMatchObject({ count: 7, status: "completed", exitReason: "complete" });

  // ---- revision 1 again, from the revision picker: its own routing
  await view.getByTestId("wf-revision").selectOption("1");
  await view.getByTestId("wf-tab-design").click();
  await expect(view.locator('[data-testid="wf-edge"][data-edge="loop.compare:below"]')).toBeVisible();
  await pick(view, "loop.compare");
  await expect(page.locator('[data-testid="wf-route"][data-outcome="below"]').getByTestId("wf-route-target")).toHaveValue("add_one");
  const run3 = await runWith(view, call, WF, '{"start": 0, "limit": 6}');
  expect(await iterations(view)).toEqual(["add_one add_two compare", "add_one add_two compare"]);
  expect(JSON.parse(await view.getByTestId("wf-output").innerText())).toMatchObject({ count: 6, status: "completed", exitReason: "complete" });

  // ---- the server agrees: two revisions that differ in that one route, and each run pinned its own
  const rev1 = (await call("GET", `/workflows/${WF}?revision=1`)).body.definition;
  const rev2 = (await call("GET", `/workflows/${WF}?revision=2`)).body.definition;
  expect(rev1.nodes.loop.nodes.compare.next.below).toEqual({ repeat: "add_one" });
  expect(rev2.nodes.loop.nodes.compare.next.below).toEqual({ repeat: "add_two" });
  const same = JSON.parse(JSON.stringify(rev2));
  same.revision = 1;
  same.nodes.loop.nodes.compare.next.below = { repeat: "add_one" };
  expect(same).toEqual(rev1);
  expect(((await call("GET", `/workflows/${WF}`)).body.revisions as { revision: number }[]).map((r) => r.revision)).toEqual([1, 2]);
  for (const [rid, revision, count] of [[run1, 1, 6], [run2, 2, 7], [run3, 1, 6]] as const) {
    const r = (await call("GET", `/workflows/runs/${rid}`)).body;
    expect([r.revision, r.definition.revision, r.status, r.exitReason, r.output.count, r.inputs]).toEqual([revision, revision, "completed", "complete", count, { start: 0, limit: 6 }]);
    expect(r.definition).toEqual(revision === 1 ? rev1 : rev2);
  }
  expect(errs).toEqual([]);
});

test("New workflow: the id and release are checked, a native release offers schema 3 and 4, a draft of a saved workflow is saved, found stale, published and discarded", async ({ page }) => {
  const WF = "wfx-new-e2e";
  const { view, call, errs, accept } = await open(page, WF, "wfx-native-e2e");

  // ---- the form: what the server refuses is shown, nothing is made
  await newWorkflow(page, "Bad Id", "test@1");
  await page.getByTestId("wf-new-create").click();
  await expect(page.getByTestId("wf-list-error")).toHaveAttribute("data-code", "BAD_ID");
  await expect(page.getByTestId("wf-list-error")).toContainText("lower-case letters, digits");
  await page.getByTestId("wf-new-id").fill("runs");
  await page.getByTestId("wf-new-create").click();
  await expect(page.getByTestId("wf-list-error")).toHaveAttribute("data-code", "BAD_ID");
  expect((await call("GET", "/workflows")).body.workflows.filter((w: { id: string }) => ["Bad Id", "runs"].includes(w.id))).toEqual([]);

  // a native release makes schema 3 (the default) or 4; the others only schema 2
  await page.getByTestId("wf-new-release").selectOption("skill-probe@1");
  await expect(page.getByTestId("wf-new-schema")).toHaveValue("3");
  expect(await page.getByTestId("wf-new-schema").locator("option").evaluateAll((os) => os.map((o) => (o as HTMLOptionElement).value))).toEqual(["3", "4"]);
  await page.getByTestId("wf-new-release").selectOption("reference@4");
  await expect(page.getByTestId("wf-new-schema")).toHaveValue("2");
  await expect(page.getByTestId("wf-new-schema")).toBeDisabled();
  await page.getByTestId("wf-new-release").selectOption("test@1");
  await expect(page.getByTestId("wf-new-schema")).toHaveValue("2");

  // ---- an id that exists is refused before anything is written
  await page.getByTestId("wf-new-id").fill(WF);
  await page.getByTestId("wf-new-create").click();
  await expect(view.getByTestId("wf-title")).toHaveText(WF);
  await expect(page.getByTestId("wf-new-form")).toHaveCount(0);
  const first = (await call("GET", `/workflows/${WF}`)).body.draft;
  await newWorkflow(page, WF, "test@1");
  await page.getByTestId("wf-new-create").click();
  await expect(page.getByTestId("wf-list-error")).toHaveAttribute("data-code", "EXISTS");
  expect((await call("GET", `/workflows/${WF}`)).body.draft.token).toBe(first.token);
  await page.getByTestId("wf-new-cancel").click();

  // ---- the smallest valid graph (one end node), published: revision 1
  await add(view, "test.result");
  await page.getByTestId("wf-node-form").waitFor();
  await none(view);
  await page.getByTestId("wf-entry").selectOption("result");
  await expect(view.getByTestId("wf-problems")).toHaveCount(0);
  await view.getByTestId("wf-save").click();
  await expect(view.getByTestId("wf-msg")).toHaveText("saved as revision 1");
  await expect(view.getByTestId("wf-save-draft")).toHaveCount(0);
  const rev1 = (await call("GET", `/workflows/${WF}`)).body.definition;
  expect(rev1).toEqual({ schemaVersion: 2, id: WF, revision: 1, registry: "test@1", entry: "result", nodes: { result: { kind: "end", handler: "test.result" } } });

  // ---- an edit of the saved workflow kept as a draft (an invalid one: a loop with nothing in it)
  await add(view, "__loop");
  await expect(view.getByTestId("wf-save-draft")).toBeEnabled();
  await expect(view.getByTestId("wf-problem").first()).toBeVisible();
  await expect(view.getByTestId("wf-save")).toBeDisabled();
  await view.getByTestId("wf-save-draft").click();
  await expect(view.getByTestId("wf-draft-banner")).toContainText("unpublished draft of revision 1");
  await expect(view.getByTestId("wf-save-draft")).toBeDisabled();
  await expect(view.getByTestId("wf-revision")).toBeDisabled();
  await expect(item(page, WF).getByTestId("wf-item-draft")).toBeVisible();
  await expect(item(page, WF)).toContainText("revision 1");
  let got = (await call("GET", `/workflows/${WF}`)).body;
  expect(got.definition).toEqual(rev1);
  expect([got.draft.baseRevision, got.draft.valid, Object.keys(got.draft.definition.nodes)]).toEqual([1, false, ["result", "loop"]]);
  // the saved revision still runs; the draft shown does not
  await view.getByTestId("wf-tab-runs").click();
  await expect(view.getByTestId("wf-run-blocked")).toContainText("unpublished draft of revision 1");
  await expect(view.getByTestId("wf-start-inputs")).toBeDisabled();
  await view.getByTestId("wf-tab-design").click();

  // ---- the draft is saved elsewhere (another tab): this copy is kept, the conflict is said, Reload takes the other
  const other = JSON.parse(JSON.stringify(got.draft.definition));
  other.title = "Saved in another tab";
  expect((await call("PUT", `/workflows/${WF}/draft`, { definition: other, token: got.draft.token })).status).toBe(200);
  await pick(view, "loop");
  await page.getByTestId("wf-loop-max").fill("2");
  await view.getByTestId("wf-save-draft").click();
  await expect(view.getByTestId("wf-msg")).toHaveAttribute("data-code", "DRAFT_CONFLICT");
  await expect(view.getByTestId("wf-draft-stale")).toBeVisible();
  await expect(page.getByTestId("wf-loop-max")).toHaveValue("2"); // the author's copy
  expect((await call("GET", `/workflows/${WF}`)).body.draft.definition).toEqual(other);
  await view.getByTestId("wf-draft-reload").click();
  await expect(view.getByTestId("wf-title")).toHaveText("Saved in another tab");
  await expect(view.getByTestId("wf-draft-stale")).toHaveCount(0);

  // ---- a revision published elsewhere: Save says it is stale and keeps the copy
  got = (await call("GET", `/workflows/${WF}`)).body;
  const moved = { ...rev1, title: "Published elsewhere" };
  expect((await call("PUT", `/workflows/${WF}`, { definition: moved, baseRevision: 1 })).body.definition.revision).toBe(2);
  await pick(view, "loop");
  await page.getByTestId("wf-loop-remove").click();
  await expect(view.getByTestId("wf-problems")).toHaveCount(0);
  await view.getByTestId("wf-save").click();
  await expect(view.getByTestId("wf-msg")).toHaveAttribute("data-code", "STALE_REVISION");
  await expect(view.getByTestId("wf-msg")).toContainText("is at revision 2");
  await expect(view.getByTestId("wf-title")).toHaveText("Saved in another tab");
  expect(((await call("GET", `/workflows/${WF}`)).body.revisions as unknown[]).length).toBe(2);

  // ---- Discard draft (the publication deleted the stored one): the latest saved revision is shown
  accept("Discard the unpublished draft");
  await view.getByTestId("wf-discard-draft").click();
  await expect(view.getByTestId("wf-draft-banner")).toHaveCount(0);
  await expect(view.getByTestId("wf-title")).toHaveText("Published elsewhere");
  await expect(view.getByTestId("wf-revision")).toHaveValue("2");
  await expect(item(page, WF).getByTestId("wf-item-draft")).toHaveCount(0);

  // ---- a workflow that is only a draft is deleted by Delete, and by Discard draft
  for (const how of ["wf-delete", "wf-discard-draft"]) {
    await newWorkflow(page, "wfx-native-e2e", "test@1");
    await page.getByTestId("wf-new-create").click();
    await expect(view.getByTestId("wf-title")).toHaveText("wfx-native-e2e");
    accept(how === "wf-delete" ? "Delete the unpublished draft wfx-native-e2e" : "Discard the unpublished draft wfx-native-e2e");
    if (how === "wf-delete") await view.getByTestId("wf-more").click();
    await view.getByTestId(how).click();
    await expect(item(page, "wfx-native-e2e")).toHaveCount(0);
    await expect(page.getByTestId("wf-view")).toHaveCount(0);
    expect((await call("GET", "/workflows/wfx-native-e2e")).status).toBe(404);
  }
  // ---- a new workflow of a native release is a schema 3 / 4 draft, opened in the Data editor
  await newWorkflow(page, "wfx-native-e2e", "skill-probe@1");
  await expect(page.getByTestId("wf-new-schema")).toHaveValue("3");
  await page.getByTestId("wf-new-schema").selectOption("4");
  await page.getByTestId("wf-new-create").click();
  await expect(page.locator('[data-testid="wf-view"][data-native="true"]')).toBeVisible();
  await expect(item(page, "wfx-native-e2e").getByTestId("wf-item-draft")).toBeVisible();
  const native = (await call("GET", "/workflows/wfx-native-e2e")).body;
  expect([native.definition, native.draft.definition, native.draft.baseRevision]).toEqual([null, { schemaVersion: 4, id: "wfx-native-e2e", registry: "skill-probe@1", entry: "", data: {}, nodes: {} }, null]);
  await item(page, WF).click();
  await expect(view.getByTestId("wf-title")).toHaveText("Published elsewhere");
  await call("DELETE", "/workflows/wfx-native-e2e");
  await call("DELETE", `/workflows/${WF}`);
  expect(errs).toEqual([]);
});

test("CAN-12: moving the nodes and moving and folding the derived data of the two shipped schema-2 workflows, then exporting them, keeps their definition", async ({ page }) => {
  const IDS = ["wiki-evidence-review", "kernel-performance-optimization"];
  const AGENTS: Record<string, [string, string, string, string][]> = { // node, handler, role, Skill
    "wiki-evidence-review": [["review_loop.research", "wiki.research", "wiki.research", "wiki.research@1"], ["review_loop.source_review", "wiki.source_review", "wiki.source_review", "wiki.source_review@2"],
      ["review_loop.write", "wiki.write", "wiki.write", "wiki.write@2"], ["review_loop.final_review", "wiki.final_review", "wiki.final_review", "wiki.final_review@2"]],
    "kernel-performance-optimization": [["optimization_loop.propose", "perf.propose", "perf.propose", "perf.propose@1"], ["optimization_loop.experiment", "perf.implement_plan", "perf.implement", "perf.implement@1"]],
  };
  const { view, call, errs } = await open(page, ...IDS);
  for (const id of IDS) {
    const shipped = JSON.parse(fs.readFileSync(path.join(TEMPLATES, `${id}.json`), "utf-8"));
    await page.getByTestId("wf-template").selectOption(id);
    await page.getByTestId("wf-install").click();
    await expect(view.getByTestId("wf-title")).toHaveText(shipped.title || id);
    await expect(view.getByTestId("wf-revision")).toHaveValue("4");
    await expect(view.getByTestId("wf-release")).toContainText("reference@4");
    const before = (await call("GET", `/workflows/${id}`)).body;
    expect(before.definition).toEqual(shipped);
    expect([before.definition.schemaVersion, before.definition.registry, before.definition.revision, before.draft]).toEqual([2, "reference@4", 4, null]);

    // move the loop, each Agent node and the end node
    const [loop] = Object.keys(shipped.nodes).filter((k) => shipped.nodes[k].kind === "loop");
    const moves = [loop, ...AGENTS[id].map((a) => a[0]), ...Object.keys(shipped.nodes).filter((k) => shipped.nodes[k].kind === "end")];
    for (const key of moves) {
      await box(view, key).locator("> rect").scrollIntoViewIfNeeded();
      const r = (await box(view, key).locator("> rect").boundingBox())!;
      await page.mouse.move(r.x + 40, r.y + 10);
      await page.mouse.down();
      await page.mouse.move(r.x + 70, r.y + 45, { steps: 4 });
      await page.mouse.up();
      await expect(box(view, key)).toHaveClass(/selected/);
      const after = (await box(view, key).locator("> rect").boundingBox())!;
      expect(Math.abs(after.x - r.x - 30)).toBeLessThanOrEqual(1); // positions are whole numbers of the canvas
      expect(Math.abs(after.y - r.y - 35)).toBeLessThanOrEqual(1);
    }
    await expect.poll(async () => Object.keys((await call("GET", `/workflows/${id}`)).body.layout.nodes ?? {}).sort()).toEqual([...moves].sort());
    // moving is not editing: nothing to save, no draft offered
    await expect(view.getByTestId("wf-msg")).toHaveText("");
    await expect(view.getByTestId("wf-save")).toBeDisabled();
    await expect(view.getByTestId("wf-save-draft")).toHaveCount(0);

    // the Agent nodes show their bindings (and nothing was written into the definition to show them)
    for (const [key, handler, role, skill] of AGENTS[id]) {
      await pick(view, key);
      await expect(page.getByTestId("wf-handler")).toHaveValue(handler);
      await expect(page.getByTestId("wf-role-id")).toHaveText(role);
      await expect(page.getByTestId("wf-skill")).toHaveValue(skill);
    }
    await expect(view.getByTestId("wf-msg")).toHaveText("");

    // the derived data view: one data node per field, folded; expand one written by two handlers, move it, fold
    // another open and shut again
    const derived = (await call("GET", `/workflows/${id}/derived-data`)).body.data as { id: string; producers: { version: string }[] }[];
    await view.getByTestId("wf-show-data").check();
    await expect(view.getByTestId("wf-data")).toHaveCount(derived.length);
    await expect(view.locator('[data-testid="wf-data"][data-folded="false"]')).toHaveCount(0);
    const multi = id === IDS[0] ? "sourceDecisions" : "currentBaseline";
    const node = view.locator(`[data-testid="wf-data"][data-data="${multi}"]`);
    await node.getByTestId("wf-data-fold").scrollIntoViewIfNeeded();
    await node.getByTestId("wf-data-fold").dispatchEvent("pointerdown");
    await expect(node).toHaveAttribute("data-folded", "false");
    for (const p of derived.find((r) => r.id === multi)!.producers) await expect(node.getByTestId("wf-data-line").filter({ hasText: `← ${p.version}` })).toHaveCount(1);
    await expect(view.locator(`[data-testid="wf-data-edge"][data-edge^="${multi}:"]`).first()).toBeAttached();
    await node.locator("> rect").scrollIntoViewIfNeeded();
    const r0 = (await node.locator("> rect").boundingBox())!;
    await page.mouse.move(r0.x + 30, r0.y + 10);
    await page.mouse.down();
    await page.mouse.move(r0.x + 90, r0.y + 50, { steps: 4 });
    await page.mouse.up();
    const r1 = (await node.locator("> rect").boundingBox())!;
    expect(Math.abs(r1.x - r0.x - 60)).toBeLessThanOrEqual(1);
    await expect(page.getByTestId("wf-data-inspector")).toContainText(multi);
    const otherId = (await view.locator('[data-testid="wf-data"]').evaluateAll((els, m) => els.map((e) => e.getAttribute("data-data")).find((x) => x !== m), multi))!;
    const o = view.locator(`[data-testid="wf-data"][data-data="${otherId}"]`);
    await o.getByTestId("wf-data-fold").dispatchEvent("pointerdown");
    await expect(o).toHaveAttribute("data-folded", "false");
    await o.getByTestId("wf-data-fold").dispatchEvent("pointerdown");
    await expect(o).toHaveAttribute("data-folded", "true");
    await expect.poll(async () => (await call("GET", `/workflows/${id}`)).body.layout.data?.[multi]?.folded).toBe(false);
    await expect.poll(async () => (await call("GET", `/workflows/${id}`)).body.layout.data?.[otherId]?.folded).toBe(true);
    const placedData = (await call("GET", `/workflows/${id}`)).body.layout.data;
    expect(Object.keys(placedData).sort()).toEqual([multi, otherId].sort());
    await expect(view.getByTestId("wf-save")).toBeDisabled();
    await expect(view.getByTestId("wf-save-draft")).toHaveCount(0);

    // Export: the project carries the same definition, and the layout apart from it
    await view.getByTestId("wf-more").click();
    const [download] = await Promise.all([page.waitForEvent("download"), view.getByTestId("wf-export").click()]);
    expect(download.suggestedFilename()).toBe(`${id}-r4.project.json`);
    const project = JSON.parse(fs.readFileSync((await download.path())!, "utf-8"));
    expect(Object.keys(project).sort()).toEqual(["layout.json", "workflow.json"]);
    expect(project["workflow.json"]).toEqual(shipped);
    expect(project["layout.json"].workflow).toBe(id);
    expect(project["layout.json"].revision).toBe(4);
    expect(Object.keys(project["layout.json"].nodes).sort()).toEqual([...moves].sort());
    expect(project["layout.json"].data).toEqual(placedData); // the folds and the data node's move, in the layout only

    // the stored definition is byte for byte what was shipped: schema 2, the release, the six bindings, no default
    // map written out, no new revision and no draft
    const after = (await call("GET", `/workflows/${id}`)).body;
    expect(JSON.stringify(after.definition)).toBe(JSON.stringify(before.definition));
    expect((after.revisions as { revision: number }[]).map((r) => r.revision)).toEqual([4]);
    expect(after.draft).toBeNull();
    for (const [key, handler, role, skill] of AGENTS[id]) {
      const [l, c] = key.split(".");
      const n = after.definition.nodes[l].nodes[c];
      expect([n.kind, n.handler, n.role, n.skill]).toEqual(["agent", handler, role, skill]);
      expect("inputs" in n).toBe("inputs" in shipped.nodes[l].nodes[c]);
      expect("outputs" in n).toBe("outputs" in shipped.nodes[l].nodes[c]);
    }
  }
  const all = (d: any) => Object.entries(d.nodes).flatMap(([k, n]: [string, any]) => [n, ...Object.values(n.nodes ?? {})].filter((x: any) => x.kind === "agent").map(() => k));
  expect(IDS.flatMap((id) => all(JSON.parse(fs.readFileSync(path.join(TEMPLATES, `${id}.json`), "utf-8")))).length).toBe(6);
  expect(errs).toEqual([]);
});

/** Agent Studio control flow in the Designer: two run inputs and two outputs, a Decision, a Branch, a Merge and a Loop
 * whose slot is fed back, all drawn from a blank project through the palette and the inspector; the frozen revision
 * is reopened, exported and imported, validated and run on the same canvas.
 *
 * Each test adds its own store, so nothing depends on an earlier test. */
import { expect, test, type Locator, type Page } from "@playwright/test";
import { blankProject, type Call, components, create, dat, input, login, op, place, port, rename, route, selectData, selectNode, stencil } from "./agentstudio_helpers";

test.use({ viewport: { width: 1680, height: 1100 } });
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

test("Changing a Text End output format keeps the graph valid and runs the new revision", async ({ page }) => {
  test.setTimeout(45000);
  const { call } = await login(page);
  const store = `end-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const api = `/studio/stores/${store}`;
  const body = { schemaVersion: 4, registry: "studio@1", entry: "End", returns: ["completed"],
    data: { question: { type: "Text", input: "question" }, text_3: { type: "Text" } },
    nodes: { End: { kind: "end", handler: "core.text-end@1", in: { text: "question" }, out: { text: "text_3" } } } };
  const d = (await call("POST", `${api}/drafts`, { project, kind: "workflow", name: "Answer", body, layout: {}, requestId: `c-${store}` })).body;
  expect((await call("POST", `${api}/drafts/${d.draft}/freeze`, { generation: d.generation, requestId: `f-${store}` })).status).toBe(201);
  const wf = await reopen(page, view, store, project, "Answer");
  await valid(wf);
  await selectData(wf, "text_3");
  const format = wf.getByTestId("ncv-data-type");
  for (const type of ["JSON", "XML", "Markdown", "Text", "HTML"]) {
    await format.selectOption(type);
    await expect(format).toHaveValue(type);
    await valid(wf);
  }
  await wf.getByTestId("as-d-freeze").click();
  await expect(wf).toHaveAttribute("data-draft", "false");
  await wf.getByTestId("as-d-run").click();
  await expect(wf.getByTestId("as-run-revision")).toHaveValue("2");
  await wf.getByTestId("as-run-input").fill("A < B");
  await wf.getByTestId("as-launch-go").click();
  await expect(wf.getByTestId("as-run")).toHaveAttribute("data-status", "completed");
  expect(JSON.parse(await wf.getByTestId("as-run-outputs").innerText()).outputs.text)
    .toEqual({ mediaType: "text/html", text: "<pre>A &lt; B</pre>" });
});

test("Studio document data preserves HTML, Markdown, XML and JSON source in frozen inputs and literals", async ({ page }) => {
  const { call } = await login(page);
  const store = `formats-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const wf = await create(view, "workflow", "Documents");
  await input(wf, "payload", "JSON");
  const values = wf.getByTestId("as-data-values");
  await values.getByTestId("dat-edit-as_payload_set").click();
  const source = values.locator("textarea").first();
  await source.fill("{");
  await source.blur();
  await expect(values).toContainText("Invalid JSON");
  const json = '{\n  "id": 9007199254740993\n}';
  await source.fill(json);
  await values.getByTestId("as-data-freeze").click();
  await expect(values).toHaveAttribute("data-count", "1");
  const result = await call("GET", `/studio/stores/${store}/projects/${project}/data/values?port=payload`);
  expect(result.body.values[0].value).toEqual({ mediaType: "application/json", text: json });
  await wf.getByTestId("ncv-data-origin").selectOption("literal");
  const literal = wf.getByTestId("as-data-literal");
  const editor = literal.locator("textarea").first();
  for (const [type, media, text] of [["HTML", "text/html", "<b id='example-source'>Hello</b>"], ["Markdown", "text/markdown", "# Title\n\nBody"], ["XML", "application/xml", "<title>Hello</title>"]]) {
    await wf.getByTestId("ncv-data-type").selectOption(type);
    await expect(literal).toContainText(media);
    if (type === "XML") {
      await editor.fill("<title>");
      await editor.blur();
      await expect(literal).toContainText("Invalid XML");
    }
    await editor.fill(text);
    await literal.getByTestId("as-data-literal-apply").click();
    await expect(literal.getByTestId("as-data-literal-apply")).toBeDisabled();
    await expect(editor).toHaveValue(text);
    await expect(page.locator("#example-source")).toHaveCount(0);
  }
});

const defOf = async (call: Call, store: string, wf: Locator) => (await call("GET", `/studio/stores/${store}/definitions/${await wf.getAttribute("data-definition")}`)).body;
async function valid(wf: Locator) {
  await expect(wf.getByTestId("ncv-diagnostics")).toHaveAttribute("data-state", "ready");
  await expect(wf.getByTestId("ncv-diagnostics")).toHaveAttribute("data-count", "0");
}
async function routeTo(wf: Locator, from: string, outcome: string, kind: "node" | "repeat", to: string) {
  await selectNode(wf, from);
  await wf.getByTestId(`ncv-route-kind-${outcome}`).selectOption(kind);
  await wf.getByTestId(`ncv-route-target-${outcome}`).selectOption(to);
  const scope = from.includes("/") ? from.slice(0, from.lastIndexOf("/") + 1) : "";
  if (kind === "node") await expect(route(wf, from, outcome)).toHaveAttribute("data-to", scope + to);
  else await expect(route(wf, from, outcome)).toHaveAttribute("data-kind", "repeat");
}
/** The output data node of `node`'s port renamed to `to`. */
async function nameOut(wf: Locator, node: string, portName: string, to: string) {
  await selectNode(wf, node);
  await wf.getByTestId(`ncv-out-open-${portName}`).click();
  await rename(wf, "ncv-data-name", to);
  await expect(wf.getByTestId("ncv-data-inspector")).toHaveAttribute("data-data", to);
}
async function reopen(page: Page, view: Locator, store: string, project: string, name: string) {
  await page.reload();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  if (!(await page.getByTestId("as-panel").isVisible())) await page.getByTestId("activity-agentstudio").click();
  await page.getByTestId("as-store").selectOption(store);
  await page.getByTestId("as-picker-project").selectOption(project);
  await components(view);
  await view.locator(`[data-testid="as-item"][data-kind="workflow"][data-name="${name}"]`).click();
  const wf = view.getByTestId("as-workflow");
  await expect(wf.getByTestId("as-title")).toHaveText(name);
  return wf;
}
/** Every public data node of the graph and what it is bound to on the canvas. */
async function publicBindings(wf: Locator) {
  for (const d of ["x", "y", "left", "taken"]) await expect(dat(wf, d)).toHaveCount(1);
  await expect(port(wf, "Grow/Cmp", "right", "in")).toHaveAttribute("data-bound", "y");
  await expect(port(wf, "Grow/Sum", "right", "in")).toHaveAttribute("data-bound", "y");
  await expect(port(wf, "End", "left", "out")).toHaveAttribute("data-bound", "left");
  await expect(port(wf, "End", "taken", "out")).toHaveAttribute("data-bound", "taken");
  await selectData(wf, "x");
  await expect(wf.locator('[data-testid="ncv-data-consumer"][data-node="Grow"]')).toHaveCount(1);
}

test("Agent Studio controls: UIX-01 — from blank, two inputs and two outputs, a Decision, Branch, Merge and a Loop with feedback; the reopened revision keeps four separate bound public data nodes, routes and slots survive export, it validates and runs on one canvas, and there is no Round stencil", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `uc-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const wf = await create(view, "workflow", "Control");
  await expect(wf.getByTestId("ncv-empty")).toBeVisible();
  const node = wf.getByTestId("ncv-node-inspector");

  // the palette has the control nodes and no Round stencil
  for (const s of ["decision", "branch", "merge", "loop"]) await expect(stencil(wf, s).first()).toBeVisible();
  const stencils = await wf.getByTestId("ncv-stencil").evaluateAll((els) => els.map((e) => `${e.getAttribute("data-stencil")} ${e.textContent}`));
  expect(stencils.length).toBeGreaterThan(4);
  expect(stencils.filter((s) => /round/i.test(s))).toEqual([]);

  // two run inputs
  await input(wf, "x");
  await input(wf, "y");

  // Decision: current <= y (current is the Loop's slot, bound once the Loop exists)
  await place(page, wf, "decision", "Cmp");
  await wf.getByTestId("ncv-op").selectOption("lte");
  await wf.getByTestId("ncv-in-right").selectOption("y");
  await nameOut(wf, "Cmp", "value", "le");
  // Branch on it
  await place(page, wf, "branch", "Pick");
  await wf.getByTestId("ncv-in-selector").selectOption("le");
  await expect(port(wf, "Pick", "selector", "in")).toHaveAttribute("data-bound", "le");
  // true adds y, false doubles
  await place(page, wf, "core.add@1", "Sum");
  await wf.getByTestId("ncv-in-right").selectOption("y");
  await nameOut(wf, "Sum", "value", "sum");
  await place(page, wf, "core.add@1", "Twice");
  await nameOut(wf, "Twice", "value", "twice");
  // the Merge of Pick's cases: one merged Integer value
  await place(page, wf, "merge", "Meet");
  await wf.getByTestId("ncv-merge-branch").selectOption("Pick");
  await expect(wf.locator('[data-testid="ncv-merge-case"]')).toHaveCount(2);
  await node.getByTestId("ncv-new-type").selectOption("Integer");
  await wf.getByTestId("ncv-merge-port-new").fill("value");
  await wf.getByTestId("ncv-merge-port-add").click();
  await wf.getByTestId("ncv-merge-true-value").selectOption("sum");
  await wf.getByTestId("ncv-merge-false-value").selectOption("twice");
  await nameOut(wf, "Meet", "value", "m");
  // the routes
  await routeTo(wf, "Cmp", "done", "node", "Pick");
  await routeTo(wf, "Pick", "true", "node", "Sum");
  await routeTo(wf, "Pick", "false", "node", "Twice");
  await routeTo(wf, "Sum", "done", "node", "Meet");
  await routeTo(wf, "Twice", "done", "node", "Meet");

  // Group the five into a Loop (Shift+click and the inspector's checkbox)
  for (const n of ["Cmp", "Pick"]) await op(wf, n).locator("rect").first().click({ modifiers: ["Shift"] });
  for (const n of ["Sum", "Twice", "Meet"]) {
    await selectNode(wf, n);
    await wf.getByTestId("ncv-mark").check();
  }
  await expect(wf.getByTestId("ncv-group")).toHaveText("Group into Loop (5)");
  await wf.getByTestId("as-more").click();
  await wf.getByTestId("ncv-group").click();
  await expect(node).toHaveAttribute("data-kind", "loop");
  await rename(wf, "ncv-name", "Grow");
  await expect(node).toHaveAttribute("data-node", "Grow");
  for (const n of ["Cmp", "Pick", "Sum", "Twice", "Meet"]) await expect(op(wf, `Grow/${n}`)).toBeVisible();
  await expect(wf.getByTestId("ncv-loop-entry")).toHaveValue("Cmp");
  await wf.getByTestId("ncv-loop-max").fill("3");
  // the slot acc: initial x, current read by the body
  await wf.getByTestId("ncv-slots").getByTestId("ncv-new-type").selectOption("Integer");
  await wf.getByTestId("ncv-slot-new").fill("acc");
  await wf.getByTestId("ncv-slot-add").click();
  await wf.getByTestId("ncv-slot-initial-acc").selectOption("x");
  await expect(wf.getByTestId("ncv-slot-current-acc")).toHaveValue("current");
  // two result ports
  for (const r of ["total", "seen"]) {
    await wf.getByTestId("ncv-results").getByTestId("ncv-new-type").selectOption("Integer");
    await wf.getByTestId("ncv-result-new").fill(r);
    await wf.getByTestId("ncv-result-add").click();
    await expect(wf.getByTestId(`ncv-result-${r}`)).toHaveValue(r);
  }
  // the body reads the slot
  await selectNode(wf, "Grow/Cmp");
  await wf.getByTestId("ncv-in-left").selectOption("current");
  await selectNode(wf, "Grow/Sum");
  await wf.getByTestId("ncv-in-left").selectOption("current");
  await selectNode(wf, "Grow/Twice");
  await wf.getByTestId("ncv-in-left").selectOption("current");
  await wf.getByTestId("ncv-in-right").selectOption("current");
  // the Merge repeats at Cmp, feeding the merged value back into acc
  await routeTo(wf, "Grow/Meet", "done", "repeat", "Cmp");
  await expect(wf.getByTestId("ncv-route-target-done")).toHaveValue("Cmp");
  await selectNode(wf, "Grow");
  await wf.getByTestId("ncv-slot-feedback-acc-Cmp").selectOption("m");
  await expect(wf.locator('[data-testid="ncv-feedback"][data-node="Grow"][data-slot="acc"][data-dest="Cmp"]')).toHaveAttribute("data-data", "m");
  await wf.getByTestId("ncv-publish-budget_exhausted-total").selectOption("m");
  await wf.getByTestId("ncv-publish-budget_exhausted-seen").selectOption("current");

  // the End with two outputs, where the budget exit continues
  await place(page, wf, "core.pair-end@1", "End");
  await expect(node).toHaveAttribute("data-kind", "end");
  await wf.getByTestId("ncv-in-left").selectOption("total");
  await wf.getByTestId("ncv-in-taken").selectOption("seen");
  await selectNode(wf, "Grow");
  await wf.getByTestId("ncv-exit-next-budget_exhausted").selectOption("End");
  await expect(route(wf, "Grow", "budget_exhausted")).toHaveAttribute("data-to", "End");

  // Validate, Freeze
  await valid(wf);
  await wf.getByTestId("as-d-validate").click();
  await expect(wf.getByTestId("as-design-bar").getByTestId("as-msg")).toHaveText("valid");
  await wf.getByTestId("as-d-freeze").click();
  await expect(wf).toHaveAttribute("data-saved", "1");
  await expect(wf).toHaveAttribute("data-draft", "false");
  const r1 = await defOf(call, store, wf);
  const body = r1.body;
  expect(body.entry).toBe("Grow");
  expect(Object.keys(body.nodes).sort()).toEqual(["End", "Grow"]);
  expect(Object.keys(body.nodes.Grow.nodes).sort()).toEqual(["Cmp", "Meet", "Pick", "Sum", "Twice"]);
  expect(body.nodes.Grow.slots).toEqual({ acc: { initial: "x", current: "current", feedback: { Cmp: "m" } } });
  expect(body.nodes.Grow.nodes.Meet).toMatchObject({ kind: "merge", branch: "Pick", cases: { true: { value: "sum" }, false: { value: "twice" } }, out: { value: "m" }, next: { done: { repeat: "Cmp" } } });
  expect(body.nodes.Grow.nodes.Pick.next).toEqual({ true: { node: "Sum" }, false: { node: "Twice" } });
  // four separate public data nodes: two inputs and the End's two outputs
  expect(Object.entries(body.data).filter(([, d]: [string, any]) => d.input).map(([k, d]: [string, any]) => `${k}<-${d.input}`).sort()).toEqual(["x<-x", "y<-y"]);
  expect(body.nodes.End.out).toEqual({ left: "left", taken: "taken" });
  await publicBindings(wf);

  // reopen the revision: the same body, the same bindings
  let again = await reopen(page, view, store, project, "Control");
  await expect(again).toHaveAttribute("data-saved", "1");
  await expect(again).toHaveAttribute("data-draft", "false");
  await publicBindings(again);
  await expect(route(again, "Grow/Meet", "done")).toHaveAttribute("data-kind", "repeat");
  await expect(again.locator('[data-testid="ncv-feedback"][data-node="Grow"][data-slot="acc"][data-dest="Cmp"]')).toHaveAttribute("data-data", "m");
  expect((await defOf(call, store, again)).body).toEqual(body);

  // export the project, import it as a copy: the routes and the slot are in the document and in the copy
  await components(view);
  const tp = view.getByTestId("cmp-project");
  await tp.locator("summary").click();
  await tp.getByTestId("cmp-export").click();
  await expect(tp.getByTestId("cmp-document")).toHaveValue(/agent-studio-project@1/);
  const doc = JSON.parse(await tp.getByTestId("cmp-document").inputValue());
  const exported = doc.definitions.find((d: any) => d.kind === "workflow" && d.name === "Control");
  expect(exported.revisions.map((r: any) => r.number)).toEqual([1]);
  expect(exported.revisions[0].body).toEqual(body);
  await tp.getByTestId("cmp-import-name").fill("Copy");
  const imp = page.waitForResponse((r) => r.url().endsWith("/imports") && r.request().method() === "POST");
  await tp.getByTestId("cmp-import").click();
  const copy = (await (await imp).json()).project as string;
  expect(copy).not.toBe(project);
  await expect(view).toHaveAttribute("data-project", copy);
  again = await reopen(page, view, store, copy, "Control");
  await expect(again).toHaveAttribute("data-saved", "1");
  expect((await defOf(call, store, again)).body).toEqual(body);
  await expect(route(again, "Grow/Pick", "true")).toHaveAttribute("data-to", "Grow/Sum");
  await expect(route(again, "Grow/Meet", "done")).toHaveAttribute("data-kind", "repeat");
  await expect(again.locator('[data-testid="ncv-feedback"][data-node="Grow"][data-slot="acc"][data-dest="Cmp"]')).toHaveAttribute("data-data", "m");
  await publicBindings(again);

  // validate and run on the same canvas: 1 -> 5 (<= 4? no: sum), 5 -> 10, 10 -> 20; the budget publishes m and current
  await valid(again);
  const canvas = await again.getByTestId("as-d-canvas").elementHandle();
  for (const [x, y, left, taken] of [[1, 4, 20, 10], [9, 4, 72, 36]]) {
    if (await again.getByTestId("as-r-design").isVisible()) await again.getByTestId("as-r-design").click();
    const before = (await again.getByTestId("as-run").count()) ? await again.getByTestId("as-run").getAttribute("data-run") : null;
    await again.getByTestId("as-d-run").click();
    await again.getByTestId("as-launch-from").selectOption("blank");  // the last launch's x and y are versions
    await again.locator('[data-testid="as-run-input"][data-port="x"]').fill(String(x));
    await again.locator('[data-testid="as-run-input"][data-port="y"]').fill(String(y));
    await again.getByTestId("as-launch-go").click();
    await expect(again.getByTestId("as-launch-dialog")).toHaveCount(0);
    await expect(again.getByTestId("as-dock")).toHaveAttribute("data-tab", "runs");
    const run = again.getByTestId("as-run");
    if (before) await expect(run).not.toHaveAttribute("data-run", before);
    await expect(run).toHaveAttribute("data-status", "completed", { timeout: 20000 });
    await expect(again).toHaveAttribute("data-selection", "run");
    await expect(again.getByTestId("ncv-replay-banner")).toContainText("read-only");
    const server = (await call("GET", `/studio/stores/${store}/runs/${await run.getAttribute("data-run")}`)).body;
    expect(server.outputs.outputs).toEqual({ left, taken });
    expect(await canvas!.evaluate((el) => el.isConnected)).toBe(true);
  }
  expect(errs).toEqual([]);
});

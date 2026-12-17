/** Native workflows: the profile demonstration through the Data editor (requirements V7 fixtures/profile). Install
 * workflow A, run it, create B by editing A's mapping (Preview binding, Commit binding), compare it with the supplied
 * workflow B, run B, inspect what changed, and view the run as the simulated reviewer; then the type-directed value
 * editors, the viewer switch, unsaved drafts, schema drafts, simulation copies, corrections, artifacts and errors.
 *
 * The database outlives a test (stored values and runs are kept when a workflow is deleted), so nothing here counts
 * on a version number or on the position of a run: runs are found by the id the start returned. */
import { expect, test, type Locator, type Page } from "@playwright/test";
import { openStudio } from "./agentstudio_helpers";
import fs from "fs";
import path from "path";

const TOKEN = "test-access-token-0123456789abcdef";
const PROFILE = path.join(__dirname, "..", "..", "backend", "app", "workflows", "native", "profile");
const WF = "profile-analysis";
const supplied = (name: string) => JSON.parse(fs.readFileSync(path.join(PROFILE, name), "utf-8"));

test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });
// the fake opencode's queued answers a test did not use would answer the next spec's turns on this server
test.afterEach(async ({ request }) => { await request.post("/e2e/agent-replies", { data: [], maxRetries: 2 }); });

type Call = (method: string, url: string, body?: unknown) => Promise<{ status: number; body: any }>;
interface Stored { id: string; name: string; version: number; origin: string; reason: string | null; sourceRun: string | null; sourceData: string | null; value: any }

/** Log in, install a fresh workflow A and open it. `errs` collects the page errors (asserted empty by each test). */
async function open(page: Page): Promise<{ view: Locator; call: Call; errs: string[] }> {
  const errs: string[] = [];
  page.on("pageerror", (e) => errs.push(String(e)));
  page.on("dialog", (d) => { errs.push(`a browser dialog opened: ${d.message()}`); void d.dismiss(); });
  await page.goto("/");
  await page.getByTestId("login-token").fill(TOKEN);
  await page.getByTestId("login-token").press("Enter");
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  const call: Call = (method, url, body) => page.evaluate(async ([method, url, body]) => {
    const csrf = (await (await fetch("/api/v1/bootstrap")).json()).csrf_token;
    const r = await fetch(`/api/v1${url}`, { method, headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
    return { status: r.status, body: await r.json().catch(() => null) };
  }, [method, url, body] as const);
  await call("DELETE", `/workflows/${WF}`);
  await openStudio(page, "workflows");
  await page.getByTestId("wf-template").selectOption(WF);
  await page.getByTestId("wf-install").click();
  const view = page.locator('[data-testid="wf-view"][data-native="true"]');
  await expect(view.getByTestId("wf-title")).toHaveText(WF);
  return { view, call, errs };
}

const runIds = async (call: Call) => ((await call("GET", `/workflows/runs/list?workflow=${WF}`)).body.runs as { id: string }[]).map((r) => r.id);

/** Start a run on the Runs tab and wait for THAT run to be the one shown: its id. */
async function startRun(view: Locator, call: Call, fixture: string, prepare?: () => Promise<void>): Promise<string> {
  await view.getByTestId("wf-tab-runs").click();
  const before = await runIds(call);
  await view.getByTestId("wf-fixture").selectOption(fixture);
  if (prepare) await prepare();
  await view.getByTestId("wf-start").click();
  let id = "";
  await expect.poll(async () => { id = (await runIds(call)).find((x) => !before.includes(x)) ?? ""; return id; }, { timeout: 30000 }).not.toBe("");
  await expect(view.getByTestId("dat-run")).toHaveAttribute("data-run", id);
  return id;
}

/** The run ended as `status`, on the server and on the Runs tab (a mismatch says why the run ended as it did). */
async function ended(view: Locator, call: Call, id: string, status: string) {
  const d = (await call("GET", `/workflows/runs/${id}`)).body;
  expect(d.status, `run ${id}: ${JSON.stringify({ errorCode: d.errorCode, output: d.output, state: d.state })}`).toBe(status);
  await expect(view.getByTestId("dat-run-status")).toHaveText(status);
}

/** Open a data node's inspector on one of its views. */
async function openData(view: Locator, data: string, tab: "structure" | "values" | "mapping" | "history" | "lineage") {
  await view.getByTestId("wf-tab-design").click();
  await view.locator(`[data-testid="dat-node"][data-data="${data}"] rect`).click();
  await expect(view.getByTestId("dat-inspector")).toHaveAttribute("data-data", data);
  await view.getByTestId(`dat-view-${tab}`).click();
}

async function importFixture(view: Locator, fixture: string) {
  await view.getByTestId("dat-import-fixture").selectOption(fixture);
  await view.getByTestId("dat-import").click();
  await expect(view.getByTestId("wf-msg")).toHaveText(/saved profile version \d+ \(example\)/);
  await expect(view.getByTestId("dat-value-info")).toContainText("example");
}

const newest = async (call: Call, as = "reviewer"): Promise<Stored> => {
  const vs = ((await call("GET", `/workflows/${WF}/values?as=${as}`)).body.values as Stored[]).filter((v) => v.name === "profile");
  return vs[vs.length - 1];
};
const saved = async (view: Locator, origin = "example") => {
  await expect(view.getByTestId("wf-msg")).toHaveText(new RegExp(`saved profile version \\d+ \\(${origin}\\)`));
  await expect(view.getByTestId("wf-msg")).toHaveAttribute("data-error", "false");
};
const viewAs = async (view: Locator, viewer: string) => {
  await view.getByTestId("dat-viewer").selectOption(viewer);
};

test("Data editor: edit workflow A's mapping into workflow B, run both and compare", async ({ page }) => {
  const { view, call, errs } = await open(page);
  await expect(view.getByTestId("dat-node")).toHaveCount(5);
  await expect(view.getByTestId("dat-op")).toHaveCount(3);
  await expect(view.getByTestId("wf-release")).toContainText("profile-demo@1");
  // the observers are the principals of the release
  const reg = (await call("GET", "/workflows/registry?release=profile-demo%401")).body;
  await expect(view.locator('[data-testid="dat-viewer"] option')).toHaveText(Object.keys(reg.principals));

  // A + expanded: the Analyst receives bandwidth only (the new L2 row is a new data version, not a new Agent input)
  const runA = await startRun(view, call, "profile-expanded");
  await ended(view, call, runA, "completed");
  await expect(view.getByTestId("dat-invocation")).toContainText('"bandwidth"');
  await expect(view.getByTestId("dat-invocation")).not.toContainText("l2_hit");
  await expect(view.getByTestId("dat-invocation")).not.toContainText("trace");
  await expect(view.locator('[data-testid="dat-invocation"] [data-testid="dat-loader-receipt"]')).toContainText("Skill loader receipt");
  await expect(view.getByTestId("dat-run-versions")).toContainText("🔒 restricted (reviewer)");  // author view
  await expect(view.getByTestId("dat-run-versions")).not.toContainText("fixture/trace-7");
  // OBS-02 on this very run: its input holds an l2_hit row, the Agent input does not
  const dataA = (await call("GET", `/workflows/runs/${runA}/data?as=reviewer`)).body;
  const sourceA = dataA.versions.find((v: any) => v.data === "source");
  expect(sourceA.value.counters.map((c: any) => c.id)).toContain("l2_hit");
  expect(dataA.invocations).toHaveLength(1);
  expect(dataA.invocations[0].input.profile.counters.map((c: any) => c.id)).toEqual(["bandwidth"]);
  expect(JSON.stringify(dataA.invocations[0].input)).not.toContain("l2_hit");

  // Values: import the expanded example (a stored, versioned input)
  await openData(view, "source", "values");
  await importFixture(view, "profile-expanded");
  await expect(view.getByTestId("dat-edit-source_trace")).toContainText("restricted");

  // Mapping on the Analyst's input: select l2_hit too, preview with the server's projection, commit
  await openData(view, "visible", "mapping");
  await expect(view.getByTestId("dat-consumer")).toHaveText("analyze.profile");
  await view.locator('[data-testid="dat-map-id"][data-id="l2_hit"]').check();
  await view.getByTestId("dat-preview").click();
  await expect(view.getByTestId("dat-preview-result")).toContainText("2 rows");
  // the projection copies the rows in the order of the selection
  const projected = JSON.parse(await view.getByTestId("dat-preview-value").innerText());
  expect(projected.counters.map((c: any) => c.id)).toEqual(["bandwidth", "l2_hit"]);
  // a preview belongs to its selection: changing the selection takes it away
  await view.locator('[data-testid="dat-map-id"][data-id="occupancy"]').check();
  await expect(view.getByTestId("dat-preview-result")).toHaveCount(0);
  await view.locator('[data-testid="dat-map-id"][data-id="occupancy"]').uncheck();
  await view.getByTestId("dat-commit").click();
  await expect(view.getByTestId("wf-msg")).toContainText("revision 2 bound to profile-demo@2");
  await expect(view.getByTestId("wf-revision")).toHaveValue("2");
  await expect(view.getByTestId("wf-release")).toContainText("profile-demo@2");
  // the revision made in the editor is the supplied workflow B
  expect((await call("GET", `/workflows/${WF}`)).body.definition).toEqual(supplied("workflow-B.json"));
  // the inspector stayed where it was, on the new revision's binding
  await expect(view.getByTestId("dat-inspector")).toHaveAttribute("data-data", "visible");
  await expect(view.locator('[data-testid="dat-map-row"][data-id="l2_hit"]')).toHaveAttribute("data-order", "2");

  // B + reordered: the selection order, not the row order, and the supplied expected result
  const runB = await startRun(view, call, "profile-reordered");
  await ended(view, call, runB, "completed");
  const expected = supplied("expected-B.json");
  const detailB = (await call("GET", `/workflows/runs/${runB}`)).body;
  expect(detailB.status).toBe(expected.status);
  expect(detailB.output.status).toBe(expected.status);
  expect(detailB.output.outputs).toEqual(expected.terminalOutput);
  const dataB = (await call("GET", `/workflows/runs/${runB}/data?as=reviewer`)).body;
  expect(dataB.versions.find((v: any) => v.data === "source").value.counters.map((c: any) => c.id)).toEqual(["l2_hit", "occupancy", "bandwidth"]);
  expect(dataB.invocations[0].input).toEqual(expected.agentInput);
  await expect(view.getByTestId("dat-invocation")).toContainText('"l2_hit"');
  // B + initial: rejected before any model call
  const runBad = await startRun(view, call, "profile-initial");
  await ended(view, call, runBad, "failed");
  await expect(view.getByTestId("dat-run-error")).toHaveText("invalid_input");
  await expect(view.getByTestId("dat-no-invocation")).toBeVisible();
  await expect(view.getByTestId("dat-run-output")).toContainText("missing_selected_id");

  // the simulated reviewer sees the trace reference with its digest; the author does not
  await viewAs(view, "reviewer");
  await expect(view.getByTestId("dat-run-versions")).toContainText("fixture/trace-7");
  await viewAs(view, "author");
  await expect(view.getByTestId("dat-run-versions")).not.toContainText("fixture/trace-7");

  // History: compare A + expanded with B + reordered (rows match by id, so the order is no value change): the changed projection and the first differing value
  await openData(view, "visible", "history");
  await view.locator(`[data-testid="dat-history-row"][data-run="${runB}"]`).click();
  await view.getByTestId("dat-compare-with").selectOption(runA);
  await view.getByTestId("dat-compare").click();
  await expect(view.getByTestId("dat-compare-binding")).toContainText("projection.requiredIds");
  await expect(view.getByTestId("dat-first-difference")).toContainText("visible.counters[id=l2_hit]");
  // a comparison belongs to its two runs: selecting another run takes it away
  await view.locator(`[data-testid="dat-history-row"][data-run="${runA}"]`).click();
  await expect(view.getByTestId("dat-compare-result")).toHaveCount(0);
  // Lineage of the historical A: revision 1 still projected bandwidth only
  await view.getByTestId("dat-view-lineage").click();
  await expect(view.getByTestId("dat-lineage")).toContainText("revision 1");
  await expect(view.getByTestId("dat-lineage-version")).toContainText("project.view");

  // pinning a row of the folded collection is layout only: it is stored with the layout, and there is no new revision
  await openData(view, "source", "mapping");
  await view.locator('[data-testid="dat-pin"][data-id="l2_hit"]').check();
  await expect(view.locator('[data-testid="dat-node"][data-data="source"] [data-testid="dat-pinned"]')).toHaveText("📌 l2_hit");
  await expect.poll(async () => (await call("GET", `/workflows/${WF}`)).body.layout?.data?.source?.pinned).toEqual(["l2_hit"]);
  expect((await call("GET", `/workflows/${WF}`)).body.revisions).toHaveLength(2);
  expect(errs).toEqual([]);
});

test("Mapping: the row ids come from the mapping's candidates, without a stored sample; a typed run input", async ({ page }) => {
  const { view, call, errs } = await open(page);
  const consumer = (await call("GET", `/workflows/${WF}/mapping?revision=1`)).body.consumers.find((c: any) => c.consumer === "analyze.profile");
  expect(consumer.collection).toBe("counters");
  expect(consumer.key).toBe("id");
  expect(consumer.candidates).toEqual(expect.arrayContaining(["bandwidth", "occupancy", "l2_hit"]));
  await openData(view, "visible", "mapping");
  await view.getByTestId("dat-map-sample").selectOption("");  // no stored value: only what the mapping says
  for (const id of consumer.candidates) await expect(view.locator(`[data-testid="dat-map-id"][data-id="${id}"]`)).toHaveCount(1);
  await expect(view.locator('[data-testid="dat-map-id"][data-id="bandwidth"]')).toBeChecked();
  await expect(view.locator('[data-testid="dat-map-id"][data-id="l2_hit"]')).not.toBeChecked();
  // a port no projection serves says so
  await openData(view, "goal", "mapping");
  await expect(view.getByTestId("dat-no-projection")).toContainText("no registered projection serves this consumer");
  await expect(view.getByTestId("dat-consumer")).toHaveText("analyze.goalUs");

  // Runs: one editor per typed run input; a number that is not one blocks the start, a typed one is what the run gets
  const run = await startRun(view, call, "profile-initial", async () => {
    await view.locator('[data-testid="dat-run-source"][data-input="goalUs"]').selectOption("typed");
    const goal = view.getByTestId("dat-edit-run_goalUs");
    await expect(goal).toHaveValue("70");
    await goal.fill("");
    await expect(view.getByTestId("dat-edit-run_goalUs_error")).toBeVisible();
    await expect(view.getByTestId("wf-start")).toBeDisabled();
    await goal.fill("60");
    await expect(view.getByTestId("dat-edit-run_goalUs_error")).toHaveCount(0);
  });
  await ended(view, call, run, "completed");
  const data = (await call("GET", `/workflows/runs/${run}/data?as=author`)).body;
  expect(data.versions.find((v: any) => v.data === "goal").value).toBe(60);
  expect(errs).toEqual([]);
});

test("Value editors: numbers as typed, zero, absent, null, maps, documents, artifacts and restricted paths", async ({ page }) => {
  const { view, call, errs } = await open(page);
  await openData(view, "source", "values");
  await importFixture(view, "profile-initial");
  const ed = (p: string) => view.getByTestId(`dat-edit-source_${p}`);
  const save = view.getByTestId("dat-value-save");
  await expect(ed("latencyUs")).toHaveValue("76");
  await expect(save).toBeDisabled();

  // a required, non-nullable field offers neither "absent" nor "null"
  await expect(view.locator('[data-field="latencyUs"]')).toHaveAttribute("data-state", "value");
  await expect(ed("latencyUs_null")).toHaveCount(0);
  await expect(ed("latencyUs_remove")).toHaveCount(0);
  await expect(ed("extra_null")).toHaveCount(0);  // optional, but not nullable

  // numbers are the text being typed: a decimal goes through "315." unharmed, and text that is no number is an error
  const first = ed("counters_0_value");
  await first.fill("");
  await first.pressSequentially("315.5");
  await expect(first).toHaveValue("315.5");
  await expect(ed("counters_0_value_error")).toHaveCount(0);
  await expect(save).toBeEnabled();
  for (const bad of ["", "-", "1 2", "Infinity", "1e999", "12abc"]) {
    await first.fill(bad);
    await expect(ed("counters_0_value_error")).toBeVisible();
    await expect(save).toBeDisabled();
  }
  await first.fill("0");  // zero is a value
  await expect(ed("counters_0_value_error")).toHaveCount(0);
  await ed("counters_1_value").fill("68.25");

  // a map: an inline key, a duplicate key is refused, and "" is a value
  await ed("extra_key").fill("shape");
  await expect(ed("extra_key_error")).toContainText("already there");
  await expect(ed("extra_add")).toBeDisabled();
  await ed("extra_key").fill("note");
  await ed("extra_add").click();
  await expect(ed("extra_note_required")).toBeVisible();  // a new entry starts unset: nothing was invented for it
  await ed("extra_note_empty").click();
  await expect(ed("extra_note")).toHaveValue("");
  await expect(ed("extra_note_required")).toHaveCount(0);

  // a document: the media type is fixed by the type, the text is edited as text
  await expect(ed("analysis_media")).toHaveText("text/markdown");
  await ed("analysis").fill("Edited <b>text</b>");

  // a field the author cannot see: a lock, nothing to add, edit or remove
  await expect(ed("trace")).toContainText("restricted (reviewer)");
  for (const x of ["trace_add", "trace_remove", "trace_null", "trace_ref", "trace_version"]) await expect(ed(x)).toHaveCount(0);

  await save.click();
  await saved(view);
  let v = await newest(call);
  expect(v.value.counters[0]).toEqual({ id: "bandwidth", value: 0, unit: "GB/s" });
  expect(v.value.counters[1].value).toBe(68.25);
  expect(v.value.extra).toEqual({ shape: "1024 x 4096", note: "" });
  expect(v.value.analysis).toEqual({ mediaType: "text/markdown", text: "Edited <b>text</b>" });
  expect(v.value.trace).toMatchObject({ ref: "fixture/trace-7", version: 1 });  // kept, though the author never saw it
  await expect(ed("counters_0_value")).toHaveValue("0");

  // removing an optional field makes it absent (not null, not an empty document)
  await ed("analysis_remove").click();
  await expect(view.locator('[data-field="analysis"]')).toHaveAttribute("data-state", "absent");
  await save.click();
  await saved(view);
  v = await newest(call);
  expect(Object.keys(v.value)).not.toContain("analysis");
  expect(v.value.counters[0].value).toBe(0);
  expect(v.value.extra.note).toBe("");
  await expect(view.locator('[data-field="analysis"]')).toHaveAttribute("data-state", "absent");
  // a new row starts unset: every field says "required" and nothing is filled in
  await ed("counters_append").click();
  await expect(ed("counters_2_id_required")).toBeVisible();
  await expect(ed("counters_2_value_required")).toBeVisible();
  await expect(ed("counters_2_unit_required")).toBeVisible();
  await expect(ed("counters_2_value")).toHaveValue("");
  await view.getByTestId("dat-value-reset").click();
  await expect(ed("counters_2_value")).toHaveCount(0);

  // the server's refusal is shown with its code, its message and the path
  await ed("latencyUs").fill("0");
  await save.click();
  await expect(view.getByTestId("wf-msg")).toContainText("INVALID_VALUE");
  await expect(view.getByTestId("wf-msg")).toContainText("latencyUs");
  await expect(view.getByTestId("wf-msg")).toHaveAttribute("data-error", "true");
  await view.getByTestId("dat-value-reset").click();
  await expect(ed("latencyUs")).toHaveValue("76");

  // the reviewer sees the artifact: clearing its version is an error, never NaN
  await viewAs(view, "reviewer");
  await expect(view.locator('[data-testid="dat-values"][data-viewer="reviewer"][data-ready="true"]')).toBeVisible();
  await expect(ed("trace_ref")).toHaveValue("fixture/trace-7");
  await ed("trace_version").fill("");
  await expect(ed("trace_version")).toHaveValue("");
  await expect(ed("trace_error")).toBeVisible();
  await expect(save).toBeDisabled();
  await ed("trace_version").fill("1");
  await expect(ed("trace_error")).toHaveCount(0);

  // a public map whose only entry is {"restricted": "x"} is ordinary data: shown, and kept by an author's later edit
  await ed("extra_shape_remove").click();
  await ed("extra_note_remove").click();
  await ed("extra_key").fill("restricted");
  await ed("extra_add").click();
  await ed("extra_restricted").fill("x");
  await save.click();
  await saved(view);
  expect((await newest(call)).value.extra).toEqual({ restricted: "x" });
  await viewAs(view, "author");
  await expect(view.locator('[data-testid="dat-values"][data-viewer="author"][data-ready="true"]')).toBeVisible();
  await expect(ed("extra_restricted")).toHaveValue("x");
  await expect(ed("extra")).not.toContainText("🔒");
  await ed("latencyUs").fill("78");
  await save.click();
  await saved(view);
  v = await newest(call);
  expect(v.value.latencyUs).toBe(78);
  expect(v.value.extra).toEqual({ restricted: "x" });
  expect(v.value.trace).toMatchObject({ ref: "fixture/trace-7", version: 1 });
  expect(errs).toEqual([]);
});

test("Viewer switch and unsaved drafts: the draft is reset from the new viewer's value; save, discard or cancel", async ({ page }) => {
  const { view, call, errs } = await open(page);
  await openData(view, "source", "values");
  await importFixture(view, "profile-initial");
  const ed = (p: string) => view.getByTestId(`dat-edit-source_${p}`);
  const dialog = page.getByTestId("confirm-dialog");
  await viewAs(view, "reviewer");
  await expect(view.locator('[data-testid="dat-values"][data-viewer="reviewer"][data-ready="true"]')).toBeVisible();
  await expect(ed("trace_ref")).toHaveValue("fixture/trace-7");
  await ed("trace_ref").fill("fixture/trace-8");
  await ed("latencyUs").fill("99");

  // Cancel keeps the viewer and the draft
  await viewAs(view, "author");
  await expect(dialog).toContainText("unsaved edit of profile");
  await page.getByTestId("confirm-cancel").click();
  await expect(view.getByTestId("dat-viewer")).toHaveValue("reviewer");
  await expect(ed("latencyUs")).toHaveValue("99");
  await expect(ed("trace_ref")).toHaveValue("fixture/trace-8");
  // Discard switches: the author gets the author's value, and nothing the reviewer saw or typed
  await viewAs(view, "author");
  await page.getByTestId("confirm-discard").click();
  await expect(view.locator('[data-testid="dat-values"][data-viewer="author"][data-ready="true"]')).toBeVisible();
  await expect(ed("latencyUs")).toHaveValue("76");
  await expect(ed("trace")).toContainText("restricted (reviewer)");
  await expect(view.getByTestId("dat-inspector")).not.toContainText("fixture/trace");
  await expect(view.getByTestId("dat-value-save")).toBeDisabled();
  expect((await newest(call)).value.latencyUs).toBe(76);

  // leaving the view, the node or the tab asks as well; Save stores the draft and then leaves
  await ed("latencyUs").fill("81");
  await view.getByTestId("dat-view-lineage").click();
  await page.getByTestId("confirm-cancel").click();
  await expect(ed("latencyUs")).toHaveValue("81");
  await view.locator('[data-testid="dat-node"][data-data="goal"] rect').click();
  await page.getByTestId("confirm-cancel").click();
  await expect(view.getByTestId("dat-inspector")).toHaveAttribute("data-data", "source");
  await view.getByTestId("wf-tab-json").click();
  await page.getByTestId("confirm-save").click();
  await saved(view);
  await expect(view.getByTestId("wf-json")).toBeVisible();
  expect((await newest(call)).value.latencyUs).toBe(81);
  // nothing unsaved: no question
  await view.getByTestId("wf-tab-design").click();
  await expect(dialog).toHaveCount(0);
  await expect(view.getByTestId("dat-graph")).toBeVisible();
  expect(errs).toEqual([]);
});

test("Structure draft, simulation copy, correction, artifact, operation inspector, keyboard and errors", async ({ page }) => {
  const { view, call, errs } = await open(page);
  const run = await startRun(view, call, "profile-initial");
  await ended(view, call, run, "completed");

  // keyboard: a data node and an operation are focusable buttons; Enter and Space select them
  await view.getByTestId("wf-tab-design").click();
  const source = view.locator('[data-testid="dat-node"][data-data="source"]');
  await expect(source).toHaveAttribute("role", "button");
  await expect(source).toHaveAttribute("aria-label", /Data node source/);
  await source.focus();
  await expect(source).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(view.getByTestId("dat-inspector")).toHaveAttribute("data-data", "source");
  await expect(source).toHaveAttribute("aria-pressed", "true");
  const analyze = view.locator('[data-testid="dat-op"][data-node="analyze"]');
  await analyze.focus();
  await page.keyboard.press("Space");
  // the operation inspector: the captured input of the selected run and the Skill loader's receipt
  const op = view.getByTestId("dat-op-inspector");
  await expect(op).toHaveAttribute("data-node", "analyze");
  await expect(op.getByTestId("dat-captured-input")).toContainText('"bandwidth"');
  await expect(op.getByTestId("dat-captured-input")).not.toContainText("trace");
  const loader = (await call("GET", `/workflows/runs/${run}/data?as=author`)).body.invocations[0].loader;
  await expect(op.getByTestId("dat-loader-receipt")).toContainText(String(loader.skill));
  await expect(op.getByTestId("dat-loader-receipt")).toContainText(String(loader.digest).slice(0, 19));

  // Structure: a schema draft is checked by the server; the result belongs to the text it was computed for
  await openData(view, "source", "structure");
  await view.getByTestId("dat-draft-open").click();
  const draft = JSON.parse(await view.getByTestId("dat-draft").inputValue());
  draft.fields.push({ id: "note", type: { kind: "scalar", base: "string" }, required: true, nullable: false, visibility: "public" });
  await view.getByTestId("dat-draft").fill(JSON.stringify(draft, null, 2));
  await view.getByTestId("dat-draft-check").click();
  await expect(view.getByTestId("dat-draft-result")).toContainText("note");
  await expect(view.getByTestId("dat-draft-change").filter({ hasText: "note" })).toHaveCount(1);
  await view.getByTestId("dat-draft").fill("{ not json");
  await expect(view.getByTestId("dat-draft-result")).toHaveCount(0);
  await view.getByTestId("dat-draft-check").click();
  await expect(view.getByTestId("dat-draft-error")).toContainText("not JSON");
  // the draft is unsaved work: leaving the view asks (there is nothing to save, so Discard or Cancel)
  await view.getByTestId("dat-view-values").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("schema draft of KernelProfile");
  await expect(page.getByTestId("confirm-save")).toHaveCount(0);
  await page.getByTestId("confirm-discard").click();

  // Values: the observed version of the selected run; a simulation copy keeps its source
  const observed = view.getByTestId("dat-observed");
  await expect(observed).toBeVisible();
  const versionId = await observed.getAttribute("data-version");
  await expect(view.getByTestId("dat-simulate-target")).toHaveText("profile");
  await view.getByTestId("dat-simulate").click();
  await saved(view, "simulation");
  let v = await newest(call);
  expect(v).toMatchObject({ origin: "simulation", sourceRun: run, sourceData: versionId });
  // a correction is the edited copy, with a reason
  await view.getByTestId("dat-correction-open").click();
  await expect(view.getByTestId("dat-correct")).toBeDisabled();
  await view.getByTestId("dat-edit-obs_source_latencyUs").fill("77");
  await expect(view.getByTestId("dat-correct")).toBeDisabled();  // no reason yet
  await view.getByTestId("dat-correction-reason").fill("the probe was miscalibrated");
  await view.getByTestId("dat-correct").click();
  await saved(view, "correction");
  v = await newest(call);
  expect(v).toMatchObject({ origin: "correction", reason: "the probe was miscalibrated", sourceRun: run, sourceData: versionId });
  expect(v.value.latencyUs).toBe(77);
  expect(v.value.trace).toMatchObject({ ref: "fixture/trace-7" });  // the author's correction kept what the author cannot see
  await expect(view.getByTestId("dat-correction")).toHaveCount(0);

  // the artifact: the author gets no way to read it, and the server refuses; the reviewer resolves it
  await expect(observed.getByTestId("dat-artifact-locked")).toContainText("trace");
  await expect(observed.getByTestId("dat-artifact-read")).toHaveCount(0);
  await expect(observed.getByTestId("dat-observed-value")).not.toContainText("fixture/trace-7");
  const denied = await call("GET", `/workflows/runs/${run}/artifact?ref=${encodeURIComponent("fixture/trace-7")}&version=1&as=author`);
  expect(denied.status).toBe(403);
  expect(denied.body.error.code).toBe("ACCESS_DENIED");
  await viewAs(view, "reviewer");
  await observed.getByTestId("dat-artifact-read").click();
  await expect(observed.getByTestId("dat-artifact-text")).toContainText("test-trace-7");
  // what was read as the reviewer does not stay for the author
  await viewAs(view, "author");
  await expect(observed.getByTestId("dat-artifact-locked")).toBeVisible();
  await expect(observed.getByTestId("dat-artifact-text")).toHaveCount(0);

  // a produced value whose type no run input has: no copy, and the reason
  await openData(view, "visible", "values");
  await expect(view.getByTestId("dat-no-simulate")).toContainText("AnalystView");
  await expect(view.getByTestId("dat-no-simulate")).toContainText("profile: KernelProfile");
  await expect(view.getByTestId("dat-simulate")).toHaveCount(0);

  // a failed request is shown, with the server's code and message
  await page.route(`**/api/v1/workflows/${WF}/layout`, (r) => r.fulfill({ status: 409, contentType: "application/json", body: JSON.stringify({ error: { code: "LAYOUT_REFUSED", message: "the layout is read-only in this test", details: {} } }) }));
  await view.getByTestId("dat-unfold").check();
  await expect(view.getByTestId("wf-msg")).toHaveText(/The layout was not saved — LAYOUT_REFUSED: the layout is read-only in this test/);
  await expect(view.getByTestId("wf-msg")).toHaveAttribute("data-error", "true");
  await page.unroute(`**/api/v1/workflows/${WF}/layout`);
  expect(errs).toEqual([]);
});

test("Live run: the Analyst adopted on a live model profile (the fake opencode CLI) answers a run labelled LIVE", async ({ page, request }) => {
  const { call, errs } = await open(page);
  // a live profile (agent-cli: the host's opencode login, here the fake CLI), approved for the Analyst and adopted at analyze
  const made = (await call("POST", "/library/models", { name: "e2e-cli", adapter: "agent-cli", settings: { provider: "opencode", model: "fake/alpha" } })).body;
  const rel = (await call("POST", "/library/models/approve", { ref: made.ref, release: "profile-demo@1", handler: "profile.analyze" })).body;
  const body = { sites: [["analyze"]], model: made.ref };
  const pv = (await call("POST", `/library/workflows/${WF}/adoptions/preview`, body)).body;
  expect(pv.runnable).toBe(true);
  expect((await call("POST", `/library/workflows/${WF}/adoptions`, { ...body, revision: 1, token: pv.token })).status).toBe(201);
  await page.reload();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  await openStudio(page, "workflows");
  await page.locator(`[data-testid="wf-item"][data-wf="${WF}"]`).click();
  const view = page.locator('[data-testid="wf-view"][data-native="true"]');
  await expect(view.getByTestId("wf-revision")).toHaveValue("2");
  await viewAs(view, "reviewer");

  // a live run takes typed or stored inputs, never a fixture world's
  await view.getByTestId("wf-tab-runs").click();
  await view.getByTestId("wf-live").check();
  await expect(view.getByTestId("wf-fixture")).toBeDisabled();
  await expect(view.getByTestId("wf-start")).toBeDisabled();
  for (const input of ["profile", "goalUs"]) await view.locator(`[data-testid="dat-run-source"][data-input="${input}"]`).selectOption("typed");
  await expect(view.getByTestId("wf-start")).toBeEnabled();
  const want = supplied("expected-A.json");
  await request.post("/e2e/agent-replies", { data: ["```json\n" + JSON.stringify({ outcome: "done", data: want.terminalOutput }) + "\n```"] });
  const before = await runIds(call);
  await view.getByTestId("wf-start").click();
  let id = "";
  await expect.poll(async () => { id = (await runIds(call)).find((x) => !before.includes(x)) ?? ""; return id; }, { timeout: 30000 }).not.toBe("");
  await ended(view, call, id, "completed");
  const d = (await call("GET", `/workflows/runs/${id}`)).body;
  expect([d.mode, d.synthetic, d.label, d.release]).toEqual(["live", false, "live", rel.release]);
  expect(d.invocations[0].loader.model.observed.model).toBe("fake/alpha");
  await expect(view.locator(`[data-testid="wf-run-item"][data-run="${id}"]`)).toContainText(/^completedLIVE · r2/);
  expect(errs).toEqual([]);
});

test("DAT-04: a map, a Markdown document and a trace reference survive save and reopen; the Analyst gets none; nothing is executed", async ({ page }) => {
  const { view, call, errs } = await open(page);
  await openData(view, "source", "values");
  await importFixture(view, "profile-initial");
  await viewAs(view, "reviewer");
  await expect(view.locator('[data-testid="dat-values"][data-viewer="reviewer"][data-ready="true"]')).toBeVisible();
  const ed = (p: string) => view.getByTestId(`dat-edit-source_${p}`);
  const hostile = `# Notes\n<img src="x-dat04" onerror="window.__dat04 = 'img'"><script>window.__dat04 = 'script'</script>\n[link](javascript:window.__dat04='link')`;
  await ed("extra_key").fill("kernel");
  await ed("extra_add").click();
  await ed("extra_kernel").fill(`<b onmouseover="window.__dat04='map'">gemm</b>`);
  await ed("analysis").fill(hostile);
  await ed("trace_ref").fill("fixture/trace-8");
  await view.getByTestId("dat-value-save").click();
  await saved(view);
  const stored = await newest(call);
  expect(stored.value.extra.kernel).toBe(`<b onmouseover="window.__dat04='map'">gemm</b>`);
  expect(stored.value.analysis).toEqual({ mediaType: "text/markdown", text: hostile });
  expect(stored.value.trace).toMatchObject({ ref: "fixture/trace-8", version: 1 });

  // reopen: a new page load shows the three as they were saved, as text
  await page.reload();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  await openStudio(page, "workflows");
  await page.locator(`[data-testid="wf-item"][data-wf="${WF}"]`).click();
  await viewAs(view, "reviewer");
  await openData(view, "source", "values");
  await expect(view.locator('[data-testid="dat-values"][data-viewer="reviewer"][data-ready="true"]')).toBeVisible();
  await expect(ed("analysis")).toHaveValue(hostile);
  await expect(ed("extra_kernel")).toHaveValue(`<b onmouseover="window.__dat04='map'">gemm</b>`);
  await expect(ed("trace_ref")).toHaveValue("fixture/trace-8");
  await ed("analysis").hover();
  await ed("extra_kernel").hover();
  expect(await page.evaluate(() => (window as unknown as { __dat04?: string }).__dat04)).toBeUndefined();
  await expect(page.locator('img[src="x-dat04"]')).toHaveCount(0);
  await expect(page.locator("b[onmouseover]")).toHaveCount(0);

  // a run of that value: the projection gives the Analyst latency and the selected counter only
  const run = (await call("POST", `/workflows/${WF}/runs?wait=true`, { fixture: "profile-initial", values: { profile: stored.id } })).body;
  expect(run.status).toBe("completed");
  const input = (await call("GET", `/workflows/runs/${run.id}?as=reviewer`)).body.invocations[0].input;
  expect(input).toEqual(supplied("expected-A.json").agentInput);
  expect(JSON.stringify(input)).not.toMatch(/dat04|gemm|trace-8|Notes/);
  expect(errs).toEqual([]);
});

test("DAT-03: a schema draft saved as a type revision is adopted; a unit change is saved but its adoption is refused at the affected ports", async ({ page }) => {
  const { view, call, errs } = await open(page);
  const rel1 = (await call("GET", `/workflows/${WF}`)).body.definition.registry;
  const revisions = async () => ((await call("GET", `/workflows/${WF}`)).body.revisions as { revision: number }[]).map((r) => r.revision);
  const draftOf = async (change: (d: any) => void) => {
    await openData(view, "source", "structure");
    await view.getByTestId("dat-draft-open").click();
    const d = JSON.parse(await view.getByTestId("dat-draft").inputValue());
    change(d);
    await view.getByTestId("dat-draft").fill(JSON.stringify(d, null, 2));
    await view.getByTestId("dat-draft-check").click();
  };
  // an optional field: compatible; saved as the next type revision in a new release, adopted as revision 2
  await draftOf((d) => d.fields.push({ id: "note", type: { kind: "scalar", base: "string" }, required: false }));
  await expect(view.getByTestId("dat-draft-result")).toHaveAttribute("data-compatible", "true");
  await view.getByTestId("dat-draft-save").click();
  const saved = view.getByTestId("dat-type-saved");
  await expect(saved).toHaveAttribute("data-compatible", "true");
  const rel2 = (await saved.getAttribute("data-release"))!;
  expect(rel2).not.toBe(rel1);
  expect(await revisions()).toEqual([1]); // saving adopts nothing
  await view.getByTestId("dat-type-adopt").click();
  await expect(view.getByTestId("wf-msg")).toContainText(`bound to ${rel2}`);
  await expect.poll(async () => (await call("GET", `/workflows/${WF}`)).body.definition.registry).toBe(rel2);
  expect(await revisions()).toEqual([1, 2]);
  // the unit of the required latency field: saved, but adopting it is refused at the ports it affects
  await draftOf((d) => { const f = d.fields.find((x: any) => x.id === "latencyUs"); f.type = { ...f.type, unit: "ms" }; });
  await expect(view.getByTestId("dat-draft-result")).toHaveAttribute("data-compatible", "false");
  await expect(view.getByTestId("dat-draft-change").filter({ hasText: "latencyUs" })).toContainText("unit");
  await view.getByTestId("dat-draft-save").click();
  await expect(saved).toHaveAttribute("data-compatible", "false");
  for (const p of ["nodes.project.in.source", "nodes.analyze.in.profile"]) await expect(saved).toContainText(p);
  const rel3 = (await saved.getAttribute("data-release"))!;
  await view.getByTestId("dat-type-adopt").click();
  await expect(view.getByTestId("wf-msg")).toContainText("unit of latencyUs changes");
  expect(await revisions()).toEqual([1, 2]);
  const d = (await call("GET", `/workflows/${WF}`)).body.definition;
  expect([d.revision, d.registry]).toEqual([2, rel2]);
  expect((await call("GET", `/workflows/${WF}?revision=1`)).body.definition.registry).toBe(rel1); // prior callers stay pinned
  expect(rel3).not.toBe(rel2);
  await page.getByTestId("dat-draft-discard").click();
  expect(errs).toEqual([]);
});

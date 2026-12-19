/** Agent Studio Designer: Apply in a project Agent's inspector, past the happy path. Changed output ports are
 * reconciled on the node (a new typed record, a read one kept with a note naming its reader) in one undoable step;
 * unapplied edits survive selecting another node; a palette refresh that fails after the freeze says so and Retry
 * finishes the re-pin; a live Model is picked from this host's agent CLIs (provider, then model, which may end in
 * #level, its reasoning level); content an existing
 * revision has is that revision (an earlier one is pinned, the edited one changes nothing). Each test adds its own
 * store; no live call is made (the e2e server's agent CLIs are fakes, and nothing here runs). */
import { expect, test, type Locator } from "@playwright/test";
import { blankProject, catalog, components, create, dat, latest, login, op, place, port, selectNode } from "./agentstudio_helpers";

test.use({ viewport: { width: 1680, height: 1100 } });
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

async function addPort(edit: Locator, side: "inputs" | "outputs", name: string, type: string) {
  await edit.getByTestId(`as-agent-${side}-name`).fill(name);
  await edit.getByTestId(`as-agent-${side}-type`).selectOption(type);
  await edit.getByTestId(`as-agent-${side}-add`).click();
}
const shell = (wf: Locator) => wf.getByTestId("as-msg").first();

test("Agent Studio Designer: Apply reconciles a node's changed outputs, names what still reads the old one, and one Undo restores it all", async ({ page }) => {
  const { errs } = await login(page);
  const { view } = await blankProject(page, `ap-${Date.now().toString(36)}`);
  const wf = await create(view, "workflow", "Reconcile");
  await wf.getByTestId("ncv-agents").getByTestId("ncv-new-agent").click();
  await expect(op(wf, "Agent")).toBeVisible();
  await expect(dat(wf, "result")).toBeVisible();
  await place(page, wf, "core.text-end@1", "End");
  await wf.getByTestId("ncv-in-text").selectOption("result");

  await selectNode(wf, "Agent");
  const edit = wf.getByTestId("as-d-agent-edit");
  await edit.getByRole("button", { name: "Remove outputs result" }).click();
  await addPort(edit, "outputs", "answer", "Text");
  await edit.locator('[data-testid="as-agent-outcome"][data-name="done"] [data-testid="as-agent-outcome-port"][data-port="answer"]').check();
  await edit.getByTestId("as-d-agent-apply").click();
  await expect(shell(wf)).toContainText("Agent r2 frozen: this node pins it now");
  await expect(shell(wf)).toContainText("Agent no longer writes result (result), which End.text still reads: rewire it");
  // the node writes a new typed record for its new output; the old one stays for its reader
  await expect(port(wf, "Agent", "answer", "out")).toBeVisible();
  await expect(port(wf, "Agent", "result", "out")).toHaveCount(0);
  await expect(dat(wf, "answer")).toBeVisible();
  await expect(dat(wf, "result")).toBeVisible();

  // one Undo: the old pin, its output port and no new record
  await wf.getByTestId("as-d-undo").click();
  await expect(port(wf, "Agent", "result", "out")).toBeVisible();
  await expect(dat(wf, "answer")).toHaveCount(0);
  expect(errs).toEqual([]);
});

test("Agent Studio Designer: unapplied Agent edits survive selecting another node; a failed refresh after the freeze is recoverable", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `ak-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const wf = await create(view, "workflow", "Kept");
  await wf.getByTestId("ncv-agents").getByTestId("ncv-new-agent").click();
  await expect(op(wf, "Agent")).toBeVisible();
  await place(page, wf, "core.text-end@1", "End");
  await selectNode(wf, "Agent");
  await wf.getByTestId("as-d-agent-instructions").fill("Answer briefly.");
  await expect(wf.getByTestId("as-d-agent-edit")).toHaveAttribute("data-dirty", "true");
  await selectNode(wf, "End");
  await expect(shell(wf)).toContainText("The unapplied edits of Agent are kept");
  await selectNode(wf, "Agent");
  await expect(wf.getByTestId("as-d-agent-instructions")).toHaveValue("Answer briefly.");
  await expect(wf.getByTestId("as-d-agent-kept")).toBeVisible();

  // the freeze succeeds, the palette refresh fails: frozen, not "not applied", and Retry finishes the re-pin
  await page.route("**/api/v1/studio/stores/*/projects/*/palette*", (r) => r.fulfill({ status: 503, contentType: "application/json", body: JSON.stringify({ error: { code: "busy", message: "injected refresh failure" } }) }));
  await wf.getByTestId("as-d-agent-apply").click();
  const msg = wf.getByTestId("as-d-agent-msg");
  await expect(msg).toContainText("Agent r2 is frozen, but this workflow was not re-pinned");
  await expect(msg).not.toContainText("Not applied");
  await expect(wf.getByTestId("as-d-agent-apply")).toBeDisabled();
  const r2 = latest(await catalog(call, store, project), "Agent");
  await page.unroute("**/api/v1/studio/stores/*/projects/*/palette*");
  await wf.getByTestId("as-d-agent-retry").click();
  await expect(shell(wf)).toContainText("Agent r2 frozen: this node pins it now");
  await expect(wf.getByTestId("as-d-agent-edit")).toHaveAttribute("data-revision", r2);
  await expect(wf.getByTestId("as-d-agent-instructions")).toHaveValue("Answer briefly.");
  await expect(wf.getByTestId("as-d-agent-edit")).toHaveAttribute("data-dirty", "false");
  expect(errs).toEqual([]);
});

test("Agent Studio Designer: a live Model is chosen from this host's agent CLIs, then a model, and Apply binds it (the same one again freezes nothing)", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `al-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const wf = await create(view, "workflow", "Live");
  await wf.getByTestId("ncv-agents").getByTestId("ncv-new-agent").click();
  const edit = wf.getByTestId("as-d-agent-edit");
  await expect(edit).toBeVisible();
  const r1 = latest(await catalog(call, store, project), "Agent");
  await edit.getByTestId("as-d-agent-model").selectOption("__live");
  const live = edit.getByTestId("as-d-agent-live");
  await expect(live).toBeVisible();
  await expect(live.getByTestId("as-d-agent-live-provider")).toHaveValue("opencode");
  await live.getByTestId("as-d-agent-live-model").fill("fake/alpha");
  await expect(edit).toHaveAttribute("data-dirty", "true");
  await edit.getByTestId("as-d-agent-apply").click();
  await expect(shell(wf)).toContainText("Agent r2 frozen");
  await expect(wf.getByTestId("as-d-agent-live-now")).toContainText("Live: opencode · fake/alpha");
  const items = await catalog(call, store, project);
  expect(items.filter((i) => i.kind === "model").map((i) => i.name).sort()).toEqual(["Live opencode fake-alpha", "Local test model"]);
  const r2 = latest(items, "Agent");
  await expect(edit).toHaveAttribute("data-revision", r2);
  await expect(edit).toHaveAttribute("data-dirty", "false");

  // the same live Model again: r2 has that content already, so the inspector shows r2 as it is and the draft gains no
  // undo step (one Undo still restores r1)
  await edit.getByTestId("as-d-agent-model").selectOption("__live");
  await live.getByTestId("as-d-agent-live-model").fill("fake/alpha");
  await edit.getByTestId("as-d-agent-apply").click();
  await expect(shell(wf)).toContainText("Agent r2 already has this content");
  await expect(shell(wf)).not.toContainText("pins it now");
  await expect(edit).toHaveAttribute("data-dirty", "false");
  await expect(live).toHaveCount(0);
  await expect(wf.getByTestId("as-d-agent-live-now")).toContainText("Live: opencode · fake/alpha");
  await expect(edit).toHaveAttribute("data-revision", r2);
  const again = await catalog(call, store, project);
  expect(latest(again, "Agent")).toBe(r2);
  expect(again.filter((i) => i.kind === "model").map((i) => i.name).sort()).toEqual(["Live opencode fake-alpha", "Local test model"]);
  await wf.getByTestId("as-d-undo").click();
  await expect(edit).toHaveAttribute("data-revision", r1);
  expect(errs).toEqual([]);
});

test("Agent Studio Designer: after Apply and Undo the older Agent pin keeps its own ports, validates, freezes and survives a reload", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `ao-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const wf = await create(view, "workflow", "Old pin");
  await wf.getByTestId("ncv-agents").getByTestId("ncv-new-agent").click();
  await expect(op(wf, "Agent")).toBeVisible();
  const r1 = latest(await catalog(call, store, project), "Agent");
  await place(page, wf, "core.text-end@1", "End");
  await wf.getByTestId("ncv-in-text").selectOption("result");
  await selectNode(wf, "Agent");
  await wf.getByTestId("ncv-route-kind-done").selectOption("node");
  await wf.getByTestId("ncv-route-target-done").selectOption("End");
  await wf.getByTestId("as-d-save").click();
  await expect(wf.getByTestId("as-d-unsaved")).toHaveText("saved");

  // Apply moves the Agent on (result → answer); Undo puts the node back on r1, which the palette no longer offers
  await selectNode(wf, "Agent");
  const edit = wf.getByTestId("as-d-agent-edit");
  await edit.getByRole("button", { name: "Remove outputs result" }).click();
  await addPort(edit, "outputs", "answer", "Text");
  await edit.locator('[data-testid="as-agent-outcome"][data-name="done"] [data-testid="as-agent-outcome-port"][data-port="answer"]').check();
  await edit.getByTestId("as-d-agent-apply").click();
  await expect(shell(wf)).toContainText("Agent r2 frozen");
  const r2 = latest(await catalog(call, store, project), "Agent");
  await wf.getByTestId("as-d-undo").click();
  await expect(port(wf, "Agent", "result", "out")).toBeVisible();
  await expect(port(wf, "Agent", "answer", "out")).toHaveCount(0);
  const pal = (await call("GET", `/studio/stores/${store}/projects/${project}/palette?agents=${r1}`)).body;
  expect(pal.latest).toEqual([`agent.${r2}`]);
  expect(pal.handlers.some((h: { name: string }) => h.name === `agent.${r1}`)).toBe(true);

  // the old pin checks clean, freezes, and the frozen workflow pins r1
  await wf.getByTestId("as-d-validate").click();
  const diags = wf.getByTestId("as-d-diagnostics");
  await expect(diags).toHaveAttribute("data-state", "ready");
  await expect(diags).toHaveAttribute("data-count", "0");
  await expect(shell(wf)).toHaveText("valid");
  await wf.getByTestId("as-d-freeze").click();
  await expect.poll(async () => (await catalog(call, store, project)).find((i) => i.kind === "workflow" && i.name === "Old pin")?.revisions.length ?? 0).toBe(1);
  const wrev = latest(await catalog(call, store, project), "Old pin");
  const frozen = (await call("GET", `/studio/stores/${store}/revisions/${wrev}`)).body;
  expect(frozen.body.nodes.Agent).toMatchObject({ handler: `agent.${r1}`, role: `agent.${r1}` });

  // reopened from a reload, the r1 node still shows r1's ports and no diagnostic
  await page.reload();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  if (!(await page.getByTestId("as-panel").isVisible())) await page.getByTestId("activity-agentstudio").click();
  await page.getByTestId("as-store").selectOption(store);
  await page.getByTestId("as-picker-project").selectOption({ label: "Blank" });
  await components(view);
  await view.locator('[data-testid="as-item"][data-kind="workflow"][data-name="Old pin"]').click();
  await expect(port(wf, "Agent", "result", "out")).toBeVisible();
  await wf.getByTestId("as-d-validate").click();
  await expect(wf.getByTestId("as-d-diagnostics")).toHaveAttribute("data-count", "0");
  expect(errs).toEqual([]);
});

test("Agent Studio Designer: the live Model picker says the workflow offers no tools and what the chosen CLI itself may do", async ({ page }) => {
  const { errs } = await login(page);
  const { view } = await blankProject(page, `at-${Date.now().toString(36)}`);
  const wf = await create(view, "workflow", "Tools");
  await wf.getByTestId("ncv-agents").getByTestId("ncv-new-agent").click();
  const edit = wf.getByTestId("as-d-agent-edit");
  await edit.getByTestId("as-d-agent-model").selectOption("__live");
  await expect(edit.getByTestId("as-d-agent-live-tools")).toContainText("Workflow tools: none");
  await expect(edit.getByTestId("as-d-agent-live-behaviour")).toContainText("OpenCode runs with its own configured permissions");
  await expect(edit.getByTestId("as-d-agent-live-behaviour")).toContainText("Studio does not sandbox it");
  await edit.getByTestId("as-d-agent-live-provider").selectOption("codex");
  await expect(edit.getByTestId("as-d-agent-live-behaviour")).toContainText("read-only sandbox");
  await expect(edit).not.toContainText("fresh read-only");
  expect(errs).toEqual([]);
});

test("Agent Studio Designer: a live model ending in #level names its reasoning level", async ({ page }) => {
  const { errs } = await login(page);
  const { view } = await blankProject(page, `alv-${Date.now().toString(36)}`);
  const wf = await create(view, "workflow", "Level");
  await wf.getByTestId("ncv-agents").getByTestId("ncv-new-agent").click();
  const edit = wf.getByTestId("as-d-agent-edit");
  await edit.getByTestId("as-d-agent-model").selectOption("__live");
  await edit.getByTestId("as-d-agent-live-model").fill("#high");
  await edit.getByTestId("as-d-agent-apply").click();
  await expect(wf.getByTestId("as-d-agent-live-now")).toContainText("Live: opencode · its default model · reasoning level high.");
  await edit.getByTestId("as-d-agent-model").selectOption("__live");
  await edit.getByTestId("as-d-agent-live-model").fill("fake/alpha#low");
  await edit.getByTestId("as-d-agent-apply").click();
  await expect(wf.getByTestId("as-d-agent-live-now")).toContainText("Live: opencode · fake/alpha · reasoning level low.");
  expect(errs).toEqual([]);
});

test("Agent Studio Designer: an Agent edits files of its Task Force workspace only while its box is ticked", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `ws-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const wf = await create(view, "workflow", "Writes");
  await wf.getByTestId("ncv-agents").getByTestId("ncv-new-agent").click();
  await expect(op(wf, "Agent")).toBeVisible();
  const body = async (rev: string) => (await call("GET", `/studio/stores/${store}/revisions/${rev}`)).body.body;
  const r1 = latest(await catalog(call, store, project), "Agent");
  expect((await body(r1)).workspace).toBeUndefined();
  await selectNode(wf, "Agent");
  const edit = wf.getByTestId("as-d-agent-edit"), box = edit.getByTestId("as-d-agent-workspace");
  await expect(box).not.toBeChecked();
  await box.check();
  await edit.getByTestId("as-d-agent-apply").click();
  await expect(shell(wf)).toContainText("Agent r2 frozen");
  const r2 = latest(await catalog(call, store, project), "Agent");
  expect((await body(r2)).workspace).toBe("write");
  await expect(edit).toHaveAttribute("data-revision", r2);
  await expect(edit).toHaveAttribute("data-dirty", "false");
  await expect(box).toBeChecked();
  // unticking is an unapplied edit like any other (read is the default, frozen as no key); Reset ticks it again
  await box.uncheck();
  await expect(edit).toHaveAttribute("data-dirty", "true");
  await edit.getByTestId("as-d-agent-reset").click();
  await expect(box).toBeChecked();
  await expect(edit).toHaveAttribute("data-dirty", "false");
  // unticked and applied, the content is r1's (one revision per content): the node pins r1, the Agent stays at r2
  await box.uncheck();
  await edit.getByTestId("as-d-agent-apply").click();
  await expect(shell(wf)).toContainText("Agent r1 already has this content: this node pins it now");
  await expect(edit).toHaveAttribute("data-revision", r1);
  await expect(box).not.toBeChecked();
  await expect(box).toBeDisabled();
  await expect(wf.getByTestId("as-d-bound")).toHaveAttribute("data-revision", r1);
  expect(latest(await catalog(call, store, project), "Agent")).toBe(r2);
  expect(errs).toEqual([]);
});

test("Agent Studio Designer: an Apply back to an earlier revision's content pins that revision, and one Undo restores the newer one", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `back-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const wf = await create(view, "workflow", "Back");
  await wf.getByTestId("ncv-agents").getByTestId("ncv-new-agent").click();
  await expect(op(wf, "Agent")).toBeVisible();
  const r1 = latest(await catalog(call, store, project), "Agent");
  await selectNode(wf, "Agent");
  const edit = wf.getByTestId("as-d-agent-edit"), text = edit.getByTestId("as-d-agent-instructions");
  const first = await text.inputValue();
  await text.fill("Answer in one line.");
  await edit.getByTestId("as-d-agent-apply").click();
  await expect(shell(wf)).toContainText("Agent r2 frozen");
  const r2 = latest(await catalog(call, store, project), "Agent");
  await expect(edit).toHaveAttribute("data-revision", r2);
  await expect(edit).toHaveAttribute("data-dirty", "false");
  // the instructions put back: that content is r1 (one revision per content), so the node pins r1 and the Agent stays at r2
  await text.fill(first);
  await edit.getByTestId("as-d-agent-apply").click();
  await expect(shell(wf)).toContainText("Agent r1 already has this content: this node pins it now (Undo restores the old pin)");
  await expect(edit).toHaveAttribute("data-revision", r1);
  await expect(edit.getByTestId("as-d-agent-edit-old")).toContainText("This node pins r1; the Agent is at r2");
  await expect(edit.getByTestId("as-d-agent-retry")).toHaveCount(0);
  await expect(edit.getByTestId("as-d-agent-msg")).not.toHaveAttribute("data-error", "true");
  expect(latest(await catalog(call, store, project), "Agent")).toBe(r2);
  // one Undo: the newer pin, editable again
  await wf.getByTestId("as-d-undo").click();
  await expect(edit).toHaveAttribute("data-revision", r2);
  await expect(edit.getByTestId("as-d-agent-edit-old")).toHaveCount(0);
  await expect(text).toHaveValue("Answer in one line.");
  expect(errs).toEqual([]);
});

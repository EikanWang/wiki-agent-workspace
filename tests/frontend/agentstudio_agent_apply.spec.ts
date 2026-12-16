/** Agent Studio Designer: Apply in a project Agent's inspector, past the happy path. Changed output ports are
 * reconciled on the node (a new typed record, a read one kept with a note naming its reader) in one undoable step;
 * unapplied edits survive selecting another node; a palette refresh that fails after the freeze says so and Retry
 * finishes the re-pin; a live Model is picked from this host's agent CLIs (provider, then model). Each test adds its
 * own store; no live call is made (the e2e server's agent CLIs are fakes, and nothing here runs). */
import { expect, test, type Locator } from "@playwright/test";
import { blankProject, catalog, create, dat, latest, login, op, place, port, selectNode } from "./agentstudio_helpers";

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
  await page.route("**/api/v1/studio/stores/*/projects/*/palette", (r) => r.fulfill({ status: 503, contentType: "application/json", body: JSON.stringify({ error: { code: "busy", message: "injected refresh failure" } }) }));
  await wf.getByTestId("as-d-agent-apply").click();
  const msg = wf.getByTestId("as-d-agent-msg");
  await expect(msg).toContainText("Agent r2 is frozen, but this workflow was not re-pinned");
  await expect(msg).not.toContainText("Not applied");
  await expect(wf.getByTestId("as-d-agent-apply")).toBeDisabled();
  const r2 = latest(await catalog(call, store, project), "Agent");
  await page.unroute("**/api/v1/studio/stores/*/projects/*/palette");
  await wf.getByTestId("as-d-agent-retry").click();
  await expect(shell(wf)).toContainText("Agent r2 frozen: this node pins it now");
  await expect(wf.getByTestId("as-d-agent-edit")).toHaveAttribute("data-revision", r2);
  await expect(wf.getByTestId("as-d-agent-instructions")).toHaveValue("Answer briefly.");
  await expect(wf.getByTestId("as-d-agent-edit")).toHaveAttribute("data-dirty", "false");
  expect(errs).toEqual([]);
});

test("Agent Studio Designer: a live Model is chosen from this host's agent CLIs, then a model, and Apply binds it", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `al-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const wf = await create(view, "workflow", "Live");
  await wf.getByTestId("ncv-agents").getByTestId("ncv-new-agent").click();
  const edit = wf.getByTestId("as-d-agent-edit");
  await expect(edit).toBeVisible();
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
  expect(errs).toEqual([]);
});

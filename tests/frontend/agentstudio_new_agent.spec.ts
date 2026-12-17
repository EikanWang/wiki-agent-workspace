/** Agent Studio Designer: ＋ New Agent in a project workflow. One click creates a reusable project Agent (frozen r1,
 * with the shared local Model and a Skill of its own), places it and opens its inspector; Apply in the inspector
 * freezes r2 and re-pins the node (undoable); the draft keeps it over a reload; a second Agent is placed inside a
 * Loop; a failed request places nothing. Each test adds its own store. */
import { expect, test, type Locator } from "@playwright/test";
import { blankProject, type Call, catalog, components, create, latest, login, op, port, selectNode } from "./agentstudio_helpers";

test.use({ viewport: { width: 1680, height: 1100 } });
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

const defOf = async (call: Call, store: string, wf: Locator) => (await call("GET", `/studio/stores/${store}/definitions/${await wf.getAttribute("data-definition")}`)).body;
const nodeOf = async (call: Call, store: string, wf: Locator, path: string[]) => {
  let n = (await defOf(call, store, wf)).draft.body as { nodes: Record<string, any> };
  for (const p of path.slice(0, -1)) n = n.nodes[p];
  return n.nodes[path[path.length - 1]] as { handler: string; role?: string; skill?: string };
};
/** A saved Agent node's role and Skill ids are the ones its handler binds (`agent.<rev>`, `skill.<its Skill rev>`),
 *  and the server's check of the draft finds no bad binding. */
async function boundTo(call: Call, store: string, wf: Locator, path: string[], rev: string) {
  const n = await nodeOf(call, store, wf, path);
  const a = (await call("GET", `/studio/stores/${store}/agents/${(await call("GET", `/studio/stores/${store}/revisions/${rev}`)).body.definition}?revision=${rev}`)).body;
  expect({ handler: n.handler, role: n.role, skill: n.skill }).toEqual({ handler: `agent.${rev}`, role: `agent.${rev}`, skill: `skill.${a.body.skill}` });
  const d = (await defOf(call, store, wf)).draft;
  const v = (await call("POST", `/studio/stores/${store}/drafts/${d.draft}/validate`, {})).body;
  expect((v.diagnostics as { code: string }[]).filter((x) => x.code === "bad_binding")).toEqual([]);
}
async function addPort(edit: Locator, side: "inputs" | "outputs", name: string, type: string) {
  await edit.getByTestId(`as-agent-${side}-name`).fill(name);
  await edit.getByTestId(`as-agent-${side}-type`).selectOption(type);
  await edit.getByTestId(`as-agent-${side}-add`).click();
}

test("Agent Studio Designer: ＋ New Agent creates a project Agent, places it and opens its inspector; Apply freezes r2 and re-pins the node; Undo and a reload keep it consistent", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `na-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const wf = await create(view, "workflow", "Reader flow");
  const newAgent = wf.getByTestId("ncv-agents").getByTestId("ncv-new-agent");
  await expect(newAgent).toBeEnabled();
  await expect(newAgent).toHaveAttribute("title", /created and frozen as a reusable Agent/);
  await newAgent.click();
  await expect(op(wf, "Agent")).toBeVisible();
  await expect(wf.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "Agent");
  const edit = wf.getByTestId("as-d-agent-edit");
  await expect(edit.getByTestId("as-d-agent-name")).toHaveValue("Agent");
  await expect(edit.getByTestId("as-d-agent-skill")).toHaveValue("generated");
  await expect(port(wf, "Agent", "result", "out")).toBeVisible();
  let items = await catalog(call, store, project);
  const r1 = latest(items, "Agent");
  await expect(op(wf, "Agent")).not.toHaveAccessibleName(/\.rv_/);
  await expect(op(wf, "Agent")).not.toContainText(".rv_");
  // A newly placed Agent reads as a name. Its exact handler is still available by keyboard.
  const inspector = wf.getByTestId("ncv-node-inspector");
  const binding = inspector.getByTestId("ncv-node-tech");
  const toggle = binding.locator(":scope > summary");
  await expect(toggle).toBeVisible();
  expect(await inspector.innerText()).not.toMatch(/(?:agent|skill)\.rv_/);
  await toggle.press("Enter");
  await expect(inspector).toContainText(`agent.${r1}`, { useInnerText: true });
  await toggle.press("Enter");
  await expect(inspector).not.toContainText(r1, { useInnerText: true });
  expect(items.filter((i) => i.kind === "model").map((i) => i.name)).toEqual(["Local test model"]);
  expect(items.some((i) => i.kind === "skill" && i.name === "Agent skill")).toBe(true);
  await wf.getByTestId("as-d-save").click();
  await expect(wf.getByTestId("as-d-unsaved")).toHaveText("saved");
  await boundTo(call, store, wf, ["Agent"], r1);
  // the new Agent is in the Definitions list too, ready to place again
  await expect(wf.locator('[data-testid="ncv-def"][data-name="Agent"]')).toBeVisible();

  // configure: name, instructions, typed ports and the outcome, then Apply
  await edit.getByTestId("as-d-agent-name").fill("Reader");
  await edit.getByTestId("as-d-agent-instructions").fill("Answer the question from the evidence.");
  await addPort(edit, "inputs", "question", "Text");
  await addPort(edit, "inputs", "evidence", "Text");
  await edit.getByRole("button", { name: "Remove outputs result" }).click();
  await addPort(edit, "outputs", "answer", "Text");
  await edit.locator('[data-testid="as-agent-outcome"][data-name="done"] [data-testid="as-agent-outcome-port"][data-port="answer"]').check();
  await expect(edit).toHaveAttribute("data-dirty", "true");
  await edit.getByTestId("as-d-agent-apply").click();
  await expect(wf.getByTestId("as-msg").first()).toContainText("Reader r2 frozen: this node pins it now (renamed Agent → Reader)");
  items = await catalog(call, store, project);
  const r2 = latest(items, "Reader");
  expect(r2).not.toBe(r1);
  await expect(wf.getByTestId("as-d-bound")).toHaveAttribute("data-revision", r2);
  await expect(wf.getByTestId("as-d-agent-edit")).toHaveAttribute("data-revision", r2);
  await expect(wf.getByTestId("as-d-agent-name")).toHaveValue("Reader");
  // the node id placing derived from the Agent's name follows the rename; the inspector stays on it
  await expect(wf.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "Reader");
  await expect(port(wf, "Reader", "question", "in")).toBeVisible();
  await expect(port(wf, "Reader", "answer", "out")).toBeVisible();
  await expect(port(wf, "Reader", "result", "out")).toHaveCount(0);
  // the generated Skill followed the ports (its revision 2)
  const sk = items.find((i) => i.kind === "skill" && i.name === "Reader skill")!;
  expect(sk.revisions.length).toBe(2);

  // Undo restores the r1 pin and the old id in one step (the inspector says r1 is older), Redo the r2 pin
  await wf.getByTestId("as-d-undo").click();
  await expect(op(wf, "Agent")).toBeVisible();
  await selectNode(wf, "Agent");
  await expect(wf.getByTestId("as-d-bound")).toHaveAttribute("data-revision", r1);
  await expect(wf.getByTestId("as-d-agent-edit-old")).toBeVisible();
  await wf.getByTestId("as-d-redo").click();
  await expect(op(wf, "Reader")).toBeVisible();
  await selectNode(wf, "Reader");
  await expect(wf.getByTestId("as-d-bound")).toHaveAttribute("data-revision", r2);

  // the node is part of the draft: saved, reloaded and reopened it still pins r2
  await wf.getByTestId("as-d-save").click();
  await expect(wf.getByTestId("as-d-unsaved")).toHaveText("saved");
  // Apply changed the handler and regenerated the Skill: the node's role and Skill ids follow both
  await boundTo(call, store, wf, ["Reader"], r2);
  await page.reload();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  if (!(await page.getByTestId("as-panel").isVisible())) await page.getByTestId("activity-agentstudio").click();
  await page.getByTestId("as-store").selectOption(store);
  await page.getByTestId("as-picker-project").selectOption({ label: "Blank" });
  await components(view);
  await view.locator('[data-testid="as-item"][data-kind="workflow"][data-name="Reader flow"]').click();
  await expect(op(wf, "Reader")).toBeVisible();
  await selectNode(wf, "Reader");
  await expect(wf.getByTestId("as-d-agent-edit")).toHaveAttribute("data-revision", r2);
  await expect(wf.getByTestId("as-d-agent-name")).toHaveValue("Reader");

  // Undo of a placement removes the node; the Agent stays in the project
  await wf.getByTestId("ncv-agents").getByTestId("ncv-new-agent").click();
  await expect(op(wf, "Agent")).toBeVisible();
  await wf.getByTestId("as-d-undo").click();
  await expect(op(wf, "Agent")).toHaveCount(0);
  items = await catalog(call, store, project);
  expect(items.filter((i) => i.kind === "agent").map((i) => i.name).sort()).toEqual(["Agent", "Reader"]);
  expect(errs).toEqual([]);
});

test("Agent Studio Designer: ＋ New Agent places inside the selected Loop; a failed request places nothing", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `nl-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const wf = await create(view, "workflow", "Loop flow");
  await wf.locator('[data-testid="ncv-stencil"][data-stencil="loop"]').click();
  await expect(wf.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "loop");
  await wf.getByTestId("ncv-agents").getByTestId("ncv-new-agent").click();
  await expect(wf.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "loop/Agent");
  await expect(wf.getByTestId("as-d-agent-edit")).toBeVisible();
  const r1 = latest(await catalog(call, store, project), "Agent");
  await wf.getByTestId("as-d-save").click();
  await expect(wf.getByTestId("as-d-unsaved")).toHaveText("saved");
  await boundTo(call, store, wf, ["loop", "Agent"], r1);
  // Apply inside the Loop re-pins the nested node: its role and Skill ids follow the new handler there too
  await wf.getByTestId("as-d-agent-instructions").fill("Count down.");
  await addPort(wf.getByTestId("as-d-agent-edit"), "outputs", "left", "Text");
  await wf.getByTestId("as-d-agent-apply").click();
  await expect(wf.getByTestId("as-msg").first()).toContainText("Agent r2 frozen: this node pins it now");
  const n2 = latest(await catalog(call, store, project), "Agent");
  await wf.getByTestId("as-d-save").click();
  await expect(wf.getByTestId("as-d-unsaved")).toHaveText("saved");
  await boundTo(call, store, wf, ["loop", "Agent"], n2);

  // a refused request: an error, no node and no new Agent
  await page.route("**/api/v1/studio/stores/*/projects/*/agents", (r) => r.fulfill({ status: 500, contentType: "application/json", body: JSON.stringify({ error: { code: "boom", message: "injected failure" } }) }));
  const before = (await defOf(call, store, wf)).draft?.body;
  await wf.getByTestId("ncv-agents").getByTestId("ncv-new-agent").click();
  await expect(wf.getByText(/＋ New Agent failed — .*Nothing was created or placed/)).toBeVisible();
  await expect(op(wf, "loop/Agent_2")).toHaveCount(0);
  await expect(wf.getByTestId("ncv-agents").getByTestId("ncv-new-agent")).toBeEnabled();
  expect((await catalog(call, store, project)).filter((i) => i.kind === "agent").length).toBe(1);
  if (before) expect((await defOf(call, store, wf)).draft.body).toEqual(before);
  await page.unroute("**/api/v1/studio/stores/*/projects/*/agents");
  expect(errs).toEqual([]);
});

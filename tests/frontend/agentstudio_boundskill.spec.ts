/** Open bound Skill on the Agent Studio canvas: the placed Agent of a frozen revision opens the Studio Skill revision
 * its Agent revision pins, in the Designer's dock (WAW's Skill package editor on the store's package drafts), even
 * when a newer Skill revision exists. The workflow engine's bound Skill view is not asked.
 *
 * The test adds its own store, so nothing depends on an earlier test. */
import { expect, test, type Locator } from "@playwright/test";
import { blankProject, type Call, catalog, components, create, freeze, input, latest, login, place, selectNode, shellMsg, skill, designerCanvas } from "./agentstudio_helpers";

test.use({ viewport: { width: 1680, height: 1100 } });
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

const SKILL = `---
name: take-width
description: Take up to width from remaining.
parameters: [remaining, width]
requires:
  nonnegative: "remaining >= 0"
  positive: "width > 0"
outputs:
  taken: "min(remaining, width)"
  left: "remaining - min(remaining, width)"
---
# Take width

Take at most width from remaining.
`;
const SKILL2 = SKILL.replace("Take at most width from remaining.", "Take at most width from remaining, never more.");

async function takeAgent(view: Locator, call: Call, store: string, project: string) {
  await skill(view, "Take skill", "take-width", SKILL);
  let ed = await create(view, "model", "Take model");
  await ed.getByTestId("as-model-provider").selectOption("provider.expr@1");
  await freeze(ed);
  ed = await create(view, "agent", "Take");
  for (const [side, ports] of [["inputs", { remaining: "Integer", width: "Integer" }], ["outputs", { left: "Integer", taken: "Integer" }]] as const) {
    for (const [p, t] of Object.entries(ports)) {
      await ed.getByTestId(`as-agent-${side}-name`).fill(p);
      await ed.getByTestId(`as-agent-${side}-type`).selectOption(t);
      await ed.getByTestId(`as-agent-${side}-add`).click();
    }
  }
  await ed.getByTestId("as-agent-outcome-name").fill("done");
  await ed.getByTestId("as-agent-outcome-add").click();
  await ed.getByTestId("as-agent-instructions").fill("Take.");
  await ed.getByTestId("as-agent-model").selectOption({ label: "Take model · r1" });
  await ed.getByTestId("as-agent-skill").selectOption({ label: "Take skill · r1" });
  await freeze(ed);
  return latest(await catalog(call, store, project), "Take");
}

test("Agent Studio Open bound Skill: the placed Agent of a frozen revision opens the Studio Skill revision it pins in the dock's package editor, not the newer one and not the workflow engine's bound Skill", async ({ page }) => {
  test.setTimeout(240000);
  const { call, errs } = await login(page);
  const engine: string[] = [];
  page.on("request", (r) => { if (new URL(r.url()).pathname.startsWith("/api/v1/skill-packages/bound")) engine.push(r.url()); });
  const store = `bs-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const agent = await takeAgent(view, call, store, project);
  const skillDef = (await catalog(call, store, project)).find((i) => i.name === "Take skill")!.definition;
  const skill1 = latest(await catalog(call, store, project), "Take skill");

  // a newer Skill revision the Agent does not pin
  await components(view);
  await view.locator('[data-testid="as-item"][data-kind="skill"][data-name="Take skill"]').click();
  let ed = view.getByTestId("as-editor");
  await expect(ed).toHaveAttribute("data-kind", "skill");
  let skp = ed.getByTestId("skp-view");
  await skp.getByTestId("skp-source").fill(SKILL2);
  await skp.getByTestId("skp-save").click();
  await expect(skp.getByTestId("skp-msg")).toContainText("Saved as snapshot");
  await skp.getByTestId("skp-check").click();
  await expect(skp.getByTestId("skp-check-state")).toHaveAttribute("data-state", "passed");
  await ed.getByTestId("as-skill-adopt").click();
  await expect(shellMsg(ed)).toContainText("package snapshot adopted");
  await freeze(ed, 2);
  const skill2 = latest(await catalog(call, store, project), "Take skill");
  expect(skill2).not.toBe(skill1);

  // remaining, width -> A (the Agent) -> End; unsaved, the binding is not resolved
  const wf = await create(view, "workflow", "Take once");
  const cv = designerCanvas(wf);
  await input(cv, "remaining");
  await input(cv, "width");
  await place(page, cv, `agent.${agent}`, "A");
  await cv.getByTestId("ncv-in-remaining").selectOption("remaining");
  await cv.getByTestId("ncv-in-width").selectOption("width");
  await place(page, cv, "core.pair-end@1", "End");
  await cv.getByTestId("ncv-in-left").selectOption("left");
  await cv.getByTestId("ncv-in-taken").selectOption("taken");
  await selectNode(cv, "A");
  await cv.getByTestId("ncv-route-kind-done").selectOption("node");
  await cv.getByTestId("ncv-route-target-done").selectOption("End");
  await expect(cv.getByTestId("ncv-skill-unresolved")).toBeVisible();
  await expect(cv.getByTestId("ncv-open-skill")).toHaveCount(0);
  await expect(wf.getByTestId("ncv-diagnostics")).toHaveAttribute("data-state", "ready");
  await expect(wf.getByTestId("ncv-diagnostics")).toHaveAttribute("data-count", "0");
  await wf.getByTestId("as-d-freeze").click();
  await expect(wf).toHaveAttribute("data-saved", "1");

  // the Skill's editor left an open draft of it from r2 (an editor opens a frozen Skill on a draft)
  const before = (await call("GET", `/studio/stores/${store}/definitions/${skillDef}`)).body.draft;
  expect(before?.baseRevision).toBe(skill2);

  // frozen: Open bound Skill lands on Take skill r1 in the dock, with r1's bytes; the canvas stays
  await selectNode(cv, "A");
  await cv.getByTestId("ncv-open-skill").click();
  const dock = wf.getByTestId("as-dock");
  await expect(dock).toHaveAttribute("data-tab", "component");
  ed = dock.getByTestId("as-editor");
  await expect(ed).toHaveAttribute("data-kind", "skill");
  await expect(ed).toHaveAttribute("data-definition", skillDef);
  await expect(ed).toHaveAttribute("data-revision", skill1);
  await expect(ed.getByTestId("as-editor-state")).toContainText("revision 1");
  await expect(ed.getByTestId("as-editor-pinned")).toHaveAttribute("data-revision", skill1);
  await expect(ed.getByTestId("as-editor-pinned")).toContainText("Take skill r1: the Skill the Agent at A pins in revision 1");
  // the open draft starts from r2: the package shown is r1's own, and nothing would freeze or adopt the draft here
  await expect(ed.getByTestId("as-editor-pinned-draft")).toBeVisible();
  await expect(ed.getByTestId("as-skill")).toHaveAttribute("data-origin", "revision");
  await expect(ed.getByTestId("as-freeze")).toBeDisabled();
  await expect(ed.getByTestId("as-skill-adopt")).toBeDisabled();
  skp = ed.getByTestId("skp-view");
  await expect(skp.getByTestId("skp-origin")).toHaveAttribute("title", /Take skill r1 \(Studio Skill revision\)/);
  await expect(skp.getByTestId("skp-source")).toHaveAttribute("data-path", "SKILL.md");
  await expect(skp.getByTestId("skp-source")).toHaveValue(SKILL);
  await expect(page.locator('[data-testid="skp-view"][data-mode="bound"]')).toHaveCount(0);
  await expect(cv.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "A");
  await expect(wf).toBeVisible();

  // the store's own resolution names the same revision; the engine's bound Skill route was never asked
  const rev = (await call("GET", `/studio/stores/${store}/definitions/${(await wf.getAttribute("data-definition"))!}`)).body.revision;
  const bound = (await call("GET", `/studio/stores/${store}/revisions/${rev}/skill?path=A`)).body;
  expect(bound.skill).toBe(skill1);
  const after = (await call("GET", `/studio/stores/${store}/definitions/${skillDef}`)).body.draft;
  expect([after.draft, after.generation, after.baseRevision]).toEqual([before.draft, before.generation, skill2]);
  expect(engine).toEqual([]);
  expect(errs).toEqual([]);
});

/** AGENTS.md files in Agent Studio (backend studio/agentsmd.py): an AGENTS.md component is written (project-wide or
 * per Agent) and frozen like any component; an Agent chooses its files in order, inherits the project-wide ones,
 * previews what it is given, and its next revision pins them. Each test adds its own store. */
import { expect, test } from "@playwright/test";
import { blankProject, type Call, catalog, components, create, freeze, latest, login, selectNode } from "./agentstudio_helpers";

/** A frozen revision of an AGENTS.md component made through the API (the next one when `definition` is given). */
async function mdRevision(call: Call, store: string, project: string, name: string, text: string, definition?: string) {
  const api = `/studio/stores/${store}`;
  const body = { text, scope: "project" };
  const d = (await call("POST", `${api}/drafts`, definition ? { project, definition, body, requestId: `md-${text.length}-${Date.now()}` }
    : { project, kind: "agentsmd", name, body, layout: {}, requestId: `md-${name}-${Date.now()}` })).body;
  const cur = (await call("GET", `${api}/drafts/${d.draft}`)).body;
  const f = await call("POST", `${api}/drafts/${d.draft}/freeze`, { generation: cur.generation, requestId: `mdf-${Date.now()}` });
  expect(f.status, JSON.stringify(f.body)).toBe(201);
  return { definition: d.definition as string, revision: f.body.revision as string };
}

test.use({ viewport: { width: 1680, height: 1100 } });
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

test("Agent Studio AGENTS.md: write project-wide and per-Agent files, choose them for an Agent in order, preview and freeze the pins", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `amd-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);

  // a project-wide file: an empty one is refused at its field
  let ed = await create(view, "agentsmd", "Team rules");
  await expect(ed.getByTestId("as-agentsmd-form")).toBeVisible();
  await expect(ed.locator('[data-testid="as-field-error"][data-path="text"]')).toHaveAttribute("data-code", "empty_agents_md");
  await ed.getByTestId("as-agentsmd-scope").selectOption("project");
  await ed.getByTestId("as-agentsmd-text").fill("# Team\nAnswer in English.");
  await expect(ed.locator('[data-testid="as-field-error"][data-path="text"]')).toHaveCount(0);
  await freeze(ed);
  ed = await create(view, "agentsmd", "Reader rules");
  await ed.getByTestId("as-agentsmd-text").fill("# Reader\nQuote the evidence.");
  await ed.getByTestId("as-agentsmd-description").fill("for the Reader only");
  await freeze(ed);

  // an Agent (made through the API, frozen) chooses them
  const a = (await call("POST", `/studio/stores/${store}/projects/${project}/agents`, { requestId: `na-${Date.now()}`, name: "Reader" })).body;
  expect(a.revision).toBeTruthy();
  await page.reload();  // the component list reads the catalog again
  await components(view);
  await view.locator('[data-testid="as-item"][data-kind="agent"][data-name="Reader"]').click();
  ed = view.getByTestId("as-library-space").getByTestId("as-editor");
  await expect(ed).toHaveAttribute("data-kind", "agent");
  const choice = ed.getByTestId("as-agentsmd-choice");
  await expect(choice).toHaveAttribute("data-on", "false");
  await choice.getByTestId("as-agentsmd-on").check();
  await expect(choice).toHaveAttribute("data-on", "true");
  await expect(choice.getByTestId("as-agentsmd-inherit")).toBeChecked();
  await expect(choice.getByTestId("as-agentsmd-isolate")).toBeChecked();
  await choice.getByTestId("as-agentsmd-add-select").selectOption({ label: "Reader rules · r1" });
  await choice.getByTestId("as-agentsmd-add").click();
  await expect(choice.getByTestId("as-agentsmd-file")).toHaveCount(1);
  await choice.getByTestId("as-agentsmd-preview").click();
  const out = choice.getByTestId("as-agentsmd-preview-out");
  await expect(out.getByTestId("as-agentsmd-preview-file")).toHaveCount(2);
  await expect(out.getByTestId("as-agentsmd-preview-file").first()).toHaveAttribute("data-inherited", "true");
  await expect(out.getByTestId("as-agentsmd-preview-file").first()).toContainText("Team rules");
  await expect(out.getByTestId("as-agentsmd-preview-file").nth(1)).toContainText("Reader rules");
  await expect(out).toHaveAttribute("data-isolate", "true");
  await freeze(ed, 2);

  const items = await catalog(call, store, project);
  const rev = latest(items, "Reader");
  const body = (await call("GET", `/studio/stores/${store}/revisions/${rev}`)).body.body;
  expect(body.agentsMd.files).toEqual([latest(items, "Reader rules")]);
  expect(body.agentsMd.inherited).toEqual([latest(items, "Team rules")]);
  expect(body.agentsMd.inherit).toBe(true);
  const pv = (await call("POST", `/studio/stores/${store}/projects/${project}/agents-md/preview`, { revision: rev })).body;
  expect(pv.files.map((f: { name: string }) => f.name)).toEqual(["Team rules", "Reader rules"]);
  expect(pv.stale).toBe(false);
  expect(errs).toEqual([]);
});

test("Agent Studio Designer AGENTS.md: a stale pin is refreshed without other edits, and an older revision still previews its own pins", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `amd2-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const team = await mdRevision(call, store, project, "Team", "Team v1.");
  const wf = await create(view, "workflow", "Uses rules");
  await wf.getByTestId("ncv-agents").getByTestId("ncv-new-agent").click();
  await selectNode(wf, "Agent");
  let edit = wf.getByTestId("as-d-agent-edit");
  const choice = edit.getByTestId("as-agentsmd-choice");
  await choice.getByTestId("as-agentsmd-on").check();
  await expect(choice).toHaveAttribute("data-pinned", "false");
  await edit.getByTestId("as-d-agent-apply").click();
  await expect(wf.getByTestId("as-msg").first()).toContainText("Agent r2 frozen");
  await expect(edit.getByTestId("as-agentsmd-choice")).toHaveAttribute("data-pinned", "true");

  // a new revision of the project-wide file: the frozen Agent's preview says its pin is old, and offers the refresh
  await mdRevision(call, store, project, "Team", "Team v2.", team.definition);
  await edit.getByTestId("as-agentsmd-preview").click();
  let out = edit.getByTestId("as-agentsmd-preview-out");
  await expect(out).toHaveAttribute("data-stale", "true");
  await expect(out.getByTestId("as-agentsmd-prompt")).toContainText("Team v1.");
  await expect(edit.getByTestId("as-d-agent-apply")).toBeDisabled();  // nothing else was edited
  await out.getByTestId("as-agentsmd-refresh").click();
  await expect(wf.getByTestId("as-msg").first()).toContainText("Agent r3 frozen");
  edit = wf.getByTestId("as-d-agent-edit");
  await edit.getByTestId("as-agentsmd-preview").click();
  out = edit.getByTestId("as-agentsmd-preview-out");
  await expect(out).toHaveAttribute("data-stale", "false");
  await expect(out.getByTestId("as-agentsmd-prompt")).toContainText("Team v2.");

  // Undo pins r2 again: its inspector is read-only, yet its preview shows the files r2 pins (and no refresh)
  await wf.getByTestId("as-d-undo").click();
  await expect(edit).toHaveAttribute("data-revision", /.+/);
  await expect(edit.getByTestId("as-agentsmd-on")).toBeDisabled();
  await edit.getByTestId("as-agentsmd-preview").click();
  out = edit.getByTestId("as-agentsmd-preview-out");
  await expect(out).toHaveAttribute("data-stale", "true");
  await expect(out.getByTestId("as-agentsmd-prompt")).toContainText("Team v1.");
  await expect(out.getByTestId("as-agentsmd-refresh")).toHaveCount(0);
  expect(errs).toEqual([]);
});

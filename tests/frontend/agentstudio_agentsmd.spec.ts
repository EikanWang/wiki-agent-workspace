/** AGENTS.md files in Agent Studio (backend studio/agentsmd.py): an AGENTS.md component is written (project-wide or
 * per Agent) and frozen like any component; an Agent chooses its files in order, inherits the project-wide ones,
 * previews what it is given, and its next revision pins them. Each test adds its own store. */
import { expect, test } from "@playwright/test";
import { blankProject, catalog, components, create, freeze, latest, login } from "./agentstudio_helpers";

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

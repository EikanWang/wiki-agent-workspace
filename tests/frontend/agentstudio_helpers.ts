/** Shared steps of the Agent Studio browser tests (agentstudio_*.spec.ts): log in, add a workspace (a store) with a blank
 * project, create a component in its editor, validate and freeze it, write a Skill in the embedded package editor,
 * and the canvas locators. Every component and graph is made from an empty project through the UI. */
import { expect, type Locator, type Page } from "@playwright/test";

export const TOKEN = "test-access-token-0123456789abcdef";
export type Call = (method: string, url: string, body?: unknown) => Promise<{ status: number; body: any }>;

export async function login(page: Page): Promise<{ call: Call; errs: string[] }> {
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
  return { call, errs };
}

/** Set up the Personal workspace (idempotent) so opening Studio on Projects does not set it up mid-test: specs that
 * count the page's own Studio writes start counting after this. */
export async function personalReady(call: Call) {
  const r = await call("POST", "/studio/stores/default/init");
  expect(r.status).toBe(200);
  expect(r.body.ready).toBe(true);
}

export async function openStudio(page: Page, area: "projects" | "teams" | "workflows" | "packages" | "components") {
  const activity = page.getByTestId("activity-agentstudio"), section = page.getByTestId("as-section");
  if (!(await section.isVisible())) await activity.click();
  await section.selectOption(area);
  await expect(section).toHaveValue(area);
}

export async function reopenStudio(page: Page, area: string) {
  await page.getByTestId("activity-sessions").click();
  await expect(page.getByTestId("as-view")).toBeHidden();
  await page.getByTestId("activity-agentstudio").click();
  await expect(page.getByTestId("as-section")).toHaveValue(area);
}

export async function newStore(page: Page, store: string) {
  const panel = page.getByTestId("as-panel"), view = page.getByTestId("as-view");
  if (!(await panel.isVisible())) await page.getByTestId("activity-agentstudio").click();
  await expect(panel).toBeVisible();
  await panel.getByTestId("as-settings").click();
  await panel.getByTestId("as-new-store").fill(store);
  await panel.getByTestId("as-new-store-go").click();
  // the workspace picker shows only with more than one workspace: the view names the open one either way
  await expect(view).toHaveAttribute("data-store", store);
  await expect(panel.getByTestId("as-project-new")).toBeEnabled();
  return { panel, view };
}

/** Open the starter workflow, then return to the project's component list for component authoring. */
export async function blankProject(page: Page, store: string, name = "Blank"): Promise<{ panel: Locator; view: Locator; project: string }> {
  const { panel, view } = await newStore(page, store);
  await panel.getByTestId("as-project-new").click();
  await panel.getByTestId("as-new-project").fill(name);
  await panel.getByTestId("as-new-project-go").click();
  await expect(view.getByTestId("as-workflow").getByTestId("as-title")).toHaveText(name);
  await components(view);
  return { panel, view, project: (await view.getAttribute("data-project"))! };
}

/** Enter the project Library and choose the component editor. */
export async function components(view: Locator) {
  const button = view.getByTestId("as-tab-library"), list = view.getByTestId("as-components");
  await button.click();
  await view.getByTestId("as-library-components").click();
  await expect(list).toBeVisible();
}

/** Create a component: its editor opens on a new draft. */
export async function create(view: Locator, kind: string, name: string): Promise<Locator> {
  await components(view);
  await view.getByTestId("as-new-kind").selectOption(kind);
  await view.getByTestId("as-new-name").fill(name);
  await view.getByTestId("as-new-go").click();
  if (kind === "workflow") {
    const wf = view.getByTestId("as-workflow");
    await expect(wf.getByTestId("as-title")).toHaveText(name);
    return wf;
  }
  const ed = view.getByTestId("as-library-space").getByTestId("as-editor");
  await expect(ed).toHaveAttribute("data-kind", kind);
  await expect(ed.getByTestId("as-title")).toHaveText(name);
  return ed;
}
export const shellMsg = (ed: Locator) => ed.getByTestId("as-msg").first();
/** Validate and freeze the next revision of the open component. */
export async function freeze(ed: Locator, n = 1) {
  await ed.getByTestId("as-validate").click();
  await expect(shellMsg(ed)).toHaveText("valid");
  await ed.getByTestId("as-freeze").click();
  await expect(shellMsg(ed)).toHaveText(`revision ${n} frozen`);
  await expect(ed).toHaveAttribute("data-draft", "false");
}
/** A Skill written in the embedded package editor: rename the root, type SKILL.md, save, check, adopt, freeze. */
export async function skill(view: Locator, name: string, root: string, text: string): Promise<Locator> {
  const ed = await create(view, "skill", name);
  const skp = ed.getByTestId("skp-view");
  await expect(skp.getByTestId("skp-source")).toHaveAttribute("data-path", "SKILL.md");
  await skp.getByTestId("skp-root").click();
  await skp.getByTestId("skp-root-name").fill(root);
  await skp.getByTestId("skp-root-apply").click();
  await expect(skp.getByTestId("skp-title")).toHaveText(root);
  await skp.getByTestId("skp-source").fill(text);
  await skp.getByTestId("skp-save").click();
  await expect(skp.getByTestId("skp-msg")).toContainText("Saved as snapshot");
  await skp.getByTestId("skp-check").click();
  await expect(skp.getByTestId("skp-check-state")).toHaveAttribute("data-state", "passed");
  await expect(ed.getByTestId("as-skill-adopt")).toBeEnabled();
  await ed.getByTestId("as-skill-adopt").click();
  await expect(shellMsg(ed)).toContainText("package snapshot adopted");
  await freeze(ed);
  return ed;
}
export type CatalogItem = { definition: string; kind: string; name: string; category?: string | null; revisions: { revision: string; number: number }[] };
export const catalog = async (call: Call, store: string, project: string) =>
  (await call("GET", `/studio/stores/${store}/projects/${project}/catalog`)).body.definitions as CatalogItem[];
export const latest = (items: CatalogItem[], name: string) => {
  const i = items.find((x) => x.name === name)!;
  return i.revisions[i.revisions.length - 1].revision;
};

// the shared canvas
export const op = (v: Locator, node: string) => v.locator(`[data-testid="dat-op"][data-node="${node}"]`);
export const dat = (v: Locator, key: string) => v.locator(`[data-testid="dat-node"][data-data="${key}"]`);
export const port = (v: Locator, node: string, name: string, dir: "in" | "out" | "outcome") => v.locator(`[data-testid="ncv-port"][data-node="${node}"][data-port="${name}"][data-dir="${dir}"]`);
export const stencil = (v: Locator, id: string) => v.locator(`[data-testid="ncv-stencil"][data-stencil="${id}"]`);
export const route = (v: Locator, from: string, outcome: string) => v.locator(`[data-testid="dat-route"][data-from="${from}"][data-outcome="${outcome}"]`);
export async function rename(v: Locator, field: string, to: string) {
  await v.getByTestId(field).fill(to);
  await v.getByTestId(`${field}-apply`).click();
}
/** A Designer's canvas together with its inspector, which is drawn in the side panel beside it (the first match of
    `scope`: the Designer itself, not a child kept in it). */
export function designerCanvas(scope: Locator) {
  const cv = scope.getByTestId("as-d-canvas").first();
  return cv.or(cv.locator("xpath=following-sibling::aside[1]/*[@data-testid='as-side-inspector']"));
}
export async function selectNode(v: Locator, node: string) {
  await op(v, node).focus();
  // Enter on the selected node opens a call's child workflow (Open child): a selected node is only focused
  const ins = v.getByTestId("ncv-node-inspector");
  if (!(await ins.count()) || (await ins.first().getAttribute("data-node")) !== node) await op(v, node).press("Enter");
  await expect(v.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", node);
}
export async function selectData(v: Locator, key: string) {
  await dat(v, key).focus();
  await dat(v, key).press("Enter");
  await expect(v.getByTestId("ncv-data-inspector")).toHaveAttribute("data-data", key);
}
/** A run input: a Data stencil named, typed Integer and read from the run input of the same name. */
export async function input(v: Locator, name: string, type = "Integer") {
  await stencil(v, "data").click();
  const data = v.getByTestId("ncv-data-inspector");
  await expect(data).toHaveAttribute("data-data", "data");
  await rename(v, "ncv-data-name", name);
  await expect(data).toHaveAttribute("data-data", name);
  await v.getByTestId("ncv-data-type").selectOption(type);
  await v.getByTestId("ncv-data-origin").selectOption("input");
  await v.getByTestId("ncv-data-input").fill(name);
}
/** Place a registered stencil with the keyboard (focus, Enter) and name the new node. */
export async function place(page: Page, v: Locator, ref: string, name: string) {
  await stencil(v, ref).focus();
  await page.keyboard.press("Enter");
  await rename(v, "ncv-name", name);
  await expect(v.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", name);
}

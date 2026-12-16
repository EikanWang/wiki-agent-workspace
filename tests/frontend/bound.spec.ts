/** Open bound Skill / Return to workflow (requirements V7, modules/03-Skills.md §4–§5.1), against the real backend:
 * the workflow host's binding resolver (backend/app/workflows/bindings.py) answers every request here. The two
 * shipped schema-2 workflows give the six legacy bindings, `skill-editor-probe` the native one, `latency-canvas`
 * the native graph that has none.
 *
 * Nothing is mocked. One test rewrites a request on its way out (the digest of a Create draft) so that the real
 * server refuses it; it says so where it does. The one state the resolver never produces (`sourceAccess: "denied"`)
 * is the small mocked test at the end of skills.spec.ts. */
import { expect, test, type Locator, type Page } from "@playwright/test";
import { openStudio } from "./agentstudio_helpers";
import fs from "fs";
import path from "path";

const TOKEN = "test-access-token-0123456789abcdef";
const WORKFLOWS = path.join(__dirname, "..", "..", "backend", "app", "workflows");
const WIKI = "wiki-evidence-review", PERF = "kernel-performance-optimization", PROBE = "skill-editor-probe", LATENCY = "latency-canvas";
// modules/03-Skills.md §4.2: workflow, node path → handler, role, Skill revision, outcome, next node
const LEGACY: [string, string, string, string, string, string, string][] = [
  [WIKI, "review_loop/research", "wiki.research", "wiki.research", "wiki.research@1", "done", "source_review"],
  [WIKI, "review_loop/source_review", "wiki.source_review", "wiki.source_review", "wiki.source_review@2", "done", "source_gate"],
  [WIKI, "review_loop/write", "wiki.write", "wiki.write", "wiki.write@2", "done", "final_review"],
  [WIKI, "review_loop/final_review", "wiki.final_review", "wiki.final_review", "wiki.final_review@2", "done", "review_gate"],
  [PERF, "optimization_loop/propose", "perf.propose", "perf.propose", "perf.propose@1", "done", "select"],
  [PERF, "optimization_loop/experiment", "perf.implement_plan", "perf.implement", "perf.implement@1", "candidate", "validate"],
];

test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

type Call = (method: string, url: string, body?: unknown) => Promise<{ status: number; body: any }>;
interface Ctx { view: Locator; call: Call; errs: string[]; /** The next browser dialog whose text has `text` is accepted (any other dialog fails the test). */ accept: (text: string) => void }

/** Log in and show Studio Workflows; the workflows named and every Skill package draft are deleted first. */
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
  for (const d of (await call("GET", "/skill-packages/drafts")).body.drafts) await call("DELETE", `/skill-packages/drafts/${d.id}`);
  await openStudio(page, "workflows");
  await expect(page.getByTestId("wf-list")).toBeVisible();
  return { view: page.locator('[data-testid="wf-view"]:not([data-native])'), call, errs, accept: (text) => { expected.push(text); } };
}

const item = (page: Page, id: string) => page.locator(`[data-testid="wf-item"][data-wf="${id}"]`);
const box = (view: Locator, key: string) => view.locator(`[data-testid="wf-canvas"] [data-testid="wf-node"][data-node="${key}"]`);
/** Select a node on the design canvas (near its top edge: the header of a loop, whose body its nodes cover). */
const pick = async (view: Locator, key: string) => {
  const rect = box(view, key).locator("> rect");
  await rect.evaluate(el => el.scrollIntoView({ block: "start", inline: "center" }));
  await rect.click({ position: { x: 60, y: 8 } });
};
const bound = (page: Page) => page.locator('[data-testid="skp-view"][data-mode="bound"]');
const draftView = (page: Page) => page.locator('[data-testid="skp-view"][data-mode="draft"]');
const q = (wf: string, revision: number, nodePath: string) => `/skill-packages/bound?host=local&workflow=${wf}&revision=${revision}&path=${nodePath}`;
const registryDigest = async (call: Call, release: string) => (await call("GET", `/workflows/registry?release=${encodeURIComponent(release)}`)).body.digest as string;
const lf = (s: string) => s.replace(/\r\n?/g, "\n");

async function install(page: Page, id: string) {
  await page.getByTestId("wf-template").selectOption(id);
  await page.getByTestId("wf-install").click();
  await expect(item(page, id)).toBeVisible();
  await expect(page.locator('[data-testid="wf-keep"][data-shown="true"] [data-testid="wf-view"]')).toBeVisible();
}

/** Ask the app for the bound Skill of a node, as the editors do (SkillPackageEditor.boundSkillId + openSkillPackage). */
const ask = (page: Page, workflow: string, revision: number, nodePath: string[], returnTo?: string) => page.evaluate((id) => { window.dispatchEvent(new CustomEvent("waw:open-skill-package", { detail: { id } })); },
  `skp:bound:${Buffer.from(JSON.stringify({ host: "local", workflow, revision, nodePath, returnTo })).toString("base64url")}`);

/** Mark the DOM of the workflow view shown: a view that is mounted again would not carry the mark. */
const mark = (page: Page, value: string) => page.evaluate((v) => { (document.querySelector('[data-testid="wf-view"]') as HTMLElement).dataset.e2eMark = v; }, value);
const marked = (page: Page) => page.evaluate(() => (document.querySelector('[data-testid="wf-view"]') as HTMLElement | null)?.dataset.e2eMark ?? null);

/** The rows of the Binding block that say what was asked for and what the host resolved. */
async function expectBinding(page: Page, want: Record<string, string>) {
  const block = bound(page).getByTestId("skp-binding");
  for (const [key, text] of Object.entries(want)) {
    const cell = block.getByTestId(`skp-binding-${key}`).locator("td");
    if (key === "outcomes") await expect(cell.locator("[data-outcome]").filter({ hasText: text })).toHaveText(text); // the outcome the graph routes
    else await expect(cell).toHaveText(text);
  }
  await expect(block.locator("input, textarea, select, button")).toHaveCount(0);
}

test("Legacy: exactly the six Agent nodes of the two shipped workflows open their bound Skill; a draft made from one is separate and Return shows the workflow as it was left", async ({ page }) => {
  test.setTimeout(240_000);
  const { view, call, errs } = await open(page, WIKI, PERF);
  await install(page, WIKI);
  await install(page, PERF);
  const digest4 = await registryDigest(call, "reference@4");
  const stored: Record<string, any> = {};
  const offered: string[] = [];

  // ---- every node of both graphs: the six Agent nodes offer the button, nothing else does
  for (const wf of [WIKI, PERF]) {
    await item(page, wf).click();
    await expect(view.getByTestId("wf-revision")).toHaveValue("4");
    stored[wf] = (await call("GET", `/workflows/${wf}`)).body;
    expect([stored[wf].definition.schemaVersion, stored[wf].definition.registry, stored[wf].definition.revision, stored[wf].draft]).toEqual([2, "reference@4", 4, null]);
    const keys = Object.entries(stored[wf].definition.nodes as Record<string, any>).flatMap(([k, n]) => [k, ...Object.keys(n.nodes ?? {}).map((c) => `${k}.${c}`)]);
    for (const key of keys) {
      await pick(view, key);
      await expect(box(view, key)).toHaveClass(/selected/);
      const [a, b] = key.split(".");
      const node = b ? stored[wf].definition.nodes[a].nodes[b] : stored[wf].definition.nodes[a];
      await expect(page.getByTestId(node.kind === "loop" ? "wf-loop-form" : "wf-node-form")).toContainText(key);
      if (node.kind === "agent") {
        await expect(page.getByTestId("wf-open-skill")).toBeVisible();
        await expect(page.getByTestId("wf-skill-unresolved")).toHaveCount(0);
        offered.push(`${wf} ${key.replace(".", "/")}`);
      } else {
        await expect(page.getByTestId("wf-bound-skill")).toHaveCount(0);
        await expect(page.getByTestId("wf-open-skill")).toHaveCount(0);
      }
    }
    await expect(view.getByTestId("wf-msg")).toHaveText(""); // looking is not editing
  }
  expect(offered.sort()).toEqual(LEGACY.map((l) => `${l[0]} ${l[1]}`).sort());

  // ---- each of the six: the tuple of the table, read-only, and the way back to the same node
  let shown = PERF;
  for (const [wf, nodePath, handler, role, skill, outcome, next] of LEGACY) {
    const key = nodePath.replace("/", ".");
    if (wf !== shown) await item(page, wf).click();
    shown = wf;
    await expect(box(view, key)).toBeVisible();
    await pick(view, key);
    await mark(page, `${wf}:${key}`);
    await page.getByTestId("wf-open-skill").click();
    await expect(bound(page).getByTestId("skp-title")).toHaveText(skill);
    await expect(view).toBeHidden(); // kept, not shown
    await expectBinding(page, { host: "local", workflow: wf, revision: "4", node: nodePath.replace("/", " / "), schema: "2", handler, role, skill, outcomes: `${outcome} → ${next}` });
    await expect(bound(page).getByTestId("skp-binding-registry")).toContainText("reference@4");
    await expect(bound(page).getByTestId("skp-binding-registry-digest")).toContainText(digest4);
    await expect(bound(page).getByTestId("skp-source-access")).toHaveAttribute("data-state", "readable");
    const api = (await call("GET", q(wf, 4, nodePath))).body;
    expect([api.binding.handler, api.binding.role, api.binding.skillRef, api.binding.next, api.binding.registry, api.binding.graphSchema]).toEqual([handler, role, skill, { [outcome]: next }, "reference@4", 2]);
    await expect(bound(page).getByTestId("skp-binding-digest").locator("td")).toHaveText(api.binding.digest);
    // a legacy Skill is one file: the binding names that file's digest, the package shown has its own identity
    expect(api.binding.digest).toBe(`sha256:${api.package.entries[0].sha256}`);
    await expect(bound(page).getByTestId("skp-bound-identity")).toHaveText(api.package.identity.digest);
    await expect(bound(page).getByTestId("skp-digest-file")).toContainText("SKILL.md");
    await expect(bound(page).getByTestId("skp-digest-mismatch")).toHaveCount(0);
    await expect(bound(page).getByTestId("skp-file")).toHaveCount(1);
    await expect(bound(page).getByTestId("skp-source")).toHaveValue(lf(fs.readFileSync(path.join(WORKFLOWS, "skills", `${skill}.md`), "utf-8")));
    await expect(bound(page).getByTestId("skp-source")).toHaveJSProperty("readOnly", true);
    await expect(bound(page).getByTestId("skp-save")).toHaveCount(0);
    await bound(page).getByTestId("skp-return").click();
    await expect(page.getByTestId("skp-view")).toHaveCount(0);
    await expect(box(view, key)).toHaveClass(/selected/);
    await expect(page.getByTestId("wf-role-id")).toHaveText(role);
    expect(await marked(page)).toBe(`${wf}:${key}`);
  }

  // ---- kernel-performance-optimization, optimization_loop/experiment in full
  const [wf, nodePath, handler, role, skill] = LEGACY[5];
  await pick(view, "optimization_loop.experiment");
  await page.getByTestId("wf-open-skill").click();
  const b0 = (await call("GET", q(wf, 4, nodePath))).body;
  // the contract of a schema-2 node: ports mapped to paths, by the release's default map or the node's own
  const contract = bound(page).getByTestId("skp-contract");
  await expect(contract).toHaveAttribute("data-shape", "paths");
  for (const side of ["inputs", "outputs"] as const) {
    await expect(contract.getByTestId(`skp-contract-${side}`)).toHaveAttribute("data-map", b0.binding.contract.explicit[side] ? "explicit" : "default");
    for (const [port, at] of Object.entries(b0.binding.contract[side] as Record<string, string>)) {
      await expect(contract.locator(`[data-testid="skp-contract-${side}"] [data-testid="skp-contract-port"][data-port="${port}"]`)).toContainText(at);
    }
  }
  expect(Object.keys(b0.binding.contract.inputs).length).toBeGreaterThan(0);
  await expect(bound(page).locator('[data-testid="skp-bound-diagnostics"] [data-testid="skp-diagnostic"][data-code="single_file"]')).toHaveAttribute("data-severity", "info");
  const shipped = lf(fs.readFileSync(path.join(WORKFLOWS, "skills", "perf.implement@1.md"), "utf-8"));
  await expect(bound(page).getByTestId("skp-source")).toHaveValue(shipped);

  // Create draft: a package of the author's own; editing and saving it changes nothing in the host
  await bound(page).getByTestId("skp-create-draft").click();
  const draft = draftView(page);
  await expect(draft.getByTestId("skp-msg")).toContainText(`Draft created from the bound Skill ${skill}`);
  const did = (await draft.getAttribute("data-id"))!;
  const made = (await call("GET", "/skill-packages/drafts")).body.drafts as any[];
  expect(made.map((d) => d.id)).toEqual([did]);
  expect(made[0].origin).toMatchObject({ kind: "bound", host: "local", workflow: wf, revision: 4, nodePath: nodePath.split("/"), registry: "reference@4", handler, role, skillRef: skill, digest: b0.binding.digest, graphSchema: 2 });
  const src = draft.getByTestId("skp-source");
  await expect(src).toHaveValue(shipped);
  await src.fill(`${shipped}\nA note of my own, kept in the draft.\n`);
  await expect(draft.getByTestId("skp-dirty")).toHaveAttribute("data-count", "1");
  await draft.getByTestId("skp-save").click();
  await expect(draft.getByTestId("skp-dirty")).toHaveAttribute("data-count", "0");
  await expect(draft.getByTestId("skp-msg")).toContainText("Saved as snapshot");
  expect((await call("GET", `/skill-packages/drafts/${did}/file?path=SKILL.md`)).body.text).toContain("A note of my own, kept in the draft.");

  // Return to workflow: the same view, the same node
  await draft.getByTestId("skp-return").click();
  await expect(page.getByTestId("skp-view")).toHaveCount(0);
  await expect(view.getByTestId("wf-title")).toBeVisible();
  await expect(box(view, "optimization_loop.experiment")).toHaveClass(/selected/);
  await expect(page.getByTestId("wf-handler")).toHaveValue(handler);
  await expect(page.getByTestId("wf-skill")).toHaveValue(skill);
  expect(await marked(page)).toBe(`${wf}:optimization_loop.experiment`);
  await expect(view.getByTestId("wf-msg")).toHaveText("");
  await expect(view.getByTestId("wf-save")).toBeDisabled();

  // the draft still knows its workflow when the tab's memory of it is gone (another tab, a restart)
  await page.evaluate((k) => sessionStorage.removeItem(k), `waw.skp.return.${did}`);
  await openStudio(page, "packages");
  await expect(draft).toHaveAttribute("data-id", did);
  await draft.getByTestId("skp-close").click();
  await expect(draft).toHaveCount(0);
  await page.locator(`[data-testid="skp-item"][data-id="${did}"]`).click();
  await expect(draft.getByTestId("skp-source")).toHaveValue(/A note of my own/);
  await draft.getByTestId("skp-return").click();
  await expect(view.getByTestId("wf-title")).toBeVisible();
  await expect(page.getByTestId("as-workspace")).toHaveValue("workflows");
  await expect(item(page, wf)).toHaveClass(/selected/);
  await page.reload();
  await expect(item(page, wf)).toHaveClass(/selected/);
  await expect(view.getByTestId("wf-title")).toBeVisible();

  // ---- the host is as it was: graph, revisions, release, binding and the Skill the release ships
  for (const id of [WIKI, PERF]) {
    const now = (await call("GET", `/workflows/${id}`)).body;
    expect(JSON.stringify(now.definition)).toBe(JSON.stringify(stored[id].definition));
    expect(now.definition).toEqual(JSON.parse(fs.readFileSync(path.join(WORKFLOWS, "templates", `${id}.json`), "utf-8")));
    expect((now.revisions as { revision: number }[]).map((r) => r.revision)).toEqual([4]);
    expect(now.draft).toBeNull();
  }
  expect(await registryDigest(call, "reference@4")).toBe(digest4);
  expect((await call("GET", q(wf, 4, nodePath))).body).toEqual(b0);
  expect(fs.readFileSync(path.join(WORKFLOWS, "skills", "perf.implement@1.md"), "utf-8")).not.toContain("A note of my own");
  expect(errs).toEqual([]);
});

test("Unsaved edits: an edited graph or a draft has no resolved binding; a kept workflow comes back with its selection, node position, tab, revision and unsaved edits", async ({ page }) => {
  const { view, call, errs, accept } = await open(page, PERF);
  await install(page, PERF);
  const KEY = "optimization_loop.experiment";
  const rule = "unsaved graph: no resolved binding — save a revision first";

  // ---- (a) an edit: the node's binding is not resolved, there is nothing to open
  await pick(view, KEY);
  await expect(page.getByTestId("wf-open-skill")).toBeVisible();
  await page.locator('[data-testid="wf-route"][data-outcome="candidate"] [data-testid="wf-route-target"]').selectOption("");
  await expect(page.getByTestId("wf-skill-unresolved")).toHaveText(rule);
  await expect(page.getByTestId("wf-open-skill")).toHaveCount(0);
  await view.getByTestId("wf-discard").click();
  await pick(view, KEY);
  await expect(page.getByTestId("wf-open-skill")).toBeVisible();
  // a node that was just added
  await page.getByTestId("wf-add-node").selectOption("perf.propose");
  await expect(page.getByTestId("wf-node-form")).toContainText("optimization_loop.propose_2");
  await expect(page.getByTestId("wf-skill-unresolved")).toHaveText(rule);
  await pick(view, KEY);
  await expect(page.getByTestId("wf-skill-unresolved")).toHaveText(rule); // the saved nodes of an edited graph too
  // kept as an unpublished draft: still no revision to resolve in
  await view.getByTestId("wf-save-draft").click();
  await expect(view.getByTestId("wf-draft-banner")).toContainText("unpublished draft of revision 4");
  await expect(page.getByTestId("wf-skill-unresolved")).toHaveText(rule);
  await expect(page.getByTestId("wf-open-skill")).toHaveCount(0);
  // the server says the same of a graph without a revision
  const none = await call("GET", `/skill-packages/bound?host=local&workflow=${PERF}&path=optimization_loop/experiment`);
  expect([none.status, none.body.error.code]).toEqual([409, "no_binding"]);
  accept("Discard the unpublished draft");
  await view.getByTestId("wf-discard-draft").click();
  await expect(view.getByTestId("wf-draft-banner")).toHaveCount(0);
  await expect(box(view, "optimization_loop.propose_2")).toHaveCount(0);
  await view.getByTestId("wf-canvas").click({ position: { x: 5, y: 5 } });

  // ---- a second revision, so that the revision shown is a choice
  await page.getByTestId("wf-title-input").fill("Kernel performance, revised");
  await view.getByTestId("wf-save").click();
  await expect(view.getByTestId("wf-msg")).toHaveText("saved as revision 5");
  await view.getByTestId("wf-revision").selectOption("4");
  await expect(view.getByTestId("wf-title")).not.toHaveText("Kernel performance, revised");

  // ---- (b) a clean graph: move a node (a layout, not an edit), select the Agent node, open, return
  const rect = box(view, KEY).locator("> rect");
  await rect.scrollIntoViewIfNeeded();
  const at = (await rect.boundingBox())!;
  await page.mouse.move(at.x + 40, at.y + 8);
  await page.mouse.down();
  await page.mouse.move(at.x + 64, at.y + 50, { steps: 4 });
  await page.mouse.up();
  await expect(box(view, KEY)).toHaveClass(/selected/);
  const moved = (await rect.boundingBox())!;
  expect(Math.abs(moved.x - at.x - 24)).toBeLessThanOrEqual(1); // positions are whole numbers of the canvas
  expect(Math.abs(moved.y - at.y - 42)).toBeLessThanOrEqual(1);
  await expect(view.getByTestId("wf-msg")).toHaveText("");
  await expect(page.getByTestId("wf-open-skill")).toBeVisible();
  await mark(page, "kept");
  await page.getByTestId("wf-open-skill").click();
  await expectBinding(page, { workflow: PERF, revision: "4", node: "optimization_loop / experiment", skill: "perf.implement@1" });
  await bound(page).getByTestId("skp-return").click();
  await expect(page.getByTestId("skp-view")).toHaveCount(0);
  await expect(view.getByTestId("wf-revision")).toHaveValue("4"); // not the latest: the one that was chosen
  await expect(box(view, KEY)).toHaveClass(/selected/);
  await expect(page.getByTestId("wf-role-id")).toHaveText("perf.implement");
  const back = (await rect.boundingBox())!;
  expect([back.x, back.y]).toEqual([moved.x, moved.y]);
  await expect(view.getByTestId("wf-tab-design")).toHaveClass(/active/);
  expect(await marked(page)).toBe("kept");

  // ---- unsaved edits and the tab survive a Skill opened from elsewhere while the workflow is kept
  await view.getByTestId("wf-canvas").click({ position: { x: 5, y: 5 } });
  await page.getByTestId("wf-title-input").fill("An edit that is not saved");
  await expect(view.getByTestId("wf-msg")).toHaveText("unsaved changes");
  await view.getByTestId("wf-tab-json").click();
  await expect(view.getByTestId("wf-json")).toHaveValue(/An edit that is not saved/);
  await ask(page, PERF, 4, ["optimization_loop", "propose"], `wf:${PERF}`);
  await expectBinding(page, { workflow: PERF, revision: "4", node: "optimization_loop / propose", skill: "perf.propose@1" });
  await expect(view).toBeHidden();
  await bound(page).getByTestId("skp-create-draft").click();
  await expect(draftView(page).getByTestId("skp-msg")).toContainText("Draft created from the bound Skill perf.propose@1");
  await draftView(page).getByTestId("skp-return").click();
  await expect(page.getByTestId("skp-view")).toHaveCount(0);
  await expect(view.getByTestId("wf-tab-json")).toHaveClass(/active/);
  await expect(view.getByTestId("wf-json")).toHaveValue(/An edit that is not saved/);
  await expect(view.getByTestId("wf-title")).toHaveText("An edit that is not saved");
  await expect(view.getByTestId("wf-msg")).toHaveText("unsaved changes");
  await expect(view.getByTestId("wf-save")).toBeEnabled();
  expect(await marked(page)).toBe("kept");
  // nothing of it reached the server
  const now = (await call("GET", `/workflows/${PERF}`)).body;
  expect([(now.revisions as { revision: number }[]).map((r) => r.revision), now.definition.title, now.draft]).toEqual([[4, 5], "Kernel performance, revised", null]);

  // Closing a package keeps the workflow; explicitly discard its edits before reloading the saved head.
  await openStudio(page, "packages");
  await page.locator('[data-testid="skp-item"]').first().click();
  await expect(draftView(page)).toBeVisible();
  await expect(page.locator('[data-testid="wf-keep"][data-shown="false"] [data-testid="wf-view"]')).toHaveCount(1);
  await draftView(page).getByTestId("skp-close").click();
  await expect(page.getByTestId("skp-view")).toHaveCount(0);
  await expect(page.getByTestId("wf-keep")).toHaveAttribute("data-shown", "false");
  await openStudio(page, "workflows");
  await expect(page.getByTestId("wf-keep")).toHaveAttribute("data-shown", "true");
  await expect(view.getByTestId("wf-json")).toHaveValue(/An edit that is not saved/);
  expect(await marked(page)).toBe("kept");
  await view.getByTestId("wf-tab-design").click();
  await view.getByTestId("wf-discard").click();
  await expect(view.getByTestId("wf-msg")).toHaveText("");
  await page.reload();
  await expect(item(page, PERF)).toHaveClass(/selected/);
  await expect(view.getByTestId("wf-title")).toHaveText("Kernel performance, revised");
  await expect(view.getByTestId("wf-revision")).toHaveValue("5");
  expect(await marked(page)).toBeNull();
  await call("DELETE", `/workflows/${PERF}`);
  expect(errs).toEqual([]);
});

test("Native positive: skill-editor-probe binds one Skill at tune/measure; its package is read as shipped, and a saved draft changes neither graph, registry nor a past run", async ({ page }) => {
  const { call, errs } = await open(page, PROBE);
  await install(page, PROBE);
  const native = page.locator('[data-testid="wf-view"][data-native="true"]');
  await expect(native).toBeVisible();
  const before = (await call("GET", `/workflows/${PROBE}`)).body;
  expect([before.definition.schemaVersion, before.definition.registry, before.definition.revision]).toEqual([3, "skill-probe@1", 1]);
  const digest = await registryDigest(call, "skill-probe@1");
  const run = (await call("POST", `/workflows/${PROBE}/runs?wait=true`, {})).body;
  expect([run.status, run.exitReason]).toEqual(["completed", "target_met"]);
  const versions = (await call("GET", `/workflows/runs/${run.id}/data`)).body.versions;
  expect(versions.length).toBeGreaterThan(0);
  const loaders = ((await call("GET", `/workflows/runs/${run.id}`)).body.invocations as any[]).map((i) => i.loader);

  await mark(page, "probe");
  await ask(page, PROBE, 1, ["tune", "measure"], `wf:${PROBE}`);
  await expect(bound(page).getByTestId("skp-title")).toHaveText("fixture.measure_agent@1");
  await expect(native).toBeHidden();
  const b0 = (await call("GET", q(PROBE, 1, "tune/measure"))).body;
  await expectBinding(page, { host: "local", workflow: PROBE, revision: "1", node: "tune / measure", schema: "3", handler: "fixture.measure_agent", role: "fixture.analyst",
    skill: "fixture.measure_agent@1", digest: b0.binding.digest, outcomes: "done → compare" });
  await expect(bound(page).getByTestId("skp-binding-registry")).toContainText("skill-probe@1");
  await expect(bound(page).getByTestId("skp-binding-registry-digest")).toContainText(digest);
  await expect(bound(page).getByTestId("skp-source-access")).toHaveAttribute("data-state", "readable");

  // the contract of a native node: typed ports, the data each is connected to, the outputs of each outcome
  const contract = bound(page).getByTestId("skp-contract");
  await expect(contract).toHaveAttribute("data-shape", "ports");
  const port = (side: string, p: string) => contract.locator(`[data-testid="skp-contract-${side}"] [data-testid="skp-contract-port"][data-port="${p}"]`);
  await expect(port("inputs", "baseline")).toContainText("LatencyUs");
  await expect(port("inputs", "baseline").locator("td[data-data]")).toHaveAttribute("data-data", "current");
  await expect(port("inputs", "round")).toContainText("Iteration");
  await expect(port("outputs", "verified")).toContainText("LatencyUs");
  await expect(port("outputs", "verified").locator("td[data-data]")).toHaveAttribute("data-data", "verified");
  await expect(port("outputs", "saved")).toContainText("DeltaUs");
  await expect(port("outputs", "saved").locator("td[data-data]")).toHaveAttribute("data-data", "saved");
  await expect(contract.getByTestId("skp-contract-port")).toHaveCount(4);
  await expect(contract.getByTestId("skp-contract-tools")).toContainText("none");
  await expect(contract.getByTestId("skp-contract-grants")).toContainText("none");
  await expect(contract.locator('[data-testid="skp-contract-outputSets"] [data-outcome="done"]')).toBeVisible();

  // the package: the files on disk, their bytes
  const root = path.join(WORKFLOWS, "native", "canvas", "packages", "fixture-measure-agent");
  const files = (fs.readdirSync(root, { recursive: true }) as string[]).filter((f) => fs.statSync(path.join(root, f)).isFile()).map((f) => f.split(path.sep).join("/")).sort();
  expect(files).toContain("SKILL.md");
  await expect(bound(page).getByTestId("skp-bound-package")).toContainText("fixture-measure-agent");
  await expect(bound(page).getByTestId("skp-bound-identity")).toHaveText(b0.binding.digest);
  await expect(bound(page).getByTestId("skp-digest-mismatch")).toHaveCount(0);
  expect(await bound(page).getByTestId("skp-file").evaluateAll((els) => els.map((e) => e.getAttribute("data-path")).sort())).toEqual(files);
  expect([b0.package.root, (b0.package.entries as { path: string }[]).map((e) => e.path).sort()]).toEqual(["fixture-measure-agent", files]);
  const skillMd = fs.readFileSync(path.join(root, "SKILL.md"), "utf-8");
  await expect(bound(page).getByTestId("skp-source")).toHaveValue(lf(skillMd));
  await expect(bound(page).getByTestId("skp-source")).toHaveJSProperty("readOnly", true);
  expect((await call("GET", `${q(PROBE, 1, "tune/measure").replace("/bound?", "/bound/file?")}&file=SKILL.md`)).body.text).toBe(skillMd);

  // Create draft, edit, save
  await bound(page).getByTestId("skp-create-draft").click();
  const draft = draftView(page);
  await expect(draft.getByTestId("skp-msg")).toContainText("Draft created from the bound Skill fixture.measure_agent@1");
  await expect(draft.getByTestId("skp-title")).toHaveText("fixture-measure-agent");
  const did = (await draft.getAttribute("data-id"))!;
  await draft.getByTestId("skp-source").fill(`${lf(skillMd)}\nEdited in a draft.\n`);
  await draft.getByTestId("skp-save").click();
  await expect(draft.getByTestId("skp-dirty")).toHaveAttribute("data-count", "0");
  await expect(draft.getByTestId("skp-msg")).toContainText("Saved as snapshot");
  const origin = ((await call("GET", "/skill-packages/drafts")).body.drafts as any[]).find((d) => d.id === did).origin;
  expect(origin).toMatchObject({ kind: "bound", workflow: PROBE, revision: 1, nodePath: ["tune", "measure"], registry: "skill-probe@1", handler: "fixture.measure_agent", role: "fixture.analyst",
    skillRef: "fixture.measure_agent@1", digest: b0.binding.digest, graphSchema: 3 });

  // the host is as it was: definition, revisions, release, binding, the values and load identities of the run
  const after = (await call("GET", `/workflows/${PROBE}`)).body;
  expect(JSON.stringify(after.definition)).toBe(JSON.stringify(before.definition));
  expect(after.revisions).toEqual(before.revisions);
  expect(await registryDigest(call, "skill-probe@1")).toBe(digest);
  expect((await call("GET", q(PROBE, 1, "tune/measure"))).body).toEqual(b0);
  expect((await call("GET", `/workflows/runs/${run.id}/data`)).body.versions).toEqual(versions);
  expect(((await call("GET", `/workflows/runs/${run.id}`)).body.invocations as any[]).map((i) => i.loader)).toEqual(loaders);
  expect(fs.readFileSync(path.join(root, "SKILL.md"), "utf-8")).toBe(skillMd);

  // Return: the native view that was left
  await draft.getByTestId("skp-return").click();
  await expect(page.getByTestId("skp-view")).toHaveCount(0);
  await expect(native).toBeVisible();
  expect(await marked(page)).toBe("probe");
  // the other nodes of the probe are not Agent nodes
  for (const p of ["tune", "tune/compare", "finish"]) expect((await call("GET", q(PROBE, 1, p))).body.error.code).toBe("not_agent");
  expect(errs).toEqual([]);
});

test("Native negative: latency-canvas has no Agent node; the editor shows the host's refusal, no package and no Create draft", async ({ page }) => {
  const { call, errs } = await open(page, LATENCY);
  await install(page, LATENCY);
  const revision = (await call("GET", `/workflows/${LATENCY}`)).body.definition.revision as number;
  expect(revision).toBe(1);
  for (const p of ["tune", "tune/measure", "tune/compare", "tune/route", "finish"]) {
    const r = await call("GET", q(LATENCY, revision, p));
    expect([p, r.status, r.body.error.code]).toEqual([p, 400, "not_agent"]);
  }
  const drafts = (await call("GET", "/skill-packages/drafts")).body.drafts.length;
  for (const nodePath of [["tune", "measure"], ["finish"]]) {
    await ask(page, LATENCY, revision, nodePath, `wf:${LATENCY}`);
    const view = bound(page);
    await expect(view.getByTestId("skp-msg")).toHaveAttribute("data-code", "not_agent");
    await expect(view.getByTestId("skp-msg")).toContainText("not_agent:");
    await expect(view.getByTestId("skp-bound-error")).toHaveAttribute("data-code", "not_agent");
    await expect(view.getByTestId("skp-bound-error")).toContainText(nodePath.join(" / "));
    await expect(view.getByTestId("skp-binding")).toHaveCount(0);
    await expect(view.getByTestId("skp-bound-package")).toHaveCount(0);
    await expect(view.getByTestId("skp-file")).toHaveCount(0);
    await expect(view.getByTestId("skp-source")).toHaveCount(0);
    await expect(view.getByTestId("skp-create-draft")).toHaveCount(0);
    await view.getByTestId("skp-return").click();
    await expect(page.getByTestId("skp-view")).toHaveCount(0);
    await expect(page.locator('[data-testid="wf-view"][data-native="true"]')).toBeVisible();
  }
  expect((await call("GET", "/skill-packages/drafts")).body.drafts.length).toBe(drafts);
  expect(errs).toEqual([]);
});

test("Wrong digest: a draft is only made from the bytes that were shown; the server's refusal is shown and no draft exists", async ({ page }) => {
  const { view, call, errs } = await open(page, PERF);
  await install(page, PERF);
  const body = { kind: "bound", host: "local", workflow: PERF, revision: 4, nodePath: ["optimization_loop", "experiment"] };
  for (const digest of [`sha256:${"0".repeat(64)}`, null]) {
    const r = await call("POST", "/skill-packages/drafts", { ...body, digest });
    expect([r.status, r.body.error.code]).toEqual([409, "digest_mismatch"]);
  }
  expect((await call("GET", "/skill-packages/drafts")).body.drafts).toEqual([]);

  // the same through the editor. The request is REWRITTEN on its way out (only its digest); the answer is the real server's.
  const sent: any[] = [];
  const drafts = (url: URL) => url.pathname === "/api/v1/skill-packages/drafts";
  await page.route(drafts, async (route) => {
    const req = route.request();
    const sentBody = req.method() === "POST" ? req.postDataJSON() : null;
    if (sentBody?.kind !== "bound") return route.fallback();
    sent.push(sentBody);
    return route.continue({ postData: JSON.stringify({ ...sentBody, digest: `sha256:${"0".repeat(64)}` }) });
  });
  await pick(view, "optimization_loop.experiment");
  await page.getByTestId("wf-open-skill").click();
  const digest = (await call("GET", q(PERF, 4, "optimization_loop/experiment"))).body.binding.digest;
  await expect(bound(page).getByTestId("skp-binding-digest").locator("td")).toHaveText(digest);
  await bound(page).getByTestId("skp-create-draft").click();
  await expect(bound(page).getByTestId("skp-msg")).toHaveAttribute("data-code", "digest_mismatch");
  await expect(bound(page).getByTestId("skp-msg")).toContainText("digest_mismatch:");
  expect(sent).toEqual([{ ...body, digest }]); // what the editor itself asks for: the digest it showed
  await expect(bound(page).getByTestId("skp-binding")).toBeVisible();
  await expect(page.locator('[data-testid="skp-view"][data-mode="draft"]')).toHaveCount(0);
  await expect(page.getByTestId("skp-item")).toHaveCount(0);
  expect((await call("GET", "/skill-packages/drafts")).body.drafts).toEqual([]);
  await page.unroute(drafts);
  await bound(page).getByTestId("skp-return").click();
  await expect(box(view, "optimization_loop.experiment")).toHaveClass(/selected/);
  expect(errs).toEqual([]);
});

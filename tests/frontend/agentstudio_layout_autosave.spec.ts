/** The Designer's layout autosave (the layout is stored inside the Studio draft, each save naming the draft
 * generation it replaces): layout changes made while a save is still on its way, Save draft right after a layout
 * change and leaving the Designer during a save store the newest layout once, from the newest generation, without a
 * "DRAFT_CONFLICT: draft generation is N, not N-1" refusal; a draft changed elsewhere (its graph or its layout) is
 * never overwritten by a layout save or frozen over by Freeze, and a save elsewhere that changed nothing is followed
 * silently. */
import { expect, test, type Locator, type Page } from "@playwright/test";
import { blankProject, components, create, input, login, op, place, selectNode, type Call } from "./agentstudio_helpers";

test.use({ viewport: { width: 1680, height: 1100 } });
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

interface Puts { statuses: number[]; inFlight: number }
/** Every draft save (PUT …/drafts/…) of the page is answered `ms` late; their statuses are recorded. */
async function slowDraftSaves(page: Page, ms: number): Promise<Puts> {
  const puts: Puts = { statuses: [], inFlight: 0 };
  await page.route("**/api/v1/studio/stores/*/drafts/*", async (r) => {
    if (r.request().method() !== "PUT") return r.continue();
    puts.inFlight++;
    await new Promise((res) => setTimeout(res, ms));
    try {
      const resp = await r.fetch();
      puts.statuses.push(resp.status());
      await r.fulfill({ response: resp });
    } finally { puts.inFlight--; }
  });
  return puts;
}
const settled = async (page: Page, puts: Puts) => {
  await expect.poll(() => puts.inFlight, { timeout: 15000 }).toBe(0);
  await page.waitForTimeout(600); // a save queued behind the last one
  await expect.poll(() => puts.inFlight, { timeout: 15000 }).toBe(0);
};
type Draft = { draft: string; generation: number; body: Record<string, unknown>; layout: Record<string, any> | null };
const draftOf = async (call: Call, store: string, definition: string): Promise<Draft> =>
  (await call("GET", `/studio/stores/${store}/definitions/${definition}`)).body.draft;
const zoomOf = async (wf: Locator) => parseInt((await wf.getByTestId("ncv-zoom").textContent())!, 10);
const notSaved = (view: Locator) => view.getByText(/The layout was not saved|The draft was not saved/);

async function savedFlow(page: Page, view: Locator, name: string): Promise<Locator> {
  const wf = await create(view, "workflow", name);
  await place(page, wf, "core.value-end@1", "End");
  await wf.getByTestId("as-d-save").click();
  await expect(wf.getByTestId("ncv-notice")).toContainText("Draft saved");
  await expect(wf).toHaveAttribute("data-unsaved", "false");
  return wf;
}

test("Designer layout autosave: changes made while a save is on its way and Save draft right after one are stored from the newest generation, once, without a DRAFT_CONFLICT", async ({ page }) => {
  test.setTimeout(180_000);
  const { call, errs } = await login(page);
  const store = `la-${Date.now().toString(36)}`;
  const { view } = await blankProject(page, store);
  const wf = await savedFlow(page, view, "Loop");
  const definition = (await wf.getAttribute("data-definition"))!;
  const before = await draftOf(call, store, definition);
  const puts = await slowDraftSaves(page, 900);

  // a layout save is on its way (sent 250 ms after the change) when the next change is made: it waits for it
  await wf.getByTestId("ncv-zoom-out").click();
  await page.waitForTimeout(450);
  expect(puts.inFlight).toBe(1);
  await wf.getByTestId("ncv-zoom-out").click();
  await page.waitForTimeout(450);
  await wf.getByTestId("ncv-zoom-out").click();
  await settled(page, puts);
  const zoom = await zoomOf(wf);
  let d = await draftOf(call, store, definition);
  expect(puts.statuses.every((s) => s === 200), `draft saves answered ${puts.statuses.join(", ")}`).toBe(true);
  expect(Math.round((d.layout?.view?.zoom ?? 0) * 100)).toBe(zoom);
  expect(d.body).toEqual(before.body);
  expect(d.generation - before.generation).toBe(puts.statuses.length);
  expect(puts.statuses.length).toBeLessThanOrEqual(3);

  // Save draft right after a layout change (its autosave not sent yet), then another change while Save is on its way
  const n = puts.statuses.length;
  await wf.getByTestId("ncv-zoom-in").click();
  await wf.getByTestId("as-d-save").click();
  await page.waitForTimeout(300);
  await wf.getByTestId("ncv-zoom-in").click();
  await settled(page, puts);
  await expect(wf.getByTestId("ncv-notice")).toContainText("Draft saved");
  d = await draftOf(call, store, definition);
  expect(puts.statuses.every((s) => s === 200), `draft saves answered ${puts.statuses.join(", ")}`).toBe(true);
  expect(Math.round((d.layout?.view?.zoom ?? 0) * 100)).toBe(await zoomOf(wf));
  // Save draft carried the first change: its autosave is not sent again (one save for it, one for the second change)
  expect(puts.statuses.length - n).toBe(2);
  await expect(notSaved(view)).toHaveCount(0);
  await expect(wf.getByTestId("ncv-stale")).toHaveCount(0);
  expect(errs).toEqual([]);
});

test("Designer layout autosave: leaving for another workflow while a layout save is on its way and coming back keeps the newest layout and saves the next change without a conflict", async ({ page }) => {
  test.setTimeout(180_000);
  const { call, errs } = await login(page);
  const store = `lb-${Date.now().toString(36)}`;
  const { view } = await blankProject(page, store);
  const other = await savedFlow(page, view, "Other");
  await expect(other.getByTestId("as-title")).toHaveText("Other");
  const wf = await savedFlow(page, view, "Loop");
  const definition = (await wf.getAttribute("data-definition"))!;
  const puts = await slowDraftSaves(page, 900);

  await wf.getByTestId("ncv-zoom-out").click();
  await page.waitForTimeout(400); // the save is on its way
  await wf.getByTestId("ncv-zoom-out").click(); // and the next one waits for it
  const zoom = await zoomOf(wf);
  await wf.getByTestId("as-d-open").selectOption({ label: "Other" });
  await expect(wf.getByTestId("as-title")).toHaveText("Other");
  await wf.getByTestId("as-d-open").selectOption({ label: "Loop" });
  await expect(wf.getByTestId("as-title")).toHaveText("Loop");
  await settled(page, puts);
  expect(await zoomOf(wf)).toBe(zoom);
  // the next change in the Designer opened again
  await wf.getByTestId("ncv-zoom-out").click();
  await settled(page, puts);
  const d = await draftOf(call, store, definition);
  expect(puts.statuses.every((s) => s === 200), `draft saves answered ${puts.statuses.join(", ")}`).toBe(true);
  expect(Math.round((d.layout?.view?.zoom ?? 0) * 100)).toBe(await zoomOf(wf));
  await expect(notSaved(view)).toHaveCount(0);
  await expect(wf.getByTestId("ncv-stale")).toHaveCount(0);
  expect(errs).toEqual([]);
});

test("Designer layout autosave: a draft whose graph or layout was changed elsewhere is not overwritten by a layout save (the Designer says it is stale), and a save elsewhere that changed nothing is followed", async ({ page }) => {
  test.setTimeout(180_000);
  const { call, errs } = await login(page);
  const store = `lc-${Date.now().toString(36)}`;
  const { view } = await blankProject(page, store);
  const wf = await savedFlow(page, view, "Loop");
  const definition = (await wf.getAttribute("data-definition"))!;
  const put = (d: Draft, b: Record<string, unknown>) => call("PUT", `/studio/stores/${store}/drafts/${d.draft}`, { generation: d.generation, ...b });

  // saved elsewhere with the same graph and layout: the next layout change is stored on top of it
  let d = await draftOf(call, store, definition);
  expect((await put(d, { body: d.body, layout: d.layout })).status).toBe(200);
  await wf.getByTestId("ncv-zoom-out").click();
  await expect.poll(async () => Math.round(((await draftOf(call, store, definition)).layout?.view?.zoom ?? 0) * 100)).toBe(await zoomOf(wf));
  await expect(notSaved(view)).toHaveCount(0);
  await expect(wf.getByTestId("ncv-stale")).toHaveCount(0);

  // another layout saved elsewhere: this one does not replace it
  d = await draftOf(call, store, definition);
  const theirs = { ...(d.layout ?? {}), view: { ...(d.layout?.view ?? {}), zoom: 0.5 } };
  expect((await put(d, { layout: theirs })).status).toBe(200);
  await wf.getByTestId("ncv-zoom-in").click();
  await expect(view.getByText(/The layout was not saved/).first()).toBeVisible();
  await expect(wf.getByTestId("ncv-stale")).toBeVisible();
  expect((await draftOf(call, store, definition)).layout).toEqual(theirs);
  // the further changes are not stored either while the Designer is stale
  await wf.getByTestId("ncv-zoom-in").click();
  await page.waitForTimeout(800);
  expect((await draftOf(call, store, definition)).layout).toEqual(theirs);
  // Reload takes the stored draft
  await wf.getByTestId("wf-draft-reload").click();
  await expect(wf.getByTestId("ncv-stale")).toHaveCount(0);
  await expect(wf.getByTestId("ncv-zoom")).toHaveText("50%");

  // the graph changed elsewhere: a layout save does not overwrite it
  d = await draftOf(call, store, definition);
  const body = { ...d.body, returns: ["completed", "elsewhere"] };
  expect((await put(d, { body })).status).toBe(200);
  const changed = (await draftOf(call, store, definition));
  await wf.getByTestId("ncv-zoom-in").click();
  await expect(wf.getByTestId("ncv-stale")).toBeVisible();
  await page.waitForTimeout(500);
  const after = await draftOf(call, store, definition);
  expect([after.generation, after.body, after.layout]).toEqual([changed.generation, changed.body, changed.layout]);
  expect(errs).toEqual([]);
});

/** A valid workflow (Add a+b → End) saved as a draft: it can be frozen. */
async function sumFlow(page: Page, view: Locator, name = "Sum"): Promise<Locator> {
  const wf = await create(view, "workflow", name);
  await input(wf, "a");
  await input(wf, "b");
  await place(page, wf, "core.add@1", "Add");
  await wf.getByTestId("ncv-in-left").selectOption("a");
  await wf.getByTestId("ncv-in-right").selectOption("b");
  await place(page, wf, "core.value-end@1", "End");
  await wf.getByTestId("ncv-in-value").selectOption("value");
  await selectNode(wf, "Add");
  await wf.getByTestId("ncv-route-kind-done").selectOption("node");
  await wf.getByTestId("ncv-route-target-done").selectOption("End");
  await wf.getByTestId("as-d-save").click();
  await expect(wf.getByTestId("ncv-notice")).toContainText("Draft saved");
  await expect(wf.getByTestId("as-d-freeze")).toBeEnabled();
  return wf;
}
const openItem = async (view: Locator, name: string) => {
  await components(view);
  await view.locator(`[data-testid="as-item"][data-kind="workflow"][data-name="${name}"]`).click();
  await expect(view.getByTestId("as-workflow").getByTestId("as-title")).toHaveText(name);
};
/** Studio responses of the page answered with an error. */
const failures = (page: Page) => {
  const bad: string[] = [];
  page.on("response", (r) => { if (r.url().includes("/api/v1/studio/") && r.status() >= 400) bad.push(`${r.status()} ${r.request().method()} ${r.url()}`); });
  return bad;
};

test("Designer layout autosave: reopening a workflow from the Library while its layout saves are on its way reads it after them, so the newest layout is shown and the next change saves without a conflict", async ({ page }) => {
  test.setTimeout(180_000);
  const { call, errs } = await login(page);
  const store = `le-${Date.now().toString(36)}`;
  const { view } = await blankProject(page, store);
  await savedFlow(page, view, "Other");
  const wf = await savedFlow(page, view, "Loop");
  const definition = (await wf.getAttribute("data-definition"))!;
  const puts = await slowDraftSaves(page, 900);
  const bad = failures(page);

  await wf.getByTestId("ncv-zoom-out").click();
  await page.waitForTimeout(400); // the save is on its way
  await wf.getByTestId("ncv-zoom-out").click(); // the next one is not sent yet: closing the Designer sends it
  const zoom = await zoomOf(wf);
  await openItem(view, "Other");
  await openItem(view, "Loop");
  await expect(wf.getByTestId("ncv-zoom")).toHaveText(`${zoom}%`);
  await settled(page, puts);
  await expect(wf.getByTestId("ncv-zoom")).toHaveText(`${zoom}%`);
  await wf.getByTestId("ncv-zoom-out").click();
  await settled(page, puts);
  const d = await draftOf(call, store, definition);
  expect(puts.statuses.every((s) => s === 200), `draft saves answered ${puts.statuses.join(", ")}`).toBe(true);
  expect(Math.round((d.layout?.view?.zoom ?? 0) * 100)).toBe(await zoomOf(wf));
  expect(bad).toEqual([]);
  await expect(notSaved(view)).toHaveCount(0);
  await expect(wf.getByTestId("ncv-stale")).toHaveCount(0);
  expect(errs).toEqual([]);
});

test("Designer freeze: a Freeze that stored the draft and then failed leaves the copy on that draft, so the next layout change and Save draft are stored without a conflict and Freeze works again", async ({ page }) => {
  test.setTimeout(180_000);
  const { call, errs } = await login(page);
  const store = `lf-${Date.now().toString(36)}`;
  const { view } = await blankProject(page, store);
  const wf = await sumFlow(page, view);
  const definition = (await wf.getAttribute("data-definition"))!;
  let fail = true;
  await page.route("**/api/v1/studio/stores/*/drafts/*/freeze", (r) => (fail ? r.fulfill({ status: 500, contentType: "application/json", body: JSON.stringify({ code: "e2e_down", message: "freeze is down" }) }) : r.continue()));

  // a graph change, then Freeze: its draft save goes through, the freeze does not
  await selectNode(wf, "Add");
  await wf.getByTestId("ncv-in-right").selectOption("a");
  await wf.getByTestId("as-d-freeze").click();
  await expect(wf.getByTestId("ncv-notice")).toContainText("Not frozen");
  let d = await draftOf(call, store, definition);
  expect((d.body.nodes as any).Add.in.right).toEqual((d.body.nodes as any).Add.in.left);
  // a layout change is stored into that draft
  await wf.getByTestId("ncv-zoom-out").click();
  await expect.poll(async () => Math.round(((await draftOf(call, store, definition)).layout?.view?.zoom ?? 0) * 100)).toBe(await zoomOf(wf));
  // a further graph change is saved over it
  await wf.getByTestId("ncv-in-right").selectOption("b");
  await wf.getByTestId("as-d-save").click();
  await expect(wf.getByTestId("ncv-notice")).toContainText("Draft saved");
  await expect(wf.getByTestId("ncv-stale")).toHaveCount(0);
  await expect(notSaved(view)).toHaveCount(0);
  fail = false;
  await wf.getByTestId("as-d-freeze").click();
  await expect(wf).toHaveAttribute("data-saved", "1");
  const v = (await call("GET", `/studio/stores/${store}/definitions/${definition}`)).body;
  expect(v.revisions.length).toBe(1);
  expect(v.draft ?? null).toBeNull();
  expect((v.body.nodes as any).Add.in.right).not.toEqual((v.body.nodes as any).Add.in.left);
  expect(errs).toEqual([]);
});

test("Designer freeze: zooming and resizing while a Freeze is on its way saves nothing into the draft it removes, and the copy read after the freeze keeps the newer zoom and node size", async ({ page }) => {
  test.setTimeout(180_000);
  const { call, errs } = await login(page);
  const store = `lg-${Date.now().toString(36)}`;
  const { view } = await blankProject(page, store);
  const wf = await sumFlow(page, view);
  const before = await zoomOf(wf);
  let freezing = 0;
  await page.route("**/api/v1/studio/stores/*/drafts/*/freeze", async (r) => {
    freezing++;
    await new Promise((res) => setTimeout(res, 3000));
    try { await r.continue(); } finally { freezing--; }
  });
  const bad = failures(page);
  const rect = op(wf, "End").locator(":scope > rect");

  await wf.getByTestId("as-d-freeze").click();
  await expect.poll(() => freezing).toBe(1);
  // a node resized (a layout change that is not the viewport) and the zoom changed twice, all while it freezes
  await selectNode(wf, "End");
  const field = wf.getByTestId("ncv-size-w");
  await field.fill("263");
  await field.press("Enter");
  await expect(rect).toHaveAttribute("width", "263");
  await wf.getByTestId("ncv-zoom-out").click();
  await page.waitForTimeout(400); // its autosave is queued behind the Freeze
  await wf.getByTestId("ncv-zoom-out").click();
  const zoom = await zoomOf(wf);
  expect(zoom).toBeLessThan(before);
  expect(freezing, "the changes were made while the freeze was on its way").toBe(1);
  await expect(wf).toHaveAttribute("data-saved", "1");
  await page.waitForTimeout(800);
  await expect(wf.getByTestId("ncv-zoom")).toHaveText(`${zoom}%`);
  await expect(rect).toHaveAttribute("width", "263");
  expect(bad).toEqual([]);
  await expect(notSaved(view)).toHaveCount(0);
  await expect(wf.getByTestId("ncv-stale")).toHaveCount(0);
  // they are stored as the frozen revision's layout in this browser
  const definition = (await wf.getAttribute("data-definition"))!;
  const revision = (await call("GET", `/studio/stores/${store}/definitions/${definition}`)).body.revisions[0].revision as string;
  await expect.poll(() => page.evaluate((rev) => {
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i)!;
      if (!k.includes(rev)) continue;
      const l = JSON.parse(localStorage.getItem(k)!);
      return [Math.round((l?.view?.zoom ?? 0) * 100), JSON.stringify(l?.nodes?.End ?? null).includes("263")];
    }
    return null;
  }, revision)).toEqual([zoom, true]);
  await savedFlow(page, view, "Other");
  await openItem(view, "Sum");
  await expect(wf.getByTestId("ncv-zoom")).toHaveText(`${zoom}%`);
  await expect(rect).toHaveAttribute("width", "263");
  expect(errs).toEqual([]);
});

test("Designer freeze: a draft whose graph was changed elsewhere is not frozen over; once only its generation moved on, Freeze freezes this copy; a copy read without a draft neither freezes nor saves over one made since", async ({ page }) => {
  test.setTimeout(180_000);
  const { call, errs } = await login(page);
  const store = `ld-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const wf = await create(view, "workflow", "Sum");
  await input(wf, "a");
  await input(wf, "b");
  await place(page, wf, "core.add@1", "Add");
  await wf.getByTestId("ncv-in-left").selectOption("a");
  await wf.getByTestId("ncv-in-right").selectOption("b");
  await place(page, wf, "core.value-end@1", "End");
  await wf.getByTestId("ncv-in-value").selectOption("value");
  await selectNode(wf, "Add");
  await wf.getByTestId("ncv-route-kind-done").selectOption("node");
  await wf.getByTestId("ncv-route-target-done").selectOption("End");
  await wf.getByTestId("as-d-save").click();
  await expect(wf.getByTestId("ncv-notice")).toContainText("Draft saved");
  await expect(wf.getByTestId("as-d-freeze")).toBeEnabled();
  const definition = (await wf.getAttribute("data-definition"))!;
  const put = (d: Draft, b: Record<string, unknown>) => call("PUT", `/studio/stores/${store}/drafts/${d.draft}`, { generation: d.generation, ...b });
  const revisions = async () => (await call("GET", `/studio/stores/${store}/definitions/${definition}`)).body.revisions.length as number;

  // saved elsewhere with the same graph and layout: Freeze freezes this copy
  let d = await draftOf(call, store, definition);
  expect((await put(d, { body: d.body, layout: d.layout })).status).toBe(200);
  await wf.getByTestId("as-d-freeze").click();
  await expect(wf).toHaveAttribute("data-saved", "1");
  expect(await revisions()).toBe(1);

  // a new draft, then its graph changed elsewhere: Freeze refuses and keeps the other graph
  await selectNode(wf, "Add");
  await wf.getByTestId("ncv-in-right").selectOption("a");
  await wf.getByTestId("as-d-save").click();
  await expect(wf.getByTestId("ncv-notice")).toContainText("Draft saved");
  d = await draftOf(call, store, definition);
  const body = { ...d.body, returns: ["completed", "elsewhere"] };
  expect((await put(d, { body })).status).toBe(200);
  const theirs = await draftOf(call, store, definition);
  await expect(wf.getByTestId("as-d-freeze")).toBeEnabled();
  await wf.getByTestId("as-d-freeze").click();
  await expect(wf.getByTestId("ncv-stale")).toBeVisible();
  await expect(wf.getByTestId("ncv-notice")).toContainText("DRAFT_CONFLICT");
  expect(await revisions()).toBe(1);
  const after = await draftOf(call, store, definition);
  expect([after.generation, after.body]).toEqual([theirs.generation, theirs.body]);

  // a copy read without a draft: a draft saved elsewhere meanwhile is neither frozen over nor saved over
  expect((await call("DELETE", `/studio/stores/${store}/drafts/${after.draft}`)).status).toBeLessThan(300);
  await wf.getByTestId("wf-draft-reload").click();
  await expect(wf.getByTestId("ncv-stale")).toHaveCount(0);
  await selectNode(wf, "Add");
  await wf.getByTestId("ncv-in-right").selectOption("a");
  const r1 = (await call("GET", `/studio/stores/${store}/definitions/${definition}`)).body;
  const created = await call("POST", `/studio/stores/${store}/drafts`, { project, definition, body: { ...r1.body, returns: ["completed", "other"] }, layout: {}, baseRevision: r1.revisions[0].revision, requestId: `e2e-${Date.now()}` });
  expect(created.status).toBe(201);
  const other = await draftOf(call, store, definition);
  await wf.getByTestId("as-d-freeze").click();
  await expect(wf.getByTestId("ncv-stale")).toBeVisible();
  await expect(wf.getByTestId("ncv-notice")).toContainText("DRAFT_CONFLICT");
  await wf.getByTestId("as-d-save").click();
  await expect(wf.getByTestId("ncv-notice")).toContainText("The draft was not saved");
  expect(await revisions()).toBe(1);
  const last = await draftOf(call, store, definition);
  expect([last.draft, last.generation, last.body]).toEqual([other.draft, other.generation, other.body]);
  expect(errs).toEqual([]);
});

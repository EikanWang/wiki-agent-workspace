/** Agent Studio catalog (V13 LIB-03, NATIVE/CATALOG): WAW's component library (Library.tsx) in the Library of
 * a Studio project, and the exact pins of a run. A pinned Skill is archived and its run reopened exactly; its bytes
 * are then removed from the store (as a lost or pruned blob would be) and the pin says missing_pin, with no newer
 * revision put in its place and no launch; the same bytes restored resolve it again. The reverse dependencies of a
 * Skill are its callers, and a caller hidden from the reviewer leaves no name, id or count in what the reviewer sees.
 *
 * The profile sample is made from a blank project through the store's API (agentstudio_profile.ts). */
import { execFileSync } from "node:child_process";
import { readFileSync, rmSync } from "node:fs";
import { expect, test, type Locator, type Page } from "@playwright/test";
import { blankProject, type Call, login, personalReady } from "./agentstudio_helpers";
import { fixture, graph, launch, outputs, profile, reopen } from "./agentstudio_profile";

test.use({ viewport: { width: 1680, height: 1300 } });
test.setTimeout(300000);
test.use({ actionTimeout: 15000 });
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

const sql = (db: string, q: string) => execFileSync("sqlite3", ["-cmd", ".timeout 5000", db, q], { encoding: "utf8" }).trim();
/** Remove a Skill revision's bytes: its blobs and its materialised package (the removed blobs, as hex, are returned). */
function dropBytes(db: string, rev: string): { digest: string; size: number; hex: string }[] {
  const body = JSON.parse(sql(db, `SELECT body FROM revision WHERE rev_id='${rev}'`));
  const kept = Object.values(body.entries as Record<string, { sha256: string }>).map((e) => {
    const [size, hex] = sql(db, `SELECT size, hex(bytes) FROM blob WHERE digest='${e.sha256}'`).split("|");
    return { digest: e.sha256, size: Number(size), hex };
  });
  // blobs refuse DELETE by trigger: a damaged store is simulated by lifting it for the deletion and restoring it verbatim
  const trigger = sql(db, "SELECT sql FROM sqlite_master WHERE type='trigger' AND name='blob_no_delete'");
  const gone = kept.map((k) => `DELETE FROM blob WHERE digest='${k.digest}';`).join("");
  sql(db, `BEGIN; DROP TRIGGER blob_no_delete; ${gone} ${trigger}; COMMIT;`);
  rmSync(`${db}.packages/${rev}`, { recursive: true, force: true });
  return kept;
}
const restoreBytes = (db: string, kept: { digest: string; size: number; hex: string }[]) => {
  for (const k of kept) sql(db, `INSERT OR IGNORE INTO blob(digest,size,bytes) VALUES('${k.digest}',${k.size},X'${k.hex}')`);
};

async function library(view: Locator): Promise<Locator> {
  await view.getByTestId("as-tab-library").click();
  await view.getByTestId("as-library-catalog").click();
  const lib = view.getByTestId("as-library");
  await expect(lib.getByTestId("lib-list")).toBeVisible();
  return lib;
}
async function openRun(wf: Locator, rid: string): Promise<Locator> {
  await wf.getByTestId("as-tab-runs").click();
  await wf.getByTestId("as-run-pick").selectOption(rid);
  const run = wf.getByTestId("as-run");
  await expect(run).toHaveAttribute("data-run", rid, { timeout: 20000 });
  await expect(run).toHaveAttribute("data-status", "completed");
  const pins = run.getByTestId("as-run-pins");
  await pins.locator(":scope > summary").click();
  return pins;
}
const pin = (pins: Locator, kind: string) => pins.locator(`[data-testid="as-run-pin"][data-kind="${kind}"]`);
const asPrincipal = async (page: Page, view: Locator, token: string) => {
  await view.getByTestId("as-settings").click();
  await view.getByTestId("as-token").fill(token);
  await view.getByTestId("as-token-apply").click();
  await expect.poll(() => page.evaluate(() => sessionStorage.getItem("waw.studio.token") ?? "")).toBe(token);
};

async function sample(page: Page, call: Call, store: string, extra = false) {
  await personalReady(call);
  const { view, project } = await blankProject(page, store);
  const P = await profile(call, store, project, { Analysis: (a) => graph(a) });
  await P.freeze("goalUs", "LatencyUs", 70);
  await P.freeze("profile", "KernelProfile", P.value("input-initial.json"));
  const second = extra ? await P.component("agent", "Second analyst", (await P.ok("GET", `/revisions/${P.agent.revision}`)).body) : null;
  const db = (await (await page.request.get(`/e2e/studio-store?name=${store}`)).json()).path as string;
  return { view, project, P, second, db };
}

test("Agent Studio catalog: LIB-03 — an archived pin reopens its run exactly; with its bytes gone the pin says missing_pin, nothing newer is substituted and no run starts; the same bytes resolve it again", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `ca-${Date.now().toString(36)}`;
  const { view, project, P, db } = await sample(page, call, store);
  const expA = fixture("expected-A.json");
  const sk1 = P.skill.revision;
  let wf = await reopen(page, view, store, "Analysis");
  const rid = await launch(wf, { profile: "v1", goalUs: "v1" });
  const before = await outputs(call, store, rid);
  expect(before).toEqual(expA.terminalOutput);
  let pins = await openRun(wf, rid);
  await expect(pins).toHaveAttribute("data-access", "available");
  await expect(pin(pins, "skill")).toHaveAttribute("data-revision", sk1);
  await expect(pin(pins, "skill")).toHaveAttribute("data-resolution", "exact");
  const digest = (await P.ok("GET", `/runs/${rid}/pins`)).pins.find((p: any) => p.kind === "skill").digest;

  // a newer revision of the same Skill: it is never offered in place of the pinned one
  const d = await P.ok("POST", "/drafts", { project, fromRevision: sk1, requestId: `d2-${Date.now()}` });
  const cur = await P.ok("GET", `/drafts/${d.draft}`);
  const upd = await P.ok("PUT", `/drafts/${d.draft}`, { generation: cur.generation, body: { root: "analyst", files: { "SKILL.md": { text: "---\nname: analyst\ndescription: Compare again.\n---\n# Analyst 2\n" } } } });
  const sk2 = (await P.ok("POST", `/drafts/${d.draft}/freeze`, { generation: upd.generation, requestId: `f2-${Date.now()}` })).revision as string;
  expect(sk2).not.toBe(sk1);

  // archive r1 in the Library catalog: the run reopens on the same revision and digest, marked archived
  let lib = await library(view);
  await lib.getByTestId("lib-archived").check(); // keep r1 visible when the catalog refreshes after archiving
  await lib.locator(`[data-testid="lib-item"][data-kind="skill"][data-id="${P.skill.definition}"]`).click();
  const r1 = lib.locator(`[data-testid="lib-revision"][data-ref="${sk1}"]`);
  await r1.getByTestId("lib-archive").click();
  await expect(r1).toHaveAttribute("data-status", "archived");
  wf = await reopen(page, view, store, "Analysis");
  pins = await openRun(wf, rid);
  await expect(pin(pins, "skill")).toHaveAttribute("data-revision", sk1);
  await expect(pin(pins, "skill")).toHaveAttribute("data-resolution", "exact");
  await expect(pin(pins, "skill")).toHaveAttribute("data-archived", "true");
  await expect(pin(pins, "skill")).toContainText(digest.replace(/^sha256:/, "").slice(0, 11));
  expect(await outputs(call, store, rid)).toEqual(before);

  // the bytes are gone: an explicit missing pin, the exact revision named, nothing newer in its place
  const kept = dropBytes(db, sk1);
  wf = await reopen(page, view, store, "Analysis");
  pins = await openRun(wf, rid);
  await expect(pins).toHaveAttribute("data-access", "unavailable");
  await expect(pin(pins, "skill")).toHaveAttribute("data-revision", sk1);
  await expect(pin(pins, "skill")).toHaveAttribute("data-resolution", "missing_pin");
  await expect(pin(pins, "skill")).toContainText("missing pin");
  await expect(pins.getByTestId("as-run-pins-diags")).toContainText(sk1);
  await expect(pins).not.toContainText(sk2);
  expect(JSON.stringify(await P.ok("GET", `/runs/${rid}/pins`))).not.toContain(sk2);
  expect(await outputs(call, store, rid)).toEqual(before);  // the history stays readable
  const runsBefore = (await P.ok("GET", `/projects/${project}/runs`)).runs.length;
  await wf.getByTestId("as-launch-run").click();
  for (const port of ["profile", "goalUs"]) await wf.locator(`[data-testid="as-run-version"][data-port="${port}"]`).selectOption({ label: "v1" });
  await wf.getByTestId("as-launch-go").click();
  await expect(wf.getByTestId("as-launch").getByTestId("as-msg")).toHaveAttribute("data-error", "true");
  await expect(wf.getByTestId("as-launch").getByTestId("as-msg")).toContainText("missing_pin");
  await expect(wf.getByTestId("as-launch").getByTestId("as-msg")).toContainText("The run was not launched");
  await expect(wf.getByTestId("as-launch").getByTestId("as-msg")).toContainText(sk1);
  expect((await P.ok("GET", `/projects/${project}/runs`)).runs.length).toBe(runsBefore);
  await wf.getByTestId("as-launch-cancel").click();  // the failed launch kept the dialog open
  lib = await library(view);
  await lib.getByTestId("lib-archived").check();
  await lib.locator(`[data-testid="lib-item"][data-kind="skill"][data-id="${P.skill.definition}"]`).click();
  const ld = lib.locator(`[data-testid="lib-revision"][data-ref="${sk1}"]`).getByTestId("lib-diags");
  await expect(ld).toContainText("missing_pin");
  await expect(ld).toContainText("Analyst skill r1");
  await expect(ld).toContainText(digest.replace(/^sha256:/, "").slice(0, 12));
  await expect(ld).toContainText("nothing is substituted");

  // the same bytes back: the exact pin resolves again and a new run starts on it
  restoreBytes(db, kept);
  wf = await reopen(page, view, store, "Analysis");
  pins = await openRun(wf, rid);
  await expect(pin(pins, "skill")).toHaveAttribute("data-resolution", "exact");
  const again = await launch(wf, { profile: "v1", goalUs: "v1" });
  expect(await outputs(call, store, again)).toEqual(before);
  expect(errs).toEqual([]);
});

test("Agent Studio catalog: NATIVE/CATALOG — a Skill's reverse dependencies are its callers; archived, it leaves the default list and still realises its run; a caller hidden from the reviewer leaves no name, id or count", async ({ page }, info) => {
  const { call, errs } = await login(page);
  const store = `cb-${Date.now().toString(36)}`;
  const { view, project, P, second, db } = await sample(page, call, store, true);
  const wf = await reopen(page, view, store, "Analysis");
  const rid = await launch(wf, { profile: "v1", goalUs: "v1" });

  // the owner sees both callers and follows one to its editor
  let lib = await library(view);
  const item = lib.locator(`[data-testid="lib-item"][data-kind="skill"][data-id="${P.skill.definition}"]`);
  await expect(item.getByTestId("lib-item-callers")).toHaveText(" 2 callers");
  await item.click();
  const callers = lib.locator(`[data-testid="lib-revision"][data-ref="${P.skill.revision}"] [data-testid="lib-caller"]`);
  await expect(callers).toHaveCount(2);
  await expect(lib.getByTestId("lib-skill")).toContainText("Second analyst");
  const original = page.viewportSize()!;
  for (const width of [1366, 1024]) {
    await page.setViewportSize({ width, height: 768 });
    await page.screenshot({ path: info.outputPath(`catalog-${width}.png`) });
  }
  await page.setViewportSize(original);
  await callers.filter({ hasText: "Second analyst" }).getByTestId("lib-open-caller").click();
  await expect(view.getByTestId("as-library-space").getByTestId("as-editor")).toHaveAttribute("data-kind", "agent");
  await expect(view.getByTestId("as-library-space").getByTestId("as-editor")).toContainText("Second analyst");

  // hidden from the reviewer: one caller, no name, id or revision of the hidden one anywhere the reviewer looks
  await P.ok("POST", `/projects/${project}/visibility`, { principal: "local-reviewer", definition: second!.definition, visible: false });
  const reviewer = JSON.parse(readFileSync(`${db}.principals.json`, "utf8"))["local-reviewer"] as string;
  await asPrincipal(page, view, reviewer);
  const rwf = await reopen(page, view, store, "Analysis");
  lib = await library(view);
  await expect(lib.locator(`[data-testid="lib-item"][data-kind="skill"][data-id="${P.skill.definition}"]`).getByTestId("lib-item-callers")).toHaveText(" 1 caller");
  await lib.locator(`[data-testid="lib-item"][data-kind="skill"][data-id="${P.skill.definition}"]`).click();
  await expect(lib.locator(`[data-testid="lib-revision"][data-ref="${P.skill.revision}"] [data-testid="lib-caller"]`)).toHaveCount(1);
  const seen = await page.locator("body").innerText();
  const html = await page.content();
  for (const s of ["Second analyst", second!.definition, second!.revision]) { expect(seen).not.toContain(s); expect(html).not.toContain(s); }
  // the reviewer reopens the run: its pins resolve exactly; the hidden caller is not among them
  await view.getByTestId("as-tab-designer").click();
  let pins = await openRun(rwf, rid);
  await expect(pin(pins, "skill")).toHaveAttribute("data-resolution", "exact");
  expect(await page.content()).not.toContain(second!.definition);

  // archived by the owner: out of the default list, listed with "archived", and still realising its pinned run
  await P.ok("POST", `/projects/${project}/components/library/skills/archive`, { ref: P.skill.revision, archived: true });
  const awf = await reopen(page, view, store, "Analysis");
  lib = await library(view);
  await expect(lib.locator(`[data-testid="lib-item"][data-kind="skill"][data-id="${P.skill.definition}"]`)).toHaveCount(0);
  await lib.getByTestId("lib-archived").check();
  await lib.locator(`[data-testid="lib-item"][data-kind="skill"][data-id="${P.skill.definition}"]`).click();
  await expect(lib.locator(`[data-testid="lib-revision"][data-ref="${P.skill.revision}"]`)).toHaveAttribute("data-status", "archived");
  await view.getByTestId("as-tab-designer").click();
  pins = await openRun(awf, rid);
  await expect(pin(pins, "skill")).toHaveAttribute("data-archived", "true");
  await expect(pin(pins, "skill")).toHaveAttribute("data-resolution", "exact");
  expect(await page.content()).not.toContain("Second analyst");
  await asPrincipal(page, view, "");
  const owf = await reopen(page, view, store, "Analysis");
  const rid2 = await launch(owf, { profile: "v1", goalUs: "v1" });
  expect((await P.ok("GET", `/runs/${rid2}/pins`)).pins.find((p: any) => p.kind === "skill")).toMatchObject({ revision: P.skill.revision, archived: true, resolution: "exact" });
  expect(errs).toEqual([]);
});

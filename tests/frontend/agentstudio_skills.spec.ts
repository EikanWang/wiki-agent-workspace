/** Agent Studio Skill components (task K02): WAW's Skill package editor embedded on the store's package drafts of a
 * project, run through E01–E05 of the package editor (modules/03-Skills.md §3, §8.1) in the Studio build. Fixture
 * folders are written with Node's fs under os.tmpdir(), which the server (same machine) reads; exports are compared
 * there byte for byte, and revisions through the Studio API. No suggestions or evaluations exist in this build, so
 * the generated-patch clause of E03 does not apply.
 *
 * Each test adds its own store, so nothing depends on an earlier test. */
import { expect, test, type Locator, type Page } from "@playwright/test";
import crypto from "crypto";
import fs from "fs";
import os from "os";
import path from "path";
import zlib from "zlib";
import { blankProject, type Call, catalog, components, create, freeze, latest, login, shellMsg } from "./agentstudio_helpers";

test.use({ viewport: { width: 1680, height: 1100 } });
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

const SKILL_CRLF = ["---", "name: crlf-skill", "description: A package with CRLF line endings – é", "---", "", "# CRLF skill – é", "",
  "First line.", "Second line.", "See [the guide](references/guide.md).", ""].join("\r\n");
const FIXTURE: Record<string, Buffer> = {
  "SKILL.md": Buffer.from(SKILL_CRLF, "utf8"),
  "references/guide.md": Buffer.from("# Guide\n\nPlain LF text.\n", "utf8"),
  "notes.txt": Buffer.from("one\r\ntwo\nthree\r\nlast without newline", "utf8"),
  "assets/logo.bin": Buffer.from(Array.from({ length: 300 }, (_, i) => (i * 7) % 256)),
  "scripts/run.sh": Buffer.from("#!/bin/sh\necho hi\n", "utf8"),
};
const EXEC = new Set(["scripts/run.sh"]);
const sha = (b: Buffer | string) => crypto.createHash("sha256").update(b).digest("hex");

function makeFixture(): { dir: string; out: string; cleanup: () => void } {
  const base = fs.mkdtempSync(path.join(os.tmpdir(), "as-skp-e2e-"));
  const dir = path.join(base, "crlf-skill");
  for (const [rel, data] of Object.entries(FIXTURE)) {
    fs.mkdirSync(path.dirname(path.join(dir, rel)), { recursive: true });
    fs.writeFileSync(path.join(dir, rel), data);
    fs.chmodSync(path.join(dir, rel), EXEC.has(rel) ? 0o755 : 0o644);
  }
  const out = path.join(base, "exported");
  fs.mkdirSync(out);
  return { dir, out, cleanup: () => fs.rmSync(base, { recursive: true, force: true }) };
}

/** A .zip (stored, no compression) whose entries carry Unix modes: enough to hand the importer any path or link. */
function zipOf(entries: [string, Buffer, number][]): Buffer {
  const locals: Buffer[] = [], central: Buffer[] = [];
  let offset = 0;
  for (const [name, data, mode] of entries) {
    const n = Buffer.from(name, "utf8"), crc = zlib.crc32(data) >>> 0;
    const lh = Buffer.alloc(30);
    lh.writeUInt32LE(0x04034b50, 0); lh.writeUInt16LE(20, 4); lh.writeUInt32LE(crc, 14);
    lh.writeUInt32LE(data.length, 18); lh.writeUInt32LE(data.length, 22); lh.writeUInt16LE(n.length, 26);
    const ch = Buffer.alloc(46);
    ch.writeUInt32LE(0x02014b50, 0); ch.writeUInt16LE(0x0314, 4); ch.writeUInt16LE(20, 6); ch.writeUInt32LE(crc, 16);
    ch.writeUInt32LE(data.length, 20); ch.writeUInt32LE(data.length, 24); ch.writeUInt16LE(n.length, 28);
    ch.writeUInt32LE((mode << 16) >>> 0, 38); ch.writeUInt32LE(offset, 42);
    locals.push(lh, n, data);
    central.push(ch, n);
    offset += 30 + n.length + data.length;
  }
  const cd = Buffer.concat(central), end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50, 0); end.writeUInt16LE(entries.length, 8); end.writeUInt16LE(entries.length, 10);
  end.writeUInt32LE(cd.length, 12); end.writeUInt32LE(offset, 16);
  return Buffer.concat([...locals, cd, end]);
}

const dirty = (skp: Locator, n: number) => expect(skp.getByTestId("skp-dirty")).toHaveAttribute("data-count", String(n));
const fileItem = (skp: Locator, p: string) => skp.locator(`[data-testid="skp-file"][data-path="${p}"]`);
const pkgApi = (store: string, project: string) => `/studio/stores/${store}/projects/${project}/skill-packages/drafts`;
type Entries = Record<string, { sha256: string; executable: boolean }>;
const entriesOf = async (call: Call, store: string, rev: string) =>
  (await call("GET", `/studio/stores/${store}/revisions/${rev}`)).body.body.entries as Entries;

async function save(skp: Locator) {
  await skp.getByTestId("skp-save").click();
  await expect(skp.getByTestId("skp-msg")).toContainText("Saved as snapshot");
  await dirty(skp, 0);
}
async function check(skp: Locator, state: "passed" | "failed") {
  await skp.getByTestId("skp-check").click();
  await expect(skp.getByTestId("skp-check-state")).toHaveAttribute("data-state", state);
}
/** The Adopt bar of the Studio Skill: whether the server has a check for the package draft's current snapshot. */
const adoptBar = (ed: Locator) => ed.getByTestId("as-skill-adopt-bar");
async function openPackages(ed: Locator) {
  const list = ed.getByTestId("as-skill-packages");
  if (!(await list.evaluate((d) => (d as HTMLDetailsElement).open))) await list.locator("summary").click();
  return list;
}
async function reopenSkill(page: Page, view: Locator, store: string, name: string) {
  await page.reload();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  if (!(await page.getByTestId("as-panel").isVisible())) await page.getByTestId("activity-agentstudio").click();
  await page.getByTestId("as-store").selectOption(store);
  await page.getByTestId("as-picker-project").selectOption({ label: "Blank" });
  await components(view);
  await view.locator(`[data-testid="as-item"][data-kind="skill"][data-name="${name}"]`).click();
  const ed = view.getByTestId("as-editor");
  await expect(ed.getByTestId("as-title")).toHaveText(name);
  return ed;
}

test("Agent Studio Skills: E01 and E05 — an imported package exported untouched keeps every byte and flag; one edit changes only its range; asset and mode changes each invalidate the check, late results stay with their snapshot, the original pin is kept", async ({ page }) => {
  const fx = makeFixture();
  try {
    const { call, errs } = await login(page);
    const store = `sk1-${Date.now().toString(36)}`;
    const { view, project } = await blankProject(page, store);
    const ed = await create(view, "skill", "Pack");
    const skp = ed.getByTestId("skp-view");
    await expect(skp.getByTestId("skp-source")).toHaveAttribute("data-path", "SKILL.md");
    const studioPkg = await skp.getAttribute("data-id");

    // the folder is imported as a package draft of this project, beside the Skill's own
    await openPackages(ed);
    await ed.getByTestId("skp-import").click();
    await page.getByTestId("skp-import-path").fill(fx.dir);
    await page.getByTestId("skp-import-go").click();
    await expect(skp).not.toHaveAttribute("data-id", studioPkg!);
    await expect(skp.getByTestId("skp-title")).toHaveText("crlf-skill");
    await expect(skp.getByTestId("skp-file")).toHaveCount(5);
    await expect(fileItem(skp, "scripts/run.sh")).toHaveAttribute("data-executable", "true");
    await expect(fileItem(skp, "assets/logo.bin")).toHaveAttribute("data-binary", "true");
    await expect(adoptBar(ed)).toHaveAttribute("data-checked", "false");
    await expect(ed.getByTestId("as-skill-adopt")).toBeDisabled();

    // E01 untouched: check, export, every path, byte and executable flag as imported
    await check(skp, "passed");
    await skp.getByTestId("skp-export-target").fill(path.join(fx.out, "untouched"));
    fs.mkdirSync(path.join(fx.out, "untouched"));
    await skp.getByTestId("skp-export").click();
    await expect(skp.getByTestId("skp-export-result")).toContainText("5 files");
    const untouched = path.join(fx.out, "untouched", "crlf-skill");
    for (const [rel, data] of Object.entries(FIXTURE)) {
      expect(fs.readFileSync(path.join(untouched, rel)).equals(data), `${rel} is byte-identical`).toBe(true);
      expect((fs.statSync(path.join(untouched, rel)).mode & 0o111) !== 0, `${rel} keeps its executable flag`).toBe(EXEC.has(rel));
    }

    // adopted and frozen: revision 1 holds exactly these bytes and flags
    await expect(adoptBar(ed)).toHaveAttribute("data-ok", "true");
    await ed.getByTestId("as-skill-adopt").click();
    await expect(shellMsg(ed)).toContainText("package snapshot adopted: 5 files");
    await freeze(ed);
    const r1 = latest(await catalog(call, store, project), "Pack");
    const pinned = await entriesOf(call, store, r1);
    expect(Object.fromEntries(Object.entries(pinned).map(([p, e]) => [p, [e.sha256, e.executable]])))
      .toEqual(Object.fromEntries(Object.entries(FIXTURE).map(([p, b]) => [p, [sha(b), EXEC.has(p)]])));

    // the frozen Skill is edited in a package draft whose origin is revision 1
    await expect(skp).toHaveAttribute("data-id", /.+/);
    await expect.poll(async () => (await call("GET", `${pkgApi(store, project)}/${await skp.getAttribute("data-id")}`)).body?.origin?.baseRevision).toBe(r1);
    await expect(skp.getByTestId("skp-file")).toHaveCount(5);
    await fileItem(skp, "SKILL.md").click();
    const src = skp.getByTestId("skp-source");
    await expect(src).toHaveValue(SKILL_CRLF.replace(/\r\n/g, "\n"));
    await src.fill(SKILL_CRLF.replace(/\r\n/g, "\n").replace("Second line.", "Second line, edited."));
    await dirty(skp, 1);
    const saveReq = page.waitForRequest((r) => r.method() === "POST" && r.url().endsWith("/save"));
    await skp.getByTestId("skp-save").click();
    const at = Buffer.byteLength(SKILL_CRLF.slice(0, SKILL_CRLF.indexOf("Second line") + "Second line".length), "utf8");
    expect((await saveReq).postDataJSON().ops).toEqual([{ op: "edit", path: "SKILL.md", edits: [{ start: at, end: at, expected: "", replacement: ", edited" }] }]);
    await dirty(skp, 0);
    await check(skp, "passed");
    fs.mkdirSync(path.join(fx.out, "edited"));
    await skp.getByTestId("skp-export-target").fill(path.join(fx.out, "edited"));
    await skp.getByTestId("skp-export").click();
    await expect(skp.getByTestId("skp-export-result")).toContainText("5 files");
    const edited = path.join(fx.out, "edited", "crlf-skill");
    expect(fs.readFileSync(path.join(edited, "SKILL.md")).equals(Buffer.from(SKILL_CRLF.replace("Second line.", "Second line, edited."), "utf8"))).toBe(true);
    for (const rel of Object.keys(FIXTURE).filter((r) => r !== "SKILL.md")) expect(fs.readFileSync(path.join(edited, rel)).equals(FIXTURE[rel]), rel).toBe(true);
    // the origin keeps its bytes
    const pkg = await skp.getAttribute("data-id");
    expect((await call("GET", `${pkgApi(store, project)}/${pkg}/file?path=SKILL.md&origin=true`)).body.sha256).toBe(sha(FIXTURE["SKILL.md"]));
    await expect(adoptBar(ed)).toHaveAttribute("data-checked", "true");

    // E05: an executable-flag change invalidates the check on its own
    await fileItem(skp, "notes.txt").click();
    await skp.getByTestId("skp-exec").click();
    await save(skp);
    await expect(adoptBar(ed)).toHaveAttribute("data-checked", "false");
    await expect(ed.getByTestId("as-skill-adopt")).toBeDisabled();
    await check(skp, "passed");
    await expect(adoptBar(ed)).toHaveAttribute("data-checked", "true");
    // and so does an asset change
    await fileItem(skp, "assets/logo.bin").click();
    await skp.getByTestId("skp-replace").setInputFiles({ name: "logo.bin", mimeType: "application/octet-stream", buffer: Buffer.from([0, 1, 2, 255, 254]) });
    await dirty(skp, 1);
    await save(skp);
    await expect(adoptBar(ed)).toHaveAttribute("data-checked", "false");
    await expect(ed.getByTestId("as-skill-adopt")).toBeDisabled();
    await skp.getByTestId("skp-tab-review").click();
    const rows = skp.getByTestId("skp-snapshot-row");
    await expect(rows.filter({ hasText: "current" })).toContainText("not checked");
    await expect(rows.filter({ hasText: "check passed" })).toHaveCount(2);

    // a late result: the check of this snapshot answers only after another tab has saved the next one
    const tested = (await skp.getByTestId("skp-snapshot").getAttribute("data-value"))!;
    let release!: () => void;
    const held = new Promise<void>((r) => { release = r; });
    await page.route("**/skill-packages/drafts/*/check", async (route) => { await held; await route.continue(); });
    const answered = page.waitForResponse((r) => r.url().endsWith("/check"));
    await skp.getByTestId("skp-check").click();
    const token = await skp.getByTestId("skp-token").textContent();
    const other = await call("POST", `${pkgApi(store, project)}/${pkg}/save`, { token, ops: [{ op: "mode", path: "scripts/run.sh", executable: false }] });
    expect(other.status).toBe(200);
    release();
    expect((await (await answered).json()).snapshot).toBe(tested);
    await page.unroute("**/skill-packages/drafts/*/check");
    // the result belongs to the snapshot it tested; the newer one is not checked, and cannot be adopted
    await expect(adoptBar(ed)).toHaveAttribute("data-checked", "false");
    await expect(ed.getByTestId("as-skill-adopt")).toBeDisabled();
    const now = (await call("GET", `${pkgApi(store, project)}/${pkg}`)).body;
    expect(now.snapshot).toBe(other.body.snapshot);
    expect(now.check).toBeNull();
    expect(now.snapshots.find((s: { snapshot: string }) => s.snapshot === tested)).toMatchObject({ checked: true, ok: true });
    await skp.getByTestId("skp-reopen").click();
    await expect(skp.getByTestId("skp-snapshot")).toHaveAttribute("data-value", other.body.snapshot);
    await expect(fileItem(skp, "scripts/run.sh")).toHaveAttribute("data-executable", "false");

    // checked and adopted, revision 2 has the three changes; revision 1, the original pin, is as it was
    await check(skp, "passed");
    await ed.getByTestId("as-skill-adopt").click();
    await expect(shellMsg(ed)).toContainText("package snapshot adopted: 5 files");
    await freeze(ed, 2);
    const r2 = latest(await catalog(call, store, project), "Pack");
    const two = await entriesOf(call, store, r2);
    expect(two["SKILL.md"].sha256).toBe(sha(SKILL_CRLF.replace("Second line.", "Second line, edited.")));
    expect(two["assets/logo.bin"].sha256).toBe(sha(Buffer.from([0, 1, 2, 255, 254])));
    expect([two["notes.txt"].executable, two["scripts/run.sh"].executable]).toEqual([true, false]);
    expect(two["references/guide.md"]).toEqual(pinned["references/guide.md"]);
    expect(await entriesOf(call, store, r1)).toEqual(pinned);
    // nothing was ever written into the imported folder
    for (const [rel, data] of Object.entries(FIXTURE)) expect(fs.readFileSync(path.join(fx.dir, rel)).equals(data)).toBe(true);
    expect(errs).toEqual([]);
  } finally {
    fx.cleanup();
  }
});

test("Agent Studio Skills: E02 and E03 — a YAML error and a missing resource survive save and reopen and block export and adoption until repaired; one save wins per token, the other author keeps the buffer and reloads or saves separately; Undo restores the last edit", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `sk2-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  let ed = await create(view, "skill", "Notes");
  let skp = ed.getByTestId("skp-view");
  const src = () => skp.getByTestId("skp-source");
  await expect(src()).toHaveAttribute("data-path", "SKILL.md");
  const head = await src().inputValue();
  expect(head).toContain("name: notes");
  // an unrelated file, saved first
  await skp.getByTestId("skp-new-file").click();
  await skp.getByTestId("skp-new-file-path").fill("notes.txt");
  await skp.getByTestId("skp-new-file-create").click();
  await src().fill("unrelated\r\ncontent\n");
  await save(skp);
  const pkg = (await skp.getAttribute("data-id"))!;
  const notes = (await call("GET", `${pkgApi(store, project)}/${pkg}/file?path=notes.txt`)).body.sha256;

  // E02: a YAML error and a link to a file that is not in the package
  await fileItem(skp, "SKILL.md").click();
  const broken = head.replace("name: notes", "name notes").replace(/\n*$/, "\n\nSee [the guide](references/guide.md).\n");
  await src().fill(broken);
  await save(skp);
  // the draft survives a reload and reopening the Skill
  ed = await reopenSkill(page, view, store, "Notes");
  skp = ed.getByTestId("skp-view");
  await expect(skp).toHaveAttribute("data-id", pkg);
  await expect(src()).toHaveValue(broken);
  await skp.getByTestId("skp-tab-diagnostics").click();
  const diag = (code: string) => skp.locator(`[data-testid="skp-diagnostic"][data-code="${code}"][data-severity="error"]`);
  await expect(diag("yaml_invalid")).toHaveCount(1);
  await expect(diag("broken_link")).toHaveCount(1);
  // each points at its place in SKILL.md
  await expect(diag("yaml_invalid").getByTestId("skp-diagnostic-open")).toHaveText(/^SKILL\.md:\d+/);
  const linkLine = broken.split("\n").findIndex((l) => l.includes("references/guide.md")) + 1;
  await expect(diag("broken_link").getByTestId("skp-diagnostic-open")).toHaveText(new RegExp(`^SKILL\\.md:${linkLine}\\b`));
  await check(skp, "failed");
  await expect(skp.getByTestId("skp-export-blocked")).toBeVisible();
  await expect(skp.getByTestId("skp-export")).toHaveCount(0);
  await expect(adoptBar(ed)).toHaveAttribute("data-checked", "true");
  await expect(adoptBar(ed)).toHaveAttribute("data-ok", "false");
  await expect(ed.getByTestId("as-skill-adopt")).toBeDisabled();
  // the YAML repaired: only the missing resource is left
  await fileItem(skp, "SKILL.md").click();
  await src().fill(broken.replace("name notes", "name: notes"));
  await save(skp);
  await check(skp, "failed");
  await expect(skp.getByTestId("skp-export-tab").getByTestId("skp-diagnostic")).toHaveCount(1);
  await expect(skp.getByTestId("skp-export-tab").getByTestId("skp-diagnostic")).toHaveAttribute("data-code", "broken_link");
  await expect(ed.getByTestId("as-skill-adopt")).toBeDisabled();
  // the resource added: the check passes, export and adoption are offered
  await skp.getByTestId("skp-new-file").click();
  await skp.getByTestId("skp-new-file-path").fill("references/guide.md");
  await skp.getByTestId("skp-new-file-create").click();
  await src().fill("# Guide\n");
  await save(skp);
  await check(skp, "passed");
  await expect(skp.getByTestId("skp-export")).toBeVisible();
  await expect(ed.getByTestId("as-skill-adopt")).toBeEnabled();
  expect((await call("GET", `${pkgApi(store, project)}/${pkg}/file?path=notes.txt`)).body.sha256).toBe(notes);
  await ed.getByTestId("as-skill-adopt").click();
  await expect(shellMsg(ed)).toContainText("package snapshot adopted: 3 files");
  await freeze(ed);
  const r1 = latest(await catalog(call, store, project), "Notes");
  expect((await entriesOf(call, store, r1))["notes.txt"].sha256).toBe(notes);

  // E03: this author types; another tab saves the same package draft with the same token first
  await expect.poll(async () => (await skp.getAttribute("data-id")) !== pkg).toBe(true);
  const mine = (await skp.getAttribute("data-id"))!;
  await fileItem(skp, "SKILL.md").click();
  const saved = await src().inputValue();
  await src().fill(`${saved}My words.\n`);
  await dirty(skp, 1);
  await src().fill(`${saved}My words.\nMore words.\n`);
  await dirty(skp, 1);
  const token = await skp.getByTestId("skp-token").textContent();
  const other = await call("POST", `${pkgApi(store, project)}/${mine}/save`, { token, ops: [{ op: "create", path: "other.md", content: "from the other tab\n" }] });
  expect(other.status).toBe(200);
  await skp.getByTestId("skp-save").click();
  await expect(skp.getByTestId("skp-conflict")).toBeVisible();
  await expect(skp.getByTestId("skp-msg")).toContainText("draft_conflict");
  await expect(src()).toHaveValue(`${saved}My words.\nMore words.\n`);
  await dirty(skp, 1);
  // Undo takes the last edit back (typing on replaces one operation), and the buffer is the author's again on redo by typing
  await skp.getByTestId("skp-undo").click();
  await dirty(skp, 0);
  await expect(src()).toHaveValue(saved);
  await src().fill(`${saved}My words.\n`);
  await dirty(skp, 1);
  // saved separately: a new package draft with the author's text; the first keeps the other tab's save
  await skp.getByTestId("skp-save").click();
  await expect(skp.getByTestId("skp-conflict")).toBeVisible();
  await skp.getByTestId("skp-conflict-fork").click();
  await expect(skp).not.toHaveAttribute("data-id", mine);
  await expect(skp.getByTestId("skp-msg")).toContainText("separate draft");
  await expect(src()).toHaveValue(`${saved}My words.\n`);
  await expect(fileItem(skp, "other.md")).toHaveCount(0);
  const fork = (await skp.getAttribute("data-id"))!;
  expect((await call("GET", `${pkgApi(store, project)}/${fork}/file?path=SKILL.md`)).body.text).toBe(`${saved}My words.\n`);
  const first = (await call("GET", `${pkgApi(store, project)}/${mine}`)).body;
  expect(first.snapshot).toBe(other.body.snapshot);
  expect((await call("GET", `${pkgApi(store, project)}/${mine}/file?path=SKILL.md`)).body.text).toBe(saved);
  // Reload on a conflict: the newer saved version replaces the unsaved operation
  await src().fill(`${saved}My words.\nDropped.\n`);
  const t2 = await skp.getByTestId("skp-token").textContent();
  expect((await call("POST", `${pkgApi(store, project)}/${fork}/save`, { token: t2, ops: [{ op: "create", path: "newer.md", content: "newer\n" }] })).status).toBe(200);
  await skp.getByTestId("skp-save").click();
  await expect(skp.getByTestId("skp-conflict")).toBeVisible();
  await skp.getByTestId("skp-conflict-reload").click();
  await expect(skp.getByTestId("skp-conflict")).toHaveCount(0);
  await dirty(skp, 0);
  await expect(fileItem(skp, "newer.md")).toHaveCount(1);
  await fileItem(skp, "SKILL.md").click();
  await expect(src()).toHaveValue(`${saved}My words.\n`);
  // the frozen revision is untouched by all of it
  expect((await entriesOf(call, store, r1))["SKILL.md"]).toEqual((await entriesOf(call, store, latest(await catalog(call, store, project), "Notes")))["SKILL.md"]);
  expect(errs).toEqual([]);
});

test("Agent Studio Skills: E04 — an unsafe import fails before any draft is made or anything is written outside its target; the preview runs no script and makes no network request", async ({ page }) => {
  const fx = makeFixture();
  try {
    const requests: string[] = [];
    page.on("request", (r) => requests.push(r.url()));
    const { call, errs } = await login(page);
    const store = `sk4-${Date.now().toString(36)}`;
    const { view, project } = await blankProject(page, store);
    const ed = await create(view, "skill", "Safe");
    const skp = ed.getByTestId("skp-view");
    await expect(skp.getByTestId("skp-source")).toHaveAttribute("data-path", "SKILL.md");
    const own = (await skp.getAttribute("data-id"))!;
    const drafts = async () => ((await call("GET", pkgApi(store, project))).body.drafts as { id: string }[]).map((d) => d.id);
    const listed = await drafts();
    expect(listed).toEqual([own]);
    const studioDraft = async () => (await call("GET", `/studio/stores/${store}/definitions/${await view.getByTestId("as-editor").getAttribute("data-definition")}`)).body;
    const before = JSON.stringify((await studioDraft()).draft?.body ?? null);
    const outside = () => fs.readdirSync(path.dirname(fx.dir)).sort();
    const around = outside();

    await openPackages(ed);
    // a folder with a link in it
    fs.symlinkSync("/etc/hostname", path.join(fx.dir, "linked.txt"));
    await ed.getByTestId("skp-import").click();
    await page.getByTestId("skp-import-path").fill(fx.dir);
    await page.getByTestId("skp-import-go").click();
    await expect(page.getByTestId("skp-import-error")).toContainText("unsafe_link");
    await expect(page.getByTestId("skp-import-dialog")).toBeVisible();
    // archives that would write outside the package, or hold a link
    for (const [entries, code] of [[[["../escaped.txt", Buffer.from("x"), 0o100644]], "unsafe_path"],
      [[["sample/SKILL.md", Buffer.from("---\nname: sample\ndescription: x\n---\n"), 0o100644], ["sample/link", Buffer.from("/etc/passwd"), 0o120777]], "unsafe_link"]] as [[string, Buffer, number][], string][]) {
      const refused = page.waitForResponse((r) => r.request().method() === "POST" && r.url().endsWith("/skill-packages/drafts"));
      await page.getByTestId("skp-import-file").setInputFiles({ name: "evil.zip", mimeType: "application/zip", buffer: zipOf(entries) });
      const answer = await refused;
      expect(answer.status()).toBeGreaterThanOrEqual(400);
      expect((await answer.json()).error.code).toBe(code);
      await expect(page.getByTestId("skp-import-error")).toContainText(code);
    }
    await page.getByTestId("skp-import-cancel").click();
    // no draft was made or replaced, the Skill's own package and Studio draft are as they were, nothing written outside
    expect(await drafts()).toEqual(listed);
    await expect(skp).toHaveAttribute("data-id", own);
    expect(JSON.stringify((await studioDraft()).draft?.body ?? null)).toBe(before);
    expect(outside()).toEqual(around);
    expect(fs.existsSync(path.join(path.dirname(fx.dir), "escaped.txt"))).toBe(false);

    // the preview of remote references and markup: shown as text, nothing loaded or run
    const src = skp.getByTestId("skp-source");
    const initial = await src.inputValue();
    await src.fill([initial, "![pixel](https://remote-host.invalid/pixel.png)", "<script>window.__asPwned = 'script'</script>",
      '<img src="https://remote-host.invalid/x.png" onerror="window.__asPwned = \'onerror\'">', "[script link](javascript:window.__asPwned='href')", ""].join("\n"));
    await dirty(skp, 1);
    const body = skp.getByTestId("skp-preview-body");
    await expect(body.getByTestId("skp-inert-image").first()).toContainText("not loaded");
    await expect(body.locator("img, script, iframe, [src], [onerror], a[href^='javascript']")).toHaveCount(0);
    await save(skp);
    await check(skp, "passed");
    await page.waitForTimeout(700);
    expect(requests.filter((u) => u.includes("remote-host.invalid"))).toEqual([]);
    expect(await page.evaluate(() => (window as unknown as { __asPwned?: string }).__asPwned)).toBeUndefined();

    // without the link, the same folder imports
    fs.unlinkSync(path.join(fx.dir, "linked.txt"));
    await ed.getByTestId("skp-import").click();
    await page.getByTestId("skp-import-path").fill(fx.dir);
    await page.getByTestId("skp-import-go").click();
    await expect(skp.getByTestId("skp-title")).toHaveText("crlf-skill");
    expect((await drafts()).length).toBe(2);
    expect(errs).toEqual([]);
  } finally {
    fx.cleanup();
  }
});

/** Skill package editor (docs/SKILL_PACKAGES.md): drafts of Agent Skill packages edited in the browser against the real
 * backend (backend/app/skill_packages.py). Fixture packages are written with Node's fs under os.tmpdir(), which the
 * server (same machine) can read, and exports are checked there byte for byte.
 * The Skill an Agent node binds (Open bound Skill, Create draft from it, Return to workflow) is tested against the real
 * binding resolver in bound.spec.ts. Only the last test here uses a mock, and says so: the answer `sourceAccess:
 * "denied"`, which the resolver of a single-user installation never gives. */
import { expect, test, type Page } from "@playwright/test";
import { openStudio } from "./agentstudio_helpers";
import fs from "fs";
import os from "os";
import path from "path";

const TOKEN = "test-access-token-0123456789abcdef";
const API = "/skill-packages";

test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

async function login(page: Page) {
  await page.goto("/");
  await page.getByTestId("login-token").fill(TOKEN);
  await page.getByTestId("login-token").press("Enter");
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
}

/** A request to the app's API from the page (session cookie + CSRF token), as another tab of the same user would send it. */
function call<T = any>(page: Page, method: string, url: string, body?: unknown): Promise<{ status: number; body: T }> {
  return page.evaluate(async ([method, url, body]) => {
    const csrf = (await (await fetch("/api/v1/bootstrap")).json()).csrf_token;
    const r = await fetch(`/api/v1${url}`, { method: method as string, headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
    return { status: r.status, body: await r.json().catch(() => null) };
  }, [method, url, body] as const) as Promise<{ status: number; body: T }>;
}

/** Sign in with no draft left from an earlier test; `before` can make drafts through the API before the list is shown. */
async function start(page: Page, before?: () => Promise<void>): Promise<string[]> {
  const errs: string[] = [];
  page.on("pageerror", (e) => errs.push(String(e)));
  await login(page);
  for (const d of (await call(page, "GET", `${API}/drafts`)).body.drafts) await call(page, "DELETE", `${API}/drafts/${d.id}`);
  await before?.();
  await openStudio(page, "packages");
  await expect(page.getByTestId("skp-list")).toBeVisible();
  return errs;
}

async function newDraft(page: Page, name: string) {
  await page.getByTestId("skp-new").click();
  await page.getByTestId("skp-new-name").fill(name);
  await page.getByTestId("skp-new-description").fill(`Browser test package ${name}`);
  await page.getByTestId("skp-new-create").click();
  await expect(page.getByTestId("skp-view").getByTestId("skp-title")).toHaveText(name);
  await expect(page.getByTestId("skp-source")).toHaveValue(new RegExp(`name: ${name}`));
}

const dirty = (page: Page, n: number) => expect(page.getByTestId("skp-dirty")).toHaveAttribute("data-count", String(n));
const fileItem = (page: Page, p: string) => page.locator(`[data-testid="skp-file"][data-path="${p}"]`);
const listItem = (page: Page, id: string) => page.locator(`[data-testid="skp-item"][data-id="${id}"]`);
const draftId = async (page: Page) => (await page.getByTestId("skp-view").getAttribute("data-id"))!;

// ---- the fixture package: CRLF text with a non-ASCII character, mixed line endings, a binary file, an executable
const SKILL_CRLF = ["---", "name: crlf-skill", "description: Demo package with CRLF line endings – démo", "---", "", "# CRLF skill – démo", "",
  "First line.", "Second line.", "See [the guide](references/guide.md).", ""].join("\r\n");
const FIXTURE: Record<string, Buffer> = {
  "SKILL.md": Buffer.from(SKILL_CRLF, "utf8"),
  "references/guide.md": Buffer.from("# Guide\n\nPlain LF text.\n", "utf8"),
  "notes.txt": Buffer.from("one\r\ntwo\nthree\r\nlast without newline", "utf8"),
  "assets/logo.bin": Buffer.from(Array.from({ length: 300 }, (_, i) => (i * 7) % 256)), // has NUL bytes and invalid UTF-8
  "scripts/run.sh": Buffer.from("#!/bin/sh\necho hi\n", "utf8"),
};

function makeFixture(): { dir: string; out: string; cleanup: () => void } {
  const base = fs.mkdtempSync(path.join(os.tmpdir(), "skp-e2e-"));
  const dir = path.join(base, "crlf-skill");
  for (const [rel, data] of Object.entries(FIXTURE)) {
    fs.mkdirSync(path.dirname(path.join(dir, rel)), { recursive: true });
    fs.writeFileSync(path.join(dir, rel), data);
    fs.chmodSync(path.join(dir, rel), rel === "scripts/run.sh" ? 0o755 : 0o644);
  }
  const out = path.join(base, "exported");
  fs.mkdirSync(out);
  return { dir, out, cleanup: () => fs.rmSync(base, { recursive: true, force: true }) };
}

async function importPath(page: Page, p: string) {
  await page.getByTestId("skp-import").click();
  await page.getByTestId("skp-import-path").fill(p);
  await page.getByTestId("skp-import-go").click();
}

test("New: edit SKILL.md, the identities are shown, Save changes token and snapshot but not the origin, Reopen shows the saved text", async ({ page }) => {
  const errs = await start(page);
  await expect(page.getByTestId("skp-list-empty")).toBeVisible();
  await newDraft(page, "e2e-new");
  const view = page.getByTestId("skp-view");
  const src = view.getByTestId("skp-source");
  await expect(page.getByTestId("skp-item")).toHaveCount(1);
  await expect(page.getByTestId("skp-item").first()).toContainText("e2e-new");

  // the identities are always on the screen
  const origin = await view.getByTestId("skp-origin").getAttribute("data-value");
  const token = await view.getByTestId("skp-token").textContent();
  const snapshot = await view.getByTestId("skp-snapshot").getAttribute("data-value");
  expect(origin).toBeTruthy();
  expect(token).toBeTruthy();
  expect(snapshot).toMatch(/^[0-9a-f]{64}$/);
  await expect(view.getByTestId("skp-dirty")).toHaveText("unsaved changes: 0 operations");
  await expect(view.getByTestId("skp-save")).toBeDisabled();
  await expect(view.getByTestId("skp-check")).toBeEnabled();

  // typing is one operation, and typing on replaces it
  const initial = await src.inputValue();
  await src.fill(`${initial}Use this skill for the first test.\n`);
  await expect(view.getByTestId("skp-dirty")).toHaveText("unsaved changes: 1 operation");
  await src.fill(`${initial}Use this skill for the first test.\nAnd for the second.\n`);
  await dirty(page, 1);
  await expect(listItem(page, await draftId(page)).getByTestId("skp-item-unsaved")).toBeVisible();
  // Check is for the saved snapshot: not offered while operations are unsaved
  await expect(view.getByTestId("skp-check")).toBeDisabled();
  await expect(view.getByTestId("skp-check-hint")).toHaveText("save first");
  // token, snapshot and origin are those of the saved version until Save
  await expect(view.getByTestId("skp-token")).toHaveText(token!);
  await expect(view.getByTestId("skp-preview-body")).toContainText("And for the second.");

  await view.getByTestId("skp-save").click();
  await dirty(page, 0);
  await expect(view.getByTestId("skp-msg")).toContainText("Saved as snapshot");
  await expect(view.getByTestId("skp-token")).not.toHaveText(token!);
  await expect(view.getByTestId("skp-snapshot")).not.toHaveAttribute("data-value", snapshot!);
  await expect(view.getByTestId("skp-origin")).toHaveAttribute("data-value", origin!);
  await expect(src).toHaveValue(`${initial}Use this skill for the first test.\nAnd for the second.\n`);

  // Reopen with unsaved text asks, Discard gives the saved text back
  await src.fill(`${initial}not saved\n`);
  await dirty(page, 1);
  await view.getByTestId("skp-reopen").click();
  await expect(page.getByTestId("skp-unsaved-dialog")).toBeVisible();
  await page.getByTestId("skp-unsaved-discard").click();
  await dirty(page, 0);
  await expect(src).toHaveValue(`${initial}Use this skill for the first test.\nAnd for the second.\n`);

  // closing and opening the draft from the list shows the saved text too
  const id = await draftId(page);
  await view.getByTestId("skp-close").click();
  await expect(page.getByTestId("skp-view")).toHaveCount(0);
  await listItem(page, id).click();
  await expect(page.getByTestId("skp-source")).toHaveValue(`${initial}Use this skill for the first test.\nAnd for the second.\n`);
  const saved = await call(page, "GET", `${API}/drafts/${id}/file?path=SKILL.md`);
  expect(saved.body.text).toBe(`${initial}Use this skill for the first test.\nAnd for the second.\n`);

  // metadata (editable, in the source) and host information (read-only) are separate blocks
  await page.getByTestId("skp-tab-review").click();
  await expect(page.getByTestId("skp-meta")).toContainText("editable");
  await expect(page.getByTestId("skp-meta")).toContainText("e2e-new");
  await expect(page.getByTestId("skp-host")).toContainText("read-only");
  await expect(page.getByTestId("skp-host")).toContainText(origin!);
  await expect(page.getByTestId("skp-limits")).toContainText("files");
  await expect(page.getByTestId("skp-host").locator("input, textarea, select")).toHaveCount(0);

  // deleting the draft asks in an in-app dialog
  await listItem(page, id).getByTestId("skp-delete").click();
  await expect(page.getByTestId("skp-delete-dialog")).toBeVisible();
  await page.getByTestId("skp-delete-cancel").click();
  await expect(page.getByTestId("skp-item")).toHaveCount(1);
  await listItem(page, id).getByTestId("skp-delete").click();
  await page.getByTestId("skp-delete-confirm").click();
  await expect(page.getByTestId("skp-item")).toHaveCount(0);
  await expect(page.getByTestId("skp-view")).toHaveCount(0);
  expect(errs).toEqual([]);
});

test("Import a CRLF + binary + executable folder: edit one line, save, check, export; untouched bytes are identical", async ({ page }) => {
  const fx = makeFixture();
  try {
    const errs = await start(page);
    await importPath(page, fx.dir);
    const view = page.getByTestId("skp-view");
    await expect(view.getByTestId("skp-title")).toHaveText("crlf-skill");
    await expect(view.getByTestId("skp-file")).toHaveCount(5);
    await expect(fileItem(page, "scripts/run.sh")).toHaveAttribute("data-executable", "true");
    await expect(fileItem(page, "notes.txt")).toHaveAttribute("data-executable", "false");
    await expect(fileItem(page, "assets/logo.bin")).toHaveAttribute("data-binary", "true");
    await expect(fileItem(page, "assets/logo.bin").getByTestId("skp-mark-binary")).toBeVisible();
    await expect(view.getByTestId("skp-diff-file")).toHaveCount(0);

    // a binary file is described, not shown as text
    await fileItem(page, "assets/logo.bin").click();
    await expect(view.getByTestId("skp-binary")).toContainText("binary – preserved byte for byte");
    await expect(view.getByTestId("skp-binary-size")).toHaveText("300");
    await expect(view.getByTestId("skp-binary-hex")).toContainText("00 07 0e 15");
    await expect(view.getByTestId("skp-source")).toHaveCount(0);

    // the text file is shown with LF, and edited by byte range of the saved file
    await fileItem(page, "SKILL.md").click();
    const src = view.getByTestId("skp-source");
    await expect(src).toHaveValue(SKILL_CRLF.replace(/\r\n/g, "\n"));
    await expect(view.getByTestId("skp-eol")).toContainText("CRLF");
    await src.fill(SKILL_CRLF.replace(/\r\n/g, "\n").replace("Second line.", "Second line, edited.\nA new line."));
    await dirty(page, 1);
    await page.getByTestId("skp-tab-diff").click();
    await expect(view.locator('[data-testid="skp-diff-file"][data-path="SKILL.md"]')).toHaveAttribute("data-status", "modified");
    await expect(view.getByTestId("skp-diff-file")).toHaveCount(1);
    await expect(fileItem(page, "SKILL.md")).toHaveAttribute("data-status", "modified");

    const saveReq = page.waitForRequest((r) => r.method() === "POST" && r.url().endsWith("/save"));
    await view.getByTestId("skp-save").click();
    const ops = (await saveReq).postDataJSON().ops;
    // one edit operation with one byte range: only what was typed is sent, with the file's own line ending
    const at = Buffer.byteLength(SKILL_CRLF.slice(0, SKILL_CRLF.indexOf("Second line") + "Second line".length), "utf8");
    expect(ops).toEqual([{ op: "edit", path: "SKILL.md", edits: [{ start: at, end: at, expected: "", replacement: ", edited.\r\nA new line" }] }]);
    await dirty(page, 0);

    // Check the saved snapshot, then export exactly it
    await view.getByTestId("skp-check").click();
    await expect(view.getByTestId("skp-check-state")).toHaveAttribute("data-state", "passed");
    await expect(view.getByTestId("skp-export-file")).toHaveCount(5);
    await expect(view.locator('[data-testid="skp-export-file"][data-path="scripts/run.sh"]')).toContainText("yes");
    await view.getByTestId("skp-export-target").fill(fx.out);
    await view.getByTestId("skp-export").click();
    await expect(view.getByTestId("skp-export-result")).toContainText(path.join(fx.out, "crlf-skill"));

    const exported = path.join(fx.out, "crlf-skill");
    for (const rel of ["references/guide.md", "notes.txt", "assets/logo.bin", "scripts/run.sh"]) {
      expect(fs.readFileSync(path.join(exported, rel)).equals(FIXTURE[rel]), `${rel} is byte-identical`).toBe(true);
    }
    const expected = SKILL_CRLF.replace("Second line.", "Second line, edited.\r\nA new line.");
    const got = fs.readFileSync(path.join(exported, "SKILL.md"));
    expect(got.equals(Buffer.from(expected, "utf8")), "untouched lines kept CRLF, the new line got CRLF").toBe(true);
    expect(got.toString("utf8").replace(/\r\n/g, "")).not.toContain("\n"); // no bare LF came in
    expect(fs.statSync(path.join(exported, "scripts/run.sh")).mode & 0o111).not.toBe(0);
    expect(fs.statSync(path.join(exported, "notes.txt")).mode & 0o111).toBe(0);
    expect(fs.readdirSync(exported).sort()).toEqual(["SKILL.md", "assets", "notes.txt", "references", "scripts"]);
    // the imported folder is never written
    for (const [rel, data] of Object.entries(FIXTURE)) expect(fs.readFileSync(path.join(fx.dir, rel)).equals(data)).toBe(true);

    // an existing target is refused, with the server's code
    await view.getByTestId("skp-export").click();
    await expect(view.getByTestId("skp-export-error")).toContainText("target_exists");
    await expect(view.getByTestId("skp-export-result")).toHaveCount(0);
    // a relative target too
    await view.getByTestId("skp-export-target").fill("relative/place");
    await view.getByTestId("skp-export").click();
    await expect(view.getByTestId("skp-export-error")).toContainText("bad_target");
    // a .zip archive of the same snapshot
    await view.getByTestId("skp-export-format").selectOption("zip");
    await view.getByTestId("skp-export-target").fill(path.join(fx.out, "crlf-skill.zip"));
    await view.getByTestId("skp-export").click();
    await expect(view.getByTestId("skp-export-result")).toContainText("crlf-skill.zip");
    expect(fs.readFileSync(path.join(fx.out, "crlf-skill.zip")).subarray(0, 2).toString()).toBe("PK");
    await expect(view.getByTestId("skp-export-download")).toHaveAttribute("href", /\/archive\?snapshot=[0-9a-f]{64}$/);

    // an unsaved operation takes the export away from view: it is for the saved, checked snapshot
    await fileItem(page, "scripts/run.sh").click();
    await view.getByTestId("skp-exec").click();
    await dirty(page, 1);
    await expect(fileItem(page, "scripts/run.sh")).toHaveAttribute("data-executable", "false");
    await expect(view.getByTestId("skp-export-unsaved")).toBeVisible();
    await view.getByTestId("skp-undo").click();
    await dirty(page, 0);
    await expect(fileItem(page, "scripts/run.sh")).toHaveAttribute("data-executable", "true");

    // the exported archive, uploaded from the browser, is imported as a draft of its own with the same snapshot
    const snapshot = await view.getByTestId("skp-snapshot").getAttribute("data-value");
    const first = await draftId(page);
    await page.getByTestId("skp-import").click();
    await page.getByTestId("skp-import-file").setInputFiles(path.join(fx.out, "crlf-skill.zip"));
    await expect(page.getByTestId("skp-view")).not.toHaveAttribute("data-id", first);
    await expect(page.getByTestId("skp-title")).toHaveText("crlf-skill");
    await expect(page.getByTestId("skp-snapshot")).toHaveAttribute("data-value", snapshot!);
    await expect(page.getByTestId("skp-file")).toHaveCount(5);
    await expect(fileItem(page, "scripts/run.sh")).toHaveAttribute("data-executable", "true");
    await expect(page.getByTestId("skp-item")).toHaveCount(2);
    expect(errs).toEqual([]);
  } finally {
    fx.cleanup();
  }
});

test("Undo takes unsaved operations back, the last one or any one in the Review tab", async ({ page }) => {
  const errs = await start(page);
  await newDraft(page, "e2e-undo");
  const view = page.getByTestId("skp-view");
  const src = view.getByTestId("skp-source");
  const initial = await src.inputValue();
  await expect(view.getByTestId("skp-undo")).toBeDisabled();

  await src.fill(`${initial}typed text\n`);
  await dirty(page, 1);
  await view.getByTestId("skp-new-file").click();
  await view.getByTestId("skp-new-file-path").fill("notes/extra.md");
  await view.getByTestId("skp-new-file-create").click();
  await dirty(page, 2);
  await expect(fileItem(page, "notes/extra.md")).toHaveAttribute("data-status", "added");
  await expect(view.getByTestId("skp-source")).toHaveAttribute("data-path", "notes/extra.md");
  await view.getByTestId("skp-source").fill("hello\n");
  await dirty(page, 3);

  await page.getByTestId("skp-tab-review").click();
  await expect(view.getByTestId("skp-op")).toHaveCount(3);
  await expect(view.getByTestId("skp-op").nth(1)).toContainText("New file notes/extra.md");

  await view.getByTestId("skp-undo").click(); // the text of the new file
  await dirty(page, 2);
  await expect(view.getByTestId("skp-source")).toHaveValue("");
  await view.getByTestId("skp-undo").click(); // the new file
  await dirty(page, 1);
  await expect(fileItem(page, "notes/extra.md")).toHaveCount(0);
  await expect(view.getByTestId("skp-source")).toHaveAttribute("data-path", "SKILL.md");
  await expect(view.getByTestId("skp-source")).toHaveValue(`${initial}typed text\n`);
  await view.getByTestId("skp-undo").click(); // the typed text
  await dirty(page, 0);
  await expect(view.getByTestId("skp-source")).toHaveValue(initial);
  await expect(view.getByTestId("skp-undo")).toBeDisabled();

  // one operation out of several, from the Review tab
  await view.getByTestId("skp-source").fill(`${initial}typed again\n`);
  await view.getByTestId("skp-new-file").click();
  await view.getByTestId("skp-new-file-path").fill("extra.txt");
  await view.getByTestId("skp-new-file-create").click();
  await dirty(page, 2);
  await view.getByTestId("skp-op").first().getByTestId("skp-op-undo").click();
  await dirty(page, 1);
  await expect(view.getByTestId("skp-op")).toHaveCount(1);
  await expect(view.getByTestId("skp-op").first()).toContainText("New file extra.txt");
  await fileItem(page, "SKILL.md").click();
  await expect(view.getByTestId("skp-source")).toHaveValue(initial);
  // nothing was saved by any of this
  expect((await call(page, "GET", `${API}/drafts/${await draftId(page)}/file?path=SKILL.md`)).body.text).toBe(initial);
  await view.getByTestId("skp-undo").click();
  await dirty(page, 0);
  expect(errs).toEqual([]);
});

test("Conflict: a competing save keeps the author's text; Save as separate draft and Reload both work", async ({ page }) => {
  const errs = await start(page);
  await newDraft(page, "e2e-conflict");
  const view = page.getByTestId("skp-view");
  const src = view.getByTestId("skp-source");
  const initial = await src.inputValue();
  const first = await draftId(page);
  const mine = `${initial}My text that must not be lost.\n`;
  await src.fill(mine);
  await dirty(page, 1);

  // the same draft saved from somewhere else (another tab) with the token this tab holds
  const token = await view.getByTestId("skp-token").textContent();
  const other = await call(page, "POST", `${API}/drafts/${first}/save`, { token, ops: [{ op: "create", path: "other.md", content: "from the other tab\n" }] });
  expect(other.status).toBe(200);

  await view.getByTestId("skp-save").click();
  await expect(view.getByTestId("skp-conflict")).toBeVisible();
  await expect(view.getByTestId("skp-msg")).toContainText("draft_conflict");
  await expect(src).toHaveValue(mine); // the buffer and the operation are as they were
  await dirty(page, 1);
  await expect(view.getByTestId("skp-token")).toHaveText(token!);
  await src.fill(`${mine}Still typing.\n`); // and the author can go on writing
  await dirty(page, 1);

  await view.getByTestId("skp-conflict-fork").click();
  await expect(page.getByTestId("skp-view")).not.toHaveAttribute("data-id", first);
  await expect(page.getByTestId("skp-msg")).toContainText("separate draft");
  await expect(page.getByTestId("skp-source")).toHaveValue(`${mine}Still typing.\n`);
  await dirty(page, 0);
  await expect(page.getByTestId("skp-conflict")).toHaveCount(0);
  await expect(page.getByTestId("skp-item")).toHaveCount(2);
  await expect(fileItem(page, "other.md")).toHaveCount(0); // the fork is the version the author was working on
  const second = await draftId(page);
  expect((await call(page, "GET", `${API}/drafts/${second}/file?path=SKILL.md`)).body.text).toBe(`${mine}Still typing.\n`);
  // the first draft is as the other tab saved it
  const firstNow = (await call(page, "GET", `${API}/drafts/${first}`)).body;
  expect(firstNow.tree.entries.map((e: { path: string }) => e.path)).toEqual(["SKILL.md", "other.md"]);
  expect((await call(page, "GET", `${API}/drafts/${first}/file?path=SKILL.md`)).body.text).toBe(initial);

  // Reload: the newer saved version replaces the unsaved operations
  await page.getByTestId("skp-source").fill(`${mine}Dropped on purpose.\n`);
  await dirty(page, 1);
  const token2 = await page.getByTestId("skp-token").textContent();
  expect((await call(page, "POST", `${API}/drafts/${second}/save`, { token: token2, ops: [{ op: "create", path: "newer.md", content: "newer\n" }] })).status).toBe(200);
  await page.getByTestId("skp-save").click();
  await expect(page.getByTestId("skp-conflict")).toBeVisible();
  await expect(page.getByTestId("skp-source")).toHaveValue(`${mine}Dropped on purpose.\n`);
  await page.getByTestId("skp-conflict-reload").click();
  await expect(page.getByTestId("skp-conflict")).toHaveCount(0);
  await dirty(page, 0);
  await expect(page.getByTestId("skp-source")).toHaveValue(`${mine}Still typing.\n`);
  await expect(fileItem(page, "newer.md")).toHaveCount(1);
  await expect(page.getByTestId("skp-token")).not.toHaveText(token2!);
  expect(errs).toEqual([]);
});

test("An unsafe import is refused with the server's code and makes no draft", async ({ page }) => {
  const fx = makeFixture();
  try {
    const errs = await start(page);
    fs.symlinkSync("/etc/hostname", path.join(fx.dir, "linked.txt")); // a package may not contain links
    await importPath(page, fx.dir);
    await expect(page.getByTestId("skp-import-error")).toContainText("unsafe_link");
    await expect(page.getByTestId("skp-import-error")).toContainText("linked.txt");
    await expect(page.getByTestId("skp-import-dialog")).toBeVisible(); // no navigation
    await expect(page.getByTestId("skp-view")).toHaveCount(0);

    await page.getByTestId("skp-import-path").fill(path.join(fx.dir, "no-such-folder"));
    await page.getByTestId("skp-import-go").click();
    await expect(page.getByTestId("skp-import-error")).toContainText("import_not_found");
    await page.getByTestId("skp-import-path").fill("relative/skill");
    // Both paths produce the same message. Wait for this request before observing the upload.
    const relative = page.waitForResponse((r) => r.request().method() === "POST" && r.url().endsWith("/skill-packages/drafts"));
    await page.getByTestId("skp-import-go").click();
    expect((await (await relative).json()).error.code).toBe("import_not_found");
    await expect(page.getByTestId("skp-import-error")).toContainText("import_not_found");

    // an upload that is not an archive: refused the same way
    const refused = page.waitForResponse((r) => r.request().method() === "POST" && r.url().endsWith("/skill-packages/drafts"));
    await page.getByTestId("skp-import-file").setInputFiles({ name: "broken.zip", mimeType: "application/zip", buffer: Buffer.from("this is not a zip archive") });
    const answer = await refused;
    expect(answer.status()).toBeGreaterThanOrEqual(400);
    await expect(page.getByTestId("skp-import-error")).toContainText(`${(await answer.json()).error.code}: `);
    await page.getByTestId("skp-import-cancel").click();
    await expect(page.getByTestId("skp-import-dialog")).toHaveCount(0);
    await expect(page.getByTestId("skp-item")).toHaveCount(0);
    await expect(page.getByTestId("skp-view")).toHaveCount(0);
    expect((await call(page, "GET", `${API}/drafts`)).body.drafts).toEqual([]);

    // without the link the same folder is imported
    fs.unlinkSync(path.join(fx.dir, "linked.txt"));
    await importPath(page, fx.dir);
    await expect(page.getByTestId("skp-view").getByTestId("skp-title")).toHaveText("crlf-skill");
    await expect(page.getByTestId("skp-item")).toHaveCount(1);
    expect(errs).toEqual([]);
  } finally {
    fx.cleanup();
  }
});

test("Unsaved changes: switching drafts asks Save / Discard / Cancel in an in-app dialog", async ({ page }) => {
  let alpha = "", beta = "";
  const errs = await start(page, async () => {
    alpha = (await call(page, "POST", `${API}/drafts`, { kind: "new", name: "e2e-alpha", description: "First draft" })).body.id;
    beta = (await call(page, "POST", `${API}/drafts`, { kind: "new", name: "e2e-beta", description: "Second draft" })).body.id;
  });
  let nativeDialogs = 0;
  page.on("dialog", (d) => { nativeDialogs++; void d.dismiss(); });
  await expect(page.getByTestId("skp-item")).toHaveCount(2);
  await listItem(page, alpha).click();
  const view = page.getByTestId("skp-view");
  await expect(view.getByTestId("skp-title")).toHaveText("e2e-alpha");
  const src = view.getByTestId("skp-source");
  const initial = await src.inputValue();
  await src.fill(`${initial}unsaved words\n`);
  await dirty(page, 1);
  // the browser is asked to confirm before the page goes away while operations are unsaved
  const unloadBlocked = () => page.evaluate(() => { const e = new Event("beforeunload", { cancelable: true }); window.dispatchEvent(e); return e.defaultPrevented; });
  expect(await unloadBlocked()).toBe(true);

  // Cancel: stay, with the text
  await listItem(page, beta).click();
  await expect(page.getByTestId("skp-unsaved-dialog")).toBeVisible();
  await expect(page.getByTestId("skp-unsaved-dialog")).toContainText("1 unsaved operation");
  await page.getByTestId("skp-unsaved-cancel").click();
  await expect(page.getByTestId("skp-unsaved-dialog")).toHaveCount(0);
  await expect(view.getByTestId("skp-title")).toHaveText("e2e-alpha");
  await expect(src).toHaveValue(`${initial}unsaved words\n`);
  await dirty(page, 1);
  // Escape cancels too
  await listItem(page, beta).click();
  await expect(page.getByTestId("skp-unsaved-dialog")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("skp-unsaved-dialog")).toHaveCount(0);
  await expect(view.getByTestId("skp-title")).toHaveText("e2e-alpha");

  // closing the draft asks as well
  await page.getByTestId("skp-close").click();
  await expect(page.getByTestId("skp-unsaved-dialog")).toBeVisible();
  await page.getByTestId("skp-unsaved-cancel").click();
  await dirty(page, 1);

  // Discard: the other draft opens, the text is gone
  await listItem(page, beta).click();
  await page.getByTestId("skp-unsaved-discard").click();
  await expect(page.getByTestId("skp-view")).toHaveAttribute("data-id", beta);
  await expect(page.getByTestId("skp-title")).toHaveText("e2e-beta");
  await listItem(page, alpha).click();
  await expect(page.getByTestId("skp-view")).toHaveAttribute("data-id", alpha);
  await expect(page.getByTestId("skp-source")).toHaveValue(initial);

  // Save: the text is saved, then the other draft opens
  await page.getByTestId("skp-source").fill(`${initial}kept words\n`);
  await dirty(page, 1);
  await listItem(page, beta).click();
  await page.getByTestId("skp-unsaved-save").click();
  await expect(page.getByTestId("skp-view")).toHaveAttribute("data-id", beta);
  expect((await call(page, "GET", `${API}/drafts/${alpha}/file?path=SKILL.md`)).body.text).toBe(`${initial}kept words\n`);
  await listItem(page, alpha).click();
  await expect(page.getByTestId("skp-source")).toHaveValue(`${initial}kept words\n`);
  await dirty(page, 0);

  // leaving the view another way (not through the list) does not drop the text either: it is there on return
  await page.getByTestId("skp-source").fill(`${initial}kept words\nparked\n`);
  await dirty(page, 1);
  await page.evaluate((id) => window.dispatchEvent(new CustomEvent("waw:open-skill-package", { detail: { id: `skp:${id}` } })), beta);
  await expect(page.getByTestId("skp-view")).toHaveAttribute("data-id", beta);
  await expect(listItem(page, alpha).getByTestId("skp-item-unsaved")).toBeVisible();
  await listItem(page, alpha).click();
  await expect(page.getByTestId("skp-source")).toHaveValue(`${initial}kept words\nparked\n`);
  await dirty(page, 1);
  await page.getByTestId("skp-undo").click();
  await dirty(page, 0);
  expect(await unloadBlocked()).toBe(false);
  expect(nativeDialogs).toBe(0); // never window.confirm
  expect(errs).toEqual([]);
});

test("Preview is inert: no remote image is fetched, no script or event handler runs", async ({ page }) => {
  const requests: string[] = [];
  page.on("request", (r) => requests.push(r.url()));
  const errs = await start(page);
  await newDraft(page, "e2e-preview");
  const view = page.getByTestId("skp-view");
  const src = view.getByTestId("skp-source");
  const initial = await src.inputValue();
  await src.fill([initial,
    "![pixel](https://remote-host.invalid/pixel.png)",
    "![local](assets/picture.png)",
    "![proto](//remote-host.invalid/other.png)",
    "<script>window.__skpPwned = 'script'</script>",
    '<img src="https://remote-host.invalid/x.png" onerror="window.__skpPwned = \'onerror\'">',
    '<iframe src="https://remote-host.invalid/frame"></iframe>',
    "[remote](https://remote-host.invalid/page)",
    "[script link](javascript:window.__skpPwned='href')",
    "[the guide](references/guide.md)",
    ""].join("\n"));
  await dirty(page, 1);
  const body = view.getByTestId("skp-preview-body");
  await expect(body.getByTestId("skp-inert-image")).toHaveCount(3);
  await expect(body.getByTestId("skp-inert-image").first()).toContainText("https://remote-host.invalid/pixel.png");
  await expect(body.getByTestId("skp-inert-image").first()).toContainText("not loaded");
  await expect(body).toContainText("window.__skpPwned"); // HTML in the source is shown as the text it is
  await expect(body.locator("img, script, iframe, video, audio, object, embed, form, link, style, [src], [srcset], [style], [onerror], [onload], [onclick]")).toHaveCount(0);
  const remote = body.getByRole("link", { name: "remote", exact: true });
  await expect(remote).toHaveAttribute("rel", "noreferrer noopener");
  await expect(remote).toHaveAttribute("href", "https://remote-host.invalid/page");
  await expect(body.locator('a[href^="javascript"]')).toHaveCount(0);
  // the frontmatter is shown as a table of text, the link to a missing package file does nothing but say so
  await expect(view.getByTestId("skp-preview-meta")).toContainText("e2e-preview");
  await body.getByText("the guide", { exact: true }).click();
  await expect(view.getByTestId("skp-msg")).toContainText("references/guide.md is not a file of this package");

  await page.waitForTimeout(700); // time for anything that would load to start loading
  expect(requests.filter((u) => u.includes("remote-host.invalid"))).toEqual([]);
  expect(requests.filter((u) => /\/raw\?|picture\.png|skp-file:/.test(u))).toEqual([]);
  expect(await page.evaluate(() => (window as unknown as { __skpPwned?: string }).__skpPwned)).toBeUndefined();
  // the diagnostics name the missing file; they do not stop the author from saving
  await page.getByTestId("skp-tab-diagnostics").click();
  await expect(view.locator('[data-testid="skp-diagnostic"][data-code="broken_link"]').first()).toBeVisible();
  await view.getByTestId("skp-save").click();
  await dirty(page, 0);
  // Check fails for this snapshot, so there is nothing to export
  await view.getByTestId("skp-check").click();
  await expect(view.getByTestId("skp-check-state")).toHaveAttribute("data-state", "failed");
  await expect(view.getByTestId("skp-export-blocked")).toBeVisible();
  await expect(view.getByTestId("skp-export")).toHaveCount(0);
  expect(errs).toEqual([]);
});

test("Explorer: affected references are shown before a file is removed or moved; private material is flagged", async ({ page }) => {
  const fx = makeFixture();
  try {
    let id = "";
    const errs = await start(page, async () => {
      const r = await call(page, "POST", `${API}/drafts`, { kind: "import", path: fx.dir });
      expect(r.status).toBe(201);
      id = r.body.id;
    });
    await listItem(page, id).click();
    const view = page.getByTestId("skp-view");
    await expect(view.getByTestId("skp-file")).toHaveCount(5);

    // remove a file SKILL.md links to: the reference is shown first, Cancel changes nothing
    await fileItem(page, "references/guide.md").click();
    await expect(view.getByTestId("skp-source")).toHaveAttribute("data-path", "references/guide.md");
    await view.getByTestId("skp-remove").click();
    await expect(page.getByTestId("skp-refs-dialog")).toBeVisible();
    await expect(page.getByTestId("skp-affected")).toHaveCount(1);
    await expect(page.getByTestId("skp-affected")).toContainText("SKILL.md:10:");
    await expect(page.getByTestId("skp-affected")).toContainText("references/guide.md");
    await page.getByTestId("skp-refs-cancel").click();
    await dirty(page, 0);
    await expect(fileItem(page, "references/guide.md")).toHaveCount(1);

    // move it: the same reference is affected; after the move it is marked renamed
    await view.getByTestId("skp-rename").click();
    await view.getByTestId("skp-rename-to").fill("docs/guide.md");
    await view.getByTestId("skp-rename-apply").click();
    await expect(page.getByTestId("skp-affected")).toHaveCount(1);
    await page.getByTestId("skp-refs-confirm").click();
    await dirty(page, 1);
    await expect(fileItem(page, "docs/guide.md")).toHaveAttribute("data-status", "renamed");
    await expect(fileItem(page, "references/guide.md")).toHaveCount(0);
    await expect(view.getByTestId("skp-source")).toHaveAttribute("data-path", "docs/guide.md");
    await page.getByTestId("skp-tab-diagnostics").click();
    await expect(view.locator('[data-testid="skp-diagnostic"][data-code="broken_link"]')).toHaveCount(1);
    await view.getByTestId("skp-undo").click();
    await dirty(page, 0);
    await expect(fileItem(page, "references/guide.md")).toHaveCount(1);
    await expect(view.getByTestId("skp-diagnostic")).toHaveCount(0);

    // remove it for real: listed as removed, and restored from the origin
    await fileItem(page, "references/guide.md").click();
    await view.getByTestId("skp-remove").click();
    await page.getByTestId("skp-refs-confirm").click();
    await dirty(page, 1);
    await expect(view.locator('[data-testid="skp-removed"][data-path="references/guide.md"]')).toBeVisible();
    await expect(view.getByTestId("skp-file")).toHaveCount(4);
    await view.getByTestId("skp-restore-removed").click();
    await dirty(page, 2);
    await expect(fileItem(page, "references/guide.md")).toHaveAttribute("data-status", "same");
    await expect(view.getByTestId("skp-removed")).toHaveCount(0);

    // a file nothing refers to: the dialog says so
    await fileItem(page, "notes.txt").click();
    await view.getByTestId("skp-remove").click();
    await expect(page.getByTestId("skp-affected-summary")).toContainText("No reference");
    await page.getByTestId("skp-refs-cancel").click();

    // private material: flagged in a banner with the server's severity, and it blocks nothing
    await expect(view.getByTestId("skp-private")).toHaveCount(0);
    await view.getByTestId("skp-new-file").click();
    await view.getByTestId("skp-new-file-path").fill(".env");
    await view.getByTestId("skp-new-file-create").click();
    await expect(view.getByTestId("skp-private")).toContainText(".env");
    await expect(view.getByTestId("skp-private-item")).toHaveAttribute("data-severity", "warning");
    await expect(view.getByTestId("skp-save")).toBeEnabled();

    // executable flag, a binary file replaced by an upload, the package root renamed
    await fileItem(page, "notes.txt").click();
    await view.getByTestId("skp-exec").click();
    await expect(fileItem(page, "notes.txt")).toHaveAttribute("data-executable", "true");
    await fileItem(page, "assets/logo.bin").click();
    await expect(view.getByTestId("skp-binary")).toBeVisible();
    await view.getByTestId("skp-replace").setInputFiles({ name: "new.bin", mimeType: "application/octet-stream", buffer: Buffer.from([0, 1, 2, 255, 254]) });
    await expect(view.getByTestId("skp-binary-size")).toHaveText("5");
    await expect(fileItem(page, "assets/logo.bin")).toHaveAttribute("data-status", "modified");
    await view.getByTestId("skp-root").click();
    await view.getByTestId("skp-root-name").fill("renamed-skill");
    await view.getByTestId("skp-root-apply").click();
    await expect(view.getByTestId("skp-title")).toHaveText("renamed-skill");
    await page.getByTestId("skp-tab-diagnostics").click();
    await expect(view.locator('[data-testid="skp-diagnostic"][data-code="name_root_mismatch"]')).toBeVisible();
    // an operation the server refuses is shown with its code and leaves the operations as they were
    const count = Number(await view.getByTestId("skp-dirty").getAttribute("data-count"));
    await view.getByTestId("skp-new-file").click();
    await view.getByTestId("skp-new-file-path").fill("../outside.txt");
    await view.getByTestId("skp-new-file-create").click();
    await expect(view.getByTestId("skp-msg")).toContainText("unsafe_path");
    await dirty(page, count);

    await view.getByTestId("skp-save").click();
    await dirty(page, 0);
    const saved = (await call(page, "GET", `${API}/drafts/${id}`)).body;
    expect(saved.tree.root).toBe("renamed-skill");
    expect(saved.tree.entries.map((e: { path: string }) => e.path)).toEqual([".env", "SKILL.md", "assets/logo.bin", "notes.txt", "references/guide.md", "scripts/run.sh"]);
    expect(saved.tree.entries.find((e: { path: string }) => e.path === "notes.txt").executable).toBe(true);
    expect(saved.tree.entries.find((e: { path: string }) => e.path === "assets/logo.bin").bytes).toBe(5);
    expect(errs).toEqual([]);
  } finally {
    fx.cleanup();
  }
});

test("Bound Skill, source denied (MOCKED host answer): the binding is shown, no file is asked for or shown, no draft can be made", async ({ page }) => {
  /* MOCKED, and only this: `GET /api/v1/skill-packages/bound` is answered here with `page.route`. The workflow host's
     resolver never answers `sourceAccess: "denied"` on a single-user installation (it knows `readable` and
     `unavailable`), so the state the editor must handle is made up here, in the shape the resolver uses; a package
     is put into the answer on purpose, to show that none of it is displayed. Everything else about bound Skills
     runs against the real backend in bound.spec.ts. */
  const digest = `sha256:${"ab".repeat(32)}`;
  const answer = {
    binding: {
      schemaVersion: 1, host: "local", workflow: "denied-flow", revision: 3, run: null, nodePath: ["review", "analyst"], graphSchema: 4, registry: "profile-demo@2", registryDigest: `sha256:${"cd".repeat(32)}`,
      handler: "agent.skill", role: "analyst", skillRef: "skills/latency-analyst", digest, outcomes: ["ok", "retry"], next: { ok: "report", retry: "analyst" },
      contract: { inputs: { profile: { type: "Table", required: true, data: "profile", dataType: "Table" } }, outputs: { verdict: { type: "Text", required: true, data: null, dataType: null } },
        outputSets: { ok: ["verdict"], retry: [] }, tools: [], grants: [], model: null },
      sourceAccess: "denied",
    },
    package: { root: "latency-analyst", snapshot: "cd".repeat(32), identity: { digest }, entries: [{ path: "SKILL.md", bytes: 10, sha256: "11".repeat(32), executable: false }], readOnly: true },
    diagnostics: [{ severity: "warning", code: "source_denied", message: "The Skill source is not readable for this user." }],
  };
  const asked: string[] = [];
  await page.route((url) => url.pathname.startsWith("/api/v1/skill-packages/bound"), async (route) => {
    const url = new URL(route.request().url());
    asked.push(url.pathname + url.search);
    return route.fulfill({ json: answer });
  });
  const errs = await start(page);
  await page.evaluate((id) => { window.dispatchEvent(new CustomEvent("waw:open-skill-package", { detail: { id } })); },
    `skp:bound:${Buffer.from(JSON.stringify({ host: "local", workflow: "denied-flow", revision: 3, nodePath: ["review", "analyst"], returnTo: "wf:denied-flow" })).toString("base64url")}`);
  const view = page.locator('[data-testid="skp-view"][data-mode="bound"]');
  await expect(view.getByTestId("skp-title")).toHaveText("skills/latency-analyst");

  // the binding the user is permitted to see is all there, read-only
  const block = view.getByTestId("skp-binding");
  for (const [key, text] of [["host", "local"], ["workflow", "denied-flow"], ["revision", "3"], ["node", "review / analyst"], ["schema", "4"], ["registry", "profile-demo@2"],
    ["handler", "agent.skill"], ["role", "analyst"], ["skill", "skills/latency-analyst"], ["digest", digest], ["outcomes", "ok → report"], ["outcomes", "retry → analyst"],
    ["contract", "verdict"], ["contract", "not connected"]]) await expect(block.getByTestId(`skp-binding-${key}`)).toContainText(text);
  await expect(block.locator("input, textarea, select, button")).toHaveCount(0);
  await expect(view.getByTestId("skp-source-access")).toHaveAttribute("data-state", "denied");
  await expect(view.getByTestId("skp-source-access")).toHaveText("denied");

  // no content, no draft
  await expect(view.getByTestId("skp-no-source")).toContainText("not readable");
  await expect(view.locator('[data-testid="skp-bound-diagnostics"] [data-testid="skp-diagnostic"]')).toHaveAttribute("data-code", "source_denied");
  await expect(view.getByTestId("skp-bound-package")).toHaveCount(0);
  await expect(view.getByTestId("skp-file")).toHaveCount(0);
  await expect(view.getByTestId("skp-source")).toHaveCount(0);
  await expect(view.getByTestId("skp-create-draft")).toHaveCount(0);
  await expect(view.getByTestId("skp-return")).toBeVisible();
  expect(asked).toEqual(["/api/v1/skill-packages/bound?host=local&workflow=denied-flow&revision=3&path=review%2Fanalyst"]); // no file was asked for
  expect((await call(page, "GET", `${API}/drafts`)).body.drafts).toEqual([]);
  expect(errs).toEqual([]);
});

test("E22: the host's order of test and publication is shown; the absent host test is refused and writes nothing", async ({ page }) => {
  const errs = await start(page);
  await newDraft(page, "host-test-skill");
  const view = page.getByTestId("skp-view");
  const id = await draftId(page);
  await view.getByTestId("skp-check").click();
  await expect(view.getByTestId("skp-check-state")).toHaveAttribute("data-state", "passed");
  const box = view.getByTestId("skp-host-test");
  await expect(box).toHaveAttribute("data-available", "false");
  const steps = box.getByTestId("skp-host-step");
  await expect(steps).toHaveCount(5);
  expect(await steps.evaluateAll((els) => els.map((e) => [e.getAttribute("data-step"), e.getAttribute("data-offered")]))).toEqual([
    ["check", "true"], ["host test", "false"], ["publish", "true"], ["approve", "true"], ["adopt", "true"]]);
  await expect(box.getByTestId("skp-host-test-gap")).toContainText("no candidate-release host tests");
  await expect(box).toContainText("does not run it");
  const before = (await call(page, "GET", `${API}/drafts/${id}`)).body;
  await box.getByTestId("skp-host-test-run").click();
  await expect(box.getByTestId("skp-host-test-refused")).toContainText("approved candidate release");
  const after = (await call(page, "GET", `${API}/drafts/${id}`)).body;
  expect([after.snapshot, after.savedAt, after.token, after.snapshots.length, after.check]).toEqual(
    [before.snapshot, before.savedAt, before.token, before.snapshots.length, before.check]);
  expect(errs).toEqual([]);
});

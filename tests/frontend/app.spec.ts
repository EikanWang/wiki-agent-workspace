import { expect, test, Page } from "@playwright/test";
import { openStudio } from "./agentstudio_helpers";
import * as fs from "fs";
import * as path from "path";

const TOKEN = "test-access-token-0123456789abcdef";
// the server keeps the layout for the account (uiState.ts) and every test signs in as the same accounts: start from the default
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

/** Port of the e2e server: the files it leaves for the tests are named after it (several runs can share /tmp). */
const E2E_PORT = new URL(process.env.WAW_E2E_URL || "http://127.0.0.1:8799").port || "80";
function workspaceDir(): string {
  return fs.readFileSync(`/tmp/waw-e2e-workspace-${E2E_PORT}`, "utf-8").trim();
}

async function login(page: Page) {
  await page.goto("/");
  await page.getByTestId("login-token").fill(TOKEN);
  await page.getByTestId("login-submit").click();
  // on a busy host the first sign-in can stay on the login page (the click lands before the form is ready): once more
  try {
    await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 8000 });
  } catch {
    if (await page.getByTestId("login-submit").isVisible()) {
      await page.getByTestId("login-token").fill(TOKEN);
      await page.getByTestId("login-submit").click();
    }
    await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  }
}

// LibreOffice is optional (docs/DEPLOYMENT.md); like tests/backend/test_office.py, its layout checks are skipped without it
function hasSoffice(): boolean {
  const cp = require("child_process") as typeof import("child_process");
  return ["soffice", "libreoffice"].some((b) => cp.spawnSync("sh", ["-c", `command -v ${b}`]).status === 0);
}

async function openGuide(page: Page) {
  const dir = page.locator(".tree-row.dir", { hasText: "docs" });
  if ((await page.getByTestId("tree-file-docs/guide.md").count()) === 0) await dir.locator(".chev").click();
  await page.getByTestId("tree-file-docs/guide.md").click();
  await expect(page.getByTestId("markdown-body").locator("h1")).toContainText("Guide");
}

/** Select text inside the rendered markdown by searching a text node for `needle`. */
async function selectText(page: Page, needle: string, endNeedle?: string) {
  await page.evaluate(
    ([needle, endNeedle]) => {
      const root = document.querySelector('[data-testid="markdown-body"]')!;
      const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
      let startNode: Text | null = null;
      let startOff = 0;
      let endNode: Text | null = null;
      let endOff = 0;
      let n = walker.nextNode() as Text | null;
      while (n) {
        const i = n.data.indexOf(needle);
        if (!startNode && i >= 0) {
          startNode = n;
          startOff = i;
          if (!endNeedle) {
            endNode = n;
            endOff = i + needle.length;
            break;
          }
        }
        if (startNode && endNeedle) {
          const j = n.data.indexOf(endNeedle);
          if (j >= 0 && (n !== startNode || j > startOff)) {
            endNode = n;
            endOff = j + endNeedle.length;
            break;
          }
        }
        n = walker.nextNode() as Text | null;
      }
      if (!startNode || !endNode) throw new Error("text not found: " + needle);
      const range = document.createRange();
      range.setStart(startNode, startOff);
      range.setEnd(endNode, endOff);
      const sel = window.getSelection()!;
      sel.removeAllRanges();
      sel.addRange(range);
      const rect = range.getBoundingClientRect();
      root.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, clientX: rect.left, clientY: rect.top }));
      document.dispatchEvent(new PointerEvent("pointerup", { bubbles: true, clientX: rect.right, clientY: rect.bottom }));
    },
    [needle, endNeedle ?? ""],
  );
}

/** Commit the e2e workspace; the server's own `git status` can briefly hold index.lock, so retry. */
function gitCommitAll(ws: string, msg: string) {
  const cp = require("child_process") as typeof import("child_process");
  const run = (cmd: string) => cp.execSync(cmd, { cwd: ws, stdio: ["ignore", "pipe", "pipe"] }).toString();
  for (let i = 0; i < 30; i++) {
    try {
      run("git add -A");
      if (run("git status --porcelain").trim() !== "") run(`git commit -q -m "${msg}"`);
      if (run("git status --porcelain").trim() === "") return;
    } catch {
      try { fs.unlinkSync(path.join(ws, ".git", "index.lock")); } catch { /* not ours or gone */ }
    }
    cp.execSync("sleep 0.2");
  }
  throw new Error("gitCommitAll: working tree still dirty after retries");
}

async function ensureThreadList(page: Page) {
  // the panel restores the last open discussion; go back to the list when needed
  const back = page.locator('.panel-head .icon-btn[title="Back to the discussion list"]');
  // (restored asynchronously: wait until the panel shows the list or a discussion)
  await expect(page.getByTestId("thread-item").first().or(back)).toBeVisible({ timeout: 5000 }).catch(() => undefined);
  await page.waitForTimeout(300);
  if ((await back.count()) > 0) await back.click();
}


/** Drag the side list's resize bar by dx: the list gets wider (any page: wiki, terminals, Repo Insights …). */
async function dragSideList(page: Page, dx: number) {
  const list = page.locator(".sidebar");
  const w0 = (await list.boundingBox())!.width;
  const b = (await page.locator(".sidebar .resizer.right").boundingBox())!;
  await page.mouse.move(b.x + b.width / 2, b.y + b.height - 40);
  await page.mouse.down();
  await page.mouse.move(b.x + b.width / 2 + dx, b.y + b.height - 40, { steps: 6 });
  await page.mouse.up();
  await expect.poll(async () => (await list.boundingBox())!.width).toBeGreaterThan(w0 + dx - 15);
  await page.mouse.move(b.x + b.width / 2 + dx, b.y + b.height - 40);
  await page.mouse.down();
  await page.mouse.move(b.x + b.width / 2, b.y + b.height - 40, { steps: 6 }); // back
  await page.mouse.up();
}

// in order: later tests use what earlier ones made. scripts/test.sh --e2e splits the file only at the
// "e2e shard split" comments below (each part on a fresh server, from a test that needs nothing before it)
test.describe.configure({ mode: "serial" });

/** The worktree of the "feature/e2e" workspace (other workspaces' worktrees have the same files). */
function e2eWorktree(root: string): string {
  const cp = require("child_process") as typeof import("child_process");
  return fs.readdirSync(root).map((d) => path.join(root, d)).find((d) => {
    try {
      return cp.execFileSync("git", ["-C", d, "rev-parse", "--abbrev-ref", "HEAD"], { encoding: "utf-8" }).trim() === "feature/e2e";
    } catch {
      return false;
    }
  })!;
}

/** PR Development with the "feature/e2e" workspace open. "PR Development: new branch workspace …" makes it and leaves
 * lib.py edited and test_lib.py committed; a test run without that one before it (scripts/test.sh --e2e runs parts of
 * this file on servers of their own) makes the same workspace here. */
async function openE2eDevWorkspace(page: Page) {
  const src = fs.readFileSync(`/tmp/waw-e2e-devsrc-${E2E_PORT}`, "utf-8").trim();
  const root = path.join(src, "..", "worktrees");
  await page.getByTestId("activity-development").click();
  if (!fs.existsSync(root) || !e2eWorktree(root)) {
    await page.getByTestId("dev-new").click();
    await page.getByTestId("dev-branch").fill("feature/e2e");
    await page.getByTestId("dev-source").fill(src);
    await expect(page.getByTestId("dev-wiki")).not.toHaveValue("");
    await page.getByTestId("dev-create").click();
    await expect(page.getByTestId("dev-item").first()).toHaveAttribute("data-status", "ready", { timeout: 20000 });
    const wt = e2eWorktree(root);
    fs.appendFileSync(path.join(wt, "lib.py"), "\nEDITED = True\nFROM_DISK = 1\n");
    fs.writeFileSync(path.join(wt, "test_lib.py"), "from lib import add\ndef test_add():\n    assert add(1, 2) == 3\n");
    const cp = require("child_process") as typeof import("child_process");
    for (const args of [["add", "lib.py", "test_lib.py"], ["commit", "-q", "-m", "Add a test for add()"]]) {
      for (let i = 0; ; i++) { // the app's own `git status` may hold the index lock for a moment
        try { cp.execFileSync("git", ["-C", wt, "-c", "user.name=e2e", "-c", "user.email=e2e@x", ...args]); break; } catch (e) { if (i >= 9 || !String(e).includes("index.lock")) throw e; cp.execFileSync("sleep", ["0.3"]); }
      }
    }
  }
  await page.getByTestId("dev-item").first().click();
}

test("A3: unauthenticated UI shows login; one login then repeated actions without prompts", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("login-token")).toBeVisible();
  await page.getByTestId("login-token").fill("wrong");
  await page.getByTestId("login-submit").click();
  await expect(page.getByRole("alert")).toContainText("incorrect");
  await login(page);
  await openGuide(page);
  // reload keeps the session (cookie) — no second login
  await page.reload();
  await expect(page.getByTestId("markdown-body").locator("h1")).toContainText("Guide");
});

test("B4: select words and a cross-line range; popover shows the exact quote; discussion persists after reload", async ({ page }) => {
  await login(page);
  await openGuide(page);
  await selectText(page, "captures");
  const pop = page.getByTestId("selection-popover");
  await expect(pop).toBeVisible({ timeout: 5000 });
  await expect(page.getByTestId("selection-quote")).toHaveText("captures");
  await page.getByTestId("selection-question").fill("Why is this captured?");
  await page.getByTestId("selection-send").click();
  await expect(page.getByTestId("discussion-panel").getByTestId("thread-quote")).toHaveText("captures");
  await expect(page.locator('[data-testid="message-agent"][data-status="completed"]')).toContainText("echo: Why is this captured?", { timeout: 20000 });
  await expect(page.getByTestId("anchor-state").first()).toHaveText("attached");
  await expect(page.locator("mark.waw-hl.thread")).toHaveCount(1);

  // cross-line selection: from end of one sentence into the next paragraph line
  await selectText(page, "backward graphs.", "Lowering");
  await expect(page.getByTestId("selection-quote")).toHaveText("backward graphs.\nLowering");
  await page.getByTestId("selection-question").fill("Second question");
  await page.getByTestId("selection-send").click();
  await expect(page.locator('[data-testid="message-agent"][data-status="completed"]')).toContainText("echo: Second question", { timeout: 20000 });

  // reload: discussions and highlights are restored from the server
  await page.reload();
  await expect(page.getByTestId("markdown-body").locator("h1")).toContainText("Guide");
  await expect(page.locator("mark.waw-hl.thread")).toHaveCount(3, { timeout: 10000 }); // 2nd thread spans two text nodes
  await page.locator(".waw-thread-pin").first().click();
  await expect(page.getByTestId("thread-quote")).toHaveText("captures");
  await expect(page.locator('[data-testid="message-agent"]')).toContainText("echo: Why is this captured?");
});

test("B5: both discussions use the document default session; header shows provider + short id", async ({ page }) => {
  await login(page);
  await openGuide(page);
  await expect(page.getByTestId("session-area")).toContainText("opencode");
  await expect(page.getByTestId("session-area")).toContainText("#");
  // reply in the second thread uses the same session, visible on each message
  await ensureThreadList(page);
  // A3's second discussion: other specs on the same server leave their discussions of this guide too
  await page.getByTestId("thread-item").filter({ hasText: "Second question" }).first().click();
  await page.getByTestId("reply-input").fill("follow-up");
  await page.getByTestId("reply-send").click();
  await expect(page.locator('[data-testid="message-agent"][data-status="completed"]').last()).toContainText("echo: follow-up", { timeout: 20000 });
  const ids = await page.locator('[data-testid="message-agent"] .msg-head .muted:not(.msg-time):not([data-testid=msg-model])').allTextContents();
  expect(new Set(ids).size).toBe(1);
});

test("B6: provider failure keeps the question and offers explicit retry; cancel works", async ({ page }) => {
  await login(page);
  await openGuide(page);
  await selectText(page, "TorchInductor");
  await page.getByTestId("selection-question").fill("[[fail:boom]] what");
  await page.getByTestId("selection-send").click();
  const failed = page.locator('[data-testid="message-agent"][data-status="failed"]');
  await expect(failed).toBeVisible({ timeout: 20000 });
  await expect(failed).toContainText("boom");
  await expect(page.locator('[data-testid="message-user"]').last()).toContainText("[[fail:boom]] what");
  await page.getByTestId("retry-job").click();
  await expect(page.locator('[data-testid="message-agent"]')).toHaveCount(2, { timeout: 20000 });
  // cancel a slow job
  // wait for the retry to finish so exactly one job is active, then cancel the slow one via *its* message
  await expect(page.locator('[data-testid="message-agent"]').nth(1)).toHaveAttribute("data-status", /failed|completed/, { timeout: 20000 });
  await page.getByTestId("reply-input").fill("[[sleep:30]] slow");
  await page.getByTestId("reply-send").click();
  const slow = page.locator('[data-testid="message-agent"]').last();
  await expect(slow).toHaveAttribute("data-status", /running|queued/, { timeout: 15000 });
  await slow.getByTestId("cancel-job").click();
  await expect(slow).toHaveAttribute("data-status", "cancelled", { timeout: 20000 });
});

test("B8/D12: document change banner, user-authorized edit shows the diff and reanchors", async ({ page }) => {
  await login(page);
  await openGuide(page);
  // external change -> banner, position kept, refresh shows new content
  const file = path.join(workspaceDir(), "docs", "guide.md");
  fs.writeFileSync(file, fs.readFileSync(file, "utf-8").replace("# Guide", "# Guide v2"));
  await expect(page.getByTestId("doc-changed-banner")).toBeVisible({ timeout: 10000 });
  await page.getByTestId("doc-refresh").click();
  await expect(page.getByTestId("markdown-body").locator("h1")).toHaveText("Guide v2");
  // explicit edit through the agent: no extra approval prompt; diff shows the real change
  await selectText(page, "item one");
  await page.getByTestId("selection-question").fill("Change it [[edit:docs/guide.md:::item one:::item ONE]]");
  await page.getByTestId("selection-send").click();
  await expect(page.locator('[data-testid="message-agent"][data-status="completed"]').last()).toContainText("edited docs/guide.md", { timeout: 20000 });
  await expect(page.getByTestId("doc-changed-banner")).toBeVisible({ timeout: 10000 });
  await page.getByTestId("thread-diff").click(); // diff of the version this discussion was created on
  await expect(page.getByTestId("diff-view")).toContainText("+- item ONE");
  await expect(page.getByTestId("anchor-state").first()).toHaveText("orphaned");
  await page.getByTestId("doc-refresh").click();
  await expect(page.getByTestId("markdown-body")).toContainText("item ONE", { timeout: 15000 });
});

test("D12: preview mode shows no change before Apply, then applies", async ({ page }) => {
  await login(page);
  await openGuide(page);
  const file = path.join(workspaceDir(), "docs", "guide.md");
  const before = fs.readFileSync(file, "utf-8");
  await page.getByRole("button", { name: "Preview change" }).click();
  await page.getByTestId("preview-instruction").fill("[[edit:docs/guide.md:::item two:::item TWO]]");
  await page.getByTestId("preview-start").click();
  await expect(page.getByTestId("preview-dialog").getByTestId("diff-view")).toContainText("+- item TWO", { timeout: 30000 });
  expect(fs.readFileSync(file, "utf-8")).toBe(before); // worktree untouched
  await page.getByTestId("preview-apply").click();
  await expect(page.getByTestId("markdown-body")).toContainText("item TWO", { timeout: 10000 });
  expect(fs.readFileSync(file, "utf-8")).toContain("item TWO");
});

test("C9/C10: real tmux terminal in the browser: marker survives disconnect, second terminal independent", async ({ page }) => {
  await login(page);
  await page.getByTestId("view-terminal").click();
  await page.getByTestId("terminal-new").click();
  const view = page.locator(".term-view.active");
  await expect(view).toHaveAttribute("data-state", "connected", { timeout: 15000 });
  await page.locator(".term-view.active .xterm-helper-textarea").focus();
  await page.keyboard.type("export PS1='$ '; MARK=zeta7; echo marker-$MARK-ok\n");
  await expect(view.locator(".xterm-rows")).toContainText("marker-zeta7-ok", { timeout: 15000 });
  // Home / End move to the start / end of the input line
  await page.keyboard.type("echo homeend");
  await page.keyboard.press("Home");
  await page.keyboard.type("true;");
  await page.keyboard.press("End");
  await page.keyboard.type("-ok\n");
  await expect(view.locator(".xterm-rows")).toContainText("$ true;echo homeend-ok", { timeout: 15000 });
  // second terminal is independent
  const firstViewId = await view.getAttribute("data-testid");
  await page.getByTestId("terminal-new").click();
  await expect(page.getByTestId("terminal-tab")).toHaveCount(2);
  await expect.poll(async () => page.locator(".term-view.active").getAttribute("data-testid")).not.toBe(firstViewId);
  await expect(page.locator(".term-view.active")).toHaveAttribute("data-state", "connected", { timeout: 15000 });
  await page.locator(".term-view.active .xterm-helper-textarea").focus();
  await page.keyboard.type("echo in-${MARK:-unset}\n");
  await expect(page.locator(".term-view.active .xterm-rows")).toContainText("in-unset", { timeout: 15000 });
  // reload = browser disconnect; reconnect to the first terminal shows the same shell state
  await page.reload();
  await page.getByTestId("view-terminal").click();
  await page.getByTestId("terminal-tab").first().click();
  await expect(page.locator(".term-view.active")).toHaveAttribute("data-state", "connected", { timeout: 15000 });
  await page.locator(".term-view.active .xterm-helper-textarea").focus();
  await page.keyboard.type("echo again-$MARK\n");
  await expect(page.locator(".term-view.active .xterm-rows")).toContainText("again-zeta7", { timeout: 15000 });
  // tmux history action is distinct from the xterm buffer
  await page.getByRole("button", { name: "tmux history" }).click();
  await expect(page.locator(".history-pre")).toContainText("marker-zeta7-ok");
  await page.keyboard.press("Escape");
  await page.locator(".modal-head .icon-btn").click();
  // explicit close asks for confirmation
  page.once("dialog", (d) => d.accept());
  await page.getByTestId("terminal-close").click();
  await expect(page.getByTestId("terminal-tab")).toHaveCount(1);
});

test("D13: script tags and unsafe URLs are neutralized in rendered Markdown", async ({ page }) => {
  await login(page);
  const file = path.join(workspaceDir(), "docs", "evil.md");
  fs.writeFileSync(file, '# Evil\n\n<script>window.pwned=1</script>\n\n<img src=x onerror="window.pwned=2">\n\n[js](javascript:alert(1)) and [ok](https://example.com)\n\n<a href="javascript:alert(2)">x</a>\n');
  await page.reload();
  await page.getByTestId("tree-refresh").click();
  const dir = page.locator(".tree-row.dir", { hasText: "docs" });
  if ((await page.getByTestId("tree-file-docs/evil.md").count()) === 0) await dir.locator(".chev").click();
  await page.getByTestId("tree-file-docs/evil.md").click();
  await expect(page.getByTestId("markdown-body").locator("h1")).toHaveText("Evil");
  expect(await page.evaluate(() => (window as any).pwned)).toBeUndefined();
  expect(await page.locator('[data-testid="markdown-body"] script').count()).toBe(0);
  expect(await page.locator('[data-testid="markdown-body"] a[href^="javascript"]').count()).toBe(0);
  await expect(page.locator('[data-testid="markdown-body"] a[data-external]')).toHaveAttribute("rel", /noopener/);
});

test("links to sections jump within the document and across documents", async ({ page }) => {
  await login(page);
  const ws = workspaceDir();
  const long = ["# Long\n", "Jump to [the target](#44-target-section--details) or [other doc](guide.md#lowering).\n"];
  for (let i = 0; i < 60; i++) long.push(`## Filler ${i}\n\nparagraph ${i}\n`);
  long.push("## 4.4 Target Section — Details\n\nYou arrived.\n");
  fs.writeFileSync(path.join(ws, "docs", "long.md"), long.join("\n"));
  await page.getByTestId("tree-refresh").click();
  const dir = page.locator(".tree-row.dir", { hasText: "docs" });
  if ((await page.getByTestId("tree-file-docs/long.md").count()) === 0) await dir.locator(".chev").click();
  await page.getByTestId("tree-file-docs/long.md").click();
  await expect(page.getByTestId("markdown-body").locator("h1")).toHaveText("Long");
  const target = page.locator('[id="44-target-section--details"]');
  expect(await target.evaluate((el) => el.getBoundingClientRect().top > window.innerHeight)).toBe(true);
  await page.getByRole("link", { name: "the target" }).click();
  await expect.poll(async () => target.evaluate((el) => { const r = el.getBoundingClientRect(); return r.top >= 0 && r.bottom <= window.innerHeight; }), { timeout: 5000 }).toBe(true);
  expect(page.url()).not.toContain("#"); // SPA state, no hash navigation
  // cross-document link with fragment opens the other document and scrolls to its heading
  await page.getByRole("link", { name: "other doc" }).click({ force: true }).catch(() => undefined);
  await page.locator('a[data-internal="docs/guide.md"]').first().evaluate((a) => (a as HTMLElement).click());
  await expect(page.getByTestId("markdown-body").locator("h1")).toContainText("Guide");
  await expect(page.locator("#lowering")).toBeVisible();
});

test("layout: font settings, foldable/resizable file tree and discussion panel, foldable outline persist", async ({ page }) => {
  await login(page);
  await openGuide(page);
  const body = page.getByTestId("markdown-body");
  // font family + size
  await page.getByTestId("font-button").click();
  await page.getByTestId("pref-font").selectOption("serif");
  await page.getByTestId("pref-size").fill("19");
  await expect.poll(() => body.evaluate((el) => getComputedStyle(el).fontSize)).toBe("19px");
  expect(await body.evaluate((el) => getComputedStyle(el).fontFamily)).toMatch(/Georgia|serif/i);
  await page.keyboard.press("Escape");
  await page.getByTestId("font-button").click(); // close
  // file tree: resize by dragging, then fold
  const sidebar = page.locator(".sidebar");
  const w0 = (await sidebar.boundingBox())!.width;
  const handle = page.locator(".sidebar .resizer");
  const hb = (await handle.boundingBox())!;
  await page.mouse.move(hb.x + 2, hb.y + 200);
  await page.mouse.down();
  await page.mouse.move(hb.x + 122, hb.y + 200, { steps: 6 });
  await page.mouse.up();
  await expect.poll(async () => (await sidebar.boundingBox())!.width).toBeGreaterThan(w0 + 100);
  // hidden, the sidebar leaves a thin strip that shows it again
  await page.getByTestId("toggle-sidebar").click();
  await expect(sidebar.locator(".activity-bar")).toBeHidden();
  await expect(page.getByTestId("sidebar-unhide")).toBeVisible();
  expect((await sidebar.boundingBox())!.width).toBeLessThan(30);
  await page.getByTestId("sidebar-unhide").click();
  await expect(sidebar.locator(".activity-bar")).toBeVisible();
  await page.getByTestId("toggle-sidebar").click();
  await expect(sidebar.locator(".activity-bar")).toBeHidden();
  // discussion panel: fold and unfold, resize
  await page.getByTestId("panel-collapse").click();
  await expect(page.getByTestId("discussion-panel")).toHaveCount(0);
  await page.getByTestId("panel-expand").click();
  // fold the middle (document) column: the discussion panel takes its width; the strip brings it back
  const wide0 = (await page.getByTestId("discussion-panel").boundingBox())!.width;
  await page.getByTestId("center-fold").click();
  await expect(page.getByTestId("layout")).toHaveClass(/center-folded/);
  await expect(page.getByTestId("markdown-body")).toBeHidden();
  await expect.poll(async () => (await page.getByTestId("discussion-panel").boundingBox())!.width).toBeGreaterThan(wide0 + 200);
  await page.getByTestId("center-unfold").click();
  await expect(page.getByTestId("layout")).not.toHaveClass(/center-folded/);
  await expect(page.getByTestId("markdown-body")).toBeVisible();
  // the bar has two buttons: one folds the document (left), one the discussions (right)
  await page.locator(".discussion .resizer").hover();
  await page.getByTestId("panel-fold-other").click();
  await expect(page.getByTestId("layout")).toHaveClass(/center-folded/);
  await page.getByTestId("center-unfold").click();
  await expect(page.getByTestId("layout")).not.toHaveClass(/center-folded/);
  await page.locator(".discussion .resizer").hover();
  await page.getByTestId("panel-fold").click();
  await expect(page.getByTestId("discussion-panel")).toHaveCount(0);
  await page.getByTestId("panel-expand").click();
  const panel = page.getByTestId("discussion-panel");
  const p0 = (await panel.boundingBox())!.width;
  const ph = (await page.locator(".discussion .resizer").boundingBox())!;
  await page.mouse.move(ph.x + 4, ph.y + 200);
  await page.mouse.down();
  await page.mouse.move(ph.x - 146, ph.y + 200, { steps: 6 });
  await page.mouse.up();
  await expect.poll(async () => (await panel.boundingBox())!.width).toBeGreaterThan(p0 + 120);
  // outline fold
  await expect(page.getByTestId("toc").locator(".toc-item")).toHaveCount(3);
  await page.getByTestId("toc-toggle").click();
  await expect(page.getByTestId("toc").locator(".toc-item")).toHaveCount(0);
  // everything persists across reload
  await page.reload();
  await expect(page.getByTestId("markdown-body").locator("h1")).toContainText("Guide");
  expect(await page.getByTestId("markdown-body").evaluate((el) => getComputedStyle(el).fontSize)).toBe("19px");
  await expect(page.locator(".sidebar .activity-bar")).toBeHidden();
  await expect(page.getByTestId("toc").locator(".toc-item")).toHaveCount(0);
  expect((await page.getByTestId("discussion-panel").boundingBox())!.width).toBeGreaterThan(p0 + 120);
  await page.getByTestId("toggle-sidebar").click();
  await expect(page.locator(".sidebar .activity-bar")).toBeVisible();
  await page.screenshot({ path: "/tmp/opencode/shot5.png" });
});

test("folding the file tree and discussion panel enlarges the document area", async ({ page }) => {
  await login(page);
  await openGuide(page);
  // make sure both side panels are open first (previous test folded them)
  if ((await page.getByTestId("toggle-sidebar").getAttribute("data-state")) !== "open") await page.getByTestId("toggle-sidebar").click();
  if ((await page.getByTestId("panel-expand").count()) > 0) await page.getByTestId("panel-expand").click();
  const body = page.getByTestId("markdown-body");
  const w0 = (await body.boundingBox())!.width;
  await page.getByTestId("toggle-sidebar").click();
  await expect.poll(async () => (await body.boundingBox())!.width).toBeGreaterThan(w0 + 100);
  const w1 = (await body.boundingBox())!.width;
  await page.getByTestId("panel-collapse").click();
  await expect.poll(async () => (await body.boundingBox())!.width).toBeGreaterThan(w1 + 150);
  // nearly the whole viewport is now used by the document (minus outline, paddings, the strips of the folded sidebar and panel)
  const vw = page.viewportSize()!.width;
  expect((await body.boundingBox())!.width).toBeGreaterThan(vw * 0.75 - 22);
  await page.screenshot({ path: "/tmp/opencode/shot6.png" });
});

/** The layout's keys in this browser's storage removed: what the page shows afterwards came from the server. */
async function forgetLocalLayout(page: Page) {
  // saved on the server: nothing waiting to be sent, and the server has this browser's prefs / pane sizes as they are
  await expect.poll(() => page.evaluate(async () => {
    if (localStorage.getItem("waw.uiState.unsent")) return false;
    const server = (await (await fetch("/api/v1/ui-state")).json()).state as Record<string, unknown>;
    const same = (a: unknown, b: string | null) => (typeof a === "string" ? a : JSON.stringify(a)) === b;
    return Object.keys(localStorage).filter((k) => k === "waw.prefs" || k.startsWith("waw.pane.")).every((k) => same(server[k], localStorage.getItem(k)));
  })).toBe(true);
  await page.evaluate(() => {
    for (const k of Object.keys(localStorage)) if (k === "waw.prefs" || k.startsWith("waw.pane.") || k.startsWith("waw.keep.")) localStorage.removeItem(k);
  });
}

test("layout: folded panels stay folded for the account (reload, browser storage cleared, another browser); unfolded too", async ({ page, browser }) => {
  await login(page);
  await openGuide(page);
  // fold the side list, the discussions and the outline
  await page.getByTestId("sidebar-list-fold").click();
  await expect(page.getByTestId("sidebar-list-unfold")).toBeVisible();
  await page.getByTestId("panel-collapse").click();
  await expect(page.getByTestId("discussion-panel")).toHaveCount(0);
  await page.getByTestId("toc-toggle").click();
  await expect(page.getByTestId("toc").locator(".toc-item")).toHaveCount(0);
  await forgetLocalLayout(page);
  const state = await page.evaluate(async () => (await (await fetch("/api/v1/ui-state")).json()).state as Record<string, string>);
  expect(JSON.parse(state["waw.prefs"])).toMatchObject({ listOpen: false, panelOpen: false, tocOpen: false });
  await page.reload();
  await expect(page.getByTestId("markdown-body").locator("h1")).toContainText("Guide");
  await expect(page.getByTestId("sidebar-list-unfold")).toBeVisible();
  await expect(page.getByTestId("discussion-panel")).toHaveCount(0);
  await expect(page.getByTestId("panel-expand")).toBeVisible();
  await expect(page.getByTestId("toc").locator(".toc-item")).toHaveCount(0);
  // another browser (its own storage) signed in to the same account: the same layout
  const other = await browser.newContext();
  try {
    const p2 = await other.newPage();
    await login(p2);
    await expect(p2.getByTestId("sidebar-list-unfold")).toBeVisible();
  } finally {
    await other.close();
  }
  // unfolded again: remembered as well
  await page.getByTestId("sidebar-list-unfold").click();
  await page.getByTestId("panel-expand").click();
  await expect(page.getByTestId("discussion-panel")).toBeVisible();
  await page.getByTestId("toc-toggle").click();
  await expect(page.getByTestId("toc").locator(".toc-item")).toHaveCount(3);
  await forgetLocalLayout(page);
  await page.reload();
  await expect(page.getByTestId("markdown-body").locator("h1")).toContainText("Guide");
  await expect(page.getByTestId("sidebar-list-unfold")).toHaveCount(0);
  await expect(page.getByTestId("discussion-panel")).toBeVisible();
  await expect(page.getByTestId("toc").locator(".toc-item")).toHaveCount(3);
});

// e2e shard split: the tests from here on pass without the ones above (scripts/test.sh --e2e may run them on a server of their own)
test("layout: a list folded in one tab stays folded after a reload when another open tab changed something else", async ({ page, context }) => {
  await login(page);
  const other = await context.newPage();
  try {
    await other.goto("/");
    await openGuide(other);
    await page.getByTestId("activity-machines").click();
    await expect(page.getByTestId("machines-panel")).toBeVisible();
    await page.getByTestId("sidebar-list-fold").click();
    await expect(page.locator("aside.sidebar")).toHaveAttribute("data-list", "folded");
    // the other tab still shows its list; folding and showing its outline saves only that, not its old copy of the rest
    await expect(other.locator("aside.sidebar")).toHaveAttribute("data-list", "open");
    await other.getByTestId("toc-toggle").click();
    await expect(other.getByTestId("toc").locator(".toc-item")).toHaveCount(0);
    await other.getByTestId("toc-toggle").click();
    await expect(other.getByTestId("toc").locator(".toc-item")).toHaveCount(3);
  } finally {
    await other.close();
  }
  await page.reload();
  await expect(page.locator(".machines-center")).toBeVisible({ timeout: 15000 });
  await expect(page.locator("aside.sidebar")).toHaveAttribute("data-list", "folded");
  await page.getByTestId("sidebar-list-unfold").click();
  await page.getByTestId("activity-files").click();
});


test("a terminal whose shell exited is shown as exited and can be dismissed without a confirmation", async ({ page }) => {
  await login(page);
  await page.getByTestId("view-terminal").click();
  // start from a clean slate: close terminals left over from earlier tests
  for (let n = await page.getByTestId("terminal-tab").count(); n > 0; n = await page.getByTestId("terminal-tab").count()) {
    await page.getByTestId("terminal-tab").first().click();
    page.once("dialog", (d) => d.accept());
    await page.getByTestId("terminal-close").click();
    await expect(page.getByTestId("terminal-tab")).toHaveCount(n - 1, { timeout: 15000 }); // closed before counting again
  }
  await page.getByTestId("terminal-new").click();
  await expect(page.getByTestId("terminal-tab")).toHaveCount(1);
  const view = page.locator(".term-view.active");
  await expect(view).toHaveAttribute("data-state", "connected", { timeout: 15000 });
  await page.locator(".term-view.active .xterm-helper-textarea").focus();
  await page.keyboard.type("exit\n");
  await expect(view).toHaveAttribute("data-state", "exited", { timeout: 15000 });
  await expect(page.getByTestId("terminal-tab").first()).toContainText("(exited)");
  page.on("dialog", (d) => { throw new Error("no confirmation expected for an exited terminal: " + d.message()); });
  await page.getByTestId("terminal-dismiss").first().click();
  await expect(page.getByTestId("terminal-tab")).toHaveCount(0);
  // the "Clear exited" bulk action
  await page.getByTestId("terminal-new").click();
  await expect(page.locator(".term-view.active")).toHaveAttribute("data-state", "connected", { timeout: 15000 });
  await page.locator(".term-view.active .xterm-helper-textarea").focus();
  await page.keyboard.type("exit\n");
  await expect(page.locator(".term-view.active")).toHaveAttribute("data-state", "exited", { timeout: 15000 });
  await page.getByTestId("terminal-clear-exited").click();
  await expect(page.getByTestId("terminal-tab")).toHaveCount(0);
});

/** Type a command in the active terminal until its output shows (a shell still starting up can drop early input). */
async function runInTerminal(page: Page, cmd: string, output: string) {
  const rows = page.locator(".term-view.active .xterm-rows");
  for (let i = 0; i < 4; i++) {
    await page.locator(".term-view.active .xterm-helper-textarea").focus();
    await page.keyboard.type(cmd + "\n");
    try {
      await expect(rows).toContainText(output, { timeout: 5000 });
      return;
    } catch {
      /* again */
    }
  }
  await expect(rows).toContainText(output);
}

test("Terminal activity: its own list of terminals (home or a chosen folder), the wiki's terminal page, no wiki tabs", async ({ page }) => {
  await login(page);
  await page.getByTestId("activity-terminal").click();
  await expect(page.getByTestId("terminals-panel")).toBeVisible();
  await expect(page.locator(".terminal-center")).toBeVisible();
  await dragSideList(page, 80); // the terminal list ┃ the terminal: a resize bar between them
  await expect(page.getByTestId("view-document")).toBeVisible(); // the header's Document / Terminal / Chats / Diff are on every page
  await expect(page.getByTestId("view-terminal")).not.toHaveClass(/active/); // this is the activity's page, not the wiki's terminal
  const n0 = await page.getByTestId("terminals-item").count();
  // a terminal in the home folder
  await page.getByTestId("terminals-new").click();
  await expect(page.getByTestId("terminals-item")).toHaveCount(n0 + 1);
  const view = page.locator(".term-view.active");
  await expect(view).toHaveAttribute("data-state", "connected", { timeout: 15000 });
  await expect(view.locator(".xterm-rows")).toContainText("$", { timeout: 15000 });
  await runInTerminal(page, "echo AT_$(pwd)", `AT_${process.env.HOME}`);
  // one in a folder picked on the server
  await page.getByTestId("terminals-new-in").click();
  await page.getByTestId("folder-picker-path").fill(workspaceDir());
  await page.getByTestId("folder-picker-path").press("Enter");
  await expect(page.getByTestId("folder-picker-choose")).toBeEnabled();
  await page.getByTestId("folder-picker-choose").click();
  await expect(page.getByTestId("terminals-item")).toHaveCount(n0 + 2);
  await expect(page.getByTestId("terminals-item").filter({ hasText: path.basename(workspaceDir()) })).toHaveCount(1); // (any position)
  await expect(page.locator(".term-view.active")).toHaveAttribute("data-state", "connected", { timeout: 15000 });
  await expect(page.locator(".term-view.active .xterm-rows")).toContainText("$", { timeout: 15000 });
  await runInTerminal(page, "echo IN_$(pwd)", `IN_${workspaceDir()}`);
  // the list picks the terminal shown (the same terminals as the tabs above it)
  await page.getByTestId("terminals-item").nth(n0).click();
  await expect(page.getByTestId("terminals-item").nth(n0)).toHaveClass(/selected/);
  await expect(page.locator(".term-view.active .xterm-rows")).toContainText(`AT_${process.env.HOME}`);
  // still the Terminal activity after a reload; the header's Terminal goes to the wiki's terminal
  await page.reload();
  await expect(page.getByTestId("terminals-panel")).toBeVisible({ timeout: 15000 });
  await expect(page.locator(".terminal-center")).toBeVisible();
  await page.getByTestId("view-terminal").click();
  await expect(page.getByTestId("view-terminal")).toHaveClass(/active/);
  await expect(page.getByTestId("activity-files")).toHaveAttribute("aria-pressed", "true");
  await page.getByTestId("view-document").click();
  await expect(page.getByTestId("view-document")).toHaveClass(/active/);
  await page.getByTestId("activity-terminal").click();
  // close the two terminals again
  for (let i = 0; i < 2; i++) {
    const item = page.getByTestId("terminals-item").last();
    // × shows on hover: hover again if the list was laid out anew under the mouse (it reloads when the panel opens)
    await expect(async () => { // (and again before the click: a reload between the two hides it)
      await item.hover();
      await item.getByTestId("terminals-close").click({ timeout: 1000 });
    }).toPass({ timeout: 15000 });
    await page.getByTestId("confirm-ok").click();
    await expect(page.getByTestId("terminals-item")).toHaveCount(n0 + 1 - i);
  }
  await page.getByTestId("activity-files").click();
});

test("terminal fits its box: no page scrollbar, so it does not re-fit (resize) over and over", async ({ browser }) => {
  // the fit addon measures the host's border-box size: padding on the host made the terminal 8px too big, a page
  // scrollbar came and went, and every change re-fit the terminal (it flickered and took no input)
  const page = await browser.newPage({ viewport: { width: 2560, height: 1400 } });
  const resizes: string[] = [];
  page.on("websocket", (ws) => ws.on("framesent", (f) => { if (String(f.payload).includes('"resize"')) resizes.push(String(f.payload)); }));
  await login(page);
  await page.getByTestId("activity-terminal").click();
  const n0 = await page.getByTestId("terminals-item").count();
  await page.getByTestId("terminals-new").click();
  await expect(page.getByTestId("terminals-item")).toHaveCount(n0 + 1);
  const view = page.locator(".term-view.active");
  await expect(view).toHaveAttribute("data-state", "connected", { timeout: 15000 });
  await page.waitForTimeout(800);
  resizes.length = 0;
  await page.waitForTimeout(2000);
  const r = await page.evaluate(() => {
    const host = document.querySelector(".term-view.active .xterm-host")!.getBoundingClientRect();
    const scr = document.querySelector(".term-view.active .xterm-screen")!.getBoundingClientRect();
    const de = document.documentElement;
    return { overflow: de.scrollHeight > innerHeight || de.scrollWidth > innerWidth, fits: scr.right <= host.right + 0.5 && scr.bottom <= host.bottom + 0.5 };
  });
  expect(r).toEqual({ overflow: false, fits: true });
  expect(resizes).toEqual([]);
  // leave no terminal behind for the next tests
  const item = page.getByTestId("terminals-item").last();
  await item.hover();
  await item.getByTestId("terminals-close").click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("terminals-item")).toHaveCount(n0);
  await page.getByTestId("activity-files").click();
  await page.close();
});

test("terminal on a Mac: ⌘← / ⌘→ move to the start / end of the input line like Home / End", async ({ browser }) => {
  const context = await browser.newContext();
  await context.addInitScript(() => Object.defineProperty(Navigator.prototype, "platform", { get: () => "MacIntel" }));
  const page = await context.newPage();
  await login(page);
  await page.getByTestId("view-terminal").click();
  await page.getByTestId("terminal-new").click();
  const view = page.locator(".term-view.active");
  await expect(view).toHaveAttribute("data-state", "connected", { timeout: 15000 });
  await expect(view.locator(".xterm-rows")).toContainText("$", { timeout: 15000 }); // the shell prompt
  await page.locator(".term-view.active .xterm-helper-textarea").focus();
  await page.keyboard.type("export PS1='$ '; echo ready-mac\n");
  await expect(view.locator(".xterm-rows")).toContainText("ready-mac", { timeout: 15000 });
  await page.keyboard.type("echo macend");
  await page.keyboard.press("Meta+ArrowLeft");
  await page.keyboard.type("true;");
  await page.keyboard.press("Meta+ArrowRight");
  await page.keyboard.type("-ok\n");
  await expect(view.locator(".xterm-rows")).toContainText("$ true;echo macend-ok", { timeout: 15000 });
  page.once("dialog", (d) => d.accept());
  await page.getByTestId("terminal-close").click();
  await context.close();
});

test("Recent work lists documents newest first and restores document, position and open discussion", async ({ page }) => {
  await login(page);
  // make sure the discussion panel is visible for this test
  await openGuide(page);
  if ((await page.getByTestId("panel-expand").count()) > 0) await page.getByTestId("panel-expand").click();
  // a discussion of the guide, whatever the tests before left
  await selectText(page, "device code");
  await page.getByTestId("ask-current-selection").click();
  await page.getByTestId("selection-question").fill("Recent work e2e: a discussion to restore");
  await page.getByTestId("selection-send").click();
  await expect(page.locator('[data-testid="message-agent"][data-status="completed"]').last()).toContainText("a discussion to restore", { timeout: 20000 });
  // open that discussion so it becomes the "active" one, and scroll a bit
  await ensureThreadList(page);
  await page.getByTestId("thread-item").filter({ hasText: "Recent work e2e" }).first().click();
  const quote = await page.getByTestId("thread-quote").textContent();
  await page.locator(".reader-body").evaluate((el) => { el.scrollTop = 40; });
  await page.waitForTimeout(1300); // reading position saves after 1 s idle
  // the Recent dialog lists the guide first with its discussion summary
  await page.getByTestId("recent-button").click();
  const first = page.getByTestId("recent-item").first();
  await expect(first).toContainText("docs/guide.md");
  await expect(first).toContainText("discussion");
  await page.locator('[data-testid="recent-dialog"] .modal-head .icon-btn').click();
  // open another document, then restore through Recent
  const longMd = path.join(workspaceDir(), "docs", "long.md"); // (made by "links to sections …" when it ran before)
  if (!fs.existsSync(longMd)) {
    fs.writeFileSync(longMd, "# Long\n\nanother document\n");
    await page.getByTestId("tree-refresh").click();
  }
  await expect(async () => { // the tree may still be reloading after the answer above: unfold docs until it shows
    if (!(await page.getByTestId("tree-file-docs/long.md").isVisible())) await page.locator(".tree-row.dir", { hasText: "docs" }).locator(".chev").click();
    await expect(page.getByTestId("tree-file-docs/long.md")).toBeVisible({ timeout: 2000 });
  }).toPass({ timeout: 15000 });
  await page.getByTestId("tree-file-docs/long.md").click();
  await expect(page.getByTestId("markdown-body").locator("h1")).toHaveText("Long");
  await page.getByTestId("recent-button").click();
  await page.getByTestId("recent-item").filter({ hasText: "docs/guide.md" }).locator(".recent-main").click();
  await expect(page.getByTestId("markdown-body").locator("h1")).toContainText("Guide");
  await expect(page.getByTestId("thread-quote")).toHaveText(quote!); // same discussion reopened
  // after a full reload the same discussion is restored from the server-side reading state
  await page.reload();
  await expect(page.getByTestId("markdown-body").locator("h1")).toContainText("Guide");
  await expect(page.getByTestId("thread-quote")).toHaveText(quote!);
});

test("file tree shows distinct icons per kind; binary entries are not openable, source files open as code", async ({ page }) => {
  await login(page);
  const ws = workspaceDir();
  fs.writeFileSync(path.join(ws, "docs", "diagram.png"), Buffer.from([0x89, 0x50, 0x4e, 0x47]));
  fs.writeFileSync(path.join(ws, "docs", "tool.py"), "print(1)\n");
  fs.writeFileSync(path.join(ws, "docs", "blob.bin"), Buffer.from([0, 1, 2, 3]));
  fs.writeFileSync(path.join(ws, "docs", "config-with-a-very-long-name-that-hides-the-extension.json"), "{}\n");
  try { fs.symlinkSync("guide.md", path.join(ws, "docs", "alias.md")); } catch { /* exists */ }
  await page.getByTestId("tree-refresh").click();
  const dir = page.locator(".tree-row.dir", { hasText: "docs" });
  if ((await page.getByTestId("tree-file-docs/guide.md").count()) === 0) await dir.locator(".chev").click();
  await expect(page.getByTestId("tree-file-docs/diagram.png")).toHaveAttribute("data-kind", "image");
  await expect(page.getByTestId("tree-file-docs/tool.py")).toHaveAttribute("data-kind", "code");
  await expect(page.getByTestId("tree-file-docs/config-with-a-very-long-name-that-hides-the-extension.json")).toHaveAttribute("data-kind", "data");
  await expect(page.getByTestId("tree-file-docs/guide.md")).toHaveAttribute("data-kind", "markdown");
  await expect(page.getByTestId("tree-file-docs/alias.md").locator(".fi-badge")).toHaveCount(1); // symlink badge
  // icons differ per kind (different SVG content)
  const svg = async (id: string) => page.getByTestId(id).locator("svg.fi").innerHTML();
  expect(await svg("tree-file-docs/diagram.png")).not.toBe(await svg("tree-file-docs/tool.py"));
  expect(await svg("tree-file-docs/tool.py")).not.toBe(await svg("tree-file-docs/guide.md"));
  await expect(page.getByTestId("tree-file-docs/diagram.png").locator("button.tree-main")).toBeEnabled(); // images open in the reader
  await expect(page.getByTestId("tree-file-docs/blob.bin").locator("button.tree-main")).toBeDisabled(); // binaries do not
  await page.getByTestId("tree-file-docs/tool.py").locator("button.tree-main").click();
  await expect(page.locator(".source-view .ln").first()).toHaveText(/print\(1\)/);
  await expect(page.locator(".doc-meta .chip").first()).toHaveText("TEXT");
});

test("lock a folder: badge shown, preview disabled, agent told the file is read-only; unlock restores", async ({ page }) => {
  await login(page);
  await openGuide(page);
  // header toggle shows the state clearly and is a real button
  const toggle = page.getByTestId("doc-lock-toggle");
  await expect(toggle).toHaveText(/Lock$/);
  page.once("dialog", (d) => d.accept("frozen"));
  await toggle.click();
  await expect(page.getByTestId("doc-lock-badge")).toBeVisible();
  await expect(toggle).toHaveText(/Locked/);
  await expect(page.getByRole("button", { name: "Preview change" })).toBeDisabled();
  // the tree reflects it
  await expect(page.getByTestId("tree-file-docs/guide.md").locator(".lock-badge")).toBeVisible();
  // ask the agent: the discussion still works and reports the read-only notice
  await selectText(page, "TorchDynamo");
  await page.getByTestId("selection-question").fill("explain");
  await page.getByTestId("selection-send").click();
  await expect(page.locator('[data-testid="message-agent"][data-status="completed"]').last()).toBeVisible({ timeout: 20000 });
  await toggle.click();
  await expect(page.getByTestId("doc-lock-badge")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Preview change" })).toBeEnabled();
  // the sidebar toggle is a stateful button
  const side = page.getByTestId("toggle-sidebar");
  await expect(side).toHaveAttribute("aria-pressed", "true");
  await side.click();
  await expect(side).toHaveAttribute("aria-pressed", "false");
  await expect(side).toHaveAttribute("data-state", "closed");
  await side.click();
});

test("Recent: hide, show hidden, unhide, delete history", async ({ page }) => {
  await login(page);
  await page.getByTestId("recent-button").click();
  const dialog = page.getByTestId("recent-dialog");
  const item = (p: string) => dialog.getByTestId("recent-item").filter({ has: page.locator(".recent-path", { hasText: new RegExp("^" + p.replace(".", "\\.") + "( |$)") }) });
  const guide = item("docs/guide.md");
  await expect(guide).toHaveCount(1);
  await guide.getByTestId("recent-hide").click();
  await expect(item("docs/guide.md")).toHaveCount(0);
  await dialog.getByTestId("recent-show-hidden").check();
  await expect(item("docs/guide.md")).toHaveAttribute("data-hidden", "1");
  await item("docs/guide.md").getByTestId("recent-unhide").click();
  await expect(item("docs/guide.md")).toHaveAttribute("data-hidden", "0");
  // filter
  await dialog.getByTestId("recent-filter").fill("long.md");
  await expect(dialog.getByTestId("recent-item")).toHaveCount(await dialog.getByTestId("recent-item").filter({ hasText: "long.md" }).count());
  await dialog.getByTestId("recent-filter").fill("");
  // delete history of long.md (no discussions needed)
  const long = item("docs/long.md");
  if ((await long.count()) > 0) {
    await long.getByTestId("recent-delete").click();
    await expect(page.getByTestId("recent-delete-confirm")).toContainText("docs/long.md");
    await page.getByTestId("recent-delete-confirm-yes").click();
    await expect(item("docs/long.md")).toHaveCount(0);
    expect(fs.existsSync(path.join(workspaceDir(), "docs", "long.md"))).toBe(true); // file untouched
  }
});

test("Diff review of a folder with line comments that become discussions", async ({ page }) => {
  await login(page);
  const ws = workspaceDir();
  gitCommitAll(ws, "snapshot");
  const guide = path.join(ws, "docs", "guide.md");
  fs.writeFileSync(guide, fs.readFileSync(guide, "utf-8").replace(/- item (one|ONE)\n/, "- item ONE (reviewed)\n"));
  fs.writeFileSync(path.join(ws, "docs", "draft.md"), "# Draft\n\nbrand new\n");
  await page.getByTestId("tree-refresh").click();
  await page.getByTestId("tree-diff-root").click();
  const review = page.getByTestId("diff-review");
  await expect(review).toBeVisible();
  await expect(page.locator('[data-testid="diff-file"][data-path="docs/draft.md"]')).toBeVisible({ timeout: 10000 });
  await expect(page.locator('[data-testid="diff-file"][data-path="docs/draft.md"]')).toContainText("untracked");
  await expect(page.locator('[data-testid="diff-file"][data-path="docs/guide.md"]')).toContainText("modified");
  // comment on the added line
  const added = page.locator('[data-testid="diff-file"][data-path="docs/guide.md"] tr.diff-line.add').first();
  await expect(added).toContainText("item ONE (reviewed)");
  await added.click();
  await page.getByTestId("diff-comment-input").fill("Is '(reviewed)' really needed here?");
  await page.getByTestId("diff-comment-send").click();
  // stays in the diff: the comment and the agent's answer appear inline under the line
  await expect(page.getByTestId("diff-review")).toBeVisible();
  const thread = page.getByTestId("diff-comment-marker").first();
  await expect(thread.getByTestId("diff-msg-user")).toContainText("really needed", { timeout: 10000 });
  await expect(thread.locator('[data-testid="diff-msg-agent"][data-status="completed"]')).toContainText("reviewing a diff", { timeout: 20000 });
  // reply inline; the answer streams into the same box
  await thread.getByTestId("diff-reply-input").fill("thanks, one more thing");
  await thread.getByTestId("diff-reply-input").press("Enter");
  await expect(thread.locator('[data-testid="diff-msg-agent"]')).toHaveCount(2, { timeout: 20000 });
  await expect(thread.locator('[data-testid="diff-msg-agent"]').last()).toContainText("one more thing", { timeout: 20000 });
  // "Open discussion" jumps to the full thread in the document view, with the diff origin shown
  await thread.getByTestId("diff-open-thread").click();
  await expect(page.getByTestId("view-document")).toHaveClass(/active/, { timeout: 15000 });
  if ((await page.getByTestId("mode-individual").count()) > 0) await page.getByTestId("mode-individual").click();
  await expect(page.getByTestId("thread-quote")).toContainText("item ONE (reviewed)", { timeout: 15000 });
  await expect(page.getByTestId("thread-diff-origin")).toContainText("added line");
  await page.getByTestId("tree-diff-root").click();
  await expect(page.getByTestId("diff-comment-marker").first()).toContainText("really needed", { timeout: 10000 });
  // GitHub-style Viewed checkbox: ticking collapses the file and counts it; it unticks itself when the file changes
  const draft = page.locator('[data-testid="diff-file"][data-path="docs/draft.md"]');
  await draft.getByTestId("diff-viewed").click();
  await expect(draft).toHaveAttribute("data-viewed", "1", { timeout: 10000 });
  await expect(draft).toHaveClass(/collapsed/);
  await expect(page.getByTestId("diff-viewed-count")).toContainText("1 /");
  fs.appendFileSync(path.join(ws, "docs", "draft.md"), "\nmore text\n");
  await page.getByTestId("tree-diff-root").click();
  await page.getByTestId("diff-reload").click();
  await expect(page.locator('[data-testid="diff-file"][data-path="docs/draft.md"]')).toHaveAttribute("data-viewed", "0", { timeout: 10000 });
  await expect(page.locator('[data-testid="diff-file"][data-path="docs/draft.md"] .viewed-box')).toContainText("changed since");
  await page.getByTestId("diff-comment-marker").first().getByTestId("diff-open-thread").click();
  await expect(page.getByTestId("view-document")).toHaveClass(/active/, { timeout: 15000 });
  if ((await page.getByTestId("mode-individual").count()) > 0) await page.getByTestId("mode-individual").click();
  await expect(page.getByTestId("thread-quote")).toContainText("item ONE (reviewed)");
  // ask the agent about a whole file's changes, like GitHub's per-file "Ask"
  await page.getByTestId("tree-diff-root").click();
  const guideFile = page.locator('[data-testid="diff-file"][data-path="docs/guide.md"]');
  await guideFile.getByTestId("diff-ask-file").click();
  const box = guideFile.getByTestId("diff-ask-file-box");
  const pick = box.getByTestId("agent-picker-button");
  await pick.click();
  await page.getByTestId("agent-picker-edit-instructions").fill("Abandoned draft");
  await box.getByTestId("diff-ask-file-text").click();
  await box.getByRole("button", { name: "Cancel", exact: true }).click();
  await guideFile.getByTestId("diff-ask-file").click();
  await pick.click();
  await expect(page.getByTestId("agent-picker-edit-instructions")).toHaveValue("");
  await page.getByTestId("agent-picker-edit-instructions").fill("Check for removed examples.");
  await box.getByTestId("diff-ask-file-text").click();
  await guideFile.getByTestId("diff-ask-file-text").fill("Does this change lose anything?");
  await guideFile.getByTestId("diff-ask-file-send").click();
  const fileThread = guideFile.locator(".diff-file-comment");
  await expect(fileThread.locator('[data-testid="diff-msg-agent"][data-status="completed"]')).toContainText("Does this change lose anything?", { timeout: 20000 });
  await expect(fileThread.getByTestId("agent-receipt-instructions")).toHaveAttribute("title", "Check for removed examples.");
});

test("flat discussion mode shows all threads as one stream; Enter sends, Ctrl+Enter inserts a paragraph", async ({ page }) => {
  await login(page);
  await openGuide(page);
  if ((await page.getByTestId("panel-expand").count()) > 0) await page.getByTestId("panel-expand").click();
  const before = (await page.getByTestId("thread-item").count()) || 0;
  // start a second discussion so the stream has several groups
  await selectText(page, "compiler pipeline");
  const q = page.getByTestId("selection-question");
  await q.fill("");
  await q.type("First line");
  await q.press("Control+Enter");
  await q.type("second paragraph");
  await expect(q).toHaveValue("First line\nsecond paragraph");
  await q.press("Enter"); // Enter sends
  await expect(page.getByTestId("thread-quote")).toHaveText("compiler pipeline", { timeout: 10000 });
  await expect(page.locator('[data-testid="message-user"]').last()).toContainText("second paragraph");
  // switch to flat mode: every thread is listed as a group, in creation order, persisted in prefs
  await page.getByTestId("mode-flat").click();
  const panel = page.getByTestId("discussion-panel");
  await expect(panel).toHaveAttribute("data-mode", "flat");
  await expect(page.getByTestId("flat-group").count()).resolves.toBeGreaterThanOrEqual(Math.max(before, 1) + 1);
  await expect(page.getByTestId("flat-target")).toContainText("compiler pipeline"); // newest / active thread is the reply target
  // reply from the flat composer with Enter; the answer lands in the same group
  const groups = await page.getByTestId("flat-group").count();
  await page.getByTestId("flat-reply-input").type("follow up in flat mode");
  await page.getByTestId("flat-reply-input").press("Enter");
  await expect(page.getByTestId("flat-group").last().locator('[data-testid="message-agent"][data-status="completed"]').last()).toContainText("follow up in flat mode", { timeout: 20000 });
  expect(await page.getByTestId("flat-group").count()).toBe(groups);
  // choose another discussion as the reply target via the selector
  await page.getByTestId("flat-target-select").selectOption({ index: 0 });
  await expect(page.getByTestId("flat-target")).toContainText("#1");
  // mode persists across reload
  await page.reload();
  await expect(page.getByTestId("discussion-panel")).toHaveAttribute("data-mode", "flat");
  await page.getByTestId("mode-individual").click();
  await expect(page.getByTestId("discussion-panel")).not.toHaveAttribute("data-mode", "flat");
});

test("selection popover offers Copy; the model of a session can be switched from the panel", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await login(page);
  await openGuide(page);
  await selectText(page, "AOTAutograd");
  await expect(page.getByTestId("selection-popover")).toBeVisible();
  await page.getByTestId("selection-copy").click(); // icon button in the quote header, GitHub style
  await expect(page.getByTestId("selection-copy")).toHaveAttribute("title", "Copied");
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe("AOTAutograd");
  await page.keyboard.press("Escape");
  // Read mode: selecting text shows only a small copy chip, never the question box
  await page.getByTestId("reader-mode-read").click();
  await selectText(page, "TorchInductor");
  await expect(page.getByTestId("copy-chip")).toBeVisible();
  await expect(page.getByTestId("selection-popover")).toHaveCount(0);
  await page.getByTestId("copy-chip").click();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe("TorchInductor");
  // the header button still lets you discuss the current selection explicitly in Read mode
  await selectText(page, "TorchInductor");
  await page.getByTestId("ask-current-selection").click();
  await expect(page.getByTestId("selection-popover")).toBeVisible();
  await page.keyboard.press("Escape");
  await page.reload(); // mode persists
  await expect(page.getByTestId("reader-mode-read")).toHaveAttribute("aria-selected", "true");
  await page.getByTestId("reader-mode-discuss").click();
  // model switch in individual mode
  if ((await page.getByTestId("panel-expand").count()) > 0) await page.getByTestId("panel-expand").click();
  await page.getByTestId("mode-individual").click();
  await ensureThreadList(page);
  // the Recent work test's discussion (one of a team, left by another spec on this server, has no model to switch)
  await page.getByTestId("thread-item").filter({ hasText: "Recent work e2e" }).first().click();
  const select = page.getByTestId("model-select");
  await expect(select).toBeVisible();
  await select.selectOption("fake/beta");
  await expect(page.getByTestId("session-model-tag").first()).toContainText("beta", { timeout: 10000 });
  await page.getByTestId("variant-select").selectOption("high");
  await expect(page.getByTestId("session-model-tag").first()).toContainText("(high)");
  // the next reply runs with that model (visible in the header chip too)
  await expect(page.getByTestId("session-area")).toContainText("beta");
  await page.getByTestId("model-select").selectOption("");
  await expect(page.getByTestId("session-model-tag")).toHaveCount(0, { timeout: 10000 });
});

// e2e shard split: the tests from here on pass without the ones above (scripts/test.sh --e2e may run them on a server of their own)
test("diff: multi-line range comments, side-by-side layout, Diff tab follows the open document", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await login(page);
  const ws = workspaceDir();
  gitCommitAll(ws, "snapshot2");
  const guide = path.join(ws, "docs", "guide.md");
  fs.writeFileSync(guide, fs.readFileSync(guide, "utf-8").replace(/- item (ONE|one)[^\n]*\n- item (TWO|two)[^\n]*\n/, "- alpha line\n- beta line\n- gamma line\n"));
  fs.writeFileSync(path.join(ws, "README.md"), "# Repo\n\ncommitted file\nreadme changed\n");
  // open the guide, then press Diff: it shows the guide's diff (not a previous target)
  await openGuide(page);
  await page.getByTestId("view-diff").click();
  await expect(page.getByTestId("diff-review")).toContainText("docs/guide.md");
  await expect(page.getByTestId("diff-file")).toHaveCount(1);
  // range selection: click the first added line, shift-click the third
  const rows = page.locator('[data-testid="diff-table-unified"] tr.diff-line.add');
  await expect(rows).toHaveCount(3, { timeout: 10000 });
  await rows.nth(0).dispatchEvent("pointerdown", { button: 0 });
  await page.mouse.up();
  await rows.nth(2).dispatchEvent("pointerdown", { button: 0, shiftKey: true });
  await expect(page.locator('[data-testid="diff-row"][data-selected="1"]')).toHaveCount(3);
  await expect(page.getByTestId("diff-composer")).toContainText("3 lines");
  // the selected lines' code can be copied (no line numbers, no +/- markers): the Copy button and Ctrl+C
  await page.getByTestId("diff-copy-lines").click();
  await expect(page.getByTestId("diff-copy-lines")).toContainText("Copied");
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe("- alpha line\n- beta line\n- gamma line");
  await page.evaluate(() => navigator.clipboard.writeText(""));
  await page.getByTestId("diff-comment-input").blur();
  await page.keyboard.press("Control+c");
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe("- alpha line\n- beta line\n- gamma line");
  await page.getByTestId("diff-comment-input").fill("Why these three together?");
  await page.getByTestId("diff-comment-send").click(); // "Ask now": immediate discussion
  const rangeThread = page.getByTestId("diff-comment-marker").first();
  await expect(rangeThread).toContainText("lines", { timeout: 15000 });
  await rangeThread.getByTestId("diff-open-thread").click();
  await expect(page.getByTestId("view-document")).toHaveClass(/active/, { timeout: 15000 });
  if ((await page.getByTestId("mode-individual").count()) > 0) await page.getByTestId("mode-individual").click();
  await expect(page.getByTestId("thread-diff-origin")).toContainText("lines", { timeout: 15000 });
  await expect(page.getByTestId("thread-quote")).toContainText("alpha line");
  await expect(page.getByTestId("thread-quote")).toContainText("gamma line");
  // side-by-side layout: deletions on the left, additions on the right, persisted
  await page.getByTestId("view-diff").click();
  await page.getByTestId("diff-layout-split").click();
  const split = page.getByTestId("diff-table-split");
  await expect(split).toBeVisible();
  await expect(split.locator("td.code.left.del").first()).toContainText("item");
  await expect(split.locator("td.code.right.add").first()).toContainText("alpha line");
  await expect(split.locator("td.code.right.empty")).toHaveCount(0); // 2 dels paired with 3 adds -> one empty left cell
  await expect(split.locator("td.code.left.empty")).toHaveCount(1);
  await expect(page.getByTestId("diff-comment-marker").first()).toContainText("three together");
  await page.reload();
  await expect(page.getByTestId("markdown-body").locator("h1")).toContainText("Guide"); // last document restored first
  await page.getByTestId("view-diff").click();
  const fileSec = page.locator('[data-testid="diff-file"][data-path="docs/guide.md"]');
  await expect(fileSec).toBeVisible({ timeout: 10000 });
  if ((await fileSec.getAttribute("class"))?.includes("collapsed")) await fileSec.locator(".diff-file-head").click();
  await expect(page.getByTestId("diff-table-split")).toBeVisible();
  // opening another modified document switches the diff target when pressing Diff again
  await page.getByTestId("tree-file-README.md").locator("button.tree-main").click();
  await expect(page.getByTestId("markdown-body").locator("h1")).toHaveText("Repo");
  await page.getByTestId("view-diff").click();
  await expect(page.getByTestId("diff-review")).toContainText("README.md");
  await expect(page.locator('[data-testid="diff-file"][data-path="README.md"]')).toContainText("readme changed");
  await page.getByTestId("diff-layout-unified").click();
});

test("commit workflow: pick files, draft the message with the agent, commit only those files", async ({ page }) => {
  await login(page);
  const ws = workspaceDir();
  gitCommitAll(ws, "before-commit-test");
  fs.writeFileSync(path.join(ws, "docs", "commit-a.md"), "# A\n\nfirst\n");
  fs.writeFileSync(path.join(ws, "docs", "commit-b.md"), "# B\n\nsecond\n");
  await page.getByTestId("tree-refresh").click();
  await page.getByTestId("tree-diff-root").click();
  await page.getByTestId("commit-toggle").click();
  const panel = page.getByTestId("commit-panel");
  await expect(panel).toBeVisible();
  await expect(panel).toContainText("changed files selected");
  // select only commit-a.md
  await page.getByTestId("commit-select-all").uncheck();
  await page.getByTestId("commit-file-docs/commit-a.md").check();
  await expect(panel).toContainText("1 of");
  await page.getByTestId("commit-draft").click();
  await expect(page.getByTestId("commit-message")).toHaveValue(/Update docs\/commit-a\.md/, { timeout: 20000 });
  const msg = await page.getByTestId("commit-message").inputValue();
  expect(msg).toContain("summarise the diff");
  await page.getByTestId("commit-button").click();
  await expect(page.getByTestId("toast")).toContainText("Committed", { timeout: 10000 });
  const cp = require("child_process") as typeof import("child_process");
  expect(cp.execSync("git log -1 --format=%s", { cwd: ws }).toString().trim()).toBe("Update docs/commit-a.md");
  expect(cp.execSync("git show --name-only --format= HEAD", { cwd: ws }).toString().trim()).toBe("docs/commit-a.md");
  expect(cp.execSync("git status --porcelain", { cwd: ws }).toString()).toContain("docs/commit-b.md"); // untouched
  await expect(panel).toContainText("Update docs/commit-a.md"); // listed under recent commits
  // no remote in the e2e workspace -> Push is offered but disabled, and no PR controls
  await expect(page.getByTestId("push-button")).toBeDisabled();
  await expect(page.getByTestId("pr-button")).toHaveCount(0);
});


test("review: stash comments in the diff, submit once, the agent triages (address / reply / skip)", async ({ page }) => {
  await login(page);
  const ws = workspaceDir();
  const guide = path.join(ws, "docs", "guide.md");
  // the diff test before this one leaves "- gamma line" in the guide; run on its own, add it here
  if (!fs.readFileSync(guide, "utf-8").includes("- gamma line\n")) fs.appendFileSync(guide, "\n- alpha line\n- beta line\n- gamma line\n");
  gitCommitAll(ws, "before-review");
  fs.writeFileSync(guide, fs.readFileSync(guide, "utf-8").replace(/- gamma line\n/, "- gamma lnie\n- delta line\n"));
  await openGuide(page);
  await page.getByTestId("view-diff").click();
  const added = page.locator('[data-testid="diff-table-unified"] tr.diff-line.add');
  await expect(added).toHaveCount(2, { timeout: 10000 });
  // stash two comments (Enter = Add to review); nothing is asked yet
  await added.nth(0).dispatchEvent("pointerdown", { button: 0 });
  await page.mouse.up();
  await page.getByTestId("diff-comment-input").fill("Typo: please change lnie to line.");
  await page.getByTestId("diff-comment-input").press("Enter");
  await expect(page.getByTestId("review-toggle")).toContainText("(1)");
  await expect(page.getByTestId("diff-pending-comment")).toHaveCount(1);
  await added.nth(1).dispatchEvent("pointerdown", { button: 0 });
  await page.mouse.up();
  await page.getByTestId("diff-comment-input").fill("Is delta really needed here?");
  await page.getByTestId("diff-comment-stash").click();
  await expect(page.getByTestId("review-toggle")).toContainText("(2)");
  await expect(page.getByTestId("review-item")).toHaveCount(2);
  expect(fs.readFileSync(guide, "utf-8")).toContain("gamma lnie"); // untouched so far
  // submit the review once; the agent addresses the typo and replies to the question
  await page.getByTestId("review-summary").fill("Small cleanup pass.");
  await page.getByTestId("review-submit").click();
  await expect(page.getByTestId("review-last")).toContainText("completed", { timeout: 30000 });
  const items = page.getByTestId("review-decision-item");
  await expect(items).toHaveCount(2);
  await expect(items.filter({ hasText: "lnie" })).toContainText("addressed");
  await expect(items.filter({ hasText: "delta really" })).toContainText("replied");
  expect(fs.readFileSync(guide, "utf-8")).toContain("- gamma line\n");
  expect(fs.readFileSync(guide, "utf-8")).not.toContain("lnie");
  await expect(page.getByTestId("review-toggle")).not.toContainText("("); // pending review is empty again
  // the comments are now ordinary discussions, shown inline with their decision badges
  await expect(page.getByTestId("review-decision").first()).toBeVisible({ timeout: 10000 });
});

test("multi-root window: add a folder, work in both wikis, Recent across folders, remove the folder", async ({ page }) => {
  await login(page);
  const ws = workspaceDir();
  const second = path.join(path.dirname(ws), "second-wiki");
  const cp = require("child_process") as typeof import("child_process");
  fs.rmSync(second, { recursive: true, force: true });
  fs.mkdirSync(path.join(second, "docs"), { recursive: true });
  cp.execSync("git init -q && git config user.email t@e && git config user.name T", { cwd: second });
  fs.writeFileSync(path.join(second, "docs", "guide.md"), "# Second guide\n\nOnly in the second wiki.\n");
  // add it through the folder picker
  await page.getByTestId("tree-add-folder").click();
  const dlg = page.getByTestId("add-folder-dialog");
  await page.getByTestId("add-folder-path").fill(second);
  await page.getByTestId("add-folder-path").press("Enter");
  await expect(page.getByTestId("add-folder-selected")).toContainText(second);
  await expect(page.getByTestId("add-folder-selected")).toContainText("· Git repository");
  await page.getByTestId("add-folder-name").fill("Second");
  await page.getByTestId("add-folder-submit").click();
  await expect(dlg).toHaveCount(0);
  await expect(page.getByTestId("tree-root")).toHaveCount(2);
  await expect(page.getByTestId("workspace-switch")).toHaveValue(/.+/);
  // open the second wiki's docs/guide.md (same relative path as in the first wiki)
  const secondRoot = page.getByTestId("tree-root").nth(1);
  await secondRoot.locator(".tree-row.dir", { hasText: "docs" }).locator(".chev").click();
  await secondRoot.getByTestId("tree-file-Second:docs/guide.md").locator("button.tree-main").click();
  await expect(page.getByTestId("markdown-body").locator("h1")).toHaveText("Second guide");
  // a discussion here stays in this wiki
  await selectText(page, "second wiki");
  await page.getByTestId("selection-question").fill("only here?");
  await page.getByTestId("selection-send").click();
  await expect(page.locator('[data-testid="message-agent"][data-status="completed"]').last()).toBeVisible({ timeout: 20000 });
  // switch back to the first wiki via the top bar: its guide has no such discussion
  const firstId = await page.getByTestId("tree-root").nth(0).getAttribute("data-ws");
  await page.getByTestId("workspace-switch").selectOption(firstId!);
  const firstRoot = page.getByTestId("tree-root").nth(0);
  if ((await page.getByTestId("tree-file-docs/guide.md").count()) === 0) await firstRoot.locator(".tree-row.dir", { hasText: "docs" }).first().locator(".chev").click();
  await page.getByTestId("tree-file-docs/guide.md").locator("button.tree-main").click();
  await expect(page.getByTestId("markdown-body").locator("h1")).toContainText("Guide");
  await expect(page.locator(".thread-item", { hasText: "only here?" })).toHaveCount(0);
  // tabs: the same path is open in both wikis -> two tabs, told apart by the folder name; a tab switches folders
  const secondId = await page.getByTestId("tree-root").nth(1).getAttribute("data-ws");
  const tabIn = (wsId: string) => page.locator(`[data-testid="doc-tab"][data-ws="${wsId}"][data-path="docs/guide.md"]`);
  await expect(tabIn(firstId!)).toHaveCount(1);
  await expect(tabIn(secondId!)).toHaveCount(1);
  await expect(tabIn(secondId!).locator(".doc-tab-hint")).toHaveText("Second");
  await expect(tabIn(firstId!)).toHaveAttribute("aria-selected", "true");
  await tabIn(secondId!).click();
  await expect(page.getByTestId("markdown-body").locator("h1")).toHaveText("Second guide");
  await expect(page.getByTestId("workspace-switch")).toHaveValue(secondId!);
  await tabIn(firstId!).click();
  await expect(page.getByTestId("markdown-body").locator("h1")).toContainText("Guide");
  await expect(page.getByTestId("workspace-switch")).toHaveValue(firstId!);
  // Recent lists both wikis, tagged; opening the second wiki's entry switches folders
  await page.getByTestId("recent-button").click();
  await expect(page.getByTestId("recent-ws").first()).toBeVisible();
  await page.getByTestId("recent-item").filter({ has: page.getByTestId("recent-ws").filter({ hasText: "Second" }) }).first().locator(".recent-main").click();
  await expect(page.getByTestId("markdown-body").locator("h1")).toHaveText("Second guide");
  // remove the folder from the window (data kept) — only after confirming in the dialog
  await page.getByTestId("tree-root").nth(1).locator(".tree-root").hover();
  await page.getByTestId("tree-remove-Second").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText('Close the folder "Second"?');
  await expect(page.getByTestId("confirm-cancel")).toBeFocused(); // Enter / a stray click does not close it
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("confirm-dialog")).toHaveCount(0);
  await expect(page.getByTestId("tree-root")).toHaveCount(2);
  await page.getByTestId("tree-root").nth(1).locator(".tree-root").hover();
  await page.getByTestId("tree-remove-Second").click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("tree-root")).toHaveCount(1);
  await expect(page.getByTestId("markdown-body").locator("h1")).toContainText("Guide", { timeout: 10000 });
  await expect(page.locator(`[data-testid="doc-tab"][data-ws="${secondId}"]`)).toHaveCount(0); // its tabs went with it
});

test("edit a file directly: save with Ctrl+S, preview, conflict handling, lock, unsaved-changes guard", async ({ page }) => {
  await login(page);
  const ws = workspaceDir();
  const file = path.join(ws, "docs", "editme.md");
  fs.writeFileSync(file, "# Edit me\n\nfirst paragraph\n");
  await page.getByTestId("tree-refresh").click();
  const dir = page.getByTestId("tree-root").first().locator(".tree-row.dir", { hasText: "docs" }).first();
  if ((await page.getByTestId("tree-file-docs/editme.md").count()) === 0) await dir.locator(".chev").click();
  await page.getByTestId("tree-file-docs/editme.md").locator("button.tree-main").click();
  await expect(page.getByTestId("markdown-body").locator("h1")).toHaveText("Edit me");
  // edit + Ctrl+S
  await page.getByTestId("doc-edit").click();
  const ta = page.getByTestId("editor-text");
  await expect(ta).toHaveValue("# Edit me\n\nfirst paragraph\n");
  await ta.fill("# Edit me\n\nfirst paragraph\n\nsecond **paragraph**\n");
  await expect(page.getByTestId("editor-state")).toHaveText("Unsaved changes");
  await page.getByTestId("editor-preview-toggle").check();
  await expect(page.getByTestId("editor-preview").locator("strong")).toHaveText("paragraph");
  await ta.press("Control+s");
  await expect(page.getByTestId("editor-state")).toHaveText("Saved ✓", { timeout: 10000 });
  expect(fs.readFileSync(file, "utf-8")).toBe("# Edit me\n\nfirst paragraph\n\nsecond **paragraph**\n");
  await expect(page.getByTestId("doc-changed-banner")).toHaveCount(0); // our own save is not an external change
  // conflict: the file changes on disk while editing -> refused, then overwrite
  await ta.fill("# Edit me\n\nmine\n");
  fs.writeFileSync(file, "# Edit me\n\ntheirs\n");
  await expect(page.getByTestId("editor-external-change")).toBeVisible({ timeout: 10000 });
  await page.getByTestId("editor-save").click();
  await expect(page.getByTestId("editor-conflict")).toBeVisible({ timeout: 10000 });
  expect(fs.readFileSync(file, "utf-8")).toBe("# Edit me\n\ntheirs\n");
  page.once("dialog", (d) => d.accept());
  await page.getByTestId("editor-overwrite").click();
  await expect(page.getByTestId("editor-state")).toHaveText("Saved ✓", { timeout: 10000 });
  expect(fs.readFileSync(file, "utf-8")).toBe("# Edit me\n\nmine\n");
  // Done -> reader shows the saved content
  await page.getByTestId("editor-close").click();
  await expect(page.getByTestId("editor")).toHaveCount(0);
  await expect(page.getByTestId("markdown-body")).toContainText("mine");
  // unsaved-changes guard when opening another document
  await page.getByTestId("doc-edit").click();
  await page.getByTestId("editor-text").fill("# Edit me\n\nunsaved\n");
  page.once("dialog", (d) => d.dismiss());
  await page.getByTestId("tree-file-docs/guide.md").locator("button.tree-main").click();
  await expect(page.getByTestId("editor-text")).toHaveValue("# Edit me\n\nunsaved\n"); // stayed
  page.once("dialog", (d) => d.accept());
  await page.getByTestId("editor-close").click();
  // locked files cannot be edited
  page.once("dialog", (d) => d.accept(""));
  await page.getByTestId("doc-lock-toggle").click();
  await expect(page.getByTestId("doc-edit")).toBeDisabled();
  await page.getByTestId("doc-lock-toggle").click();
  await expect(page.getByTestId("doc-edit")).toBeEnabled();
});

test("terminal: send browser-reserved keys (Ctrl+T, Ctrl+W) via the Keys menu and sticky Ctrl/Alt", async ({ page }) => {
  await login(page);
  await page.getByTestId("view-terminal").click();
  await page.getByTestId("terminal-new").click();
  const view = page.locator(".term-view.active");
  await expect(view).toHaveAttribute("data-state", "connected", { timeout: 15000 });
  await page.locator(".term-view.active .xterm-helper-textarea").focus();
  // werase undef: otherwise the tty line discipline treats Ctrl+W as "erase word" inside cat's input line
  await page.keyboard.type("export PS1='$ '; stty werase undef; echo RE\"\"ADY; cat -v\n");
  await expect(view.locator(".xterm-rows")).toContainText("READY", { timeout: 15000 }); // cat -v is now reading the tty
  // Keys menu: Ctrl+T and Ctrl+W, which a normal browser tab never delivers to the page
  await page.getByTestId("term-keys").click();
  await page.getByTestId("term-key-ctrl-t").click();
  await page.getByTestId("term-key-ctrl-w").click();
  await page.getByTestId("term-key-esc").click();
  // let the lone Esc arrive first: within tmux's escape-time, the focus report of the next click (ESC [ O) would be
  // read together with it as one Meta key
  await expect(view.locator(".xterm-rows")).toContainText("^T^W^[", { timeout: 10000 });
  await page.getByTestId("term-keys").click(); // close menu
  // sticky Ctrl: arm it, then type a letter
  await page.getByTestId("term-sticky-ctrl").click();
  await expect(page.getByTestId("term-mods-banner")).toContainText("Ctrl");
  await page.keyboard.type("n");
  await expect(page.getByTestId("term-mods-banner")).toHaveCount(0); // one-shot
  // sticky Alt: ESC prefix
  await page.getByTestId("term-sticky-alt").click();
  await page.keyboard.type("x");
  await page.keyboard.press("Enter");
  // cat -v echoes control characters visibly: ^T ^W ^[ ^N ^[x
  await expect(view.locator(".xterm-rows")).toContainText("^T^W^[^N^[x", { timeout: 10000 });
  await page.keyboard.press("Control+c");
  await expect(page.getByTestId("term-fullscreen")).toBeVisible();
});

test("PowerPoint: a .pptx opens as slides with notes; select text on a slide and ask", async ({ page }) => {
  await login(page);
  const ws = workspaceDir();
  const cp = require("child_process") as typeof import("child_process");
  const py = path.resolve(__dirname, "../../.venv/bin/python");
  cp.execFileSync(py, ["-c", `
from pptx import Presentation
prs = Presentation()
s = prs.slides.add_slide(prs.slide_layouts[1])
s.shapes.title.text = "Roadmap"
tf = s.placeholders[1].text_frame
tf.text = "Ship the reader"
p = tf.add_paragraph(); p.text = "Pptx support lands this week"; p.level = 1
s.notes_slide.notes_text_frame.text = "Say thanks to the team."
s2 = prs.slides.add_slide(prs.slide_layouts[5]); s2.shapes.title.text = "Questions"
prs.save(${JSON.stringify(path.join(ws, "docs", "roadmap.pptx"))})
`]);
  await page.getByTestId("tree-refresh").click();
  const dir = page.getByTestId("tree-root").first().locator(".tree-row.dir", { hasText: "docs" }).first();
  if ((await page.getByTestId("tree-file-docs/roadmap.pptx").count()) === 0) await dir.locator(".chev").click();
  await expect(page.getByTestId("tree-file-docs/roadmap.pptx")).toHaveAttribute("data-kind", "slides");
  await page.getByTestId("tree-file-docs/roadmap.pptx").locator("button.tree-main").click();
  await page.getByTestId("office-view-text").click(); // Layout (original slides) is the default; slides as text here
  const body = page.getByTestId("markdown-body");
  await expect(body.locator("section.slide")).toHaveCount(2);
  await expect(body.locator("section.slide").first().locator("h2")).toHaveText("Slide 1: Roadmap");
  await expect(body.locator(".slide-notes")).toContainText("Say thanks to the team.");
  await expect(page.locator(".doc-meta .chip").first()).toHaveText("PPTX");
  await expect(page.getByTestId("doc-edit")).toHaveCount(0); // read-only
  if ((await page.getByTestId("reader-mode-discuss").getAttribute("aria-selected")) !== "true") await page.getByTestId("reader-mode-discuss").click();
  await selectText(page, "Pptx support lands this week");
  await expect(page.getByTestId("selection-quote")).toHaveText("Pptx support lands this week");
  await page.getByTestId("selection-question").fill("When exactly?");
  await page.getByTestId("selection-send").click();
  if ((await page.getByTestId("mode-individual").count()) > 0) await page.getByTestId("mode-individual").click();
  await expect(page.locator('[data-testid="message-agent"][data-status="completed"]').last()).toContainText("When exactly?", { timeout: 20000 });
  await expect(page.locator("mark.waw-hl.thread")).toHaveCount(1);
});

test("terminal copy: tmux mouse selection, program OSC 52, Shift+drag + Ctrl+Shift+C, Copy button", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await login(page);
  await page.getByTestId("view-terminal").click();
  const before = await page.getByTestId("terminal-tab").count();
  await page.getByTestId("terminal-new").click();
  await expect(page.getByTestId("terminal-tab")).toHaveCount(before + 1);
  await expect(page.getByTestId("terminal-tab").last()).toHaveClass(/active/); // type into the new tab, not an older one
  const view = page.locator(".term-view.active");
  await expect(view).toHaveAttribute("data-state", "connected", { timeout: 15000 });
  await page.locator(".term-view.active .xterm-helper-textarea").focus();
  const clip = () => page.evaluate(() => navigator.clipboard.readText());
  await expect(view.locator(".xterm-rows")).toContainText("$", { timeout: 15000 }); // shell prompt is up
  // 1) a program sends OSC 52 (as vim/OpenCode do); tmux forwards it to the browser clipboard
  await page.keyboard.type("export PS1='$ '; printf '\\033]52;c;%s\\a' \"$(printf 'h\\303\\251llo osc52' | base64)\"; echo OS\"\"CDONE\n");
  await expect(view.locator(".xterm-rows")).toContainText("OSCDONE", { timeout: 15000 });
  await expect.poll(clip, { timeout: 10000 }).toBe("héllo osc52");
  await expect(page.getByTestId("term-copy-toast")).toContainText("Copied");
  // 2) put a word at the top-left of the screen
  await page.keyboard.type("clear; echo COPYMEWORD; echo; echo\n");
  const firstRow = view.locator(".xterm-rows > div").first();
  await expect(firstRow).toContainText("COPYMEWORD", { timeout: 15000 });
  const box = (await firstRow.boundingBox())!;
  // tmux has the mouse: a double-click selects the word in tmux copy mode, which copies it via OSC 52
  await page.evaluate(() => navigator.clipboard.writeText("-"));
  await page.mouse.dblclick(box.x + 12, box.y + box.height / 2);
  await expect.poll(clip, { timeout: 10000 }).toBe("COPYMEWORD");
  // 3) Shift+drag = browser-side selection; Ctrl+Shift+C copies it (Ctrl+C alone would be SIGINT)
  await page.evaluate(() => navigator.clipboard.writeText("-"));
  await page.keyboard.down("Shift");
  await page.mouse.move(box.x + 1, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(box.x + 60, box.y + box.height / 2, { steps: 5 });
  await page.mouse.move(box.x + box.width / 3, box.y + box.height / 2, { steps: 5 });
  await page.mouse.up();
  await page.keyboard.up("Shift");
  await expect.poll(clip, { timeout: 10000 }).toContain("COPYMEWORD"); // copied on release
  await page.evaluate(() => navigator.clipboard.writeText("-"));
  await page.locator(".term-view.active .xterm-helper-textarea").focus();
  await page.keyboard.press("Control+Shift+C");
  await expect.poll(clip, { timeout: 10000 }).toContain("COPYMEWORD");
  // 4) the toolbar Copy button with nothing selected re-copies the last terminal copy
  await page.evaluate(() => navigator.clipboard.writeText("-"));
  await page.getByTestId("term-copy").click();
  await expect.poll(clip, { timeout: 10000 }).toContain("COPYMEWORD");
  // 5) tmux history: Copy all
  await page.getByRole("button", { name: "tmux history" }).click();
  await expect(page.getByTestId("term-history-text")).toContainText("COPYMEWORD");
  await page.evaluate(() => navigator.clipboard.writeText("-"));
  await page.getByTestId("term-history-copy").click();
  await expect.poll(clip, { timeout: 10000 }).toMatch(/^COPYMEWORD\n/); // trailing blanks trimmed
});

test("refresh buttons spin while refreshing and stop at the end of a turn", async ({ page }) => {
  await login(page);
  const btn = page.getByTestId("tree-refresh");
  await expect(btn).toHaveAttribute("data-spinning", "false");
  // hover: highlighted, icon turns a little
  const before = await btn.evaluate((el) => getComputedStyle(el).backgroundColor);
  await btn.hover();
  await expect.poll(() => btn.evaluate((el) => getComputedStyle(el).backgroundColor)).not.toBe(before);
  await expect(btn.locator(".refresh-icon")).toHaveCSS("rotate", "60deg");
  // a new file appears only after the refresh (whether or not the watcher saw it)
  fs.writeFileSync(path.join(workspaceDir(), "refresh-spin.md"), "# spin\n");
  await btn.click();
  await expect(btn).toHaveAttribute("data-spinning", "true");
  await expect(btn.locator(".refresh-icon")).toHaveCSS("animation-name", "refresh-spin");
  await expect(btn).toHaveAttribute("data-spinning", "false", { timeout: 5000 }); // stops by itself
  await expect(btn.locator(".refresh-icon")).toHaveCSS("animation-name", "none");
  await expect(page.getByTestId("tree-file-refresh-spin.md")).toBeVisible();
  fs.unlinkSync(path.join(workspaceDir(), "refresh-spin.md"));
});

test("file tree: only the list scrolls; the header with ＋ and ↻ stays in place", async ({ page }) => {
  await login(page);
  const dir = path.join(workspaceDir(), "many");
  fs.mkdirSync(dir, { recursive: true });
  for (let i = 0; i < 80; i++) fs.writeFileSync(path.join(dir, `note-${String(i).padStart(2, "0")}.md`), `# ${i}\n`);
  try {
    await page.getByTestId("tree-refresh").click();
    const root = page.getByTestId("tree-root").first();
    await root.locator(".tree-row.dir", { hasText: "many" }).first().locator(".chev").click();
    await expect(page.getByTestId("tree-file-many/note-79.md")).toBeAttached();
    const body = page.locator(".tree-body");
    const header = page.locator(".tree-header");
    const y0 = (await header.boundingBox())!.y;
    expect(await body.evaluate((el) => el.scrollHeight > el.clientHeight)).toBe(true); // the list overflows
    await body.evaluate((el) => { el.scrollTop = el.scrollHeight; });
    await expect(page.getByTestId("tree-file-many/note-79.md")).toBeInViewport();
    expect((await header.boundingBox())!.y).toBe(y0); // header did not move
    await expect(page.getByTestId("tree-refresh")).toBeInViewport();
    await expect(page.getByTestId("tree-add-folder")).toBeInViewport();
    expect(await page.locator(".sidebar").evaluate((el) => el.scrollTop)).toBe(0); // the sidebar itself never scrolls
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test("Files button: on hover the icon slides toward where the tree goes and the button lights up", async ({ page }) => {
  await login(page);
  const btn = page.getByTestId("toggle-sidebar");
  const glyph = btn.locator(".toggle-glyph");
  if ((await btn.getAttribute("data-state")) !== "open") await btn.click();
  await page.mouse.move(0, 400); // not hovering
  await expect(glyph).toHaveCSS("translate", "none");
  await expect(btn).toHaveCSS("box-shadow", "none");
  await btn.hover();
  await expect(glyph).toHaveCSS("translate", "-3px"); // open: hints "hide" (left)
  await expect(btn).not.toHaveCSS("box-shadow", "none"); // glow ring, visible even in the "on" state
  await page.mouse.move(0, 400);
  await expect(glyph).toHaveCSS("translate", "none"); // eases back
  await btn.click(); // close the tree
  await expect(btn).toHaveAttribute("data-state", "closed");
  await btn.hover();
  await expect(glyph).toHaveCSS("translate", "3px"); // closed: hints "show" (right)
  await btn.click(); // reopen for the following tests
  await expect(btn).toHaveAttribute("data-state", "open");
});

test("file tree: no request storm — only visible folders load, vanished ones are forgotten, changes reload one folder", async ({ page }) => {
  const ws = workspaceDir();
  const base = path.join(ws, "storm");
  fs.mkdirSync(path.join(base, "keep", "deep"), { recursive: true });
  fs.mkdirSync(path.join(base, "hidden", "inner"), { recursive: true });
  fs.writeFileSync(path.join(base, "keep", "deep", "a.md"), "# a\n");
  fs.writeFileSync(path.join(base, "hidden", "inner", "b.md"), "# b\n");
  const files: string[] = [];
  page.on("request", (r) => {
    const u = new URL(r.url());
    if (u.pathname === "/api/v1/files") files.push(u.searchParams.get("path") ?? "");
  });
  try {
    await login(page);
    const wsId = await page.getByTestId("tree-root").first().getAttribute("data-ws");
    // Remembered state as left behind by an older session: an expanded folder that has since been deleted
    // (with an expanded child), and an expanded folder inside a *collapsed* parent.
    const k = (p: string) => `${wsId}\u0000${p}`;
    await page.evaluate((keys) => {
      const saved = JSON.parse(localStorage.getItem("waw.treeExpanded") || "[]");
      localStorage.setItem("waw.treeExpanded", JSON.stringify([...new Set([...saved, ...keys])]));
    }, [k("storm"), k("storm/keep"), k("storm/gone"), k("storm/gone/child"), k("storm/hidden/inner")]);
    await page.reload();
    await expect(page.getByTestId("tree-file-storm/keep/deep/a.md")).toHaveCount(0); // deep is collapsed
    await expect(page.locator(".tree-row.dir", { hasText: "deep" })).toBeVisible();
    await page.waitForTimeout(800);
    // never requested: the vanished folders and the folder hidden under the collapsed "hidden"
    expect(files.filter((p) => p.startsWith("storm/gone") || p === "storm/hidden/inner")).toEqual([]);
    // and the vanished ones are forgotten (they would otherwise come back on every reload)
    const saved: string[] = await page.evaluate(() => JSON.parse(localStorage.getItem("waw.treeExpanded") || "[]"));
    expect(saved.filter((s) => s.includes("storm/gone"))).toEqual([]);
    expect(saved).toContain(k("storm/hidden/inner")); // still remembered for when "hidden" is opened again

    // A burst of changes in one folder reloads that folder (and its parents), not everything that is shown.
    files.length = 0;
    for (let i = 0; i < 20; i++) fs.writeFileSync(path.join(base, "keep", `burst-${i}.md`), `# ${i}\n`);
    await expect(page.getByTestId("tree-file-storm/keep/burst-19.md")).toBeVisible({ timeout: 10000 });
    await page.waitForTimeout(2500);
    expect(new Set(files)).toEqual(new Set(["storm/keep", "storm", ""])); // the changed folder and its ancestors only
    expect(files.length).toBeLessThanOrEqual(9); // folded into a few refreshes, not one per file
  } finally {
    fs.rmSync(base, { recursive: true, force: true });
  }
});

test("file tree ↻: the spinner stops when the server cannot be reached; the earlier listing stays, Retry works", async ({ page }) => {
  await login(page);
  const btn = page.getByTestId("tree-refresh");
  await expect(page.getByTestId("tree-file-README.md")).toBeVisible();
  await page.route("**/api/v1/files**", (route) => route.abort("connectionrefused"));
  // record inside the page whether it spun (a check from the test can come too late on a busy machine)
  await btn.evaluate((el) => {
    (window as any).__spun = false;
    new MutationObserver(() => { if (el.getAttribute("data-spinning") === "true") (window as any).__spun = true; }).observe(el, { attributes: true });
  });
  await btn.click();
  await expect.poll(() => page.evaluate(() => (window as any).__spun)).toBe(true);
  await expect(btn).toHaveAttribute("data-spinning", "false", { timeout: 10000 }); // stops by itself
  await expect(page.getByTestId("tree-error").first()).toContainText("Could not refresh");
  await expect(page.getByTestId("tree-file-README.md")).toBeVisible(); // earlier listing kept
  await page.unroute("**/api/v1/files**");
  await page.getByTestId("tree-retry").first().click();
  await expect(page.getByTestId("tree-error")).toHaveCount(0, { timeout: 10000 });
});

// e2e shard split: the tests from here on pass without the ones above (scripts/test.sh --e2e may run them on a server of their own)
test("document tabs: open several, switch, close (× / middle-click), unsaved-edit guard, remembered across reloads", async ({ page }) => {
  const ws = workspaceDir();
  fs.mkdirSync(path.join(ws, "other"), { recursive: true });
  fs.writeFileSync(path.join(ws, "other", "guide.md"), "# Other guide\n\nA second file with the same name.\n");
  try {
    await login(page);
    // start clean
    await page.evaluate(() => localStorage.removeItem("waw.docTabs"));
    await page.reload();
    for (const x of await page.getByTestId("doc-tab-close").all()) await x.click({ force: true }).catch(() => undefined);
    const tabs = page.getByTestId("doc-tab");
    const tab = (p: string) => page.locator(`[data-testid="doc-tab"][data-path="${p}"]`);
    const h1 = page.getByTestId("markdown-body").locator("h1");
    const open = async (p: string) => {
      await page.getByTestId("tree-refresh").click();
      await expect(page.getByTestId("tree-refresh")).toHaveAttribute("data-spinning", "false");
      const dir = p.includes("/") ? p.slice(0, p.indexOf("/")) : null;
      if (dir) {
        const row = page.getByTestId("tree-root").first().locator(".tree-row.dir", { hasText: dir }).first();
        if ((await row.locator(".chev").textContent()) === "›") await row.locator(".chev").click(); // expand only if collapsed
      }
      await page.getByTestId(`tree-file-${p}`).locator("button.tree-main").click();
    };
    await open("docs/guide.md");
    await expect(h1).toHaveText(/^Guide/);
    await open("README.md");
    await expect(h1).toHaveText("Repo");
    await open("other/guide.md");
    await expect(h1).toHaveText("Other guide");
    await expect(tabs).toHaveCount(3);
    await expect(tab("other/guide.md")).toHaveAttribute("aria-selected", "true");
    // same file name twice: the parent folder tells them apart
    await expect(tab("docs/guide.md").locator(".doc-tab-hint")).toHaveText("docs");
    await expect(tab("other/guide.md").locator(".doc-tab-hint")).toHaveText("other");
    // opening an already open document switches to its tab instead of adding one
    await open("README.md");
    await expect(tabs).toHaveCount(3);
    // a new tab opens right after the current one
    await tab("docs/guide.md").click();
    await expect(h1).toHaveText(/^Guide/);
    fs.writeFileSync(path.join(ws, "docs", "tabs-new.md"), "# New one\n");
    await open("docs/tabs-new.md");
    await expect(h1).toHaveText("New one");
    await expect.poll(() => tabs.evaluateAll((els) => els.map((e) => e.getAttribute("data-path")))).toEqual(["docs/guide.md", "docs/tabs-new.md", "README.md", "other/guide.md"]);
    // switching tabs
    await tab("README.md").click();
    await expect(h1).toHaveText("Repo");
    await expect(tab("README.md")).toHaveAttribute("aria-selected", "true");
    // middle-click closes a background tab; the active one stays
    await tab("docs/tabs-new.md").click({ button: "middle" });
    await expect(tab("docs/tabs-new.md")).toHaveCount(0);
    await expect(h1).toHaveText("Repo");
    // closing the active tab opens its neighbour (the one to the right)
    await tab("README.md").hover();
    await tab("README.md").getByTestId("doc-tab-close").click();
    await expect(h1).toHaveText("Other guide");
    await expect(tab("other/guide.md")).toHaveAttribute("aria-selected", "true");
    // unsaved edits: switching tabs asks first; dismissing keeps you in the editor
    await page.getByTestId("doc-edit").click();
    await page.getByTestId("editor-text").fill("# Other guide\n\nunsaved change\n");
    page.once("dialog", (d) => d.dismiss());
    await tab("docs/guide.md").click();
    await expect(page.getByTestId("editor-text")).toHaveValue(/unsaved change/);
    page.once("dialog", (d) => d.accept());
    await tab("docs/guide.md").click();
    await expect(h1).toHaveText(/^Guide/);
    expect(fs.readFileSync(path.join(ws, "other", "guide.md"), "utf-8")).not.toContain("unsaved change");
    // remembered across reloads, with the same active document
    await page.reload();
    await expect(tabs).toHaveCount(2);
    await expect(tab("docs/guide.md")).toHaveAttribute("aria-selected", "true");
    await expect(h1).toHaveText(/^Guide/);
    // the tab menu (right-click), like VS Code's
    const menu = page.getByTestId("doc-tab-menu");
    await open("README.md");
    await expect.poll(() => tabs.evaluateAll((els) => els.map((e) => e.getAttribute("data-path")))).toEqual(["docs/guide.md", "README.md", "other/guide.md"]);
    await tab("README.md").click({ button: "right" });
    await expect(menu.getByTestId("doc-tab-close-left")).toBeEnabled();
    await menu.getByTestId("doc-tab-close-right").click();
    await expect(menu).toHaveCount(0);
    await expect.poll(() => tabs.evaluateAll((els) => els.map((e) => e.getAttribute("data-path")))).toEqual(["docs/guide.md", "README.md"]);
    await expect(h1).toHaveText("Repo");
    await tab("docs/guide.md").click({ button: "right" });
    await expect(menu.getByTestId("doc-tab-close-left")).toBeDisabled();
    await menu.getByTestId("doc-tab-close-others").click(); // the active one goes: the right-clicked tab is shown
    await expect(tabs).toHaveCount(1);
    await expect(tab("docs/guide.md")).toHaveAttribute("aria-selected", "true");
    await expect(h1).toHaveText(/^Guide/);
    await tab("docs/guide.md").click({ button: "right" });
    await expect(menu.getByTestId("doc-tab-close-others")).toBeDisabled();
    await page.keyboard.press("Escape");
    await expect(menu).toHaveCount(0);
    await open("README.md");
    await tab("README.md").click({ button: "right" });
    await menu.getByTestId("doc-tab-close-all").click();
    await expect(tabs).toHaveCount(0);
    await expect(page.getByText("Open a Markdown file")).toBeVisible();
    await open("docs/guide.md");
    await open("other/guide.md");
    await expect(tabs).toHaveCount(2);
    // closing the last tab shows the start page, and it stays closed after a reload
    await tab("other/guide.md").click({ button: "middle" });
    await expect(tabs).toHaveCount(1); // the strip re-renders: a × clicked meanwhile may miss
    await tab("docs/guide.md").getByTestId("doc-tab-close").click();
    await expect(tabs).toHaveCount(0);
    await expect(page.getByText("Open a Markdown file")).toBeVisible();
    await page.reload();
    await expect(page.getByText("Open a Markdown file")).toBeVisible();
    await expect(tabs).toHaveCount(0);
  } finally {
    fs.rmSync(path.join(ws, "other"), { recursive: true, force: true });
    fs.rmSync(path.join(ws, "docs", "tabs-new.md"), { force: true });
  }
});

test("file tree: ↻ on a folder refreshes just that folder (and what is open inside it); expanding re-fetches", async ({ page }) => {
  const ws = workspaceDir();
  const base = path.join(ws, "solo");
  fs.mkdirSync(path.join(base, "a", "inner"), { recursive: true });
  fs.mkdirSync(path.join(base, "b"), { recursive: true });
  fs.writeFileSync(path.join(base, "a", "inner", "x.md"), "# x\n");
  fs.writeFileSync(path.join(base, "b", "y.md"), "# y\n");
  const files: string[] = [];
  page.on("request", (r) => {
    const u = new URL(r.url());
    if (u.pathname === "/api/v1/files") files.push(u.searchParams.get("path") ?? "");
  });
  try {
    await login(page);
    await page.getByTestId("tree-refresh").click();
    await expect(page.getByTestId("tree-refresh")).toHaveAttribute("data-spinning", "false");
    const root = page.getByTestId("tree-root").first();
    const row = (name: string) => root.locator(".tree-row.dir", { has: page.locator(".name", { hasText: new RegExp(`^${name}$`) }) }).first();
    const expand = async (name: string) => {
      if ((await row(name).locator(".chev").textContent()) === "›") await row(name).locator("button.tree-main .chev").click(); // (the chevron: the hover buttons lie over the row's end)
    };
    await expand("solo");
    await expand("a");
    await expand("inner");
    await expand("b");
    await expect(page.getByTestId("tree-file-solo/a/inner/x.md")).toBeVisible();
    await expect(page.getByTestId("tree-file-solo/b/y.md")).toBeVisible();
    await page.waitForTimeout(1500); // let watcher events from the setup settle

    // ↻ on "a": reloads solo/a and the open solo/a/inner, nothing else
    files.length = 0;
    await row("a").hover();
    const btn = page.getByTestId("tree-refresh-solo/a");
    await btn.click();
    await expect(btn).toHaveAttribute("data-spinning", "false", { timeout: 10000 });
    expect(files).toContain("solo/a");
    expect(files).toContain("solo/a/inner");
    expect(files.filter((p) => p === "" || p === "solo" || p.startsWith("solo/b"))).toEqual([]);

    // ↻ on the root folder: everything that is open in it
    files.length = 0;
    await root.locator(".tree-root").hover();
    await page.getByTestId("tree-refresh-root").click();
    await expect(page.getByTestId("tree-refresh-root")).toHaveAttribute("data-spinning", "false", { timeout: 10000 });
    for (const p of ["", "solo", "solo/a", "solo/a/inner", "solo/b"]) expect(files).toContain(p);

    // a collapsed folder is not followed by change events; expanding it fetches it again
    await row("b").locator("button.tree-main .chev").click(); // collapse
    await expect(page.getByTestId("tree-file-solo/b/y.md")).toHaveCount(0);
    fs.writeFileSync(path.join(base, "b", "added-while-collapsed.md"), "# z\n");
    await page.waitForTimeout(1500);
    await row("b").locator("button.tree-main .chev").click(); // expand
    await expect(page.getByTestId("tree-file-solo/b/added-while-collapsed.md")).toBeVisible({ timeout: 5000 });
  } finally {
    fs.rmSync(base, { recursive: true, force: true });
  }
});

test("startup: no FILE_NOT_FOUND from stale remembered documents (old folder-less entry, deleted file)", async ({ page }) => {
  const ws = workspaceDir();
  fs.writeFileSync(path.join(ws, "docs", "soon-gone.md"), "# Soon gone\n");
  await login(page);
  const wsId = await page.getByTestId("tree-root").first().getAttribute("data-ws");
  await page.evaluate(({ id }) => {
    // what an old build left behind: a path without a folder (from another wiki), and documents since deleted
    localStorage.setItem("waw.lastPath", "wiki/concepts/only-in-another-wiki.md");
    localStorage.setItem(`waw.lastPath.${id}`, "docs/soon-gone.md");
    localStorage.setItem(`waw.docTabs.${localStorage.getItem("waw.namedWorkspace") ?? ""}`, JSON.stringify([{ ws: id, path: "docs/soon-gone.md" }, { ws: id, path: "README.md" }]));
  }, { id: wsId });
  fs.unlinkSync(path.join(ws, "docs", "soon-gone.md"));
  const opened: string[] = [];
  page.on("request", (r) => {
    const u = new URL(r.url());
    if (u.pathname === "/api/v1/documents/open") opened.push(u.searchParams.get("path") ?? "");
  });
  await page.reload();
  // falls back to the folder's other open tab, quietly
  await expect(page.getByTestId("markdown-body").locator("h1")).toHaveText("Repo", { timeout: 10000 });
  await expect(page.locator(".banner.warn", { hasText: "FILE_NOT_FOUND" })).toHaveCount(0);
  expect(opened).not.toContain("wiki/concepts/only-in-another-wiki.md"); // the folder-less entry is never used
  await expect(page.locator('[data-testid="doc-tab"][data-path="docs/soon-gone.md"]')).toHaveCount(0); // dropped
  expect(await page.evaluate(() => localStorage.getItem("waw.lastPath"))).toBeNull();
  // nothing left to restore: the start page, still no error
  await page.evaluate(({ id }) => {
    localStorage.setItem(`waw.lastPath.${id}`, "docs/also-gone.md");
    localStorage.setItem(`waw.docTabs.${localStorage.getItem("waw.namedWorkspace") ?? ""}`, "[]");
  }, { id: wsId });
  await page.reload();
  await expect(page.getByText("Open a Markdown file")).toBeVisible({ timeout: 10000 });
  await expect(page.locator(".banner.warn", { hasText: "FILE_NOT_FOUND" })).toHaveCount(0);
});

test("site icon: favicon (SVG + ICO), apple-touch icon and manifest are served", async ({ page, request }) => {
  await page.goto("/");
  await expect(page.locator('link[rel="icon"][type="image/svg+xml"]')).toHaveAttribute("href", "/favicon.svg");
  for (const [u, type] of [["/favicon.svg", "image/svg+xml"], ["/favicon.ico", "image/"], ["/apple-touch-icon.png", "image/png"], ["/icon-512.png", "image/png"], ["/manifest.webmanifest", "application/manifest+json"]]) {
    const r = await request.get(u);
    expect(r.status(), u).toBe(200);
    expect(r.headers()["content-type"], u).toContain(type); // not the app page served as a fallback
  }
  const m = await (await request.get("/manifest.webmanifest")).json();
  expect(m.icons.length).toBeGreaterThan(1);
});

test("Office layout view: a .pptx opens in its original layout (LibreOffice → PDF); Text and Ask switch to the text", async ({ page }) => {
  const cp = require("child_process") as typeof import("child_process");
  test.skip(!hasSoffice(), "LibreOffice not installed");
  await login(page);
  const ws = workspaceDir();
  const py = path.resolve(__dirname, "../../.venv/bin/python");
  cp.execFileSync(py, ["-c", `
from pptx import Presentation
prs = Presentation()
s = prs.slides.add_slide(prs.slide_layouts[1])
s.shapes.title.text = "Layout deck"
s.placeholders[1].text_frame.text = "Rendered by LibreOffice"
prs.save(${JSON.stringify(path.join(ws, "docs", "layout-deck.pptx"))})
`]);
  try {
    await page.getByTestId("tree-refresh").click();
    const dir = page.getByTestId("tree-root").first().locator(".tree-row.dir", { hasText: "docs" }).first();
    if ((await page.getByTestId("tree-file-docs/layout-deck.pptx").count()) === 0) await dir.locator(".chev").click();
    await page.getByTestId("tree-file-docs/layout-deck.pptx").locator("button.tree-main").click();
    const view = page.getByTestId("office-view");
    await expect(page.getByTestId("office-view-layout")).toHaveAttribute("aria-selected", "true"); // default
    await expect(view).toHaveAttribute("data-state", "ready", { timeout: 60000 });
    // the in-page viewer (PDF.js) loads the rendered PDF and draws its slides
    const viewer = page.getByTestId("office-pdf");
    await expect(viewer).toHaveAttribute("data-pages", "1", { timeout: 30000 });
    await expect(viewer.locator('[data-page="1"]')).toHaveAttribute("data-rendered", "true", { timeout: 15000 });
    await expect(viewer.locator(".textLayer")).toContainText("Layout deck"); // selectable text of the slide
    const pdf = await page.request.get(`/api/v1/office/pdf?path=${encodeURIComponent("docs/layout-deck.pptx")}`);
    expect(pdf.status()).toBe(200);
    expect(pdf.headers()["content-type"]).toBe("application/pdf");
    expect((await pdf.body()).subarray(0, 4).toString()).toBe("%PDF");
    await expect(page.getByTestId("markdown-body")).toBeHidden();
    // Ask in the layout view: passages are picked in the text view
    await page.getByTestId("ask-current-selection").click();
    await expect(page.getByTestId("office-view-text")).toHaveAttribute("aria-selected", "true");
    await expect(page.getByTestId("office-text-hint")).toBeVisible();
    await expect(page.getByTestId("markdown-body").locator("h2").first()).toHaveText("Slide 1: Layout deck");
    // the choice is remembered; Layout brings the original back (cached: ready at once)
    await page.getByTestId("office-view-layout").click();
    await expect(view).toHaveAttribute("data-state", "ready", { timeout: 5000 });
  } finally {
    fs.rmSync(path.join(ws, "docs", "layout-deck.pptx"), { force: true });
  }
});

test("Visio: a .vsdx has a text view (pages and shape text) for asking about a passage", async ({ page }) => {
  await login(page);
  const ws = workspaceDir();
  const cp = require("child_process") as typeof import("child_process");
  const py = path.resolve(__dirname, "../../.venv/bin/python");
  cp.execFileSync(py, ["-c", `
import sys; sys.path.insert(0, ${JSON.stringify(path.resolve(__dirname, "../backend"))})
from pathlib import Path
from test_office import make_vsdx
make_vsdx(Path(${JSON.stringify(path.join(ws, "docs", "flow.vsdx"))}))
`]);
  try {
    await page.getByTestId("tree-refresh").click();
    const dir = page.getByTestId("tree-root").first().locator(".tree-row.dir", { hasText: "docs" }).first();
    if ((await page.getByTestId("tree-file-docs/flow.vsdx").count()) === 0) await dir.locator(".chev").click();
    await expect(page.getByTestId("tree-file-docs/flow.vsdx")).toHaveAttribute("data-kind", "diagram");
    await page.getByTestId("tree-file-docs/flow.vsdx").locator("button.tree-main").click();
    await expect(page.locator(".doc-meta .chip").first()).toHaveText("VISIO");
    await page.getByTestId("office-view-text").click();
    const body = page.getByTestId("markdown-body");
    await expect(body.locator("h2")).toHaveText(["Page 1: Overview", "Page 2: Details"]);
    if ((await page.getByTestId("reader-mode-discuss").getAttribute("aria-selected")) !== "true") await page.getByTestId("reader-mode-discuss").click();
    await selectText(page, "Grouped A");
    await expect(page.getByTestId("selection-quote")).toHaveText("Grouped A");
  } finally {
    fs.rmSync(path.join(ws, "docs", "flow.vsdx"), { force: true });
  }
});

test("file tree: New file opens it in the editor, New folder, errors shown inline", async ({ page }) => {
  await login(page);
  const ws = workspaceDir();
  try {
    const root = page.getByTestId("tree-root").first();
    await root.locator(".tree-root").hover();
    await page.getByTestId("tree-new-file-root").click();
    const name = page.getByTestId("tree-new-name");
    await name.fill("drafts/idea.md"); // missing folders are created
    await name.press("Enter");
    await expect(page.getByTestId("editor-text")).toHaveValue("# idea\n", { timeout: 10000 }); // straight into the editor
    expect(fs.readFileSync(path.join(ws, "drafts", "idea.md"), "utf-8")).toBe("# idea\n");
    await expect(page.getByTestId("tree-file-drafts/idea.md")).toBeVisible();
    await expect(page.locator('[data-testid="doc-tab"][data-path="drafts/idea.md"]')).toHaveAttribute("aria-selected", "true");
    await page.keyboard.press("Escape"); // leave the editor
    // New folder inside a folder
    const row = root.locator(".tree-row.dir", { hasText: "drafts" }).first();
    await row.hover();
    await page.getByTestId("tree-new-dir-drafts").click();
    await page.getByTestId("tree-new-name").fill("assets");
    await page.getByTestId("tree-new-name").press("Enter");
    await expect.poll(() => fs.existsSync(path.join(ws, "drafts", "assets"))).toBe(true);
    await expect(root.locator(".tree-row.dir", { hasText: "assets" })).toBeVisible();
    // an existing name: the error shows under the box, nothing is overwritten
    await row.hover();
    await page.getByTestId("tree-new-file-drafts").click();
    await expect(page.getByTestId("tree-new-name")).toBeFocused();
    await page.getByTestId("tree-new-name").fill("idea.md");
    await page.getByTestId("tree-new-name").press("Enter");
    await expect(page.getByTestId("tree-new-error")).toContainText("already exists");
    await page.getByTestId("tree-new-name").press("Escape");
    await expect(page.getByTestId("tree-new")).toHaveCount(0);
    expect(fs.readFileSync(path.join(ws, "drafts", "idea.md"), "utf-8")).toBe("# idea\n");
  } finally {
    fs.rmSync(path.join(ws, "drafts"), { recursive: true, force: true });
  }
});

test("folder picker: New folder creates a directory (with git init) on the server and selects it", async ({ page }) => {
  await login(page);
  const parent = path.dirname(workspaceDir());
  const target = path.join(parent, "fresh-wiki");
  fs.rmSync(target, { recursive: true, force: true });
  try {
    await page.getByTestId("tree-add-folder").click();
    await page.getByTestId("add-folder-path").fill(parent);
    await page.getByTestId("add-folder-path").press("Enter");
    await expect(page.getByTestId("add-folder-selected")).toContainText(parent);
    await page.getByTestId("add-folder-newdir").click();
    await page.getByTestId("add-folder-newdir-name").fill("fresh-wiki");
    await page.getByTestId("add-folder-newdir-create").click();
    await expect(page.getByTestId("add-folder-selected")).toContainText(target);
    await expect(page.getByTestId("add-folder-selected")).toContainText("· Git repository");
    expect(fs.existsSync(path.join(target, ".git"))).toBe(true);
    await page.locator(".modal-head .icon-btn").click();
  } finally {
    fs.rmSync(target, { recursive: true, force: true });
  }
});

test("named workspaces: create one (its own folders, tabs, terminals), switch back, rename, delete", async ({ page }) => {
  await login(page);
  const parent = path.dirname(workspaceDir());
  const other = path.join(parent, "ws-only-wiki");
  fs.rmSync(other, { recursive: true, force: true });
  fs.mkdirSync(other, { recursive: true });
  fs.writeFileSync(path.join(other, "only.md"), "# Only here\n");
  const menu = page.getByTestId("ws-menu");
  try {
    await expect(menu).toContainText("Default");
    const defaultTerminals = await (await page.request.get("/api/v1/terminals")).json();
    // New workspace: name + first folder
    await menu.click();
    await page.getByTestId("ws-menu-new").click();
    await page.getByTestId("new-workspace-name").fill("Side project");
    await page.getByTestId("add-folder-path").fill(other);
    await page.getByTestId("add-folder-path").press("Enter");
    await expect(page.getByTestId("add-folder-selected")).toContainText(other);
    await page.getByTestId("new-workspace-submit").click();
    // the page reloads into the new workspace: only its folder, no terminals, no tabs from Default
    await expect(menu).toContainText("Side project", { timeout: 15000 });
    await expect(page.getByTestId("tree-root")).toHaveCount(1);
    await expect(page.getByTestId("tree-file-only.md")).toBeVisible();
    expect((await (await page.request.get("/api/v1/terminals")).json()).terminals).toEqual([]);
    await expect(page.getByTestId("doc-tab")).toHaveCount(0);
    await page.getByTestId("tree-file-only.md").locator("button.tree-main").click();
    await expect(page.locator('[data-testid="doc-tab"][data-path="only.md"]')).toBeVisible();
    // back to Default: its folders, terminals and tabs come back; this workspace's tab stays with it
    await menu.click();
    await page.locator('[data-testid="ws-menu-item"][data-name="Default"] .ws-menu-main').click();
    await expect(menu).toContainText("Default", { timeout: 15000 });
    await expect(page.getByTestId("tree-file-docs/guide.md").or(page.locator(".tree-row.dir", { hasText: "docs" })).first()).toBeVisible();
    await expect(page.locator('[data-testid="doc-tab"][data-path="only.md"]')).toHaveCount(0);
    expect((await (await page.request.get("/api/v1/terminals")).json()).terminals.length).toBe(defaultTerminals.terminals.length);
    // rename and delete it from the menu
    await menu.click();
    page.once("dialog", (d) => d.accept("Side project 2"));
    await page.locator('[data-testid="ws-menu-item"][data-name="Side project"] [data-testid="ws-menu-rename"]').click();
    await expect(page.locator('[data-testid="ws-menu-item"][data-name="Side project 2"]')).toBeVisible();
    await page.locator('[data-testid="ws-menu-item"][data-name="Side project 2"] [data-testid="ws-menu-delete"]').click();
    await page.getByTestId("confirm-ok").click();
    await expect(page.getByTestId("ws-menu-item")).toHaveCount(1);
  } finally {
    // leave the shared test server in Default for the other tests
    const named = await (await page.request.get("/api/v1/named-workspaces")).json();
    const def = named.workspaces.find((w: any) => w.is_default);
    if (named.current !== def.id) await page.evaluate(async (id) => {
      const csrf = (await (await fetch("/api/v1/bootstrap")).json()).csrf_token;
      await fetch(`/api/v1/named-workspaces/${id}/open`, { method: "POST", headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" }, body: "{}" });
    }, def.id);
    fs.rmSync(other, { recursive: true, force: true });
  }
});

// e2e shard split: the tests from here on pass without the ones above (scripts/test.sh --e2e may run them on a server of their own)
test("discussions: ask about the whole document (Markdown and PDF), not only a selection", async ({ page }) => {
  await login(page);
  const ws = workspaceDir();
  fs.writeFileSync(path.join(ws, "docs", "whole.pdf"), "%PDF-1.4\n%%EOF\n");
  try {
    await openGuide(page);
    await page.getByTestId("ask-whole-document").click();
    await expect(page.getByTestId("selection-whole")).toBeVisible();
    await expect(page.getByTestId("selection-quote")).toHaveCount(0);
    await page.getByTestId("selection-question").fill("Summarize this page");
    await page.getByTestId("selection-send").click();
    if ((await page.getByTestId("mode-individual").count()) > 0) await page.getByTestId("mode-individual").click();
    await expect(page.locator('[data-testid="message-agent"][data-status="completed"]').last()).toContainText("Summarize this page", { timeout: 20000 });
    await expect(page.getByTestId("thread-whole-document")).toBeVisible();
    await expect(page.locator("mark.waw-hl.thread", { hasText: "Summarize" })).toHaveCount(0); // nothing highlighted for it
    // the selection button is still there for passages
    await expect(page.getByTestId("ask-current-selection")).toBeVisible();
    // PDFs: the same, which failed before ("invalid anchor")
    await page.getByTestId("tree-refresh").click();
    await expect(page.getByTestId("tree-refresh")).toHaveAttribute("data-spinning", "false");
    await page.getByTestId("tree-file-docs/whole.pdf").locator("button.tree-main").click();
    await expect(page.getByTestId("pdf-view")).toBeVisible(); // the PDF is open before asking about it
    await expect(page.getByTestId("ask-whole-document")).toHaveText("Ask about this PDF");
    await page.getByTestId("ask-whole-document").click();
    await page.getByTestId("selection-question").fill("What is in this PDF?");
    await page.getByTestId("selection-send").click();
    await expect(page.locator('[data-testid="message-agent"][data-status="completed"]').last()).toContainText("What is in this PDF?", { timeout: 20000 });
    await expect(page.getByTestId("thread-whole-document")).toBeVisible();
  } finally {
    fs.rmSync(path.join(ws, "docs", "whole.pdf"), { force: true });
  }
});

/** The queue's Filters (source, drafts, approved, cc'd by bot, agent reviewed, levels, sort) are folded by default. */
async function openReviewFilters(page: Page) {
  const button = page.getByTestId("reviews-filters-toggle");
  await expect(button).toBeVisible();
  if ((await button.getAttribute("aria-expanded")) !== "true") await button.click();
  await expect(page.getByTestId("reviews-filter-box")).toBeVisible();
}

async function signOut(page: Page) {
  await page.getByTestId("account-menu").click();
  await page.getByTestId("sign-out").click();
  // signed out once the app left (after POST /auth/logout): a goto right away could cancel the logout request
  await expect(page.getByTestId("account-menu")).toHaveCount(0, { timeout: 15000 });
}

/** First "Continue with GitHub" on the login page sets it up (app manifest flow against the fake GitHub) and signs in. */
async function ensureGithubSignIn(page: Page) {
  await page.goto("/");
  const opts = await (await page.request.get("/api/v1/auth/options")).json();
  if (!opts.github_setup) return;
  await expect(page.getByTestId("login-github")).toHaveAttribute("href", "/api/v1/auth/github/setup/begin");
  await page.getByTestId("login-github").click(); // GitHub: "Create GitHub App" → "Authorize" → back, signed in
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  await expect(page.getByTestId("account-menu")).toContainText("e2e-user");
  await page.getByTestId("account-menu").click();
  await expect(page.getByTestId("github-setup-status")).toContainText("on for e2e-user");
  await page.getByTestId("sign-out").click();
  await expect(page.getByTestId("login-github")).toHaveAttribute("href", "/api/v1/auth/github/start");
}

test("login page: Sign in with GitHub (allowed account), refused account and cancel are explained", async ({ page, context }) => {
  await ensureGithubSignIn(page);
  await page.goto("/");
  await expect(page.getByTestId("login-github")).toBeVisible();
  await expect(page.getByTestId("login-token")).toBeVisible(); // the token stays available
  // an account that is not allowed
  await context.addCookies([{ name: "fake_gh_user", value: "someone-else", url: `http://127.0.0.1:${E2E_PORT}` }]);
  await page.getByTestId("login-github").click();
  await expect(page.locator(".login-card [role=alert]")).toContainText("not allowed");
  expect(page.url()).not.toContain("login_error"); // address bar cleaned
  // cancelled on GitHub
  await context.addCookies([{ name: "fake_gh_cancel", value: "1", url: `http://127.0.0.1:${E2E_PORT}` }]);
  await page.getByTestId("login-github").click();
  await expect(page.locator(".login-card [role=alert]")).toContainText("cancelled");
  // the allowed account: straight into the app, named on the Sign out button
  await context.clearCookies();
  await page.getByTestId("login-github").click();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  await expect(page.getByTestId("account-menu")).toContainText("e2e-user");
  await signOut(page);
  await expect(page.getByTestId("login-github")).toBeVisible();
});

test("login page: Continue with Google (verified, allowed email); other accounts are refused", async ({ page, context }) => {
  await ensureGithubSignIn(page);
  await page.goto("/");
  await expect(page.getByTestId("login-google")).toHaveText("Continue with Google");
  await expect(page.getByTestId("login-github")).toHaveText("Continue with GitHub");
  await context.addCookies([{ name: "fake_google_user", value: "stranger@example.com", url: `http://127.0.0.1:${E2E_PORT}` }]);
  await page.getByTestId("login-google").click();
  await expect(page.locator(".login-card [role=alert]")).toContainText("Google account is not allowed");
  await context.clearCookies();
  await page.getByTestId("login-google").click();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  await expect(page.getByTestId("account-menu")).toContainText("e2e@example.com");
  await signOut(page);
  await expect(page.getByTestId("login-google")).toBeVisible();
});

test("ask directly in the discussion panel about the open document, incl. an image", async ({ page }) => {
  await login(page);
  const ws = workspaceDir();
  const png = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==", "base64");
  fs.writeFileSync(path.join(ws, "docs", "pixel.png"), png);
  try {
    await page.getByTestId("tree-refresh").click();
    await expect(page.getByTestId("tree-refresh")).toHaveAttribute("data-spinning", "false");
    const dir = page.getByTestId("tree-root").first().locator(".tree-row.dir", { hasText: "docs" }).first();
    if ((await page.getByTestId("tree-file-docs/pixel.png").count()) === 0) await dir.locator(".chev").click();
    await expect(page.getByTestId("tree-file-docs/pixel.png")).toHaveAttribute("data-kind", "image");
    await page.getByTestId("tree-file-docs/pixel.png").locator("button.tree-main").click();
    // the image is shown, and loads
    const img = page.getByTestId("image-view-img");
    await expect(img).toBeVisible();
    await expect.poll(() => img.evaluate((el: HTMLImageElement) => el.complete && el.naturalWidth)).toBe(1);
    await expect(page.locator(".doc-meta .chip").first()).toHaveText("PNG");
    await expect(page.getByTestId("ask-whole-document")).toHaveText("Ask about this image");
    // ask straight from the panel (Individual mode)
    if ((await page.getByTestId("mode-individual").getAttribute("aria-selected")) !== "true") await page.getByTestId("mode-individual").click();
    if ((await page.getByTestId("thread-back").count()) > 0) await page.getByTestId("thread-back").click();
    const input = page.getByTestId("ask-document-input");
    await expect(input).toHaveAttribute("placeholder", /Ask about this image/);
    await input.fill("What colour is this pixel?");
    await input.press("Enter");
    await expect(page.locator('[data-testid="message-agent"][data-status="completed"]').last()).toContainText("What colour is this pixel?", { timeout: 20000 });
    await expect(page.getByTestId("thread-whole-document")).toBeVisible();
    // from an open discussion: "＋ New question" goes to the box, ready to type
    await page.getByTestId("new-doc-question").click();
    await expect(page.getByTestId("ask-document-input")).toBeFocused();
    // Flat mode has the same box
    await page.getByTestId("mode-flat").click();
    await expect(page.getByTestId("ask-document-input")).toBeVisible();
    await page.getByTestId("mode-individual").click();
  } finally {
    fs.rmSync(path.join(ws, "docs", "pixel.png"), { force: true });
  }
});

/** Select the text of the PDF.js text layer that contains `needle` (first page that has it). */
async function selectPdfText(page: Page, needle: string) {
  const layer = page.locator(".textLayer", { hasText: needle }).first();
  await expect(layer).toBeVisible({ timeout: 15000 });
  const span = layer.locator("span", { hasText: needle }).first();
  await span.evaluate((el, n) => {
    const t = el.firstChild!;
    const i = (t.textContent ?? "").indexOf(n);
    const r = document.createRange();
    r.setStart(t, i);
    r.setEnd(t, i + n.length);
    const s = window.getSelection()!;
    s.removeAllRanges();
    s.addRange(r);
  }, needle);
  const b = (await span.boundingBox())!;
  await page.mouse.move(b.x + 5, b.y + b.height / 2);
  await page.mouse.up(); // the viewer reacts to mouseup
  await span.dispatchEvent("mouseup", { bubbles: true, clientX: b.x + 5, clientY: b.y + b.height / 2 });
}

test("PDF (PDF.js): ask about selected text, a whole page, an area — pictures go with the question", async ({ page }) => {
  await login(page);
  const ws = workspaceDir();
  const cp = require("child_process") as typeof import("child_process");
  const py = path.resolve(__dirname, "../../.venv/bin/python");
  const pdf = path.join(ws, "docs", "spec.pdf");
  cp.execFileSync(py, [path.resolve(__dirname, "../fixtures/make_pdf.py"), pdf, "Rasterizer throughput is two quads", "Second page about caches"]);
  try {
    await page.getByTestId("tree-refresh").click();
    await expect(page.getByTestId("tree-refresh")).toHaveAttribute("data-spinning", "false");
    const dir = page.getByTestId("tree-root").first().locator(".tree-row.dir", { hasText: "docs" }).first();
    if ((await page.getByTestId("tree-file-docs/spec.pdf").count()) === 0) await dir.locator(".chev").click();
    await page.getByTestId("tree-file-docs/spec.pdf").locator("button.tree-main").click();
    const viewer = page.getByTestId("pdfjs-view");
    await expect(viewer).toHaveAttribute("data-pages", "2", { timeout: 20000 });
    if ((await page.getByTestId("mode-individual").count()) > 0) await page.getByTestId("mode-individual").click();
    // 1) selected text on page 1
    await selectPdfText(page, "throughput");
    await page.getByTestId("pdfjs-ask-selection").click();
    await expect(page.locator(".sel-head")).toContainText("Ask about the selected text (page 1)");
    await expect(page.getByTestId("selection-quote")).toHaveText("throughput");
    await page.getByTestId("selection-question").fill("What is meant here?");
    await page.getByTestId("selection-send").click();
    await expect(page.locator('[data-testid="message-agent"][data-status="completed"]').last()).toContainText("What is meant here?", { timeout: 20000 });
    await expect(page.getByTestId("thread-target")).toContainText("Page 1");
    // 2) the whole page 2, as a picture
    const p2 = viewer.locator('[data-page="2"]');
    await p2.scrollIntoViewIfNeeded();
    await expect(p2).toHaveAttribute("data-rendered", "true", { timeout: 15000 });
    await p2.getByTestId("pdfjs-ask-page").click();
    await expect(page.locator(".sel-head")).toContainText("Ask about page 2");
    await expect(page.getByTestId("selection-image")).toBeVisible();
    await page.getByTestId("selection-question").fill("Summarize this page");
    await page.getByTestId("selection-send").click();
    await expect(page.locator('[data-testid="message-agent"][data-status="completed"]').last()).toContainText("Summarize this page", { timeout: 20000 });
    const thumb = page.getByTestId("thread-attachment");
    await expect.poll(() => thumb.evaluate((el: HTMLImageElement) => el.complete && el.naturalWidth > 100)).toBe(true);
    await expect(p2.getByTestId("pdfjs-page-threads")).toHaveText("1 discussion"); // the page shows its discussion
    // 3) an area of page 1
    const p1 = viewer.locator('[data-page="1"]');
    await p1.evaluate((el) => el.scrollIntoView({ block: "start" }));
    await p1.getByTestId("pdfjs-select-area").click();
    const area = p1.getByTestId("pdfjs-area");
    const b = (await area.boundingBox())!;
    await page.mouse.move(b.x + b.width * 0.1, b.y + b.height * 0.05);
    await page.mouse.down();
    await page.mouse.move(b.x + b.width * 0.6, b.y + b.height * 0.2, { steps: 5 });
    await page.mouse.up();
    await expect(page.locator(".sel-head")).toContainText("Ask about an area of page 1");
    await expect(page.getByTestId("selection-image")).toBeVisible();
    await page.getByTestId("selection-question").fill("What is this figure?");
    await page.getByTestId("selection-send").click();
    await expect(page.locator('[data-testid="message-agent"][data-status="completed"]').last()).toContainText("What is this figure?", { timeout: 20000 });
    await expect(page.getByTestId("thread-target")).toContainText("Area of page 1");
    // 4) scrolled into the middle of a page, its Ask / Select area stay at the top of the view
    const pages = viewer.locator(".pdfjs-pages");
    await p1.evaluate((el) => {
      const box = el.closest(".pdfjs-pages")!;
      box.scrollTop += el.getBoundingClientRect().top - box.getBoundingClientRect().top + el.getBoundingClientRect().height * 0.4;
    });
    const top = (await pages.boundingBox())!.y;
    const ask = (await p1.getByTestId("pdfjs-ask-page").boundingBox())!;
    expect(ask.y).toBeGreaterThanOrEqual(top - 1);
    expect(ask.y).toBeLessThan(top + 40);
    // an area dragged past the bottom of the view: the view scrolls and the area goes on
    await p1.getByTestId("pdfjs-select-area").click();
    const vb = (await pages.boundingBox())!;
    const st0 = await pages.evaluate((b) => b.scrollTop);
    await page.mouse.move(vb.x + vb.width / 2 - 50, vb.y + 80);
    await page.mouse.down();
    await page.mouse.move(vb.x + vb.width / 2 + 50, vb.y + vb.height - 10, { steps: 5 });
    await expect.poll(() => pages.evaluate((b) => b.scrollTop)).toBeGreaterThan(st0 + 40);
    await page.mouse.up();
    await expect(page.locator(".sel-head")).toContainText("Ask about an area of page");
  } finally {
    fs.rmSync(pdf, { force: true });
  }
});

test("PowerPoint: ask about a slide or a picture (text view) and about a slide in its original layout", async ({ page }) => {
  await login(page);
  const ws = workspaceDir();
  const cp = require("child_process") as typeof import("child_process");
  const py = path.resolve(__dirname, "../../.venv/bin/python");
  const png = path.join(ws, "docs", "chart-src.png");
  fs.writeFileSync(png, Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAEklEQVR42mP4z8CAFTGMSgwqAABdHcf5TJ11gwAAAABJRU5ErkJggg==", "base64"));
  const deck = path.join(ws, "docs", "pics.pptx");
  cp.execFileSync(py, ["-c", `
from pptx import Presentation
from pptx.util import Inches
prs = Presentation()
s = prs.slides.add_slide(prs.slide_layouts[5]); s.shapes.title.text = "Quarterly chart"
s.shapes.add_picture(${JSON.stringify(png)}, Inches(2), Inches(2), Inches(3), Inches(3))
s2 = prs.slides.add_slide(prs.slide_layouts[1]); s2.shapes.title.text = "Plan"; s2.placeholders[1].text_frame.text = "Ship it"
prs.save(${JSON.stringify(deck)})
`]);
  try {
    await page.getByTestId("tree-refresh").click();
    await expect(page.getByTestId("tree-refresh")).toHaveAttribute("data-spinning", "false");
    const dir = page.getByTestId("tree-root").first().locator(".tree-row.dir", { hasText: "docs" }).first();
    if ((await page.getByTestId("tree-file-docs/pics.pptx").count()) === 0) await dir.locator(".chev").click();
    await page.getByTestId("tree-file-docs/pics.pptx").locator("button.tree-main").click();
    if ((await page.getByTestId("mode-individual").count()) > 0) await page.getByTestId("mode-individual").click();
    if (hasSoffice()) {
      // Layout: the rendered slides, with a per-slide question
      await page.getByTestId("office-view-layout").click();
      const viewer = page.getByTestId("office-pdf");
      await expect(viewer).toHaveAttribute("data-pages", "2", { timeout: 60000 });
      const s2 = viewer.locator('[data-page="2"]');
      await s2.scrollIntoViewIfNeeded();
      await expect(s2).toHaveAttribute("data-rendered", "true", { timeout: 15000 });
      await expect(s2.getByTestId("pdfjs-ask-page")).toHaveText("Ask about this slide");
      await s2.getByTestId("pdfjs-ask-page").click();
      await expect(page.locator(".sel-head")).toContainText("Ask about slide 2");
      await page.getByTestId("selection-question").fill("Is this plan realistic?");
      await page.getByTestId("selection-send").click();
      await expect(page.locator('[data-testid="message-agent"][data-status="completed"]').last()).toContainText("Is this plan realistic?", { timeout: 20000 });
      await expect(page.getByTestId("thread-target")).toContainText("Slide 2");
    }
    // Text view: a whole slide (anchored on its text) and a picture
    await page.getByTestId("office-view-text").click();
    const body = page.getByTestId("markdown-body");
    await body.locator("section.slide").first().locator("h2").hover();
    await page.getByTestId("ask-slide").click();
    await expect(page.getByTestId("selection-quote")).toContainText("Slide 1: Quarterly chart");
    await page.locator(".sheet-backdrop").click({ position: { x: 5, y: 5 } });
    await body.locator("section.slide img").first().hover();
    await page.getByTestId("ask-image").click();
    await expect(page.locator(".sel-head")).toContainText("Ask about this image (slide 1)");
    await expect(page.getByTestId("selection-image")).toBeVisible();
    await page.getByTestId("selection-question").fill("What does the chart show?");
    await page.getByTestId("selection-send").click();
    await expect(page.locator('[data-testid="message-agent"][data-status="completed"]').last()).toContainText("What does the chart show?", { timeout: 20000 });
    await expect(page.getByTestId("thread-target")).toContainText("Image");
  } finally {
    fs.rmSync(deck, { force: true });
    fs.rmSync(png, { force: true });
  }
});

test("GitHub review hub: only the owner's GitHub sign-in sees it; queue grouped by repo, drafts, filter, sort", async ({ page }) => {
  // token login: no activity bar, the queue is refused
  await login(page);
  await expect(page.getByTestId("activity-reviews")).toHaveCount(0);
  expect((await page.request.get("/api/v1/github/reviews")).status()).toBe(403);
  await signOut(page);
  // the owner (gh account) signed in with GitHub
  await ensureGithubSignIn(page);
  await page.goto("/");
  await page.getByTestId("login-github").click();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  await expect(page.getByTestId("activity-reviews-badge")).toHaveText("4", { timeout: 15000 }); // 5 PRs, 1 draft
  await page.getByTestId("activity-reviews").click();
  const panel = page.getByTestId("reviews-panel");
  await expect(panel).toBeVisible();
  // the list's resize bar sits right of the list and its scrollbar (as in PR Development), not over them
  expect(await page.evaluate(() => {
    const bar = document.querySelector(".sidebar > .resizer.right")!.getBoundingClientRect();
    const list = document.querySelector<HTMLElement>('[data-testid="reviews-panel"]')!.closest(".sidebar-content")!.getBoundingClientRect();
    return Math.round(list.right) <= Math.round(bar.left);
  })).toBe(true);
  await expect(page.getByTestId("reviews-note")).toContainText("SAML");
  // inside each repository: not reviewed yet (top), new activity since your comments (high), nothing new (medium)
  const sectionsOf = (repo: string) => page.locator(`[data-testid="review-group"][data-repo="${repo}"] [data-testid="review-section"]`)
    .evaluateAll((els) => els.map((e) => e.getAttribute("data-category")));
  await expect.poll(() => sectionsOf("pytorch/pytorch")).toEqual(["todo", "news"]);
  await expect.poll(() => sectionsOf("intel/torch-xpu-ops")).toEqual(["quiet"]); // carol commented after you, not to you
  await expect(page.locator('[data-repo="intel/torch-xpu-ops"] [data-category="quiet"] [data-testid="review-pr"]')).toHaveAttribute("data-number", "201");
  await expect(page.locator('[data-repo="intel/torch-xpu-ops"]').getByTestId("review-quiet")).toBeVisible();
  // the categories are indented under their repository, their PRs further still
  const left = (sel: string) => page.locator(sel).first().evaluate((e) => e.getBoundingClientRect().left);
  const head = await left('[data-repo="pytorch/pytorch"] .review-group-head .chev');
  const section = await left('[data-repo="pytorch/pytorch"] [data-category="todo"] .review-section-head .chev');
  const row = await left('[data-repo="pytorch/pytorch"] [data-category="todo"] [data-testid="review-pr"] .review-pr-main');
  // compact: a small step per level, so the titles keep the width
  expect(section - head).toBeGreaterThanOrEqual(8);
  expect(row - section).toBeGreaterThanOrEqual(12);
  expect(row - head).toBeLessThanOrEqual(48);
  // no chips to hide a category: every category is always listed
  await expect(page.getByTestId("reviews-categories")).toHaveCount(0);
  await expect(page.getByTestId("reviews-category")).toHaveCount(0);
  // the activity-bar badge counts what the list shows, and follows the filters
  const badgeText = () => page.getByTestId("activity-reviews-badge").innerText().catch(() => "0");
  await page.getByTestId("reviews-filter").fill("torch-xpu-ops");
  await expect(page.locator('[data-testid="review-group"][data-repo="pytorch/pytorch"]')).toHaveCount(0);
  await expect.poll(async () => Number(await badgeText())).toBeLessThan(4);
  await page.getByTestId("reviews-filter").fill("");
  await expect.poll(() => sectionsOf("pytorch/pytorch")).toEqual(["todo", "news"]);
  await expect(page.getByTestId("activity-reviews-badge")).toHaveText("4");
  await expect.poll(() => sectionsOf("intel/torch-xpu-ops")).toEqual(["quiet"]);
  // the Meta maintainer's request (bob @mentioned you after your comment) says so, with its level from the hard rule
  const r104 = page.locator('[data-repo="pytorch/pytorch"] [data-category="news"] [data-testid="review-pr"][data-number="104"]');
  await expect(r104.getByTestId("review-since-mine")).toContainText("mentions you");
  await expect(r104.getByTestId("review-level")).toHaveAttribute("data-level", "P1");
  // every priority label sits at the right edge of its row (short titles, long titles, badges): one right edge
  await expect.poll(async () => {
    const rights = await page.locator('[data-testid="review-group"] [data-testid="review-pr"]').evaluateAll((rows) => rows.map((r) => {
      const lv = r.querySelector('[data-testid="review-level"]')!.getBoundingClientRect();
      return Math.round(r.getBoundingClientRect().right - lv.right);
    }));
    return rights.length > 2 && new Set(rights).size === 1 && rights[0] < 16;
  }).toBe(true);
  // who asked: the repository's governance page says metadev is a core maintainer (read in the background, then shown)
  await expect.poll(async () => {
    const q = await (await page.request.get("/api/v1/github/reviews")).json();
    return [...q.items, ...q.watched].find((x: any) => x.number === 104)?.requested_by_roles;
  }, { timeout: 15000 }).toBe("core maintainer");
  await expect(panel).toContainText("1 draft hidden");
  // defer a review: it leaves the list for the Deferred section, and comes back by "Back now"
  const r103 = page.locator('[data-testid="review-group"] [data-testid="review-pr"][data-number="103"]');
  await r103.hover();
  await r103.getByTestId("review-defer").click();
  await page.getByTestId("defer-note").fill("after the XPU sync");
  await page.locator('[data-testid="defer-choice"][data-choice="Tomorrow 09:00"]').click();
  await expect(page.locator('[data-testid="review-group"] [data-testid="review-pr"][data-number="103"]')).toHaveCount(0);
  await expect(page.getByTestId("reviews-deferred-count")).toContainText("1 deferred");
  const deferred = page.getByTestId("reviews-deferred");
  await deferred.locator(".review-group-head").click();
  await expect(deferred.getByTestId("review-deferred-until")).toContainText("or new activity · after the XPU sync");
  await deferred.getByTestId("review-undefer").click();
  await expect(page.getByTestId("reviews-deferred")).toHaveCount(0);
  await expect(page.locator('[data-testid="review-group"] [data-testid="review-pr"][data-number="103"]')).toHaveCount(1);
  // hide a PR: it leaves the list and the badge; ⚙ → Repositories → Hidden PRs shows it again
  await r103.hover();
  await r103.getByTestId("review-hide-pr").click();
  await expect(page.locator('[data-testid="review-group"] [data-testid="review-pr"][data-number="103"]')).toHaveCount(0);
  await expect(page.getByTestId("reviews-hidden-prs-count")).toContainText("1 hidden");
  await expect(page.getByTestId("activity-reviews-badge")).toHaveText("3");
  await page.getByTestId("reviews-settings").click();
  await page.getByTestId("reviews-settings-repos").click();
  const hiddenPr = page.getByTestId("reviews-hidden-pr-item");
  await expect(hiddenPr).toHaveCount(1);
  await expect(hiddenPr).toContainText("pytorch/pytorch#103");
  await hiddenPr.getByTestId("reviews-unhide-pr").click();
  await expect(page.getByTestId("reviews-hidden-pr-item")).toHaveCount(0);
  await expect(page.locator('[data-testid="review-group"] [data-testid="review-pr"][data-number="103"]')).toHaveCount(1);
  await expect(page.getByTestId("activity-reviews-badge")).toHaveText("4");
  await page.getByTestId("reviews-settings-priority").click();
  await page.getByTestId("reviews-settings").click();
  // auto-refresh from GitHub at an interval you choose (5 min by default; kept per browser)
  await expect(page.getByTestId("reviews-auto-refresh")).toHaveValue("5");
  await page.clock.install();
  const refreshes: string[] = [];
  page.on("request", (r) => { if (r.url().includes("/api/v1/github/reviews?refresh=true")) refreshes.push(r.url()); });
  await page.getByTestId("reviews-auto-refresh").selectOption("1");
  await page.clock.fastForward("01:05");
  await expect.poll(() => refreshes.length).toBeGreaterThan(0);
  await page.getByTestId("reviews-auto-refresh").selectOption("480"); // up to 8 hours
  await expect(page.getByTestId("reviews-auto-refresh").locator("option:checked")).toHaveText("8 h");
  await page.getByTestId("reviews-auto-refresh").selectOption("0"); // off: only ↻
  const n = refreshes.length;
  await page.clock.fastForward("10:00");
  await page.waitForTimeout(300);
  expect(refreshes.length).toBe(n);
  await page.reload();
  await expect(page.getByTestId("reviews-auto-refresh")).toHaveValue("0", { timeout: 15000 });
  await page.getByTestId("reviews-auto-refresh").selectOption("5");
  // grouped by repository, most PRs first; drafts hidden by default
  await expect(page.getByTestId("review-group")).toHaveCount(2);
  await expect(page.getByTestId("review-group").first()).toHaveAttribute("data-repo", "pytorch/pytorch");
  const prs = page.locator('[data-repo="pytorch/pytorch"] [data-category="todo"] [data-testid="review-pr"]');
  await expect(prs).toHaveCount(2);
  await expect(prs.first()).toHaveAttribute("data-number", "101"); // recently updated first
  await openReviewFilters(page);
  await page.getByTestId("reviews-drafts").check();
  await expect(prs).toHaveCount(3);
  await page.getByTestId("reviews-sort").selectOption("size");
  await expect(prs.last()).toHaveAttribute("data-number", "103"); // biggest last
  await expect(prs.last().locator(".ci-dot")).toHaveClass(/failure/);
  // filter
  await page.getByTestId("reviews-filter").fill("gemm");
  await expect(page.getByTestId("review-pr")).toHaveCount(1);
  await expect(page.getByTestId("review-pr")).toHaveAttribute("data-number", "201");
  // #201 can be merged: GitHub's merge button, the repository's methods (no rebase there), then confirm
  await page.getByTestId("review-pr").click();
  const mergeBox = page.getByTestId("pr-merge-box");
  await expect(mergeBox.getByTestId("pr-merge-btn")).toBeEnabled();
  await mergeBox.getByTestId("pr-merge-method").click();
  await expect(mergeBox.getByTestId("pr-merge-method-item")).toHaveText([/Create a merge commit/, /Squash and merge/]);
  await mergeBox.locator('[data-testid="pr-merge-method-item"][data-method="MERGE"]').click();
  await expect(mergeBox.getByTestId("pr-merge-btn")).toHaveText("Merge pull request");
  await mergeBox.getByTestId("pr-merge-btn").click();
  await expect(mergeBox.getByTestId("pr-merge-title")).toHaveValue("Merge pull request #201 from fix-201");
  await mergeBox.getByTestId("pr-merge-confirm-btn").click();
  await expect.poll(async () => (await (await page.request.get("/fake-github/posted")).json()).find((x: any) => x.method === "PUT" && x.path.endsWith("/pulls/201/merge"))?.body)
    .toMatchObject({ merge_method: "merge", sha: "abc", commit_title: "Merge pull request #201 from fix-201" });
  await expect(mergeBox.getByTestId("pr-merge-confirm")).toHaveCount(0);
  await page.locator('[data-testid="doc-tab"][data-ws="github"]').getByTestId("doc-tab-close").click();
  await page.getByTestId("reviews-filter").fill("");
  // a PR opens as a tab, with a link to GitHub (never contacted from tests)
  await page.locator('[data-testid="review-pr"][data-number="101"]').click();
  await expect(page.getByTestId("pr-view")).toBeVisible();
  await expect(page.getByRole("link", { name: "Open on GitHub" })).toHaveAttribute("href", "https://github.com/pytorch/pytorch/pull/101");
  await expect(page.getByTestId("pr-auto-refresh")).toHaveValue("0"); // an open PR: off by default (shared with PR Development)
  await page.locator('[data-testid="doc-tab"][data-ws="github"]').getByTestId("doc-tab-close").click();
  // back to the files; sign out
  await page.getByTestId("activity-files").click();
  await expect(page.getByTestId("tree-root").first()).toBeVisible();
  await signOut(page);
});

test("GitHub review sources: requests, mentions, overlap and persistence", async ({ page }) => {
  await ensureGithubSignIn(page);
  await page.route("**/api/v1/github/reviews*", async (route) => {
    const response = await route.fetch();
    const queue = await response.json();
    queue.items = queue.items.slice(0, 3).map((pr: Record<string, unknown>, index: number) => ({
      ...pr, title: `source-filter-${index}`, draft: false, my_activity: "todo",
      review_requested: index !== 1, mentioned: index !== 0,
      requested: index === 1 ? null : "you",
    }));
    queue.watched = [];
    queue.deferred = [];
    await route.fulfill({ response, json: queue });
  });
  await page.goto("/");
  await page.getByTestId("login-github").click();
  await page.getByTestId("activity-reviews").click();
  const rows = page.getByTestId("review-pr");
  await openReviewFilters(page);
  const source = page.getByTestId("reviews-source");
  await expect(rows).toHaveCount(3);
  await expect(page.getByTestId("review-requested")).toHaveCount(2);
  await expect(page.getByTestId("review-mentioned")).toHaveCount(2);
  await source.selectOption("requested");
  await expect(rows).toHaveCount(2);
  await expect(rows.filter({ hasText: "source-filter-1" })).toHaveCount(0);
  await source.selectOption("mentioned");
  await expect(rows).toHaveCount(2);
  await page.getByTestId("reviews-filter").fill("source-filter-1");
  await expect(rows).toHaveCount(1);
  await page.getByTestId("reviews-filter").fill("");
  await source.selectOption("both");
  await expect(rows).toHaveCount(1);
  await expect(rows).toContainText("source-filter-2");
  await page.reload();
  await expect(source).toHaveValue("both");
  await expect(rows).toHaveCount(1);
  await page.screenshot({ path: test.info().outputPath("review-sources-desktop.png") });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByTestId("mobile-nav-list").click();
  await expect(page.getByTestId("mobile-nav-list")).toHaveText("Reviews");
  await expect(source).toBeVisible();
  const fits = await source.evaluate((element) => {
    const bounds = element.getBoundingClientRect();
    const parent = element.closest(".reviews-controls")!.getBoundingClientRect();
    return bounds.left >= parent.left && bounds.right <= parent.right;
  });
  expect(fits).toBeTruthy();
  await page.screenshot({ path: test.info().outputPath("review-sources-mobile.png") });
});

// e2e shard split: the tests from here on pass without the ones above (scripts/test.sh --e2e may run them on a server of their own)
test("GitHub reviews: PRs only cc'd by a bot are hidden unless asked for", async ({ page }) => {
  await ensureGithubSignIn(page);
  await page.route("**/api/v1/github/reviews*", async (route) => {
    const response = await route.fetch();
    const queue = await response.json();
    const base = queue.items.slice(0, 3);
    queue.items = base.slice(0, 2).map((pr: Record<string, unknown>, i: number) => ({
      ...pr, title: `cc-person-${i}`, draft: false, review_requested: i === 0, mentioned: i === 1, requested: i === 0 ? "you" : null,
      ...(i === 1 ? { mention_by: "person", mention_who: "alice" } : {}),
    }));
    queue.bot_cc = [{ ...base[2], number: 9203240, title: "cc-bot-only", draft: false, review_requested: false, mentioned: true, requested: null, mention_by: "bot" }];
    queue.watched = [];
    queue.deferred = [];
    await route.fulfill({ response, json: queue });
  });
  await page.goto("/");
  await page.getByTestId("login-github").click();
  await page.getByTestId("activity-reviews").click();
  const rows = page.getByTestId("review-pr");
  await expect(rows).toHaveCount(2);
  await expect(page.getByTestId("review-mentioned")).toHaveText("@mentioned by alice");
  await expect(page.getByTestId("reviews-bot-cc-hidden")).toContainText("1 cc'd by bot hidden");
  await openReviewFilters(page);
  const toggle = page.getByTestId("reviews-bot-cc");
  await expect(toggle).not.toBeChecked();
  await toggle.check();
  await expect(rows).toHaveCount(3);
  const bot = page.getByTestId("review-group-botcc").getByTestId("review-pr");
  await expect(bot).toContainText("cc-bot-only");
  await expect(bot.getByTestId("review-bot-cc")).toBeVisible();
  await expect(page.getByTestId("reviews-bot-cc-hidden")).toHaveCount(0);
  await page.reload();
  await expect(toggle).toBeChecked();
  await expect(rows).toHaveCount(3);
  await toggle.uncheck();
  await expect(rows).toHaveCount(2);
});

test("GitHub review hub: priority requests, hide a repository, watch a repository", async ({ page }) => {
  await ensureGithubSignIn(page);
  await page.goto("/");
  await page.getByTestId("login-github").click();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  await page.getByTestId("activity-reviews").click();
  // priority levels: a request from a PyTorch Meta maintainer gets P1 from the hard rule (the default is P2)
  const row = (n: number) => page.locator(`[data-testid="review-group"] [data-testid="review-pr"][data-number="${n}"]`);
  const level = (n: number) => row(n).getByTestId("review-level");
  await expect(level(104)).toHaveAttribute("data-level", "P1", { timeout: 15000 });
  await expect(level(104)).toHaveAttribute("data-source", "rule");
  await expect(level(101)).toHaveAttribute("data-level", "P2");
  await expect(level(101)).toHaveAttribute("data-source", "default");
  await expect(row(104)).toContainText("asked by metadev");
  // the hard rule off: P2; on again
  await page.getByTestId("reviews-settings").click();
  await expect(page.getByTestId("priority-settings")).toBeVisible();
  // the tabs stay visible and usable above the long Priority section
  for (const t of ["reviews-settings-priority", "reviews-settings-repos", "reviews-settings-cache"]) {
    await expect(page.getByTestId(t)).toBeVisible();
    expect((await page.getByTestId(t).boundingBox())!.height).toBeGreaterThan(12);
  }
  await page.getByTestId("reviews-settings-cache").click();
  await expect(page.getByTestId("cache-settings")).toBeVisible();
  await page.getByTestId("reviews-settings-repos").click();
  await expect(page.getByTestId("reviews-watch-input")).toBeVisible();
  await page.getByTestId("reviews-settings-priority").click();
  await expect(page.getByTestId("priority-settings")).toBeVisible();
  const meta = page.getByTestId("priority-rule").first();
  await meta.locator('input[type="checkbox"]').uncheck();
  await page.getByTestId("priority-save").click();
  await expect(level(104)).toHaveAttribute("data-level", "P2", { timeout: 10000 });
  await meta.locator('input[type="checkbox"]').check();
  await page.getByTestId("priority-save").click();
  await expect(level(104)).toHaveAttribute("data-level", "P1", { timeout: 10000 });
  // a rule on particular people: the logins box is wide enough to type in and keeps the commas as you type
  await page.getByTestId("priority-rule-add").click();
  const mine = page.getByTestId("priority-rule").last();
  await mine.getByTestId("priority-rule-level").selectOption("P0");
  await mine.getByTestId("priority-cond-field").selectOption("requested_by");
  const who = mine.getByTestId("priority-cond-value");
  expect((await who.boundingBox())!.width).toBeGreaterThan(120);
  await who.pressSequentially("someone, @metadev");
  await expect(who).toHaveValue("someone, @metadev");
  await expect(mine.getByTestId("priority-cond-field").locator("option", { hasText: "@mentioned you" })).toHaveCount(1);
  await page.getByTestId("priority-save").click();
  await expect(level(104)).toHaveAttribute("data-level", "P0", { timeout: 10000 });
  await expect(level(101)).toHaveAttribute("data-level", "P2");
  await mine.getByTestId("priority-rule-remove").click();
  await page.getByTestId("priority-save").click();
  await expect(level(104)).toHaveAttribute("data-level", "P1", { timeout: 10000 });
  // status next to the CI signal; set a level by hand — it comes first in its section — and back to rules / agent
  await expect(page.locator('[data-testid="review-pr"][data-number="101"] [data-testid="pr-status"]')).toHaveText("Ready");
  await level(103).click();
  await page.getByTestId("level-pop").locator('[data-testid="level-set"][data-level="P0"]').click();
  await expect(level(103)).toHaveAttribute("data-source", "manual");
  await expect(page.locator('[data-repo="pytorch/pytorch"] [data-category="todo"] [data-testid="review-pr"]').first()).toHaveAttribute("data-number", "103");
  await level(103).click();
  await page.getByTestId("level-auto").click();
  await expect(level(103)).toHaveAttribute("data-source", "default");
  // the agent: describe a level, turn it on — it decides from the PR (here: #201 is P0); hard rule OR agent, the more urgent wins
  await page.getByTestId("priority-level").first().getByTestId("priority-desc-add").click();
  await page.getByTestId("priority-desc").first().fill("Fixes to the GEMM kernels");
  await page.getByTestId("priority-agent-on").check();
  await page.getByTestId("priority-save").click();
  await expect(page.getByTestId("priority-note")).toContainText("Saved");
  await expect(level(201)).toHaveAttribute("data-level", "P0", { timeout: 20000 });
  await expect(level(201)).toHaveAttribute("data-source", "agent");
  await expect(level(201)).toHaveAttribute("title", /agent: fake decision P0/);
  await expect(level(104)).toHaveAttribute("data-level", "P1"); // the agent said P2: the hard rule's P1 stays
  // only the urgent ones
  await openReviewFilters(page);
  await page.getByTestId("reviews-level-filter").selectOption({ label: "only P0" });
  await expect(page.locator('[data-testid="review-group"] [data-testid="review-pr"]')).toHaveCount(1);
  await page.getByTestId("reviews-level-filter").selectOption({ label: "all levels" });
  // the categories' order inside each repository
  await page.locator('[data-testid="priority-category"][data-key="news"]').getByTestId("priority-category-up").click();
  await page.getByTestId("priority-save").click();
  await expect.poll(() => page.locator('[data-testid="review-group"][data-repo="pytorch/pytorch"] [data-testid="review-section"]')
    .evaluateAll((els) => els.map((e) => e.getAttribute("data-category")))).toEqual(["news", "todo"]);
  // in the PR tab: the same level menu, and what the agent read
  await row(201).click();
  await expect(page.getByTestId("pr-star").getByTestId("review-level")).toHaveAttribute("data-level", "P0");
  await page.getByTestId("pr-agent-view").locator("summary").click();
  await expect(page.getByTestId("pr-agent-view")).toContainText("fake decision P0");
  await expect(page.getByTestId("pr-agent-view")).toContainText("read the whole diff");
  await page.locator('[data-testid="doc-tab"][data-ws="github"]').getByTestId("doc-tab-close").click();
  // back to the defaults (agent off, no descriptions, original category order)
  await page.getByTestId("priority-reset").click();
  await expect(page.getByTestId("priority-agent-on")).not.toBeChecked();
  await expect(level(201)).toHaveAttribute("data-level", "P2");
  await page.getByTestId("reviews-settings-repos").click(); // hidden / watched repositories
  // search pull requests and issues on GitHub: open ones by default, closed / merged on request
  await page.getByTestId("reviews-search-open").click();
  await page.getByTestId("reviews-search").fill("gemm");
  await page.getByTestId("reviews-search").press("Enter");
  const found = page.getByTestId("reviews-results");
  await expect(found.locator('[data-testid="review-pr"][data-number="201"]')).toHaveCount(1);
  // an issue is found too (an XPU one, as in the Issues list); only issues / only pull requests on request
  const foundIssue = found.locator('[data-testid="found-issue"][data-number="555"]');
  await expect(foundIssue).toContainText("XPU OOM on large batch");
  await expect(foundIssue.getByTestId("found-issue-kind")).toHaveText("issue");
  await expect(foundIssue).toContainText("XPU");
  await page.getByTestId("reviews-search-kind").selectOption("issue");
  await expect(found.getByTestId("review-pr")).toHaveCount(0);
  await expect(found).toContainText("is:issue gemm is:open");
  // click it: the issue opens in a tab
  await foundIssue.click();
  await expect(page.getByTestId("issue-view")).toContainText("XPU OOM on large batch");
  await page.locator('[data-testid="doc-tab"][data-ws="github"]').filter({ hasText: "#555" }).getByTestId("doc-tab-close").click();
  await page.getByTestId("reviews-search-kind").selectOption("pr");
  await expect(found.getByTestId("found-issue")).toHaveCount(0);
  await expect(found.locator('[data-testid="review-pr"][data-number="201"]')).toHaveCount(1);
  await page.getByTestId("reviews-search-kind").selectOption("all");
  await expect(foundIssue).toHaveCount(1);
  await page.getByTestId("reviews-search-state").selectOption("closed");
  await expect(page.getByTestId("reviews-results")).toContainText("Nothing found");
  await page.getByTestId("reviews-search").press("Escape");
  // a PR you approved with nothing new since (only a bot commented) is left out until "approved" is ticked
  await expect(page.getByTestId("reviews-approved-hidden")).toContainText("1 PR(s) you approved");
  await expect(page.locator('[data-testid="review-pr"][data-number="106"]')).toHaveCount(0);
  await openReviewFilters(page);
  await page.getByTestId("reviews-show-approved").click();
  await expect(page.locator('[data-testid="review-pr"][data-number="106"]')).toContainText("✓ approved");
  await page.getByTestId("reviews-show-approved").click();
  await expect(page.locator('[data-testid="review-pr"][data-number="106"]')).toHaveCount(0);
  // hide a repository, then show it again
  const intel = page.locator('[data-testid="review-group"][data-repo="intel/torch-xpu-ops"]');
  await intel.locator(".review-group-head-row").hover();
  await intel.getByTestId("review-hide-repo").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("Hide intel/torch-xpu-ops from Reviews?");
  await page.getByTestId("confirm-cancel").click();
  await expect(intel).toHaveCount(1);
  await intel.getByTestId("review-hide-repo").dispatchEvent("click"); // (shown on hover)
  await page.getByTestId("confirm-ok").click();
  await expect(intel).toHaveCount(0);
  await expect(page.getByTestId("reviews-hidden-item")).toContainText("intel/torch-xpu-ops");
  await page.getByTestId("reviews-unhide").click();
  await expect(intel).toHaveCount(1);
  // watch a repository: its open PRs appear in their own section (fetched in the background)
  await page.getByTestId("reviews-watch-input").fill("pytorch/ao");
  await page.getByTestId("reviews-watch-add").click();
  await expect(page.getByTestId("reviews-watched-item")).toContainText("pytorch/ao");
  const w = page.locator('[data-testid="review-group-watched"][data-repo="pytorch/ao"]');
  await expect(w.getByTestId("review-pr")).toHaveAttribute("data-number", "301", { timeout: 15000 });
  await page.getByTestId("reviews-watched-item").getByRole("button").click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("reviews-watched-item")).toHaveCount(0);
  // the PR tab says whether it is ready for review; it can be turned into a draft or closed on GitHub
  await page.locator('[data-testid="review-pr"][data-number="101"]').click();
  await expect(page.getByTestId("pr-ready-status")).toHaveText("Ready for review");
  await page.getByTestId("pr-to-draft").click();
  await expect.poll(async () => (await (await page.request.get("/fake-github/posted")).json()).some((x: any) => x.mutation === "ToDraft")).toBe(true);
  await page.getByTestId("pr-close").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("Close pull request #101?");
  await page.getByTestId("confirm-ok").click();
  await expect.poll(async () => (await (await page.request.get("/fake-github/posted")).json()).some((x: any) => x.method === "PATCH" && x.path.endsWith("/pulls/101") && x.body.state === "closed")).toBe(true);
  // "#555" in the description is an issue: it opens as an issue, which can be commented on and closed
  await page.getByTestId("pr-description").locator('a[data-pr="pytorch/pytorch/555"]').click();
  await expect(page.getByTestId("issue-view")).toContainText("XPU OOM on large batch");
  await expect(page.getByTestId("issue-comment")).toContainText("Same here.");
  await page.getByTestId("issue-comment-text").fill("Looking into it");
  await page.getByTestId("issue-comment-send").click();
  await expect(page.getByTestId("issue-comment")).toHaveCount(2);
  await page.getByTestId("issue-close-not-planned").click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("issue-state")).toContainText("Closed (not planned)");
  await page.locator('[data-testid="doc-tab"][data-ws="github"]').filter({ hasText: "#555" }).getByTestId("doc-tab-close").click();
  // opened again: from the local issue cache at once, checked on GitHub right after
  const firstLoad = page.waitForResponse((r) => r.url().includes("/github/issue/pytorch/pytorch/555?cached=true"));
  await page.locator('[data-testid="review-pr"][data-number="101"]').click();
  await page.getByTestId("pr-description").locator('a[data-pr="pytorch/pytorch/555"]').click();
  expect((await (await firstLoad).json()).cache.source).toBe("cache");
  await expect(page.getByTestId("issue-view")).toContainText("XPU OOM on large batch");
  await expect(page.getByTestId("issue-checking")).toHaveCount(0, { timeout: 15000 }); // the check on GitHub finished
  await page.locator('[data-testid="doc-tab"][data-ws="github"]').filter({ hasText: "#555" }).getByTestId("doc-tab-close").click();
  // a PR's contributors, with details from their GitHub profile on demand
  await page.locator('[data-testid="review-pr"][data-number="101"]').click();
  const people = page.getByTestId("pr-contributors");
  await expect(people.getByTestId("pr-contributor")).toHaveCount(2);
  await expect(people.getByTestId("pr-contributor").first()).toContainText("alice");
  await expect(people.getByTestId("pr-contributor").first()).toContainText("author, commit author · 2 commits");
  await expect(people.getByTestId("pr-contributor").first()).toContainText("Intel"); // affiliation guess
  await expect(people.getByTestId("pr-contributor").last()).toContainText("Dan Helper");
  await expect(people.getByTestId("pr-contributor").last()).toContainText("co-author");
  await expect(people.getByTestId("pr-contributor").first().getByTestId("gh-user")).toHaveAttribute("href", "https://github.com/alice");
  await people.getByTestId("pr-contributor").first().getByTestId("pr-contributor-toggle").click();
  await expect(people.getByTestId("pr-contributor-details").first()).toContainText("alice@intel.com");
  await expect(people.getByTestId("pr-contributor-details").first()).toContainText("Shanghai");
  await people.getByTestId("pr-contributors-details").check();
  await expect(people.getByTestId("pr-contributor-details").first()).toContainText("alice@example.com"); // public email (REST)
  await people.getByTestId("pr-contributors-details").uncheck();
  // connect the repository to a local git checkout (checked on the server)
  await page.getByTestId("pr-local-repo").click();
  await expect(page.getByTestId("pr-local-repo-update")).toBeChecked(); // updating the local project is on by default
  await page.getByTestId("pr-local-repo-path").fill(path.dirname(workspaceDir()));
  await page.getByTestId("pr-local-repo-save").click();
  await expect(page.getByTestId("pr-local-repo-error")).toContainText("is not a git checkout");
  await page.getByTestId("pr-local-repo-path").fill("/nonexistent/checkout");
  await page.getByTestId("pr-local-repo-save").click();
  await expect(page.getByTestId("pr-local-repo-error")).toContainText("not a directory");
  await page.getByTestId("pr-local-repo-browse").click();
  await page.getByTestId("folder-picker-path").fill(path.dirname(workspaceDir()));
  await page.getByTestId("folder-picker-path").press("Enter");
  await expect(page.getByTestId("folder-picker-choose")).toBeDisabled(); // only a Git checkout can be chosen
  await page.locator('[data-testid="folder-picker-entry"][data-name="wiki"]').click();
  await expect(page.getByTestId("folder-picker-selected")).toContainText("Git repository");
  await page.getByTestId("folder-picker-choose").click();
  await expect(page.getByTestId("pr-local-repo-path")).toHaveValue(workspaceDir());
  await page.getByTestId("pr-local-repo").click();
  // "#103" in the description links to that PR and opens it here, as a tab; `#999` in code is not a link
  const ref = page.getByTestId("pr-description").locator('a[data-pr="pytorch/pytorch/103"]');
  await expect(ref).toHaveAttribute("href", "https://github.com/pytorch/pytorch/issues/103");
  await expect(page.getByTestId("pr-description").locator('a[data-pr="pytorch/pytorch/999"]')).toHaveCount(0);
  await ref.click();
  await expect(page.getByTestId("pr-title")).toContainText("Add XPU event timing");
  await expect(page.locator('[data-testid="doc-tab"][data-ws="github"]')).toHaveCount(2);
  for (let i = 0; i < 2; i++) await page.locator('[data-testid="doc-tab"][data-ws="github"]').first().getByTestId("doc-tab-close").click();
  await signOut(page);
});

test("PR Review: the folded conversation stays folded after a reload (kept for the GitHub account), unfolded too", async ({ page }) => {
  await ensureGithubSignIn(page);
  await page.goto("/");
  await page.getByTestId("login-github").click();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  await page.getByTestId("activity-reviews").click();
  await page.locator('[data-testid="review-pr"][data-number="101"] .review-pr-title').click();
  await expect(page.getByTestId("pr-description")).toContainText("This PR fixes the lazy stub.");
  await page.getByTestId("pr-side-splitter").hover();
  await page.getByTestId("pr-side-splitter-fold-other").click();
  await expect(page.getByTestId("pr-main-unfold")).toBeVisible();
  await expect(page.getByTestId("pr-description")).toBeHidden();
  await forgetLocalLayout(page);
  await page.reload();
  await expect(page.getByTestId("pr-title")).toContainText("[xpu] Fix the lazy Level Zero stub", { timeout: 15000 });
  await expect(page.getByTestId("pr-main-unfold")).toBeVisible();
  await expect(page.getByTestId("pr-description")).toBeHidden();
  await page.getByTestId("pr-main-unfold").click();
  await expect(page.getByTestId("pr-description")).toBeVisible();
  await forgetLocalLayout(page);
  await page.reload();
  await expect(page.getByTestId("pr-description")).toContainText("This PR fixes the lazy stub.", { timeout: 15000 });
  await expect(page.getByTestId("pr-main-unfold")).toHaveCount(0);
  await page.locator('[data-testid="doc-tab"][data-ws="github"]').first().getByTestId("doc-tab-close").click();
  await signOut(page);
});

test("GitHub PR tab: overview, files, choose the wiki once, ask about the PR and about selected diff lines", async ({ page }) => {
  await page.request.post("/e2e/forget-pr", { data: { repo: "pytorch/pytorch", number: 101 } }); // review_workspace.spec.ts discusses #101 too
  await ensureGithubSignIn(page);
  await page.goto("/");
  await page.getByTestId("login-github").click();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  await page.getByTestId("activity-reviews").click();
  await page.locator('[data-testid="review-pr"][data-number="101"] .review-pr-title').click();
  // the PR opens as a tab next to documents
  const tab = page.locator('[data-testid="doc-tab"][data-ws="github"]');
  await expect(tab).toHaveAttribute("aria-selected", "true");
  await expect(tab).toContainText("#101");
  await expect(page.getByTestId("pr-title")).toContainText("[xpu] Fix the lazy Level Zero stub");
  await expect(page.getByTestId("pr-description")).toContainText("This PR fixes the lazy stub.");
  // no discussion page yet: no empty discussions column, the PR takes the width up to the right edge
  // (review_workspace.spec.ts on the same server leaves a discussion page of #101: then the panel is open or folded)
  if ((await page.getByTestId("discussion-panel").count()) === 0 && (await page.getByTestId("panel-expand").count()) === 0) {
    await expect(page.getByTestId("layout")).toHaveClass(/no-panel/);
    const vw = page.viewportSize()!.width;
    const right = await page.getByTestId("pr-title").evaluate((el) => el.closest(".center")!.getBoundingClientRect().right);
    expect(Math.abs(right - vw)).toBeLessThan(2);
  }
  // Repo Insights: a highlight opens its PR here, in PR Review (Ctrl/⌘-click or ↗: on GitHub)
  await page.getByTestId("activity-insights").click();
  await page.locator('[data-testid="insights-repo"][data-repo="pytorch/pytorch"]').click();
  await page.getByTestId("insights-tab-highlights").click();
  await page.getByTestId("insights-hl-view-day").click();
  await page.getByTestId("insights-hl-since").fill("2026-11-08");
  await page.getByTestId("insights-hl-open").filter({ hasText: "Fix the lazy Level Zero stub" }).click();
  await expect(page.getByTestId("pr-title")).toContainText("[xpu] Fix the lazy Level Zero stub");
  await expect(page.getByTestId("reviews-panel")).toBeVisible();
  // copy the PR's link to share it: the link, the title and link, a Markdown link
  await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.getByTestId("pr-copy-link").click();
  await expect(page.getByTestId("pr-copy-link-done")).toContainText("Copied the link");
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe("https://github.com/pytorch/pytorch/pull/101");
  await page.getByTestId("pr-copy-link-more").click();
  await page.getByTestId("pr-copy-link-md").click();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe("[pytorch/pytorch#101: \\[xpu\\] Fix the lazy Level Zero stub](https://github.com/pytorch/pytorch/pull/101)");
  await page.getByTestId("pr-copy-link-more").click();
  await page.getByTestId("pr-copy-link-titled").click();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe("pytorch/pytorch#101: [xpu] Fix the lazy Level Zero stub\nhttps://github.com/pytorch/pytorch/pull/101");
  // defer the review from the PR's own page: it says until when there, the list moves it to Deferred; Back now
  await page.getByTestId("pr-defer").click();
  await page.locator('[data-testid="defer-choice"][data-choice="Next Monday 09:00"]').click();
  await expect(page.getByTestId("pr-deferred")).toContainText("Deferred until");
  await expect(page.locator('[data-testid="review-group"] [data-testid="review-pr"][data-number="101"]')).toHaveCount(0);
  await expect(page.getByTestId("reviews-deferred")).toBeVisible();
  await page.getByTestId("pr-undefer").click();
  await expect(page.getByTestId("pr-defer")).toBeVisible();
  await expect(page.locator('[data-testid="review-group"] [data-testid="review-pr"][data-number="101"]')).toHaveCount(1);
  // GitHub logins open the account's page, like on github.com: the author, @mentions, reviewers, commenters
  await expect(page.locator('.pr-meta [data-testid="gh-user"]')).toHaveAttribute("href", "https://github.com/alice");
  await expect(page.getByTestId("pr-description").locator('a.gh-user[data-login="bob"]')).toHaveAttribute("href", "https://github.com/bob");
  await expect(page.getByTestId("pr-description").locator('a.gh-user')).toHaveCount(1); // not the e-mail address
  await expect(page.getByTestId("pr-reviews").locator('[data-testid="gh-user"]').first()).toHaveAttribute("href", "https://github.com/bob");
  await expect(page.getByTestId("pr-checks").locator("li").first()).toContainText("xpu-test"); // failing first
  await expect(page.getByTestId("pr-reviews")).toContainText("bob requested changes");
  // conversation: reviewers' summaries and general comments, in time order; post one
  const conv = page.getByTestId("pr-conversation");
  await expect(conv.getByTestId("pr-conv-item")).toHaveCount(2);
  await expect(conv.getByTestId("pr-conv-item").first()).toContainText("CI started");
  await expect(conv.getByTestId("pr-conv-item").last()).toContainText("requested changes");
  await expect(conv.getByTestId("pr-conv-item").last()).toContainText("Please add a test.");
  // the review's line comment is shown in it, with its code (as on GitHub); bots' HTML is rendered, not shown raw
  await expect(conv.getByTestId("pr-conv-line").getByTestId("pr-conv-path")).toHaveText("c10/xpu/stub.cpp");
  await expect(conv.getByTestId("pr-conv-line")).toContainText("Is ok ever false?");
  // a reply is shown in the thread of the comment it answers (its reply-only review is not listed separately)
  await expect(conv.getByTestId("pr-conv-line").getByTestId("pr-conv-reply")).toContainText("alice");
  await expect(conv.getByTestId("pr-conv-line").getByTestId("pr-conv-reply")).toContainText("Only without a driver.");
  await expect(conv.locator("details summary")).toHaveText("CI started");
  await expect(conv).not.toContainText("<!--");
  // @-mentions: participants first, then the repository's users matching what is typed
  const convBox = page.getByTestId("pr-conv-text");
  await convBox.click();
  await page.keyboard.type("cc @");
  await expect(page.getByTestId("mention-item").first()).toContainText("alice");
  await expect(page.getByTestId("mention-list")).toContainText("bob");
  await page.keyboard.type("ez");
  await expect(page.getByTestId("mention-item")).toHaveCount(1);
  await expect(page.getByTestId("mention-item")).toContainText("Edward Z. Yang");
  await page.keyboard.press("Enter"); // picks it, does not send
  await expect(convBox).toHaveValue("cc @ezyang ");
  await expect(page.getByTestId("mention-list")).toHaveCount(0);
  await page.getByTestId("pr-conv-text").fill("Thanks, looking now.");
  await page.evaluate(() => { (window as any).__noReload = true; });
  await page.getByTestId("pr-conv-send").click();
  await expect(conv.getByTestId("pr-conv-item")).toHaveCount(3);
  // your comment moves the PR to "Commented, nothing new" in the Reviews list at once — without reloading the page
  await expect(page.locator('[data-testid="review-section"][data-category="quiet"] [data-testid="review-pr"][data-number="101"]')).toHaveCount(1, { timeout: 10000 });
  expect(await page.evaluate(() => (window as any).__noReload)).toBe(true);
  await expect(conv.getByTestId("pr-conv-item").last()).toContainText("Thanks, looking now.");
  // first PR of this repository: choose the wiki the agent works in (once)
  await expect(page.getByTestId("pr-ask")).toBeDisabled();
  await page.getByTestId("pr-wiki-use").click();
  await expect(page.getByTestId("pr-choose-wiki")).toHaveCount(0);
  await expect(page.getByTestId("pr-ask")).toBeEnabled({ timeout: 10000 });
  // ask about the whole PR
  if ((await page.getByTestId("mode-individual").count()) > 0) await page.getByTestId("mode-individual").click();
  await page.getByTestId("pr-ask").click();
  await page.getByTestId("selection-question").fill("Is the null check enough?");
  await page.getByTestId("selection-send").click();
  await expect(page.locator('[data-testid="message-agent"][data-status="completed"]').last()).toContainText("Is the null check enough?", { timeout: 20000 });
  await expect(page.getByTestId("thread-whole-document")).toBeVisible();
  // select a part of the Overview (here a line comment) and discuss it with the agent; the box has the MD | HTML switch
  await page.getByTestId("pr-conversation").getByText("Is ok ever false?").first().evaluate((el) => {
    const r = document.createRange();
    r.selectNodeContents(el);
    const s = window.getSelection()!;
    s.removeAllRanges();
    s.addRange(r);
  });
  await page.getByTestId("pr-conversation").getByText("Is ok ever false?").first().dispatchEvent("mouseup");
  await page.getByTestId("pr-sel-ask-open").click();
  await expect(page.getByTestId("pr-sel-ask-quote")).toContainText("Is ok ever false?");
  const selFormat = page.getByTestId("pr-sel-ask").getByTestId("answer-format");
  await expect(selFormat).toHaveAttribute("data-format", "markdown");
  await selFormat.getByTestId("answer-format-html").click();
  await expect(selFormat).toHaveAttribute("data-format", "html");
  await page.getByTestId("pr-sel-ask-input").fill("Can ok be false on XPU?");
  const selSent = page.waitForRequest((r) => r.method() === "POST" && /\/documents\/[^/]+\/threads$/.test(r.url()));
  await page.getByTestId("pr-sel-ask-send").click();
  const selBody = (await selSent).postDataJSON();
  expect(selBody.answer_format).toBe("html");
  expect(selBody.quote).toContain("a line-comment thread on c10/xpu/stub.cpp");
  expect(selBody.quote).toContain("Is ok ever false?");
  await expect(page.getByTestId("pr-sel-ask")).toHaveCount(0);
  await expect(page.locator('[data-testid="message-agent"][data-status="completed"]').last()).toContainText("Can ok be false on XPU?", { timeout: 20000 });
  // "Ask agent…" under a comment starts a conversation too: its box has the MD | HTML switch, sent with the question
  await page.getByTestId("pr-conversation").getByTestId("pr-conv-ask").first().click();
  const askBox = page.locator(".ghc-ask-box");
  await expect(askBox.getByTestId("answer-format")).toHaveAttribute("data-format", "markdown");
  await askBox.getByTestId("answer-format-html").click();
  await askBox.getByTestId("pr-conv-ask-text").fill("Is the description accurate?");
  const askSent = page.waitForRequest((r) => r.method() === "POST" && /\/documents\/[^/]+\/threads$/.test(r.url()));
  await askBox.getByTestId("pr-conv-ask-send").click();
  expect((await askSent).postDataJSON().answer_format).toBe("html");
  await expect(page.locator(".ghc-ask-box")).toHaveCount(0);
  // text selected in the comment box is not offered
  await page.getByTestId("pr-conv-text").fill("draft words here");
  await page.getByTestId("pr-conv-text").selectText();
  await page.getByTestId("pr-conv-text").dispatchEvent("mouseup");
  await page.waitForTimeout(200);
  await expect(page.getByTestId("pr-sel-ask")).toHaveCount(0);
  await page.getByTestId("pr-conv-text").fill("");
  // request a review, with suggestions while typing
  await page.getByTestId("pr-reviewer-add").click();
  await page.getByTestId("pr-reviewer-input").fill("ez");
  await expect(page.getByTestId("pr-reviewer-item").first()).toContainText("ezyang");
  await expect(page.getByTestId("pr-reviewer-item").first()).toContainText("suggested");
  await page.getByTestId("pr-reviewer-input").press("Enter");
  await expect.poll(async () => (await (await page.request.get("/fake-github/posted")).json()).some((x: any) => x.path?.endsWith("/requested_reviewers") && x.method === "POST" && x.body.reviewers[0] === "ezyang")).toBe(true);
  // re-request a review from someone who already reviewed (bob requested changes)
  await page.getByTestId("pr-review-item").filter({ hasText: "bob" }).getByTestId("pr-reviewer-rerequest").click();
  await expect(page.getByTestId("pr-reviewer-note")).toContainText("Review requested from bob");
  await expect.poll(async () => (await (await page.request.get("/fake-github/posted")).json()).some((x: any) => x.path?.endsWith("/requested_reviewers") && x.method === "POST" && x.body.reviewers[0] === "bob")).toBe(true);
  // trigger CI: re-run a workflow's failed jobs, add a ciflow label, start a workflow by hand
  await page.getByTestId("pr-ci-open").click();
  const ciRun = page.locator('[data-testid="pr-ci-run"][data-name="pull"]');
  await ciRun.getByTestId("pr-ci-rerun-failed").click();
  await expect(page.getByTestId("pr-ci-note")).toContainText("Re-running the failed jobs of pull");
  await page.locator('[data-testid="pr-ciflow"][data-label="ciflow/xpu"]').click();
  await expect(page.getByTestId("pr-ci-note")).toContainText("Added ciflow/xpu");
  await page.getByTestId("pr-ci-workflow").selectOption({ label: "trunk" });
  await page.getByTestId("pr-ci-dispatch").click();
  await expect(page.getByTestId("pr-ci-note")).toContainText("Started on fix-101");
  const ciPosted = (await (await page.request.get("/fake-github/posted")).json()).filter((x: any) => x.path?.includes("/actions/") || x.path?.includes("/labels"));
  expect(ciPosted.map((x: any) => x.path)).toEqual(expect.arrayContaining(["repos/pytorch/pytorch/actions/runs/900/rerun-failed-jobs", "repos/pytorch/pytorch/issues/101/labels", "repos/pytorch/pytorch/actions/workflows/77/dispatches"]));
  // ask the agent about the CI failures: the server downloads the failing jobs' logs for it
  await page.getByTestId("pr-ci-ask").click();
  await page.getByTestId("pr-ci-ask-send").click();
  await expect(page.locator('[data-testid="message-agent"][data-status="completed"]').last()).toContainText("Investigate these CI failures", { timeout: 20000 });
  await expect(page.getByTestId("thread-target").last()).toContainText("CI: all failing checks");
  await expect(page.getByTestId("thread-quote").last()).toContainText("AssertionError: XPU result differs from CPU");
  // ask the agent about a reviewer's comment in the conversation (with its code and replies)
  const lineComment = page.getByTestId("pr-conv-line").first();
  await lineComment.getByTestId("pr-conv-ask").click();
  await lineComment.getByTestId("pr-conv-ask-text").fill("Is bob right about ok?");
  await lineComment.getByTestId("pr-conv-ask-send").click();
  await expect(page.locator('[data-testid="message-agent"][data-status="completed"]').last()).toContainText("Is bob right about ok?", { timeout: 20000 });
  await expect(page.getByTestId("thread-target").last()).toContainText("comment by bob on c10/xpu/stub.cpp:11");
  await expect(page.getByTestId("thread-quote").last()).toContainText("Only without a driver."); // the reply goes with it
  const overviewResolution = lineComment.getByTestId("pr-conv-resolution");
  await expect(overviewResolution).toHaveAttribute("data-resolved", "0");
  const resolveResponse = page.waitForResponse((response) => /\/threads\/[^/]+\/resolve$/.test(response.url()) && response.request().method() === "POST");
  await lineComment.getByTestId("pr-conv-resolve").click();
  const resolvedResponse = await resolveResponse;
  expect(resolvedResponse.ok()).toBe(true);
  expect(resolvedResponse.request().postDataJSON()).toEqual({ resolved: true });
  await expect(overviewResolution).toHaveAttribute("data-resolved", "1");
  await expect(overviewResolution).toContainText("Resolved by e2e-user");
  await expect(lineComment.getByTestId("pr-conv-resolve")).toHaveText("Unresolve conversation");
  await lineComment.getByTestId("pr-conv-resolve").scrollIntoViewIfNeeded();
  await page.screenshot({ path: test.info().outputPath("overview-resolve-desktop.png") });
  const desktopViewport = page.viewportSize()!;
  await page.setViewportSize({ width: 390, height: 844 });
  await lineComment.getByTestId("pr-conv-resolve").scrollIntoViewIfNeeded();
  await expect(lineComment.getByTestId("pr-conv-resolve")).toBeVisible();
  await page.screenshot({ path: test.info().outputPath("overview-resolve-mobile.png") });
  await page.setViewportSize(desktopViewport);
  await page.getByTestId("pr-tab-files").click();
  const resolvedThread = page.locator('[data-testid="pr-file"][data-file="c10/xpu/stub.cpp"]').getByTestId("gh-thread");
  await expect(resolvedThread).toHaveAttribute("data-resolved", "1");
  await page.getByTestId("pr-tab-overview").click();
  // a resolved thread starts folded, as on GitHub: "Show resolved" opens it
  await expect(page.getByTestId("pr-conv-line").first().getByTestId("pr-conv-resolve")).toHaveCount(0);
  await page.getByTestId("pr-conv-line").first().getByTestId("pr-conv-toggle").click();
  const unresolveResponse = page.waitForResponse((response) => /\/threads\/[^/]+\/resolve$/.test(response.url()) && response.request().method() === "POST");
  await page.getByTestId("pr-conv-line").first().getByTestId("pr-conv-resolve").click();
  const unresolvedResponse = await unresolveResponse;
  expect(unresolvedResponse.ok()).toBe(true);
  expect(unresolvedResponse.request().postDataJSON()).toEqual({ resolved: false });
  await expect(page.getByTestId("pr-conv-resolution").first()).toHaveAttribute("data-resolved", "0");
  // files: GitHub-style diff with the existing thread at its line
  await page.getByTestId("pr-tab-files").click();
  await expect(page.getByTestId("pr-file")).toHaveCount(2);
  const stub = page.locator('[data-testid="pr-file"][data-file="c10/xpu/stub.cpp"]');
  await expect(stub.getByTestId("gh-thread")).toContainText("Is ok ever false?");
  // a file-level thread from another reviewer, at the top of its file
  const notes = page.locator('[data-testid="pr-file"][data-file="docs/xpu.md"]');
  // line numbers survive a deleted '---' and an added '++i' line: # XPU(1) ---(L2) XPU notes(R2) ++i counter(R3) end(L3/R4)
  const nums = await notes.locator('[data-testid="pr-diff-row"]').evaluateAll((trs) => trs.map((tr) => {
    const td = tr.querySelectorAll("td");
    return `${td[0].textContent}|${td[1].textContent}|${(td[2].textContent ?? "").slice(1)}`;
  }));
  expect(nums).toEqual(["1|1|# XPU", "2||---", "|2|XPU notes", "|3|++i counter", "3|4|end"]);
  await expect(notes.getByTestId("pr-file-level").getByTestId("gh-thread")).toContainText("Move these notes to the wiki?");
  // viewed (synced to GitHub): the file folds, the counter moves
  await expect(page.getByTestId("pr-viewed-count")).toContainText("0 / 2 files viewed");
  await notes.getByTestId("pr-viewed").check();
  await expect(page.getByTestId("pr-viewed-count")).toContainText("1 / 2 files viewed");
  await expect(notes.getByTestId("pr-file-level")).toHaveCount(0); // folded
  await notes.getByTestId("pr-viewed").uncheck();
  await expect(page.getByTestId("pr-viewed-count")).toContainText("0 / 2 files viewed");
  // a comment on the whole file (pending)
  await notes.getByTestId("pr-file-comment").click();
  await notes.getByTestId("pr-file-composer-text").fill("Please add a license header.");
  await notes.getByTestId("pr-file-composer-add").click();
  await expect(notes.getByTestId("pr-draft")).toContainText("license header");
  // ask the agent about the other reviewer's thread
  await stub.getByTestId("gh-ask").click();
  await stub.getByTestId("gh-ask-text").fill("Is bob right?");
  await stub.getByTestId("gh-ask-send").click();
  await expect(page.locator('[data-testid="message-agent"][data-status="completed"]').last()).toContainText("Is bob right?", { timeout: 20000 });
  await expect(page.getByTestId("thread-target")).toContainText("thread on c10/xpu/stub.cpp R11");
  // resolve it; it folds
  await stub.getByTestId("gh-resolve").click();
  await expect(stub.getByTestId("gh-thread")).toHaveAttribute("data-resolved", "1");
  await expect(stub.getByTestId("gh-thread-toggle")).toContainText("Resolved by e2e-user");
  await stub.getByTestId("gh-thread-toggle").click(); // unfold to reply
  // reply to it (posted at once)
  await stub.getByTestId("gh-reply").click();
  await stub.getByTestId("gh-reply-text").fill("Yes, on old drivers.");
  await stub.getByTestId("gh-reply-send").click();
  // the reply is posted once the box has closed and the reloaded thread shows it as a comment (the open textarea's
  // text would match "toContainText" on the thread at once, while its height is still about to change twice)
  await expect(stub.getByTestId("gh-reply-text")).toHaveCount(0);
  await expect(stub.locator('[data-testid="gh-thread"] .gh-comment').filter({ hasText: "Yes, on old drivers." })).toHaveCount(1);
  // select two added lines (drag) → ask the agent about them; each row is located when the pointer goes to it
  const added = stub.locator('[data-testid="pr-diff-row"].add');
  await expect(added).toHaveCount(2);
  await added.nth(0).hover({ position: { x: 60, y: 10 } });
  await page.mouse.down();
  await added.nth(1).hover({ position: { x: 60, y: 10 } });
  await page.mouse.up();
  await expect(page.getByTestId("pr-composer")).toContainText("Lines R11–R12");
  // a suggested change from the selected lines
  await page.getByTestId("pr-suggest").click();
  await expect(page.getByTestId("pr-composer-text")).toHaveValue("```suggestion\n  if (ok)\n    call();\n```");
  await page.getByTestId("pr-composer-text").fill("Why guard call()?");
  await page.getByTestId("pr-composer-text").fill("Why guard call()?");
  await page.getByTestId("pr-ask-lines").click();
  await expect(page.locator('[data-testid="message-agent"][data-status="completed"]').last()).toContainText("Why guard call()?", { timeout: 20000 });
  await expect(page.getByTestId("thread-target")).toContainText("c10/xpu/stub.cpp R11–R12");
  await expect(page.getByTestId("thread-quote")).toContainText("+  if (ok)");
  // ask the agent about one file's changes as a whole
  await stub.getByTestId("pr-file-ask").click();
  await page.getByTestId("pr-file-composer-text").fill("Summarize this file's change");
  await page.getByTestId("pr-file-composer-ask").click();
  await expect(page.locator('[data-testid="message-agent"][data-status="completed"]').last()).toContainText("Summarize this file's change", { timeout: 20000 });
  await expect(page.getByTestId("thread-target").last()).toContainText("all of this file's changes");
  // side by side; comment on a deleted line (left side) → pending
  await page.getByTestId("pr-layout-split").click();
  await expect(stub.getByTestId("pr-diff-split")).toBeVisible();
  // GitHub's metrics: 20px code lines, line numbers in fixed >= 50px columns that never wrap
  const metrics = await stub.getByTestId("pr-diff-split").evaluate((el) => [...el.querySelectorAll("tr[data-testid=pr-diff-row]")].map((tr) => [
    Math.round(tr.querySelector("td.no")!.getBoundingClientRect().width), Math.round(tr.getBoundingClientRect().height)]));
  expect(metrics.length).toBeGreaterThan(2);
  expect(metrics.filter(([w, h]) => w < 50 || h !== 20)).toEqual([]);
  await stub.locator('td.code.left.del').first().click();
  await expect(page.getByTestId("pr-composer")).toContainText("Line L11");
  await page.getByTestId("pr-composer-text").fill("Keep the unconditional call for the stub?");
  await page.getByTestId("pr-add-comment").click();
  await expect(stub.getByTestId("pr-draft")).toContainText("Keep the unconditional call");
  await expect(page.getByTestId("pr-finish-review")).toContainText("Finish review (2)");
  // a second one, then delete it
  await stub.locator('td.code.right.add').first().click();
  await page.getByTestId("pr-composer-text").fill("throwaway");
  await page.getByTestId("pr-add-comment").click();
  await expect(stub.getByTestId("pr-draft")).toHaveCount(2);
  await stub.getByTestId("pr-draft").filter({ hasText: "throwaway" }).getByTestId("pr-draft-delete").click();
  await expect(stub.getByTestId("pr-draft")).toHaveCount(1);
  // pending comments survive a reload
  await page.reload();
  await page.locator('[data-testid="doc-tab"][data-ws="github"]').click();
  await page.getByTestId("pr-tab-files").click();
  await expect(page.getByTestId("pr-draft")).toHaveCount(2);
  await expect(page.getByTestId("pr-layout-split")).toHaveAttribute("aria-selected", "true"); // layout remembered
  // finish the review: request changes with a summary → one review on GitHub
  await page.getByTestId("pr-finish-review").click();
  await expect(page.getByTestId("pr-submit")).toContainText("posted on GitHub as e2e-user");
  await page.getByTestId("pr-submit-body").fill("Nice, one question.");
  await page.getByTestId("pr-event-request_changes").check();
  await page.getByTestId("pr-submit-send").click();
  await expect(page.getByTestId("pr-notice")).toContainText("Review published on GitHub");
  await expect(page.getByTestId("pr-draft")).toHaveCount(0);
  const posted = await (await page.request.get("/fake-github/posted")).json();
  const muts = posted.filter((x: any) => x.mutation && x.mutation !== "ToDraft").map((x: any) => x.mutation); // (ToDraft: an earlier test)
  expect(muts).toEqual(["Resolve", "Unresolve", "MarkViewed", "MarkUnviewed", "Resolve", "AddReview", "AddThread", "AddThread", "Submit"]);
  const threads = posted.filter((x: any) => x.mutation === "AddThread").map((x: any) => x.variables);
  expect(threads).toContainEqual({ review: "PRR_e2e", path: "docs/xpu.md", body: "Please add a license header.", subject: "FILE" });
  expect(threads).toContainEqual({ review: "PRR_e2e", path: "c10/xpu/stub.cpp", body: "Keep the unconditional call for the stub?", line: 11, side: "LEFT", subject: "LINE" });
  expect(posted.find((x: any) => x.mutation === "Submit").variables).toEqual({ review: "PRR_e2e", event: "REQUEST_CHANGES", body: "Nice, one question." });
  expect(posted.find((x: any) => x.path?.endsWith("/replies")).body).toEqual({ body: "Yes, on old drivers." });
  expect(posted.find((x: any) => x.path?.endsWith("/issues/101/comments")).body).toEqual({ body: "Thanks, looking now." });
  await page.getByTestId("pr-layout-unified").click();
  // the tab is remembered across reloads, and the wiki choice too
  await page.reload();
  await expect(page.locator('[data-testid="doc-tab"][data-ws="github"]')).toContainText("#101");
  await page.locator('[data-testid="doc-tab"][data-ws="github"]').click();
  await expect(page.getByTestId("pr-title")).toBeVisible();
  await expect(page.getByTestId("pr-choose-wiki")).toHaveCount(0);
  await expect(page.getByTestId("pr-wiki-select")).toBeVisible();
  // close the PR tab
  await page.locator('[data-testid="doc-tab"][data-ws="github"]').getByTestId("doc-tab-close").click();
  await expect(page.locator('[data-testid="doc-tab"][data-ws="github"]')).toHaveCount(0);
  await signOut(page);
});

// e2e shard split: the tests from here on pass without the ones above (scripts/test.sh --e2e may run them on a server of their own)
test("GitHub PR tab: the Overview reads like GitHub's Conversation tab — timeline events, merge box, side column, Write / Preview, Load more", async ({ page }) => {
  await ensureGithubSignIn(page);
  await page.emulateMedia({ colorScheme: "light" });
  await page.goto("/");
  await page.getByTestId("login-github").click();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  await page.getByTestId("activity-reviews").click();
  await page.locator('[data-testid="review-pr"][data-number="101"] .review-pr-title').click();
  // the header: state, who wants to merge how many commits from which branch into which
  await expect(page.getByTestId("pr-state")).toHaveText("Open");
  await expect(page.getByTestId("pr-meta")).toContainText("alice wants to merge 2 commits into main from fix-101");
  // the description is the first comment box; then everything in time order, events as one-line items
  const conv = page.getByTestId("pr-conversation");
  await expect(conv.getByTestId("pr-desc-box")).toContainText("alice commented");
  await expect(conv.getByTestId("pr-desc-box")).toContainText("Contributor");
  const order = async () => conv.locator(':scope > [data-testid]').evaluateAll((els) => els.map((e) => `${e.getAttribute("data-testid")}:${e.getAttribute("data-kind") ?? ""}`));
  await expect.poll(async () => (await order()).slice(0, 10)).toEqual(["pr-desc-box:", "pr-conv-event:commits", "pr-conv-event:renamed", "pr-conv-event:review_requested", "pr-conv-event:labels",
    "pr-conv-event:assigned", "pr-conv-item:comment", "pr-conv-event:force_pushed", "pr-conv-item:review", "pr-conv-event:cross_referenced"]); // (then comments other tests posted)
  const ev = (kind: string) => conv.locator(`[data-testid="pr-conv-event"][data-kind="${kind}"]`);
  await expect(ev("commits")).toContainText("alice added 2 commits");
  await expect(ev("commits").getByTestId("pr-conv-commit")).toHaveText([/Lazy-load the Level Zero stub/, /Add a null check/]);
  await expect(ev("commits").getByTestId("pr-conv-commit-ci").first()).toHaveAttribute("data-state", "success");
  await expect(ev("commits").getByTestId("pr-conv-commit").last().getByTestId("pr-conv-commit-ci")).toHaveAttribute("data-state", "failure");
  await expect(ev("renamed")).toContainText("changed the title Fix the lazy stub [xpu] Fix the lazy Level Zero stub");
  await expect(ev("review_requested")).toContainText("alice requested a review from bob and e2e-user");
  await expect(ev("labels")).toContainText("pytorch-botbot added module: xpuopen source and removed in progress labels");
  await expect(ev("assigned")).toContainText("metadev assigned alice");
  await expect(ev("force_pushed")).toContainText("alice force-pushed the fix-101 branch from bbbbbbb to abc1234");
  await expect(ev("cross_referenced")).toContainText("carol mentioned this pull request");
  await expect(ev("cross_referenced").locator('a[data-pr="intel/torch-xpu-ops/201"]')).toContainText("Speed up GEMM tiling");
  // a comment from a bot, a review with its line comment: the code it is about, the reply in its thread
  await expect(conv.locator('[data-testid="pr-conv-item"][data-kind="comment"]').first()).toContainText("pytorch-botbot commented");
  const reviewItem = conv.locator('[data-testid="pr-conv-item"][data-kind="review"]');
  await expect(reviewItem).toContainText("bob requested changes");
  if ((await reviewItem.getByTestId("pr-conv-line").getAttribute("data-resolved")) === "1") await reviewItem.getByTestId("pr-conv-toggle").click(); // (resolved by an earlier test: folded)
  await expect(reviewItem.getByTestId("pr-conv-hunk")).toContainText("if (ok)");
  await expect(reviewItem.getByTestId("pr-conv-first")).toContainText("Is ok ever false?");
  await expect(reviewItem.getByTestId("pr-conv-reply").filter({ hasText: "Only without a driver." })).toHaveCount(1); // (an earlier test replied too)
  // the merge box, as GitHub's: reviews (bob's change request counts for nothing without write access here), a
  // workflow awaiting approval, checks by group (failing first) with workflow / job (event) and their times, conflicts
  const merge = page.getByTestId("pr-merge-box");
  await expect(merge.getByTestId("pr-merge-reviews")).toContainText("Changes reviewed");
  await expect(merge.getByTestId("pr-merge-reviews")).toContainText("No applicable reviews submitted by reviewers with write access.");
  const changeGroup = merge.locator('[data-testid="pr-merge-review-group"][data-group="changes"]');
  await expect(changeGroup).toContainText("1 change request");
  await changeGroup.getByRole("button").click();
  await expect(changeGroup.locator(".ghc-mb-reviewers")).toContainText("bob");
  await merge.getByTestId("pr-merge-reviews-toggle").click();
  await expect(changeGroup.locator(".ghc-mb-reviewers")).toHaveCount(0);
  await expect(merge.getByTestId("pr-merge-approval")).toContainText("1 workflow awaiting approval");
  await expect(merge.getByTestId("pr-merge-checks")).toContainText("Some checks were not successful");
  await expect(merge.getByTestId("pr-merge-checks")).toContainText("1 failing, 1 skipped, and 1 successful checks");
  await expect(merge.getByTestId("pr-check-group")).toHaveText([/1 failing check/, /1 successful check/, /1 skipped check/]);
  await expect(merge.getByTestId("pr-checks").locator("li")).toHaveCount(3);
  await expect(merge.getByTestId("pr-checks").locator("li").first()).toHaveAttribute("data-state", "failure");
  await expect(merge.getByTestId("pr-checks").locator("li").first()).toContainText("pull / xpu-test (pull_request) Failing after 3m");
  await expect(merge.getByTestId("pr-checks").locator("li").nth(1)).toContainText("lint Successful in 42s");
  await expect(merge.getByTestId("pr-checks").locator("li").first().getByTestId("pr-ci-ask-one")).toBeVisible();
  await merge.locator('[data-testid="pr-check-group"][data-group="successful"]').getByRole("button").first().click(); // a group folds
  await expect(merge.getByTestId("pr-checks").locator("li")).toHaveCount(2);
  await merge.locator('[data-testid="pr-check-group"][data-group="successful"]').getByRole("button").first().click();
  await expect(merge.getByTestId("pr-ci-open")).toBeVisible();
  await expect(merge.getByTestId("pr-merge-state")).toContainText("This branch has no conflicts with the base branch");
  await expect(merge.getByTestId("pr-merge-state")).toContainText("Merging is blocked");
  // merging is blocked: the merge button (GitHub's default method of the repository) is disabled
  await expect(merge.getByTestId("pr-merge-btn")).toHaveText("Squash and merge");
  await expect(merge.getByTestId("pr-merge-btn")).toBeDisabled();
  await merge.getByTestId("pr-merge-cli-toggle").click();
  await expect(merge.getByTestId("pr-merge-cli")).toContainText("gh pr merge 101 --repo pytorch/pytorch --squash");
  await merge.getByTestId("pr-checks-toggle").click();
  await expect(merge.getByTestId("pr-checks")).toHaveCount(0);
  await merge.getByTestId("pr-checks-toggle").click();
  // approve the held workflow runs
  await merge.getByTestId("pr-approve-workflows").click();
  await expect.poll(async () => (await (await page.request.get("/fake-github/posted")).json()).some((x: any) => x.method === "POST" && x.path === "repos/pytorch/pytorch/actions/runs/950/approve")).toBe(true);
  await expect(merge.getByTestId("pr-merge-approval")).toHaveCount(0);
  // the side column, in GitHub's order (the app's Contributors after it)
  const side = page.locator(".ghc-side > section");
  await expect.poll(() => side.evaluateAll((els) => els.map((e) => e.getAttribute("data-testid")))).toEqual(
    ["pr-reviewers", "pr-assignees", "pr-labels", "pr-milestone", "pr-development", "pr-participants", "pr-contributors"]);
  await expect(page.locator('[data-testid="pr-review-item"][data-state="CHANGES_REQUESTED"]')).toContainText("bob");
  await expect(page.getByTestId("pr-requested")).toContainText("e2e-user");
  await expect(page.getByTestId("pr-assignees")).toContainText("alice");
  await expect(page.getByTestId("pr-labels").locator(".ghc-chip")).toHaveText("module: xpu");
  await expect(page.getByTestId("pr-milestone")).toContainText("2.10.0");
  await expect(page.getByTestId("pr-development")).toContainText("XPU OOM on large batch");
  await expect(page.getByTestId("pr-participants")).toContainText("5 participants");
  await expect(page.getByTestId("pr-participants").getByTestId("gh-avatar")).toHaveCount(5);
  // ⚙ Assignees: the menu lists who is assigned (checked) and who can be; a click assigns or unassigns on GitHub
  const posted = async () => (await (await page.request.get("/fake-github/posted")).json()) as any[];
  await page.getByTestId("pr-assignees-edit").click();
  const asg = page.getByTestId("pr-assignees-menu");
  await expect(asg.getByTestId("pr-assignees-item").first()).toContainText("alice");
  await expect(asg.getByTestId("pr-assignees-item").first()).toHaveAttribute("aria-selected", "true");
  await asg.getByTestId("pr-assignees-filter").fill("alb");
  await expect(asg.getByTestId("pr-assignees-item").filter({ hasText: "albanD" })).toHaveAttribute("aria-selected", "false");
  await asg.getByTestId("pr-assignees-item").filter({ hasText: "albanD" }).click();
  await expect(asg.getByTestId("pr-assignees-item").filter({ hasText: "albanD" })).toHaveAttribute("aria-selected", "true");
  await expect.poll(async () => (await posted()).some((x) => x.path === "repos/pytorch/pytorch/issues/101/assignees" && x.method === "POST" && x.body.assignees[0] === "albanD")).toBe(true);
  await page.keyboard.press("Escape");
  await expect(asg).toHaveCount(0);
  await expect(page.getByTestId("pr-assignees").locator(".ghc-people")).toContainText("albanD");
  // someone GitHub will not assign: the error says why, nothing is shown as assigned
  await page.getByTestId("pr-assignees-edit").click();
  await asg.getByTestId("pr-assignees-filter").fill("nobody");
  await asg.getByTestId("pr-assignees-item").filter({ hasText: "nobody" }).click();
  await expect(page.getByText(/GitHub did not assign nobody/)).toBeVisible();
  await expect(asg.getByTestId("pr-assignees-item").filter({ hasText: "nobody" })).toHaveAttribute("aria-selected", "false");
  await asg.getByTestId("pr-assignees-filter").fill("");
  await asg.getByTestId("pr-assignees-item").filter({ hasText: "albanD" }).click(); // unassign again
  await expect.poll(async () => (await posted()).some((x) => x.path === "repos/pytorch/pytorch/issues/101/assignees" && x.method === "DELETE" && x.body.assignees[0] === "albanD")).toBe(true);
  await page.mouse.click(5, 5); // a click elsewhere closes the menu
  await expect(asg).toHaveCount(0);
  await expect(page.getByTestId("pr-assignees").locator(".ghc-people")).not.toContainText("albanD");
  // ⚙ Labels: the repository's labels, with their colour and description
  await page.getByTestId("pr-labels-edit").click();
  const lab = page.getByTestId("pr-labels-menu");
  await expect(lab.getByTestId("pr-labels-item").filter({ hasText: "module: xpu" })).toHaveAttribute("aria-selected", "true");
  await lab.getByTestId("pr-labels-filter").fill("topic");
  await expect(lab.getByTestId("pr-labels-item").filter({ hasText: "topic: not user facing" })).toContainText("No release note");
  await lab.getByTestId("pr-labels-filter").press("Enter");
  await expect.poll(async () => (await posted()).some((x) => x.path === "repos/pytorch/pytorch/issues/101/labels" && x.method === "POST" && x.body.labels[0] === "topic: not user facing")).toBe(true);
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("pr-labels").locator(".ghc-chip")).toHaveText(["module: xpu", "topic: not user facing"]);
  await page.getByTestId("pr-labels-edit").click();
  await lab.getByTestId("pr-labels-item").filter({ hasText: "topic: not user facing" }).click(); // remove it again
  await expect.poll(async () => (await posted()).some((x) => x.method === "DELETE" && x.path === "repos/pytorch/pytorch/issues/101/labels/topic%3A%20not%20user%20facing")).toBe(true);
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("pr-labels").locator(".ghc-chip")).toHaveText(["module: xpu"]); // (an array: the removed chip may still be shown for a moment)
  // the comment box: Write / Preview (rendered like the comments), the text stays
  await page.getByTestId("pr-conv-text").fill("Looks **good**, see #555");
  await page.getByTestId("pr-conv-preview-tab").click();
  await expect(page.getByTestId("pr-conv-preview").locator("strong")).toHaveText("good");
  await expect(page.getByTestId("pr-conv-preview").locator('a[data-pr="pytorch/pytorch/555"]')).toBeVisible();
  await page.getByTestId("pr-conv-write").click();
  await expect(page.getByTestId("pr-conv-text")).toHaveValue("Looks **good**, see #555");
  await page.getByTestId("pr-conv-text").fill("");
  // a line comment's file opens in Files
  await reviewItem.getByTestId("pr-conv-path").click();
  await expect(page.getByTestId("pr-tab-files")).toHaveAttribute("aria-selected", "true");
  await page.getByTestId("pr-tab-overview").click();
  const viewport = page.viewportSize()!;
  await page.setViewportSize({ width: 1440, height: 2400 }); // the whole Overview at once
  await page.getByTestId("pr-overview").evaluate((el) => { el.scrollTop = 0; });
  await page.screenshot({ path: test.info().outputPath("overview-light.png") });
  await page.emulateMedia({ colorScheme: "dark" });
  await page.screenshot({ path: test.info().outputPath("overview-dark.png") });
  await page.emulateMedia({ colorScheme: "light" });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: test.info().outputPath("overview-mobile.png") });
  await page.setViewportSize(viewport);
  // a long timeline: its first and last items, "Load more…" for the middle (60 at a time)
  await page.locator('[data-testid="review-pr"][data-number="104"] .review-pr-title').click();
  await expect(page.getByTestId("pr-title")).toContainText("[inductor] XPU codegen fix");
  const more = page.getByTestId("pr-timeline-more");
  await expect(more).toContainText("70 hidden items");
  await expect(conv.getByTestId("pr-conv-item")).toHaveCount(45);
  await expect(conv).not.toContainText("Successfully rebased (step 40)");
  await more.getByTestId("pr-timeline-load").click();
  await expect(more).toContainText("10 hidden items");
  await expect(conv).toContainText("Successfully rebased (step 40)");
  await more.getByTestId("pr-timeline-load").click();
  await expect(more).toHaveCount(0);
  await expect(conv.getByTestId("pr-conv-item")).toHaveCount(80);
  const steps = await conv.getByTestId("pr-conv-item").evaluateAll((els) => els.map((e) => Number(/step (\d+)/.exec(e.textContent ?? "")?.[1])));
  expect(steps).toEqual([...Array(80).keys()]); // each once, in order
  for (let i = 0; i < 2; i++) await page.locator('[data-testid="doc-tab"][data-ws="github"]').first().getByTestId("doc-tab-close").click();
  await signOut(page);
});

test("PR Review cache: a PR opens from the local cache, GitHub is checked right after, the tab updates itself (not while you type)", async ({ page }) => {
  await ensureGithubSignIn(page);
  await page.goto("/");
  await page.getByTestId("login-github").click();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  await page.getByTestId("activity-reviews").click();
  const tab = page.locator('[data-testid="doc-tab"][data-ws="github"]');
  const open103 = async () => {
    await page.locator('[data-testid="review-group"] [data-testid="review-pr"][data-number="103"]').click();
    await expect(page.getByTestId("pr-view")).toBeVisible();
  };
  // opened once: from GitHub (and cached); later (memory forgotten, as after a restart) from the cache, checked at once
  await open103();
  await expect(page.locator(".pr-title-row")).toContainText("Add XPU event timing");
  await tab.getByTestId("doc-tab-close").click();
  await page.request.get("/fake-github/forget-memory");
  await open103();
  await expect(page.getByTestId("pr-fresh")).toHaveAttribute("data-state", /cache|current/);
  await expect(page.getByTestId("pr-fresh")).toHaveAttribute("data-state", "current", { timeout: 15000 }); // nothing changed
  await tab.getByTestId("doc-tab-close").click();
  // it changes on GitHub while cached: the tab opens with the cached copy, then updates itself
  await page.request.get("/fake-github/rename-pr?n=103&title=" + encodeURIComponent("Add XPU event timing (v2)"));
  await page.request.get("/fake-github/forget-memory");
  await open103();
  await expect(page.locator(".pr-title-row")).toContainText("Add XPU event timing (v2)", { timeout: 15000 });
  await expect(page.getByTestId("pr-fresh")).toHaveAttribute("data-state", "updated");
  await tab.getByTestId("doc-tab-close").click();
  // while you write a comment (unsent text is kept, also when the tab closes): a note offers the reload, your text stays
  await open103();
  await page.getByTestId("pr-conv-text").fill("half-written thought");
  await tab.getByTestId("doc-tab-close").click();
  await page.request.get("/fake-github/rename-pr?n=103&title=" + encodeURIComponent("Add XPU event timing (v3)"));
  await page.request.get("/fake-github/forget-memory");
  await open103();
  await expect(page.getByTestId("pr-conv-text")).toHaveValue("half-written thought");
  await expect(page.getByTestId("pr-updated-note")).toBeVisible({ timeout: 15000 });
  await expect(page.locator(".pr-title-row")).toContainText("(v2)");
  await page.getByTestId("pr-updated-reload").click();
  await expect(page.locator(".pr-title-row")).toContainText("(v3)");
  await expect(page.getByTestId("pr-conv-text")).toHaveValue("half-written thought");
  await page.getByTestId("pr-conv-text").fill("");
  await tab.getByTestId("doc-tab-close").click();
  // ⚙ → Cache: usage, clear
  await page.getByTestId("reviews-settings").click();
  await page.getByTestId("reviews-settings-cache").click();
  await expect(page.getByTestId("cache-usage")).toContainText("pull request(s)");
  await expect(page.getByTestId("cache-dir")).toHaveValue(/github-cache$/);
  await page.getByTestId("cache-clear").click();
  await expect(page.getByTestId("cache-usage")).toContainText("0 pull request(s)");
  await page.getByTestId("reviews-settings-priority").click();
  await page.getByTestId("reviews-settings").click();
  await page.request.get("/fake-github/rename-pr?n=103&title=" + encodeURIComponent("Add XPU event timing"));
  await signOut(page);
});

test("GitHub PR tab: agent review → suggested comments in the diff; discuss, apply or discard; only applied ones are published", async ({ page }) => {
  await ensureGithubSignIn(page);
  await page.goto("/");
  await page.getByTestId("login-github").click();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  await page.getByTestId("activity-reviews").click();
  await page.locator('[data-testid="review-pr"][data-number="101"]').click();
  // the wiki is chosen in an earlier test; run on its own, choose it here
  await expect(page.getByTestId("pr-wiki-select").or(page.getByTestId("pr-wiki-use"))).toBeVisible({ timeout: 15000 });
  if (await page.getByTestId("pr-wiki-use").isVisible()) await page.getByTestId("pr-wiki-use").click();
  await expect(page.getByTestId("pr-wiki-select")).toBeVisible({ timeout: 10000 });
  const before = (await (await page.request.get("/fake-github/posted")).json()).length;
  await page.getByTestId("pr-agent-review").click();
  await expect(page.getByTestId("pr-agent-review-question")).toHaveValue(/Review this pull request/);
  const reviewPicker = page.getByTestId("pr-agent-review-sheet").getByTestId("agent-picker");
  await reviewPicker.getByTestId("agent-picker-button").click();
  await page.getByTestId("agent-picker-edit-provider").selectOption("opencode");
  await page.getByTestId("agent-picker-edit-model").selectOption("fake/beta");
  await page.getByTestId("agent-picker-edit-instructions").fill("Check the examples too.");
  await page.getByTestId("pr-agent-review-question").click();
  await page.getByTestId("pr-agent-review-start").click();
  await expect(page.getByTestId("pr-agent-review-done")).toContainText("suggested 2 comment(s)", { timeout: 25000 });
  const receipt = page.getByTestId("pr-agent-review-done").getByTestId("agent-receipt");
  await expect(receipt.getByTestId("agent-receipt-model")).toHaveAttribute("title", "fake/beta");
  await expect(receipt.getByTestId("agent-receipt-instructions")).toHaveAttribute("title", "Check the examples too.");
  // A different discussion may still be selected. Find this review by its saved instructions.
  await page.getByTestId("mode-flat").click();
  const reviewAnswer = page.locator('[data-testid="message-agent"][data-status="completed"]').filter({
    has: page.locator('[data-testid="agent-receipt-instructions"][title="Check the examples too."]'),
  });
  await expect(reviewAnswer).toContainText(/2 suggested comment\(s\) were added to the diff|added to the diff \(Files\) as suggestions/);
  await expect(reviewAnswer).not.toContainText("is this guard needed"); // the JSON is not shown
  await page.getByTestId("mode-individual").click(); // the follow-up below checks its thread target
  await page.getByTestId("pr-tab-files").click();
  const agent = page.locator('[data-testid="pr-draft"][data-origin="agent"]');
  await expect(agent).toHaveCount(2);
  await expect(agent.first()).toHaveAttribute("data-decision", "proposed");
  await expect(page.getByTestId("pr-undecided")).toContainText("2 agent suggestion(s) to decide");
  // the Reviews list: a filter for the PRs the agent reviewed whose suggestions wait for you
  await page.getByTestId("reviews-refresh").click();
  await openReviewFilters(page);
  const waiting = page.getByTestId("reviews-agent-waiting");
  await expect(page.locator("label", { has: waiting })).toContainText("agent reviewed (1)", { timeout: 15000 });
  await waiting.check();
  await expect(page.getByTestId("review-pr")).toHaveCount(1);
  await expect(page.getByTestId("review-pr")).toHaveAttribute("data-number", "101");
  await expect(page.getByTestId("review-agent-waiting")).toContainText("2 suggestions to confirm");
  await waiting.uncheck();
  await expect(page.getByTestId("pr-finish-review")).toHaveText(/^Finish review ▾$/); // nothing to publish yet
  const line = agent.filter({ hasText: "is this guard needed?" });
  const file = agent.filter({ hasText: "Line 9999: Agent: consider a test." });
  await expect(page.locator('[data-file="c10/xpu/stub.cpp"] .diff-comment-row').filter({ hasText: "is this guard needed?" })).toHaveCount(1); // under its line
  // discuss a suggestion with the agent
  await line.getByTestId("pr-draft-ask").click();
  await page.getByTestId("pr-draft-ask-text").fill("Is the guard really redundant?");
  await page.getByTestId("pr-draft-ask-send").click();
  await expect(page.locator('[data-testid="message-agent"][data-status="completed"]').last()).toContainText("Is the guard really redundant?", { timeout: 20000 });
  await expect(page.getByTestId("thread-target").last()).toContainText("suggested comment on c10/xpu/stub.cpp R");
  // decide: apply one, discard the other
  await line.getByTestId("pr-draft-accepted").click();
  await expect(line).toHaveAttribute("data-decision", "accepted");
  await file.getByTestId("pr-draft-discarded").click();
  await expect(file).toHaveAttribute("data-decision", "discarded");
  await expect(page.getByTestId("pr-finish-review")).toContainText("Finish review (1)");
  await page.getByTestId("pr-finish-review").click();
  await page.getByTestId("pr-submit-send").click();
  await expect(page.getByTestId("pr-notice")).toContainText("Review published on GitHub");
  await expect(page.getByTestId("pr-draft")).toHaveCount(0);
  await expect(page.locator("label", { has: page.getByTestId("reviews-agent-waiting") })).toContainText("agent reviewed (0)", { timeout: 15000 }); // decided: the list follows
  const posted = (await (await page.request.get("/fake-github/posted")).json()).slice(before);
  const threads = posted.filter((x: any) => x.mutation === "AddThread").map((x: any) => x.variables);
  expect(threads).toHaveLength(1);
  expect(threads[0]).toMatchObject({ path: "c10/xpu/stub.cpp", body: "Agent: is this guard needed?", side: "RIGHT", subject: "LINE" });
  await page.locator('[data-testid="doc-tab"][data-ws="github"]').getByTestId("doc-tab-close").click();
  await signOut(page);
});

test("review learning: severity, edits and discard reasons are learned; you accept the lessons; teach one; the next agent review uses them", async ({ page }) => {
  await ensureGithubSignIn(page);
  await page.goto("/");
  await page.getByTestId("login-github").click();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  await page.getByTestId("activity-reviews").click();
  // start from no lessons waiting for you (earlier tests may have left some): the badge must come from this review
  await page.getByTestId("reviews-settings").click();
  await page.getByTestId("reviews-settings-learning").click();
  const lbox = page.getByTestId("learning-settings");
  // a distill an earlier test started may still be running: let it finish before clearing what it proposes
  await expect(lbox.getByTestId("learning-distill")).not.toHaveText("Learning…", { timeout: 30000 });
  await lbox.getByTestId("learning-filter-proposed").click();
  while ((await lbox.locator('[data-testid="learning-lesson"][data-status="proposed"]').count()) > 0) {
    const n = await lbox.locator('[data-testid="learning-lesson"][data-status="proposed"]').count();
    await lbox.locator('[data-testid="learning-lesson"][data-status="proposed"]').first().getByTestId("learning-reject").click();
    await expect(lbox.locator('[data-testid="learning-lesson"][data-status="proposed"]')).toHaveCount(n - 1);
  }
  await lbox.getByTestId("learning-filter-rejected").click();
  while ((await lbox.locator('[data-testid="learning-lesson"][data-status="rejected"]').count()) > 0) { // rejected ones are never proposed again
    const n = await lbox.locator('[data-testid="learning-lesson"][data-status="rejected"]').count();
    await lbox.locator('[data-testid="learning-lesson"][data-status="rejected"]').first().getByTestId("learning-delete").click();
    await expect(lbox.locator('[data-testid="learning-lesson"][data-status="rejected"]')).toHaveCount(n - 1);
  }
  await page.getByTestId("reviews-settings-priority").click();
  await page.getByTestId("reviews-settings").click();
  await expect(page.getByTestId("reviews-learning-badge")).toHaveCount(0);
  await page.locator('[data-testid="review-pr"][data-number="101"]').click();
  await expect(page.getByTestId("pr-wiki-select").or(page.getByTestId("pr-wiki-use"))).toBeVisible({ timeout: 15000 });
  if (await page.getByTestId("pr-wiki-use").isVisible()) await page.getByTestId("pr-wiki-use").click();
  await expect(page.getByTestId("pr-wiki-select")).toBeVisible({ timeout: 10000 });
  await page.getByTestId("pr-agent-review").click();
  await page.getByTestId("pr-agent-review-start").click();
  await expect(page.getByTestId("pr-agent-review-done")).toContainText("suggested 2 comment(s)", { timeout: 25000 });
  await page.getByTestId("pr-tab-files").click();
  const agent = page.locator('[data-testid="pr-draft"][data-origin="agent"]');
  const byId = async (text: string) => page.locator(`[data-testid="pr-draft"][data-id="${await agent.filter({ hasText: text }).getAttribute("data-id")}"]`);
  const line = await byId("is this guard needed?");
  const file = await byId("consider a test");
  // the agent rates each comment
  await expect(line.getByTestId("pr-draft-severity")).toHaveText("nit · style");
  await expect(file.getByTestId("pr-draft-severity")).toHaveText("major · tests");
  // edit one: the agent's text is kept and can be shown
  await file.getByRole("button", { name: "Edit" }).click();
  await file.locator("textarea").fill("Please add an XPU test for the stub.");
  await file.getByRole("button", { name: "Save" }).click();
  await expect(file.getByTestId("pr-draft-edited")).toBeVisible();
  await file.getByTestId("pr-draft-edited").click();
  await expect(file.getByTestId("pr-draft-original")).toContainText("The agent wrote: Line 9999: Agent: consider a test.");
  await file.getByTestId("pr-draft-accepted").click();
  // discard the other, saying why (one click)
  await line.getByTestId("pr-draft-discarded").click();
  await expect(line.getByTestId("pr-draft-reasons")).toBeVisible();
  await line.getByTestId("pr-draft-reason-nitpick").click();
  await expect(line.getByTestId("pr-draft-reason-nitpick")).toHaveAttribute("aria-pressed", "true");
  // teach: a lesson from your own wording, drafted by the model
  await file.getByTestId("teach").click();
  await file.getByTestId("teach-draft").click();
  await expect(file.getByTestId("teach-text")).toHaveValue("Learned: Please add an XPU test for the stub.");
  await file.getByTestId("teach-save").click();
  await expect(file.getByTestId("teach-done")).toBeVisible();
  await page.getByTestId("pr-finish-review").click();
  await page.getByTestId("pr-submit-send").click();
  await expect(page.getByTestId("pr-notice")).toContainText("The agent learns from 2 of its suggestion(s)");
  // the lessons are proposed in the background, seconds after the publish answer. Reload while that runs: the page
  // did not start it, yet the ⚙ badge follows on its own (the summary says a distill is running)
  await expect(page.getByTestId("reviews-learning-badge")).toHaveCount(0);
  await page.reload();
  await expect(page.getByTestId("reviews-panel")).toBeVisible({ timeout: 15000 });
  await expect(page.getByTestId("reviews-learning-badge")).toHaveCount(0); // still distilling (the fake model takes 4 s)
  await expect(page.getByTestId("reviews-learning-badge")).toBeVisible({ timeout: 20000 });
  await page.getByTestId("reviews-settings").click();
  await page.getByTestId("reviews-settings-learning").click();
  const box = page.getByTestId("learning-settings");
  await box.getByTestId("learning-filter-proposed").click();
  const guard = box.getByTestId("learning-lesson").filter({ hasText: "Skip questions about guards; the user discards them." });
  await expect(guard).toHaveAttribute("data-status", "proposed");
  await guard.getByTestId("learning-evidence").click();
  await expect(guard.getByTestId("learning-cases")).toContainText("discarded: Nitpick");
  await guard.getByTestId("learning-accept").click();
  await box.getByTestId("learning-filter-active").click();
  await expect(box.getByTestId("learning-lesson").filter({ hasText: "Skip questions about guards" })).toHaveAttribute("data-status", "active");
  await expect(box.getByTestId("learning-lesson").filter({ hasText: "Learned: Please add an XPU test" })).toBeVisible();
  await expect(box.getByTestId("learning-stats").filter({ hasText: "pytorch/pytorch" })).toContainText("discarded");
  await page.getByTestId("reviews-settings").click();
  // the next agent review uses them
  await page.getByTestId("pr-agent-review").click();
  await page.getByTestId("pr-agent-review-start").click();
  await expect(page.getByTestId("pr-agent-review-done")).toBeVisible({ timeout: 25000 });
  await expect(page.getByTestId("pr-agent-review-lessons")).toContainText(/used [2-9] lesson\(s\) from your earlier reviews/);
  await page.getByTestId("pr-agent-review-lessons").locator("summary").click();
  await expect(page.getByTestId("pr-agent-review-lessons")).toContainText("Skip questions about guards");
  // leave the PR as it was for the next tests
  await page.getByTestId("pr-tab-files").click();
  while ((await agent.count()) > 0) {
    const n = await agent.count();
    await agent.first().getByTestId("pr-draft-delete").click();
    await expect(agent).toHaveCount(n - 1);
  }
  await page.getByTestId("reviews-settings").click();
  await page.getByTestId("reviews-settings-learning").click();
  await page.getByTestId("learning-enabled").uncheck();
  await expect(page.getByTestId("learning-enabled")).not.toBeChecked();
  await page.getByTestId("learning-enabled").check();
  await page.getByTestId("reviews-settings-priority").click();
  await page.getByTestId("reviews-settings").click();
  await page.locator('[data-testid="doc-tab"][data-ws="github"]').getByTestId("doc-tab-close").click();
  await signOut(page);
});

test("references in an answer: a link opens its place, a name several files have asks which, the References menu lists them", async ({ page }) => {
  const ws = workspaceDir();
  const dir = path.join(ws, "e2e-refs");
  for (const [sub, title] of [["a", "Notes A"], ["b", "Notes B"]]) {
    fs.mkdirSync(path.join(dir, sub), { recursive: true });
    fs.writeFileSync(path.join(dir, sub, "e2e-refnotes.md"), `# ${title}\n\n## Alpha\n\ntext\n`);
  }
  try {
    await login(page);
    await openGuide(page);
    await page.getByTestId("ask-whole-document").click();
    // the fake agent echoes the question: its links are the answer's
    await page.getByTestId("selection-question").fill(`Refs e2e: see [the capture section](${ws}/docs/guide.md#Capture) and [the notes](/elsewhere/e2e-refnotes.md#Alpha)`);
    await page.getByTestId("selection-send").click();
    const answer = page.locator('[data-testid="message-agent"][data-status="completed"]').last();
    await expect(answer).toContainText("the notes", { timeout: 20000 });
    // the agent's folder was wrong: the file is looked up by its name; two match, you choose
    await answer.getByRole("link", { name: "the notes" }).click();
    await expect(page.getByTestId("ref-picker")).toBeVisible();
    await expect(page.getByTestId("ref-candidate")).toHaveCount(2);
    await page.getByTestId("ref-candidate").filter({ hasText: "e2e-refs/b/e2e-refnotes.md" }).click();
    await expect(page.getByTestId("markdown-body").locator("h1")).toHaveText("Notes B");
    await expect(page.getByTestId("ref-picker")).toHaveCount(0);
    // back in the guide's discussion: References lists both places, choosing one jumps to its section
    await openGuide(page);
    const item = page.getByTestId("thread-item").filter({ hasText: "Refs e2e" });
    await expect(item.or(page.getByTestId("refs-menu"))).toBeVisible(); // the guide's open discussion may come back by itself
    if (await item.count()) await item.click();
    await page.getByTestId("refs-menu").click();
    await expect(page.getByTestId("refs-item")).toHaveCount(2);
    await expect(page.getByTestId("refs-item").first()).toContainText("guide.md › Capture");
    await page.getByTestId("refs-item").first().click();
    await expect(page.getByTestId("markdown-body").locator("h2.waw-target")).toHaveText("Capture");
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test("back / forward after following a link in an answer return to the document you were reading", async ({ page }) => {
  const ws = workspaceDir();
  const dir = path.join(ws, "e2e-nav");
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(path.join(dir, "e2e-navtarget.md"), "# Nav Target\n\n## Beta\n\ntext\n");
  try {
    await login(page);
    await openGuide(page);
    await expect(page.getByTestId("nav-back")).toBeDisabled();
    await page.getByTestId("ask-whole-document").click();
    await page.getByTestId("selection-question").fill(`Nav e2e: see [the target](${ws}/e2e-nav/e2e-navtarget.md#Beta)`);
    await page.getByTestId("selection-send").click();
    const answer = page.locator('[data-testid="message-agent"][data-status="completed"]').last();
    await expect(answer).toContainText("the target", { timeout: 20000 });
    const guideTitle = await page.getByTestId("markdown-body").locator("h1").first().textContent();
    // the link highlight's color and time are set in Appearance
    await page.getByTestId("font-button").click();
    await page.getByTestId("pref-link-hl-color").fill("#ff0000");
    await page.getByTestId("pref-link-hl-time").fill("2");
    await page.getByTestId("font-button").click();
    await answer.getByRole("link", { name: "the target" }).click();
    await expect(page.getByTestId("markdown-body").locator("h1")).toHaveText("Nav Target");
    // a rectangle shows the section the link pointed at, then goes away
    const rect = page.getByTestId("link-highlight");
    await expect(rect).toBeVisible();
    expect(await rect.evaluate((e) => getComputedStyle(e).borderTopColor)).toBe("rgb(255, 0, 0)");
    expect(await rect.evaluate((e) => (e as HTMLElement).style.animationDuration)).toBe("2000ms");
    await expect(rect).toHaveCount(0, { timeout: 4000 });
    await expect(page.getByTestId("nav-forward")).toBeDisabled();
    await page.getByTestId("nav-back").click();
    await expect(page.getByTestId("markdown-body").locator("h1").first()).toHaveText(guideTitle ?? "");
    await expect(page.getByTestId("nav-back")).toBeDisabled();
    // Alt+← works too, also pressed while the step before is still loading the document's discussions (it is
    // shown first): the second step waits for the first instead of finding nothing to go back to
    await page.route("**/documents/*/threads*", async (route) => {
      await new Promise((r) => setTimeout(r, 1500));
      await route.continue().catch(() => undefined);
    });
    await page.getByTestId("nav-forward").click();
    await expect(page.getByTestId("markdown-body").locator("h1")).toHaveText("Nav Target");
    await page.getByTestId("markdown-body").click();
    await page.keyboard.press("Alt+ArrowLeft");
    await expect(page.getByTestId("markdown-body").locator("h1").first()).toHaveText(guideTitle ?? "", { timeout: 10000 });
    await page.unrouteAll({ behavior: "ignoreErrors" });
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

// e2e shard split: the tests from here on pass without the ones above (scripts/test.sh --e2e may run them on a server of their own)
test("references: a link to a section of a Word document (heading text, no id of its own) opens it at that heading", async ({ page }) => {
  const ws = workspaceDir();
  const file = path.join(ws, "docs", "e2e-spec.docx");
  const cp = require("child_process") as typeof import("child_process");
  // Word headings render as <h1><a id="_Toc…"></a>Introduction</h1>
  cp.execFileSync(path.resolve(__dirname, "../../.venv/bin/python"), ["-c", `
import sys; sys.path.insert(0, ${JSON.stringify(path.resolve(__dirname, "../backend"))})
from pathlib import Path
from test_locks_formats import _minimal_docx
h = '</w:t></w:r></w:p><w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:bookmarkStart w:id="0" w:name="_Toc1"/><w:r><w:t>Introduction</w:t></w:r><w:bookmarkEnd w:id="0"/></w:p><w:p><w:r><w:t>The unit'
Path(${JSON.stringify(file)}).write_bytes(_minimal_docx(["Filler paragraph %d." % i for i in range(80)] + [h]))
`]);
  try {
    await login(page);
    await openGuide(page);
    await page.getByTestId("ask-whole-document").click(); // earlier tests reword the guide: no passage to rely on
    await page.getByTestId("selection-question").fill(`Refs e2e docx: see [the introduction](${file}#Introduction)`);
    await page.getByTestId("selection-send").click();
    const answer = page.locator('[data-testid="message-agent"][data-status="completed"]').last();
    await answer.getByRole("link", { name: "the introduction" }).click({ timeout: 20000 });
    await expect(page.getByTestId("markdown-body").locator("h1.waw-target")).toHaveText("Introduction");
  } finally {
    fs.rmSync(file, { force: true });
  }
});

test("review skills: listed per repository, edited in a dialog (checked against the disk), the list shows what the next review gets", async ({ page }) => {
  const dir = path.join(workspaceDir(), ".claude/skills/e2e-pr-review");
  const file = path.join(dir, "SKILL.md");
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(file, "---\nname: e2e-pr-review\ndescription: Review PRs for naming\n---\n\n# Steps\n");
  const other = path.join(workspaceDir(), ".claude/skills/e2e-slides/SKILL.md");
  fs.mkdirSync(path.dirname(other), { recursive: true });
  fs.writeFileSync(other, "---\nname: e2e-slides\ndescription: Convert slides\n---\n");
  try {
    await ensureGithubSignIn(page);
    await page.goto("/");
    await page.getByTestId("login-github").click();
    await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
    await page.getByTestId("activity-reviews").click();
    await page.getByTestId("reviews-settings").click();
    await page.getByTestId("reviews-settings-skills").click();
    const item = page.locator('[data-testid="review-skill"][data-name="e2e-pr-review"]');
    await expect(item).toContainText("Review PRs for naming");
    await expect(page.locator('[data-testid="review-skill"][data-name="e2e-slides"]')).toHaveCount(0); // not about reviews
    await page.getByTestId("review-skills-all").check();
    await expect(page.locator('[data-testid="review-skill"][data-name="e2e-slides"]')).toHaveCount(1);
    // edit and save: the list is read again
    await item.getByTestId("review-skill-edit").click();
    const text = page.getByTestId("review-skill-text");
    await expect(text).toHaveValue(/Review PRs for naming/);
    await text.fill("---\nname: e2e-pr-review\ndescription: Review PRs for XeCore naming\n---\n\n# Steps\n");
    await page.getByTestId("review-skill-save").click();
    await expect(page.getByTestId("review-skills-note")).toContainText("The next review gets “e2e-pr-review”: Review PRs for XeCore naming");
    await expect(item).toContainText("Review PRs for XeCore naming");
    expect(fs.readFileSync(file, "utf-8")).toContain("XeCore");
    // changed on disk meanwhile: the save is refused, Reload from disk reads it
    fs.writeFileSync(file, "---\nname: e2e-pr-review\ndescription: Edited elsewhere\n---\n");
    await text.fill("---\nname: e2e-pr-review\ndescription: Mine\n---\n");
    await page.getByTestId("review-skill-save").click();
    await expect(page.getByTestId("review-skill-error")).toContainText("changed on disk");
    page.once("dialog", (d) => void d.accept());
    await page.getByTestId("review-skill-reload").click();
    await expect(text).toHaveValue(/Edited elsewhere/);
    await page.getByTestId("review-skill-editor").getByRole("button", { name: "Close" }).click();
    await expect(page.getByTestId("review-skill-editor")).toHaveCount(0);
    await page.getByTestId("review-skills-refresh").click();
    await expect(item).toContainText("Edited elsewhere");
    await signOut(page);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
    fs.rmSync(path.dirname(other), { recursive: true, force: true });
  }
});

test("diff line numbers are those of the files (Markdown '---' rules, no final newline) in the wiki diff", async ({ page }) => {
  await login(page);
  const ws = workspaceDir();
  const f = path.join(ws, "docs", "numbers.md");
  const before = ["---", "title: numbers", "---", "# Numbers", "", "intro", "", "---", "", "after rule"].concat(Array.from({ length: 12 }, (_, i) => `p${i + 1}`));
  fs.writeFileSync(f, before.join("\n")); // no final newline
  gitCommitAll(ws, "numbers");
  const after = before.filter((l, i) => i !== 7 && i !== 8); // delete the '---' rule (lines 8-9) …
  after[after.length - 1] = "p12 changed"; // … and change the last line
  fs.writeFileSync(f, after.join("\n"));
  try {
    await page.getByTestId("tree-refresh").click();
    await expect(page.getByTestId("tree-refresh")).toHaveAttribute("data-spinning", "false");
    const dir = page.getByTestId("tree-root").first().locator(".tree-row.dir", { hasText: "docs" }).first();
    if ((await page.getByTestId("tree-file-docs/numbers.md").count()) === 0) await dir.locator(".chev").click();
    await page.getByTestId("tree-file-docs/numbers.md").locator("button.tree-main").click();
    await expect(page.getByTestId("markdown-body").locator("h1")).toHaveText("Numbers"); // opened
    await page.getByTestId("view-diff").click();
    if ((await page.getByTestId("diff-layout-unified").getAttribute("aria-selected")) !== "true") await page.getByTestId("diff-layout-unified").click();
    const rows = page.locator('[data-testid="diff-file"][data-path="docs/numbers.md"] [data-testid="diff-row"]');
    await expect(rows.first()).toBeVisible({ timeout: 15000 });
    // every row's old/new number points at exactly the text shown, in the committed / current file
    const got = await rows.evaluateAll((trs) => trs.map((tr) => {
      const td = tr.querySelectorAll("td");
      return { o: td[0].textContent, n: td[1].textContent, text: (td[2].textContent ?? "").slice(1) };
    }));
    expect(got.length).toBeGreaterThan(4);
    for (const r of got) {
      if (r.o) expect(before[Number(r.o) - 1], `old line ${r.o}`).toBe(r.text.replace(/^ $/, ""));
      if (r.n) expect(after[Number(r.n) - 1], `new line ${r.n}`).toBe(r.text.replace(/^ $/, ""));
    }
    expect(got.some((r) => r.o === "8" && r.text === "---")).toBe(true); // the deleted rule is shown, at its line
    expect(got.some((r) => r.n === "20" && r.text === "p12 changed")).toBe(true);
  } finally {
    fs.rmSync(f, { force: true });
    gitCommitAll(ws, "cleanup numbers");
  }
});

test("projects: add one by cloning a URL, close it, and it stays closed", async ({ page }) => {
  await login(page);
  const parent = path.dirname(workspaceDir());
  const cp = require("child_process") as typeof import("child_process");
  const src = path.join(parent, "clone-src");
  const bare = path.join(parent, "clone-src.git");
  const dest = path.join(parent, "clone-src-copy");
  for (const d of [src, bare, dest]) fs.rmSync(d, { recursive: true, force: true });
  fs.mkdirSync(src);
  fs.writeFileSync(path.join(src, "hello.md"), "# Hello from a clone\n");
  cp.execSync("git init -q && git add -A && git -c user.email=t@e -c user.name=T commit -qm init", { cwd: src });
  cp.execSync(`git clone -q --bare "${src}" "${bare}"`);
  try {
    await expect(page.getByTestId("tree-root")).toHaveCount(1);
    await page.getByTestId("tree-add-folder").click();
    await page.getByTestId("add-folder-path").fill(parent);
    await page.getByTestId("add-folder-path").press("Enter");
    await expect(page.getByTestId("add-folder-selected")).toContainText(parent);
    await page.getByTestId("add-source-url").click();
    await page.getByTestId("clone-url").fill(`file://${bare}`);
    await page.getByTestId("clone-name").fill("clone-src-copy");
    await page.getByTestId("clone-submit").click();
    // cloned and opened as a folder of the window
    await expect(page.getByTestId("tree-root")).toHaveCount(2, { timeout: 30000 });
    await expect(page.getByTestId("add-folder-dialog")).toHaveCount(0);
    expect(fs.existsSync(path.join(dest, "hello.md"))).toBe(true);
    const root = page.getByTestId("tree-root").nth(1);
    await expect(root).toContainText("clone-src-copy");
    // the config.toml folder can be closed too (button present); close the clone
    await expect(page.getByTestId("tree-root").first().locator('[data-testid^="tree-remove-"]')).toHaveCount(1);
    await root.locator(".tree-root").hover();
    await page.getByTestId("tree-remove-clone-src-copy").click();
    await expect(page.getByTestId("confirm-dialog")).toContainText("will not show again");
    await page.getByTestId("confirm-ok").click();
    await expect(page.getByTestId("tree-root")).toHaveCount(1);
    await page.reload();
    await expect(page.getByTestId("tree-root")).toHaveCount(1); // stays closed
  } finally {
    for (const d of [src, bare, dest]) fs.rmSync(d, { recursive: true, force: true });
  }
});

test("reference folders for the agent: add and remove for a wiki folder", async ({ page }) => {
  await login(page);
  const root = page.getByTestId("tree-root").first();
  await root.locator(".tree-root").hover();
  await page.getByTestId("tree-context-root").click();
  const box = page.getByTestId("context-folders");
  await expect(box).toContainText("None yet.");
  await page.getByTestId("context-folder-input").fill("relative/path");
  await page.getByTestId("context-folder-add").click();
  await expect(page.getByTestId("context-folder-error")).toContainText("absolute path");
  await page.getByTestId("context-folder-input").fill("/tmp");
  await page.getByTestId("context-folder-add").click();
  await expect(page.getByTestId("context-folder")).toHaveCount(1);
  await page.keyboard.press("Escape");
  await page.mouse.click(5, 5); // close (backdrop)
  await expect(box).toHaveCount(0);
  await root.locator(".tree-root").hover();
  await page.getByTestId("tree-context-root").click();
  await expect(page.getByTestId("context-folder")).toContainText("/tmp");
  await page.getByTestId("context-folder-remove").click();
  await expect(page.getByTestId("context-folder")).toHaveCount(0);
  // or browse the server's folders: path box, breadcrumbs, filter, then choose
  await page.getByTestId("context-folder-browse").click();
  const picker = page.getByTestId("folder-picker");
  await expect(picker.getByTestId("folder-places")).toContainText("~ home");
  await page.getByTestId("folder-picker-path").fill(path.dirname(workspaceDir()));
  await page.getByTestId("folder-picker-path").press("Enter");
  await page.getByTestId("folder-picker-filter").fill("wik");
  await picker.locator('[data-testid="folder-picker-entry"][data-name="wiki"]').click();
  await expect(page.getByTestId("folder-picker-selected")).toContainText(workspaceDir());
  await page.getByTestId("folder-breadcrumbs").getByRole("button", { name: path.basename(path.dirname(workspaceDir())) }).click();
  await expect(page.getByTestId("folder-picker-selected")).toContainText(path.dirname(workspaceDir()));
  await picker.locator('[data-testid="folder-picker-entry"][data-name="wiki"]').click();
  await page.getByTestId("folder-picker-choose").click();
  await expect(picker).toHaveCount(0);
  await expect(page.getByTestId("context-folder")).toContainText(workspaceDir());
  await page.getByTestId("context-folder-remove").click();
  await expect(page.getByTestId("context-folder")).toHaveCount(0);
});

test("folder chat: talk with a project directly on the Chats page, then distill the conversation into a page", async ({ page }) => {
  const errs: string[] = [];
  page.on("pageerror", (e) => errs.push(String(e)));
  await login(page);
  const out = path.join(workspaceDir(), "chat-notes", "capture-chat.md");
  try {
    // the chat icon on a project in the file tree (or the Chats tab) opens the Chats page for it: just type
    const root = page.getByTestId("tree-root").first();
    await root.locator(".tree-root").hover();
    await page.getByTestId("tree-chats-root").click();
    await expect(page.getByTestId("view-chats")).toHaveClass(/active/);
    await expect(page.getByTestId("chat-new-page")).toBeVisible();
    await expect(page.getByTestId("chat-project")).toHaveValue(await root.getAttribute("data-ws") as string);
    await page.getByTestId("chat-first").fill("Capture chat: how is a graph captured?");
    await page.keyboard.press("Enter");
    const chat = page.getByTestId("chat-view");
    await expect(page.getByTestId("chat-title")).toHaveText("Capture chat: how is a graph captured?");
    await expect(chat.locator('[data-testid="message-agent"][data-status="completed"]')).toContainText("how is a graph captured?", { timeout: 20000 });
    await expect(page.locator('[data-testid="doc-tab"]').filter({ hasText: "Chat" })).toHaveCount(0); // a page of its own, not a document tab
    await page.getByTestId("chat-input").fill("And lowered?");
    await page.getByTestId("chat-send").click();
    await expect(chat.locator('[data-testid="message-agent"][data-status="completed"]')).toHaveCount(2, { timeout: 20000 });
    // distill it into a new page; the change is reviewed in Diff
    await page.getByTestId("chat-action-distill").check();
    await page.getByTestId("chat-target").fill("chat-notes/capture-chat.md");
    await page.getByTestId("chat-action-run").click();
    await expect(chat.locator('[data-testid="message-user"]').last()).toContainText("Distill this conversation into the wiki page `chat-notes/capture-chat.md`.");
    await expect(chat.locator('[data-testid="message-agent"][data-status="completed"]')).toHaveCount(3, { timeout: 20000 });
    await expect(chat.locator('[data-testid="message-agent"]').last()).toContainText("Wrote chat-notes/capture-chat.md from 2 question(s).");
    expect(fs.readFileSync(out, "utf-8")).toContain("- Capture chat: how is a graph captured?");
    await expect(page.getByTestId("chat-acted")).toBeVisible();
    await page.getByTestId("chat-review-changes").click();
    await expect(page.locator('[data-testid="diff-file"][data-path="chat-notes/capture-chat.md"]')).toBeVisible({ timeout: 10000 });
    // back on the Chats page: the project's earlier chats are in the Chat menu; it survives a reload; archive it
    await page.getByTestId("view-chats").click();
    await expect(page.getByTestId("chat-history").locator("option").filter({ hasText: "Capture chat" })).toContainText("(6)");
    await expect(page.getByTestId("chat-history")).not.toHaveValue("");
    await page.getByTestId("chats-new").click();
    await expect(page.getByTestId("chat-new-page")).toBeVisible();
    await page.getByTestId("chat-history").selectOption({ label: "Capture chat: how is a graph captured? (6)" });
    await expect(page.getByTestId("chat-view")).toBeVisible();
    await page.reload();
    await expect(page.getByTestId("chat-view")).toBeVisible({ timeout: 15000 });
    // rename it and star it: the Chat menu lists starred chats apart, first
    page.once("dialog", (d) => void d.accept("Graph capture notes"));
    await page.getByTestId("chat-rename").click();
    await expect(page.getByTestId("chat-title")).toHaveText("Graph capture notes");
    await expect(page.getByTestId("chat-history").locator("optgroup")).toHaveCount(0);
    await page.getByTestId("chat-star").click();
    await expect(page.getByTestId("chat-star")).toHaveAttribute("aria-pressed", "true");
    await expect(page.getByTestId("chat-history").locator('optgroup[label="★ Starred"] option')).toHaveText(["Graph capture notes (6)"]);
    await page.reload();
    await expect(page.getByTestId("chat-star")).toHaveAttribute("aria-pressed", "true", { timeout: 15000 });
    await expect(page.getByTestId("chat-title")).toHaveText("Graph capture notes");
    await page.getByTestId("chat-star").click();
    await expect(page.getByTestId("chat-history").locator("optgroup")).toHaveCount(0);
    await page.getByTestId("chat-archive").click();
    await page.getByTestId("confirm-ok").click();
    await expect(page.getByTestId("chat-new-page")).toBeVisible();
    await expect(page.getByTestId("chat-history").locator("option")).toHaveCount(1); // only "＋ New chat"
    expect(errs).toEqual([]);
  } finally {
    fs.rmSync(path.join(workspaceDir(), "chat-notes"), { recursive: true, force: true });
  }
});

test("folder chat: distill into an HTML page (the chat's form) in a folder picked by browsing, shown rendered in a sandbox", async ({ page }) => {
  const errs: string[] = [];
  page.on("pageerror", (e) => errs.push(String(e)));
  await login(page);
  const out = path.join(workspaceDir(), "docs", "html-distill-graph-pages.html");
  const linked = path.join(workspaceDir(), "docs", "html-distill-links.html");
  fs.writeFileSync(linked, '<!doctype html><html><head><title>Links</title></head><body><p><a id="guide" href="guide.md">The guide</a></p></body></html>\n');
  try {
    await page.getByTestId("view-chats").click();
    await expect(page.getByTestId("chat-new-page")).toBeVisible();
    await page.getByTestId("chat-new-page").getByTestId("answer-format-html").click();
    await page.getByTestId("chat-first").fill("HTML distill: graph pages");
    await page.keyboard.press("Enter");
    const chat = page.getByTestId("chat-view");
    await expect(chat.locator('[data-testid="message-agent"][data-status="completed"]')).toHaveCount(1, { timeout: 20000 });
    // the page's form starts as the chat's (HTML): the suggested page is an .html file; MD switches it back and forth
    await page.getByTestId("chat-action-distill").check();
    await expect(page.getByTestId("chat-distill-format")).toHaveAttribute("data-format", "html");
    await expect(page.getByTestId("chat-target")).toHaveValue("html-distill-graph-pages.html");
    await page.getByTestId("chat-distill-md").click();
    await expect(page.getByTestId("chat-target")).toHaveValue("html-distill-graph-pages.md");
    await page.getByTestId("chat-distill-html").click();
    // browse to the folder of the page
    await page.getByTestId("chat-target-browse").click();
    const picker = page.getByTestId("wiki-folder-picker");
    await picker.locator('[data-testid="wiki-folder-picker-entry"][data-name="docs"]').click();
    await expect(picker.getByTestId("wiki-folder-picker-selected")).toContainText("/docs");
    await picker.getByTestId("wiki-folder-picker-choose").click();
    await expect(page.getByTestId("chat-target")).toHaveValue("docs/html-distill-graph-pages.html");
    await page.getByTestId("chat-action-run").click();
    await expect(chat.locator('[data-testid="message-agent"][data-status="completed"]')).toHaveCount(2, { timeout: 20000 });
    await expect.poll(() => fs.existsSync(out)).toBe(true);
    expect(fs.readFileSync(out, "utf-8")).toContain("<li>HTML distill: graph pages</li>");
    // in the wiki the page is rendered in the sandbox of HTML answers; Source shows its HTML
    if (!(await page.getByTestId("tree-root").first().isVisible())) await page.getByTestId("activity-files").click();
    const dir = page.locator(".tree-row.dir", { hasText: "docs" }).first();
    if ((await page.getByTestId("tree-file-docs/html-distill-graph-pages.html").count()) === 0) await dir.locator(".chev").click();
    await page.getByTestId("tree-file-docs/html-distill-graph-pages.html").click();
    const frame = page.getByTestId("html-file-frame");
    await expect(frame).toHaveAttribute("sandbox", "allow-scripts allow-forms");
    await expect(page.frameLocator('[data-testid="html-file-frame"]').locator("li")).toHaveText("HTML distill: graph pages");
    await expect(page.getByTestId("markdown-body")).toBeHidden();
    await page.getByTestId("html-view-source").click();
    await expect(frame).toHaveCount(0);
    await expect(page.getByTestId("markdown-body")).toContainText("<li>HTML distill: graph pages</li>");
    await page.getByTestId("html-view-rendered").click();
    await expect(frame).toBeVisible();
    // a relative link of a page opens that file of the folder
    await page.getByTestId("tree-file-docs/html-distill-links.html").click();
    await page.frameLocator('[data-testid="html-file-frame"]').locator("#guide").click();
    await expect(page.getByTestId("markdown-body").locator("h1")).toContainText("Guide");
    await expect(frame).toHaveCount(0);
    // archive the chat
    await page.getByTestId("view-chats").click();
    await page.getByTestId("chat-archive").click();
    await page.getByTestId("confirm-ok").click();
    await expect(page.getByTestId("chat-new-page")).toBeVisible();
    expect(errs).toEqual([]);
  } finally {
    fs.rmSync(out, { force: true });
    fs.rmSync(linked, { force: true });
  }
});

test("folder chat: distill into a page of another wiki folder open in the window; its changes are reviewed there", async ({ page }) => {
  const errs: string[] = [];
  page.on("pageerror", (e) => errs.push(String(e)));
  await login(page);
  const ws = workspaceDir();
  const other = path.join(path.dirname(ws), "distill-wiki");
  const cp = require("child_process") as typeof import("child_process");
  fs.rmSync(other, { recursive: true, force: true });
  fs.mkdirSync(path.join(other, "notes"), { recursive: true });
  fs.writeFileSync(path.join(other, "notes", "index.md"), "# Notes\n");
  cp.execSync("git init -q && git config user.email t@e && git config user.name T && git add -A && git commit -qm init", { cwd: other });
  await page.getByTestId("tree-add-folder").click();
  await page.getByTestId("add-folder-path").fill(other);
  await page.getByTestId("add-folder-path").press("Enter");
  await expect(page.getByTestId("add-folder-selected")).toContainText(other);
  await page.getByTestId("add-folder-name").fill("Team notes");
  await page.getByTestId("add-folder-submit").click();
  await expect(page.getByTestId("tree-root")).toHaveCount(2);
  const firstId = await page.getByTestId("tree-root").nth(0).getAttribute("data-ws");
  const otherId = await page.getByTestId("tree-root").nth(1).getAttribute("data-ws");
  try {
    // a chat about the first wiki
    await page.getByTestId("view-chats").click();
    await page.getByTestId("chat-project").selectOption(firstId!);
    await expect(page.getByTestId("chat-new-page")).toBeVisible();
    await page.getByTestId("chat-first").fill("Across wikis: what is captured?");
    await page.keyboard.press("Enter");
    const chat = page.getByTestId("chat-view");
    await expect(chat.locator('[data-testid="message-agent"][data-status="completed"]')).toHaveCount(1, { timeout: 20000 });
    // browse: the other wiki, its folder notes/
    await page.getByTestId("chat-action-distill").check();
    await page.getByTestId("chat-target").fill("across-wikis.md");
    await page.getByTestId("chat-target-browse").click();
    const picker = page.getByTestId("wiki-folder-picker");
    await picker.getByTestId("wiki-folder-picker-wiki").selectOption(otherId!);
    await picker.locator('[data-testid="wiki-folder-picker-entry"][data-name="notes"]').click();
    await expect(picker.getByTestId("wiki-folder-picker-selected")).toContainText("Team notes/notes");
    await picker.getByTestId("wiki-folder-picker-choose").click();
    await expect(page.getByTestId("chat-target")).toHaveValue("notes/across-wikis.md");
    await expect(page.getByTestId("chat-target-browse")).toContainText("Team notes");
    await page.getByTestId("chat-action-run").click();
    await expect(chat.locator('[data-testid="message-user"]').last()).toContainText('Distill this conversation into the wiki page `notes/across-wikis.md` of the folder "Team notes".');
    await expect(chat.locator('[data-testid="message-agent"][data-status="completed"]')).toHaveCount(2, { timeout: 20000 });
    await expect.poll(() => fs.existsSync(path.join(other, "notes", "across-wikis.md"))).toBe(true);
    expect(fs.existsSync(path.join(ws, "notes", "across-wikis.md"))).toBe(false);
    // the changes are reviewed in that folder's Diff view
    await expect(page.getByTestId("chat-acted")).toContainText("The agent changed Team notes");
    await page.getByTestId("chat-acted-review").click();
    await expect(page.getByTestId("workspace-switch")).toHaveValue(otherId!);
    await expect(page.locator('[data-testid="diff-file"][data-path="notes/across-wikis.md"]')).toBeVisible({ timeout: 10000 });
    // the chat goes on in its own wiki
    await page.getByTestId("view-chats").click();
    await page.getByTestId("chat-project").selectOption(firstId!);
    await page.getByTestId("chat-history").selectOption({ label: await page.getByTestId("chat-history").locator("option").filter({ hasText: "Across wikis" }).first().innerText() });
    // loaded before sending (a load still on its way would show the chat without the reply)
    await expect(chat.locator('[data-testid="message-agent"][data-status="completed"]')).toHaveCount(2, { timeout: 15000 });
    await page.getByTestId("chat-input").fill("And then?");
    await page.getByTestId("chat-send").click();
    await expect(chat.locator('[data-testid="message-agent"][data-status="completed"]')).toHaveCount(3, { timeout: 20000 });
    await page.getByTestId("chat-archive").click();
    await page.getByTestId("confirm-ok").click();
    await expect(page.getByTestId("chat-new-page")).toBeVisible();
    expect(errs).toEqual([]);
  } finally {
    await page.evaluate(async (id) => { // close the folder again (the other tests have one wiki)
      const csrf = (await (await fetch("/api/v1/bootstrap")).json()).csrf_token;
      await fetch(`/api/v1/workspaces/${id}`, { method: "DELETE", headers: { "X-CSRF-Token": csrf } });
    }, otherId).catch(() => undefined);
    fs.rmSync(other, { recursive: true, force: true });
  }
});

test("Chats: opt-in Control Center persists its scope and keeps Wiki actions separate", async ({ page }) => {
  await login(page);
  await page.getByTestId("view-chats").click();
  await expect(page.getByTestId("chat-scope-wiki")).toHaveAttribute("aria-pressed", "true");
  await page.getByTestId("chat-scope-control").click();
  await page.getByTestId("chat-source-insights").uncheck();
  const creation = page.waitForResponse((response) => response.url().endsWith("/api/v1/chats") && response.request().method() === "POST");
  await page.getByTestId("chat-first").fill("Control Center: what needs attention?");
  await page.getByTestId("chat-first-send").click();
  const createdResponse = await creation;
  const created = await createdResponse.json();
  expect(createdResponse.request().postDataJSON()).toMatchObject({ scope: "control_center", sources: ["reviews", "agents"] });
  await expect(page.getByTestId("chat-scope-label")).toHaveText("Control Center · Read-only");
  await expect(page.getByTestId("chat-enabled-sources")).toHaveText("Reviews · Agent jobs");
  await expect(page.getByTestId("chat-view").locator('[data-testid="message-agent"][data-status="completed"]')).toHaveCount(1, { timeout: 20000 });
  await expect(page.getByTestId("chat-actions")).toHaveCount(0);
  await expect(page.getByTestId("chat-review-changes")).toHaveCount(0);
  const context = await (await page.request.get(`/api/v1/chats/context?path=${encodeURIComponent(created.path)}`,
    { headers: { "X-Workspace": await page.getByTestId("chat-project").inputValue() } })).json();
  expect(context.sources.map((source: any) => source.id)).toEqual(["reviews", "agents"]);
  expect(context.sources[0].status).toBe("forbidden");
  await page.reload();
  await expect(page.getByTestId("chat-scope-label")).toHaveText("Control Center · Read-only", { timeout: 15000 });
  await expect(page.getByTestId("chat-scope-choice")).toHaveCount(0);
  await page.screenshot({ path: test.info().outputPath("control-center-desktop.png") });
  const desktopViewport = page.viewportSize()!;
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.getByTestId("chat-scope-label")).toBeVisible();
  await page.screenshot({ path: test.info().outputPath("control-center-mobile.png") });
  await page.setViewportSize(desktopViewport);
  await page.getByTestId("chats-new").click();
  await expect(page.getByTestId("chat-scope-wiki")).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByTestId("chat-sources")).toHaveCount(0);
  await page.getByTestId("chat-history").selectOption(created.path);
  await expect(page.getByTestId("chat-scope-label")).toHaveText("Control Center · Read-only");
  await page.getByTestId("chat-archive").click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("chat-scope-wiki")).toHaveAttribute("aria-pressed", "true");
});

test("a reload (or closing the browser) brings back what was shown: view, PR tab and its sub-tab, unsent text", async ({ page }) => {
  await login(page);
  await page.getByTestId("tree-root").first().waitFor();
  // the Terminal view, then the Diff view, survive a reload
  await page.getByTestId("view-terminal").click();
  await page.reload();
  await expect(page.getByTestId("view-terminal")).toHaveClass(/active/, { timeout: 15000 });
  await page.getByTestId("tree-diff-root").click();
  await expect(page.getByTestId("diff-review")).toBeVisible();
  await page.reload();
  await expect(page.getByTestId("diff-review")).toBeVisible({ timeout: 15000 });
  await page.getByTestId("view-document").click();
  // a PR tab, its Files sub-tab and a half-written conversation comment
  await signOut(page);
  await expect(page.getByTestId("login-github")).toBeVisible({ timeout: 15000 });
  await ensureGithubSignIn(page);
  await page.goto("/");
  await page.getByTestId("login-github").click();
  await page.getByTestId("activity-reviews").click();
  await page.locator('[data-testid="review-pr"][data-number="101"]').click();
  await page.getByTestId("pr-conv-text").fill("half-written thought");
  await page.getByTestId("pr-tab-files").click();
  await expect(page.getByTestId("pr-files")).toBeVisible();
  await page.reload();
  await expect(page.getByTestId("pr-view")).toBeVisible({ timeout: 20000 });
  await expect(page.getByTestId("pr-tab-files")).toHaveAttribute("aria-selected", "true");
  await page.getByTestId("pr-tab-overview").click();
  await expect(page.getByTestId("pr-conv-text")).toHaveValue("half-written thought");
  await page.getByTestId("pr-conv-text").fill("");
  await page.locator('[data-testid="doc-tab"][data-ws="github"]').getByTestId("doc-tab-close").click();
  await page.reload();
  await expect(page.getByTestId("pr-view")).toHaveCount(0); // closed stays closed
  await signOut(page);
});

// e2e shard split: the tests from here on pass without the ones above (scripts/test.sh --e2e may run them on a server of their own)
test("PR Development: view the code of the main branch, Alt+← / Alt+→ between places, a UML class diagram", async ({ page }) => {
  const src = fs.readFileSync(`/tmp/waw-e2e-devsrc-${E2E_PORT}`, "utf-8").trim();
  await login(page);
  await page.getByTestId("activity-development").click();
  await page.getByTestId("dev-new").click();
  // View code: no pull request, no new branch
  await page.getByTestId("dev-mode-view").click();
  await expect(page.getByTestId("dev-branch")).toHaveCount(0);
  await page.getByTestId("dev-source").fill(src);
  await page.getByTestId("dev-create").click();
  await expect(page.getByTestId("dev-branch-button")).toContainText("viewing main", { timeout: 20000 });
  await expect(page.getByTestId("webide")).toBeVisible({ timeout: 20000 });
  // C/C++ include folders in the workspace settings: saved and shown again
  await page.getByTestId("dev-settings").click();
  await page.getByTestId("dev-set-include_paths").fill("third_party/fmt/include\n/opt/sdk/include");
  // Browse… adds a folder; inside the worktree it is added relative to it
  await page.getByTestId("dev-include-browse").click();
  await expect(page.getByTestId("folder-picker")).toBeVisible();
  await page.getByTestId("folder-picker-choose").click();
  await expect(page.getByTestId("folder-picker")).toHaveCount(0);
  await expect(page.getByTestId("dev-set-include_paths")).toHaveValue("third_party/fmt/include\n/opt/sdk/include\n.");
  await page.getByTestId("dev-set-include_paths").fill("third_party/fmt/include\n/opt/sdk/include");
  await page.getByTestId("dev-settings-save").click();
  await expect(page.getByTestId("dev-settings-dialog")).toHaveCount(0);
  await page.getByTestId("dev-settings").click();
  await expect(page.getByTestId("dev-set-include_paths")).toHaveValue("third_party/fmt/include\n/opt/sdk/include");
  await page.locator('[data-testid="dev-settings-dialog"] .modal-head button').click();
  // upload from this computer into the worktree (↥ at the top of the explorer)
  await page.getByTestId("webide-upload-root").click();
  const [devChooser] = await Promise.all([page.waitForEvent("filechooser"), page.getByTestId("webide-upload-root-files").click()]);
  await devChooser.setFiles([{ name: "uploaded_asset.txt", mimeType: "text/plain", buffer: Buffer.from("asset\n") }]);
  await expect(page.getByTestId("upload-result")).toContainText("1 uploaded", { timeout: 15000 });
  await expect(page.locator('[data-testid="webide-tree-item"][data-path="uploaded_asset.txt"]')).toBeVisible();
  await page.getByTestId("upload-dismiss").click();
  // back / forward between files
  await page.locator('[data-testid="webide-tree-item"][data-path="lib.py"]').click();
  await expect(page.locator('[data-testid="webide-tab"][data-path="lib.py"]')).toHaveAttribute("aria-selected", "true");
  await page.locator('[data-testid="webide-tree-item"][data-path="shapes.py"]').click();
  const shapes = page.locator('[data-testid="webide-tab"][data-path="shapes.py"]');
  await expect(shapes).toHaveAttribute("aria-selected", "true");
  await page.locator(".monaco-editor .view-lines").click();
  await page.keyboard.press("Alt+ArrowLeft");
  await expect(page.locator('[data-testid="webide-tab"][data-path="lib.py"]')).toHaveAttribute("aria-selected", "true");
  await expect(page.getByTestId("webide-nav-forward")).toBeEnabled();
  await page.keyboard.press("Alt+ArrowRight");
  await expect(shapes).toHaveAttribute("aria-selected", "true");
  await page.getByTestId("webide-nav-back").click();
  await expect(page.locator('[data-testid="webide-tab"][data-path="lib.py"]')).toHaveAttribute("aria-selected", "true");
  await page.getByTestId("webide-nav-forward").click();
  await expect(shapes).toHaveAttribute("aria-selected", "true");
  // the tab menu (right-click): Close Others keeps just this tab
  await shapes.click({ button: "right" });
  await expect(page.getByTestId("webide-tab-menu-close-right")).toBeDisabled();
  await page.getByTestId("webide-tab-menu-close-others").click();
  await expect(page.getByTestId("webide-tab")).toHaveCount(1);
  await expect(shapes).toHaveAttribute("aria-selected", "true");
  // UML class diagram from the editor's context menu, on "Shape" in `class Circle(Shape):`
  await page.keyboard.press("Control+Home");
  for (let i = 0; i < 7; i++) await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Home");
  for (let i = 0; i < 15; i++) await page.keyboard.press("ArrowRight");
  await page.keyboard.press("Shift+F10");
  const item = await page.getByRole("menuitem", { name: /Show UML Class Diagram/ }).boundingBox();
  await page.mouse.move(item!.x + 20, item!.y + item!.height / 2);
  await page.waitForTimeout(200);
  await page.mouse.down();
  await page.mouse.up();
  const uml = page.getByTestId("uml-diagram");
  await expect(uml.getByTestId("uml-self")).toHaveAttribute("data-name", "Shape", { timeout: 20000 });
  await expect(uml.locator('[data-testid="uml-self"]')).toContainText("area()");
  await expect(uml.locator('[data-testid="uml-child"][data-name="Circle"]')).toBeVisible();
  await expect(uml.locator('[data-testid="uml-user"][data-name="Canvas"]')).toBeVisible();
  // test classes are left out by default; "Test classes" shows them
  await expect(uml.getByTestId("uml-loading")).toHaveCount(0, { timeout: 20000 });
  await expect(uml.locator('[data-name="TestShape"]')).toHaveCount(0);
  await expect(uml.getByTestId("uml-hidden-tests")).toContainText("1 test class hidden");
  await uml.getByTestId("uml-tests").check();
  await expect(uml.locator('[data-testid="uml-child"][data-name="TestShape"]')).toBeVisible({ timeout: 20000 });
  await uml.getByTestId("uml-tests").uncheck();
  await expect(uml.locator('[data-testid="uml-child"][data-name="Circle"]')).toBeVisible({ timeout: 20000 });
  await expect(uml.locator('[data-name="TestShape"]')).toHaveCount(0);
  // the diagram grows in place: ⊕ on Circle adds its derived class Ring (a grandchild of Shape)
  await expect(uml.locator('[data-name="Ring"]')).toHaveCount(0);
  await expect(uml.getByTestId("uml-loading")).toHaveCount(0, { timeout: 20000 });
  await uml.locator('[data-testid="uml-child"][data-name="Circle"]').getByTestId("uml-expand").click();
  await expect(uml.locator('[data-testid="uml-child"][data-name="Ring"]')).toBeVisible({ timeout: 20000 });
  await expect(uml.getByTestId("uml-self")).toHaveAttribute("data-name", "Shape"); // still Shape's diagram
  await expect(uml.locator('[data-testid="uml-child"][data-name="Circle"]')).toHaveAttribute("data-expanded", "1");
  // Reset: back to Shape alone; Expand all: every class shown is expanded
  await uml.getByTestId("uml-reset").click();
  await expect(uml.locator('[data-testid="uml-child"][data-name="Circle"]')).toBeVisible({ timeout: 20000 });
  await expect(uml.locator('[data-name="Ring"]')).toHaveCount(0);
  await expect(uml.getByTestId("uml-loading")).toHaveCount(0, { timeout: 20000 });
  await uml.getByTestId("uml-expand-all").click();
  await expect(uml.locator('[data-testid="uml-child"][data-name="Ring"]')).toBeVisible({ timeout: 20000 });
  await expect(uml.getByTestId("uml-loading")).toHaveCount(0, { timeout: 20000 });
  // drag a box: it moves, its arrows follow, and the drag does not open its source; Tidy up puts it back
  const circle = uml.locator('[data-testid="uml-child"][data-name="Circle"]');
  const before = await circle.getAttribute("transform");
  const edges = async () => (await uml.locator("path.uml-edge").evaluateAll((ps) => ps.map((p) => p.getAttribute("d")))).join("|");
  const edgesBefore = await edges();
  const bb = (await circle.boundingBox())!;
  await page.mouse.move(bb.x + 20, bb.y + 10);
  await page.mouse.down();
  await page.mouse.move(bb.x + 140, bb.y + 90, { steps: 8 });
  await page.mouse.up();
  await expect.poll(() => circle.getAttribute("transform")).not.toBe(before);
  expect(await edges()).not.toBe(edgesBefore);
  await page.waitForTimeout(400);
  await expect(uml).toBeVisible();
  await uml.getByTestId("uml-relayout").click();
  await expect(circle).toHaveAttribute("transform", before!);
  await expect(uml.getByTestId("uml-relayout")).toHaveCount(0);
  // double-click expands too (here: Ring, which has nothing more)
  await uml.locator('[data-testid="uml-child"][data-name="Ring"]').dblclick();
  await expect(uml).toBeVisible();
  // a click opens the source
  await uml.locator('[data-testid="uml-user"][data-name="Canvas"]').click();
  await expect(uml).toHaveCount(0);
  await expect(page.getByTestId("webide-status")).toContainText("Ln 12");
  // call graph from the context menu, on "area" in `def area(self):`: Canvas.draw calls it
  await page.locator(".monaco-editor .view-lines").click();
  await page.keyboard.press("Control+Home");
  for (let i = 0; i < 3; i++) await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Home");
  for (let i = 0; i < 5; i++) await page.keyboard.press("ArrowRight"); // Home: at `def`
  await page.keyboard.press("Shift+F10");
  const callItem = await page.getByRole("menuitem", { name: /Show Call Graph/ }).boundingBox();
  await page.mouse.move(callItem!.x + 20, callItem!.y + callItem!.height / 2);
  await page.waitForTimeout(200);
  await page.mouse.down();
  await page.mouse.up();
  const cg = page.getByTestId("graph-view");
  await expect(cg.getByTestId("graph-node-self")).toHaveAttribute("data-name", "area", { timeout: 20000 });
  await expect(cg.locator('[data-testid="graph-node-parent"][data-name="draw"]')).toBeVisible();
  await cg.locator('[data-testid="graph-node-parent"][data-name="draw"]').click();
  await expect(cg).toHaveCount(0);
  await expect(page.getByTestId("webide-status")).toContainText("Ln 13");
  // sequence diagram from the context menu (on "area", which calls nothing of the worktree)
  await page.locator(".monaco-editor .view-lines").click();
  await page.keyboard.press("Control+Home");
  for (let i = 0; i < 3; i++) await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Home");
  for (let i = 0; i < 5; i++) await page.keyboard.press("ArrowRight");
  await page.keyboard.press("Shift+F10");
  const seqItem = await page.getByRole("menuitem", { name: /Show Sequence Diagram/ }).boundingBox();
  await page.mouse.move(seqItem!.x + 20, seqItem!.y + seqItem!.height / 2);
  await page.waitForTimeout(200);
  await page.mouse.down();
  await page.mouse.up();
  await expect(page.getByTestId("sequence-view")).toContainText("calls no function", { timeout: 20000 });
  await page.getByTestId("sequence-close").click();
  // the explorer's bar has a second button that folds the code view (its other side)
  await page.getByTestId("webide-side-splitter").hover();
  await page.getByTestId("webide-side-splitter-fold-other").click();
  await expect(page.getByTestId("dev-view")).toHaveClass(/main-folded/);
  await page.getByTestId("dev-main-strip").click();
  await expect(page.getByTestId("webide-editor")).toBeVisible();
  // fold the middle (explorer, editor, bottom panel): the agent panel takes the width
  await page.getByTestId("dev-main-toggle").click();
  await expect(page.getByTestId("webide-editor")).toBeHidden();
  await expect(page.getByTestId("webide-explorer")).toBeVisible();
  await expect(page.getByTestId("dev-view")).toHaveClass(/main-folded/);
  // no gap: the agent panel starts right after the explorer (and the unfold strip)
  const exb = (await page.getByTestId("webide-explorer").boundingBox())!, stb = (await page.getByTestId("dev-main-strip").boundingBox())!;
  expect(stb.x - (exb.x + exb.width)).toBeLessThan(12);
  await page.getByTestId("dev-main-strip").click();
  // the bottom panel sits under the code view only, not under the explorer; its resize bar has a fold button
  const bx = (await page.locator(".dev-bottom").boundingBox())!, ex = (await page.getByTestId("webide-explorer").boundingBox())!;
  expect(bx.x).toBeGreaterThanOrEqual(ex.x + ex.width - 1);
  if ((await page.getByTestId("dev-bottom-splitter").count()) > 0) {
    await page.getByTestId("dev-bottom-splitter").hover();
    await page.getByTestId("dev-bottom-fold").click();
    await expect(page.getByTestId("dev-bottom-splitter")).toHaveCount(0);
    await page.getByTestId("dev-tab-tasks").click();
  }
  await expect(page.getByTestId("webide-editor")).toBeVisible();
  // dependencies of the file, and the impact map of the changes (none here)
  await page.getByTestId("webide-deps").click();
  await expect(page.getByTestId("graph-view")).toHaveAttribute("data-kind", "deps");
  await expect(page.getByTestId("graph-node-self")).toHaveAttribute("data-name", "shapes.py", { timeout: 20000 });
  await page.getByTestId("graph-close").click();
  await page.getByTestId("webide-impact").click();
  await expect(page.getByTestId("graph-view")).toHaveAttribute("data-kind", "impact");
  await expect(page.getByTestId("graph-loading")).toHaveCount(0, { timeout: 20000 });
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("graph-view")).toHaveCount(0);
});

test("PR Development: new branch workspace, the web editor and the VS Code option, the agent with the wiki, build/test, commit", async ({ page }) => {
  const src = fs.readFileSync(`/tmp/waw-e2e-devsrc-${E2E_PORT}`, "utf-8").trim();
  await login(page);
  await page.getByTestId("activity-development").click();
  await expect(page.getByTestId("dev-panel")).toBeVisible();
  await page.getByTestId("dev-new").click();
  await page.getByTestId("dev-branch").fill("feature/e2e");
  await page.getByTestId("dev-source").fill(src);
  await expect(page.getByTestId("dev-wiki")).not.toHaveValue("");
  await page.getByTestId("dev-create").click();
  await expect(page.getByTestId("dev-view")).toBeVisible();
  await expect(page.getByTestId("dev-item").first()).toHaveAttribute("data-status", "ready", { timeout: 20000 });
  // the web editor (default): explorer, a tab, edit + Ctrl+S saves to the worktree
  await expect(page.getByTestId("webide")).toBeVisible({ timeout: 20000 });
  await page.locator('[data-testid="webide-tree-item"][data-path="lib.py"]').click();
  await expect(page.locator('[data-testid="webide-tab"][data-path="lib.py"]')).toBeVisible();
  await page.locator(".monaco-editor .view-lines").click();
  await page.keyboard.press("Control+End");
  await page.keyboard.type("\nEDITED = True\n");
  await expect(page.locator('[data-testid="webide-tab"][data-path="lib.py"] .webide-tab-close')).toHaveAttribute("data-dirty", "1");
  await page.keyboard.press("Control+s");
  await expect(page.locator('[data-testid="webide-tab"][data-path="lib.py"] .webide-tab-close')).toHaveAttribute("data-dirty", "0");
  const devWt = e2eWorktree(path.join(src, "..", "worktrees"));
  expect(fs.readFileSync(path.join(devWt, "lib.py"), "utf-8")).toContain("EDITED = True");
  // a change on disk (agent, terminal) shows up in a clean tab
  fs.appendFileSync(path.join(devWt, "lib.py"), "FROM_DISK = 1\n");
  await expect(page.locator(".monaco-editor .view-lines")).toContainText("FROM_DISK", { timeout: 15000 });
  // Git blame of the cursor's line (the worktree is a checkout): line 1 comes from the source's first commit
  await page.locator(".monaco-editor .view-lines").click();
  await page.keyboard.press("Control+Home");
  await page.getByTestId("webide-blame").click();
  await expect(page.getByTestId("webide-blame")).toContainText("E2E, ");
  await expect(page.getByTestId("webide-blame")).toContainText("· init (");
  await expect(page.locator(".monaco-editor .waw-blame-inline").first()).toBeVisible();
  await page.keyboard.press("Control+End");
  await page.keyboard.press("ArrowUp");
  await page.keyboard.press("Control+Alt+b");
  await expect(page.getByTestId("webide-blame")).toContainText("Not committed yet");
  // quick open and search
  await page.keyboard.press("Control+p");
  await page.getByTestId("webide-quick-input").fill("pyproj");
  await page.getByTestId("webide-quick-item").first().click();
  await expect(page.locator('[data-testid="webide-tab"][data-path="pyproject.toml"]')).toBeVisible();
  await page.getByTestId("webide-view-search").click();
  await page.getByTestId("webide-search-input").fill("EDITED");
  await page.getByTestId("webide-search-input").press("Enter");
  await expect(page.getByTestId("webide-search-hit")).toHaveCount(1);
  // the agent from the editor's context menu
  await page.locator('[data-testid="webide-tab"][data-path="lib.py"]').click();
  await page.locator(".monaco-editor .view-lines").click({ button: "right" });
  // the menu has a solid background (it was transparent over the code)
  const menuBg = await page.getByRole("menuitem", { name: /Agent: Explain this code/ }).evaluate((el) => {
    const c = getComputedStyle(el.closest(".monaco-scrollable-element")!).backgroundColor;
    return c === "rgba(0, 0, 0, 0)" ? "transparent" : c;
  });
  expect(menuBg).not.toBe("transparent");
  const item = await page.getByRole("menuitem", { name: /Agent: Explain this code/ }).boundingBox();
  await page.mouse.move(item!.x + 20, item!.y + item!.height / 2); // Monaco's menu acts on a real pointer
  await page.waitForTimeout(200);
  await page.mouse.down();
  await page.mouse.up();
  await expect(page.locator('[data-testid="message-agent"][data-status="completed"]').first()).toContainText("echo", { timeout: 20000 });
  // the VS Code option: code-server through the app's proxy
  await page.getByTestId("dev-editor-kind").selectOption("vscode");
  const frame = page.frameLocator('[data-testid="dev-iframe"]');
  await expect(frame.locator("body")).toContainText("fake-code-server", { timeout: 20000 });
  await expect(frame.locator("body")).toContainText(".code-workspace");
  // the agent works in the worktree
  await page.getByTestId("dev-kind").selectOption("implement");
  await page.getByTestId("dev-input").fill("Add a test [[write:test_lib.py:::from lib import add\\ndef test_add():\\n    assert add(1, 2) == 3\\n]]");
  await page.getByTestId("dev-send").click();
  await expect(page.locator('[data-testid="message-agent"][data-status="completed"]').last()).toContainText("wrote test_lib.py", { timeout: 20000 });
  // a custom command and its output
  await page.getByTestId("dev-tab-tasks").click();
  await page.getByTestId("dev-custom").fill("ls && exit 4");
  await page.getByRole("button", { name: "Run", exact: true }).click();
  await expect(page.locator('[data-testid="dev-run"]').first()).toHaveAttribute("data-status", "failed", { timeout: 20000 });
  await expect(page.getByTestId("dev-log")).toContainText("test_lib.py");
  await expect(page.getByTestId("dev-run-fix")).toBeVisible();
  // commit the agent's file
  await page.getByTestId("dev-tab-changes").click();
  await page.getByTestId("dev-commit-toggle").click(); // the commit panel opens at the top, as on the wiki's Diff page
  await expect(page.getByTestId("dev-commit-panel")).toBeVisible();
  await expect(page.getByTestId("dev-file")).toHaveCount(2); // lib.py (edited above) and the agent's test_lib.py
  await page.getByTestId("dev-commit-msg").fill("Add a test for add()");
  await page.getByTestId("dev-commit").click();
  await expect(page.getByTestId("dev-note")).toContainText("Committed 2 file(s)");
  // the selection survives a reload: PR Development is still shown
  await page.reload();
  await expect(page.getByTestId("dev-view")).toBeVisible({ timeout: 15000 });
  await page.getByTestId("dev-editor-stop").click();
  await expect(page.getByTestId("dev-editor-start")).toBeVisible({ timeout: 15000 }); // stopping code-server is a server round-trip
  await page.getByTestId("dev-editor-kind").selectOption("web");
  await expect(page.getByTestId("webide")).toBeVisible();
  await expect(page.locator('[data-testid="webide-tab"][data-path="lib.py"]')).toBeVisible(); // open tabs are remembered
  await page.getByTestId("activity-files").click();
});

test("PR Development: discuss a selection (marked in the margin), selected files as context, a terminal in the worktree", async ({ page }) => {
  await login(page);
  await openE2eDevWorkspace(page);
  await expect(page.getByTestId("webide")).toBeVisible({ timeout: 20000 });
  await page.locator('[data-testid="webide-tree-item"][data-path="lib.py"] .webide-name').click();
  await page.locator(".monaco-editor .view-lines").click();
  await page.keyboard.press("Control+Home");
  await page.keyboard.press("Shift+ArrowDown");
  await page.keyboard.press("Shift+End");
  await page.getByTestId("webide-discuss-btn").click();
  await page.getByTestId("webide-discuss-input").fill("Is add commutative?");
  await page.getByTestId("webide-discuss-input").press("Enter");
  await expect(page.getByTestId("dev-anchor").last()).toContainText("1–2", { timeout: 15000 });
  await expect(page.locator(".webide-thread-glyph")).toHaveCount(1);
  await expect(page.locator('[data-testid="dev-task"]').last().locator('[data-testid="message-agent"][data-status="completed"]')).toContainText("echo: Is add commutative?", { timeout: 20000 });
  // Ctrl-click files in the explorer → "Selected files" context
  await page.locator('[data-testid="webide-tree-item"][data-path="pyproject.toml"] .webide-name').click({ modifiers: ["Control"] });
  await page.locator('[data-testid="webide-tree-item"][data-path="CMakeLists.txt"] .webide-name').click({ modifiers: ["Control"] });
  await expect(page.getByTestId("webide-picked")).toContainText("2 selected");
  await page.getByTestId("dev-scope").selectOption("selected");
  await page.getByTestId("dev-target").selectOption("__new__");
  await page.getByTestId("dev-input").fill("Explain these files");
  await page.getByTestId("dev-send").click();
  await expect(page.locator('[data-testid="dev-task"]').last().locator('[data-testid="message-agent"][data-status="completed"]')).toContainText("echo", { timeout: 20000 });
  // like a wiki document: each open file has its own discussions in the panel
  await page.getByTestId("dev-view-file").click();
  await page.locator('[data-testid="webide-tab"][data-path="lib.py"]').click();
  await expect(page.getByTestId("dev-file-head")).toContainText("lib.py");
  const libCount = await page.locator('[data-testid="dev-task"]').count();
  expect(libCount).toBeGreaterThan(0);
  await expect(page.locator('[data-testid="webide-tab"][data-path="lib.py"] [data-testid="webide-tab-discussions"]')).toBeVisible();
  await page.locator('[data-testid="webide-tree-item"][data-path="pyproject.toml"] .webide-name').click();
  await expect(page.getByTestId("dev-file-head")).toContainText("pyproject.toml");
  await expect(page.getByTestId("dev-file-empty")).toBeVisible();
  await page.getByTestId("dev-target").selectOption("__new__");
  await page.getByTestId("dev-input").fill("What does this file configure?");
  await page.getByTestId("dev-send").click();
  await expect(page.locator('[data-testid="dev-task"]')).toHaveCount(1);
  await expect(page.locator('[data-testid="dev-task"] [data-testid="message-agent"][data-status="completed"]')).toContainText("What does this file configure?", { timeout: 20000 });
  await expect(page.locator('[data-testid="webide-tab"][data-path="pyproject.toml"] [data-testid="webide-tab-discussions"]')).toContainText("1");
  await page.locator('[data-testid="webide-tab"][data-path="lib.py"]').click();
  await expect(page.getByTestId("dev-file-head")).toContainText("lib.py"); // back to lib.py's discussions
  await expect.poll(() => page.locator('[data-testid="dev-task"]').count()).toBeGreaterThanOrEqual(libCount);
  await expect(page.locator('[data-testid="dev-task"]', { hasText: "What does this file configure?" })).toHaveCount(0);
  await page.getByTestId("dev-view-all").click();
  await expect(page.locator('[data-testid="dev-task"]')).toHaveCount(await page.locator('[data-testid="dev-task"]').count());
  // a terminal in the worktree
  await page.getByTestId("dev-tab-terminal").click();
  await expect(page.getByTestId("dev-terminal-tab")).toHaveCount(1, { timeout: 15000 });
  const term = page.locator('[data-testid="dev-terminal"] .xterm');
  await expect(term).toBeVisible();
  await expect(page.locator('[data-testid="dev-terminal"] .xterm-rows')).toContainText("$", { timeout: 15000 }); // the shell is ready
  await term.click();
  await page.keyboard.type("echo DEV_TERM_$((40+2))\n");
  await expect(page.locator('[data-testid="dev-terminal"] .xterm-rows')).toContainText("DEV_TERM_42", { timeout: 15000 });
  await page.getByTestId("dev-tab-tasks").click();
  await page.getByTestId("activity-files").click();
});

// e2e shard split: the tests from here on pass without the ones above (scripts/test.sh --e2e may run them on a server of their own)
test("PR Development: reconnect clangd after a dropped socket and reopen the unsaved header", async ({ page }) => {
  const opened: string[] = [];
  let drop: () => Promise<void>;
  await page.routeWebSocket("**/lsp/cpp", (socket) => {
    drop = () => socket.close({ code: 1006 });
    socket.onMessage((data) => {
      const msg = JSON.parse(String(data));
      if (msg.method === "initialize") socket.send(JSON.stringify({ jsonrpc: "2.0", id: msg.id, result: { capabilities: {} } }));
      if (msg.method === "textDocument/didOpen") opened.push(msg.params.textDocument.text);
    });
    socket.send(JSON.stringify({ waw: "started", command: "clangd" }));
  });
  await login(page);
  await openE2eDevWorkspace(page);
  await page.getByTestId("dev-view-file").click();
  await page.locator('[data-testid="webide-tree-item"][data-path="Sleep.h"] .webide-name').click();
  await expect.poll(() => opened.length).toBe(1);
  await page.locator(".monaco-editor .view-lines").click();
  await page.keyboard.press("Control+Home");
  await page.keyboard.type("// unsaved");
  await drop!();
  await expect.poll(() => opened[1]).toBe("// unsaved" + opened[0]);
  // A background connection can also die long before the next header is selected.
  await page.locator('[data-testid="webide-tree-item"][data-path="lib.py"] .webide-name').click();
  await expect(page.locator('[data-testid="webide-tab"][data-path="lib.py"]')).toHaveAttribute("aria-selected", "true");
  await drop!();
  await page.locator('[data-testid="webide-tab"][data-path="Sleep.h"]').click();
  await expect.poll(() => opened[2]).toBe(opened[1]);
  await expect(page.getByTestId("webide-lsp")).toContainText("✓ clangd");
  await expect(page.getByTestId("webide-lsp-note")).toHaveCount(0);
});

test("PR Development: Markdown like a wiki page, Bazel/YAML navigation, a session per file", async ({ page }) => {
  await login(page);
  await openE2eDevWorkspace(page);
  await expect(page.getByTestId("webide")).toBeVisible({ timeout: 20000 });
  await page.getByTestId("dev-view-file").click();
  // Markdown: rendered (Preview), outline, select → Discuss, highlighted, links open files
  await page.locator('[data-testid="webide-tree-item"][data-path="doc.md"] .webide-name').click();
  const md = page.getByTestId("webide-md-body");
  await expect(md.locator("h1")).toHaveText("Design notes");
  await expect(page.getByTestId("webide-md-toc")).toContainText("Details");
  await md.locator("p", { hasText: "commutative" }).selectText();
  await md.locator("p", { hasText: "commutative" }).dispatchEvent("mouseup");
  await page.getByTestId("webide-md-discuss-btn").click();
  await page.getByTestId("webide-discuss-input").fill("Is this true?");
  await page.getByTestId("webide-discuss-input").press("Enter");
  await expect(page.getByTestId("dev-anchor").last()).toContainText("lines 3", { timeout: 15000 });
  await expect(md.locator("mark.waw-hl.thread")).toContainText("commutative");
  const docSession = await page.getByTestId("dev-file-session-select").inputValue();
  expect(docSession).not.toBe("");
  await page.getByTestId("webide-md-split").click();
  await expect(page.getByTestId("webide-editor")).toBeVisible();
  await page.getByTestId("webide-md-preview").click();
  await md.locator("a", { hasText: "the code" }).click();
  await expect(page.locator('[data-testid="webide-tab"][data-path="lib.py"]')).toHaveAttribute("aria-selected", "true");
  // switching files switches the agent session to the file's own
  await expect(page.getByTestId("dev-file-session-select")).not.toHaveValue(docSession);
  await page.locator('[data-testid="webide-tab"][data-path="doc.md"]').click();
  await expect(page.getByTestId("dev-file-session-select")).toHaveValue(docSession);
  // Bazel: Starlark highlighting, F12 on a label opens the file it names
  await page.locator('[data-testid="webide-tree-item"][data-path="pkg"] .webide-name').click();
  await page.locator('[data-testid="webide-tree-item"][data-path="pkg/BUILD.bazel"] .webide-name').click();
  await expect(page.getByTestId("webide-status")).toContainText("starlark");
  await expect(page.getByTestId("webide-lsp")).toContainText("basic navigation", { timeout: 15000 });
  await page.locator(".monaco-editor .view-lines").click();
  await page.keyboard.press("Control+g");
  await page.keyboard.type("1:12");
  await page.keyboard.press("Enter");
  await page.keyboard.press("F12");
  await expect(page.locator('[data-testid="webide-tab"][data-path="tools/defs.bzl"]')).toHaveAttribute("aria-selected", "true", { timeout: 15000 });
  // YAML: outline (Ctrl+Shift+O) from its keys
  await page.locator('[data-testid="webide-tree-item"][data-path="ci.yaml"] .webide-name').click();
  await expect(page.getByTestId("webide-status")).toContainText("yaml");
  await page.locator(".monaco-editor .view-lines").click();
  await page.keyboard.press("Control+Shift+o");
  await expect(page.locator(".quick-input-widget")).toContainText("jobs", { timeout: 10000 });
  await expect(page.locator(".quick-input-widget")).toContainText("build");
  await page.keyboard.press("Escape");
  await page.getByTestId("activity-files").click();
});

test("chat about a folder or a file: from the file tree, in PR Development's explorer", async ({ page }) => {
  await login(page);
  // Files: 💬 on a folder starts a chat about it
  const dir = page.locator(".tree-row.dir", { hasText: "docs" });
  await dir.hover();
  await page.getByTestId("tree-chat-docs").click();
  await expect(page.getByTestId("chat-about")).toHaveText("docs");
  await page.getByTestId("chat-first").fill("What is in this folder?");
  await page.getByTestId("chat-first-send").click();
  await expect(page.locator('[data-testid="message-agent"][data-status="completed"]').last()).toContainText("What is in this folder?", { timeout: 20000 });
  await expect(page.getByTestId("chat-history").locator("option", { hasText: "[docs]" })).toHaveCount(1);
  await page.getByTestId("view-document").click();
  // PR Development: 💬 on a folder of the worktree
  await openE2eDevWorkspace(page);
  await expect(page.getByTestId("webide")).toBeVisible({ timeout: 20000 });
  const row = page.locator('[data-testid="webide-tree-item"][data-path="tools"]');
  await row.hover();
  await row.getByTestId("webide-discuss-folder").click();
  await expect(page.getByTestId("webide-discuss")).toContainText("Discuss the folder tools");
  await page.getByTestId("webide-discuss-input").fill("What do these macros do?");
  await page.getByTestId("webide-discuss-input").press("Enter");
  await page.getByTestId("dev-view-all").click();
  await expect(page.getByTestId("dev-task-about").last()).toContainText("tools", { timeout: 15000 });
  await page.getByTestId("activity-files").click();
});

test("PR Development: chat about any type of file — text, image, binary", async ({ page }) => {
  await login(page);
  await openE2eDevWorkspace(page);
  await expect(page.getByTestId("webide")).toBeVisible({ timeout: 20000 });
  await page.getByTestId("dev-view-file").click();
  // each explorer entry has the icon of its type, as in the wiki tree
  await expect(page.locator('[data-testid="webide-tree-item"][data-path="ci.yaml"] .fi-wrap')).toHaveAttribute("title", "Data / configuration");
  await expect(page.locator('[data-testid="webide-tree-item"][data-path="logo.png"] .fi-wrap')).toHaveAttribute("title", "Image");
  // a text file: "Chat about this file" in the breadcrumbs
  await page.locator('[data-testid="webide-tree-item"][data-path="ci.yaml"] .webide-name').click();
  await page.getByTestId("webide-chat-file").click();
  await expect(page.getByTestId("webide-discuss")).toContainText("Discuss ci.yaml (the whole file)");
  await page.getByTestId("webide-discuss-input").fill("What does this CI do?");
  await page.getByTestId("webide-discuss-input").press("Enter");
  await expect(page.locator('[data-testid="dev-task"] [data-testid="message-agent"][data-status="completed"]').last()).toContainText("What does this CI do?", { timeout: 20000 });
  // an image: shown, discussed (the picture goes to the agent)
  await page.locator('[data-testid="webide-tree-item"][data-path="logo.png"] .webide-name').click();
  await expect(page.getByTestId("webide-image").locator("img")).toBeVisible();
  await page.getByTestId("webide-discuss-image-btn").click();
  await page.getByTestId("webide-discuss-input").fill("What is in the logo?");
  await page.getByTestId("webide-discuss-input").press("Enter");
  await expect(page.getByTestId("dev-file-head")).toContainText("logo.png");
  await expect(page.locator('[data-testid="dev-task"] [data-testid="message-agent"][data-status="completed"]').last()).toContainText("What is in the logo?", { timeout: 20000 });
  // a PDF: shown with PDF.js; a page is discussed with its picture
  const src = fs.readFileSync(`/tmp/waw-e2e-devsrc-${E2E_PORT}`, "utf-8").trim();
  const wtRoot = path.join(src, "..", "worktrees");
  const devWt = e2eWorktree(wtRoot);
  const cp = require("child_process") as typeof import("child_process");
  cp.execFileSync(path.resolve(__dirname, "../../.venv/bin/python"), [path.resolve(__dirname, "../fixtures/make_pdf.py"), path.join(devWt, "spec.pdf"), "Timing of the cache", "Second page"]);
  await page.locator('[data-testid="webide-explorer"] button[title="Refresh"]').click();
  await page.locator('[data-testid="webide-tree-item"][data-path="spec.pdf"] .webide-name').click();
  const pdfView = page.getByTestId("webide-pdfjs");
  await expect(pdfView).toHaveAttribute("data-pages", "2", { timeout: 20000 });
  const pg = pdfView.locator('[data-page="1"]');
  await expect(pg).toHaveAttribute("data-rendered", "true", { timeout: 15000 });
  await pg.getByTestId("pdfjs-ask-page").click();
  await expect(page.getByTestId("webide-discuss-image")).toBeVisible();
  await page.getByTestId("webide-discuss-input").fill("Explain this page");
  await page.getByTestId("webide-discuss-input").press("Enter");
  await expect(page.locator('[data-testid="dev-task"] [data-testid="message-agent"][data-status="completed"]').last()).toContainText("Explain this page", { timeout: 20000 });
  // any other file
  await page.locator('[data-testid="webide-tree-item"][data-path="model.onnx"] .webide-name').click();
  await expect(page.getByTestId("webide-binary")).toBeVisible();
  await page.getByTestId("webide-discuss-binary").click();
  await page.getByTestId("webide-discuss-input").fill("What model is this?");
  await page.getByTestId("webide-discuss-input").press("Enter");
  await expect(page.locator('[data-testid="dev-task"] [data-testid="message-agent"][data-status="completed"]').last()).toContainText("What model is this?", { timeout: 20000 });
  await expect(page.locator('[data-testid="webide-tab"][data-path="model.onnx"] [data-testid="webide-tab-discussions"]')).toContainText("1");
  await page.getByTestId("activity-files").click();
});

test("PR Development: Changes view like the wiki's Diff: per-file diffs, side by side, more context, ask about lines, open in editor, commit picked files, a commit's changes", async ({ page }) => {
  const src = fs.readFileSync(`/tmp/waw-e2e-devsrc-${E2E_PORT}`, "utf-8").trim();
  const cp = require("child_process") as typeof import("child_process");
  await login(page);
  await openE2eDevWorkspace(page);
  const devWt = e2eWorktree(path.join(src, "..", "worktrees"));
  await expect(page.getByTestId("webide")).toBeVisible({ timeout: 20000 });
  // changes made outside the app's commit panel: an edit in the middle of a longer file, a new file
  const lib = fs.readFileSync(path.join(devWt, "lib.py"), "utf-8");
  const pad = Array.from({ length: 40 }, (_, i) => `PAD_${i} = ${i}`).join("\n");
  fs.writeFileSync(path.join(devWt, "lib.py"), `${lib}${pad}\n`);
  const gitRetry = (...a: string[]) => { // the app's own `git status` may hold the index lock for a moment
    for (let i = 0; ; i++) {
      try { return cp.execFileSync("git", ["-C", devWt, "-c", "user.name=e2e", "-c", "user.email=e2e@x", ...a]); } catch (e) { if (i >= 9 || !String(e).includes("index.lock")) throw e; cp.execFileSync("sleep", ["0.3"]); }
    }
  };
  gitRetry("add", "lib.py");
  gitRetry("commit", "-q", "-m", "Pad lib.py");
  fs.writeFileSync(path.join(devWt, "lib.py"), `${lib}${pad.replace("PAD_20 = 20", "PAD_20 = 'changed'")}\n`);
  fs.writeFileSync(path.join(devWt, "notes_e2e.md"), "# notes\n");
  // the Changes view: a "± Changes" tab in the editor, beside the files; the explorer stays
  await page.getByTestId("dev-changes-toggle").click();
  await expect(page.getByTestId("webide-diff-tab")).toHaveAttribute("aria-selected", "true");
  await expect(page.locator("[data-testid=webide-diff-view] [data-testid=dev-changes]")).toBeVisible();
  await expect(page.getByTestId("webide-explorer")).toBeVisible();
  await expect(page.getByTestId("webide-editor")).toBeHidden();
  const libDiff = page.locator('[data-testid="dev-diff-file"][data-path="lib.py"]');
  await expect(libDiff).toBeVisible({ timeout: 15000 });
  await expect(page.locator('[data-testid="dev-diff-file"][data-path="notes_e2e.md"]')).toContainText("untracked");
  await expect(libDiff.getByTestId("dev-diff-unified")).toContainText("PAD_20 = 'changed'");
  await expect(libDiff.getByTestId("dev-diff-unified")).not.toContainText("PAD_5 = 5"); // outside the hunk
  // more context, side by side
  await libDiff.getByTestId("dev-diff-expand-all").click();
  await expect(libDiff.getByTestId("dev-diff-unified")).toContainText("PAD_5 = 5");
  await page.getByTestId("dev-layout-split").click();
  await expect(libDiff.getByTestId("dev-diff-split")).toContainText("PAD_20 = 'changed'");
  await page.getByTestId("dev-layout-unified").click();
  // ask the agent about the changed line: the discussion is anchored on it
  await libDiff.locator('[data-testid="dev-diff-row"].add').first().click();
  await page.getByTestId("dev-diff-question").fill("Why change PAD_20?");
  await page.getByTestId("dev-diff-ask").click();
  await expect(page.locator('[data-testid="dev-task"] [data-testid="message-agent"][data-status="completed"]').last()).toContainText("Why change PAD_20?", { timeout: 20000 });
  // open that line in the editor
  await libDiff.locator('[data-testid="dev-diff-row"].add').first().click();
  await page.getByTestId("dev-diff-open-line").click();
  await expect(page.getByTestId("webide")).toBeVisible();
  await expect(page.locator('[data-testid="webide-tab"][data-path="lib.py"]')).toHaveAttribute("aria-selected", "true");
  // back to the changes: mark lib.py viewed (it folds), commit only lib.py
  await page.getByTestId("dev-changes-toggle").click();
  await libDiff.getByTestId("dev-diff-viewed").check();
  await expect(libDiff).toHaveAttribute("data-viewed", "1");
  await expect(libDiff.getByTestId("dev-diff-unified")).toHaveCount(0);
  await page.getByTestId("dev-commit-toggle").click();
  await page.getByTestId("dev-select-all").uncheck(); // (earlier tests leave other files around)
  await libDiff.getByTestId("dev-diff-in-commit").check(); // picked from the diff itself
  await expect(page.getByTestId("dev-commit")).toHaveText("Commit 1 file(s)");
  await page.getByTestId("dev-commit-msg").fill("Change PAD_20");
  await page.getByTestId("dev-commit").click();
  await expect(page.getByTestId("dev-note")).toContainText("Committed 1 file(s)");
  await expect(libDiff).toHaveCount(0); // committed: no longer an uncommitted change
  await expect(page.locator('[data-testid="dev-diff-file"][data-path="notes_e2e.md"]')).toBeVisible();
  // the commit's own changes, then everything on the branch
  await page.getByTestId("dev-branch-commit").filter({ hasText: "Change PAD_20" }).click();
  await expect(page.locator('[data-testid="dev-diff-file"][data-path="lib.py"]')).toBeVisible();
  await expect(page.locator('[data-testid="dev-diff-file"][data-path="notes_e2e.md"]')).toHaveCount(0);
  await page.getByTestId("dev-compare").selectOption("branch");
  await expect(page.locator('[data-testid="dev-diff-file"][data-path="test_lib.py"]')).toBeVisible(); // committed earlier on the branch
  await expect(page.locator('[data-testid="dev-diff-file"][data-path="notes_e2e.md"]')).toBeVisible();
  await page.getByTestId("dev-compare").selectOption("wt");
  // the bottom panel shows the same view when it is not expanded
  await page.getByTestId("dev-changes-wide").click();
  await expect(page.getByTestId("webide")).toBeVisible();
  await expect(page.locator(".dev-bottom [data-testid=dev-changes]")).toBeVisible();
  fs.rmSync(path.join(devWt, "notes_e2e.md"));
  await page.getByTestId("activity-files").click();
});

test("PR Development: your pull requests of a repository; check one out in a folder, update it, switch back", async ({ page }) => {
  const cp = require("child_process") as typeof import("child_process");
  const tmp = path.dirname(workspaceDir());
  const bare = path.join(tmp, "demo.git"), proj = path.join(tmp, "demo-proj"), contrib = path.join(tmp, "demo-contrib");
  for (const d of [bare, proj, contrib]) fs.rmSync(d, { recursive: true, force: true });
  const g = (cwd: string, ...a: string[]) => cp.execFileSync("git", ["-C", cwd, "-c", "user.name=e2e", "-c", "user.email=e2e@x", ...a], { encoding: "utf-8" }).trim();
  cp.execFileSync("git", ["init", "-q", "--bare", "-b", "main", bare]);
  fs.mkdirSync(proj);
  g(proj, "init", "-q", "-b", "main");
  fs.writeFileSync(path.join(proj, "app.py"), "VALUE = 1\n");
  g(proj, "add", "-A");
  g(proj, "commit", "-q", "-m", "init");
  g(proj, "remote", "add", "origin", "https://github.com/acme/demo.git");
  g(proj, "config", `url.${bare}.insteadOf`, "https://github.com/acme/demo.git");
  g(proj, "push", "-q", "origin", "main");
  cp.execFileSync("git", ["clone", "-q", bare, contrib]);
  g(contrib, "checkout", "-q", "-b", "demo-fix");
  fs.writeFileSync(path.join(contrib, "app.py"), "VALUE = 2  # the fix\n");
  g(contrib, "commit", "-q", "-am", "Demo fix");
  g(contrib, "push", "-q", "origin", "HEAD:refs/pull/5/head", "HEAD:refs/heads/demo-fix");
  g(contrib, "checkout", "-q", "-b", "demo-draft", "main");
  fs.writeFileSync(path.join(contrib, "draft.py"), "DRAFT = 1\n");
  g(contrib, "add", "-A");
  g(contrib, "commit", "-q", "-m", "Demo draft");
  g(contrib, "push", "-q", "origin", "HEAD:refs/pull/6/head", "HEAD:refs/heads/demo-draft");
  await login(page);
  await page.getByTestId("activity-development").click();
  await page.getByTestId("dev-new").click();
  await page.getByTestId("dev-mode-folder").click();
  await page.getByTestId("dev-source").fill(proj);
  await page.getByTestId("dev-create").click();
  await expect(page.getByTestId("dev-branch-button")).toContainText("main", { timeout: 20000 });
  // the sidebar lists your pull requests of the workspace's repository
  const prs = page.getByTestId("my-prs");
  if ((await prs.getByTestId("my-prs-refresh").count()) === 0) await page.getByTestId("my-prs-toggle").click();
  // grouped by repository, with its local folder
  const group = prs.locator('[data-testid="my-prs-group"][data-repo="acme/demo"]');
  await expect(group.getByTestId("my-pr")).toHaveCount(2, { timeout: 15000 });
  await expect(group).toContainText("demo-proj");
  const prs2 = group;
  // at the top of the PR Development sidebar
  expect((await prs.boundingBox())!.y).toBeLessThan((await page.locator(".dev-list").boundingBox())!.y);
  const items = await page.getByTestId("dev-item").count();
  const fix = prs2.locator('[data-testid="my-pr"][data-number="5"]');
  await expect(fix).toContainText("Demo fix");
  // click #5: the folder switches to its branch (no new worktree); the workspace now belongs to the PR
  await fix.locator(".my-pr-main").click();
  await expect(page.getByTestId("dev-branch-button")).toContainText("demo-fix", { timeout: 15000 });
  expect(g(proj, "symbolic-ref", "--short", "HEAD")).toBe("demo-fix");
  expect(fs.readFileSync(path.join(proj, "app.py"), "utf-8")).toContain("the fix");
  await expect(page.locator(".dev-toolbar")).toContainText("#5");
  await expect(page.getByTestId("dev-pr-github")).toHaveAttribute("href", "https://github.com/acme/demo/pull/5");
  await expect(fix).toHaveClass(/here/);
  // its 💬 (shown on hover) opens the agent on a new task about it
  await page.getByTestId("dev-branch-button").hover();
  await expect(fix.getByTestId("my-pr-chat")).toBeHidden();
  await fix.hover();
  await fix.getByTestId("my-pr-chat").click();
  await expect(page.getByTestId("dev-agent")).toContainText("acme/demo#5");
  await expect(page.getByTestId("dev-kind")).toHaveValue("ask");
  await expect(page.getByTestId("dev-target")).toHaveValue("__new__");
  await page.getByTestId("dev-kind").selectOption("implement");
  await page.getByText("Discuss a PR", { exact: true }).click();
  await page.getByPlaceholder("owner/repo#123 or GitHub PR URL").fill("https://github.com/acme/demo/pull/5");
  await page.getByRole("button", { name: "Open PR discussion" }).click();
  await expect(page.getByTestId("dev-agent")).toContainText("acme/demo#5");
  await expect(page.getByTestId("dev-kind")).toHaveValue("ask");
  await expect(page.getByTestId("dev-target")).toHaveValue("__new__");
  await expect(page.getByTestId("dev-kind").locator('option[value="rebase"]')).toHaveText("Rebase PR");
  // close the PR from its Pull request tab (with a comment), then reopen it
  await page.getByTestId("dev-tab-pr").click();
  await page.getByTestId("dev-pr").getByTestId("dev-pr-close").click();
  await page.getByTestId("dev-pr-close-comment").fill("Not needed after all");
  await page.getByTestId("dev-pr-close-confirm").click();
  await expect(page.getByTestId("dev-pr-closed")).toBeVisible();
  await page.getByTestId("dev-pr").getByTestId("dev-pr-reopen").click();
  await expect(page.getByTestId("dev-pr").getByTestId("dev-pr-close")).toBeVisible();
  // the PR's files changed: the branch's commits against its base
  await page.getByTestId("dev-pr-diff").click();
  await expect(page.getByTestId("dev-compare")).toHaveValue("branch-committed");
  await expect(page.getByTestId("dev-compare-branch")).toHaveAttribute("aria-selected", "true");
  await expect(page.locator('[data-testid="dev-diff-file"][data-path="app.py"]')).toBeVisible();
  await page.getByTestId("dev-base-fetch").click();
  await expect(page.getByTestId("dev-base-note")).toContainText(/up to date|fetched the latest/);
  await page.getByTestId("dev-compare-wt").click();
  await expect(page.getByTestId("dev-compare")).toHaveValue("wt");
  await page.getByTestId("dev-changes-wide").click();
  // update the PR: change, commit, push to its branch
  fs.writeFileSync(path.join(proj, "app.py"), "VALUE = 3  # updated\n");
  await page.getByTestId("dev-changes-toggle").click();
  await page.getByTestId("dev-commit-toggle").click();
  await page.getByTestId("dev-commit-msg").fill("Update demo fix");
  await page.getByTestId("dev-commit").click();
  await expect(page.getByTestId("dev-note")).toContainText("Committed 1 file(s)");
  await expect(page.getByTestId("dev-changes-pr-github")).toHaveAttribute("href", "https://github.com/acme/demo/pull/5");
  await page.getByTestId("dev-push").click();
  await expect(page.getByTestId("dev-note")).toContainText("Pushed to demo-fix", { timeout: 15000 });
  expect(g(bare, "log", "-1", "--format=%s", "demo-fix")).toBe("Update demo fix");
  // rewrite the pushed commit (amend): Push is off, Force push (confirmed) replaces the branch
  g(proj, "commit", "-q", "--amend", "-m", "Update demo fix (amended)");
  await page.getByTestId("dev-diff-reload").click();
  await expect(page.getByTestId("dev-replaced")).toContainText("1 pushed commit rewritten here");
  await expect(page.getByTestId("dev-push")).toBeDisabled();
  await page.getByTestId("dev-force-push").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("Force push to demo-fix?");
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("dev-note")).toContainText("Force pushed to demo-fix", { timeout: 15000 });
  expect(g(bare, "log", "-1", "--format=%s", "demo-fix")).toBe("Update demo fix (amended)");
  await expect(page.getByTestId("dev-replaced")).toHaveCount(0);
  // switch back to main: no longer the PR's
  await page.getByTestId("dev-branch-button").click();
  await page.getByTestId("dev-branch-switch").filter({ hasText: /^main$/ }).click();
  await expect(page.getByTestId("dev-branch-button")).toContainText("main");
  await expect(page.locator(".dev-toolbar")).not.toContainText("#5");
  // close another PR right from the list
  const draft = prs2.locator('[data-testid="my-pr"][data-number="6"]');
  await draft.hover();
  await draft.getByTestId("dev-pr-close").click();
  await draft.getByTestId("dev-pr-close-confirm").click();
  await expect(draft).toHaveClass(/closed/);
  await draft.getByTestId("dev-pr-reopen").click();
  await expect(draft).not.toHaveClass(/closed/);
  // remove a PR from the list (nothing changes on GitHub), show it, restore it
  await draft.hover();
  await draft.getByTestId("my-pr-remove").click();
  await expect(draft).toHaveCount(0);
  await prs2.getByTestId("my-prs-show-removed").click();
  await expect(draft).toHaveClass(/removed/);
  await draft.getByTestId("my-pr-restore").click();
  await expect(draft).not.toHaveClass(/removed/);
  await expect(prs2.getByTestId("my-prs-show-removed")).toHaveCount(0);
  // another PR: the same folder switches again
  await prs2.locator('[data-testid="my-pr"][data-number="6"] .my-pr-main').click();
  await expect(page.getByTestId("dev-branch-button")).toContainText("demo-draft", { timeout: 15000 });
  expect(fs.existsSync(path.join(proj, "draft.py"))).toBe(true);
  await expect(page.getByTestId("dev-item")).toHaveCount(items); // no new workspace
  await page.getByTestId("dev-branch-button").click();
  await page.getByTestId("dev-branch-switch").filter({ hasText: /^main$/ }).click();
  await expect(page.getByTestId("dev-branch-button")).toContainText("main");
  // remove the workspace from the list with its × (archived; the folder stays)
  const row = page.locator(".dev-item-row").filter({ has: page.locator('[data-testid="dev-item"].selected') });
  await row.hover();
  await row.getByTestId("dev-item-remove").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("Nothing changes on GitHub");
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("dev-item")).toHaveCount(items - 1, { timeout: 15000 });
  await expect(page.getByTestId("dev-view")).toHaveCount(0);
  expect(fs.existsSync(path.join(proj, "app.py"))).toBe(true);
  await page.getByTestId("activity-files").click();
});

test("PR Development: search pull requests and issues on GitHub; a PR sets up its workspace, an issue opens in a tab", async ({ page }) => {
  // signed in with the access token GitHub is not yours here: no search
  await login(page);
  await page.getByTestId("activity-development").click();
  await expect(page.getByTestId("dev-panel")).toBeVisible();
  await expect(page.getByTestId("dev-search-open")).toHaveCount(0);
  await page.getByTestId("activity-files").click();
  await signOut(page);
  await ensureGithubSignIn(page);
  await page.goto("/");
  await page.getByTestId("login-github").click();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  await page.getByTestId("activity-development").click();
  await page.getByTestId("dev-search-open").click();
  await page.getByTestId("dev-search").fill("gemm");
  await page.getByTestId("dev-search").press("Enter");
  const found = page.getByTestId("dev-results");
  const pr = found.locator('[data-testid="found-pr"][data-number="201"]');
  const issue = found.locator('[data-testid="found-issue"][data-number="555"]');
  await expect(pr).toHaveCount(1);
  await page.getByTestId("dev-search-state").selectOption("all"); // (an earlier test may have closed the issue)
  await expect(issue).toContainText("XPU OOM on large batch");
  // only issues, only pull requests
  await page.getByTestId("dev-search-kind").selectOption("issue");
  await expect(found.getByTestId("found-pr")).toHaveCount(0);
  await expect(issue).toHaveCount(1);
  await page.getByTestId("dev-search-kind").selectOption("pr");
  await expect(issue).toHaveCount(0);
  await page.getByTestId("dev-search-kind").selectOption("all");
  // an issue opens in a tab; the search stays in the sidebar
  await issue.click();
  await expect(page.getByTestId("issue-view")).toContainText("XPU OOM on large batch");
  await expect(found).toBeVisible();
  await page.locator('[data-testid="doc-tab"][data-ws="github"]').filter({ hasText: "#555" }).getByTestId("doc-tab-close").click();
  // a pull request without a workspace: the setup of one for it
  await pr.click();
  await expect(page.getByTestId("dev-setup")).toBeVisible();
  await expect(page.getByTestId("dev-pr")).toHaveValue("intel/torch-xpu-ops#201");
  await page.getByTestId("dev-setup").getByRole("button", { name: "Cancel" }).click();
  await expect(page.getByTestId("dev-setup")).toHaveCount(0);
  // Esc closes the search
  await page.getByTestId("dev-search").press("Escape");
  await expect(page.getByTestId("dev-search-open")).toBeVisible();
  await expect(found).toHaveCount(0);
  await page.getByTestId("activity-files").click();
});

test("PR Development: remove a workspace and clear everything it has locally (worktree, branch, conversation)", async ({ page }) => {
  const src = fs.readFileSync(`/tmp/waw-e2e-devsrc-${E2E_PORT}`, "utf-8").trim();
  const cp = require("child_process") as typeof import("child_process");
  await login(page);
  await page.getByTestId("activity-development").click();
  const before = (await (await page.request.get("/api/v1/dev/workspaces")).json()).workspaces.length;
  await expect(page.getByTestId("dev-item")).toHaveCount(before);
  await page.getByTestId("dev-new").click();
  await page.getByTestId("dev-branch").fill("feature/to-clear");
  await page.getByTestId("dev-source").fill(src);
  await page.getByTestId("dev-create").click();
  await expect(page.getByTestId("dev-item")).toHaveCount(before + 1);
  await expect(page.locator('[data-testid="dev-item"].selected')).toHaveAttribute("data-status", "ready", { timeout: 20000 });
  const ws = (await (await page.request.get("/api/v1/dev/workspaces")).json()).workspaces.find((w: any) => w.branch === "feature/to-clear");
  expect(fs.existsSync(ws.worktree_path)).toBe(true);
  const row = page.locator(".dev-item-row").filter({ has: page.locator('[data-testid="dev-item"].selected') });
  await row.hover();
  await row.getByTestId("dev-item-remove").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("Clear everything locally");
  await page.getByTestId("confirm-purge").click();
  await expect(page.getByTestId("dev-item")).toHaveCount(before, { timeout: 15000 });
  await expect.poll(() => fs.existsSync(ws.worktree_path)).toBe(false);
  expect(cp.execFileSync("git", ["-C", src, "branch", "--list", "feature/to-clear"], { encoding: "utf-8" }).trim()).toBe("");
  expect((await page.request.get(`/api/v1/dev/workspaces/${ws.id}`)).status()).toBe(404);
  await page.getByTestId("activity-files").click();
});

// e2e shard split: the tests from here on pass without the ones above (scripts/test.sh --e2e may run them on a server of their own)
test("PR Development: resize the bottom panel; choose a model for a discussion and a chat", async ({ page }) => {
  await login(page);
  await openE2eDevWorkspace(page);
  await expect(page.getByTestId("webide")).toBeVisible({ timeout: 20000 });
  const bottom = page.locator(".dev-bottom");
  const h0 = (await bottom.boundingBox())!.height;
  const sp = (await page.getByTestId("dev-bottom-splitter").boundingBox())!;
  await page.mouse.move(sp.x + 30, sp.y + sp.height / 2); // off the ▾ fold button in the middle
  await page.mouse.down();
  await page.mouse.move(sp.x + 30, sp.y - 120, { steps: 5 });
  await page.mouse.up();
  const h1 = (await bottom.boundingBox())!.height;
  expect(h1).toBeGreaterThan(h0 + 100);
  await page.reload();
  await expect(page.getByTestId("webide")).toBeVisible({ timeout: 20000 });
  expect(Math.abs((await page.locator(".dev-bottom").boundingBox())!.height - h1)).toBeLessThan(3); // kept
  await page.getByTestId("dev-bottom-splitter").dblclick({ position: { x: 30, y: 4 } });
  // The default is 34% of the current editor height. A banner can change that height across reloads.
  await expect.poll(() => bottom.evaluate((el) => {
    const expected = Math.max(160, el.parentElement!.clientHeight * 0.34);
    return Math.abs(el.getBoundingClientRect().height - expected);
  })).toBeLessThan(3);
  // another model for a new discussion about a file
  await page.getByTestId("dev-view-file").click();
  await page.locator('[data-testid="webide-tree-item"][data-path="lib.py"] .webide-name').click();
  await page.getByTestId("webide-chat-file").click();
  const box = page.getByTestId("webide-discuss");
  await expect(box.getByTestId("model-choice-model").locator("option").first()).toContainText("Default");
  await box.getByTestId("model-choice-model").selectOption("fake/beta");
  await box.getByTestId("model-choice-effort").selectOption("high");
  await page.getByTestId("webide-discuss-input").fill("Which model answers?");
  await page.getByTestId("webide-discuss-input").press("Enter");
  await expect(page.locator('[data-testid="dev-task"] [data-testid="message-agent"][data-status="completed"]').last()).toContainText("Which model answers?", { timeout: 20000 });
  await expect(page.getByTestId("model-select").first()).toHaveValue("fake/beta"); // the file's session now runs it
  // a folder chat with another model
  await page.getByTestId("activity-files").click();
  await page.locator(".tree-row.dir", { hasText: "docs" }).hover();
  await page.getByTestId("tree-chat-docs").click();
  await page.getByTestId("chat-new-page").getByTestId("model-choice-model").selectOption("other/gamma");
  // the agent SDK, model and variant pickers sit under the text box
  const textBox = (await page.getByTestId("chat-first").boundingBox())!;
  const picker = (await page.getByTestId("chat-new-page").getByTestId("model-choice-model").boundingBox())!;
  expect(picker.y).toBeGreaterThan(textBox.y + textBox.height - 1);
  await page.getByTestId("chat-first").fill("Gamma, what is here?");
  await page.getByTestId("chat-first-send").click();
  await expect(page.getByTestId("chats-page").locator('[data-testid="message-agent"][data-status="completed"]').last()).toContainText("Gamma, what is here?", { timeout: 20000 });
  await page.getByTestId("view-document").click();
});


test("PR Development: open a local folder directly, create a branch there, view the diff of a folder, of a file, of everything", async ({ page }) => {
  const cp = require("child_process") as typeof import("child_process");
  const proj = path.join(path.dirname(workspaceDir()), "direct-proj");
  fs.rmSync(proj, { recursive: true, force: true });
  fs.mkdirSync(path.join(proj, "pkg"), { recursive: true });
  fs.writeFileSync(path.join(proj, "top.py"), "TOP = 1\n");
  fs.writeFileSync(path.join(proj, "pkg", "x.py"), "X = 1\n");
  const g = (...a: string[]) => cp.execFileSync("git", ["-C", proj, "-c", "user.name=e2e", "-c", "user.email=e2e@x", ...a], { encoding: "utf-8" }).trim();
  g("init", "-q", "-b", "main");
  g("add", "-A");
  g("commit", "-q", "-m", "init");
  await login(page);
  await page.getByTestId("activity-development").click();
  await page.getByTestId("dev-new").click();
  await page.getByTestId("dev-mode-folder").click();
  await expect(page.getByTestId("dev-setup")).toContainText("works directly in this folder");
  await page.getByTestId("dev-source").fill(proj);
  await page.getByTestId("dev-create").click();
  await expect(page.getByTestId("dev-view")).toBeVisible();
  await expect(page.getByTestId("dev-branch-button")).toContainText("main", { timeout: 20000 });
  await expect(page.getByTestId("webide")).toBeVisible({ timeout: 20000 });
  await expect(page.locator(".webide-explorer .webide-row.root").first()).toContainText("MAIN");
  // the list of workspaces and the agent panel fold, and come back
  await page.getByTestId("dev-panel-fold").click();
  await expect(page.getByTestId("dev-panel")).toBeHidden();
  await page.getByTestId("dev-show-projects").click();
  await expect(page.getByTestId("dev-panel")).toBeVisible();
  await expect(page.getByTestId("dev-show-projects")).toHaveCount(0);
  await page.getByTestId("dev-agent-fold").click();
  await expect(page.locator(".dev-side")).toHaveCount(0);
  await page.getByTestId("dev-agent-strip").click();
  await expect(page.locator(".dev-side")).toBeVisible();
  await expect(page.getByTestId("dev-agent-strip")).toHaveCount(0);
  // a branch, created in the folder itself
  await page.getByTestId("dev-branch-button").click();
  await page.getByTestId("dev-branch-new").fill("feature/direct");
  await page.getByTestId("dev-branch-create").click();
  await expect(page.getByTestId("dev-branch-button")).toContainText("feature/direct");
  expect(g("symbolic-ref", "--short", "HEAD")).toBe("feature/direct");
  await expect(page.locator(".webide-explorer .webide-row.root").first()).toContainText("FEATURE/DIRECT"); // the explorer follows
  // changes in a folder and outside it
  fs.writeFileSync(path.join(proj, "pkg", "x.py"), "X = 2\n");
  fs.writeFileSync(path.join(proj, "pkg", "new.py"), "NEW = 1\n");
  fs.writeFileSync(path.join(proj, "top.py"), "TOP = 2\n");
  // ± of the folder in the explorer: only its changes
  const row = page.locator('[data-testid="webide-tree-item"][data-path="pkg"]');
  await row.hover();
  await row.getByTestId("webide-diff").click();
  await expect(page.getByTestId("dev-diff-scope")).toContainText("pkg");
  await expect(page.locator('[data-testid="dev-diff-file"][data-path="pkg/x.py"]')).toContainText("X = 2");
  await expect(page.locator('[data-testid="dev-diff-file"][data-path="pkg/new.py"]')).toBeVisible();
  await expect(page.locator('[data-testid="dev-diff-file"][data-path="top.py"]')).toHaveCount(0);
  // all changes
  await page.getByTestId("dev-diff-scope-clear").click();
  await expect(page.locator('[data-testid="dev-diff-file"]')).toHaveCount(3);
  // ± of one file
  await page.getByTestId("dev-changes-toggle").click(); // back to the editor
  const file = page.locator('[data-testid="webide-tree-item"][data-path="top.py"]');
  await file.hover();
  await file.getByTestId("webide-diff").click();
  await expect(page.locator('[data-testid="dev-diff-file"]')).toHaveCount(1);
  await expect(page.locator('[data-testid="dev-diff-file"][data-path="top.py"]')).toContainText("TOP = 2");
  // the toolbar's Diff: everything again; commit and see the branch's changes against main
  await page.getByTestId("dev-changes-toggle").click();
  await page.getByTestId("dev-changes-toggle").click();
  await expect(page.getByTestId("dev-diff-scope")).toHaveCount(0);
  await expect(page.locator('[data-testid="dev-diff-file"]')).toHaveCount(3);
  await page.getByTestId("dev-commit-toggle").click();
  await page.getByTestId("dev-commit-msg").fill("Direct work");
  await page.getByTestId("dev-commit").click();
  await expect(page.getByTestId("dev-note")).toContainText("Committed 3 file(s)");
  expect(g("log", "-1", "--format=%s", "feature/direct")).toBe("Direct work");
  await page.getByTestId("dev-compare").selectOption("branch");
  await expect(page.locator('[data-testid="dev-diff-file"]')).toHaveCount(3);
  // archive: the folder stays
  page.once("dialog", (d) => d.accept());
  await page.locator(".dev-toolbar .icon-btn", { hasText: "⋯" }).click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("is not touched");
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("dev-view")).toHaveCount(0, { timeout: 15000 });
  expect(fs.existsSync(path.join(proj, "top.py"))).toBe(true);
  await page.getByTestId("activity-files").click();
});
test("Local files: open a folder and a file, edit and save like a file manager; Wiki is the former Files", async ({ page }) => {
  await login(page);
  await expect(page.getByTestId("activity-files")).toHaveAttribute("title", /^Wiki/);
  const dir = path.join(path.dirname(workspaceDir()), "localfm");
  fs.mkdirSync(path.join(dir, "sub"), { recursive: true });
  fs.writeFileSync(path.join(dir, "notes.txt"), "first line\n");
  fs.writeFileSync(path.join(dir, "README.md"), "# Local readme\n\nsome text\n");
  await page.getByTestId("activity-local").click();
  await expect(page.getByTestId("local-panel")).toBeVisible();
  await page.getByTestId("local-open-folder").click();
  await expect(page.getByTestId("folder-picker-selected")).toContainText("/"); // the picker's first listing is in
  await page.getByTestId("folder-picker-path").fill(dir);
  await page.getByTestId("folder-picker-path").press("Enter");
  await expect(page.getByTestId("folder-picker-selected")).toContainText(dir);
  await page.getByTestId("folder-picker-choose").click();
  const root = page.locator(`[data-testid="local-root"][data-path="${dir}"]`);
  await expect(root).toBeVisible();
  const notes = page.locator(`[data-testid="local-item"][data-path="${dir}/notes.txt"]`);
  await expect(async () => { // the new root may still be unfolding by itself: a click then would fold it again
    if (!(await notes.isVisible())) await root.click();
    await expect(notes).toBeVisible({ timeout: 2000 });
  }).toPass({ timeout: 15000 });
  // each entry has the icon of its type, as in the wiki tree
  await expect(notes.locator(".fi-wrap")).toHaveAttribute("title", "Text");
  await expect(page.locator(`[data-testid="local-item"][data-path="${dir}/README.md"] .fi-wrap`)).toHaveAttribute("title", "Markdown document");
  await notes.click();
  await expect(page.locator(`[data-testid="local-tab"][data-path="${dir}/notes.txt"]`)).toBeVisible();
  await page.locator('[data-testid="local-monaco"] .view-lines').click();
  await page.keyboard.press("Control+End");
  await page.keyboard.type("added by the editor\n");
  await expect(page.locator(`[data-testid="local-tab"][data-path="${dir}/notes.txt"] .webide-tab-close`)).toHaveAttribute("data-dirty", "1");
  await page.keyboard.press("Control+s");
  await expect(page.locator(`[data-testid="local-tab"][data-path="${dir}/notes.txt"] .webide-tab-close`)).toHaveAttribute("data-dirty", "0");
  expect(fs.readFileSync(path.join(dir, "notes.txt"), "utf-8")).toContain("added by the editor");
  // changes on disk show up in a clean tab
  fs.appendFileSync(path.join(dir, "notes.txt"), "FROM_OUTSIDE\n");
  await expect(page.locator('[data-testid="local-monaco"] .view-lines')).toContainText("FROM_OUTSIDE", { timeout: 15000 });
  // Markdown: a preview, Edit for the source
  await page.locator(`[data-testid="local-item"][data-path="${dir}/README.md"]`).click();
  await expect(page.getByTestId("local-md-body").locator("h1")).toHaveText("Local readme");
  // selecting a part of the preview: ask the agent about it (found in the source: its line)
  await page.getByTestId("local-md-body").locator("p").first().selectText();
  await page.getByTestId("local-md-body").locator("p").first().dispatchEvent("mouseup");
  await expect(page.getByTestId("local-ask-selection")).toContainText("line 3");
  await page.getByTestId("local-ask-selection").click();
  await expect(page.getByTestId("local-chat-quote")).toContainText("some text");
  await page.getByTestId("local-chat-quote-clear").click();
  await page.getByTestId("local-chat-close").click();
  await page.getByTestId("local-md-edit").click();
  await expect(page.getByTestId("local-monaco")).toBeVisible();
  // a file by its path (outside the folder)
  await page.getByTestId("local-open-file").fill(path.join(workspaceDir(), "README.md"));
  await page.getByTestId("local-open-file").press("Enter");
  await expect(page.locator(`[data-testid="local-tab"][data-path="${path.join(workspaceDir(), "README.md")}"]`)).toBeVisible();
  // the tabs come back after a reload; Wiki brings the reader back
  await page.reload();
  await expect(page.locator(`[data-testid="local-tab"][data-path="${dir}/notes.txt"]`)).toBeVisible({ timeout: 15000 });
  // the tab menu (right-click): Close Others / Close All
  const readme = page.locator(`[data-testid="local-tab"][data-path="${path.join(workspaceDir(), "README.md")}"]`);
  await readme.click({ button: "right" });
  await page.getByTestId("local-tab-menu-close-others").click();
  await expect(page.getByTestId("local-tab")).toHaveCount(1);
  await expect(readme).toHaveAttribute("aria-selected", "true");
  await readme.click({ button: "right" });
  await page.getByTestId("local-tab-menu-close-all").click();
  await expect(page.getByTestId("local-tab")).toHaveCount(0);
  // upload from this computer into the opened folder (↥ → Upload files…)
  const upRoot = page.locator(`[data-testid="local-root"][data-path="${dir}"]`);
  await upRoot.hover();
  await upRoot.getByTestId("local-upload-root").click();
  const [chooser] = await Promise.all([page.waitForEvent("filechooser"), page.getByTestId("local-upload-root-files").click()]);
  await chooser.setFiles([{ name: "uploaded.bin", mimeType: "application/octet-stream", buffer: Buffer.from([0, 1, 2, 255]) }]);
  await expect(page.getByTestId("upload-result")).toContainText("1 uploaded", { timeout: 15000 });
  await expect(page.locator(`[data-testid="local-item"][data-path="${dir}/uploaded.bin"]`)).toBeVisible();
  expect([...fs.readFileSync(path.join(dir, "uploaded.bin"))]).toEqual([0, 1, 2, 255]);
  await page.getByTestId("upload-dismiss").click();
  await page.locator(`[data-testid="local-root"][data-path="${dir}"]`).hover();
  await page.locator(`[data-testid="local-root"][data-path="${dir}"]`).getByTestId("local-close-root").click();
  await expect(page.locator(`[data-testid="local-root"][data-path="${dir}"]`)).toHaveCount(0);
  await page.getByTestId("activity-files").click();
  await expect(page.getByTestId("view-document")).toBeVisible();
  fs.rmSync(dir, { recursive: true, force: true });
});

test("Local files: blame the current line of a file in a Git repository (not offered outside one)", async ({ page }) => {
  const cp = require("child_process") as typeof import("child_process");
  await login(page);
  const dir = path.join(path.dirname(workspaceDir()), "localblame");
  fs.rmSync(dir, { recursive: true, force: true });
  fs.mkdirSync(path.join(dir, "plain"), { recursive: true });
  fs.mkdirSync(path.join(dir, "repo"));
  const g = (...a: string[]) => cp.execFileSync("git", ["-C", path.join(dir, "repo"), "-c", "user.name=Blame Author", "-c", "user.email=ba@x", ...a], { encoding: "utf-8" });
  g("init", "-q", "-b", "main");
  fs.writeFileSync(path.join(dir, "repo", "code.py"), "x = 1\ny = 2\n");
  g("add", "-A");
  g("commit", "-q", "-m", "Explain the lines", "-m", "The body of the commit.");
  fs.writeFileSync(path.join(dir, "plain", "notes.txt"), "no history\n");
  await page.getByTestId("activity-local").click();
  await page.getByTestId("local-open-file").fill(path.join(dir, "plain", "notes.txt"));
  await page.getByTestId("local-open-file").press("Enter");
  await expect(page.locator(`[data-testid="local-tab"][data-path="${dir}/plain/notes.txt"]`)).toHaveAttribute("aria-selected", "true");
  await page.waitForTimeout(500);
  await expect(page.getByTestId("local-blame")).toHaveCount(0);
  await page.getByTestId("local-open-file").fill(path.join(dir, "repo", "code.py"));
  await page.getByTestId("local-open-file").press("Enter");
  await expect(page.getByTestId("local-blame")).toHaveText("Blame");
  await page.locator('[data-testid="local-monaco"] .view-lines').click();
  await page.keyboard.press("Control+Home");
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Control+Alt+b");
  await expect(page.getByTestId("local-blame")).toContainText("Blame Author, just now · Explain the lines");
  await expect(page.locator('[data-testid="local-monaco"] .waw-blame-inline').first()).toContainText("Explain the lines");
  await expect(page.getByTestId("local-blame")).toHaveAttribute("title", /The body of the commit\./);
  // leaving the line hides it; an unsaved new line is not committed yet
  await page.keyboard.press("ArrowUp");
  await expect(page.locator('[data-testid="local-monaco"] .waw-blame-inline')).toHaveCount(0);
  await expect(page.getByTestId("local-blame")).toHaveText("Blame");
  await page.keyboard.press("Home");
  await page.keyboard.type("new = 0\n");
  await page.keyboard.press("ArrowUp");
  await page.getByTestId("local-blame").click();
  await expect(page.getByTestId("local-blame")).toContainText("Not committed yet");
  await page.keyboard.press("ArrowDown");
  await page.getByTestId("local-blame").click();
  await expect(page.getByTestId("local-blame")).toContainText("Explain the lines");
  page.once("dialog", (d) => d.accept());
  await page.locator(`[data-testid="local-tab"][data-path="${dir}/repo/code.py"] .webide-tab-close`).click();
  await page.locator(`[data-testid="local-tab"][data-path="${dir}/plain/notes.txt"] .webide-tab-close`).click();
  await page.getByTestId("activity-files").click();
  fs.rmSync(dir, { recursive: true, force: true });
});

test("upload from this computer into the wiki tree: files, a folder, names that exist (skip / keep both / replace), drop", async ({ page }) => {
  await login(page);
  const docs = path.join(workspaceDir(), "docs");
  const cleanup = () => {
    for (const f of ["up-a.md", "up-a (1).md", "up-b.txt", "dropped.txt"]) fs.rmSync(path.join(docs, f), { force: true });
    fs.rmSync(path.join(docs, "upfolder"), { recursive: true, force: true });
  };
  cleanup();
  try {
    const row = page.locator('.tree-row.dir[data-path="docs"]');
    await expect(row).toBeVisible({ timeout: 15000 });
    const pick = async (files: { name: string; mimeType: string; buffer: Buffer }[], folder = false) => {
      await row.hover();
      await row.getByTestId("tree-upload-docs").click();
      const [chooser] = await Promise.all([page.waitForEvent("filechooser"), page.getByTestId(folder ? "tree-upload-docs-folder" : "tree-upload-docs-files").click()]);
      await chooser.setFiles(files);
    };
    const md = (name: string, text: string) => ({ name, mimeType: "text/markdown", buffer: Buffer.from(text) });
    // several files
    await pick([md("up-a.md", "# Up A\n"), { name: "up-b.txt", mimeType: "text/plain", buffer: Buffer.from("b") }]);
    await expect(page.getByTestId("upload-result")).toContainText("2 uploaded", { timeout: 15000 });
    await expect(page.getByTestId("tree-file-docs/up-a.md")).toBeVisible();
    expect(fs.readFileSync(path.join(docs, "up-a.md"), "utf-8")).toBe("# Up A\n");
    await page.getByTestId("upload-dismiss").click();
    // a name that exists: asked once — skip, keep both, replace
    await pick([md("up-a.md", "# second\n")]);
    await page.getByTestId("confirm-skip").click();
    await expect(page.getByTestId("upload-result")).toContainText("0 uploaded · 1 skipped");
    expect(fs.readFileSync(path.join(docs, "up-a.md"), "utf-8")).toBe("# Up A\n");
    await pick([md("up-a.md", "# second\n")]);
    await page.getByTestId("confirm-keep").click();
    await expect(page.getByTestId("tree-file-docs/up-a (1).md")).toBeVisible({ timeout: 15000 });
    expect(fs.readFileSync(path.join(docs, "up-a (1).md"), "utf-8")).toBe("# second\n");
    await pick([md("up-a.md", "# third\n")]);
    await page.getByTestId("confirm-replace").click();
    await expect.poll(() => fs.readFileSync(path.join(docs, "up-a.md"), "utf-8"), { timeout: 15000 }).toBe("# third\n");
    // a whole folder (its sub-folders kept)
    const src = path.join(path.dirname(workspaceDir()), "upload-src", "upfolder");
    fs.mkdirSync(path.join(src, "inner"), { recursive: true });
    fs.writeFileSync(path.join(src, "one.md"), "# One\n");
    fs.writeFileSync(path.join(src, "inner", "two.md"), "# Two\n");
    await row.hover();
    await row.getByTestId("tree-upload-docs").click();
    const [dirChooser] = await Promise.all([page.waitForEvent("filechooser"), page.getByTestId("tree-upload-docs-folder").click()]);
    await dirChooser.setFiles(src);
    await expect(page.getByTestId("upload-result")).toContainText("2 uploaded", { timeout: 15000 });
    expect(fs.readFileSync(path.join(docs, "upfolder", "inner", "two.md"), "utf-8")).toBe("# Two\n");
    // files dropped from the desktop onto a folder
    const dt = await page.evaluateHandle(() => {
      const d = new DataTransfer();
      d.items.add(new File(["dropped"], "dropped.txt", { type: "text/plain" }));
      return d;
    });
    await row.dispatchEvent("dragover", { dataTransfer: dt });
    await expect(row).toHaveClass(/drop-target/);
    await row.dispatchEvent("drop", { dataTransfer: dt });
    await expect.poll(() => fs.existsSync(path.join(docs, "dropped.txt")), { timeout: 15000 }).toBe(true);
    await expect(page.getByTestId("tree-file-docs/dropped.txt")).toBeVisible();
    await expect(row).not.toHaveClass(/drop-target/);
  } finally {
    cleanup();
  }
});

test("Local files: open a folder on a machine (over ssh), browse, edit and save its files", async ({ page }) => {
  await login(page);
  const dir = path.join(path.dirname(workspaceDir()), "localremote");
  fs.mkdirSync(path.join(dir, "sub"), { recursive: true });
  fs.writeFileSync(path.join(dir, "notes.txt"), "remote line\n");
  fs.writeFileSync(path.join(dir, "pic.png"), Buffer.from("89504e470d0a1a0a", "hex"));
  fs.writeFileSync(path.join(dir, "README.md"), "# Remote readme\n\n![pic](pic.png)\n");
  await page.getByTestId("activity-local").click();
  await page.getByTestId("local-open-remote").selectOption("e2e-remote");
  await expect(page.getByTestId("folder-picker")).toContainText("the file system of e2e-remote");
  await page.getByTestId("folder-picker-path").fill(dir);
  await page.getByTestId("folder-picker-path").press("Enter");
  await expect(page.getByTestId("folder-picker-selected")).toContainText(dir);
  await page.getByTestId("folder-picker-choose").click();
  const R = `e2e-remote:${dir}`;
  const root = page.locator(`[data-testid="local-root"][data-path="${R}"]`);
  await expect(root).toBeVisible();
  await expect(root.getByTestId("local-root-machine")).toHaveText("e2e-remote");
  // a chat about it: the agent runs on the machine, in the folder there (the fake ssh runs it here)
  await root.hover();
  await root.getByTestId("local-chat-root").click();
  await expect(page.getByTestId("local-chat-machine")).toHaveText("on e2e-remote");
  await expect(page.getByTestId("local-chat-new")).toContainText("where it runs that machine's own agent CLI");
  await expect(page.locator('[data-testid="local-chat-new"]').getByTestId("local-chat-session")).toHaveCount(0);
  await page.getByTestId("local-chat-first").fill("[[write:made-there.txt:::by the agent on the machine]]");
  await page.getByTestId("local-chat-send").click();
  await expect(page.locator('[data-testid="local-chat"] [data-testid="message-agent"][data-status="completed"]')).toHaveCount(1, { timeout: 20000 });
  expect(fs.readFileSync(path.join(dir, "made-there.txt"), "utf-8")).toBe("by the agent on the machine");
  await page.getByTestId("local-chat-close").click();
  const notes = page.locator(`[data-testid="local-item"][data-path="${R}/notes.txt"]`);
  if (!(await notes.isVisible())) await root.click();
  await expect(page.locator(`[data-testid="local-item"][data-path="${R}/sub"]`)).toBeVisible();
  await notes.click();
  const tab = page.locator(`[data-testid="local-tab"][data-path="${R}/notes.txt"]`);
  await expect(tab).toBeVisible();
  await expect(page.locator('[data-testid="local-monaco"] .view-lines')).toContainText("remote line");
  await expect(page.getByTestId("local-chat-file")).toBeVisible();
  await page.locator('[data-testid="local-monaco"] .view-lines').click();
  await page.keyboard.press("Control+End");
  await page.keyboard.type("saved over ssh\n");
  await expect(tab.locator(".webide-tab-close")).toHaveAttribute("data-dirty", "1");
  await page.keyboard.press("Control+s");
  await expect(tab.locator(".webide-tab-close")).toHaveAttribute("data-dirty", "0");
  expect(fs.readFileSync(path.join(dir, "notes.txt"), "utf-8")).toBe("remote line\nsaved over ssh\n");
  // a change there shows up in the clean tab
  fs.appendFileSync(path.join(dir, "notes.txt"), "CHANGED_THERE\n");
  await expect(page.locator('[data-testid="local-monaco"] .view-lines')).toContainText("CHANGED_THERE", { timeout: 15000 });
  // Markdown preview: its pictures come from the machine too
  await page.locator(`[data-testid="local-item"][data-path="${R}/README.md"]`).click();
  await expect(page.getByTestId("local-md-body").locator("h1")).toHaveText("Remote readme");
  await expect(page.getByTestId("local-md-body").locator("img")).toHaveAttribute("src", `/api/v1/local/raw?path=${encodeURIComponent(`${R}/pic.png`)}`);
  // a file by its machine:/path; the folder stays open after a reload
  await page.getByTestId("local-open-file").fill(`${R}/sub/../pic.png`);
  await page.getByTestId("local-open-file").press("Enter");
  await expect(page.getByTestId("local-image")).toBeVisible();
  await page.reload();
  await expect(root).toBeVisible({ timeout: 15000 });
  await expect(tab).toBeVisible();
  await root.hover();
  await root.getByTestId("local-close-root").click();
  await expect(root).toHaveCount(0);
  fs.rmSync(dir, { recursive: true, force: true });
});
// e2e shard split: the tests from here on pass without the ones above (scripts/test.sh --e2e may run them on a server of their own)
test("Local files: chat with the agent about a folder or a file, next to the editor", async ({ page }) => {
  await login(page);
  const dir = path.join(path.dirname(workspaceDir()), "localchat");
  fs.mkdirSync(path.join(dir, "src"), { recursive: true });
  fs.writeFileSync(path.join(dir, "src", "main.py"), "print('hi')\n");
  await page.getByTestId("activity-local").click();
  await page.getByTestId("local-open-folder").click();
  await expect(page.getByTestId("folder-picker-selected")).toContainText("/");
  await page.getByTestId("folder-picker-path").fill(dir);
  await page.getByTestId("folder-picker-path").press("Enter");
  await expect(page.getByTestId("folder-picker-selected")).toContainText(dir);
  await page.getByTestId("folder-picker-choose").click();
  const root = page.locator(`[data-testid="local-root"][data-path="${dir}"]`);
  await expect(root).toBeVisible();
  // the folder: 💬 on its row
  await root.hover();
  await root.getByTestId("local-chat-root").click();
  await expect(page.getByTestId("local-chat-new")).toContainText(dir);
  // a wiki folder of the window as the chat's reference wiki
  await expect(page.getByTestId("local-chat-wiki")).toHaveValue("");
  await page.getByTestId("local-chat-wiki").selectOption({ index: 1 });
  await expect(page.getByTestId("local-chat-new")).toContainText("as its reference");
  await page.getByTestId("local-chat-first").fill("What is in this local folder?");
  await page.getByTestId("local-chat-send").click();
  const done = page.locator('[data-testid="local-chat"] [data-testid="message-agent"][data-status="completed"]');
  await expect(done).toContainText("echo: What is in this local folder?", { timeout: 20000 });
  await expect(page.getByTestId("chat-scope-label")).toHaveText("Local files");
  const aboutOf = async () => (await (await page.request.get(`/api/v1/local/chats?path=${encodeURIComponent(dir)}`)).json()).chats[0].about;
  const wikiId = await page.getByTestId("local-chat-wiki").inputValue();
  expect(wikiId).not.toBe("");
  expect((await aboutOf()).wiki).toBe(wikiId);
  await page.getByTestId("local-chat-wiki").selectOption(""); // dropped in the open chat
  await expect.poll(async () => (await aboutOf()).wiki ?? null).toBeNull();
  // the chat's bar folds the file editor too: the chat takes the width; the strip brings the editor back
  await page.getByTestId("local-chat-splitter").hover();
  await page.getByTestId("local-chat-splitter-fold-other").click();
  await expect(page.locator(".local-split")).toHaveClass(/editor-folded/);
  await page.getByTestId("local-editor-unfold").click();
  await expect(page.locator(".local-split")).not.toHaveClass(/editor-folded/);
  await expect(page.getByTestId("chat-actions")).toHaveCount(0); // nothing to distill into the wiki
  await expect(page.getByTestId("chat-review-changes")).toHaveCount(0);
  await page.getByTestId("chat-input").fill("And src?");
  await page.getByTestId("chat-send").click();
  await expect(done.last()).toContainText("echo: And src?", { timeout: 20000 });
  // a file: from its open tab
  if (!(await page.locator(`[data-testid="local-item"][data-path="${dir}/src"]`).isVisible())) await root.click();
  await page.locator(`[data-testid="local-item"][data-path="${dir}/src"]`).click();
  await page.locator(`[data-testid="local-item"][data-path="${dir}/src/main.py"]`).click();
  await page.getByTestId("local-chat-file").click();
  await expect(page.getByTestId("local-chat")).toHaveAttribute("data-path", `${dir}/src/main.py`);
  await expect(page.getByTestId("local-chat-new")).toBeVisible();
  // continue an existing agent session (here: the folder chat's) instead of a new one
  const sessionOf = async (p: string) => {
    const c = (await (await page.request.get(`/api/v1/local/chats?path=${encodeURIComponent(p)}`)).json()).chats[0];
    const t = await (await page.request.get(`/api/v1/documents/${c.document_id}/threads`, { headers: { "X-Workspace": c.workspace_id } })).json();
    return t.threads[0].last_session_id as string;
  };
  const folderSession = await sessionOf(dir);
  await page.locator('[data-testid="local-chat-new"]').getByTestId("local-chat-session").click();
  await expect(page.getByTestId("session-picker")).toContainText("Continue an agent session");
  await page.locator(`[data-testid="session-pick-app"][data-session="${folderSession}"]`).click();
  await expect(page.getByTestId("session-picker")).toHaveCount(0);
  await expect(page.getByTestId("local-chat-session-chosen")).toBeVisible();
  await page.getByTestId("local-chat-first").fill("Same session about main.py?");
  await page.getByTestId("local-chat-send").click();
  await expect(done.last()).toContainText("echo: Same session about main.py?", { timeout: 20000 });
  expect(await sessionOf(`${dir}/src/main.py`)).toBe(folderSession);
  // in an open chat, 🔗 sends the next message to the chosen session
  await page.locator(".local-chat-bar").getByTestId("local-chat-session").click();
  await page.locator(`[data-testid="session-pick-app"][data-session="${folderSession}"]`).click();
  await expect(page.getByTestId("local-chat-session-next")).toContainText("next message continues");
  await page.getByTestId("local-chat-session-clear").click();
  await expect(page.getByTestId("local-chat-session-next")).toHaveCount(0);
  await page.locator('[data-testid="local-chat-pick"]').selectOption("");
  await expect(page.getByTestId("local-chat-new")).toBeVisible();
  // select a part of the file: ask about it (the quote, with its lines, goes with the message)
  await page.locator('[data-testid="local-monaco"] .view-lines').click();
  await page.keyboard.press("Control+Home");
  await page.keyboard.press("Shift+End");
  await page.getByTestId("local-ask-selection").click();
  await expect(page.getByTestId("local-chat-quote")).toContainText("print('hi')");
  await expect(page.getByTestId("local-chat-quote")).toContainText("line 1");
  await page.getByTestId("local-chat-first").fill("What does it print?");
  await page.getByTestId("local-chat-send").click();
  await expect(done.last()).toContainText("What does it print?", { timeout: 20000 });
  await expect(page.locator('[data-testid="local-chat"] [data-testid="message-user"]').last()).toContainText("About this part of `main.py` (line 1): > print('hi')");
  await expect(page.getByTestId("local-chat-quote")).toHaveCount(0);
  // the folder's chat is still there; not in the wiki's Chats
  await root.hover();
  await root.getByTestId("local-chat-root").click();
  await expect(page.getByTestId("local-chat-pick").locator("option")).toHaveCount(2);
  const listed = await (await page.request.get("/api/v1/chats")).json();
  expect(listed.chats.map((c: { title: string }) => c.title)).not.toContain("What is in this local folder?");
  await page.getByTestId("local-chat-close").click();
  await expect(page.getByTestId("local-chat")).toHaveCount(0);
  await root.hover();
  await root.getByTestId("local-close-root").click();
  await expect(root).toHaveCount(0);
  await page.getByTestId("activity-files").click();
  fs.rmSync(dir, { recursive: true, force: true });
});

test("Agent answers show images: linked PNG / SVG files, Markdown images and ```svg blocks", async ({ page }) => {
  await login(page);
  const dir = path.join(path.dirname(workspaceDir()), "chatimages");
  fs.mkdirSync(dir, { recursive: true });
  const png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==";
  fs.writeFileSync(path.join(dir, "plot.png"), Buffer.from(png, "base64"));
  fs.writeFileSync(path.join(dir, "chart.svg"), '<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20"><rect width="20" height="20" fill="red"/></svg>');
  await page.getByTestId("activity-local").click();
  await page.getByTestId("local-open-folder").click();
  await page.getByTestId("folder-picker-path").fill(dir);
  await page.getByTestId("folder-picker-path").press("Enter");
  await expect(page.getByTestId("folder-picker-selected")).toContainText(dir);
  await page.getByTestId("folder-picker-choose").click();
  const root = page.locator(`[data-testid="local-root"][data-path="${dir}"]`);
  await root.hover();
  await root.getByTestId("local-chat-root").click();
  const svgBlock = '```svg\n<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><circle r="5" cx="5" cy="5"/></svg>\n```';
  await page.getByTestId("local-chat-first").fill(`The plot: [plot](${dir}/plot.png), the chart \`${dir}/chart.svg\`, inline ![pic](${dir}/plot.png) and a missing [one](${dir}/none.png)\n\n${svgBlock}\n\n\`\`\`mermaid\nflowchart TD\n  A["Alice: two\\nlines"] -- Yes --> B{"Bob?"}\n\`\`\``);
  await page.getByTestId("local-chat-send").click();
  const done = page.locator('[data-testid="local-chat"] [data-testid="message-agent"][data-status="completed"]');
  await expect(done).toContainText("echo: The plot", { timeout: 20000 });
  const pics = done.locator('a[data-image="1"]');
  await expect(pics).toHaveCount(4); // plot.png once, chart.svg, the ```svg block, none.png (hidden)
  const loaded = async (sel: string) => done.locator(sel).evaluate((i: HTMLImageElement) => i.complete && i.naturalWidth > 0);
  await expect.poll(() => loaded(`img[src*="plot.png"]`)).toBe(true);
  await expect.poll(() => loaded(`img[src*="chart.svg"]`)).toBe(true);
  await expect.poll(() => loaded(`a[data-image] img[src^="data:image/svg+xml"]`)).toBe(true);
  await expect(done.locator("details summary").first()).toHaveText("SVG source");
  await expect(done.locator('a.msg-image-auto:has(img[src*="none.png"])')).toBeHidden();
  await expect(done.locator(`a[href="${dir}/none.png"]`)).toBeVisible(); // the link itself stays
  // clicking a picture (SVG, PNG …) opens it in a dialog in this window (no new tab)
  const pagesBefore = page.context().pages().length;
  await done.locator('img[src*="chart.svg"]').click();
  await expect(page.getByTestId("svg-lightbox").locator('img[src*="chart.svg"]')).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("svg-lightbox")).toHaveCount(0);
  await done.locator('a[data-image] img[src^="data:image/svg+xml"]').click();
  await expect(page.getByTestId("svg-lightbox").locator('img[src^="data:image/svg+xml"]')).toBeVisible();
  await page.getByTestId("svg-lightbox-close").click();
  await expect(page.getByTestId("svg-lightbox")).toHaveCount(0);
  await done.locator('img[src*="plot.png"]:visible').first().click();
  await expect(page.getByTestId("svg-lightbox").locator('img[src*="plot.png"]')).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("svg-lightbox")).toHaveCount(0);
  expect(page.context().pages().length).toBe(pagesBefore);
  // a ```mermaid block is drawn as a diagram (source folded below), and opens in the dialog too
  const mer = done.getByTestId("mermaid-diagram");
  await expect(mer.locator('img[src^="data:image/svg+xml"]')).toBeVisible({ timeout: 20000 });
  // (a line break in a label is HTML in the SVG: the picture must still load)
  await expect.poll(() => mer.locator("img").evaluate((i: HTMLImageElement) => i.complete && i.naturalWidth > 0)).toBe(true);
  await expect(mer.locator("details summary")).toHaveText("Diagram source");
  const merSvg = decodeURIComponent((await mer.locator("img").getAttribute("src"))!);
  expect(merSvg).toContain("Alice");
  // labels are SVG text: an HTML label (<foreignObject>) is sized in the page and clipped inside the <img>
  expect(merSvg).not.toContain("<foreignObject");
  await mer.locator("img").click();
  await expect(page.getByTestId("svg-lightbox")).toBeVisible();
  await page.keyboard.press("Escape");
  const svgRes = await page.request.get(`/api/v1/local/raw?path=${encodeURIComponent(dir + "/chart.svg")}`);
  expect(svgRes.headers()["content-security-policy"]).toContain("sandbox");
  await page.getByTestId("local-chat-close").click();
  await root.hover();
  await root.getByTestId("local-close-root").click();
  await page.getByTestId("activity-files").click();
  fs.rmSync(dir, { recursive: true, force: true });
});

test("PR diff: copy the file path, expand hidden lines around a change, expand / collapse the whole file", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await ensureGithubSignIn(page);
  await page.goto("/");
  await page.getByTestId("login-github").click();
  await page.getByTestId("activity-reviews").click();
  await page.locator('[data-testid="review-pr"][data-number="101"]').click();
  await page.getByTestId("pr-tab-files").click();
  if ((await page.getByTestId("pr-layout-unified").getAttribute("aria-selected")) !== "true") await page.getByTestId("pr-layout-unified").click();
  const f = page.locator('[data-testid="pr-file"][data-file="c10/xpu/stub.cpp"]');
  await expect(f).toBeVisible();
  if ((await f.locator(".diff-table").count()) === 0) await f.locator(".diff-file-head").click();
  await f.getByTestId("pr-copy-path").click();
  await expect(f.getByTestId("pr-copy-path")).toHaveText("✓");
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe("c10/xpu/stub.cpp");
  const rows = f.locator('[data-testid="pr-diff-row"]');
  const n0 = await rows.count();
  // the 9 lines above the hunk: one click shows them all
  await f.locator(".diff-line.hunk").first().getByTestId("pr-expand-all").click();
  await expect(f.locator(".diff-line.expanded")).toHaveCount(9);
  await expect(f.locator(".diff-line.expanded").first()).toContainText("// line 1");
  // below the last change: 20 at a time, then the rest
  const tail = f.locator(".diff-line.hunk").last();
  await tail.getByTestId("pr-expand-down").click();
  await expect(f.locator(".diff-line.expanded")).toHaveCount(29);
  await expect(f.locator('.diff-line.expanded[data-line="33"]')).toContainText("// line 33");
  await f.locator(".diff-line.hunk").last().getByTestId("pr-expand-all").click();
  await expect(f.locator(".diff-line.expanded")).toHaveCount(36);
  await expect(f.getByTestId("pr-collapse-all")).toBeVisible();
  await f.getByTestId("pr-collapse-all").click();
  await expect(rows).toHaveCount(n0);
  await f.getByTestId("pr-file-expand-all").click();
  await expect(f.locator(".diff-line.expanded")).toHaveCount(36);
  // side by side too
  await page.getByTestId("pr-layout-split").click();
  await expect(f.locator(".diff-line.split-row.expanded")).toHaveCount(36);
  await page.getByTestId("pr-layout-unified").click();
  // go to definition: Ctrl-click a name in the code opens the file where it is defined, at that line
  const box = await f.locator('.diff-line[data-line="10"] td.code').evaluate((td) => {
    const t = [...td.childNodes].find((n) => n.nodeType === Node.TEXT_NODE && (n.textContent ?? "").includes("load"))!;
    const r = document.createRange();
    const i = t.textContent!.indexOf("load");
    r.setStart(t, i + 1);
    r.setEnd(t, i + 2);
    const b = r.getBoundingClientRect();
    return { x: b.x + b.width / 2, y: b.y + b.height / 2 };
  });
  await page.keyboard.down("Control");
  await page.mouse.click(box.x, box.y);
  await page.keyboard.up("Control");
  const peek = page.getByTestId("def-peek");
  await expect(peek).toContainText("load");
  await expect(peek.getByTestId("def-source").locator("tr.def-target")).toContainText("static void load() {");
  await expect(peek).toContainText("c10/xpu/stub.cpp:3");
  await expect(f.locator(".diff-line.selected")).toHaveCount(0); // the click did not start a line selection
  await page.keyboard.press("Escape");
  await expect(peek).toHaveCount(0);
  await page.getByTestId("activity-files").click();
});

test("GitHub quota: the chip shows when GitHub requests are slowed down or waiting, and says when they go on", async ({ page }) => {
  await login(page);
  await page.getByTestId("activity-insights").click();
  await expect(page.getByTestId("insights-view")).toBeVisible();
  await expect(page.getByTestId("gh-rate")).toHaveCount(0); // plain RUNNING: nothing shown
  expect(await (await page.request.get("/fake-github/rate?remaining=0")).json()).toBe("WAITING_FOR_RATE_LIMIT");
  const r = await (await page.request.get("/api/v1/github/rate")).json();
  expect(r.buckets.graphql).toMatchObject({ limit: 5000, remaining: 0 });
  await page.reload();
  await expect(page.getByTestId("gh-rate")).toBeVisible({ timeout: 15000 });
  await expect(page.getByTestId("gh-rate")).toHaveAttribute("data-state", "WAITING_FOR_RATE_LIMIT");
  await expect(page.getByTestId("gh-rate")).toContainText(/waiting for the rate limit · goes on at \d\d:\d\d/);
  await expect(page.getByTestId("gh-rate")).toHaveAttribute("title", /graphql 0\/5000/);
  await page.request.get("/fake-github/rate?remaining=5000");
  await page.reload();
  await expect(page.getByTestId("insights-view")).toBeVisible();
  await expect(page.getByTestId("gh-rate")).toHaveCount(0);
  await page.getByTestId("activity-files").click();
});

test("Repo Insights: a Trend chat per repository — the agent reads its data; a period helper; follow-ups; kept out of Chats", async ({ page }) => {
  await login(page);
  await page.getByTestId("activity-insights").click();
  await page.locator('[data-testid="insights-repo"][data-repo="pytorch/pytorch"]').click();
  await page.getByTestId("insights-tab-chat").click();
  await expect(page.getByTestId("trend-chat-new-page")).toContainText("Chat about pytorch/pytorch");
  await expect(page.getByTestId("insights-period-custom")).toHaveCount(0); // no report form on this tab
  await page.getByTestId("trend-chat-since").fill("2026-11-01");
  await page.getByTestId("trend-chat-until").fill("2026-11-10");
  await page.getByTestId("trend-chat-period-ask").click();
  await expect(page.getByTestId("trend-chat-first")).toHaveValue(/from 2026-11-01 to 2026-11-10/);
  await page.getByTestId("trend-chat-send").click();
  const done = page.locator('[data-testid="message-agent"][data-status="completed"]');
  await expect(done).toContainText("echo: Summarize all the reports and daily summaries of pytorch/pytorch from 2026-11-01", { timeout: 20000 });
  await expect(page.getByTestId("trend-chat")).toHaveCount(1);
  await expect(page.getByTestId("chat-actions")).toHaveCount(0); // nothing to distill into the wiki
  await expect(page.getByTestId("chat-review-changes")).toHaveCount(0);
  await page.getByTestId("chat-input").fill("And the RFCs?");
  await page.getByTestId("chat-send").click();
  await expect(done.last()).toContainText("echo: And the RFCs?", { timeout: 20000 });
  await expect(page.getByTestId("trend-chat")).toContainText("4 messages");
  // only in this repository's Trend page
  const listed = await (await page.request.get("/api/v1/chats")).json();
  expect(listed.chats.map((c: { title: string }) => c.title).filter((t: string) => t.startsWith("Summarize all the reports"))).toEqual([]);
  await page.locator('[data-testid="insights-repo"][data-repo="vllm-project/vllm"]').click();
  await expect(page.getByTestId("trend-chat-new-page")).toBeVisible();
  await expect(page.getByTestId("trend-chat")).toHaveCount(0);
  await page.locator('[data-testid="insights-repo"][data-repo="pytorch/pytorch"]').click();
  await page.getByTestId("trend-chat").click();
  await page.getByTestId("chat-archive").click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("trend-chat-new-page")).toBeVisible();
  await expect(page.getByTestId("trend-chat")).toHaveCount(0);
  await page.getByTestId("insights-tab-reports").click();
  await page.getByTestId("activity-files").click();
});

test("Repo Insights: the history in the folder, a week's report (daily summaries made, commits, highlights), chat, settings", async ({ page }) => {
  await login(page);
  await page.getByTestId("activity-insights").click();
  await expect(page.getByTestId("insights-panel")).toBeVisible();
  await expect(page.getByTestId("view-document")).toBeVisible(); // the same header as the wiki's
  await expect(page.getByTestId("view-document")).not.toHaveClass(/active/);
  await expect(page.getByTestId("insights-repo")).toHaveCount(7);
  await dragSideList(page, 80); // the repository list ┃ the page: a resize bar between them
  // a red badge counts the new things not read yet (daily summaries + reports by default; configurable)
  const unread = (await (await page.request.get("/api/v1/insights/unread")).json()).repos as Record<string, { daily: number; reports: number }>;
  const total = Object.values(unread).reduce((n, u) => n + u.daily + u.reports, 0);
  const daily = Object.values(unread).reduce((n, u) => n + u.daily, 0);
  if (total > 0) await expect(page.getByTestId("activity-insights-badge")).toHaveText(total > 99 ? "99+" : String(total));
  else await expect(page.getByTestId("activity-insights-badge")).toHaveCount(0);
  await page.getByTestId("insights-badge-mode").selectOption("daily");
  if (daily > 0) await expect(page.getByTestId("activity-insights-badge")).toHaveText(daily > 99 ? "99+" : String(daily));
  else await expect(page.getByTestId("activity-insights-badge")).toHaveCount(0);
  await page.getByTestId("insights-badge-mode").selectOption("off");
  await expect(page.getByTestId("activity-insights-badge")).toHaveCount(0);
  await expect(page.getByTestId("insights-repo-unread")).toHaveCount(0);
  await page.getByTestId("insights-badge-mode").selectOption("daily+reports");
  // the order of the repositories: drag one, Alt+↑ / Alt+↓, or ↑ / ↓ in the settings; it is kept
  const repoOrder = () => page.getByTestId("insights-repo").evaluateAll((els) => els.map((e) => e.getAttribute("data-repo")));
  const order0 = await repoOrder();
  await page.locator(`[data-testid="insights-repo"][data-repo="${order0[0]}"]`).dragTo(page.locator(`[data-testid="insights-repo"][data-repo="${order0[1]}"]`), { targetPosition: { x: 20, y: 30 } });
  await expect.poll(repoOrder).toEqual([order0[1], order0[0], ...order0.slice(2)]);
  await page.reload();
  await expect.poll(repoOrder, { timeout: 15000 }).toEqual([order0[1], order0[0], ...order0.slice(2)]);
  await page.locator(`[data-testid="insights-repo"][data-repo="${order0[0]}"]`).focus();
  await page.keyboard.press("Alt+ArrowUp");
  await expect.poll(repoOrder).toEqual(order0);
  await page.getByTestId("insights-settings-open").click();
  await page.locator(`[data-testid="insights-repo-cfg"][data-repo="${order0[1]}"]`).getByTestId("insights-repo-up").click();
  await page.getByTestId("insights-repos-save").click();
  await expect.poll(repoOrder).toEqual([order0[1], order0[0], ...order0.slice(2)]); // the list follows the settings
  await page.locator(`[data-testid="insights-repo-cfg"][data-repo="${order0[1]}"]`).getByTestId("insights-repo-down").click();
  await page.getByTestId("insights-repos-save").click();
  await expect.poll(repoOrder).toEqual(order0);
  await page.locator('[data-testid="insights-repo"][data-repo="pytorch/pytorch"]').click();
  await expect(page.getByTestId("insights-view")).toContainText("daily summaries 2026-11-10 … 2026-11-10 (1)");
  // a day of the history
  await page.getByTestId("insights-tab-daily").click();
  await expect(page.locator('[data-testid="insights-day"][data-day="2026-11-10"]').getByTestId("insights-new-count")).toHaveText("🆕 2");
  // grouped by year, foldable, with the year's unread new things
  const y2026 = page.locator('[data-testid="insights-year-group"][data-year="2026"]');
  await expect(y2026.getByTestId("insights-year-head")).toContainText("2026 (1)");
  await expect(y2026.getByTestId("insights-year-new")).toHaveText("🆕 2");
  await y2026.getByTestId("insights-year-head").click();
  await expect(page.getByTestId("insights-day")).toHaveCount(0);
  await y2026.getByTestId("insights-year-head").click();
  await page.locator('[data-testid="insights-day"][data-day="2026-11-10"]').click();
  await expect(page.getByTestId("insights-file-view")).toContainText("Old day");
  // what is new is highlighted: the "What's new" section boxed, the marks as NEW badges, the new things' bullets tinted
  const dayView = page.getByTestId("insights-file-view");
  await expect(dayView.locator("section.waw-new-section h2.waw-new-head")).toHaveText("NEWWhat's new");
  await expect(dayView.locator("h1 + section.waw-new-section h2 + p")).toHaveText("Summary: 2 new additions: Ring buffer API, Device mesh; 1 extension: Mesh slicing.");
  await expect(dayView.locator("section.waw-new-section li")).toHaveCount(3);
  await expect(dayView.locator("section.waw-new-section")).not.toContainText("did a thing"); // the section ends at the next heading
  await expect(dayView.locator(".waw-new-badge")).toHaveCount(3);
  await expect(dayView.locator("li.waw-new")).toHaveCount(2);
  await expect(dayView.locator("li.waw-new .waw-new-name")).toHaveText(["Ring buffer API", "Device mesh"]);
  // an extension of something known: its own badge, not counted as new
  await expect(dayView.locator("li.waw-ext .waw-ext-badge")).toHaveText("EXTENDS");
  await expect(dayView.locator("li.waw-ext .waw-ext-name")).toHaveText("Mesh slicing");
  await expect(dayView.locator("li.waw-ext")).toContainText("(extends Device mesh)");
  await expect(dayView.locator(".insights-md")).not.toContainText("🆕");
  // each new thing can be marked read: the list counts the unread ones, none when all are read
  await expect(dayView.getByTestId("insights-new-unread")).toHaveText("🆕 2 of 2 unread");
  const dayRow = page.locator('[data-testid="insights-day"][data-day="2026-11-10"]');
  await dayView.locator('.waw-new-badge[data-new-name="device mesh"]').click();
  await expect(dayView.locator('.waw-new-badge[data-new-name="device mesh"]')).toHaveText("READ");
  await expect(dayView.locator("li.waw-new-read")).toHaveText(/Device mesh/);
  await expect(dayView.getByTestId("insights-new-unread")).toHaveText("🆕 1 of 2 unread");
  await expect(dayRow.getByTestId("insights-new-count")).toHaveText("🆕 1");
  await dayView.getByTestId("insights-new-all-read").click();
  await expect(dayView.getByTestId("insights-new-unread")).toHaveText("🆕 0 of 2 unread");
  await expect(dayRow.getByTestId("insights-new-count")).toHaveCount(0);
  await dayView.locator('.waw-new-badge[data-new-name="ring buffer api"]').first().click(); // unread again
  await expect(dayRow.getByTestId("insights-new-count")).toHaveText("🆕 1");
  await dayView.getByTestId("insights-new-all-unread").click();
  await expect(dayRow.getByTestId("insights-new-count")).toHaveText("🆕 2");
  // the agent of one Make: sent with that run only (a clear too), then the picker is as in the settings again
  const runs: any[] = [];
  await page.route("**/api/v1/insights/run", async (route) => {
    runs.push(route.request().postDataJSON());
    await route.fulfill({ status: 202, contentType: "application/json",
      body: JSON.stringify({ id: "e2e-run", kind: "daily", repo: "acme/proj", status: "done", step: "done", error: null, log: [], agent_configs: {} }) });
  });
  const runAgent = page.locator(".insights-items").getByTestId("insights-run-agent"); // (the daily list's, not the report form's)
  await runAgent.getByTestId("agent-picker-button").click();
  await runAgent.getByTestId("agent-picker-edit-system_id").selectOption("");
  await runAgent.getByTestId("agent-picker-edit-provider").selectOption("codex");
  await page.keyboard.press("Escape");
  await expect(runAgent.getByTestId("agent-picker-button")).toHaveClass(/overridden/);
  await page.getByTestId("insights-run-daily").click();
  await expect.poll(() => runs.length).toBe(1);
  expect(runs[0].agent_config).toEqual({ system_id: "", provider: "codex" });
  await expect(runAgent.getByTestId("agent-picker-button")).not.toHaveClass(/overridden/);
  await expect(runAgent.getByTestId("insights-run-agent-reset")).toHaveCount(0);
  await page.getByTestId("insights-run-daily").click();
  await expect.poll(() => runs.length).toBe(2);
  expect(runs[1].agent_config).toBeUndefined(); // the next Make: as in the settings
  await page.unroute("**/api/v1/insights/run");
  // select a whole year (or the whole list) and mark it read at once; the open summary follows
  await y2026.getByTestId("insights-year-pick").check();
  await expect(dayRow.getByTestId("insights-day-pick")).toBeChecked();
  await expect(page.getByTestId("insights-day-pick-all")).toBeChecked();
  await expect(page.getByTestId("insights-day-picked")).toContainText("1 selected");
  await page.getByTestId("insights-day-picked").getByTestId("insights-picked-read").click();
  await expect(dayRow.getByTestId("insights-new-count")).toHaveCount(0);
  await expect(y2026.getByTestId("insights-year-new")).toHaveCount(0);
  await expect(dayView.getByTestId("insights-new-unread")).toHaveText("🆕 0 of 2 unread");
  await expect(page.getByTestId("insights-day-picked").getByTestId("insights-picked-read")).toBeDisabled();
  await page.getByTestId("insights-day-picked").getByTestId("insights-picked-unread").click();
  await expect(dayRow.getByTestId("insights-new-count")).toHaveText("🆕 2");
  await page.getByTestId("insights-day-pick-all").uncheck();
  await expect(page.getByTestId("insights-day-picked")).not.toContainText("selected");
  // XPU highlights of the history
  await page.getByTestId("insights-tab-highlights").click();
  await page.getByTestId("insights-hl-view-day").click();
  await page.getByTestId("insights-hl-since").fill("2026-11-08");
  // the three tabs fill the list's width
  const tabsBox = (await page.locator(".insights-list .insights-tabs").first().boundingBox())!;
  const listBox = (await page.locator(".insights-list").boundingBox())!;
  expect(Math.abs(tabsBox.width - listBox.width)).toBeLessThan(2);
  // per day: the days are listed on the left like Daily (newest first), the chosen day's highlights on the right;
  // what an earlier day already had is marked (and can be hidden)
  await expect(page.locator(".insights-list").getByTestId("insights-hl-day")).toHaveCount(2);
  await expect(page.getByTestId("insights-hl-day").first()).toHaveAttribute("data-day", "2026-11-10");
  await expect(page.getByTestId("insights-hl-day").last()).toHaveAttribute("data-day", "2026-11-09");
  // the newest day is shown first
  await expect(page.getByTestId("insights-hl-day").first()).toHaveAttribute("aria-selected", "true");
  await expect(page.getByTestId("insights-hl-day").last()).toHaveAttribute("aria-selected", "false");
  await expect(page.locator(".insights-main").getByTestId("insights-hl-day-list")).toHaveAttribute("data-day", "2026-11-10");
  await expect(page.getByTestId("insights-hl")).toHaveCount(3);
  await expect(page.getByTestId("insights-hl-seen")).toHaveCount(1);
  await page.getByTestId("insights-hl-only-new").check();
  await expect(page.getByTestId("insights-hl")).toHaveCount(2);
  await page.getByTestId("insights-hl-only-new").uncheck();
  await page.getByTestId("insights-hl-day").last().click();
  await expect(page.getByTestId("insights-hl-day-list")).toHaveAttribute("data-day", "2026-11-09");
  await expect(page.getByTestId("insights-hl")).toHaveCount(1);
  // flat: each item once (the newest run's score), with the days it was on
  await page.getByTestId("insights-hl-view-flat").click();
  await expect(page.getByTestId("insights-hl")).toHaveCount(3);
  await expect(page.getByTestId("insights-hl").first()).toContainText("XCCL all-gather");
  const inductor = page.getByTestId("insights-hl").filter({ hasText: "Inductor heuristic tuned for CUDA" });
  await expect(inductor.getByTestId("insights-hl-days")).toContainText("on 2 days");
  await expect(inductor.locator(".insights-score")).toHaveText("90");
  // discuss a selected part of the highlights shown (or all of them)
  await expect(page.getByTestId("insights-hl-chat")).toBeEnabled();
  await page.evaluate(() => {
    const root = document.querySelector('[data-testid="insights-highlights"] .insights-report-text')!;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    let n = walker.nextNode() as Text | null;
    while (n && n.data.indexOf("XCCL all-gather") < 0) n = walker.nextNode() as Text | null;
    const i = n!.data.indexOf("XCCL all-gather");
    const range = document.createRange();
    range.setStart(n!, i);
    range.setEnd(n!, i + "XCCL all-gather".length);
    window.getSelection()!.removeAllRanges();
    window.getSelection()!.addRange(range);
    root.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
  });
  await page.getByTestId("insights-sel-open").click();
  await expect(page.getByTestId("insights-sel-quote")).toHaveText("XCCL all-gather");
  await page.getByTestId("insights-sel-input").fill("Does this affect us?");
  await page.getByTestId("insights-sel-send").click();
  await expect(page.getByTestId("insights-disc").getByTestId("message-user").first()).toContainText("Does this affect us?", { timeout: 15000 });
  await expect(page.getByTestId("insights-disc").getByTestId("message-user").first()).toContainText("XCCL all-gather");
  await expect(page.getByTestId("insights-highlights")).toBeVisible();
  await expect(page.getByTestId("chats-page")).toBeHidden();
  // like the other pages: the list's bar folds the highlights (the strip brings them back) or the list itself, and the
  // discussions' bar folds the highlights too; the buttons come where the pointer is on the bar
  const bar = page.getByTestId("insights-list-splitter");
  const bb = (await bar.boundingBox())!;
  await page.mouse.move(bb.x + bb.width / 2, bb.y + 60);
  const fb = (await page.getByTestId("insights-list-splitter-fold-other").boundingBox())!;
  expect(Math.abs(fb.y - (bb.y + 60))).toBeLessThan(40);
  await page.getByTestId("insights-list-splitter-fold-other").click();
  await expect(page.getByTestId("insights-highlights")).toBeHidden();
  // folded stays folded after a reload
  await page.reload();
  await expect(page.getByTestId("insights-main-unfold")).toBeVisible({ timeout: 15000 });
  await expect(page.getByTestId("insights-highlights")).toBeHidden();
  await page.getByTestId("insights-main-unfold").click();
  await expect(page.getByTestId("insights-highlights")).toBeVisible();
  await page.getByTestId("insights-list-splitter").hover();
  await page.getByTestId("insights-list-splitter-fold").click();
  await expect(page.locator(".insights-list")).toHaveCount(0);
  await expect(page.getByTestId("insights-list-splitter-fold")).toContainText("List"); // a strip naming it, not a hairline
  await page.getByTestId("insights-list-splitter-fold").click();
  await expect(page.locator(".insights-list")).toBeVisible();
  await page.locator(".insights-disc .resizer").hover();
  const hlDiscW = (await page.getByTestId("insights-disc").boundingBox())!.width;
  await page.getByTestId("insights-disc-fold-other").click();
  await expect(page.getByTestId("insights-highlights")).toBeHidden();
  await expect(page.getByTestId("insights-disc")).toBeVisible();
  await expect.poll(async () => (await page.getByTestId("insights-disc").boundingBox())!.width).toBeGreaterThan(hlDiscW + 100); // it takes the width
  await page.getByTestId("insights-main-unfold").click();
  await page.getByTestId("insights-hl-view-day").click();
  await page.getByTestId("insights-hl-day").first().click();
  // without GitHub sign-in (no PR Review) the links go to GitHub
  await expect(page.getByTestId("insights-hl-open")).toHaveCount(0);
  await expect(page.getByTestId("insights-hl").first().locator('a[href^="https://github.com/"]').first()).toHaveAttribute("target", "_blank");
  // a report of a custom week: the missing days are made from GitHub, the commits read, then the report
  await page.getByTestId("insights-period-custom").click();
  await page.getByTestId("insights-since").fill("2026-11-08");
  await page.getByTestId("insights-until").fill("2026-11-12");
  await page.getByTestId("insights-preset").selectOption("xpu");
  // what is new is compared with a baseline: by default the period before; here from a picked date
  await expect(page.getByTestId("insights-baseline-mode")).toHaveValue("previous");
  await expect(page.getByTestId("insights-baseline-date")).toHaveCount(0);
  await page.getByTestId("insights-baseline-mode").selectOption("after");
  await page.getByTestId("insights-baseline-date").fill("2026-11-01");
  await page.getByTestId("insights-create").click();
  const view = page.getByTestId("insights-report-view");
  await expect(view).toHaveAttribute("data-status", "done", { timeout: 30000 });
  await expect(view).toContainText("Fake report");
  await expect(view.getByTestId("insights-report-baseline")).toHaveText("🆕 new vs from 2026-11-01 until the period (2026-11-01 … 2026-11-07)");
  await expect(view.locator("a", { hasText: "issue #777" })).toHaveAttribute("href", "https://github.com/pytorch/pytorch/issues/777");
  await view.locator("summary", { hasText: "Material" }).click();
  await expect(view).toContainText("Days with a summary of issues and PRs: 5");
  await expect(view).toContainText("Commits on the default branch");
  // the days it made are in the list now
  await page.getByTestId("insights-tab-daily").click();
  await expect(page.getByTestId("insights-day")).toHaveCount(5);
  // a daily summary: select a part of it and discuss it (or chat about all of it)
  await page.getByTestId("insights-day").first().click();
  const fileView = page.getByTestId("insights-file-view");
  await expect(fileView.locator(".insights-report-text")).not.toBeEmpty();
  await expect(fileView.getByTestId("insights-file-chat")).toBeVisible();
  const picked = await page.evaluate(() => {
    const root = document.querySelector('[data-testid="insights-file-view"] .insights-report-text')!;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    let n = walker.nextNode() as Text | null;
    while (n && n.data.trim().length < 6) n = walker.nextNode() as Text | null;
    const i = n!.data.search(/\S/);
    const range = document.createRange();
    range.setStart(n!, i);
    range.setEnd(n!, i + 6);
    window.getSelection()!.removeAllRanges();
    window.getSelection()!.addRange(range);
    root.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
    return n!.data.slice(i, i + 6).trim();
  });
  await page.getByTestId("insights-sel-open").click();
  await expect(page.getByTestId("insights-sel-quote")).toHaveText(picked);
  await page.getByTestId("insights-sel-send").click(); // no question: the agent explains it
  await expect(page.getByTestId("insights-disc").getByTestId("message-user").first()).toContainText("Explain it", { timeout: 15000 });
  await expect(fileView).toBeVisible();
  // a month of this year: its own category in the list
  await page.getByTestId("insights-tab-reports").click();
  await page.getByTestId("insights-period-month").click();
  await expect(page.getByTestId("insights-year")).toHaveValue(String(new Date().getUTCFullYear()));
  await page.getByTestId("insights-month").selectOption({ index: 0 }); // January
  await page.getByTestId("insights-create").click();
  await expect(view).toHaveAttribute("data-status", "done", { timeout: 60000 });
  await expect(view).toContainText(`January ${new Date().getUTCFullYear()}`);
  await expect(page.getByTestId("insights-group")).toHaveCount(2);
  await expect(page.locator('[data-testid="insights-group"][data-kind="monthly"]')).toContainText("Monthly (1)");
  await expect(page.locator('[data-testid="insights-group"][data-kind="dates"]')).toContainText("Dates (1)");
  await expect(page.locator('[data-testid="insights-group"][data-kind="monthly"]').getByTestId("insights-year-head")).toContainText(`${new Date().getUTCFullYear()} (1)`);
  // the week list: calendar weeks of the year
  await page.getByTestId("insights-period-week").click();
  await expect(page.getByTestId("insights-week").locator("option").first()).toContainText(/^Week \d+ · /);
  // reports can be selected: several in one chat, or deleted together
  const monthRow = page.locator('[data-testid="insights-group"][data-kind="monthly"]').getByTestId("insights-report");
  const datesRow = page.locator('[data-testid="insights-group"][data-kind="dates"]').getByTestId("insights-report");
  await monthRow.getByTestId("insights-report-pick").check();
  await datesRow.getByTestId("insights-report-pick").check();
  await expect(page.getByTestId("insights-picked")).toContainText("2 selected");
  await page.getByTestId("insights-picked-clear").click();
  await expect(page.getByTestId("insights-picked")).not.toContainText("selected");
  // select all at any level: the whole list, a category, a year of a category
  await page.getByTestId("insights-pick-all").check();
  await expect(page.getByTestId("insights-picked")).toContainText("2 selected");
  await expect(page.getByTestId("insights-picked-read")).toBeVisible();
  await page.getByTestId("insights-pick-all").uncheck();
  await page.locator('[data-testid="insights-group"][data-kind="monthly"]').getByTestId("insights-group-pick").check();
  await expect(monthRow.getByTestId("insights-report-pick")).toBeChecked();
  await expect(datesRow.getByTestId("insights-report-pick")).not.toBeChecked();
  await expect(page.getByTestId("insights-pick-all")).toHaveJSProperty("indeterminate", true);
  await page.locator('[data-testid="insights-group"][data-kind="dates"]').getByTestId("insights-year-pick").check();
  await expect(page.getByTestId("insights-picked")).toContainText("2 selected");
  await page.getByTestId("insights-picked-clear").click();
  // hover a category or a year: discuss all its finished reports
  const monthGroup = page.locator('[data-testid="insights-group"][data-kind="monthly"]');
  const monthHead = monthGroup.locator(".insights-head-row").first();
  await monthHead.hover();
  await expect(monthHead.getByTestId("insights-head-discuss")).toHaveAttribute("title", "Discuss all 1 finished Monthly report with the agent");
  await monthHead.getByTestId("insights-head-discuss").click();
  await expect(view).toContainText(`January ${new Date().getUTCFullYear()}`);
  await expect(page.getByTestId("insights-chat")).toBeVisible();
  const yearHead = monthGroup.getByTestId("insights-year-group").locator(".insights-head-row");
  await yearHead.hover();
  await expect(yearHead.getByTestId("insights-head-discuss")).toBeEnabled();
  await monthRow.getByTestId("insights-report-pick").check();
  await page.getByTestId("insights-picked-delete").click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("insights-group")).toHaveCount(1);
  await expect(page.getByTestId("insights-picked")).not.toContainText("selected");
  await datesRow.getByTestId("insights-report-pick").check();
  await expect(page.getByTestId("insights-picked-chat")).toBeEnabled();
  await page.getByTestId("insights-picked-clear").click();
  // reference folders for every discussion of the repository's reports
  await datesRow.first().getByTestId("insights-report-open").click();
  await expect(view).toContainText("Fake report");
  await page.getByTestId("insights-refs").click();
  await expect(page.getByTestId("context-folders")).toContainText("pytorch/pytorch");
  await page.getByTestId("context-folder-input").fill("/tmp");
  await page.getByTestId("context-folder-add").click();
  await expect(page.getByTestId("context-folder")).toHaveCount(1);
  await page.getByTestId("context-folders").getByRole("button", { name: "Close" }).click();
  // discuss a selected part of the report: your question, then a chat with the report as its material
  await page.evaluate(() => {
    const root = document.querySelector(".insights-report-text")!;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    let n = walker.nextNode() as Text | null;
    while (n && n.data.indexOf("Fake report") < 0) n = walker.nextNode() as Text | null;
    const i = n!.data.indexOf("Fake report");
    const range = document.createRange();
    range.setStart(n!, i);
    range.setEnd(n!, i + "Fake report".length);
    window.getSelection()!.removeAllRanges();
    window.getSelection()!.addRange(range);
    root.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
  });
  await page.getByTestId("insights-sel-open").click();
  await expect(page.getByTestId("insights-sel-quote")).toHaveText("Fake report");
  await expect(page.getByTestId("insights-sel-folders")).toContainText("pytorch/pytorch's reference folders apply too");
  await page.getByTestId("insights-sel-input").fill("What does this mean?");
  await page.getByTestId("insights-sel-send").click();
  // the discussion opens in the panel next to the report (not in Chats)
  const disc = page.getByTestId("insights-disc");
  await expect(disc.getByTestId("message-user").first()).toContainText("What does this mean?", { timeout: 15000 });
  await expect(view).toContainText("Fake report");
  await expect(page.getByTestId("chats-page")).toBeHidden();
  await expect(disc.locator('[data-testid="message-agent"][data-status="completed"]')).toHaveCount(1, { timeout: 30000 });
  // one more about all of it: a second discussion of the report, in the same panel
  await page.getByTestId("insights-chat").click();
  await expect(disc.getByTestId("message-user").first()).toContainText("three things I should look at first");
  await expect(disc.locator('[data-testid="message-agent"][data-status="completed"]')).toHaveCount(1, { timeout: 30000 });
  await disc.getByTestId("thread-back").click();
  await expect(disc.getByTestId("thread-item")).toHaveCount(2);
  // collapsed and back; reopening the report shows its discussions
  await disc.getByTestId("panel-collapse").click();
  await expect(page.getByTestId("insights-disc-expand")).toContainText("Discussions (2)");
  await page.getByTestId("insights-disc-expand").click();
  await datesRow.first().getByTestId("insights-report-open").click();
  await expect(page.getByTestId("insights-disc").getByTestId("thread-item")).toHaveCount(2);
  // the repository's reference folder off again
  await page.getByTestId("insights-refs").click();
  await page.getByTestId("context-folder-remove").click();
  await expect(page.getByTestId("context-folder")).toHaveCount(0);
  await page.getByTestId("context-folders").getByRole("button", { name: "Close" }).click();
  // settings
  await page.getByTestId("insights-settings-open").click();
  await expect(page.getByTestId("insights-settings")).toBeVisible();
  await expect(page.getByTestId("insights-task")).toHaveCount(7);
  // the size of one request: the API's and the (smaller) agent's
  await expect(page.getByTestId("insights-agent-max-chars")).toHaveValue("400000");
  await page.getByTestId("insights-agent-max-chars").fill("300000");
  await page.getByTestId("insights-agent-max-chars").blur();
  await expect.poll(async () => (await (await page.request.get("/api/v1/insights/settings")).json()).agent_max_chars).toBe(300000);
  // the agent for two tasks, one right after the other: both stay chosen (on the page and on the server)
  const task = (t: string) => page.locator(`[data-testid="insights-task"][data-task="${t}"]`);
  await task("report").getByTestId("insights-task-mode").selectOption("agent");
  await task("daily").getByTestId("insights-task-mode").selectOption("agent");
  await expect(task("report").getByTestId("insights-task-mode")).toHaveValue("agent");
  await expect(task("report").getByTestId("agent-picker")).toBeVisible();
  await expect.poll(async () => { const x = (await (await page.request.get("/api/v1/insights/settings")).json()).llm; return `${x.report.mode} ${x.daily.mode}`; }).toBe("agent agent");
  await task("report").getByTestId("agent-picker-button").click();
  await task("report").getByTestId("agent-picker-edit-provider").selectOption("codex");
  await expect.poll(async () => (await (await page.request.get("/api/v1/insights/settings")).json()).llm.report.provider).toBe("codex");
  // an explicit clear is kept as one (not "as the preferences say"): one agent, not the preferences' agent system
  await task("report").getByTestId("agent-picker-edit-system_id").selectOption("");
  await expect.poll(async () => (await (await page.request.get("/api/v1/insights/settings")).json()).llm.report.system_id).toBe("");
  await page.keyboard.press("Escape");
  await page.reload();
  await page.getByTestId("insights-settings-open").click();
  await task("report").getByTestId("agent-picker-button").click();
  await expect(task("report").getByTestId("agent-picker-edit-system_id")).toHaveValue("");
  await expect(task("report").getByTestId("agent-picker-edit-provider")).toHaveValue("codex");
  await page.keyboard.press("Escape");
  for (const t of ["report", "daily"]) await task(t).getByTestId("insights-task-mode").selectOption("api");
  await expect.poll(async () => { const x = (await (await page.request.get("/api/v1/insights/settings")).json()).llm; return `${x.report.mode} ${x.daily.mode}`; }).toBe("api api");
  const vllm = page.locator('[data-testid="insights-repo-cfg"][data-repo="vllm-project/vllm"]');
  // ticking "every day at" saves by itself and stays checked after a reload (no need to scroll to Save repositories)
  await vllm.getByTestId("insights-schedule").check();
  await expect.poll(async () => (await (await page.request.get("/api/v1/insights/settings")).json()).repos.find((r: any) => r.repo === "vllm-project/vllm").schedule.enabled).toBe(true);
  await page.reload();
  await page.getByTestId("insights-settings-open").click();
  await expect(vllm.getByTestId("insights-schedule")).toBeChecked();
  await vllm.getByTestId("insights-report-week").check(); // reports made by the scheduler when a period ends
  await vllm.getByTestId("insights-report-month").check();
  await vllm.getByTestId("insights-repo-baseline-mode").selectOption("before"); // what its reports compare new things with
  await vllm.getByTestId("insights-repo-baseline-date").fill("2026-06-01");
  await page.getByTestId("insights-repos-save").click();
  await expect(page.getByTestId("insights-note")).toContainText("Saved");
  const s = await (await page.request.get("/api/v1/insights/settings")).json();
  const saved = s.repos.find((r: any) => r.repo === "vllm-project/vllm");
  expect(saved.schedule.enabled).toBe(true);
  expect(saved.reports).toEqual({ week: true, month: true, quarter: false, year: false });
  expect(saved.new_baseline).toEqual({ mode: "before", date: "2026-06-01" });
  // a bad RFC repository is not sent: the edit stays on screen with the reason, and the saved settings keep the rest
  const rfcRepos = vllm.locator("input.mono");
  await rfcRepos.fill("nope");
  await rfcRepos.blur();
  await page.getByTestId("insights-repos-save").click();
  await expect(page.getByText('RFC repository "nope": use owner/name')).toBeVisible();
  await expect(rfcRepos).toHaveValue("nope");
  await expect(vllm.getByTestId("insights-report-week")).toBeChecked();
  expect((await (await page.request.get("/api/v1/insights/settings")).json()).repos.find((r: any) => r.repo === "vllm-project/vllm").rfc.repos).toEqual([]);
  await rfcRepos.fill("");
  await rfcRepos.blur();
  // a repository can have its own "who does each task": the agent for its daily summaries, the others as in the settings
  const vllmTasks = vllm.getByTestId("insights-repo-tasks");
  await vllmTasks.locator("summary").click();
  const vllmDaily = vllmTasks.locator('[data-testid="insights-repo-task"][data-task="daily"]');
  await expect(vllmDaily.getByTestId("insights-repo-task-mode")).toHaveValue("default");
  await expect(vllmDaily.getByTestId("insights-repo-task-mode").locator("option").first()).toContainText("as in the settings: model endpoint");
  await vllmDaily.getByTestId("insights-repo-task-mode").selectOption("agent");
  const ownOf = async () => (await (await page.request.get("/api/v1/insights/settings")).json()).repos.find((r: any) => r.repo === "vllm-project/vllm").llm;
  await expect.poll(async () => (await ownOf()).daily?.mode).toBe("agent");
  await vllmDaily.getByTestId("agent-picker-button").click();
  await vllmDaily.getByTestId("agent-picker-edit-provider").selectOption("codex");
  await page.keyboard.press("Escape");
  await expect.poll(async () => (await ownOf()).daily?.provider).toBe("codex");
  expect(Object.keys(await ownOf())).toEqual(["daily"]);
  // other repositories keep the settings' choice
  expect((await (await page.request.get("/api/v1/insights/settings")).json()).repos.filter((r: any) => r.repo !== "vllm-project/vllm").every((r: any) => Object.keys(r.llm).length === 0)).toBe(true);
  await expect(vllmTasks.locator("summary")).toContainText("1 of its own");
  await vllmDaily.getByTestId("insights-repo-task-mode").selectOption("default");
  await expect.poll(async () => Object.keys(await ownOf())).toEqual([]);
  await vllm.getByTestId("insights-repo-baseline-mode").selectOption("previous");
  await vllm.getByTestId("insights-report-week").uncheck();
  await vllm.getByTestId("insights-report-month").uncheck();
  await vllm.getByTestId("insights-schedule").uncheck();
  await page.getByTestId("insights-repos-save").click();
  await page.getByTestId("activity-files").click();
});

// e2e shard split: the tests from here on pass without the ones above (scripts/test.sh --e2e may run them on a server of their own)
test("Agents: find sessions in folders, add one by id, alarms, a session on stage, continue it", async ({ page }) => {
  await login(page);
  await openGuide(page);
  await selectText(page, "forms a graph");
  await page.getByTestId("ask-current-selection").click();
  await page.getByTestId("selection-question").fill("monitor question");
  await page.getByTestId("selection-send").click();
  await expect(page.locator('[data-testid="message-agent"][data-status="completed"]').last()).toContainText("monitor question", { timeout: 20000 });
  await expect(async () => { // a second session (starred below); the page settles after the answer first
    await selectText(page, "forms a graph");
    await page.getByTestId("ask-current-selection").click({ timeout: 3000 });
    await expect(page.getByTestId("selection-session")).toBeVisible({ timeout: 3000 });
  }).toPass({ timeout: 30000 });
  await page.getByTestId("selection-session").selectOption("new");
  await page.getByTestId("selection-question").fill("starred question");
  const starredMade = page.waitForResponse((r) => r.request().method() === "POST" && /\/api\/v1\/documents\/[^/]+\/threads$/.test(r.url()));
  await page.getByTestId("selection-send").click();
  const starredSession = ((await (await starredMade).json()) as { session_id: string }).session_id; // this test's own (other tests share the server)
  await expect(page.locator('[data-testid="message-agent"][data-status="completed"]').last()).toContainText("starred question", { timeout: 20000 });
  // every question and answer shows its date and time in UTC+8
  const stamp = /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} UTC\+8$/;
  const now8 = new Date(Date.now() + 8 * 3600_000).toISOString().slice(0, 10); // today's date in UTC+8
  for (const who of ["user", "agent"]) {
    const t = page.locator(`[data-testid="message-${who}"]`).last().getByTestId("msg-time");
    await expect(t).toHaveText(stamp);
    expect((await t.textContent())!.startsWith(now8)).toBe(true);
  }
  await page.getByTestId("activity-agents").click();
  await expect(page.getByTestId("agents-panel")).toBeVisible();
  // the agents' status page: the same header with Document / Terminal / Chats / Diff (the document's session does not apply here)
  await expect(page.getByTestId("agent-monitor")).toBeVisible();
  await expect(page.getByTestId("view-document")).toBeVisible();
  await expect(page.getByTestId("view-diff")).toBeVisible();
  await expect(page.getByTestId("view-document")).not.toHaveClass(/active/);
  await expect(page.getByTestId("session-area")).toHaveCount(0);
  await page.reload(); // still the status page after a reload
  await expect(page.getByTestId("agent-monitor")).toBeVisible({ timeout: 15000 });
  await expect(page.getByTestId("view-document")).not.toHaveClass(/active/);
  // the header's Document goes back to the wiki, with the document that was open
  await page.getByTestId("view-document").click();
  await expect(page.getByTestId("view-document")).toHaveClass(/active/);
  await expect(page.getByTestId("activity-files")).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByTestId("markdown-body").locator("h1")).toContainText("Guide");
  await page.getByTestId("activity-agents").click();
  await expect(page.getByTestId("agent-monitor")).toBeVisible();
  // the recent sessions of the checked folders (the wiki folder) are monitored without picking them
  let native = "";
  await expect.poll(async () => {
    const session = await page.request.get(`/api/v1/agent-sessions/${starredSession}`);
    native = (await session.json()).native_id ?? "";
    return native;
  }, { timeout: 15000 }).toBeTruthy();
  const mine = page.locator(`[data-testid="mon-card-wrap"][data-key="opencode:${native}"]`);
  // The folder listing can be cached. Wait for automatic discovery of this test's session.
  await expect(mine).toBeVisible({ timeout: 60000 });
  await expect(mine.getByTestId("mon-card")).toHaveAttribute("data-state", /idle|working|needs_input/);
  // a session given by its id that is not on this machine
  const missing = "00000000-0000-0000-0000-00000000dead";
  await page.getByTestId("mon-manual-provider").selectOption("codex");
  await page.getByTestId("mon-manual-id").fill(missing);
  await page.getByTestId("mon-manual-label").fill("my codex run");
  await page.getByTestId("mon-manual-add").click();
  await expect(page.locator(`[data-testid="mon-card"][data-state="missing"][data-key="codex:${missing}"]`)).toContainText("my codex run", { timeout: 15000 });
  // star the app's session: its own group, first (page and sidebar list); first in the session pickers too
  await expect(page.getByTestId("mon-refresh")).toBeEnabled(); // no check on its way (its answer would predate the star below)
  await expect(page.locator('[data-testid="mon-group"][data-starred="1"]')).toHaveCount(0);
  await mine.hover();
  await mine.getByTestId("mon-star").click();
  const starredGroup = page.locator('[data-testid="mon-group"]').first();
  await expect(starredGroup).toHaveAttribute("data-starred", "1");
  await expect(starredGroup).toContainText("★ Starred");
  await expect(starredGroup.locator(`[data-testid="mon-card"][data-key="opencode:${native}"]`)).toBeVisible();
  await page.getByTestId("mon-list-toggle").click();
  await expect(page.getByTestId("mon-found-starred").locator(`[data-testid="mon-found"][data-key="opencode:${native}"]`)).toBeVisible({ timeout: 15000 });
  await expect(page.getByTestId("mon-found-starred").getByTestId("mon-found-star")).toHaveAttribute("aria-pressed", "true");
  await page.getByTestId("mon-list-toggle").click();
  await page.getByTestId("view-document").click();
  await selectText(page, "forms a graph");
  await page.getByTestId("ask-current-selection").click();
  const starredOpts = page.getByTestId("selection-session").locator('optgroup[label="★ Starred"] option');
  await expect(starredOpts).toHaveCount(1);
  await expect(starredOpts.first()).toHaveAttribute("value", starredSession);
  await expect(page.getByTestId("selection-session").locator('optgroup[label="Other sessions"]')).toHaveCount(1);
  await expect(async () => { // on a busy host the first Escape can come before the sheet listens for it
    await page.keyboard.press("Escape");
    await expect(page.locator(".sheet-backdrop")).toHaveCount(0, { timeout: 2000 });
  }).toPass({ timeout: 15000 });
  await page.getByTestId("activity-agents").click();
  await expect(page.getByTestId("agent-monitor")).toBeVisible();
  await mine.hover();
  await mine.getByTestId("mon-star").click(); // unstarred: back in its folder
  await expect(page.locator('[data-testid="mon-group"][data-starred="1"]')).toHaveCount(0);
  // on stage: the conversation takes most of the page; continue it
  await mine.getByTestId("mon-card").click();
  const stage = page.getByTestId("mon-stage");
  await expect(stage).toBeVisible();
  const sw = (await stage.boundingBox())!.width;
  const mw = (await page.getByTestId("agent-monitor").boundingBox())!.width;
  expect(sw / mw).toBeGreaterThan(0.7);
  await expect(page.getByTestId("mon-msg").first()).toBeVisible({ timeout: 15000 });
  await expect(page.getByTestId("mon-msg").first().getByTestId("msg-time")).toHaveText(/UTC\+8$/); // the monitor too
  await page.getByTestId("mon-input").fill("follow-up from the monitor");
  await page.getByTestId("mon-send").click();
  await expect(page.getByTestId("mon-transcript")).toContainText("echo: follow-up from the monitor", { timeout: 20000 });
  // control commands: "/" lists them; /model opens the model picker, /model <id> and /agent <name> set them for the
  // next messages (not sent to the agent)
  await page.getByTestId("mon-input").fill("/");
  await expect(page.getByTestId("mon-cmd-suggest")).toContainText("/model");
  await page.getByTestId("mon-input").fill("/mo");
  await expect(page.getByTestId("mon-cmd")).toHaveCount(1);
  await page.getByTestId("mon-cmd").click();
  await expect(page.getByTestId("mon-model-picker").getByTestId("model-choice")).toBeVisible();
  await page.getByTestId("mon-picker-done").click();
  await page.getByTestId("mon-input").fill("/model acme/big");
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("mon-ctl-model")).toContainText("acme/big");
  await expect(page.getByTestId("mon-input")).toHaveValue("");
  await page.getByTestId("mon-input").fill("/agent plan");
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("mon-ctl-agent")).toContainText("plan");
  await page.getByTestId("mon-input").fill("/help");
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("mon-note")).toContainText("/effort");
  const agentState = path.join(path.dirname(workspaceDir()), "fake-agent-state");
  fs.rmSync(path.join(agentState, "opencode_last_agent"), { force: true });
  await page.getByTestId("mon-input").fill("with the big model");
  await page.getByTestId("mon-send").click();
  await expect(page.getByTestId("mon-transcript")).toContainText("echo: with the big model", { timeout: 20000 });
  expect(fs.readFileSync(path.join(agentState, "opencode_last_model"), "utf-8")).toBe("acme/big");
  expect(fs.readFileSync(path.join(agentState, "opencode_last_agent"), "utf-8")).toBe("plan");
  await expect(page.getByTestId("mon-transcript")).not.toContainText("echo: /model");
  await page.getByTestId("mon-ctl-reset").click();
  await expect(page.getByTestId("mon-controls")).toHaveCount(0);
  // a picture pasted (Ctrl+V) into the box goes with the text
  const pastePng = (name: string) => page.getByTestId("mon-input").evaluate((el, n) => {
    const b64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==";
    const bytes = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
    const dt = new DataTransfer();
    dt.items.add(new File([bytes], n, { type: "image/png" }));
    el.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true, cancelable: true }));
  }, name);
  // (this send's own turn, by its session and unique text; the fake's file log is shared: only read, never reset)
  const picTag = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`;
  const picText = `what is in this picture? ${picTag}`;
  await page.getByTestId("mon-input").fill(picText);
  await pastePng(`one-${picTag}.png`);
  await expect(page.getByTestId("mixed-item")).toHaveCount(1);
  await pastePng(`two-${picTag}.png`);
  await expect(page.getByTestId("mixed-item")).toHaveCount(2);
  await expect(page.getByTestId("mon-input")).toHaveValue(picText);
  await page.getByTestId("mixed-item-remove").last().click();
  await expect(page.getByTestId("mixed-item")).toHaveCount(1);
  await page.getByTestId("mon-send").click();
  await expect(page.getByTestId("mon-transcript")).toContainText(`echo: ${picText}`, { timeout: 20000 });
  await expect(page.getByTestId("mixed-item")).toHaveCount(0);
  const picTurns = fs.readFileSync(path.join(agentState, "opencode_turns.jsonl"), "utf-8").trim().split("\n")
    .map((l) => JSON.parse(l) as { prompt: string; session: string | null })
    .filter((t) => t.session === native && t.prompt.includes(picText));
  expect(picTurns).toHaveLength(1);
  expect(picTurns[0].prompt).not.toContain(`two-${picTag}`);
  const sentFiles = [...picTurns[0].prompt.matchAll(/attached to this message as the file (\S+)\.$/gm)].map((m) => m[1]);
  expect(sentFiles).toHaveLength(1);
  expect(path.basename(sentFiles[0])).toBe(`01-one-${picTag}.png`);
  const attached = fs.readFileSync(path.join(agentState, "opencode_last_files"), "utf-8").split("\n");
  expect(attached.filter((f) => f === sentFiles[0])).toHaveLength(1);
  expect(attached.filter((f) => f.includes(picTag))).toEqual(sentFiles);
  expect(fs.readFileSync(sentFiles[0]).subarray(0, 4).toString("latin1")).toBe("\x89PNG");
  // the session view folded (the list takes the width) stays folded after a reload
  await page.getByTestId("mon-list-splitter").hover();
  await page.getByTestId("mon-list-splitter-fold-other").click();
  await expect(page.getByTestId("mon-stage-unfold")).toBeVisible();
  await expect(stage).toHaveCount(0);
  await page.reload();
  await expect(page.getByTestId("agent-monitor")).toBeVisible({ timeout: 15000 });
  await expect(page.getByTestId("mon-stage-unfold")).toBeVisible({ timeout: 15000 });
  await expect(stage).toHaveCount(0);
  await page.getByTestId("mon-stage-unfold").click();
  await expect(stage).toBeVisible();
  await page.getByTestId("mon-stage-close").click();
  await expect(stage).toHaveCount(0);
  // the list of all sessions is folded; unchecking an automatically monitored one removes it
  await page.getByTestId("mon-list-toggle").click();
  const auto = page.locator('[data-testid="mon-found"][data-auto="1"]').first();
  await expect(auto).toBeChecked({ timeout: 15000 });
  const key = await auto.getAttribute("data-key");
  const autoBox = page.locator(`[data-testid="mon-found"][data-key="${key}"]`);
  await expect(async () => { // a folder listing still on its way can tick it again
    if (await autoBox.isChecked()) await autoBox.uncheck({ timeout: 3000 });
    await expect(autoBox).not.toBeChecked({ timeout: 3000 });
  }).toPass({ timeout: 15000 });
  await page.getByTestId("mon-refresh").click();
  await expect(page.locator(`[data-testid="mon-card"][data-key="${key}"]`)).toHaveCount(0, { timeout: 15000 });
  // a folder can be unchecked (its sessions are no longer monitored) and checked again; the choice is saved
  const folderBox = page.getByTestId("mon-folder").first();
  await expect(folderBox).toBeChecked();
  const saved = () => page.waitForResponse((r) => r.url().includes("/monitor/auto") && r.request().method() === "PUT" && r.ok());
  await Promise.all([saved(), folderBox.uncheck()]);
  await expect(folderBox).not.toBeChecked();
  await page.reload(); // (still on Agents: clicking its icon again would fold the list)
  await expect(page.getByTestId("agents-panel")).toBeVisible({ timeout: 15000 });
  await expect(page.getByTestId("mon-folder").first()).not.toBeChecked({ timeout: 10000 });
  await Promise.all([saved(), page.getByTestId("mon-folder").first().check()]);
  await expect(page.getByTestId("mon-folder").first()).toBeChecked();
  // the list next to the activity bar folds (the current icon again, or « at the bottom); the activity bar stays
  const width = async () => (await page.locator(".sidebar").boundingBox())!.width;
  const open = await width();
  await page.getByTestId("activity-agents").click();
  await expect(page.getByTestId("agents-panel")).toBeHidden();
  await expect(page.getByTestId("activity-files")).toBeVisible();
  expect(await width()).toBeLessThan(80); // the activity bar and a strip naming the folded list
  await expect(page.getByTestId("sidebar-list-unfold")).toContainText("Agents");
  await expect(page.getByTestId("agent-monitor")).toBeVisible(); // the main page stays
  await page.getByTestId("activity-agents").click();
  await expect(page.getByTestId("agents-panel")).toBeVisible();
  expect(Math.abs((await width()) - open)).toBeLessThan(3);
  await page.getByTestId("sidebar-list-fold").click();
  await expect(page.getByTestId("agents-panel")).toBeHidden();
  await page.reload(); // kept
  await expect(page.getByTestId("agent-monitor")).toBeVisible({ timeout: 15000 });
  await expect(page.getByTestId("agents-panel")).toBeHidden();
  await page.getByTestId("activity-files").click(); // another icon: its list opens
  await expect(page.getByTestId("tree-root").first()).toBeVisible();
});

test("layout: panes can be resized by dragging, folded and unfolded, and keep their size", async ({ page }) => {
  await login(page);
  await openE2eDevWorkspace(page);
  await expect(page.getByTestId("webide")).toBeVisible({ timeout: 20000 });
  const drag = async (testId: string, dx: number, dy = 0) => {
    const b = (await page.getByTestId(testId).boundingBox())!;
    await page.mouse.move(b.x + b.width / 2, b.y + b.height / 4);
    await page.mouse.down();
    await page.mouse.move(b.x + b.width / 2 + dx, b.y + b.height / 4 + dy, { steps: 5 });
    await page.mouse.up();
  };
  // the agent panel (right): wider by dragging left; fold and unfold
  const side = page.locator(".dev-side");
  const w0 = (await side.boundingBox())!.width;
  await drag("dev-agent-splitter", -100);
  expect((await side.boundingBox())!.width).toBeGreaterThan(w0 + 80);
  await page.getByTestId("dev-agent-splitter").hover();
  await page.getByTestId("dev-agent-splitter-fold").click();
  await expect(side).toHaveCount(0);
  await page.getByTestId("dev-agent-strip").click();
  await expect(side).toBeVisible();
  // the editor's side bar (left): narrower by dragging left, kept after a reload
  const ex = page.locator(".webide-side");
  const e0 = (await ex.boundingBox())!.width;
  await drag("webide-side-splitter", -60);
  const e1 = (await ex.boundingBox())!.width;
  expect(e1).toBeLessThan(e0 - 40);
  await page.reload();
  await expect(page.getByTestId("webide")).toBeVisible({ timeout: 20000 });
  expect(Math.abs((await page.locator(".webide-side").boundingBox())!.width - e1)).toBeLessThan(3);
  await page.getByTestId("webide-side-splitter").dblclick({ position: { x: 2, y: 10 } }); // default size again
  expect(Math.abs((await page.locator(".webide-side").boundingBox())!.width - 260)).toBeLessThan(3);
  await page.getByTestId("dev-agent-splitter").dblclick({ position: { x: 2, y: 10 } });
  // Build & test: the command list beside the output
  // (the panel is only as wide as the code view: fold the agent panel to give it room)
  await page.getByTestId("dev-agent-splitter-fold").click();
  await page.getByTestId("dev-tab-tasks").click();
  const tl = page.locator(".dev-tasks-side");
  const t0 = (await tl.boundingBox())!.width;
  await drag("dev-tasks-splitter", 80);
  expect((await tl.boundingBox())!.width).toBeGreaterThan(t0 + 60);
  // (away from where the pointer entered the bar: the fold buttons are there now)
  await page.getByTestId("dev-tasks-splitter").dblclick({ position: { x: 2, y: (await page.getByTestId("dev-tasks-splitter").boundingBox())!.height - 6 } });
  // its bar folds the output too: the command list takes the width
  await page.getByTestId("dev-tasks-splitter").hover();
  await page.getByTestId("dev-tasks-splitter-fold-other").click();
  await expect(page.locator(".dev-log")).toBeHidden();
  // folded stays folded after a reload (as every pane)
  await page.reload();
  await expect(page.getByTestId("webide")).toBeVisible({ timeout: 20000 });
  await expect(page.getByTestId("dev-log-unfold")).toBeVisible();
  await expect(page.locator(".dev-log")).toBeHidden();
  await page.getByTestId("dev-log-unfold").click();
  await expect(page.locator(".dev-log")).toBeVisible();
  await page.getByTestId("dev-agent-strip").click();
  await page.getByTestId("activity-files").click();
});

test("Agents: rename a session, select all of a folder, delete selected after confirming", async ({ page }) => {
  await login(page);
  await openGuide(page);
  // two sessions at least, whatever the tests before left: the document's session and a new one to delete
  await selectText(page, "while running Python");
  await page.getByTestId("ask-current-selection").click();
  await page.getByTestId("selection-question").fill("to be kept");
  await page.getByTestId("selection-send").click();
  await expect(page.locator('[data-testid="message-agent"][data-status="completed"]').last()).toContainText("to be kept", { timeout: 20000 });
  await expect(async () => { // the page settles after the answer first
    await selectText(page, "while running Python");
    await page.getByTestId("ask-current-selection").click({ timeout: 3000 });
    await expect(page.getByTestId("selection-session")).toBeVisible({ timeout: 3000 });
  }).toPass({ timeout: 30000 });
  await page.getByTestId("selection-session").selectOption("new");
  await page.getByTestId("selection-question").fill("to be deleted");
  await page.getByTestId("selection-send").click();
  await expect(page.locator('[data-testid="message-agent"][data-status="completed"]').last()).toContainText("to be deleted", { timeout: 20000 });
  await page.getByTestId("activity-agents").click();
  const cards = page.getByTestId("mon-card");
  await expect.poll(() => cards.count(), { timeout: 30000 }).toBeGreaterThanOrEqual(2);
  const n0 = await cards.count();
  // rename
  const wrap = page.locator(".mon-card-wrap").first();
  await wrap.hover();
  page.once("dialog", (d) => void d.accept("Renamed session"));
  await wrap.getByTestId("mon-rename").click();
  await expect(cards.first()).toContainText("Renamed session", { timeout: 15000 });
  // select all of the folder, then cancel the confirmation: nothing is deleted
  await page.getByTestId("mon-select-folder").first().check();
  await expect(page.getByTestId("mon-pick").first()).toBeChecked();
  await page.getByTestId("mon-delete-selected").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("deleted permanently");
  await page.getByTestId("confirm-cancel").click();
  await expect.poll(() => cards.count()).toBeGreaterThanOrEqual(n0);
  // one selected, confirmed: gone
  await page.getByTestId("mon-select-folder").first().uncheck();
  // the session made for it (not the document's, which later tests ask in)
  const victimWrap = page.locator(".mon-card-wrap").filter({ hasText: "to be deleted" }).last();
  const victim = await victimWrap.getByTestId("mon-card").getAttribute("data-key");
  await victimWrap.getByTestId("mon-pick").check();
  await expect(page.locator('[data-testid="mon-pick"]:checked')).toHaveCount(1); // the folder could be deselected
  await page.getByTestId("mon-delete-selected").click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.locator(`[data-testid="mon-card"][data-key="${victim}"]`)).toHaveCount(0, { timeout: 15000 });
  await page.getByTestId("activity-files").click();
});

test("Agents: a folder on a machine — its sessions are read there over SSH, shown with the machine, continued there", async ({ page }) => {
  await login(page);
  await openGuide(page);
  await selectText(page, "forms a graph");
  await page.getByTestId("ask-current-selection").click();
  await page.getByTestId("selection-question").fill("remote monitor question");
  await page.getByTestId("selection-send").click();
  await expect(page.locator('[data-testid="message-agent"][data-status="completed"]').last()).toContainText("remote monitor question", { timeout: 20000 });
  await page.getByTestId("activity-agents").click();
  // the wiki folder, as seen on the machine e2e-remote (the fake ssh runs there = here)
  await page.getByTestId("mon-add-remote").selectOption("e2e-remote");
  const picker = page.getByTestId("folder-picker");
  await expect(picker).toContainText("the file system of e2e-remote");
  await page.getByTestId("folder-picker-path").fill(workspaceDir());
  await page.getByTestId("folder-picker-path").press("Enter");
  await expect(page.getByTestId("folder-picker-selected")).toContainText(workspaceDir().split("/").pop()!);
  await page.getByTestId("folder-picker-choose").click();
  const remoteFolder = page.locator(`[data-testid="mon-folder"][data-path="e2e-remote:${workspaceDir()}"]`);
  await expect(remoteFolder).toBeChecked();
  await expect(page.locator(".agents-check", { has: remoteFolder })).toContainText("@e2e-remote");
  // its recent sessions are monitored, with the machine shown
  const card = page.locator('[data-testid="mon-card"][data-key$="@e2e-remote"]').first();
  await expect(card).toBeVisible({ timeout: 20000 });
  await expect(card.getByTestId("mon-machine")).toHaveText("@e2e-remote");
  // on stage: read and continued on the machine
  await card.click();
  const stage = page.getByTestId("mon-stage");
  await expect(stage).toContainText("on e2e-remote");
  await expect(page.getByTestId("mon-msg").first()).toBeVisible({ timeout: 15000 });
  await page.getByTestId("mon-input").fill("follow-up on the machine");
  await page.getByTestId("mon-send").click();
  await expect(page.getByTestId("mon-transcript")).toContainText("echo: follow-up on the machine", { timeout: 30000 });
  await page.getByTestId("mon-stage-close").click();
  // removing the folder stops monitoring its sessions
  await page.locator(".agents-check", { has: remoteFolder }).getByTitle("Remove this folder from the list").click();
  await expect(remoteFolder).toHaveCount(0);
  await expect(page.locator('[data-testid="mon-card"][data-key$="@e2e-remote"]')).toHaveCount(0, { timeout: 20000 });
});

// e2e shard split: the tests from here on pass without the ones above (scripts/test.sh --e2e may run them on a server of their own)
test("Reviews: select several PRs (a row, a range, a repository) and start the agent review of all of them at once", async ({ page }) => {
  await ensureGithubSignIn(page);
  await page.goto("/");
  await page.getByTestId("login-github").click();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  await page.getByTestId("activity-reviews").click();
  const row = (n: number) => page.locator(`[data-testid="review-pr"][data-number="${n}"]`);
  await expect(row(103)).toBeVisible({ timeout: 15000 });
  await expect(page.getByTestId("reviews-batch-bar")).toHaveCount(0); // nothing selected: no bar
  // a row's checkbox selects it (the row does not open)
  await row(103).hover();
  await row(103).getByTestId("review-select").click();
  await expect(row(103)).toHaveAttribute("data-selected", "1");
  await expect(page.getByTestId("doc-tab").filter({ hasText: "#103" })).toHaveCount(0);
  await expect(page.getByTestId("reviews-selected-count")).toHaveText("1 selected");
  // Shift-click: the rows in between as shown
  const order = await page.getByTestId("review-pr").evaluateAll((els) => els.map((e) => Number(e.getAttribute("data-number"))));
  const a = order.indexOf(103), b = order.indexOf(101);
  await row(101).getByTestId("review-select").click({ modifiers: ["Shift"] });
  const range = order.slice(Math.min(a, b), Math.max(a, b) + 1);
  await expect(page.getByTestId("reviews-selected-count")).toHaveText(`${range.length} selected`);
  for (const n of range) await expect(row(n)).toHaveAttribute("data-selected", "1");
  await page.getByTestId("reviews-select-clear").click();
  await expect(page.locator('[data-testid="review-pr"][data-selected="1"]')).toHaveCount(0);
  // a category's box (inside a repository) selects just that category's PRs there; again: unselects them
  for (const k of ["todo", "news"]) {
    const sec = page.locator(`[data-testid="review-group"][data-repo="pytorch/pytorch"] [data-testid="review-section"][data-category="${k}"]`);
    const box = sec.getByTestId("review-select-category");
    const nums = await sec.getByTestId("review-pr").evaluateAll((els) => els.map((e) => e.getAttribute("data-number")));
    expect(nums.length).toBeGreaterThan(0);
    // like a person: from the category's title, slide the pointer left onto its box (it must stay shown), click there
    await sec.locator(".review-section-title").scrollIntoViewIfNeeded();
    const t = (await sec.locator(".review-section-title").boundingBox())!;
    await page.mouse.move(t.x + 5, t.y + t.height / 2);
    const bb = (await box.boundingBox())!;
    await page.mouse.move(bb.x + bb.width / 2, bb.y + bb.height / 2, { steps: 12 });
    await page.mouse.down();
    await page.mouse.up();
    await expect(box).toHaveAttribute("aria-checked", "true");
    await expect(page.getByTestId("reviews-selected-count")).toHaveText(`${nums.length} selected`);
    for (const n of nums) await expect(sec.locator(`[data-testid="review-pr"][data-number="${n}"]`)).toHaveAttribute("data-selected", "1");
    await expect(page.locator('[data-testid="review-pr"][data-selected="1"]')).toHaveCount(nums.length); // only those
    await expect(sec).toHaveAttribute("data-category", k);
    await expect(sec.getByTestId("review-pr").first()).toBeVisible(); // the section did not fold
    await box.click();
    await expect(page.locator('[data-testid="review-pr"][data-selected="1"]')).toHaveCount(0);
  }
  // a repository's box selects all its PRs shown; intel/torch-xpu-ops has no agent wiki yet: it gets this one
  await row(103).hover(); // (the boxes show on hover, and all of them while something is selected)
  await row(103).getByTestId("review-select").click();
  const intel = page.locator('[data-testid="review-group"][data-repo="intel/torch-xpu-ops"]');
  await intel.getByTestId("review-select-group").click();
  await expect(intel.getByTestId("review-select-group")).toHaveAttribute("aria-checked", "true");
  await expect(page.getByTestId("reviews-selected-count")).toHaveText("2 selected");
  await page.getByTestId("reviews-batch-review").click();
  await expect(page.getByTestId("reviews-batch-note")).toContainText("Agent review started for 2 PR(s)");
  await expect(page.locator('[data-testid="review-pr"][data-selected="1"]')).toHaveCount(0); // cleared once started
  // each one is reviewed like with its tab's Agent review button: its suggestions wait for you
  await expect(row(103).getByTestId("review-agent-waiting")).toBeVisible({ timeout: 30000 });
  await expect(row(201).getByTestId("review-agent-waiting")).toBeVisible({ timeout: 30000 });
  await expect(page.getByTestId("reviews-batch-progress")).toHaveCount(0);
  const wikis = (await (await page.request.get("/api/v1/github/repo-wikis")).json()).repos as { repo: string }[];
  expect(wikis.map((w) => w.repo)).toContain("intel/torch-xpu-ops");
  // opening one shows its suggestions in the diff
  await row(201).click();
  await page.getByTestId("pr-tab-files").click();
  await expect(page.locator('[data-testid="pr-draft"][data-origin="agent"]').first()).toBeVisible({ timeout: 15000 });
  await page.locator('[data-testid="doc-tab"][data-ws="github"]').getByTestId("doc-tab-close").click();
  await signOut(page);
});

test("Machines: add a bastion and a machine behind it, check hop by hop, trust host keys, probe, open a terminal there", async ({ page }) => {
  await login(page);
  await page.getByTestId("activity-machines").click();
  await expect(page.getByTestId("machines-panel")).toBeVisible();
  await expect(page.locator('[data-testid="machines-item"][data-name="local"]')).toBeVisible();
  const add = async (name: string, ssh: string, kind: "machine" | "bastion", via?: string, workDir?: string) => {
    await page.getByTestId("machines-add").click();
    await page.getByTestId("machine-name").fill(name);
    await page.getByTestId("machine-kind").selectOption(kind);
    await page.getByTestId("machine-ssh").fill(ssh);
    if (via) await page.getByTestId("machine-via").selectOption(via);
    if (workDir) await page.getByTestId("machine-workdir").fill(workDir);
    await page.getByTestId("machine-save").click();
    await expect(page.getByTestId("machine-dialog")).toHaveCount(0);
    await expect(page.locator(`[data-testid="machines-item"][data-name="${name}"]`)).toBeVisible();
  };
  const tag = Date.now().toString(36);
  await add(`jump-${tag}`, "jump.example", "bastion");
  await add(`source-${tag}`, "source.example", "machine");
  const workDir = workspaceDir().replace(/\/[^/]+\/?$/, "") + `/box-work-${tag}`;  // (the fake ssh runs here)
  await add(`box-${tag}`, "box.internal", "machine", `jump-${tag}`, workDir);
  // a forbidden ssh option is refused with the reason
  await page.getByTestId("machines-add").click();
  await page.getByTestId("machine-name").fill(`bad-${tag}`);
  await page.getByTestId("machine-ssh").fill("x.example");
  await page.locator('[data-testid="machine-dialog"] textarea').fill("ProxyCommand=nc %h %p");
  await page.getByTestId("machine-save").click();
  await expect(page.getByTestId("machine-dialog-error")).toContainText("not allowed");
  await page.getByRole("button", { name: "Cancel" }).click();

  await page.locator(`[data-testid="machines-item"][data-name="box-${tag}"]`).click();
  await expect(page.getByTestId("machine-view")).toContainText(`box-${tag}`);
  await page.getByTestId("machine-check").click();
  await expect(page.getByTestId("machine-hop")).toHaveCount(2);
  await expect(page.getByTestId("machine-status")).toHaveText("online");
  // host keys: the machine behind the bastion is scanned from there
  await page.getByTestId("machine-hostkeys-btn").click();
  await expect(page.getByTestId("machine-hostkeys")).toContainText(`from bastion jump-${tag}`);
  await page.getByTestId("hostkey-trust").first().click();
  await expect(page.getByTestId("hostkey-trust")).toHaveCount(1);
  // probe
  await page.getByTestId("machine-probe").click();
  await expect(page.getByTestId("machine-tools")).toContainText("git");
  await expect(page.getByTestId("machine-caps")).toContainText("CPU");
  // environment: nothing by default; forward the proxy and one variable
  await expect(page.getByTestId("machine-env-summary")).toContainText("Nothing");
  await page.getByText("Copy agent environment", { exact: true }).click();
  const env = page.getByTestId("machine-env");
  const agent = env.getByRole("combobox", { name: "Agent", exact: true });
  await agent.selectOption("opencode");
  await expect(env).toContainText("sanitized OpenCode defaults");
  // A successful create consumes just that choice. Even a failed later preview keeps the result.
  const copyUrl = `**/machines/box-${tag}/agent-copy`;
  const preview = env.getByRole("button", { name: "Preview changes" });
  const source = env.getByRole("combobox", { name: `Copy to box-${tag} from` });
  await source.selectOption(`source-${tag}`);
  let releasePreview!: () => void;
  const heldPreview = new Promise<void>(resolve => { releasePreview = resolve; });
  let count = 0;
  await page.route(copyUrl, async route => {
    if (++count === 2) await heldPreview;
    return route.fulfill({ json: { choices: { names: "Old source names" }, notes: [], revision: "old" } });
  });
  await preview.click();
  await expect(env).toContainText("Old source names");
  const pending = page.waitForRequest(copyUrl);
  await preview.click();
  await pending;
  // A deletion in another tab invalidates both the visible result and the response still in flight.
  try {
    expect(await page.evaluate(async name => {
      const csrf = (await (await fetch("/api/v1/bootstrap")).json()).csrf_token;
      return (await fetch(`/api/v1/machines/${name}`, { method: "DELETE", headers: { "X-CSRF-Token": csrf } })).ok;
    }, `source-${tag}`)).toBe(true);
    await expect(source.locator(`option[value="source-${tag}"]`)).toHaveCount(0);
    await expect(source).toHaveValue("local");
    await expect(env).not.toContainText("Old source names");
  } finally { releasePreview(); }
  await expect(preview).toBeEnabled();
  await expect(env).not.toContainText("Old source names");
  await page.unroute(copyUrl);
  let previews = 0;
  await page.route(copyUrl, async route => {
    if (route.request().postDataJSON().action === "config") return route.fulfill({ json: { applied: "config" } });
    if (++previews === 2) return route.fulfill({ status: 503, json: { error: { code: "OFFLINE", message: "Preview unavailable" } } });
    return route.fulfill({ json: { choices: { config: "Create opencode.json", proxy: "Enable proxy" }, notes: [], revision: "test" } });
  });
  const copyConfig = env.getByRole("button", { name: "Copy config…" });
  const nextPreview = page.waitForRequest(copyUrl);
  await preview.click();
  expect((await nextPreview).postDataJSON().source).toBe("local");
  await copyConfig.click();
  await page.getByTestId("confirm-ok").click();
  await expect(env).toContainText("Created opencode.json");
  await expect(copyConfig).toHaveCount(0);
  await expect(env.getByRole("button", { name: "Copy proxy…" })).toBeEnabled();
  await preview.click();
  await expect(env).toContainText("Preview unavailable");
  await expect(env).toContainText("Created opencode.json");
  await expect(env.getByRole("button", { name: "Copy proxy…" })).toBeEnabled();
  await preview.click();
  await expect(env.getByRole("button", { name: "Copy proxy…" })).toBeEnabled();
  await expect(copyConfig).toHaveCount(0);
  await env.getByRole("button", { name: "Copy proxy…" }).click();
  await page.getByTestId("confirm-ok").click();
  await expect(env).toContainText(`Applied to box-${tag}: Enable proxy`);
  await expect(preview).toBeEnabled();
  await page.unroute(copyUrl);
  for (const provider of ["codex", "antigravity"]) {
    await agent.selectOption(provider);
    await expect(env.getByRole("button", { name: "Copy proxy…" })).toHaveCount(0);
    await env.getByRole("button", { name: "Preview changes" }).click();
    await expect(env).toContainText(`${provider}: forwarding only`);
    await expect(env).not.toContainText("OpenCode defaults");
  }
  await page.getByRole("button", { name: "Copy proxy…" }).click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("antigravity");
  const listUrl = "**/api/v1/machines";
  let releaseList!: () => void;
  const heldList = new Promise<void>(resolve => { releaseList = resolve; });
  await page.route(listUrl, async route => {
    await heldList;
    await route.fulfill({ status: 503, json: { error: { code: "OFFLINE", message: "List unavailable" } } });
  });
  const revisitTarget = async () => {
    await page.locator('[data-testid="machines-item"][data-name="local"]').click();
    await expect(env).toHaveCount(0);
    await page.locator(`[data-testid="machines-item"][data-name="box-${tag}"]`).click();
    await expect(page.getByTestId("machine-env-edit")).toBeDisabled();
  };
  // The server saves the change, but the browser loses the acknowledgement.
  await page.route(copyUrl, async route => {
    const response = await route.fetch();
    expect(response.ok()).toBeTruthy();
    await route.abort("connectionreset");
  });
  const lostReply = page.waitForEvent("requestfailed", r => r.url().endsWith("/agent-copy"));
  try {
    await page.getByRole("button", { name: `Apply to box-${tag}` }).click();
    await lostReply;
    await expect(page.getByTestId("machine-env-edit")).toBeDisabled();
    await expect(env).not.toContainText(`Applied to box-${tag}`);
    await revisitTarget();
  } finally { releaseList(); }
  await expect(env).toContainText("Refresh failed");
  await revisitTarget();
  await page.unroute(listUrl);
  await env.getByRole("button", { name: "Refresh machines" }).click();
  await expect(env).toContainText("this server's proxy");
  await expect(page.getByTestId("machine-env-edit")).toBeEnabled();
  await page.getByTestId("machine-env-edit").click();
  await expect(page.getByTestId("machine-env-proxy")).toBeChecked();
  await page.getByTestId("machine-env-vars").fill("AWS_BEARER_TOKEN_BEDROCK");
  await page.getByTestId("machine-env-save").click();
  await expect(page.getByTestId("machine-env-summary")).toContainText("this server's proxy");
  await expect(page.getByTestId("machine-env-summary")).toContainText("AWS_BEARER_TOKEN_BEDROCK");
  // set up: the plan from the probe, one row per tool
  await page.getByTestId("machine-setup-btn").click();
  await expect(page.getByTestId("setup-tool")).toHaveCount(4);
  await expect(page.getByTestId("setup-tool-codex")).not.toBeChecked();
  await expect(page.getByTestId("setup-start")).toBeEnabled();
  // a recipe: written in the library, assigned to the machine, run alone; what its snippet sets is reported
  await page.getByTestId("recipes-library-btn").click();
  await page.getByTestId("recipe-new").click();
  await page.getByTestId("recipe-name").fill(`hello-${tag}`);
  await page.getByTestId("recipe-run").fill("echo hello-from-recipe");
  await page.getByTestId("recipe-env_out").fill("export E2E_RECIPE=yes");
  await page.getByTestId("recipe-save").click();
  await expect(page.getByTestId("recipe-note")).toHaveText("Saved.");
  await expect(page.locator(`[data-testid="recipe-item"][data-name="hello-${tag}"]`)).toBeVisible();
  await page.getByTestId("recipe-library").getByRole("button", { name: "Close" }).click();
  await page.getByTestId("machine-recipe-add-select").selectOption({ label: `hello-${tag}` });
  await page.getByTestId("machine-recipe-add").click();
  const rec = page.locator(`[data-testid="machine-recipe"][data-name="hello-${tag}"]`);
  await expect(rec.getByTestId("machine-recipe-status")).toHaveText("not run");
  await rec.getByTestId("machine-recipe-run").click();
  await expect(page.getByTestId("setup-log")).toContainText("hello-from-recipe", { timeout: 20000 });
  await expect(rec.getByTestId("machine-recipe-status")).toHaveText("ok", { timeout: 20000 });
  await expect(rec).toContainText("sets E2E_RECIPE");
  // a terminal there
  await page.getByTestId("machine-terminal").click();
  await expect(page.getByTestId("terminals-panel")).toBeVisible();
  await expect(page.locator('[data-testid="terminals-item"]', { hasText: `box-${tag}` })).toBeVisible();
  // straight from the list, on hover: rename (the real name stays), the agent chat, a terminal; a bastion only renames
  await page.getByTestId("activity-machines").click();
  const box = page.locator(`[data-testid="machines-item"][data-name="box-${tag}"]`);
  await page.locator(`[data-testid="machines-item"][data-name="jump-${tag}"]`).hover();
  await expect(page.locator(`[data-testid="machines-item"][data-name="jump-${tag}"] [data-testid="machines-chat"]`)).toHaveCount(0);
  await box.hover();
  await box.getByTestId("machines-rename").click();
  await box.getByTestId("machines-rename-input").fill(`GPU box ${tag}`);
  await box.getByTestId("machines-rename-input").press("Enter");
  await expect(box.locator(".terminals-label")).toHaveText(`GPU box ${tag} · box-${tag}`);
  await expect(page.getByTestId("machine-view").locator("h2")).toHaveText(`GPU box ${tag}`);
  await page.locator(`[data-testid="machines-item"][data-name="local"]`).click();
  await box.hover();
  await box.getByTestId("machines-chat").click();
  await expect(page.getByTestId("machine-view").locator("h2")).toHaveText(`GPU box ${tag}`);
  await expect(page.locator(".machine-chat-pane")).toBeVisible();
  await box.hover();
  await box.getByTestId("machines-terminal").click();
  await expect(page.getByTestId("terminals-panel")).toBeVisible();
  await expect(page.locator('[data-testid="terminals-item"]', { hasText: `box-${tag}` })).toHaveCount(2);
  await page.getByTestId("activity-files").click();
});

test("Machines: the agent drives a machine — from this server through the app's ssh, or on the machine (mode remembered)", async ({ page }) => {
  await login(page);
  const dir = path.join(path.dirname(workspaceDir()), `machine-chat-${Date.now().toString(36)}`);
  fs.mkdirSync(dir, { recursive: true });
  await page.getByTestId("activity-machines").click();
  await page.locator('[data-testid="machines-item"][data-name="e2e-remote"]').click();
  const chat = page.getByTestId("machine-chat");
  await expect(chat).toBeVisible();
  await expect(chat).toHaveAttribute("data-path", "e2e-remote");
  await expect(chat.getByTestId("machine-chat-mode")).toHaveValue("server");
  await expect(chat.getByTestId("local-chat-new")).toContainText("through the app's ssh connection");
  // server mode: the agent runs here and runs the command there with the helper (the fake ssh runs it here)
  const model = chat.getByTestId("model-choice-model");
  await model.selectOption("fake/beta");
  await chat.getByTestId("model-choice-effort").selectOption("high");
  await chat.getByTestId("local-chat-first").fill(`[[run:on-e2e-remote 'echo driven > ${dir}/made.txt; echo DONE-$((40+2))']]`);
  await chat.getByTestId("local-chat-send").click();
  const done = chat.locator('[data-testid="message-agent"][data-status="completed"]');
  await expect(done).toHaveCount(1, { timeout: 20000 });
  await expect(done.first()).toContainText("DONE-42");
  await expect(done.first().getByTestId("msg-model")).toHaveText("Requested model: fake/beta · Reasoning: high");
  await expect(model).toHaveValue("fake/beta");
  expect(fs.readFileSync(path.join(dir, "made.txt"), "utf-8")).toBe("driven\n");
  await expect(chat.getByTestId("chat-scope-label")).toHaveText("Machine");
  // switched to "on the machine": remembered for the chat after a reload; the next turn runs the machine's CLI there
  await chat.getByTestId("machine-chat-mode").selectOption("machine");
  await expect(chat).toHaveAttribute("data-mode", "machine");
  await page.reload();
  await expect(page.getByTestId("machine-chat")).toHaveAttribute("data-mode", "machine", { timeout: 15000 });
  await expect(page.getByTestId("machine-chat").getByTestId("machine-chat-mode")).toHaveValue("machine");
  await expect(page.getByTestId("machine-chat").getByTestId("chat-view")).toBeVisible();
  await expect(model).toHaveValue("fake/beta");
  const reply = page.waitForRequest((r) => r.method() === "POST" && /\/threads\/[^/]+\/messages$/.test(r.url()));
  await page.getByTestId("machine-chat").locator(".chat-composer textarea").fill("[[run:pwd]]");
  await page.getByTestId("machine-chat").locator(".chat-composer textarea").press("Enter");
  expect((await reply).postDataJSON().model_choice.model).toBe("fake/beta");
  await expect(page.getByTestId("machine-chat").locator('[data-testid="message-agent"][data-status="completed"]')).toHaveCount(2, { timeout: 20000 });
  await expect(model).toHaveValue("fake/beta");
  // links of the answer to the machine's folders and files open there, in Local files (over ssh)
  await page.getByTestId("machine-chat").locator(".chat-composer textarea").fill(`See [the folder](${dir}) and [made.txt](${dir}/made.txt#L1)`);
  await page.getByTestId("machine-chat").locator(".chat-composer textarea").press("Enter");
  const answer = page.getByTestId("machine-chat").locator('[data-testid="message-agent"][data-status="completed"]').nth(2);
  await expect(answer).toBeVisible({ timeout: 20000 });
  await answer.getByRole("link", { name: "made.txt" }).click();
  await expect(page.locator(`[data-testid="local-tab"][data-path="e2e-remote:${dir}/made.txt"]`)).toBeVisible();
  await expect(page.getByTestId("local-monaco")).toContainText("driven");
  await page.getByTestId("activity-machines").click();
  await page.getByTestId("machine-chat").locator('[data-testid="message-agent"][data-status="completed"]').nth(2).getByRole("link", { name: "the folder" }).click();
  const opened = page.locator(`[data-testid="local-root"][data-path="e2e-remote:${dir}"]`);
  await expect(opened).toHaveClass(/selected/);
  await expect(page.locator(`[data-testid="local-item"][data-path="e2e-remote:${dir}/made.txt"]`)).toBeVisible();
  await opened.hover();
  await opened.getByTestId("local-close-root").click();
  await expect(opened).toHaveCount(0);
  await page.getByTestId("activity-machines").click();
  // the chat is loaded again before typing (text typed into it while it loads is lost)
  await expect(page.getByTestId("machine-chat").locator('[data-testid="message-agent"][data-status="completed"]')).toHaveCount(3, { timeout: 15000 });
  // the same from a link in an HTML page of the answer
  await page.getByTestId("machine-chat").locator(".chat-composer textarea").fill(`Page:\n\n\`\`\`waw-html\n<!doctype html><html><head><title>P</title></head><body><a id="f" href="${dir}/made.txt">made</a></body></html>\n\`\`\``);
  await page.getByTestId("machine-chat").locator(".chat-composer textarea").press("Enter");
  const paged = page.getByTestId("machine-chat").locator('[data-testid="message-agent"][data-status="completed"]').nth(3);
  await expect(paged).toBeVisible({ timeout: 20000 });
  await paged.frameLocator('[data-testid="html-answer-frame"]').locator("#f").click();
  await expect(page.locator(`[data-testid="local-tab"][data-path="e2e-remote:${dir}/made.txt"]`)).toBeVisible();
  await page.getByTestId("activity-machines").click();
  // the pane folds and comes back
  await page.getByTestId("machine-chat-splitter-fold").click();
  await expect(page.getByTestId("machine-chat")).toHaveCount(0);
  await page.getByTestId("machine-chat-splitter-fold").click();
  await expect(page.getByTestId("machine-chat")).toBeVisible();
  // the bar folds either side, like the other split pages: the machine page (‹) too — the agent takes the width
  const chatW = (await page.getByTestId("machine-chat").boundingBox())!.width;
  await page.getByTestId("machine-chat-splitter").hover();
  await page.getByTestId("machine-chat-splitter-fold-other").click();
  await expect(page.getByTestId("machine-view")).toHaveCount(0);
  await expect.poll(async () => (await page.getByTestId("machine-chat").boundingBox())!.width).toBeGreaterThan(chatW + 200);
  await page.reload();
  await expect(page.getByTestId("machine-main-unfold")).toBeVisible({ timeout: 15000 }); // remembered
  await page.getByTestId("machine-main-unfold").click();
  await expect(page.getByTestId("machine-view")).toBeVisible();
  await expect(page.getByTestId("machine-chat-splitter")).toBeVisible();
  // this server: no mode switch
  await page.locator('[data-testid="machines-item"][data-name="local"]').click();
  await expect(page.getByTestId("machine-chat")).toHaveAttribute("data-path", "local");
  await expect(page.getByTestId("machine-chat").getByTestId("machine-chat-mode")).toHaveCount(0);
  fs.rmSync(dir, { recursive: true, force: true });
  await page.getByTestId("activity-files").click();
});

test("Machines: the answer form chosen in a machine's chat is kept — replies, a side question about a part of an answer", async ({ page }) => {
  await login(page);
  await page.getByTestId("activity-machines").click();
  await page.locator('[data-testid="machines-item"][data-name="local"]').click();
  const chat = page.getByTestId("machine-chat");
  await expect(chat).toBeVisible();
  if ((await chat.getByTestId("local-chat-first").count()) === 0) await chat.getByTestId("local-chat-pick").selectOption("");
  await chat.getByTestId("answer-format-html").click();
  await chat.getByTestId("local-chat-first").fill("form test: guards and checks");
  await chat.getByTestId("local-chat-send").click();
  const answers = chat.locator('[data-testid="message-agent"][data-status="completed"]');
  await expect(answers).toHaveCount(1, { timeout: 20000 });
  const composerFormat = chat.locator(".chat-composer").getByTestId("answer-format");
  await expect(composerFormat).toHaveAttribute("data-format", "html");
  // a reply keeps it
  await chat.locator(".chat-composer textarea").fill("and more");
  await chat.locator(".chat-composer textarea").press("Enter");
  await expect(answers).toHaveCount(2, { timeout: 20000 });
  await expect(composerFormat).toHaveAttribute("data-format", "html");
  // a side question about a part of an answer starts with the chat's form, and is sent with it
  await answers.first().locator(".msg-body").evaluate((el) => {
    const r = document.createRange();
    r.selectNodeContents(el);
    const s = window.getSelection()!;
    s.removeAllRanges();
    s.addRange(r);
  });
  await answers.first().locator(".msg-body").dispatchEvent("mouseup");
  await page.getByTestId("chat-sel-ask-open").click();
  await expect(page.getByTestId("chat-sel-ask").getByTestId("answer-format")).toHaveAttribute("data-format", "html");
  await page.getByTestId("chat-sel-ask-input").fill("What does this part mean?");
  const sent = page.waitForRequest((r) => r.method() === "POST" && /\/documents\/[^/]+\/threads$/.test(r.url()));
  await page.getByTestId("chat-sel-ask-send").click();
  expect((await sent).postDataJSON().answer_format).toBe("html");
  await page.reload();
  await expect(page.getByTestId("machine-chat").locator(".chat-composer").getByTestId("answer-format")).toHaveAttribute("data-format", "html", { timeout: 15000 });
  await page.getByTestId("activity-files").click();
});

test("Benchmarks: define one, run it twice, compare with the baseline, explain, the machine's history", async ({ page }) => {
  await login(page);
  await openE2eDevWorkspace(page);
  await page.getByTestId("dev-tab-bench").click();
  await expect(page.getByTestId("dev-bench")).toBeVisible({ timeout: 20000 });
  await page.getByTestId("bench-new").click();
  await page.getByTestId("bench-toml").fill('[[bench]]\nname = "e2e-bench"\ncommand = "echo \'{\\"t\\": 3}\'"\nrepeat = 2\n'
    + 'metrics = [{ name = "t", json = "$.t", better = "lower", unit = "ms" }]\n');
  await page.getByTestId("bench-save").click();
  const def = page.locator('[data-testid="bench-def"][data-name="e2e-bench"]');
  await expect(def).toBeVisible();
  await def.getByTestId("bench-run-btn").click();
  await expect(page.getByTestId("bench-run").first()).toHaveAttribute("data-status", "passed", { timeout: 20000 });
  await expect(page.getByTestId("bench-detail")).toContainText("No baseline yet");
  await def.getByTestId("bench-run-btn").click();
  await expect(page.getByTestId("bench-run")).toHaveCount(2);
  await expect(page.getByTestId("bench-run").first()).toHaveAttribute("data-status", "passed", { timeout: 20000 });
  const row = page.locator('[data-testid="bench-compare-row"]').filter({ hasText: "t (ms)" });
  await expect(row).toHaveAttribute("data-verdict", "same", { timeout: 10000 });
  await expect(page.getByTestId("bench-spark").first()).toBeVisible();
  await page.getByTestId("bench-show-log").click();
  await expect(page.getByTestId("bench-log")).toContainText("@@waw-bench end a repeat 1 rc=0");
  await page.getByTestId("bench-explain").click();
  await expect(page.locator(".dev-side")).toBeVisible();
  // the machine page lists the runs made there
  const where = (await page.getByTestId("bench-run").first().locator("td").nth(3).innerText()).trim();
  await page.getByTestId("activity-machines").click();
  await page.locator(`[data-testid="machines-item"][data-name="${where === "this server" ? "local" : where}"]`).click();
  await expect(page.getByTestId("machine-bench").getByTestId("bench-run")).toHaveCount(2, { timeout: 10000 });
});

/** Select the text `needle` inside `el` (an element of the page) and release the mouse there, as a user would. */
async function selectInside(el: import("@playwright/test").Locator, needle: string) {
  await el.evaluate((root, needle) => {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let n = walker.nextNode() as Text | null; n; n = walker.nextNode() as Text | null) {
      const i = n.data.indexOf(needle);
      if (i < 0) continue;
      const r = document.createRange();
      r.setStart(n, i);
      r.setEnd(n, i + needle.length);
      const sel = window.getSelection()!;
      sel.removeAllRanges();
      sel.addRange(r);
      n.parentElement!.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
      return;
    }
    throw new Error("text not found: " + needle);
  }, needle);
}

test("chat: a side question about a selected part of an answer is answered on the side, and goes into the distill", async ({ page }) => {
  const errs: string[] = [];
  page.on("pageerror", (e) => errs.push(String(e)));
  await login(page);
  const out = path.join(workspaceDir(), "side-notes", "guards.md");
  try {
    // the Wiki list: on a busy server the Benchmarks test's layout (Machines) may be saved after this test's reset
    if ((await page.getByTestId("activity-files").getAttribute("aria-pressed")) !== "true") await page.getByTestId("activity-files").click();
    const root = page.getByTestId("tree-root").first();
    await root.locator(".tree-root").hover();
    await page.getByTestId("tree-chats-root").click();
    await page.getByTestId("chat-first").fill("Side chat: what does a guard check?");
    await page.keyboard.press("Enter");
    const chat = page.getByTestId("chat-view");
    const main = chat.locator(".chat-messages");
    await expect(main.locator('[data-testid="message-agent"][data-status="completed"]')).toContainText("what does a guard check?", { timeout: 20000 });
    // select a part of the answer → "Ask in chat": quoted in the chat's own reply box, nothing sent
    await selectInside(main.locator('[data-testid="message-agent"] .msg-body').first(), "a guard check");
    await expect(page.getByTestId("chat-sel-ask-to-reply")).toHaveText("Ask in chat");
    await expect(page.getByTestId("chat-sel-ask-open")).toHaveText("Ask in side chat");
    await page.getByTestId("chat-sel-ask-to-reply").click();
    await expect(page.getByTestId("chat-input")).toHaveValue("> a guard check\n\n");
    await expect(page.getByTestId("chat-input")).toBeFocused();
    await expect(page.getByTestId("chat-sel-ask")).toHaveCount(0);
    await page.getByTestId("chat-input").fill("");
    // → "Ask in side chat": answered in the side panel, the chat itself goes on unchanged
    await selectInside(main.locator('[data-testid="message-agent"] .msg-body').first(), "a guard check");
    await page.getByTestId("chat-sel-ask-open").click();
    await expect(page.getByTestId("chat-sel-ask-quote")).toHaveText("a guard check");
    // the box has the MD | HTML switch: the side question starts with the chat's form, changeable here
    const sideFormat = page.getByTestId("chat-sel-ask").getByTestId("answer-format");
    await expect(sideFormat).toHaveAttribute("data-format", "markdown");
    await sideFormat.getByTestId("answer-format-html").click();
    await sideFormat.getByTestId("answer-format-markdown").click();
    await page.getByTestId("chat-sel-ask-input").fill("Explain guards more");
    const sideSent = page.waitForRequest((r) => r.method() === "POST" && /\/documents\/[^/]+\/threads$/.test(r.url()));
    await page.keyboard.press("Enter");
    expect((await sideSent).postDataJSON().answer_format).toBe("markdown");
    // the side questions panel is the discussion panel: flush with the right edge of the page
    const side = page.getByTestId("chat-side");
    await expect(side.getByTestId("thread-quote")).toHaveText("a guard check");
    await expect(side.locator('[data-testid="message-agent"][data-status="completed"]')).toHaveText(/echo: Explain guards more/, { timeout: 20000 });
    await expect(page.getByTestId("chat-sel-ask")).toHaveCount(0);
    await expect(main.locator('[data-testid="message-agent"]')).toHaveCount(1);
    const vw = page.viewportSize()!.width;
    expect(Math.abs((await side.boundingBox())!.x + (await side.boundingBox())!.width - vw)).toBeLessThan(2);
    await side.getByTestId("reply-input").fill("And when do they fail?");
    await side.getByTestId("reply-input").press("Enter");
    await expect(side.locator('[data-testid="message-agent"][data-status="completed"]')).toHaveCount(2, { timeout: 20000 });
    // selecting a part of a side answer asks more in the same side question
    await selectInside(side.locator('[data-testid="message-agent"] .msg-body').last(), "when do they fail");
    await page.getByTestId("thread-sel-ask-open").click();
    await page.getByTestId("thread-sel-ask-input").fill("Which failures matter?");
    await page.keyboard.press("Enter");
    await expect(side.locator('[data-testid="message-agent"][data-status="completed"]')).toHaveCount(3, { timeout: 20000 });
    await expect(side.locator(".panel-title")).toHaveText("Side question 1/1");
    // flat: every side question of the chat as one stream; individual again
    await side.getByTestId("mode-flat").click();
    await expect(side.getByTestId("flat-group")).toHaveCount(1);
    await expect(side.getByTestId("flat-stream")).toContainText("Which failures matter?");
    await side.getByTestId("mode-individual").click();
    // the panel folds away and back (it survives a reload)
    await side.getByTestId("panel-collapse").click();
    await expect(side).toHaveCount(0);
    await page.getByTestId("chat-side-expand").click();
    await page.reload();
    await expect(page.getByTestId("chat-side").getByTestId("thread-item")).toHaveCount(1, { timeout: 15000 });
    // the distill includes the side questions
    await page.getByTestId("chat-action-distill").check();
    await page.getByTestId("chat-target").fill("side-notes/guards.md");
    await page.getByTestId("chat-action-run").click();
    await expect(main.locator('[data-testid="message-agent"][data-status="completed"]')).toHaveCount(2, { timeout: 20000 });
    const page_ = fs.readFileSync(out, "utf-8");
    expect(page_).toContain("- Side chat: what does a guard check?");
    expect(page_).toContain("- Explain guards more");
    expect(page_).toContain("- And when do they fail?");
    await page.getByTestId("chat-archive").click();
    await page.getByTestId("confirm-ok").click();
    expect(errs).toEqual([]);
  } finally {
    fs.rmSync(path.join(workspaceDir(), "side-notes"), { recursive: true, force: true });
  }
});

test("discussion: a question about a selected part of an answer is added to that discussion, with the part quoted", async ({ page }) => {
  await login(page);
  await openGuide(page);
  await page.getByTestId("mode-individual").click();
  await page.getByTestId("ask-whole-document").click();
  await page.getByTestId("selection-question").fill("Side e2e: how are graphs lowered?");
  await page.getByTestId("selection-send").click();
  const panel = page.getByTestId("discussion-panel");
  await expect(panel.locator('[data-testid="message-agent"][data-status="completed"]')).toContainText("how are graphs lowered?", { timeout: 20000 });
  await selectInside(panel.locator('[data-testid="message-agent"] .msg-body').last(), "graphs lowered");
  await page.getByTestId("thread-sel-ask-open").click();
  await page.getByTestId("thread-sel-ask-input").fill("What does lowered mean here?");
  await page.getByTestId("thread-sel-ask-send").click();
  await expect(panel.locator('[data-testid="message-user"]')).toHaveCount(2);
  const asked = panel.locator('[data-testid="message-user"]').last();
  await expect(asked.getByTestId("msg-quote")).toHaveText("graphs lowered");
  await expect(asked).toContainText("What does lowered mean here?");
  await expect(panel.locator('[data-testid="message-agent"][data-status="completed"]')).toHaveCount(2, { timeout: 20000 });
  await expect(panel.locator('[data-testid="message-agent"]').last()).toContainText("What does lowered mean here?");
});

test("pictures: pasted into a discussion reply or a new chat, they go to the agent and show in the message", async ({ page }) => {
  const errs: string[] = [];
  page.on("pageerror", (e) => errs.push(String(e)));
  const agentState = path.join(path.dirname(workspaceDir()), "fake-agent-state");
  const tag = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`;
  const png = (name: string) => `${name}-${tag}.png`;
  const paste = (testId: string, name: string) => page.getByTestId(testId).first().evaluate((el, n) => {
    const b64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==";
    const bytes = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
    const dt = new DataTransfer();
    dt.items.add(new File([bytes], n, { type: "image/png" }));
    el.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true, cancelable: true }));
  }, name);
  // the PNG files one send gave the agent: its own turn (named by its pictures' unique names, in order) and the files
  // passed for them (the fake's file log is shared with other tests: only read, never reset)
  const sentPngs = (...names: string[]) => {
    const turns = fs.readFileSync(path.join(agentState, "opencode_turns.jsonl"), "utf-8").trim().split("\n")
      .map((l) => (JSON.parse(l) as { prompt: string }).prompt).filter((p) => p.includes(`Input 1: ${names[0]} (`));
    expect(turns).toHaveLength(1);
    const listed = [...turns[0].matchAll(/^Input \d+: (.+) \(image\/png\): the image attached to this turn as the file (\S+)\.$/gm)];
    expect(listed.map((m) => m[1])).toEqual(names);
    const attached = fs.readFileSync(path.join(agentState, "opencode_last_files"), "utf-8").split("\n");
    return listed.flatMap((m) => attached.filter((f) => path.basename(f) === m[2]))
      .filter((f) => fs.readFileSync(f).subarray(0, 4).toString("latin1") === "\x89PNG");
  };
  await login(page);
  // (the sidebar's view and fold are kept by the server: a test running alongside may have left them changed; the
  // wiki's icon opens its list, or unfolds it when it is the current one)
  if ((await page.getByTestId("activity-files").getAttribute("aria-pressed")) !== "true"
    || await page.getByTestId("sidebar-list-unfold").isVisible()) await page.getByTestId("activity-files").click();
  await expect(page.getByTestId("activity-files")).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByTestId("tree-root").first()).toBeVisible();
  await openGuide(page);
  // a discussion of the guide to reply in, whatever the tests before left
  await selectText(page, "forms a graph");
  await page.getByTestId("ask-current-selection").click();
  await page.getByTestId("selection-question").fill(`Pictures e2e: a discussion to reply in ${tag}`);
  await page.getByTestId("selection-send").click();
  await expect(page.locator('[data-testid="message-agent"][data-status="completed"]').last()).toContainText(`a discussion to reply in ${tag}`, { timeout: 20000 });
  await page.getByTestId("mode-individual").click();
  const panel = page.getByTestId("discussion-panel");
  await expect(panel.locator('[data-testid="message-agent"][data-status="completed"]').last()).toContainText(`a discussion to reply in ${tag}`);
  const reply = `Pictures e2e: what is shown here? ${tag}`;
  await panel.getByTestId("reply-input").fill(reply);
  await paste("reply-input", png("one"));
  await paste("reply-input", png("two"));
  await expect(panel.getByTestId("mixed-item")).toHaveCount(2);
  await expect(panel.getByTestId("reply-input")).toHaveValue(reply);
  const before = await panel.locator('[data-testid="message-agent"][data-status="completed"]').count();
  await panel.getByTestId("reply-send").click();
  await expect(panel.getByTestId("mixed-item")).toHaveCount(0);
  await expect(panel.locator('[data-testid="message-agent"][data-status="completed"]')).toHaveCount(before + 1, { timeout: 20000 });
  const asked = panel.locator('[data-testid="message-user"]').last();
  await expect(asked).toContainText(reply);
  await expect(asked.getByTestId("msg-image")).toHaveCount(2);
  await expect.poll(() => asked.getByTestId("msg-image").first().evaluate((i: HTMLImageElement) => i.naturalWidth)).toBe(1);
  expect(sentPngs(png("one"), png("two"))).toHaveLength(2);
  // a click shows the picture in a dialog on the page (no new tab); → goes to the next one, Esc closes
  const tabs = page.context().pages().length;
  await asked.getByTestId("msg-image").first().click();
  const viewer = page.getByTestId("picture-viewer");
  await expect(viewer).toContainText("Picture 1 of 2");
  await expect.poll(() => viewer.getByTestId("picture-viewer-image").evaluate((i: HTMLImageElement) => i.naturalWidth)).toBe(1);
  await page.keyboard.press("ArrowRight");
  await expect(viewer).toContainText("Picture 2 of 2");
  await page.keyboard.press("Escape");
  await expect(viewer).toHaveCount(0);
  await asked.getByTestId("msg-image").last().click();
  await viewer.getByTestId("picture-viewer-close").click();
  await expect(viewer).toHaveCount(0);
  expect(page.context().pages()).toHaveLength(tabs);
  // a new chat with only a picture
  const root = page.getByTestId("tree-root").first();
  await root.locator(".tree-root").hover();
  await page.getByTestId("tree-chats-root").click();
  await paste("chat-first", png("only"));
  await expect(page.getByTestId("mixed-item")).toHaveCount(1);
  await page.getByTestId("chat-first").press("Enter");
  const chat = page.getByTestId("chat-view");
  await expect(chat.locator('[data-testid="message-agent"][data-status="completed"]')).toHaveCount(1, { timeout: 20000 });
  // (no made-up text: the message is its picture; the chat is named after it)
  await expect(chat.getByTestId("chat-title")).toHaveText(png("only"));
  await expect(chat.locator('[data-testid="message-user"]').getByTestId("msg-input-name")).toHaveText([png("only")]);
  await expect(chat.locator('[data-testid="message-user"]')).not.toContainText("Please look");
  await expect(chat.locator('[data-testid="message-user"]').getByTestId("msg-image")).toHaveCount(1);
  expect(sentPngs(png("only"))).toHaveLength(1);
  // and in the chat's composer
  await paste("chat-input", png("more"));
  await page.getByTestId("chat-input").fill(`And this one? ${tag}`);
  await page.getByTestId("chat-send").click();
  await expect(chat.locator('[data-testid="message-agent"][data-status="completed"]')).toHaveCount(2, { timeout: 20000 });
  await expect(chat.locator('[data-testid="message-user"]').last().getByTestId("msg-image")).toHaveCount(1);
  expect(sentPngs(png("more"))).toHaveLength(1);
  expect(sentPngs(png("only"))).toHaveLength(1); // (an earlier message's picture is not attached again)
  await page.getByTestId("chat-archive").click();
  await page.getByTestId("confirm-ok").click();
  expect(errs).toEqual([]);
});

// e2e shard split: the tests from here on pass without the ones above (scripts/test.sh --e2e may run them on a server of their own)
test("Agents dashboard: a new turn after leaving a conversation appears in catch-up", async ({ page }) => {
  const sid = "ses_dashboard123456789";
  const file = path.join(path.dirname(workspaceDir()), "fake-agent-state", `opencode_export_${sid}.json`);
  const start = Date.now() - 5000;
  function publish(...texts: string[]) {
    const messages = texts.map((text, i) => {
      const created = start + i * 1000;
      const info = i % 2 ? { role: "assistant", time: { created, completed: created + 1 }, finish: "stop" }
        : { role: "user", time: { created } };
      return { info, parts: [{ type: "text", text }] };
    });
    fs.writeFileSync(file, JSON.stringify({ messages, info: { id: sid, directory: workspaceDir(),
      title: "Dashboard benchmark", time: { updated: Date.now() } } }));
  }
  const firstTurn = ["Investigate slow imports", "Found duplicate reads."];
  publish(...firstTurn);
  await login(page);
  await page.getByTestId("activity-agents").click();
  await page.getByTestId("mon-manual-provider").selectOption("opencode");
  await page.getByTestId("mon-manual-id").fill(sid);
  await page.getByTestId("mon-manual-add").click();
  const card = page.locator(`[data-testid="mon-card-wrap"][data-key="opencode:${sid}"]`);
  await expect(card).toContainText(firstTurn[0], { timeout: 15000 });
  const seen = page.waitForResponse(r => r.url().includes(`/${sid}/dashboard`) && r.request().postDataJSON()?.seen);
  await card.getByTestId("mon-card").click();
  await expect(page.getByTestId("mon-stage")).toContainText(firstTurn[1]);
  expect((await seen).ok()).toBeTruthy();
  await page.getByTestId("mon-stage-close").click();
  publish(...firstTurn, "Check the fix", "Benchmark completed in 14 seconds.");
  await page.getByTestId("mon-refresh").click();
  await expect(card).toContainText("14 seconds", { timeout: 30000 });
  const catchup = card.getByTestId("mon-catchup");
  await expect(catchup).toContainText("14 seconds");
  await expect(catchup).not.toContainText(firstTurn[1]);
  await page.getByTestId("mon-today-toggle").click();
  await expect(page.locator(`[data-testid="mon-today-row"][data-key="opencode:${sid}"]`)).toContainText("14 seconds");

  // A second session owns the prerequisite. Saving metadata must not clear unread activity.
  const dep = "ses_profile123456789";
  await page.getByTestId("mon-manual-id").fill(dep);
  await page.getByTestId("mon-manual-add").click();
  const other = page.locator(`[data-testid="mon-card-wrap"][data-key="opencode:${dep}"]`);
  await expect(other).toBeVisible({ timeout: 15000 });
  await card.getByTestId("mon-edit").click();
  await page.getByTestId("mon-edit-priority-high").click();
  const goal = `Check the import benchmark\n${"Across all profiles. ".repeat(16).trim()}`;
  await page.getByTestId("mon-edit-goal").fill(goal);
  await page.getByTestId("mon-edit-notes").fill("Compare with Tuesday's baseline");
  await page.getByTestId("mon-edit-group").fill("Import performance");
  await page.getByTestId("mon-edit-tags").fill("benchmark, release");
  await page.locator(`[data-testid="mon-edit-dep"][data-key="opencode:${dep}"]`).check();
  // A failed save must leave the draft in place for retry.
  const endpoint = `**/monitor/session/opencode/${sid}/dashboard`;
  await page.route(endpoint, route => route.fulfill({ status: 503, json: { detail: "Try again" } }), { times: 1 });
  const failed = page.waitForResponse(endpoint);
  await page.getByTestId("mon-edit-save").click();
  expect((await failed).status()).toBe(503);
  await expect(page.getByTestId("mon-edit-notes")).toHaveValue("Compare with Tuesday's baseline");
  const saved = page.waitForResponse(r => r.url().includes(`/${sid}/dashboard`) && r.request().postDataJSON()?.notes);
  await page.getByTestId("mon-edit-save").click();
  expect((await saved).ok()).toBeTruthy();
  await page.reload();
  await expect(card).toHaveAttribute("data-priority", "high", { timeout: 15000 });
  await expect(card.getByTestId("mon-notes")).toContainText("Tuesday");
  await card.getByTestId("mon-edit").click();
  await expect(page.getByTestId("mon-edit-goal")).toHaveValue(goal);
  await page.getByTestId("mon-edit-cancel").click();
  await expect(card.getByTestId("mon-dep")).toHaveAttribute("data-key", `opencode:${dep}`);
  await expect(other.getByTestId("mon-blocks")).toHaveAttribute("data-key", `opencode:${sid}`);
  await expect(catchup).toContainText("14 seconds");
  await other.getByTestId("mon-edit").click();
  await page.getByTestId("mon-edit-group").fill("Import performance");
  await page.getByTestId("mon-edit-save").click();
  await page.getByTestId("mon-groupby-project").click();
  const group = page.locator('[data-testid="mon-group"][aria-label="Import performance"]');
  await expect(group.getByTestId("mon-card")).toHaveCount(2);
  await page.getByTestId("mon-groupby-status").click();
  await expect(card).toHaveAttribute("data-bucket", "review");
  const marked = page.waitForResponse(endpoint);
  await card.getByTestId("mon-catchup-seen").click();
  expect((await marked).ok()).toBeTruthy();
  await page.getByTestId("mon-refresh").click();
  await expect(page.getByTestId("mon-refresh")).toBeEnabled({ timeout: 15000 });
  await expect(card).toHaveAttribute("data-unseen", "0");
  await expect(card).toHaveAttribute("data-bucket", "idle");
  await card.getByTestId("mon-reply").click();
  await card.getByTestId("mon-reply-input").fill("Can you rerun this?");
  await card.getByTestId("mon-park").click();
  await expect(card).toHaveAttribute("data-bucket", "parked");
  await expect(card.getByTestId("mon-reply-input")).toBeVisible();
  await expect(card.getByTestId("mon-reply-input")).toHaveValue("Can you rerun this?");
  await other.getByTestId("mon-pick").check();
  await expect(page.getByTestId("mon-delete-selected")).toBeVisible();
  await card.locator('[data-testid="mon-tag"][data-tag="release"]').click();
  await expect(other).toHaveCount(0);
  await expect(page.getByTestId("mon-delete-selected")).not.toBeVisible();
  await expect(card).toBeVisible();
  await card.getByTestId("mon-changes").click();
  await card.getByTestId("mon-review-diff").click();
  await expect(page.getByTestId("view-diff")).toHaveClass(/active/);
  await page.getByTestId("nav-back").click();
  await expect(card).toBeVisible();
  await card.getByTestId("mon-card").click();
  await page.getByTestId("mon-input").fill("Keep this draft");
  await page.getByTestId("mon-stage-close").click();
  await card.getByTestId("mon-reply").click();
  await card.getByTestId("mon-reply-input").fill("/model");
  await card.getByTestId("mon-reply-to-conversation").click();
  await page.getByTestId("confirm-cancel").click();
  await expect(card.getByTestId("mon-reply-input")).toHaveValue("/model");
  await card.getByTestId("mon-card").click();
  await expect(page.getByTestId("mon-input")).toHaveValue("Keep this draft");
  await page.getByTestId("mon-stage-close").click();
  await card.getByTestId("mon-reply-to-conversation").click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("mon-input")).toHaveValue("/model");
});

test("Agents: a sound of your choice when a session starts needing you", async ({ page }) => {
  // count the notes played (Web Audio) and the files played (<audio>)
  await page.addInitScript(() => {
    const w = window as unknown as { notes: number; files: string[] };
    w.notes = 0;
    w.files = [];
    const osc = AudioContext.prototype.createOscillator;
    AudioContext.prototype.createOscillator = function () { w.notes++; return osc.call(this); };
    HTMLMediaElement.prototype.play = function () { w.files.push(this.src.slice(0, 20)); return Promise.resolve(); };
  });
  let alarm = false;
  await page.route(/\/api\/v1\/monitor\/status(?:\?refresh=1)?$/, async (route) => {
    let r, body;
    try {
      r = await route.fetch();
      body = await r.json();
    } catch {
      return; // a check the page dropped (it went on before the answer came)
    }
    // only a session of its own (the test does not depend on what earlier ones left), needing you when `alarm`
    body.items = [{
      provider: "codex", id: "sound-e2e", machine: null, label: "sound e2e", title: null, directory: null, folder: null, folder_name: null, model: null,
      found: true, app_job: null, send: null,
      status: { state: alarm ? "needs_input" : "idle", level: alarm ? "alarm" : "ok", reason: alarm ? "asks a question" : "", last_text: "", updated_at: null, messages: 1 },
    }];
    body.alarms = alarm ? 1 : 0;
    await route.fulfill({ response: r, json: body });
  });
  const notes = () => page.evaluate(() => (window as unknown as { notes: number }).notes);
  await login(page);
  await page.getByTestId("activity-agents").click();
  await expect(page.getByTestId("mon-card").first()).toBeVisible({ timeout: 15000 });
  await expect(page.getByTestId("mon-alarms")).toHaveCount(0);
  const sound = page.getByTestId("mon-sound");
  await expect(sound).toHaveValue("off");
  await expect(page.getByTestId("mon-sound-test")).toHaveCount(0);
  await sound.selectOption("bell"); // choosing one plays it
  await expect.poll(notes).toBeGreaterThan(0);
  let n = await notes();
  await page.getByTestId("mon-sound-test").click();
  await expect.poll(notes).toBeGreaterThan(n);
  // a session starts needing you → the sound; still needing you at the next check → no sound again
  n = await notes();
  alarm = true;
  await page.getByTestId("mon-refresh").click();
  await expect(page.getByTestId("mon-alarms")).toBeVisible();
  await expect.poll(notes).toBeGreaterThan(n);
  n = await notes();
  await page.getByTestId("mon-refresh").click();
  await expect(page.getByTestId("mon-refresh")).toBeEnabled();
  await page.waitForTimeout(300);
  expect(await notes()).toBe(n);
  // a file of your own; the choice survives a reload
  alarm = false;
  await page.getByTestId("mon-refresh").click();
  await expect(page.getByTestId("mon-alarms")).toHaveCount(0);
  await page.getByTestId("mon-sound-input").setInputFiles({ name: "ding.wav", mimeType: "audio/wav", buffer: Buffer.from("RIFF0000WAVEfmt ") });
  await expect(sound).toHaveValue("custom");
  await expect(sound.locator("option:checked")).toHaveText("My own: ding.wav");
  await page.reload();
  await expect(page.getByTestId("mon-sound")).toHaveValue("custom", { timeout: 15000 });
  await expect(page.getByTestId("mon-card").first()).toBeVisible({ timeout: 15000 });
  await expect(page.getByTestId("mon-refresh")).toBeEnabled();
  expect(await page.evaluate(() => (window as unknown as { files: string[] }).files)).toEqual([]);
  alarm = true;
  await page.getByTestId("mon-refresh").click();
  await expect(page.getByTestId("mon-alarms")).toBeVisible();
  await expect.poll(() => page.evaluate(() => (window as unknown as { files: string[] }).files)).toContain("data:audio/wav;base6");
  await page.getByTestId("mon-sound").selectOption("off");
});

test("activity bar: drag the icons into the order you like, or move them with the right-click menu; the order stays", async ({ page }) => {
  await login(page);
  const order = () => page.getByTestId("activity-slot").evaluateAll((els) => els.map((e) => e.getAttribute("data-activity")));
  const initial = await order();
  expect(initial.slice(0, 2)).toEqual(["files", "sessions"]);
  expect(initial).not.toContain("agentsys");
  expect(initial.slice(-7)).toEqual(["agents", "terminal", "insights", "radar", "todos", "machines", "agentstudio"]);
  // drag Agents onto the top half of Wiki: it goes first
  const wiki = page.locator('[data-activity="files"]');
  await page.locator('[data-activity="agents"]').dragTo(wiki, { targetPosition: { x: 18, y: 4 } });
  await expect.poll(order).toEqual(["agents", ...initial.filter((x) => x !== "agents")]);
  // drag Wiki below Agent Studio: it goes last
  await wiki.dragTo(page.locator('[data-activity="agentstudio"]'), { targetPosition: { x: 18, y: 32 } });
  const dragged = ["agents", ...initial.filter((x) => x !== "agents" && x !== "files"), "files"];
  await expect.poll(order).toEqual(dragged);
  // the buttons still work where they are now
  await page.getByTestId("activity-agents").click();
  await expect(page.getByTestId("agent-monitor")).toBeVisible();
  await page.reload();
  await expect.poll(order, { timeout: 15000 }).toEqual(dragged);
  // right-click: move up / down; the first cannot go up
  await page.getByTestId("activity-agents").click({ button: "right" });
  await expect(page.getByTestId("activity-move-up")).toBeDisabled();
  await page.getByTestId("activity-move-down").click();
  await expect(page.getByTestId("activity-menu")).toHaveCount(0);
  await expect.poll(order).toEqual([dragged[1], "agents", ...dragged.slice(2)]);
  await page.getByTestId("activity-files").click({ button: "right" });
  await expect(page.getByTestId("activity-move-down")).toBeDisabled();
  await page.getByTestId("activity-move-up").click();
  await expect.poll(async () => (await order()).slice(-2)).toEqual(["files", "agentstudio"]);
  // Escape closes the menu; reset brings back the default order
  await page.getByTestId("activity-terminal").click({ button: "right" });
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("activity-menu")).toHaveCount(0);
  await page.getByTestId("activity-terminal").click({ button: "right" });
  await page.getByTestId("activity-reset-order").click();
  await expect.poll(order).toEqual(initial);
  await page.getByTestId("activity-files").click();
  await expect(page.getByTestId("view-document")).toHaveClass(/active/);
});

test("Office: switching between Layout and Text keeps the place in the document", async ({ page }) => {
  test.skip(!hasSoffice(), "LibreOffice not installed");
  const ws = workspaceDir();
  const file = path.join(ws, "docs", "e2e-sync.docx");
  const cp = require("child_process") as typeof import("child_process");
  cp.execFileSync(path.resolve(__dirname, "../../.venv/bin/python"), ["-c", `
import sys; sys.path.insert(0, ${JSON.stringify(path.resolve(__dirname, "../backend"))})
from pathlib import Path
from test_locks_formats import _minimal_docx
Path(${JSON.stringify(file)}).write_bytes(_minimal_docx(["Sync paragraph number %d of the test." % i for i in range(1, 161)]))
`]);
  try {
    await login(page);
    await page.getByTestId("tree-refresh").click();
    const dir = page.getByTestId("tree-root").first().locator(".tree-row.dir", { hasText: "docs" }).first();
    if ((await page.getByTestId("tree-file-docs/e2e-sync.docx").count()) === 0) await dir.locator(".chev").click();
    await page.getByTestId("tree-file-docs/e2e-sync.docx").locator("button.tree-main").click();
    if ((await page.getByTestId("office-view-text").getAttribute("aria-selected")) !== "true") await page.getByTestId("office-view-text").click();
    const body = page.getByTestId("markdown-body");
    await expect(body).toContainText("Sync paragraph number 120 of the test.");
    // Text → Layout: the page with the paragraph at the top of the text view comes into view
    await body.locator("p", { hasText: /^Sync paragraph number 120 of/ }).evaluate((p) => {
      const sc = p.closest(".reader-body")!;
      sc.scrollTop += p.getBoundingClientRect().top - sc.getBoundingClientRect().top;
    });
    await page.getByTestId("office-view-layout").click();
    await expect(page.getByTestId("office-view")).toHaveAttribute("data-state", "ready", { timeout: 60000 });
    const pages = page.getByTestId("office-pdf").locator(".pdfjs-pages");
    const inView = (needle: string) => pages.evaluate((b, needle) => {
      const sp = Array.from(b.querySelectorAll<HTMLElement>(".textLayer span")).find((s) => (s.textContent ?? "").includes(needle));
      if (!sp) return null;
      return Math.round(sp.getBoundingClientRect().top - b.getBoundingClientRect().top);
    }, needle);
    await expect.poll(() => inView("number 120 of"), { timeout: 30000 }).not.toBeNull();
    const y = (await inView("number 120 of"))!;
    expect(y).toBeGreaterThanOrEqual(0);
    expect(y).toBeLessThan(120);
    // Layout → Text: the paragraph at the top of the layout view is at the top of the text view
    await expect.poll(() => inView("number 132 of"), { timeout: 15000 }).not.toBeNull();
    await pages.evaluate((b) => {
      const sp = Array.from(b.querySelectorAll<HTMLElement>(".textLayer span")).find((s) => (s.textContent ?? "").includes("number 132 of"))!;
      b.scrollTop += sp.getBoundingClientRect().top - b.getBoundingClientRect().top - 2;
    });
    await page.getByTestId("office-view-text").click();
    const top = () => body.locator("p", { hasText: /^Sync paragraph number 132 of/ }).evaluate((p) =>
      Math.round(p.getBoundingClientRect().top - p.closest(".reader-body")!.getBoundingClientRect().top));
    await expect.poll(top, { timeout: 5000 }).toBeGreaterThanOrEqual(-10);
    expect(await top()).toBeLessThan(60);
  } finally {
    fs.rmSync(file, { force: true });
  }
});

test("Reviews → Monitors: per-repository GitHub search rules list PRs and issues, mark what is new, leave the review queue alone", async ({ page }) => {
  await ensureGithubSignIn(page);
  await page.goto("/");
  await page.getByTestId("login-github").click();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  const badge = page.getByTestId("activity-reviews-badge");
  await expect(badge).not.toHaveText("", { timeout: 15000 });
  const badge0 = await badge.innerText();
  await page.getByTestId("activity-reviews").click();
  await page.getByTestId("reviews-tab-monitors").click();
  const mon = page.getByTestId("monitors");
  await expect(mon).toBeVisible();
  await expect(page.getByTestId("reviews-filter")).toBeHidden(); // the queue's controls are not shown here
  // a rule: a GitHub search within one repository (repo: in the query is refused)
  await page.getByTestId("monitor-add").click();
  await page.getByTestId("monitor-repo").fill("pytorch/pytorch");
  await page.getByTestId("monitor-query").fill("is:open repo:a/b");
  await page.getByTestId("monitor-add-save").click();
  await expect(page.getByTestId("monitors-error")).toContainText("its own repository");
  await page.getByTestId("monitor-query").fill('is:open label:"module: xpu"');
  await page.getByTestId("monitor-name").fill("XPU work");
  await page.getByTestId("monitor-add-save").click();
  const rule = mon.getByTestId("monitor-rule").filter({ hasText: "XPU work" });
  await expect(rule).toHaveCount(1);
  await expect(mon.getByTestId("monitor-repo-group").first()).toHaveAttribute("data-repo", "pytorch/pytorch");
  await expect(rule.getByTestId("monitor-count")).toHaveText("2");
  await rule.getByTestId("monitor-rule-head").click();
  await expect(rule.getByTestId("monitor-item")).toHaveCount(2);
  await expect(rule.locator('[data-testid="monitor-item"][data-kind="issue"]')).toHaveAttribute("href", "https://github.com/pytorch/pytorch/issues/555");
  await expect(rule.getByTestId("monitor-mark")).toHaveCount(0); // the first look is the base
  // something new since it was opened is marked
  await rule.getByTestId("monitor-edit").click();
  await page.getByTestId("monitor-edit-query").fill('is:open label:"module: xpu" later');
  await page.getByTestId("monitor-edit-save").click();
  await expect(rule.getByTestId("monitor-item")).toHaveCount(3);
  await expect(rule.locator('[data-testid="monitor-item"][data-number="556"]').getByTestId("monitor-mark")).toHaveText("new");
  await rule.getByTestId("monitor-rule-head").click(); // folded: the count of new ones shows, also on the tab
  await expect(rule.getByTestId("monitor-unseen")).toHaveText("1");
  await page.getByTestId("reviews-tab-queue").click();
  await expect(page.getByTestId("reviews-monitors-badge")).toHaveText("1");
  await expect(badge).toHaveText(badge0); // the review queue's badge is its own
  await page.getByTestId("reviews-tab-monitors").click();
  await rule.getByTestId("monitor-rule-head").click();
  await expect(rule.getByTestId("monitor-mark")).toHaveCount(1); // still marked while open…
  // a PR opens in a tab
  await rule.locator('[data-testid="monitor-item"][data-number="101"]').click();
  await expect(page.getByTestId("pr-view")).toBeVisible({ timeout: 15000 });
  await page.reload(); // …and seen after
  await expect(page.getByTestId("activity-reviews")).toBeVisible({ timeout: 15000 });
  if (!(await page.getByTestId("monitors").isVisible())) await page.getByTestId("activity-reviews").click();
  await expect(page.getByTestId("monitors")).toBeVisible({ timeout: 15000 });
  const rule2 = page.getByTestId("monitor-rule").filter({ hasText: "XPU work" });
  await expect(rule2.getByTestId("monitor-item")).toHaveCount(3, { timeout: 15000 });
  await expect(rule2.getByTestId("monitor-mark")).toHaveCount(0);
  await rule2.getByTestId("monitor-delete").click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("monitor-rule")).toHaveCount(0);
  await page.getByTestId("reviews-tab-queue").click();
});

test("a link to another folder's document: a slow open does not land in the folder you went back to", async ({ page }) => {
  const errs: string[] = [];
  page.on("pageerror", (e) => errs.push(String(e)));
  await login(page);
  const showTree = async () => { // the folder tree (an earlier test may leave another list open, or the list closed)
    if (!(await page.getByTestId("tree-root").first().isVisible())) await page.getByTestId("activity-files").click();
    if (!(await page.getByTestId("tree-root").first().isVisible())) await page.getByTestId("activity-files").click();
    await expect(page.getByTestId("tree-root").first()).toBeVisible();
  };
  await showTree();
  const ws = workspaceDir();
  const second = path.join(path.dirname(ws), "e2e-slow-second");
  const cp = require("child_process") as typeof import("child_process");
  fs.rmSync(second, { recursive: true, force: true });
  fs.mkdirSync(path.join(second, "Xe3p", "EU"), { recursive: true });
  cp.execSync("git init -q", { cwd: second });
  const file = path.join(second, "Xe3p", "EU", "e2e-slow-spec.docx");
  cp.execFileSync(path.resolve(__dirname, "../../.venv/bin/python"), ["-c", `
import sys; sys.path.insert(0, ${JSON.stringify(path.resolve(__dirname, "../backend"))})
from pathlib import Path
from test_locks_formats import _minimal_docx
Path(${JSON.stringify(file)}).write_bytes(_minimal_docx(["Slow spec paragraph %d." % i for i in range(20)]))
`]);
  await page.getByTestId("tree-add-folder").click();
  await page.getByTestId("add-folder-path").fill(second);
  await page.getByTestId("add-folder-path").press("Enter");
  await expect(page.getByTestId("add-folder-selected")).toContainText(second);
  await page.getByTestId("add-folder-name").fill("SlowSecond");
  await page.getByTestId("add-folder-submit").click();
  await expect(page.getByTestId("tree-root")).toHaveCount(2);
  const added = { id: (await page.getByTestId("workspace-switch").locator("option", { hasText: "SlowSecond" }).getAttribute("value"))! };
  try {
    const firstId = await page.getByTestId("workspace-switch").locator("option").filter({ hasNotText: "SlowSecond" }).first().getAttribute("value");
    await page.getByTestId("workspace-switch").selectOption(firstId!);
    await openGuide(page);
    await page.getByTestId("ask-whole-document").click();
    await page.getByTestId("selection-question").fill(`Slow e2e: see [the slow spec](${file})`);
    await page.getByTestId("selection-send").click();
    const answer = page.locator('[data-testid="message-agent"][data-status="completed"]').last();
    await expect(answer).toContainText("the slow spec", { timeout: 20000 });
    // the other folder's document takes a while to open; meanwhile you go back to the guide
    let release: () => void = () => undefined;
    const held = new Promise<void>((r) => { release = r; });
    await page.route(/documents\/open\?path=Xe3p/, async (route) => { await held; await route.continue(); });
    await answer.getByRole("link", { name: "the slow spec" }).click();
    await expect(page.getByTestId("workspace-switch")).toHaveValue(added.id);
    await page.locator(`[data-testid="doc-tab"][data-ws="${firstId}"][data-path="docs/guide.md"]`).click();
    await expect(page.getByTestId("markdown-body").locator("h1")).toContainText("Guide");
    release();
    await page.waitForTimeout(1500);
    // the late answer is dropped: the guide stays, no tab of the spec under this folder, no error
    await expect(page.getByTestId("workspace-switch")).toHaveValue(firstId!);
    await expect(page.getByTestId("markdown-body").locator("h1")).toContainText("Guide");
    await expect(page.locator(`[data-testid="doc-tab"][data-ws="${firstId}"][data-path="Xe3p/EU/e2e-slow-spec.docx"]`)).toHaveCount(0);
    await expect(page.locator(".banner.warn", { hasText: "FILE_NOT_FOUND" })).toHaveCount(0);
    await page.unroute(/documents\/open\?path=Xe3p/);
    // the link again: it opens in its own folder, its tab is that folder's
    await page.locator('[data-testid="message-agent"][data-status="completed"]').last().getByRole("link", { name: "the slow spec" }).click();
    await expect(page.getByTestId("workspace-switch")).toHaveValue(added.id);
    const tab = page.locator(`[data-testid="doc-tab"][data-ws="${added.id}"][data-path="Xe3p/EU/e2e-slow-spec.docx"]`);
    await expect(tab).toHaveCount(1);
    await expect(page.locator(".banner.warn", { hasText: "FILE_NOT_FOUND" })).toHaveCount(0);
    await tab.getByTestId("doc-tab-close").click();
    expect(errs).toEqual([]);
  } finally {
    await showTree();
    await page.getByTestId("tree-root").filter({ has: page.getByTestId("tree-remove-SlowSecond") }).locator(".tree-root button").first().focus(); // its actions show while it has focus
    await page.getByTestId("tree-remove-SlowSecond").click();
    await page.getByTestId("confirm-ok").click();
    await expect(page.getByTestId("tree-root")).toHaveCount(1);
    fs.rmSync(second, { recursive: true, force: true });
  }
});

async function showTree(page: Page) {
  if (!(await page.getByTestId("tree-root").first().isVisible())) await page.getByTestId("activity-files").click();
  await expect(page.getByTestId("search-input")).toBeVisible();
}

/** The text of the find bar's current highlight (CSS Custom Highlight API), and whether it is in view. */
async function currentFind(page: Page): Promise<{ text: string; all: number; inView: boolean } | null> {
  return page.evaluate(() => {
    const reg = (CSS as unknown as { highlights?: Map<string, Set<Range>> }).highlights;
    const cur = reg?.get("waw-find-current");
    if (!cur || !cur.size) return null;
    const r = [...cur][0];
    const rect = r.getBoundingClientRect();
    return { text: r.toString(), all: (reg!.get("waw-find")?.size ?? 0) + 1, inView: rect.top >= 0 && rect.bottom <= window.innerHeight && rect.height > 0 };
  });
}

test("folder search: names find files and folders (a folder narrows it); a folder found is shown in the tree", async ({ page }) => {
  const ws = workspaceDir();
  fs.mkdirSync(path.join(ws, "docs", "e2e-names", "deep"), { recursive: true });
  fs.writeFileSync(path.join(ws, "docs", "e2e-names", "deep", "zebra-notes.md"), "# Zebra notes\n");
  fs.writeFileSync(path.join(ws, "zebra-top.md"), "# Zebra top\n");
  try {
    await login(page);
    await showTree(page);
    await page.getByTestId("search-mode-names").click();
    await page.getByTestId("search-input").fill("zebra");
    await expect(page.getByTestId("search-name-zebra-top.md")).toBeVisible();
    await expect(page.getByTestId("search-name-docs/e2e-names/deep/zebra-notes.md")).toBeVisible();
    await expect(page.getByTestId("tree-root").first()).toBeHidden(); // the results take the tree's place
    await page.getByTestId("search-name-docs/e2e-names/deep/zebra-notes.md").click();
    await expect(page.getByTestId("markdown-body").locator("h1")).toHaveText("Zebra notes");
    // a folder by name: shown in the tree, its parents unfolded
    await page.getByTestId("search-input").fill("e2e-names");
    await page.getByTestId("search-name-docs/e2e-names").click();
    await expect(page.getByTestId("search-input")).toHaveValue("");
    await expect(page.locator('.file-tree .tree-row.dir[data-path="docs/e2e-names"]')).toBeVisible();
    // search in a folder (its hover action)
    await page.locator('.file-tree .tree-row.dir[data-path="docs/e2e-names"]').hover();
    await page.getByTestId("tree-search-docs/e2e-names").click();
    await expect(page.getByTestId("search-scope")).toContainText("e2e-names");
    await page.getByTestId("search-input").fill("zebra");
    await expect(page.getByTestId("search-name-docs/e2e-names/deep/zebra-notes.md")).toBeVisible();
    await expect(page.getByTestId("search-name-zebra-top.md")).toHaveCount(0);
    await page.getByTestId("search-scope-clear").click();
    await expect(page.getByTestId("search-name-zebra-top.md")).toBeVisible();
    await page.getByTestId("search-input").press("Escape");
    await expect(page.getByTestId("tree-root").first()).toBeVisible();
  } finally {
    fs.rmSync(path.join(ws, "docs", "e2e-names"), { recursive: true, force: true });
    fs.rmSync(path.join(ws, "zebra-top.md"), { force: true });
  }
});

test("folder search: contents — a match opens its document with the find bar at that match", async ({ page }) => {
  const ws = workspaceDir();
  const file = path.join(ws, "docs", "e2e-find.md");
  const filler = Array.from({ length: 120 }, (_, i) => `Filler paragraph number ${i}.`).join("\n\n");
  fs.writeFileSync(file, `# Find test\n\nThe quartzite engine starts here.\n\n${filler}\n\nLater the *quartzite engine* stops.\n`);
  try {
    await login(page);
    await showTree(page);
    await page.keyboard.press("Control+Shift+F"); // the search of the texts, focused
    await expect(page.getByTestId("search-input")).toBeFocused();
    await expect(page.getByTestId("search-mode-content")).toHaveAttribute("aria-selected", "true");
    await page.keyboard.type("quartzite engine");
    const f = page.getByTestId("search-file-docs/e2e-find.md");
    await expect(f.getByTestId("search-hit")).toHaveCount(2);
    await expect(f.getByTestId("search-hit").nth(1)).toContainText("Later the *quartzite engine* stops."); // the file's own text
    await expect(f.locator(".search-count")).toHaveText("2");
    await expect(page.getByTestId("search-summary")).toContainText("2 matches in 1 file");
    // the second match: the document opens there, the find bar shows it as the current one
    await f.getByTestId("search-hit").nth(1).click();
    await expect(page.getByTestId("markdown-body").locator("h1")).toHaveText("Find test");
    await expect(page.getByTestId("find-bar")).toBeVisible();
    await expect(page.getByTestId("find-input")).toHaveValue("quartzite engine");
    await expect(page.getByTestId("find-count")).toHaveText("2 of 2");
    await expect.poll(() => currentFind(page)).toMatchObject({ text: "quartzite engine", all: 2, inView: true });
    // case / whole words
    await expect(page.getByTestId("search-file-docs/e2e-find.md")).toBeVisible();
    await page.getByTestId("search-input").fill("QUARTZITE");
    await expect(page.getByTestId("search-file-docs/e2e-find.md")).toBeVisible();
    await page.getByTestId("search-case").click();
    await expect(page.getByTestId("search-summary")).toContainText("No matches");
    await page.getByTestId("search-case").click();
    await page.getByTestId("search-input").fill("quartz");
    await expect(page.getByTestId("search-file-docs/e2e-find.md")).toBeVisible();
    await page.getByTestId("search-word").click();
    await expect(page.getByTestId("search-summary")).toContainText("No matches");
  } finally {
    fs.rmSync(file, { force: true });
  }
});

test("find in the document: Ctrl+F opens the find bar; Enter / Shift+Enter step through the matches; Esc closes", async ({ page }) => {
  await login(page);
  await openGuide(page);
  const n = await page.getByTestId("markdown-body").evaluate((el) => (el.textContent ?? "").toLowerCase().split("graph").length - 1);
  expect(n).toBeGreaterThan(1);
  await page.getByTestId("markdown-body").click({ position: { x: 5, y: 5 } });
  await page.keyboard.press("Control+f");
  await expect(page.getByTestId("find-input")).toBeFocused();
  await page.keyboard.type("graph");
  await expect(page.getByTestId("find-count")).toHaveText(`1 of ${n}`);
  await expect.poll(async () => (await currentFind(page))?.text.toLowerCase()).toBe("graph");
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("find-count")).toHaveText(`2 of ${n}`);
  await page.keyboard.press("Shift+Enter");
  await page.keyboard.press("Shift+Enter");
  await expect(page.getByTestId("find-count")).toHaveText(`${n} of ${n}`);
  await page.getByTestId("find-case").click();
  await page.getByTestId("find-input").fill("GRAPH");
  await expect(page.getByTestId("find-count")).toHaveText("No results");
  await page.getByTestId("find-input").press("Escape");
  await expect(page.getByTestId("find-bar")).toHaveCount(0);
  expect(await currentFind(page)).toBeNull();
});

test("find in a PDF: a content match on page 2 opens the PDF with the find bar at it", async ({ page }) => {
  const ws = workspaceDir();
  const cp = require("child_process") as typeof import("child_process");
  const pdf = path.join(ws, "docs", "e2e-find.pdf");
  cp.execFileSync(path.resolve(__dirname, "../../.venv/bin/python"), [path.resolve(__dirname, "../fixtures/make_pdf.py"), pdf, "First page of the lanthanum report", "Second page: lanthanum cache sizes"]);
  try {
    await login(page);
    await showTree(page);
    await page.getByTestId("search-mode-content").click();
    await page.getByTestId("search-input").fill("lanthanum cache");
    const f = page.getByTestId("search-file-docs/e2e-find.pdf");
    await expect(f.getByTestId("search-hit")).toHaveCount(1, { timeout: 20000 }); // the PDF's text is read first
    await expect(f.locator(".search-at")).toHaveText("p2");
    await f.getByTestId("search-hit").click();
    await expect(page.getByTestId("pdfjs-view")).toHaveAttribute("data-pages", "2", { timeout: 20000 });
    await expect(page.getByTestId("find-count")).toHaveText("1 of 1");
    await expect.poll(() => currentFind(page), { timeout: 15000 }).toMatchObject({ text: "lanthanum cache", inView: true });
    const onPage = await page.evaluate(() => {
      const r = [...(CSS as unknown as { highlights: Map<string, Set<Range>> }).highlights.get("waw-find-current")!][0];
      return (r.startContainer.parentElement?.closest("[data-page]") as HTMLElement | null)?.dataset.page;
    });
    expect(onPage).toBe("2");
    // Ctrl+F in the PDF: the other word
    await page.getByTestId("find-input").fill("lanthanum");
    await expect(page.getByTestId("find-count")).toHaveText("1 of 2");
  } finally {
    fs.rmSync(pdf, { force: true });
  }
});

test("find in a Word document's layout view: a content match opens the layout with the find bar at it", async ({ page }) => {
  test.skip(!hasSoffice(), "LibreOffice is not installed");
  const ws = workspaceDir();
  const file = path.join(ws, "docs", "e2e-find.docx");
  const cp = require("child_process") as typeof import("child_process");
  cp.execFileSync(path.resolve(__dirname, "../../.venv/bin/python"), ["-c", `
import sys; sys.path.insert(0, ${JSON.stringify(path.resolve(__dirname, "../backend"))})
from pathlib import Path
from test_locks_formats import _minimal_docx
Path(${JSON.stringify(file)}).write_bytes(_minimal_docx(["Intro of the spec.", "The vanadium unit maps addresses.", "Filler.", "Another vanadium mention."]))
`]);
  try {
    await login(page);
    await showTree(page);
    await page.getByTestId("search-mode-content").click();
    await page.getByTestId("search-input").fill("vanadium");
    const f = page.getByTestId("search-file-docs/e2e-find.docx");
    await expect(f.getByTestId("search-hit")).toHaveCount(2, { timeout: 20000 });
    await f.getByTestId("search-hit").nth(1).click();
    if ((await page.getByTestId("office-view-text").getAttribute("aria-selected")) === "true") await page.getByTestId("office-view-layout").click();
    await expect(page.getByTestId("office-pdf")).toBeVisible({ timeout: 60000 });
    await expect(page.getByTestId("find-count")).toHaveText("2 of 2", { timeout: 20000 });
    await expect.poll(() => currentFind(page), { timeout: 15000 }).toMatchObject({ text: "vanadium" });
    // the Text view: the same text found there
    await page.getByTestId("office-view-text").click();
    await expect(page.getByTestId("find-count")).toHaveText(/of 2$/);
  } finally {
    fs.rmSync(file, { force: true });
  }
});

test("A direct link http://host/<absolute path> opens the file in Local files; an .xlsx shows as tables", async ({ page }) => {
  await login(page);
  const dir = path.join(path.dirname(workspaceDir()), "sheets");
  fs.mkdirSync(dir, { recursive: true });
  const book = path.join(dir, "book.xlsx");
  require("child_process").execFileSync("python3", ["-c",
    "import sys; sys.path.insert(0, sys.argv[1]); from test_localfs import make_xlsx; from pathlib import Path; make_xlsx(Path(sys.argv[2]))",
    path.join(__dirname, "..", "backend"), book]);
  fs.copyFileSync(book, path.join(path.dirname(workspaceDir()), "sheets-keep.xlsx"));
  await page.goto(book);
  await expect(page.getByTestId("sheet-view")).toBeVisible({ timeout: 20000 });
  expect(new URL(page.url()).pathname).toBe("/");
  await expect(page.getByTestId("sheet-tab")).toHaveText(["Hash", "Empty"]);
  const table = page.getByTestId("sheet-table");
  await expect(table.locator("tbody tr").first()).toContainText("Bank");
  await expect(table.locator("tbody tr").nth(2)).toContainText("42");
  await page.getByTestId("sheet-filter").fill("slice");
  await expect(table.locator("tbody tr")).toHaveCount(1);
  await page.getByTestId("sheet-tab").nth(1).click();
  await expect(page.getByTestId("sheet-view")).toContainText("This sheet is empty.");
  fs.rmSync(dir, { recursive: true, force: true });
  // a workbook inside the wiki folder (file tree, links in answers / documents) opens the same table, not a reader error
  const inWiki = path.join(workspaceDir(), "docs", "book.xlsx");
  fs.copyFileSync(path.join(path.dirname(workspaceDir()), "sheets-keep.xlsx"), inWiki);
  await page.getByTestId("activity-files").click();
  if (!(await page.getByTestId("tree-refresh").isVisible())) await page.getByTestId("activity-files").click();
  await page.getByTestId("tree-refresh").click();
  if ((await page.getByTestId("tree-file-docs/guide.md").count()) === 0) await page.locator(".tree-row.dir", { hasText: "docs" }).locator(".chev").click();
  await expect(page.getByTestId("tree-file-docs/book.xlsx")).toBeVisible({ timeout: 20000 });
  await page.getByTestId("tree-file-docs/book.xlsx").click();
  await expect(page.getByTestId("sheet-view")).toBeVisible({ timeout: 20000 });
  await expect(page.getByTestId("sheet-tab")).toHaveText(["Hash", "Empty"]);
  fs.rmSync(inWiki, { force: true });
  fs.rmSync(path.join(path.dirname(workspaceDir()), "sheets-keep.xlsx"), { force: true });
});

test("Account menu: default agent and model for new sessions", async ({ page }) => {
  await login(page);
  await page.getByTestId("account-menu").click();
  await page.getByTestId("agent-defaults").click();
  const dlg = page.getByTestId("agent-defaults-dialog");
  await expect(dlg).toBeVisible();
  await dlg.getByTestId("agent-defaults-provider").selectOption("codex");
  await dlg.getByTestId("agent-defaults-model").fill("gpt-5");
  await dlg.getByTestId("agent-defaults-variant").selectOption("high");
  await dlg.getByTestId("agent-defaults-save").click();
  await expect(dlg).toHaveCount(0);
  const d = await (await page.request.get("/api/v1/agent-defaults")).json();
  expect([d.provider, d.model, d.variant]).toEqual(["codex", "gpt-5", "high"]);
  // reopened, it shows what was saved; back to the configuration's default
  await page.getByTestId("account-menu").click();
  await page.getByTestId("agent-defaults").click();
  await expect(dlg.getByTestId("agent-defaults-provider")).toHaveValue("codex");
  await expect(dlg.getByTestId("agent-defaults-model")).toHaveValue("gpt-5");
  await dlg.getByTestId("agent-defaults-provider").selectOption("");
  await dlg.getByTestId("agent-defaults-save").click();
  await expect(dlg).toHaveCount(0);
  await expect.poll(async () => (await (await page.request.get("/api/v1/agent-defaults")).json()).provider).toBeNull();
});

test("Account menu: API key files — expiry refresh cannot undo a newer toggle", async ({ page }) => {
  const status = (auto_switch: boolean, failed: boolean) => ({
    mode: "files", auto_switch, models: [], candidates: [], retry_minutes: 30,
    keys: [{ index: 1, label: "first.token", active: true, exists: true, private: true,
      status: "failed", failed, retry_in_seconds: failed ? 0 : null }],
  });
  let reads = 0;
  let release!: () => void;
  const delayed = new Promise<void>((resolve) => { release = resolve; });
  await page.route("**/api/v1/agent-keys**", async (route) => {
    if (route.request().method() === "POST") {
      await route.fulfill({ json: status(false, true) });
      return;
    }
    const read = ++reads;
    if (read === 2) await delayed;
    await route.fulfill({ json: status(read <= 2, read === 1) });
  });
  await login(page);
  await page.getByTestId("account-menu").click();
  await page.getByTestId("agent-defaults").click();
  const row = page.getByTestId("agent-key-1");
  const auto = page.getByTestId("agent-key-auto");
  await expect(row).toContainText("eligible in 1 min");
  await expect.poll(() => reads).toBe(2);
  await auto.click();
  await expect(auto).not.toBeChecked();
  release(); // The old GET says auto-switch is still on and there is no countdown left.
  await expect.poll(() => reads).toBe(3);
  await expect(row).toContainText("last attempt failed");
  await expect(auto).not.toBeChecked();
});

test("Account menu: API key files — select a file for the pool, find a working key, remove an added one", async ({ page }) => {
  const key = (index: number, name: string, extra: Record<string, unknown> = {}) => ({
    index, label: `API key ${index} (${name})`, script: `/keys/${name}`, exists: true, active: false, chosen: false, failed: false,
    added: index > 1, private: true, retry_in_seconds: null, error: null, status: "unknown", ...extra,
  });
  const status = (keys: unknown[], active: string, candidates: string[], checked?: unknown) => ({
    mode: "files", active, auto_switch: true, retry_minutes: 30, switch_command: "bedrock-token-refresh", target: "/home/u/.config/bedrock.token",
    models: [], keys, candidates, ...(checked ? { checked } : {}),
  });
  let current = status([key(1, "key1.token", { failed: true, retry_in_seconds: 0, error: "quota" })],
    "the key in bedrock.token (not one of the key files)", ["/keys/key2.token", "/keys/key3.token"]);
  const posted: { path: string; body: unknown }[] = [];
  await page.route("**/api/v1/agent-keys**", async (route) => {
    const req = route.request();
    if (req.method() === "POST") {
      const p = new URL(req.url()).pathname.replace("/api/v1", "");
      posted.push({ path: p, body: req.postDataJSON() });
      if (p === "/agent-keys/auto-switch") {
        current.auto_switch = req.postDataJSON().on;
      } else if (p === "/agent-keys/add") {
        current = status([key(1, "key1.token", { failed: true, retry_in_seconds: 60, error: "quota" }), key(2, "key2.token", { status: "accepted", active: true, chosen: true, private: false })],
          "API key 2 (key2.token)", ["/keys/key3.token"]);
      } else if (p === "/agent-keys/check") {
        current = status([key(1, "key1.token", { active: true }), key(2, "key2.token", { failed: true, retry_in_seconds: 1800, error: "HTTP 403" })],
          "API key 1 (key1.token)", ["/keys/key3.token"], { in_use: "API key 1 (key1.token)", refused: ["API key 2 (key2.token): HTTP 403"] });
      } else if (p === "/agent-keys/remove") {
        current = status([key(1, "key1.token", { active: true })], "API key 1 (key1.token)", ["/keys/key2.token", "/keys/key3.token"]);
      } else if (p === "/agent-keys/pool") {
        current = status([...current.keys, key(2, "key2.token"), key(3, "key3.token")], current.active, []);
      }
    }
    await route.fulfill({ json: current });
  });
  await login(page);
  await page.getByTestId("account-menu").click();
  await page.getByTestId("agent-defaults").click();
  const box = page.getByTestId("agent-defaults-dialog").getByTestId("agent-keys");
  await expect(box.getByTestId("agent-key-external")).toContainText("not one of the key files");
  await expect(box.getByTestId("agent-key-1")).toContainText("failed · eligible in 1 min");
  await expect(box.getByTestId("agent-key-remove-1")).toBeEnabled();
  const auto = box.getByTestId("agent-key-auto");
  await expect(auto).toBeChecked();
  await auto.click();
  await expect(auto).not.toBeChecked();
  await expect(box.getByTestId("agent-key-1")).not.toContainText("eligible");
  await auto.click();
  await expect(auto).toBeChecked();
  await expect(box.getByTestId("agent-key-1")).toContainText("eligible");
  await expect(box.getByTestId("agent-key-add")).toBeDisabled();
  await box.getByTestId("agent-key-file").fill("/keys/key2.token");
  await box.getByTestId("agent-key-add").click();
  await expect(box.getByTestId("agent-key-2")).toContainText("in use (chosen)");
  await expect(box.getByTestId("agent-key-2")).toContainText("switch accepted");
  await expect(box.getByTestId("agent-key-2")).toContainText("added here");
  await expect(box.getByTestId("agent-key-2")).toContainText("readable by others");
  await expect(box.getByTestId("agent-key-file")).toHaveValue("");
  await box.getByTestId("agent-key-check").click();
  await expect(box.getByTestId("agent-key-note")).toContainText("API key 1 (key1.token) works and is in use. Refused: API key 2 (key2.token): HTTP 403");
  await expect(box.getByTestId("agent-key-1")).toContainText("in use");
  await box.getByTestId("agent-key-remove-2").click();
  await expect(box.getByTestId("agent-key-note")).toContainText("Removed from the pool");
  await expect(box.getByTestId("agent-key-2")).toHaveCount(0);
  await box.getByTestId("agent-key-file").fill("/keys/key2.token\n\n /keys/key3.token ");
  await expect(box.getByTestId("agent-key-add")).toBeDisabled();
  await box.getByTestId("agent-key-pool").click();
  await expect(box.getByTestId("agent-key-note")).toContainText("Added 2 files");
  await expect(box.getByTestId("agent-key-1")).toContainText("in use");
  await expect(box.getByTestId("agent-key-3")).toContainText("added here");
  await expect(box.getByTestId("agent-key-3")).toContainText("status unknown");
  expect(posted).toEqual([
    { path: "/agent-keys/auto-switch", body: { on: false } },
    { path: "/agent-keys/auto-switch", body: { on: true } },
    { path: "/agent-keys/add", body: { path: "/keys/key2.token" } },
    { path: "/agent-keys/check", body: {} },
    { path: "/agent-keys/remove", body: { index: 2, path: "/keys/key2.token" } },
    { path: "/agent-keys/pool", body: { paths: ["/keys/key2.token", "/keys/key3.token"] } },
  ]);
});

test("Repo Insights: “(extends …)” opens the daily summary where the thing first appeared, at its line", async ({ page }) => {
  await login(page);
  await page.getByTestId("activity-insights").click();
  await page.locator('[data-testid="insights-repo"][data-repo="pytorch/pytorch"]').click();
  await page.getByTestId("insights-tab-daily").click();
  await page.locator('[data-testid="insights-day"][data-day="2026-11-10"]').getByTestId("insights-day-open").click();
  const ext = page.locator("em.insights-extends", { hasText: "(extends Device mesh)" });
  await expect(ext).toBeVisible();
  await ext.click();
  const bar = page.getByTestId("insights-first-seen");
  await expect(bar).toContainText("First seen on 2026-11-10");
  await expect(bar).toContainText("Device mesh");
  await expect(page.locator(".insights-first-seen-at")).toContainText("Device mesh");
  await expect(page.locator(".insights-first-seen-at")).not.toContainText("Mesh slicing");
  await page.getByTestId("insights-first-seen-back").click();
  await expect(page.getByTestId("insights-first-seen")).toHaveCount(0);
  // Regenerating the open day must not use the date range or change a shared fixture.
  await page.route("**/api/v1/insights/run", (route) => route.fulfill({ status: 202, json: {} }));
  const remake = page.waitForRequest("**/api/v1/insights/run");
  await page.getByTestId("insights-remake-day").click();
  expect((await remake).postDataJSON()).toEqual({ repo: "pytorch/pytorch", kind: "daily", since: "2026-11-10", until: "2026-11-10", force: true });
});

// e2e shard split: the tests from here on pass without the ones above (scripts/test.sh --e2e may run them on a server of their own)
test("AI Radar: fetch & digest of what is new, topics, items (star / not interested / explain), trends, reading list, reports, settings, chat", async ({ page }) => {
  await login(page);
  await page.getByTestId("activity-radar").click();
  await expect(page.getByTestId("radar-panel")).toBeVisible();
  await page.getByTestId("radar-nav-digest").click();
  await expect(page.getByTestId("radar-no-digest")).toContainText("No digest for today yet");
  await page.getByTestId("radar-first-run").click();
  const digest = page.getByTestId("radar-digest");
  await expect(digest).toContainText("Fast decoding", { timeout: 30000 });
  await expect(digest).not.toContainText("```json");
  // its new things: marked read one by one (a NEW badge) or all at once
  await expect(digest.getByTestId("insights-new-unread")).toHaveText("🆕 2 of 2 unread");
  await expect(page.getByTestId("radar-daily-unread")).toHaveText("🆕 2");
  await digest.locator('.waw-new-badge[data-new-name="model x"]').click();
  await expect(digest.getByTestId("insights-new-unread")).toHaveText("🆕 1 of 2 unread");
  await expect(page.getByTestId("radar-daily-unread")).toHaveText("🆕 1");
  await expect(page.getByTestId("radar-topic").first()).toContainText("🆕 Speculative decoding");
  await expect(page.getByTestId("radar-day")).toHaveCount(1);
  await expect(page.getByTestId("radar-day")).toContainText("📰 digest");
  // a topic's items
  await page.getByTestId("radar-topic").first().click();
  await expect(page.getByTestId("radar-view")).toHaveAttribute("data-tab", "items");
  await expect(page.getByTestId("radar-item")).toHaveCount(2); // the arXiv paper and its Daily Papers page
  await page.getByTestId("radar-items").locator("..").getByRole("button", { name: "Every topic" }).click();
  const items = page.getByTestId("radar-item");
  await expect(items).toHaveCount(6); // 2 arXiv, a Daily Paper, a model, a Hacker News story, an OpenAI post
  await page.locator('[data-testid="radar-kind"][data-kind="model"]').click();
  await expect(items).toHaveCount(1);
  await expect(items.first()).toContainText("lab/model-x");
  await page.locator('[data-testid="radar-kind"][data-kind=""]').click();
  // star the OpenAI post; "not interested" in the HN story (hidden)
  const post = items.filter({ hasText: "Introducing Model Y" });
  await post.getByTestId("radar-star").click();
  await expect(post.getByTestId("radar-star")).toHaveAttribute("aria-pressed", "true");
  await items.filter({ hasText: "An open LLM" }).getByTestId("radar-hide").click();
  await expect(items).toHaveCount(5);
  await page.getByTestId("radar-filter-text").fill("tokenizers");
  await expect(items).toHaveCount(1);
  await page.getByTestId("radar-filter-text").fill("");
  // explain an item: a discussion in the panel on the right
  await items.filter({ hasText: "lab/model-x" }).getByTestId("radar-explain").click();
  const disc = page.getByTestId("insights-disc");
  await expect(disc.getByTestId("message-user").first()).toContainText("Explain this model", { timeout: 15000 });
  await expect(disc.locator('[data-testid="message-agent"][data-status="completed"]')).toHaveCount(1, { timeout: 30000 });
  // the items folded (and the list): the discussion takes the width they leave, not its own fixed width
  const discW0 = (await disc.boundingBox())!.width;
  const rowW = () => page.evaluate(() => [...document.querySelector(".insights-disc")!.parentElement!.children]
    .reduce((n, c) => n + (c.classList.contains("insights-disc") ? 0 : c.getBoundingClientRect().width), 0));
  const areaW = () => page.evaluate(() => document.querySelector(".insights-disc")!.parentElement!.getBoundingClientRect().width);
  await page.getByTestId("insights-list-splitter").hover();
  await page.getByTestId("insights-list-splitter-fold").click(); // the list
  await page.locator(".insights-disc .resizer").hover();
  await page.getByTestId("insights-disc-fold-other").click(); // the items
  await expect.poll(async () => (await disc.boundingBox())!.width).toBeGreaterThan(discW0 + 100);
  expect(Math.abs((await disc.boundingBox())!.width - ((await areaW()) - (await rowW())))).toBeLessThan(24); // (gaps, padding)
  expect((await disc.boundingBox())!.width).toBeGreaterThan((await areaW()) * 0.9);
  await page.getByTestId("insights-main-unfold").click();
  await expect.poll(async () => Math.round((await disc.boundingBox())!.width)).toBe(Math.round(discW0));
  await page.getByTestId("insights-list-splitter-fold").click(); // the list back
  // the reading list
  await page.getByTestId("radar-nav-starred").click();
  await expect(page.getByTestId("radar-starred").getByTestId("radar-item")).toHaveCount(1);
  await expect(page.getByTestId("radar-starred")).toContainText("Introducing Model Y");
  // read the post in the app's reader (a read-only copy, as Markdown), and discuss it with the agent there
  await page.getByTestId("radar-starred").getByTestId("radar-open").click();
  await expect(page.getByTestId("markdown-body")).toContainText("Model Y reasons better", { timeout: 15000 });
  await expect(page.getByTestId("markdown-body")).not.toContainText("Menu");
  await expect(page.getByTestId("doc-tab").filter({ hasText: "Introducing Model Y.md" })).toBeVisible();
  await page.getByTestId("ask-whole-document").click();
  await page.getByTestId("selection-question").fill("What is new in it?");
  await page.getByTestId("selection-send").click();
  if ((await page.getByTestId("mode-individual").count()) > 0) await page.getByTestId("mode-individual").click();
  await expect(page.locator('[data-testid="message-agent"][data-status="completed"]').last()).toContainText("What is new in it?", { timeout: 20000 });
  // a paper (from a digest's link): its PDF
  await page.getByTestId("radar-nav-digest").click();
  await page.getByTestId("radar-digest").getByRole("link", { name: "arXiv" }).click();
  await expect(page.getByTestId("pdf-view")).toBeVisible({ timeout: 15000 });
  await expect(page.getByTestId("doc-tab").filter({ hasText: "Fast speculative decoding for everyone.pdf" })).toBeVisible();
  await page.getByTestId("radar-nav-starred").click();
  // trends: the topics of the digests
  await page.getByTestId("radar-nav-trends").click();
  await expect(page.locator('[data-testid="radar-trend"][data-status="new"]')).toHaveCount(2);
  await expect(page.getByTestId("radar-trends")).toContainText("Speculative decoding");
  // the digest, discussed as a whole
  await page.getByTestId("radar-nav-digest").click();
  await page.getByTestId("radar-digest-ask").click();
  await expect(page.getByTestId("insights-disc").getByTestId("message-user").first()).toContainText("Which three things should I look at first", { timeout: 15000 });
  await expect(page.getByTestId("radar-digest-weekly")).toHaveCount(0); // (no weekly digests of before the reports)
  // a report of this week: the trends and ideas, its new things to mark read
  await page.getByTestId("radar-nav-reports").click();
  await expect(page.getByTestId("radar-no-report")).toBeVisible();
  await page.getByTestId("radar-focus").fill("decoding");
  await page.getByTestId("radar-create-report").click();
  const report = page.getByTestId("radar-report");
  await expect(report).toHaveAttribute("data-status", "done", { timeout: 30000 });
  await expect(report).toContainText("Technical trends");
  await expect(report).toContainText("Focus: decoding");
  await expect(report.getByTestId("radar-report-baseline")).toContainText("new vs everything before the period");
  await expect(page.getByTestId("radar-report-item")).toHaveCount(1);
  await expect(page.getByTestId("radar-reports-unread")).toHaveText("🆕 2");
  await report.getByTestId("insights-new-all-read").click();
  await expect(report.getByTestId("insights-new-unread")).toHaveText("🆕 0 of 2 unread");
  await expect(page.getByTestId("radar-reports-unread")).toHaveCount(0);
  await report.getByTestId("radar-report-ask").click();
  await expect(page.getByTestId("insights-disc").getByTestId("message-user").first()).toContainText("Which of its trends and ideas matter most", { timeout: 15000 });
  // settings: the scheduled reports; a source of one's own; a source off
  await page.getByTestId("radar-nav-settings").click();
  await expect(page.getByTestId("radar-schedule-week")).toBeChecked();
  await expect(page.getByTestId("radar-schedule-year")).not.toBeChecked();
  await page.getByTestId("radar-schedule-year").check();
  await expect(page.getByTestId("radar-schedule-year")).toBeChecked();
  expect((await (await page.request.get("/api/v1/radar/settings")).json()).schedule.reports.year).toBe(true);
  await expect(page.getByTestId("radar-source")).not.toHaveCount(0);
  await expect(page.locator('[data-testid="radar-source"][data-id="openai"]')).toContainText("1 new of 1");
  await page.getByTestId("radar-add-name").fill("My Lab");
  await page.getByTestId("radar-add-url").fill("https://mylab.example/feed.xml");
  await page.getByTestId("radar-add-submit").click();
  await expect(page.locator('[data-testid="radar-source"][data-id="my-lab"]')).toBeVisible();
  await page.locator('[data-testid="radar-source"][data-id="hf-spaces"]').getByTestId("radar-source-on").check();
  await expect(page.locator('[data-testid="radar-source"][data-id="hf-spaces"]')).not.toHaveClass(/off/);
  await page.locator('[data-testid="radar-source"][data-id="my-lab"]').getByTestId("radar-source-delete").click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.locator('[data-testid="radar-source"][data-id="my-lab"]')).toHaveCount(0);
  // a radar chat (out of Chats)
  await page.getByTestId("radar-nav-chat").click();
  await expect(page.getByTestId("trend-chat-new-page")).toContainText("Chat about what is new in AI");
  await page.getByTestId("trend-chat-first").fill("What is hot?");
  await page.getByTestId("trend-chat-send").click();
  await expect(page.locator('[data-testid="message-agent"][data-status="completed"]')).toContainText("echo: What is hot?", { timeout: 20000 });
  await expect(page.getByTestId("chat-scope-label")).toHaveText("AI Radar");
  const listed = await (await page.request.get("/api/v1/chats")).json();
  expect(listed.chats.map((c: { title: string }) => c.title)).not.toContain("What is hot?");
  await page.getByTestId("activity-files").click();
});

test("AI Radar · People: the owner follows a person (GitHub activity, a feed) privately; other logins see nothing of it", async ({ page }) => {
  await ensureGithubSignIn(page);
  await page.goto("/");
  await page.getByTestId("login-github").click();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  await page.getByTestId("activity-radar").click();
  await page.getByTestId("radar-nav-people").click();
  await expect(page.getByTestId("radar-view")).toHaveAttribute("data-tab", "people");
  await expect(page.getByTestId("radar-people-private")).toContainText("only you");
  // a person: their GitHub login, and X through a bridge's feed (the suggested RSSHub address, edited)
  await page.getByTestId("radar-person-add").click();
  const ed = page.getByTestId("radar-person-editor");
  await ed.getByTestId("radar-person-name").fill("Ada Lovelace");
  await ed.getByTestId("radar-profile-handle").first().fill("ada");
  await ed.getByTestId("radar-profile-add").click();
  const x = ed.getByTestId("radar-person-profile-edit").nth(1);
  await expect(x.getByTestId("radar-profile-kind")).toHaveValue("x");
  await expect(x).toContainText("RSSHub");
  await x.getByTestId("radar-profile-handle").fill("ada");
  await x.getByTestId("radar-profile-suggest").click();
  await expect(x.getByTestId("radar-profile-feed")).toHaveValue("https://rsshub.app/twitter/user/ada");
  await x.getByTestId("radar-profile-feed").fill("https://rsshub.example/twitter/user/ada");
  await expect(ed.getByTestId("radar-person-digest")).not.toBeChecked(); // not sent to the digest model unless chosen
  await ed.getByTestId("radar-person-save").click();
  const person = page.getByTestId("radar-person").filter({ hasText: "Ada Lovelace" });
  await expect(person).toBeVisible();
  const view = page.getByTestId("radar-person-view");
  await expect(view.getByTestId("radar-person-profile")).toHaveCount(2);
  await view.getByTestId("radar-person-fetch").click();
  const items = view.getByTestId("radar-person-item");
  await expect(items).toHaveCount(3, { timeout: 20000 }); // a new repository, a pull request, a post on X
  await expect(items.filter({ hasText: "Ada on engines" })).toContainText("X / Twitter");
  await expect(items.filter({ hasText: "New repository ada/engine" })).toBeVisible();
  await expect(view.locator('[data-testid="radar-person-profile"][data-kind="github"]')).toContainText("2 new of 2");
  await expect(page.getByTestId("radar-people-unread")).toContainText("3 unread");
  await expect(person.getByTestId("radar-person-unread")).toHaveText("3");
  // star / read; the starred filter
  const post = items.filter({ hasText: "Ada on engines" });
  await post.getByTestId("radar-star").click();
  await post.getByTestId("radar-read").click();
  await expect(page.getByTestId("radar-people-unread")).toContainText("2 unread");
  await view.locator('[data-testid="radar-person-filter"][data-filter="starred"]').click();
  await expect(items).toHaveCount(1);
  await view.locator('[data-testid="radar-person-filter"][data-filter="all"]').click();
  // a private discussion of a post
  await post.getByTestId("radar-person-explain").click();
  const disc = page.getByTestId("insights-disc");
  await expect(disc.getByTestId("message-user").first()).toContainText("Ada Lovelace", { timeout: 15000 });
  await expect(disc.locator('[data-testid="message-agent"][data-status="completed"]')).toHaveCount(1, { timeout: 30000 });
  // nothing of it in the radar's items
  const day = (await (await page.request.get("/api/v1/radar/overview")).json()).today;
  const general = JSON.stringify(await (await page.request.get(`/api/v1/radar/items?day=${day}`)).json());
  expect(general).not.toContain("Ada on engines");
  expect(general).not.toContain("ada/engine");
  // a GitHub user's other profiles, found from what they published; then a summary of their activity by the agent
  await page.getByTestId("radar-person-add").click();
  const ed2 = page.getByTestId("radar-person-editor");
  await ed2.getByTestId("radar-person-start").fill("https://github.com/grace");
  await ed2.getByTestId("radar-person-start-find").click();
  await expect(ed2.getByTestId("radar-person-found")).toContainText("Found 4 more profiles");
  await expect(ed2.getByTestId("radar-person-name")).toHaveValue("Grace Hopper");
  await expect(ed2.getByTestId("radar-person-note")).toHaveValue("Compilers. · Arlington");
  const kinds = await ed2.getByTestId("radar-profile-kind").evaluateAll((els) => els.map((e) => (e as HTMLSelectElement).value));
  expect(kinds).toEqual(["github", "x", "bluesky", "blog", "mastodon"]);
  await expect(ed2.getByTestId("radar-profile-handle").first()).toHaveValue("grace");
  const blog = ed2.getByTestId("radar-person-profile-edit").nth(3);
  await expect(blog.getByTestId("radar-profile-feed")).toHaveValue("https://grace.example/atom.xml");
  await expect(blog.getByTestId("radar-profile-found")).toContainText("GitHub profile (website)");
  await expect(ed2.getByTestId("radar-person-profile-edit").nth(4).getByTestId("radar-profile-found")).toContainText('rel="me" on grace.example');
  await expect(ed2.getByTestId("radar-person-profile-edit").nth(1).getByTestId("radar-profile-found")).toContainText("read from its page: X's public timeline");
  await ed2.getByTestId("radar-person-save").click();
  const view2 = page.locator('[data-testid="radar-person-view"]').filter({ hasText: "Grace Hopper" });
  await expect(view2.getByTestId("radar-person-profile")).toHaveCount(5);
  await view2.getByTestId("radar-person-fetch").click();
  await expect(view2.getByTestId("radar-person-item").filter({ hasText: "Grace on compilers" })).toHaveCount(2, { timeout: 20000 });
  await view2.getByTestId("radar-person-summary-days").selectOption("30");
  await view2.getByTestId("radar-person-summary").click();
  await expect(disc.getByTestId("message-user").first()).toContainText("Summarize what Grace Hopper did and posted in the last 30 days", { timeout: 15000 });
  await expect(disc.locator('[data-testid="message-agent"][data-status="completed"]')).toHaveCount(1, { timeout: 30000 });
  // another login (the token): no People page, and the API refuses
  await page.getByTestId("activity-files").click();
  await signOut(page);
  await login(page);
  await page.getByTestId("activity-radar").click();
  await expect(page.getByTestId("radar-panel")).toBeVisible();
  await expect(page.getByTestId("radar-nav-settings")).toBeVisible();
  await expect(page.getByTestId("radar-nav-people")).toHaveCount(0);
  await expect(page.getByTestId("radar-view")).not.toHaveAttribute("data-tab", "people");
  expect((await page.request.get("/api/v1/radar/people")).status()).toBe(403);
  await page.getByTestId("activity-files").click();
});

test("deleting agent comments: of one PR (undecided or all) and of several selected PRs; the style menu says why a style is off", async ({ page }) => {
  await ensureGithubSignIn(page);
  await page.goto("/");
  await page.getByTestId("login-github").click();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  await page.request.get("/fake-github/evidence-seed?rounds=1");
  await page.evaluate(() => localStorage.setItem("waw.reviews.drafts", "1")); // #102 is a draft
  await page.reload();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  await page.getByTestId("activity-reviews").click();
  await page.locator('[data-testid="review-pr"][data-number="102"] .review-pr-title').click();
  // a draft's merge box, as GitHub's: still a work in progress, Ready for review; the merge button is disabled
  const mergeBox = page.getByTestId("pr-merge-box");
  await expect(mergeBox.getByTestId("pr-merge-state")).toContainText("This pull request is still a work in progress");
  await expect(mergeBox.getByTestId("pr-merge-state")).toContainText("Draft pull requests cannot be merged.");
  await expect(mergeBox.getByTestId("pr-merge-btn")).toBeDisabled();
  await mergeBox.getByTestId("pr-merge-ready").click();
  await expect.poll(async () => (await (await page.request.get("/fake-github/posted")).json()).some((x: any) => x.mutation === "MarkReady" && x.variables.id === "PR_e2e102")).toBe(true);
  await page.getByTestId("pr-tab-files").click();
  const drafts = page.locator('[data-testid="pr-draft"][data-finding]');
  await expect(drafts.first()).toBeVisible({ timeout: 15000 });
  const n = await drafts.count();
  // the comments have the other styles: all can be chosen, and nothing explains otherwise
  await expect(page.getByTestId("pr-comment-style").locator("option:disabled")).toHaveCount(0);
  await expect(page.getByTestId("pr-comment-style-none")).toHaveCount(0);
  // apply one, then delete the undecided ones: the applied one stays; cancelling does nothing
  const kept = page.locator('[data-testid="pr-draft"][data-finding="F-bypass-ab"]');
  await kept.getByTestId("pr-draft-accepted").click();
  await expect(kept).toHaveAttribute("data-decision", "accepted");
  await page.getByTestId("pr-delete-agent-comments-files").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("Nothing on GitHub changes");
  await page.getByTestId("confirm-cancel").click();
  await expect(drafts).toHaveCount(n);
  await page.getByTestId("pr-delete-agent-comments-files").click();
  await page.getByTestId("confirm-undecided").click();
  await expect(drafts).toHaveCount(1);
  await expect(kept).toBeVisible();
  // all: the applied one goes too; with no styled comment left the menu is still there, its styles off, and says why
  await page.getByTestId("pr-delete-agent-comments-files").click();
  await page.getByTestId("confirm-all").click();
  await expect(page.locator('[data-testid="pr-draft"]')).toHaveCount(0);
  await expect(page.getByTestId("pr-comment-style")).toBeVisible();
  const options = await page.getByTestId("pr-comment-style").locator("option").count();
  await expect(page.getByTestId("pr-comment-style").locator("option:disabled")).toHaveCount(options - 1); // all but Default
  await expect(page.getByTestId("pr-comment-style-none")).toHaveCount(0); // no agent comment: nothing to explain
  await expect(page.getByTestId("pr-comment-style").locator("option:disabled").first()).toHaveAttribute("title", /the next Agent review writes it/);
  await expect(page.getByTestId("pr-delete-agent-comments-files")).toHaveCount(0);
  // several PRs: select them in the review queue, delete their agent comments at once
  await page.request.get("/fake-github/evidence-seed?rounds=1");
  if (!(await page.getByTestId("reviews-panel").isVisible())) await page.getByTestId("activity-reviews").click();
  await page.getByTestId("reviews-refresh").click();
  const row = page.locator('[data-testid="review-pr"][data-number="102"]');
  await expect(row.getByTestId("review-agent-waiting")).toBeVisible({ timeout: 15000 });
  await row.hover();
  await row.getByTestId("review-select").click();
  await expect(page.getByTestId("reviews-selected-count")).toHaveText("1 selected");
  await page.getByTestId("reviews-delete-agent-comments").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("1 selected PR(s)");
  await page.getByTestId("confirm-all").click();
  await expect(page.getByTestId("reviews-batch-note")).toContainText(/Deleted [1-9]\d* agent comment\(s\) on 1 PR\(s\)\./);
  await expect(page.locator('[data-testid="review-pr"][data-selected="1"]')).toHaveCount(0);
  await expect(row.getByTestId("review-agent-waiting")).toHaveCount(0);
});

test("evidence-linked agent findings: steps, the evidence panel (keyboard, cross-file, last selection wins, retry), contract mapping, review rounds, narrow screens", async ({ page }) => {
  await ensureGithubSignIn(page);
  await page.goto("/");
  await page.getByTestId("login-github").click();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  const info = await (await page.request.get("/fake-github/evidence-seed?rounds=1")).json();
  await page.request.get("/fake-github/evidence-seed?slow=lib/helpers.py&secs=2.5");
  await page.evaluate(() => localStorage.setItem("waw.reviews.drafts", "1")); // #102 is a draft
  await page.reload();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  await page.getByTestId("activity-reviews").click();
  await page.locator('[data-testid="review-pr"][data-number="102"] .review-pr-title').click();
  // the agent's comments stay comments (in the skill's style); each one opens its finding's details in a window
  await page.getByTestId("pr-tab-files").click();
  const lineDraft = page.locator('[data-testid="pr-draft"][data-finding="F-bypass-ab"]');
  await expect(lineDraft).toBeVisible({ timeout: 15000 });
  const lineBody = lineDraft.locator(".gh-comment-body");
  await expect(lineBody).toContainText("This sends A+B without C to flaglink.submit"); // the default style
  await expect(lineDraft.getByTestId("pr-draft-action")).toHaveText("Block merge"); // the judgment is shown beside it
  await expect(lineDraft.getByTestId("pr-draft-status")).toHaveText("Observed");
  // comment styles, written by the agent: one for all comments (kept), and a comment's own choice wins
  const style = page.getByTestId("pr-comment-style");
  await style.selectOption("friendly");
  await expect(lineBody).toContainText("Could we route this through _harden as well?");
  const plugin = page.locator('[data-testid="pr-draft"][data-finding="F-plugin-unknown"]');
  await expect(plugin.getByTestId("pr-draft-style-missing")).toContainText("no Friendly text"); // not written: the default
  await style.selectOption("structured");
  await expect(lineBody).toContainText("Block merge · Observed — submit_fast sends A+B without C");
  await expect(plugin.locator(".gh-comment-body")).toContainText("Verify before merge · Needs verification —"); // from its finding
  await page.reload();
  await expect(page.getByTestId("pr-comment-style")).toHaveValue("structured", { timeout: 15000 });
  await page.getByTestId("pr-tab-files").click();
  await lineDraft.getByTestId("pr-draft-style").selectOption("concise");
  await expect(lineBody).toContainText("Skips _harden, so A+B goes out without C");
  await expect(plugin.locator(".gh-comment-body")).toContainText("Verify before merge"); // the others follow the PR's style
  await lineDraft.getByTestId("pr-draft-style").selectOption("");
  await page.getByTestId("pr-comment-style").selectOption("conversational");
  await expect(lineBody).toContainText("submit_fast ends up sending A and B without C");
  await page.getByTestId("pr-comment-style").selectOption("default");
  // the styles themselves are yours to define: rename, describe, add (the next agent review writes them), reset
  await page.getByTestId("pr-comment-style-edit").click();
  const editor = page.getByTestId("cs-editor");
  await expect(editor.getByTestId("cs-row")).toHaveCount(5);
  await editor.locator('[data-style="concise"]').getByTestId("cs-label").fill("Short");
  await editor.locator('[data-style="concise"]').getByTestId("cs-instruction").fill("At most twelve words.");
  await editor.getByTestId("cs-add").click();
  await editor.getByTestId("cs-row").last().getByTestId("cs-instruction").fill("Explain it as a mentor would.");
  await editor.getByTestId("cs-save").click();
  await expect(editor.getByTestId("cs-error")).toContainText("a name of 1–30 characters"); // the new one has no name yet
  await editor.getByTestId("cs-row").last().getByTestId("cs-label").fill("Mentoring");
  await editor.getByTestId("cs-save").click();
  await expect(editor).toHaveCount(0);
  await expect(page.getByTestId("pr-comment-style").locator("option")).toHaveText(["Default", "Conversational", "Short", "Friendly", "Detailed", "Structured", "Mentoring"]);
  await page.getByTestId("pr-comment-style").selectOption("concise");
  await expect(lineBody).toContainText("Skips _harden"); // the text the agent wrote earlier stays
  await expect(lineDraft.getByTestId("pr-draft-style").locator('option[value="mentoring"]')).toBeDisabled(); // not written yet
  await page.getByTestId("pr-comment-style").selectOption("default");
  await page.getByTestId("pr-comment-style-edit").click();
  const def = page.getByTestId("cs-default-instruction"); // Default: main's wording, yours to describe
  await expect(def).toHaveValue("Be specific, one point per comment, and skip nitpicks unless asked.");
  await def.fill("Blunt: one line, then a suggestion block.");
  await page.getByTestId("cs-save").click();
  await page.getByTestId("pr-comment-style-edit").click();
  await expect(page.getByTestId("cs-default-instruction")).toHaveValue("Blunt: one line, then a suggestion block.");
  await page.getByTestId("cs-reset").click();
  await page.getByTestId("pr-comment-style-edit").click();
  await expect(page.getByTestId("cs-default-instruction")).toHaveValue("Be specific, one point per comment, and skip nitpicks unless asked.");
  await page.getByTestId("cs-close").click();
  await expect(page.getByTestId("cs-editor")).toHaveCount(0);
  await expect(page.getByTestId("pr-comment-style").locator("option")).toHaveCount(6);
  await expect(page.locator('[data-testid="pr-file"][data-file="lib/launch.py"]').locator('[data-testid="pr-draft"]')).toHaveCount(2);
  await expect(page.getByTestId("ev-findings")).toHaveCount(0); // closed until asked for
  await lineDraft.getByTestId("pr-draft-details").click();
  await expect(page.getByTestId("ev-findings")).toBeVisible();
  await expect(page.locator('[data-testid="ev-finding"][data-finding="F-bypass-ab"]')).toHaveClass(/focused/);
  await expect(page.locator('[data-testid="ev-finding"].focused')).toHaveCount(1);
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("ev-findings")).toHaveCount(0);
  await expect(lineDraft.getByTestId("pr-draft-details")).toBeFocused();
  // findings without a diff line: general comments in the Overview, written by the app in the same style
  await page.getByTestId("pr-general-link").click();
  const general = page.getByTestId("pr-general-drafts");
  await expect(general.getByTestId("pr-draft")).toHaveCount(5); // F-device (on a file the PR did not change), F-order, F-runtime, F-flags-cache, F-claims-…
  const rtDraft = general.locator('[data-finding="F-runtime"]');
  await expect(rtDraft.locator(".gh-comment-body")).toHaveText(/^test_rejects_a_b fails at X with ok:3.*Could you check this before merging\? Confirm with a trace/s);
  await expect(rtDraft.getByTestId("pr-draft-status")).toHaveText("Needs verification");
  await expect(general.locator('[data-finding="F-device"]')).toContainText("lib/caller.py:");
  await rtDraft.getByTestId("pr-draft-details").click();
  await expect(page.locator('[data-testid="ev-finding"][data-finding="F-runtime"]')).toHaveClass(/focused/);
  await page.getByTestId("ev-findings-close").click();
  await expect(page.getByTestId("ev-findings")).toHaveCount(0);
  // the header button opens every finding of the latest round
  await expect(page.getByTestId("ev-open")).toHaveText("Agent findings (7)");
  await page.getByTestId("ev-open").click();
  const box = page.getByTestId("ev-findings");
  await expect(box).toBeVisible({ timeout: 15000 });
  // the default view: one-sentence summaries, numbered steps with their status, a recommended action; no source yet
  await expect(page.getByTestId("ev-round-target")).toContainText(`Round R1 reviewed ${info.x.slice(0, 12)}`);
  await expect(page.getByTestId("ev-round-target")).toContainText("with the implementation handoff for this commit");
  await expect(box.getByTestId("ev-finding")).toHaveCount(7);
  await expect(page.getByTestId("ev-source")).toHaveCount(0);
  const bypass = box.locator('[data-finding="F-bypass-ab"]');
  await expect(bypass.getByTestId("ev-action")).toHaveText("Block merge");
  await expect(bypass.getByTestId("ev-step")).toHaveCount(4);
  await expect(bypass.getByTestId("ev-conclusion")).toHaveText("Violation");
  await expect(bypass.getByTestId("ev-fix")).toContainText("Route submit_fast through _harden");
  await expect(bypass.getByTestId("ev-fix")).toContainText("Constraints:");
  await expect(box.locator('[data-finding="F-plugin-unknown"]').getByTestId("ev-conclusion")).toHaveText("Mapping needs verification");
  await expect(box.locator('[data-finding="F-plugin-unknown"]').getByTestId("ev-action")).toHaveText("Verify before merge");
  await expect(box.locator('[data-finding="F-order"]').getByTestId("ev-action")).toHaveText("Optional improvement");
  // an observed outcome and an inferred root cause are told apart; the finding is no more certain than its weakest step
  const rt = box.locator('[data-finding="F-runtime"]');
  await expect(rt.getByTestId("ev-step").getByTestId("ev-status")).toHaveText(["Observed", "Needs verification"]);
  await expect(rt.locator(".ev-finding-top").getByTestId("ev-status")).toHaveText("Needs verification");
  // the observed-without-evidence claim was downgraded, and the correction is listed
  await expect(page.getByTestId("ev-warnings")).toContainText("correction(s)");

  // rapid switches: the slow file's answer arrives after the later selection and does not replace it
  const s1 = bypass.locator('[data-step="s1"]').getByTestId("ev-step-open");
  await s1.focus();
  await page.keyboard.press("Enter");
  const panel = page.getByTestId("ev-panel");
  await expect(panel).toBeVisible();
  await expect(page.getByTestId("ev-loading")).toBeVisible();
  await expect(panel.getByTestId("ev-choice")).toHaveText(["Sets A", "Branch condition"]);
  await page.keyboard.press("ArrowRight");
  await page.keyboard.press("ArrowRight");
  await expect(page.getByTestId("ev-path")).toHaveText(`lib/launch.py:${info.lines.fast_call[0]}`);
  await expect(page.getByTestId("ev-line-hl")).toContainText("_forward(bits))");
  await page.waitForTimeout(3000);
  await expect(page.getByTestId("ev-path")).toHaveText(`lib/launch.py:${info.lines.fast_call[0]}`);
  await expect(page.getByTestId("ev-line-hl")).toContainText("_forward(bits))");
  await expect(page.getByTestId("ev-commit")).toHaveText(info.x.slice(0, 12));
  // Escape closes; focus goes back to the step that opened the panel
  await page.keyboard.press("Escape");
  await expect(panel).toHaveCount(0);
  await expect(s1).toBeFocused();

  // a cross-file path: A omits the argument → B takes the fallback branch → C picks the device; 5 lines of context, more on request
  const dev = box.locator('[data-finding="F-device"]');
  await dev.locator('[data-step="A"]').getByTestId("ev-step-open").click();
  await expect(page.getByTestId("ev-path")).toHaveText(/^lib\/caller\.py:/);
  await page.getByTestId("ev-next").click();
  await expect(page.getByTestId("ev-path")).toHaveText(/^lib\/device\.py:/);
  await expect(page.getByTestId("ev-panel-step")).toContainText("B. run takes the fallback branch");
  await expect(page.getByTestId("ev-line-hl")).toHaveText([/if device is None:/, /device = default_device\(\)/]);
  const before = await page.getByTestId("ev-line").count();
  expect(before).toBeLessThanOrEqual(10);
  await expect(page.getByTestId("ev-source")).not.toContainText("<script>");
  await page.getByTestId("ev-next").click();
  await expect(page.getByTestId("ev-path")).toHaveText(/^lib\/config\.py:/);
  await expect(page.getByTestId("ev-position")).toContainText("3 / 3 · 3 files");
  const lines = await page.getByTestId("ev-line").count();
  await page.getByTestId("ev-more").click();
  await expect.poll(() => page.getByTestId("ev-line").count()).toBeGreaterThan(lines);
  await page.getByTestId("ev-panel-close").click();
  // a follow-up carries the PR, the reviewed commit, the finding and the step last opened
  await page.getByTestId("ev-findings-close").click(); // (the agent's wiki is chosen in the PR tab)
  await expect(page.getByTestId("pr-wiki-select").or(page.getByTestId("pr-wiki-use"))).toBeVisible({ timeout: 15000 });
  if (await page.getByTestId("pr-wiki-use").isVisible()) await page.getByTestId("pr-wiki-use").click();
  await expect(page.getByTestId("pr-wiki-select")).toBeVisible({ timeout: 10000 });
  await page.getByTestId("ev-open").click();
  await dev.getByTestId("ev-ask").click();
  await expect(dev.getByTestId("ev-ask-scope")).toHaveText(`PR pytorch/pytorch#102 · reviewed commit ${info.x} · finding F-device · step C`);
  await dev.getByTestId("ev-ask-text").fill("Is CPU intended here?");
  await dev.getByTestId("ev-ask-send").click();
  await expect(page.locator('[data-testid="message-agent"][data-status="completed"]').last()).toContainText("echo: Is CPU intended here?", { timeout: 25000 });
  await expect(page.getByTestId("discussion-panel")).toContainText(`finding F-device step C at ${info.x.slice(0, 12)}`);

  // a fetch that fails shows an error with Retry; the finding stays readable
  await page.request.get("/fake-github/evidence-seed?fail=1");
  await box.locator('[data-finding="F-order"] [data-step="s1"]').getByTestId("ev-step-open").click();
  await expect(page.getByTestId("ev-error")).toBeVisible({ timeout: 10000 });
  await page.request.get("/fake-github/evidence-seed?fail=0");
  await page.getByTestId("ev-retry").click();
  await expect(page.getByTestId("ev-line-hl").first()).toContainText("def names");
  await page.keyboard.press("Escape");

  // the PR is updated (Y fixes the bypass): round R2 shows what is new, resolved and changed; the rest stays outstanding
  await page.request.get("/fake-github/evidence-seed");
  await page.reload();
  // a comment of an outstanding finding opens it in the latest round (the outstanding list unfolds)
  await page.locator('[data-testid="pr-general-drafts"] [data-finding="F-order"]').getByTestId("pr-draft-details").click({ timeout: 15000 });
  await expect(page.getByTestId("ev-outstanding")).toHaveAttribute("open", "");
  await expect(page.getByTestId("ev-outstanding").locator('[data-finding="F-order"]')).toHaveClass(/focused/);
  await expect(page.getByTestId("ev-round-target")).toContainText(`Round R2 reviewed ${info.y.slice(0, 12)}`, { timeout: 15000 });
  await page.getByTestId("ev-outstanding").locator("> summary").click(); // folds again (as before)
  await expect(page.getByTestId("ev-changes")).toContainText("1 new");
  await expect(page.getByTestId("ev-changes")).toContainText("1 resolved");
  await expect(page.getByTestId("ev-changes")).toContainText("1 changed");
  const fixed = box.locator('[data-finding="F-bypass-ab"]');
  await expect(fixed).toHaveAttribute("data-change", "resolved");
  await expect(fixed.getByTestId("ev-resolved")).toContainText(`Resolved at ${info.y.slice(0, 12)}`);
  await expect(fixed.getByTestId("ev-summary")).toContainText("sends A+B without C"); // still the problem it was
  await expect(fixed.getByTestId("ev-resolution")).toContainText("Rechecked: s1, s2, s3, s4");
  await expect(fixed.getByTestId("ev-resolution-test")).toHaveText("No test covers the fix.");
  await expect(fixed.getByTestId("ev-resolution-unchecked")).toHaveCount(0);
  await expect(fixed.getByTestId("ev-fix")).toHaveCount(0);
  await expect(box.locator('[data-finding="F-device"]').first().getByTestId("ev-changed")).toContainText("was Verify before merge");
  await page.getByTestId("ev-outstanding").locator("> summary").click();
  await expect(page.getByTestId("ev-outstanding").getByTestId("ev-finding")).toHaveCount(5);
  await expect(page.getByTestId("ev-outstanding").locator('[data-finding="F-order"]').getByTestId("ev-carried")).toContainText(`From R1 at ${info.x.slice(0, 12)}`);
  // the earlier round: pinned to X, the PR head is now Y
  await page.getByTestId("ev-round-select").selectOption("R1");
  await expect(page.getByTestId("ev-stale")).toContainText(`The PR head is now ${info.y.slice(0, 12)}`);
  await page.getByTestId("ev-round-select").selectOption("R2");

  // narrow screens: the panel is an overlay; a tap outside closes it
  await page.setViewportSize({ width: 390, height: 844 });
  await box.locator('[data-finding="F-device"]').first().getByTestId("ev-summary").click();
  await expect(page.getByTestId("ev-panel")).toBeVisible();
  await expect(page.locator(".ev-backdrop")).toBeVisible();
  await page.locator(".ev-backdrop").click({ position: { x: 5, y: 400 } });
  await expect(page.getByTestId("ev-panel")).toHaveCount(0);
  await page.setViewportSize({ width: 1280, height: 720 });

  // a revision that no longer exists: a clear error, the finding still shown
  await page.request.get("/fake-github/evidence-seed?dead=1");
  await page.reload();
  await page.getByTestId("ev-open").click({ timeout: 15000 });
  const old = box.locator('[data-finding="F-old-rev"]');
  await expect(old).toBeVisible({ timeout: 15000 });
  await old.getByTestId("ev-summary").click();
  await expect(page.getByTestId("ev-error")).toContainText("may have been removed");
  await page.keyboard.press("Escape");
});

test("Reviews: PRs waiting for their author (Copilot's must-fix comments) are kept apart; automatic agent reviews of new PRs", async ({ page }) => {
  await ensureGithubSignIn(page);
  await page.goto("/");
  await page.getByTestId("login-github").click();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  await page.getByTestId("activity-reviews").click();
  const row = (n: number) => page.locator(`[data-testid="review-pr"][data-number="${n}"]`);
  await expect(row(101)).toBeVisible({ timeout: 15000 });
  // #107: Copilot's [P1] comment is not resolved — out of the categories, in the folded "Waiting for the author (Copilot)"
  const waiting = page.locator('[data-testid="review-waiting"][data-repo="pytorch/pytorch"]');
  await expect(waiting).toContainText("Waiting for the author (Copilot)");
  await expect(waiting.getByTestId("review-waiting-count")).toHaveText("1");
  await expect(row(107)).toHaveCount(0); // folded
  await expect(page.getByTestId("reviews-copilot-count")).toContainText("1 waiting for the author");
  await expect(page.getByTestId("activity-reviews-badge")).toHaveText("4"); // not counted
  await waiting.locator(".review-section-head").click();
  await expect(waiting.getByTestId("review-pr")).toHaveAttribute("data-number", "107");
  await expect(page.locator('[data-testid="review-section"] [data-testid="review-pr"][data-number="107"]')).toHaveCount(0);
  await expect(row(107).getByTestId("review-copilot")).toContainText("1 must-fix");
  await expect(row(107).getByTestId("review-copilot")).toHaveAttribute("title", /reads past the end of the row/);
  // the PR tab says so, with a link to the thread
  await row(107).click();
  await expect(page.getByTestId("pr-copilot")).toContainText("Waiting for the author: 1 Copilot must-fix comment unresolved");
  await expect(page.getByTestId("pr-copilot-link")).toHaveAttribute("href", "https://github.com/pytorch/pytorch/pull/107#discussion_r591");
  await page.locator('[data-testid="doc-tab"][data-ws="github"]').getByTestId("doc-tab-close").click();
  await waiting.locator(".review-section-head").click();
  await expect(row(107)).toHaveCount(0);
  // ⚙ → Auto review: on by default (drafts too, PRs waiting for Copilot fixes not), kept on the server
  await page.getByTestId("reviews-settings").click();
  await page.getByTestId("reviews-settings-auto").click();
  await expect(page.getByTestId("reviews-auto-enabled")).toBeChecked();
  await expect(page.getByTestId("reviews-auto-drafts")).toBeChecked();
  await expect(page.getByTestId("reviews-auto-copilot")).not.toBeChecked();
  await expect(page.getByTestId("reviews-auto-per-hour")).toHaveValue("6");
  await page.getByTestId("reviews-auto-drafts").click();
  await expect(page.getByTestId("reviews-auto-drafts")).not.toBeChecked();
  await page.getByTestId("reviews-auto-copilot").click();
  await expect(page.getByTestId("reviews-auto-copilot")).toBeChecked();
  await page.getByTestId("reviews-auto-per-hour").fill("3");
  await page.getByTestId("reviews-auto-save").click();
  const autoPrefs = async () => (await (await page.request.get("/api/v1/github/reviews")).json()).prefs.auto_review;
  await expect.poll(autoPrefs).toEqual({ enabled: true, drafts: false, copilot_blocked: true, per_hour: 3 });
  await page.reload();
  await page.getByTestId("reviews-settings").click();
  await expect(page.getByTestId("reviews-auto-per-hour")).toHaveValue("3", { timeout: 15000 });
  await expect(page.getByTestId("reviews-auto-drafts")).not.toBeChecked();
  await page.getByTestId("reviews-auto-drafts").click();
  await expect(page.getByTestId("reviews-auto-drafts")).toBeChecked();
  await page.getByTestId("reviews-auto-copilot").click();
  await expect(page.getByTestId("reviews-auto-copilot")).not.toBeChecked();
  await page.getByTestId("reviews-auto-per-hour").fill("6");
  await page.getByTestId("reviews-auto-save").click();
  await expect.poll(autoPrefs).toEqual({ enabled: true, drafts: true, copilot_blocked: false, per_hour: 6 });
  // automatic reviews allowed on this test server (off unless asked): a new PR gets the agent's review by itself
  expect((await page.request.get("/fake-github/auto-review?on=1")).ok()).toBe(true);
  try {
    await page.getByTestId("reviews-refresh").click();
    await expect(row(108)).toBeVisible({ timeout: 15000 });
    await expect(row(108).getByTestId("review-agent-waiting")).toBeVisible({ timeout: 30000 });
    await expect(page.getByTestId("reviews-auto-status")).toContainText("#108");
    // its suggestions wait in the diff, as after the Agent review button
    await row(108).click();
    await page.getByTestId("pr-tab-files").click();
    await expect(page.locator('[data-testid="pr-draft"][data-origin="agent"]').first()).toBeVisible({ timeout: 15000 });
    await page.locator('[data-testid="doc-tab"][data-ws="github"]').getByTestId("doc-tab-close").click();
  } finally {
    await page.request.get("/fake-github/auto-review?on=0");
  }
  await page.getByTestId("reviews-refresh").click();
  await expect(row(108)).toHaveCount(0, { timeout: 15000 });
  await signOut(page);
});

test("Agent sessions: every recent discussion and chat (side questions too) in one list — what each is for, filter, name, pin, switch", async ({ page }) => {
  const errs: string[] = [];
  page.on("pageerror", (e) => errs.push(String(e)));
  await login(page);
  const dir = path.join(path.dirname(workspaceDir()), "localconv");
  fs.mkdirSync(dir, { recursive: true });
  const call = (method: string, url: string, body?: unknown) => page.evaluate(async ([method, url, body]) => {
    const csrf = (await (await fetch("/api/v1/bootstrap")).json()).csrf_token;
    const r = await fetch(`/api/v1${url}`, { method, headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
    return r.json();
  }, [method, url, body] as const);
  const waitDone = (thread: string) => expect.poll(async () => {
    const items = (await (await page.request.get("/api/v1/conversations")).json()).items as { thread_id: string; state: string }[];
    return items.find((x) => x.thread_id === thread)?.state;
  }, { timeout: 20000 }).toBe("idle");
  const chat = await call("POST", "/chats", { title: "CRI cache with the wiki" });
  const cd = await call("GET", `/documents/open?path=${encodeURIComponent(chat.path)}`);
  const main = (await call("POST", `/documents/${cd.document_id}/threads`, { whole_document: true, version_sha256: cd.sha256, question: "How does the CRI cache work?" })).thread_id;
  await waitDone(main);
  const side = (await call("POST", `/documents/${cd.document_id}/threads`, { version_sha256: cd.sha256, question: "Why that size?", quote: "echo", side_of: main })).thread_id;
  await waitDone(side);
  const lc = await call("POST", "/local/chats", { path: dir, title: "Build tools here" }); // (no "cri": the search for "cri cache" below must not match it)
  const ld = await call("GET", `/documents/open?path=${encodeURIComponent(lc.path)}`);
  const local = (await call("POST", `/documents/${ld.document_id}/threads`, { whole_document: true, version_sha256: ld.sha256, question: "What builds here?" })).thread_id;
  await waitDone(local);
  try {
    await page.getByTestId("activity-sessions").click();
    const pg = page.getByTestId("conversations-page");
    const card = (t: string) => pg.locator(`[data-testid="conv-item"][data-thread="${t}"]`);
    // what each one is for, and where it is
    await expect(card(main).locator(".conv-area")).toHaveText("Chats");
    await expect(card(main).getByTestId("conv-topic")).toHaveText("CRI cache with the wiki");
    await expect(card(main).locator(".conv-where")).toContainText("whole folder");
    await expect(card(main)).toContainText("How does the CRI cache work?");
    await expect(card(side).getByTestId("conv-topic")).toHaveText("Why that size?");
    await expect(card(side).locator(".conv-sideof")).toContainText("side question of «CRI cache with the wiki — How does the CRI cache work?»");
    await expect(card(local).locator(".conv-area")).toHaveText("Local files");
    await expect(card(local).locator(".conv-where")).toContainText("this server");
    await expect(card(local).locator(".conv-where")).toContainText(dir);
    // newest first
    const order = await pg.getByTestId("conv-item").evaluateAll((els) => els.map((e) => e.getAttribute("data-thread")));
    expect(order.indexOf(local)).toBeLessThan(order.indexOf(side));
    expect(order.indexOf(side)).toBeLessThan(order.indexOf(main));
    // filters: a part of the app, words, side questions
    await page.getByTestId("conv-area-local").click();
    await expect(card(main)).toHaveCount(0);
    await expect(card(local)).toBeVisible();
    await page.getByTestId("conv-area-all").click();
    await page.getByTestId("conv-search").fill("cri cache");
    await expect(card(local)).toHaveCount(0);
    await expect(card(main)).toBeVisible();
    await page.getByTestId("conv-sides").uncheck();
    await expect(card(side)).toHaveCount(0);
    await page.getByTestId("conv-sides").check();
    await page.getByTestId("conv-search").fill("");
    // ⚙ parts shown: leave out a part of the app (asked from the server without it; stays after a reload)
    await pg.getByTestId("conv-parts").click();
    const asked = page.waitForRequest((r) => r.url().includes("/api/v1/conversations?") && r.url().includes("exclude=local"));
    await page.getByTestId("conv-part-local").uncheck();
    await asked;
    await expect(card(local)).toHaveCount(0);
    await expect(page.getByTestId("conv-area-local")).toHaveCount(0);
    await expect(card(main)).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.getByTestId("conv-parts-menu")).toHaveCount(0);
    await expect(pg.getByTestId("conv-parts")).toHaveText("⚙ 8 of 9 parts");
    await page.reload();
    await expect(pg.getByTestId("conv-parts")).toHaveText("⚙ 8 of 9 parts");
    await expect(page.getByTestId("conversations-panel").getByTestId("conv-parts")).toHaveText("⚙ 8/9");
    await expect(card(main)).toBeVisible();
    await expect(card(local)).toHaveCount(0);
    await expect(page.getByTestId("conversations-panel").locator(`[data-thread="${local}"]`)).toHaveCount(0);
    await pg.getByTestId("conv-parts").click();
    await page.getByTestId("conv-parts-all").click();
    await expect(card(local)).toBeVisible();
    await expect(pg.getByTestId("conv-parts")).toHaveText("⚙ Parts shown");
    await page.keyboard.press("Escape");
    // ⚙ in the sidebar: hide the side questions (page, sidebar and the page's own checkbox follow; kept after a reload)
    const panel = page.getByTestId("conversations-panel");
    await expect(panel.locator(`[data-thread="${side}"]`)).toBeVisible();
    await panel.getByTestId("conv-parts").click();
    await panel.getByTestId("conv-part-sides").uncheck();
    await expect(panel.locator(`[data-thread="${side}"]`)).toHaveCount(0);
    await expect(card(side)).toHaveCount(0);
    await expect(page.getByTestId("conv-sides")).not.toBeChecked();
    await page.keyboard.press("Escape");
    await expect(panel.getByTestId("conv-parts")).toHaveText("⚙ no ↳");
    await expect(pg.getByTestId("conv-parts")).toHaveText("⚙ no side questions");
    await page.reload();
    await expect(card(main)).toBeVisible();
    await expect(card(side)).toHaveCount(0);
    await expect(panel.locator(`[data-thread="${side}"]`)).toHaveCount(0);
    await panel.getByTestId("conv-parts").click();
    await panel.getByTestId("conv-parts-all").click();
    await expect(panel.locator(`[data-thread="${side}"]`)).toBeVisible();
    await expect(card(side)).toBeVisible();
    await page.keyboard.press("Escape");
    // The sidebar actions work without opening the session, including Enter on a focused button.
    const row = panel.locator(`[data-thread="${main}"]`);
    const pin = row.getByTestId("conv-mini-pin");
    await expect(row.locator(".conv-mini-actions")).toHaveCSS("opacity", "0");
    await row.hover();
    await pin.click();
    await expect(panel.getByTestId("conv-mini").first()).toHaveAttribute("data-thread", main);
    await expect(card(main).getByTestId("conv-pin")).toHaveAttribute("title", "Unpin");
    await pg.hover();
    await panel.getByTestId("conv-panel-search").focus();
    await page.keyboard.press("Tab");
    const open = row.getByRole("button", { name: "Open CRI cache with the wiki", exact: true });
    await expect(open).toBeFocused();
    await expect(row.locator(':is(button, [role="button"]) :is(button, input)')).toHaveCount(0);
    await page.keyboard.press("Tab");
    await page.keyboard.press("Tab");
    await expect(pin).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(card(main).getByTestId("conv-pin")).toHaveAttribute("title", "Pin to the top");
    // rename a session (a chat's conversation: the chat itself is renamed) and pin it: first in the list
    await card(local).hover();
    await card(local).getByTestId("conv-label").click();
    await page.getByTestId("conv-label-input").fill("Check the build scripts");
    await page.getByTestId("conv-label-input").press("Enter");
    await expect(card(local).getByTestId("conv-topic")).toHaveText("Check the build scripts");
    await expect(card(local).locator(".conv-sub")).toHaveText("What builds here?");
    await expect(card(local).getByTestId("conv-label")).toHaveAttribute("title", "Rename (renames the chat)");
    await card(local).hover();
    await card(local).getByTestId("conv-pin").click();
    await expect(pg.getByTestId("conv-item").first()).toHaveAttribute("data-thread", local);
    await expect(pg.locator(".conv-day").first()).toHaveText("Pinned");
    // switch: the chat opens where it lives; the list stays in the sidebar
    await card(main).click();
    await expect(page.getByTestId("chats-page").getByTestId("chat-title")).toHaveText("CRI cache with the wiki");
    await expect(panel.locator(`[data-testid="conv-mini"][data-thread="${main}"]`)).toHaveClass(/active/);
    // a side question: its chat with the side question shown
    const sideRow = panel.locator(`[data-thread="${side}"]`);
    await sideRow.click({ position: { x: 8, y: 8 } }); // the icon area also opens the session
    await expect(page.getByTestId("chat-side").locator(".panel-title")).toContainText("Side question");
    await expect(page.getByTestId("chat-side").locator('[data-testid="message-agent"]').first()).toContainText("Why that size?");
    // a local folder's chat: Local files, that chat
    await panel.locator(`[data-testid="conv-mini"][data-thread="${local}"]`).click();
    await expect(page.getByTestId("local-chat")).toHaveAttribute("data-path", dir);
    await expect(page.getByTestId("local-chat").locator('[data-testid="message-agent"]').first()).toContainText("echo: What builds here?");
    // rename from the sidebar: ✎ on hover (Enter saves, Escape leaves it), F2 from the keyboard
    const mini = panel.locator(`[data-testid="conv-mini"][data-thread="${local}"]`);
    await page.getByTestId("local-chat").hover();
    await expect(mini.locator(".conv-mini-actions")).toHaveCSS("opacity", "0");
    await mini.hover();
    await mini.getByTestId("conv-mini-rename").click();
    await expect(mini.getByTestId("conv-mini-label-input")).toHaveValue("Check the build scripts");
    await mini.getByTestId("conv-mini-label-input").fill("Build scripts of src");
    await mini.getByTestId("conv-mini-label-input").press("Enter");
    await expect(mini.getByTestId("conv-mini-topic")).toHaveText("📌 Build scripts of src");
    await expect(page.getByTestId("local-chat")).toBeVisible();
    await mini.hover();
    await mini.getByTestId("conv-mini-rename").click();
    await mini.getByTestId("conv-mini-label-input").fill("not kept");
    await mini.getByTestId("conv-mini-label-input").press("Escape");
    await expect(mini.getByTestId("conv-mini-topic")).toHaveText("📌 Build scripts of src");
    await mini.getByRole("button", { name: "Open Build scripts of src" }).press("F2");
    await expect(mini.getByRole("textbox", { name: "Session name" })).toBeFocused();
    await expect(mini.getByRole("button")).toHaveCount(0);
    await mini.getByTestId("conv-mini-label-input").fill("Check the build scripts");
    await mini.getByTestId("conv-mini-label-input").press("Enter");
    await expect(mini.getByTestId("conv-mini-topic")).toHaveText("📌 Check the build scripts");
    // back to the whole list: ↑ ↓ Enter switch from the keyboard
    await page.getByTestId("conv-show-all").click();
    await page.getByTestId("conv-search").fill("cri cache");
    await page.getByTestId("conv-search").press("ArrowDown");
    await page.getByTestId("conv-search").press("Enter");
    await expect(page.getByTestId("chats-page").getByTestId("chat-title")).toHaveText("CRI cache with the wiki");
    await page.getByTestId("conv-show-all").click();
    await page.getByTestId("conv-search").fill("");
    // archive: out of the list (still there under "archived"), unarchive brings it back
    await sideRow.hover();
    await sideRow.getByTestId("conv-mini-archive").click();
    await expect(sideRow).toHaveCount(0);
    await expect(card(side)).toHaveCount(0);
    // The confirmation must cover side questions missing from the recent list.
    await row.hover();
    await row.getByRole("button", { name: "Delete" }).click();
    await expect(page.getByTestId("confirm-dialog")).toContainText("Any associated side questions are also deleted, including archived ones.");
    await page.getByTestId("confirm-cancel").click();
    await expect(card(main)).toBeVisible();
    await page.getByTestId("conv-archived").check();
    await expect(pg.getByTestId("conv-item")).toHaveCount(1);
    await expect(card(side).getByTestId("conv-pin")).toHaveCount(0);
    await card(side).hover();
    await card(side).getByTestId("conv-archive").click();
    await expect(pg.getByText("No archived sessions.")).toBeVisible();
    await page.getByTestId("conv-archived").uncheck();
    await expect(card(side)).toBeVisible();
    // delete (after a confirmation): gone for good, and the empty chat leaves Local files' chats
    await card(local).hover();
    await card(local).getByTestId("conv-delete").click();
    await expect(page.getByTestId("confirm-dialog")).toContainText("Check the build scripts");
    await page.getByTestId("confirm-ok").click();
    await expect(card(local)).toHaveCount(0);
    await expect(page.getByTestId("conversations-panel").locator(`[data-thread="${local}"]`)).toHaveCount(0);
    expect((await (await page.request.get("/api/v1/conversations?archived=true")).json()).items).toEqual([]);
    await sideRow.hover();
    await sideRow.getByTestId("conv-mini-delete").click();
    await expect(page.getByTestId("confirm-dialog")).toContainText("Why that size?");
    await page.getByTestId("confirm-ok").click();
    await expect(sideRow).toHaveCount(0);
    await expect(card(side)).toHaveCount(0);
    await expect(card(main)).toBeVisible();
    expect(errs).toEqual([]);
  } finally {
    await call("PATCH", `/conversations/${local}`, { label: "", pinned: false });
    await call("DELETE", `/chats?path=${encodeURIComponent(chat.path)}`);
    await call("DELETE", `/chats?path=${encodeURIComponent(lc.path)}`);
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test("Studio Teams: design a team from a template, add and link an agent, run it, see each agent's turn and the result", async ({ page }) => {
  await login(page);
  page.on("dialog", (d) => void d.accept());
  await openStudio(page, "teams");
  await expect(page.getByTestId("agentsys-panel")).toBeVisible();
  await page.getByTestId("agentsys-template").selectOption("critic");
  await page.getByTestId("agentsys-create").click();
  const view = page.getByTestId("agentsys-view");
  await expect(view.getByTestId("agentsys-node")).toHaveCount(2);
  await expect(view.getByTestId("agentsys-edge")).toHaveCount(1);
  const tag = Date.now().toString(36);
  await page.getByTestId("agentsys-name").fill(`Team ${tag}`);
  // a third agent, linked from the writer by dragging from its port
  await page.getByTestId("agentsys-add-agent").click();
  await expect(page.getByTestId("agentsys-agent-form")).toBeVisible();
  await page.getByTestId("agentsys-agent-name").fill("Editor");
  await page.getByTestId("agentsys-agent-role").fill("Polishes the text");
  await page.getByTestId("agentsys-link-kind").selectOption("handoff");
  const port = view.locator('[data-testid="agentsys-node"][data-agent="writer"] [data-testid="agentsys-port"]');
  const target = view.locator('[data-testid="agentsys-node"][data-agent="agent-3"] rect');
  const a = (await port.boundingBox())!;
  const b = (await target.boundingBox())!;
  await page.mouse.move(a.x + a.width / 2, a.y + a.height / 2);
  await page.mouse.down();
  await page.mouse.move(b.x + 40, b.y + 30, { steps: 8 });
  await page.mouse.up();
  await expect(view.locator('[data-testid="agentsys-edge"][data-edge="writer-handoff-agent-3"]')).toBeVisible();
  await expect(page.getByTestId("agentsys-edge-kind")).toHaveValue("handoff");
  await page.getByTestId("agentsys-edge-note").fill("when the draft is approved");
  await expect(page.getByTestId("agentsys-save")).toHaveText("saved", { timeout: 10000 });
  await expect(page.locator('[data-testid="agentsys-item"]', { hasText: `Team ${tag}` })).toBeVisible();
  // the link and the new agent are saved
  await page.reload();
  await expect(page.getByTestId("agentsys-view").getByTestId("agentsys-node")).toHaveCount(3);
  await expect(page.getByTestId("agentsys-view").getByTestId("agentsys-edge")).toHaveCount(2);
  // deploy: a run on a task
  await page.getByTestId("agentsys-tab-runs").click();
  await page.getByTestId("agentsys-task").fill("Write a haiku about kernels");
  await page.getByTestId("agentsys-run").click();
  await expect(page.getByTestId("agentsys-run-status")).toHaveText("completed", { timeout: 30000 });
  const steps = page.getByTestId("agentsys-step");
  await expect(steps).toHaveCount(2);
  await expect(steps.nth(0)).toHaveAttribute("data-agent", "writer");
  await expect(steps.nth(1)).toHaveAttribute("data-kind", "review");
  await expect(page.getByTestId("agentsys-result")).toContainText("Write a haiku about kernels");
  await expect(page.locator('[data-testid="agentsys-run-item"][data-status="completed"]')).toHaveCount(1);
  await page.getByTestId("agentsys-tab-design").click();
  await page.getByTestId("agentsys-graph").click({ position: { x: 5, y: 5 } });
  await page.getByTestId("agentsys-delete").click();
  await expect(page.locator('[data-testid="agentsys-item"]', { hasText: `Team ${tag}` })).toHaveCount(0);
});

// e2e shard split: the tests from here on pass without the ones above (scripts/test.sh --e2e may run them on a server of their own)
test("Studio Teams: a module runs another system as one agent; open it from the design and from the run", async ({ page }) => {
  await login(page);
  page.on("dialog", (d) => void d.accept());
  await openStudio(page, "teams");
  const tag = Date.now().toString(36);
  // the inner system: a writer and a critic
  await page.getByTestId("agentsys-template").selectOption("critic");
  await page.getByTestId("agentsys-create").click();
  await expect(page.getByTestId("agentsys-name")).toHaveValue("Writer and critic");
  await page.getByTestId("agentsys-name").fill(`Inner ${tag}`);
  await expect(page.getByTestId("agentsys-save")).toHaveText("saved", { timeout: 10000 });
  // the outer system: its lead, and the inner system as a module, made the entry
  await page.getByTestId("agentsys-template").selectOption("blank");
  await page.getByTestId("agentsys-create").click();
  await expect(page.getByTestId("agentsys-name")).toHaveValue("New agent system");
  await page.getByTestId("agentsys-name").fill(`Outer ${tag}`);
  await page.getByTestId("agentsys-add-module").click();
  const form = page.getByTestId("agentsys-module-form");
  await expect(form).toBeVisible();
  await page.getByTestId("agentsys-module-system").selectOption({ label: `Inner ${tag}` });
  await page.getByTestId("agentsys-agent-name").fill("Docs team");
  await form.getByText("make it the entry").click();
  const view = page.getByTestId("agentsys-view");
  const mod = view.locator('[data-testid="agentsys-node"][data-module="1"]');
  await expect(mod).toHaveCount(1);
  await expect(mod).toContainText(`module · Inner ${tag}`);
  await expect(page.getByTestId("agentsys-save")).toHaveText("saved", { timeout: 10000 });
  await expect(page.locator('[data-testid="agentsys-item"]', { hasText: `Outer ${tag}` })).toContainText("1 module");
  // open the module: the inner system, with breadcrumbs back
  await page.getByTestId("agentsys-module-open").click();
  await expect(page.getByTestId("agentsys-name")).toHaveValue(`Inner ${tag}`);
  await expect(page.getByTestId("agentsys-crumbs")).toContainText(`Outer ${tag}`);
  await view.getByTestId("agentsys-graph").click({ position: { x: 5, y: 5 } });
  await expect(page.getByTestId("agentsys-used-by")).toContainText(`Outer ${tag}`);
  await page.getByTestId("agentsys-crumbs").getByRole("button", { name: `Outer ${tag}` }).click();
  await expect(page.getByTestId("agentsys-name")).toHaveValue(`Outer ${tag}`);
  await expect(page.getByTestId("agentsys-crumbs")).toHaveCount(0);
  // a run: the module's writer gets the task, its critic reviews; the run graph opens the module
  await page.getByTestId("agentsys-tab-runs").click();
  await page.getByTestId("agentsys-task").fill("Write a limerick");
  await page.getByTestId("agentsys-run").click();
  await expect(page.getByTestId("agentsys-run-status")).toHaveText("completed", { timeout: 30000 });
  const steps = page.getByTestId("agentsys-step");
  await expect(steps).toHaveCount(2);
  await expect(steps.nth(0)).toHaveAttribute("data-key", /^inner-[a-z0-9-]+\/writer$/);
  await expect(steps.nth(0)).toContainText("Docs team › Writer");
  const run = page.getByTestId("agentsys-run-view");
  await run.locator('[data-testid="agentsys-node"][data-module="1"]').click();
  await expect(page.getByTestId("agentsys-run-crumbs")).toContainText("Docs team");
  await expect(run.locator('[data-testid="agentsys-node"][data-agent="critic"]')).toHaveClass(/st-done/);
  // a system used as a module cannot be deleted; the outer one first, then the inner one
  await page.getByTestId("agentsys-tab-design").click();
  await page.locator('[data-testid="agentsys-item"]', { hasText: `Inner ${tag}` }).click();
  await view.getByTestId("agentsys-graph").click({ position: { x: 5, y: 5 } });
  await page.getByTestId("agentsys-delete").click();
  await expect(page.getByTestId("agentsys-save")).toContainText("module of");
  await page.locator('[data-testid="agentsys-item"]', { hasText: `Outer ${tag}` }).click();
  await view.getByTestId("agentsys-graph").click({ position: { x: 5, y: 5 } });
  await page.getByTestId("agentsys-delete").click();
  await page.locator('[data-testid="agentsys-item"]', { hasText: `Inner ${tag}` }).click();
  await expect(page.getByTestId("agentsys-name")).toHaveValue(`Inner ${tag}`);
  await view.getByTestId("agentsys-graph").click({ position: { x: 5, y: 5 } });
  await page.getByTestId("agentsys-delete").click();
  await expect(page.locator('[data-testid="agentsys-item"]', { hasText: tag })).toHaveCount(0);
});

test("Studio Teams: rename from the list, resize and fold the inspector and the run list, make a skill and edit it", async ({ page }) => {
  // Leave room for the full splitter drag before the inspector reaches its percentage cap.
  await page.setViewportSize({ width: 1536, height: 864 });
  await login(page);
  page.on("dialog", (d) => void d.accept());
  const call = (method: string, url: string, body?: unknown) => page.evaluate(async ([method, url, body]) => {
    const csrf = (await (await fetch("/api/v1/bootstrap")).json()).csrf_token;
    const r = await fetch(`/api/v1${url}`, { method, headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
    return r.json();
  }, [method, url, body] as const);
  await openStudio(page, "teams");
  const tag = Date.now().toString(36);
  await page.getByTestId("agentsys-template").selectOption("critic");
  await page.getByTestId("agentsys-create").click();
  await expect(page.getByTestId("agentsys-name")).toHaveValue("Writer and critic");
  await page.getByTestId("agentsys-name").fill(`Team ${tag}`);
  await expect(page.getByTestId("agentsys-save")).toHaveText("saved", { timeout: 10000 });
  // rename from the side list: ✎ shows on hover; Esc cancels, Enter saves, and the open system's title follows
  const item = page.locator('[data-testid="agentsys-item"]', { hasText: `Team ${tag}` });
  const pen = item.getByTestId("agentsys-rename");
  await expect(pen).toBeHidden();
  await item.hover();
  await expect(pen).toBeVisible();
  await pen.click();
  const input = page.getByTestId("agentsys-rename-input");
  await input.fill("not this");
  await input.press("Escape");
  await expect(input).toHaveCount(0);
  await expect(item).toBeVisible();
  await item.locator(".terminals-label").dblclick();
  await input.fill(`Renamed ${tag}`);
  await input.press("Enter");
  await expect(page.locator('[data-testid="agentsys-item"]', { hasText: `Renamed ${tag}` })).toBeVisible();
  await expect(page.getByTestId("agentsys-name")).toHaveValue(`Renamed ${tag}`);
  // an edit of the design afterwards keeps the new name
  await page.locator('[data-testid="agentsys-node"][data-agent="writer"]').click();
  await page.getByTestId("agentsys-agent-role").fill(`Writes ${tag}`);
  await expect(page.getByTestId("agentsys-save")).toHaveText("saved", { timeout: 10000 });
  await page.reload();
  await expect(page.getByTestId("agentsys-name")).toHaveValue(`Renamed ${tag}`);
  // the inspector: drag its splitter, the width is remembered; fold it and show it again
  const insp = page.getByTestId("agentsys-inspector");
  const w0 = (await insp.boundingBox())!.width;
  const bar = page.getByTestId("agentsys-inspector-splitter");
  const bb = (await bar.boundingBox())!;
  await page.mouse.move(bb.x + bb.width / 2, bb.y + 20);
  await page.mouse.down();
  await page.mouse.move(bb.x + bb.width / 2 - 120, bb.y + 20, { steps: 6 });
  await page.mouse.up();
  await expect.poll(async () => Math.round((await insp.boundingBox())!.width)).toBeGreaterThan(w0 + 80);
  const w1 = (await insp.boundingBox())!.width;
  await page.reload();
  await expect.poll(async () => Math.round((await page.getByTestId("agentsys-inspector").boundingBox())!.width)).toBe(Math.round(w1));
  await bar.hover();
  await page.getByTestId("agentsys-inspector-splitter-fold").click();
  await expect(page.getByTestId("agentsys-inspector")).toHaveCount(0);
  await page.getByTestId("agentsys-inspector-splitter-fold").click();
  await expect(page.getByTestId("agentsys-inspector")).toBeVisible();
  // a new skill of the app's own, ticked for the writer at once and offered to the critic too
  await page.locator('[data-testid="agentsys-node"][data-agent="writer"]').click();
  await page.getByTestId("agentsys-new-skill").click();
  await page.getByTestId("agentsys-new-skill-name").fill(`style ${tag}`);
  await expect(page.getByTestId("agentsys-new-skill-name")).toHaveValue(`style-${tag}`);
  await page.getByTestId("agentsys-new-skill-description").fill("How the team writes");
  await page.getByTestId("agentsys-new-skill-instructions").fill("Short sentences.");
  await page.getByTestId("agentsys-new-skill-create").click();
  const mine = page.locator(`[data-testid="agentsys-skill"][data-skill="style-${tag}"]`);
  await expect(mine).toBeChecked();
  await expect(page.getByTestId("agentsys-skills")).toContainText("app skill");
  await expect(page.getByTestId("agentsys-save")).toHaveText("saved", { timeout: 10000 });
  await page.locator('[data-testid="agentsys-node"][data-agent="critic"]').click();
  await expect(mine).not.toBeChecked();
  await page.locator('[data-testid="agentsys-node"][data-agent="writer"]').click();
  await expect(mine).toBeChecked();
  // edit its SKILL.md; a newer version on disk is not overwritten
  await page.locator(".agentsys-skill-row", { has: mine }).hover();
  await page.locator(`[data-testid="agentsys-skill-edit"][data-skill="style-${tag}"]`).click();
  const text = page.getByTestId("agentsys-skill-text");
  await expect(text).toHaveValue(/Short sentences\./);
  await text.fill((await text.inputValue()).replace("Short sentences.", "Short sentences, active voice."));
  await page.getByTestId("agentsys-skill-save").click();
  await expect(page.getByTestId("agentsys-skill-saved")).toBeVisible();
  const opts = await call("GET", "/agent-systems-options") as { skills: { name: string; path: string }[] };
  const path = opts.skills.find((x) => x.name === `style-${tag}`)!.path;
  const f = await call("GET", `/agent-system-skills/file?path=${encodeURIComponent(path)}`) as { text: string; sha256: string };
  expect(f.text).toContain("active voice");
  await call("PUT", "/agent-system-skills/file", { path, text: f.text + "\nFrom elsewhere.\n", base_sha256: f.sha256 });
  await text.fill(f.text + "\nFrom here.\n");
  await page.getByTestId("agentsys-skill-save").click();
  await expect(page.getByTestId("agentsys-skill-error")).toContainText("changed on disk");
  await page.getByTestId("agentsys-skill-reload").click();
  await expect(text).toHaveValue(/From elsewhere\./);
  // the run list folds too
  await page.getByTestId("agentsys-tab-runs").click();
  await expect(page.getByTestId("agentsys-run-list")).toBeVisible();
  await page.getByTestId("agentsys-runlist-splitter").hover();
  await page.getByTestId("agentsys-runlist-splitter-fold").click();
  await expect(page.getByTestId("agentsys-run-list")).toHaveCount(0);
  await page.getByTestId("agentsys-runlist-splitter-fold").click();
  await expect(page.getByTestId("agentsys-run-list")).toBeVisible();
  await page.getByTestId("agentsys-tab-design").click();
  await page.getByTestId("agentsys-graph").click({ position: { x: 5, y: 5 } });
  await page.getByTestId("agentsys-delete").click();
  await expect(page.locator('[data-testid="agentsys-item"]', { hasText: tag })).toHaveCount(0);
});

test("Studio Teams: an agent's reference folders list their skills for that agent only, unticked", async ({ page }) => {
  await login(page);
  page.on("dialog", (d) => void d.accept());
  const tag = Date.now().toString(36);
  const ref = fs.mkdtempSync(path.join(path.dirname(workspaceDir()), "ref-"));
  for (const [dir, name] of [[path.join(ref, ".claude", "skills", "bench"), `refbench-${tag}`], [path.join(ref, "loose"), `refloose-${tag}`]]) {
    fs.mkdirSync(dir, { recursive: true });
    fs.writeFileSync(path.join(dir, "SKILL.md"), `---\nname: ${name}\ndescription: the ${name} skill\n---\nbody\n`);
  }
  await openStudio(page, "teams");
  await page.getByTestId("agentsys-template").selectOption("critic");
  await page.getByTestId("agentsys-create").click();
  await page.getByTestId("agentsys-name").fill(`Refs ${tag}`);
  await page.locator('[data-testid="agentsys-node"][data-agent="writer"]').click();
  // a folder that is not there is refused; a relative path too
  await page.getByTestId("agentsys-ref-input").fill(path.join(ref, "missing"));
  await page.getByTestId("agentsys-ref-add").click();
  await expect(page.getByTestId("agentsys-ref-error")).toContainText("not a folder on this server");
  await page.getByTestId("agentsys-ref-input").fill("relative/dir");
  await page.getByTestId("agentsys-ref-add").click();
  await expect(page.getByTestId("agentsys-ref-error")).toContainText("absolute path");
  await page.getByTestId("agentsys-ref-input").fill(ref);
  await page.getByTestId("agentsys-ref-input").press("Enter");
  await expect(page.locator(`[data-testid="agentsys-ref"][data-folder="${ref}"]`)).toContainText("2 skills");
  const bench = page.locator(`[data-testid="agentsys-skill"][data-skill="refbench-${tag}"]`);
  const loose = page.locator(`[data-testid="agentsys-skill"][data-skill="refloose-${tag}"]`);
  // listed, unticked, marked with their folder; the count of skills given is unchanged
  await expect(bench).not.toBeChecked();
  await expect(loose).not.toBeChecked();
  await expect(page.getByTestId("agentsys-skills")).toContainText("reference:");
  await expect(page.getByTestId("agentsys-agent-form")).toContainText("Skills (0 given)");
  await bench.check();
  await expect(page.getByTestId("agentsys-agent-form")).toContainText("Skills (1 given)");
  await expect(page.getByTestId("agentsys-save")).toHaveText("saved", { timeout: 10000 });
  // the critic's list does not have them
  await page.locator('[data-testid="agentsys-node"][data-agent="critic"]').click();
  await expect(bench).toHaveCount(0);
  await expect(page.getByTestId("agentsys-ref")).toHaveCount(0);
  // saved: after a reload the writer still has the folder and the ticked skill
  await page.reload();
  await page.locator('[data-testid="agentsys-node"][data-agent="writer"]').click();
  await expect(bench).toBeChecked();
  await expect(loose).not.toBeChecked();
  // removing the folder removes its skills from the list and from the agent
  await page.getByTestId("agentsys-ref-remove").click();
  await expect(page.getByTestId("agentsys-ref")).toHaveCount(0);
  await expect(bench).toHaveCount(0);
  await expect(page.getByTestId("agentsys-agent-form")).toContainText("Skills (0 given)");
  await expect(page.getByTestId("agentsys-save")).toHaveText("saved", { timeout: 10000 });
  await page.getByTestId("agentsys-graph").click({ position: { x: 5, y: 5 } });
  await page.getByTestId("agentsys-delete").click();
  await expect(page.locator('[data-testid="agentsys-item"]', { hasText: tag })).toHaveCount(0);
  fs.rmSync(ref, { recursive: true, force: true });
});

test("Studio Teams: an agent's skill folders give their skills ticked, and its AGENTS.md files are chosen", async ({ page }) => {
  await login(page);
  page.on("dialog", (d) => void d.accept());
  const tag = Date.now().toString(36);
  const sf = fs.mkdtempSync("/tmp/waw-e2e-sf-");
  for (const name of [`sfa-${tag}`, `sfb-${tag}`]) {
    fs.mkdirSync(path.join(sf, ".claude", "skills", name), { recursive: true });
    fs.writeFileSync(path.join(sf, ".claude", "skills", name, "SKILL.md"), `---\nname: ${name}\ndescription: the ${name} skill\n---\nbody\n`);
  }
  fs.writeFileSync(path.join(sf, "AGENTS.md"), "Skill folder rules\n");
  await openStudio(page, "teams");
  await page.getByTestId("agentsys-template").selectOption("critic");
  await page.getByTestId("agentsys-create").click();
  await page.getByTestId("agentsys-name").fill(`Skill folders ${tag}`);
  await page.locator('[data-testid="agentsys-node"][data-agent="writer"]').click();
  const form = page.getByTestId("agentsys-agent-form");
  await page.getByTestId("agentsys-skillfolder-input").fill(path.join(sf, "missing"));
  await page.getByTestId("agentsys-skillfolder-add").click();
  await expect(page.getByTestId("agentsys-skillfolder-error")).toContainText("not a folder on this server");
  await page.getByTestId("agentsys-skillfolder-input").fill(sf);
  await page.getByTestId("agentsys-skillfolder-input").press("Enter");
  await expect(page.locator(`[data-testid="agentsys-skillfolder"][data-folder="${sf}"]`)).toContainText("2 skills");
  // its skills are listed and ticked
  const a = page.locator(`[data-testid="agentsys-skill"][data-skill="sfa-${tag}"]`);
  const b = page.locator(`[data-testid="agentsys-skill"][data-skill="sfb-${tag}"]`);
  await expect(a).toBeChecked();
  await expect(b).toBeChecked();
  await expect(page.getByTestId("agentsys-skills")).toContainText("skill folder:");
  await expect(form).toContainText("Skills (2 given)");
  await b.uncheck();
  await expect(form).toContainText("Skills (1 given)");
  // AGENTS.md: the global one ticked by default, the skill folder's unticked
  const md = page.getByTestId("agentsys-agents-md");
  const global = md.locator('[data-testid="agentsys-agents-md-file"]').first();
  const mine = md.locator(`[data-testid="agentsys-agents-md-file"][data-path="${path.join(sf, "AGENTS.md")}"]`);
  await expect(global).toBeChecked();
  await expect(mine).not.toBeChecked();
  await expect(form).toContainText("AGENTS.md (1 given, default)");
  await mine.check();
  await global.uncheck();
  await expect(form).toContainText("AGENTS.md (1 given)");
  await expect(page.getByTestId("agentsys-save")).toHaveText("saved", { timeout: 10000 });
  await page.reload();
  await page.locator('[data-testid="agentsys-node"][data-agent="writer"]').click();
  await expect(a).toBeChecked();
  await expect(b).not.toBeChecked();
  await expect(mine).toBeChecked();
  await expect(global).not.toBeChecked();
  // the critic has neither
  await page.locator('[data-testid="agentsys-node"][data-agent="critic"]').click();
  await expect(a).toHaveCount(0);
  await expect(page.getByTestId("agentsys-agents-md").locator('[data-testid="agentsys-agents-md-file"]').first()).toBeChecked();
  // back to the default; removing the folder removes its skills
  await page.locator('[data-testid="agentsys-node"][data-agent="writer"]').click();
  await page.getByTestId("agentsys-agents-md-reset").click();
  await expect(form).toContainText("AGENTS.md (1 given, default)");
  await page.getByTestId("agentsys-skillfolder-remove").click();
  await expect(a).toHaveCount(0);
  await expect(form).toContainText("Skills (0 given)");
  await expect(page.getByTestId("agentsys-save")).toHaveText("saved", { timeout: 10000 });
  await page.getByTestId("agentsys-graph").click({ position: { x: 5, y: 5 } });
  await page.getByTestId("agentsys-delete").click();
  await expect(page.locator('[data-testid="agentsys-item"]', { hasText: tag })).toHaveCount(0);
  fs.rmSync(sf, { recursive: true, force: true });
});

test("Studio Teams: browse for an agent's skill folder, a single SKILL.md and an AGENTS.md file", async ({ page }) => {
  await login(page);
  page.on("dialog", (d) => void d.accept());
  const tag = Date.now().toString(36);
  const root = fs.mkdtempSync("/tmp/waw-e2e-browse-");
  fs.mkdirSync(path.join(root, "kit", ".claude", "skills", `kitted-${tag}`), { recursive: true });
  fs.writeFileSync(path.join(root, "kit", ".claude", "skills", `kitted-${tag}`, "SKILL.md"), `---\nname: kitted-${tag}\ndescription: from the kit\n---\nbody\n`);
  fs.mkdirSync(path.join(root, "solo"));
  fs.writeFileSync(path.join(root, "solo", "SKILL.md"), `---\nname: solo-${tag}\ndescription: one skill\n---\nbody\n`);
  fs.writeFileSync(path.join(root, "solo", "notes.txt"), "x");
  fs.writeFileSync(path.join(root, "RULES.md"), "Browsed rules\n");
  await openStudio(page, "teams");
  await page.getByTestId("agentsys-template").selectOption("critic");
  await page.getByTestId("agentsys-create").click();
  await page.getByTestId("agentsys-name").fill(`Browse ${tag}`);
  await page.locator('[data-testid="agentsys-node"][data-agent="writer"]').click();
  const form = page.getByTestId("agentsys-agent-form");
  const picker = page.getByTestId("folder-picker");
  // a skill folder: open it, then add it
  await page.getByTestId("agentsys-skillfolder-browse").click();
  await page.getByTestId("folder-picker-path").fill(root);
  await page.getByTestId("folder-picker-path").press("Enter");
  await picker.locator('[data-testid="folder-picker-entry"][data-name="kit"]').click();
  await page.getByTestId("folder-picker-choose").click();
  await expect(picker).toHaveCount(0);
  await expect(page.locator(`[data-testid="agentsys-skillfolder"][data-folder="${path.join(root, "kit")}"]`)).toContainText("1 skill");
  await expect(page.locator(`[data-testid="agentsys-skill"][data-skill="kitted-${tag}"]`)).toBeChecked();
  // a single SKILL.md: only SKILL.md files are listed, and one must be clicked
  await page.getByTestId("agentsys-pick-skill").click();
  await page.getByTestId("folder-picker-path").fill(path.join(root, "solo"));
  await page.getByTestId("folder-picker-path").press("Enter");
  await expect(picker.locator('[data-testid="folder-picker-file"]')).toHaveCount(1);
  await expect(page.getByTestId("folder-picker-choose")).toBeDisabled();
  await picker.locator('[data-testid="folder-picker-file"][data-name="SKILL.md"]').click();
  await expect(page.getByTestId("folder-picker-selected")).toContainText(path.join(root, "solo", "SKILL.md"));
  await page.getByTestId("folder-picker-choose").click();
  const solo = page.locator(`[data-testid="agentsys-skill"][data-skill="solo-${tag}"]`);
  await expect(solo).toBeChecked();
  await expect(page.getByTestId("agentsys-skills")).toContainText("file: ");
  await expect(form).toContainText("Skills (2 given)");
  // an AGENTS.md file: any Markdown file of the folder
  await page.getByTestId("agentsys-agents-md-browse").click();
  await page.getByTestId("folder-picker-path").fill(root);
  await page.getByTestId("folder-picker-path").press("Enter");
  await picker.locator('[data-testid="folder-picker-file"][data-name="RULES.md"]').dblclick();
  await expect(picker).toHaveCount(0);
  await expect(page.locator(`[data-testid="agentsys-agents-md-file"][data-path="${path.join(root, "RULES.md")}"]`)).toBeChecked();
  // (and the option that sends an answer given alone back once, to delegate: ⇉ on its node)
  await page.getByTestId("agentsys-agent-must-delegate").check();
  await expect(page.locator('[data-testid="agentsys-node"][data-agent="writer"]')).toContainText("⇉");
  await expect(page.getByTestId("agentsys-save")).toHaveText("saved", { timeout: 10000 });
  await page.reload();
  await page.locator('[data-testid="agentsys-node"][data-agent="writer"]').click();
  await expect(solo).toBeChecked();
  await expect(page.locator(`[data-testid="agentsys-agents-md-file"][data-path="${path.join(root, "RULES.md")}"]`)).toBeChecked();
  await expect(page.getByTestId("agentsys-agent-must-delegate")).toBeChecked();
  await page.getByTestId("agentsys-graph").click({ position: { x: 5, y: 5 } });
  await page.getByTestId("agentsys-delete").click();
  await expect(page.locator('[data-testid="agentsys-item"]', { hasText: tag })).toHaveCount(0);
  fs.rmSync(root, { recursive: true, force: true });
});

test("Chats: choose the AGENTS.md files of a chat in its header", async ({ page }) => {
  await login(page);
  const tag = Date.now().toString(36);
  const root = page.getByTestId("tree-root").first();
  await root.locator(".tree-root").hover();
  await page.getByTestId("tree-chats-root").click();
  await page.getByTestId("chat-first").fill(`AGENTS.md question ${tag}`);
  await page.keyboard.press("Enter");
  const chat = page.getByTestId("chat-view");
  const answers = chat.locator('[data-testid="message-agent"][data-status="completed"]');
  await expect(answers).toHaveCount(1, { timeout: 30000 });
  const chip = chat.getByTestId("agents-md-chip");
  await expect(chip).toHaveText("1 AGENTS.md");
  await chip.click();
  const file = page.getByTestId("agents-md-pop").locator('[data-testid="agents-md-file"]').first();
  await expect(file).toBeChecked();
  await expect(page.getByTestId("agents-md-pop")).toContainText("loaded by the CLI");
  await file.click();  // (saved at once: the box follows once the server has it)
  await expect(chip).toHaveText("0 AGENTS.md ✓");
  await expect(file).not.toBeChecked();
  await page.getByTestId("agents-md-input").fill("relative.md");
  await page.getByTestId("agents-md-add").click();
  await expect(page.getByTestId("agents-md-error")).toContainText("absolute path");
  await page.getByTestId("agents-md-input").fill("/nonexistent/AGENTS.md");
  await page.getByTestId("agents-md-add").click();
  await expect(page.getByTestId("agents-md-error")).toContainText("does not exist");
  await expect(chip).toHaveText("0 AGENTS.md ✓");
  // the next turn goes without them
  await page.getByTestId("chat-input").fill("And now?");
  await page.getByTestId("chat-send").click();
  await expect(answers).toHaveCount(2, { timeout: 30000 });
  // kept for this chat; "default" goes back to what the CLI loads
  await page.reload();
  await expect(page.getByTestId("chat-view").getByTestId("agents-md-chip")).toHaveText("0 AGENTS.md ✓");
  await page.getByTestId("chat-view").getByTestId("agents-md-chip").click();
  await page.getByTestId("agents-md-reset").click();
  await expect(page.getByTestId("chat-view").getByTestId("agents-md-chip")).toHaveText("1 AGENTS.md");
});

test("Chats: choose the skills of a chat in its header", async ({ page }) => {
  const tag = Date.now().toString(36);
  const dir = path.join(workspaceDir(), ".claude", "skills", `e2e-chat-skill-${tag}`);
  fs.mkdirSync(dir, { recursive: true });
  const file = path.join(dir, "SKILL.md");
  fs.writeFileSync(file, `---\nname: e2e-chat-skill-${tag}\ndescription: only for this test\n---\nbody\n`);
  try {
    await login(page);
    const root = page.getByTestId("tree-root").first();
    await root.locator(".tree-root").hover();
    await page.getByTestId("tree-chats-root").click();
    await page.getByTestId("chat-first").fill(`Skills question ${tag}`);
    await page.keyboard.press("Enter");
    const chat = page.getByTestId("chat-view");
    await expect(chat.locator('[data-testid="message-agent"][data-status="completed"]')).toHaveCount(1, { timeout: 30000 });
    const chip = chat.getByTestId("skills-chip");
    await expect(chip).toHaveText(/^\d+ skills?$/);
    const n = Number((await chip.textContent())!.split(" ")[0]);
    await chip.click();
    const box = page.getByTestId("skills-list").locator(`[data-testid="skills-item"][data-path="${file}"]`);
    await expect(box).toBeChecked();  // of the chat's own folder: ticked by default
    await box.click();  // (saved at once)
    await expect(chip).toHaveText(`${n - 1} skill${n - 1 === 1 ? "" : "s"} ✓`);
    await expect(box).not.toBeChecked();
    // kept for this chat; "default" goes back to its own folders' skills
    await page.reload();
    const again = page.getByTestId("chat-view").getByTestId("skills-chip");
    await expect(again).toHaveText(`${n - 1} skill${n - 1 === 1 ? "" : "s"} ✓`);
    await again.click();
    await page.getByTestId("skills-reset").click();
    await expect(again).toHaveText(`${n} skill${n === 1 ? "" : "s"}`);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test("Studio Teams: a folder chat answered by an agent system, its follow-up goes to the same team, open the run", async ({ page }) => {
  const errs: string[] = [];
  page.on("pageerror", (e) => errs.push(String(e)));
  await login(page);
  const tag = Date.now().toString(36);
  const call = (method: string, url: string, body?: unknown) => page.evaluate(async ([method, url, body]) => {
    const csrf = (await (await fetch("/api/v1/bootstrap")).json()).csrf_token;
    const r = await fetch(`/api/v1${url}`, { method, headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
    return r.json();
  }, [method, url, body] as const);
  const team = await call("POST", "/agent-systems", { template: "critic", name: `Chat team ${tag}` });
  try {
    const root = page.getByTestId("tree-root").first();
    await root.locator(".tree-root").hover();
    await page.getByTestId("tree-chats-root").click();
    const start = page.getByTestId("chat-new-page");
    await expect(start).toBeVisible();
    await start.getByTestId("model-choice-provider").selectOption({ label: `▣ Chat team ${tag}` });
    await expect(start.getByTestId("model-choice-system")).toContainText("2 agents");
    await page.getByTestId("chat-first").fill(`Team question ${tag}`);
    await page.keyboard.press("Enter");
    const chat = page.getByTestId("chat-view");
    const answers = chat.locator('[data-testid="message-agent"][data-status="completed"]');
    await expect(answers).toHaveCount(1, { timeout: 30000 });
    await expect(answers.first()).toContainText(`Team question ${tag}`);
    await expect(answers.first().getByTestId("msg-agent-system")).toContainText(`Chat team ${tag}`);
    // the next question goes to the same team: the chat's picker keeps showing it, after each answer and a reload
    const picker = chat.getByTestId("model-choice-provider");
    await expect(picker.locator("option:checked")).toHaveText(`▣ Chat team ${tag}`);
    await page.getByTestId("chat-input").fill("And then?");
    await page.getByTestId("chat-send").click();
    await expect(answers).toHaveCount(2, { timeout: 30000 });
    await expect(answers.nth(1).getByTestId("msg-agent-system")).toContainText(`Chat team ${tag}`);
    await expect(picker.locator("option:checked")).toHaveText(`▣ Chat team ${tag}`);
    await page.reload();
    await expect(picker.locator("option:checked")).toHaveText(`▣ Chat team ${tag}`);
    // "default" leaves the team: the default agent answers, and the picker stays there
    await chat.getByTestId("model-choice-reset").click();
    await page.getByTestId("chat-input").fill("Alone now?");
    await page.getByTestId("chat-send").click();
    await expect(answers).toHaveCount(3, { timeout: 30000 });
    await expect(answers.nth(2).getByTestId("msg-agent-system")).toHaveCount(0);
    await expect(chat.getByTestId("model-choice-system")).toHaveCount(0);
    // Open the follow-up run in Studio, with the writer's turn and the critic's review.
    await answers.nth(1).getByTestId("msg-open-run").click();
    await expect(page.getByTestId("as-section")).toHaveValue("teams");
    await expect(page.getByTestId("agentsys-name")).toHaveValue(`Chat team ${tag}`);
    await expect(page.getByTestId("agentsys-run-status")).toHaveText("completed");
    await expect(page.getByTestId("agentsys-run-discussion")).toContainText("goes on with the agents' sessions");
    await expect(page.getByTestId("agentsys-step")).toHaveCount(2);
    await expect(page.locator('[data-testid="agentsys-run-item"]')).toHaveCount(2);
    await expect(page.locator('[data-testid="agentsys-run-item"]').first()).toContainText("And then?");
  } finally {
    await call("DELETE", `/agent-systems/${team.id}`);
  }
  expect(errs).toEqual([]);
});

test("Studio Teams: a Local files chat answered by an agent system, its agents work in the chat's folder", async ({ page }) => {
  const errs: string[] = [];
  page.on("pageerror", (e) => errs.push(String(e)));
  await login(page);
  const tag = Date.now().toString(36);
  const call = (method: string, url: string, body?: unknown) => page.evaluate(async ([method, url, body]) => {
    const csrf = (await (await fetch("/api/v1/bootstrap")).json()).csrf_token;
    const r = await fetch(`/api/v1${url}`, { method, headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
    return r.json();
  }, [method, url, body] as const);
  const team = await call("POST", "/agent-systems", { template: "blank", name: `Local team ${tag}` });
  const dir = path.join(path.dirname(workspaceDir()), `localteam-${tag}`);
  fs.mkdirSync(dir, { recursive: true });
  try {
    await page.getByTestId("activity-local").click();
    await page.getByTestId("local-open-folder").click();
    await page.getByTestId("folder-picker-path").fill(dir);
    await page.getByTestId("folder-picker-path").press("Enter");
    await expect(page.getByTestId("folder-picker-selected")).toContainText(dir);
    await page.getByTestId("folder-picker-choose").click();
    const root = page.locator(`[data-testid="local-root"][data-path="${dir}"]`);
    await root.hover();
    await root.getByTestId("local-chat-root").click();
    const start = page.getByTestId("local-chat-new");
    await expect(start).toContainText(dir);
    await start.getByTestId("model-choice-provider").selectOption({ label: `▣ Local team ${tag}` });
    await expect(start.getByTestId("model-choice-system")).toContainText("1 agent ·");
    await page.getByTestId("local-chat-first").fill("[[write:team-note.txt:::written by the team]]");
    await page.getByTestId("local-chat-send").click();
    const answers = page.locator('[data-testid="local-chat"] [data-testid="message-agent"][data-status="completed"]');
    await expect(answers).toHaveCount(1, { timeout: 30000 });
    await expect(answers.first().getByTestId("msg-agent-system")).toContainText(`Local team ${tag}`);
    expect(fs.readFileSync(path.join(dir, "team-note.txt"), "utf-8")).toBe("written by the team");  // in the chat's folder
    // the follow-up goes to the same team, still shown in the chat's picker
    await expect(page.getByTestId("local-chat").getByTestId("model-choice-provider").locator("option:checked")).toHaveText(`▣ Local team ${tag}`);
    await page.getByTestId("chat-input").fill("And then?");
    await page.getByTestId("chat-send").click();
    await expect(answers).toHaveCount(2, { timeout: 30000 });
    await expect(answers.nth(1).getByTestId("msg-agent-system")).toContainText(`Local team ${tag}`);
  } finally {
    await call("DELETE", `/agent-systems/${team.id}`);
    fs.rmSync(dir, { recursive: true, force: true });
  }
  expect(errs).toEqual([]);
});

test("Workflows: add a template, see the loop on the canvas, edit and validate, run a fixture step by step, export", async ({ page }) => {
  const errs: string[] = [];
  page.on("pageerror", (e) => errs.push(String(e)));
  page.on("dialog", (d) => void d.accept());
  await login(page);
  const call = (method: string, url: string, body?: unknown) => page.evaluate(async ([method, url, body]) => {
    const csrf = (await (await fetch("/api/v1/bootstrap")).json()).csrf_token;
    const r = await fetch(`/api/v1${url}`, { method, headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
    return r.json();
  }, [method, url, body] as const);
  try {
    await openStudio(page, "workflows");
    await page.getByTestId("wf-template").selectOption("kernel-performance-optimization");
    await page.getByTestId("wf-install").click();
    const view = page.getByTestId("wf-view");
    await expect(view.getByTestId("wf-title")).toHaveText("kernel-performance-optimization");
    // revision 4 on reference@4: the loop container, its eight nodes and the end node; layout is not part of the definition
    await expect(view.getByTestId("wf-node")).toHaveCount(10);
    await expect(view.locator('[data-testid="wf-edge"][data-edge="optimization_loop.validate:rejected"]')).toContainText("↻ rejected");
    await expect(view.locator('[data-testid="wf-edge"][data-edge="optimization_loop.wait_merge:head_changed"]')).toContainText("↻ head_changed");
    await expect(view.locator('[data-testid="wf-exit"][data-edge="optimization_loop.wait_merge:timeout"]')).toHaveText("⇥ timeout → exit merge_timeout");
    // loop inspector
    await view.locator('[data-testid="wf-node"][data-node="optimization_loop"] > rect').click({ position: { x: 60, y: 12 } });
    await expect(page.getByTestId("wf-loop-form")).toBeVisible();
    await expect(page.getByTestId("wf-loop-max")).toHaveValue("4");
    await expect(page.getByTestId("wf-loop-carry").locator("input:checked")).toHaveCount(9);
    // wait inspector
    await view.locator('[data-testid="wf-node"][data-node="optimization_loop.wait_merge"] rect').click();
    await expect(page.getByTestId("wf-wait-form")).toBeVisible();
    await expect(page.getByTestId("wf-wait-timeout")).toHaveValue("86400");
    // an agent's route to nothing: the error points at the node and the edge, Save is refused
    await view.locator('[data-testid="wf-node"][data-node="optimization_loop.experiment"] rect').click();
    await expect(page.getByTestId("wf-role-id")).toHaveText("perf.implement");
    await expect(page.getByTestId("wf-skill")).toHaveValue("perf.implement@1");
    await page.locator('[data-testid="wf-route"][data-outcome="candidate"] [data-testid="wf-route-target"]').selectOption("");
    await expect(page.getByTestId("wf-problem").first()).toContainText("nodes.optimization_loop.nodes.experiment.next.candidate");
    await expect(view.locator('[data-testid="wf-node"][data-node="optimization_loop.experiment"]')).toHaveClass(/bad/);
    await expect(page.getByTestId("wf-save")).toBeDisabled();
    await page.getByTestId("wf-discard").click();
    await expect(page.getByTestId("wf-problems")).toHaveCount(0);
    // a fixture run without autopilot: it waits for the merge; merging the fake PRs completes it
    await page.getByTestId("wf-tab-runs").click();
    await page.getByTestId("wf-autopilot").uncheck();
    await page.locator('[data-testid="wf-start-fixture"][data-fixture="perf4"]').click();
    const run = page.getByTestId("wf-run");
    await expect(run.getByTestId("wf-badge")).toContainText("synthetic data");
    await expect(run.getByTestId("wf-run-release")).toContainText("reference@4");
    await expect(run.getByTestId("wf-run-status")).toHaveText("waiting", { timeout: 20_000 });
    await expect(run.getByTestId("wf-run-node")).toHaveText("optimization_loop › wait_merge");
    await expect(run.getByTestId("wf-run-wait")).toContainText("pull_request.state_changed");
    await page.getByTestId("wf-fx-merge").click();
    await expect(run.getByTestId("wf-run-iteration")).toContainText("2 of at most 4", { timeout: 20_000 });
    await expect(run.getByTestId("wf-run-status")).toHaveText("waiting");
    await page.getByTestId("wf-fx-merge").click();
    await expect(run.getByTestId("wf-run-status")).toHaveText("completed", { timeout: 20_000 });
    await expect(run.getByTestId("wf-run-exit")).toHaveText("target_met");
    await expect(run.getByTestId("wf-iteration")).toHaveCount(3);
    await expect(run.locator('[data-testid="wf-transition"][data-kind="repeat"]')).toHaveCount(1);
    await expect(run.getByTestId("wf-artifacts")).toContainText("opt-2");
    await expect(run.getByTestId("wf-intents")).toContainText("optimization_pr");
    await expect(run.getByTestId("wf-invocations")).toContainText("perf.implement");
    await expect(run.getByTestId("wf-output")).toContainText("\"reductionVsInitialPct\"");
    // export: the portable project, the definition as it was imported and the layout apart
    await page.getByTestId("wf-tab-design").click();
    await page.getByTestId("wf-more").click();
    const dl = page.waitForEvent("download");
    await page.getByTestId("wf-export").click();
    const file = await (await dl).path();
    const project = JSON.parse(fs.readFileSync(file!, "utf-8"));
    expect(project["workflow.json"].id).toBe("kernel-performance-optimization");
    expect(project["workflow.json"].revision).toBe(4);
    expect(project["workflow.json"].nodes.optimization_loop.maxIterations).toBe(4);
    expect([project["layout.json"].workflow, project["layout.json"].revision]).toEqual(["kernel-performance-optimization", 4]);
    expect(project["layout.json"].nodes).toHaveProperty(["optimization_loop.wait_merge"]);
  } finally {
    await call("DELETE", "/workflows/kernel-performance-optimization");
  }
  expect(errs).toEqual([]);
});

test("To-do list: a new thing of Repo Insights added from its NEW badge, followed up (assignee, due date, status, notes), discussed, and back to its summary", async ({ page }) => {
  await login(page);
  // The initial badge lookup can still be in flight when Add finishes.
  let release!: () => void;
  const gate = new Promise<void>((resolve) => { release = resolve; });
  const initial = page.waitForRequest("**/api/v1/todos/names?*");
  await page.route("**/api/v1/todos/names?*", async (route) => {
    await gate;
    await route.fulfill({ json: { names: {} } });
  }, { times: 1 });
  await page.getByTestId("activity-insights").click();
  await page.locator('[data-testid="insights-repo"][data-repo="pytorch/pytorch"]').click();
  await page.getByTestId("insights-tab-daily").click();
  await page.locator('[data-testid="insights-day"][data-day="2026-11-10"]').click();
  const dayView = page.getByTestId("insights-file-view");
  const add = dayView.locator('.waw-todo-add[data-todo-name="ring buffer api"]').first();
  await expect(add).toHaveAttribute("data-label", "＋ To-do");
  try {
    await initial;
    await add.click();
    await expect(add).toHaveAttribute("data-label", "✓ To-do");
    const stale = page.waitForResponse("**/api/v1/todos/names?*");
    release();
    await stale;
    const listed = (await (await page.request.get("/api/v1/todos")).json()).todos as { title: string; context: string }[];
    expect(listed.map((t) => t.title)).toEqual(["Ring buffer API"]);
    expect(listed[0].context).toContain("a new API");
    // its ✓ To-do opens it in the To-do list
    await add.click();
    await expect(page.getByTestId("todo-view")).toBeVisible();
    const detail = page.getByTestId("todo-detail");
    await expect(detail.getByTestId("todo-title")).toHaveValue("Ring buffer API");
    await expect(detail.getByTestId("todo-context")).toContainText("a new API");
    const defaultDue = await page.evaluate(() => {
      const d = new Date();
      return new Date(Date.UTC(d.getFullYear(), d.getMonth(), d.getDate() + 7)).toISOString().slice(0, 10);
    });
    await expect(detail.getByTestId("todo-due-input")).toHaveValue(defaultDue);
    await detail.getByTestId("todo-assignee").fill("octocat");
    await detail.getByTestId("todo-assignee-save").click();
    await expect(page.locator('[data-testid="todo-item"]').first()).toContainText("octocat");
    await detail.getByTestId("todo-due-input").fill("2020-01-01");
    await expect(detail.getByTestId("todo-overdue")).toBeVisible();
    await expect(page.getByTestId("activity-todos-badge")).toHaveText("1");
    await detail.getByTestId("todo-status-doing").click();
    await expect(page.locator('[data-testid="todo-item"]').first()).toHaveAttribute("data-status", "doing");
    await detail.getByTestId("todo-notes").fill("Asked the team");
    await detail.getByTestId("todo-title").click();
    await expect.poll(async () => (await (await page.request.get("/api/v1/todos")).json()).todos[0].notes).toBe("Asked the team");
    // the sidebar filters it by its assignee
    await page.locator('[data-testid="todo-filter-assignee"][data-value="-"]').click();
    await expect(page.getByTestId("todo-item")).toHaveCount(0);
    await page.locator('[data-testid="todo-filter-assignee"][data-value="octocat"]').click();
    await expect(page.getByTestId("todo-item")).toHaveCount(1);
    // the agent discusses it with its summary as material
    await detail.getByTestId("todo-ask").click();
    await expect(page.locator('[data-testid="message-agent"][data-status="completed"]')).toContainText("echo: Help me follow up on “Ring buffer API”", { timeout: 20000 });
    // done: the badge stops counting it; back to where it was seen
    await detail.getByTestId("todo-status-done").click();
    await expect(page.getByTestId("activity-todos-badge")).toHaveCount(0);
    await expect(page.getByTestId("todo-alarm")).toHaveCount(0);
    await detail.getByTestId("todo-source").click();
    await expect(page.getByTestId("insights-file-view")).toContainText("Old day");
    await expect(page.getByTestId("insights-file-view").locator('.waw-todo-add[data-todo-name="ring buffer api"]').first()).toHaveAttribute("data-label", "✓ Done");
  } finally {
    release();
    await page.evaluate(async () => {
      const csrf = (await (await fetch("/api/v1/bootstrap")).json()).csrf_token;
      for (const t of (await (await fetch("/api/v1/todos")).json()).todos as { id: string }[]) {
        await fetch(`/api/v1/todos/${t.id}`, { method: "DELETE", headers: { "X-CSRF-Token": csrf } });
      }
    });
  }
  await page.getByTestId("activity-files").click();
});

async function clearTodos(page: Page) {
  await page.evaluate(async () => {
    const csrf = (await (await fetch("/api/v1/bootstrap")).json()).csrf_token;
    for (const t of (await (await fetch("/api/v1/todos")).json()).todos as { id: string }[]) {
      await fetch(`/api/v1/todos/${t.id}`, { method: "DELETE", headers: { "X-CSRF-Token": csrf } });
    }
  });
}

test("To-do list: new things of reports shown together and of an earlier weekly AI Radar digest, added at once; edits saved before the agent is asked; search, priority, overdue; back to each source", async ({ page }) => {
  expect((await page.request.post("/e2e/todo-sources")).ok()).toBe(true);
  await login(page);
  type T = { id: string; title: string; source_key: string; source_label: string; repo: string; priority: string; notes: string };
  const listed = async () => (await (await page.request.get("/api/v1/todos")).json()).todos as T[];
  try {
    // two Repo Insights reports opened together: each one's new things become to-dos of that report
    await page.getByTestId("activity-insights").click();
    await page.locator('[data-testid="insights-repo"][data-repo="pytorch/pytorch"]').click();
    await page.getByTestId("insights-tab-reports").click();
    for (const id of ["e2e-todo-a", "e2e-todo-b"]) await page.locator(`[data-testid="insights-report"][data-id="${id}"]`).getByTestId("insights-report-pick").check();
    await page.getByTestId("insights-picked-chat").click();
    const together = page.getByTestId("insights-reports-view");
    const partA = together.getByTestId("insights-reports-part").filter({ hasText: "seen in report A" });
    const partB = together.getByTestId("insights-reports-part").filter({ hasText: "seen in report B" });
    await expect(partA.locator(".waw-new-section")).toContainText("Summary: 1 new addition: Tensor maps.");
    await expect(partA.locator(".waw-new-badge[data-new-name]")).toHaveCount(1);
    await expect(partA.locator(".insights-md h2").first()).toHaveText("NEWWhat's new");
    await expect(partB.locator(".waw-new-section")).toContainText("seen in report B");
    await partA.getByTestId("insights-new-all-todo").click();
    await expect(partA.locator('.waw-todo-add[data-todo-name="tensor maps"]')).toHaveAttribute("data-label", "✓ To-do");
    await partB.locator('.waw-todo-add[data-todo-name="graph capture"]').click();
    await expect(partB.locator('.waw-todo-add[data-todo-name="graph capture"]')).toHaveAttribute("data-label", "✓ To-do");
    await expect(partB.getByTestId("insights-new-all-todo")).toBeDisabled();
    let todos = await listed();
    expect(todos.map((t) => [t.title, t.source_key, t.source_label]).sort()).toEqual([
      ["Graph capture", "r:e2e-todo-b", "Report Todo week B"], ["Tensor maps", "r:e2e-todo-a", "Report Todo week A"]]);
    // an earlier weekly digest of AI Radar: all its new things at once
    await page.getByTestId("activity-radar").click();
    await page.getByTestId("radar-nav-digest").click();
    await page.getByTestId("radar-digest-weekly").click();
    await page.locator('[data-testid="radar-digest-item"][data-day="2026-11-02"]').click();
    const weekly = page.locator('[data-testid="radar-digest"][data-kind="weekly"]');
    await expect(weekly).toContainText("Sparse attention");
    await weekly.getByTestId("insights-new-all-todo").click();
    await expect(weekly.locator('.waw-todo-add[data-todo-name="diffusion lms"]')).toHaveAttribute("data-label", "✓ To-do");
    todos = await listed();
    expect(todos.filter((t) => t.repo === "AI Radar").map((t) => [t.title, t.source_key]).sort()).toEqual([
      ["Diffusion LMs", "w:2026-11-02"], ["Sparse attention", "w:2026-11-02"]]);
    // read marks of the weekly digest
    await weekly.locator('.waw-new-badge[data-new-name="sparse attention"]').click();
    await expect(weekly.getByTestId("insights-new-unread")).toHaveText("🆕 1 of 2 unread");

    // the list filtered to Repo Insights only: a Radar to-do opened from its badge is still shown (the filter gives way)
    await page.getByTestId("activity-todos").click();
    await page.locator('[data-testid="todo-filter-source"][data-value="insights"]').click();
    await expect(page.getByTestId("todo-item")).toHaveCount(2);
    await page.getByTestId("activity-radar").click();
    await weekly.locator('.waw-todo-add[data-todo-name="sparse attention"]').click();
    const detail = page.getByTestId("todo-detail");
    await expect(detail.getByTestId("todo-title")).toHaveValue("Sparse attention");
    await expect(page.locator('[data-testid="todo-filter-source"][data-value=""]')).toHaveClass(/selected/);
    await expect(page.locator('[data-testid="todo-item"].selected')).toContainText("Sparse attention");
    const sparse = todos.find((t) => t.title === "Sparse attention")!;

    // notes typed and "Ask the agent" at once: the agent is asked only once they are saved
    const order: string[] = [];
    await page.route(`**/api/v1/todos/${sparse.id}`, async (route) => {
      if (route.request().method() !== "PATCH") return route.continue();
      await new Promise((r) => setTimeout(r, 700));
      const resp = await route.fetch();
      order.push("saved");
      await route.fulfill({ response: resp });
    });
    page.on("request", (r) => { if (r.url().endsWith("/api/v1/todos/discuss")) order.push("asked"); });
    await detail.getByTestId("todo-notes").fill("Read the paper first");
    await detail.getByTestId("todo-ask").click();
    await expect(page.locator('[data-testid="message-agent"][data-status="completed"]')).toContainText("echo: Help me follow up on “Sparse attention”", { timeout: 20000 });
    expect(order).toEqual(["saved", "asked"]);
    expect((await listed()).find((t) => t.id === sparse.id)!.notes).toBe("Read the paper first");
    await page.unroute(`**/api/v1/todos/${sparse.id}`);
    // the save fails: the agent is not asked, the error says so; once it works, it is
    await page.route(`**/api/v1/todos/${sparse.id}`, (route) => (route.request().method() === "PATCH"
      ? route.fulfill({ status: 500, contentType: "application/json", body: JSON.stringify({ error: { code: "BOOM", message: "disk full" } }) }) : route.continue()));
    order.length = 0;
    await detail.getByTestId("todo-notes").fill("Read the paper first, then ask Ada");
    await detail.getByTestId("todo-ask").click();
    await expect(detail.getByTestId("todo-error")).toContainText("Not saved");
    expect(order).toEqual([]);
    await page.unroute(`**/api/v1/todos/${sparse.id}`);
    await detail.getByTestId("todo-ask").click();
    await expect.poll(() => order).toEqual(["asked"]);
    expect((await listed()).find((t) => t.id === sparse.id)!.notes).toBe("Read the paper first, then ask Ada");
    // another to-do chosen while the notes cannot be saved: this one stays open, with what was typed and why
    const failPatch = (only?: string) => (route: import("@playwright/test").Route) => (route.request().method() === "PATCH" && (!only || (route.request().postData() ?? "").includes(only))
      ? route.fulfill({ status: 500, contentType: "application/json", body: JSON.stringify({ error: { code: "BOOM", message: "disk full" } }) }) : route.continue());
    await page.route(`**/api/v1/todos/${sparse.id}`, failPatch());
    await detail.getByTestId("todo-notes").fill("Read the paper first, then ask Ada (draft)");
    await page.locator('[data-testid="todo-item"]', { hasText: "Diffusion LMs" }).click();
    await expect(detail.getByTestId("todo-error")).toContainText("Not saved");
    await expect(detail).toHaveAttribute("data-id", sparse.id);
    await expect(detail.getByTestId("todo-notes")).toHaveValue("Read the paper first, then ask Ada (draft)");
    await expect(page.locator('[data-testid="todo-item"].selected')).toContainText("Sparse attention");
    // A failed save survives a reload in this tab, without keeping the draft after the retry succeeds.
    await page.reload();
    await expect(detail.getByTestId("todo-notes")).toHaveValue("Read the paper first, then ask Ada (draft)");
    await expect(detail.getByTestId("todo-error")).toContainText("Restored unsaved edits");
    // nor is a new one added meanwhile
    await page.getByTestId("todo-new-title").fill("Not yet");
    await page.getByTestId("todo-new-add").click();
    await expect(detail).toHaveAttribute("data-id", sparse.id);
    expect((await listed()).some((t) => t.title === "Not yet")).toBe(false);
    await page.getByTestId("todo-new-title").fill("");
    await page.unroute(`**/api/v1/todos/${sparse.id}`);
    await page.locator('[data-testid="todo-item"]', { hasText: "Diffusion LMs" }).click();
    await expect(detail.getByTestId("todo-title")).toHaveValue("Diffusion LMs");
    expect((await listed()).find((t) => t.id === sparse.id)!.notes).toBe("Read the paper first, then ask Ada (draft)");
    expect(await page.evaluate((id) => sessionStorage.getItem(`waw.todo.draft.${id}`), sparse.id)).toBeNull();
    await page.locator('[data-testid="todo-item"]', { hasText: "Sparse attention" }).click();
    await expect(detail.getByTestId("todo-notes")).toHaveValue("Read the paper first, then ask Ada (draft)");
    // a change of something else that failed (its priority) does not stop asking the agent afterwards
    await page.route(`**/api/v1/todos/${sparse.id}`, failPatch("priority"));
    await detail.getByTestId("todo-priority-low").click();
    await expect(detail.getByTestId("todo-error")).toContainText("Not saved");
    order.length = 0;
    await detail.getByTestId("todo-ask").click();
    await expect.poll(() => order).toEqual(["asked"]);
    await page.unroute(`**/api/v1/todos/${sparse.id}`);

    // priority, search, order, overdue only
    await detail.getByTestId("todo-priority-high").click();
    await expect(page.locator(`[data-testid="todo-item"][data-id="${sparse.id}"]`)).toHaveAttribute("data-priority", "high");
    await expect(page.getByTestId("todo-item").first()).toHaveAttribute("data-id", sparse.id); // high first
    await page.getByTestId("todo-sort").selectOption("title");
    await expect(page.getByTestId("todo-item").first()).toContainText("Diffusion LMs");
    await page.getByTestId("todo-search").fill("ask ada");
    await expect(page.getByTestId("todo-item")).toHaveCount(1); // found by its notes
    await page.getByTestId("todo-search").fill("report B");
    await expect(page.getByTestId("todo-item")).toHaveCount(1);
    await expect(page.getByTestId("todo-item")).toContainText("Graph capture");
    await page.getByTestId("todo-search").fill("");
    await page.locator('[data-testid="todo-filter-priority"][data-value="low"]').click();
    await expect(page.getByTestId("todo-empty")).toBeVisible();
    await page.getByTestId("todo-clear-filters").click();
    await expect(page.getByTestId("todo-item")).toHaveCount(4);
    await page.locator('[data-testid="todo-item"]', { hasText: "Diffusion LMs" }).click();
    await detail.getByTestId("todo-due-input").fill("2020-01-01");
    await expect(page.getByTestId("activity-todos-badge")).toHaveText("1");
    await page.getByTestId("todo-filter-overdue").click();
    await expect(page.getByTestId("todo-item")).toHaveCount(1);
    await page.getByTestId("todo-filter-overdue").click();
    // a new to-do of your own while the list shows only Done: the list shows it
    await page.locator('[data-testid="todo-filter-status"][data-value="done"]').click();
    await page.getByTestId("todo-new-title").fill("Write the plan");
    await page.getByTestId("todo-new-due").fill("2019-02-01");
    await page.getByTestId("todo-new-add").click();
    await expect(detail.getByTestId("todo-title")).toHaveValue("Write the plan");
    await expect(page.getByTestId("todo-alarm")).toContainText("2 overdue");
    await detail.getByTestId("todo-due-input").fill("2099-02-01");
    await expect(page.getByTestId("todo-alarm")).toContainText("1 overdue");
    await expect(page.locator('[data-testid="todo-item"].selected')).toContainText("Write the plan");
    await expect(page.locator('[data-testid="todo-filter-status"][data-value="active"]')).toHaveClass(/selected/);
    // the overdue badge elsewhere (a small request), not the whole list
    const lists: string[] = [];
    page.on("request", (r) => { if (/\/api\/v1\/todos(\?|$)/.test(r.url()) && r.method() === "GET") lists.push(r.url()); });
    await page.getByTestId("activity-files").click();
    await page.reload();
    await expect(page.getByTestId("activity-todos-badge")).toHaveText("1");
    expect(lists).toEqual([]);

    await page.getByTestId("todo-alarm").click();
    await expect(page.getByTestId("todo-item")).toHaveCount(1);
    await expect(page.getByTestId("todo-item")).toContainText("Diffusion LMs");
    await page.getByTestId("todo-filter-overdue").click();
    // back to where each was seen: the weekly digest (at the new thing), the report
    await page.locator('[data-testid="todo-item"]', { hasText: "Sparse attention" }).click();
    await detail.getByTestId("todo-source").click();
    await expect(page.locator('[data-testid="radar-digest"][data-kind="weekly"][data-day="2026-11-02"]')).toBeVisible();
    await expect(page.locator(".waw-new-focus")).toContainText("Sparse attention");
    await page.getByTestId("activity-todos").click();
    await page.locator('[data-testid="todo-item"]', { hasText: "Graph capture" }).click();
    await detail.getByTestId("todo-source").click();
    await expect(page.getByTestId("insights-report-view").or(page.locator(".insights-report")).first()).toContainText("seen in report B");
    await expect(page.locator(".waw-new-focus")).toContainText("Graph capture");
    // the sources gone: the to-dos say so
    expect((await page.request.delete("/e2e/todo-sources")).ok()).toBe(true);
    await page.getByTestId("activity-todos").click();
    await page.reload();
    await page.locator('[data-testid="todo-item"]', { hasText: "Graph capture" }).click();
    await expect(detail.getByTestId("todo-source-missing")).toBeVisible();
    await expect(detail.getByTestId("todo-source")).toHaveCount(0);
  } finally {
    await clearTodos(page);
    await page.request.delete("/e2e/todo-sources");
  }
  await page.getByTestId("activity-files").click();
});

test("To-do list: the GitHub issue's text is shown and edited before it is published, its assignee is the issue's, one issue at a time; a list that fails to load can be retried", async ({ page }) => {
  await ensureGithubSignIn(page);
  await page.goto("/");
  await page.getByTestId("login-github").click();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  try {
    const r = await page.evaluate(async () => {
      const csrf = (await (await fetch("/api/v1/bootstrap")).json()).csrf_token;
      return (await (await fetch("/api/v1/todos", { method: "POST", headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" },
        body: JSON.stringify({ items: [{ title: "Port the ring buffer", context: "a lock-free queue" }], assignee: "octocat" }) })).json());
    });
    const id = r.added[0].id as string;
    // the list fails to load once: it says so, and Retry loads it
    let failOnce = true;
    await page.route("**/api/v1/todos", (route) => {
      if (route.request().method() === "GET" && failOnce) { failOnce = false; return route.fulfill({ status: 503, contentType: "application/json", body: JSON.stringify({ error: { code: "DOWN", message: "server busy" } }) }); }
      return route.continue();
    });
    await page.getByTestId("activity-todos").click();
    await expect(page.getByTestId("todo-load-error")).toContainText("server busy");
    await page.getByTestId("todo-load-retry").click();
    await expect(page.getByTestId("todo-item")).toHaveCount(1);
    await page.unroute("**/api/v1/todos");
    await page.getByTestId("todo-item").click();
    const detail = page.getByTestId("todo-detail");
    await expect(detail.getByTestId("todo-assignee-hint")).toContainText("In this list only");
    // notes typed just before: the preview has them
    await detail.getByTestId("todo-notes").fill("Needs a benchmark");
    await detail.getByTestId("todo-issue-new").click();
    const form = detail.getByTestId("todo-issue-form");
    await expect(form.getByTestId("todo-issue-body")).toHaveValue(/> a lock-free queue[\s\S]*Needs a benchmark/);
    await expect(form.getByTestId("todo-issue-assignee")).toHaveValue("octocat");
    await form.getByTestId("todo-issue-repo").fill("acme/todos");
    await form.getByTestId("todo-issue-title").fill("Port the ring buffer to XPU");
    await form.getByTestId("todo-issue-body").fill("Edited **text**");
    await form.getByTestId("todo-issue-preview").click();
    await expect(form.getByTestId("todo-issue-preview-text")).toContainText("Edited text");
    await expect(form.getByTestId("todo-issue-preview-text").locator("strong")).toHaveText("text");
    await form.getByTestId("todo-issue-assignee").fill("e2e-user");
    await expect(form.getByTestId("todo-issue-also-local")).not.toBeChecked();
    // created, and meanwhile a second request (another tab) is refused instead of making a second issue
    const before = ((await (await page.request.get("/fake-github/posted")).json()) as { path: string }[]).filter((x) => x.path === "repos/acme/todos/issues").length;
    await form.getByTestId("todo-issue-create").click();
    const second = await page.evaluate(async (tid) => {
      const csrf = (await (await fetch("/api/v1/bootstrap")).json()).csrf_token;
      const res = await fetch(`/api/v1/todos/${tid}/issue`, { method: "POST", headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" }, body: JSON.stringify({ repo: "acme/todos" }) });
      return (await res.json()).error?.code;
    }, id);
    expect(["ISSUE_PENDING", "ISSUE_EXISTS"]).toContain(second);
    await expect(detail.getByTestId("todo-issue-link")).toContainText("acme/todos/issues/");
    const posted = ((await (await page.request.get("/fake-github/posted")).json()) as { path: string; body: { title: string; body: string; assignees?: string[] } }[])
      .filter((x) => x.path === "repos/acme/todos/issues");
    expect(posted.length - before).toBe(1);
    expect(posted[posted.length - 1].body).toEqual({ title: "Port the ring buffer to XPU", body: "Edited **text**", assignees: ["e2e-user"] });
    // the to-do keeps its own assignee
    await expect(detail.getByTestId("todo-assignee")).toHaveValue("octocat");
    await expect(detail.getByTestId("todo-issue-warning")).toHaveCount(0);
  } finally {
    await clearTodos(page);
  }
});

test("To-do list: a GitHub issue whose answer was lost is not made again by itself: checked on GitHub and linked, or made again once confirmed", async ({ page }) => {
  await ensureGithubSignIn(page);
  await page.goto("/");
  await page.getByTestId("login-github").click();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  const run = Date.now().toString(36); // titles of this run (the fake GitHub keeps its issues)
  const lost = `Lost answer ${run}`, never = `Never made ${run}`;
  const posts = async (repo: string, title: string) => ((await (await page.request.get("/fake-github/posted")).json()) as { method: string; path: string; body: { title?: string } }[])
    .filter((x) => x.method === "POST" && x.path === `repos/${repo}/issues` && x.body?.title === title).length;
  try {
    await page.evaluate(async ([lost, never]) => {
      const csrf = (await (await fetch("/api/v1/bootstrap")).json()).csrf_token;
      await fetch("/api/v1/todos", { method: "POST", headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" },
        body: JSON.stringify({ items: [{ title: lost }, { title: never }] }) });
    }, [lost, never]);
    await page.getByTestId("activity-todos").click();
    const detail = page.getByTestId("todo-detail");
    // Even one exact title match must be confirmed before linking.
    await page.locator('[data-testid="todo-item"]', { hasText: lost }).click();
    await detail.getByTestId("todo-issue-new").click();
    await detail.getByTestId("todo-issue-repo").fill("acme/lost");
    await detail.getByTestId("todo-issue-create").click();
    await expect(detail.getByTestId("todo-error")).toContainText("did not answer clearly");
    const panel = detail.getByTestId("todo-issue-uncertain");
    await expect(panel).toContainText(lost);
    await expect(panel).toContainText("acme/lost");
    await expect(detail.getByTestId("todo-issue-new")).toHaveCount(0);
    await expect(detail.getByTestId("todo-issue-form")).toHaveCount(0);
    // checked on GitHub: the issue it made, linked
    await panel.getByTestId("todo-issue-check").click();
    const hit = panel.locator('[data-testid="todo-issue-candidate"][data-match="true"]');
    await expect(hit).toContainText(lost);
    await hit.getByTestId("todo-issue-link-this").click();
    await expect(detail.getByTestId("todo-issue-link")).toContainText("acme/lost/issues/");
    await expect(panel).toHaveCount(0);
    expect(await posts("acme/lost", lost)).toBe(1);

    // not made, its answer lost: still uncertain after a reload; GitHub shows nothing; made again only when confirmed
    await page.locator('[data-testid="todo-item"]', { hasText: never }).click();
    await detail.getByTestId("todo-issue-new").click();
    await detail.getByTestId("todo-issue-repo").fill("acme/lost2");
    await detail.getByTestId("todo-issue-body").fill("Sent once");
    await detail.getByTestId("todo-issue-create").click();
    await expect(detail.getByTestId("todo-issue-uncertain")).toBeVisible();
    await page.reload();
    await page.locator('[data-testid="todo-item"]', { hasText: never }).click();
    await expect(detail.getByTestId("todo-issue-uncertain")).toContainText("acme/lost2");
    await detail.getByTestId("todo-issue-check").click();
    // (issues of earlier runs on this fake GitHub may be listed: none has this title)
    await expect(detail.getByTestId("todo-issue-none").or(detail.getByTestId("todo-issue-candidates"))).toBeVisible();
    await expect(detail.locator('[data-testid="todo-issue-candidate"][data-match="true"]')).toHaveCount(0);
    await detail.getByTestId("todo-issue-again").click();
    await page.getByTestId("confirm-cancel").click();
    await expect(detail.getByTestId("todo-issue-form")).toHaveCount(0);
    await detail.getByTestId("todo-issue-again").click();
    await expect(page.getByTestId("confirm-dialog")).toContainText("second one");
    await page.getByTestId("confirm-ok").click();
    const form = detail.getByTestId("todo-issue-form");
    await expect(form.getByTestId("todo-issue-retry-note")).toBeVisible();
    await expect(form.getByTestId("todo-issue-repo")).toHaveValue("acme/lost2");
    await expect(form.getByTestId("todo-issue-body")).toHaveValue("Sent once"); // what was sent then
    await form.getByTestId("todo-issue-reset").click();
    await expect(form.getByTestId("todo-issue-body")).toHaveValue(`${never}\n\n_Due ${await detail.getByTestId("todo-due-input").inputValue()}._`);
    await expect(form.getByTestId("todo-issue-create")).toHaveText("Create it again");
    await form.getByTestId("todo-issue-create").click();
    await expect(detail.getByTestId("todo-issue-link")).toContainText("acme/lost2/issues/");
    expect(await posts("acme/lost2", never)).toBe(2);
  } finally {
    await clearTodos(page);
  }
});

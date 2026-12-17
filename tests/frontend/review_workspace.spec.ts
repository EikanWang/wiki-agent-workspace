/** The PR Review workspace around a pull request: a compact review queue (one filter row, folded Filters with chips,
 * one-line warnings), the active PR marked, the layout buttons (Queue / Discussion / Focus) and their remembered
 * state, focus mode that puts back what was open, and the same on a phone. The PR's own pages are not tested here. */
import { expect, test, type Page } from "@playwright/test";

test.beforeEach(async ({ request }) => {
  await request.post("/e2e/reset-ui-state");
  await request.post("/e2e/forget-pr", { data: { repo: "pytorch/pytorch", number: 101 } }); // app.spec.ts discusses #101 too
});

async function signInWithGithub(page: Page, badge = "4") {
  await page.goto("/");
  const opts = await (await page.request.get("/api/v1/auth/options")).json();
  if (opts.github_setup) {
    // first time: the app manifest flow against the fake GitHub signs in; sign out to land on the normal login
    await page.getByTestId("login-github").click();
    await expect(page.getByTestId("account-menu")).toBeVisible({ timeout: 15000 }); // also the first test on a phone
    await page.getByTestId("account-menu").click();
    await page.getByTestId("sign-out").click();
    await expect(page.getByTestId("login-github")).toHaveAttribute("href", "/api/v1/auth/github/start");
  }
  await page.getByTestId("login-github").click();
  await expect(page.getByTestId("account-menu")).toBeVisible({ timeout: 15000 }); // view-document: not on a phone
  await expect(page.getByTestId("activity-reviews-badge")).toHaveText(badge, { timeout: 15000 });
}

async function openQueue(page: Page) {
  if (!(await page.getByTestId("reviews-panel").isVisible())) await page.getByTestId("activity-reviews").click();
  await expect(page.getByTestId("reviews-panel")).toBeVisible();
}

/** Open #101 with its discussion page (the agent's wiki chosen), so the discussion panel exists. */
async function openPr101(page: Page) {
  await page.locator('[data-testid="review-pr"][data-number="101"][data-repo="pytorch/pytorch"]').click();
  await expect(page.getByTestId("pr-view")).toBeVisible();
  await expect(page.getByTestId("pr-wiki-select").or(page.getByTestId("pr-wiki-use"))).toBeVisible({ timeout: 15000 });
  if (await page.getByTestId("pr-wiki-use").isVisible()) await page.getByTestId("pr-wiki-use").click();
  await expect(page.getByTestId("ws-toggle-discussion")).toBeEnabled({ timeout: 15000 });
}

/** The wiki's file tree in the side list (its activity clicked again folds the list: unfold it then). */
async function showWikiTree(page: Page) {
  if ((await page.getByTestId("activity-files").getAttribute("aria-pressed")) !== "true") await page.getByTestId("activity-files").click();
  if (await page.getByTestId("sidebar-list-unfold").isVisible()) await page.getByTestId("sidebar-list-unfold").click();
  await expect(page.locator(".tree-row").first()).toBeVisible();
}

const prefs = (page: Page) => page.evaluate(() => JSON.parse(localStorage.getItem("waw.prefs") || "{}"));

test("review queue at 1366x768: compact controls, one-line warning, 4+ readable rows, active PR marked", async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await signInWithGithub(page);
  await openQueue(page);
  const list = page.getByTestId("reviews-list");
  const rows = page.locator('[data-testid="reviews-list"] [data-testid="review-pr"]');
  await expect(rows.first()).toBeVisible();

  // the controls are one row: filter box, GitHub search, Filters (folded)
  const controls = await page.getByTestId("reviews-controls").boundingBox();
  expect(controls!.height).toBeLessThan(44);
  await expect(page.getByTestId("reviews-filter-box")).toHaveCount(0);
  await expect(page.getByTestId("reviews-filters-toggle")).toHaveAttribute("aria-expanded", "false");

  // the SAML warning is one line; Details shows all of it
  const note = page.getByTestId("reviews-note");
  await expect(note).toContainText("SAML");
  expect((await note.boundingBox())!.height).toBeLessThan(30);
  await page.getByTestId("reviews-note-toggle").click();
  await expect(page.getByTestId("reviews-note-toggle")).toHaveAttribute("aria-expanded", "true");
  expect((await note.boundingBox())!.height).toBeGreaterThan(30);
  await page.getByTestId("reviews-note-toggle").click();

  // the summary's details (counts) are folded behind Details
  await expect(page.getByTestId("reviews-shown")).toContainText("shown");
  await expect(page.getByTestId("reviews-details")).toBeHidden();
  await page.getByTestId("reviews-details-toggle").click();
  await expect(page.getByTestId("reviews-details")).toBeVisible();
  await expect(page.getByTestId("reviews-details")).toContainText("Requests and mentions");
  await page.getByTestId("reviews-details-toggle").click();

  // at least four PR rows fit in the list, their titles wide enough to read
  const listBox = (await list.boundingBox())!;
  const visibleRows = await rows.evaluateAll((els, bottom) => els.filter((e) => {
    const r = e.getBoundingClientRect();
    return r.height > 0 && r.top >= 0 && r.bottom <= bottom;
  }).length, listBox.y + listBox.height);
  expect(visibleRows).toBeGreaterThanOrEqual(4);
  const titleWidth = await rows.first().locator(".review-pr-title").evaluate((e) => e.getBoundingClientRect().width);
  expect(titleWidth).toBeGreaterThan(140);
  // the secondary line (number, author, age, size) is one line
  const metaLine = await rows.first().locator(".review-pr-line").evaluate((e) => e.getBoundingClientRect().height);
  expect(metaLine).toBeLessThan(20);
  // batch selection is still there
  await expect(rows.first().getByTestId("review-select")).toHaveAttribute("role", "checkbox");

  // the PR opened in front is marked (and only it)
  await openPr101(page);
  const active = page.locator('[data-testid="review-pr"][data-active="1"]');
  await expect(active).toHaveCount(1);
  await expect(active).toHaveAttribute("data-number", "101");
  await expect(active).toHaveAttribute("aria-current", "page");
  await page.screenshot({ path: test.info().outputPath("review-queue-1366.png") });
});

test("review queue: Filters fold the options, count and chip what differs from the defaults, and are remembered", async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await signInWithGithub(page);
  await openQueue(page);
  const toggle = page.getByTestId("reviews-filters-toggle");
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  await expect(page.getByTestId("reviews-filter-box")).toBeVisible();
  await expect(page.getByTestId("reviews-filters-count")).toHaveCount(0);
  await page.getByTestId("reviews-source").selectOption("requested");
  await page.getByTestId("reviews-sort").selectOption("size");
  await expect(page.getByTestId("reviews-filters-count")).toHaveText("2");
  // folded: the options show as chips; a chip clears its option
  await toggle.click();
  await expect(page.getByTestId("reviews-filter-box")).toHaveCount(0);
  const chips = page.getByTestId("reviews-active-filter");
  await expect(chips).toHaveCount(2);
  await page.locator('[data-testid="reviews-active-filter"][data-key="sort"]').click();
  await expect(chips).toHaveCount(1);
  await expect(page.getByTestId("reviews-filters-count")).toHaveText("1");
  // unfolded again after a reload, Reset filters clears the rest
  await toggle.click();
  await page.reload();
  await expect(page.getByTestId("reviews-filter-box")).toBeVisible({ timeout: 15000 });
  await expect(page.getByTestId("reviews-source")).toHaveValue("requested");
  await page.getByTestId("reviews-filters-reset").click();
  await expect(page.getByTestId("reviews-source")).toHaveValue("all");
  await expect(page.getByTestId("reviews-filters-count")).toHaveCount(0);
  // the filter box: Esc clears it
  await page.getByTestId("reviews-filter").fill("torch-xpu-ops");
  await expect(page.locator('[data-testid="review-group"][data-repo="pytorch/pytorch"]')).toHaveCount(0);
  await page.getByTestId("reviews-filter").press("Escape");
  await expect(page.getByTestId("reviews-filter")).toHaveValue("");
  await expect(page.locator('[data-testid="review-group"][data-repo="pytorch/pytorch"]')).toHaveCount(1);
});

test("review workspace: the discussion panel stays folded while empty, toggles explicitly (remembered); focus mode restores the layout", async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await signInWithGithub(page);
  await openQueue(page);
  await openPr101(page);
  const discussion = page.getByTestId("ws-toggle-discussion");
  const queue = page.getByTestId("ws-toggle-queue");
  const focus = page.getByTestId("ws-focus");

  // no discussion yet and no choice made: a thin strip, not an empty column
  await expect(discussion).toHaveAttribute("aria-pressed", "false");
  await expect(discussion).toHaveAccessibleName("Agent discussion (0)");
  await expect(page.getByTestId("panel-expand")).toBeVisible();
  await expect(page.getByTestId("discussion-panel")).toHaveCount(0);
  const prRight = () => page.getByTestId("pr-view").evaluate((e) => e.getBoundingClientRect().right);
  expect(await prRight()).toBeGreaterThan(1366 - 60);

  // shown on request, with the PR it is about; the choice is kept over a reload
  await discussion.click();
  await expect(discussion).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByTestId("discussion-panel")).toBeVisible();
  await expect(page.getByTestId("panel-context")).toContainText("#101 pytorch/pytorch");
  expect((await prefs(page)).prPanelOpen).toBe(true);
  await page.reload();
  await expect(page.getByTestId("pr-view")).toBeVisible({ timeout: 15000 });
  await expect(page.getByTestId("discussion-panel")).toBeVisible({ timeout: 15000 });
  // folding it with its own › is remembered too
  await page.getByTestId("panel-collapse").click();
  await expect(page.getByTestId("discussion-panel")).toHaveCount(0);
  await expect(discussion).toHaveAttribute("aria-pressed", "false");
  expect((await prefs(page)).prPanelOpen).toBe(false);
  await discussion.click();
  await expect(page.getByTestId("discussion-panel")).toBeVisible();

  // queue toggle
  await expect(queue).toHaveAttribute("aria-pressed", "true");
  await queue.click();
  await expect(page.getByTestId("reviews-panel")).toBeHidden();
  await expect(queue).toHaveAttribute("aria-pressed", "false");
  await queue.click();
  await expect(page.getByTestId("reviews-panel")).toBeVisible();

  // focus mode folds both; ending it puts back what was open
  await focus.click();
  await expect(focus).toHaveAttribute("aria-pressed", "true");
  await expect(focus).toContainText("Exit focus");
  await expect(page.getByTestId("reviews-panel")).toBeHidden();
  await expect(page.getByTestId("discussion-panel")).toHaveCount(0);
  expect(await prRight()).toBeGreaterThan(1366 - 60);
  await page.screenshot({ path: test.info().outputPath("review-focus-1366.png") });
  // remembered over a reload, and Esc ends it
  await page.reload();
  await expect(page.getByTestId("pr-view")).toBeVisible({ timeout: 15000 });
  await expect(page.getByTestId("ws-focus")).toHaveAttribute("aria-pressed", "true");
  await page.locator("body").press("Escape");
  await expect(page.getByTestId("ws-focus")).toHaveAttribute("aria-pressed", "false");
  await expect(page.getByTestId("reviews-panel")).toBeVisible();
  await expect(page.getByTestId("discussion-panel")).toBeVisible();

  // a layout with the queue folded comes back folded (only what was open is reopened); Alt+Shift+F toggles
  await queue.click();
  await page.keyboard.press("Alt+Shift+KeyF");
  await expect(focus).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByTestId("discussion-panel")).toHaveCount(0);
  await page.keyboard.press("Alt+Shift+KeyF");
  await expect(focus).toHaveAttribute("aria-pressed", "false");
  await expect(page.getByTestId("discussion-panel")).toBeVisible();
  await expect(page.getByTestId("reviews-panel")).toBeHidden();
  await expect(queue).toHaveAttribute("aria-pressed", "false");
});

test("review workspace on a phone (390x844): the bottom tabs reach the queue, the PR and its discussion", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await signInWithGithub(page);
  await page.getByTestId("mobile-nav-list").click();
  await openQueue(page);
  await expect(page.getByTestId("mobile-nav-list")).toHaveText("Reviews");
  // the controls fit the width, the filter box and Filters on one row
  const fits = await page.getByTestId("reviews-controls").evaluate((e) => e.scrollWidth <= e.clientWidth + 1);
  expect(fits).toBe(true);
  const rows = page.locator('[data-testid="reviews-list"] [data-testid="review-pr"]');
  await expect(rows.first()).toBeVisible();
  await page.screenshot({ path: test.info().outputPath("review-queue-mobile.png") });
  await openPr101(page);
  await expect(page.getByTestId("mobile-nav-doc")).toHaveText("PR #101");
  await expect(page.getByTestId("mobile-nav-doc")).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByTestId("workspace-controls")).toBeHidden();
  await page.getByTestId("mobile-nav-chat").click();
  await expect(page.getByTestId("discussion-panel")).toBeVisible();
  await expect(page.getByTestId("panel-context")).toContainText("#101 pytorch/pytorch");
  await expect(page.getByTestId("pr-view")).toBeHidden();
  await page.screenshot({ path: test.info().outputPath("review-discussion-mobile.png") });
  await page.getByTestId("mobile-nav-list").click();
  await expect(page.getByTestId("reviews-panel")).toBeVisible();
  await expect(page.locator('[data-testid="review-pr"][data-active="1"]')).toHaveAttribute("data-number", "101");
});

test("focus mode: only with a PR in front (button and Alt+Shift+F), the saved layout untouched — an unset discussion setting stays unset", async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await signInWithGithub(page);
  // a wiki document in front: no Focus button, the shortcut does nothing, nothing is saved
  await showWikiTree(page);
  const dir = page.locator(".tree-row.dir", { hasText: "docs" });
  if ((await page.getByTestId("tree-file-docs/guide.md").count()) === 0) await dir.locator(".chev").click();
  await page.getByTestId("tree-file-docs/guide.md").click();
  await expect(page.getByTestId("markdown-body").locator("h1")).toContainText("Guide");
  await expect(page.getByTestId("ws-focus")).toHaveCount(0);
  const tree = page.getByTestId("tree-file-docs/guide.md");
  await page.locator("body").press("Alt+Shift+KeyF");
  await expect(tree).toBeVisible();
  await expect(page.getByTestId("panel-collapse").or(page.getByTestId("discussion-panel")).first()).toBeVisible();
  expect((await prefs(page)).prFocus).toBeFalsy();

  // a PR: the shortcut turns focus on; the saved settings do not change
  await openQueue(page);
  await openPr101(page);
  const before = await prefs(page);
  expect(before.prPanelOpen).toBeUndefined();
  await page.locator("body").press("Alt+Shift+KeyF");
  const focus = page.getByTestId("ws-focus");
  await expect(focus).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByTestId("reviews-panel")).toBeHidden();
  let now = await prefs(page);
  expect(now.prFocus).toBe(true);
  expect(now.listOpen).toBe(before.listOpen);
  expect("prPanelOpen" in now).toBe(false);

  // the explicit buttons still work in focus mode, for this focus only
  const queue = page.getByTestId("ws-toggle-queue");
  const discussion = page.getByTestId("ws-toggle-discussion");
  await queue.click();
  await expect(page.getByTestId("reviews-panel")).toBeVisible();
  await expect(queue).toHaveAttribute("aria-pressed", "true");
  await discussion.click();
  await expect(page.getByTestId("discussion-panel")).toBeVisible();
  await expect(discussion).toHaveAttribute("aria-pressed", "true");
  await page.getByTestId("panel-collapse").click();
  await expect(page.getByTestId("discussion-panel")).toHaveCount(0);
  await page.getByTestId("panel-expand").click();
  await expect(page.getByTestId("discussion-panel")).toBeVisible();
  now = await prefs(page);
  expect("prPanelOpen" in now).toBe(false);
  expect(now.listOpen).toBe(before.listOpen);
  await expect(focus).toHaveAttribute("aria-pressed", "true");

  // another tab (a document) in front: the normal layout, no focus leaking into it; back on the PR: focus again
  await page.locator('[data-testid="doc-tab"]', { hasText: "guide" }).click();
  await expect(page.getByTestId("markdown-body").locator("h1")).toContainText("Guide");
  await expect(page.getByTestId("ws-focus")).toHaveCount(0);
  await showWikiTree(page);
  await expect(tree).toBeVisible();
  await page.locator('[data-testid="doc-tab"][data-ws="github"]').click();
  await expect(page.getByTestId("pr-view")).toBeVisible();
  await expect(focus).toHaveAttribute("aria-pressed", "true");

  // ending focus: the saved layout as it was — the discussion again by its unset default (folded: no threads)
  await focus.click();
  await expect(focus).toHaveAttribute("aria-pressed", "false");
  await expect(page.getByTestId("discussion-panel")).toHaveCount(0);
  await expect(page.getByTestId("panel-expand")).toBeVisible();
  expect("prPanelOpen" in (await prefs(page))).toBe(false);
  // still so after a reload, and focus (turned on again) is remembered over a reload
  await page.reload();
  await expect(page.getByTestId("pr-view")).toBeVisible({ timeout: 15000 });
  await expect(page.getByTestId("panel-expand")).toBeVisible({ timeout: 15000 });
  await page.keyboard.press("Alt+Shift+KeyF");
  await expect(focus).toHaveAttribute("aria-pressed", "true");
  await page.reload();
  await expect(page.getByTestId("ws-focus")).toHaveAttribute("aria-pressed", "true", { timeout: 15000 });
  await expect(page.getByTestId("reviews-panel")).toBeHidden();
  await page.locator("body").press("Escape");
  await expect(page.getByTestId("ws-focus")).toHaveAttribute("aria-pressed", "false");
  await expect(page.getByTestId("panel-expand")).toBeVisible();
  expect("prPanelOpen" in (await prefs(page))).toBe(false);
});

test("review workspace: a window crossing the phone width switches layout without a reload", async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await signInWithGithub(page);
  await openQueue(page);
  await openPr101(page);
  await expect(page.getByTestId("workspace-controls")).toBeVisible();
  const listOpenBefore = (await prefs(page)).listOpen;
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.getByTestId("workspace-controls")).toBeHidden();
  await expect(page.getByTestId("mobile-nav-doc")).toHaveText("PR #101");
  await page.getByTestId("mobile-nav-list").click();
  await expect(page.getByTestId("reviews-panel")).toBeVisible();
  // a tap on the current activity on a phone does not fold the list saved for the desktop
  await page.getByTestId("activity-reviews").click();
  await expect(page.getByTestId("reviews-panel")).toBeVisible();
  expect((await prefs(page)).listOpen).toBe(listOpenBefore);
  // focus mode is not for phones (the bottom tabs are): the shortcut does nothing
  await page.locator("body").press("Alt+Shift+KeyF");
  expect((await prefs(page)).prFocus).toBeFalsy();
  await page.setViewportSize({ width: 1366, height: 768 });
  await expect(page.getByTestId("workspace-controls")).toBeVisible();
  await expect(page.getByTestId("ws-toggle-queue")).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByTestId("reviews-panel")).toBeVisible();
});

test("review queue: the agent's suggestions to confirm keep their own line, never cut off by labels and badges", async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.route("**/api/v1/github/reviews*", async (route) => {
    const response = await route.fetch();
    const queue = await response.json();
    queue.items = queue.items.map((pr: Record<string, unknown>) => pr.number !== 101 ? pr : {
      ...pr, mentioned: true, mention_who: "bob", requested_by: "carol", my_activity: "news", since_mine: ["2 commits", "3 comments"],
      labels: [{ name: "module: xpu", color: "ededed" }, { name: "open source", color: "ededed" }],
      agent_review: { state: "waiting", proposed: 3 },
    });
    await route.fulfill({ response, json: queue });
  });
  await signInWithGithub(page);
  await openQueue(page);
  const row = page.locator('[data-testid="reviews-list"] [data-testid="review-pr"][data-number="101"]');
  {
    const id = "review-agent-waiting";
    const badge = row.getByTestId(id);
    await expect(badge).toBeVisible();
    // inside the row and not clipped by a parent cutting overflow
    const clipped = await badge.evaluate((el) => {
      const r = el.getBoundingClientRect();
      for (let p = el.parentElement; p && !p.matches('[data-testid="review-pr"]'); p = p.parentElement) {
        const s = getComputedStyle(p);
        if (s.overflow !== "visible" || s.overflowY !== "visible") {
          const b = p.getBoundingClientRect();
          if (r.top < b.top - 0.5 || r.bottom > b.bottom + 0.5 || r.left < b.left - 0.5 || r.right > b.right + 0.5) return true;
        }
      }
      const row = el.closest('[data-testid="review-pr"]')!.getBoundingClientRect();
      return r.bottom > row.bottom + 0.5 || r.right > row.right + 0.5;
    });
    expect(clipped, id).toBe(false);
  }
  await expect(row.getByTestId("review-agent-waiting")).toContainText("3 suggestions to confirm");
  await expect(row.getByTestId("review-pr-status").getByTestId("review-agent-waiting")).toHaveCount(1);
});

test("review queue: ⏰ defer and ⊘ hide are always there, cover no text and work from the keyboard", async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await signInWithGithub(page);
  await openQueue(page);
  const rows = page.locator('[data-testid="reviews-list"] [data-testid="review-pr"]');
  await expect(rows.first()).toBeVisible();
  await page.mouse.move(1300, 700); // no row hovered
  for (const row of await rows.all()) {
    const overlap = await row.evaluate((el) => {
      const box = (s: string) => [...el.querySelectorAll(s)].map((e) => e.getBoundingClientRect()).filter((r) => r.width > 0);
      const hit = (a: DOMRect, b: DOMRect) => a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;
      const actions = box('[data-testid="review-defer"], [data-testid="review-hide-pr"]');
      const text = box(".review-pr-title, .review-pr-line, .review-pr-status, .review-pr-meta");
      const opacity = [...el.querySelectorAll<HTMLElement>(".review-pr-actions")].map((e) => Number(getComputedStyle(e).opacity));
      return { n: actions.length, hits: actions.some((a) => text.some((t) => hit(a, t))), opacity: Math.min(...opacity) };
    });
    expect(overlap.n).toBe(2);
    expect(overlap.hits).toBe(false);
    expect(overlap.opacity).toBeGreaterThan(0.3); // dimmed, not invisible
  }
  // the keyboard: Tab reaches ⏰, Enter / Space opens its menu, Escape leaves it closed
  const defer = rows.first().getByTestId("review-defer");
  await defer.focus();
  expect(await defer.evaluate((e) => Number(getComputedStyle(e.closest(".review-pr-actions")!).opacity))).toBe(1);
  await page.keyboard.press("Space");
  await expect(page.getByTestId("defer-pop")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("defer-pop")).toHaveCount(0);
  await expect(rows.first().getByTestId("review-hide-pr")).toHaveAttribute("role", "button");
  await expect(rows.first().getByTestId("review-hide-pr")).toHaveAttribute("tabindex", "0");
});

test.describe("on a touch screen", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });
  test("⏰ defer and ⊘ hide show in full, as finger-sized targets", async ({ page }) => {
    await signInWithGithub(page);
    await page.getByTestId("mobile-nav-list").tap();
    await openQueue(page);
    const row = page.locator('[data-testid="reviews-list"] [data-testid="review-pr"]').first();
    await expect(row).toBeVisible();
    for (const id of ["review-defer", "review-hide-pr"]) {
      const b = (await row.getByTestId(id).boundingBox())!;
      expect(b.width).toBeGreaterThanOrEqual(28);
      expect(b.height).toBeGreaterThanOrEqual(28);
    }
    expect(await row.locator(".review-pr-actions").evaluate((e) => getComputedStyle(e).opacity)).toBe("1");
    await row.getByTestId("review-defer").tap();
    await expect(page.getByTestId("defer-pop")).toBeVisible();
    await page.screenshot({ path: test.info().outputPath("review-actions-touch.png") });
  });
});

test("focus mode: Queue, Discussion and folding the PR show things for the focus only — a hidden sidebar and a folded list stay so", async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await signInWithGithub(page);
  await openQueue(page);
  await openPr101(page);
  // the saved layout: the Wiki list in the sidebar, folded, then the whole sidebar hidden
  await showWikiTree(page);
  await page.getByTestId("activity-files").click();
  await expect(page.getByTestId("sidebar-list-unfold")).toBeVisible();
  await page.getByTestId("toggle-sidebar").click();
  await expect(page.getByTestId("toggle-sidebar")).toHaveAttribute("data-state", "closed");
  const before = await prefs(page);
  expect(before).toMatchObject({ sidebarOpen: false, listOpen: false, sidebarView: "files" });
  expect(before.centerFolded).toBeFalsy();

  await page.locator("body").press("Alt+Shift+KeyF");
  const focus = page.getByTestId("ws-focus");
  await expect(focus).toHaveAttribute("aria-pressed", "true");
  // ☰ Queue: the review queue, with the sidebar it needs — shown, not saved
  await page.getByTestId("ws-toggle-queue").click();
  await expect(page.getByTestId("reviews-panel")).toBeVisible();
  await expect(page.getByTestId("ws-toggle-queue")).toHaveAttribute("aria-pressed", "true");
  // 💬 Discussion, then the PR folded behind it
  await page.getByTestId("ws-toggle-discussion").click();
  await expect(page.getByTestId("discussion-panel")).toBeVisible();
  await page.getByTestId("panel-fold-other").click();
  await expect(page.getByTestId("center-unfold")).toBeVisible();
  const during = await prefs(page);
  for (const k of ["sidebarOpen", "listOpen", "sidebarView", "centerFolded", "prPanelOpen"]) expect(during[k], k).toEqual(before[k]);

  // ending focus (Esc: the PR, with its buttons, is folded): the saved layout exactly
  await page.locator("body").press("Escape");
  await expect(focus).toHaveAttribute("aria-pressed", "false");
  await expect(page.getByTestId("toggle-sidebar")).toHaveAttribute("data-state", "closed");
  await expect(page.getByTestId("reviews-panel")).toBeHidden();
  await expect(page.getByTestId("center-unfold")).toHaveCount(0);
  await expect(page.getByTestId("pr-view")).toBeVisible();
  await expect(page.getByTestId("discussion-panel")).toHaveCount(0);
  const after = await prefs(page);
  for (const k of ["sidebarOpen", "listOpen", "sidebarView", "centerFolded", "prPanelOpen"]) expect(after[k], k).toEqual(before[k]);
  // and after a reload
  await page.reload();
  await expect(page.getByTestId("pr-view")).toBeVisible({ timeout: 15000 });
  await expect(page.getByTestId("toggle-sidebar")).toHaveAttribute("data-state", "closed");
  await expect(page.getByTestId("reviews-panel")).toBeHidden();
});

/** The left / right edges of the PR column and of the workspace buttons, and the shown panel widths. */
async function geometry(page: Page) {
  return page.evaluate(() => {
    const r = (s: string) => document.querySelector(s)?.getBoundingClientRect();
    const pr = r('[data-testid="pr-view"]')!, ws = r('[data-testid="workspace-controls"]')!;
    return { prLeft: pr.left, prRight: pr.right, prWidth: pr.width, wsLeft: ws.left, wsRight: ws.right,
      side: r(".sidebar")?.width ?? 0, panel: r('[data-testid="discussion-panel"]')?.width ?? 0, win: window.innerWidth };
  });
}

test("review workspace in a laptop window (901–1100px): queue, PR and discussion all fit; wide panels give way without losing their saved width", async ({ page }) => {
  await page.setViewportSize({ width: 2200, height: 900 });
  await signInWithGithub(page);
  await openQueue(page);
  await openPr101(page);
  if (!(await page.getByTestId("discussion-panel").isVisible())) await page.getByTestId("ws-toggle-discussion").click();
  await expect(page.getByTestId("discussion-panel")).toBeVisible();
  // widen both panels a lot in the big window
  const drag = async (sel: string, dx: number) => {
    const b = (await page.locator(sel).first().boundingBox())!;
    await page.mouse.move(b.x + b.width / 2, b.y + 40);
    await page.mouse.down();
    for (let i = 1; i <= 10; i++) await page.mouse.move(b.x + b.width / 2 + (dx * i) / 10, b.y + 40);
    await page.mouse.up();
  };
  await drag(".sidebar .resizer.right", 400);
  await drag(".discussion .resizer.left", -500);
  const saved = await prefs(page);
  expect(saved.sidebarWidth).toBeGreaterThan(500);
  expect(saved.panelWidth).toBeGreaterThan(800);

  for (const width of [1100, 1000, 901]) {
    await page.setViewportSize({ width, height: 768 });
    await expect.poll(async () => (await geometry(page)).prWidth).toBeGreaterThanOrEqual(400);
    const g = await geometry(page);
    // all on screen: the PR between the panels, its buttons, the panels' edges
    expect(g.prLeft).toBeGreaterThan(0);
    expect(g.prRight).toBeLessThanOrEqual(width);
    expect(g.wsLeft).toBeGreaterThanOrEqual(g.prLeft - 1);
    expect(g.wsRight).toBeLessThanOrEqual(width);
    expect(g.panel).toBeGreaterThanOrEqual(259);
    expect(g.side).toBeGreaterThanOrEqual(45 + 159);
    for (const id of ["ws-toggle-queue", "ws-toggle-discussion", "ws-focus", "panel-collapse"]) {
      const b = (await page.getByTestId(id).boundingBox())!;
      expect(b.x + b.width, `${id} at ${width}`).toBeLessThanOrEqual(width);
      expect(b.x, `${id} at ${width}`).toBeGreaterThanOrEqual(0);
    }
    // the fold buttons of the bars are reachable (in the window)
    for (const id of ["sidebar-fold", "panel-fold"]) {
      const box = await page.getByTestId(id).evaluate((e) => e.getBoundingClientRect().toJSON());
      expect(box.left, id).toBeGreaterThanOrEqual(0);
      expect(box.right, id).toBeLessThanOrEqual(width);
    }
  }
  await page.screenshot({ path: test.info().outputPath("review-workspace-901.png") });
  // nothing was saved by the narrowing; widening the window again gives the saved widths back
  const still = await prefs(page);
  expect(still.sidebarWidth).toBe(saved.sidebarWidth);
  expect(still.panelWidth).toBe(saved.panelWidth);
  await page.setViewportSize({ width: 2200, height: 900 });
  await expect.poll(async () => Math.round((await geometry(page)).panel)).toBe(still.panelWidth);
  // a drag in a narrow window starts from the shown width (no dead travel), and is then the saved width
  await page.setViewportSize({ width: 1000, height: 768 });
  await expect.poll(async () => (await geometry(page)).side).toBeLessThan(400);
  const shown = (await geometry(page)).side - 45;
  await drag(".sidebar .resizer.right", -30);
  await expect.poll(async () => (await prefs(page)).sidebarWidth).toBeLessThan(shown);
  expect((await prefs(page)).sidebarWidth).toBeGreaterThan(shown - 60);
});

test("review queue at its least width and on a phone: search, Filters and the row actions fit; the level and defer menus stay in the window, also for the last row", async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await signInWithGithub(page);
  await openQueue(page);
  // the least width of the side list
  const b = (await page.locator(".sidebar .resizer.right").boundingBox())!;
  await page.mouse.move(b.x + b.width / 2, b.y + 40);
  await page.mouse.down();
  await page.mouse.move(b.x - 600, b.y + 40, { steps: 8 });
  await page.mouse.up();
  await expect.poll(async () => (await prefs(page)).sidebarWidth).toBe(160);
  const fits = async () => page.evaluate(() => {
    const panel = document.querySelector('[data-testid="reviews-panel"]')!.getBoundingClientRect();
    const out: string[] = [];
    for (const s of ['[data-testid="reviews-controls"] input', '[data-testid="reviews-filters-toggle"]',
      '[data-testid="reviews-list"] [data-testid="review-defer"]', '[data-testid="reviews-list"] [data-testid="review-hide-pr"]',
      '[data-testid="reviews-list"] [data-testid="review-level"]']) {
      for (const e of document.querySelectorAll(s)) {
        const r = e.getBoundingClientRect();
        if (r.width === 0 || r.left < panel.left - 0.5 || r.right > panel.right + 0.5) out.push(`${s} ${r.left}-${r.right} / ${panel.left}-${panel.right}`);
      }
    }
    return out;
  });
  expect(await fits()).toEqual([]);
  // readable, not cut: whole words in the category names, the row's #number · age whole, badges whole or left out
  const cut = await page.evaluate(() => {
    const out: string[] = [];
    const broken = (el: Element) => {
      const text = el.textContent ?? "";
      const node = [...el.childNodes].find((n) => n.nodeType === Node.TEXT_NODE);
      if (!node) return false;
      let at = 0;
      for (const word of text.split(/\s+/).filter(Boolean)) {
        const start = text.indexOf(word, at);
        at = start + word.length;
        const r = document.createRange();
        r.setStart(node, start);
        r.setEnd(node, at);
        if (new Set([...r.getClientRects()].map((x) => Math.round(x.top))).size > 1) return true;
      }
      return false;
    };
    for (const t of document.querySelectorAll('[data-testid="reviews-panel"] .review-section-title')) if (broken(t)) out.push(`word broken: ${t.textContent}`);
    for (const line of document.querySelectorAll('[data-testid="reviews-list"] .review-pr-line, [data-testid="reviews-list"] .review-pr-meta')) {
      const box = line.getBoundingClientRect();
      for (const c of line.children) {
        const r = c.getBoundingClientRect();
        // left out: not shown, for screen readers only, or on the hidden second line
        if (!r.width || getComputedStyle(c).position === "absolute" || r.top >= box.bottom - 1) continue;
        if (r.right > box.right + 0.5 || r.bottom > box.bottom + 0.5) out.push(`cut: ${c.textContent}`);
        if (c.scrollWidth > c.clientWidth + 1 && c.clientWidth) out.push(`clipped: ${c.textContent}`);
      }
    }
    for (const e of document.querySelectorAll('[data-testid="reviews-list"] .review-pr-age')) if (!e.getBoundingClientRect().width) out.push("age hidden");
    const input = document.querySelector<HTMLInputElement>('[data-testid="reviews-filter"]')!;
    if (input.getBoundingClientRect().width < 120) out.push(`filter box ${input.getBoundingClientRect().width}px`);
    return out;
  });
  expect(cut).toEqual([]);
  await page.screenshot({ path: test.info().outputPath("review-queue-160.png") });
  const rows = page.locator('[data-testid="reviews-list"] [data-testid="review-pr"]');
  const inWindow = async (id: string) => {
    const r = (await page.getByTestId(id).boundingBox())!;
    const vp = page.viewportSize()!;
    expect(r.x, id).toBeGreaterThanOrEqual(0);
    expect(r.x + r.width, id).toBeLessThanOrEqual(vp.width);
    expect(r.y, id).toBeGreaterThanOrEqual(0);
    expect(r.y + r.height, id).toBeLessThanOrEqual(vp.height);
    // not cut by the list: the topmost element at its middle is the menu itself
    const own = await page.getByTestId(id).evaluate((el) => {
      const r = el.getBoundingClientRect();
      const hit = document.elementFromPoint(r.left + 20, r.top + Math.min(20, r.height / 2));
      return !!hit && el.contains(hit);
    });
    expect(own, id).toBe(true);
  };
  // the last row, near the bottom: the menus open where they fit (above it when there is no room below)
  await page.setViewportSize({ width: 1366, height: 520 });
  const last = rows.last();
  await last.scrollIntoViewIfNeeded();
  await last.getByTestId("review-level").click();
  await inWindow("level-pop");
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("level-pop")).toHaveCount(0);
  await last.getByTestId("review-defer").click();
  await inWindow("defer-pop");
  await page.getByTestId("defer-note").fill("ok"); // usable: a box in it takes typing
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("defer-pop")).toHaveCount(0);

  // a phone
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByTestId("mobile-nav-list").click();
  await expect(page.getByTestId("reviews-panel")).toBeVisible();
  expect(await fits()).toEqual([]);
  await rows.first().getByTestId("review-defer").click();
  await inWindow("defer-pop");
  await page.keyboard.press("Escape");
  await rows.first().getByTestId("review-level").click();
  await inWindow("level-pop");
});

test("a PR tab shows its own discussion only: not the one of a same-numbered PR of another repository", async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  // intel/torch-xpu-ops#101: the same number as pytorch/pytorch#101, in a repository without a chosen wiki
  await page.route("**/api/v1/github/reviews*", async (route) => {
    const response = await route.fetch();
    const queue = await response.json();
    const twin = queue.items.find((p: Record<string, unknown>) => p.number === 201);
    queue.items.push({ ...twin, number: 101, title: "Twin of 101", url: "https://github.com/intel/torch-xpu-ops/pull/101" });
    await route.fulfill({ response, json: queue });
  });
  await page.route(/\/api\/v1\/github\/pr\/intel\/torch-xpu-ops\/101(\/[^?]*)?(\?.*)?$/, async (route) => {
    const url = new URL(route.request().url());
    const response = await route.fetch({ url: url.toString().replace("intel/torch-xpu-ops/101", "pytorch/pytorch/101") });
    if (url.pathname.endsWith("/101")) {
      const d = await response.json();
      await route.fulfill({ response, json: { ...d, repo: "intel/torch-xpu-ops", title: "Twin of 101", wiki_workspace_id: null, doc_path: ".waw-github/intel/torch-xpu-ops/101.md" } });
    } else await route.fulfill({ response });
  });
  await signInWithGithub(page, "5");
  await openQueue(page);
  await openPr101(page);
  if (!(await page.getByTestId("discussion-panel").isVisible())) await page.getByTestId("ws-toggle-discussion").click();
  await expect(page.getByTestId("discussion-panel")).toContainText("pytorch/pytorch");
  await page.locator('[data-testid="reviews-list"] [data-testid="review-pr"][data-number="101"][data-repo="intel/torch-xpu-ops"]').click();
  await expect(page.getByTestId("pr-choose-wiki")).toBeVisible({ timeout: 15000 });
  await expect(page.getByTestId("discussion-panel")).toHaveCount(0);
  await expect(page.getByTestId("ws-toggle-discussion")).toBeDisabled();

  // on a phone, its Discussion tab says why there is none, and leads to the wiki choice
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByTestId("mobile-nav-chat").click();
  await expect(page.getByTestId("discussion-none")).toBeVisible();
  await expect(page.getByTestId("discussion-none")).toContainText("choose it in the");
  await page.getByTestId("discussion-none-go").click();
  await expect(page.getByTestId("pr-choose-wiki")).toBeInViewport();
  await expect(page.getByTestId("pr-wiki-choice")).toBeFocused();
});

test("review queue: a deferred PR's Back now works from the keyboard", async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await signInWithGithub(page);
  await openQueue(page);
  const row = page.locator('[data-testid="review-group"] [data-testid="review-pr"][data-number="103"]');
  await row.getByTestId("review-defer").click();
  await page.getByTestId("defer-until-activity").click();
  await expect(row).toHaveCount(0);
  const deferred = page.getByTestId("reviews-deferred");
  await deferred.locator(".review-group-head").click();
  const back = deferred.getByTestId("review-undefer");
  await back.focus();
  await page.keyboard.press("Space");
  await expect(page.getByTestId("reviews-deferred")).toHaveCount(0);
  await expect(row).toHaveCount(1);
});

/** A drag bar (splitter) never lies over the scrollbar of a pane next to it: it moves just past it, so both work. */
import { expect, test } from "@playwright/test";
const TOKEN = "test-access-token-0123456789abcdef";
// the server keeps the layout for the account (uiState.ts) and every test signs in as the same accounts: start from the default
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });
test.use({ launchOptions: { ignoreDefaultArgs: ["--hide-scrollbars"] } });
test("a drag bar moves off a scrollbar it would cover; both still work", async ({ page }) => {
  await page.goto("/");
  await page.getByTestId("login-token").fill(TOKEN);
  await page.getByTestId("login-token").press("Enter");
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  const barBox = () => page.evaluate(() => { const b = (document.querySelector(".sidebar .resizer.right") as HTMLElement).getBoundingClientRect(); return [b.left, b.right]; });
  const width = () => page.evaluate(() => (document.querySelector(".sidebar") as HTMLElement).getBoundingClientRect().width);
  const info = await page.evaluate(() => {
    const bar = document.querySelector(".sidebar .resizer.right") as HTMLElement;
    const sc = document.querySelector(".sidebar .tree-body") as HTMLElement;
    const pad = document.createElement("div"); pad.id = "zz-pad"; pad.style.height = "5000px"; sc.appendChild(pad);
    const b = bar.getBoundingClientRect(), r = sc.getBoundingClientRect();
    return { bar: [b.left, b.right], sc: [r.left, r.right, r.top, r.bottom], sbw: sc.offsetWidth - sc.clientWidth };
  });
  expect(info.sbw).toBeGreaterThan(0);
  const sbLeft = info.sc[1] - info.sbw;
  expect(info.bar[0]).toBeLessThan(info.sc[1]); // it starts over the scrollbar
  const x = info.sc[1] - 4, y = info.sc[2] + 40;
  await page.mouse.move(x - 40, y);
  await page.mouse.move(x, y, { steps: 5 });
  // the bar moved just past the scrollbar (here to its left: the sidebar clips what lies beyond its edge); the
  // pointer is on the scrollbar, which scrolls
  const [bl, br] = await barBox();
  expect(br <= sbLeft + 0.5 || bl >= info.sc[1] - 0.5, `bar ${bl}-${br}, scrollbar ${sbLeft}-${info.sc[1]}`).toBe(true);
  expect(Math.min(Math.abs(br - sbLeft), Math.abs(bl - info.sc[1]))).toBeLessThan(2);
  expect(sbLeft).toBeLessThan(x);
  expect(await page.evaluate(([px, py]) => (document.elementFromPoint(px, py) as HTMLElement).className, [x, y])).toContain("tree-body");
  await page.mouse.wheel(0, 300);
  await expect.poll(() => page.evaluate(() => (document.querySelector(".sidebar .tree-body") as HTMLElement).scrollTop)).toBeGreaterThan(0);
  // the bar, where it is now, still resizes the sidebar
  const w1 = await width();
  const [bl1, br1] = await barBox();
  await page.mouse.move((bl1 + br1) / 2, y, { steps: 5 });
  await page.mouse.down();
  await page.mouse.move((bl1 + br1) / 2 + 60, y, { steps: 8 });
  await page.mouse.up();
  expect(await width()).toBeGreaterThan(w1 + 30);
  await page.mouse.move((bl1 + br1) / 2 + 60, y, { steps: 3 }); // back
  await page.mouse.down();
  await page.mouse.move((bl1 + br1) / 2, y, { steps: 8 });
  await page.mouse.up();
  // no scrollbar there any more: back in its place once the pointer comes to it, and it resizes the sidebar there
  await page.evaluate(() => document.getElementById("zz-pad")!.remove());
  const [bl2, br2] = await barBox();
  await page.mouse.move((bl2 + br2) / 2, y, { steps: 3 });
  await expect.poll(async () => { const [a, b] = await barBox(); return a < x && x < b; }).toBe(true);
  const w0 = await width();
  await page.mouse.move(x, y, { steps: 5 });
  await page.mouse.down();
  await page.mouse.move(x + 80, y, { steps: 8 });
  await page.mouse.up();
  expect(await width()).toBeGreaterThan(w0 + 40);
  await page.mouse.move(x + 80, y, { steps: 3 }); // (back to its width: the width is kept)
  await page.mouse.down();
  await page.mouse.move(x, y, { steps: 8 });
  await page.mouse.up();
  await expect.poll(width).toBeLessThan(w0 + 10);
});

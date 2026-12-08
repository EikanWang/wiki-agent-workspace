/** A drag bar (splitter) never lies over the scrollbar of a pane next to it, so both work. The side list's bar sits
 * right of the list's scrollbar (like the Explorer / editor bar of PR Development). */
import { expect, test } from "@playwright/test";
const TOKEN = "test-access-token-0123456789abcdef";
// the server keeps the layout for the account (uiState.ts) and every test signs in as the same accounts: start from the default
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });
test.use({ launchOptions: { ignoreDefaultArgs: ["--hide-scrollbars"] } });
test("the side list's drag bar sits right of the list's scrollbar; both work", async ({ page }) => {
  await page.goto("/");
  await page.getByTestId("login-token").fill(TOKEN);
  await page.getByTestId("login-token").press("Enter");
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  const barBox = () => page.evaluate(() => { const b = (document.querySelector(".sidebar .resizer.right") as HTMLElement).getBoundingClientRect(); return [b.left, b.right]; });
  const width = () => page.evaluate(() => (document.querySelector(".sidebar") as HTMLElement).getBoundingClientRect().width);
  const info = await page.evaluate(() => {
    const sc = document.querySelector(".sidebar .tree-body") as HTMLElement;
    const pad = document.createElement("div"); pad.id = "zz-pad"; pad.style.height = "5000px"; sc.appendChild(pad);
    const r = sc.getBoundingClientRect();
    return { sc: [r.left, r.right, r.top, r.bottom], sbw: sc.offsetWidth - sc.clientWidth };
  });
  expect(info.sbw).toBeGreaterThan(0);
  const sbLeft = info.sc[1] - info.sbw;
  const x = info.sc[1] - 4, y = info.sc[2] + 40;
  // the bar is just right of the scrollbar, and stays there when the pointer comes near
  const [bl0] = await barBox();
  expect(bl0).toBeGreaterThanOrEqual(info.sc[1] - 0.5);
  expect(bl0 - info.sc[1]).toBeLessThan(2);
  await page.mouse.move(x - 40, y);
  await page.mouse.move(bl0 + 2, y, { steps: 5 });
  expect((await barBox())[0]).toBe(bl0);
  // the pointer on the scrollbar scrolls the list
  await page.mouse.move(x, y, { steps: 3 });
  expect(sbLeft).toBeLessThan(x);
  expect(await page.evaluate(([px, py]) => (document.elementFromPoint(px, py) as HTMLElement).className, [x, y])).toContain("tree-body");
  await page.mouse.wheel(0, 300);
  await expect.poll(() => page.evaluate(() => (document.querySelector(".sidebar .tree-body") as HTMLElement).scrollTop)).toBeGreaterThan(0);
  // the bar resizes the side list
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
  await expect.poll(width).toBeLessThan(w1 + 10);
  await page.evaluate(() => document.getElementById("zz-pad")!.remove());
});

/** Drag bars (splitters) lie over the scrollbars of the panes next to them: there the scrollbar gets the pointer. */
import { expect, test } from "@playwright/test";
const TOKEN = "test-access-token-0123456789abcdef";
test.use({ launchOptions: { ignoreDefaultArgs: ["--hide-scrollbars"] } });
test("a scrollbar under a drag bar gets the pointer; elsewhere the bar drags", async ({ page }) => {
  await page.goto("/");
  await page.getByTestId("login-token").fill(TOKEN);
  await page.getByTestId("login-token").press("Enter");
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  const pe = () => page.evaluate(() => (document.querySelector(".sidebar .resizer.right") as HTMLElement).style.pointerEvents);
  const width = () => page.evaluate(() => (document.querySelector(".sidebar") as HTMLElement).getBoundingClientRect().width);
  const info = await page.evaluate(() => {
    const bar = document.querySelector(".sidebar .resizer.right") as HTMLElement;
    const sc = document.querySelector(".sidebar .tree-body") as HTMLElement;
    const pad = document.createElement("div"); pad.id = "zz-pad"; pad.style.height = "5000px"; sc.appendChild(pad);
    const b = bar.getBoundingClientRect(), r = sc.getBoundingClientRect();
    return { bar: [b.left, b.right], sc: [r.left, r.right, r.top, r.bottom], sbw: sc.offsetWidth - sc.clientWidth };
  });
  expect(info.sbw).toBeGreaterThan(0);
  const x = info.sc[1] - 4, y = info.sc[2] + 40;
  await page.mouse.move(x - 40, y);
  await page.mouse.move(x, y, { steps: 5 });
  expect(await pe()).toBe("none");
  expect(await page.evaluate(([px, py]) => (document.elementFromPoint(px, py) as HTMLElement).className, [x, y])).toContain("tree-body");
  await page.mouse.wheel(0, 300);
  await page.mouse.move(x - 60, y, { steps: 5 }); // off the scrollbar: the bar is back
  expect(await pe()).toBe("");
  // no scrollbar there any more: the bar resizes the sidebar
  await page.evaluate(() => document.getElementById("zz-pad")!.remove());
  const w0 = await width();
  await page.mouse.move(x, y, { steps: 5 });
  expect(await pe()).toBe("");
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

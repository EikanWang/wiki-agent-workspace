import { expect, test } from "@playwright/test";
import { blankProject, create, dat, login, op, place, selectNode, stencil } from "./agentstudio_helpers";

test("Resize one card at zoom, undo it, and size a data card independently", async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  await page.setViewportSize({ width: 1920, height: 1200 });
  await login(page);
  const { view } = await blankProject(page, `size-${Date.now().toString(36)}`);
  const wf = await create(view, "workflow", "Sizes");
  await place(page, wf, "core.value-end@1", "End");
  await wf.getByTestId("ncv-mode").selectOption("combined");
  await wf.getByTestId("ncv-zoom-out").click();
  const node = op(wf, "End"), rect = node.locator(":scope > rect");
  const before = (await rect.boundingBox())!;
  const grip = (await node.getByTestId("ncv-resize").boundingBox())!;
  const x = grip.x + grip.width / 2, y = grip.y + grip.height / 2;
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x + 90, y + 45, { steps: 5 });
  await page.mouse.up();
  await expect.poll(async () => Math.round((await rect.boundingBox())!.width - before.width)).toBe(90);
  expect(Math.round((await rect.boundingBox())!.height - before.height)).toBe(45);
  const width = (await rect.getAttribute("width"))!;
  await wf.getByTestId("as-d-undo").click();
  await expect(rect).not.toHaveAttribute("width", width);
  await wf.getByTestId("as-d-redo").click();
  await expect(rect).toHaveAttribute("width", width);
  await stencil(wf, "data").click();
  const field = wf.getByTestId("ncv-size-w");
  await field.fill("235");
  await field.press("Enter");
  const card = dat(wf, "data").locator(":scope > rect");
  await expect(card).toHaveAttribute("width", "235");
  await selectNode(wf, "End");
  await expect(field).toHaveValue(width);
  await wf.getByTestId("ncv-size-reset").click();
  await expect(rect).not.toHaveAttribute("width", width);
  await expect(card).toHaveAttribute("width", "235");
});

test("A component stays under the pointer beyond the graph edges during a drag", async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  await page.setViewportSize({ width: 1920, height: 1200 });
  await login(page);
  const { view } = await blankProject(page, `drag-${Date.now().toString(36)}`, "Orders");
  const wf = await create(view, "workflow", "Order total");
  await place(page, wf, "core.value-end@1", "End");
  const node = op(wf, "End");
  const graph = (await wf.getByTestId("dat-graph").boundingBox())!;
  const box = (await node.boundingBox())!;
  const x = box.x + box.width / 2, y = box.y + box.height / 2;
  await page.mouse.move(x, y);
  await page.mouse.down();
  for (const point of [{ x: graph.x + graph.width + 30, y }, { x, y: graph.y + graph.height + 30 }]) {
    await page.mouse.move(point.x, point.y, { steps: 5 });
    // Bounding boxes include clipped SVG content. Hit-test the painted node before releasing.
    await expect.poll(() => node.evaluate((el, p) => el.contains(document.elementFromPoint(p.x, p.y)), point)).toBe(true);
  }
  await page.mouse.up();
  await expect(node).toBeInViewport();
});

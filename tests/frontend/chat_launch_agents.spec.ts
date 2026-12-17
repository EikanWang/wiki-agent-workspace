/** The agent chosen next to a to-do's "Ask the agent" is for that one discussion: it is sent with it, then the
 * picker shows the preferences again; another to-do starts from the preferences too. */
import { expect, test, Page } from "@playwright/test";

const TOKEN = "test-access-token-0123456789abcdef";

async function login(page: Page) {
  await page.goto("/");
  await page.getByTestId("login-token").fill(TOKEN);
  await page.getByTestId("login-token").press("Enter");
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
}

async function call(page: Page, method: string, path: string, body?: unknown): Promise<{ status: number; body: any }> {
  return page.evaluate(async ({ method, path, body }) => {
    const csrf = (await (await fetch("/api/v1/bootstrap")).json()).csrf_token;
    const r = await fetch(`/api/v1${path}`, {
      method, headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body),
    });
    return { status: r.status, body: await r.json().catch(() => null) };
  }, { method, path, body });
}

test.beforeEach(async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  await login(page);
});

test("To-do discussions: the agent chosen for one is used once, and not for another to-do", async ({ page }) => {
  const r = await call(page, "POST", "/todos", { items: [{ title: "Agent choice one" }, { title: "Agent choice two" }] });
  expect(r.status).toBe(201);
  const [one, two] = r.body.added as { id: string }[];
  const sent: any[] = [];
  page.on("request", (q) => { if (q.url().endsWith("/api/v1/todos/discuss") && q.method() === "POST") sent.push(q.postDataJSON()); });

  await page.getByTestId("activity-todos").click();
  await page.locator(`[data-testid="todo-item"]`, { hasText: "Agent choice one" }).click();
  const detail = page.getByTestId("todo-detail");
  await expect(detail).toHaveAttribute("data-id", one.id);
  const button = detail.getByTestId("agent-picker-button");
  await expect(detail.getByTestId("agent-picker")).toHaveAttribute("data-feature", "chat");
  await button.click();
  await detail.getByTestId("agent-picker-edit-provider").selectOption("codex");
  await page.keyboard.press("Escape");
  await expect(button).toHaveClass(/overridden/);

  // another to-do: the choice was for the first one's material
  await page.locator(`[data-testid="todo-item"]`, { hasText: "Agent choice two" }).click();
  await expect(detail).toHaveAttribute("data-id", two.id);
  await expect(detail.getByTestId("agent-picker-button")).not.toHaveClass(/overridden/);
  await detail.getByTestId("agent-picker-button").click();
  await detail.getByTestId("agent-picker-edit-provider").selectOption("codex");
  await page.keyboard.press("Escape");
  await expect(detail.getByTestId("agent-picker-button")).toHaveClass(/overridden/);

  // sent with the next discussion only
  await detail.getByTestId("todo-ask").click();
  await expect.poll(() => sent.length).toBe(1);
  expect(sent[0].discussion).toBe(`todo:${two.id}`);
  expect(sent[0].agent_config?.provider).toBe("codex");
  await expect(detail.getByTestId("agent-picker-button")).not.toHaveClass(/overridden/);
  await expect(page.locator('[data-testid="message-agent"]').first()).toBeVisible({ timeout: 20000 });
  await detail.getByTestId("todo-ask").click();
  await expect.poll(() => sent.length).toBe(2);
  expect(sent[1].agent_config).toBeUndefined();
});

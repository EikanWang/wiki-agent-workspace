/** The session picker of a machine chat driven from this server (server mode): "+ New session" asks for a session of
 * the Machine chats feature (its agent preferences) that starts from the chat's current session — its own main
 * conversation's session when none is picked for the next message. */
import { expect, test, Page } from "@playwright/test";

const TOKEN = "test-access-token-0123456789abcdef";
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

async function login(page: Page) {
  await page.goto("/");
  await page.getByTestId("login-token").fill(TOKEN);
  await page.getByTestId("login-token").press("Enter");
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
}

async function call(page: Page, path: string, workspace?: string): Promise<any> {
  return page.evaluate(async ({ path, workspace }) => {
    const r = await fetch(`/api/v1${path}`, { headers: workspace ? { "X-Workspace": workspace } : {} });
    if (!r.ok) throw new Error(`${path}: ${r.status} ${await r.text()}`);
    return r.json();
  }, { path, workspace });
}

test("Machine chat (server mode): a new session from the picker is for Machine chats and inherits the chat's session", async ({ page }) => {
  await login(page);
  await page.getByTestId("activity-machines").click();
  await page.locator('[data-testid="machines-item"][data-name="e2e-remote"]').click();
  const chat = page.getByTestId("machine-chat");
  await expect(chat).toBeVisible();
  await chat.getByTestId("local-chat-pick").selectOption("");
  await chat.getByTestId("machine-chat-mode").selectOption("server");
  await expect(chat).toHaveAttribute("data-mode", "server");

  // a first message: the chat's main conversation now runs on a session of this server
  await chat.getByTestId("model-choice-model").selectOption("fake/beta");
  await chat.getByTestId("local-chat-first").fill("What is the state of the machine?");
  const started = page.waitForResponse((r) => r.request().method() === "POST" && /\/documents\/[^/]+\/threads$/.test(r.url()));
  await chat.getByTestId("local-chat-send").click();
  const res = await started;
  expect(res.status()).toBe(201);
  const ws = res.request().headers()["x-workspace"];
  const document_id = decodeURIComponent(new URL(res.url()).pathname.split("/").slice(-2)[0]); // (not in the reply)
  const { thread_id } = await res.json();
  await expect(chat.locator('[data-testid="message-agent"][data-status="completed"]')).toHaveCount(1, { timeout: 20000 });
  const thread = (await call(page, `/documents/${document_id}/threads`, ws)).threads.find((t: any) => t.id === thread_id);
  const sid: string = thread.last_session_id;
  expect(sid).toBeTruthy();
  const source = await call(page, `/agent-sessions/${sid}`);

  // no session picked for the next message: the picker starts from the chat's own session
  await chat.locator(".local-chat-bar").getByTestId("local-chat-session").click();
  const picker = page.getByTestId("session-picker");
  await expect(picker).toContainText("Continue an agent session");
  const create = picker.getByTestId(`new-session-${source.provider}`);
  await expect(create).toBeEnabled({ timeout: 15000 });
  const sent = page.waitForRequest((r) => r.method() === "POST" && /\/api\/v1\/agent-sessions$/.test(r.url()));
  const made = page.waitForResponse((r) => r.request().method() === "POST" && /\/api\/v1\/agent-sessions$/.test(r.url()));
  await create.click();
  const body = (await sent).postDataJSON();
  expect(body.provider).toBe(source.provider);
  expect(body.feature).toBe("machine");
  expect(body.inherit_from).toBe(sid);
  expect(body.native_id).toBeUndefined();
  const created = await (await made).json();
  expect(created.id).not.toBe(sid);
  expect([created.model, created.variant]).toEqual([source.model, source.variant]); // same provider: the chat's model

  // it becomes the session of the next message
  await expect(picker).toHaveCount(0);
  await expect(chat.getByTestId("local-chat-session-next")).toContainText("next message continues");
  await chat.getByTestId("local-chat-session-clear").click();
  await expect(chat.getByTestId("local-chat-session-next")).toHaveCount(0);
});

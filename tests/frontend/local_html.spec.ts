/** Local files: an .html / .htm file opens rendered, in the sandbox of HTML answers (no app, cookies, network or files),
 * with its Source a click away; a file link of the page is only offered (next to the page), never followed by itself. */
import { expect, test } from "@playwright/test";
import * as fs from "fs";
import * as os from "os";
import * as path from "path";
import { login } from "./agentstudio_helpers";

const PAGE = `<!doctype html>
<html><head><title>Local page</title><style>#hello { color: rgb(200, 0, 0); }</style></head>
<body>
<h1 id="hello">Hello from a local page</h1>
<p><a id="rel" href="sub/other.htm#top">the other page</a> <a id="up" href="../outside.html">outside</a> <a id="web" href="https://example.com/docs">the docs</a></p>
<button id="forge" onclick="parent.postMessage({ waw: 'open', href: '/etc/passwd' }, '*')">forge</button>
<pre id="probe">…</pre>
<script>
  var out = { cookie: "?", storage: "?", parent: "?", popup: "?", fetch: "?" };
  try { out.cookie = document.cookie === "" ? "none" : "readable"; } catch (e) { out.cookie = "blocked"; }
  try { localStorage.getItem("x"); out.storage = "readable"; } catch (e) { out.storage = "blocked"; }
  try { void parent.document.title; out.parent = "readable"; } catch (e) { out.parent = "blocked"; }
  try { out.popup = window.open("https://example.com/?leak=1") ? "opened" : "blocked"; } catch (e) { out.popup = "blocked"; }
  function show() { document.getElementById("probe").textContent = JSON.stringify(out); }
  fetch("/api/v1/local/raw?path=" + encodeURIComponent("/etc/hostname")).then(function () { out.fetch = "allowed"; show(); }, function () { out.fetch = "blocked"; show(); });
  show();
</script>
<p id="tail">`;

test("Local files: an HTML file opens rendered in a sandbox, its Source stays editable, file links are only offered", async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  const base = fs.mkdtempSync(path.join(os.tmpdir(), "waw-local-html-"));
  try {
    const dir = path.join(base, "site");
    fs.mkdirSync(path.join(dir, "sub"), { recursive: true });
    const file = path.join(dir, "page.html");
    fs.writeFileSync(file, PAGE);
    fs.writeFileSync(path.join(dir, "sub", "other.htm"), "<!doctype html><html><body><h2 id=\"other\">The other page</h2></body></html>");
    fs.writeFileSync(path.join(base, "outside.html"), "<p>outside</p>");
    const { errs } = await login(page);
    await page.getByTestId("activity-local").click();
    await page.getByTestId("local-open-file").fill(file);
    await page.getByTestId("local-open-file").press("Enter");

    // rendered by default, in the frame of HTML answers: its styles and scripts run, nothing of the app is reachable
    const frame = page.getByTestId("html-file-frame");
    await expect(frame).toHaveAttribute("sandbox", "allow-scripts allow-forms");
    await expect(page.getByTestId("local-html-preview")).toHaveClass(/active/);
    await expect(page.getByTestId("local-monaco")).toBeHidden();
    const inside = page.frameLocator('[data-testid="html-file-frame"]');
    await expect(inside.locator("#hello")).toHaveText("Hello from a local page");
    await expect(inside.locator("#hello")).toHaveCSS("color", "rgb(200, 0, 0)");
    await expect.poll(async () => JSON.parse((await inside.locator("#probe").textContent()) || "{}")).toEqual({
      cookie: "blocked", storage: "blocked", parent: "blocked", popup: "blocked", fetch: "blocked",
    });

    // a link above the page's folder and a forged absolute path are not offered; a web link is shown for the user to open
    await inside.locator("#up").click();
    await inside.locator("#forge").click();
    await inside.locator("#web").click();
    await expect(page.getByTestId("html-answer-link")).toContainText("https://example.com/docs");
    await expect(page.getByTestId("html-file-link")).toHaveCount(0);
    await expect(page.getByTestId("local-tab")).toHaveCount(1);
    // a relative link next to the page: offered, opened only when the user clicks it
    await inside.locator("#rel").click();
    const other = path.join(dir, "sub", "other.htm");
    await expect(page.getByTestId("html-file-link-open")).toHaveText(other);
    await expect(page.getByTestId("local-tab")).toHaveCount(1);
    await page.getByTestId("html-file-link-open").click();
    await expect(page.locator(`[data-testid="local-tab"][data-path="${other}"]`)).toHaveAttribute("aria-selected", "true");
    await expect(inside.locator("#other")).toHaveText("The other page");

    // Source: the file as text in the editor; the preview shows the saved page until it is saved
    await page.locator(`[data-testid="local-tab"][data-path="${file}"]`).click();
    await page.getByTestId("local-html-edit").click();
    await expect(frame).toHaveCount(0);
    await expect(page.getByTestId("local-monaco")).toBeVisible();
    await page.locator('[data-testid="local-monaco"] .view-lines').click();
    await page.keyboard.press("Control+End");
    await page.keyboard.type("edited in the source");
    await page.getByTestId("local-html-preview").click();
    await expect(page.getByTestId("local-html-unsaved")).toBeVisible();
    await expect(inside.locator("#tail")).toHaveText("");
    await page.getByTestId("local-save").click();
    await expect(page.getByTestId("local-html-unsaved")).toHaveCount(0);
    await expect(inside.locator("#tail")).toHaveText("edited in the source");
    expect(fs.readFileSync(file, "utf-8")).toContain('<p id="tail">edited in the source');
    expect(errs).toEqual([]);
  } finally {
    fs.rmSync(base, { recursive: true, force: true });
  }
});

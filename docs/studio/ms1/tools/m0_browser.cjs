// The M0 browser probe: open the disposable M0 server, run the increment probe with the given input and print the
// run id the page shows. Usage: node m0_browser.cjs URL VALUE (Playwright from frontend/node_modules).
const path = require("path");
const { chromium } = require(path.join(__dirname, "../../../../frontend/node_modules/playwright"));

(async () => {
  const [url, value] = process.argv.slice(2);
  const browser = await chromium.launch();
  const page = await browser.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  await page.goto(url);
  await page.waitForFunction(() => document.querySelector("#health").textContent.startsWith("Ready"));
  await page.fill("#value", value);
  await page.click("button");
  await page.waitForFunction(() => document.querySelector("#result").textContent !== "–", null, { timeout: 15000 });
  const out = {
    health: await page.textContent("#health"),
    result: await page.textContent("#result"),
    log: await page.textContent("#log"),
    events: await page.$$eval("ol li", (els) => els.map((e) => e.textContent)),
    errors,
  };
  out.id = out.log.split("/")[0].trim();
  console.log(JSON.stringify(out));
  await browser.close();
})().catch((e) => { console.error(e); process.exit(1); });

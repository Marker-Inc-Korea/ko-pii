// Run against a served browser bundle. Requires Playwright + Chromium.
const assert = require("node:assert/strict");
const { chromium } = require("playwright");

async function main() {
  const browser = await chromium.launch({ headless: true });
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  try {
    const page = await context.newPage();
    const requests = [];
    page.on("request", request => requests.push(request.url()));
    page.on("pageerror", error => console.error("page error:", error.message));
    page.on("console", message => {
      if (message.type() === "error") console.error(message.text());
    });
    await page.goto(process.argv[2], { waitUntil: "load" });
    await page.locator("#run:enabled").waitFor({ timeout: 120000 });
    console.log("Engine ready:", await page.locator("#version").textContent());
    const initialRequests = requests.length;
    await context.setOffline(true);
    await page.locator("#source").fill("메일 demo@example.com. 전화 010-2345-6789");
    await page.locator("#run").click();
    await page.locator("#run:enabled").waitFor({ timeout: 45000 });
    assert.equal(await page.locator("#output").inputValue(), "메일 [이메일]. 전화 [전화번호]");
    await page.locator("#draft").click();
    assert(!(await page.locator("#feedback").inputValue()).includes("demo@example.com"));
    await page.locator("#source").fill("x".repeat(32769));
    await page.locator("#run").click();
    assert.match(await page.locator("#warning").textContent(), /Input too long/);
    assert.equal(await page.locator("#output").inputValue(), "");
    await page.locator("#sample").click();
    await page.locator("#run").click();
    await page.locator("#run:enabled").waitFor({ timeout: 45000 });
    assert(!(await page.locator("#output").inputValue()).includes("demo@example.com"));
    assert.equal(requests.length, initialRequests, "Processing attempted a network request");
    await page.setViewportSize({ width: 390, height: 844 });
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    console.log("Offline processing, size rejection, value-free feedback and mobile layout passed");
  } finally {
    await browser.close();
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });

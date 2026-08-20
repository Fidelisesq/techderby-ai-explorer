const fs = require("node:fs");
const http = require("node:http");
const path = require("node:path");
const { chromium } = require("playwright");


const root = path.resolve(__dirname, "..", "website");
const contentTypes = {
  ".css": "text/css; charset=utf-8",
  ".html": "text/html; charset=utf-8",
  ".js": "application/javascript; charset=utf-8",
  ".svg": "image/svg+xml",
};

const server = http.createServer((request, response) => {
  const pathname = new URL(request.url, "http://localhost").pathname;
  const requested = pathname === "/" ? "/index.html" : pathname;
  const filePath = path.resolve(root, `.${requested}`);
  if (!filePath.startsWith(root)) {
    response.writeHead(403).end();
    return;
  }

  try {
    response.writeHead(200, {
      "content-type": contentTypes[path.extname(filePath)] || "application/octet-stream",
    });
    response.end(fs.readFileSync(filePath));
  } catch {
    response.writeHead(404).end();
  }
});

async function run() {
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const port = server.address().port;
  let browser;

  try {
    browser = await chromium.launch({
      headless: true,
      executablePath: process.env.TECHDERBY_BROWSER || undefined,
    });
    for (const viewport of [
      { name: "desktop", width: 1440, height: 1000 },
      { name: "mobile", width: 390, height: 844 },
    ]) {
      const page = await browser.newPage({ viewport });
      await page.route("**/api/session", (route) => {
        route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({ authenticated: true }),
        });
      });
      await page.goto(`http://127.0.0.1:${port}/`, { waitUntil: "networkidle" });
      await page.fill("#passcode", "preview-passcode");
      await page.click("#access-form button[type='submit']");
      await page.waitForSelector("#lab:not([hidden])");

      const checks = await page.evaluate(() => ({
        horizontalOverflow:
          document.documentElement.scrollWidth > document.documentElement.clientWidth,
        modeCards: document.querySelectorAll(".mode-card").length,
        labVisible: !document.querySelector("#lab").hidden,
        dropZoneVisible:
          document.querySelector("#drop-zone").getBoundingClientRect().height > 0,
        selectedModes:
          document.querySelectorAll(".mode-card[aria-pressed='true']").length,
        uploadLabel:
          document.querySelector("label[for='passcode']")?.textContent.trim(),
      }));
      if (
        checks.horizontalOverflow
        || checks.modeCards !== 4
        || !checks.labVisible
        || !checks.dropZoneVisible
        || checks.selectedModes !== 1
        || checks.uploadLabel !== "Event passcode"
      ) {
        throw new Error(`${viewport.name} layout failed: ${JSON.stringify(checks)}`);
      }
      console.log(`${viewport.name} layout OK`);
      await page.close();
    }
  } finally {
    if (browser) await browser.close();
    await new Promise((resolve) => server.close(resolve));
  }
}

run().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});

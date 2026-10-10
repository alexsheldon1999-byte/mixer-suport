// Открыть панель и НИЧЕГО не нажимать: проверка должна остаться незакрытой.
import puppeteer from "puppeteer-core";
const EDGE = "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe";
const browser = await puppeteer.launch({ executablePath: EDGE, headless: "new" });
const page = await browser.newPage();
await page.setViewport({ width: 1200, height: 900, deviceScaleFactor: 2 });
page.on("request", (r) => {
  if (r.url().includes("/api/engagement") && r.method() === "POST") {
    console.log("!!! POST", r.url());
  }
});
await page.goto("http://127.0.0.1:8010/login", { waitUntil: "networkidle0" });
await page.type("#username", "anna");
await page.type("#password", "cm12345678");
await page.click("button[type=submit]");
await new Promise((r) => setTimeout(r, 6000));
const state = await page.evaluate(() => {
  const dialog = document.querySelector('[role="dialog"]');
  return {
    видно: !!dialog,
    вФокусе: document.activeElement?.textContent?.trim().slice(0, 20),
  };
});
console.log("состояние окна:", JSON.stringify(state));
await page.screenshot({ path: process.argv[2] });
await browser.close();

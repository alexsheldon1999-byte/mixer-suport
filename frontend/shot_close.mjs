import puppeteer from "puppeteer-core";
const EDGE = "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe";
const browser = await puppeteer.launch({ executablePath: EDGE, headless: "new" });
const page = await browser.newPage();
await page.setViewport({ width: 1100, height: 900, deviceScaleFactor: 2 });
await page.goto("http://127.0.0.1:8010/login", { waitUntil: "networkidle0" });
await page.type("#username", "anna");
await page.type("#password", "cm12345678");
await page.click("button[type=submit]");
await new Promise((r) => setTimeout(r, 3500));
await page.evaluate(() => {
  const b = [...document.querySelectorAll("button")].find((x) => x.textContent.includes("Закрыть смену"));
  if (b) b.click();
});
await new Promise((r) => setTimeout(r, 1800));
const d = await page.$('[role="dialog"]');
await (d || page).screenshot({ path: process.argv[2] });
console.log(d ? "окно снято" : "окна нет");
await browser.close();

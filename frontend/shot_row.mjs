import puppeteer from "puppeteer-core";
const EDGE = "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe";
const browser = await puppeteer.launch({ executablePath: EDGE, headless: "new" });
const page = await browser.newPage();
await page.setViewport({ width: 1280, height: 1000, deviceScaleFactor: 2 });
await page.goto("http://127.0.0.1:8010/login", { waitUntil: "networkidle0" });
await page.type("#username", "admin");
await page.type("#password", "admin12345");
await page.click("button[type=submit]");
await new Promise((r) => setTimeout(r, 3000));
await page.goto("http://127.0.0.1:8010/shift-stats", { waitUntil: "networkidle0" });
await new Promise((r) => setTimeout(r, 2500));
// Смена с провалами по SLA — вторая строка списка.
await page.evaluate(() => {
  const rows = [...document.querySelectorAll("button")].filter((b) => b.textContent.includes("в SLA"));
  const target = rows.find((b) => /8[0-9]\.\d%|7\d\.\d%/.test(b.textContent)) || rows[1];
  target?.click();
});
await new Promise((r) => setTimeout(r, 2500));
const d = await page.$('[role="dialog"]');
await (d || page).screenshot({ path: process.argv[2] });
console.log(d ? "отчёт снят" : "окна нет");
await browser.close();

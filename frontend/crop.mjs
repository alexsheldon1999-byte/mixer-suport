// Обрезать нижнюю часть длинного снимка — чтобы смотреть нужный блок.
import puppeteer from "puppeteer-core";
const EDGE = "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe";
const browser = await puppeteer.launch({ executablePath: EDGE, headless: "new" });
const page = await browser.newPage();
await page.setViewport({ width: 1300, height: 900, deviceScaleFactor: 2 });
await page.goto("http://127.0.0.1:8010/login", { waitUntil: "networkidle0" });
await page.type("#username", "admin");
await page.type("#password", "admin12345");
await page.click("button[type=submit]");
await new Promise((r) => setTimeout(r, 3000));
await page.goto("http://127.0.0.1:8010/shift-stats", { waitUntil: "networkidle0" });
await new Promise((r) => setTimeout(r, 2500));
const el = await page.evaluateHandle(() => {
  const card = [...document.querySelectorAll("div")].find((d) =>
    d.textContent?.trim().startsWith("Вовлечённость") && d.className.includes("rounded"));
  card?.scrollIntoView({ block: "center" });
  return card;
});
await new Promise((r) => setTimeout(r, 800));
await (el.asElement() || page).screenshot({ path: process.argv[2] });
console.log("снято");
await browser.close();

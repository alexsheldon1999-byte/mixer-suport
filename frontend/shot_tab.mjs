// Снимок вкладки внутри раздела статистики, с необязательным фильтром.
import puppeteer from "puppeteer-core";
const EDGE = "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe";
const [, , out, tab, width] = process.argv;
const browser = await puppeteer.launch({ executablePath: EDGE, headless: "new" });
const page = await browser.newPage();
await page.setViewport({ width: Number(width || 1400), height: 1000, deviceScaleFactor: 2 });
await page.goto("http://127.0.0.1:8010/login", { waitUntil: "networkidle0" });
await page.type("#username", "admin");
await page.type("#password", "admin12345");
await page.click("button[type=submit]");
await new Promise((r) => setTimeout(r, 3000));
await page.goto("http://127.0.0.1:8010/shift-stats", { waitUntil: "networkidle0" });
await new Promise((r) => setTimeout(r, 2500));
const box = await page.evaluate((t) => {
  const el = [...document.querySelectorAll('[role="tab"]')].find((x) => x.textContent.includes(t));
  if (!el) return null;
  const r = el.getBoundingClientRect();
  return { x: r.x + r.width / 2, y: r.y + r.height / 2 };
}, tab);
if (box) await page.mouse.click(box.x, box.y);
await new Promise((r) => setTimeout(r, 2500));
const selected = await page.evaluate((t) =>
  [...document.querySelectorAll('[role="tab"]')].find((x) => x.textContent.includes(t))?.getAttribute("aria-selected"), tab);
console.log("вкладка выбрана:", selected);
await page.screenshot({ path: out, fullPage: true });
console.log("снято:", out);
await browser.close();

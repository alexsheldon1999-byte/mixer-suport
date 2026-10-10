// Снимки подтверждений открытия и закрытия смены.
import puppeteer from "puppeteer-core";

const EDGE = "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe";
const BASE = "http://127.0.0.1:8010";
const S = process.argv[2];

const browser = await puppeteer.launch({ executablePath: EDGE, headless: "new" });
const page = await browser.newPage();
await page.setViewport({ width: 1100, height: 900, deviceScaleFactor: 2 });

await page.goto(`${BASE}/login`, { waitUntil: "networkidle0" });
await page.type("#username", "anna");
await page.type("#password", "cm12345678");
await page.click("button[type=submit]");
await new Promise((r) => setTimeout(r, 3000));

// Кнопка подтверждения в диалоге называется так же, как та, что его открыла,
// поэтому область поиска задаётся явно.
const click = (t, scope = "body") =>
  page.evaluate((text, sel) => {
    const root = document.querySelector(sel);
    const b = root && [...root.querySelectorAll("button")].find((x) => x.textContent.trim().includes(text));
    if (b) b.click();
    return !!b;
  }, t, scope);

const shot = async (name) => {
  await new Promise((r) => setTimeout(r, 1200));
  const d = await page.$('[role="dialog"]');
  await (d || page).screenshot({ path: `${S}/${name}.png` });
  console.log(name, d ? "ок" : "окна нет");
};

await click("Открыть смену");
await shot("confirm-open");
await click("Открыть смену", '[role="dialog"]');   // подтверждаем в диалоге
await new Promise((r) => setTimeout(r, 2000));
await click("Закрыть смену");
await shot("confirm-close");
await browser.close();

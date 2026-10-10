// Снимок окна отчёта по смене на локальном стенде.
import puppeteer from "puppeteer-core";

const EDGE = "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe";
const BASE = "http://127.0.0.1:8010";
const OUT = process.argv[2] || "report.png";
const WIDTH = Number(process.argv[3] || 1280);

const browser = await puppeteer.launch({ executablePath: EDGE, headless: "new" });
const page = await browser.newPage();
await page.setViewport({ width: WIDTH, height: 1000, deviceScaleFactor: 2 });

await page.goto(`${BASE}/login`, { waitUntil: "networkidle0" });
await page.type("#username", "anna");
await page.type("#password", "cm12345678");
await page.click("button[type=submit]");
await page.waitForNavigation({ waitUntil: "networkidle0" }).catch(() => {});
await new Promise((r) => setTimeout(r, 2500));

const clickByText = async (text) => {
  const handle = await page.evaluateHandle((t) => {
    const btn = [...document.querySelectorAll("button")].find((b) => b.textContent.trim().includes(t));
    if (btn) btn.click();
    return btn ? true : false;
  }, text);
  return handle.jsonValue();
};

if (!(await clickByText("Закрыть смену"))) {
  await clickByText("Открыть смену");
  await new Promise((r) => setTimeout(r, 1500));
  await clickByText("Закрыть смену");
}
await new Promise((r) => setTimeout(r, 2500));

if (process.env.PRINT === "1") {
  // Ровно то, что уйдёт на лист по кнопке «Скачать PDF».
  await page.emulateMediaType("print");
  await new Promise((r) => setTimeout(r, 800));
  await page.screenshot({ path: OUT, fullPage: true });
  console.log("печатный вид:", OUT);
  await browser.close();
  process.exit(0);
}

const dialog = await page.$('[role="dialog"]');
await (dialog || page).screenshot({ path: OUT });
console.log("снимок:", OUT, dialog ? "(окно отчёта)" : "(окна нет — снял страницу)");

// Печатный лист: тот же путь, которым идёт браузер по кнопке «Скачать PDF».
if (process.argv[4]) {
  await page.pdf({ path: process.argv[4], format: "A4", printBackground: true, margin: { top: "16mm", bottom: "16mm", left: "16mm", right: "16mm" } });
  console.log("печатный лист:", process.argv[4]);
}
await browser.close();

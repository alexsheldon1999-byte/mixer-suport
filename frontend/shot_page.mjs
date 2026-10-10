// Снимок произвольной страницы стенда под нужной учёткой.
import puppeteer from "puppeteer-core";
const EDGE = "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe";
const [, , out, path, user, pass, width] = process.argv;
const browser = await puppeteer.launch({ executablePath: EDGE, headless: "new" });
const page = await browser.newPage();
await page.setViewport({ width: Number(width || 1280), height: 1000, deviceScaleFactor: 2 });
await page.goto("http://127.0.0.1:8010/login", { waitUntil: "networkidle0" });
await page.type("#username", user);
await page.type("#password", pass);
await page.click("button[type=submit]");
await new Promise((r) => setTimeout(r, 3000));
await page.goto("http://127.0.0.1:8010" + path, { waitUntil: "networkidle0" });
await new Promise((r) => setTimeout(r, 2500));
await page.screenshot({ path: out, fullPage: true });
console.log("снято:", out);
await browser.close();

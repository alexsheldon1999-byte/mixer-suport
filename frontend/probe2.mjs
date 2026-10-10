// Открываем панель уже авторизованными (куку ставим руками) и не касаемся
// страницы вовсе: ни одного клика и нажатия.
import puppeteer from "puppeteer-core";
const EDGE = "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe";
const cookie = process.argv[2];
const browser = await puppeteer.launch({ executablePath: EDGE, headless: "new" });
const page = await browser.newPage();
page.on("request", (r) => {
  if (r.url().includes("/api/engagement")) console.log("→", r.method(), r.url().split("/api")[1]);
});
page.on("console", (m) => console.log("консоль:", m.text().slice(0, 120)));
await page.setViewport({ width: 1200, height: 900 });
await page.setCookie({ name: "session", value: cookie, domain: "127.0.0.1", path: "/" });
await page.goto("http://127.0.0.1:8010/tickets", { waitUntil: "networkidle0" });
await new Promise((r) => setTimeout(r, 7000));
console.log("окно видно:", await page.evaluate(() => !!document.querySelector('[role="dialog"]')));
await browser.close();

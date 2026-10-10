// Замер мобильной вёрстки в настоящем браузере (Edge через puppeteer-core,
// свой бинарь не качаем). Печатает переполнение по горизонтали и мелкие
// цели нажатия, плюс кладёт скриншот.
import puppeteer from "puppeteer-core";

const EDGE = "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe";
const [, , fileUrl, out, widthArg] = process.argv;
const width = Number(widthArg || 390);

const browser = await puppeteer.launch({ executablePath: EDGE, headless: "new", args: ["--hide-scrollbars"] });
const page = await browser.newPage();
await page.setViewport({ width, height: 844, deviceScaleFactor: 2, isMobile: true, hasTouch: true });
await page.goto(fileUrl, { waitUntil: "networkidle0" });

const report = await page.evaluate(() => {
  const doc = document.documentElement;
  const guilty = [];
  for (const el of document.querySelectorAll("body *")) {
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;
    if (r.right > doc.clientWidth + 1) {
      guilty.push({
        tag: el.tagName.toLowerCase(),
        cls: (el.className || "").toString().slice(0, 70),
        right: Math.round(r.right),
        text: (el.textContent || "").trim().slice(0, 28),
      });
    }
  }
  const small = [];
  for (const el of document.querySelectorAll("button, a, input, [role=tab]")) {
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;
    if (r.height < 44) small.push({ size: `${Math.round(r.width)}x${Math.round(r.height)}`, text: (el.textContent || el.placeholder || "").trim().slice(0, 22) });
  }
  return { scrollWidth: doc.scrollWidth, clientWidth: doc.clientWidth, guilty: guilty.slice(0, 8), small: small.slice(0, 8) };
});

const bleed = report.scrollWidth - report.clientWidth;
console.log(`ширина документа ${report.scrollWidth} при экране ${report.clientWidth}` + (bleed > 0 ? `  → ВЫЛЕЗАЕТ на ${bleed}px` : "  → переполнения нет"));
for (const g of report.guilty) console.log(`   ↳ <${g.tag} class="${g.cls}"> правый край ${g.right}  «${g.text}»`);
if (report.small.length) {
  console.log("цели нажатия ниже 44px:");
  for (const s of report.small) console.log(`   ↳ ${s.size}  «${s.text}»`);
}

if (out) await page.screenshot({ path: out, fullPage: true });
await browser.close();

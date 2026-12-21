import chromium from "@sparticuz/chromium";
import puppeteer from "puppeteer-core";
const B = "http://127.0.0.1:8012", OUT = "/tmp/rs/shots6", fid = process.argv[2], errors = [];
const browser = await puppeteer.launch({ args: chromium.args, executablePath: await chromium.executablePath(), headless: true });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
for (const [lang, w, h, tag] of [["hi",1440,900,"d"],["ar",1440,900,"d"],["es",1440,900,"d"],["bn",390,844,"m"],["tr",390,844,"m"]]) {
  const ctx = await browser.createBrowserContext(); const p = await ctx.newPage();
  await p.setViewport({ width: w, height: h });
  p.on("pageerror", (e) => errors.push(lang + ": " + e.message));
  p.on("console", (m) => { if (m.type() === "error") errors.push(lang + " console: " + m.text()); });
  await p.evaluateOnNewDocument((l) => { localStorage.setItem("uiLang", l); localStorage.setItem("theme", "light"); }, lang);
  await p.goto(B + "/", { waitUntil: "networkidle0" }); await wait(600);
  await p.screenshot({ path: `${OUT}/${tag}-${lang}-landing.png` });
  await p.type("#email", "aadi@radixyn.com"); await p.type("#pw", "password123"); await p.click("#authBtn"); await p.waitForSelector(".file-row");
  await wait(600); await p.screenshot({ path: `${OUT}/${tag}-${lang}-library.png` });
  await p.goto(B + "/#/f/" + fid, { waitUntil: "networkidle0" }); await p.waitForSelector(".tab"); await wait(700);
  await p.screenshot({ path: `${OUT}/${tag}-${lang}-file.png` });
  const dir = await p.evaluate(() => [document.documentElement.lang, document.documentElement.dir, document.documentElement.scrollWidth, innerWidth]);
  console.log(lang, dir);
  await ctx.close();
}
// switch language via the select on the landing page
const ctx = await browser.createBrowserContext(); const p = await ctx.newPage(); await p.setViewport({ width: 1440, height: 900 });
await p.goto(B + "/", { waitUntil: "networkidle0" });
await p.select("[data-lang-select]", "fr"); await wait(900);
console.log("switched", await p.evaluate(() => [document.documentElement.lang, document.querySelector("h1")?.textContent.slice(0,60), localStorage.getItem("uiLang")]));
await p.screenshot({ path: `${OUT}/d-fr-switched.png` });
console.log("errors", errors); await browser.close();

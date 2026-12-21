import chromium from "@sparticuz/chromium";
import puppeteer from "puppeteer-core";
const B = process.env.BASE || "http://127.0.0.1:8012", OUT = process.env.OUT || "/tmp/rs/shots";
const fid = process.argv[2], errors = [];
const browser = await puppeteer.launch({ args: chromium.args, executablePath: await chromium.executablePath(), headless: true });
const shot = async (p, n, full = false) => { await new Promise((r) => setTimeout(r, 700)); await p.screenshot({ path: `${OUT}/${n}.png`, fullPage: full }); };
for (const [w, h, tag] of [[1440, 900, "d"], [390, 844, "m"]]) {
  const ctx = await browser.createBrowserContext(); const p = await ctx.newPage();
  await p.setViewport({ width: w, height: h });
  p.on("pageerror", (e) => errors.push(e.message));
  await p.evaluateOnNewDocument(() => { localStorage.setItem("uiLang", "ur"); localStorage.setItem("theme", "light"); });
  await p.goto(B + "/", { waitUntil: "networkidle0" }); await shot(p, `${tag}-ur-landing`, tag === "d");
  await p.type("#email", "aadi@radixyn.com"); await p.type("#pw", "password123"); await p.click("#authBtn"); await p.waitForSelector(".file-row");
  await shot(p, `${tag}-ur-library`);
  await p.goto(B + "/#/f/" + fid, { waitUntil: "networkidle0" }); await p.waitForSelector(".tab");
  await p.select("#langSel", "ur"); await shot(p, `${tag}-ur-file`);
  if (tag === "d") { await p.click('.tab[data-k="quiz"]'); await p.select("#langSel", "en"); await new Promise(r=>setTimeout(r,300)); await p.click('.qcard[data-i="1"] .opt[data-j="2"]'); await shot(p, "d-ur-quiz");
    await p.click('.tab[data-k="mindmap"]'); await shot(p, "d-ur-mindmap"); }
  else { await p.click("#navToggle"); await shot(p, "m-ur-nav"); }
}
console.log("errors", errors); await browser.close();

import chromium from "@sparticuz/chromium";
import puppeteer from "puppeteer-core";
const B = process.env.BASE || "http://127.0.0.1:8012", OUT = process.env.OUT || "/tmp/rs/shots";
import fs from "fs"; fs.mkdirSync(OUT, { recursive: true });
const fid = process.argv[2];
const browser = await puppeteer.launch({ args: chromium.args, executablePath: await chromium.executablePath(), headless: true });
const errors = [];
async function page(w, h, theme) {
  const ctx = await browser.createBrowserContext(); const p = await ctx.newPage();
  await p.setViewport({ width: w, height: h, deviceScaleFactor: 1 });
  p.on("pageerror", (e) => errors.push("pageerror " + e.message));
  p.on("console", (m) => m.type() === "error" && errors.push("console " + m.text()));
  await p.evaluateOnNewDocument((t) => localStorage.setItem("theme", t), theme);
  return p;
}
const shot = async (p, name, full = false) => { await new Promise((r) => setTimeout(r, 700)); await p.screenshot({ path: `${OUT}/${name}.png`, fullPage: full }); };
for (const [w, h, tag] of [[1440, 900, "d"], [390, 844, "m"]]) {
  const p = await page(w, h, "light");
  await p.goto(B + "/", { waitUntil: "networkidle0" }); await shot(p, `${tag}-landing`, true);
  // sign in
  await p.type("#email", "aadi@radixyn.com"); await p.type("#pw", "password123");
  await p.click("#authBtn"); await p.waitForSelector(".file-row"); await shot(p, `${tag}-library`, tag === "d");
  await p.goto(B + "/#/f/" + fid, { waitUntil: "networkidle0" }); await p.waitForSelector("#outBody"); await shot(p, `${tag}-file-notes`, true);
  if (tag === "d") {
    for (const k of ["flashcards", "quiz", "mindmap", "chapters", "transcript", "qa"]) {
      await p.click(`.tab[data-k="${k}"]`); await shot(p, `d-file-${k}`);
    }
    await p.click(`.tab[data-k="quiz"]`); await new Promise(r=>setTimeout(r,300)); await p.click('.qcard[data-i="0"] .opt[data-j="0"]'); await p.click('.qcard[data-i="1"] .opt[data-j="2"]'); await shot(p, "d-quiz-answered");
    await p.click(`.tab[data-k="notes"]`); await p.select("#langSel", "ur"); await shot(p, "d-file-urdu");
    await p.select("#langSel", "roman"); await shot(p, "d-file-make");
    await p.click("#btnShare"); await shot(p, "d-share");
    await p.keyboard.press("Escape");
    await p.goto(B + "/#/account", { waitUntil: "networkidle0" }); await p.waitForSelector(".usage-grid"); await new Promise(r=>setTimeout(r,800)); await shot(p, "d-account", true);
    const files = await (await p.evaluate(async () => (await fetch("/api/files")).json()));
    const proc = files.find((f) => f.name.startsWith("MDCAT")), failed = files.find((f) => f.name.startsWith("Scanned"));
    await p.goto(B + "/#/f/" + proc.id, { waitUntil: "networkidle0" }); await shot(p, "d-processing");
    await p.goto(B + "/#/f/" + failed.id, { waitUntil: "networkidle0" }); await shot(p, "d-failed");
  } else {
    await p.click("#navToggle"); await shot(p, "m-nav");
  }
  await p.close();
}
const pd = await page(1440, 900, "dark");
await pd.goto(B + "/", { waitUntil: "networkidle0" });
await pd.type("#email", "aadi@radixyn.com"); await pd.type("#pw", "password123"); await pd.click("#authBtn"); await pd.waitForSelector(".file-row");
await shot(pd, "d-dark-library");
await pd.goto(B + "/#/f/" + fid, { waitUntil: "networkidle0" }); await pd.waitForSelector(".tab"); await pd.click(`.tab[data-k="flashcards"]`); await shot(pd, "d-dark-flash");
// shared link
const s = await pd.evaluate(async (fid) => (await (await fetch(`/api/files/${fid}/share`, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{\"with_transcript\":true}" })).json()), fid);
const ps = await page(390, 844, "light");
await ps.goto(B + "/#/s/" + s.token, { waitUntil: "networkidle0" }); await shot(ps, "m-shared", true);
console.log("errors:", JSON.stringify(errors, null, 1));
await browser.close();

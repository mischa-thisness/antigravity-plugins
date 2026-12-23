/* Browser test for the playable demo: opens every dashboard, presses its buttons and checks that nothing breaks.

     python3 scripts/build_pages_atlas.py --out _site
     node scripts/atlas_demo/test_demo.js _site [app ...]

   Needs Playwright with Chromium. */
const fs = require("fs");
const http = require("http");
const path = require("path");
const { chromium } = require("playwright");

const site = path.resolve(process.argv[2] || "_site");
const APPS = ["cortex", "council", "research", "command", "life", "homelab", "bitflux", "bridge"];
const wanted = process.argv.length > 3 ? process.argv.slice(3) : APPS;
const PRESSES = 600;
const TYPES = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".json": "application/json", ".webp": "image/webp", ".png": "image/png", ".svg": "image/svg+xml" };
// A message subject that tries to leave the attribute, the string and the tag it is printed in.
const ATTACK = `x" onmouseover="window.pwned=1" onfocus="window.pwned=1" autofocus y=" '); window.pwned=1; (' <img src=x onerror="window.pwned=1">`;

function serve() {
  const server = http.createServer((req, res) => {
    const file = path.join(site, decodeURIComponent(new URL(req.url, "http://x").pathname));
    if (!file.startsWith(site + path.sep) || !fs.existsSync(file) || !fs.statSync(file).isFile()) return res.writeHead(404).end();
    res.writeHead(200, { "Content-Type": TYPES[path.extname(file)] || "application/octet-stream" });
    fs.createReadStream(file).pipe(res);
  });
  return new Promise((resolve) => server.listen(0, "127.0.0.1", () => resolve(server)));
}

async function openApp(browser, base, problems) {
  const page = await browser.newPage({ viewport: { width: 1360, height: 1000 } });
  page.on("pageerror", (e) => problems.push("page error: " + e.message));
  page.on("console", (m) => m.type() === "error" && problems.push("console: " + m.text().slice(0, 300)));
  page.on("request", (r) => !/^(data|blob):/.test(r.url()) && !r.url().startsWith(base) && problems.push("outside request: " + r.url()));
  return page;
}

async function start(page, base, app) {
  await page.goto(`${base}/demo/index.html#${app}`);
  await page.waitForFunction(() => Number(document.getElementById("count").textContent) > 0 || document.querySelector("iframe"));
  await page.waitForTimeout(1200);
  const frame = page.frames().find((f) => f.url().includes(`/apps/${app}.html`));
  if (!frame) throw new Error("the dashboard did not open");
  return frame;
}

/* Press the last visible control not pressed yet. Tabs come first in a page, so each view is used up before the next. */
const pressNext = () => {
  window.pressed ||= new Map();
  const list = [...document.querySelectorAll("button, [role=tab], [role=button], [onclick], summary, select")].reverse();
  for (const el of list) {
    if (el.disabled || !el.getClientRects().length) continue;
    const label = (el.getAttribute("onclick") || "") + "|" + el.id + "|" + el.className + "|" + el.textContent.trim().slice(0, 60);
    const kind = label.replace(/\d+/g, "#");
    // One row of a list stands for the rest, so allow a few presses of each kind.
    if (window.pressed.has(label) || (window.pressed.get("kind " + kind) || 0) >= 2) continue;
    window.pressed.set(label, 1).set("kind " + kind, (window.pressed.get("kind " + kind) || 0) + 1);
    if (el.tagName === "SELECT") {
      el.selectedIndex = (el.selectedIndex + 1) % el.options.length;
      el.dispatchEvent(new Event("change", { bubbles: true }));
    } else el.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, view: window }));
    return label;
  }
  return null;
};

async function crawl(browser, base, app) {
  const problems = [];
  const page = await openApp(browser, base, problems);
  const frame = await start(page, base, app);
  const text = await frame.evaluate(() => document.body.innerText.trim().length);
  if (text < 200) problems.push("the dashboard is almost empty");
  let presses = 0;
  while (presses < PRESSES) {
    const before = problems.length;
    const label = await frame.evaluate(pressNext);
    if (label === null) break;
    presses++;
    await page.waitForTimeout(40);
    for (let i = before; i < problems.length; i++) problems[i] += ` (after "${label.slice(0, 120)}")`;
  }
  await page.waitForTimeout(500);
  const { missing, broken } = await page.evaluate(() => ({ ...document.documentElement.dataset }));
  if (missing) problems.push("tools without an answer: " + missing);
  if (broken) problems.push("handler bug: " + broken);
  await page.close();
  return { name: app, note: `${presses} controls pressed`, problems };
}

/* The Life inbox prints subjects inside onclick="...". Whatever a subject holds, it must stay text. */
async function craftedMail(browser, base) {
  const problems = [];
  const page = await openApp(browser, base, []);
  let planted = 0;
  await page.route("**/fixtures/life.json", async (route) => {
    const body = JSON.parse(fs.readFileSync(path.join(site, "demo/fixtures/life.json"), "utf8"), (key, value) => {
      if (!["title_or_subject", "sender_or_owner", "snippet_or_body", "subject", "sender"].includes(key) || typeof value !== "string") return value;
      planted++;
      return value + ATTACK;
    });
    await route.fulfill({ json: body });
  });
  const frame = await start(page, base, "life");
  let shown = false;
  for (let i = 0; i < PRESSES; i++) {
    if ((await frame.evaluate(pressNext)) === null) break;
    await page.waitForTimeout(20);
    shown = (await frame.evaluate(() => {
      const hit = [...document.querySelectorAll("[onmouseover], [onfocus]")];
      for (const el of hit) for (const type of ["mouseover", "focus"]) el.dispatchEvent(new Event(type));
      return document.body.innerHTML.includes("pwned");
    })) || shown;
  }
  if (!planted || !shown) problems.push("the crafted subject never reached the page, so this check proves nothing");
  if (await frame.evaluate(() => Boolean(window.pwned))) problems.push("a crafted mail subject ran code");
  await page.close();
  return { name: "crafted mail", note: `${planted} fields replaced`, problems };
}

(async () => {
  const server = await serve();
  const base = `http://127.0.0.1:${server.address().port}`;
  const browser = await chromium.launch();
  const jobs = wanted.map((app) => () => crawl(browser, base, app));
  if (wanted.includes("life")) jobs.push(() => craftedMail(browser, base));
  let failed = false;
  const worker = async () => {
    for (let job = jobs.shift(); job; job = jobs.shift()) {
      const { name, note, problems } = await job();
      failed ||= problems.length > 0;
      console.log(`${problems.length ? "FAIL" : "ok  "} ${name}: ${note}`);
      for (const p of new Set(problems)) console.log("     " + p);
    }
  };
  await Promise.all([worker(), worker(), worker()]);
  await browser.close();
  server.close();
  process.exit(failed ? 1 : 0);
})().catch((err) => {
  console.error(err);
  process.exit(1);
});

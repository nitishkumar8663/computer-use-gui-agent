// cdp_bridge.js - THIN CDP transport for the GUI agent. Not the agent.
//
// The Python side (guia/browser.py) owns every decision: what to find,
// where to click, what counts as verified. This process only:
//
//   - launches its OWN headless Chromium (own throwaway profile; it
//     NEVER connects to the signed-in headed Chromium on port 9222),
//   - evaluates JavaScript the agent sends,
//   - sends real mouse/keyboard input (page.mouse / page.keyboard),
//   - takes screenshots, navigates, closes.
//
// Protocol: NDJSON on stdin/stdout. One request per line:
//   {"id": 1, "cmd": "launch"|"goto"|"eval"|"screenshot"|
//              "mouse_click"|"type"|"close", "params": {...}}
// One reply per line:
//   {"id": 1, "ok": true, "result": {...}}
//   {"id": 1, "ok": false, "error": "..."}
// Diagnostics go to stderr, never stdout (stdout is the protocol).
//
// Puppeteer-core is loaded from NODE_PATH, from the Spark's shared
// medium-puppeteer install, or from GUIA_PUPPETEER_PATH - in that order.
'use strict';

const readline = require('readline');

function loadPuppeteer() {
  const candidates = [];
  if (process.env.GUIA_PUPPETEER_PATH) candidates.push(process.env.GUIA_PUPPETEER_PATH);
  candidates.push('puppeteer-core');
  candidates.push((process.env.HOME || '') + '/spark/team/medium-puppeteer/node_modules/puppeteer-core');
  let lastErr = null;
  for (const name of candidates) {
    try { return require(name); } catch (e) { lastErr = e; }
  }
  throw new Error('puppeteer-core not found (tried NODE_PATH, shared ' +
    'medium-puppeteer install, GUIA_PUPPETEER_PATH): ' + lastErr.message);
}

const puppeteer = loadPuppeteer();

let browser = null;
let page = null;

async function handle(cmd, params) {
  switch (cmd) {
    case 'launch': {
      if (browser) return { already: true };
      browser = await puppeteer.launch({
        executablePath: params.executable_path,
        headless: true,
        userDataDir: params.user_data_dir,
        defaultViewport: { width: params.width || 1280, height: params.height || 800 },
        args: ['--no-sandbox', '--disable-dev-shm-usage', '--disable-gpu',
               '--hide-scrollbars', '--force-device-scale-factor=1'],
      });
      page = await browser.newPage();
      return { launched: true };
    }
    case 'goto': {
      // domcontentloaded + a short settle: X-style pages keep the network
      // busy forever, so networkidle2 would time out on real portals.
      await page.goto(params.url, { waitUntil: 'domcontentloaded', timeout: params.timeout || 30000 });
      await new Promise(r => setTimeout(r, 500));
      return { url: page.url(), title: await page.title() };
    }
    case 'eval': {
      // js is either an IIFE returning a value, or a function to call
      // with params.args. It MUST run in the page (document exists
      // there, not in Node), so the code string is shipped into
      // page.evaluate and compiled there.
      const result = await page.evaluate((code, args) => {
        const value = new Function('return (' + code + ')')();
        return (typeof value === 'function') ? value(...args) : value;
      }, params.js, params.args || []);
      return result === undefined ? null : result;
    }
    case 'screenshot': {
      const buf = await page.screenshot({ type: 'png' });
      return { png_base64: buf.toString('base64') };
    }
    case 'mouse_click': {
      // Real mouse input (CDP Input.dispatchMouseEvent). Never el.click():
      // on some sites el.click() silently does nothing (X menu lesson).
      await page.mouse.click(params.x, params.y);
      return { clicked: { x: params.x, y: params.y } };
    }
    case 'type': {
      await page.keyboard.type(params.text, { delay: 5 });
      return { typed_chars: (params.text || '').length };
    }
    case 'close': {
      if (browser) await browser.close().catch(() => {});
      browser = null; page = null;
      return { closed: true };
    }
    default:
      throw new Error('unknown bridge command: ' + cmd);
  }
}

const rl = readline.createInterface({ input: process.stdin, terminal: false });
rl.on('line', async (line) => {
  let req;
  try { req = JSON.parse(line); }
  catch (e) { return; } // ignore malformed lines
  try {
    const result = await handle(req.cmd, req.params || {});
    process.stdout.write(JSON.stringify({ id: req.id, ok: true, result }) + '\n');
  } catch (e) {
    console.error('bridge error on ' + req.cmd + ': ' + e.message);
    process.stdout.write(JSON.stringify(
      { id: req.id, ok: false, error: String(e && e.message || e) }) + '\n');
  }
  if (req.cmd === 'close') process.exit(0);
});
rl.on('close', () => process.exit(0));

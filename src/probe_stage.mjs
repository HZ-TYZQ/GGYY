import { spawn } from 'node:child_process';
import fs from 'node:fs/promises';
import path from 'node:path';

const APP_DIR = '/root/Projects/GGYY_LLMLive2D/LLM_Live2D';
const OUT_DIR = '/root/Projects/GGYY_LLMLive2D/src/render_verify/probe';
const PORT = 4174;
const CDP_PORT = 9226;

const CUSTOM_EXPS = [
  'Param.exp3.json', 'Param2.exp3.json', 'Param3.exp3.json', 'Param4.exp3.json', 'Param5.exp3.json',
  'Param6.exp3.json', 'Param7.exp3.json', 'Param8.exp3.json', '9.exp3.json', 'Param10.exp3.json',
  'Param11.exp3.json', '12.exp3.json', '13.exp3.json', '14.exp3.json', '15.exp3.json',
  'arm1.exp3.json', 'arm2.exp3.json', 'arm3.exp3.json', 'qq.exp3.json',
];

async function waitForHttp(url, timeoutMs = 20000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    try {
      const res = await fetch(url);
      if (res.ok) return res;
    } catch {}
    await new Promise((r) => setTimeout(r, 250));
  }
  throw new Error(`Timed out waiting for ${url}`);
}

class CDPClient {
  constructor(ws) {
    this.ws = ws;
    this.id = 0;
    this.pending = new Map();
    ws.addEventListener('message', (evt) => {
      const msg = JSON.parse(evt.data);
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) reject(new Error(JSON.stringify(msg.error)));
        else resolve(msg.result);
      }
    });
  }
  static async connect(wsUrl) {
    const ws = new WebSocket(wsUrl);
    await new Promise((res, rej) => { ws.addEventListener('open', res, { once: true }); ws.addEventListener('error', rej, { once: true }); });
    return new CDPClient(ws);
  }
  send(method, params = {}) {
    const id = ++this.id;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }
  async eval(expression) {
    const res = await this.send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
    if (res.exceptionDetails) throw new Error(JSON.stringify(res.exceptionDetails));
    return res.result?.value;
  }
  close() { this.ws.close(); }
}

async function main() {
  await fs.mkdir(OUT_DIR, { recursive: true });
  const vite = spawn('npx', ['vite', '--host', '127.0.0.1', '--port', String(PORT)], { cwd: APP_DIR, stdio: 'ignore' });
  let chrome, cdp;
  try {
    await waitForHttp(`http://127.0.0.1:${PORT}/demo-stage.html`);
    chrome = spawn('/usr/bin/google-chrome', [
      '--headless=new', '--no-sandbox', '--disable-dev-shm-usage',
      '--use-gl=angle', '--use-angle=swiftshader-webgl', '--enable-unsafe-swiftshader',
      '--ignore-gpu-blocklist', '--window-size=1280,720', `--remote-debugging-port=${CDP_PORT}`, 'about:blank',
    ], { stdio: 'ignore' });

    const targets = await (await waitForHttp(`http://127.0.0.1:${CDP_PORT}/json/list`)).json();
    cdp = await CDPClient.connect((targets.find((t) => t.type === 'page') || targets[0]).webSocketDebuggerUrl);
    await cdp.send('Page.enable');
    await cdp.send('Runtime.enable');
    await cdp.send('Emulation.setDeviceMetricsOverride', { width: 1280, height: 720, deviceScaleFactor: 1, mobile: false });
    await cdp.send('Page.navigate', { url: `http://127.0.0.1:${PORT}/demo-stage.html` });

    const start = Date.now();
    while (Date.now() - start < 45000) {
      const state = await cdp.eval(`({ ready: !!window.__stageReady, error: window.__stageError || null })`);
      if (state.error) throw new Error(state.error);
      if (state.ready) break;
      await new Promise((r) => setTimeout(r, 300));
    }

    // 1. Capture baseline framing
    await cdp.eval(`window.__stage.stepFrame({ dtMs: 33.33, left: { instant: true, blink: 1 }, right: { instant: true, blink: 1 } })`);
    const baseDataUrl = await cdp.eval(`window.__stage.captureDataUrl('image/jpeg', 0.92)`);
    await fs.writeFile(path.join(OUT_DIR, '00_framing.jpg'), Buffer.from(baseDataUrl.split(',')[1], 'base64'));
    console.log('Saved 00_framing.jpg');

    // 2. Capture all 19 expressions of left custom model onto a labeled contact sheet directly in canvas!
    const sheetDataUrl = await cdp.eval(`(async () => {
      const exps = ${JSON.stringify(CUSTOM_EXPS)};
      const cols = 5, rows = 4, cw = 260, ch = 260;
      const out = document.createElement('canvas');
      out.width = cols * cw;
      out.height = rows * ch;
      const ctx = out.getContext('2d');
      ctx.fillStyle = '#111';
      ctx.fillRect(0, 0, out.width, out.height);
      const src = document.querySelector('#stage-root canvas');

      for (let i = 0; i < exps.length; i++) {
        const expFile = '/live2D/test_custom_model/expressions/' + exps[i];
        await window.__stage.stepFrame({
          dtMs: 33.33,
          left: { expressionFiles: [expFile], blink: 1, instant: true },
          right: { blink: 1, instant: true },
        });
        const col = i % cols, row = Math.floor(i / cols);
        // Crop around left character upper body (x: 110..610, y: 0..500)
        ctx.drawImage(src, 140, 80, 380, 360, col * cw, row * ch, cw, ch);
        ctx.fillStyle = 'rgba(0,0,0,0.72)';
        ctx.fillRect(col * cw, row * ch, cw, 28);
        ctx.fillStyle = '#ffd666';
        ctx.font = 'bold 16px sans-serif';
        ctx.fillText(exps[i].replace('.exp3.json', ''), col * cw + 8, row * ch + 20);
      }
      return out.toDataURL('image/jpeg', 0.9);
    })()`);
    await fs.writeFile(path.join(OUT_DIR, '01_custom_expressions.jpg'), Buffer.from(sheetDataUrl.split(',')[1], 'base64'));
    console.log('Saved 01_custom_expressions.jpg');
  } finally {
    if (cdp) cdp.close();
    if (chrome) chrome.kill('SIGKILL');
    vite.kill('SIGKILL');
    process.exit(0);
  }
}

main().catch((e) => { console.error(e); process.exit(1); });

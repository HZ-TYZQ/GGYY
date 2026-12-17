import { spawn } from 'node:child_process';
import fs from 'node:fs/promises';
import path from 'node:path';

const APP_DIR = '/root/Projects/GGYY_LLMLive2D/LLM_Live2D';
const OUT_DIR = '/root/Projects/GGYY_LLMLive2D/src/render_verify';
const PORT = 4173;
const CDP_PORT = 9225;

async function waitForHttp(url, timeoutMs = 20000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    try {
      const res = await fetch(url);
      if (res.ok) return res;
    } catch {}
    await new Promise((r) => setTimeout(r, 300));
  }
  throw new Error(`Timed out waiting for ${url}`);
}

class CDPClient {
  constructor(ws) {
    this.ws = ws;
    this.id = 0;
    this.pending = new Map();
    this.logs = [];
    ws.addEventListener('message', (evt) => {
      const msg = JSON.parse(evt.data);
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) reject(new Error(JSON.stringify(msg.error)));
        else resolve(msg.result);
      } else if (msg.method === 'Runtime.consoleAPICalled') {
        const text = (msg.params.args || []).map((a) => a.value ?? a.description ?? '').join(' ');
        this.logs.push(`[console.${msg.params.type}] ${text}`);
      } else if (msg.method === 'Runtime.exceptionThrown') {
        this.logs.push(`[exception] ${msg.params.exceptionDetails?.text || ''}`);
      }
    });
  }

  static async connect(wsUrl) {
    const ws = new WebSocket(wsUrl);
    await new Promise((resolve, reject) => {
      ws.addEventListener('open', resolve, { once: true });
      ws.addEventListener('error', reject, { once: true });
    });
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
    const res = await this.send('Runtime.evaluate', {
      expression,
      awaitPromise: true,
      returnByValue: true,
    });
    if (res.exceptionDetails) {
      throw new Error(`Eval error: ${JSON.stringify(res.exceptionDetails)}`);
    }
    return res.result?.value;
  }

  async screenshot(filePath) {
    const { data } = await this.send('Page.captureScreenshot', { format: 'png' });
    await fs.writeFile(filePath, Buffer.from(data, 'base64'));
  }

  close() {
    this.ws.close();
  }
}

async function waitForCondition(cdp, expr, label, timeoutMs = 30000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    const val = await cdp.eval(expr);
    if (val) return val;
    await new Promise((r) => setTimeout(r, 400));
  }
  throw new Error(`Timed out waiting for condition: ${label}`);
}

async function sendPromptAndWait(cdp, promptText) {
  const beforeCount = await cdp.eval(`document.querySelectorAll('.message.assistant').length`);
  await cdp.eval(`(() => {
    const ta = document.querySelector('form.composer textarea');
    const setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value').set;
    setter.call(ta, ${JSON.stringify(promptText)});
    ta.dispatchEvent(new Event('input', { bubbles: true }));
    return ta.value;
  })()`);
  await new Promise((r) => setTimeout(r, 200));
  await cdp.eval(`document.querySelector('form.composer button[type="submit"]').click()`);

  await waitForCondition(
    cdp,
    `(() => {
      const btn = document.querySelector('form.composer button[type="submit"]');
      const count = document.querySelectorAll('.message.assistant').length;
      return count > ${beforeCount} && btn && !btn.disabled;
    })()`,
    'DeepSeek assistant reply',
    45000,
  );
  // Wait for expression easing transition
  await new Promise((r) => setTimeout(r, 1500));

  return await cdp.eval(`(() => {
    const msgs = [...document.querySelectorAll('.message.assistant')];
    const last = msgs[msgs.length - 1];
    const status = document.querySelector('.stage-status')?.textContent || '';
    const chips = [...document.querySelectorAll('.control-drawer .chip.active')].map(el => el.textContent?.trim());
    return {
      reply: last?.querySelector('p')?.textContent || '',
      meta: last?.querySelector('small')?.textContent || '',
      status,
      activeChips: chips,
    };
  })()`);
}

async function main() {
  await fs.mkdir(OUT_DIR, { recursive: true });

  // Start Vite dev server
  const vite = spawn('pnpm', ['dev'], {
    cwd: APP_DIR,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let viteLog = '';
  vite.stdout.on('data', (d) => { viteLog += d.toString(); });
  vite.stderr.on('data', (d) => { viteLog += d.toString(); });

  let chrome;
  let cdp;
  try {
    await waitForHttp(`http://127.0.0.1:${PORT}/`);
    console.log('[1/5] Vite dev server is up.');

    chrome = spawn('/usr/bin/google-chrome', [
      '--headless=new',
      '--no-sandbox',
      '--disable-dev-shm-usage',
      '--use-gl=angle',
      '--use-angle=swiftshader-webgl',
      '--enable-unsafe-swiftshader',
      '--ignore-gpu-blocklist',
      '--window-size=1440,900',
      `--remote-debugging-port=${CDP_PORT}`,
      'about:blank',
    ], { stdio: ['ignore', 'pipe', 'pipe'] });

    const targetsRes = await waitForHttp(`http://127.0.0.1:${CDP_PORT}/json/list`);
    const targets = await targetsRes.json();
    const pageTarget = targets.find((t) => t.type === 'page') || targets[0];
    cdp = await CDPClient.connect(pageTarget.webSocketDebuggerUrl);

    await cdp.send('Page.enable');
    await cdp.send('Runtime.enable');
    await cdp.send('Emulation.setDeviceMetricsOverride', {
      width: 1440,
      height: 900,
      deviceScaleFactor: 1,
      mobile: false,
    });

    // Set TTS provider to 'off' in localStorage so DashScope isn't called with DeepSeek key
    await cdp.send('Page.addScriptToEvaluateOnNewDocument', {
      source: `localStorage.setItem('llm-live2d:tts-settings', JSON.stringify({ provider: 'off', browserVoice: '', apiUrl: '', apiKey: '', apiModel: '', apiVoice: '', apiInstructions: '' }));`,
    });

    await cdp.send('Page.navigate', { url: `http://127.0.0.1:${PORT}/` });
    await waitForCondition(
      cdp,
      `document.querySelector('.stage-status')?.textContent === 'Ready'`,
      'Yumi Live2D Ready',
      30000,
    );
    await new Promise((r) => setTimeout(r, 1200));

    // Open Model Controls drawer so active expressions & params are visible in screenshot
    await cdp.eval(`document.querySelector('.control-drawer-toggle')?.click()`);
    await new Promise((r) => setTimeout(r, 400));

    const yumiInitShot = path.join(OUT_DIR, '01_yumi_ready.png');
    await cdp.screenshot(yumiInitShot);
    console.log('[2/5] Yumi rendered & captured ->', yumiInitShot);

    // Send real DeepSeek prompt to Yumi
    const yumiResult = await sendPromptAndWait(
      cdp,
      '今天终于开播啦，超开心！快跟观众们热情打个招呼，露出星星眼或开心害羞的表情吧！',
    );
    const yumiLlmShot = path.join(OUT_DIR, '02_yumi_deepseek_reply.png');
    await cdp.screenshot(yumiLlmShot);
    console.log('[3/5] Yumi DeepSeek reply:', JSON.stringify(yumiResult, null, 2));

    // Switch avatar to custom test model
    const switched = await cdp.eval(`(() => {
      const sel = document.querySelector('select');
      if (!sel) return null;
      const opt = [...sel.options].find(o => o.value === 'testCustom' || o.textContent.includes('Custom'));
      if (!opt) return [...sel.options].map(o => ({ value: o.value, text: o.textContent }));
      const setter = Object.getOwnPropertyDescriptor(window.HTMLSelectElement.prototype, 'value').set;
      setter.call(sel, opt.value);
      sel.dispatchEvent(new Event('change', { bubbles: true }));
      return { selected: opt.value, text: opt.textContent };
    })()`);
    console.log('[4/5] Switch avatar result:', JSON.stringify(switched));

    // Wait for status to leave Ready or reload and settle on Ready
    await new Promise((r) => setTimeout(r, 1000));
    await waitForCondition(
      cdp,
      `document.querySelector('.stage-status')?.textContent === 'Ready'`,
      'Custom model Live2D Ready',
      45000,
    );
    await new Promise((r) => setTimeout(r, 1500));

    const customInfo = await cdp.eval(`(() => {
      const meta = document.querySelector('.control-drawer-toggle-meta')?.textContent?.trim();
      const canvas = document.querySelector('.stage-canvas canvas');
      return { meta, canvasWidth: canvas?.width, canvasHeight: canvas?.height };
    })()`);
    console.log('Custom model info:', JSON.stringify(customInfo));

    const customReadyShot = path.join(OUT_DIR, '03_custom_model_ready.png');
    await cdp.screenshot(customReadyShot);

    // Send real DeepSeek prompt to Custom test model
    const customResult = await sendPromptAndWait(
      cdp,
      '你好呀测试模型！请开心地和大家打个招呼，并顺便做一个可爱的表情和动作~',
    );
    const customLlmShot = path.join(OUT_DIR, '04_custom_model_deepseek_reply.png');
    await cdp.screenshot(customLlmShot);
    console.log('[5/5] Custom model DeepSeek reply:', JSON.stringify(customResult, null, 2));

    const report = {
      yumiResult,
      customInfo,
      customResult,
      consoleErrors: cdp.logs.filter((l) => l.includes('error') || l.includes('exception')),
    };
    await fs.writeFile(path.join(OUT_DIR, 'verify_report.json'), JSON.stringify(report, null, 2));
    console.log('Verification report saved.');
  } finally {
    if (cdp) cdp.close();
    if (chrome) chrome.kill('SIGTERM');
    vite.kill('SIGTERM');
  }
}

main().catch((err) => {
  console.error('VERIFY FAILED:', err);
  process.exit(1);
});

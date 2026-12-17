import { spawn } from 'node:child_process';
import fs from 'node:fs/promises';
import path from 'node:path';

const APP_DIR = '/root/Projects/GGYY_LLMLive2D/LLM_Live2D';
const TIMELINE_PATH = '/root/Projects/GGYY_LLMLive2D/src/render_verify/timeline.json';
const KEYFRAMES_DIR = '/root/Projects/GGYY_LLMLive2D/src/render_verify/keyframes';
const OUTPUT_MP4 = '/root/Projects/GGYY_LLMLive2D/demos/ggyy_v1_demo.mp4';
const PORT = 4195;
const CDP_PORT = 9247;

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
    await new Promise((res, rej) => {
      ws.addEventListener('open', res, { once: true });
      ws.addEventListener('error', rej, { once: true });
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
    const res = await this.send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
    if (res.exceptionDetails) throw new Error(JSON.stringify(res.exceptionDetails));
    return res.result?.value;
  }
  close() { this.ws.close(); }
}

async function writeChunk(stream, buf) {
  if (!stream.write(buf)) {
    await new Promise((resolve) => stream.once('drain', resolve));
  }
}

async function main() {
  const timeline = JSON.parse(await fs.readFile(TIMELINE_PATH, 'utf-8'));
  await fs.mkdir(path.dirname(OUTPUT_MP4), { recursive: true });
  await fs.mkdir(KEYFRAMES_DIR, { recursive: true });

  const keyframeSet = new Map(timeline.segments.map((s) => [s.mid_frame, `${s.id}_${s.speaker}_${s.emotion || 'default'}.jpg`]));

  const vite = spawn('npx', ['vite', '--host', '127.0.0.1', '--port', String(PORT)], {
    cwd: APP_DIR,
    stdio: 'ignore',
  });

  let chrome, cdp, ffmpeg;
  try {
    await waitForHttp(`http://127.0.0.1:${PORT}/demo-stage.html`);
    console.log('[1/4] Vite server ready.');

    chrome = spawn('/usr/bin/google-chrome', [
      '--headless=new',
      '--no-sandbox',
      '--disable-dev-shm-usage',
      '--use-gl=angle',
      '--use-angle=swiftshader-webgl',
      '--enable-unsafe-swiftshader',
      '--ignore-gpu-blocklist',
      '--window-size=1280,720',
      `--remote-debugging-port=${CDP_PORT}`,
      'about:blank',
    ], { stdio: 'ignore' });

    const targets = await (await waitForHttp(`http://127.0.0.1:${CDP_PORT}/json/list`)).json();
    cdp = await CDPClient.connect((targets.find((t) => t.type === 'page') || targets[0]).webSocketDebuggerUrl);
    await cdp.send('Page.enable');
    await cdp.send('Runtime.enable');
    await cdp.send('Emulation.setDeviceMetricsOverride', { width: 1280, height: 720, deviceScaleFactor: 1, mobile: false });
    await cdp.send('Page.navigate', { url: `http://127.0.0.1:${PORT}/demo-stage.html` });

    const startWait = Date.now();
    while (Date.now() - startWait < 45000) {
      const state = await cdp.eval(`({ ready: !!window.__stageReady, error: window.__stageError || null })`);
      if (state.error) throw new Error(state.error);
      if (state.ready) break;
      await new Promise((r) => setTimeout(r, 250));
    }
    console.log('[2/4] Dual Live2D stage ready (isolated WASM slots).');

    // Warm up physics 3 frames at neutral
    for (let i = 0; i < 3; i++) {
      await cdp.eval(`window.__stage.stepFrame({ dtMs: ${1000 / timeline.fps}, left: { blink: 1, instant: true }, right: { blink: 1, instant: true } })`);
    }

    // Spawn ffmpeg to mux piped JPEG frames + synced WAV into crisp H.264 MP4
    ffmpeg = spawn('ffmpeg', [
      '-y',
      '-f', 'image2pipe',
      '-vcodec', 'mjpeg',
      '-framerate', String(timeline.fps),
      '-i', 'pipe:0',
      '-i', timeline.audio_path,
      '-c:v', 'libx264',
      '-preset', 'medium',
      '-crf', '18',
      '-pix_fmt', 'yuv420p',
      '-r', String(timeline.fps),
      '-c:a', 'aac',
      '-b:a', '192k',
      '-ar', '48000',
      '-shortest',
      '-movflags', '+faststart',
      OUTPUT_MP4,
    ], { stdio: ['pipe', 'ignore', 'pipe'] });

    let ffmpegErr = '';
    ffmpeg.stderr.on('data', (d) => { ffmpegErr += d.toString(); });
    const ffmpegDone = new Promise((resolve, reject) => {
      ffmpeg.on('close', (code) => (code === 0 ? resolve() : reject(new Error(`ffmpeg exited ${code}:\n${ffmpegErr.slice(-800)}`))));
    });

    const total = timeline.frames.length;
    const t0 = Date.now();
    console.log(`[3/4] Rendering ${total} frames (${timeline.total_sec}s @ ${timeline.fps}fps)...`);

    for (let i = 0; i < total; i++) {
      const frame = timeline.frames[i];
      const dataUrl = await cdp.eval(`(async () => {
        await window.__stage.stepFrame(${JSON.stringify({ dtMs: 1000 / timeline.fps, left: frame.left, right: frame.right })});
        return window.__stage.captureDataUrl('image/jpeg', 0.94);
      })()`);

      const jpgBuf = Buffer.from(dataUrl.slice(dataUrl.indexOf(',') + 1), 'base64');
      await writeChunk(ffmpeg.stdin, jpgBuf);

      if (keyframeSet.has(i)) {
        await fs.writeFile(path.join(KEYFRAMES_DIR, keyframeSet.get(i)), jpgBuf);
      }

      if ((i + 1) % 100 === 0 || i + 1 === total) {
        const elapsed = ((Date.now() - t0) / 1000).toFixed(1);
        const fpsActual = ((i + 1) / Math.max(0.1, (Date.now() - t0) / 1000)).toFixed(1);
        console.log(`  Rendered ${i + 1}/${total} frames (${elapsed}s, ${fpsActual} fps)`);
      }
    }

    ffmpeg.stdin.end();
    await ffmpegDone;

    const stat = await fs.stat(OUTPUT_MP4);
    console.log(`[4/4] Done! Output: ${OUTPUT_MP4} (${(stat.size / (1024 * 1024)).toFixed(2)} MB)`);
  } finally {
    if (cdp) cdp.close();
    if (chrome) chrome.kill('SIGKILL');
    vite.kill('SIGKILL');
  }
}

main().catch((err) => {
  console.error('RENDER FAILED:', err);
  process.exit(1);
});

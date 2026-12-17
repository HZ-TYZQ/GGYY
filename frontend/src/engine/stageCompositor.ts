import { sides, sizes, type Side, type Scene, type Emotion } from '../types'
import type { Controller } from './slotRuntime'

export class Compositor {
  slots = {} as Record<Side, Controller>
  frames: HTMLIFrameElement[] = []
  current = -1
  closed = false
  constructor(
    public canvas: HTMLCanvasElement,
    public scene: Scene,
    public preview = true,
    private solo?: Side,
  ) {}
  get visible(): Side[] {
    return this.solo ? [this.solo] : sides
  }
  dispose() {
    this.closed = true
    this.frames.forEach((el) => el.remove())
    this.frames = []
  }
  async init() {
    const { project, people, base = '/api/characters/' } = this.scene
    const [w, h] = sizes[project.stage.resolution]
    const ratio = this.preview ? Math.min(1, 1280 / Math.max(w, h)) : 1
    const width = (this.canvas.width = Math.round(w * ratio))
    const height = (this.canvas.height = Math.round(h * ratio))
    await Promise.all(
      this.visible.map(async (side) => {
        const c = people[project.cast[side].character_id]
        const frame = document.createElement('iframe')
        frame.style.cssText =
          'position:fixed;left:-10000px;top:0;border:none;pointer-events:none'
        frame.tabIndex = -1
        frame.src = '/slot.html'
        this.frames.push(frame)
        const loaded = new Promise<void>((resolve, reject) => {
          frame.onload = () => resolve()
          frame.onerror = () => reject(Error('无法加载角色槽'))
        })
        document.body.append(frame)
        await loaded
        if (this.closed) return
        const ctrl = frame.contentWindow!.slotController
        if (!ctrl) throw Error('缺少 Cubism Core 或角色槽加载失败')
        await ctrl.init(base + c.id + '/', c, width, height)
        this.slots[side] = ctrl
      }),
    )
    if (!this.closed) {
      for (let i = 0; i < 3; i++) this.step(-1)
      this.step(0)
    }
  }
  step(f: number, selected?: { side: Side; emotion?: Emotion }, render = true) {
    if (this.closed) return
    const { people, project: p, timeline: t } = this.scene
    const { width: w, height: h } = this.canvas,
      ctx = this.canvas.getContext('2d')!
    const fps = p.stage.fps,
      hop = 48000 / fps,
      time = Math.max(0, f / fps)
    const i =
      t?.segments.findIndex(
        (s) => s.start_sample <= f * hop && s.end_sample > f * hop,
      ) ?? -1
    const active = t?.segments[i],
      prev = t?.segments[i - 1]
    if (render) ctx.clearRect(0, 0, w, h)
    if (render && p.stage.background !== 'transparent') {
      if (p.stage.background === 'studio') {
        const gradient = ctx.createLinearGradient(0, 0, w * 0.75, h)
        gradient.addColorStop(0, '#353458')
        gradient.addColorStop(0.48, '#202139')
        gradient.addColorStop(1, '#243e50')
        ctx.fillStyle = gradient
      } else
        ctx.fillStyle =
          p.stage.background === 'green' ? '#00ff00' : p.stage.color
      ctx.fillRect(0, 0, w, h)
    }
    for (const side of [...this.visible].sort(
      (a, b) => p.cast[a].z_index - p.cast[b].z_index,
    )) {
      const slot = p.cast[side],
        c = people[slot.character_id]
      const talking = active?.speaker === c.id
      const local = active ? f - Math.ceil(active.start_sample / hop) : 0
      let emotion =
        talking && active.emotion ? c.emotions[active.emotion] : undefined
      if (selected?.side === side) emotion = selected.emotion
      const fade =
        !selected &&
        talking &&
        emotion &&
        prev?.speaker === c.id &&
        prev.end_sample === active.start_sample &&
        prev.emotion &&
        c.emotions[prev.emotion] &&
        prev.emotion !== active.emotion
      const phase =
        (time + (side === 'left' ? 0.9 : 2.3)) % (side === 'left' ? 3.8 : 4.3)
      const blink =
        phase < 0.07
          ? 1 - phase / 0.07
          : phase < 0.15
            ? (phase - 0.07) / 0.08
            : 1
      const image = this.slots[side].draw(
        {
          slot,
          emotion,
          mouth: talking ? (active.mouth_curve[local] ?? 0) : 0,
          blink,
          time,
          warmup: f < 0,
          head:
            (side === 'left' ? 1 : -1) *
            ((talking ? 3 : 6) + Math.sin(time * 0.8)),
          transition: fade ? Math.min(1, (local + 1) / (fps * 0.12)) : 1,
          fadeStart: Boolean(fade && local === 0),
        },
        1000 / fps,
        render,
      )
      if (render) ctx.drawImage(image, 0, 0)
    }
    this.current = f
  }
}

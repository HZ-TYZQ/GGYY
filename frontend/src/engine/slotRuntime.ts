import * as PIXI from 'pixi.js'
import { Live2DModel } from 'pixi-live2d-display/cubism4'
import type { Person, Slot, Emotion } from '../types'
export type Frame = {
  slot: Slot
  emotion?: Emotion
  mouth: number
  blink: number
  time: number
  head: number
  transition: number
  fadeStart?: boolean
  warmup?: boolean
}
export type Controller = {
  init: (
    base: string,
    c: Person,
    width: number,
    height: number,
  ) => Promise<void>
  draw: (frame: Frame, dt: number, render: boolean) => HTMLCanvasElement
  values: Record<string, number>
}
declare global {
  interface Window {
    PIXI: typeof PIXI
    slotController: Controller
  }
}
type Param = { Id: string; Value: number; Blend: string }
type Core = {
  _parameterIds: string[]
  getParameterValueById: (id: string) => number
  setParameterValueById: (id: string, value: number) => void
}
window.PIXI = PIXI
const controller: Controller = {
  values: {},
  draw() {
    throw Error('模型尚未加载')
  },
  async init(base, c, width, height) {
    const app = new PIXI.Application({
      width,
      height,
      resolution: 1,
      backgroundAlpha: 0,
      autoStart: false,
      preserveDrawingBuffer: true,
      antialias: true,
    })
    document.body.replaceChildren(app.view as HTMLCanvasElement)
    const model = await Live2DModel.from(base + c.model_file, {
      autoInteract: false,
      autoUpdate: false,
    })
    model.anchor.set(0.5)
    const scale = height / Math.max(model.getLocalBounds().height, 1)
    app.stage.addChild(model)
    const core = model.internalModel.coreModel as Core
    const defaults: Record<string, number> = Object.create(null)
    for (const id of core._parameterIds)
      defaults[id] = core.getParameterValueById(id)
    const files = new Map<string, Param[]>()
    await Promise.all(
      c.expressions.map(async (path) => {
        const response = await fetch(base + path)
        if (!response.ok) throw Error('表情文件缺失 ' + path)
        files.set(path, (await response.json()).Parameters || [])
      }),
    )
    const tracked = new Set<string>()
    let origin: Record<string, number> = {}
    let last: Record<string, number> = {}
    const apply = () => {
      for (const [id, value] of Object.entries(controller.values)) {
        if (Object.hasOwn(defaults, id)) core.setParameterValueById(id, value)
      }
    }
    const events = model.internalModel as unknown as {
      on: (name: string, fn: () => void) => void
    }
    events.on('afterMotionUpdate', apply)
    events.on('beforeModelUpdate', apply)
    let elapsed = 0
    let previousTime: number | undefined
    controller.draw = (frame, dt, render) => {
      const { slot, emotion, mouth, blink, time, head, transition, fadeStart } =
        frame
      model.position.set(slot.x * width, slot.y * height)
      model.scale.set(slot.scale * scale)
      const target: Record<string, number> = Object.create(null)
      for (const file of emotion?.expression_files ?? []) {
        for (const { Id, Value, Blend } of files.get(file) ?? []) {
          const v = target[Id] ?? defaults[Id] ?? 0
          target[Id] =
            Blend === 'Overwrite'
              ? Value
              : Blend === 'Multiply'
                ? v * Value
                : v + Value
        }
      }
      Object.assign(target, emotion?.params)
      Object.keys(target).forEach((id) => tracked.add(id))
      const repeat = !frame.warmup && previousTime === time
      if (!repeat && (fadeStart || transition === 0)) origin = last
      previousTime = frame.warmup ? undefined : time
      const values: Record<string, number> = {}
      for (const id of tracked) {
        if (!Object.hasOwn(defaults, id)) continue
        const start = origin[id] ?? defaults[id],
          end = target[id] ?? defaults[id]
        values[id] = transition >= 1 ? end : start + (end - start) * transition
      }
      last = { ...values }
      const dynamic: Record<string, number> = {
        ParamAngleX: head,
        ParamAngleY: Math.sin(1.1 * time),
        ParamAngleZ: Math.sin(time * 0.7) * 1.5,
        ParamBreath: 0.5 + 0.5 * Math.sin(time * 1.7),
        ParamEyeLOpen: blink,
        ParamEyeROpen: blink,
        ParamEyeOpenL: blink,
        ParamEyeOpenR: blink,
      }
      for (const [id, v] of Object.entries(dynamic))
        if (!(id in target)) values[id] = v
      values[c.mouth_param] = mouth * (slot.mouth_max ?? c.mouth_max)
      // A layout redraw may change parameters, but it must not advance physics.
      if (
        !repeat ||
        Object.keys(values).some((id) => values[id] !== controller.values[id])
      ) {
        controller.values = values
        const delta = repeat ? 0 : dt
        elapsed += delta
        model.internalModel.update(delta, elapsed)
      }
      if (render) app.renderer.render(app.stage)
      return app.view as HTMLCanvasElement
    }
  },
}
window.slotController = controller

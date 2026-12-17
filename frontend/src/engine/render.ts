import { Compositor } from './stageCompositor'
async function run() {
  const id = new URLSearchParams(location.search).get('job')
  const scene = await (await fetch('/api/render/jobs/' + id + '/scene')).json()
  const canvas = document.createElement('canvas')
  document.body.append(canvas)
  const stage = new Compositor(canvas, scene, false)
  await stage.init()
  Object.assign(window, {
    capture: (f: number) => {
      if (f !== stage.current) stage.step(f)
      return canvas.toDataURL(
        scene.project.stage.format === 'mp4' ? 'image/jpeg' : 'image/png',
        0.95,
      )
    },
  })
}
run().catch((e) => Object.assign(window, { stageError: String(e) }))

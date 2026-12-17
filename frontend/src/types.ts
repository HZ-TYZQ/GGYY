export type Side = 'left' | 'right'
export const sides: Side[] = ['left', 'right']
export type Slot = {
  character_id: string
  x: number
  y: number
  scale: number
  z_index: number
  mouth_max?: number | null
}
export type Emotion = {
  label: string
  expression_files: string[]
  params: Record<string, number>
}
export type Person = {
  id: string
  name: string
  model_file: string
  mouth_max: number
  mouth_param: string
  expressions: string[]
  warnings: string[]
  emotions: Record<string, Emotion>
  voices: Record<string, { name: string; prompt_text: string }>
  default_voice_id: string | null
  hotkeys: Record<string, string>
}
export type Line = {
  id: string
  text: string
  speaker: string
  emotion: string | null
  pause_after_ms: number
  voice_preset: string | null
  audio_source: 'manual' | 'tts'
  import_sha256?: string | null
  seed: number
}
export type Stage = {
  fps: number
  format: string
  background: string
  color: string
  resolution: string
}
export type Project = {
  id: string
  title: string
  revision: number
  cast: Record<Side, Slot>
  lines: Line[]
  stage: Stage
  engine_id: string
}
export type Segment = {
  line_id: string
  speaker: string
  start_sample: number
  end_sample: number
  emotion: string | null
  mouth_curve: number[]
  ready: boolean
}
export type Timeline = {
  build_id: string
  fps: number
  total_samples: number
  total_frames: number
  segments: Segment[]
}
export type Scene = {
  project: Project
  people: Record<string, Person>
  timeline: Timeline | null
  base?: string
}
export const sizes: Record<string, [number, number]> = {
  '720p': [1280, 720],
  '1080p': [1920, 1080],
  '4k': [3840, 2160],
  vertical_1080p: [1080, 1920],
}
export const uid = () => crypto.randomUUID().replaceAll('-', '')

import { useEffect, useRef, useState } from 'react'
import { Compositor } from './engine/stageCompositor'
import { sizes, sides, type Scene, type Emotion, type Side } from './types'
import { time } from './api'
type Props = Scene & {
  select?: (id: string) => void
  seek?: { id: string }
  test?: { side: Side; emotion?: Emotion }
}
export function Player(props: Props) {
  const { project: p, timeline: t, people, seek, test } = props
  const canvas = useRef<HTMLCanvasElement>(null),
    audio = useRef<HTMLAudioElement>(null)
  const renderer = useRef<Compositor | null>(null)
  const [message, setMessage] = useState('正在载入角色…')
  const [playing, play] = useState(false),
    [pos, position] = useState(0)
  const [w, h] = sizes[p.stage.resolution]
  const duration = (t?.total_samples ?? 0) / 48000
  const last = useRef<string | undefined>(undefined)
  const target = useRef(0)
  const latest = useRef(props)
  latest.current = props
  const [generation, reload] = useState(0)
  useEffect(() => {
    const stage = new Compositor(
      canvas.current!,
      latest.current,
      true,
      test?.side,
    )
    setMessage('正在载入角色…')
    renderer.current = stage
    stage
      .init()
      .then(() => {
        if (stage.closed) return
        stage.scene = latest.current
        setMessage('')
        draw(
          audio.current && !audio.current.paused
            ? audio.current.currentTime
            : target.current,
          true,
        )
      })
      .catch((e) => {
        if (!stage.closed) setMessage(String(e))
      })
    return () => {
      stage.dispose()
      renderer.current = null
    }
  }, [
    p.cast.left.character_id,
    p.cast.right.character_id,
    p.stage.resolution,
    p.stage.fps,
    generation,
  ])
  function draw(sec: number, force = false) {
    const s = renderer.current
    if (!s || s.closed || s.current < 0) return
    const props = latest.current,
      t = props.timeline
    s.scene = props
    const f = Math.min(
      (t?.total_frames ?? 1) - 1,
      Math.floor(sec * props.project.stage.fps + 1e-4),
    )
    if (f > s.current) {
      for (let i = s.current + 1; i <= f; i++) s.step(i, props.test, i === f)
    } else if (force || props.test || f < s.current) s.step(f, props.test)
    const active = t?.segments.find(
      (seg) => sec * 48000 >= seg.start_sample && sec * 48000 < seg.end_sample,
    )
    if (active && last.current !== active.line_id) {
      last.current = active.line_id
      props.select?.(active.line_id)
    }
    target.current = sec
    position(sec)
  }
  useEffect(() => {
    draw(
      audio.current && !audio.current.paused
        ? audio.current.currentTime
        : target.current,
      true,
    )
  }, [p, people, test])
  useEffect(() => {
    if (!playing) return
    let handle = 0
    const tick = () => {
      draw(audio.current?.currentTime ?? 0)
      handle = requestAnimationFrame(tick)
    }
    handle = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(handle)
  }, [playing])
  useEffect(() => {
    const a = audio.current!
    if (!a) return
    a.pause()
    target.current = 0
    position(0)
    last.current = undefined
    if ((renderer.current?.current ?? 0) > 0) reload((v) => v + 1)
    else draw(0, true)
  }, [t?.build_id])
  function jump(sec: number) {
    const a = audio.current!
    if (!a) return
    a.pause()
    a.currentTime = sec
    target.current = sec
    position(sec)
    const s = renderer.current
    if (s && s.current > Math.floor(sec * p.stage.fps + 1e-4)) {
      reload((x) => x + 1)
      return
    }
    draw(sec)
  }
  useEffect(() => {
    const seg = t?.segments.find((item) => item.line_id === seek?.id)
    if (seg)
      jump(Math.ceil((seg.start_sample * p.stage.fps) / 48000) / p.stage.fps)
  }, [seek])
  const sideColors = ['#a397ff', '#62d4c8']
  return (
    <div className="player">
      <div
        className="screen"
        style={{ aspectRatio: w + '/' + h, maxWidth: h > w ? '270px' : '100%' }}
      >
        <canvas ref={canvas} />
        {message && <div className="loading">{message}</div>}
        <button
          className="expand"
          title="全屏"
          onClick={() => canvas.current?.requestFullscreen()}
        >
          <svg
            width="17"
            height="17"
            viewBox="0 0 18 18"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.6"
          >
            <path d="M2 7V2H7M11 2H16V7M16 11V16H11M7 16H2V11" />
          </svg>
        </button>
      </div>
      {!test && (
        <>
          <audio
            ref={audio}
            src={
              t
                ? '/api/projects/' + p.id + '/builds/' + t.build_id + '/audio'
                : undefined
            }
            onPlay={() => play(true)}
            onPause={() => play(false)}
            onEnded={() => draw(duration)}
          />
          <div className="transport">
            <button
              className="plain"
              aria-label="回到开头"
              onClick={() => jump(0)}
            >
              Ⅰ◀
            </button>
            <button
              className="play"
              aria-label={playing ? '暂停' : '播放'}
              disabled={!t || !!message}
              onClick={() => {
                const a = audio.current!
                if (!a) return
                if (playing) a.pause()
                else {
                  if (a.ended) jump(0)
                  void a.play().catch(() => setMessage('音频加载失败'))
                }
              }}
            >
              {playing ? 'Ⅱ' : '▶'}
            </button>
            <code>
              {time(pos)} <span>/ {time(duration)}</span>
            </code>
            <input
              type="range"
              aria-label="定位"
              min={0}
              max={duration}
              step={0.01}
              value={pos}
              onChange={(e) => jump(+e.target.value)}
            />
            <small>{p.stage.fps} FPS</small>
          </div>
          <div className="tracks">
            {sides.map((side, i) => (
              <div className="track" key={side}>
                <span style={{ color: sideColors[i] }}>
                  {people[p.cast[side].character_id].name}
                </span>
                <div className="rail">
                  {t?.segments.map(
                    (seg, j) =>
                      seg.speaker === p.cast[side].character_id && (
                        <button
                          key={j}
                          title={p.lines[j]?.text}
                          onClick={() =>
                            jump(
                              Math.ceil(
                                (seg.start_sample * p.stage.fps) / 48000,
                              ) / p.stage.fps,
                            )
                          }
                          style={{
                            background: seg.ready ? sideColors[i] : '#54566c',
                            left:
                              (seg.start_sample / t.total_samples) * 100 + '%',
                            width:
                              ((seg.end_sample - seg.start_sample) /
                                t.total_samples) *
                                100 +
                              '%',
                          }}
                        >
                          {seg.mouth_curve
                            .filter(
                              (_, k) =>
                                k % Math.ceil(seg.mouth_curve.length / 32) ===
                                0,
                            )
                            .map((v, k) => (
                              <i
                                key={k}
                                style={{ height: Math.max(10, v * 100) + '%' }}
                              />
                            ))}
                        </button>
                      ),
                  )}
                  <b
                    style={{
                      left: (duration ? (pos / duration) * 100 : 0) + '%',
                    }}
                  />
                </div>
              </div>
            ))}
          </div>
        </>
      )}
    </div>
  )
}

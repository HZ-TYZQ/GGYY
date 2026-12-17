import { useState, useEffect, useRef } from 'react'
import { createRoot } from 'react-dom/client'
import { api, upload } from './api'
import {
  uid,
  sides,
  sizes,
  type Project,
  type Person,
  type Timeline,
  type Line,
  type Stage,
} from './types'
import { Player } from './Player'
import { Models, type Engine } from './Models'
import { Characters } from './Characters'
import './studio.css'

function App() {
  const [page, tab] = useState('演播台'),
    [message, notify] = useState(''),
    [available, demo] = useState(false)
  const [people, cast] = useState<Record<string, Person>>({}),
    [projects, list] = useState<Project[]>([])
  const [p, setProject] = useState<Project>(),
    [timeline, setTimeline] = useState<Timeline | null>(null)
  const [selected, select] = useState(''),
    [seek, jump] = useState<{ id: string }>()
  const [dialog, modal] = useState(''),
    [source, script] = useState(''),
    [parsed, preview] = useState<{ lines: Line[]; warnings: string[] }>()
  const [saving, status] = useState(''),
    [busy, loading] = useState(false),
    [settings, configure] = useState<any>(),
    [health, setHealth] = useState<any>()
  const [jobs, history] = useState<any[]>([]),
    [engines, catalog] = useState<Engine[]>([])
  const current = useRef<Project | undefined>(undefined),
    version = useRef(0),
    saved = useRef(0)
  const pending = useRef(Promise.resolve())
  const timer = useRef<number>(0)
  const chars = Object.values(people)
  const scene =
    p && sides.every((s) => people[p.cast[s].character_id])
      ? { project: p, people, timeline }
      : undefined
  const base = 'projects/' + p?.id
  function error(e: unknown) {
    notify(e instanceof Error ? e.message : String(e))
  }
  async function run(job: () => Promise<void>) {
    loading(true)
    notify('')
    try {
      await job()
    } catch (e) {
      error(e)
    } finally {
      loading(false)
    }
  }
  async function refresh() {
    const [a, b] = await Promise.all([api('characters'), api('projects')])
    cast(
      Object.fromEntries(
        a.filter((c: any) => !c.error).map((c: Person) => [c.id, c]),
      ),
    )
    list(b)
    return b
  }
  async function rebuild(v: Project) {
    if (!v.lines.length) {
      setTimeline(null)
      return
    }
    const t = await api(
      'projects/' + v.id + '/build?revision=' + v.revision,
      'POST',
    )
    if (current.current === v) setTimeline(t)
  }
  async function open(v: Project) {
    clearTimeout(timer.current)
    version.current = saved.current = 0
    current.current = v
    setProject(v)
    setTimeline(null)
    select(v.lines[0]?.id ?? '')
    jump(undefined)
    localStorage.setItem('project', v.id)
    tab('演播台')
    modal('')
    status('已保存')
    await rebuild(v)
  }
  useEffect(() => {
    void run(async () => {
      demo((await api('session')).demo)
      const data = await refresh()
      configure(await api('settings'))
      setHealth(await api('system/status'))
      const v =
        data.find(
          (x: any) => !x.error && x.id === localStorage.getItem('project'),
        ) ?? data.find((x: any) => !x.error)
      if (v) await open(v)
    })
  }, [])
  useEffect(() => {
    const unload = (e: BeforeUnloadEvent) => {
      if (version.current !== saved.current) e.preventDefault()
    }
    window.addEventListener('beforeunload', unload)
    return () => window.removeEventListener('beforeunload', unload)
  }, [])
  function flush() {
    clearTimeout(timer.current)
    const job = pending.current.then(async () => {
      const v = current.current,
        n = version.current
      if (!v || n === saved.current) return
      status('保存中…')
      try {
        const updated = await api('projects/' + v.id, 'PUT', v)
        if (current.current?.id !== v.id) return
        saved.current = n
        const next =
          version.current === n
            ? updated
            : { ...current.current, revision: updated.revision }
        setProject(next)
        current.current = next
        list((old) => old.map((x) => (x.id === next.id ? next : x)))
        status(n === version.current ? '已保存' : '编辑中')
        if (version.current === n) await rebuild(next)
      } catch (e) {
        status('未保存')
        throw e
      }
    })
    pending.current = job.catch(error)
    return job
  }
  function edit(change: Partial<Project>) {
    if (!current.current) return
    current.current = { ...current.current, ...change }
    setProject(current.current)
    version.current++
    status('编辑中')
    clearTimeout(timer.current)
    timer.current = window.setTimeout(() => void flush().catch(error), 1000)
  }
  function lineEdit(i: number, change: Partial<Line>) {
    edit({
      lines: current.current!.lines.map((l, j) =>
        j === i ? { ...l, ...change } : l,
      ),
    })
  }
  function go(name: string) {
    run(async () => {
      await flush()
      tab(name)
      if (name === '导出中心') history(await api('exports'))
    })
  }
  useEffect(() => {
    if (
      !jobs.some((x) =>
        ['running', 'queued', 'cancelling', 'verifying'].includes(x.state),
      )
    )
      return
    const id = setTimeout(() => api('exports').then(history).catch(error), 1000)
    return () => clearTimeout(id)
  }, [jobs])
  const btnDemo = available && (
    <button
      onClick={() =>
        run(async () => {
          await flush()
          const v = await api('demo', 'POST')
          await refresh()
          await open(v)
        })
      }
    >
      载入本机双人示例
    </button>
  )
  const creator = (
    <button className="primary" onClick={() => modal('新建工程')}>
      ＋ 新建工程
    </button>
  )
  function stageOptions(stage: Stage, update: (s: Stage) => void) {
    return (
      <div className="options">
        <label>
          画面规格
          <select
            value={stage.resolution}
            onChange={(e) => update({ ...stage, resolution: e.target.value })}
          >
            {Object.entries(sizes).map(([k, [w, h]]) => (
              <option key={k} value={k}>
                {w} × {h}
              </option>
            ))}
          </select>
        </label>
        <label>
          帧率
          <select
            value={stage.fps}
            onChange={(e) => update({ ...stage, fps: +e.target.value })}
          >
            <option>30</option>
            <option>60</option>
          </select>
        </label>
        <label>
          背景
          <select
            value={stage.background}
            onChange={(e) =>
              update({
                ...stage,
                background: e.target.value,
                format: e.target.value === 'transparent' ? 'webm' : 'mp4',
              })
            }
          >
            {Object.entries({
              studio: '演播室',
              green: '绿幕',
              solid: '纯色',
              transparent: '透明',
            }).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </select>
        </label>
        {stage.background === 'solid' && (
          <input
            type="color"
            value={stage.color}
            onChange={(e) => update({ ...stage, color: e.target.value })}
          />
        )}
        <label>
          格式
          <select
            value={stage.format}
            onChange={(e) => update({ ...stage, format: e.target.value })}
          >
            {stage.background === 'transparent' ? (
              <>
                <option value="webm">WebM · VP9</option>
                <option value="mov">MOV · 4444</option>
              </>
            ) : (
              <option value="mp4">MP4 · H.264</option>
            )}
          </select>
        </label>
      </div>
    )
  }
  return (
    <>
      <header>
        <div className="brand">
          <b>
            <i />
            <i />
            <i />
            <i />
            <i />
          </b>
          GGYY <span>STUDIO</span>
        </div>
        <nav>
          {['演播台', '角色工坊', '模型中心', '导出中心', '系统设置'].map(
            (x) => (
              <button
                key={x}
                className={x === page ? 'here' : ''}
                onClick={() => go(x)}
              >
                {x}
              </button>
            ),
          )}
        </nav>
        <small className="offline">●　{busy ? '处理中' : '本地工作台'}</small>
      </header>
      {message && (
        <div role="alert" onClick={() => notify('')}>
          {message}　×
        </div>
      )}
      {health && (health.ffmpeg_missing?.length > 0 || !health.browser) && (
        <div className="bar">
          {health.ffmpeg_missing?.length > 0 ? (
            <>
              <small>
                视频工具检查未通过的项目为 {health.ffmpeg_missing.join('、')}。
              </small>
              {page !== '模型中心' && (
                <button className="link" onClick={() => go('模型中心')}>
                  去模型中心一键补齐 →
                </button>
              )}
            </>
          ) : null}
          {!health.browser ? (
            <small>
              环境提醒：未检测到 Chrome / Edge / Chromium
              浏览器，导出成片前请先安装浏览器。
            </small>
          ) : null}
        </div>
      )}
      <main>
        {page === '演播台' &&
          (p && scene ? (
            <>
              <div className="bar">
                <button className="title" onClick={() => modal('工程管理')}>
                  {p.title}　⌄
                </button>
                <small>{saving}</small>
                <div className="spacer" />
                <button onClick={() => run(flush)}>保存</button>
                <button onClick={() => modal('舞台设置')}>舞台设置</button>
                <button className="primary" onClick={() => modal('导出视频')}>
                  ↑　导出视频
                </button>
              </div>
              <div className="workspace">
                <div className="left">
                  <section>
                    <div className="sectionTitle">
                      <h2>舞台预览</h2>
                      <small>
                        {sizes[p.stage.resolution].join(' × ')}　·　
                        {p.stage.format.toUpperCase()}
                      </small>
                    </div>
                    <Player
                      key={p.id}
                      {...scene}
                      select={(id) => {
                        select(id)
                        document
                          .getElementById(id)
                          ?.scrollIntoView({ block: 'nearest' })
                      }}
                      seek={seek}
                    />
                  </section>
                  <section>
                    <div className="sectionTitle">
                      <h2>角色布局</h2>
                      <button className="link" onClick={() => go('角色工坊')}>
                        角色工坊 ↗
                      </button>
                    </div>
                    {sides.map((s, i) => {
                      const slot = p.cast[s],
                        c = people[slot.character_id]
                      return (
                        <div className={'placement ' + s} key={s}>
                          <strong>{c.name}</strong>
                          {(['x', 'y', 'scale', 'mouth_max'] as const).map(
                            (k, j) => (
                              <label key={k}>
                                {['水平', '垂直', '大小', '嘴型'][j]}
                                <input
                                  type="range"
                                  step=".01"
                                  min={
                                    k === 'scale' || k === 'mouth_max' ? 0.1 : 0
                                  }
                                  max={[1, 2, 4, 3][j]}
                                  value={slot[k] ?? c.mouth_max}
                                  onChange={(e) =>
                                    edit({
                                      cast: {
                                        ...p.cast,
                                        [s]: { ...slot, [k]: +e.target.value },
                                      },
                                    })
                                  }
                                />
                              </label>
                            ),
                          )}
                        </div>
                      )
                    })}
                  </section>
                </div>
                <section className="script">
                  <div className="sectionTitle">
                    <h2>
                      剧本 <small>{p.lines.length} 句</small>
                    </h2>
                    <div className="row">
                      <button
                        className="link"
                        onClick={() =>
                          run(async () => {
                            await flush()
                            script((await api(base + '/text')).text)
                            preview(undefined)
                            modal('文本导入')
                          })
                        }
                      >
                        文本导入
                      </button>
                      <button
                        onClick={() =>
                          run(async () => {
                            catalog(await api('models/catalog'))
                            modal('配音设置')
                          })
                        }
                      >
                        配音设置
                      </button>
                    </div>
                  </div>
                  <div className="rows">
                    {p.lines.map((l, i) => {
                      const c = people[l.speaker],
                        left = p.cast.left.character_id === l.speaker
                      const seg = timeline?.segments.find(
                        (s) => s.line_id === l.id,
                      )
                      return (
                        <article
                          key={l.id}
                          id={l.id}
                          className={
                            (left ? 'leftSide' : 'right') +
                            (l.id === selected ? ' current' : '')
                          }
                          onFocus={() => select(l.id)}
                        >
                          <div className="linebar">
                            <button
                              className="index"
                              title="跳转到本句"
                              onClick={() => {
                                select(l.id)
                                jump({ id: l.id })
                              }}
                            >
                              {String(i + 1).padStart(2, '0')}
                            </button>
                            <select
                              aria-label="说话人"
                              value={l.speaker}
                              className="speaker"
                              onChange={(e) =>
                                lineEdit(i, {
                                  speaker: e.target.value,
                                  emotion: null,
                                  voice_preset:
                                    people[e.target.value].default_voice_id,
                                  import_sha256: null,
                                  audio_source: 'tts',
                                })
                              }
                            >
                              {sides.map((s) => {
                                const v = people[p.cast[s].character_id]
                                return (
                                  <option value={v.id} key={s}>
                                    {v.name}
                                  </option>
                                )
                              })}
                            </select>
                            <select
                              aria-label="情绪"
                              value={l.emotion ?? ''}
                              onChange={(e) =>
                                lineEdit(i, { emotion: e.target.value || null })
                              }
                            >
                              <option value="">中性</option>
                              {Object.entries(c.emotions).map(([k, v]) => (
                                <option key={k} value={k}>
                                  {v.label}
                                </option>
                              ))}
                            </select>
                            <div className="spacer" />
                            <label className="attach" title="替换本句音频">
                              {seg?.ready
                                ? (
                                    (seg.end_sample - seg.start_sample) /
                                    48000
                                  ).toFixed(2) + ' s'
                                : '＋ 音频'}
                              <input
                                hidden
                                type="file"
                                accept=".wav,.mp3,.flac"
                                onChange={(e) => {
                                  const f = e.target.files?.[0]
                                  if (f)
                                    run(async () => {
                                      const data = await upload(
                                        base + '/audio',
                                        f,
                                      )
                                      const idx =
                                        current.current!.lines.findIndex(
                                          (x) => x.id === l.id,
                                        )
                                      if (idx >= 0)
                                        lineEdit(idx, {
                                          ...data,
                                          audio_source: 'manual',
                                        })
                                    })
                                }}
                              />
                            </label>
                            <button
                              className="plain"
                              aria-label="台词选项"
                              onClick={() => {
                                select(l.id)
                                modal('编辑台词')
                              }}
                            >
                              •••
                            </button>
                          </div>
                          <textarea
                            aria-label={'台词 ' + (i + 1)}
                            rows={1}
                            value={l.text}
                            onChange={(e) =>
                              lineEdit(i, { text: e.target.value })
                            }
                            placeholder="输入台词…"
                          />
                        </article>
                      )
                    })}
                  </div>
                  <div className="row footer">
                    <button
                      onClick={() => {
                        const speaker =
                          p.cast[sides[p.lines.length % 2]].character_id
                        const id = uid()
                        edit({
                          lines: [
                            ...p.lines,
                            {
                              id,
                              speaker,
                              text: '',
                              emotion: null,
                              voice_preset: people[speaker].default_voice_id,
                              seed: 42,
                              pause_after_ms: 350,
                              audio_source: 'tts',
                            },
                          ],
                        })
                        setTimeout(
                          () =>
                            document
                              .getElementById(id)
                              ?.querySelector('textarea')
                              ?.focus(),
                          50,
                        )
                      }}
                    >
                      ＋ 添加台词
                    </button>
                    <button
                      disabled={
                        busy ||
                        p.engine_id === 'manual' ||
                        !p.lines.some((l) => l.audio_source === 'tts')
                      }
                      title={
                        p.engine_id === 'manual'
                          ? '在配音设置中选择引擎'
                          : '仅合成需要配音的句子'
                      }
                      className="primary"
                      onClick={() =>
                        run(async () => {
                          await flush()
                          const snapshot = current.current!
                          if (
                            snapshot.id !== p.id ||
                            version.current !== saved.current
                          )
                            throw Error('请等待当前工程保存完成')
                          const rev = snapshot.revision
                          let service
                          if (snapshot.engine_id === 'http_api') {
                            service = (await api('settings')).http_api
                            if (!service)
                              throw Error('请先在系统设置中配置 HTTP 配音服务')
                            if (current.current !== snapshot)
                              throw Error('工程已更新，请重新确认')
                            const lines = snapshot.lines.filter(
                              (l) => l.audio_source === 'tts',
                            )
                            if (
                              !confirm(
                                '向 ' +
                                  service.endpoint +
                                  ' 发送最多 ' +
                                  lines.length +
                                  ' 句台词？\n模型 ' +
                                  service.model +
                                  ' · 左右声线 ' +
                                  service.left_voice +
                                  ' / ' +
                                  service.right_voice +
                                  '\n发送文本、语言、声线、模型名和随机种子。本地参考录音不会上传。\n\n' +
                                  lines.map((l) => l.text).join('\n'),
                              )
                            )
                              return
                          }
                          const result = await api(
                            base + '/synthesize?revision=' + rev,
                            'POST',
                            service,
                          )
                          if (
                            current.current?.id === result.id &&
                            current.current?.revision === rev &&
                            version.current === saved.current
                          )
                            await rebuild(current.current!)
                        })
                      }
                    >
                      合成未配音台词
                    </button>
                  </div>
                </section>
              </div>
            </>
          ) : (
            <section className="welcome">
              <small>GGYY　/　LIVE2D STUDIO</small>
              <h1>创建双人演播工程</h1>
              <p>导入两个 Live2D 角色，编写对话并为每句台词配音。</p>
              <div className="row wrap">
                {chars.length >= 2 ? (
                  creator
                ) : (
                  <button className="primary" onClick={() => go('角色工坊')}>
                    导入角色
                  </button>
                )}
                {btnDemo}
                <button onClick={() => modal('工程管理')}>打开工程</button>
              </div>
            </section>
          ))}
        {page === '角色工坊' && (
          <Characters characters={chars} run={run} refresh={refresh} />
        )}
        {page === '系统设置' && settings && (
          <section>
            <h2>新工程默认设置</h2>
            {stageOptions(settings.render, (render) =>
              configure({ ...settings, render }),
            )}
            <div className="row">
              <select
                value={settings.gpu_mode}
                onChange={(e) =>
                  configure({ ...settings, gpu_mode: e.target.value })
                }
              >
                <option value="auto">自动选择 GPU</option>
                <option value="hardware">硬件加速</option>
                <option value="swiftshader">SwiftShader</option>
              </select>
              <button
                className="primary"
                onClick={() =>
                  run(async () => {
                    configure(await api('settings', 'PUT', settings))
                    notify('设置已保存')
                  })
                }
              >
                保存设置
              </button>
            </div>
            <h3>外部 HTTP 配音服务</h3>
            <p>
              基础协议使用 POST
              JSON，服务应直接返回音频。只支持无需鉴权的接口。远程地址须使用
              HTTPS，地址中请勿填写密钥。
            </p>
            {settings.http_api ? (
              <>
                <div className="options">
                  {Object.entries({
                    endpoint: '完整接口地址',
                    model: '模型名',
                    version: '模型版本（用于缓存）',
                    left_voice: '左侧声线 ID',
                    right_voice: '右侧声线 ID',
                  }).map(([key, label]) => (
                    <label key={key}>
                      {label}
                      <input
                        value={settings.http_api[key]}
                        placeholder={
                          key === 'endpoint'
                            ? 'http://127.0.0.1:9000/tts'
                            : label
                        }
                        onChange={(e) =>
                          configure({
                            ...settings,
                            http_api: {
                              ...settings.http_api,
                              [key]: e.target.value,
                            },
                          })
                        }
                      />
                    </label>
                  ))}
                </div>
                <div className="row">
                  <button
                    className="primary"
                    onClick={() =>
                      run(async () => {
                        configure(await api('settings', 'PUT', settings))
                        notify('设置已保存')
                      })
                    }
                  >
                    保存设置
                  </button>
                  <button
                    onClick={() =>
                      run(async () => {
                        configure(
                          await api('settings', 'PUT', {
                            ...settings,
                            http_api: null,
                          }),
                        )
                        notify('已清除 HTTP 服务配置')
                      })
                    }
                  >
                    清除服务配置
                  </button>
                </div>
              </>
            ) : (
              <button
                onClick={() =>
                  configure({
                    ...settings,
                    http_api: {
                      endpoint: '',
                      model: '',
                      version: '',
                      left_voice: '',
                      right_voice: '',
                    },
                  })
                }
              >
                配置外部服务
              </button>
            )}
            <h3>环境自检</h3>
            {Object.entries(health ?? {}).map(([k, v]) => (
              <p key={k}>
                {Array.isArray(v)
                  ? '未通过检查的工具或格式　' + (v.join('、') || '无')
                  : k + '　' + (v ? '可用' : '未就绪')}
              </p>
            ))}
            <p>LLM 预留接口 · V1 暂未启用</p>
          </section>
        )}
        {page === '模型中心' && (
          <Models
            characters={chars}
            run={run}
            configure={configure}
            engines={engines}
            catalog={catalog}
            defaultMirror={settings?.mirror ?? 'auto'}
            workshop={() => go('角色工坊')}
            service={() => go('系统设置')}
            health={health}
            setHealth={setHealth}
          />
        )}
        {page === '导出中心' && (
          <section>
            <h2>导出中心</h2>
            {!jobs.length && (
              <p>还没有导出记录。请在演播台选择「导出视频」。</p>
            )}
            {jobs.map((j) => (
              <div className="row wrap pad" key={j.id}>
                <strong>{j.title}</strong>
                <small>{j.spec}</small>
                <span>
                  {j.error ||
                    (
                      {
                        succeeded: '已完成',
                        failed: '失败',
                        cancelled: '已取消',
                        queued: '排队中',
                        running: '渲染中',
                        verifying: '校验中',
                        cancelling: '取消中',
                      } as Record<string, string>
                    )[j.state] ||
                    j.state}
                </span>
                {j.state === 'succeeded' ? (
                  <>
                    <a
                      href={'/api/exports/' + j.id + '/preview'}
                      target="_blank"
                    >
                      {j.format === 'mp4' ? '播放' : '棋盘格预览'}
                    </a>
                    <a
                      href={'/api/exports/' + j.id}
                      download={j.title + '.' + j.format}
                    >
                      下载原片
                    </a>
                    <button
                      onClick={() => {
                        if (confirm('删除此成片？'))
                          run(async () => {
                            await api('exports/' + j.id, 'DELETE')
                            history(await api('exports'))
                          })
                      }}
                    >
                      删除
                    </button>
                  </>
                ) : (
                  ['queued', 'running'].includes(j.state) && (
                    <>
                      <progress value={j.done} max={j.total} />
                      {j.done}/{j.total}{' '}
                      {j.fps && (
                        <small>
                          {j.fps} fps · 约 {j.eta} 秒
                        </small>
                      )}
                      <button
                        onClick={() =>
                          run(async () => {
                            await api('render/jobs/' + j.id, 'DELETE')
                          })
                        }
                      >
                        取消
                      </button>
                    </>
                  )
                )}
              </div>
            ))}
          </section>
        )}
      </main>
      {dialog && (
        <div
          className="overlay"
          onMouseDown={(e) => {
            if (e.target === e.currentTarget) modal('')
          }}
        >
          <section className="dialog">
            <div className="sectionTitle">
              <h2>{dialog}</h2>
              <button className="plain" onClick={() => modal('')}>
                ✕
              </button>
            </div>
            {dialog === '工程管理' && (
              <>
                {projects.map((x: any) => (
                  <div className="row pad" key={x.id}>
                    {x.error ? (
                      <>
                        {x.error}
                        {x.recoverable && (
                          <button
                            onClick={() =>
                              run(async () => {
                                const v = await api(
                                  'projects/' + x.id + '/restore',
                                  'POST',
                                )
                                await refresh()
                                await open(v)
                              })
                            }
                          >
                            恢复上一版
                          </button>
                        )}
                      </>
                    ) : (
                      <button
                        onClick={() =>
                          run(async () => {
                            if (saving === '未保存') {
                              if (!confirm('放弃本地修改并重新加载？')) return
                            } else await flush()
                            await open(await api('projects/' + x.id))
                          })
                        }
                      >
                        {x.title} · {x.lines.length} 句
                      </button>
                    )}
                  </div>
                ))}
                <div className="row wrap">
                  {creator}
                  {btnDemo}
                  {p && (
                    <>
                      <button
                        onClick={() => {
                          const title = prompt('工程名称', p.title)
                          if (title) {
                            edit({ title })
                            modal('')
                          }
                        }}
                      >
                        重命名
                      </button>
                      <button
                        onClick={() =>
                          run(async () => {
                            const title = prompt('另存为', p.title + ' 副本')
                            if (!title) return
                            const v = await api(
                              'projects?copy_from=' + p.id,
                              'POST',
                              { ...p, id: uid(), title },
                            )
                            await refresh()
                            await open(v)
                          })
                        }
                      >
                        另存为
                      </button>
                    </>
                  )}
                </div>
              </>
            )}
            {dialog === '新建工程' && (
              <form
                className="stack"
                onSubmit={(e) => {
                  e.preventDefault()
                  const data = new FormData(e.currentTarget)
                  run(async () => {
                    await flush()
                    const v = await api('projects', 'POST', {
                      title: data.get('title'),
                      cast: {
                        left: { character_id: data.get('left'), x: 0.26 },
                        right: {
                          character_id: data.get('right'),
                          x: 0.74,
                          z_index: 1,
                        },
                      },
                      stage: settings.render,
                      engine_id: settings.default_engine,
                    })
                    await refresh()
                    await open(v)
                  })
                }}
              >
                <input required name="title" placeholder="输入工程名称" />
                {sides.map((s, i) => (
                  <label key={s}>
                    {i ? '右侧角色' : '左侧角色'}
                    <select name={s} required defaultValue={chars[i]?.id}>
                      {chars.map((c) => (
                        <option value={c.id} key={c.id}>
                          {c.name}
                        </option>
                      ))}
                    </select>
                  </label>
                ))}
                <button className="primary" disabled={chars.length < 2}>
                  {chars.length < 2 ? '请先在工坊导入两个角色' : '创建工程'}
                </button>
              </form>
            )}
            {dialog === '文本导入' && (
              <div className="stack">
                <p>
                  每行一句，格式为
                  角色(音色)[情绪]：台词。导入将替换现有台词和配音。
                </p>
                <textarea
                  rows={10}
                  value={source}
                  onChange={(e) => {
                    preview(undefined)
                    script(e.target.value)
                  }}
                />
                {parsed ? (
                  <>
                    <p>{parsed.warnings.join(' · ')}</p>
                    <button
                      className="primary"
                      onClick={() => {
                        edit({ lines: parsed.lines })
                        modal('')
                      }}
                    >
                      确认替换为 {parsed.lines.length} 句
                    </button>
                  </>
                ) : (
                  <button
                    onClick={() =>
                      run(async () =>
                        preview(
                          await api(base + '/parse', 'POST', { text: source }),
                        ),
                      )
                    }
                  >
                    解析检查
                  </button>
                )}
              </div>
            )}
            {p && (dialog === '舞台设置' || dialog === '导出视频') && (
              <>
                {stageOptions(p.stage, (stage) => edit({ stage }))}
                {dialog === '导出视频' ? (
                  <button
                    className="primary"
                    disabled={
                      !!health &&
                      (!health.browser ||
                        !health.ffmpeg ||
                        !health.ffprobe ||
                        health.ffmpeg_missing?.includes(p.stage.format))
                    }
                    onClick={() =>
                      run(async () => {
                        await flush()
                        await api('render/jobs', 'POST', {
                          project_id: p.id,
                          revision: current.current!.revision,
                        })
                        modal('')
                        go('导出中心')
                      })
                    }
                  >
                    开始导出
                  </button>
                ) : (
                  <button onClick={() => modal('')}>完成</button>
                )}
              </>
            )}
            {p && dialog === '配音设置' && (
              <div className="stack">
                <select
                  value={p.engine_id}
                  onChange={(e) => {
                    const count = p.lines.filter(
                      (l) => l.audio_source === 'tts',
                    ).length
                    if (
                      !count ||
                      confirm(
                        '切换配音引擎会影响 ' +
                          count +
                          ' 句台词。手动音频会保留，是否继续？',
                      )
                    )
                      edit({ engine_id: e.target.value })
                  }}
                >
                  <option value="manual">手动上传音频</option>
                  <option
                    value="http_api"
                    disabled={!settings?.http_api?.endpoint}
                  >
                    外部 HTTP 配音
                    {!settings?.http_api?.endpoint ? ' · 未配置' : ''}
                  </option>
                  {engines.map((e) => (
                    <option
                      key={e.id}
                      value={e.id}
                      disabled={e.status !== 'ready'}
                    >
                      {e.title}
                      {e.status !== 'ready' ? ' · 未验证' : ''}
                    </option>
                  ))}
                </select>
                <p>
                  {p.engine_id === 'http_api'
                    ? '使用系统设置中的左右声线。每次发送前会显示目标地址和待配音台词。'
                    : '本地引擎需要已授权的参考音色。请在角色工坊添加后，到模型中心完成试音。'}
                  手动上传的音频会保留。
                </p>
                <button onClick={() => modal('')}>完成</button>
              </div>
            )}
            {p &&
              dialog === '编辑台词' &&
              (() => {
                const i = p.lines.findIndex((l) => l.id === selected),
                  l = p.lines[i]
                if (!l) return null
                const move = (offset: number) => {
                  const lines = [...p.lines]
                  lines.splice(i, 1)
                  lines.splice(i + offset, 0, l)
                  edit({ lines })
                }
                return (
                  <div className="stack">
                    <p>{l.text}</p>
                    <label>
                      句后停顿（毫秒）
                      <input
                        type="number"
                        min={0}
                        value={l.pause_after_ms}
                        onChange={(e) =>
                          lineEdit(i, { pause_after_ms: +e.target.value })
                        }
                      />
                    </label>
                    <label>
                      音色
                      <select
                        value={l.voice_preset ?? ''}
                        onChange={(e) =>
                          lineEdit(i, { voice_preset: e.target.value || null })
                        }
                      >
                        <option value="">默认音色</option>
                        {Object.entries(people[l.speaker].voices).map(
                          ([k, v]) => (
                            <option key={k} value={k}>
                              {v.name}
                            </option>
                          ),
                        )}
                      </select>
                    </label>
                    <div className="row wrap">
                      <button disabled={!i} onClick={() => move(-1)}>
                        上移
                      </button>
                      <button
                        disabled={i === p.lines.length - 1}
                        onClick={() => move(1)}
                      >
                        下移
                      </button>
                      <button
                        onClick={() => {
                          lineEdit(i, {
                            audio_source: 'tts',
                            import_sha256: null,
                            seed: Math.floor(Math.random() * 2 ** 31),
                          })
                          modal('')
                        }}
                      >
                        清除配音并换 Seed
                      </button>
                      <button
                        onClick={() => {
                          edit({ lines: p.lines.filter((x) => x.id !== l.id) })
                          modal('')
                        }}
                      >
                        删除台词
                      </button>
                    </div>
                  </div>
                )
              })()}
          </section>
        </div>
      )}
    </>
  )
}
createRoot(document.getElementById('root')!).render(<App />)

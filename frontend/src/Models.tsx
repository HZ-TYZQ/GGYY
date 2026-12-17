import { useEffect, useState } from 'react'
import { api } from './api'
import type { Person } from './types'

const labels: Record<string, string> = {
  ready: '试音通过',
  pending_test: '待试音',
  absent: '未安装',
  discovered: '发现本地环境',
  incomplete: '环境不完整',
  repair_required: '需要复验',
}
const channels: Record<string, string> = {
  torch: 'PyTorch',
  pypi: 'PyPI',
  source: '源码',
  model: '模型文件',
}
const active = ['queued', 'running', 'verifying', 'cancelling']
type GPU = {
  id: number
  name: string
  driver: string
  free_mib: number
  total_mib: number
}
export type Engine = {
  id: string
  title: string
  status: string
  default: boolean
  missing: string[]
  ownership: 'external' | 'managed' | null
  root_path: string
  pending: { root_path: string; ownership: string } | null
  running: boolean
  can_install: boolean
  gpus: GPU[]
  free_bytes: number
  recommended_vram_gib: number
  estimated_peak_gib: number
}
type Job = {
  engine_id: string
  job_id: string
  state: string
  stage: string
  error: string
  completed: number
  total: number | null
}
type Probe = {
  channel: string
  source: string
  latency_ms: number
  position: number
  error: string | null
}

export function Models({
  characters,
  run,
  configure,
  engines,
  catalog,
  defaultMirror,
  workshop,
  service,
  health,
  setHealth,
}: {
  characters: Person[]
  run: (f: () => Promise<void>) => Promise<void>
  configure: (data: any) => void
  engines: Engine[]
  catalog: (rows: Engine[]) => void
  defaultMirror: string
  workshop: () => void
  service: () => void
  health?: any
  setHealth?: (data: any) => void
}) {
  const [jobs, setJobs] = useState<Job[]>([]),
    [voice, select] = useState(''),
    [mirror, choose] = useState(defaultMirror),
    [proxy, setProxy] = useState('')
  const [pending, setPending] = useState(''),
    [sample, setSample] = useState(''),
    [probes, setProbes] = useState<Probe[]>([])
  const voices = characters.flatMap((c) =>
    Object.entries(c.voices).map(([id, v]) => ({
      id: c.id + '/' + id,
      label: c.name + ' · ' + v.name,
      prompt: v.prompt_text,
    })),
  )
  const selected = voices.find((v) => v.id === voice)
  const device = engines[0]
  const opts = { mirror, proxy: proxy || null }
  async function refresh() {
    const [data, records, settings, sys] = await Promise.all([
      api('models/catalog'),
      api('models/jobs'),
      api('settings'),
      api('system/status'),
    ])
    catalog(data)
    setJobs(records)
    configure(settings)
    setHealth?.(sys)
  }
  function action(name: string, path: string, body?: unknown, method = 'POST') {
    void run(async () => {
      setPending(name)
      try {
        const result = await api('models/' + path, method, body)
        if (result.sample) setSample(result.sample + '?t=' + Date.now())
        if (result.results) setProbes(result.results)
        if (
          method === 'DELETE' &&
          sample.includes('/' + path.split('?')[0] + '/')
        )
          setSample('')
      } finally {
        setPending('')
        await refresh()
      }
    })
  }
  useEffect(() => {
    let live = true
    async function check() {
      const records: Job[] = await api('models/jobs')
      if (!live) return
      if (
        records.some((j) => active.includes(j.state)) ||
        jobs.some((j) => active.includes(j.state))
      )
        await refresh()
      else if (records[0]?.job_id !== jobs[0]?.job_id) await refresh()
    }
    const timer = setInterval(
      () => void check().catch(() => {}),
      jobs.some((j) => active.includes(j.state)) ? 1000 : 3000,
    )
    return () => {
      live = false
      clearInterval(timer)
    }
  }, [jobs])
  useEffect(() => {
    void run(refresh)
  }, [])
  function erase(e: Engine) {
    const target = e.pending || e
    const text =
      target.ownership === 'external'
        ? '解除关联后会保留外部文件。'
        : '将删除此版本的托管文件。'
    if (confirm(text + '工程和音频会保留。\n' + target.root_path))
      action(
        e.id,
        e.id + (e.pending ? '?pending=true' : ''),
        undefined,
        'DELETE',
      )
  }
  return (
    <div className="stack models">
      {health && health.ffmpeg_missing?.length > 0 && (
        <section className="row wrap">
          <div>
            <h2>视频工具或部分格式未就绪</h2>
            <p>
              未通过检查的项目为 {health.ffmpeg_missing.join('、')}
              。可安装便携版 FFmpeg 后重试。
            </p>
          </div>
          <div className="spacer" />
          <button
            className="primary"
            disabled={!!pending}
            onClick={() => action('ffmpeg', 'ffmpeg/install', opts)}
          >
            {pending === 'ffmpeg'
              ? '正在安装 FFmpeg…'
              : '一键安装便携版 FFmpeg'}
          </button>
        </section>
      )}
      <section>
        <div className="row wrap">
          <h2>本机配音引擎</h2>
          <div className="spacer" />
          {health?.ffmpeg &&
            health?.ffprobe &&
            !health.ffmpeg_missing?.length && (
              <small className="offline">FFmpeg 就绪</small>
            )}
          {device && (
            <small>
              可用磁盘 {(device.free_bytes / 1024 ** 3).toFixed(1)} GiB
            </small>
          )}
          <button onClick={() => run(refresh)}>刷新</button>
        </div>
        {device &&
          (device.gpus.length ? (
            device.gpus.map((g) => (
              <p key={g.id}>
                {g.name}　·　驱动 {g.driver}　·　空闲显存 {g.free_mib} /{' '}
                {g.total_mib} MiB
              </p>
            ))
          ) : (
            <p>未检测到 NVIDIA 显卡，仍可上传手动音频。</p>
          ))}
        <div className="row wrap">
          <span>试音音色</span>
          {voices.length > 0 ? (
            <select
              aria-label="试音音色"
              value={voice}
              onChange={(e) => select(e.target.value)}
            >
              <option value="">选择已授权的音色</option>
              {voices.map((v) => (
                <option key={v.id} value={v.id}>
                  {v.label}
                </option>
              ))}
            </select>
          ) : (
            <button className="link" onClick={workshop}>
              去角色工坊添加已授权音色 →
            </button>
          )}
          <small>试音会实际生成一句语音，通过后可用于工程。</small>
          {sample && <audio controls src={sample} />}
        </div>
        <details>
          <summary>下载来源与网络检测</summary>
          <div className="row wrap">
            <select
              aria-label="镜像策略"
              value={mirror}
              onChange={(e) => {
                choose(e.target.value)
                setProbes([])
              }}
            >
              <option value="auto">自动选择来源</option>
              <option value="cn">仅国内源</option>
              <option value="global">仅官方源</option>
            </select>
            <input
              aria-label="代理地址"
              type="password"
              autoComplete="off"
              placeholder="可选 · HTTP 代理地址"
              value={proxy}
              onChange={(e) => setProxy(e.target.value)}
            />
            <button
              disabled={!!pending}
              onClick={() =>
                action('probe', 'network/probe?engine_id=gpt_sovits_v5', opts)
              }
            >
              {pending === 'probe' ? '检测中…' : '检测 GPT-SoVITS 下载渠道'}
            </button>
            <small>代理仅用于本页发起的任务。</small>
          </div>
          {probes.map((r) => (
            <div key={r.channel + r.source + r.position} className="row pad">
              {channels[r.channel]} · {r.source === 'cn' ? '国内' : '官方'}{' '}
              {r.position + 1}
              <span className="spacer" />
              {r.error || r.latency_ms + ' ms'}
            </div>
          ))}
        </details>
      </section>
      <div className="modelGrid">
        {engines.map((e) => {
          const job = jobs.find((j) => j.engine_id === e.id),
            working = job && active.includes(job.state),
            busy = !!pending || working
          const noPrompt =
            e.id === 'gpt_sovits_v5' && selected && !selected.prompt
          return (
            <section key={e.id}>
              <div className="row">
                <h2>{e.title}</h2>
                <div className="spacer" />
                {e.default && <small className="offline">默认</small>}
              </div>
              <p className={e.status === 'ready' ? 'offline' : ''}>
                {labels[e.status]}
                {e.running ? ' · 已载入' : ''}
                {e.pending ? ' · 新版本待试音' : ''}
              </p>
              <small>
                建议显存 {e.recommended_vram_gib} GiB
                {e.can_install
                  ? '　·　安装预留约 ' + e.estimated_peak_gib + ' GiB'
                  : ''}
              </small>
              <p className="modelPath">
                {e.ownership === 'managed'
                  ? '托管目录'
                  : e.ownership
                    ? '外部目录'
                    : '检测目录'}
                　{e.root_path}
              </p>
              {e.missing.length > 0 && (
                <details>
                  <summary>查看缺件或修复提示（{e.missing.length}）</summary>
                  {e.missing.map((f) => (
                    <p className="modelPath" key={f}>
                      {f}
                    </p>
                  ))}
                </details>
              )}
              {e.pending && (
                <p className="modelPath">待验证　{e.pending.root_path}</p>
              )}
              <div className="row wrap">
                {e.status === 'discovered' && (
                  <button
                    className="primary"
                    disabled={busy}
                    onClick={() => action(e.id, e.id + '/adopt')}
                  >
                    关联现有环境
                  </button>
                )}
                {e.ownership && (
                  <button
                    className="primary"
                    disabled={busy || !selected || !!noPrompt}
                    onClick={() => {
                      const [character_id, voice_id] = voice.split('/')
                      action('test' + e.id, e.id + '/test', {
                        character_id,
                        voice_id,
                      })
                    }}
                  >
                    {pending === 'test' + e.id
                      ? '正在试音…'
                      : e.pending
                        ? '验证新版本'
                        : '发声测试'}
                  </button>
                )}
                {e.status === 'ready' && !e.default && (
                  <button
                    disabled={busy}
                    onClick={() => action(e.id, e.id + '/activate')}
                  >
                    设为默认
                  </button>
                )}
                {e.running && (
                  <button
                    disabled={busy}
                    onClick={() => action(e.id, e.id + '/unload')}
                  >
                    释放显存
                  </button>
                )}
                {e.can_install &&
                  !e.pending &&
                  e.ownership !== 'managed' &&
                  !working &&
                  job?.state !== 'paused' && (
                    <button
                      disabled={busy}
                      onClick={() => {
                        if (
                          confirm(
                            '在 Studio 的数据目录安装 ' +
                              e.title +
                              '？将校验可复用的本地文件，缺件时从所选来源下载。',
                          )
                        )
                          action(e.id, e.id + '/install', opts)
                      }}
                    >
                      安装托管副本
                    </button>
                  )}
                {e.ownership && (
                  <button
                    className="plain"
                    disabled={busy}
                    onClick={() => erase(e)}
                  >
                    {e.pending
                      ? '移除候选版本'
                      : e.ownership === 'managed'
                        ? '卸载托管版本'
                        : '解除关联'}
                  </button>
                )}
              </div>
              {noPrompt && <p>该引擎需要带参考文本的音色。</p>}
              {!e.can_install && <small>当前平台仅支持关联已有环境。</small>}
              {job && job.state !== 'succeeded' && (
                <div className="pad">
                  <p>
                    {job.stage}　{job.error || ''}
                  </p>
                  {working && (
                    <progress
                      max={job.total || 1}
                      value={job.total ? job.completed : undefined}
                    />
                  )}
                  <div className="row">
                    {job.state === 'paused' && (
                      <button
                        onClick={() =>
                          action(e.id, 'jobs/' + job.job_id + '/resume', opts)
                        }
                      >
                        恢复安装
                      </button>
                    )}
                    {(working || job.state === 'paused') && (
                      <button
                        disabled={job.state === 'cancelling'}
                        onClick={() =>
                          action(
                            e.id,
                            'jobs/' + job.job_id,
                            undefined,
                            'DELETE',
                          )
                        }
                      >
                        取消安装
                      </button>
                    )}
                  </div>
                </div>
              )}
            </section>
          )
        })}
      </div>
      <section className="row wrap">
        <h2>外部 HTTP 配音</h2>
        <span>使用自有服务和远程声线，无需本地显卡。</span>
        <div className="spacer" />
        <button onClick={service}>前往系统设置</button>
      </section>
      <section className="row wrap">
        <h2>手动音频</h2>
        <span>在演播台逐句上传成品，无需安装引擎。</span>
        <div className="spacer" />
        {engines.some((e) => e.default) ? (
          <button
            disabled={!!pending}
            onClick={() => action('manual', 'manual/activate')}
          >
            设为默认
          </button>
        ) : (
          <small className="offline">默认</small>
        )}
      </section>
    </div>
  )
}

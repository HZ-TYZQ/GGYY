import { useState } from 'react'
import { api } from './api'
import { uid, type Person, type Scene } from './types'
import { Player } from './Player'
type Props = {
  characters: Person[]
  refresh: () => Promise<void>
  run: (cb: () => Promise<void>) => void
}
export function Characters({ characters, refresh, run }: Props) {
  const [id, choose] = useState(''),
    [files, setFiles] = useState<string[]>([]),
    [label, name] = useState('')
  const c = characters.find((v) => v.id === id) ?? characters[0]
  const previewSlot = {
    character_id: c?.id,
    x: 0.5,
    y: 1,
    scale: 1.85,
    z_index: 0,
  }
  const preview: Scene = {
    project: {
      id: 'preview',
      title: '工坊',
      revision: 1,
      engine_id: 'manual',
      lines: [],
      cast: { left: previewSlot, right: previewSlot },
      stage: {
        resolution: '720p',
        fps: 30,
        format: 'mp4',
        background: 'studio',
        color: '#000000',
      },
    },
    people: c ? { [c.id]: c } : {},
    timeline: null,
  }
  const [params, setParams] = useState('{}')
  function change(value: string) {
    choose(value)
    setFiles([])
    name('')
    setParams('{}')
  }
  const save = (data: Person) =>
    run(async () => {
      await api('characters/' + c.id, 'PUT', data)
      await refresh()
      change(c.id)
    })
  let values = {}
  try {
    const obj = JSON.parse(params)
    if (
      obj &&
      typeof obj === 'object' &&
      !Array.isArray(obj) &&
      Object.values(obj).every(Number.isFinite)
    )
      values = obj
  } catch {}
  return (
    <div className="dual">
      <section>
        <h2>角色与表情</h2>
        <form
          className="stack"
          onSubmit={(e) => {
            e.preventDefault()
            const f = e.currentTarget
            run(async () => {
              const body = new FormData(f)
              if (!(body.get('archive') as File).size) body.delete('archive')
              const item = await api('characters', 'POST', body)
              await refresh()
              change(item.id)
              f.reset()
            })
          }}
        >
          <h3>导入 Live2D 角色</h3>
          <input name="name" required placeholder="角色名称" />
          <input
            name="directory"
            placeholder="本机模型目录，或在下方选择 ZIP"
          />
          <input type="file" accept=".zip" name="archive" />
          <button className="primary">导入模型</button>
        </form>
        {c && (
          <>
            <div className="row">
              <select value={c.id} onChange={(e) => change(e.target.value)}>
                {characters.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.name}
                  </option>
                ))}
              </select>
              <button
                onClick={() => {
                  const name = prompt('角色名称', c.name)
                  if (name) save({ ...c, name })
                }}
              >
                改名
              </button>
              <button
                onClick={() => {
                  if (confirm('删除角色及其本地副本？'))
                    run(async () => {
                      await api('characters/' + c.id, 'DELETE')
                      await refresh()
                      change('')
                    })
                }}
              >
                删除
              </button>
            </div>
            <p>
              {c.model_file} · {c.expressions.length} 个表情
            </p>
            {c.warnings.length > 0 && (
              <details>
                <summary>{c.warnings.length} 条模型提示</summary>
                {c.warnings.map((w, i) => (
                  <p key={i}>{w}</p>
                ))}
              </details>
            )}
            <h3>参考音色</h3>
            {Object.entries(c.voices).map(([k, v]) => (
              <div className="row" key={k}>
                {v.name}
                <button onClick={() => save({ ...c, default_voice_id: k })}>
                  {k === c.default_voice_id ? '默认音色' : '设为默认'}
                </button>
                <button
                  onClick={() =>
                    run(async () => {
                      await api('characters/' + c.id + '/voices/' + k, 'DELETE')
                      await refresh()
                    })
                  }
                >
                  删除
                </button>
              </div>
            ))}
            <form
              className="stack"
              onSubmit={(e) => {
                e.preventDefault()
                const f = e.currentTarget
                run(async () => {
                  await api(
                    'characters/' + c.id + '/voices',
                    'POST',
                    new FormData(f),
                  )
                  f.reset()
                  await refresh()
                })
              }}
            >
              <input required name="name" placeholder="音色名称" />
              <input
                required
                name="prompt_text"
                placeholder="参考音频中说的完整台词"
              />
              <input
                type="file"
                required
                name="file"
                accept=".wav,.mp3,.flac"
              />
              <label>
                <input
                  type="checkbox"
                  name="consent_confirmed"
                  value="true"
                  required
                />{' '}
                我已获得该声音的使用授权，同意用于本机合成
              </label>
              <button>添加音色 · 3–10 秒</button>
            </form>
          </>
        )}
      </section>
      {c && (
        <section>
          <h2>表情映射</h2>
          <Player
            key={c.id}
            {...preview}
            test={{
              side: 'left',
              emotion: { label, expression_files: files, params: values },
            }}
          />
          <div className="row wrap">
            {Object.entries(c.emotions).map(([k, v]) => (
              <button
                key={k}
                className={label === v.label ? 'active' : ''}
                onClick={() => {
                  name(v.label)
                  setFiles(v.expression_files)
                  setParams(JSON.stringify(v.params))
                }}
              >
                {v.label}
              </button>
            ))}
            <button onClick={() => change(c.id)}>恢复中性</button>
          </div>
          <div className="row wrap">
            {c.expressions.map((path) => {
              const file = path.split('/').pop()!
              return (
                <button
                  key={path}
                  className={files.includes(path) ? 'active' : ''}
                  onClick={() =>
                    setFiles(
                      files.includes(path)
                        ? files.filter((x) => x !== path)
                        : [...files, path],
                    )
                  }
                >
                  {c.hotkeys[file] || file.replace('.exp3.json', '')}
                </button>
              )
            })}
          </div>
          <div className="stack">
            <input
              placeholder="情绪名称"
              value={label}
              onChange={(e) => name(e.target.value)}
            />
            <label>参数覆写 · JSON</label>
            <input value={params} onChange={(e) => setParams(e.target.value)} />
            <button
              disabled={!label.trim()}
              className="primary"
              onClick={() => {
                const key =
                  Object.keys(c.emotions).find(
                    (k) => c.emotions[k].label === label,
                  ) ?? uid()
                try {
                  save({
                    ...c,
                    emotions: {
                      ...c.emotions,
                      [key]: {
                        label,
                        expression_files: files,
                        params: JSON.parse(params),
                      },
                    },
                  })
                } catch {
                  alert('参数 JSON 格式错误')
                }
              }}
            >
              保存表情映射
            </button>
          </div>
        </section>
      )}
    </div>
  )
}

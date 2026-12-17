let token = ''
export async function api(
  path: string,
  method = 'GET',
  body?: unknown,
): Promise<any> {
  const form = body instanceof FormData
  const r = await fetch('/api/' + path, {
    method,
    headers: {
      'x-studio-token': token,
      ...(body && !form ? { 'Content-Type': 'application/json' } : {}),
    },
    body: form ? body : JSON.stringify(body),
  })
  const value = await r.json().catch(() => null)
  if (!r.ok) {
    const d = value?.detail
    if (d?.entries && form) {
      const n = prompt(
        '请选择模型编号\n' +
          d.entries
            .map((v: string, i: number) => String(i + 1) + '. ' + v)
            .join('\n'),
      )
      if (n && d.entries[+n - 1]) {
        body.set('entry', d.entries[+n - 1])
        return (await api(path, method, body)) as any
      }
    }
    throw Error(
      typeof d === 'string' ? d : d?.[0]?.msg || '请求失败 · ' + r.status,
    )
  }
  if (path === 'session') token = value.token
  return value
}
export async function upload(path: string, file: File) {
  const form = new FormData()
  form.set('file', file)
  return api(path, 'POST', form)
}
export function time(seconds: number) {
  return (
    String(Math.floor(seconds / 60)).padStart(2, '0') +
    ':' +
    String(Math.floor(seconds % 60)).padStart(2, '0')
  )
}

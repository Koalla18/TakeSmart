import { useState } from 'react'
import { authFetch } from '../lib/adminSession'
import { catalogUrl, type DownloadApp } from '../lib/appDownloads'

type Offer = { name: string; price: string | null }
type Partner = { apps: Offer[]; price: string | null; balance: string | null; can_issue: boolean | null }
type Result = { id: string | null; status: string | null; links: string[] }
const storageKey = 'ts.partner.pending.v1'
const field = 'block w-full rounded-xl border border-gray-300 bg-white px-3 py-2 text-base text-gray-950'
const button = 'rounded-xl bg-yellow-400 px-4 py-2.5 text-sm font-bold text-gray-950 disabled:opacity-50'

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await authFetch(catalogUrl + '/partner/' + path, { cache: 'no-store', ...init })
  const data = await res.json().catch(() => null)
  if (!res.ok || !data) throw Error(typeof data?.detail === 'string' ? data.detail : 'Проверьте подключение и данные заказа.')
  return data
}

function exactMatch(app: DownloadApp, offers: Offer[]) {
  const names: Record<string, string> = {
    online: 'Сбербанк', vk_ole: 'VK', sirius_ks: 'Втб', app_2gis: '2GIS', vk_video_nik: 'VK Video', vk_music1: 'VK Music', proskorost: 'ДомРУ',
  }
  const norm = (s: string) => s.toLowerCase().replace(/[\s.-]/g, '')
  return offers.find(o => norm(o.name) === norm(app.name))?.name ||
    offers.find(o => norm(o.name) === norm(names[app.id] || ''))?.name || ''
}

export function PartnerPanel({ selected }: { selected?: DownloadApp[] }) {
  const [data, setData] = useState<Partner>()
  const [mapping, setMapping] = useState<string[]>([])
  const [client, setClient] = useState('')
  const [query, setQuery] = useState('')
  const [id, setId] = useState('')
  const [result, setResult] = useState<Result>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [pending, setPending] = useState(() => {
    try { return sessionStorage.getItem(storageKey) || '' } catch { return '' }
  })

  async function run(action: () => Promise<void>) {
    if (busy) return
    setBusy(true)
    setError('')
    try { await action() }
    catch (e) { setError(e instanceof Error ? e.message : 'Проверьте соединение.') }
    finally { setBusy(false) }
  }

  async function load() {
    setData(undefined)
    setMapping([])
    const [offers, balance] = await Promise.allSettled([
      request<Pick<Partner, 'apps' | 'price'>>('apps'),
      request<Pick<Partner, 'balance' | 'can_issue'>>('balance'),
    ])
    if (offers.status === 'rejected') throw offers.reason
    const credit = balance.status === 'fulfilled' ? balance.value : { balance: null, can_issue: null }
    setData({ ...offers.value, ...credit })
    setMapping((selected || []).map(app => exactMatch(app, offers.value.apps)))
    if (balance.status === 'rejected') throw balance.reason
  }

  async function issue() {
    if (!selected || !data) return
    const body = { client: client.trim(), apps: mapping }
    const previous = pending ? JSON.parse(pending) : null
    if (previous && JSON.stringify(previous.body) !== JSON.stringify(body)) {
      throw Error('Есть незавершённый запрос. Сначала проверьте его в кабинете AppDostup.')
    }
    if (!window.confirm((previous ? 'Повторить тот же запрос' : 'Выдать ссылки') + ' для ' + body.client +
      ' на ' + mapping.join(', ') + '? Это платная операция с аванса AppDostup.')) return
    const record = previous || { body, key: crypto.randomUUID() }
    const snapshot = JSON.stringify(record)
    sessionStorage.setItem(storageKey, snapshot)
    setPending(snapshot)
    const reply = await request<Result>('links', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...body, request_id: record.key }),
    })
    setResult(reply)
    if (!reply.id && !reply.links.length) throw Error('Ответ получен без номера и ссылок. Проверьте заказ в кабинете до повтора.')
    setId(reply.id || '')
    sessionStorage.removeItem(storageKey)
    setPending('')
  }

  const valid = selected && mapping.length === selected.length && mapping.every(Boolean) && new Set(mapping).size === mapping.length
  const offers = data?.apps.filter(a => a.name.toLowerCase().includes(query.trim().toLowerCase())) || []
  const prices = mapping.map(name => data?.apps.find(item => item.name === name)?.price ?? data?.price)
  const cost = prices.length && prices.every(p => p != null) ? prices.reduce((s, p) => s + Number(p!.replace(',', '.')), 0) : null
  const insufficient = cost != null && data?.balance != null && Number(data.balance.replace(',', '.')) < cost
  const order = <div className="space-y-3">
    <div className="flex flex-wrap gap-2">
      <input className={field + ' min-w-0 flex-1'} aria-label="Номер заказа AppDostup" value={id} placeholder="Номер заказа"
        onChange={e => { setId(e.target.value); setResult(undefined) }} />
      <button className={button} disabled={busy || !/^[a-zA-Z0-9_-]{1,128}$/.test(id.trim())}
        onClick={() => run(async () => setResult(await request<Result>('orders/' + encodeURIComponent(id.trim()))))}>Проверить статус</button>
    </div>
    {result && <div className="space-y-2 rounded-xl bg-emerald-100 p-3 text-emerald-950">
      <strong>Заказ {result.id || id} {result.status}</strong>
      {!result.links.length && <div>Ссылок пока нет. Проверьте статус или откройте кабинет партнёра.</div>}
      {result.links.map((link, index) => <div key={link} className="flex flex-wrap justify-between gap-2">
        <a className="underline" href={link} target="_blank" rel="noopener noreferrer">Установка {index + 1} ↗</a>
        <button className="font-semibold" onClick={() => run(async () => {
          await navigator.clipboard.writeText(link)
          setError('Ссылка скопирована')
        })}>Копировать</button>
      </div>)}
    </div>}
  </div>
  return <details className={'my-3 rounded-2xl text-sm ' + (selected ? 'bg-gray-100 p-3 text-gray-900' : 'text-white')} open={selected ? undefined : true}>
    <summary className="cursor-pointer font-semibold">{selected ? 'Выдать через AppDostup · для владельца' : 'Баланс, приложения и заказы'}</summary>
    <fieldset disabled={busy} className="mt-3 min-w-0 space-y-3">
      <button className={button} onClick={() => run(load)}>{busy ? 'Загрузка…' : data ? 'Обновить данные' : 'Проверить подключение'}</button>
      {error && <div role="status" className="rounded-xl bg-amber-100 p-3 text-amber-950">{error}</div>}
      {data && <>
        <div>Аванс {data.balance == null ? 'не указан' : data.balance + ' ₽'} · Приложений {data.apps.length}</div>
        <div>{data.can_issue === false ? 'Выдача недоступна' : data.can_issue ? 'Выдача доступна' : 'Доступность выдачи не подтверждена'}</div>
        {!selected && <>
          <input className={field} type="search" aria-label="Найти у партнёра" placeholder="Поиск по каталогу AppDostup"
            value={query} onChange={e => setQuery(e.target.value)} />
          <div className="max-h-48 overflow-auto">{offers.map(o => <div key={o.name} className="flex justify-between gap-2 py-1">
            <span>{o.name}</span><span>{o.price || data.price ? (o.price || data.price) + ' ₽' : 'Цена не указана'}</span>
          </div>)}</div>
        </>}
        {selected && !result && (selected.length > 20 ? <div>За один раз можно выдать до 20 приложений.</div> :
          <>
            <input className={field} value={client} maxLength={100} placeholder="Имя или ник клиента" aria-label="Имя или ник клиента" onChange={e => setClient(e.target.value)} />
            {selected.map((app, i) => <label className="block" key={app.id}>{app.name}
              <select className={field} value={mapping[i] || ''} onChange={e => setMapping(mapping.map((old, j) => j === i ? e.target.value : old))}>
                <option value="">Выберите название у партнёра</option>
                {data.apps.map(o => <option value={o.name} key={o.name}>{o.name}</option>)}
              </select>
            </label>)}
            {valid && cost != null && <div>По тарифу партнёра {cost.toLocaleString('ru-RU')} ₽</div>}
            {mapping.some(name => !name) && <div>У партнёра нет точного совпадения. Проверьте название или уберите приложение из корзины.</div>}
            {mapping.every(Boolean) && !valid && <div>Выберите разные приложения для каждой позиции.</div>}
            {insufficient && <div>На этот заказ не хватает аванса AppDostup.</div>}
            <button className={button} disabled={!valid || data.balance == null || insufficient || !client.trim() || data.can_issue !== true}
              onClick={() => run(issue)}>{pending ? 'Повторить с тем же ключом' : 'Выдать ссылки с аванса'}</button>
          </>)}
      </>}
      {pending && <div className="rounded-lg bg-amber-100 p-3 text-amber-950">
        Предыдущая выдача не подтверждена. Проверьте заказ в кабинете AppDostup.
        <button className="mt-2 block underline" onClick={() => {
          if (!window.confirm('Заказ проверен? Следующая выдача будет новой и может списать деньги.')) return
          sessionStorage.removeItem(storageKey); setPending('')
        }}>Я проверил заказ, завершить запрос</button>
      </div>}
      {order}
    </fieldset>
  </details>
}

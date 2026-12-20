import { useEffect, useState } from 'react'
import { catalogUrl, filterApps, iconUrl, itemsIn, money, toggleId, orderNumber, promoPattern, type AdminCatalog, type AppDraft, type Bundle, type Promotion } from '../../lib/appDownloads'
import { BundleCover } from '../../components/BundleCover'
import { designs, makeBanner } from '../../lib/bundleArtwork'
import { PartnerPanel } from '../../components/PartnerPanel'
import { CheckIcon, PlusIcon } from '../../components/ui/Icons'

type AuthFetch = (url: string, init?: RequestInit) => Promise<Response>
const endpoint = catalogUrl + '/admin'
const panel = 'rounded-3xl border border-white/10 bg-[#18191f] p-4 sm:p-6'
const field = 'w-full rounded-xl border border-white/15 bg-black/25 px-4 py-3 text-white outline-none focus:border-yellow-400'
const secondary = 'rounded-xl bg-white/10 px-4 py-3 text-sm font-semibold text-white hover:bg-white/15 disabled:opacity-50'
const primary = 'inline-flex items-center justify-center gap-2 rounded-xl bg-yellow-400 px-5 py-3 text-sm font-bold text-gray-950 hover:bg-yellow-300 disabled:opacity-50'

function CheckDraft({ authFetch }: { authFetch: AuthFetch }) {
  const [input, setInput] = useState('')
  const [order, setOrder] = useState<AppDraft & { current: boolean }>()
  const [error, setError] = useState('')
  const [checking, setChecking] = useState(false)
  const number = orderNumber(input)
  async function check() {
    if (checking) return
    setOrder(undefined)
    if (!number) return setError('Вставьте 16 символов после знака № из сообщения клиента.')
    setChecking(true)
    setError('')
    try {
      const res = await authFetch(catalogUrl + '/drafts/' + number, { cache: 'no-store' })
      if (res.status === 404) return setError('Заказ не найден или прошло больше суток. Попросите клиента отправить заказ заново.')
      if (!res.ok) throw Error()
      const result = await res.json()
      if (result.number !== number || result.status !== 'unpaid') throw Error()
      setOrder(result)
    } catch {
      setError('Не удалось проверить заказ. Повторите попытку.')
    } finally {
      setChecking(false)
    }
  }
  return <section className={panel}>
    <h3 className="text-xl font-bold">Проверка заказа из Telegram</h3>
    <p className="mt-1 text-sm text-slate-300">Заказ хранится сутки. Сверьте состав и сумму здесь, а поступление денег проверьте отдельно.</p>
    <form onSubmit={e => { e.preventDefault(); void check() }} className="mt-4 flex flex-wrap gap-2">
      <input className={field + ' min-w-0 flex-1 basis-52'} placeholder="Номер или сообщение из Telegram" aria-label="Номер заказа из Telegram"
        disabled={checking} autoComplete="off" value={input} onChange={e => { setInput(orderNumber(e.target.value) || e.target.value); setOrder(undefined); setError('') }} />
      <button className={primary} disabled={checking || !input.trim()}>{checking ? 'Проверяем…' : 'Проверить заказ'}</button>
    </form>
    {error && <p role="alert" className="mt-3 text-sm text-red-300">{error}</p>}
    {order && <div className="mt-4 space-y-3 rounded-2xl bg-black/20 p-4" aria-live="polite">
      <div className="flex flex-wrap justify-between gap-2">
        <b>№{order.number}</b><span className="text-yellow-300">Оплата не подтверждена</span>
      </div>
      {!order.current && <p className="text-red-300">Состав, цена или промокод изменились. Попросите покупателя собрать заказ заново.</p>}
      {order.lines.map((line, i) => <div className="flex justify-between gap-3 text-sm" key={i}>
        <div className="min-w-0 break-words">{line.name}
          {!!line.apps.length && <div className="text-slate-400">{line.apps.join(' · ')}</div>}
        </div><b className="whitespace-nowrap">{money(line.price)}</b>
      </div>)}
      {order.code && <p className="break-all text-sm text-emerald-300">Промокод {order.code} · −{money(order.discount)}</p>}
      <div className="border-t border-white/10 pt-3 text-lg font-bold">Итого {money(order.total)}</div>
    </div>}
  </section>
}

function PromoManager({ promos, limit, saving, save }: {
  promos: Promotion[]
  limit: number
  saving: boolean
  save: (next: Promotion[]) => Promise<boolean>
}) {
  const [editing, setEditing] = useState('')
  const [code, setCode] = useState('')
  const [kind, setKind] = useState<Promotion['kind']>('percent')
  const [value, setValue] = useState('')
  const normalized = code.trim().toUpperCase()
  const max = kind === 'percent' ? 100 : limit
  const error = code && !promoPattern.test(code.trim()) ? 'От 3 до 32 символов. Используйте буквы, цифры, дефис или подчёркивание.'
    : promos.some(p => p.code === normalized && p.code !== editing) ? 'Такой код уже существует.'
    : !editing && promos.length >= 100 ? 'Уже создано 100 кодов. Удалите ненужные, чтобы добавить новый.'
    : value && (!Number.isInteger(Number(value)) || Number(value) < 1 || Number(value) > max)
      ? 'Введите целое число от 1 до ' + max + '.' : ''
  function editPromo(item?: Promotion) {
    setEditing(item?.code || '')
    setCode(item?.code || '')
    setValue(item ? String(item.value) : '')
    setKind(item?.kind || 'percent')
  }
  async function submit() {
    if (saving || !normalized || !value || error) return
    const item = { code: normalized, kind, value: Number(value), enabled: true }
    const next = editing ? promos.map(p => p.code === editing ? { ...item, enabled: p.enabled } : p) : [item, ...promos]
    if (await save(next)) editPromo()
  }
  return <section className={panel}>
    <h3 className="text-xl font-bold">Промокоды</h3>
    <p className="mt-1 text-sm text-slate-300">Один код на всю корзину. Скидка действует и на наборы, пока вы не отключите код.</p>
    <form onSubmit={e => { e.preventDefault(); void submit() }} className="mt-4">
      <fieldset disabled={saving} className="flex min-w-0 flex-wrap items-end gap-3">
        <label className="min-w-0 grow basis-48 text-sm">Промокод
          <input className={field + ' mt-2 uppercase'} value={code} required maxLength={32} autoComplete="off" spellCheck={false}
            onChange={e => setCode(e.target.value)} placeholder="TAKE10" />
        </label>
        <div className="flex grow basis-44 items-end gap-2">
          <label className="min-w-0 flex-1 text-sm">Скидка
            <input className={field + ' mt-2'} type="number" inputMode="numeric" required min={1} max={max} step={1}
              value={value} onChange={e => setValue(e.target.value)} placeholder={kind === 'percent' ? '10' : '100'} />
          </label>
          <select aria-label="Вид скидки" className="h-12 rounded-xl border border-white/15 bg-[#121317] px-3 text-white"
            value={kind} onChange={e => setKind(e.target.value === 'rub' ? 'rub' : 'percent')}>
            <option value="percent">%</option><option value="rub">₽</option>
          </select>
        </div>
        <button className={primary} disabled={!!error || !normalized || !value}>{editing ? 'Сохранить' : 'Создать промокод'}</button>
        {editing && <button className={secondary} type="button" onClick={() => editPromo()}>Отмена</button>}
      </fieldset>
      {error && <div role="alert" className="mt-2 text-sm text-red-300">{error}</div>}
    </form>
    {promos.length > 0 && <ul className="mt-5 divide-y divide-white/10">
      {promos.map(p => <li key={p.code} className="flex flex-wrap items-center gap-3 py-3">
        <strong className="break-all">{p.code}</strong>
        <b className="text-yellow-300">−{p.kind === 'rub' ? money(p.value) : p.value + '%'}</b>
        <span className={p.enabled ? 'text-sm text-emerald-300' : 'text-sm text-slate-400'}>{p.enabled ? 'Активен' : 'Отключён'}</span>
        <div className="ml-auto flex flex-wrap gap-2">
          <button disabled={saving || !!editing} className={secondary} onClick={() => editPromo(p)}>Изменить</button>
          <button className={secondary} disabled={saving || !!editing}
            onClick={() => save(promos.map(item => item === p ? { ...p, enabled: !p.enabled } : item))}>{p.enabled ? 'Отключить' : 'Включить'}</button>
          <button disabled={saving || !!editing} className="p-2 text-sm text-red-300 disabled:opacity-50"
            onClick={() => { if (window.confirm('Удалить промокод «' + p.code + '»?')) void save(promos.filter(item => item !== p)) }}>Удалить</button>
        </div>
      </li>)}
    </ul>}
  </section>
}

export function AppBundles({ authFetch }: { authFetch: AuthFetch }) {
  const [data, setData] = useState<AdminCatalog>()
  const [draft, setDraft] = useState<Bundle>()
  const [query, setQuery] = useState('')
  const [processing, setProcessing] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    authFetch(endpoint, { signal: controller.signal, cache: 'no-store' })
      .then(res => { if (!res.ok) throw Error(); return res.json() })
      .then(value => { if (!controller.signal.aborted) setData(value) })
      .catch(() => { if (!controller.signal.aborted) setError('Не удалось получить наборы. Попробуйте ещё раз.') })
    return () => controller.abort()
  }, [authFetch, attempt])

  function edit(value?: Bundle) {
    setError('')
    setDraft(value)
    setQuery('')
  }

  async function save(item: Bundle, remove = false) {
    if (saving || !data) return
    if (remove && !window.confirm('Удалить набор «' + item.name + '»? Приложения останутся в каталоге.')) return
    const others = data.bundles.filter(b => b.id !== item.id)
    if (!remove && item.published && others.some(b => b.published && b.app_ids.length === item.app_ids.length &&
      b.app_ids.every(id => item.app_ids.includes(id)))) {
      setError('Набор с такими приложениями уже опубликован. Измените состав или скройте предыдущий набор.')
      return
    }
    const bundles = remove ? others : others.length === data.bundles.length ? [item, ...others]
      : data.bundles.map(b => b.id === item.id ? item : b)
    if (await persist(bundles)) edit()
  }

  async function persist(bundles: Bundle[], promos?: Promotion[]) {
    if (!data || saving) return false
    setSaving(true)
    setError('')
    try {
      const res = await authFetch(endpoint, {
        method: 'PUT', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ bundles, promos, revision: data.revision }),
      })
      if (res.status === 409) {
        setError('Настройки изменились. Обновите список и повторите правки.')
        return false
      }
      if (res.status === 422) {
        setError(promos ? 'Проверьте код и размер скидки.' : 'Проверьте название, цену и состав набора.')
        return false
      }
      if (!res.ok) throw Error()
      const updated = await res.json()
      if (promos && !Array.isArray(updated.promos)) throw Error()
      setData(updated)
      return true
    } catch {
      setError('Сохранение не подтверждено. Проверьте соединение и обновите список.')
      return false
    }
    finally { setSaving(false) }
  }
  const warning = error && <div role="alert" className="rounded-xl bg-red-500/10 p-4 text-red-200">{error}
    <button className="ml-2 underline" onClick={() => {
      if (draft && !window.confirm('Загрузить наборы с сервера? Несохранённые изменения будут потеряны.')) return
      edit(); setData(undefined); setAttempt(n => n + 1)
    }}>Обновить список</button>
  </div>
  if (!data) return warning || <p className="text-slate-300">Загружаем наборы…</p>
  if (!draft) return (
    <div className="space-y-4 text-white">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <a className="text-sm text-yellow-300 hover:underline" href="/apps" target="_blank" rel="noopener">Открыть витрину ↗</a>
        <button className={primary} disabled={saving} onClick={() => edit({
          id: crypto.randomUUID(), name: '', price: 0, app_ids: [], published: false,
        })}><PlusIcon /> Создать набор</button>
      </div>
      {warning}
      <CheckDraft authFetch={authFetch} />
      {Array.isArray(data.promos)
        ? <PromoManager promos={data.promos} limit={data.apps.length * data.unit_price} saving={saving}
            save={promos => persist(data.bundles, promos)} />
        : <p>Настройка промокодов появится после обновления сервера.</p>}
      <section className={panel}>
        <h3 className="mb-2 text-lg font-bold">AppDostup</h3>
        {data.partner_configured ? <PartnerPanel /> :
          <p className="text-sm text-slate-300">Ключ пока не настроен. Добавьте APPDOSTUP_API_KEY в переменные окружения бэкенда на Timeweb и перезапустите сервис.</p>}
      </section>
      {!data.bundles.length && <div className={panel + ' py-12 text-center'}>
        <h3 className="text-xl font-bold">Наборов пока нет</h3>
        <p className="mt-2 text-slate-400">Сейчас каждое приложение стоит {money(data.unit_price)}. Объедините два или больше и задайте спеццену.</p>
      </div>}
      {data.bundles.map(bundle => {
        const apps = itemsIn(data, bundle.app_ids)
        return <section className={panel} key={bundle.id}>
          <div className="mb-4 max-w-sm"><BundleCover pack={bundle} /></div>
          <div className="flex flex-wrap items-center gap-3">
            <h3 className="break-all text-xl font-bold">{bundle.name}</h3>
            <span className={bundle.published ? 'text-emerald-300' : 'text-slate-400'}>{bundle.published ? 'На сайте' : 'Черновик'}</span>
            <span className="ml-auto text-lg font-bold text-yellow-300">{money(bundle.price)}</span>
          </div>
          <div className="my-5 flex flex-wrap gap-2">{apps.map(app =>
            <span key={app.id} className="flex items-center gap-2 rounded-xl bg-white/5 p-2 text-sm">
              <img width="26" height="26" alt="" className="rounded-lg" src={iconUrl(app.id)} />{app.name}
            </span>)}</div>
          <div className="flex flex-wrap gap-2">
            <button disabled={saving} className={secondary} onClick={() => edit(bundle)}>Изменить</button>
            <button disabled={saving} className={bundle.published ? secondary : primary}
              onClick={() => save({ ...bundle, published: !bundle.published })}>{bundle.published ? 'Скрыть' : 'Опубликовать'}</button>
            <button disabled={saving} className="ml-auto px-2 text-sm text-red-300" onClick={() => save(bundle, true)}>Удалить</button>
          </div>
        </section>
      })}
    </div>
  )
  const selected = itemsIn(data, draft.app_ids)
  const regular = selected.length * data.unit_price
  const valid = draft.name.trim() && selected.length >= 2 && draft.price > 0 && draft.price < regular
  const matches = filterApps(data.apps, 'Все', query)
  const toggle = (id: string) => setDraft({ ...draft, app_ids: toggleId(draft.app_ids, id) })
  return (
    <fieldset disabled={saving || processing} className="grid min-w-0 items-start gap-4 text-white lg:grid-cols-2">
      <section className={panel}>
        <h3 className="mb-3 text-lg font-bold">1. Выберите приложения</h3>
        <input type="search" aria-label="Поиск приложений" placeholder="Сбер, Альфа, Тинькофф…" className={field}
          value={query} onChange={e => setQuery(e.target.value)} />
        <div className="mt-3 max-h-[clamp(220px,42dvh,530px)] space-y-1 overflow-y-auto overscroll-contain">
          {matches.map(app => {
            const active = draft.app_ids.includes(app.id)
            return <button key={app.id} aria-pressed={active} className={'flex w-full items-center gap-3 rounded-xl p-2 text-left ' +
              (active ? 'bg-yellow-400/10 text-yellow-300' : 'hover:bg-white/5')} onClick={() => toggle(app.id)}>
              <img className="rounded-xl" src={iconUrl(app.id)} loading="lazy" alt="" width="40" height="40" />
              <span className="flex-1">{app.name}</span>{active ? <CheckIcon /> : <PlusIcon />}
            </button>
          })}
          {!matches.length && <p className="p-3 text-slate-400">По этому запросу ничего нет</p>}
        </div>
      </section>
      <section className={panel + ' space-y-4'}>
        <h3 className="text-lg font-bold">2. Название и цена</h3>
        <label className="block text-sm">Название на сайте
          <input className={field + ' mt-2'} maxLength={64} placeholder="Например, Банки на каждый день"
            value={draft.name} onChange={e => setDraft({ ...draft, name: e.target.value })} />
        </label>
        <div className="space-y-3">
          <h4 className="text-sm font-semibold">Обложка набора</h4>
          <BundleCover pack={draft} />
          <div className="flex flex-wrap gap-2">
            {(Object.keys(designs) as Array<keyof typeof designs>).map(key =>
              <button key={key} className="rounded-xl px-3 py-2 text-sm font-semibold text-gray-950 aria-pressed:ring-2 aria-pressed:ring-white"
                aria-pressed={!draft.banner && (draft.theme || 'gold') === key} style={{ background: designs[key].background }}
                onClick={() => setDraft({ ...draft, theme: key, banner: null })}>{designs[key].name}</button>)}
          </div>
          <label className="inline-block cursor-pointer rounded-xl bg-white/10 px-4 py-2 text-sm focus-within:ring-2">
            {processing ? 'Готовим обложку…' : draft.banner ? 'Заменить баннер' : 'Загрузить свой баннер'}
            <input type="file" accept="image/jpeg,image/png,image/webp" className="sr-only" onChange={async e => {
              const file = e.target.files?.[0]
              e.target.value = ''
              if (!file) return
              setProcessing(true)
              setError('')
              try { setDraft({ ...draft, banner: await makeBanner(file) }) }
              catch { setError('Не удалось открыть изображение. Выберите JPG, PNG или WebP до 12 МБ.') }
              finally { setProcessing(false) }
            }} />
          </label>
          <p className="text-xs text-slate-400">960 × 400 пикселей. Кадрируем по центру. Выберите цвет, чтобы вернуться к обложке с иконками.</p>
        </div>
        <div className="flex flex-wrap gap-2">
          {selected.map(app => <button key={app.id} className="rounded-lg bg-white/10 px-3 py-2 text-sm"
            aria-label={'Убрать ' + app.name} onClick={() => toggle(app.id)}>{app.name} ×</button>)}
          {selected.length < 2 && <p className="w-full text-sm text-slate-400">Выберите минимум два приложения</p>}
        </div>
        <div className="text-sm text-slate-300">По отдельности · {selected.length} × {money(data.unit_price)} = {money(regular)}</div>
        <label className="block text-sm">Цена за весь набор, ₽
          <input className={field + ' mt-2'} inputMode="numeric" placeholder="Укажите цену" value={draft.price || ''}
            onChange={e => setDraft({ ...draft, price: Number(e.target.value.replace(/\D/g, '').slice(0, 6)) })} />
        </label>
        {selected.length >= 2 && (draft.price >= regular
          ? <p className="text-sm text-red-300">Цена должна быть ниже {money(regular)}</p>
          : draft.price > 0 && <p className="text-emerald-300">Экономия клиента {money(regular - draft.price)}</p>)}
        {warning}
        <div className="flex flex-wrap items-center gap-2">
          <button className={primary} disabled={!valid} onClick={() => save({ ...draft, published: true })}>
            {saving ? 'Сохраняем…' : draft.published ? 'Сохранить на сайте' : 'Опубликовать'}</button>
          {!draft.published && <button className={secondary} disabled={!valid} onClick={() => save(draft)}>В черновики</button>}
          <button className="p-3 text-sm text-slate-300" onClick={() => edit()}>Отмена</button>
        </div>
      </section>
    </fieldset>
  )
}

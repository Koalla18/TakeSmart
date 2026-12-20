import { useEffect, useState } from 'react'
import { catalogUrl, filterApps, iconUrl, itemsIn, money, toggleId, type AdminCatalog, type Bundle } from '../../lib/appDownloads'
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
    setSaving(true)
    setError('')
    try {
      const res = await authFetch(endpoint, {
        method: 'PUT', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ bundles, revision: data.revision }),
      })
      if (res.status === 409) return setError('Другой сотрудник изменил наборы. Обновите список и повторите правки.')
      if (res.status === 422) return setError('Проверьте название, цену и состав набора.')
      if (!res.ok) throw Error()
      setData(await res.json())
      edit()
    } catch { setError('Сохранение не подтверждено. Проверьте соединение и обновите список.') }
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

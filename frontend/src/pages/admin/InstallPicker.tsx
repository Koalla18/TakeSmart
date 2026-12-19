import { releaseFor } from './releaseGuide'
import { useState } from 'react'
import { resolveApp } from '../../lib/appCatalog'
import { catalogWinners, categoriesOf, orderPrice, rub, type CatalogApp, type InstallAccount, type InstallOrder, type InstallsConfig, type OrderMode } from '../../lib/installs'
import { toast } from '../../lib/toast'
import { AdminIcon } from './AdminIcons'
import { AppIcon, Modal, PhoneGlyph, QrCode, Toggle } from './installsUi'
import { call, copyText, type Api } from './installsApi'
import { hasPurchaseRecord, historicalLead, matchesApp, normalizeAppQuery, renamed, staffName } from './installSearch'
import { pluralRu } from './format'

const limit = 30
const onPhone = typeof navigator !== 'undefined' && /iPhone|iPod/.test(navigator.userAgent)
const countText = (n: number) => n + ' ' + pluralRu(n, 'приложение', 'приложения', 'приложений')
const packGroups = ['Банки', 'Маркетплейсы', 'Транспорт']
const modes: Record<OrderMode, string> = { staff: 'В салоне', self: 'Удалённо' }

function present(app: CatalogApp) {
  const view = resolveApp({ name: staffName(app), bundle_id: app.bundle_id, icon: app.icon_url, genre: app.genre })
  const pendingReview = releaseFor(app.store_id)?.check || app.staff_label?.includes('· проверить')
  const link = !pendingReview && app.source !== 'archive' && app.in_store === true && app.store_id && Number.isSafeInteger(app.store_id) && app.store_id > 0
    ? 'https://apps.apple.com/ru/app/id' + app.store_id : null
  return { ...app, view, link, pendingReview, service: normalizeAppQuery(view.name) || app.id, owned: hasPurchaseRecord(app), lead: app.staff_label ? undefined : historicalLead(app.name) }
}
type Item = ReturnType<typeof present>

function StoreCodes({ items, close }: { items: Item[]; close: () => void }) {
  const [index, setIndex] = useState(0)
  const app = items[index]
  const url = app?.link
  if (!url) return null
  return (
    <Modal title="Открыть в App Store" onClose={close}>
      <div className="ts-codes">
        <div className="flex items-center gap-3"><AppIcon key={app.id} app={resolveApp({ name: app.name, bundle_id: app.bundle_id, icon: app.icon_url })} size={46} /><b>{app.name}</b></div>
        <QrCode value={url} size={208} />
        <p>Наведите камеру iPhone на код. Проверьте название и разработчика в App Store перед загрузкой.</p>
        <div className="flex flex-wrap justify-center gap-2">
          <a href={url} className="ts-main" target="_blank" rel="noreferrer">Открыть App Store</a>
          <button type="button" className="ts-alt" onClick={() => copyText(url, 'Ссылка скопирована')}>Скопировать ссылку</button>
        </div>
        {items.length > 1 && <div className="flex w-full items-center justify-between">
          <button type="button" className="ts-alt" disabled={!index} onClick={() => setIndex(index - 1)}>Назад</button>
          <span>{index + 1} из {items.length}</span>
          <button type="button" className="ts-alt" disabled={index === items.length - 1} onClick={() => setIndex(index + 1)}>Далее</button>
        </div>}
      </div>
    </Modal>
  )
}

export function NewOrderTab({ initialApp, initialAccount, api, accounts, catalog, config, reload, onCreated, goCatalog, goSettings }: {
  initialApp?: string; initialAccount?: string; api: Api; accounts: InstallAccount[]; catalog: CatalogApp[]; config: InstallsConfig
  reload: () => Promise<void>; onCreated: (order: InstallOrder) => void; goCatalog: () => void; goSettings: () => void
}) {
  const active = accounts.filter(a => a.is_active)
  const [accountId, setAccountId] = useState(initialAccount || '')
  const account = active.find(a => a.id === accountId) ?? active.find(a => catalog.some(c => c.account_id === a.id && hasPurchaseRecord(c))) ?? active[0]
  const [q, setQ] = useState('')
  const [category, setCategory] = useState('')
  const [selection, setFilter] = useState<'all' | 'owned' | 'removed' | 'store' | 'renamed' | 'picked' | null>(null)
  const [picked, setPicked] = useState<string[]>(initialApp ? [initialApp] : [])
  const [page, setPage] = useState({ key: '', limit: 48 })
  const [name, setName] = useState('')
  const [phone, setPhone] = useState('')
  const [note, setNote] = useState('')
  const [mode, setMode] = useState<OrderMode>('staff')
  const [paid, setPaid] = useState(false)
  const [priceText, setPriceText] = useState('')
  const [saving, setSaving] = useState<'client' | 'own' | null>(null)
  const [codes, setCodes] = useState<Item[]>([])
  const [verified, setVerified] = useState(false)
  const [sheet, setSheet] = useState(Boolean(initialApp) && window.innerWidth <= 900)
  const [checking, setChecking] = useState(false)
  const [storeMessage, setStoreMessage] = useState('')

  // Выбираем запись именно текущего аккаунта, в том числе если тот же bundle есть у другого.
  const owner = account?.id
  const candidates = catalog.filter(c => !c.account_id || c.account_id === owner)
  const available = catalogWinners(candidates, new Set(owner ? [owner] : []))
    .filter(a => (a.is_active && a.in_history !== false) || hasPurchaseRecord(a))
  const labels = new Set(available.map(a => normalizeAppQuery(a.staff_label || '')).filter(Boolean))
  // Group variants only if a member has an explicit staff label.
  const apps = available.map(present)
    .map(a => labels.has(a.service) ? a : { ...a, service: a.id })
    .sort((a, b) => Number(b.owned) - Number(a.owned) || Number(b.is_active) - Number(a.is_active) || a.sort - b.sort || a.view.name.localeCompare(b.view.name, 'ru'))
  const byId = new Map(apps.map(a => [a.id, a]))
  const chosen = picked.map(id => byId.get(id)).filter((a): a is Item => !!a)
  const direct = chosen.filter(a => a.link)
  const pendingLinks = chosen.some(a => a.store_id && a.in_store == null)
  const unchecked = chosen.filter(a => !a.owned || a.source === 'archive')
  const owned = apps.filter(a => a.owned)
  const checked = owned.length > 0
  const filter = selection ?? (checked ? 'owned' : 'all')
  const needle = normalizeAppQuery(q)
  const visible = apps.filter(a => (!category || (a.category || 'Прочее') === category)
    && (filter === 'all' || (filter === 'owned' && a.owned) || (filter === 'removed' && a.owned && a.in_store === false) || (filter === 'store' && a.link) || (filter === 'renamed' && renamed(a)) || (filter === 'picked' && picked.includes(a.id)))
    && matchesApp(a, a.view.name, needle))
  const key = JSON.stringify([owner, filter, category, needle])
  const shown = page.key === key ? page.limit : 48
  const selectedServices = new Set(chosen.map(a => a.service))
  const packs = packGroups.map(label => {
    const items: Item[] = []
    for (const a of owned.length ? owned : apps) {
      if (a.is_active && !a.lead && a.category === label && !items.some(b => b.service === a.service)) items.push(a)
      if (items.length === 4) break
    }
    return { label, items }
  }).filter(p => p.items.length > 1)
  const auto = orderPrice(config, chosen.length)
  const custom = priceText.trim() ? Number(priceText.replace(/\s/g, '')) : null
  const total = custom ?? auto
  const priceBad = !Number.isInteger(total) || total < 0 || total > 1000000
  const review = chosen.filter(a => !a.is_active || a.lead || a.pendingReview)
  const [reviewed, setReviewed] = useState('')
  const reviewKey = JSON.stringify(review.map(a => [a.id, a.store_id, a.bundle_id, a.name]))
  const allowed = chosen.length === picked.length && (!review.length || reviewed === reviewKey) && !checking && !!account && !!chosen.length && (!unchecked.length || verified)
  const change = (ids: string[]) => {
    if (ids.length > limit) { toast('В одном заказе до 30 приложений', 'info'); return }
    setStoreMessage('')
    setPicked(ids)
    setVerified(false)
    setReviewed('')
    setPaid(false)
    if (!ids.length) { setPriceText(''); setSheet(false) }
  }
  const toggle = (id: string) => {
    if (picked.includes(id)) return change(picked.filter(x => x !== id))
    const item = byId.get(id)
    if (!item) return
    const previous = chosen.find(a => a.service === item.service)
    if (previous) {
      change(picked.map(x => x === previous.id ? id : x))
      toast('Версия заменена · ' + item.name, 'info')
    } else change([...picked, id])
  }
  const reset = () => { setQ(''); setCategory(''); setFilter('all') }

  async function checkLinks() {
    if (checking) return
    setChecking(true)
    const result = await call<{ failed: number; in_store: number }>(api, '/catalog/check-store', { method: 'POST', body: {} })
    if (result) {
      await reload()
      setStoreMessage(result.failed ? 'Часть ссылок проверить не удалось. Повторите позже.' : 'Каталог сверен с российским App Store.')
    }
    setChecking(false)
  }

  async function create(own: boolean) {
    if (!allowed || saving || (!own && priceBad)) return
    setSaving(own ? 'own' : 'client')
    const order = await call<InstallOrder>(api, '/orders', { method: 'POST', body: {
      app_ids: chosen.map(a => a.id), account_id: owner,
      ...(own ? { for_self: true } : {
        mode, customer_name: name.trim() || null, customer_phone: phone.trim() || null,
        note: note.trim() || null, paid, ...(custom !== null ? { price: custom } : {}),
      }),
    } })
    setSaving(null)
    if (!order) return
    if (own && onPhone) { window.location.assign('/i/' + order.token); return }
    change([])
    if (!own) toast('Заказ №' + order.number + ' оформлен', 'success')
    onCreated(order)
  }

  const summary = (
    <aside className="ts-basket" data-order-summary inert={!!saving}>
      <div className="ts-line">
        <h2>Выбрано <span>{chosen.length}</span></h2>
        {!!chosen.length && <button type="button" className="ts-link" onClick={() => change([])}>Очистить</button>}
      </div>
      {!chosen.length ? <div className="ts-blank">
        <div className="ts-stack" aria-hidden="true">{apps.slice(0, 3).map(a => <AppIcon key={a.id} app={a.view} size={44} />)}</div>
        <strong>Соберите набор</strong>
        <p>Нажмите на карточки приложений или выберите готовый набор.</p>
      </div> : <ul className="ts-picked">
        {chosen.map(a => <li key={a.id}>
          <AppIcon app={a.view} size={32} />
          <div className="min-w-0 flex-1"><strong>{a.view.name}</strong>
            {renamed(a) && <small className="ts-real">{a.name}</small>}
            {a.staff_note && <small className="ts-memo">{a.staff_note}</small>}
            <small>{a.source === 'archive' ? 'Из файла · проверьте загрузку' : a.owned ? 'В покупках' : a.link ? 'Ссылка App Store' : a.in_store === false ? 'Вне App Store' : 'Проверить в покупках'}</small>
          </div>
          {renamed(a) && <button type="button" aria-label={'Скопировать ' + a.name} onClick={() => copyText(a.name, 'Название скопировано')}><AdminIcon name="copy" /></button>}
          <button type="button" onClick={() => toggle(a.id)} aria-label={'Убрать ' + a.view.name}><AdminIcon name="x" /></button>
        </li>)}
      </ul>}
      {chosen.some(a => a.pendingReview) && <p role="alert" className="ts-inline-help text-amber-200">Есть неподтверждённое название. До выбора сверьте ID и разработчика у издателя.</p>}
      {chosen.some(a => !a.link) && <p className="ts-inline-help">Для части версий нет прямой ссылки. Проверьте покупки владельца iPhone. QR заказа открывает инструкцию. Не выходите из iCloud.</p>}
      {pendingLinks && <button type="button" className="ts-alt" data-check-links disabled={checking || !!saving} onClick={checkLinks}>
        <AdminIcon name="refresh" />{checking ? 'Сверяем с App Store…' : 'Проверить в App Store'}
      </button>}
      {storeMessage && <small role="status">{storeMessage}</small>}
      {direct.length > 0 && <button type="button" className="ts-alt" disabled={checking} onClick={() => setCodes(direct)} data-store-codes>
        <AdminIcon name="external" />QR для App Store · {direct.length} из {chosen.length}
      </button>}
      <div className="ts-total">
        <div className="ts-line"><span>Итого</span><b data-order-total>{priceBad ? '—' : rub(total)}</b></div>
        <small>{custom !== null ? 'Сумма задана вручную' : chosen.length >= config.bulk_min
          ? chosen.length + ' × ' + rub(config.bulk_price) : rub(config.price) + ' за одно · от ' + config.bulk_min + ' шт. по ' + rub(config.bulk_price)}</small>
      </div>
      {account ? <>
        {chosen.length > 0 && <>
          <div className="ts-modes">
            {(['staff', 'self'] as const).map(m => <button key={m} type="button" onClick={() => setMode(m)} aria-pressed={mode === m} data-mode={m}>{modes[m]}</button>)}
          </div>
          {mode === 'self' && <small>Передайте клиенту ссылку на заказ. Не отправляйте пароль и коды Apple ID.</small>}
          <details className="ts-details">
            <summary>Клиент и стоимость<AdminIcon name="chevronRight" /></summary>
            <label>Имя<input value={name} onChange={e => setName(e.target.value)} placeholder="Необязательно" maxLength={120} data-order-name /></label>
            <label>Телефон<input type="tel" value={phone} onChange={e => setPhone(e.target.value)} maxLength={32} data-order-phone /></label>
            <label>Заметка<input value={note} onChange={e => setNote(e.target.value)} maxLength={300} /></label>
            <label>Своя сумма, ₽<input value={priceText} onChange={e => { setPriceText(e.target.value); setPaid(false) }} inputMode="numeric" placeholder={String(auto)} data-order-price /></label>
          </details>
          {priceBad && <small role="alert">Введите целое число от 0 до 1 000 000 ₽</small>}
          {unchecked.length > 0 && <label className="ts-manual">
            <input type="checkbox" checked={verified} onChange={e => setVerified(e.target.checked)} />
            <span>Проверил вручную в покупках на iPhone<small>{unchecked.map(a => a.view.name).join(', ')}</small></span>
          </label>}
          {!!review.length && <label className="ts-manual">
            <input type="checkbox" checked={reviewed === reviewKey} onChange={e => setReviewed(e.target.checked ? reviewKey : '')} data-verified-purchases />
            <span>Сверил приложение и издателя<small>{review.map(a => a.name + ' · ' + (a.store_id || a.bundle_id)).join(', ')}</small></span>
          </label>}
          {mode === 'staff' && <small>По QR откроется инструкция. Загрузку подтверждают на iPhone в App Store. Проверьте возврат аккаунта клиента.</small>}
          <Toggle checked={paid} onChange={setPaid} label="Оплата получена" />
        </>}
        <button type="button" className="ts-main" data-create-order disabled={!allowed || priceBad || !!saving} onClick={() => create(false)}>
          {saving === 'client' ? 'Оформляем…' : 'Оформить и показать QR'}<AdminIcon name="arrowRight" />
        </button>
        <button type="button" className="ts-link ts-own" data-install-own disabled={!allowed || !!saving} onClick={() => create(true)}>
          <PhoneGlyph className="h-4 w-4" />{saving === 'own' ? 'Открываем…' : onPhone ? 'Установить на этот iPhone' : 'На свой iPhone без оплаты'}
        </button>
      </> : <div className="ts-setup" data-no-account>
        <b>Apple ID салона не подключён</b>
        <p>Добавьте аккаунт и импортируйте покупки с Mac. Для прямых ссылок App Store аккаунт салона не нужен.</p>
        <button type="button" data-own-go-settings className="ts-main" onClick={goSettings}>Настроить Apple ID<AdminIcon name="arrowRight" /></button>
      </div>}
    </aside>
  )

  return (
    <div className="ts-picker" data-new-order data-install-picker="cards" aria-busy={!!saving} inert={!!saving}>
      <section className="ts-library">
        <div className="ts-tools">
          <label className="ts-query"><AdminIcon name="search" />
            <input type="search" value={q} onChange={e => setQ(e.target.value)} data-order-search placeholder="Банк, название или App Store ID" aria-label="Поиск приложений" />
          </label>
          <select aria-label="Доступность" value={filter} onChange={e => { setFilter(e.target.value as typeof filter); setCategory('') }}>
            <option value="all">Все источники</option><option value="owned">В покупках · {owned.length}</option>
            <option value="removed">Покупки вне App Store РФ · {owned.filter(a => a.in_store === false).length}</option>
            <option value="renamed">С другим именем</option><option value="store">В App Store</option><option value="picked">Выбранные · {chosen.length}</option>
          </select>
          {active.length > 1 && <select value={owner} aria-label="Apple ID салона" onChange={e => {
            if (picked.length && !window.confirm('При смене Apple ID выбранные приложения будут сброшены. Продолжить?')) return
            change([]); setAccountId(e.target.value); reset(); setFilter(null)
          }}>{active.map(a => <option key={a.id} value={a.id}>{a.label}</option>)}</select>}
        </div>
        <div className="ts-cats">
          {['', ...categoriesOf(filter === 'owned' ? owned : apps)].map(cat => <button type="button" key={cat} data-testid={'order-cat-' + (cat || 'Все')} aria-pressed={cat === category} onClick={() => setCategory(cat)}>{cat || 'Все'}</button>)}
        </div>
        {!q && !category && (filter === 'all' || (filter === 'owned' && !!owned.length)) && !!packs.length && <div className="ts-packs">
          {packs.map(pack => {
            const extra = pack.items.filter(a => !selectedServices.has(a.service))
            const selected = !extra.length
            return <button key={pack.label} type="button" disabled={selected} onClick={() => change([...picked, ...extra.map(a => a.id)])}
              aria-label={'Добавить набор «' + pack.label + '»'} title={pack.items.map(a => a.view.name).join(', ')}>
              <span className="ts-pack-icons">{pack.items.slice(0, 3).map(a => <AppIcon key={a.id} app={a.view} size={28} />)}</span>
              <span><b>{pack.label}</b><small>{selected ? 'В наборе' : countText(pack.items.length)}</small></span>
              <AdminIcon name={selected ? 'check' : 'plus'} />
            </button>
          })}
        </div>}
        <div className="ts-line ts-caption">
          <h2>{needle ? 'Найдено' : category || (filter === 'owned' ? 'В покупках' : filter === 'removed' ? 'Вне App Store РФ' : 'Все приложения')} <span>{visible.length}</span></h2>
          {account && <button type="button" className="ts-link" onClick={goSettings}><PhoneGlyph className="h-4 w-4" />{account.label} · {checked ? owned.length + ' в покупках' : 'Сверить покупки'}</button>}
        </div>
        {filter === 'store' && !visible.length && !q && !category && <button type="button" className="ts-alt mb-3" disabled={checking} onClick={checkLinks}>
          {checking ? 'Сверяем…' : 'Сверить каталог с App Store'}
        </button>}
        {filter === 'owned' && checked && !needle && !category && <div className="ts-ownership">
          <AdminIcon name="check" className="h-4 w-4 shrink-0" />
          <span>Покупки загружены. Выбор здесь не публикует приложения на сайте.</span>
          <button type="button" onClick={goCatalog}>Названия и витрина</button>
        </div>}
        <div className="ts-tiles">
          {visible.slice(0, shown).map(a => {
            const selected = picked.includes(a.id)
            return <button type="button" key={a.id} data-catalog-tile={a.bundle_id} aria-pressed={selected}
              data-selected={selected ? '1' : '0'} className="ts-tile" onClick={() => toggle(a.id)}>
              <span className="ts-line"><AppIcon app={a.view} size={52} /><span className="ts-mark"><AdminIcon name={selected ? 'check' : 'plus'} /></span></span>
              <b>{a.view.name}</b>
              {a.lead && <small className="ts-real">Возможно, {a.lead.label} · сверить</small>}
              {renamed(a) && <small className="ts-real">{a.name}{a.version && ' · ' + a.version}</small>}
              <small className={a.owned ? 'ts-owned' : ''}>{a.source === 'archive' ? 'Из файла · ID ' + a.store_id : a.owned ? (a.in_store === false ? 'В покупках · вне App Store РФ' : a.is_active ? 'В покупках' : 'Только в админке') : a.in_store && a.link ? 'App Store' : a.in_store === false ? 'Вне App Store' : a.category || 'Прочее'}</small>
            </button>
          })}
        </div>
        {visible.length > shown && <button type="button" className="ts-alt mt-4 w-full" data-show-more
          onClick={() => setPage({ key, limit: shown + 48 })}>Показать ещё · осталось {visible.length - shown}</button>}
        {!visible.length && <div className="ts-blank" data-new-order-empty>
          <b>{!apps.length ? 'Нет активных приложений' : filter === 'owned' && !owned.length ? checked ? 'Включите приложения в каталоге' : 'Покупки ещё не импортированы' : 'Ничего не найдено'}</b>
          {needle && filter === 'owned' && <>
            <p>Вставьте App Store ID из IPA Downloader. Если совпадений нет, откройте «Каталог» → «Из IPA Downloader» и выберите файл покупок.</p>
            <button type="button" className="ts-alt" onClick={() => { setCategory(''); setFilter('all') }}>Искать во всех источниках</button>
          </>}
          <button type="button" className="ts-link" onClick={apps.length ? reset : goCatalog} data-go-catalog>{apps.length ? 'Сбросить фильтры' : 'Открыть каталог'}</button>
        </div>}
      </section>
      <div className="ts-desktop">{!sheet && summary}</div>
      <button type="button" className="ts-mobile ts-main" onClick={() => setSheet(true)}>{chosen.length ? countText(chosen.length) + ' · ' + (priceBad ? '—' : rub(total)) : 'Ваш набор'} <AdminIcon name="chevronRight" /></button>
      {sheet && !codes.length && <Modal title="Установка" onClose={() => setSheet(false)}>{summary}</Modal>}
      {!!codes.length && <StoreCodes items={codes} close={() => setCodes([])} />}
    </div>
  )
}

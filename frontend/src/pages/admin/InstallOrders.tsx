import { labelIcon } from './purchaseModel'
import { LabelSuggestions } from './LabelSuggestions'
import { serviceIcon } from './releaseGuide'
import { OrderAccountSummary } from './RemoteLink'
import { maskEmail } from './cable'
import { PurchaseArchiveDialog } from './PurchaseArchiveDialog'
import { matchesApp, normalizeAppQuery, needsReview, historicalLead, renamed, staffName, hasPurchaseRecord } from './installSearch'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { toast } from '../../lib/toast'
import { confirmDialog } from '../../lib/confirm'
import { resolveApp } from '../../lib/appCatalog'
import {
  APPS_DEFAULT_SUBTITLE, APPS_DEFAULT_TITLE, ORDER_STATUS, catalogWinners, categoriesOf, clock, errorText, orderUrl, rub,
  type CatalogApp, type InstallAccount, type InstallOrder, type InstallsConfig, type OrderMode, type OrderStats,
} from '../../lib/installs'
import { AdminIcon } from './AdminIcons'
import { BTN_PRIMARY, BTN_SECONDARY } from './AdminShell'
import { pluralRu, timeAgo } from './format'
import { AppIcon, BTN_ROW, CARD, INPUT, LABEL, Modal, QrCode, Toggle } from './installsUi'
import { call, copyText, type Api } from './installsApi'

// ─────────────────────────────────────────────────────────────────────────────
// «Приложения на iPhone», схема «аккаунт салона».
// Приложения, которых больше нет в App Store, лежат в истории покупок Apple ID
// салона. Сотрудник оформляет заказ, на телефоне покупателя в «Контент и покупки»
// вводится этот Apple ID, приложения скачиваются из истории покупок, после чего
// покупатель возвращает свой аккаунт. Страница заказа /i/<ключ> ведёт по шагам.
// Пароль Apple ID салона здесь нигде не вводится и не хранится.
// ─────────────────────────────────────────────────────────────────────────────

const MODE_LABEL: Record<OrderMode, string> = { staff: 'В салоне', self: 'Удалённо' }
const appsWord = (n: number) => pluralRu(n, 'приложение', 'приложения', 'приложений')
/** Кто в заказе: покупатель или установка на свой iPhone. */
const whoOf = (o: Pick<InstallOrder, 'source' | 'customer_name' | 'customer_phone'>) =>
  o.source === 'own' ? 'Свой iPhone' : [o.customer_name, o.customer_phone].filter(Boolean).join(' · ') || 'без имени'
const viewOf = (a: { store_id?:number|null; name: string; staff_label?: string | null; title?: string | null; bundle_id: string; icon_url?: string | null; genre?: string | null }) =>
  resolveApp({ name: a.staff_label || a.title || a.name, bundle_id: a.bundle_id, icon: serviceIcon(a.store_id,a.staff_label||a.name) || a.icon_url, genre: a.genre })

function StatusBadge({ order }: { order: Pick<InstallOrder, 'status'> }) {
  const m = ORDER_STATUS[order.status]
  return <span className={`inline-flex whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium ${m.dark}`}>{m.label}</span>
}

function Chip({ active, onClick, children, testId }: { active: boolean; onClick: () => void; children: React.ReactNode; testId?: string }) {
  return (
    <button type="button" onClick={onClick} data-testid={testId} aria-pressed={active}
      className={`rounded-full px-3 py-1.5 text-sm transition ${active ? 'bg-white text-slate-950' : 'bg-white/10 text-slate-300 hover:bg-white/20'}`}>{children}</button>
  )
}

/** Текущее время, обновляется раз в секунду: таймеры тикают между опросами сервера. */
function useNow(): number {
  const [now, setNow] = useState(0)
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(id)
  }, [])
  return now
}

// ═════════════════════════════════════════════════════════════════════════════
// Заказы
// ═════════════════════════════════════════════════════════════════════════════

export function OrdersTab({ orders, stats, onOpen, goNew }: {
  orders: InstallOrder[] | null; stats: OrderStats | null; onOpen: (id: string) => void; goNew: () => void
}) {
  const [scope, setScope] = useState<'open' | 'all'>('open')
  const [q, setQ] = useState('')
  const openCount = (orders || []).filter(o => o.status === 'new' || o.status === 'ready' || o.status === 'active').length
  const visible = useMemo(() => {
    const needle = q.trim().toLowerCase()
    return (orders || []).filter(o => {
      if (scope === 'open' && !['new', 'ready', 'active'].includes(o.status)) return false
      if (!needle) return true
      return `${o.number} ${o.customer_name || ''} ${o.customer_phone || ''} ${o.apps.flatMap(a => [a.staff_label, a.name, a.purchase_name]).join(' ')}`.toLowerCase().includes(needle)
    })
  }, [orders, scope, q])

  return (
    <div data-orders-tab>
      {stats && (
        <div className="mb-4 grid grid-cols-2 gap-3 lg:grid-cols-4">
          {([
            ['Сегодня', `${stats.orders_today} ${pluralRu(stats.orders_today, 'заказ', 'заказа', 'заказов')}`, rub(stats.revenue_today)],
            ['За месяц', `${stats.orders_month} ${pluralRu(stats.orders_month, 'заказ', 'заказа', 'заказов')}`, rub(stats.revenue_month)],
            ['Установлено за месяц', `${stats.apps_month}`, appsWord(stats.apps_month)],
            ['Сейчас', `${stats.active} в работе`, stats.waiting ? `${stats.waiting} ${pluralRu(stats.waiting, 'заявка ждёт', 'заявки ждут', 'заявок ждут')} подтверждения` : 'новых заявок нет'],
          ] as const).map(([label, main, sub]) => (
            <div key={label} className="rounded-2xl border border-white/10 bg-white/[0.03] px-4 py-3">
              <div className="text-xs text-slate-500">{label}</div>
              <div className="mt-0.5 text-lg font-semibold text-white">{main}</div>
              <div className="text-xs text-slate-400">{sub}</div>
            </div>
          ))}
        </div>
      )}
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <Chip active={scope === 'open'} onClick={() => setScope('open')} testId="scope-open">Открытые · {openCount}</Chip>
        <Chip active={scope === 'all'} onClick={() => setScope('all')} testId="scope-all">Все · {(orders || []).length}</Chip>
        <input value={q} onChange={e => setQ(e.target.value)} type="search" placeholder="Номер, имя, телефон, приложение" className={`${INPUT} sm:ml-auto sm:max-w-xs`} />
      </div>
      {orders === null ? (
        <div className="space-y-2">{Array.from({ length: 3 }).map((_, i) => <div key={i} className="h-[72px] animate-pulse rounded-2xl bg-white/[0.05]" />)}</div>
      ) : visible.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-white/10 p-8 text-center text-sm text-slate-500">
          {orders.length === 0 ? 'Заказов пока нет.' : scope === 'open' ? 'Открытых заказов нет.' : 'Ничего не найдено.'}
          <div className="mt-3"><button type="button" onClick={goNew} className={BTN_SECONDARY}><AdminIcon name="plus" className="h-4 w-4" />Новый заказ</button></div>
        </div>
      ) : (
        <ul className="space-y-2">
          {visible.map(o => {
            const done = o.apps.filter(a => a.status === 'installed').length
            return (
              <li key={o.id}>
                <button type="button" onClick={() => onOpen(o.id)} data-order-row={o.number} data-status={o.status}
                  className={`flex w-full flex-wrap items-center gap-x-4 gap-y-2 rounded-2xl border px-4 py-3 text-left transition hover:bg-white/[0.06] ${o.code_waiting ? 'border-yellow-400/60 bg-yellow-400/[0.07]' : 'border-white/10 bg-white/[0.03]'}`}>
                  <span className="w-16 shrink-0 text-lg font-semibold tabular-nums text-white">№{o.number}</span>
                  <span className="flex shrink-0 -space-x-1.5">
                    {o.apps.slice(0, 5).map(a => <span key={a.key} className="rounded-[9px] ring-2 ring-slate-900"><AppIcon app={viewOf(a)} size={30} /></span>)}
                    {o.apps.length > 5 && <span className="flex h-[30px] w-[30px] items-center justify-center rounded-[9px] bg-white/10 text-xs text-slate-300 ring-2 ring-slate-900">+{o.apps.length - 5}</span>}
                  </span>
                  <span className="min-w-0 flex-1 basis-40">
                    <span className="block truncate text-sm text-white">{o.apps.map(a => a.staff_label || a.name).join(', ')}</span>
                    <span className="block truncate text-xs text-slate-500">{whoOf(o)}{o.source === 'own' ? '' : ` · ${MODE_LABEL[o.mode]}`}{o.source === 'site' ? ' · с сайта' : ''} · {timeAgo(o.created_at)}</span>
                  </span>
                  <span className="flex shrink-0 flex-wrap items-center gap-1.5">
                    {o.code_waiting && <span className="inline-flex items-center gap-1.5 rounded-full bg-yellow-400 px-2 py-0.5 text-xs font-semibold text-slate-950" data-code-waiting><span className="h-1.5 w-1.5 animate-pulse rounded-full bg-slate-950" />Нужна помощь</span>}
                    <StatusBadge order={o} />
                    {o.status === 'active' && o.seconds_left !== null && <span className="text-xs tabular-nums text-slate-400">{clock(o.seconds_left)}</span>}
                  </span>
                  <span className="w-24 shrink-0 text-right">
                    <span className="block text-sm font-semibold tabular-nums text-white">{o.source === 'own' ? 'без оплаты' : rub(o.price)}</span>
                    <span className={`block text-xs ${o.paid_at ? 'text-slate-500' : 'text-yellow-300'}`}>{o.paid_at ? `${done} из ${o.apps.length}` : 'не оплачен'}</span>
                  </span>
                </button>
              </li>
            )
          })}
        </ul>
      )}
    </div>
  )
}

// ── Карточка заказа ──────────────────────────────────────────────────────────

export function OrderCard({ api, orderId, onClose, onChanged }: {
  api: Api; orderId: string; onClose: () => void; onChanged: () => void
}) {
  const [order, setOrderState] = useState<InstallOrder | null>(null)
  const [loadedAt, setLoadedAt] = useState(0)
  const [missing, setMissing] = useState(false)
  const [busy, setBusy] = useState<string | null>(null)
  const now = useNow()
  const setOrder = useCallback((o: InstallOrder) => { setOrderState(o); setLoadedAt(Date.now()) }, [])

  // Покупатель сам меняет заказ со своей страницы (начал, завершил, попросил помощи) — обновляем и список
  const lastSeen = useRef<string | null>(null)
  const load = useCallback(async () => {
    try {
      const r = await api(`/orders/${orderId}`)
      if (r.status === 404) { setMissing(true); return }
      if (!r.ok) return
      const o: InstallOrder = await r.json()
      const sig = `${o.status}|${o.code_waiting}|${o.apps.map(a => a.status).join(',')}`
      if (lastSeen.current !== null && lastSeen.current !== sig) onChanged()
      lastSeen.current = sig
      setOrder(o)
    } catch { /* сеть: покажем прошлое состояние */ }
  }, [api, orderId, setOrder, onChanged])
  useEffect(() => {
    const first = window.setTimeout(load, 0)
    const id = window.setInterval(load, 2000)
    return () => { window.clearTimeout(first); window.clearInterval(id) }
  }, [load])
  const elapsed = Math.max(0, (now - loadedAt) / 1000)
  const left = order?.seconds_left != null ? Math.max(0, Math.round(order.seconds_left - elapsed)) : null

  const act = async (action: string, extra: Record<string, unknown> = {}, okMsg?: string) => {
    setBusy(action)
    const next = await call<InstallOrder>(api, `/orders/${orderId}/action`, { method: 'POST', body: { action, ...extra } })
    setBusy(null)
    if (next) { setOrder(next); onChanged(); if (okMsg) toast(okMsg, 'success') }
  }
  const markApp = async (key: string, installed: boolean) => {
    const next = await call<InstallOrder>(api, `/orders/${orderId}/apps/${key}`, { method: 'PATCH', body: { status: installed ? 'installed' : 'pending' } })
    if (next) { setOrder(next); onChanged() }
  }
  const remove = async () => {
    if (!order || !(await confirmDialog({ title: `Удалить заказ №${order.number}?`, message: 'Заказ исчезнет из списка и из сводки. Ссылка покупателя перестанет открываться.', confirmLabel: 'Удалить', danger: true }))) return
    if (await call(api, `/orders/${orderId}`, { method: 'DELETE' })) { toast('Заказ удалён', 'success'); onChanged(); onClose() }
  }
  const cancel = async () => {
    if (!order || !(await confirmDialog({ title: `Отменить заказ №${order.number}?`, message: 'Покупатель увидит на своей странице, что заказ отменён.', confirmLabel: 'Отменить заказ', danger: true }))) return
    act('cancel', {}, 'Заказ отменён')
  }

  if (missing) return <Modal title="Заказ не найден" onClose={onClose}><p className="text-sm text-slate-400">Возможно, его удалили.</p></Modal>
  if (!order) return <Modal title="Заказ" onClose={onClose}><div className="h-40 animate-pulse rounded-xl bg-white/[0.05]" /></Modal>

  const url = orderUrl(order.token)
  const installed = order.apps.filter(a => a.status === 'installed').length
  const open = order.status === 'new' || order.status === 'ready' || order.status === 'active'
  return (
    <Modal title={`Заказ №${order.number}`} onClose={onClose} wide>
      <div data-order-card={order.number} data-status={order.status}>
        <div className="flex flex-wrap items-center gap-2 text-sm text-slate-300">
          <StatusBadge order={order} />
          {order.status === 'active' && left !== null && <span className={`rounded-full px-2 py-0.5 text-xs font-medium tabular-nums ${left < 300 ? 'bg-red-500/15 text-red-300' : 'bg-white/10 text-slate-300'}`} data-order-timer>осталось {clock(left)}</span>}
          {order.source === 'own'
            ? <span className="font-semibold text-white" data-own-order>Свой iPhone · без оплаты</span>
            : <>
              <span className="font-semibold text-white">{rub(order.price)}</span>
              <span className={order.paid_at ? 'text-emerald-300' : 'text-yellow-300'}>{order.paid_at ? 'оплачен' : 'не оплачен'}</span>
              <span className="text-slate-500">· {whoOf(order)}</span>
            </>}
          <span className="text-slate-500">· {order.source === 'site' ? 'заявка с сайта' : `оформил ${order.created_by || 'сотрудник'}`} {timeAgo(order.created_at)}</span>
        </div>
        {order.note && <p className="mt-1 text-sm text-slate-400">Пометка: {order.note}</p>}

        <div className="mt-4 grid gap-4 md:grid-cols-2">
          <div className="space-y-4">
            <div className="rounded-2xl border border-white/10 bg-white/[0.03] p-4">
              <div className={LABEL}>{order.source === 'own' ? 'Страница установки' : 'Страница заказа для покупателя'}</div>
              <div className="mt-3 flex items-start gap-4">
                <QrCode value={url} size={132} />
                <div className="min-w-0 text-sm text-slate-300">
                  {order.source === 'own'
                    ? 'Наведите камеру своего iPhone на код — в Safari откроется страница с шагами и списком приложений.'
                    : 'Наведите камеру iPhone покупателя на код — в Safari откроется страница с шагами и списком приложений.'}
                  <div className="mt-2 flex flex-wrap gap-2">
                    <button type="button" onClick={() => copyText(url, 'Ссылка скопирована')} className={BTN_ROW} data-copy-link>Скопировать ссылку</button>
                    <a href={url} target="_blank" rel="noreferrer" className={BTN_ROW}>Открыть</a>
                  </div>
                </div>
              </div>
              {order.source !== 'own' && <div className="mt-3 grid grid-cols-2 gap-1 rounded-xl bg-white/[0.04] p-1">
                {(['staff', 'self'] as const).map(m => (
                  <button key={m} type="button" disabled={!open} onClick={() => order.mode !== m && act('set_mode', { mode: m })} aria-pressed={order.mode === m}
                    className={`rounded-lg px-2 py-1.5 text-sm font-medium transition disabled:opacity-50 ${order.mode === m ? 'bg-white/[0.12] text-white' : 'text-slate-400 hover:text-slate-200'}`}>{MODE_LABEL[m]}</button>
                ))}
              </div>}
            </div>

            <div className="rounded-2xl border border-white/10 bg-white/[0.03] p-4">
              {order.mode==='self' ? <><OrderAccountSummary order={order}/>
                <p className="mt-2 text-sm text-slate-300">Клиент открывает App Store на своём iPhone. При запросе помощи нажмите «Принять запрос». Клиент увидит ответ на своей странице.</p></> : <>
              <div className={LABEL}>Apple ID салона</div>
              {order.apple_id ? (
                <div className="mt-2 flex flex-wrap items-center gap-2">
                  <span className="min-w-0 break-all font-mono text-[15px] text-white" data-order-apple-id>{order.apple_id}</span>
                  <button type="button" onClick={() => copyText(order.apple_id || '', 'Apple ID скопирован')} className={BTN_ROW}>Скопировать</button>
                </div>
              ) : <p className="mt-2 text-sm text-yellow-200">Аккаунт этого заказа удалён ({order.account_label || 'без названия'}).</p>}
              <p className="mt-2 text-xs text-slate-500">Пароль вводите сами. На сайте и на сервере его нет — странице заказа он неизвестен.</p></>}
            </div>
          </div>

          <div className="space-y-4">
            <section className={CARD + (order.code_waiting ? ' border-yellow-400/60' : '')} data-login-status>
              <div className="flex items-center gap-2 text-sm font-semibold"><AdminIcon name="layers" className="h-5 w-5 text-yellow-300" />{order.mode==='self'?'Помощь клиенту':'Вход и подтверждение Apple'}</div>
              <p role="status" className="mt-3 text-sm text-yellow-200">
                {order.code_waiting ? 'Клиент просит помощи · ' + timeAgo(order.code_requested_at)
                  : order.status !== 'active' ? 'Запросы доступны во время установки' : order.code_requests ? 'Запрос принят' : 'Запросов от клиента нет'}
              </p>
              <p className="mt-2 text-sm text-slate-400">{order.mode==='self'?'Уточните, на каком шаге клиент остановился. Не просите пароль или проверочный код.':'Проверьте запрос на доверенном устройстве. Вводите код только в окне Apple, если сами начали этот вход.'}</p>
              {order.code_waiting && <button type="button" disabled={!!busy} className={BTN_PRIMARY + ' mt-3'} onClick={() => act('ack_help', {}, 'Запрос принят')} data-ack-help>Принять запрос</button>}
              {order.code_requests > 0 && open && <div className="mt-3 text-xs text-slate-400">Обращений · {order.code_requests} из {order.code_limit}
                <button type="button" disabled={!!busy} onClick={() => act('reset_codes')} className="ml-2 underline">Сбросить</button>
              </div>}
            </section>
            <div className="rounded-2xl border border-white/10 bg-white/[0.03] p-4">
              <div className={LABEL}>Приложения <span className="font-normal normal-case tracking-normal text-slate-500">· установлено {installed} из {order.apps.length}</span></div>
              <ul className="mt-2 space-y-1.5">
                {order.apps.map(a => {
                  const on = a.status === 'installed'
                  return (
                    <li key={a.key} className="flex items-center gap-1">
                      <button type="button" disabled={order.status === 'cancelled'} onClick={() => markApp(a.key, !on)} aria-pressed={on} data-order-app={a.bundle_id} data-installed={on ? '1' : '0'}
                        className={`flex min-w-0 flex-1 items-center gap-3 rounded-xl px-3 py-2 text-left text-sm transition disabled:opacity-60 ${on ? 'bg-emerald-500/[0.08]' : 'bg-white/[0.04] hover:bg-white/[0.07]'}`}>
                        <AppIcon app={viewOf(a)} size={32} />
                        <span className="min-w-0 flex-1"><span className="block truncate text-white">{a.staff_label || a.name}</span>{(a.purchase_name || a.name) !== (a.staff_label || a.name) && <span className="ts-real">{a.purchase_name || a.name}</span>}{a.version ? <span className="block text-xs text-slate-500">версия {a.version}</span> : null}</span>
                        <span className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-full border ${on ? 'border-emerald-400 bg-emerald-400 text-slate-950' : 'border-white/20 text-transparent'}`}><AdminIcon name="check" className="h-3.5 w-3.5" /></span>
                      </button>
                      <button type="button" onClick={() => copyText(a.purchase_name || a.name, 'Название скопировано')} aria-label={'Скопировать ' + (a.purchase_name || a.name)} className="p-2 text-slate-400"><AdminIcon name="copy" className="h-4 w-4" /></button>
                    </li>
                  )
                })}
              </ul>
            </div>
          </div>
        </div>

        <div className="mt-4 flex flex-wrap items-center gap-2" data-order-actions>
          {(order.status === 'ready' || order.status === 'new') && <button type="button" disabled={busy !== null} onClick={() => act('start', {}, 'Установка начата')} className={BTN_PRIMARY} data-act="start"><AdminIcon name="zap" className="h-4 w-4" />Начать установку</button>}
          {order.status === 'active' && <button type="button" disabled={busy !== null} onClick={() => act('done', {}, 'Заказ закрыт')} className={BTN_PRIMARY} data-act="done"><AdminIcon name="check" className="h-4 w-4" />Завершить</button>}
          {!order.paid_at && order.status !== 'cancelled' && <button type="button" disabled={busy !== null} onClick={() => act('confirm_payment', {}, 'Оплата отмечена')} className={BTN_SECONDARY} data-act="confirm_payment">Оплата получена</button>}
          {(order.status === 'active' || order.status === 'expired') && <button type="button" disabled={busy !== null} onClick={() => act('extend', { minutes: 30 }, 'Продлено на 30 минут')} className={BTN_SECONDARY} data-act="extend">Продлить на 30 мин</button>}
          {order.status === 'expired' && <button type="button" disabled={busy !== null} onClick={() => act('done', {}, 'Заказ закрыт')} className={BTN_SECONDARY}>Завершить</button>}
          {(order.status === 'done' || order.status === 'cancelled') && <button type="button" disabled={busy !== null} onClick={() => act('reopen', {}, 'Заказ открыт заново')} className={BTN_SECONDARY} data-act="reopen">Открыть заново</button>}
          <span className="ml-auto flex gap-2">
            {open && <button type="button" onClick={cancel} className={`${BTN_ROW} text-red-300`} data-act="cancel">Отменить</button>}
            {!open && <button type="button" onClick={remove} className={`${BTN_ROW} text-red-300`} data-act="delete">Удалить</button>}
          </span>
        </div>
        {order.rating !== null && <p className="mt-3 text-sm text-slate-300">Оценка покупателя: {'★'.repeat(order.rating)}{'☆'.repeat(5 - order.rating)}{order.feedback ? ` — «${order.feedback}»` : ''}</p>}

        {order.events.length > 0 && (
          <details className="mt-4">
            <summary className="cursor-pointer text-xs text-slate-500">Журнал заказа · {order.events.length}</summary>
            <div className="mt-2 max-h-44 overflow-auto rounded-lg bg-black/30 p-2 font-mono text-[11px] leading-relaxed text-slate-400">
              {order.events.map((ev, i) => <div key={i}>{new Date(ev.t).toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit' })} · {ev.who === 'customer' ? 'покупатель' : ev.who === 'admin' ? 'сотрудник' : 'система'} · {ev.msg}</div>)}
            </div>
          </details>
        )}
      </div>
    </Modal>
  )
}

// ═════════════════════════════════════════════════════════════════════════════
// Каталог и аккаунты
// ═════════════════════════════════════════════════════════════════════════════

interface StationLite { id: string; name: string; online: boolean; is_active: boolean; state: {
  busy?: boolean
  console?: { login?: { status?: string }; simulate?: boolean; purchases_loading?: boolean; excluded_count?: number; purchase_error?: string | null; tools_missing?: string[] }
  apple?: { logged_in?: boolean; email?: string | null; purchases_count?: number | null } | null } }
type CatalogFilter = 'archive' | 'all' | 'shown' | 'hidden' | 'removed' | 'owned' | 'renamed' | 'review'
const PAGE = 120

const SOURCE_LABEL: Record<string, string> = { seed: 'стандартный набор', manual: 'добавлено вручную', import: 'из истории покупок' }

export function CatalogTab({ api, accounts, catalog, reload, goSettings, initialAccount, pickApp }: {
  pickApp: (id: string, account: string) => void
  initialAccount?: string
  api: Api; accounts: InstallAccount[]; catalog: CatalogApp[]; reload: () => Promise<void>; goSettings: () => void
}) {
  const activeIds = useMemo(() => new Set(accounts.filter(a => a.is_active).map(a => a.id)), [accounts])
  const accountsById = useMemo(() => new Map(accounts.map(a => [a.id, a])), [accounts])
  const [q, setQ] = useState('')
  const [scope, setScope] = useState(initialAccount || '')
  const [filter, setFilter] = useState<CatalogFilter>(initialAccount ? 'owned' : 'all')
  const [cat, setCat] = useState('Все')
  const [shown, setShown] = useState(PAGE)
  const [editing, setEditing] = useState<CatalogApp | null>(null)
  const [archiveOpen, setArchiveOpen] = useState(false)
  const [addAppOpen, setAddAppOpen] = useState(false)
  const [busy, setBusy] = useState<string | null>(null)

  // Одна строка на приложение — та запись, которая решает, показывается ли оно на сайте
  const rows = useMemo(() => (scope ? catalog.filter(c => (c.account_id || 'pool') === scope) : catalogWinners(catalog, activeIds))
    .map(c => ({ c, r: viewOf(c) }))
    .sort((a, b) => a.c.sort - b.c.sort || a.r.name.localeCompare(b.r.name, 'ru')), [catalog, activeIds, scope])
  const categories = useMemo(() => categoriesOf(rows.map(x => x.c)), [rows])
  const isShown = (c: CatalogApp) => c.is_active && c.in_history !== false && (c.account_id === null || activeIds.has(c.account_id))
  const counts = useMemo(() => ({
    archive: rows.filter(x => x.c.source === 'archive' && hasPurchaseRecord(x.c)).length,
    renamed: rows.filter(x => renamed(x.c)).length, review: rows.filter(x => needsReview(x.c)).length,
    all: rows.length, shown: rows.filter(x => isShown(x.c)).length, hidden: rows.filter(x => !isShown(x.c)).length,
    removed: rows.filter(x => x.c.in_store === false).length, owned: rows.filter(x => hasPurchaseRecord(x.c)).length,
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }), [rows, activeIds])
  const visible = useMemo(() => {
    const needle = normalizeAppQuery(q)
    return rows.filter(({ c, r }) => {
      if (!matchesApp(c, r.name, needle)) return false
      if (cat !== 'Все' && (c.category || 'Прочее') !== cat) return false
      if (filter === 'review') return needsReview(c)
      if (filter === 'renamed') return renamed(c)
      if (filter === 'shown') return isShown(c)
      if (filter === 'hidden') return !isShown(c)
      if (filter === 'removed') return c.in_store === false
      if (filter === 'archive') return c.source === 'archive' && hasPurchaseRecord(c)
      if (filter === 'owned') return hasPurchaseRecord(c)
      return true
    })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rows, q, filter, cat, activeIds])
  const hiddenInView = visible.filter(x => !x.c.is_active && x.c.source !== 'archive')
  const shownInView = visible.filter(x => x.c.is_active)

  const checkStore = async () => {
    setBusy('check')
    const res = await call<{ checked: number; in_store: number; removed: number; failed: number }>(api, '/catalog/check-store', { method: 'POST', body: {} })
    setBusy(null)
    if (!res) return
    await reload()
    toast(`Сверили с App Store: ${res.in_store} есть, ${res.removed} нет${res.failed ? `, ${res.failed} проверить не удалось` : ''}`, res.failed ? 'info' : 'success')
  }
  const bulk = async (ids: string[], isActive: boolean) => {
    if (!ids.length) return
    setBusy('bulk')
    const res = await call<{ changed: number }>(api, '/catalog/bulk', { method: 'POST', body: { ids, is_active: isActive } })
    setBusy(null)
    if (res) { await reload(); toast(isActive ? `Показывается ещё ${res.changed}` : `Скрыто: ${res.changed}`, 'success') }
  }
  const setActive = async (app: CatalogApp, isActive: boolean) => { if (await call(api, `/catalog/${app.id}`, { method: 'PATCH', body: { is_active: isActive } })) reload() }
  const removeApp = async (app: CatalogApp) => {
    const owned = app.account_id !== null
    if (!(await confirmDialog({
      title: `Удалить «${staffName(app)}» из каталога?`,
      message: owned ? 'Запись Apple ID салона удалится. При следующем импорте приложение может появиться снова без ваших заметок.' : 'Приложение уйдёт из общего пула. Вернуть можно кнопкой «Добавить приложение».',
      confirmLabel: 'Удалить', danger: true,
    }))) return
    if (await call(api, `/catalog/${app.id}`, { method: 'DELETE' })) { toast('Удалено', 'success'); reload() }
  }
  const resetPaging = () => setShown(PAGE)

  return (
    <div className="space-y-8" data-catalog-tab>
      {archiveOpen && <PurchaseArchiveDialog accounts={accounts} catalog={catalog} api={api} close={() => setArchiveOpen(false)}
        saved={async id => {
          await reload()
          setArchiveOpen(false); setScope(id); setFilter('archive'); setCat('Все'); setQ(''); resetPaging()
        }} />}
      <section data-pool>
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <h3 className="text-sm font-semibold uppercase tracking-wider text-slate-400">Каталог приложений</h3>
          <span className="text-xs text-slate-500" data-pool-counts>активно {counts.shown} из {counts.all}</span>
          <span className="ml-auto flex flex-wrap gap-2">
            <button type="button" className={BTN_SECONDARY} onClick={() => setArchiveOpen(true)} data-import-archive>Из IPA Downloader</button>
            <button type="button" onClick={() => setAddAppOpen(true)} className={BTN_PRIMARY} data-add-app><AdminIcon name="plus" className="h-4 w-4" />Добавить приложение</button>
            <button type="button" disabled={busy !== null} onClick={checkStore} className={BTN_SECONDARY} data-check-store>{busy === 'check' ? 'Сверяем…' : 'Сверить с App Store'}</button>
          </span>
        </div>
        <p className="mb-3 max-w-3xl text-sm text-slate-400">Нажмите «В заказ» на нужной покупке. Скрытые приложения можно выбрать здесь, не открывая их на витрине. Для второго названия нажмите карандаш. Обновить покупки можно через <button type="button" onClick={goSettings} className="text-yellow-300 underline decoration-dotted" data-go-settings>настройки Apple ID</button>.</p>

        <div className="mb-2 flex flex-wrap items-center gap-2">
          <input value={q} onChange={e => { setQ(e.target.value); resetPaging() }} type="search" placeholder="Сервис, название в покупках или ID" className={`${INPUT} sm:max-w-xs`} data-catalog-search />
          {!!accounts.length && <select aria-label="Источник каталога" className={INPUT + ' sm:max-w-xs'} value={accounts.length ? scope : ''} onChange={e => { setScope(e.target.value); setCat('Все'); resetPaging() }}>
            <option value="">Общий вид</option><option value="pool">Без привязки к Apple ID</option>
            {accounts.map(a => <option key={a.id} value={a.id}>{a.label}</option>)}
          </select>}
          <div className="ts-manage-filters flex flex-wrap gap-2">
          {([['all', 'Все'], ['review', 'Разобрать'], ['renamed', 'С другим именем'], ['shown', 'Активные'], ['hidden', 'Скрытые'], ['owned', 'В покупках'], ['archive', 'Из файла'], ['removed', 'Нет в App Store']] as const).map(([k, label]) => (
            <Chip key={k} active={filter === k} onClick={() => { setFilter(k); setCat('Все'); resetPaging() }} testId={`catalog-filter-${k}`}>{label} · {counts[k]}</Chip>
          ))}
          </div>
        </div>
        <div className="mb-3 flex gap-1.5 overflow-x-auto pb-1">
          {['Все', ...categories].map(c => <Chip key={c} active={cat === c} onClick={() => { setCat(c); resetPaging() }} testId={`catalog-cat-${c}`}>{c}</Chip>)}
        </div>
        <div className="mb-2 flex flex-wrap items-center gap-2 text-sm text-slate-400">
          Найдено {visible.length}.
          {hiddenInView.length > 0 && <button type="button" disabled={busy !== null} onClick={() => bulk(hiddenInView.map(x => x.c.id), true)} className={BTN_ROW} data-bulk-show>Добавить на витрину · {hiddenInView.length}</button>}
          {shownInView.length > 0 && <button type="button" disabled={busy !== null} onClick={() => bulk(shownInView.map(x => x.c.id), false)} className={BTN_ROW} data-bulk-hide>Скрыть с витрины · {shownInView.length}</button>}
        </div>
        {visible.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-white/10 p-8 text-center text-sm text-slate-300">
            <p>Ничего не найдено.</p>
            {(cat !== 'Все' || filter !== 'all') && <button className="ts-guide-link mt-3" type="button" onClick={() => { setCat('Все'); setFilter('all'); resetPaging() }}>Искать во всех категориях этого источника</button>}
            {q.trim() && <p className="mx-auto mt-2 max-w-lg">Вставьте в поиск App Store ID или ссылку из IPA Downloader. Если записи нет, нажмите «Из IPA Downloader» и выберите файл покупок.</p>}
          </div>
        ) : (
          <ul className="ts-manage">
            {visible.slice(0, shown).map(({ c, r }) => {
              const lead = !c.staff_label && historicalLead(c.name)
              const acc = c.account_id ? accountsById.get(c.account_id) : null
              return (
                <li key={c.id} data-catalog-row={c.bundle_id} data-active={c.is_active ? '1' : '0'}>
                  <div className="flex items-center gap-3">
                    <AppIcon app={r} size={46} />
                    <div className="min-w-0 flex-1">
                      <h4>{r.name}</h4>
                      <small>{c.category || 'Прочее'}{c.version ? ' · ' + c.version : ''}</small>
                    </div>
                    <button type="button" onClick={() => setEditing(c)} aria-label={`Изменить ${r.name}`} className="rounded-lg p-2 text-slate-400 hover:bg-white/10 hover:text-white"><AdminIcon name="edit" className="h-4 w-4" /></button>
                  </div>
                  {renamed(c) && <button type="button" className="ts-real text-left" onClick={() => copyText(c.name, 'Название скопировано')}>В покупках · {c.name} <AdminIcon name="copy" className="inline h-3.5 w-3.5" /></button>}
                  {lead && <button type="button" onClick={() => setEditing(c)} className="text-left text-sm text-yellow-300">Проверить совпадение · {lead.label} →</button>}
                  {c.staff_note && <small className="ts-memo line-clamp-2">{c.staff_note}</small>}
                  <small className="break-all">{c.source === 'archive' ? 'ID ' + c.store_id : c.bundle_id + (c.store_id ? ' · ID ' + c.store_id : '')}</small>
                  {acc?.is_active && hasPurchaseRecord(c) && <button type="button" className="ts-add-purchase" data-order-purchase={c.bundle_id}
                    onClick={() => pickApp(c.id, acc.id)}><AdminIcon name="plus" className="h-4 w-4" />В заказ</button>}
                  <div className="flex flex-wrap items-center gap-1.5">
                    {acc ? <span data-owned>{acc.label}</span> : <span>{SOURCE_LABEL[c.source] || 'Общий каталог'}</span>}
                    {c.source === 'archive' && <span>{c.in_history === false ? 'Заменено записью Mac' : 'Из файла · проверить загрузку'}</span>}
                    {c.source === 'import' && <span>{c.in_history === true ? 'В последней выгрузке' : c.in_history === false ? 'Нет в последней выгрузке' : 'Нужна сверка'}</span>}
                    {c.in_store !== null && <span>{c.in_store ? 'В App Store' : 'Вне App Store'}</span>}
                  </div>
                  <div className="mt-auto flex items-center justify-between border-t border-white/10 pt-3 text-xs text-slate-300">
                    {isShown(c) ? 'Для витрины' : 'Скрыто с витрины'}
                    {c.source !== 'archive' && <button type="button" role="switch" aria-checked={c.is_active} aria-label={`${r.name}: показывать на сайте`} onClick={() => setActive(c, !c.is_active)} data-row-toggle
                      className={`relative h-6 w-11 shrink-0 rounded-full transition ${c.is_active ? 'bg-yellow-400' : 'bg-white/15'}`}>
                      <span className={`absolute top-0.5 h-5 w-5 rounded-full bg-white shadow transition-all ${c.is_active ? 'left-[22px]' : 'left-0.5'}`} />
                    </button>}
                  </div>
                </li>
              )
            })}
          </ul>
        )}
        {visible.length > shown && <div className="mt-2 text-center"><button type="button" onClick={() => setShown(n => n + PAGE)} className={BTN_SECONDARY}>Показать ещё {Math.min(PAGE, visible.length - shown)}</button></div>}
      </section>

      {addAppOpen && <AppEditor api={api} categories={categories} onClose={() => setAddAppOpen(false)} onSaved={async () => { setScope(accounts.length ? 'pool' : ''); setCat('Все'); setQ(''); setFilter('all'); resetPaging(); setAddAppOpen(false); await reload() }} />}
      {editing && <AppEditor api={api} app={editing} categories={categories} onClose={() => setEditing(null)} onSaved={async () => { setEditing(null); await reload() }} onDelete={async () => { const app = editing; setEditing(null); await removeApp(app) }} />}
    </div>
  )
}

// ── Режим сотрудника: пароль менеджера для установки со страницы /apps ───────
function StaffCodeCard({ api, config, onSaved }: { api: Api; config: InstallsConfig; onSaved: () => Promise<void> }) {
  const [code, setCode] = useState('')
  const [show, setShow] = useState(false)
  const [saving, setSaving] = useState(false)
  const save = async (e: React.FormEvent) => {
    e.preventDefault()
    if (code.trim().length < 4) { toast('Пароль — минимум 4 символа', 'error'); return }
    setSaving(true)
    const ok = await call<InstallsConfig>(api, '/staff-code', { method: 'POST', body: { code: code.trim() } })
    setSaving(false)
    if (ok) { setCode(''); await onSaved(); toast('Пароль менеджера сохранён', 'success') }
  }
  const clear = async () => {
    if (!(await confirmDialog({ title: 'Убрать пароль менеджера?', message: 'Режим сотрудника на странице /apps выключится: ставить приложения оттуда будет нельзя.', confirmLabel: 'Убрать', danger: true }))) return
    if (await call(api, '/staff-code', { method: 'DELETE' })) { await onSaved(); toast('Пароль убран', 'success') }
  }
  return (
    <section data-staff-card data-set={config.staff_code_set ? '1' : '0'}>
      <div className={CARD}>
        <div className="flex flex-wrap items-start gap-4">
          <div className="min-w-0 flex-1 basis-72 text-sm text-slate-300">
            <div className="flex items-center gap-2 font-medium text-white">
              <span className={`h-2.5 w-2.5 rounded-full ${config.staff_code_set ? 'bg-emerald-400' : 'bg-slate-600'}`} />
              {config.staff_code_set ? 'Пароль менеджера задан' : 'Пароль менеджера не задан'}
            </div>
            <p className="mt-1">Менеджер открывает на своём устройстве страницу <a href="/apps" target="_blank" rel="noreferrer" className="text-yellow-300 underline decoration-dotted">/apps</a>, нажимает «Я сотрудник TakeSmart», вводит пароль и выбирает приложения. У покупателей пароля нет: они могут только посмотреть каталог или оставить заявку.</p>
            <p className="mt-1 text-xs text-slate-500">Используйте отдельный пароль менеджера. Не вводите здесь пароль Apple ID.</p>
          </div>
          <form onSubmit={save} className="flex w-full flex-wrap items-center gap-2 sm:w-auto">
            <div className="relative">
              <input value={code} onChange={e => setCode(e.target.value)} type={show ? 'text' : 'password'} autoComplete="new-password" placeholder={config.staff_code_set ? 'Новый пароль' : 'Придумайте пароль'} minLength={4} maxLength={40} className={`${INPUT} pr-10 sm:w-56`} data-staff-code-input />
              <button type="button" onClick={() => setShow(v => !v)} aria-label={show ? 'Скрыть пароль' : 'Показать пароль'} className="absolute right-2 top-1/2 -translate-y-1/2 rounded p-1 text-slate-500 hover:text-white"><AdminIcon name="eye" className="h-4 w-4" /></button>
            </div>
            <button type="submit" disabled={saving || code.trim().length < 4} className={BTN_PRIMARY} data-staff-code-save>{saving ? 'Сохраняем…' : config.staff_code_set ? 'Сменить' : 'Сохранить'}</button>
            {config.staff_code_set && <button type="button" onClick={clear} className={`${BTN_ROW} text-red-300`} data-staff-code-clear>Убрать</button>}
          </form>
        </div>
      </div>
    </section>
  )
}

// ── Apple ID салона: с них на самом деле скачиваются приложения ──────────────
type OpenView = (view: 'new' | 'catalog', accountId?: string) => void

export function AccountsSection({ api, accounts, catalog, reload, onView, children, initialAccount, quick }: { quick?: (id:string)=>void; onView: OpenView; children: React.ReactNode; initialAccount?: string; api: Api; accounts: InstallAccount[]; catalog: CatalogApp[]; reload: () => Promise<void> }) {
  const [accountId, setAccountId] = useState<string | null>(initialAccount ?? null)
  const [choosing, setChoosing] = useState(false)
  const [connect, setConnect] = useState(false)
  const [fileOpen, setFileOpen] = useState(false)
  const account = accounts.find(a => a.id === accountId) || accounts.find(a => a.is_active) || accounts[0] || null
  const [stations, setStations] = useState<StationLite[]>([])
  const [addOpen, setAddOpen] = useState(false)
  const [busy, setBusy] = useState(false)

  const [stationId, setStationId] = useState('')
  const [connection, setConnection] = useState<'checking' | 'ok' | 'error'>('checking')
  const [result, setResult] = useState('')
  const running = useRef(false)

  useEffect(() => {
    let alive = true
    let timer = 0
    const load = async () => {
      try {
        const r = await api('/stations')
        if (!r.ok) throw new Error()
        const data: StationLite[] = await r.json()
        if (alive) { setStations(data); setConnection('ok') }
      } catch { if (alive) setConnection('error') }
      if (alive) timer = window.setTimeout(load, 3000)
    }
    if (quick && !connect && catalog.some(a=>a.account_id === initialAccount && hasPurchaseRecord(a))) return
    void load()
    return () => { alive = false; window.clearTimeout(timer) }
  }, [api, quick, connect, catalog, initialAccount])

  const match = (s: StationLite) => account && s.state.apple?.email?.toLowerCase() === maskEmail(account.apple_id).toLowerCase()
  const available = stations.filter(s => s.online && s.is_active)
  const station = stations.find(s => s.id === stationId) || available.find(match) || available[0] || stations[0]
  const consoleState = station?.state.console
  const status = consoleState?.login?.status
  const online = Boolean(connection === 'ok' && station?.online && station.is_active)
  const signedIn = Boolean(online && station?.state.apple?.logged_in)
  const waiting = online && !signedIn && status === 'need_code'
  const canRead = !!(signedIn && account && match(station) && !consoleState?.simulate && !consoleState?.purchases_loading && !station.state.busy && !consoleState?.tools_missing?.length)
  const rows = account ? catalog.filter(a => a.account_id === account.id && a.source === 'import') : []
  const latest = rows.find(a => a.history_checked_at)?.history_checked_at
  const stateText = connection === 'checking' ? 'Проверяем связь' : connection === 'error' ? 'Нет ответа сервера'
    : !online ? 'Mac не на связи' : consoleState?.simulate ? 'Демонстрационный режим'
    : consoleState?.tools_missing?.length ? 'Не хватает утилит' : waiting ? 'Apple запрашивает 2FA'
    : !signedIn ? status === 'error' ? 'Не удалось войти' : status === 'working' ? 'Идёт вход' : 'Нужен вход на Mac'
    : !account ? 'Выберите Apple ID' : !match(station) ? 'На Mac другой Apple ID'
    : consoleState?.purchases_loading || busy ? 'Читаем историю' : station.state.busy ? 'Mac занят' : 'Готов к сверке'

  const runImport = async () => {
    if (!account?.is_active || !station || !canRead || ambiguous || running.current) return
    running.current = true
    setBusy(true)
    setResult('')
    try {
      const prefix = '/accounts/' + account.id
      const init = (after_version?: number) => ({
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ station_id: station.id, after_version }),
      })
      const start = await api(prefix + '/refresh', init())
      if (!start.ok) { setResult(await errorText(start)); return }
      const { after_version } = await start.json()
      const deadline = Date.now() + 240000
      while (Date.now() < deadline) {
        await new Promise(resolve => window.setTimeout(resolve, 2000))
        const r = await api(prefix + '/import', init(after_version))
        if (r.status === 409 && (await r.clone().json().catch(() => null))?.detail?.code === 'reading') continue
        if (!r.ok) { setResult(await errorText(r)); return }
        const out = await r.json()
        const message = 'Сверка завершена. С Mac — ' + out.total + ', новых — ' + out.created + ', не подтверждено — ' + out.missing + '.'
        setResult(message + ' Проверяем российский App Store…')
        const store = await call<{ removed: number; failed: number }>(api, '/catalog/check-store', {
          method: 'POST', body: { account_id: account.id },
        })
        const detail = !store ? 'Доступность не проверена. Повторите сверку в каталоге.'
          : 'Вне App Store РФ с учётом старых записей — ' + store.removed + '.' +
            (store.failed ? ' Не удалось проверить — ' + store.failed + '.' : '')
        setResult(message + ' ' + detail)
        toast(message + ' ' + detail, !store || store.failed ? 'info' : 'success')
        await reload()
        if (quick) setConnect(false)
        return
      }
      setResult('Mac не прислал свежий список за 4 минуты. Проверьте вход и повторите сверку.')
    } catch { setResult('Потеряна связь с сервером. Обновите страницу, чтобы проверить результат.') }
    finally { running.current = false; setBusy(false) }
  }
  const [preview, setPreview] = useState<number | null>(null) // null — автошаг, -1 — всё свёрнуто
  const [editing, setEditing] = useState(false)
  const [managing, setManaging] = useState(false)
  const [more, setMore] = useState(false)
  const purchases = account ? catalog.filter(a => a.account_id === account.id && hasPurchaseRecord(a)) : []
  const fromFile = purchases.filter(a => a.source === 'archive').length
  const ambiguous = !!account && accounts.some(a => a.id !== account.id && maskEmail(a.apple_id).toLowerCase() === maskEmail(account.apple_id).toLowerCase())
  const current = !account?.is_active ? 0 : busy ? 2 : purchases.length ? 4 : canRead && !ambiguous ? 2 : 1
  const step = preview ?? Math.min(3, current)
  const ready = current === 4
  const selectAccount = (id: string) => {
    setAccountId(id)
    setStationId('')
    setResult('')
    setPreview(null)
    setManaging(false)
  }
  const stationHint = !account?.is_active ? 'Сначала добавьте или включите Apple ID в первом шаге.'
    : connection === 'checking' ? 'Проверяем связь с помощником…'
    : connection === 'error' ? 'Не удалось проверить подключение. Проверьте интернет. Повторим автоматически.'
    : !online ? 'Откройте TakeSmart Station на рабочем Mac. Проверьте интернет и оставьте Mac включённым.'
    : consoleState?.simulate ? 'На Mac запущена демонстрация. Запустите помощник в обычном режиме.'
    : consoleState?.tools_missing?.length ? 'На Mac не установлены ' + consoleState.tools_missing.join(', ') + '. Завершите настройку помощника.'
    : ambiguous ? 'Две записи совпадают по скрытому адресу. Проверьте список аккаунтов перед обновлением.'
    : waiting ? 'Проверьте запрос Apple на доверенном устройстве. Подтвердите свой вход в помощнике на Mac. В TakeSmart виден только статус.'
    : signedIn && account && !match(station) ? 'В помощнике другой аккаунт. Откройте его на Mac, выйдите из текущей записи и выберите ' + account.apple_id + '.'
    : status === 'error' && !signedIn ? 'Не удалось войти. Откройте помощник на Mac и проверьте сообщение об ошибке.'
    : !signedIn && status === 'working' ? 'Дождитесь ответа Apple. Статус обновится автоматически.'
    : !signedIn ? 'На рабочем Mac откройте помощник для сверки. Укажите ' + account.apple_id + ' и нажмите «Войти». Затем вернитесь сюда.'
    : consoleState?.purchases_loading || busy ? 'Mac читает покупки. Дождитесь окончания загрузки.'
    : station.state.busy ? 'На Mac выполняется другая операция. Дождитесь её окончания.'
    : 'Адрес в помощнике совпадает с выбранной записью. Можно обновить покупки.'
  const helper = <a className="ts-main" href="http://127.0.0.1:8765/" target="_blank" rel="noreferrer" data-open-helper>
    Открыть помощник на Mac <AdminIcon name="external" />
  </a>
  const sync = <button type="button" disabled={busy || !canRead || ambiguous || !account?.is_active}
    className="ts-main" onClick={() => { setPreview(null); void runImport() }} data-import-btn>
    <AdminIcon name="refresh" className={busy ? 'animate-spin' : ''} />{busy ? 'Обновляем…' : 'Обновить покупки'}
  </button>
  const add = <button type="button" disabled={busy || editing} onClick={() => setAddOpen(true)} className="ts-main" data-add-account>
    <AdminIcon name="plus" />Добавить Apple ID
  </button>
  const remove = async (a: InstallAccount) => {
    if (!(await confirmDialog({
      title: 'Удалить «' + a.label + '» из TakeSmart?',
      message: a.apple_id + '. Удалятся записи приложений этого аккаунта (' + a.apps_total + ') и заметки к ним. Сам аккаунт Apple, общий каталог и закрытые заказы сохранятся.',
      confirmLabel: 'Удалить из TakeSmart', danger: true,
    }))) return
    setEditing(true)
    try {
      if (await call(api, '/accounts/' + a.id, { method: 'DELETE' })) {
        await reload()
        selectAccount('')
        toast('Запись удалена из TakeSmart', 'success')
      }
    } finally { setEditing(false) }
  }
  const toggle = async (a: InstallAccount) => {
    setEditing(true)
    try {
      if (await call(api, '/accounts/' + a.id, { method: 'PATCH', body: { is_active: !a.is_active } })) {
        await reload()
        setPreview(null)
      }
    } finally { setEditing(false) }
  }
  const steps = [
    ['Добавьте Apple ID', account ? account.apple_id : 'Укажите почту аккаунта с покупками'],
    ['Войдите в помощник на Mac', online ? stateText : 'Проверьте подключение компьютера'],
    ['Загрузите покупки', latest ? 'Последняя сверка · ' + timeAgo(latest) : 'Получите список приложений из истории'],
    ['Выберите приложения для заказов', purchases.length ? 'В покупках · ' + purchases.length : 'Отметьте нужные в каталоге'],
  ]
  if (quick) {
    const active = accounts.filter(a=>a.is_active)
    const first = !purchases.length
    const checkStore = async () => {
      if (busy || !account?.is_active) return
      setBusy(true)
      setResult('Проверяем ссылки App Store…')
      try {
        const response = await call<{failed:number}>(api, '/catalog/check-store', {
          method: 'POST', body: { account_id: account.id },
        })
        if (!response) { setResult('Не удалось проверить ссылки. Попробуй ещё раз.'); return }
        await reload()
        setResult(response.failed ? 'Часть ссылок не удалось проверить.' : 'Ссылки на приложения обновлены.')
        setConnect(false)
      } finally { setBusy(false) }
    }
    const importPanel = <div className="ss-connect">
      <strong>{busy ? 'Обновляем каталог…' : canRead && !ambiguous ? 'Аккаунт подключён' : 'Подключи покупки на Mac'}</strong>
      <p>{busy ? 'Оставь страницу открытой до конца проверки.' : canRead && !ambiguous ? 'Нажми «Обновить покупки». Старые выпуски можно добавить из файла IPA Downloader.' : stationHint}</p>
      {available.length>1 && <select className="ts-alt" disabled={busy} value={station?.id || ''} aria-label="Рабочий Mac" onChange={e=>setStationId(e.target.value)}>
        {available.map(x=><option key={x.id} value={x.id}>{x.name}</option>)}</select>}
      {!busy && <div className="ss-buttons">
        {canRead && !ambiguous ? sync : helper}
        {!first && <button className="ts-alt" onClick={checkStore}>Проверить ссылки без Mac</button>}
        <button className="ts-alt" onClick={()=>{setConnect(false);setFileOpen(true)}}>Из IPA Downloader</button>
      </div>}
      {result && <p role="status">{result}</p>}
    </div>
    return <div className="ss-accounts">
      {account?.is_active ? <>
        <div className="ss-owner">
          <span className="ss-user"><AdminIcon name="users"/></span>
          <div className="ss-id">
            {active.length > 1 ? <select disabled={busy} aria-label="Аккаунт истории" value={account.id} onChange={e=>quick(e.target.value)}>
              {active.map(a=><option key={a.id} value={a.id}>{a.label} · {maskEmail(a.apple_id)}</option>)}</select> : <strong>{account.label}</strong>}
            <small>{active.length === 1 && maskEmail(account.apple_id)+' · '}{first ? 'Нет покупок' : 'С Mac · '+(purchases.length-fromFile)+' · Из файла · '+fromFile}{latest && ' · '+timeAgo(latest)}</small>
          </div>
          <div className="ss-buttons">
            {!first && <button className="ts-alt" disabled={busy} onClick={()=>{setResult('');setConnection('checking');setConnect(true)}}><AdminIcon name="refresh"/>Обновить</button>}
            {!first && <button className="ts-alt" disabled={busy} onClick={()=>setFileOpen(true)}>Из IPA Downloader</button>}
            <button className="ts-alt" disabled={busy} onClick={()=>setAddOpen(true)}><AdminIcon name="plus"/>Apple ID</button>
          </div>
        </div>
        {first ? importPanel : connect && <Modal title="Обновить каталог" onClose={()=>{if(!busy)setConnect(false)}}>{importPanel}</Modal>}
        {!connect && !first && result && <p role="status" className="ss-note">{result}</p>}
        {fileOpen && <PurchaseArchiveDialog accounts={[account]} catalog={catalog} api={api} close={()=>setFileOpen(false)}
          saved={async()=>{setFileOpen(false);await reload()}}/>}
      </> : <div className="ss-empty"><strong>Подключи аккаунт с покупками</strong>
        <p>Добавь почту Apple ID. После входа на Mac здесь появится список приложений.</p>
        {add}
        {accounts.length>0 && <p>Чтобы включить сохранённый аккаунт, открой «Ещё» → «Настройки».</p>}
      </div>}
      {addOpen && <AddAccountModal api={api} onClose={()=>setAddOpen(false)} onAdded={async a=>{setAddOpen(false);quick(a.id);await reload()}}/>}
    </div>
  }
  return (
    <div className="ts-onboard" data-accounts data-setup-guide>
      <div className="ts-guide-panel" data-no-accounts={!account || undefined}>
        <header>
          <div><h2>{ready ? 'Можно оформить заказ' : 'Настройка приложений'}</h2>
            <p>{ready ? 'Нажми «К приложениям» и выбери «Скачать».' : 'Помощник на Mac читает покупки. Загрузку подтверждает владелец iPhone в App Store.'}</p>
          </div>
          <div className="ts-meter" aria-label={'Выполнено шагов ' + current + ' из 4'}>
            <b>{current} из 4</b><span>{steps.map(([name], i) => <i key={name} data-done={i < current} />)}</span>
          </div>
        </header>
        <ol className="ts-guide-steps">
          {steps.map(([name, hint], i) => (
            <li key={name} data-done={i < current} data-open={step === i}>
              <button type="button" aria-expanded={step === i} aria-current={current === i ? 'step' : undefined}
                onClick={() => setPreview(step === i ? -1 : i === Math.min(current, 3) ? null : i)} disabled={busy} data-setup-step={i + 1}>
                <span className="ts-step-num">{i < current ? <AdminIcon name="check" /> : i + 1}</span>
                <span><b>{name}</b>{step !== i && <small>{hint}</small>}</span>
                <AdminIcon name="chevronRight" />
              </button>
              {step === i && <div className="ts-step-body">
                {i === 0 && <>
                  {!account ? <>
                    <p>Нужен аккаунт Apple, с которого уже скачивали нужные приложения. В TakeSmart добавьте только его почту.</p>
                    <div className="ts-actions">{add}<button type="button" className="ts-guide-link" onClick={() => setMore(!more)} aria-expanded={more}>Где взять Apple ID?</button></div>
                    {more && <p className="ts-inline-help">На iPhone откройте App Store → фото профиля → «Приложения и история покупок» → «Мои приложения». Проверьте список. Если аккаунта салона ещё нет, <a target="_blank" rel="noreferrer" href="https://account.apple.com/">создайте его у Apple ↗</a>. У нового аккаунта история будет пустой. Для заказов используйте отдельную почту салона, её увидит клиент.</p>}
                  </> : <>
                    <p>{account.apple_id} · {account.is_active ? 'Адрес сохранён в TakeSmart. Вход в Apple выполняется отдельно на Mac.' : 'Эта запись выключена. Включите её или выберите другую.'}</p>
                    <div className="ts-actions">
                      {!account.is_active ? <button type="button" className="ts-main" disabled={editing} onClick={() => toggle(account)}>Включить аккаунт</button> :
                        <button type="button" className="ts-alt" onClick={() => setPreview(null)}>К текущему шагу</button>}
                      <button type="button" onClick={() => setAddOpen(true)} className="ts-guide-link" disabled={busy}>Добавить другой Apple ID</button>
                    </div>
                  </>}
                </>}
                {i === 1 && <>
                  <p data-apple-confirm>{stationHint}</p>
                  <div className="ts-actions">{helper}{canRead && !ambiguous && <button type="button" className="ts-alt" onClick={() => setPreview(2)}>К покупкам</button>}</div>
                  <small>Для сверки нужен аккаунт салона. Адрес помощника на Mac — <code>127.0.0.1:8765</code>.</small>
                </>}
                {i === 2 && <>
                  <p>{canRead && !ambiguous ? 'Загрузите список с Mac в закрытый каталог. Дождитесь результата на этой странице. Повторять перед каждым заказом не нужно.' : stationHint}</p>
                  {canRead && !ambiguous && <small>На Mac · {station.state.apple?.purchases_count ?? '—'}   /   В админке · {purchases.length}</small>}
                  <div className="ts-actions">{sync}{(!canRead || ambiguous) && <button type="button" className="ts-guide-link" onClick={() => setPreview(account ? 1 : 0)}>Как подключить?</button>}</div>
                </>}
                {i === 3 && <>
                  <p>{purchases.length ? 'Список загружен. Если чего-то не хватает, откройте «Каталог» → «Из IPA Downloader». Запись в истории не гарантирует загрузку.' : 'После загрузки покупок выберите нужные приложения. В карточке можно указать знакомое название для сотрудников.'}</p>
                  <div className="ts-actions">
                    {ready && <button type="button" className="ts-main" onClick={() => account && onView('new', account.id)} data-start-order>Новый заказ <AdminIcon name="arrowRight" /></button>}
                    <button type="button" className={ready ? 'ts-alt' : 'ts-main'} onClick={() => onView('catalog', purchases.length ? account?.id : undefined)} data-view-purchases>{purchases.length ? 'Открыть покупки' : 'Открыть каталог'}</button>
                  </div>
                </>}
                {step !== Math.min(current, 3) && i > current && <button type="button" className="ts-guide-link" onClick={() => setPreview(null)}>Вернуться к шагу {current + 1}</button>}
              </div>}
            </li>
          ))}
        </ol>
        {result && <p role="status" data-sync-result>{result}</p>}
      </div>
      <aside className="ts-guide-side">
        <section className="ts-guide-panel" data-import-box>
          <h3>Подключения</h3>
          <div className="ts-line ts-connection">
            <span className="ts-symbol"><AdminIcon name="users" /></span>
            <div><strong>{account?.label || 'Apple ID'}</strong><small>{account?.apple_id || 'Почта не добавлена'}</small></div>
            {account ? <button type="button" onClick={() => setManaging(!managing)} className="ts-guide-link" aria-expanded={managing} data-manage-accounts>{managing ? 'Свернуть' : accounts.length > 1 ? 'Выбрать · ' + accounts.length : 'Управлять'}</button>
              : <button type="button" className="ts-guide-link" onClick={() => setAddOpen(true)}>Добавить</button>}
          </div>
          {managing && account && <div className="ts-manage-accounts">
            {accounts.map(a => <div key={a.id} data-account={a.id}>
              <button type="button" className="ts-account-choice" aria-pressed={account.id === a.id} disabled={busy || editing} onClick={() => selectAccount(a.id)}>
                {a.label} {a.is_active ? '' : '· выключен'} {a.id === account.id && '✓'}<small>{a.apple_id}</small>
              </button>
              <div className="ts-actions">
                <button type="button" disabled={busy || editing} onClick={() => toggle(a)}>{a.is_active ? 'Выключить' : 'Включить'}</button>
                <button type="button" disabled={busy || editing} onClick={() => remove(a)} aria-label={'Удалить ' + a.label} className="text-rose-300">Удалить</button>
              </div>
            </div>)}
            <button type="button" className="ts-guide-link" disabled={busy || editing} onClick={() => setAddOpen(true)}>+ Добавить Apple ID</button>
          </div>}
          <div className="ts-line ts-connection">
            <span className="ts-symbol"><AdminIcon name="dock" /></span>
            <div><strong>{station?.name || 'Помощник на Mac'}</strong>
              <small role="status" data-station-status data-online={online && signedIn && !!match(station)}>{online ? 'На связи' : stateText}{online && (' · ' + (!signedIn ? waiting ? 'Нужен код на Mac' : 'Нет входа' : station.state.apple?.email || 'Вход выполнен'))}</small></div>
            {stations.length > 1 && <button type="button" className="ts-guide-link" disabled={busy} onClick={() => setChoosing(!choosing)} aria-expanded={choosing}>Сменить</button>}
          </div>
          {choosing && stations.length > 1 && <select className={INPUT} disabled={busy} aria-label="Выбрать Mac" value={station?.id || ''} onChange={e => { setStationId(e.target.value); setResult(''); setChoosing(false); setPreview(null) }}>
            {stations.map(s => <option key={s.id} value={s.id}>{s.name} · {s.online ? 'на связи' : 'нет связи'}</option>)}
          </select>}
          <div className="ts-line ts-connection">
            <span className="ts-symbol"><AdminIcon name="layers" /></span>
            <div><strong>Покупки · {purchases.length}</strong><small>С Mac · {purchases.length - fromFile} / Из файла · {fromFile}</small><small>{latest ? 'Сверено ' + timeAgo(latest) : 'История ещё не загружена'}</small></div>
            {account && <button type="button" className="ts-guide-link" disabled={busy} onClick={() => {
              const target = !account.is_active ? 0 : canRead && !ambiguous ? 2 : 1
              setPreview(target === current ? null : target)
              document.querySelector<HTMLElement>('[data-setup-step="' + (target + 1) + '"]')?.focus()
            }}>{latest ? 'Обновить' : 'Настроить'}</button>}
          </div>
          {signedIn && account && match(station) && !ambiguous && <div className="ts-catalog-note" data-station-summary>
            {consoleState?.purchase_error ? <span role="alert" className="text-amber-300">{consoleState.purchase_error} Проверьте интернет на Mac и повторите шаг 3. Сохранённые покупки доступны.</span> :
              <>На Mac · {station.state.apple?.purchases_count ?? '—'} для iPhone
                {Boolean(consoleState?.excluded_count) && <> · исключено {consoleState?.excluded_count}. <a href="http://127.0.0.1:8765/" target="_blank" rel="noreferrer" className="ts-guide-link">Причины на Mac ↗</a></>}
              </>}
          </div>}
          <p className="ts-catalog-note">Базовых карточек — {catalog.filter(a => !a.account_id).length}. Все подтверждённые покупки доступны в «Новом заказе».</p>
        </section>
        {children}
      </aside>
      {addOpen && <AddAccountModal api={api} onClose={() => setAddOpen(false)} onAdded={async a => { setAddOpen(false); await reload(); selectAccount(a.id) }} />}
    </div>
  )
}

function AddAccountModal({ api, onClose, onAdded }: { api: Api; onClose: () => void; onAdded: (a: InstallAccount) => void }) {
  const [label, setLabel] = useState('Салон')
  const [appleId, setAppleId] = useState('')
  const [note, setNote] = useState('')
  const [saving, setSaving] = useState(false)
  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    setSaving(true)
    const a = await call<InstallAccount>(api, '/accounts', { method: 'POST', body: { label: label.trim(), apple_id: appleId.trim(), note: note.trim() || null } })
    setSaving(false)
    if (a) { toast('Аккаунт добавлен', 'success'); onAdded(a) }
  }
  return (
    <Modal title="Добавить Apple ID в TakeSmart" onClose={onClose}>
      <form onSubmit={submit} className="space-y-3" data-account-form>
        <p className="text-sm text-slate-400">Добавь почту, затем войди на рабочем Mac. Список покупок увидят сотрудники. При оформлении заказа клиент может увидеть адрес. Пароль и коды здесь не нужны.</p>
        <label className="block text-sm text-slate-300">Почта Apple ID
          <input value={appleId} onChange={e => setAppleId(e.target.value)} type="email" required maxLength={160} autoFocus autoComplete="off" placeholder="name@example.com" className={INPUT + ' mt-1'} data-account-email />
        </label>
        <label className="block text-sm text-slate-300">Название для сотрудников
          <input value={label} onChange={e => setLabel(e.target.value)} required minLength={2} maxLength={80} placeholder="Например, Салон" className={INPUT + ' mt-1'} data-account-label />
        </label>
        <label className="block text-sm text-slate-300">Заметка для смены · по желанию
          <input value={note} onChange={e => setNote(e.target.value)} maxLength={300} placeholder="Где лежит доверенный iPhone" className={INPUT + ' mt-1'} />
        </label>
        <div className="flex justify-end gap-2">
          <button type="button" onClick={onClose} className={BTN_SECONDARY}>Отмена</button>
          <button type="submit" disabled={saving || !appleId.trim() || label.trim().length < 2} className={BTN_PRIMARY} data-account-save>{saving ? 'Сохраняем…' : 'Добавить'}</button>
        </div>
      </form>
    </Modal>
  )
}

function CategoryField({ value, onChange, categories }: { value: string; onChange: (v: string) => void; categories: string[] }) {
  const options = Array.from(new Set([...categories.filter(c => c !== 'Прочее'), 'Банки', 'Маркетплейсы', 'Транспорт', 'Сервисы', 'Связь', 'Госуслуги']))
  return (
    <label className="block text-sm text-slate-300">Группа в каталоге
      <input value={value} onChange={e => onChange(e.target.value)} list="install-categories" maxLength={40} placeholder="Банки, Маркетплейсы…" className={`${INPUT} mt-1`} data-app-category />
      <datalist id="install-categories">{options.map(c => <option key={c} value={c} />)}</datalist>
    </label>
  )
}

function AppEditor({ api, app, categories, onClose, onSaved, onDelete }: {
  api: Api; app?: CatalogApp; categories: string[]; onClose: () => void; onSaved: () => void; onDelete?: () => void
}) {
  const [name, setName] = useState(app?.name || '')
  const [label, setLabel] = useState(app?.staff_label || '')
  const [aliases, setAliases] = useState(app?.search_aliases || '')
  const [note, setNote] = useState(app?.staff_note || '')
  const [title, setTitle] = useState(app?.title || '')
  const [icon, setIcon] = useState(app?.icon_url || '')
  const [storeId, setStoreId] = useState(app?.store_id ? String(app.store_id) : '')
  const [category, setCategory] = useState(app?.category || '')
  const [isBank, setIsBank] = useState(app?.is_bank || false)
  const [active, setActive] = useState(app?.is_active ?? false)
  const [bundle, setBundle] = useState(app?.bundle_id || '')
  const [saving, setSaving] = useState(false)
  const archive = app?.source === 'archive'
  const imported = archive || app?.source === 'import'
  const lead = historicalLead(name)
  const customer = title.trim() || name.trim()
  const staff = label.trim() || customer
  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (saving) return
    if (storeId.trim() && (!/^\d+$/.test(storeId.trim()) || !Number.isSafeInteger(Number(storeId)) || Number(storeId) < 1)) {
      toast('Проверьте App Store ID', 'error')
      return
    }
    setSaving(true)
    const ok = await call(api, app ? '/catalog/' + app.id : '/catalog', {
      method: app ? 'PATCH' : 'POST',
      body: {
        ...(!imported && name.trim() !== app?.name ? { name: name.trim() } : {}),
        ...(!app?.account_id && bundle.trim() !== app?.bundle_id ? { bundle_id: bundle.trim() } : {}),
        staff_label: label.trim() || null, search_aliases: aliases.trim() || null, staff_note: note.trim() || null,
        title: title.trim() || null, icon_url: icon.trim() || null, store_id: storeId.trim() ? Number(storeId) : null,
        category: category.trim() || null, is_bank: isBank, is_active: active,
      },
    })
    setSaving(false)
    if (ok) { toast(active ? 'Карточка сохранена' : 'Сохранено в скрытых', 'success'); onSaved() }
  }
  return (
    <Modal title={app ? 'Карточка приложения' : 'Добавить приложение'} onClose={onClose} wide>
      <form onSubmit={submit} className="ts-identity" data-add-app-form={!app || undefined}>
        <header>
          <AppIcon key={staff} app={resolveApp({ name: staff || 'А', icon: labelIcon(label) || app?.icon_url || null, bundle_id: bundle })} size={52} />
          <div><small>В админке</small><b>{staff || 'Название сервиса'}</b></div>
          <AdminIcon name="arrowRight" className="h-5 w-5 text-slate-500" />
          <div><small>На витрине</small><b>{customer || 'Как в покупках'}</b></div>
          <span>{active ? 'Включено' : 'Скрыто'}</span>
        </header>
        <div className="ts-fields">
          <section>
            <h4><AdminIcon name="users" />Только для сотрудников</h4>
            <label>Что это за приложение
              <input value={label} onChange={e => setLabel(e.target.value)} maxLength={120} placeholder="Например, Т-Банк" className={INPUT} data-staff-label />
            </label>
            <LabelSuggestions value={label} storeId={Number(storeId)} choose={setLabel} disabled={saving}/>
            {lead && !label.trim() && <div className="ts-lead">
              <button type="button" onClick={() => setLabel(lead.label)} data-use-lead>Указать «{lead.label}»</button>
              <a href={lead.url} target="_blank" rel="noreferrer">{lead.source} ↗</a>
              <p>Так назывался один из выпусков. Сверьте разработчика и ID перед выбором.</p>
            </div>}
            <label>Другие названия для поиска
              <input value={aliases} onChange={e => setAliases(e.target.value)} maxLength={500} placeholder="Тинькофф, Tinkoff, T-Bank" className={INPUT} data-search-aliases />
            </label>
            <label>Заметка для смены
              <textarea value={note} onChange={e => setNote(e.target.value)} rows={2} maxLength={800} placeholder="Как отличить выпуск, когда проверяли" className={INPUT} data-staff-note />
            </label>
            <p>Эти поля видны в админке. В заказе клиент сможет скопировать точное название из покупок.</p>
          </section>
          <section>
            <h4><AdminIcon name="layers" />Покупки и витрина</h4>
            <label>Точное название в покупках
              <span className="relative block">
                <input value={name} onChange={e => setName(e.target.value)} readOnly={imported} required maxLength={200} placeholder="Как указано в App Store" className={INPUT + ' pr-11'} data-new-app-name />
                {!!name && <button type="button" aria-label="Скопировать название" onClick={() => copyText(name.trim(), 'Название скопировано')} className="absolute inset-y-0 right-0 px-3 text-slate-400"><AdminIcon name="copy" className="h-4 w-4" /></button>}
              </span>
            </label>
            <label>Название на витрине
              <input value={title} onChange={e => setTitle(e.target.value)} maxLength={120} placeholder={name || 'Как в покупках'} className={INPUT} data-public-title />
            </label>
            <CategoryField value={category} onChange={setCategory} categories={categories} />
            <div className="flex flex-wrap gap-4">
              <Toggle checked={isBank} onChange={setIsBank} label="Банк" />
              {archive ? <span>Только в админке</span> : <Toggle checked={active} onChange={setActive} label={imported ? "Включить для витрины" : "В заказах и на витрине"} testId="app-active" />}
            </div>
          </section>
        </div>
        <details open={!app}>
          <summary>Данные App Store <span>{archive ? 'Из файла' : bundle || 'Укажите Bundle ID'}{storeId && ' · ' + storeId}</span></summary>
          <div>
            {!archive && <label>Bundle ID
              <input value={bundle} onChange={e => setBundle(e.target.value)} required readOnly={!!app?.account_id} minLength={3} maxLength={200} placeholder="com.example.app" className={INPUT} data-new-app-bundle data-edit-bundle />
            </label>}
            <label>App Store ID
              <input readOnly={archive} value={storeId} onChange={e => setStoreId(e.target.value)} inputMode="numeric" placeholder="Числовой ID" className={INPUT} />
            </label>
            <label>Ссылка на иконку
              <input value={icon} onChange={e => setIcon(e.target.value)} maxLength={500} placeholder="https://…" className={INPUT} />
            </label>
          </div>
        </details>
        <footer>
          {onDelete && <button type="button" disabled={saving} onClick={onDelete} className="mr-auto p-2 text-red-300" aria-label="Удалить"><AdminIcon name="trash" className="h-5 w-5" /></button>}
          <button type="button" onClick={onClose} className={BTN_SECONDARY}>Отмена</button>
          <button type="submit" disabled={saving || !name.trim() || bundle.trim().length < 3} className={BTN_PRIMARY} data-new-app-save>{saving ? 'Сохраняем…' : app ? 'Сохранить' : 'Добавить'}</button>
        </footer>
      </form>
    </Modal>
  )
}

const SETTINGS_SECTIONS = [
  ['set-staff', 'Доступ менеджера', 'zap'],
  ['set-page', 'Витрина для клиентов', 'external'],
  ['set-prices', 'Цены', 'ruble'],
  ['set-install', 'Время и помощь', 'clock'],
  ['set-contacts', 'Контакты и оплата', 'users'],
  ['set-memo', 'Частые вопросы', 'chat'],
] as const

function SettingsBlock({ id, title, hint, children }: { id: string; title: string; hint?: string; children: React.ReactNode }) {
  return (
    <section id={id} className="scroll-mt-6" data-settings-block={id}>
      <h3 className="sr-only">{title}</h3>
      {hint && <p className="mt-0.5 max-w-3xl text-sm text-slate-400">{hint}</p>}
      <div className="mt-3">{children}</div>
    </section>
  )
}

const escapeHtml = (v: string) => v.replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch] as string))

export function SettingsTab({ api, accounts, catalog, config, reload, onView, initialAccount }: {
  onView: OpenView; initialAccount?: string
  api: Api; accounts: InstallAccount[]; catalog: CatalogApp[]; config: InstallsConfig; reload: () => Promise<void>
}) {
  const [panel, setPanel] = useState<typeof SETTINGS_SECTIONS[number][0] | null>(null)
  const [draft, setDraft] = useState<InstallsConfig | null>(null)
  const [saving, setSaving] = useState(false)
  const qrBox = useRef<HTMLDivElement>(null)
  const form = draft ?? config
  const setForm = (fn: (f: InstallsConfig) => InstallsConfig) => setDraft(fn(form))
  const set = <K extends keyof InstallsConfig>(key: K, value: InstallsConfig[K]) => setForm(f => ({ ...f, [key]: value }))
  const dirty = draft !== null && JSON.stringify(draft) !== JSON.stringify(config)
  const num = (key: 'price' | 'bulk_price' | 'bulk_min' | 'window_minutes' | 'code_limit') => (e: React.ChangeEvent<HTMLInputElement>) =>
    set(key, Math.max(0, Math.floor(Number(e.target.value.replace(/\D/g, '')) || 0)))
  const appsUrl = `${window.location.origin}/apps`

  const save = async () => {
    setSaving(true)
    const ok = await call<InstallsConfig>(api, '/settings', { method: 'PUT', body: form })
    setSaving(false)
    if (ok) { await reload(); setDraft(null); setPanel(null); toast('Настройки сохранены', 'success') }
  }
  const printQr = () => {
    const svg = qrBox.current?.innerHTML || ''
    const w = window.open('', '_blank', 'width=640,height=820')
    if (!w) { toast('Браузер не дал открыть окно печати', 'error'); return }
    const title = escapeHtml(form.page_title.trim() || 'Приложения на iPhone')
    w.document.write(`<!doctype html><html lang="ru"><head><meta charset="utf-8"><title>${title}</title><style>
      body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;text-align:center;padding:48px 32px;color:#111}
      h1{font-size:30px;margin:0 0 8px}p{font-size:18px;margin:6px 0;color:#333}.qr svg{width:360px;height:360px;margin:28px auto}
      .url{font-size:14px;color:#777}</style></head><body>
      <h1>${title}</h1><p>Банки и сервисы, которых нет в App Store</p>
      <div class="qr">${svg}</div><p>Наведите камеру iPhone, чтобы открыть страницу услуги</p><p class="url">${escapeHtml(appsUrl)}</p>
      <script>window.onload=function(){window.print()}</script></body></html>`)
    w.document.close()
  }

  const field = 'block text-sm text-slate-300'
  const one = form.price, three = form.bulk_min <= 3 ? 3 * form.bulk_price : 3 * form.price

  const closePanel = () => {
    if (saving || (dirty && !window.confirm('Закрыть без сохранения изменений?'))) return
    setDraft(null)
    setPanel(null)
  }
  return (
    <div data-installs-settings>
      <AccountsSection api={api} accounts={accounts} catalog={catalog} reload={reload} onView={onView} initialAccount={initialAccount}>
        <section className="ts-guide-panel ts-options">
          <h3>Другие настройки</h3>
          {SETTINGS_SECTIONS.map(([id, label, icon]) =>
            <button type="button" key={id} onClick={() => setPanel(id)} data-setting-open={id}>
              <AdminIcon name={icon} />{label}
              <small>{id === 'set-page' ? (config.storefront_enabled ? 'Открыта' : 'Закрыта') :
                id === 'set-staff' ? (config.staff_code_set ? 'Пароль задан' : 'По желанию') :
                id === 'set-prices' ? rub(config.price) : id === 'set-install' ? config.window_minutes + ' мин' : ''}</small>
              <AdminIcon name="chevronRight" />
            </button>)}
        </section>
      </AccountsSection>
      {panel && <Modal title={SETTINGS_SECTIONS.find(([id]) => id === panel)?.[1] || 'Настройки'} onClose={closePanel} wide={panel === 'set-page'}>
        <div className="ts-config">
        {panel === 'set-staff' && <SettingsBlock id="set-staff" title="Доступ менеджера" hint="Пароль, по которому менеджер ставит приложения прямо со страницы /apps. У покупателей его нет.">
          <StaffCodeCard api={api} config={config} onSaved={reload} />
        </SettingsBlock>}

        {panel === 'set-page' && <SettingsBlock id="set-page" title="Страница /apps" hint="Что видят покупатели на сайте.">
          <div className="grid gap-4 xl:grid-cols-[1fr_260px]">
            <div className={`${CARD} space-y-4`}>
              <Toggle checked={form.storefront_enabled} onChange={v => set('storefront_enabled', v)} testId="cfg-storefront"
                label="Показывать каталог на странице /apps"
                hint="Выключено — посетитель видит описание услуги и «приходите в салон», а каталог открывается только менеджеру по паролю." />
              <Toggle checked={form.requests_enabled} onChange={v => set('requests_enabled', v)} disabled={!form.storefront_enabled} testId="cfg-requests"
                label="Принимать заявки с сайта"
                hint={form.storefront_enabled ? 'Покупатель выбирает приложения и оставляет имя и телефон — заявка приходит во вкладку «Заказы». Выключите, чтобы каталог был только витриной.' : 'Сначала включите показ каталога.'} />
              <Toggle checked={form.show_price} onChange={v => set('show_price', v)} testId="cfg-show-price"
                label="Показывать цены" hint="Цена за приложение в шапке страницы и сумма при выборе." />
              <Toggle checked={form.menu_link} onChange={v => set('menu_link', v)} testId="cfg-menu-link"
                label="Пункт «Приложения» в меню сайта" hint="Ссылка на /apps появится в шапке (на экранах от 1280 px), в мобильном меню и в подвале." />
              <label className={field}>Заголовок страницы
                <input value={form.page_title} onChange={e => set('page_title', e.target.value)} maxLength={120} placeholder={APPS_DEFAULT_TITLE} className={`${INPUT} mt-1`} data-cfg="page_title" />
              </label>
              <label className={field}>Подзаголовок
                <textarea value={form.page_subtitle} onChange={e => set('page_subtitle', e.target.value)} maxLength={300} rows={2} placeholder={APPS_DEFAULT_SUBTITLE} className={`${INPUT} mt-1`} data-cfg="page_subtitle" />
              </label>
              <p className="text-xs text-slate-500">Пустые поля — стандартный текст (он виден серым).</p>
            </div>
            <div className={`${CARD} flex flex-col items-center text-center`} data-apps-qr>
              <div className={LABEL}>QR для стойки</div>
              <div ref={qrBox} className="mt-3"><QrCode value={appsUrl} size={170} /></div>
              <p className="mt-2 text-xs text-slate-500">Покупатель наводит камеру — открывается /apps.</p>
              <div className="mt-3 flex flex-wrap justify-center gap-2">
                <button type="button" onClick={printQr} className={BTN_ROW} data-print-qr>Распечатать</button>
                <button type="button" onClick={() => copyText(appsUrl, 'Ссылка скопирована')} className={BTN_ROW}>Ссылка</button>
                <a href="/apps" target="_blank" rel="noreferrer" className={BTN_ROW} data-open-apps>Открыть</a>
              </div>
            </div>
          </div>
        </SettingsBlock>}

        {panel === 'set-prices' && <SettingsBlock id="set-prices" title="Цены" hint="Цена за одно приложение и скидка, когда ставят сразу несколько.">
          <div className={`${CARD} space-y-3`}>
            <div className="grid gap-3 sm:grid-cols-3">
              <label className={field}>За приложение, ₽<input value={form.price} onChange={num('price')} inputMode="numeric" className={`${INPUT} mt-1`} data-cfg="price" /></label>
              <label className={field}>Цена со скидкой, ₽<input value={form.bulk_price} onChange={num('bulk_price')} inputMode="numeric" className={`${INPUT} mt-1`} data-cfg="bulk_price" /></label>
              <label className={field}>Скидка от, шт.<input value={form.bulk_min} onChange={num('bulk_min')} inputMode="numeric" className={`${INPUT} mt-1`} data-cfg="bulk_min" /></label>
            </div>
            <p className="text-sm text-slate-400" data-price-preview>Пример: 1 приложение — {rub(one)}, 3 приложения — {rub(three)}.</p>
          </div>
        </SettingsBlock>}

        {panel === 'set-install' && <SettingsBlock id="set-install" title="Установка" hint="Правила для страницы заказа, по которой покупатель ставит приложения.">
          <div className={`${CARD} grid gap-3 sm:grid-cols-2`}>
            <label className={field}>Время на установку, мин<input value={form.window_minutes} onChange={num('window_minutes')} inputMode="numeric" className={`${INPUT} mt-1`} data-cfg="window_minutes" />
              <span className="mt-1 block text-xs text-slate-500">Столько у покупателя после «Начать установку». Потом заказ закрывается, продлить можно из карточки.</span></label>
            <label className={field}>Запросов помощи на заказ<input value={form.code_limit} onChange={num('code_limit')} inputMode="numeric" className={`${INPUT} mt-1`} data-cfg="code_limit" />
              <span className="mt-1 block text-xs text-slate-500">Лимит нажатий «Позвать сотрудника». Сбросить его можно в заказе.</span></label>
          </div>
        </SettingsBlock>}

        {panel === 'set-contacts' && <SettingsBlock id="set-contacts" title="Контакты и оплата" hint="Показываются покупателю на /apps и на странице заказа.">
          <div className={`${CARD} space-y-3`}>
            <div className="grid gap-3 sm:grid-cols-2">
              <label className={field}>Телефон<input value={form.support_phone} onChange={e => set('support_phone', e.target.value)} maxLength={40} placeholder="+7 …" className={`${INPUT} mt-1`} data-cfg="support_phone" /></label>
              <label className={field}>Telegram<input value={form.support_telegram} onChange={e => set('support_telegram', e.target.value)} maxLength={80} placeholder="@takesmart" className={`${INPUT} mt-1`} data-cfg="support_telegram" /></label>
            </div>
            <label className={field}>Как оплатить заявку с сайта
              <textarea value={form.payment_text} onChange={e => set('payment_text', e.target.value)} maxLength={600} rows={2} placeholder="Например: переводом по номеру +7 … (СБП), в комментарии укажите номер заказа" className={`${INPUT} mt-1`} data-cfg="payment_text" />
            </label>
          </div>
        </SettingsBlock>}

        {panel === 'set-memo' && <SettingsBlock id="set-memo" title="Как это работает">
          <div className="ts-help">
            <details open><summary>Зачем нужен Mac?</summary>
              <p>Помощник получает названия приложений. После сверки закройте сессию Apple на Mac. Для заказа откройте «Новый заказ», выберите приложения и покажите QR. Загрузку подтверждают на iPhone в App Store. Проверьте, что в конце в App Store снова аккаунт клиента.</p>
            </details>
            <details><summary>Почему в IPA Downloader больше приложений?</summary>
              <p>Сверьте аккаунт, номер App Store и Bundle ID. Проверьте скрытые покупки и список исключений на Mac. В каталоге можно искать по номеру, даже если название изменилось. История покупок не гарантирует доступную загрузку.</p>
            </details>
            <details><summary>Какой аккаунт выбрать?</summary>
              <p>Откройте App Store на iPhone → профиль → «Приложения и история покупок» → «Мои приложения». Нужен аккаунт, где уже есть нужные приложения. Новая почта не переносит покупки. <a href="https://support.apple.com/ru-ru/102417" target="_blank" rel="noreferrer">Инструкция Apple ↗</a></p>
            </details>
            <details><summary>Что делать, если помощник не открывается?</summary>
              <p>На Mac с установленным TakeSmart Station откройте в браузере http://127.0.0.1:8765. На другом устройстве этот адрес ведёт к нему самому. Проверьте, запущен ли помощник, и выберите нужный Mac в «Подключениях». Если на Mac уже установлен ~/takesmart_station.py, его можно запустить из Терминала командой <code>python3 ~/takesmart_station.py</code>.</p>
            </details>
            <details><summary>Зачем нужен пароль менеджера?</summary>
              <p>Только для кнопки «Я сотрудник TakeSmart» на странице /apps. Для работы в админке этот пароль не нужен. Используйте отдельный пароль, отличный от Apple ID.</p>
            </details>
            <details><summary>Куда приходит код Apple?</summary>
              <p>На доверенное устройство или номер телефона владельца Apple ID. Подтверждайте только свой вход. В админке отображается статус входа на Mac, сами коды здесь не показываются.</p>
            </details>
            <details><summary>Как проверить установку?</summary>
              <p>После сверки выйдите из Apple ID в помощнике, если закончили работу с ним. Откройте «Новый заказ», выберите приложение с отметкой «В покупках» и нажмите «На свой iPhone без оплаты». Проверьте точное название. Наличие в истории не гарантирует повторную загрузку.</p>
              <p>При предложении изменить привязку устройства остановитесь. Смена аккаунта для покупок может занять до 90 дней. Не выходите из iCloud клиента и не передавайте пароль или коды.</p>
            </details>
          </div>
        </SettingsBlock>}
        </div>
        {dirty && <div className="mt-4 flex flex-wrap justify-end gap-2 border-t border-white/10 pt-4">
          <button type="button" onClick={() => setDraft(null)} disabled={saving} className={BTN_ROW} data-cfg-reset>Отменить</button>
          <button type="button" onClick={save} disabled={saving} className={BTN_PRIMARY} data-cfg-save>{saving ? 'Сохраняем…' : 'Сохранить'}</button>
        </div>}
      </Modal>}
    </div>
  )
}

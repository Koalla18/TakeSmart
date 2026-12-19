import { PurchaseDesk } from './PurchaseDesk'
import { hasPurchaseRecord } from './installSearch'
import { useCallback, useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { API_BASE_URL } from '../../lib/config'
import { toast } from '../../lib/toast'
import { catalogWinners, withPoolMeta, type CatalogApp, type InstallAccount, type InstallOrder, type InstallsConfig, type OrderStats } from '../../lib/installs'
import { SegmentedTabs } from './AdminShell'
import { CatalogTab, OrderCard, OrdersTab, SettingsTab } from './InstallOrders'
import { NewOrderTab } from './InstallPicker'
import './InstallPicker.css'
import { CARD } from './installsUi'
import { type Api, type AuthFetch } from './installsApi'

// ─────────────────────────────────────────────────────────────────────────────
// «Приложения на iPhone». Схема «аккаунт салона» (InstallOrders.tsx): приложения
// ставятся на телефон покупателя из истории покупок Apple ID салона. Вкладки:
//   «Новый заказ», «Заказы», «Каталог», «Настройки».
// ─────────────────────────────────────────────────────────────────────────────

// ── Раздел ───────────────────────────────────────────────────────────────────
type View = 'desk' | 'new' | 'orders' | 'catalog' | 'settings'
const VIEWS: readonly View[] = ['desk', 'new', 'orders', 'catalog', 'settings']
const ORDERS_POLL_MS = 5000

export function InstallsSection({ authFetch }: { authFetch: AuthFetch }) {
  const api = useCallback<Api>((path, init) => authFetch(`${API_BASE_URL}/api/installs${path}`, init), [authFetch])
  const [params, setParams] = useSearchParams()
  const [accounts, setAccounts] = useState<InstallAccount[] | null>(null)
  const [catalog, setCatalog] = useState<CatalogApp[]>([])
  const [config, setConfig] = useState<InstallsConfig | null>(null)
  const [loadFailed, setLoadFailed] = useState(false)
  const [startedEmpty, setStartedEmpty] = useState<boolean>()
  const [fromCatalog, setFromCatalog] = useState<string>()
  const [selectedAccount, setSelectedAccount] = useState<string>()
  const [orders, setOrders] = useState<InstallOrder[] | null>(null)
  const [stats, setStats] = useState<OrderStats | null>(null)
  const announced = useRef<Set<string>>(new Set())
  const firstOrdersLoad = useRef(true)

  const reload = useCallback(async () => {
    try {
      const [a, c, s] = await Promise.all([api('/accounts'), api('/catalog'), api('/settings')])
      if (!a.ok || !c.ok || !s.ok) throw new Error()
      const [list, apps, settings] = await Promise.all([a.json(), c.json(), s.json()])
      setCatalog(withPoolMeta(apps))
      setAccounts(list)
      // При добавлении первого адреса остаёмся в мастере до явного перехода.
      setStartedEmpty(previous => previous ?? !apps.some((app: CatalogApp) => hasPurchaseRecord(app)))
      setConfig(settings)
      setLoadFailed(false)
    } catch { setLoadFailed(true) }
  }, [api])
  const loadOrders = useCallback(async () => {
    try {
      const [o, st] = await Promise.all([api('/orders?brief=true&limit=300'), api('/orders/stats')])
      if (st.ok) setStats(await st.json())
      if (!o.ok) return
      const list: InstallOrder[] = await o.json()
      setOrders(list)
      // Сигнал сотруднику: покупатель просит помощи или пришла заявка с сайта. Один раз на событие.
      for (const order of list) {
        const key = order.code_waiting ? `code:${order.id}:${order.code_requested_at}` : order.status === 'new' ? `new:${order.id}` : null
        if (!key || announced.current.has(key)) continue
        announced.current.add(key)
        if (!firstOrdersLoad.current || order.code_waiting) {
          toast(order.code_waiting ? `Заказ №${order.number}: нужна помощь со входом` : `Новая заявка с сайта: заказ №${order.number}`, 'info', 8000)
        }
      }
      firstOrdersLoad.current = false
    } catch { /* сеть */ }
  }, [api])
  useEffect(() => {
    const first = window.setTimeout(() => { reload(); loadOrders() }, 0)
    const id = window.setInterval(() => { if (!document.hidden) loadOrders() }, ORDERS_POLL_MS)
    return () => { window.clearTimeout(first); window.clearInterval(id) }
  }, [reload, loadOrders])

  const activeIds = new Set(accounts?.filter(a => a.is_active).map(a => a.id))
  const count = catalogWinners(catalog, activeIds).length
  const hasCatalog = catalog.some(a => a.account_id && activeIds.has(a.account_id) && hasPurchaseRecord(a))
  const selected = accounts?.find(a => a.id === selectedAccount)?.id
  const deskAccount = accounts?.find(a => a.is_active && a.id === selected)
    || accounts?.find(a => a.is_active && catalog.some(c => c.account_id === a.id && hasPurchaseRecord(c))) || accounts?.find(a => a.is_active)
  const openOrderId = params.get('order')
  const viewParam = params.get('view') as View | null
  // Пустой список аккаунтов открывает мастер подключения.
  const view: View | null = openOrderId ? 'orders' : viewParam && VIEWS.includes(viewParam) ? viewParam : accounts === null ? null : startedEmpty || !accounts.length || !hasCatalog ? 'settings' : 'desk'
  const patchParams = useCallback((patch: Record<string, string | null>) => {
    setParams(prev => {
      const next = new URLSearchParams(prev)
      for (const [k, v] of Object.entries(patch)) { if (v === null) next.delete(k); else next.set(k, v) }
      return next
    }, { replace: true })
  }, [setParams])
  const go = useCallback((v: View) => {
    setFromCatalog(undefined)
    patchParams({ view: v, order: null })
  }, [patchParams])
  const openOrder = useCallback((id: string | null) => patchParams({ view: 'orders', order: id }), [patchParams])

  // Установки на свой iPhone — не работа с покупателями: в счётчик вкладки не идут
  const openCount = (orders || []).filter(o => o.source !== 'own' && (o.status === 'new' || o.status === 'ready' || o.status === 'active')).length
  const needAttention = (orders || []).some(o => o.code_waiting || o.status === 'new')

  return (
    <div data-installs-root data-view={view || 'loading'}>
      {loadFailed ? (
        <div role="alert" className={CARD}>
          Не удалось загрузить аккаунты, каталог и настройки.
          <button type="button" className="ml-3 text-yellow-300" onClick={reload}>Повторить</button>
        </div>
      ) : view === null ? (
        <div className={`${CARD} flex items-center gap-3 text-slate-300`}><span className="h-2.5 w-2.5 animate-pulse rounded-full bg-yellow-400" />Загружаем раздел…</div>
      ) : (
      <>
      <div className="ts-install-head">
        <h1>Приложения <span>на iPhone</span></h1>
        <SegmentedTabs<View>
          items={[
            { id: 'desk', label: 'Мои приложения' },
            { id: 'new', label: 'Новый заказ' },
            { id: 'orders', label: needAttention ? 'Заказы •' : 'Заказы', count: openCount || undefined },
            { id: 'catalog', label: 'Каталог', count: count || undefined },
            { id: 'settings', label: 'Настройки' },
          ]}
          value={view}
          onChange={go}
        />
      </div>

      {accounts === null || config === null ? (
        <div className={`${CARD} flex items-center gap-3 text-slate-300`}><span className="h-2.5 w-2.5 animate-pulse rounded-full bg-yellow-400" />Загружаем раздел…</div>
      ) : view === 'desk' ? (
        deskAccount ? <>
          {activeIds.size > 1 && <select aria-label="Аккаунт истории" className="ts-alt" value={deskAccount.id} onChange={e=>setSelectedAccount(e.target.value)}>
            {accounts.filter(a=>a.is_active).map(a=><option key={a.id} value={a.id}>{a.label}</option>)}
          </select>}
          <PurchaseDesk key={deskAccount.id} account={deskAccount.label}
            rows={catalog.filter(a => a.account_id === deskAccount.id && (hasPurchaseRecord(a) || a.in_history === false))}
            setup={()=>{ setSelectedAccount(deskAccount.id); go('settings') }}
            choose={a=>{ setSelectedAccount(deskAccount.id); go('new'); setFromCatalog(a.id) }} />
        </> : <button className="ts-main" onClick={()=>go('settings')}>Подключить Apple ID</button>
      ) : view === 'new' ? (
        <NewOrderTab initialApp={fromCatalog} initialAccount={selected} api={api} reload={reload} accounts={accounts} catalog={catalog} config={config} goCatalog={() => go('catalog')} goSettings={() => go('settings')}
          onCreated={order => { setFromCatalog(undefined); loadOrders(); openOrder(order.id) }} />
      ) : view === 'orders' ? (
        <OrdersTab orders={orders} stats={stats} onOpen={openOrder} goNew={() => go('new')} />
      ) : view === 'settings' ? (
        <SettingsTab initialAccount={selected} onView={(next, id) => { setSelectedAccount(id); go(next) }} api={api} accounts={accounts} catalog={catalog} config={config} reload={reload} />
      ) : (
        <CatalogTab pickApp={(id, owner) => {
          go('new')
          setSelectedAccount(owner)
          setFromCatalog(id)
        }} initialAccount={selected} api={api} accounts={accounts} catalog={catalog} reload={reload} goSettings={() => go('settings')} />
      )}
      </>
      )}

      {openOrderId && (
        <OrderCard key={openOrderId} api={api} orderId={openOrderId} onClose={() => openOrder(null)} onChanged={loadOrders} />
      )}
    </div>
  )
}

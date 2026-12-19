import { PurchaseDesk } from './PurchaseDesk'
import { hasPurchaseRecord } from './installSearch'
import { useCallback, useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { API_BASE_URL } from '../../lib/config'
import { toast } from '../../lib/toast'
import { withPoolMeta, type CatalogApp, type InstallAccount, type InstallOrder, type InstallsConfig, type OrderStats } from '../../lib/installs'
import { AdminIcon } from './AdminIcons'
import { AccountsSection, CatalogTab, OrderCard, OrdersTab, SettingsTab } from './InstallOrders'
import { NewOrderTab } from './InstallPicker'
import './InstallPicker.css'
import { CARD } from './installsUi'
import { type Api, type AuthFetch } from './installsApi'

type View = 'desk' | 'new' | 'orders' | 'catalog' | 'settings' | 'manage'
const VIEWS: readonly View[] = ['desk', 'new', 'orders', 'catalog', 'settings', 'manage']
const ORDERS_POLL_MS = 5000

export function InstallsSection({ authFetch }: { authFetch: AuthFetch }) {
  const api = useCallback<Api>((path, init) => authFetch(`${API_BASE_URL}/api/installs${path}`, init), [authFetch])
  const [params, setParams] = useSearchParams()
  const [accounts, setAccounts] = useState<InstallAccount[] | null>(null)
  const [catalog, setCatalog] = useState<CatalogApp[]>([])
  const [config, setConfig] = useState<InstallsConfig | null>(null)
  const [loadFailed, setLoadFailed] = useState(false)
  const [more, setMore] = useState(false)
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

  const selected = accounts?.find(a => a.id === selectedAccount)?.id
  const deskAccount = accounts?.find(a => a.is_active && a.id === selected)
    || accounts?.find(a => a.is_active && catalog.some(c => c.account_id === a.id && hasPurchaseRecord(c))) || accounts?.find(a => a.is_active)
  const openOrderId = params.get('order')
  const viewParam = params.get('view') as View | null
  const view: View = openOrderId ? 'orders' : viewParam && viewParam !== 'catalog' && VIEWS.includes(viewParam) ? viewParam : 'desk'
  const patchParams = useCallback((patch: Record<string, string | null>) => {
    setParams(prev => {
      const next = new URLSearchParams(prev)
      for (const [k, v] of Object.entries(patch)) { if (v === null) next.delete(k); else next.set(k, v) }
      return next
    }, { replace: true })
  }, [setParams])
  const go = useCallback((v: View) => {
    setFromCatalog(undefined)
    setMore(false)
    patchParams({ view: v === 'catalog' ? 'manage' : v, order: null })
  }, [patchParams])
  const openOrder = useCallback((id: string | null) => patchParams({ view: 'orders', order: id }), [patchParams])

  // Установки на свой iPhone — не работа с покупателями: в счётчик вкладки не идут
  const openCount = (orders || []).filter(o => o.source !== 'own' && (o.status === 'new' || o.status === 'ready' || o.status === 'active')).length
  const waiting = (orders || []).filter(o=>o.code_waiting)
  const needAttention = waiting.length>0 || openCount>0

  return (
    <div data-installs-root data-view={view}>
      {loadFailed ? (
        <div role="alert" className={CARD}>
          Не удалось загрузить аккаунты, каталог и настройки.
          <button type="button" className="ml-3 text-yellow-300" onClick={reload}>Повторить</button>
        </div>
      ) : (
      <>
      <div className="ts-install-head">
        <h1>{view==='desk' ? 'Приложения' : view==='new' ? 'Новый заказ' : view==='orders' ? 'Заказы' : view==='manage' ? 'Редактор каталога' : 'Настройки приложений'}</h1>
        <div className="ss-nav" onBlur={e=>{if (!e.currentTarget.contains(e.relatedTarget)) setMore(false)}} onKeyDown={e=>{if(e.key==='Escape')setMore(false)}}>
          {waiting.length>0 && <button className="ts-main" onClick={()=>openOrder(waiting[0].id)}>
            <AdminIcon name="chat"/>Нужна помощь · {waiting.length}
          </button>}
          {view!=='desk' && <button className="ts-main" onClick={()=>go('desk')}>К приложениям</button>}
          <button className="ts-alt" aria-expanded={more} onClick={()=>setMore(!more)}><AdminIcon name="menu"/>Ещё{needAttention ? ' •' : ''}</button>
          {more && <div className="ss-nav-list">
            <button onClick={()=>go('new')}>Новый заказ</button>
            <button onClick={()=>go('orders')}>Заказы{openCount ? ' · '+openCount : ''}</button>
            <button onClick={()=>go('manage')}>Редактор каталога</button>
            <button onClick={()=>go('settings')}>Настройки</button>
          </div>}
        </div>
      </div>

      {accounts === null || config === null ? (
        <div className={`${CARD} flex items-center gap-3 text-slate-300`}><span className="h-2.5 w-2.5 animate-pulse rounded-full bg-yellow-400" />Загружаем раздел…</div>
      ) : view === 'desk' ? (
        <>
          <AccountsSection key={deskAccount?.id || 'empty'} quick={setSelectedAccount} api={api} accounts={accounts} catalog={catalog} reload={reload}
            initialAccount={deskAccount?.id} onView={(next,id)=>{setSelectedAccount(id);go(next)}}>{null}</AccountsSection>
          {deskAccount && <PurchaseDesk key={'list-' + deskAccount.id} owner={deskAccount.id} rows={catalog} accounts={accounts} api={api}
            config={config} refreshOrders={loadOrders} added={row=>setCatalog(prev=>[row,...prev.filter(a=>a.id!==row.id)])}
            updated={row=>setCatalog(prev=>withPoolMeta(prev.map(a=>a.id===row.id ? row : a)))}/>}
        </>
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

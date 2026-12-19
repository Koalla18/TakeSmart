import { useCallback, useEffect, useRef, useState } from 'react'
import { useParams } from 'react-router-dom'
import { serviceIcon } from './admin/releaseGuide'
import { customerRelease } from '../lib/customerRelease'
import './RemoteGuide.css'
import { Logo } from '../components/Logo'
import { resolveApp } from '../lib/appCatalog'
import { ORDER_STATUS, clock, publicInstalls, rub, type OrderApp, type PublicOrder } from '../lib/installs'

// ─────────────────────────────────────────────────────────────────────────────
// A token identifies a single order. The remote guide never receives Apple credentials.

const POLL_MS: Record<string, number> = { new: 5000, ready: 5000, active: 2500, expired: 8000 }
const BTN = 'inline-flex w-full items-center justify-center gap-2 rounded-2xl px-5 py-3.5 text-base font-semibold transition active:scale-[0.99] disabled:opacity-50'
const BTN_MAIN = `${BTN} bg-yellow-400 text-gray-900 hover:bg-yellow-300`
const BTN_GHOST = `${BTN} border border-gray-200 bg-white text-gray-900 hover:bg-gray-50`
const CARD = 'rounded-3xl border border-gray-200 bg-white p-5 shadow-sm'

function useHeadTags(title: string) {
  useEffect(() => {
    const prevTitle = document.title
    document.title = title
    const tags = [['robots', 'noindex, nofollow'], ['referrer', 'no-referrer']].map(([name, content]) => {
      const el = document.createElement('meta')
      el.name = name; el.content = content
      document.head.appendChild(el)
      return el
    })
    return () => { document.title = prevTitle; tags.forEach(t => t.remove()) }
  }, [title])
}

function CopyButton({ text, label = 'Скопировать', className = '' }: { text: string; label?: string; className?: string }) {
  const [done, setDone] = useState(false)
  const [failed, setFailed] = useState(false)
  const copy = async () => {
    try { await navigator.clipboard.writeText(text) } catch {
      const el = document.createElement('textarea')
      el.value = text; el.style.position = 'fixed'; el.style.opacity = '0'
      document.body.appendChild(el); el.select()
      let copied = false
      try { copied = document.execCommand('copy') } catch { /* iOS may restrict clipboard access */ }
      el.remove()
      if (!copied) { setDone(false); setFailed(true); return }
    }
    setFailed(false)
    setDone(true)
    window.setTimeout(() => setDone(false), 1600)
  }
  return (
    <button type="button" onClick={copy} className={`shrink-0 rounded-xl px-3 py-2 text-sm font-medium transition ${done ? 'bg-emerald-100 text-emerald-800' : 'bg-gray-100 text-gray-900 hover:bg-gray-200'} ${className}`}>
      {done ? 'Скопировано' : failed ? 'Не удалось скопировать. Повторить' : label}
    </button>
  )
}

function Path({ items }: { items: string[] }) {
  return (
    <span className="flex flex-wrap items-center gap-x-1 gap-y-1.5">
      {items.map((it, i) => (
        <span key={i} className="inline-flex items-center gap-1">
          {i > 0 && <span aria-hidden="true" className="text-gray-400">›</span>}
          <span className="rounded-lg bg-gray-100 px-2 py-1 text-[15px] font-medium leading-tight text-gray-900">{it}</span>
        </span>
      ))}
    </span>
  )
}

function AppTile({ app, size = 44 }: { app: OrderApp; size?: number }) {
  const r = resolveApp({ name: app.purchase_name || app.name, bundle_id: app.bundle_id, icon: serviceIcon(app.store_id,app.name) || app.icon_url })
  const [broken, setBroken] = useState(false)
  const style = { width: size, height: size, borderRadius: Math.round(size * 0.24) }
  if (r.icon && !broken) return <img src={r.icon} alt="" width={size} height={size} style={style} className="shrink-0 bg-gray-100 object-cover" onError={() => setBroken(true)} />
  return <span aria-hidden="true" style={{ ...style, background: `hsl(${r.hue} 45% 40%)`, fontSize: Math.round(size * 0.42) }} className="flex shrink-0 items-center justify-center font-bold text-white">{r.letter}</span>
}

function Contacts({ order, title = 'Нужна помощь?' }: { order: PublicOrder; title?: string }) {
  const tg = (order.support_telegram || '').trim().replace(/^@/, '').replace(/^https?:\/\/t\.me\//, '')
  const phone = (order.support_phone || '').trim()
  if (!tg && !phone) return <p className="text-center text-sm text-gray-500">{title} Обратитесь к сотруднику TakeSmart.</p>
  return (
    <div className="text-center" data-contacts>
      <p className="text-sm text-gray-500">{title}</p>
      <div className="mt-2 flex flex-wrap justify-center gap-2">
        {phone && <a href={`tel:${phone.replace(/[^\d+]/g, '')}`} className="rounded-xl bg-gray-100 px-4 py-2 text-sm font-medium text-gray-900 hover:bg-gray-200">Позвонить {phone}</a>}
        {tg && <a href={`https://t.me/${encodeURIComponent(tg)}`} target="_blank" rel="noreferrer noopener" className="rounded-xl bg-gray-100 px-4 py-2 text-sm font-medium text-gray-900 hover:bg-gray-200">Написать в Telegram</a>}
      </div>
    </div>
  )
}

function ReturnAccount() {
  return <details className="rx-profile">
    <summary>Как выйти из App Store</summary>
    <ol>
      <li>Откройте App Store с экрана «Домой» и нажмите фото профиля вверху.</li>
      <li>Если меняли аккаунт, прокрутите страницу до конца и нажмите «Выйти».</li>
      <li>Войдите в свой обычный аккаунт и вернитесь сюда. Выходить из iCloud не нужно.</li>
    </ol>
  </details>
}

function AppsSummary({ order }: { order: PublicOrder }) {
  return (
    <ul className="space-y-2">
      {order.apps.map(a => (
        <li key={a.key} className="flex items-center gap-3">
          <AppTile app={a} size={40} />
          <span className="min-w-0 flex-1 break-words text-[15px] font-medium text-gray-900">{customerRelease(a).service || a.purchase_name || a.name}<small className="block text-gray-500">{customerRelease(a).service && customerRelease(a).original}</small></span>
          {a.status === 'installed' && <span className="text-sm text-emerald-700">установлено</span>}
        </li>
      ))}
    </ul>
  )
}

export function InstallOrderPage() {
  const { token = '' } = useParams()
  return <OrderScreen key={token} token={token}/>
}

function OrderScreen({token}:{token:string}) {
  const [order, setOrder] = useState<PublicOrder | null>(null)
  const [problem, setProblem] = useState<'notfound' | 'network' | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [now, setNow] = useState(0)
  const [fetchedAt, setFetchedAt] = useState(0)
  const stepKey = `ts-install-step-${token}`
  const [step, setStepState] = useState<number>(() => { try { return Number(sessionStorage.getItem(stepKey)) || 1 } catch { return 1 } })
  const setStep = (n: number) => { setStepState(n); try { sessionStorage.setItem(stepKey, String(n)) } catch { /* приватный режим */ } }
  useHeadTags(order ? `Заказ №${order.number} — TakeSmart` : 'Заказ — TakeSmart')

  const revision = useRef(0)
  const writing = useRef(false)
  const apply = useCallback((o: PublicOrder) => { setFetchedAt(Date.now()); setOrder(o); setProblem(null) }, [])
  const load = useCallback(async () => {
    if (writing.current) return
    const version = ++revision.current
    try {
      const response = await publicInstalls.order(token)
      if (revision.current===version) apply(response)
    } catch (e) {
      if (revision.current!==version) return
      setProblem((e as { status?: number }).status === 404 ? 'notfound' : 'network')
    }
  }, [token, apply])

  const status = order?.status
  useEffect(() => {
    const first = window.setTimeout(load, 0)
    return () => window.clearTimeout(first)
  }, [load])
  useEffect(() => {
    const ms = status ? POLL_MS[status] : problem === 'network' ? 5000 : 0
    if (!ms) return
    const id = window.setInterval(() => { if (!document.hidden) load() }, ms)
    const onVisible = () => { if (!document.hidden) load() }
    document.addEventListener('visibilitychange', onVisible)
    return () => { window.clearInterval(id); document.removeEventListener('visibilitychange', onVisible) }
  }, [status, problem, load])
  useEffect(() => { const id = window.setInterval(() => setNow(Date.now()), 1000); return () => window.clearInterval(id) }, [])

  const run = async (name: string, fn: () => Promise<PublicOrder>) => {
    if (writing.current) return
    writing.current=true
    revision.current++
    setBusy(name); setActionError(null)
    try { apply(await fn()) } catch (e) { setActionError(e instanceof Error ? e.message : 'Не получилось. Попробуйте ещё раз.') }
    writing.current=false
    setBusy(null)
  }

  const elapsed = fetchedAt ? Math.max(0, (now - fetchedAt) / 1000) : 0
  const left = order?.seconds_left != null ? Math.max(0, Math.round(order.seconds_left - elapsed)) : null

  if (problem === 'notfound') {
    return (
      <Frame>
        <div className={`${CARD} text-center`} data-order-missing>
          <h1 className="text-xl font-bold text-gray-900">Заказ не найден</h1>
          <p className="mt-2 text-[15px] text-gray-600">Проверьте ссылку: её выдаёт сотрудник TakeSmart. Если заказ был давно, он мог быть удалён.</p>
        </div>
      </Frame>
    )
  }
  if (!order) {
    return (
      <Frame>
        {problem === 'network'
          ? <div className={`${CARD} text-center`}><h1 className="text-xl font-bold text-gray-900">Нет связи</h1><p className="mt-2 text-[15px] text-gray-600">Проверьте интернет. Страница обновится сама.</p></div>
          : <div className="space-y-3"><div className="h-28 animate-pulse rounded-3xl bg-gray-100" /><div className="h-56 animate-pulse rounded-3xl bg-gray-100" /></div>}
      </Frame>
    )
  }

  const installed = order.apps.filter(a => a.status === 'installed').length
  const timer = order.status === 'active' && left !== null
    ? <span data-timer className={`rounded-full px-3 py-1 text-sm font-semibold tabular-nums ${left < 300 ? 'bg-red-100 text-red-700' : 'bg-gray-100 text-gray-900'}`}>{clock(left)}</span>
    : <span className={`rounded-full px-3 py-1 text-xs font-medium ${ORDER_STATUS[order.status].light}`}>{ORDER_STATUS[order.status].label}</span>

  return (
    <Frame right={timer} number={order.number}>
      <div data-order-page data-status={order.status} data-step={order.status === 'active' ? step : undefined} className="space-y-4">
        {problem === 'network' && <p className="rounded-2xl bg-amber-50 px-4 py-3 text-sm text-amber-800">Нет связи с сервером. Проверьте интернет — страница обновится сама.</p>}

        {order.status === 'new' && (
          <div className={CARD}>
            <h1 className="text-2xl font-bold text-gray-900">Заявка №{order.number} принята</h1>
            <p className="mt-2 text-[15px] text-gray-600">Менеджер подтвердит оплату, и здесь откроются шаги установки. Страница обновится сама — закрывать её не нужно.</p>
            {order.payment_text && <p className="mt-3 whitespace-pre-line rounded-2xl bg-yellow-50 px-4 py-3 text-[15px] text-gray-900" data-payment-text>{order.payment_text}</p>}
            <div className="mt-4"><AppsSummary order={order} /></div>
            <div className="mt-4 flex items-baseline justify-between border-t border-gray-100 pt-3"><span className="text-gray-500">К оплате</span><span className="text-2xl font-bold text-gray-900">{rub(order.price)}</span></div>
          </div>
        )}

        {order.mode==='self' && (order.status==='ready'||order.status==='active') &&
          <RemoteSteps order={order} token={token} step={step} setStep={setStep} busy={busy} run={run} elapsed={elapsed} installed={installed}/>}
        {order.mode!=='self' && order.status === 'ready' && (
          <>
            <div className={CARD}>
              <h1 className="text-2xl font-bold text-gray-900">Установка приложений на iPhone</h1>
              <p className="mt-2 text-[15px] text-gray-600">Откройте эту страницу в Safari на том iPhone, куда ставим приложения.</p>
              <div className="mt-4"><AppsSummary order={order} /></div>
            </div>
            <div className={CARD}>
              <h2 className="text-lg font-bold text-gray-900">Как это будет</h2>
              <ol className="mt-3 space-y-3 text-[15px] text-gray-700">
                {[
                  'Сначала проверьте, есть ли приложение в ваших покупках. Выходить из iCloud не нужно.',
                  'В App Store найдите точное название из заказа и сверьте издателя.',
                  'После загрузки проверьте запуск и свой аккаунт в профиле App Store.',
                ].map((t, i) => (
                  <li key={i} className="flex gap-3"><span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-gray-900 text-sm font-bold text-white">{i + 1}</span><span>{t}</span></li>
                ))}
              </ol>
              <p className="mt-4 rounded-2xl bg-emerald-50 px-4 py-3 text-[15px] text-emerald-900">Из iCloud выходить не нужно. Фото, контакты, пароли и «Локатор» остаются как были.</p>
              <p className="mt-3 rounded-2xl bg-amber-50 p-4 text-sm text-amber-950">Если Apple предложит связать iPhone с другим аккаунтом, остановитесь и обсудите это с сотрудником. Для смены привязки может потребоваться до 90 дней. Повторная загрузка доступна не для всех приложений.</p>
            </div>
            <button type="button" onClick={() => run('start', () => publicInstalls.start(token))} disabled={busy !== null} className={BTN_MAIN} data-start>
              {busy === 'start' ? 'Начинаем…' : 'Начать установку'}
            </button>
            <p className="text-center text-sm text-gray-500">После нажатия у вас будет {order.window_minutes} минут. Обычно хватает 10–15.</p>
          </>
        )}

        {order.mode!=='self' && order.status === 'active' && (
          <ActiveSteps order={order} token={token} step={step} setStep={setStep} busy={busy} run={run} elapsed={elapsed} installed={installed} />
        )}

        {order.status === 'done' && <DoneBlock order={order} token={token} busy={busy} run={run} installed={installed} />}

        {(order.status === 'expired' || order.status === 'cancelled') && (
          <>
            <div className={CARD}>
              <h1 className="text-2xl font-bold text-gray-900">{order.status === 'expired' ? 'Время на установку вышло' : 'Заказ отменён'}</h1>
              <p className="mt-2 text-[15px] text-gray-600">{order.status === 'expired'
                ? `Установлено ${installed} из ${order.apps.length}. Чтобы закончить, попросите менеджера продлить заказ — страница откроется снова.`
                : 'Если это ошибка — свяжитесь с нами.'}</p>
            </div>
            <div className={CARD}>
              <h2 className="text-lg font-bold text-gray-900">Проверьте свой профиль App Store</h2>
              <div className="mt-3"><ReturnAccount /></div>
            </div>
          </>
        )}

        {actionError && <p role="alert" className="rounded-2xl bg-red-50 px-4 py-3 text-sm text-red-700" data-action-error>{actionError}</p>}
        <div className="pt-2"><Contacts order={order} /></div>
      </div>
    </Frame>
  )
}

function Frame({ children, right, number }: { children: React.ReactNode; right?: React.ReactNode; number?: number }) {
  return (
    <div className="min-h-screen bg-gray-50">
      <header className="sticky top-0 z-20 border-b border-gray-200 bg-white/95 backdrop-blur">
        <div className="mx-auto flex max-w-md items-center gap-3 px-4 py-3">
          <a href="/" aria-label="TakeSmart — на главную"><Logo /></a>
          {number ? <span className="ml-auto text-sm text-gray-500">№{number}</span> : null}
          {right ? <span className={number ? '' : 'ml-auto'}>{right}</span> : null}
        </div>
      </header>
      <main className="mx-auto max-w-md px-4 pb-16 pt-5">{children}</main>
    </div>
  )
}

type Run = (name: string, fn: () => Promise<PublicOrder>) => Promise<void>

function HistoryHint({order}: {order:PublicOrder}) {
  const recorded = order.apps.filter(app=>app.history_source && !customerRelease(app).direct)
  if(!recorded.length || !order.history_account_hint || order.status!=='active') return null
  const names = recorded.slice(0,3).map(app=>customerRelease(app).service || app.purchase_name || app.name)
  return <div className="rx-source" data-history-source>
    <small>История загрузок · {recorded.length}</small>
    <strong>{order.history_account_hint}</strong>
    <span>{names.join(', ')}{recorded.length>3 ? ' и ещё '+(recorded.length-3) : ''}</span>
    <p>Если это ваш аккаунт, проверьте его в App Store. Не узнаёте адрес? Оставайтесь в своём аккаунте и позовите сотрудника.</p>
  </div>
}

export function RemoteSteps({order,token,step,setStep,busy,run,elapsed,installed}: {
  order:PublicOrder; token:string; step:number; setStep:(n:number)=>void; busy:string|null; run:Run; elapsed:number; installed:number
}) {
  const [confirm,setConfirm] = useState(false)
  const ready = order.status==='ready'
  const current = ready || step<=1 ? 1 : step===2 ? 2 : 3
  const next = (n:number) => { setStep(n);window.scrollTo({top:0}) }
  const incomplete = installed!==order.apps.length
  const repeat = order.apps.some(app=>!customerRelease(app).direct)
  const go = () => {
    if (ready) {setStep(1);void run('start',()=>publicInstalls.start(token))}
    else next(2)
  }
  return <div className="rx-flow">
    <div className="rx-steps" aria-label="Установка">
      {['App Store','Загрузка','Профиль'].map((name,i)=><span key={name} aria-current={current===i+1?'step':undefined} data-on={i<current}>{i+1} · {name}</span>)}
    </div>
    {current===1 && <>
      <h1>{ready?'Ваши приложения':'Проверьте App Store'}</h1>
      {ready ? <>
        <div className="rx-card rx-preview"><AppsSummary order={order}/></div>
        <p>Откройте эту страницу на iPhone или iPad. Оставьте вкладку открытой, чтобы вернуться к списку после каждого скачивания.</p>
        {repeat && <div className="rx-tip">В подборке есть приложения без прямой ссылки. App Store покажет, можно ли загрузить их снова.</div>}
        <button className={BTN_MAIN} data-start disabled={!!busy} onClick={go}>{busy?'Открываем…':'Начать'}</button>
        <small>На прохождение шагов — {order.window_minutes} мин с момента старта.</small>
      </> : <>
        <HistoryHint order={order}/>
        <div className="rx-card">
          <b>1. Нажмите на фото в App Store</b>
          <p>{repeat ? 'Для повторной загрузки нужен аккаунт, с которого приложение уже скачивали. Используйте только свой аккаунт.' : 'Если вы уже вошли в свой аккаунт, сразу переходите к приложениям.'}</p>
          <details className="rx-profile"><summary>Где найти профиль</summary>
            <ol>
              <li>Сверните браузер. На экране «Домой» смахните вниз и введите «App Store».</li>
              <li>Откройте синюю иконку с буквой A. Нажмите на фото вверху и проверьте аккаунт.</li>
              <li>Вернитесь в браузер к этой вкладке.</li>
            </ol>
          </details>
          {repeat && <details><summary>Покупка на другом моём аккаунте</summary>
            <p>В профиле App Store прокрутите вниз до «Выйти». Войдите в свой аккаунт с покупкой. Если Apple предложит привязать iPhone, остановитесь. Смена привязки может занять до 90 дней.</p>
          </details>}
          <b>2. Если Apple запросит код</b>
          <p>Подтвердите свой вход на доверенном устройстве. Введите код только в окне Apple, затем вернитесь сюда. Если вы уже вошли, переходите к приложениям.</p>
        </div>
        <small>Оставьте iCloud без изменений. Никому не сообщайте пароль и код Apple.</small>
        <button className={BTN_MAIN} onClick={go} data-next="2">Я вошёл в App Store</button>
        <CodeBox order={order} token={token} run={run} busy={busy} elapsed={elapsed}/>
      </>}
    </>}
    {current===2 && <>
      <h1>Загрузите приложения</h1>
      <p>После каждой загрузки вернитесь сюда и отметьте приложение, если оно открывается.</p>
      <div className="rx-meter"><b>Установлено {installed} из {order.apps.length}</b><progress value={installed} max={order.apps.length}/></div>
      {order.apps.map(app=>{
        const on = app.status==='installed'
        const {direct,original,review,info,service,checked} = customerRelease(app)
        return <div className="rx-card" data-app={app.key} key={app.key}>
          <div className="rx-title"><AppTile app={app} size={54}/><div><b>{service || original}</b>
            {service && <small>В App Store · {original}</small>}
            {app.store_id && <small>App Store ID {app.store_id}</small>}
          </div></div>
          {checked && <small>Название сверил сотрудник TakeSmart. Перед входом в приложение проверьте разработчика у издателя.{info?.official && <> <a className="underline" href={info.official} target="_blank" rel="noreferrer">Сайт издателя ↗</a></>}</small>}
          {review && <div className="rx-alert">Принадлежность выпуска сервису не подтверждена. Сначала сверьте название, ID и разработчика с издателем. {info?.official && <a href={info.official} target="_blank" rel="noreferrer">Сайт издателя ↗</a>}</div>}
          {!on && (direct ? <>
            <a className={BTN_MAIN} href={direct} rel="noreferrer">Скачать в App Store ↗</a>
            <small>Проверьте разработчика и нажмите «Загрузить». Затем вернитесь на эту страницу.</small>
          </> : <>
            <details className="rx-redownload">
              <summary>Как скачать повторно</summary>
              <p>1. Скопируйте точное название из истории.</p>
              <CopyButton text={original} label={'Скопировать «'+original+'»'} className="rx-copy"/>
              <p>2. Откройте App Store с экрана «Домой». Нажмите фото → «Приложения и история покупок» или «Приложения» → «Мои приложения» → «Не на этом iPhone» или «Не на этом iPad».</p>
              <p>3. Вставьте название в поиск и нажмите облако со стрелкой. Если облака нет, проверьте аккаунт и доступность приложения.</p>
            </details>
          </>)}
          {!on && <details><summary>{direct?'Ссылка не открывается':'Нет приложения или облака'}</summary>
            {direct && <>
              <p>Откройте App Store с экрана «Домой» и вставьте исходное название в «Поиск». Сверьте разработчика. Если выпуск недоступен в вашем регионе, обратитесь к издателю.</p>
              <CopyButton text={original} label={'Скопировать «'+original+'»'} className="rx-copy"/>
            </>}
            <p>Проверьте свой аккаунт в App Store. Если Apple не предлагает повторную загрузку, обратитесь к издателю или пропустите приложение.</p>
            {info?.official && <div><a href={info.official} target="_blank" rel="noreferrer">Сайт издателя ↗</a></div>}
            <a href="https://support.apple.com/ru-ru/108105" target="_blank" rel="noreferrer">Помощь Apple ↗</a>
          </details>}
          <button type="button" aria-pressed={on} className={on?BTN+' bg-emerald-100 text-emerald-800':BTN_GHOST} disabled={!!busy} data-mark-app
            onClick={()=>run('app-'+app.key,()=>publicInstalls.markApp(token,app.key,!on))}>{on?'✓ Установлено · отменить отметку':'Установил и проверил'}</button>
        </div>
      })}
      <button className={BTN_MAIN} disabled={!!busy} onClick={()=>next(3)}>{incomplete?'Дальше без оставшихся':'Дальше'}</button>
      <button className={BTN_GHOST} onClick={()=>next(1)}>Назад к входу</button>
    </>}
    {current===3 && <>
      <h1>Проверка и выход</h1>
      <div className="rx-card">
        <b>Установлено {installed} из {order.apps.length}</b>
        <p>Откройте загруженные приложения с экрана «Домой». Если что-то не работает, вернитесь к списку и снимите отметку.</p>
        <p>Если в App Store уже ваш обычный аккаунт, просто завершите заказ.</p>
        <ReturnAccount/>
        <small>Завершение заказа на сайте не выполняет выход из App Store.</small>
      </div>
      {confirm && incomplete && <div className="rx-tip">Остались приложения без отметки. После завершения продолжить этот заказ будет нельзя.</div>}
      <button className={BTN_MAIN} data-finish disabled={!!busy} onClick={()=>incomplete&&!confirm?setConfirm(true):run('finish',()=>publicInstalls.finish(token,{}))}>
        {confirm&&incomplete?'Завершить без оставшихся':'Профиль проверен · завершить'}</button>
      <button className={BTN_GHOST} onClick={()=>{setConfirm(false);next(2)}}>Вернуться к приложениям</button>
    </>}
    {current!==1 && <details className="rx-help" open={order.code.waiting || order.code.requests>0 || undefined}><summary>Нужна помощь сотрудника?</summary>
      <CodeBox order={order} token={token} run={run} busy={busy} elapsed={elapsed}/>
    </details>}
  </div>
}

function StepCard({ n, title, current, total, onOpen, children }: { n: number; title: string; current: number; total: number; onOpen: (n: number) => void; children: React.ReactNode }) {
  const done = n < current, active = n === current
  return (
    <section data-step-card={n} data-state={done ? 'done' : active ? 'active' : 'todo'} className={`rounded-3xl border bg-white shadow-sm ${active ? 'border-yellow-400' : 'border-gray-200'}`}>
      <button type="button" onClick={() => onOpen(n)} aria-expanded={active} className="flex w-full items-center gap-3 px-5 py-4 text-left">
        <span className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-sm font-bold ${done ? 'bg-emerald-500 text-white' : active ? 'bg-yellow-400 text-gray-900' : 'bg-gray-100 text-gray-500'}`}>{done ? '✓' : n}</span>
        <span className={`min-w-0 flex-1 text-[17px] font-semibold leading-snug ${active || done ? 'text-gray-900' : 'text-gray-500'}`}>{title}</span>
        <span className="shrink-0 text-xs text-gray-400">{n} из {total}</span>
      </button>
      {active && <div className="space-y-4 border-t border-gray-100 px-5 pb-5 pt-4">{children}</div>}
    </section>
  )
}

function ActiveSteps({ order, token, step, setStep, busy, run, elapsed, installed }: {
  order: PublicOrder; token: string; step: number; setStep: (n: number) => void; busy: string | null; run: Run; elapsed: number; installed: number
}) {
  const TOTAL = 5
  const [confirmFinish, setConfirmFinish] = useState(false)
  const next = (n: number) => { setStep(n); window.requestAnimationFrame(() => document.querySelector(`[data-step-card="${n}"]`)?.scrollIntoView({ behavior: 'smooth', block: 'start' })) }
  const self = order.mode === 'self'
  const finish = () => run('finish', () => publicInstalls.finish(token, {}))

  return (
    <div className="space-y-3">
      <div className="px-1">
        <h1 className="text-2xl font-bold text-gray-900">Идём по шагам</h1>
        <p className="mt-1 text-[15px] text-gray-600">Оставьте эту страницу открытой. Отмечайте только те приложения, которые удалось загрузить.</p>
      </div>

      <StepCard n={1} title="Проверьте свои покупки" current={step} total={TOTAL} onOpen={setStep}>
        <Path items={['App Store', 'Профиль', 'Приложения и история покупок', 'Мои приложения']} />
        <button type="button" onClick={() => next(3)} className={BTN_MAIN}>Проверить под своим аккаунтом</button>
        <p className="rounded-2xl bg-amber-50 px-4 py-3 text-sm text-amber-950">Если приложения нет, проверьте скрытые покупки или обратитесь к издателю. Если iPhone предлагает сменить привязку, отмените запрос. Ожидание может составить до 90 дней.</p>
        <details><summary className="cursor-pointer text-sm font-semibold">Моя покупка на другом моём аккаунте</summary>
        <p>Только на своём устройстве и для своего аккаунта. Сначала проверьте адрес и убедитесь, что сможете вернуться.</p>
        <Path items={['Настройки', 'ваше имя вверху', 'Контент и покупки', 'Выйти']} />
        <p className="text-sm text-gray-500">Раздел может называться «Медиа и покупки».</p>
        <p className="rounded-2xl bg-emerald-50 px-4 py-3 text-[15px] text-emerald-900">Из iCloud выходить не нужно. Фото, контакты, пароли и «Локатор» остаются как были.</p>
        <button type="button" onClick={() => next(2)} className={BTN_MAIN} data-next="2">Вышел, дальше</button></details>
        {order.apple_id && (
          <button type="button" onClick={() => next(3)} className="w-full text-center text-sm text-gray-500 underline decoration-dotted" data-skip-login>
            В «Контент и покупки» уже введён {order.apple_id}? Перейти к загрузке
          </button>
        )}
      </StepCard>

      <StepCard n={2} title="Если покупка на другом вашем аккаунте" current={step} total={TOTAL} onOpen={setStep}>
        <ol className="space-y-4 text-[15px] text-gray-700">
          <li><b className="text-gray-900">1.</b> Ещё раз нажмите «Контент и покупки».</li>
          <li><b className="text-gray-900">2.</b> iPhone предложит продолжить под вашим именем. Нажмите внизу окна «Не [ваше имя]?».</li>
          <li>
            <b className="text-gray-900">3.</b> Если это ваш Apple ID, введите его. Если адрес чужой, остановитесь.
            {order.apple_id ? (
              <span className="mt-2 flex items-center gap-2 rounded-2xl bg-gray-50 p-2 pl-4">
                <span className="min-w-0 flex-1 break-all font-mono text-[15px] font-semibold text-gray-900" data-apple-id>{order.apple_id}</span>
                <CopyButton text={order.apple_id} />
              </span>
            ) : <span className="mt-1 block text-gray-500">Проверьте адрес владельца покупки.</span>}
          </li>
          <li data-password-note><b className="text-gray-900">4.</b> {self ? 'Используйте только свой аккаунт. Не отправляйте пароли и коды в сообщениях.' : 'Продолжайте только со своим аккаунтом в системном окне Apple.'}</li>
          <li>
            <b className="text-gray-900">5.</b> При запросе Apple подтвердите свой вход на доверенном устройстве. Не сообщайте код сотруднику.
            <div className="mt-2"><CodeBox order={order} token={token} busy={busy} run={run} elapsed={elapsed} /></div>
          </li>
        </ol>
        <button type="button" onClick={() => next(3)} className={BTN_MAIN} data-next="3">Вошёл, дальше</button>
      </StepCard>

      <StepCard n={3} title="Скачайте приложения" current={step} total={TOTAL} onOpen={setStep}>
        <Path items={['App Store', 'значок профиля вверху', 'Приложения и история покупок', 'Мои приложения', 'Не на этом iPhone']} />
        <p className="text-sm text-gray-500">В старых версиях iOS: «Покупки» → «Мои покупки» → «Не на этом iPhone».</p>
        <p className="text-[15px] text-gray-700">Найдите приложение по названию и нажмите на облако со стрелкой рядом с ним.</p>
        <ul className="space-y-2">
          {order.apps.map(a => {
            const on = a.status === 'installed'
            return (
              <li key={a.key} data-app={a.bundle_id} data-installed={on ? '1' : '0'} className={`rounded-2xl border p-3 ${on ? 'border-emerald-200 bg-emerald-50' : 'border-gray-200 bg-white'}`}>
                <div className="flex items-center gap-3">
                  <AppTile app={a} />
                  <span className="min-w-0 flex-1"><span className="block break-words text-[15px] font-semibold text-gray-900">{a.purchase_name || a.name}</span>{a.purchase_name && a.purchase_name !== a.name && <span className="block text-xs text-gray-500">{a.name}</span>}{a.version ? <span className="block text-xs text-gray-500">версия {a.version}</span> : null}</span>
                </div>
                <div className="mt-2.5 flex gap-2">
                  <CopyButton text={a.purchase_name || a.name} label="Скопировать название" className="flex-1" />
                  <button type="button" disabled={busy !== null} onClick={() => run(`app-${a.key}`, () => publicInstalls.markApp(token, a.key, !on))} data-mark-app
                    className={`flex-1 rounded-xl px-3 py-2 text-sm font-semibold transition disabled:opacity-60 ${on ? 'bg-emerald-600 text-white' : 'bg-gray-900 text-white hover:bg-gray-800'}`}>{on ? '✓ Скачал' : 'Скачал'}</button>
                </div>
              </li>
            )
          })}
        </ul>
        <p className="text-sm text-gray-500">Если iPhone снова запросит вход, проверьте аккаунт в окне Apple и обратитесь к сотруднику. Не сообщайте никому пароль или код.</p>
        <button type="button" onClick={() => next(4)} className={BTN_MAIN} data-next="4">{installed === order.apps.length ? 'Всё скачал, дальше' : `Скачано ${installed} из ${order.apps.length}, дальше`}</button>
      </StepCard>

      <StepCard n={4} title="Откройте каждое приложение один раз" current={step} total={TOTAL} onOpen={setStep}>
        <p className="text-[15px] text-gray-700">Запустите каждое скачанное приложение и дождитесь первого экрана. Входить в банк сейчас необязательно.</p>
        <p className="text-sm text-gray-500">Не вводите данные, если название или разработчик отличаются. Уточните версию у издателя.</p>
        <button type="button" onClick={() => next(5)} className={BTN_MAIN} data-next="5">Открыл, дальше</button>
      </StepCard>

      <Trouble />

      <StepCard n={5} title="Верните свой аккаунт" current={step} total={TOTAL} onOpen={setStep}>
        <ReturnAccount />
        {confirmFinish && installed < order.apps.length ? (
          <div className="space-y-2 rounded-2xl bg-amber-50 p-3">
            <p className="text-sm text-amber-900">Отмечено {installed} из {order.apps.length}. Завершить всё равно?</p>
            <div className="flex gap-2">
              <button type="button" onClick={() => { setConfirmFinish(false); next(3) }} className={BTN_GHOST}>Вернуться</button>
              <button type="button" onClick={finish} disabled={busy !== null} className={BTN_MAIN} data-finish-anyway>Завершить</button>
            </div>
          </div>
        ) : (
          <button type="button" disabled={busy !== null} onClick={() => (installed < order.apps.length ? setConfirmFinish(true) : finish())} className={BTN_MAIN} data-finish>
            {busy === 'finish' ? 'Завершаем…' : 'Готово, свой аккаунт вернул'}
          </button>
        )}
      </StepCard>
    </div>
  )
}

const TROUBLE: readonly (readonly [string, string])[] = [
  ['Нет кнопки «Не [ваше имя]?»', 'Если вы уже в своём аккаунте, перейдите к шагу 3. Не выходите из iCloud.'],
  ['Код не приходит', 'Нажмите «Позвать сотрудника» на втором шаге. Владелец аккаунта проверит запрос на доверенном устройстве.'],
  ['Не вижу приложение в списке', 'Проверьте аккаунт владельца покупки, точное название, разделы «Все» и «Скрытые покупки». Приложение может быть недоступно для повторной загрузки.'],
  ['iPhone предлагает связать устройство с этим аккаунтом', 'Не подтверждайте привязку автоматически. Обсудите её с сотрудником. Вернуться к другому аккаунту для покупок иногда можно только через 90 дней.'],
  ['Пишет, что сменить аккаунт можно через несколько дней', 'Значит, с этого телефона недавно уже скачивали покупки другого аккаунта, и Apple пока не разрешает снова. Ничего не нажимайте и свяжитесь с нами.'],
  ['Приложение открывается и просит пароль', 'Не вводите пароль в приложении. Проверьте, кто запрашивает вход, и обратитесь к издателю.'],
]

function Trouble() {
  return (
    <details className="group rounded-3xl border border-gray-200 bg-white px-5 py-4 shadow-sm" data-trouble>
      <summary className="flex cursor-pointer list-none items-center justify-between gap-3 text-[15px] font-semibold text-gray-900">Если что-то не получается<span className="text-xl leading-none text-gray-400 transition group-open:rotate-45">+</span></summary>
      <dl className="mt-3 space-y-3">
        {TROUBLE.map(([q, a]) => (
          <div key={q}><dt className="text-[15px] font-medium text-gray-900">{q}</dt><dd className="mt-0.5 text-sm text-gray-600">{a}</dd></div>
        ))}
      </dl>
    </details>
  )
}

function CodeBox({ order, token, busy, run, elapsed }: { order: PublicOrder; token: string; busy: string | null; run: Run; elapsed: number }) {
  const code = order.code
  const retryIn = Math.max(0, Math.ceil(code.retry_in - elapsed))
  const canRequest = code.requests < code.limit
  return (
    <div className="space-y-2 rounded-2xl bg-gray-50 p-4 text-center text-sm text-gray-700" data-login-help>
      <div role="status" aria-live="polite" className="rx-support" data-waiting={code.waiting}>
        {code.waiting ? <><b>Ждём ответа сотрудника</b><p>Запрос по заказу №{order.number} отправлен. Оставьте страницу открытой, ответ появится здесь.</p></>
          : code.requests ? <><b>Сотрудник принял запрос</b><p>Назовите номер заказа №{order.number} при обращении в салон. Подтверждение входа выполняется только в App Store.</p></>
          : <b>Не получается войти или найти приложение?</b>}
      </div>
      {code.waiting ? null : canRequest ? (
        <button type="button" disabled={busy !== null || retryIn > 0} className={BTN_MAIN}
          onClick={() => run('help', () => publicInstalls.requestCode(token))} data-request-help>
          {retryIn ? 'Повторить через ' + retryIn + ' с' : code.requests ? 'Позвать ещё раз' : 'Позвать сотрудника'}
        </button>
      ) : <p>При необходимости свяжитесь с салоном напрямую.</p>}
      {code.requests>0 && <Contacts order={order} title="Связаться с салоном"/>}
      <small>Сотрудник может подсказать шаги. Код Apple через сайт не приходит.</small>
    </div>
  )
}

function DoneBlock({ order, token, busy, run, installed }: { order: PublicOrder; token: string; busy: string | null; run: Run; installed: number }) {
  const [rating, setRating] = useState<number>(order.rating || 0)
  const [text, setText] = useState('')
  const [sent, setSent] = useState(order.rating !== null)
  const send = async () => {
    await run('rate', () => publicInstalls.finish(token, { rating: rating || null, text: text.trim() || null }))
    setSent(true)
  }
  return (
    <>
      <div className={`${CARD} text-center`} data-done>
        <span className="mx-auto flex h-14 w-14 items-center justify-center rounded-full bg-emerald-100 text-2xl text-emerald-700">✓</span>
        <h1 className="mt-3 text-2xl font-bold text-gray-900">Готово</h1>
        <p className="mt-1 text-[15px] text-gray-600">Установлено {installed} из {order.apps.length}. Спасибо, что выбрали TakeSmart.</p>
        <div className="mt-4 text-left"><AppsSummary order={order} /></div>
      </div>
      <div className={CARD}>
        <h2 className="text-lg font-bold text-gray-900">Что важно знать</h2>
        <ul className="mt-3 list-disc space-y-2 pl-5 text-[15px] text-gray-700">
          <li>Проверьте, что каждое загруженное приложение открывается.</li>
          <li>Доступность обновлений зависит от издателя и аккаунта, с которого загружено приложение.</li>
          <li>Если при обновлении всех приложений iPhone попросит пароль чужого Apple ID — нажмите «Отменить». Это запрос на обновление такого приложения.</li>
          <li>Проверьте, что в App Store в профиле ваше имя. Если нет — верните аккаунт: «Настройки» → ваше имя → «Контент и покупки».</li>
        </ul>
      </div>
      <div className={CARD} data-rating>
        {sent ? <p className="text-center text-[15px] text-gray-700">Спасибо за оценку!</p> : (
          <>
            <h2 className="text-lg font-bold text-gray-900">Как всё прошло?</h2>
            <div className="mt-3 flex justify-center gap-1" role="radiogroup" aria-label="Оценка">
              {[1, 2, 3, 4, 5].map(n => (
                <button key={n} type="button" role="radio" aria-checked={rating === n} aria-label={`${n} из 5`} onClick={() => setRating(n)} data-star={n}
                  className={`h-12 w-12 rounded-xl text-3xl leading-none transition ${n <= rating ? 'text-yellow-400' : 'text-gray-300 hover:text-gray-400'}`}>★</button>
              ))}
            </div>
            <textarea value={text} onChange={e => setText(e.target.value)} maxLength={500} rows={2} placeholder="Что улучшить? (необязательно)" className="mt-3 w-full rounded-2xl border border-gray-200 px-4 py-3 text-[15px] text-gray-900 placeholder:text-gray-400 focus:border-yellow-400 focus:outline-none" />
            <button type="button" onClick={send} disabled={busy !== null || !rating} className={`${BTN_MAIN} mt-3`} data-send-rating>Отправить</button>
          </>
        )}
      </div>
    </>
  )
}

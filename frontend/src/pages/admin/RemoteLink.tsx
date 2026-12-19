import { LabelSuggestions } from './LabelSuggestions'
import { customerRelease } from '../../lib/customerRelease'
import { PublisherReview } from './PublisherReview'
import { useRef, useState } from 'react'
import { orderPrice, orderUrl, rub, type CatalogApp, type InstallOrder, type InstallsConfig } from '../../lib/installs'
import { AppIcon, INPUT, Modal, QrCode } from './installsUi'
import { type Api, copyText, readError } from './installsApi'
import { deskSelection, type Item, storeId } from './purchaseModel'
import { AdminIcon } from './AdminIcons'

type Common = { api: Api; owner: string; close: ()=>void }

export function AddRelease({api,owner,initial,close,saved}: Common & {initial:string; saved:(row: CatalogApp)=>void}) {
  const [input,setInput] = useState(initial)
  const [label,setLabel] = useState('')
  const [busy,setBusy] = useState(false)
  const [error,setError] = useState('')
  const id = storeId(input)
  async function add() {
    if (busy || !id) return
    setBusy(true)
    try {
      const r = await api('/catalog/from-store',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({account_id:owner,store_id:id,staff_label:label.trim()||null})})
      if (!r.ok) {setError(await readError(r));return}
      saved(await r.json())
    } catch {setError('Не удалось получить ответ. Проверь каталог перед повтором.')}
    finally { setBusy(false) }
  }
  return <Modal title="Добавить выпуск" onClose={()=>{if(!busy)close()}}>
    <form className="ss-form" onSubmit={e=>{e.preventDefault();void add()}}>
      <label>Ссылка App Store или ID<input className={INPUT} autoFocus value={input} placeholder="https://apps.apple.com/ru/app/…/id123456789" onChange={e=>{setInput(e.target.value);setError('')}}/></label>
      {input && !id && <small>Нужна ссылка apps.apple.com или только цифры ID.</small>}
      <label>Название для сотрудников<input className={INPUT} value={label} maxLength={120} placeholder="Например, Т-Банк" onChange={e=>setLabel(e.target.value)}/></label>
      <LabelSuggestions value={label} storeId={id} choose={setLabel} disabled={busy}/>
      <small>Проверим выпуск в российском App Store. Сохраним оригинал и твою подпись в закрытом каталоге. Для снятых с публикации версий выбери «Из IPA Downloader» и загрузи список .txt. Сам файл .ipa не нужен.</small>
      {error && <p role="alert">{error}</p>}
      <button className="ts-main" disabled={!id || busy}>{busy?'Проверяем…':'Проверить и добавить'}</button>
    </form>
  </Modal>
}

type Selection = Common & {open:boolean; show:()=>void; items:Item[]; updated:(row:CatalogApp)=>void; config:InstallsConfig; remove:(id:string)=>void; created:(order:InstallOrder)=>void}
export function RemoteLink({api,owner,items,config,close,remove,created,updated,open,show}: Selection) {
  const lock = useRef(false)
  const [busy,setBusy] = useState(false)
  const [error,setError] = useState('')
  const [uncertain,setUncertain] = useState(false)
  const [paid,setPaid] = useState(false)
  const [checking,setChecking] = useState('')
  const current = items.find(x=>x.app.id===checking)
  const review = items.some(x=>x.review)
  const canSend = items.length>0 && items.length<=3000 && !review && !busy && !uncertain
  async function submit() {
    if (!canSend || lock.current) return
    lock.current=true
    show()
    setBusy(true)
    setError('')
    try {
      const r = await api('/orders',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({
        mode:'self',account_id:owner,app_ids:items.map(x=>x.app.id),selection:deskSelection(items),paid,
      })})
      if (!r.ok && r.status<500) {setError(await readError(r));return}
      if (!r.ok) throw new Error()
      const order:InstallOrder = await r.json()
      if (!order.token || order.mode!=='self') throw new Error()
      setPaid(false)
      created(order)
    } catch {setError('Ответ не получен. Проверь «Ещё → Заказы», чтобы не создать дубликат.');setUncertain(true)}
    finally {lock.current=false;setBusy(false)}
  }
  const controls = <>
    {items.length>0 && <button className="ts-alt rd-basket" onClick={show} aria-label={'Посмотреть выбранные приложения · '+items.length}>Выбрано · {items.length}</button>}
    <button className="ts-main" disabled={!items.length || busy} onClick={()=>{
      if(review || error || uncertain || items.length>30) show()
      else void submit()
    }} title="Создать заказ с одной ссылкой и QR-кодом"><AdminIcon name="link"/>Создать ссылку и QR</button>
  </>
  if(!open) return controls
  if(current) return <PublisherReview key={current.app.id} item={current} api={api} close={()=>setChecking('')} saved={row=>{
    updated(row)
    if(row.publisher_review?.status==='hidden'){setPaid(false);remove(row.id)}
    setChecking('')
  }}/>
  return <>{controls}<Modal title="Подборка для клиента" onClose={()=>{if(!busy){setPaid(false);close()}}}>
    <div className="ss-form">
      <small>В подборке · {items.length}. Клиент увидит выбранные приложения и инструкцию для iPhone.</small>
      <div className="rd-list">{items.map(x=><div className="rd-row" key={x.app.id}>
        <AppIcon app={x.view} size={39}/><div><b>{x.name}</b><small>{x.name!==x.app.name && x.app.name}</small></div>
        {x.review && <button className="rd-review" disabled={busy || uncertain} onClick={()=>setChecking(x.app.id)}>Проверить</button>}
        <button disabled={busy} aria-label={'Убрать '+x.app.name} onClick={()=>{setPaid(false);remove(x.app.id)}}><AdminIcon name="x"/></button>
      </div>)}</div>
      {items.length>30 && <p className="rd-warn">В ссылку попадут все {items.length} приложений, включая те, которые не видны на экране. Проверь список перед отправкой.</p>}
      {items.some(x=>!x.link) && <small>Если у приложения нет прямой ссылки, клиент увидит исходное название и шаги для повторной загрузки. Доступность определяет Apple.</small>}
      {review && <small>Перед созданием QR нажми «Проверить» у спорных приложений или убери их из заказа крестиком.</small>}
      <label className="ss-verify"><input type="checkbox" disabled={busy || uncertain} checked={paid} onChange={e=>setPaid(e.target.checked)}/>Оплата получена · {rub(orderPrice(config,items.length))}</label>
      {error && <p role="alert">{error}</p>}
      <button className="ts-main" disabled={!canSend} onClick={submit}>{busy?'Создаём…':'Создать заказ и QR'}</button>
    </div>
  </Modal></>
}

export function OrderAccountSummary({order}: {order:InstallOrder}) {
  const recorded = order.apps.filter(app=>app.history_source)
  const direct = order.apps.filter(app=>customerRelease(app).direct).length
  return <div className="w-full rounded-2xl border border-white/10 bg-white/5 p-3 text-left text-sm text-slate-300">
    <div className="text-white font-semibold">Прямая ссылка · {direct} &nbsp; Повторная загрузка · {order.apps.length-direct}</div>
    {recorded.length>0 && <>
      <div className="mt-2">В истории {recorded.length} из {order.apps.length} · {order.account_label}</div>
      <div className="break-all font-mono text-white">{order.apple_id || 'Аккаунт недоступен'}</div>
      <div className="mt-1 text-xs text-slate-400">Полный адрес виден только сотрудникам. Запись в истории не гарантирует повторную загрузку.</div>
    </>}
  </div>
}

export function ReadyLink({order,close}: {order:InstallOrder;close:()=>void}) {
  const url = orderUrl(order.token)
  return <Modal title={'Заказ №'+order.number+' · QR готов'} onClose={close}>
    <div className="ts-codes">
      <QrCode value={url} size={206}/>
      <OrderAccountSummary order={order}/>
      <p>Покажи QR или отправь ссылку. Если клиент попросит помощи, открой заказ №{order.number}.</p>
      <button className="ts-main w-full" onClick={()=>copyText(url,'Ссылка скопирована')}>Скопировать ссылку</button>
      <a className="ts-link" target="_blank" rel="noreferrer" href={url}>Посмотреть страницу клиента <AdminIcon name="external"/></a>
      <a className="ts-alt w-full" href={'/admin?tab=installs&view=orders&order='+order.id}>Открыть заказ №{order.number}</a>
      <button className="ts-link" onClick={close}>Новый подбор</button>
    </div>
  </Modal>
}

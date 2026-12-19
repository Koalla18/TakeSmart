import { useMemo, useState } from 'react'
import { historyOf, prepare, filters, accepts, type Item, type Filter } from './purchaseModel'
import { AddRelease, RemoteLink, ReadyLink } from './RemoteLink'
import { storeId } from './purchaseModel'
import type { CatalogApp, InstallAccount, InstallOrder, InstallsConfig } from '../../lib/installs'
import { toast } from '../../lib/toast'
import { AdminIcon } from './AdminIcons'
import { AppIcon, INPUT, Modal, QrCode } from './installsUi'
import { copyText, readError, type Api } from './installsApi'
import { historicalLead, matchesApp, normalizeAppQuery } from './installSearch'
import { CableInstall } from './CableInstall'
import './PurchaseDesk.css'

const pageSize = 48
type Save = (id: string,label: string | null)=>void
type Props = { rows: CatalogApp[]; owner: string; api: Api; accounts: InstallAccount[]; onLabel: Save; config:InstallsConfig; added:(row:CatalogApp)=>void; refreshOrders:()=>void }

function Editor({item,api,close,saved}: {item:Item;api:Api;close:()=>void;saved:Save}) {
  const {app,name,info} = item
  const [label,setLabel] = useState(name===app.name ? '' : name)
  const [busy,setBusy] = useState(false)
  const [error,setError] = useState('')
  const marker = app.staff_label?.includes('· проверить') && !info?.check && !historicalLead(app.name) ? ' · проверить' : ''
  async function save(value: string) {
    if (busy) return
    setBusy(true)
    try {
      const staff_label = value ? value + marker : marker ? app.name.slice(0,120-marker.length) + marker : null
      const res = await api('/catalog/'+app.id,{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({staff_label})})
      if (!res.ok) { setError(await readError(res)); return }
      const row: CatalogApp = await res.json()
      if (row.id!==app.id || row.account_id!==app.account_id || row.store_id!==app.store_id) {
        setError('Запись изменилась. Обнови каталог.'); return
      }
      saved(row.id,row.staff_label || null)
      toast(value ? 'Название сохранено' : 'Подпись сброшена','success')
    } catch { setError('Не удалось сохранить. Проверь соединение и повтори.') }
    finally { setBusy(false) }
  }
  return <Modal title="Название в каталоге" onClose={()=>{if (!busy) close()}}>
    <form className="ss-form" onSubmit={e=>{e.preventDefault(); if(label.trim()) void save(label.trim())}}>
      <div><b>{app.name}</b><small>App Store ID {app.store_id || '—'}</small></div>
      <label>Как показывать сотрудникам
        <input className={INPUT} autoFocus value={label} onFocus={e=>e.target.select()} maxLength={120-marker.length} placeholder="Например, Альфа-Банк" onChange={e=>setLabel(e.target.value)}/>
      </label>
      <small>Поиск найдёт оба названия. Клиент увидит исходное название из App Store.</small>
      {error && <p role="alert">{error}</p>}
      <button className="ts-main" disabled={busy || !label.trim()}>{busy ? 'Сохраняем…' : 'Сохранить'}</button>
      {app.staff_label && <button type="button" className="ts-link" disabled={busy} onClick={()=>save('')}>Сбросить подпись{info ? ' до «'+info.service+'»' : ''}</button>}
    </form>
  </Modal>
}

function Download({item,close,edit,accounts,api}: {item:Item;close:()=>void;edit:()=>void} & Pick<Props,'accounts'|'api'>) {
  const {app,info,link,review,view,name} = item
  const [wired,setWired] = useState(false)
  return <Modal title={item.missing ? 'Ранее в покупках' : wired ? 'В салоне' : link ? 'Загрузка из App Store' : 'Повторная загрузка'} onClose={close}>
    <div className="ts-codes ss-download">
      <div className="flex items-center gap-3"><AppIcon app={view} size={50}/><div><b>{name}</b>
        {name !== app.name && <small>{app.name}</small>}
        {app.store_id && <small>App Store ID {app.store_id}</small>}</div>
        <button className="ss-pencil" aria-label="Изменить название" onClick={edit}><AdminIcon name="edit"/></button></div>
      {review && <p>Связь с сервисом не подтверждена. Сверь исходное приложение с издателем до установки. {info?.official && <a className="underline" href={info.official} target="_blank" rel="noreferrer">Сайт издателя</a>}</p>}
      {item.missing ? <p>Mac не подтвердил эту покупку при обновлении. Добавь свежую выгрузку через «Из IPA Downloader» или обнови покупки.</p> : !link && !wired ? <><p>У выпуска нет проверенной ссылки. На iPhone открой App Store → профиль → «Приложения и история покупок» → «Мои приложения». Найди «{app.name}».</p><button className="ts-alt" onClick={()=>copyText(app.name,'Название скопировано')}>Скопировать название</button>{app.source!=='manual' && <button className="ts-link" onClick={()=>setWired(true)}>В салоне · по кабелю</button>}</> : wired ? <>
        <CableInstall api={api} accounts={accounts} app={app} review={review}/>
        <details><summary>Как вернуть через покупки на iPhone</summary>
          <p>В App Store владельца покупки открой профиль → «Приложения и история покупок» → «Мои приложения» → «Не на этом iPhone». Найди «{app.name}» и проверь, есть ли кнопка с облаком.</p>
          <button className="ts-alt" onClick={()=>copyText(app.name,'Название скопировано')}>Скопировать исходное название</button>
        </details>
      </> : link && <>
        <QrCode value={link} size={196}/>
        <p>Наведи камеру iPhone на QR и проверь разработчика в App Store.</p>
        <a className="ts-main" href={link} target="_blank" rel="noreferrer">Открыть App Store <AdminIcon name="external"/></a>
        <button className="ts-link" onClick={()=>copyText(link,'Ссылка скопирована')}>Скопировать ссылку</button>
        {app.source!=='manual' && <button className="ts-link" onClick={()=>setWired(true)}>В салоне · по кабелю</button>}
      </>}
    </div>
  </Modal>
}

export function PurchaseDesk({ rows, owner, accounts, api, onLabel, config, added, refreshOrders }: Props) {
  const [query,setQuery] = useState('')
  const [filter,setFilter] = useState<Filter>('Все приложения')
  const [selected,setSelected] = useState('')
  const [editing,setEditing] = useState(false)
  const [basket,setBasket] = useState<string[]>([])
  const [dialog,setDialog] = useState<'add'|'send'|null>(null)
  const [ready,setReady] = useState<InstallOrder|null>(null)
  const [limit,setLimit] = useState(pageSize)
  const all = useMemo(()=>historyOf(rows,owner), [rows,owner])
  const needle = normalizeAppQuery(query)
  const hits = needle ? all.filter(x=>matchesApp(x.app,x.name,needle)) : all
  const visible = hits.filter(x=>accepts(x,filter))
  const item = all.find(x=>x.app.id===selected)
  const change = (s:string) => { setQuery(s); setLimit(pageSize) }
  const reset = () => { change(''); setFilter('Все приложения') }
  const open = (id:string,edit:boolean) => { setSelected(id); setEditing(edit) }
  const close = ()=>setSelected('')
  const chosen = basket.flatMap(id=>all.filter(x=>x.app.id===id && !x.missing))
  function toggle(id:string) {
    if (basket.includes(id)) setBasket(basket.filter(k=>k!==id))
    else if (basket.length>=30) toast('Максимум 30 приложений в заказе','info')
    else setBasket([...basket,id])
  }
  return <section className="simplestore" data-purchase-desk="">
    <div className="rd-head">
      <div><b>{chosen.length ? 'Выбрано · '+chosen.length : 'Выбери приложения'}</b><small>Отправь клиенту одну ссылку или QR</small></div>
      <button className="ts-alt" onClick={()=>setDialog('add')}><AdminIcon name="plus"/>Добавить по ссылке</button>
      <button className="ts-main" disabled={!chosen.length} onClick={()=>setDialog('send')}><AdminIcon name="link"/>Ссылка и QR{chosen.length ? ' · '+chosen.length : ''}</button>
    </div>
    <div className="ss-tools">
      <label className="ss-search"><AdminIcon name="search"/><input aria-label="Найти в истории" placeholder="Название, банк или App Store ID" value={query} onChange={e=>change(e.target.value)}/>
      {query && <button aria-label="Очистить поиск" onClick={()=>change('')}><AdminIcon name="x"/></button>}</label>
      <div className="ss-filters">{filters.map(f=><button key={f} aria-pressed={filter===f} onClick={()=>{setFilter(f);setLimit(pageSize)}}>{f} <span>{hits.filter(x=>accepts(x,f)).length}</span></button>)}</div>
    </div>
    <p className="ss-note">{filter==='Восстановление' ? 'Клиент сможет повторно загрузить выпуск, только если он доступен в его покупках Apple.' :
      filter==='App Store' ? 'Здесь только проверенные ссылки. Удалённые приложения ищи в «Восстановлении».' :
      '«Скачать» открывает App Store. «В покупках» показывает клиенту, где найти выпуск. Карандаш меняет подпись.'}</p>
    {!visible.length && <div className="ss-empty"><b>{hits.length ? 'В этом разделе совпадений нет' : 'Совпадений нет'}</b>
      {hits.length ? <button className="ts-alt" onClick={()=>setFilter('Все приложения')}>Показать во всех покупках · {hits.length}</button> : <button className="ts-alt" onClick={reset}>Сбросить поиск</button>}</div>}
    <div className="rd-grid">{visible.slice(0,limit).map(({app,link,review,name,view,missing})=>{
      const picked = basket.includes(app.id)
      return <div className="rd-tile" key={app.id} data-selected={picked}>
        <button className="rd-pick" aria-pressed={picked} disabled={missing} onClick={()=>toggle(app.id)}>
          <span className="rd-tick">{picked && <AdminIcon name="check"/>}</span>
          <AppIcon key={view.icon || name} app={view} size={66}/>
          <b title={name}>{name}</b>
          <small title={app.name}>{name===app.name ? app.store_id ? 'ID '+app.store_id : app.genre : app.name}</small>
          {review && <span className="rd-review">Сверить с издателем</span>}
          <span className="rd-select">{picked ? 'Выбрано' : missing ? 'Нет данных' : 'Выбрать'}</span>
        </button>
        <button className="ss-pencil" aria-label={'Изменить название '+app.name} title="Изменить название" onClick={()=>open(app.id,true)}><AdminIcon name="edit"/></button>
        <button className="rd-secondary" data-direct={!!link} aria-label={'Подробнее · '+app.name} onClick={()=>open(app.id,false)}>
          {missing?'Проверить':link?'Скачать':'В покупках'} <AdminIcon name="chevronRight"/>
        </button>
      </div>
    })}</div>
    {dialog==='add' && <AddRelease initial={storeId(query)?query:''} api={api} owner={owner} close={()=>setDialog(null)} saved={row=>{
      added(row);reset();change(String(row.store_id));setDialog(null);toast('Выпуск добавлен','success')
    }}/>}
    {dialog==='send' && <RemoteLink items={chosen} config={config} owner={owner} api={api} close={()=>setDialog(null)}
      remove={id=>{toggle(id);if(chosen.length===1)setDialog(null)}}
      created={order=>{setReady(order);setBasket([]);setDialog(null);refreshOrders()}}/>}
    {ready && <ReadyLink order={ready} close={()=>{setReady(null);reset()}}/>}
    {limit<visible.length && <button className="ts-alt ss-more" onClick={()=>setLimit(limit+pageSize)}>Показать ещё · {visible.length-limit}</button>}
    {item && (editing ? <Editor item={item} api={api} close={close} saved={(id,label)=>{
      onLabel(id,label)
      const next = prepare({...item.app,staff_label:label})
      if (!accepts(next,filter) || !matchesApp(next.app,next.name,needle)) {setFilter('Все приложения');change(item.app.name)}
      close()
    }}/> : <Download item={item} api={api} accounts={accounts} edit={()=>setEditing(true)} close={close}/>)}
  </section>
}

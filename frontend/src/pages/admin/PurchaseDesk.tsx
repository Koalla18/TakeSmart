import { useMemo, useState } from 'react'
import { findCatalogEntry, resolveApp } from '../../lib/appCatalog'
import type { CatalogApp } from '../../lib/installs'
import { AdminIcon } from './AdminIcons'
import { AppIcon, Modal, QrCode } from './installsUi'
import { copyText } from './installsApi'
import { hasPurchaseRecord, historicalLead, matchesApp, normalizeAppQuery, storeLink } from './installSearch'
import { releaseFor } from './releaseGuide'
import './PurchaseDesk.css'

const filters = ['Можно скачать', 'Российские', 'Банки', 'Все', 'Без ссылки'] as const
type Filter = typeof filters[number]
const foreign = new Set(['whatsapp', 'telegram', 'viber'])
const pageSize = 48
const onIPhone = typeof navigator !== 'undefined' && /iPhone|iPod/.test(navigator.userAgent)

function prepare(app: CatalogApp) {
  const info = releaseFor(app.store_id)
  const hint = historicalLead(app.name)
  const review = !!(info?.check || app.staff_label?.includes('· проверить') || (!info && hint && !app.staff_label))
  const name = app.staff_label || info?.service || app.title || app.name
  const input = { name, bundle_id: app.bundle_id, icon: app.icon_url, genre: app.genre }
  const entry = findCatalogEntry(input)
  const russian = Boolean((info && info.icon !== 'telegram') || (entry && !foreign.has(entry.key)) || /^ru\./i.test(app.bundle_id))
  const bank = Boolean(app.is_bank || entry?.bank || entry?.group === 'bank' || info?.group === 'Банк')
  const link = storeLink(app)
  const view = resolveApp(input)
  if (review) view.icon = null
  const rank = (link ? 0 : 10) + (info && russian ? 0 : russian ? 1 : 2)
  return { app, info, review, name, link, view, russian, bank, rank }
}
type Item = ReturnType<typeof prepare>
function accepts(x: Item, filter: Filter) {
  switch (filter) {
    case 'Можно скачать': return !!x.link
    case 'Российские': return x.russian
    case 'Банки': return x.bank
    case 'Без ссылки': return !x.link
    default: return true
  }
}

function Download({ item, close }: { item: Item; close: () => void }) {
  const { app, info, link, review, view, name } = item
  return <Modal title={link ? 'Скачать на iPhone' : review ? 'Проверьте приложение' : 'Повторная загрузка'} onClose={close}>
    <div className="ts-codes">
      <div className="flex items-center gap-3"><AppIcon app={view} size={52}/><div><b>{name}</b>
        {name !== app.name && <small>{app.name}</small>}
        {app.store_id && <small>App Store ID {app.store_id}</small>}</div></div>
      {link ? <>
        <QrCode value={link} size={218}/>
        <p>Наведи камеру iPhone на QR, сверь разработчика и нажми «Загрузить» в App Store.</p>
        <a className="ts-main" href={link} target="_blank" rel="noreferrer">Открыть App Store <AdminIcon name="external"/></a>
        <button className="ts-link" onClick={()=>copyText(link, 'Ссылка скопирована')}>Скопировать ссылку</button>
      </> : <>
        {review ? <p>Название могло измениться. Уточни ID и разработчика у издателя. До проверки не устанавливай приложение и не вводи данные.</p> : <>
          <p>Прямой ссылки нет. На iPhone владельца покупки открой App Store → профиль → «Приложения и история покупок» → «Мои приложения».</p>
          <p>В разделе «Не на этом iPhone» найди <b>{app.name}</b>. Если издатель подтвердил версию и рядом есть облако, нажми его.</p>
          <button className="ts-alt" onClick={()=>copyText(app.name, 'Название скопировано')}>Скопировать название</button>
          <small>Если облака нет, загрузка может быть недоступна. Не меняй аккаунт клиента.</small>
        </>}
        {info?.official && <a href={info.official} className="ts-main" target="_blank" rel="noreferrer">Сайт издателя <AdminIcon name="external"/></a>}
        {info?.evidence && <a href={info.evidence} className="ts-link" target="_blank" rel="noreferrer">Об истории названия</a>}
      </>}
    </div>
  </Modal>
}

export function PurchaseDesk({ rows, owner }: { rows: CatalogApp[]; owner: string }) {
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState<Filter>('Можно скачать')
  const [selected, setSelected] = useState('')
  const [limit, setLimit] = useState(pageSize)
  const all = useMemo(() => rows.filter(a=>a.account_id === owner && hasPurchaseRecord(a)).map(prepare)
    .sort((a,b)=>a.rank-b.rank || a.name.localeCompare(b.name,'ru')), [rows,owner])
  const needle = normalizeAppQuery(query)
  const hits = needle ? all.filter(x=>matchesApp(x.app,x.name,needle)) : all
  const active = hits.some(x=>accepts(x,filter)) ? filter : 'Все'
  const visible = hits.filter(x=>accepts(x,active))
  const item = all.find(x=>x.app.id === selected)
  const change = (s:string) => { setQuery(s); setFilter(normalizeAppQuery(s) ? 'Все' : 'Можно скачать'); setLimit(pageSize) }
  if (!all.length) return null
  return <section className="simplestore" data-purchase-desk="">
    <div className="ss-tools">
      <label className="ss-search"><AdminIcon name="search"/><input aria-label="Найти в истории" placeholder="Найти приложение, банк или ID" value={query} onChange={e=>change(e.target.value)}/>
      {query && <button aria-label="Очистить поиск" onClick={()=>change('')}><AdminIcon name="x"/></button>}</label>
      <div className="ss-filters">{filters.map(f=><button key={f} aria-pressed={active===f} disabled={!hits.some(x=>accepts(x,f))} onClick={()=>{setFilter(f);setLimit(pageSize)}}>{f} <span>{hits.filter(x=>accepts(x,f)).length}</span></button>)}</div>
    </div>
    {active==='Российские' && <p className="ss-note">Подборка по названию и идентификатору приложения. Остальные ищи во вкладке «Все».</p>}
    {!visible.length && <div className="ss-empty"><b>Совпадений нет</b><button className="ts-alt" onClick={()=>change('')}>Сбросить поиск</button></div>}
    <div className="ss-grid">{visible.slice(0,limit).map(({app,link,review,name,view,bank})=>
      <button key={app.id} className="ss-card" data-ready={!!link} onClick={()=>{
        if (link && onIPhone) window.location.assign(link)
        else setSelected(app.id)
      }}>
        <AppIcon app={view} size={54}/>
        <span className="ss-desc"><b title={name}>{name}</b>
          <small title={app.name}>{name!==app.name ? app.name : bank ? 'Банк' : app.category || app.genre || (link ? 'App Store' : 'В истории')}</small></span>
        <span className="ss-action">{link ? 'Скачать' : review ? 'Сверить' : 'Как вернуть'}</span>
      </button>)}</div>
    {limit<visible.length && <button className="ts-alt ss-more" onClick={()=>setLimit(limit+pageSize)}>Показать ещё · {visible.length-limit}</button>}
    {item && <Download item={item} close={()=>setSelected('')}/>}
  </section>
}

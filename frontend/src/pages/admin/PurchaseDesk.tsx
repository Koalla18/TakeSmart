import { useState, useRef } from 'react'
import { QrCode } from './installsUi'
import { releaseFor, releaseSearch } from './releaseGuide'
import { normalizeAppQuery } from './installSearch'
import './PurchaseDesk.css'

export type DeskRow = { id: string; store_id: number | null; source: string; name: string; date?: string; in_store: boolean | null; in_history?: boolean | null; staff_label?: string | null; search_aliases?: string | null; bundle_id?: string }
const current = (a: DeskRow) => a.source !== 'macOS' && a.in_history !== false
function status(a: DeskRow) {
  if (a.source === 'macOS') return 'Только Mac'
  if (!current(a)) return 'Нет в свежей сверке'
  if (a.in_store === false) return 'Вне App Store РФ'
  if (a.source === 'archive' || !a.store_id || a.in_store !== true) return 'Проверить на iPhone'
  return 'App Store РФ'
}
function DisplayIcon({ a, icons }: { a: DeskRow; icons?: Record<string, string> }) {
  const key = releaseFor(a.store_id)?.icon
  const src = key && (icons ? icons[key] : '/app-icons/' + key + '.png')
  return src ? <img src={src} alt="" /> : <i>{a.name[0]}</i>
}
const filters = ['Все', 'Другие названия', 'Финансы', 'App Store РФ', 'Вне App Store РФ', 'Только Mac', 'Без подтверждения']
function matches(a: DeskRow, key: string) {
  const info = releaseFor(a.store_id)
  if (key === 'Только Mac') return a.source === 'macOS'
  if (key === 'Без подтверждения') return a.source !== 'macOS' && !current(a)
  if (!current(a)) return false
  if (key === 'Другие названия') return !!info?.alias || !!(a.staff_label && a.staff_label !== a.name)
  if (key === 'Финансы') return ['Банк','Инвестиции','Бизнес','Детям'].includes(info?.group || '') || /банк|bank|инвестиц|кошелёк|wallet|кредит/i.test(a.name)
  return key === 'Все' || status(a) === key
}

export function PurchaseDesk({ rows, account, icons, choose, setup }: {
  rows: DeskRow[]; account: string; icons?: Record<string, string>
  choose?: (a: DeskRow) => void; setup?: () => void
}) {
  const [mode, setMode] = useState('Все')
  const [q, setQ] = useState('')
  const [selected, setSelected] = useState('')
  const [client, setClient] = useState(false)
  const [problem, setProblem] = useState('')
  const [limit, setLimit] = useState(50)
  const list = useRef<HTMLDivElement>(null)
  const panel = useRef<HTMLElement>(null)
  const normalized = normalizeAppQuery(q)
  const active = rows.filter(current)
  const filtered = rows.filter(a => matches(a,mode) && (!normalized || [a.name, a.staff_label, a.search_aliases, a.bundle_id, a.store_id, releaseSearch(a.store_id)]
    .some(s => s && normalizeAppQuery(String(s)).includes(normalized))))
  const rank = (a: DeskRow) => a.store_id === 407804998 && status(a) === 'App Store РФ' ? 0 : releaseFor(a.store_id)?.alias ? 1 : releaseFor(a.store_id) ? 2 : 3
  filtered.sort((a,b) => rank(a)-rank(b) || a.name.localeCompare(b.name,'ru'))
  const a = filtered.find(row => row.id === selected) || filtered[0]
  const info = releaseFor(a?.store_id)
  const uncertain = info?.check || a?.staff_label?.includes('· проверить')
  const link = a && status(a) === 'App Store РФ' && !uncertain ? 'https://apps.apple.com/ru/app/id' + a.store_id : ''
  const reset = (name: string, value = '') => { setQ(value); setMode(name); setSelected(''); setProblem(''); setLimit(50) }
  const source = (item: DeskRow) => item.source === 'macOS' ? 'macOS' : item.source === 'archive' ? 'Из файла' : item.in_history === false ? 'Прошлая сверка' : 'Станция'
  const help: Record<string, string> = {
    'Вижу «Открыть»': 'Приложение уже стоит. Откройте его. Не удаляйте работающую версию для проверки.',
    'Нет облака или приложения': 'В профиле App Store сверьте адрес владельца покупки. Посмотрите «Все» и «Скрытые покупки». Если загрузка недоступна, остановитесь и уточните у издателя.',
    'Другой аккаунт или 90 дней': 'Отмените запрос. Смена привязки для покупок может занять до 90 дней. Не выходите из iCloud и не меняйте аккаунт клиента.',
    'Apple просит код': 'Проверьте, что вход начали вы. Владелец вводит код только в системном окне Apple на своём устройстве. В админке вводить его не нужно.',
    'Приложение выглядит иначе': 'Остановитесь. Не вводите данные. Проверьте у издателя название, разработчика и точный ID. Для банков используйте официальную поддержку.',
  }
  return <div className="tsdesk" data-purchase-desk="">
    <header><div><strong>{account}</strong><p>Для iPhone · {active.length} &nbsp; / &nbsp; Станция · {active.filter(a=>a.source === 'import').length} &nbsp; / &nbsp; Из файла · {active.filter(a=>a.source === 'archive').length}</p></div>
      <div className="ds-mode">{['Мой iPhone','Клиент'].map((m,i)=><button key={m} aria-pressed={client===!!i} onClick={()=>{setClient(!!i); setProblem('')}}>{m}</button>)}</div>
    </header>
    <details className="ds-guide"><summary>Как начать и обновить список</summary>
      <ol><li>Откройте «Настройки» в разделе приложений. Выберите свой Apple ID и проверьте адрес в помощнике на рабочем Mac. Добавление адреса само по себе не выполняет вход.</li>
      <li>В разделе «Загрузите покупки» нажмите «Обновить покупки». Если Mac не ответил, проверьте интернет и вход. Не удаляйте старый каталог.</li>
      <li>Дополните список через «Каталог» → «Из IPA Downloader». В папке Files выберите оригинальный AppsListAccount_…txt, сверьте адрес и отметьте нужные строки. Их увидят сотрудники.</li>
      <li>Для первого теста найдите Ozon, откройте QR и наведите камеру своего телефона. Для прошлых версий смотрите точное название в карточке. Выбор здесь ничего не устанавливает автоматически.</li></ol>
      {setup ? <button onClick={setup}>Настройки Apple ID →</button> : <a href="https://takesmart.ru/admin?tab=installs&view=settings" target="_blank" rel="noreferrer">Настройки TakeSmart ↗</a>}
    </details>
    <div className="ds-layout"><section>
      <div className="ds-query" ref={list}><input type="search" placeholder="Сервис, название или ID" aria-label="Найти в истории" value={q} onChange={e=>reset(mode,e.target.value)} />
      <button onClick={()=>reset('Все')}>Сбросить</button></div>
      <div className="ds-filter">{filters.map(f=>{const n=rows.filter(row=>matches(row,f)).length;return n || mode===f ? <button key={f} aria-pressed={mode===f} onClick={()=>reset(f,q)}>{f} <small>{n}</small></button> : null})}</div>
      <div className="ds-meta" aria-live="polite">Найдено · {filtered.length}</div>
      <div className="ds-list">{filtered.slice(0,limit).map(item=>{
        const r=releaseFor(item.store_id)
        const name=item.staff_label || r?.service || item.name
        return <button key={item.id} aria-pressed={item.id===a?.id} onClick={()=>{setSelected(item.id); setProblem(''); if(window.innerWidth<840)panel.current?.scrollIntoView({block:'start'})}}>
          <DisplayIcon a={item} icons={icons}/><span><b>{name}</b><small>{item.name!==name ? item.name : 'ID '+ (item.store_id || '—')}</small></span>
          <em className={status(item)==='App Store РФ' && !r?.check ? 'ok' : ''}>{r?.check ? 'Сверить' : status(item)}</em>
        </button>
      })}</div>
      {filtered.length>limit && <button className="ds-more" onClick={()=>setLimit(limit+80)}>Показать ещё · {filtered.length-limit}</button>}
      {!a && <div className="ds-empty"><p>В этом фильтре совпадений нет.</p><button onClick={()=>reset('Все',q)}>Искать во всех покупках iPhone</button><button onClick={()=>reset('Все')}>Очистить поиск</button></div>}
    </section>
    <aside ref={panel}>{a ? <>
      <button className="ds-back" onClick={()=>list.current?.scrollIntoView({block:'center'})}>↑ К списку</button>
      <div className="ds-row"><DisplayIcon a={a} icons={icons}/><div><small>{source(a)}{a.date && ' · '+a.date}</small><h2>{a.staff_label || info?.service || a.name}</h2></div></div>
      <div className="ds-exact"><small>Точное название в покупках</small><b>{a.name}</b><small>ID {a.store_id || 'не указан'} · {status(a)}</small></div>
      {info?.alias && <p>{info.check ? 'Возможное совпадение' : 'Историческое название'} · <b>{info.alias}</b> {info.evidence && <a target="_blank" rel="noreferrer" href={info.evidence}>Источник ↗</a>}</p>}
      {!current(a) ? <p className="ds-warn">{a.source==='macOS' ? 'Это приложение для Mac. Выберите версию iOS в списке «Все».' : 'Есть в старой выгрузке. Новая сверка не подтвердила этот ID. В заказ запись не попадает.'}</p>
      : uncertain ? <p className="ds-warn">Издатель требует проверки. Сверьте точный ID с официальной поддержкой. До подтверждения не устанавливайте приложение и не вводите данные.</p>
      : link ? <><div className="ds-qr"><QrCode value={link} size={160}/><div><b>Камера iPhone</b><p>Наведите на QR, проверьте издателя и подтвердите загрузку в App Store.</p><a href={link} target="_blank" rel="noreferrer">Открыть App Store ↗</a></div></div>
        <p>{client ? 'Клиент подтверждает загрузку в своём аккаунте.' : 'Для прямой ссылки менять аккаунт не нужно.'}</p></>
      : <><h3>{client ? 'Проверьте покупки клиента' : 'Проверьте историю на своём iPhone'}</h3>
        <ol><li>App Store → профиль → «Приложения и история покупок» → «Мои приложения».</li>
        <li>В разделе «Не на этом iPhone» найдите <b>{a.name}</b>. {info?.alias && 'Попробуйте также «'+info.alias+'».'}</li>
        <li>Сверьте разработчика. Если есть облако со стрелкой и версия подтверждена издателем, нажмите на облако. Дождитесь «Открыть».</li></ol>
        <p className="ds-warn">{client ? 'Используйте аккаунт клиента. Если покупки нет, обратитесь к издателю. Не привязывайте телефон к аккаунту салона.' : 'Запись в истории не гарантирует загрузку. Не удаляйте уже установленную версию.'}</p></>}
      {info?.official && <a href={info.official} target="_blank" rel="noreferrer">Официальная страница сервиса ↗</a>}
      {choose && current(a) && !uncertain && <button className="ds-main" onClick={()=>choose(a)}>Выбрать в новом заказе →</button>}
      <h3>Что видно на телефоне?</h3><div className="ds-help">{Object.keys(help).map(k=><button key={k} aria-pressed={problem===k} onClick={()=>setProblem(problem===k?'':k)}>{k}</button>)}</div>
      {problem && <p role="status" className="ds-warn">{help[problem]}</p>}
      <small>Подсказки зависят от вашего выбора. Сайт не видит экран iPhone.</small>
    </> : <p>Выберите приложение слева. Для проверки доступных версий откройте «App Store РФ».</p>}</aside></div>
    <footer>Справка Apple · <a href="https://support.apple.com/ru-ru/102417" target="_blank" rel="noreferrer">Повторная загрузка</a> · <a href="https://support.apple.com/ru-ru/108091" target="_blank" rel="noreferrer">Скрытые покупки</a> · <a href="https://support.apple.com/ru-ru/118412" target="_blank" rel="noreferrer">Привязка устройств</a></footer>
  </div>
}

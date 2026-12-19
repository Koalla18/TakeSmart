import { APP_CATALOG, AVAILABLE_ICONS, classifyApp, findCatalogEntry, resolveApp, type AppGroup, GROUP_LABELS } from '../../lib/appCatalog'
import type { CatalogApp } from '../../lib/installs'
import { customerRelease } from '../../lib/customerRelease'
import { hasPurchaseRecord, historicalLead, matchesApp, normalizeAppQuery } from './installSearch'
import { releaseFor, releaseNames, serviceIcon } from './releaseGuide'

export const groups = ['Все приложения','Банки','Мессенджеры','Маркетплейсы','Соцсети'] as const
const extra = {food:'Еда и доставка',finance:'Финансы',games:'Игры',work:'Работа'} as const
const labels = {...GROUP_LABELS,...extra}
type DeskGroup = keyof typeof labels
export const otherGroups = ['Транспорт','Медиа','Связь','Яндекс','Госуслуги',...Object.values(extra),'Сервисы','Другое'] as const
export const filters = ['На проверке','Скрытые','Свои названия','Российские','App Store','Восстановление'] as const
export type Filter = typeof groups[number] | typeof filters[number] | typeof otherGroups[number]
export const sorts = ['Основные сверху','По алфавиту','Выбранные сверху'] as const
export type Sort = typeof sorts[number]

const shortcuts = new Map<number,string[]>([
  [564177498,['вк','vk','вконтакте','vkontakte','контакт']],
  [597880187,['wb','вб','вайлдберриз','вайлдберис','валберис','валдберис','вбш','wildberries']],
  [407804998,['ozon','озон','озонру']],
  [686449807,['телеграм','telegram','тг','tg','телега']],
  [310633997,['ватсап','вотсап','вацап','whatsapp']],
  [6812428354,['max','макс','якин','yaqin']],
])
const mainIds = [6832936660,6774629936,6478108541,6812428354,564177498,597880187,407804998,6786287240,686449807,310633997,6748913132]

function category(app:CatalogApp, name:string, bank:boolean, group?: AppGroup): DeskGroup {
  const id=app.store_id
  const genre=app.genre || ''
  if(/^(?:альфа[ -]бизнес|alfa[ -]business|freedom superapp|my rbk)/i.test(name)) return 'bank'
  if(/инвестиц|инвестор|инвестиции|крипто|e-?wallet|crypto|trading|^bybit|^korona|^redotpay/i.test(name)) return 'finance'
  if(bank) return 'bank'
  if(/^(?:dodo pizza|додо пицца|drinkit|samokat|самокат|сбермаркет|ozon fresh|купер|вкусно — и точка|яндекс[. ]еда|яндекс[. ]лавка|вкусвилл|burger king|ростикс|kfc|delivery club)/i.test(name) ||
     ['Food & Drink','Еда и напитки'].includes(genre)) return 'food'
  if(/^(?:скан[–-]при[её]мка|wb job|wb partners|ozon job|vk работа|hh[.]ru|headhunter|ozon seller|wb seller)/i.test(name)) return 'work'
  if(/^(?:google meet|zoom workplace|vkos)/i.test(name)) return 'service'
  if(genre==='Games' || genre==='Игры') return 'games'
  if(group==='bank') return 'finance'
  if(id===564177498) return 'social'
  if(id===1054372220) return 'media'
  if([1130805026,1499529976,6498711171,1661093227].includes(id||0)) return 'work'
  if([597880187,407804998,417281773,6786287240].includes(id||0)) return 'market'
  if([6812428354,686449807,310633997,382617920].includes(id||0)) return 'messenger'
  if(/^(вк|vk) (мессенджер|messenger)/i.test(name)) return 'messenger'
  if(/^(вк|vk) (музыка|music|видео|video)/i.test(name)) return 'media'
  if(/^(?:вк|вконтакте|instagram|facebook|threads|twitter|tiktok|тикток|одноклассники)(?:$|[ :,.—-])/i.test(name)) return 'social'
  if(/^(?:signal|discord|wechat|imo|imo hd|snapchat|skype|line|вк мессенджер|vk messenger)(?:$|[ :,.—-])/i.test(name)) return 'messenger'
  if(/^(?:вб|валберис|яндекс[. ]маркет|aliexpress|юла|мегамаркет|temu)(?:$|[ :,.—-])/i.test(name)) return 'market'
  if(/^(?:ютуб|youtube|spotify|вк музыка|vk music|rutube)(?:$|[ :,.—-])/i.test(name)) return 'media'
  if(id===6756371742) return 'transport'
  if(group && group!=='other') return group
  if(['Entertainment','Music','Photo & Video','Подкасты','Музыка','Развлечения','Фото и видео'].includes(app.genre||'')) return 'media'
  if(['Navigation','Travel','Навигация','Путешествия'].includes(app.genre||'')) return 'transport'
  if(['Social Networking','Социальные сети'].includes(app.genre||'')) return 'social'
  return 'other'
}
const foreign = new Set(['whatsapp','telegram','viber'])
const clean = (s?: string | null) => s?.replace(/\s*·\s*проверить\s*$/iu,'').trim()


// Suggestions affect the private label only. They never assert a purchase or publisher identity.
const names = new Map<string, {name:string; icon:string|null; terms:string[]}>()
function register(name:string, key:string, ...terms:string[]) {
  const id = normalizeAppQuery(name)
  const entry = names.get(id) || {name, icon:key==='gpn'?'/app-icons/gpn.svg':AVAILABLE_ICONS.has(key)?'/app-icons/'+key+'.png':null, terms:[]}
  entry.terms.push(...[key,...terms].map(normalizeAppQuery).filter(Boolean))
  names.set(id,entry)
}
for (const row of releaseNames()) register(row.service,row.icon,row.alias,...row.keywords.split(' '))
for (const row of APP_CATALOG) register(row.name,row.key)

export function suggestLabels(value:string, storeId?:number|null) {
  const query=normalizeAppQuery(value)
  const known = releaseFor(storeId)?.service
  if (!query) return known ? [names.get(normalizeAppQuery(known))!] : []
  const result = []
  for (const [id,entry] of names) {
    const score = id===query ? 0 : id.startsWith(query) ? 1 : entry.terms.some(t=>t.startsWith(query)) ? 2 :
      query.length>=3 && (id.includes(query) || entry.terms.some(t=>t.includes(query))) ? 3 : 4
    if (score<4) result.push({score,entry})
  }
  return result.sort((a,b)=>a.score-b.score).slice(0,6).map(x=>x.entry)
}

export function labelIcon(value:string) {
  return names.get(normalizeAppQuery(value))?.icon || null
}

export function prepare(app: CatalogApp) {
  const info = releaseFor(app.store_id)
  const hint = historicalLead(app.name)
  const name = clean(app.staff_label) || info?.service || hint?.label || app.title || app.name
  const decision = app.publisher_review
  const hidden = decision?.status==='hidden'
  const confirmed = decision?.status==='confirmed' && decision.label===name
  const review = !confirmed && !hidden && !!(decision || info?.check || app.staff_label?.includes('· проверить') || (!info && hint))
  const input = { name, bundle_id: app.bundle_id, icon: app.icon_url, genre: app.genre }
  const entry = findCatalogEntry(input)
  const russian = Boolean((info && info.icon !== 'telegram') || (entry && !foreign.has(entry.key)) || /^ru\./i.test(app.bundle_id))
  const bankHint = !!(info?.group==='Банк' || entry?.bank || entry?.group==='bank' || /банк/i.test(name) ||
    (app.is_bank && !entry) || /bank/i.test(name))
  // Mirror the server's QR snapshot without sending private catalog fields to the preview.
  const preview = {
    key:app.id, store_id:app.store_id, bundle_id:app.source==='archive' ? '' : app.bundle_id,
    name:app.title || app.name, purchase_name:app.name, icon_url:app.icon_url, version:app.version,
    in_store:app.source!=='archive' && app.in_store===true && app.in_history!==false,
    service:confirmed && info?.service===name ? name : null, status:'pending' as const,
  }
  const route = customerRelease(preview)
  const link = review ? null : route.direct
  const view = resolveApp(input)
  view.icon = (app.staff_label && labelIcon(name)) || serviceIcon(app.store_id,name) || view.icon
  const top = mainIds.indexOf(app.store_id || 0)
  const group = category(app,name,bankHint,entry?.group || classifyApp(input).group)
  const bank = group==='bank'
  const keys = shortcuts.get(app.store_id || 0) || []
  const missing = app.source==='manual' ? !preview.in_store || !app.store_id || !app.bundle_id : !hasPurchaseRecord(app)
  const rank = missing ? 99 : top>=0 ? top : app.staff_label ? 20 : info?.alias ? 21 : bank && russian ? 22 : link ? 23 : 24
  return {app,info,review,hidden,confirmed,name,link,view,russian,bank,rank,missing,group,keys,preview,route}
}
export type Item = ReturnType<typeof prepare>
export function accepts(x: Item, filter: Filter) {
  if (filter==='Скрытые') return x.hidden
  if (x.hidden) return false
  switch (filter) {
    case 'На проверке': return x.review
    case 'App Store': return !!x.link
    case 'Российские': return x.russian
    case 'Банки': return x.bank
    case 'Восстановление': return !x.link && !x.missing
    case 'Свои названия': return !!clean(x.app.staff_label)
    case 'Все приложения': return true
    default: return labels[x.group]===filter
  }
}

export function searchDesk(all:Item[], needle:string, sort:Sort, selected:Set<string>) {
  const hits = needle ? all.filter(x=>{
    if(x.keys.includes(needle)) return true
    const titles=[x.name,x.app.name,x.app.staff_label||'']
    if(needle==='вк' || needle==='vk') return titles.some(n=>/^(?:вк|vk|вконтакте|vkontakte)(?:$|[ :,.—-])/i.test(n))
    if(needle==='вб' || needle==='wb') return titles.some(n=>/^(?:wb|вб|wildberries|вайлдберриз)(?:$|[ :,.—-])/i.test(n))
    return x.keys.some(k=>k.startsWith(needle)) || matchesApp(x.app,x.name,needle)
  }) : [...all]
  function relevance(x:Item) {
    if (!needle) return 0
    if (x.keys.includes(needle) || String(x.app.store_id)===needle) return 0
    if ([x.name,x.app.name].some(n=>normalizeAppQuery(n).startsWith(needle))) return 1
    return 2
  }
  return hits.sort((a,b)=>{
    if(sort==='Выбранные сверху' && selected.has(a.app.id)!==selected.has(b.app.id)) return selected.has(a.app.id)?-1:1
    if(sort!=='По алфавиту') {
      const priority = relevance(a)-relevance(b) || a.rank-b.rank
      if(priority) return priority
    }
    return a.name.localeCompare(b.name,'ru',{numeric:true}) || a.app.name.localeCompare(b.app.name,'ru')
  })
}

export function deskSelection(items:Item[]) {
  return items.map(({app,preview})=>({
    id:app.id,store_id:app.store_id,name:app.name,bundle_id:app.bundle_id,
    review_at:app.publisher_review?.at ?? null,
    service:preview.service,
  }))
}

export function historyOf(rows: CatalogApp[], owner: string) {
  const purchases = rows.filter(a=>a.account_id===owner && hasPurchaseRecord(a))
  const ids = new Set(purchases.map(a=>a.store_id).filter(Boolean))
  const manual = rows.filter(a=>a.account_id===owner && a.source==='manual' && !ids.has(a.store_id))
  const missing = rows.filter(a=>a.account_id===owner && a.source==='import' && a.in_history===false && !ids.has(a.store_id))
  return [...purchases,...manual,...missing].map(prepare).sort((a,b)=>a.rank-b.rank || a.name.localeCompare(b.name,'ru'))
}

export function storeId(input:string) {
  const raw = input.trim()
  const digits = /^\d+$/.test(raw) ? raw : raw.match(/^https:\/\/apps\.apple\.com\/(?:[a-z]{2}\/)?app\/(?:[^/?#]+\/)?id(\d+)\/?(?:[?#].*)?$/i)?.[1]
  const n = Number(digits)
  return Number.isSafeInteger(n) && n>0 ? n : null
}

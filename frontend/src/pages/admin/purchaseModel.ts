import { findCatalogEntry, resolveApp } from '../../lib/appCatalog'
import type { CatalogApp } from '../../lib/installs'
import { hasPurchaseRecord, historicalLead, storeLink } from './installSearch'
import { releaseFor, serviceIcon } from './releaseGuide'

export const filters = ['Все приложения','Банки','Восстановление','App Store','Свои названия','Российские','На проверке','Скрытые'] as const
export type Filter = typeof filters[number]
const foreign = new Set(['whatsapp','telegram','viber'])
const clean = (s?: string | null) => s?.replace(/\s*·\s*проверить\s*$/iu,'').trim()
const featured = [6832936660,6774629936,6478108541,6812428354,6748913132]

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
  const bank = !!(info?.group==='Банк' || entry?.bank || entry?.group==='bank' || /банк/i.test(name) ||
    (app.is_bank && !entry) || /bank/i.test(name))
  const link = storeLink(app)
  const view = resolveApp(input)
  view.icon = serviceIcon(app.store_id,name) || view.icon
  const top = featured.indexOf(app.store_id || 0)
  const missing = app.source==='manual' ? !link : !hasPurchaseRecord(app)
  const rank = missing ? 99 : top>=0 ? top : app.staff_label ? 10 : info?.alias ? 11 : bank && russian ? 12 : link ? 13 : 14
  return {app,info,review,hidden,confirmed,name,link,view,russian,bank,rank,missing}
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
    default: return true
  }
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

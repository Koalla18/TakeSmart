import { findCatalogEntry } from '../../lib/appCatalog'
import type { CatalogApp } from '../../lib/installs'

export function normalizeAppQuery(value: string) {
  return value.toLowerCase().replaceAll('ё', 'е').replace(/[^\p{L}\p{N}]/gu, '')
}

const aliases: Record<string, string> = {
  tbank: 'тинькофф тинькоф tinkoff тбанк tbank', sber: 'сбер сбербанк sber', alfa: 'альфа alfa alpha',
  vtb: 'втб vtb', wb: 'вб вайлдберриз wildberries', ozon: 'озон ozon', avito: 'авито avito',
  vk: 'вк вконтакте vk', '2gis': 'дубльгис 2гис 2gis', gosuslugi: 'госуслуги gosuslugi',
}

export function matchesApp(app: CatalogApp, title: string, needle: string) {
  if (!needle) return true
  const entry = findCatalogEntry({ name: title, bundle_id: app.bundle_id })
  return [title, app.staff_label, app.title, app.name, ...(app.search_aliases || "").split(/[,;\n]/), app.bundle_id, app.store_id?.toString(), entry?.name, entry?.key, aliases[entry?.key || '']]
    .some(value => value && normalizeAppQuery(value).includes(needle))
}

// Historical release names are leads for staff review, never proof of identity.
const leads = new Map([
  ['toastmas', { label: 'Т-Банк', source: 'Т-Банк', url: 'https://t.me/s/tbank/10843' }],
  ['patrolkit', { label: 'Авито', source: 'AppleInsider', url: 'https://appleinsider.ru/tips-tricks/kak-skachat-novoe-prilozhenie-avito-na-iphone.html' }],
])

export const historicalLead = (name: string) => leads.get(name.trim().toLowerCase())
export const staffName = (a: CatalogApp) => a.staff_label || a.title || a.name
export const renamed = (a: CatalogApp) => staffName(a) !== a.name
export const needsReview = (a: CatalogApp) => !a.staff_label && (Boolean(historicalLead(a.name)) || (a.source === 'import' && !a.is_active))

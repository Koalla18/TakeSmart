import { releaseFor, releaseSearch } from './releaseGuide'
import { findCatalogEntry } from '../../lib/appCatalog'
import type { CatalogApp } from '../../lib/installs'

export function normalizeAppQuery(value: string) {
  return (value.match(/apps\.apple\.com\/[^?#]*\/id(\d+)/i)?.[1] || value).toLowerCase().replaceAll('ё', 'е').replace(/[^\p{L}\p{N}]/gu, '')
}

const aliases: Record<string, string> = {
  tbank: 'тинькофф тинькоф тиньков tinkoff тбанк tbank', sber: 'сбер сбербанк sber', alfa: 'альфа альфабанк алфабанк alfa alfabank alpha alphabank',
  vtb: 'втб vtb', wb: 'вб вайлдберриз wildberries', ozon: 'озон ozon', avito: 'авито avito',
  vk: 'вк вконтакте vk', '2gis': 'дубльгис 2гис 2gis', gosuslugi: 'госуслуги gosuslugi',
}

export const bankKeywords = releaseSearch

export function matchesApp(app: CatalogApp, title: string, needle: string) {
  if (!needle) return true
  const entry = findCatalogEntry({ name: title, bundle_id: app.bundle_id })
  const suggestion = !app.staff_label && historicalLead(app.name)
  const leadKey = suggestion && findCatalogEntry({ name: suggestion.label, bundle_id: '' })?.key
  return [bankKeywords(app.store_id), suggestion && suggestion.label, leadKey && aliases[leadKey], title, app.staff_label, app.title, app.name, ...(app.search_aliases || "").split(/[,;\n]/), app.bundle_id, app.store_id?.toString(), entry?.name, entry?.key, aliases[entry?.key || '']]
    .some(value => value && normalizeAppQuery(value).includes(needle))
}

// Historical release names are leads for staff review, never proof of identity.
const leads = new Map([
  ['room assist', { label: 'Банк ДОМ.РФ', source: 'Проверить у банка', url: 'https://domrfbank.ru/ios/' }],
  ['деньги пришли', { label: 'Альфа-Банк', source: 'Клуб DNS', url: 'https://club.dns-shop.ru/digest/78173-v-app-store-vernulsya-alfa-bank-teper-nazyivaetsya-dengi-pr/' }],
  ['anero: ваш онлайн помощник', { label: 'Авито', source: 'Leon Apple', url: 'https://leon-apple.ru/blog/tehnologies/prilozhenie-avito-snova-poyavilos-v-app-store-pod-novym-nazvaniem-anero/' }],
  ['toastmas', { label: 'Т-Банк', source: 'Т-Банк', url: 'https://t.me/s/tbank/10843' }],
  ['patrolkit', { label: 'Авито', source: 'AppleInsider', url: 'https://appleinsider.ru/tips-tricks/kak-skachat-novoe-prilozhenie-avito-na-iphone.html' }],
])

export const historicalLead = (name: string) => leads.get(name.trim().toLowerCase())
export const staffName = (a: CatalogApp) => a.staff_label || a.title || a.name
export const renamed = (a: CatalogApp) => staffName(a) !== a.name
export const needsReview = (a: CatalogApp) => !a.publisher_review && Boolean(
  releaseFor(a.store_id)?.check || a.staff_label?.includes('· проверить') ||
  (!a.staff_label && (historicalLead(a.name) || (hasPurchaseRecord(a) && !a.is_active)))
)

// Imported rows can be used for a single admin order independently of storefront visibility.
export const hasPurchaseRecord = (a: CatalogApp) =>
  a.account_id !== null && ((a.source === 'import' && a.in_history === true) || (a.source === 'archive' && a.in_history !== false))

export function storeLink(app: CatalogApp) {
  const release = releaseFor(app.store_id)
  if (release?.check || app.staff_label?.includes('· проверить') || (!release && historicalLead(app.name))) return null
  if (app.in_history === false || app.source === 'archive' || app.in_store !== true || !app.store_id || !Number.isSafeInteger(app.store_id) || app.store_id <= 0) return null
  return 'https://apps.apple.com/ru/app/id' + app.store_id
}

import { API_BASE_URL } from './config'

export type DownloadApp = { id: string; name: string; category: string; aliases: string }
export type Bundle = { id: string; name: string; app_ids: string[]; price: number; published: boolean; theme?: 'gold' | 'ocean' | 'lilac'; banner?: string | null }
export type Catalog = { apps: DownloadApp[]; bundles: Bundle[]; unit_price: number }
export type Promotion = { code: string; kind: 'percent' | 'rub'; value: number; enabled: boolean }
export type PromoQuote = { code: string; subtotal: number; discount: number; total: number }
export const promoPattern = /^[A-Za-zА-Яа-яЁё0-9_-]{3,32}$/
export type AdminCatalog = Catalog & { promos: Promotion[]; revision: number; partner_configured: boolean }
export const catalogUrl = API_BASE_URL + '/api/settings/app-bundles'
export const iconUrl = (id: string) => '/app-icons/appdostup/' + encodeURIComponent(id) + '.png'
export const money = (price: number) => price.toLocaleString('ru-RU') + '\u00a0₽'

function normalize(value: string) {
  return value.toLowerCase().replaceAll('ё', 'е').replace(/[^а-яa-z0-9]/g, '')
}

export function filterApps(apps: DownloadApp[], filter: string, query: string, alphabetical = false) {
  const term = normalize(query)
  const result = apps.filter(item => {
    if (filter !== 'Все' && item.category !== filter) return false
    return !term || [item.name, ...item.aliases.split(' ')].some(value => normalize(value).includes(term))
  })
  if (alphabetical) result.sort((a, b) => a.name.localeCompare(b.name, 'ru', { numeric: true }))
  return result
}

export function toggleId(ids: string[], id: string) {
  return ids.includes(id) ? ids.filter(i => i !== id) : [...ids, id]
}

export type Choice = { singles: string[]; packs: string[] }
export const emptyChoice: Choice = { singles: [], packs: [] }

export function itemsIn(catalog: Catalog, ids: string[]) {
  return catalog.apps.filter(app => ids.includes(app.id))
}

// An app is charged at most once. Adding a bundle absorbs any matching singles.
// Overlapping bundles must be removed explicitly before choosing another.
export function toggleBundle(catalog: Catalog, selection: Choice, bundle: Bundle): Choice {
  if (selection.packs.includes(bundle.id)) {
    return { ...selection, packs: selection.packs.filter(id => id !== bundle.id) }
  }
  if (!bundle.published || catalog.bundles.some(b => selection.packs.includes(b.id) &&
    b.app_ids.some(id => bundle.app_ids.includes(id)))) return selection
  return {
    singles: selection.singles.filter(id => !bundle.app_ids.includes(id)),
    packs: [...selection.packs, bundle.id],
  }
}

export function summarize(catalog: Catalog, selection: Choice) {
  const packs = catalog.bundles.filter(b => b.published && selection.packs.includes(b.id))
  const included = new Set(packs.flatMap(b => b.app_ids))
  const singles = itemsIn(catalog, selection.singles).filter(item => !included.has(item.id))
  const count = singles.length + included.size
  const total = singles.length * catalog.unit_price + packs.reduce((sum, pack) => sum + pack.price, 0)
  return { singles, packs, included, count, total, saved: count * catalog.unit_price - total }
}

export type Summary = ReturnType<typeof summarize>

// The draft is never a paid order. Future partner checkout must recalculate prices on the server.
export function prepareInquiry(catalog: Catalog, cart: Summary, quote?: PromoQuote | null) {
  const promo = quote?.subtotal === cart.total ? quote : null
  const lines = [
    ...cart.packs.map(b => '«' + b.name + '» (' + itemsIn(catalog, b.app_ids).map(a => a.name).join(', ') + ') — ' + money(b.price)),
    ...cart.singles.map(a => a.name + ' — ' + money(catalog.unit_price)),
  ]
  const text = ['Здравствуйте! Хочу установить приложения на iPhone.', ...lines,
    ...(promo ? ['Промокод ' + promo.code + ' · −' + money(promo.discount)] : []),
    'Итого ' + money(promo?.total ?? cart.total) + '. Подтвердите, пожалуйста, доступность.'].join('\n')
  return { text, href: 'https://t.me/takesmart_manager?text=' + encodeURIComponent(text) }
}

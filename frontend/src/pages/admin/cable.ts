import type { CatalogApp, InstallAccount } from '../../lib/installs'
import { hasPurchaseRecord } from './installSearch'

export function maskEmail(email: string) {
  const [name, domain] = email.split('@')
  return domain ? name.slice(0, 2) + '***@' + domain : email
}

type Job = { bundle_id: string; status: string; error?: string; progress?: string }
type Session = { id?: string; started?: string; apps: Job[]; status: string }
export type Mac = { id: string; name: string; online: boolean; is_active: boolean; last_seen_at: string; state: {
  apple?: { logged_in?: boolean; email?: string }
  device?: { udid?: string; name?: string; model?: string; paired?: boolean }
  busy?: boolean
  console?: { tools_missing?: string[]; purchases_loading?: boolean; simulate?: boolean; auto_logout?: boolean
    session?: Session; notice?: { message: string; t: number; tone: string }; installed?: Record<string,unknown> }
} }
export function matchesOwner(mac: Mac, account: InstallAccount) {
  return !!mac.state.apple?.logged_in && mac.state.apple.email?.toLowerCase() === maskEmail(account.apple_id).toLowerCase()
}
export function checkMac(mac: Mac | undefined, accounts: InstallAccount[], app: CatalogApp) {
  const owner = accounts.find(a=>a.id === app.account_id && a.is_active)
  if (!owner || !hasPurchaseRecord(app) || !Number.isSafeInteger(app.store_id) || Number(app.store_id) <= 0)
    return 'Обнови покупки и проверь ID приложения.'
  if (!mac?.online || !mac.is_active) return 'Открой помощник TakeSmart на рабочем Mac.'
  const { apple, device, busy, console: c } = mac.state
  if (!c || c.simulate) return 'Нужен Mac с рабочим помощником без режима имитации.'
  if (c.tools_missing?.length) return 'На Mac не хватает программ — ' + c.tools_missing.join(', ')
  if (!apple?.logged_in) return 'Войди в помощнике на Mac под ' + maskEmail(owner.apple_id) + '.'
  if (!matchesOwner(mac,owner)) return 'На Mac другой Apple ID. Выбери ' + maskEmail(owner.apple_id) + ' в помощнике.'
  if (accounts.some(a=>a.id !== owner.id && matchesOwner(mac,a))) return 'Два Apple ID совпадают по скрытому адресу. Уточни аккаунт на Mac.'
  if (busy || c.purchases_loading || c.session?.status === 'running') return 'Mac занят. Дождись окончания текущей операции.'
  if (!device?.udid || !device.paired) return 'Подключи iPhone к Mac кабелем, разблокируй и нажми «Доверять».'
  if (app.source === 'import' && c.installed?.[app.bundle_id]) return 'Это приложение уже есть на iPhone.'
  return ''
}
export function installRequest(app: CatalogApp) {
  if (!hasPurchaseRecord(app) || !Number.isSafeInteger(app.store_id) || Number(app.store_id) <= 0) throw new Error('Нет ID покупки')
  // Archive keys are internal placeholders. The station downloads by numeric ID.
  return {type:'install',payload:{apps:[{id:app.store_id,name:app.name,
    ...(app.source==='import' ? {bundle_id:app.bundle_id} : {})}]}}
}
export function jobFor(mac: Mac, app: CatalogApp, previous?: Session) {
  const current = mac.state.console?.session
  if (!current || (previous && current.started === previous.started && (!current.id || current.id === previous.id))) return
  const key = app.source === 'archive' ? 'id' + app.store_id : app.bundle_id
  return current.apps?.find(a=>a.bundle_id === key)
}
export function progressText(job: Job) {
  switch (job.status) {
    case 'installed': return 'Mac сообщил об установке. Проверь запуск на iPhone.'
    case 'failed': return job.error || 'Не удалось установить приложение. Проверь журнал на Mac.'
    case 'skipped': return 'Установка пропущена.'
    case 'not_owned': return 'Apple не подтвердила покупку. Проверь Apple ID на Mac и выбранный выпуск.'
    case 'installing': return 'Устанавливаем на iPhone…'
    case 'downloading': return 'Скачиваем с Apple… ' + (job.progress || '')
    default: return 'Mac принял запрос…'
  }
}

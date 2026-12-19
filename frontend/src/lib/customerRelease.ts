import type { OrderApp } from './installs'
import { releaseFor } from '../pages/admin/releaseGuide'
import { historicalLead } from '../pages/admin/installSearch'

type Alternative = {
  kind: 'publisher' | 'web' | 'office'
  label: string
  button: string
  url: string
  instruction: string
}

// These come from the publisher, never from a staff alias, receipt or customer input.
// They are alternatives to a delisted build and must not be counted as App Store downloads.
const alternatives = new Map<string,Alternative>([
  ['Т-Банк', {
    kind:'publisher', label:'Через Т-Банк', button:'Установка через Т-Банк',
    url:'https://www.tbank.ru/finance/blog/in-your-city/',
    instruction:'На iPhone с iOS 17 или новее откройте раздел для iPhone и нажмите «Перейти в личный кабинет». Банк предложит доступную версию.',
  }],
  ['MAX', {
    kind:'publisher', label:'Через MAX', button:'Страница загрузки MAX',
    url:'https://download.max.ru/',
    instruction:'Выберите «iPhone» на сайте MAX. Если доступен новый выпуск, следуйте подсказкам разработчика.',
  }],
  ['Альфа-Банк', {
    kind:'web', label:'Веб-версия', button:'Открыть Альфа-Онлайн',
    url:'https://alfabank.ru/everyday/online/alfaonline/',
    instruction:'На сайте банка нажмите «Войти в Альфа-Онлайн».',
  }],
  ['СберБанк Онлайн', {
    kind:'web', label:'Веб-версия', button:'СберБанк Онлайн в браузере',
    url:'https://www.sberbank.ru/ru/person/dist_services/inner_sbol',
    instruction:'Нажмите «Войти в СберБанк Онлайн» на сайте Сбера. Для установки приложения можно обратиться в офис банка.',
  }],
  ['Авито', {
    kind:'web', label:'Веб-версия', button:'Открыть Авито в браузере',
    url:'https://www.avito.ru/',
    instruction:'Откройте сайт Авито в Safari.',
  }],
  ['ВТБ Мои Инвестиции', {
    kind:'web', label:'Веб-версия', button:'Веб-версия у ВТБ',
    url:'https://www.vtb.ru/personal/investicii/vtb-moi-investicii/',
    instruction:'Выберите iOS на сайте ВТБ и откройте веб-версию «Мои Инвестиции».',
  }],
  ['Альфа-Бизнес', {
    kind:'office', label:'В отделении', button:'Установка в отделении',
    url:'https://alfabank.ru/sme/rko/abm/app/',
    instruction:'На сайте Альфа-Бизнеса выберите «Айфон» и посмотрите, где можно установить приложение.',
  }],
])

type ReleaseIdentity = Pick<OrderApp,'store_id'|'bundle_id'|'name'|'purchase_name'|'in_store'|'service'>
export function customerRelease(app: ReleaseIdentity) {
  const info = releaseFor(app.store_id)
  const original = app.purchase_name || app.name
  const checked = !!info?.check && info.service === app.service
  const review = !checked && !!(info?.check || (!info && historicalLead(original)))
  const service = !review && info?.service!==original ? info?.service : undefined
  const direct = app.in_store===true && !review && app.bundle_id && Number.isSafeInteger(app.store_id) && Number(app.store_id)>0
    ? 'https://apps.apple.com/ru/app/id'+app.store_id : null
  const alternative = !direct && !review && info ? alternatives.get(info.service) : undefined
  const method = direct ? 'App Store' : review ? 'Нужна проверка' : alternative?.label || 'Только история'
  return {info,original,review,direct,service,checked,alternative,method}
}

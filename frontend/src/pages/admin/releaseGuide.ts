// Exact historical Store IDs for staff research only. Never a licence or a download token.
type Release = { service: string; alias: string; icon: string; group: string; keywords: string; evidence?: string; check?: boolean; official?: string }
const sber = 'https://www.sberbank.ru/ru/person/dist_services/sberbank-online'
const tbank = 'https://www.tbank.ru/finance/blog/in-your-city/'
const alfa = 'https://alfabank.ru/apps/amobile/'
const business = 'https://alfabank.ru/business/'
const releases = new Map<number, Release>()
function add(id: number, service: string, alias: string, icon: string, group: string, keywords: string, official?: string, evidence?: string, check = false) {
  releases.set(id, { service, alias, icon, group, keywords, official, evidence, check })
}
const t = 'tinkoff тинькофф тиньков тбанк tbank'
add(455652438,'Т-Банк','','tbank','Банк',t,tbank)
add(6748913132,'Т-Банк','EasyCatch Sounder','tbank','Банк',t,tbank,'https://www.iphones.ru/iNotes/prilozhenie-t-banka-vernulos-v-app-store-teper-nazyvaetsya-easycatch-sounder-i-pozvolyaet-platit-iphone-na-terminalah')
add(6774629936,'Т-Банк','Toastmas','tbank','Банк',t,tbank,'https://t.me/s/tbank/10843')
add(492224193,'СберБанк Онлайн','','sber','Банк','Сбер Sber',sber)
add(6478108541,'СберБанк Онлайн','Умный Онлайн','sber','Банк','Сбер Sber Smart Online',sber,'https://digital.sber.ru/common/img/uploaded/files/pdf/rukovodstvo_polzovatelya_iphone.pdf#page=2')
add(353127685,'Альфа-Банк','','alfa','Банк','alfa alpha альфа',alfa)
add(6832936660,'Альфа-Банк','Арена · Шпионский детектив Arena','alfa','Банк','alfa alpha альфа',alfa,'https://leon-apple.ru/blog/apps/prilozhenie-alfa-bank-snova-poyavilos-v-app-store-pod-novym-nazvaniem-arena-rasskazyvaem-kak-najti/',true)
add(6740761952,'Альфа-Бизнес','Активный Бизнес','alfa','Бизнес','альфа банк alfa business',business,'https://okseven.ru/catalog/alefa-biznes-aktivny-biznes',true)
add(6819707864,'Альфа-Бизнес','Бизнес помощь','alfa','Бизнес','альфа банк alfa business',business,'https://finance.rambler.ru/business/57561097-alfa-bank-zapustil-v-app-store-novuyu-versiyu-prilozheniya-dlya-biznesa/amp/',true)
add(1183786286,'Т-Инвестиции','','tbank','Инвестиции','тинькофф инвестиции tinkoff','https://www.tbank.ru/invest/')
add(6473534105,'Т-Инвестиции','Календарь Инвестора','tbank','Инвестиции','тинькофф инвестиции tinkoff','https://www.tbank.ru/invest/','https://www.tbank.ru/invest/social/profile/Pulse_Official/4d1dad87-f98c-4cf3-b185-98ffbf4c37ef/')
add(1364026756,'ВТБ Мои Инвестиции','','vtb','Инвестиции','vtb','https://www.vtb.ru/')
add(6798219417,'Банк ДОМ.РФ','Room Assist','domrf','Банк','domrf дом рф','https://domrfbank.ru/','https://rebound.so/guides/bank-dom-rf',true)
add(1407713839,'СберKids','','sber','Детям','сберкидс sberkids',sber)
add(417281773,'Авито','','avito','Покупки','avito','https://www.avito.ru/')
add(6786287240,'Авито','Anero','avito','Покупки','avito анеро','https://www.avito.ru/','https://trashexpert.ru/mobile/apps/kak-skachat-avito-na-iphone',true)
add(6756371742,'АЗС Газпромнефть','Бак+Бонус','gpn','Транспорт','газпром нефть','https://www.gpnbonus.ru/','https://okseven.ru/catalog/azs-gazpromnefte-bak-bonus',true)
add(6812428354,'MAX','Yaqin Messenger','max','Связь','макс якин якуин','https://max.ru/','https://aif.ru/techno/apps/messendzher-max-snova-na-iphone-kak-skachat-i-chego-delat-ne-stoit',true)
add(1195015982,'РЖД Пассажирам','','rzd','Транспорт','rzd','https://www.rzd.ru/')
add(407804998,'Ozon','','ozon','Покупки','озон')
add(597880187,'Wildberries','','wb','Покупки','вб wb вайлдберриз')
add(686449807,'Telegram','','','Связь','телеграм')
add(564177498,'ВКонтакте','','vk','Связь','вк vk')
add(1054372220,'VK Музыка','','vk','Музыка','вк vk')
add(1438554015,'Привет Мир','','','Бонусы','мир сбп')
export function releaseNames() {
  return Array.from(releases.values(), ({service, alias, keywords, icon}) => ({service, alias, keywords, icon}))
}

export function releaseFor(id?: number | null) { return id ? releases.get(id) : undefined }
export function releaseSearch(id?: number | null) {
  const r = releaseFor(id)
  return r ? [r.service, r.alias, r.keywords].join(' ') : ''
}

export function serviceIcon(id?: number | null, label='') {
  const key = releaseFor(id)?.icon
  if (key==='gpn' || /газпром\s*нефть/i.test(label)) return '/app-icons/gpn.svg'
  if (key && ['alfa','avito','max','tbank','sber','vtb','domrf','rzd','wb','vk','ozon'].includes(key)) return '/app-icons/'+key+'.png'
  return null
}

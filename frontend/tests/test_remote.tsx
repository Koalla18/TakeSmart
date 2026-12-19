// Run from frontend with esbuild tests/test_remote.tsx --bundle --platform=node --jsx=automatic --loader:.css=empty --loader:.png=empty --outfile=/tmp/remote-test.cjs && node /tmp/remote-test.cjs
import type { ComponentProps } from 'react'
import type { CatalogApp, OrderApp, PublicOrder } from '../src/lib/installs'
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {renderToStaticMarkup as render} from 'react-dom/server'
import {ReleaseCard} from '../src/pages/ReleaseCard'
import {RemoteSteps} from '../src/pages/InstallOrderPage'
import {PurchaseDesk} from '../src/pages/admin/PurchaseDesk'
import {QrCode} from '../src/pages/admin/installsUi'
import {LabelSuggestions} from '../src/pages/admin/LabelSuggestions'
import {accepts,prepare,suggestLabels,labelIcon,storeId,searchDesk,deskSelection} from '../src/pages/admin/purchaseModel'
import {customerRelease} from '../src/lib/customerRelease'
import {serviceIcon} from '../src/pages/admin/releaseGuide'

const apps = [
  {key:'first',name:'Original',purchase_name:'Original',bundle_id:'a.b.c',store_id:12345678,in_store:true,status:'pending'},
  {key:'second',name:'Toastmas',purchase_name:'Toastmas',bundle_id:'',store_id:6774629936,in_store:false,status:'pending'},
  {key:'third',name:'Arena Spy Mystery Game',purchase_name:'Arena Spy Mystery Game',store_id:6832936660,in_store:false,bundle_id:'',status:'pending'},
]
const show = (step:number,status='active') => render(<RemoteSteps order={{status,apps,mode:'self',apple_id:'should-never-be-displayed',code:{requests:0,limit:1,retry_in:0}} as unknown as PublicOrder} step={step} token="test" installed={0} setStep={()=>{}} run={async()=>{}} busy={null} elapsed={0}/>)

test('remote guide keeps accounts private and shows different actions by release',()=>{
  assert.match(show(1,'ready'),/data-start/)
  assert.match(show(1),/Перейти к приложениям/)
  assert.match(show(1),/менять аккаунт Apple не нужно/)
  const picks=show(2)
  assert.match(picks,/apps.apple.com\/ru\/app\/id12345678/)
  assert.doesNotMatch(picks,/app\/id6774629936|app\/id6832936660/)
  assert.match(picks,/Не на этом iPhone/)
  assert.match(picks,/Сначала сверьте/)
  assert.equal((picks.match(/data-mark-app/g)||[]).length,3)
  assert.match(show(3),/завершить/)
  for (const page of [show(1,'ready'),show(1),picks,show(3)]) assert.doesNotMatch(page,/should-never-be-displayed|Через Mac|type="password"/)
})
test('never infer purchase or availability from a name',()=>{
  assert.equal(customerRelease({...apps[0],in_store:null} as unknown as OrderApp).direct,null)
  assert.equal(customerRelease({...apps[2],in_store:true,bundle_id:'a.b.c'} as unknown as OrderApp).direct,null)
  assert.equal(storeId('https://apps.apple.com/ru/app/test/id12345678?l=ru'),12345678)
  assert.equal(storeId('https://example.org/?id=12345678'),null)
  assert.equal(storeId('9007199254740992'),null)
  assert.equal(storeId('0'),null)
  assert.equal(prepare({...apps[0],source:'manual',account_id:'one'} as unknown as CatalogApp).missing,false)
})
test('tiles, QR, private catalogs, alias logos',()=>{
  for(const [id,key] of [[6832936660,'alfa'],[6812428354,'max'],[6756371742,'gpn'],[6786287240,'avito'],[6819707864,'alfa'],[6774629936,'tbank']] as const)
    assert.ok(serviceIcon(id)?.startsWith('/app-icons/'+key+'.'))
  const rows=apps.map(a=>({...a,id:a.key,account_id:'one',source:a.bundle_id?'import':'archive',in_history:true}))
  const html=render(<PurchaseDesk {...{rows:[...rows,{...rows[0],name:'not-for-this-account',account_id:'two'}],owner:'one'} as unknown as ComponentProps<typeof PurchaseDesk>}/>)
  assert.match(html,/Создать ссылку и QR/)
  assert.match(html,/Выбрать все/)
  assert.doesNotMatch(html,/В покупках/)
  assert.match(html,/rd-tile/)
  assert.match(html,/Альфа-Банк/)
  assert.doesNotMatch(html,/not-for-this-account|Через Mac/)
  const qr=render(<QrCode value="https://takesmart.ru/i/example-token"/>)
  assert.match(qr,/data-qr="https:\/\/takesmart.ru\/i\/example-token"/)
  assert.match(qr,/<path d="M/)
})


test('staff decisions are separate from picking and do not create a download link',()=>{
  const row = {...apps[2],id:'test',account_id:'one',source:'archive'} as unknown as CatalogApp
  const markup = (app: CatalogApp) => render(<PurchaseDesk {...{rows:[app],owner:'one'} as ComponentProps<typeof PurchaseDesk>}/>)
  const pending = prepare(row)
  assert.ok(accepts(pending,'На проверке'))
  assert.match(markup(row),/<button class="rd-review"[^>]*>Проверить<\/button>/)
  assert.doesNotMatch(markup(row),/Сверить с издателем/)
  const decision = {status:'confirmed' as const, at:'2026-01-01T12:00:00Z', by:'staff', label:pending.name}
  const checked = {...row,publisher_review:decision}
  assert.equal(prepare(checked).link,null)
  assert.ok(!accepts(prepare(checked),'На проверке'))
  assert.match(markup(checked),/Сверено/)
  assert.ok(prepare({...checked,staff_label:'Другая подпись'}).review)
  const hidden = {...row,publisher_review:{...decision,status:'hidden' as const}}
  assert.ok(accepts(prepare(hidden),'Скрытые'))
  for(const tab of ['Все приложения','Банки','Восстановление','На проверке'] as const)
    assert.ok(!accepts(prepare(hidden),tab))
  assert.doesNotMatch(markup(hidden),/rd-tile/)
  assert.ok(accepts(prepare({...hidden,publisher_review:null}),'На проверке'))
})

test('group and rank consumer apps ahead of job and partner apps',()=>{
  const data:[[number,string],...[number,string][]]=[[1,'Вкусно — и точка'],[1499529976,'WB Job'],[1054372220,'VK Музыка'],[6498711171,'Ozon Job'],[564177498,'VK: social network'],[597880187,'WILDBERRIES'],[407804998,'OZON: товары'],[6812428354,'Yaqin Messenger']]
  const rows=data.map(([store_id,name])=>prepare({id:String(store_id),store_id,name,bundle_id:'',source:'archive',account_id:'one'} as CatalogApp))
  for(const [key, id] of [['вк',564177498],['вб',597880187],['озон',407804998],['vk',564177498],['wb',597880187],['ozon',407804998],['макс',6812428354]] as const){
    assert.equal(searchDesk(rows,key,'Основные сверху',new Set())[0].app.store_id,id)
  }
  assert.ok(!searchDesk(rows,'вк','Основные сверху',new Set()).some(x=>x.app.store_id===1))
  assert.deepEqual(rows.filter(x=>accepts(x,'Маркетплейсы')).map(x=>x.app.store_id),[597880187,407804998])
  assert.equal(rows.filter(x=>accepts(x,'Мессенджеры')).length,1)
  assert.equal(rows.filter(x=>accepts(x,'Соцсети')).length,1)
  assert.equal(searchDesk(rows,'','Выбранные сверху',new Set(['407804998']))[0].app.store_id,407804998)
  assert.equal(deskSelection(rows).length,data.length)
})
test('confirmed releases keep the exact title and manual recovery when no listing exists',()=>{
  const app={...apps[2],service:'Альфа-Банк'} as unknown as OrderApp
  const release=customerRelease(app)
  assert.equal(release.service,'Альфа-Банк')
  assert.equal(release.original,apps[2].name)
  assert.equal(release.direct,null)
  assert.equal(customerRelease({...app,service:'Wrong'}).review,true)
  assert.match(show(3),/Как выйти из App Store/)
  assert.doesNotMatch(show(3),/Настройки|Контент и покупки/)
  assert.match(show(1),/Где найти профиль/)
  assert.match(show(2),/Не на этом iPad/)
  assert.match(show(2),/Скопировать «Original»/)
  for(const page of [show(1),show(2),show(3)]) assert.doesNotMatch(page,/apps\.apple\.com\/account|itms-apps:|finance-app\.itunes|href="[^"]+\/app\/id\d+" target="_blank"/)
})

test('marketplaces exclude food and warehouse apps, banks exclude exchanges',()=>{
  for (const [name,tab] of [['Dodo Pizza Delivery','Еда и доставка'],['Drinkit — order your coffee','Еда и доставка'],['Скан-приёмка','Работа'],['Bybit: Crypto & Stocks Trading','Финансы'],['Альфа-Бизнес','Банки'],['Google Meet','Сервисы']] as const) {
    const x=prepare({name,bundle_id:'',account_id:'one',source:'archive',is_bank:name.startsWith('Bybit')} as CatalogApp)
    assert.ok(accepts(x,tab))
    assert.ok(!accepts(x,'Маркетплейсы'))
    assert.equal(accepts(x,'Банки'),tab==='Банки')
  }
})

test('QR identifies recorded releases only, with live staff support but no credentials',()=>{
  const renderGuide=(status:string,waiting:boolean,requests:number,source:string|null='archive')=>{
    const order={status,number:321,mode:'self',apps:[{...apps[2],history_source:source},apps[0]],
      apple_id:'hidden@example.org',history_account_hint:'sh***@example.org',
      code:{requests,waiting,limit:3,retry_in:0,value:'secret-value'}} as unknown as PublicOrder
    return render(<RemoteSteps order={order} step={1} token="token" setStep={()=>{}} busy={null} run={async()=>{}} elapsed={0} installed={0}/>)
  }
  const active=renderGuide('active',false,0)
  assert.ok(active.includes('sh***@example.org') && active.includes('Arena Spy Mystery Game'))
  assert.match(active,/Позвать сотрудника/)
  assert.doesNotMatch(active,/hidden@example|secret-value|type="password"/)
  assert.ok(!renderGuide('ready',false,0).includes('sh***'))
  assert.ok(!renderGuide('active',false,0,null).includes('sh***'))
  const waiting=renderGuide('active',true,1)
  assert.match(waiting,/Ждём ответа сотрудника/)
  assert.doesNotMatch(waiting,/data-request-help|secret-value/)
  assert.match(renderGuide('active',false,1),/Сотрудник принял запрос/)
  const downloads=show(2)
  assert.equal((downloads.match(/Как скачать повторно/g)||[]).length,2)
  assert.equal((downloads.match(/Скачать в App Store/g)||[]).length,1)
  assert.doesNotMatch(downloads,/\.ipa["?]/)
})

test('staff suggestions match Alfa products and aliases but do not replace release IDs',()=>{
  for(const value of ['альфа','АльФа','alfa']){
    const names=suggestLabels(value).map(row=>row.name)
    assert.deepEqual(names.slice(0,2),['Альфа-Банк','Альфа-Бизнес'])
    assert.equal(new Set(names).size,names.length)
  }
  assert.equal(suggestLabels('вб')[0].name,'Wildberries')
  assert.equal(suggestLabels('Arena')[0].name,'Альфа-Банк')
  assert.equal(suggestLabels('',6819707864)[0].name,'Альфа-Бизнес')
  assert.deepEqual(suggestLabels(''),[])
  assert.equal(labelIcon('неизвестная программа'),null)
  const html=render(<LabelSuggestions value="альфа" choose={()=>{}}/>)
  assert.match(html,/Альфа-Бизнес/)
  assert.ok((html.match(/app-icons\/alfa.png/g)||[]).length>=2)
  const app={...apps[0],staff_label:'Альфа-Бизнес',source:'manual',icon_url:'https://example.org/original.png'} as unknown as CatalogApp
  const view=prepare(app)
  assert.equal(view.view.icon,'/app-icons/alfa.png')
  assert.ok(view.bank)
  assert.equal(view.app.name,'Original')
  assert.equal( customerRelease({...apps[0],staff_label:'Альфа-Бизнес'} as unknown as OrderApp).service,undefined)
})

test('active QR step two offers the publisher and retains the exact historic purchase',()=>{
  const html=show(2)
  assert.match(html,/Установка через Т-Банк/)
  assert.match(html,/href="https:\/\/www.tbank.ru\/finance\/blog\/in-your-city\//)
  assert.match(html,/Скопировать «Toastmas»/)
  assert.doesNotMatch(html,/Открыть Альфа-Онлайн|\.ipa["?]|itms-services|type="password"/)
  const installed=render(<ReleaseCard app={{...apps[1],status:'installed'} as OrderApp}/>)
  assert.doesNotMatch(installed,/<a |Как скачать повторно/)
})
test('approved staff preview independently matches client actions without creating an order',()=>{
  const cases = [
    [6832936660,'Альфа-Банк','web','alfabank.ru'],
    [6478108541,'СберБанк Онлайн','web','www.sberbank.ru'],
    [6819707864,'Альфа-Бизнес','office','alfabank.ru'],
    [6812428354,'MAX','publisher','download.max.ru'],
    [6774629936,'Т-Банк','publisher','www.tbank.ru'],
    [6786287240,'Авито','web','www.avito.ru'],
    [1364026756,'ВТБ Мои Инвестиции','web','www.vtb.ru'],
  ] as const
  for(const [store_id,label,kind,host] of cases){
    const raw={store_id,name:'Historic',id:'old',source:'archive',bundle_id:'archive:old',account_id:'a',in_store:true,staff_note:'PRIVATE',staff_label:label,
      publisher_review:{status:'confirmed',at:'v1',label}} as CatalogApp
    const item=prepare(raw)
    const {service}=deskSelection([item])[0]
    assert.equal(item.link,null)
    assert.equal(item.route.alternative?.kind,kind)
    assert.equal(new URL(item.route.alternative!.url).hostname,host)
    assert.equal(customerRelease({store_id,name:raw.name,bundle_id:'',service,in_store:false}).method,item.route.method)
    const card=render(<ReleaseCard app={item.preview}/>)
    assert.ok(card.includes('href="https://'+host+'/'))
    assert.ok(card.includes('Скопировать «Historic»'))
    assert.doesNotMatch(card,/href="https:\/\/apps.apple.com|PRIVATE|data-mark-app|data-start|password|\.ipa["?]/)
    if(kind==='web') assert.match(card,/ярлык веб-версии/)
  }
})
test('staff labels and arbitrary names do not turn unrelated or unconfirmed apps into bank links',()=>{
  const unrelated=prepare({id:'test',account_id:'a',store_id:11111,name:'Альфа-Банк',staff_label:'Альфа-Банк',source:'archive',bundle_id:''} as CatalogApp)
  assert.equal(unrelated.route.method,'Только история')
  assert.equal(unrelated.route.alternative,undefined)
  assert.equal(customerRelease({...apps[2],service:'Альфа-Бизнес'}).alternative,undefined)
  const live=customerRelease({...apps[0],name:'Ozon',store_id:407804998})
  assert.equal(live.method,'App Store')
  assert.equal(live.direct,'https://apps.apple.com/ru/app/id407804998')
  assert.equal(live.alternative,undefined)
  const liveBank=customerRelease({...apps[0],store_id:353127685})
  assert.ok(liveBank.direct)
  assert.equal(liveBank.alternative,undefined)
})
test('all publisher links skip forced App Store sign-in, direct-only QR keeps native instructions',()=>{
  const start=(a:OrderApp,status:string)=>render(<RemoteSteps order={{status,mode:'self',apps:[a],code:{requests:0,limit:1,retry_in:0}} as PublicOrder} step={1} token="test" installed={0} setStep={()=>{}} run={async()=>{}} busy={null} elapsed={0}/>)
  assert.match(start(apps[1] as OrderApp,'ready'),/Перейти к приложениям/)
  assert.match(start(apps[0] as OrderApp,'active'),/Я вошёл в App Store/)
})

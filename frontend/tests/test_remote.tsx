// Run from frontend with esbuild tests/test_remote.tsx --bundle --platform=node --jsx=automatic --loader:.css=empty --loader:.png=empty --outfile=/tmp/remote-test.cjs && node /tmp/remote-test.cjs
import type { ComponentProps } from 'react'
import type { CatalogApp, OrderApp, PublicOrder } from '../src/lib/installs'
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {renderToStaticMarkup as render} from 'react-dom/server'
import {RemoteSteps} from '../src/pages/InstallOrderPage'
import {PurchaseDesk} from '../src/pages/admin/PurchaseDesk'
import {QrCode} from '../src/pages/admin/installsUi'
import {accepts,prepare,storeId} from '../src/pages/admin/purchaseModel'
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
  assert.match(show(1),/Я вошёл в App Store/)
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
  assert.match(html,/Ссылка и QR/)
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

import type { OrderApp } from './installs'
import { releaseFor } from '../pages/admin/releaseGuide'
import { historicalLead } from '../pages/admin/installSearch'

export function customerRelease(app: OrderApp) {
  const info = releaseFor(app.store_id)
  const original = app.purchase_name || app.name
  const checked = !!info?.check && info.service === app.service
  const review = !checked && !!(info?.check || (!info && historicalLead(original)))
  const service = !review && info?.service!==original ? info?.service : undefined
  const direct = app.in_store===true && !review && app.bundle_id && Number.isSafeInteger(app.store_id) && Number(app.store_id)>0
    ? 'https://apps.apple.com/ru/app/id'+app.store_id : null
  return {info,original,review,direct,service,checked}
}

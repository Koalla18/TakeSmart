import { iconUrl, type Bundle } from '../lib/appDownloads'
import { designs } from '../lib/bundleArtwork'

export function BundleCover({ pack }: { pack: Bundle }) {
  if (pack.banner) return <img className="aspect-[12/5] w-full rounded-2xl object-cover" src={pack.banner} alt="" />
  const ids = pack.app_ids.slice(0, 4)
  return <div className="relative isolate flex aspect-[12/5] items-center justify-center overflow-hidden rounded-2xl"
    aria-hidden="true" style={{ background: designs[pack.theme || 'gold'].background }}>
    <div className="absolute -z-10 aspect-square w-[68%] rounded-full border border-white/50 bg-white/15 shadow-[0_0_0_50px_#ffffff25,0_0_0_100px_#ffffff20]" />
    {ids.length ? ids.map((id, i) => <img key={id} alt="" src={iconUrl(id)}
      className="w-[21%] rounded-[23%] shadow-xl first:ml-0"
      style={{ transform: 'rotate(' + (i - (ids.length - 1) / 2) * 9 + 'deg)', marginLeft: i ? '-1.6%' : 0 }} />)
      : <span className="text-2xl font-extrabold tracking-tight text-gray-950">TakeSmart</span>}
    {pack.app_ids.length > 4 && <b className="absolute bottom-3 right-4 rounded-full bg-black/75 px-3 py-1 text-sm text-white">+{pack.app_ids.length - 4}</b>}
  </div>
}

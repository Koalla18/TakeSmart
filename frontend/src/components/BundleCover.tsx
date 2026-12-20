import { iconUrl, type Bundle } from '../lib/appDownloads'
import { designs } from '../lib/bundleArtwork'

export function BundleCover({ pack }: { pack: Bundle }) {
  if (pack.banner) return <img className="aspect-[12/5] w-full rounded-2xl object-cover" src={pack.banner} alt="" />
  const ids = pack.app_ids.slice(0, 4)
  return <div className="relative isolate flex aspect-[12/5] items-center justify-center overflow-hidden rounded-2xl"
    aria-hidden="true" style={{ background: designs[pack.theme || 'gold'].background }}>
    <div className="absolute -z-10 aspect-square top-[18%] w-[70%] rounded-full border border-white/50 bg-white/15 shadow-[0_0_0_36px_#ffffff25,0_0_0_72px_#ffffff20]" />
    <div className="absolute -z-10 bottom-[9%] h-[12%] w-2/3 rounded-[50%] bg-indigo-950/25 blur-xl" />
    {ids.length ? ids.map((id, i) => {
      const offset = i - (ids.length - 1) / 2
      return <div key={id} className="relative rounded-[24%] bg-white shadow-[0_3px_0_#fff9,0_10px_18px_#20153540]"
        style={{ width: ids.length > 3 ? '19%' : '23%', transform: `translateY(${Math.abs(offset) * 9 - 7}%) rotate(${offset * 10}deg)`,
          zIndex: Math.round(4 - Math.abs(offset) * 2), marginLeft: i ? '-1.4%' : 0 }}>
        <img className="aspect-square w-full rounded-[inherit]" src={iconUrl(id)} alt="" />
        <div className="absolute inset-0 rounded-[inherit] shadow-[inset_0_2px_3px_#ffffff99,inset_0_-3px_5px_#15122c26]" />
      </div>
    })
      : <span className="text-2xl font-extrabold tracking-tight text-gray-950">TakeSmart</span>}
    {pack.app_ids.length > 4 && <b className="absolute z-10 bottom-3 right-4 rounded-full bg-black/75 px-3 py-1 text-sm text-white">+{pack.app_ids.length - 4}</b>}
  </div>
}

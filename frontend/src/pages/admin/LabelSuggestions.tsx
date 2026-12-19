import { resolveApp } from '../../lib/appCatalog'
import { AppIcon } from './installsUi'
import { suggestLabels } from './purchaseModel'

type Props = { value:string; storeId?:number|null; choose:(name:string)=>void; disabled?:boolean }
export function LabelSuggestions({value,storeId,choose,disabled}:Props) {
  const choices = suggestLabels(value,storeId)
  if (!choices.length) return null
  return <div role="group" aria-label="Подсказки для названия" className="flex flex-wrap gap-2">
    {choices.map(({name,icon})=>{
      const selected = value.trim()===name
      return <button key={name} type="button" aria-pressed={selected} disabled={disabled}
        onClick={()=>choose(name)}
        className={'inline-flex min-h-11 items-center gap-2 rounded-xl border px-3 py-2 text-sm font-medium '+
          (selected?'border-yellow-400/50 bg-yellow-400/10 text-yellow-300':'border-white/10 bg-white/5 text-white hover:bg-white/10')}>
        <AppIcon app={resolveApp({name,bundle_id:'',icon})} size={26}/>
        {name}{selected && ' ✓'}
      </button>
    })}
  </div>
}

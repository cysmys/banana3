import { useLayoutEffect, useState, type CSSProperties } from 'react'
import { assetUrl, retryLocalImage, type Asset } from './workspaceApi'

const MAX_PREVIEWS = 4
const MAX_DECODED_BYTES = 128 * 1024 * 1024

interface Preview {
  asset: Asset
  lastViewed: number
  attempt: number
  failed: boolean
}

function retainPreview(entries: Preview[], asset: Asset): Preview[] {
  const lastViewed = Math.max(0, ...entries.map(entry => entry.lastViewed)) + 1
  const existing = entries.find(entry => entry.asset.id === asset.id)
  const current = { asset, lastViewed, attempt: (existing?.attempt ?? 0) + Number(existing?.failed ?? false), failed: false }
  const next = existing
    ? entries.map(entry => entry.asset.id === asset.id ? current : entry)
    : [...entries, current]
  const kept = new Set([asset.id])
  let bytes = asset.width * asset.height * 4
  for (const entry of [...entries].sort((a, b) => b.lastViewed - a.lastViewed)) {
    if (kept.size >= MAX_PREVIEWS) break
    if (entry.failed || entry.asset.id === asset.id) continue
    const size = entry.asset.width * entry.asset.height * 4
    if (bytes + size > MAX_DECODED_BYTES) continue
    bytes += size
    kept.add(entry.asset.id)
  }
  // Keep DOM order stable so hiding or showing an already-loaded image never replaces its element.
  return next.filter(entry => kept.has(entry.asset.id))
}

export function CanvasPreviews({ asset, style }: { asset: Asset | null; style?: CSSProperties }) {
  const [entries, setEntries] = useState<Preview[]>([])
  useLayoutEffect(() => {
    if (asset) setEntries(current => retainPreview(current, asset))
  }, [asset])
  const active = entries.find(entry => entry.asset.id === asset?.id)
  return <>
    {entries.map(entry => {
      const visible = entry === active && !entry.failed
      return <img key={`${entry.asset.id}:${entry.attempt}`}
        className={visible ? 'canvas-image' : undefined} hidden={!visible}
        src={assetUrl(entry.asset.id)} alt={visible ? '当前画布图片' : ''}
        style={visible ? style : undefined} draggable={false} decoding="async"
        onError={event => {
          if (retryLocalImage(event)) return
          setEntries(current => current.map(item => item.asset.id === entry.asset.id && item.attempt === entry.attempt
            ? { ...item, failed: true } : item))
        }} />
    })}
    {asset && active?.failed && <div className="canvas-empty">
      <p>图片加载失败。</p><button className="secondary" onClick={() => setEntries(current => retainPreview(current, asset))}>重新加载</button>
    </div>}
  </>
}

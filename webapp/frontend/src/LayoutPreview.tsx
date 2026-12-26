import { useEffect, useRef, useState } from 'react'

export interface PreviewData {
  images: { title: string; url: string }[]
  labels: string[]
}

export function LayoutPreview({ data, close, send, disabled }: {
  data: PreviewData; close: () => void; send: () => void; disabled: boolean
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [selected, setSelected] = useState(0)
  useEffect(() => {
    const element = dialog.current!
    element.showModal()
    return () => element.close()
  }, [])
  return <dialog ref={dialog} className="layout-preview" aria-label="发送预览" aria-modal="true"
    onCancel={event => { event.preventDefault(); close() }}>
    <header><h2>发送预览</h2><button className="secondary" onClick={close}>返回编辑</button></header>
    <nav>{data.images.map((image, index) => <button key={index} className="secondary"
      aria-pressed={selected === index} onClick={() => setSelected(index)}>{image.title}</button>)}</nav>
    <img src={data.images[selected].url} alt={data.images[selected].title} />
    <div className="layout-labels">{data.labels.map((label, index) => <div key={index}>{label}</div>)}</div>
    <footer><button className="generate" disabled={disabled} onClick={send}>开始渲染</button></footer>
  </dialog>
}

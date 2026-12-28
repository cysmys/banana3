import { useRef } from 'react'
import { project, resizeBox, sides, type Box, type Design, type Side } from './box'
import { retryLocalImage, thumbnailUrl } from './workspaceApi'

interface Props {
  box: Box
  index: number
  side: Side
  width: number
  height: number
  select: (side: Side) => void
  change: (box: Box, commit: boolean) => void
  upload: (file: File) => void
  remove: () => void
  close: () => void
}

export function BoxPanel({ box, index, side, width, height, select, change, upload, remove, close }: Props) {
  const file = useRef<HTMLInputElement>(null)
  const design = box.faces[side] ?? { name: '', description: '' }
  const visible = project(box, width, height).map(face => face.side)
  const w = box.xmax - box.xmin, h = box.ymax - box.ymin
  function edit(patch: Partial<Design>) {
    change({ ...box, faces: { ...box.faces, [side]: { ...design, ...patch } } }, true)
  }
  function slider(title: string, value: number, update: (value: number) => Box, rotate = false) {
    const amount = Math.round(value * (rotate ? 1 : 100))
    return <label className="box-slider">{title}
      <input type="range" aria-label={title} min={rotate ? -180 : 1} max={rotate ? 180 : 100}
        value={amount} onChange={event => change(update(Number(event.target.value) / (rotate ? 1 : 100)), false)}
        onPointerUp={() => change(box, true)} onKeyUp={() => change(box, true)} onBlur={() => change(box, true)} />
      <output>{amount}{rotate ? '°' : '%'}</output></label>
  }

  return <section className={box.xmin + box.xmax > 1 ? 'annotation-editor box-panel panel-left' : 'annotation-editor box-panel'} aria-label="立方体属性">
    <header><strong>立方体 {index + 1}</strong></header>
    <small>拖动 ↗ 等比缩放，左右拖动 ↻ 旋转</small>
    <input key={'box:' + box.name} aria-label="立方体名称" placeholder="物品名称，例如衣柜" maxLength={80}
      defaultValue={box.name} onBlur={event => change({ ...box, name: event.target.value.trim() }, true)} />
    {slider('宽度', w, value => resizeBox(box, value, h))}
    {slider('高度', h, value => resizeBox(box, w, value))}
    {slider('进深', box.depth, depth => ({ ...box, depth }))}
    {slider('旋转', box.yaw, yaw => ({ ...box, yaw }), true)}
    {!box.room && slider('视平线', box.horizon, horizon => ({ ...box, horizon }))}
    <div className="box-faces">{sides.map(key =>
      <button key={key} className="secondary" aria-pressed={key === side} onClick={() => select(key)}>
        {key}{box.faces[key] && ' ·'}</button>)}</div>
    {!visible.includes(side) && <small>当前机位看不到此面，要求将作为结构参考。</small>}
    <input key={'name:' + side + design.name} aria-label="面名称" placeholder="面名称，例如柜门" defaultValue={design.name}
      maxLength={80} onBlur={event => { if (event.target.value !== design.name) edit({ name: event.target.value }) }} />
    <textarea key={'description:' + side + design.description} aria-label="面提示词" placeholder={side + '的材质、颜色和设计要求'}
      defaultValue={design.description} maxLength={1000}
      onBlur={event => { if (event.target.value !== design.description) edit({ description: event.target.value }) }} />
    {design.reference_asset_id && <img className="annotation-reference-preview" alt={side + '参考图'}
      src={thumbnailUrl(design.reference_asset_id)} onError={retryLocalImage} />}
    <input hidden ref={file} type="file" accept="image/jpeg,image/png,image/webp" onChange={event => {
      const image = event.target.files?.[0]
      event.target.value = ''
      if (image) upload(image)
    }} />
    <div className="actions">
      <button className="secondary" onClick={() => file.current?.click()}>{design.reference_asset_id ? '更换' : '上传'}此面参考图</button>
      {design.reference_asset_id && <button className="secondary" onClick={() => edit({ reference_asset_id: null })}>移除</button>}
      <div className="box-actions">
        <button type="button" className="box-delete" onClick={remove}>删除立方体</button>
        <button type="button" className="box-save" onClick={close}>保存</button>
      </div>
    </div>
  </section>
}

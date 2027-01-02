import { apiRequest } from './api'
import type { SyntheticEvent } from 'react'
import type { Annotation } from './editor'

export type Mode = 'text_to_image' | 'image_to_image' | 'inpaint' | 'upscale'
export interface CameraView { direction: '左侧' | '右侧'; angle: number; subject?: string }
export interface Region { name: string; description: string; xmin: number; ymin: number; xmax: number; ymax: number }
export type JobStatus = 'queued' | 'running' | 'succeeded' | 'failed' | 'timed_out'
export interface Asset {
  unread?: boolean
  id: string
  kind: 'upload' | 'mask' | 'result'
  width: number
  height: number
  size_bytes: number
  created_at: number
  media_type?: 'image/png' | 'image/jpeg' | 'image/webp'
}
export interface Job {
  prompt?: string
  id: string
  mode: Mode | 'analyze'
  status: JobStatus
  created_at: number
  started_at: number | null
  finished_at: number | null
  error_code: string | null
  source_asset_id?: string | null
  source_asset?: Asset | null
  results: Asset[]
  analysis?: Region[] | null
  annotations?: Annotation[]
  reference_asset_id?: string | null
  camera_view?: CameraView | null
}
export interface JobInput {
  mode: Mode | 'analyze'
  prompt: string
  aspect_ratio: string
  resolution: string
  source_asset_id?: string
  mask_asset_id?: string
  annotations?: Annotation[]
  persist_annotations?: boolean
  reference_asset_id?: string
  prompt_style_name?: string
  prompt_style_prompt?: string
  style_name?: string
  style_prompt?: string
  camera_view?: CameraView
}
export const modeLabels: Record<Mode | 'analyze', string> = {
  text_to_image: '文生图', image_to_image: '图片编辑', inpaint: '局部修图', upscale: '画质放大', analyze: '画面分析',
}
export const statusLabels: Record<JobStatus, string> = {
  queued: '排队中', running: '生成中', succeeded: '已完成', failed: '失败', timed_out: '已超时',
}
export const isActive = (job: Job) => job.status === 'queued' || job.status === 'running'
export const assetUrl = (id: string) => `/api/assets/${encodeURIComponent(id)}/content`
export const assetDownloadUrl = (id: string) => `${assetUrl(id)}?download=true`
export function assetFilename(asset: Asset) {
  const extension = asset.media_type === 'image/webp' ? 'webp' : asset.media_type === 'image/jpeg' ? 'jpg' : 'png'
  return `${asset.id}.${extension}`
}
export const thumbnailUrl = (id: string) => `/api/assets/${encodeURIComponent(id)}/thumbnail`
export function retryLocalImage(event: SyntheticEvent<HTMLImageElement>) {
  const img = event.currentTarget
  const url = new URL(img.src)
  if (url.origin !== window.location.origin || !url.pathname.startsWith('/api/assets/') || url.searchParams.has('local')) return false
  url.searchParams.set('local', 'true')
  img.src = url.href
  return true
}
export const uploadAsset = async (file: File, kind: 'upload' | 'mask', csrf: string) =>
  (await apiRequest<{ asset: Asset }>(`/assets?kind=${kind}`, { method: 'POST', file, csrf })).asset
export const submitJob = async (body: JobInput, csrf: string, idempotencyKey: string) =>
  (await apiRequest<{ job: Job }>('/jobs', { method: 'POST', body, csrf, idempotencyKey })).job
export const getJobs = async (active = false, activity = false) =>
  (await apiRequest<{ jobs: Job[] }>(`/jobs?limit=${active ? 100 : 40}&active=${active}`, { authenticated: true, activity })).jobs
export const lookupJob = async (key: string) =>
  (await apiRequest<{ job: Job }>(`/job-requests/${encodeURIComponent(key)}`, { authenticated: true })).job

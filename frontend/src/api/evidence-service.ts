/** 验签证据归档接口：证据包导出、更正、恢复、审计签收与依据回查。 */
import { request } from './client'

export type EligibleResult = {
  id: number
  结果编号: string
  确认编号: string
  签名值: string
  签名时间: string
  验签状态: string
  负责人: string
  来源: string
}

export type ManifestEntry = EligibleResult & {
  序号: number
  别名: string
  结果id: number
  写入状态: string
}

export type ChangeRecord = {
  更正编号: string
  别名: string
  结果编号: string
  字段: string
  原值: string
  新值: string
  去向: string
  转入清册?: string | null
}

export type ArchiveView = {
  id: number
  交付号: string
  审计号: string | null
  状态: string
  清册编号: string
  条目数: number
  写入数: number
  条目: ManifestEntry[]
  实际改动: ChangeRecord[]
  更正数: number
  后续更正: ChangeRecord[]
  封册时间: string | null
  签收: {
    审计号: string
    时间: string
    结论: string
    原文件: { filename: string; sha256: string }
    结论快照: ManifestEntry[]
  } | null
  签收结论: ManifestEntry[] | null
  中断原因: string | null
  原文件: { filename: string; media_type: string; sha256: string } | null
  历史清册: { 清册编号: string; 状态: string; 封册时间: string | null; 签收审计号: string | null }[]
}

export type DeliveryTodo = {
  交付号: string
  审计号: string | null
  状态: string
  清册编号: string
  待办: string
  更新时间: string
}

export type AuditBasis = {
  审计号: string
  清册编号: string
  旧清册编号: string
  历次清册编号: string[]
  旧依据: {
    交付号: string
    清册编号: string
    状态: string
    条目: ManifestEntry[]
    更正依据: ChangeRecord[]
  }
  旧R2依据: { 清册编号: string; 条目: ManifestEntry[]; 更正: ChangeRecord[] }
  R2依据: ChangeRecord[]
  最新R2依据: ChangeRecord[]
  签收结论: ManifestEntry[] | null
}

export type SignOffResult = {
  交付号: string
  清册编号: string
  状态: string
  审计号: string
  签收: ArchiveView['签收']
  两次办理依据: {
    原版交付: { 交付号: string; 清册编号: string; 条目: ManifestEntry[]; 实际改动: ChangeRecord[]; 后续更正: ChangeRecord[] }
    更正办理: ChangeRecord[]
    R2依据: ChangeRecord[]
  }
  交付待办: DeliveryTodo | null
}

async function readJson<T>(response: Response, fallback: string): Promise<T> {
  const payload = await response.json().catch(() => null)
  if (!response.ok) {
    throw new Error((payload as { detail?: string } | null)?.detail ?? fallback)
  }
  return payload as T
}

export async function listEligible(): Promise<EligibleResult[]> {
  const response = await request('/api/evidence/eligible')
  const payload = await readJson<{ items: EligibleResult[] }>(response, '可选结果读取失败')
  return payload.items
}

export async function listArchives(keyword = ''): Promise<ArchiveView[]> {
  const query = keyword ? `?keyword=${encodeURIComponent(keyword)}` : ''
  const response = await request(`/api/evidence${query}`)
  const payload = await readJson<{ items: ArchiveView[] }>(response, '归档列表读取失败')
  return payload.items
}

export async function listDeliveries(): Promise<DeliveryTodo[]> {
  const response = await request('/api/evidence/deliveries')
  const payload = await readJson<{ items: DeliveryTodo[] }>(response, '交付待办读取失败')
  return payload.items
}

export async function exportEvidence(
  resultIds: number[],
  auditNo?: string,
): Promise<ArchiveView> {
  const response = await request('/api/evidence/export', {
    method: 'POST',
    body: JSON.stringify({ result_ids: resultIds, audit_no: auditNo || null }),
  })
  return readJson<ArchiveView>(response, '证据归档导出失败')
}

export async function sealArchive(deliveryNo: string): Promise<ArchiveView> {
  const response = await request(`/api/evidence/${deliveryNo}/seal`, { method: 'POST' })
  return readJson<ArchiveView>(response, '封册失败')
}

export async function restoreArchive(deliveryNo: string): Promise<ArchiveView> {
  const response = await request(`/api/evidence/${deliveryNo}/restore`, {
    method: 'POST',
    body: JSON.stringify({}),
  })
  return readJson<ArchiveView>(response, '恢复导出失败')
}

export async function addCorrection(
  deliveryNo: string,
  correction: { result_id: number; field: string; new_value: string; disposition: string },
): Promise<ArchiveView> {
  const response = await request(`/api/evidence/${deliveryNo}/corrections`, {
    method: 'POST',
    body: JSON.stringify({ ...correction, confirmed: true }),
  })
  return readJson<ArchiveView>(response, '更正登记失败')
}

export async function signOff(deliveryNo: string, auditNo: string): Promise<SignOffResult> {
  const response = await request(`/api/evidence/${deliveryNo}/sign-off`, {
    method: 'POST',
    body: JSON.stringify({ audit_no: auditNo }),
  })
  return readJson<SignOffResult>(response, '审计签收失败')
}

export async function loadAuditBasis(auditNo: string): Promise<AuditBasis> {
  const response = await request(`/api/evidence/audits/${encodeURIComponent(auditNo)}/basis`)
  return readJson<AuditBasis>(response, '签收依据读取失败')
}

async function download(path: string, fallback: string, filename: string): Promise<void> {
  const response = await request(path)
  if (!response.ok) throw new Error(fallback)
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export function downloadArchive(deliveryNo: string, manifestNo?: string): Promise<void> {
  const query = manifestNo ? `?manifest_no=${encodeURIComponent(manifestNo)}` : ''
  return download(
    `/api/evidence/${deliveryNo}/download${query}`,
    '证据包下载失败',
    `${deliveryNo}.zip`,
  )
}

export function downloadAuditFile(auditNo: string): Promise<void> {
  return download(
    `/api/evidence/audits/${encodeURIComponent(auditNo)}/file`,
    '已签收原文件下载失败',
    `${auditNo}.zip`,
  )
}

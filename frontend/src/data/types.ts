/** 纯前端数据层的公共类型：与全栈版后端返回的结构保持一致，换回后端时页面不用改。 */

export type EntryRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  [field: string]: string | number | boolean
}

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  statuses: string[]
  actions: string[]
  actionTargets: Record<string, string>
  metrics: string[]
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
}

/** 受理 → 风评交接回执：谁接续、从哪个风评编号继续填写。 */
export type HandoverReceipt = {
  状态: string
  受理请求号: string
  受理人: string
  风评编号: string
  申请编号: number
  可交接: boolean
  确认时间: string
}

export type ActionResult = {
  ok: boolean
  message: string
  entry?: EntryRow | null
  handover?: HandoverReceipt | null
}

/** 申请页 / 风评页的中断恢复视图。 */
export type HandoverSnapshot = {
  application: EntryRow | null
  handover: {
    申请编号: number
    状态: string
    受理请求号: string
    受理人: string
    受理时间: string
    确认时间: string
    风评编号: string
    受理记录: { 受理请求号: string; 受理时间: string; 结果: string }[]
    已确认填写?: Record<string, string>
  } | null
  risk: EntryRow | null
  risks: EntryRow[]
  work_items: { 风评编号: string; 状态: string; 待复核: boolean; 交接状态: string; 可复核: boolean }[]
  confirmed: Record<string, string>
  verified: boolean | null
  can_handover: boolean
  next_risk_no: string
  resume_hint: string
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}

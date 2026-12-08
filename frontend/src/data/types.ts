/** 工作台的记录、分页结果与操作回执。 */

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
  hold?: { action: string; source: string; match_field: string; source_status: string; message: string } | null
  metrics: string[]
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
}

export type ActionResult = {
  ok: boolean
  message: string
  entry?: EntryRow | null
}

export type SealPartCheck = {
  部位: string
  valid: boolean
  签认有效?: boolean
  签收人?: string | null
  签认编号?: string | null
  签认时间?: string | null
  签收身份?: string | null
  交接编号?: string | null
  有效性说明?: string | null
  失效原因?: string | null
  已受理旧签名?: Record<string, unknown> | null
  负责接手人?: string | null
  接手依据?: string | null
}

export type SealTodoItem = {
  task_id: number
  任务编号: string
  对应桥梁: string
  任务状态: string
  检查部位: string
  部位核对: SealPartCheck[]
  签认记录: Array<Record<string, unknown>>
  latest_signoff?: Record<string, unknown> | null
  签认状态: string
  签认是否已有效: boolean
  负责接手人?: string | null
  接手依据?: string | null
  blocking: boolean
  blockers: string[]
}

export type SealTodoReport = {
  bridge: EntryRow | null
  桥梁: string
  can_seal: boolean
  可封存: boolean
  summary: Record<string, number>
  todos: SealTodoItem[]
  封存待办: SealTodoItem[]
  blockers: string[]
  封存阻断原因: string[]
  generated_at?: string
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}

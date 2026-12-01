// 知识图谱组件之间共享的最小事件类型。

export interface KgEvidenceTarget {
  entityType: string
  entityId: string
  label: string
}

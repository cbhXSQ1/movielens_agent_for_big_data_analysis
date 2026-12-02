<script setup lang="ts">
// FE-KG-5 · 图谱状态卡（spec §7.2 / §9）：计数、覆盖、校验、依赖、投影。
// 只读 props；缺失字段逐项隐藏，不显示 0，不造数。
import { computed } from 'vue'
import { NButton, NSpin } from 'naive-ui'
import type { KgStatus } from '@/api/kg'
import { asArray, asRecord, intText, isRecord, textOf } from './kgFormat'

const props = defineProps<{
  status: KgStatus | null
  version?: string | null
  loading?: boolean
  error?: string | null
  /** 构图轮询的任务视图（queued/running 时用来显示进度）。 */
  task?: {
    status?: string
    stage?: string
    progress_percent?: number
  } | null
  /** 构图失败/超时的文案；无状态时显示。 */
  buildError?: string | null
}>()

const emit = defineEmits<{ retry: []; build: [] }>()

const counts = computed<Record<string, unknown>>(
  () => asRecord(props.status?.counts) ?? {},
)

const coverageRows = computed(() => {
  const coverage = asRecord(props.status?.coverage)
  if (!coverage) return []
  const pairs: Array<[string, string, string]> = [
    ['users_with_ratings', 'users_total', '用户覆盖'],
    ['movies_with_ratings', 'movies_total', '电影覆盖'],
    ['high_rated_edges', 'rated_edges', '高分评分边'],
  ]
  const rows: Array<{ label: string; text: string; width: string }> = []
  for (const [partKey, totalKey, label] of pairs) {
    const part = Number(coverage[partKey])
    const total = Number(coverage[totalKey])
    if (!Number.isFinite(part) || !Number.isFinite(total) || total <= 0) continue
    rows.push({
      label,
      text: `${intText(part)} / ${intText(total)}`,
      width: `${Math.min(100, (part / total) * 100).toFixed(1)}%`,
    })
  }
  return rows
})

const checks = computed(() =>
  asArray(props.status?.validation?.checks).filter(isRecord),
)

const failedChecks = computed(() => {
  const set = new Set<string>()
  for (const item of asArray(props.status?.validation?.failed_checks)) {
    if (typeof item === 'string') set.add(item)
    else if (isRecord(item) && typeof item.name === 'string') set.add(item.name)
  }
  return set
})

const failedRows = computed(() => {
  const rows: Array<{ name: string; detail: string }> = []
  for (const item of asArray(props.status?.validation?.failed_checks)) {
    if (typeof item === 'string') {
      rows.push({ name: item, detail: '' })
    } else if (isRecord(item)) {
      rows.push({
        name: textOf(item.name, '未知校验'),
        detail: textOf(item.detail, ''),
      })
    }
  }
  return rows
})

const validationFailed = computed(
  () =>
    props.status?.validation?.status === 'failed' ||
    failedChecks.value.size > 0,
)

const buildActive = computed(
  () => props.task?.status === 'queued' || props.task?.status === 'running',
)

const buildFailed = computed(
  () => props.task?.status === 'failed' || props.task?.status === 'aborted',
)

const buildProgress = computed(() => {
  const value = Number(props.task?.progress_percent ?? 0)
  return `${Math.max(0, Math.min(100, Number.isFinite(value) ? value : 0))}%`
})

function checkFailed(check: Record<string, unknown>): boolean {
  return check.status === 'failed' || failedChecks.value.has(String(check.name))
}

const dependencies = computed(() =>
  Object.entries(asRecord(props.status?.dependencies) ?? {}),
)

const projections = computed(() =>
  Object.entries(asRecord(props.status?.projections) ?? {}),
)

const headerLabel = computed(() => {
  if (props.loading) return '读取中…'
  if (props.error) return '读取失败'
  if (buildActive.value) return '构建中'
  if (!props.status) return buildFailed.value ? '构建失败' : '暂无图谱'
  if (validationFailed.value) return '校验未通过'
  return props.status.ready ? '已就绪' : '未就绪'
})
</script>

<template>
  <section class="kg-status card" data-testid="kg-status-card">
    <header class="kg-status__head">
      <div>
        <h3>
          图谱状态
          <span
            class="kg-status__pill"
            :class="{ 'kg-status__pill--ok': status?.ready, 'kg-status__pill--bad': status && !status.ready }"
            data-testid="kg-status-pill"
          >
            {{ headerLabel }}
          </span>
        </h3>
        <p class="kg-status__sub" data-testid="kg-status-sub">
          <template v-if="version">
            版本 <span class="mono">{{ version }}</span>
          </template>
          <template v-else>尚未选择图谱版本</template>
          <template v-if="status?.manifest_hash">
            · 清单哈希 {{ status.manifest_hash }}
          </template>
        </p>
      </div>
      <n-button size="tiny" quaternary data-testid="kg-status-retry" @click="emit('retry')">
        刷新
      </n-button>
    </header>

    <n-spin :show="Boolean(loading)">
      <p v-if="error" class="kg-status__error" data-testid="kg-status-error">{{ error }}</p>

      <div v-else-if="!status" class="kg-status__empty" data-testid="kg-status-empty">
        <template v-if="buildActive">
          <div class="kg-building" data-testid="kg-status-building">
            <div class="kg-building__head">
              <span>构图进行中</span>
              <b>{{ textOf(task?.stage, '排队') }} · {{ buildProgress }}</b>
            </div>
            <span class="kg-building__track"><i :style="{ width: buildProgress }" /></span>
          </div>
        </template>
        <template v-else>
          <p>还没有可用的图谱。</p>
          <p v-if="buildError" class="kg-status__error" data-testid="kg-status-build-error">
            {{ buildError }}
          </p>
          <n-button size="small" type="primary" data-testid="kg-status-build" @click="emit('build')">
            去左栏构建图谱
          </n-button>
        </template>
      </div>

      <template v-else>
        <div v-if="buildActive" class="kg-building" data-testid="kg-status-building">
          <div class="kg-building__head">
            <span>新图谱构建中</span>
            <b>{{ textOf(task?.stage, '排队') }} · {{ buildProgress }}</b>
          </div>
          <span class="kg-building__track"><i :style="{ width: buildProgress }" /></span>
        </div>

        <div v-if="validationFailed" class="kg-validation" data-testid="kg-validation-failed">
          <b>图谱校验未通过</b>
          <span v-for="row in failedRows" :key="row.name">
            {{ row.name }}<template v-if="row.detail">：{{ row.detail }}</template>
          </span>
        </div>

        <div class="kg-stats">
          <div class="kg-stat">
            <div class="kg-stat__value">{{ intText(counts.users) }}</div>
            <div class="kg-stat__label">用户节点</div>
          </div>
          <div class="kg-stat">
            <div class="kg-stat__value">{{ intText(counts.movies) }}</div>
            <div class="kg-stat__label">电影节点</div>
          </div>
          <div class="kg-stat">
            <div class="kg-stat__value">{{ intText(counts.genres) }}</div>
            <div class="kg-stat__label">类型节点</div>
          </div>
          <div class="kg-stat">
            <div class="kg-stat__value">{{ intText(counts.rated_edges) }}</div>
            <div class="kg-stat__label">评分边</div>
          </div>
        </div>

        <template v-if="coverageRows.length">
          <p class="kg-status__section">覆盖率</p>
          <div
            v-for="row in coverageRows"
            :key="row.label"
            class="kg-coverage"
            data-testid="kg-coverage-row"
          >
            <span>{{ row.label }}</span>
            <span class="kg-coverage__track"><i :style="{ width: row.width }" /></span>
            <span class="kg-coverage__value">{{ row.text }}</span>
          </div>
        </template>

        <template v-if="checks.length">
          <p class="kg-status__section">校验项</p>
          <div class="kg-checks">
            <span
              v-for="check in checks"
              :key="String(check.name)"
              class="kg-check"
              :class="{ 'kg-check--bad': checkFailed(check) }"
              :data-testid="`kg-check-${String(check.name)}`"
            >
              <i class="kg-check__dot" />{{ textOf(check.name, '未知校验') }}
            </span>
          </div>
        </template>

        <template v-if="dependencies.length">
          <p class="kg-status__section">构图依赖（迭代二模型）</p>
          <div class="kg-deps">
            <div v-for="[key, dep] in dependencies" :key="key" class="kg-dep">
              <span>{{ textOf(asRecord(dep)?.task_type, key) }}</span>
              <b class="mono">{{ textOf(asRecord(dep)?.model_id, key) }}</b>
            </div>
          </div>
        </template>

        <template v-if="projections.length">
          <p class="kg-status__section">投影</p>
          <div
            v-for="[key, projection] in projections"
            :key="key"
            class="kg-projection"
            data-testid="kg-projection-row"
          >
            <span class="mono">{{ key }}</span>
            <span class="kg-projection__meta">
              {{ textOf(asRecord(projection)?.status, '—') }}
              · 节点 {{ intText(asRecord(projection)?.node_count) }}
              · 边 {{ intText(asRecord(projection)?.edge_count) }}
            </span>
          </div>
        </template>
      </template>
    </n-spin>
  </section>
</template>

<style scoped>
.kg-status__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 10px;
}
.kg-status__head h3 {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 0 0 4px;
}
.kg-status__pill {
  padding: 1px 8px;
  border-radius: 999px;
  background: var(--n-action-color, rgba(0, 0, 0, 0.05));
  color: var(--n-text-color-2, #4b5563);
  font-size: var(--fs-xs, 11px);
  font-weight: 600;
}
.kg-status__pill--ok {
  background: #e2f4eb;
  color: #279268;
}
.kg-status__pill--bad {
  background: #fdebea;
  color: #c0392b;
}
.kg-status__sub {
  margin: 0;
  color: var(--n-text-color-3, #999);
  font-size: var(--fs-sm, 12px);
}
.kg-status__error {
  margin: 0;
  color: var(--n-error-color, #d03050);
  font-size: var(--fs-md, 13px);
}
.kg-status__empty {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 8px;
  margin: 0;
  color: var(--n-text-color-3, #999);
  font-size: var(--fs-md, 13px);
}
.kg-status__empty p {
  margin: 0;
}
.kg-building {
  width: 100%;
  padding: 9px 11px;
  margin-bottom: 10px;
  border: 1px solid #dbe6ff;
  border-radius: 9px;
  background: #f7faff;
}
.kg-building__head {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 6px;
  color: var(--n-text-color-2, #4b5563);
  font-size: var(--fs-sm, 12px);
}
.kg-building__track {
  display: block;
  height: 6px;
  overflow: hidden;
  border-radius: 999px;
  background: #e7edf9;
}
.kg-building__track > i {
  display: block;
  height: 100%;
  border-radius: 999px;
  background: linear-gradient(94deg, #3d7ef2, #8b5cf0);
  transition: width 0.3s ease;
}
.kg-validation {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 9px 11px;
  margin-bottom: 10px;
  border: 1px solid #f3c2be;
  border-radius: 9px;
  background: #fdebea;
  color: #a52a1f;
  font-size: var(--fs-sm, 12px);
}
.kg-stats {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
  margin: 10px 0 14px;
}
.kg-stat {
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: linear-gradient(180deg, #fff, #fafbff);
}
.kg-stat__value {
  font-size: var(--fs-xl, 22px);
  font-weight: 800;
  letter-spacing: -0.4px;
  font-variant-numeric: tabular-nums;
}
.kg-stat__label {
  color: var(--n-text-color-3, #999);
  font-size: var(--fs-xs, 11px);
}
.kg-status__section {
  margin: 12px 0 6px;
  color: var(--n-text-color-3, #999);
  font-size: var(--fs-xs, 11px);
  font-weight: 700;
  letter-spacing: 0.4px;
}
.kg-coverage {
  display: grid;
  grid-template-columns: 92px minmax(0, 1fr) 132px;
  gap: 8px;
  align-items: center;
  padding: 3px 0;
  font-size: var(--fs-sm, 12px);
}
.kg-coverage__track {
  height: 6px;
  border-radius: 999px;
  background: var(--n-action-color, rgba(0, 0, 0, 0.05));
  overflow: hidden;
}
.kg-coverage__track > i {
  display: block;
  height: 100%;
  border-radius: 999px;
  background: var(--n-primary-color, #2f6fed);
}
.kg-coverage__value {
  text-align: right;
  color: var(--n-text-color-2, #4b5563);
  font-variant-numeric: tabular-nums;
}
.kg-checks {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.kg-check {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 8px;
  border: 1px solid var(--border);
  border-radius: 7px;
  font-size: var(--fs-xs, 11px);
  color: var(--n-text-color-2, #4b5563);
}
.kg-check__dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #279268;
}
.kg-check--bad {
  border-color: #f3c2be;
  background: #fdebea;
  color: #c0392b;
}
.kg-check--bad .kg-check__dot {
  background: #c0392b;
}
.kg-deps {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px;
}
.kg-dep {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 6px 9px;
  border-radius: 8px;
  background: var(--n-action-color, rgba(0, 0, 0, 0.04));
  font-size: var(--fs-xs, 11px);
}
.kg-projection {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  padding: 5px 0;
  border-bottom: 1px dashed var(--border);
  font-size: var(--fs-sm, 12px);
}
.kg-projection:last-child {
  border-bottom: 0;
}
.kg-projection__meta {
  color: var(--n-text-color-3, #999);
}
.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
@media (max-width: 900px) {
  .kg-stats {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>

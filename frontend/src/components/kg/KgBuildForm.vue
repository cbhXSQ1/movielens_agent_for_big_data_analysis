<script setup lang="ts">
// FE-KG-3 · 左栏构图表单（spec §7.1）：数据版本、聚类/降维模型、标签。
import { computed, ref, watch } from 'vue'
import type { KgBuildRequest } from '@/api/kg'
import type { KgBuildState } from '@/stores/kg'
import { intText, textOf } from './kgFormat'

interface ModelOption {
  model_id: string
  task_type: string
  algorithm?: string | null
}

const props = defineProps<{
  dataVersions: string[]
  models: ModelOption[]
  loading?: boolean
  progress?: KgBuildState | null
  error?: string | null
  /** 轮询超时/连续失败时可重新查询进度。 */
  retryable?: boolean
}>()

const emit = defineEmits<{ submit: [form: KgBuildRequest]; retry: [] }>()

const dataVersion = ref('ml1m-clean-v1')
const clusterModelId = ref('')
const reductionModelId = ref('')
const tag = ref('')

watch(
  () => props.dataVersions,
  (list) => {
    if (list.length && !list.includes(dataVersion.value)) {
      dataVersion.value = list[0]
    }
  },
  { immediate: true },
)

const clusterModels = computed(() =>
  props.models.filter((model) => model.task_type === 'clustering'),
)
const reductionModels = computed(() =>
  props.models.filter((model) => model.task_type === 'dimensionality_reduction'),
)

const running = computed(() => {
  const status = props.progress?.status
  return status === 'queued' || status === 'running'
})

const progressWidth = computed(() => {
  const value = props.progress?.progress ?? 0
  return `${Math.max(0, Math.min(100, value))}%`
})

function submit(): void {
  const form: KgBuildRequest = {
    data_version: dataVersion.value.trim() || undefined,
    cluster_model_id: clusterModelId.value || undefined,
    reduction_model_id: reductionModelId.value || undefined,
    tag: tag.value.trim() || undefined,
  }
  emit('submit', form)
}
</script>

<template>
  <form class="kg-build" data-testid="kg-build-form" @submit.prevent="submit">
    <div class="kg-build__head">
      <span class="kg-build__title">构建新图谱</span>
      <span v-if="progress" class="kg-build__pct mono">{{ intText(progress.progress) }}%</span>
    </div>

    <label class="kg-field">
      <span>数据版本</span>
      <select v-model="dataVersion" data-testid="kg-build-data-version">
        <option v-for="version in dataVersions" :key="version" :value="version">{{ version }}</option>
        <option v-if="!dataVersions.length" value="ml1m-clean-v1">ml1m-clean-v1</option>
      </select>
    </label>

    <label class="kg-field">
      <span>聚类模型（迭代二）</span>
      <select v-model="clusterModelId" data-testid="kg-build-cluster">
        <option value="">不指定</option>
        <option v-for="model in clusterModels" :key="model.model_id" :value="model.model_id">
          {{ model.model_id }} · {{ textOf(model.algorithm, model.task_type) }}
        </option>
      </select>
    </label>

    <label class="kg-field">
      <span>降维模型（迭代二）</span>
      <select v-model="reductionModelId" data-testid="kg-build-reduction">
        <option value="">不指定</option>
        <option v-for="model in reductionModels" :key="model.model_id" :value="model.model_id">
          {{ model.model_id }} · {{ textOf(model.algorithm, model.task_type) }}
        </option>
      </select>
    </label>

    <label class="kg-field">
      <span>标签（可选）</span>
      <input v-model="tag" placeholder="例如 demo" data-testid="kg-build-tag" />
    </label>

    <div v-if="progress" class="kg-build__bar" data-testid="kg-build-progress">
      <i :style="{ width: progressWidth }" />
      <span>{{ textOf(progress.stage, progress.status) }}</span>
    </div>

    <div v-if="error" class="kg-error-row">
      <p class="kg-error" data-testid="kg-build-error">{{ error }}</p>
      <button
        v-if="retryable"
        type="button"
        class="kg-retry"
        data-testid="kg-build-retry"
        @click="emit('retry')"
      >
        重新查询进度
      </button>
    </div>

    <button
      type="submit"
      class="kg-build__submit"
      :disabled="loading || running"
      data-testid="kg-build-submit"
    >
      {{ running ? '构建中…' : loading ? '提交中…' : '开始构图' }}
    </button>
    <p class="kg-build__note">构图约 60 秒，异步受理；进度每 3 秒刷新。</p>
  </form>
</template>

<style scoped>
.kg-build {
  display: flex;
  flex-direction: column;
  gap: 7px;
}
.kg-build__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.kg-build__title {
  color: var(--n-text-color-3, #999);
  font-size: var(--fs-xs, 11px);
  font-weight: 700;
  letter-spacing: 0.4px;
}
.kg-build__pct {
  color: var(--n-primary-color, #2f6fed);
  font-size: var(--fs-xs, 11px);
  font-weight: 700;
}
.kg-field {
  display: flex;
  flex-direction: column;
  gap: 3px;
  color: var(--n-text-color-3, #999);
  font-size: var(--fs-xs, 11px);
}
.kg-field select,
.kg-field input {
  padding: 5px 7px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: #fff;
  color: var(--n-text-color-1, #1f2733);
  font-size: var(--fs-sm, 12px);
}
.kg-build__bar {
  position: relative;
  height: 16px;
  border-radius: 999px;
  background: var(--n-action-color, rgba(0, 0, 0, 0.05));
  overflow: hidden;
}
.kg-build__bar > i {
  display: block;
  height: 100%;
  background: linear-gradient(94deg, #3d7ef2, #8b5cf0);
  transition: width 0.3s ease;
}
.kg-build__bar > span {
  position: absolute;
  inset: 0;
  display: grid;
  place-items: center;
  color: #fff;
  font-size: 9px;
  font-weight: 600;
  mix-blend-mode: difference;
}
.kg-build__submit {
  padding: 6px 10px;
  border: 0;
  border-radius: 9px;
  background: linear-gradient(94deg, #3d7ef2, #8b5cf0);
  color: #fff;
  font-size: var(--fs-sm, 12px);
  font-weight: 600;
  cursor: pointer;
}
.kg-build__submit:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}
.kg-build__note {
  margin: 0;
  color: var(--n-text-color-3, #999);
  font-size: var(--fs-xs, 10px);
  line-height: 1.5;
}
.kg-error-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.kg-error {
  flex: 1 1 auto;
  margin: 0;
  color: var(--n-error-color, #d03050);
  font-size: var(--fs-xs, 11px);
}
.kg-retry {
  flex: 0 0 auto;
  padding: 3px 7px;
  border: 1px solid #f0c9c5;
  border-radius: 7px;
  background: #fff;
  color: #c0392b;
  font-size: var(--fs-xs, 10px);
  cursor: pointer;
}
.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
</style>

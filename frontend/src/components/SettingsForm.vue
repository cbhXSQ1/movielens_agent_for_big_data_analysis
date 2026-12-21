<script setup lang="ts">
// 顶部「设置」弹窗的表单主体（阶段 C · 迭代打磨）。
// 保存 §3.3 的 llm 供应商连接：API 地址（OpenAI 兼容，填到 /v1）/ API Key / 模型名。
// 命名后长期保存在后端；同名保存覆盖旧档案，也可从已保存列表重新载入。
// 是否使用模型由对话里的模式选择决定，这里没有启用开关。
// 默认值来自前端 `.env.local`，发消息时经 `llm` 字段随请求传出（见 chat store）。
// 「测试连接」调用后端 POST /api/llm/test（§3.3 / §9.4）——组件不直接 fetch，走 api 层。
import { computed, onMounted, reactive, ref } from 'vue'
import {
  NAlert,
  NButton,
  NForm,
  NFormItem,
  NInput,
  NSpace,
} from 'naive-ui'
import { testLlm } from '@/api/endpoints'
import { useSettingsStore, type LlmSettings } from '@/stores/settings'

const emit = defineEmits<{ (e: 'close'): void }>()

const settings = useSettingsStore()
const form = reactive<LlmSettings>({ ...settings.llm })

const providerName = ref('')
const selectedName = ref('')
const testing = ref(false)
const saving = ref(false)
const removing = ref('')
const result = ref<{ type: 'success' | 'error' | 'info'; text: string } | null>(null)

const canTest = computed(
  () =>
    form.api_base.trim() !== '' &&
    form.api_key.trim() !== '' &&
    form.model.trim() !== '',
)

onMounted(async () => {
  try {
    await settings.loadProviders()
    const matched = settings.providers.find(
      (item) =>
        item.api_base === form.api_base &&
        item.model === form.model &&
        item.api_key === form.api_key,
    )
    if (matched) {
      selectedName.value = matched.name
      providerName.value = matched.name
    }
  } catch (err) {
    result.value = {
      type: 'error',
      text: `已保存的供应商读取失败：${errorText(err)}`,
    }
  }
})

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : String(err)
}

function apply(name: string): void {
  if (!name) return
  if (!settings.applyProvider(name)) {
    result.value = { type: 'error', text: `未找到供应商「${name}」。` }
    return
  }
  Object.assign(form, settings.llm)
  providerName.value = name
  selectedName.value = name
  result.value = { type: 'info', text: `已载入「${name}」。` }
}

function onProviderChange(event: Event): void {
  apply((event.target as HTMLSelectElement).value)
}

async function save(): Promise<void> {
  settings.update({ ...form })
  const name = providerName.value.trim()
  if (!name) {
    settings.save()
    result.value = { type: 'success', text: '已保存，本次会话生效。' }
    return
  }

  saving.value = true
  try {
    await settings.saveProvider(name)
    selectedName.value = name
    result.value = { type: 'success', text: '已保存（长期有效）。' }
  } catch (err) {
    result.value = { type: 'error', text: `保存失败：${errorText(err)}` }
  } finally {
    saving.value = false
  }
}

async function confirmRemove(name: string): Promise<void> {
  if (!name) return
  if (!window.confirm(`删除供应商「${name}」？`)) return

  removing.value = name
  try {
    await settings.removeProvider(name)
    if (selectedName.value === name) selectedName.value = ''
    result.value = { type: 'info', text: `已删除「${name}」。` }
  } catch (err) {
    result.value = { type: 'error', text: `删除失败：${errorText(err)}` }
  } finally {
    removing.value = ''
  }
}

async function test(): Promise<void> {
  testing.value = true
  result.value = { type: 'info', text: '正在请求后端自检…' }
  try {
    const res = await testLlm({
      enabled: true,
      api_base: form.api_base.trim(),
      api_key: form.api_key.trim(),
      model: form.model.trim(),
      mode: form.mode,
    })
    if (res.ok === false || res.reachable === false) {
      result.value = {
        type: 'error',
        text: `连接失败：${res.error?.message ?? '上游不可达'}`,
      }
    } else {
      const ms =
        typeof res.latency_ms === 'number' ? `，延迟 ${res.latency_ms} ms` : ''
      result.value = { type: 'success', text: `连通成功${ms}。` }
    }
  } catch (err) {
    result.value = {
      type: 'error',
      text: `连接失败：${errorText(err)}`,
    }
  } finally {
    testing.value = false
  }
}
</script>

<template>
  <n-form
    class="settings-form"
    label-placement="top"
    :show-feedback="false"
    data-testid="settings-form"
  >
    <n-form-item label="名称">
      <n-input
        v-model:value="providerName"
        placeholder="可选 · 填写后长期保存"
        data-testid="settings-provider-name"
      />
    </n-form-item>

    <template v-if="settings.providers.length">
      <n-form-item label="已保存">
        <div class="settings-form__saved-row">
          <select
            class="settings-form__select"
            :value="selectedName"
            data-testid="settings-provider-select"
            @change="onProviderChange"
          >
            <option value="">选择供应商</option>
            <option v-for="item in settings.providers" :key="item.name" :value="item.name">
              {{ item.name }}
            </option>
          </select>
          <n-button
            size="small"
            quaternary
            class="settings-form__del"
            :disabled="settings.providers.length > 1 && !selectedName"
            :loading="removing !== ''"
            data-testid="settings-provider-delete"
            @click="confirmRemove(selectedName || (settings.providers.length === 1 ? settings.providers[0].name : ''))"
          >
            删除
          </n-button>
        </div>
      </n-form-item>
    </template>

    <n-form-item label="API 地址">
      <n-input
        v-model:value="form.api_base"
        placeholder="https://api.example.com/v1"
        data-testid="settings-api-base"
      />
    </n-form-item>

    <n-form-item label="API Key">
      <n-input
        v-model:value="form.api_key"
        type="password"
        show-password-on="click"
        placeholder="sk-…"
        data-testid="settings-api-key"
      />
    </n-form-item>

    <n-form-item label="模型 ID">
      <n-input
        v-model:value="form.model"
        placeholder="deepseek-v4.1-flash"
        data-testid="settings-model"
      />
    </n-form-item>

    <n-alert
      v-if="result"
      :type="result.type"
      :bordered="false"
      class="settings-form__result"
      data-testid="settings-result"
    >
      {{ result.text }}
    </n-alert>

    <n-space justify="end" align="center" :size="8" class="settings-form__actions">
      <n-button
        :disabled="!canTest"
        :loading="testing"
        data-testid="settings-test"
        @click="test"
      >
        测试
      </n-button>
      <n-button
        type="primary"
        :loading="saving"
        data-testid="settings-save"
        @click="save"
      >
        保存
      </n-button>
      <n-button quaternary data-testid="settings-close" @click="emit('close')">
        关闭
      </n-button>
    </n-space>
  </n-form>
</template>

<style scoped>
.settings-form {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.settings-form__scope-hint {
  display: block;
  margin: 0 0 8px;
  font-size: var(--ml-text-sm, 13px);
  line-height: 1.6;
}
.settings-form__hint {
  display: block;
  margin: -8px 0 8px;
  font-size: var(--ml-text-sm, 13px);
  line-height: 1.6;
}
.settings-form__result {
  margin: 8px 0 4px;
}
.settings-form__select {
  width: 100%;
  padding: 7px 10px;
  color: inherit;
  font: inherit;
  background: transparent;
  border: 1px solid var(--n-border-color, #d9d9d9);
  border-radius: 3px;
}
.settings-form__saved-row {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
}
.settings-form__del {
  flex: 0 0 auto;
  color: var(--text-3, #6d7485);
}
.settings-form__del:hover {
  color: var(--danger, #d12c3e);
}
.settings-form__actions {
  margin-top: 8px;
}
</style>

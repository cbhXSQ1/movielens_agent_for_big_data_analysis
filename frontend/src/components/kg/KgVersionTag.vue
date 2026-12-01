<script setup lang="ts">
// 结果板块的版本一致性提示（spec §7.3）。
import { computed } from 'vue'

const props = defineProps<{
  kgVersion?: string | null
  current?: string | null
}>()

const other = computed(
  () =>
    Boolean(props.kgVersion) &&
    Boolean(props.current) &&
    props.kgVersion !== props.current,
)
</script>

<template>
  <span v-if="other" class="kg-version-warn" data-testid="kg-version-other">
    来自其他版本
  </span>
</template>

<style scoped>
.kg-version-warn {
  padding: 1px 7px;
  border-radius: 999px;
  background: #fff3dd;
  color: #a5650a;
  font-size: var(--fs-xs, 11px);
  font-weight: 600;
  white-space: nowrap;
}
</style>

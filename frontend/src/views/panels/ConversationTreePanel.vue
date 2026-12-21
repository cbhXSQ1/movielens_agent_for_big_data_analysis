<script setup lang="ts">
// 阶段 F（fe-tree）· 左栏②对话树入口。
// 切到②**不自动**弹出浮窗：先在左栏给一张**缩略图预览**；点「放大查看」才打开悬浮窗
// （大画布 + 横/纵滑块平移 + 悬停缩略 + 「切到这里」）。
// 面板负责读树（经 tree store）；浮窗复用同一份 store 数据。
import { computed, onMounted, ref, watch } from 'vue'
import { NButton } from 'naive-ui'
import ConversationTreeWindow from '@/components/tree/ConversationTreeWindow.vue'
import TreeThumbnail from '@/components/tree/TreeThumbnail.vue'
import { useConversationsStore } from '@/stores/conversations'
import { useTreeStore } from '@/stores/tree'

const open = ref(false)
const conversations = useConversationsStore()
const tree = useTreeStore()

const cid = computed(() => conversations.currentId)

async function refresh(): Promise<void> {
  const id = cid.value
  if (!id) {
    tree.reset()
    return
  }
  await tree.load(id)
}

onMounted(() => {
  void refresh()
})

watch(cid, () => {
  void refresh()
})
</script>

<template>
  <div class="conversation-tree-panel" data-testid="panel-tree">
    <p class="conversation-tree-panel__title">对话树</p>

    <p v-if="!cid" class="conversation-tree-panel__empty">
      暂无对话
    </p>

    <template v-else>
      <TreeThumbnail
        :nodes="tree.nodes"
        :current-node-id="tree.currentNodeId"
        @open="open = true"
      />
      <n-button
        type="primary"
        size="medium"
        block
        data-testid="tree-open"
        @click="open = true"
      >
        放大查看对话树
      </n-button>
    </template>

    <ConversationTreeWindow v-model:show="open" />
  </div>
</template>

<style scoped>
.conversation-tree-panel {
  display: flex;
  flex-direction: column;
  gap: 16px;
  padding: 16px;
}
.conversation-tree-panel__title {
  margin: 0;
  color: var(--text, #111318);
  font-size: 15px;
  font-weight: 600;
}
.conversation-tree-panel__empty {
  margin: 0;
  color: var(--text-3, #6d7485);
  font-size: 13.5px;
}
</style>

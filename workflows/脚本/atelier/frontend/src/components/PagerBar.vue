<script setup lang="ts">
import Pager from './Pager.vue'

/**
 * 统一分页条：页码标签 + Pager + 每页条数。
 *
 * 参考图库与提示词批量出图弹窗共用同一套结构，避免两处各写一份
 * 「页码 / 箭头 / 每页条数」而样式和交互逐渐分叉。
 */
withDefaults(
  defineProps<{
    page: number
    totalPages: number
    pageSize: number
    pageSizes?: readonly number[]
    /** 给控件加 data-testid 前缀（参考库沿用 ref-grid-*）。 */
    testid?: string
  }>(),
  {
    pageSizes: () => [20, 30, 50, 100, 1000],
    testid: '',
  },
)

const emit = defineEmits<{
  'update:page': [value: number]
  'update:pageSize': [value: number]
}>()

function onPageSizeChange(event: Event) {
  const next = Number((event.target as HTMLSelectElement).value)
  if (!Number.isFinite(next)) return
  emit('update:pageSize', next)
}
</script>

<template>
  <div class="pager-bar">
    <span class="label" :data-testid="testid ? `${testid}-page-label` : undefined">
      第 {{ page }} / {{ totalPages }} 页
    </span>
    <Pager compact :page="page" :total-pages="totalPages" @update:page="emit('update:page', $event)" />
    <select
      class="page-size"
      :data-testid="testid ? `${testid}-page-size` : undefined"
      title="每页条数"
      aria-label="每页条数"
      :value="pageSize"
      @change="onPageSizeChange"
    >
      <option v-for="size in pageSizes" :key="size" :value="size">{{ size }} 条/页</option>
    </select>
  </div>
</template>

<style scoped>
.pager-bar {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
  align-items: center;
  gap: var(--gap-sm);
  padding-top: var(--gap-sm);
  border-top: 1px solid var(--border);
}

.label {
  justify-self: start;
  min-width: 0;
  overflow: hidden;
  color: var(--text-strong);
  font-size: var(--fs-sm);
  line-height: 1.5;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

.page-size {
  justify-self: end;
  flex: none;
  padding: var(--gap-xs) var(--gap-sm);
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--fill-faint);
  color: var(--text-strong);
  font-family: inherit;
  font-size: var(--fs-sm);
  line-height: 1.5;
  transition:
    background-color var(--dur-fast) var(--ease),
    border-color var(--dur-fast) var(--ease);
}

.page-size:hover {
  border-color: var(--border-strong);
}

.page-size:focus-visible {
  border-color: var(--border-strong);
  outline: 2px solid var(--primary);
  outline-offset: 1px;
}

@media (max-width: 480px) {
  /* 窄屏：页码独占一行，Pager 与每页条数分列两侧，不横向溢出 */
  .pager-bar {
    grid-template-columns: minmax(0, 1fr) auto;
    row-gap: var(--gap-xs);
  }

  .label {
    grid-column: 1 / -1;
  }
}
</style>

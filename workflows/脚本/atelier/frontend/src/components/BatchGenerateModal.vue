<script setup lang="ts">
import { computed, ref, watch } from 'vue'

import Modal from './Modal.vue'
import PagerBar from './PagerBar.vue'
import WorkflowPicker from './WorkflowPicker.vue'
import WorkflowParams from './WorkflowParams.vue'
import type { QualityOption, WorkflowCaps } from '../composables/useWorkflowCaps'
import type { Orientation } from '../composables/useSettings'
import type { WorkflowRow } from '../composables/useWorkflows'

/**
 * 批量出图确认：出图前把「跑什么、怎么跑」摆出来，参数可就地改。
 *
 * 工作流 / 画质 / 比例由调用方给一套**弹窗自己的**状态（提示词页用
 * `prompt.batchGenerate` 作用域，见 `useSettings.ts`），在弹窗里改不会顺带
 * 改掉页面单跑的设置；方向仍用页面那一份。每条提示词的 seed / steps / cfg /
 * 采样器由后端按各自保存的参数取值，这里只统一工作流与画幅。
 *
 * 版式跟随批量替换与试跑弹窗：编号小标题 + 分区卡片 + 底部口径说明，
 * 不另起一套「确认框」样式。
 */
const props = defineProps<{
  open: boolean
  selectedCount: number
  /** 当前页里被勾选的提示词；跨页部分只体现在总数里。 */
  previewItems: Array<{ id: number; name: string }>
  /** 正在读取全部选中条目（当前只拿到本页摘要时）。 */
  previewLoading: boolean
  previewError: string
  workflowPath: string
  workflows: WorkflowRow[]
  caps: WorkflowCaps
  quality: string
  qualityOptions: QualityOption[]
  orientation: Orientation
  aspectRatios: string[]
  aspectRatio: string
  defaultRatio: string
  submitting: boolean
}>()

const emit = defineEmits<{
  close: []
  submit: [
    payload: {
      workflowPath: string
      quality: string
      orientation: string
      aspectRatio: string
    },
  ]
  'update:workflowPath': [value: string]
  'update:quality': [value: string]
  'update:orientation': [value: Orientation]
  'update:aspectRatio': [value: string]
  /** 点左卡名称：关闭弹窗并切到该提示词。 */
  'jump-to-prompt': [id: number]
}>()

const restCount = computed(() => Math.max(0, props.selectedCount - props.previewItems.length))
const canSubmit = computed(
  () => Boolean(props.workflowPath) && props.caps.prompt && props.selectedCount > 0,
)

/** 左卡列表：两列 + 分页。默认 30 条（15 行），满页时行高拉伸填满卡片。 */
const PAGE_SIZES = [20, 30, 50, 100, 1000] as const
const pageSize = ref(30)
const page = ref(1)
const totalPages = computed(() =>
  Math.max(1, Math.ceil(props.previewItems.length / pageSize.value)),
)
const safePage = computed(() => Math.min(page.value, totalPages.value))
const pageItems = computed(() =>
  props.previewItems.slice((safePage.value - 1) * pageSize.value, safePage.value * pageSize.value),
)
const isFullPage = computed(() => pageItems.value.length === pageSize.value)

watch(
  () => [props.open, props.previewItems.map((item) => item.id).join(',')],
  () => {
    page.value = 1
  },
  { immediate: true },
)

watch(pageSize, () => {
  page.value = 1
})

function submit() {
  if (!canSubmit.value || props.submitting) return
  emit('submit', {
    workflowPath: props.workflowPath,
    quality: props.caps.quality ? props.quality : '1.0x',
    orientation: props.caps.orientation ? props.orientation : 'keep',
    aspectRatio: props.aspectRatio,
  })
}
</script>

<template>
  <Modal
    :open="open"
    title="批量出图"
    width="min(1274px, 94vw)"
    height="min(748px, 84vh)"
    @close="emit('close')"
  >
    <div class="pane">
      <div class="main">
        <section class="card">
          <div class="panel-head">
            <span class="step-no">1</span>
            <span class="step-title">将要出图</span>
            <span class="spacer" />
            <span class="count">共 {{ selectedCount }} 条</span>
          </div>

          <p class="hero"><b>{{ selectedCount }}</b> 张</p>

          <div v-if="pageItems.length" class="grid" :class="{ full: isFullPage }">
            <button
              v-for="item in pageItems"
              :key="item.id"
              type="button"
              class="item"
              :title="`查看《${item.name}》`"
              @click="emit('jump-to-prompt', item.id)"
            >
              <span class="item-name">{{ item.name }}</span>
            </button>
          </div>
          <p v-else-if="previewLoading" class="muted">
            正在读取选中的 {{ selectedCount }} 条提示词…
          </p>
          <p v-else class="muted">{{ previewError || '选中的提示词已不存在或无法读取。' }}</p>

          <PagerBar
            v-if="previewItems.length"
            :page="safePage"
            :total-pages="totalPages"
            :page-size="pageSize"
            :page-sizes="PAGE_SIZES"
            @update:page="page = $event"
            @update:page-size="pageSize = $event"
          />
          <p v-if="restCount && !previewLoading" class="muted">
            另有 {{ restCount }} 条未能读取（可能已删除）。
          </p>

          <p class="muted">
            每条提示词沿用自己保存的 seed / steps / cfg / 采样器，不在这里统一。
          </p>
        </section>

        <section class="card">
          <div class="panel-head">
            <span class="step-no">2</span>
            <span class="step-title">出图设置</span>
          </div>

          <div class="setting-row">
            <span class="wf-label">工作流</span>
            <WorkflowPicker
              :model-value="workflowPath"
              :workflows="workflows"
              @update:model-value="emit('update:workflowPath', $event)"
            />
          </div>

          <div class="setting-row">
            <span class="wf-label">画质与画幅</span>
            <WorkflowParams
              :workflow-path="workflowPath"
              :caps="caps"
              :quality-options="qualityOptions"
              :quality="quality"
              :orientation="orientation"
              :aspect-ratios="aspectRatios"
              :aspect-ratio="aspectRatio"
              :default-ratio="defaultRatio"
              @update:quality="emit('update:quality', $event)"
              @update:orientation="emit('update:orientation', $event)"
              @update:aspect-ratio="emit('update:aspectRatio', $event)"
            />
          </div>

          <p v-if="!caps.prompt" class="warn">
            当前工作流不注入提示词（纯图像 / 超分），不能用于批量出图。
          </p>

          <span class="spacer" />
          <p class="muted">
            这里只统一工作流、画质、方向与比例；换工作流后档位按该流的能力回退。
          </p>
        </section>
      </div>
    </div>

    <template #footer>
      <span class="note">只影响本次出图，不修改提示词库</span>
      <span class="spacer" />
      <button class="btn btn-sm" :disabled="submitting" @click="emit('close')">取消</button>
      <button class="btn btn-sm primary" :disabled="!canSubmit || submitting" @click="submit">
        {{ submitting ? '提交中…' : `开始出图 ${selectedCount} 张` }}
      </button>
    </template>
  </Modal>
</template>

<style scoped>
.pane {
  box-sizing: border-box;
  height: 100%;
  padding: var(--gap) var(--gap-lg);
  display: flex;
  flex-direction: column;
  gap: var(--gap-sm);
}

.main {
  flex: 1;
  min-height: 0;
  display: grid;
  grid-template-columns: minmax(0, 0.9fr) minmax(0, 1.1fr);
  gap: var(--gap);
  align-items: stretch;
}

.card {
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: var(--gap-xs);
  padding: var(--gap-sm) var(--gap);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--panel-2);
}

.panel-head {
  display: flex;
  align-items: center;
  gap: var(--gap-sm);
  min-width: 0;
  font-size: var(--fs-sm);
  color: var(--muted);
}

.step-no {
  display: inline-grid;
  place-items: center;
  width: 18px;
  height: 18px;
  border-radius: 50%;
  background: var(--primary-soft);
  color: var(--accent-link);
  font-size: var(--fs-xs);
  font-weight: 600;
  flex: none;
}

.step-title {
  font-weight: 600;
  font-size: var(--fs-sm);
  color: var(--text);
}

.count {
  flex: none;
  font-size: var(--fs-xs);
  color: var(--muted);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.hero {
  margin: var(--gap-xs) 0 0;
  color: var(--text);
  font-size: var(--fs-lg);
}

.hero b {
  color: var(--accent-link);
  font-variant-numeric: tabular-nums;
}

/* 两列标准列表：名称单行省略，行高一致，超过一页交给底部分页。 */
.grid {
  flex: 1 1 0;
  min-height: 0;
  overflow-y: auto;
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  align-content: start;
  gap: var(--gap-xs);
  padding-right: var(--gap-xs);
}

/* 满页时把 15 行拉伸到卡片底部，避免列表只占一半、下方留一大块空白。 */
.grid.full {
  grid-auto-rows: minmax(26px, 1fr);
  align-content: stretch;
}

.item {
  min-width: 0;
  display: flex;
  align-items: center;
  padding: 4px 8px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--panel);
  color: var(--text);
  font: inherit;
  font-size: var(--fs-xs);
  line-height: var(--lh-lg);
  text-align: left;
  cursor: pointer;
}

.item:hover {
  border-color: var(--primary);
  color: var(--accent-link);
}

.item-name {
  display: block;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.setting-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--gap-sm);
  min-width: 0;
}

/*
 * WorkflowPicker 的下拉默认宽 560px（给全宽弹窗用）。这里选择器在窄卡片里，
 * 560px 会把 modal-body 撑出横向滚动，打开下拉时浏览器还会自动横向滚到输入框，
 * 整块内容跟着左移。让它跟随选择器宽度即可。
 */
.setting-row :deep(.wf-menu) {
  width: 100%;
  min-width: 0;
  /* 弹窗下半部还要留给卡片与 footer：列表在内部滚动，别把 modal-body 顶出纵向滚动 */
  max-height: min(520px, 58vh);
}

.wf-label {
  flex: none;
  color: var(--muted);
  font-size: var(--fs-xs);
  white-space: nowrap;
}

.muted {
  margin: 0;
  color: var(--muted);
  font-size: var(--fs-xs);
  line-height: var(--lh-lg);
}

.warn {
  margin: 0;
  color: var(--warn);
  font-size: var(--fs-xs);
  line-height: var(--lh-lg);
}

.note {
  color: var(--muted);
  font-size: var(--fs-xs);
}

.spacer {
  flex: 1;
}

@media (max-width: 800px) {
  .main {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>

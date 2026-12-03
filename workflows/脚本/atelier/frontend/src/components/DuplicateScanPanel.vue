<script setup lang="ts">
/**
 * 查重面板：**手动触发**，绝不随页面加载自动跑。
 *
 * 判重是全库两两比较（已倒排剪枝，874 条约 2s，库更大时更久），所以：
 * - 打开面板只读**上次结果**（瞬间返回），不做计算；
 * - 点「开始查重」才登记后台任务，这里轮询进度，界面不冻结；
 * - 结果按组展示保留哪条、删哪条，删除走 `/duplicates/delete`。
 */
import { computed, onBeforeUnmount, ref, watch } from 'vue'

import Modal from './Modal.vue'
import {
  deleteDuplicatePrompts,
  getDuplicateReport,
  getScanProgress,
  startDuplicateScan,
  type DuplicateGroup,
  type DuplicateResult,
} from '../api/promptQuality'
import { useToast } from '../composables/useToast'

const props = defineProps<{ open: boolean }>()
const emit = defineEmits<{ (e: 'close'): void; (e: 'changed'): void }>()

const toast = useToast()
const scope = ref<'18+' | 'all'>('18+')
const report = ref<DuplicateResult | null>(null)
const loading = ref(false)
const scanning = ref(false)
const progress = ref<{ total: number; done: number } | null>(null)
const selected = ref<Set<number>>(new Set())
const expanded = ref<Set<number>>(new Set())
let pollTimer: ReturnType<typeof setTimeout> | null = null

const groups = computed<DuplicateGroup[]>(() => report.value?.groups ?? [])
const removableIds = computed(() =>
  groups.value.flatMap((g) => g.dups.map((d) => d.id)),
)
const allSelected = computed(
  () => removableIds.value.length > 0 && selected.value.size === removableIds.value.length,
)

function stopPolling() {
  if (pollTimer) {
    clearTimeout(pollTimer)
    pollTimer = null
  }
}

async function loadReport() {
  loading.value = true
  try {
    report.value = await getDuplicateReport(scope.value)
    selected.value = new Set()
  } catch (e) {
    toast.error(`读取查重结果失败：${e instanceof Error ? e.message : String(e)}`)
  } finally {
    loading.value = false
  }
}

function poll(scanId: number) {
  stopPolling()
  pollTimer = setTimeout(async () => {
    try {
      const p = await getScanProgress(scanId)
      if (p.status === 'done') {
        scanning.value = false
        progress.value = null
        await loadReport()
        toast.success(`查重完成：${report.value?.group_count ?? 0} 组`)
        return
      }
      if (p.status === 'failed') {
        scanning.value = false
        progress.value = null
        toast.error(`查重失败：${p.error ?? '未知错误'}`)
        return
      }
      progress.value = { total: p.total ?? 0, done: p.done ?? 0 }
      poll(scanId)
    } catch {
      // 轮询失败不弹错，静默重试一次即可
      poll(scanId)
    }
  }, 400)
}

async function runScan(force = false) {
  if (scanning.value) return
  scanning.value = true
  progress.value = { total: 0, done: 0 }
  try {
    const res = await startDuplicateScan(scope.value, force)
    if ('reused' in res && res.reused) {
      scanning.value = false
      progress.value = null
      await loadReport()
      toast.info('库里没有变化，沿用上次结果')
      return
    }
    const id = 'id' in res ? res.id : undefined
    if (id) poll(id)
    else {
      scanning.value = false
      progress.value = null
    }
  } catch (e) {
    scanning.value = false
    progress.value = null
    toast.error(`触发查重失败：${e instanceof Error ? e.message : String(e)}`)
  }
}

function toggle(id: number) {
  const next = new Set(selected.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  selected.value = next
}

function toggleAll() {
  selected.value = allSelected.value ? new Set() : new Set(removableIds.value)
}

function toggleExpand(id: number) {
  const next = new Set(expanded.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  expanded.value = next
}

async function removeSelected() {
  const ids = [...selected.value]
  if (!ids.length) return
  try {
    const res = await deleteDuplicatePrompts(ids)
    toast.success(`已删除 ${res.deleted} 条重复提示词（出图记录保留）`)
    selected.value = new Set()
    await loadReport()
    emit('changed')
  } catch (e) {
    toast.error(`删除失败：${e instanceof Error ? e.message : String(e)}`)
  }
}

watch(
  () => props.open,
  (open) => {
    if (open) void loadReport()
    else stopPolling()
  },
)

watch(scope, () => {
  if (props.open) void loadReport()
})

onBeforeUnmount(stopPolling)
</script>

<template>
  <Modal :open="open" title="提示词查重" width="920px" @close="emit('close')">
    <div class="dedupe">
      <div class="bar">
        <label>
          范围
          <select v-model="scope">
            <option value="18+">18+ 提示词</option>
            <option value="all">全库</option>
          </select>
        </label>
        <button class="btn btn-sm primary" :disabled="scanning" @click="runScan(true)">
          {{ scanning ? '查重中…' : '开始查重' }}
        </button>
        <span v-if="loading" class="hint">读取结果…</span>
        <span v-else-if="report" class="hint">
          上次：{{ report.analyzed }} 条 · {{ report.group_count }} 组 ·
          可删 {{ report.removable }} 条
          <span v-if="report.stale" class="stale">（库已变动，建议重新查重）</span>
        </span>
      </div>

      <div v-if="scanning" class="progress">
        <div class="hint">
          后台分析中{{ progress && progress.total ? `：${progress.done} / ${progress.total}` : '…' }}
          （可以关掉这个面板，任务会继续跑完）
        </div>
      </div>

      <p v-if="!scanning && report && report.group_count === 0" class="hint">
        {{ report.stale ? '还没有查重结果，点「开始查重」。' : '没有发现重复出图的提示词。' }}
      </p>

      <div v-if="removableIds.length" class="actions">
        <label class="check">
          <input type="checkbox" :checked="allSelected" @change="toggleAll()" />
          全选可删（{{ selected.size }} / {{ removableIds.length }}）
        </label>
        <button class="btn btn-sm danger" :disabled="!selected.size" @click="removeSelected()">
          删除选中的 {{ selected.size }} 条
        </button>
      </div>

      <div v-for="group in groups" :key="group.keeper.id" class="group">
        <div class="row keeper">
          <span class="badge keep">保留</span>
          <div class="info">
            <div class="name">{{ group.keeper.name || '（无标题）' }}</div>
            <div class="meta">id {{ group.keeper.id }} · {{ group.keeper_reason }}</div>
          </div>
        </div>
        <div v-for="dup in group.dups" :key="dup.id" class="row">
          <input
            type="checkbox"
            :checked="selected.has(dup.id)"
            :disabled="scanning"
            @change="toggle(dup.id)"
          />
          <span class="badge del">删除</span>
          <div class="info">
            <div class="name">{{ dup.name || '（无标题）' }}</div>
            <div class="meta">
              id {{ dup.id }} · 加权 {{ dup.similarity.weighted }} ·
              人物最低 {{ dup.similarity.core_min }}
              <button class="link" @click="toggleExpand(dup.id)">
                {{ expanded.has(dup.id) ? '收起' : '看分片' }}
              </button>
            </div>
            <table v-if="expanded.has(dup.id)" class="frags">
              <tr v-for="(score, type) in dup.similarity.fragments" :key="type">
                <td>{{ type }}</td>
                <td :class="{ low: Number(score) < 0.8 }">{{ score }}</td>
              </tr>
            </table>
          </div>
        </div>
      </div>
    </div>
  </Modal>
</template>

<style scoped>
.dedupe {
  display: flex;
  flex-direction: column;
  gap: 10px;
  max-height: 62vh;
  overflow: auto;
}
.bar,
.actions {
  display: flex;
  gap: 10px;
  align-items: center;
  flex-wrap: wrap;
}
.hint {
  color: var(--text-dim);
  font-size: 12px;
}
.stale {
  color: var(--scan-stale);
}
.group {
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 8px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.row {
  display: flex;
  gap: 8px;
  align-items: flex-start;
}
.badge {
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 4px;
  white-space: nowrap;
}
.badge.keep {
  background: var(--scan-keep-bg);
  color: var(--on-primary);
}
.badge.del {
  background: var(--scan-del-bg);
  color: var(--on-primary);
}
.info {
  flex: 1;
  min-width: 0;
}
.name {
  font-size: 13px;
}
.meta {
  font-size: 11px;
  color: var(--text-dim);
}
.frags {
  margin-top: 4px;
  font-size: 11px;
  border-collapse: collapse;
}
.frags td {
  padding: 0 10px 0 0;
}
.frags td.low {
  color: var(--scan-low);
}
.link {
  background: none;
  border: none;
  color: var(--accent);
  cursor: pointer;
  font-size: 11px;
  padding: 0 4px;
}
.check {
  font-size: 12px;
  display: flex;
  gap: 6px;
  align-items: center;
}
</style>

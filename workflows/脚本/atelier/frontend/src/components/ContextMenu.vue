<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'

import { useEscapeLayer } from '../composables/useEscapeLayer'

/**
 * 通用右键菜单（也叫上下文菜单）。
 *
 * 只负责三件事，业务语义全交给调用方：
 * · 贴在鼠标位置，越界时往回收（右下角右击不会把菜单顶出视口）；
 * · 点菜单外 / Esc / 滚动 / 窗口尺寸变化就关掉（菜单跟着页面滚会"漂"到别处）；
 * · 把点击的条目 `key` 抛回去，勾选态用 `checked`。
 *
 * 用声明式 `items` 而不是插槽：条目样式只写一份，也不会出现
 * 父组件 slot 内容拿不到 scoped 样式的问题。
 */
export interface ContextMenuItem {
  /** 回传给调用方的标识，如 `rating:nsfw` */
  key: string
  label: string
  /** 右侧灰色说明：作用范围、后果等 */
  hint?: string
  /** 危险操作（删除）用红色 */
  danger?: boolean
  disabled?: boolean
  /** 当前生效项打勾 */
  checked?: boolean
  /** 在这一条之前画分隔线 */
  separatorBefore?: boolean
}

const props = defineProps<{
  open: boolean
  /** 鼠标视口坐标 */
  x: number
  y: number
  items: ContextMenuItem[]
  /** 菜单顶部的小标题，如「已选 3 张」 */
  title?: string
}>()

const emit = defineEmits<{
  (e: 'select', key: string): void
  (e: 'close'): void
}>()

const menuRef = ref<HTMLElement | null>(null)
const pos = ref({ left: 0, top: 0 })

/** 留白：菜单贴到视口边缘时至少还能看到一圈背景，不像"被截断" */
const VIEWPORT_PAD = 8

async function place() {
  // 先渲染到鼠标位置之外量尺寸，再收回来 —— 只闪一帧，肉眼看不到
  pos.value = { left: props.x, top: props.y }
  await nextTick()
  const el = menuRef.value
  if (!el) return
  const width = el.offsetWidth
  const height = el.offsetHeight
  const maxLeft = Math.max(VIEWPORT_PAD, window.innerWidth - width - VIEWPORT_PAD)
  const maxTop = Math.max(VIEWPORT_PAD, window.innerHeight - height - VIEWPORT_PAD)
  pos.value = {
    left: Math.min(Math.max(VIEWPORT_PAD, props.x), maxLeft),
    top: Math.min(Math.max(VIEWPORT_PAD, props.y), maxTop),
  }
}

watch(
  () => [props.open, props.x, props.y] as const,
  ([open]) => {
    if (open) void place()
  },
  { immediate: true },
)

useEscapeLayer(
  () => props.open,
  () => emit('close'),
)

/** 点菜单外关闭：捕获阶段监听，避免被卡片自己的 click（打开灯箱）先吃掉。 */
function onPointerDown(event: PointerEvent) {
  if (!props.open) return
  const el = menuRef.value
  if (el && event.target instanceof Node && el.contains(event.target)) return
  emit('close')
}

/**
 * 滚动/缩放关闭。
 *
 * 菜单是相对视口定位的，页面一滚就和"右击的那张图"错位，
 * 与其跟着挪（需要监听所有滚动容器）不如直接关掉重开。
 * 菜单内部的滚动（条目多到要滚）不算，否则滚不动。
 */
function onViewportChange(event: Event) {
  if (!props.open) return
  const el = menuRef.value
  if (el && event.target instanceof Node && el.contains(event.target)) return
  emit('close')
}

function attach() {
  window.addEventListener('pointerdown', onPointerDown, true)
  window.addEventListener('scroll', onViewportChange, true)
  window.addEventListener('resize', onViewportChange)
  window.addEventListener('blur', onWindowBlur)
}

function detach() {
  window.removeEventListener('pointerdown', onPointerDown, true)
  window.removeEventListener('scroll', onViewportChange, true)
  window.removeEventListener('resize', onViewportChange)
  window.removeEventListener('blur', onWindowBlur)
}

function onWindowBlur() {
  emit('close')
}

watch(
  () => props.open,
  (open) => {
    if (open) attach()
    else detach()
  },
  { immediate: true },
)

onBeforeUnmount(detach)

function pick(item: ContextMenuItem) {
  if (item.disabled) return
  emit('select', item.key)
  emit('close')
}

const hasItems = computed(() => props.items.length > 0)
</script>

<template>
  <Teleport to="body">
    <div
      v-if="open && hasItems"
      ref="menuRef"
      class="ctx-menu"
      role="menu"
      :style="{ left: `${pos.left}px`, top: `${pos.top}px` }"
      @contextmenu.prevent
    >
      <div v-if="title" class="ctx-title">{{ title }}</div>
      <template v-for="item in items" :key="item.key">
        <div v-if="item.separatorBefore" class="ctx-sep" role="separator" />
        <button
          class="ctx-item"
          :class="{ danger: item.danger, checked: item.checked }"
          type="button"
          role="menuitem"
          :disabled="item.disabled"
          @click="pick(item)"
        >
          <span class="ctx-mark" aria-hidden="true">{{ item.checked ? '✓' : '' }}</span>
          <span class="ctx-label">{{ item.label }}</span>
          <span v-if="item.hint" class="ctx-hint">{{ item.hint }}</span>
        </button>
      </template>
    </div>
  </Teleport>
</template>

<style scoped>
/* body 下的浮层：层级要高过灯箱（灯箱 z-index 见其自身样式），
   否则在灯箱里右击会看不到菜单。 */
.ctx-menu {
  position: fixed;
  z-index: 4000;
  min-width: 208px;
  max-width: 320px;
  padding: 4px;
  border: 1px solid var(--border-strong);
  border-radius: var(--radius);
  background: var(--panel);
  box-shadow: var(--shadow-2);
}

.ctx-title {
  padding: 4px 10px 6px;
  font-size: var(--fs-xs);
  color: var(--muted);
  border-bottom: 1px solid var(--border);
  margin-bottom: 4px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.ctx-sep {
  height: 1px;
  margin: 4px 6px;
  background: var(--border);
}

.ctx-item {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
  padding: 6px 10px;
  border: 0;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--text);
  font-size: var(--fs-sm);
  text-align: left;
  cursor: pointer;
}

.ctx-item:hover:not(:disabled) {
  background: var(--primary-soft);
}

.ctx-item:disabled {
  color: var(--muted);
  cursor: default;
  opacity: 0.55;
}

.ctx-item.danger:hover:not(:disabled) {
  background: var(--danger-soft);
}

.ctx-mark {
  flex: none;
  width: 12px;
  color: var(--accent-link);
  font-weight: 700;
}

.ctx-label {
  flex: none;
  white-space: nowrap;
}

.ctx-hint {
  flex: 1;
  min-width: 0;
  text-align: right;
  font-size: var(--fs-xs);
  color: var(--muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
</style>

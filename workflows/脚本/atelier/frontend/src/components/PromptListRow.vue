<script setup lang="ts">
import type { PromptListItem } from '../api/types'
import Icon from './Icon.vue'

const props = defineProps<{
  item: PromptListItem
  active: boolean
  picked: boolean
  tags: string[]
}>()

const emit = defineEmits<{
  select: [id: number]
  toggle: [id: number]
  /** 右键 / 点「⋯」：视口坐标交给 ContextMenu 自己贴边收回 */
  context: [payload: { id: number; x: number; y: number }]
}>()

/** 行菜单的坐标取鼠标位置：右键在行内任何地方都能唤出，不用去瞄那个「⋯」 */
function openMenu(event: MouseEvent) {
  emit('context', { id: props.item.id, x: event.clientX, y: event.clientY })
}
</script>

<template>
  <div
    class="row"
    :data-id="item.id"
    :class="{ active, picked }"
    @click="$emit('select', item.id)"
    @contextmenu.prevent.stop="openMenu"
  >
    <button
      class="row-check"
      :class="{ on: picked }"
      :title="picked ? '取消选择' : '选择'"
      @click.stop="$emit('toggle', item.id)"
    >
      ✓
    </button>
    <div class="row-body">
      <div class="row-title">
        <span v-if="item.is_pinned" class="pin" title="置顶"><Icon name="pin" /></span>
        <span v-if="item.is_favorite" class="star" title="收藏">★</span>
        <span class="name">{{ item.name || `#${item.id}` }}</span>
        <span v-if="item.rating" class="rating">{{ '★'.repeat(item.rating) }}</span>
        <span
          v-if="item.content_rating === 'nsfw'"
          class="content-badge is-nsfw"
          title="内容分级 18+：安全模式下隐藏"
        >18+</span>
        <span
          v-else-if="item.content_rating === 'pending'"
          class="content-badge is-pending"
          title="待确认：命中敏感关键词但还没人工确认，安全模式同样隐藏"
        >待确认</span>
      </div>
      <div class="row-preview">{{ item.prompt_preview }}</div>
      <div class="row-meta">
        <span v-if="item.steps" class="badge">{{ item.steps }}步</span>
        <span v-if="item.sampler" class="sampler">{{ item.sampler }}</span>
        <span v-for="tag in tags" :key="tag" class="tag">{{ tag }}</span>
      </div>
    </div>
    <button
      class="row-menu"
      type="button"
      title="更多操作（右键这一行也能唤出）"
      aria-label="更多操作"
      @click.stop="openMenu"
      @contextmenu.prevent.stop="openMenu"
    >
      ⋯
    </button>
  </div>
</template>

<style scoped>
/* 内容分级徽标：紧跟在名称后面，比标签更靠前，一眼能看到待确认 */
.content-badge {
  flex: none;
  padding: 0 5px;
  border-radius: var(--radius-pill);
  font-size: var(--fs-xs);
  font-weight: 700;
  line-height: 16px;
  white-space: nowrap;
}

.content-badge.is-nsfw {
  background: var(--accent-red-soft);
  color: var(--accent-red-text);
}

.content-badge.is-pending {
  background: var(--danger-soft);
  color: var(--danger-text);
}

.row {
  display: flex;
  align-items: flex-start;
  gap: var(--gap-sm);
  border-bottom: 1px solid var(--border);
  padding: var(--gap-sm) var(--gap);
  transition:
    background-color var(--dur-fast) var(--ease),
    box-shadow var(--dur-fast) var(--ease);
  cursor: pointer;
}

.row:hover {
  background: var(--panel-2);
}

.row.active {
  background: var(--primary-soft);
  box-shadow: inset 2px 0 0 var(--primary);
}

.row.picked {
  background: color-mix(in srgb, var(--primary) 8%, transparent);
}

.row-check {
  flex: none;
  width: 18px;
  height: 18px;
  margin-top: 2px;
  display: grid;
  place-items: center;
  border-radius: 50%;
  border: 1px solid var(--border-strong);
  background: transparent;
  color: transparent;
  font-size: var(--fs-xs);
  transition:
    background-color var(--dur-fast) var(--ease),
    border-color var(--dur-fast) var(--ease),
    color var(--dur-fast) var(--ease);
}

.row:hover .row-check,
.row-check.on {
  border-color: var(--primary);
}

.row-check.on {
  background: var(--primary);
  color: rgb(255 255 255);
}

.row-body {
  flex: 1;
  min-width: 0;
}

/* 「⋯」：宽度常占、只在悬浮/选中时显形，避免鼠标扫过时整列文字左右跳。
   它和右键唤出的是同一张菜单，这里只是给不知道能右键的人一个可见入口。 */
.row-menu {
  flex: none;
  width: 16px;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--muted);
  font-size: var(--fs-sm);
  line-height: 18px;
  cursor: pointer;
  opacity: 0;
  transition: opacity var(--dur-fast) var(--ease);
}

.row:hover .row-menu,
.row.active .row-menu,
.row-menu:focus-visible {
  opacity: 1;
}

.row-menu:hover {
  color: var(--text);
}

.row-title {
  display: flex;
  align-items: center;
  gap: var(--gap-xs);
  font-size: var(--fs-sm);
  font-weight: 600;
}

.name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.pin,
.star {
  font-size: var(--fs-xs);
  color: var(--warn);
}

.rating {
  margin-left: auto;
  font-size: var(--fs-xs);
  color: var(--warn);
}

.row-preview {
  font-size: var(--fs-sm);
  color: var(--muted);
  line-height: var(--lh-lg);
  margin-top: 2px;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.row-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--gap-xs);
  margin-top: 5px;
  font-size: var(--fs-xs);
}

.row-meta .badge {
  margin: 0;
  min-width: 0;
  height: auto;
  padding: 1px 6px;
  border-radius: 4px;
  background: color-mix(in srgb, var(--success) 14%, transparent);
  color: var(--success);
}

.sampler {
  color: var(--muted);
}

.row-meta .tag {
  padding: 1px 6px;
  border-radius: 4px;
  background: color-mix(in srgb, var(--primary) 12%, transparent);
  color: var(--accent-link);
}
</style>

import { defineComponent, onMounted } from 'vue'
import { mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { useJobStream, IMAGES_CHANGED_EVENT } from './useJobStream'
import type { JobSnapshot } from '../api/types'

class FakeEventSource {
  static instances: FakeEventSource[] = []
  url: string
  closed = false
  onerror: ((event: Event) => void) | null = null
  private listeners = new Map<string, Array<(event: Event) => void>>()

  constructor(url: string) {
    this.url = url
    FakeEventSource.instances.push(this)
  }

  addEventListener(type: string, callback: (event: Event) => void) {
    const list = this.listeners.get(type) ?? []
    list.push(callback)
    this.listeners.set(type, list)
  }

  close() {
    this.closed = true
  }

  emit(type: string, data: unknown) {
    const event = { data: JSON.stringify(data) } as MessageEvent
    for (const callback of this.listeners.get(type) ?? []) callback(event)
  }
}

function snapshot(id: number): JobSnapshot {
  return {
    id,
    job_type: 'batch',
    status: 'running',
    title: '',
    total: 1,
    done_count: 0,
    error_count: 0,
    items: [],
    workflow_path: '',
    orientation: '',
    quality: '',
    extra: null,
    created_at: '',
    updated_at: '',
  }
}

afterEach(() => {
  FakeEventSource.instances = []
  vi.unstubAllGlobals()
})

describe('useJobStream', () => {
  it('订阅 snapshot/job 事件并在卸载时关闭连接', () => {
    vi.stubGlobal('EventSource', FakeEventSource)
    const received: JobSnapshot[] = []
    const Test = defineComponent({
      setup() {
        const stream = useJobStream((item) => received.push(item))
        onMounted(() => stream.open([1, 2]))
        return () => null
      },
    })

    const wrapper = mount(Test)
    const source = FakeEventSource.instances[0]
    // 单连接多路复用：底层始终订阅全部任务，由订阅者按 id 过滤。
    expect(source.url).toBe('/api/jobs/events')

    source.emit('snapshot', snapshot(1))
    source.emit('job', snapshot(2))
    source.emit('job', snapshot(3))
    expect(received.map((item) => item.id)).toEqual([1, 2])

    wrapper.unmount()
    expect(source.closed).toBe(true)
  })

  it('不传 ids 时订阅全部任务', () => {
    vi.stubGlobal('EventSource', FakeEventSource)
    const Test = defineComponent({
      setup() {
        const stream = useJobStream(() => {})
        onMounted(() => stream.open())
        return () => null
      },
    })
    const wrapper = mount(Test)
    expect(FakeEventSource.instances[0].url).toBe('/api/jobs/events')
    wrapper.unmount()
  })

  it('进度帧按 id 过滤后交给 onProgress，且不影响快照回调', () => {
    vi.stubGlobal('EventSource', FakeEventSource)
    const snapshots: number[] = []
    const progress: Array<[number, number]> = []
    const Test = defineComponent({
      setup() {
        const stream = useJobStream(
          (item) => snapshots.push(item.id),
          { onProgress: (e) => progress.push([e.job_id, e.progress.progress]) },
        )
        onMounted(() => stream.open([1]))
        return () => null
      },
    })
    const wrapper = mount(Test)
    const source = FakeEventSource.instances[0]
    source.emit('progress', { job_id: 1, progress: { progress: 9, max: 20, current_node: '3' } })
    source.emit('progress', { job_id: 2, progress: { progress: 1, max: 20, current_node: '3' } })
    expect(progress).toEqual([[1, 9]])
    expect(snapshots).toEqual([])
    wrapper.unmount()
  })

  it('图库变更信号：回调 + window 事件都要发出（横评与画廊各自失效）', () => {
    vi.stubGlobal('EventSource', FakeEventSource)
    const reasons: string[] = []
    const windowed: string[] = []
    const onWindow = (e: Event) => windowed.push((e as CustomEvent).detail?.reason ?? '')
    window.addEventListener(IMAGES_CHANGED_EVENT, onWindow)
    const Test = defineComponent({
      setup() {
        const stream = useJobStream(() => {}, { onImages: (reason) => reasons.push(reason) })
        onMounted(() => stream.open([1]))
        return () => null
      },
    })
    const wrapper = mount(Test)
    FakeEventSource.instances[0].emit('images', { reason: 'integrity' })
    expect(reasons).toEqual(['integrity'])
    expect(windowed).toEqual(['integrity'])
    window.removeEventListener(IMAGES_CHANGED_EVENT, onWindow)
    wrapper.unmount()
  })

  it('closeOnError 时错误后自动关闭', () => {
    vi.stubGlobal('EventSource', FakeEventSource)
    const errors: string[] = []
    const Test = defineComponent({
      setup() {
        const stream = useJobStream(() => {}, {
          closeOnError: true,
          onError: () => errors.push('error'),
        })
        onMounted(() => stream.open([1]))
        return () => null
      },
    })
    const wrapper = mount(Test)
    const source = FakeEventSource.instances[0]
    source.onerror?.(new Event('error'))
    expect(errors).toEqual(['error'])
    expect(source.closed).toBe(true)
    wrapper.unmount()
  })

  it('关闭后重新 open 仍能收到事件（第二批任务不能失联）', () => {
    vi.stubGlobal('EventSource', FakeEventSource)
    const received: number[] = []
    const Test = defineComponent({
      setup() {
        const stream = useJobStream((item) => received.push(item.id))
        onMounted(() => stream.open([1]))
        return { stream }
      },
      render: () => null,
    })
    const wrapper = mount(Test)
    FakeEventSource.instances[0].emit('job', snapshot(1))
    expect(received).toEqual([1])

    // 上一批全部结束 → 宿主断开连接；随后又提交了一批
    ;(wrapper.vm as unknown as { stream: { close(): void; open(ids: number[]): void } }).stream.close()
    ;(wrapper.vm as unknown as { stream: { close(): void; open(ids: number[]): void } }).stream.open([2])
    const reopened = FakeEventSource.instances[FakeEventSource.instances.length - 1]
    reopened.emit('job', snapshot(2))
    expect(received).toEqual([1, 2])
    wrapper.unmount()
  })
})

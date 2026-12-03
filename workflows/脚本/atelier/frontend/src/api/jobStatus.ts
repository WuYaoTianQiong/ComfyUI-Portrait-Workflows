/**
 * 任务状态的**唯一口径**。
 *
 * 这个集合原先在 `useGenerate` / `usePromptMatrix` / `recipeJobStream` 里各写过
 * 一次 `new Set(['done','error','cancelled','stopped'])`。三份一致纯属巧合 ——
 * 后端一旦新增终态（例如 `stopped` 之外的），漏改任何一处都会让"永远在跑"
 * 或者"提前收工"，而且都是很难复现的那种。
 *
 * 与后端 `app/services/job_state.py: TERMINAL` 对齐。
 */
export const TERMINAL_JOB_STATUSES: ReadonlySet<string> = new Set([
  'done',
  'error',
  'cancelled',
  'stopped',
])

export function isTerminalJobStatus(status: string): boolean {
  return TERMINAL_JOB_STATUSES.has(status)
}

/** 任务还没开始采样（在 ComfyUI 队列里等）。 */
export function isQueuedJobStatus(status: string): boolean {
  return status === 'queued' || status === 'pending'
}

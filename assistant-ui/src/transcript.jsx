// DSH Web components mounted in a single Lab feed. No connection to a DSH
// workspace, file service or command executor is needed by the browser.
import { Component, memo, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { MarkdownText } from '@deepseek-ai/dsh-client-ui-primitives/src/client/markdown/MarkdownText.tsx'
import { observeComposition } from '@deepseek-ai/dsh-client-ui-primitives/src/client/keyboard-composition.ts'
import { formatQuoteText } from '@deepseek-ai/dsh-client-ui-primitives/src/client/markdown/quote-text.ts'
import { TurnProcessNodeView } from '@deepseek-ai/dsh-client-ui-chat/src/client/chat/TurnProcessNodeView.tsx'
import { ScrollFollow, scrollMetrics } from '@deepseek-ai/dsh-client-ui-chat/src/client/chat/use-scroll-follow.ts'
import { readTextSelection, selectedText } from '@deepseek-ai/dsh-client-ui-chat/src/client/chat/text-selection.ts'
import { formatExactTokens, formatTokens } from '@deepseek-ai/dsh-client-ui-chat/src/client/chat/token-format.ts'
import { formatRunDuration } from '@deepseek-ai/dsh-client-ui-chat/src/client/chat/message-chrome.ts'
import { Copy } from './controls.jsx'
import { bindTriggers } from './triggers.js'

const labels = { code: { copyLabel: '复制', copiedLabel: '已复制' }, footnotes: '注释' }
const zh = {
  'duration.hourUnit': ' 小时 ', 'duration.minuteUnit': ' 分 ', 'duration.secondUnit': ' 秒',
  'message.stopped': '已停止', 'message.turnProcess.failed': '本轮未完成',
  'message.turnProcess.worked': '处理完成', 'message.turnProcess.took': '用时 ',
  'number.groupSeparator': ',',
}
const t = (id, args) => args ? args.value + (id === 'number.thousand' ? 'K' : 'M') : zh[id] || ''
const phases = {
  starting: '正在启动助手', waiting: '等待模型响应', thinking: '正在思考',
  tool: '准备调用工具', working: '正在整理工具结果', answer: '正在回复', stopping: '正在停止',
}

class PlainOnError extends Component {
  state = { failed: false }
  static getDerivedStateFromError() { return { failed: true } }
  render() {
    return this.state.failed ? <div className="dsh-plain">{this.props.text}</div> : this.props.children
  }
}

function Markdown({ text, streaming = false }) {
  return <PlainOnError text={text}>
    <MarkdownText text={text} labels={labels} streaming={streaming} textInteractionSource={!streaming} />
  </PlainOnError>
}

function description(step) {
  if (!step.ok) return step.error
  const pieces = []
  if (step.title) pieces.push(step.title)
  if (step.model_count != null) pieces.push(step.model_count + ' 个模型')
  if (step.dataset_count != null) pieces.push(step.dataset_count + ' 份题集')
  if (step.task_count != null) pieces.push(step.task_count + ' 题')
  if (step.version != null) pieces.push('草稿 v' + step.version)
  if (step.total != null) pieces.push(step.completed == null ? step.total + ' 项' : step.completed + ' / ' + step.total + ' 次运行')
  if (step.action_id) pieces.push('已提交确认申请')
  return pieces.join(' · ')
}

const Steps = memo(function Steps({ trace }) {
  return <ol className="dsh-steps" aria-label="工具调用记录">
    {trace.map((step, index) => <li key={index} className={'assistant-step' + (step.ok ? '' : ' failed')}>
      {step.note && <Markdown text={step.note} />}
      <div className="dsh-step-title">
        <span className="dsh-result" aria-label={step.ok ? '成功' : '失败'}>{step.ok ? '✓' : '×'}</span>
        <span>{step.label}</span>
        <small>{step.elapsed_ms ? step.elapsed_ms + ' ms' : '＜1 ms'}</small>
      </div>
      {description(step) && <p>{description(step)}</p>}
    </li>)}
  </ol>
})

function Live({ turn }) {
  const [clock, setClock] = useState(() => performance.now())
  const [start] = useState(() => performance.now() - turn.elapsed_ms)
  useEffect(() => {
    const id = setInterval(() => setClock(performance.now()), 1000)
    return () => clearInterval(id)
  }, [])
  const duration = formatRunDuration(Math.max(clock - start, turn.elapsed_ms), t).map(part => part.text).join('')
  return <div className="assistant-pulse">
    <span>{turn.stopping ? '正在停止，等待当前请求结束' : phases[turn.phase] || '处理中'}</span>
    <small>{duration}</small>
  </div>
}

function Process({ turn, latest }) {
  const [selected, setOpen] = useState(null)
  const running = turn.status === 'running'
  const reason = turn.status === 'stopped' ? 'aborted' : turn.status === 'error' ? 'error' : 'stop'
  const open = running || (selected ?? (reason !== 'stop' || (latest && turn.trace.length <= 4)))
  const node = {
    data: { turn: turn.id, messageCount: turn.usage.calls, toolCallCount: turn.trace.length, subagentCount: 0 },
    location: { kind: 'turn', turn: {
      status: 'closed', start: { time: 0 }, end: { time: turn.elapsed_ms, data: { reason: { kind: reason } } },
    } },
  }
  return <div className="dsh-process">
    {!running && <div className="dsh-summary">
      <TurnProcessNodeView node={node} t={t} turnProcess={{ open, setOpen, foldable: true, hasContent: true }} />
      <span>{turn.trace.length} 次工具调用</span>
    </div>}
    <div hidden={!open}><Steps trace={turn.trace} /></div>
  </div>
}

const Reply = memo(function Reply({ turn, latest }) {
  const running = turn.status === 'running'
  const usage = turn.usage
  const known = usage.input != null && usage.output != null
  const totals = known ? formatExactTokens(usage.input, t) + ' 输入 · ' + formatExactTokens(usage.output, t) + ' 输出' : ''
  return <>
    {turn.trace.length > 0 && <Process turn={turn} latest={latest} />}
    {turn.text && <div className="assistant-text">
      <Markdown text={turn.text} streaming={running} />
    </div>}
    {running && <Live turn={turn} />}
    {turn.error && <div role="alert" className="assistant-error">{turn.error}</div>}
    {turn.status === 'stopped' && <p className="helper">本轮已停止，已写入的草稿会保留。</p>}
    <div className="assistant-meta">
      {!running && turn.text && <Copy text={turn.text} title="复制回复原文" />}
      {!running && <button className="dsh-action" type="button" data-action="assistant-reuse" data-id={turn.id}>
        {turn.status === 'done' ? '重新编辑' : '编辑后重试'}
      </button>}
      <span>模型调用 {usage.calls} / {usage.limit} 次</span>
      {known && <span title={totals}>输入 {formatTokens(usage.input, t)} · 输出 {formatTokens(usage.output, t)} Token</span>}
      {!running && !turn.trace.length && <span>{Math.max(0.1, turn.elapsed_ms / 1000).toFixed(1)} 秒</span>}
    </div>
  </>
}, (a, b) => a.turn.id === b.turn.id && a.turn.revision === b.turn.revision && a.latest === b.latest)

export function mount(feed, jump, quote, insert, palette) {
  const roots = new Map()
  const follow = new ScrollFollow(true, 42)
  const unbind = follow.bind(feed)
  const composition = observeComposition(document)
  const events = new AbortController()
  const listen = (target, name, handler) => target.addEventListener(name, handler, { signal: events.signal })
  let selected = ''
  function readSelection() {
    const range = readTextSelection(feed, document.getSelection())
    selected = range ? selectedText(range) : ''
    quote.hidden = !selected
    if (selected) follow.setFollowing(false)
  }
  const toggle = () => { jump.hidden = !roots.size || follow.active || follow.nearBottom(scrollMetrics(feed)) }
  const bottom = behavior => {
    if (roots.size) follow.toBottom(feed, scrollMetrics(feed), behavior)
    toggle()
  }
  const observer = new ResizeObserver(() => {
    if (follow.active) bottom('instant')
    else toggle()
  })
  observer.observe(feed)
  listen(document, 'selectionchange', readSelection)
  listen(quote, 'mousedown', event => event.preventDefault())
  listen(quote, 'click', () => {
    if (selected && insert(formatQuoteText(selected))) document.getSelection()?.removeAllRanges()
  })
  listen(jump, 'click', () => bottom('smooth'))
  for (const name of ['wheel', 'touchstart', 'pointerdown', 'keydown']) {
    listen(feed, name, () => follow.interrupt(feed, scrollMetrics(feed)))
  }
  listen(feed, 'scroll', () => { follow.sample(scrollMetrics(feed)); toggle() })
  listen(feed, 'scrollend', () => { follow.settle(scrollMetrics(feed)); toggle() })
  return {
    guards: composition.guards,
    triggers: bindTriggers(palette, listen),
    render(slot, turn, latest) {
      if (!roots.has(slot)) {
        observer.observe(slot.closest('.assistant-turn'))
        roots.set(slot, createRoot(slot))
      }
      roots.get(slot).render(<Reply turn={turn} latest={latest} />)
    },
    drop(slot) {
      observer.unobserve(slot.closest('.assistant-turn'))
      roots.get(slot)?.unmount()
      roots.delete(slot)
      if (!roots.size) feed.scrollTop = 0
    },
    follow() { bottom('instant') },
    dispose() {
      observer.disconnect()
      events.abort()
      unbind()
      composition.dispose()
      for (const root of roots.values()) root.unmount()
      roots.clear()
    },
  }
}

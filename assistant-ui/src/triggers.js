// Use DSH's caret grammar and menu reducer. The candidate source is strictly
// Lab's public catalog in this tab; no filesystem or remote query is involved.
import { detectTrigger } from '@deepseek-ai/dsh-client-ui-input-trigger/src/core/detect.ts'
import { MENU_CLOSED, menuReduce, seedGroups } from '@deepseek-ai/dsh-client-ui-input-trigger/src/core/menu.ts'

export function bindTriggers({ input, menu, candidates, pick }, listen) {
  const source = 'lab'
  let state = MENU_CLOSED
  // A button may insert a temporary " @" at the caret. Discard just that
  // insertion when cancelled, without touching a manually typed mention.
  let inserted = null
  function close() {
    state = menuReduce(state, { type: 'close' })
    menu.hidden = true
    input.removeAttribute('aria-activedescendant')
    const marker = inserted
    inserted = null
    if (marker && marker.value === input.value) {
      input.setRangeText('', marker.start, marker.end, 'end')
      input.dispatchEvent(new Event('input', { bubbles: true }))
    }
  }
  function select(event) {
    state = menuReduce(state, event)
    for (const option of menu.querySelectorAll('[role=option]')) {
      const chosen = Number(option.dataset.index) === state.highlight?.index
      option.setAttribute('aria-selected', String(chosen))
      if (chosen) {
        input.setAttribute('aria-activedescendant', option.id)
        if (event.type === 'move') option.scrollIntoView({ block: 'nearest' })
      }
    }
  }
  function detect() {
    const { selectionStart, selectionEnd, value } = input
    if (inserted && inserted.value !== value) inserted = null
    if (selectionStart !== selectionEnd || input.disabled) return close()
    const hit = detectTrigger(value, selectionStart, { tier: 'plain' })
    if (!hit || (hit.trigger === '/' && hit.position !== 'leading')) return close()
    const items = candidates(hit.trigger, hit.query)
    if (!items.length) return close()
    state = seedGroups(menuReduce(state, { type: 'hit', hit }), [{ name: source }])
    state = menuReduce(state, { type: 'source-settled', source, items, generation: state.generation })
    const label = hit.trigger === '/' ? '快捷指令' : '引用题集、模型或实验'
    menu.setAttribute('aria-label', label)
    const heading = document.createElement('div')
    heading.className = 'assistant-menu-title'
    heading.textContent = label
    menu.replaceChildren(heading)
    items.forEach((item, index) => {
      const row = document.createElement('div')
      row.setAttribute('role', 'option')
      row.id = 'assistant-option-' + index
      row.dataset.index = String(index)
      for (const text of [item.kindLabel, item.name, item.hint]) {
        const part = document.createElement('span')
        part.textContent = text
        row.append(part)
      }
      row.title = item.name + ' · ' + item.hint
      menu.append(row)
    })
    menu.hidden = false
    menu.scrollTop = 0
    select({ type: 'hover', source, index: 0 })
  }
  function choose(index) {
    if (!state.open) return
    const item = state.groups[0]?.items[index]
    if (!item) return
    const { start, end } = state.hit.span
    const from = inserted?.start ?? start
    const replacement = pick(item)
    if (replacement === false) return
    inserted = null
    close()
    input.setRangeText(replacement, from, end, 'end')
    input.dispatchEvent(new Event('input', { bubbles: true }))
    input.focus({ preventScroll: true })
  }
  listen(input, 'input', e => { if (!e.isComposing) detect() })
  listen(input, 'click', detect)
  listen(input, 'compositionstart', close)
  listen(input, 'compositionend', detect)
  listen(input, 'blur', close)
  listen(menu, 'mousedown', e => e.preventDefault())
  listen(menu, 'pointermove', e => {
    const row = e.target.closest('[role=option]')
    if (row && Number(row.dataset.index) !== state.highlight?.index) {
      select({ type: 'hover', source, index: Number(row.dataset.index) })
    }
  })
  listen(menu, 'click', e => {
    const row = e.target.closest('[role=option]')
    if (row) choose(Number(row.dataset.index))
  })
  return {
    close,
    openReferences(insertion) {
      input.focus({ preventScroll: true })
      if (!insertion) return detect()
      const start = input.selectionStart
      input.setRangeText(insertion, start, start, 'end')
      inserted = { start, end: input.selectionStart, value: input.value }
      input.dispatchEvent(new Event('input', { bubbles: true }))
    },
    key(event) {
      if (!state.open) return false
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        select({ type: 'move', dir: event.key === 'ArrowDown' ? 1 : -1 })
      } else if (event.key === 'Escape') close()
      else if ((event.key === 'Tab' || event.key === 'Enter') && !event.shiftKey) choose(state.highlight?.index)
      else {
        if (['Home', 'End', 'ArrowLeft', 'ArrowRight'].includes(event.key)) close()
        return false
      }
      event.preventDefault()
      return true
    },
  }
}

// Boundaries between DSH primitives and the evaluation workspace.
import { useEffect, useMemo, useState } from 'react'
import { writeClipboard } from '@deepseek-ai/dsh-client-ui-primitives/src/client/clipboard.ts'
import { createLowlight } from 'lowlight'
import sql from 'highlight.js/lib/languages/sql'
import json from 'highlight.js/lib/languages/json'
import python from 'highlight.js/lib/languages/python'
import javascript from 'highlight.js/lib/languages/javascript'
import bash from 'highlight.js/lib/languages/bash'
import yaml from 'highlight.js/lib/languages/yaml'

const syntax = createLowlight({ sql, json, python, javascript, bash, yaml })

// Never resolve files or fetch user/model-authored images.
export const recoverLocalImages = root => root
export const classifyLinkPath = () => 'url'

export function IconChevronDownOutlineRegular({ className }) {
  return <svg className={className} width="14" height="14" viewBox="0 0 16 16" aria-hidden="true">
    <path d="m3 6 5 5 5-5" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
}

export function LinkIconMedium({ className }) {
  return <svg className={className} width="13" height="13" viewBox="0 0 16 16" aria-hidden="true">
    <path d="M4 12 12 4M5 4h7v7" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
}

export function Copy({ text, label = '复制', copied = '已复制', title = label }) {
  const [feedback, setFeedback] = useState('')
  useEffect(() => {
    if (!feedback) return
    const id = setTimeout(() => setFeedback(''), 1800)
    return () => clearTimeout(id)
  }, [feedback])
  async function copy() {
    try {
      if (await writeClipboard(text)) return setFeedback(copied)
    } catch {}
    setFeedback('请手动复制')
  }
  return <button type="button" onClick={copy} title={title} aria-label={title} className="dsh-action">
    <span aria-live="polite">{feedback || label}</span>
  </button>
}

// Emit only text and spans from the highlighter. Never mount source as HTML.
function tokens(nodes) {
  return nodes.map((node, index) => node.type === 'text' ? node.value :
    <span key={index} className={node.properties.className.join(' ')}>{tokens(node.children)}</span>)
}

export function CodeBlock({ code, lang, copyLabel, copiedLabel, streaming }) {
  const text = code.endsWith('\n') ? code.slice(0, -1) : code
  const name = (lang || 'text').toLowerCase()
  const [wrap, setWrap] = useState(false)
  const body = useMemo(() => {
    if (text.length < (streaming ? 4096 : 24000) && syntax.registered(name)) {
      try { return tokens(syntax.highlight(name, text).children) } catch {}
    }
    return text
  }, [text, name, streaming])
  return <div className="md-code-block">
    <div className="dsh-banner" data-code-block-banner="" data-text-interaction-exclude="">
      <span>{name}</span>
      <button type="button" className="dsh-action" aria-pressed={wrap} onClick={() => setWrap(!wrap)}>换行</button>
      <Copy text={text} label={copyLabel} copied={copiedLabel} title="复制代码" />
    </div>
    <pre tabIndex={0} data-code-block-content="" className={wrap ? 'dsh-wrap' : undefined}><code>{body}</code></pre>
  </div>
}

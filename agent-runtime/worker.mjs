// A fresh, in-memory DeepSeek Harness agent for one bounded user turn.
// Only the host can resolve a model connection, run a lab tool or grant approval.
import { randomUUID } from 'node:crypto'
import { createInterface } from 'node:readline'
import { Context } from '@deepseek-ai/cordis'
import AgentRegistry from '@deepseek-ai/dsh-agent'
import AgentLoop from '@deepseek-ai/dsh-agent-loop'
import LlmRuntime, { LlmAdapter } from '@deepseek-ai/dsh-llm'
import ToolsService from '@deepseek-ai/dsh-tools'
import * as native from '@deepseek-ai/dsh-tool-registry-native'
import SystemPrompt from '@deepseek-ai/dsh-system-prompt'
import SessionStore from '@deepseek-ai/dsh-session-store'
import SessionProjectionRegistry from '@deepseek-ai/dsh-session-projection'
import { SessionDataService, ArraySessionData } from '@deepseek-ai/dsh-session-data'
import { checkSessionLog } from '@deepseek-ai/dsh-session'

class MemorySessions extends SessionDataService {
  async createData(header) {
    const log = checkSessionLog(header.id, header, [], undefined, 'detached')
    return new ArraySessionData(log, this)
  }
}

const input = createInterface({ input: process.stdin, crlfDelay: Infinity })
const lines = input[Symbol.asyncIterator]()

function send(value) {
  process.stdout.write(JSON.stringify(value) + '\n')
}

async function receive() {
  const line = await lines.next()
  if (line.done) throw new Error('Host closed the turn')
  return JSON.parse(line.value)
}

// The native registry is serial. Requests and replies thus alternate on stdio.
async function request(value) {
  send(value)
  return await receive()
}

class LabModel extends LlmAdapter {
  answer = null

  async *stream({ messages, tools }) {
    const reply = await request({ type: 'model', messages, tools })
    const blocks = []
    if (reply.content) blocks.push({ type: 'text', text: reply.content })
    for (const call of reply.tool_calls || []) {
      blocks.push({
        type: 'tool-call',
        id: call.id,
        name: call.function.name,
        arguments: call.function.arguments,
      })
    }
    for (const [index, block] of blocks.entries()) {
      yield { type: 'block-start', index, blockType: block.type }
      yield { type: 'block-end', index, block }
    }
    const finished = !reply.tool_calls?.length
    this.answer = finished ? reply.content : null
    yield { type: 'finish', reason: { kind: finished ? 'stop' : 'tool-calls' } }
  }
}

async function run({ system, prompt, tools }) {
  const ctx = new Context()
  let handle
  try {
    for (const plugin of [MemorySessions, SessionProjectionRegistry, SessionStore, AgentRegistry, LlmRuntime]) {
      await ctx.plugin(plugin)
    }
    await ctx.plugin(SystemPrompt, { personaPrefix: system, includeRuntimeContext: false })
    await ctx.plugin(ToolsService)
    await ctx.plugin(native, { allow: tools.map(tool => tool.name) })
    await ctx.plugin(AgentLoop, { maxParallelToolCalls: 1 })
    for (const tool of tools) {
      ctx.tools.register({
        ...tool,
        output: { schema: { type: 'string' }, render: (_, text) => [{ type: 'text', text }] },
        async execute(args) {
          const value = await request({ type: 'tool', name: tool.name, args })
          return JSON.stringify(value)
        },
      })
    }
    const model = new LabModel()
    ctx.llm.registerAdapter(['lab'], model)
    handle = await ctx.agents.create({
      sessionId: randomUUID(),
      agentOptions: { provider: 'lab', model: 'selected' },
    })
    handle.agent.followup({
      id: randomUUID(),
      role: 'user',
      source: { kind: 'user' },
      content: [{ type: 'text', text: prompt }],
    })
    await handle.agent.whenIdle()
    if (!model.answer) throw new Error('Turn did not finish')
    return model.answer
  } finally {
    await handle?.dispose()
    await ctx.fiber.dispose()
  }
}

try {
  send({ type: 'ready', protocol: 1 })
  const init = await receive()
  if (init.type !== 'check') send({ type: 'done', text: await run(init) })
} catch {
  // Never echo provider data or prompt content into a log or the wire protocol.
  send({ type: 'error' })
  process.exitCode = 1
} finally {
  input.close()
  process.stdin.unref()
}

import { createServer } from 'node:http';

const model = 'agc-smoke';
const workspace = process.env.OPENCLAW_WORKSPACE ?? '/workspace';
const actions = {
  OPENCLAW_AGC_FIRST: "printf '%s\\n' 'exports.sum = (a, b) => a + b;' > sum.cjs && node --test sum.test.cjs && printf '%s\\n' 'OPENCLAW_AGC_FIRST_42' > result.txt && cat result.txt",
  OPENCLAW_AGC_RESUME: "node --test sum.test.cjs && cat result.txt && printf '%s\\n' 'OPENCLAW_AGC_RESUME_42' >> result.txt && tail -n 1 result.txt",
  OPENCLAW_AGC_SECOND: "test ! -e result.txt && printf '%s\\n' 'OPENCLAW_AGC_SECOND_42' > result.txt && cat result.txt",
};
const asText = (m) => typeof m.content === 'string' ? m.content : (m.content ?? []).map(part => part.text ?? '').join('\n');

function makeReply(body) {
  const messages = body.messages ?? [];
  const lastUser = messages.findLastIndex(message => message.role === 'user' &&
    Object.keys(actions).some(name => asText(message).includes(name)));
  const key = Object.keys(actions).find(name => asText(messages[lastUser] ?? {}).includes(name));
  const marker = key && key+'_42';
  const tool = messages.slice(lastUser+1).findLast(message => message.role === 'tool');
  if (key) console.log(JSON.stringify({action:key, stage:tool?'tool-result':'request',
    markerSeen:tool ? asText(tool).includes(marker) : false}));
  if (key && tool) return { delta: { content: asText(tool).includes(marker) ? marker : 'Tool did not return the expected marker.' }, finish: 'stop' };
  const exec = body.tools?.find(item => item.function?.name === 'exec');
  if (key && exec) return { delta: { tool_calls: [{ index: 0, id: 'call_agc_smoke', type: 'function',
    function: { name: 'exec', arguments: JSON.stringify({ title: 'AGC worktree test', command: actions[key], workdir: workspace, timeoutSeconds: 30, awaitResults: true }) } }] }, finish: 'tool_calls' };
  return { delta: { content: key ? 'Fixture recognized the action but exec was not offered.' : 'OpenClaw AGC fixture ready.' }, finish: 'stop' };
}

createServer(async (req, res) => {
  if (req.url === '/health') return res.end('ok');
  if (req.url === '/v1/models') {
    res.setHeader('content-type', 'application/json');
    return res.end(JSON.stringify({ object: 'list', data: [{ id: model, object: 'model', owned_by: 'agc-fixture' }] }));
  }
  if (req.url !== '/v1/chat/completions' || req.method !== 'POST') return res.writeHead(404).end();
  try {
    let input = '';
    for await (const chunk of req) {
      input += chunk;
      if (input.length > 512 * 1024) return res.writeHead(413).end();
    }
    const body = JSON.parse(input);
    const { delta, finish } = makeReply(body);
    const meta = { id: 'chatcmpl-agc-smoke', created: Math.floor(Date.now()/1000), model };
    if (body.stream) {
      const chunk = (d, reason = null) => JSON.stringify({ ...meta, object: 'chat.completion.chunk',
        choices: [{ index: 0, delta: d, finish_reason: reason }] });
      res.writeHead(200, { 'content-type':'text/event-stream','cache-control':'no-cache' });
      res.write('data: '+chunk({role:'assistant'})+'\n\n');
      res.write('data: '+chunk(delta)+'\n\n');
      res.write('data: '+chunk({},finish)+'\n\n');
      res.end('data: [DONE]\n\n');
    } else {
      const message = { role:'assistant', content:delta.content ?? null,
        ...(delta.tool_calls ? { tool_calls: delta.tool_calls.map(({index, ...tool}) => tool) } : {}) };
      res.setHeader('content-type','application/json');
      res.end(JSON.stringify({ ...meta, object:'chat.completion', choices:[{ index:0, message, finish_reason:finish }] }));
    }
  } catch {
    if (!res.headersSent) res.writeHead(400);
    res.end();
  }
}).listen(8080, '0.0.0.0');

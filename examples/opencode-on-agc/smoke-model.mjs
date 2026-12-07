import { createServer } from 'node:http';

const model = 'agc-smoke';
const marks = ['OPENCODE_AGC_A_FIRST', 'OPENCODE_AGC_B_FIRST', 'OPENCODE_AGC_B_DURING', 'OPENCODE_AGC_A_RESUME', 'OPENCODE_AGC_PAUSE_FIRST', 'OPENCODE_AGC_PAUSE_RESUME'];
const text = message => typeof message?.content === 'string'
  ? message.content
  : (message?.content ?? []).map(part => part.text ?? '').join('\n');

function reply(input) {
  const messages = input.messages ?? [];
  const requestIndex = messages.findLastIndex(message =>
    message.role === 'user' && marks.some(mark => text(message).includes(mark)));
  const marker = marks.find(mark => text(messages[requestIndex]).includes(mark));
  if (!marker) return { delta: { content: 'AGC OpenCode fixture' }, finish: 'stop' };

  const expected = marker + '_42';
  const lastTool = messages.slice(requestIndex + 1).findLast(message => message.role === 'tool');
  if (lastTool) {
    const observed = text(lastTool).includes(expected);
    console.log(JSON.stringify({ marker, stage: 'tool-result', observed }));
    return { delta: { content: observed ? expected : 'Demo tool did not return its expected marker.' }, finish: 'stop' };
  }

  const shell = input.tools?.find(tool => ['shell', 'bash'].includes(tool.function?.name));
  if (!shell) {
    console.log(JSON.stringify({ marker, stage: 'missing-shell', tools: (input.tools ?? []).map(tool => tool.function?.name) }));
    return { delta: { content: 'AGC workspace test' }, finish: 'stop' };
  }
  const initial = marker.endsWith('_FIRST');
  const patch = initial ? "sed 's/ - / + /' sum.sh > sum.fixed && mv sum.fixed sum.sh && " : '';
  const command = patch + "sh ./sum.test.sh && printf '%s\\n' '" + expected +
    "' " + (initial ? '>' : '>>') + ' demo-result.txt && cat demo-result.txt';
  const properties = shell.function.parameters?.properties ?? {};
  console.log(JSON.stringify({ marker, stage: 'shell', fields: Object.keys(properties) }));
  const argumentsForTool = { command, description: 'Run the AGC addition test' };
  if ('timeout' in properties) argumentsForTool.timeout = 15000;
  return { delta: { tool_calls: [{ index: 0, id: 'call_agc_' + marker.toLowerCase(), type: 'function',
    function: { name: shell.function.name, arguments: JSON.stringify(argumentsForTool) } }] }, finish: 'tool_calls' };
}

createServer(async (request, response) => {
  if (request.url === '/health') return response.end('ok');
  if (request.url === '/v1/models') {
    response.setHeader('content-type', 'application/json');
    return response.end(JSON.stringify({ object: 'list', data: [{ id: model, object: 'model' }] }));
  }
  if (request.method !== 'POST' || request.url !== '/v1/chat/completions') {
    return response.writeHead(404).end();
  }
  try {
    let input = '';
    for await (const part of request) {
      input += part;
      if (input.length > 512 * 1024) return response.writeHead(413).end();
    }
    const body = JSON.parse(input);
    const { delta, finish } = reply(body);
    const base = { id: 'agc-fixture', created: Math.floor(Date.now() / 1000), model };
    if (body.stream) {
      response.writeHead(200, { 'content-type': 'text/event-stream', 'cache-control': 'no-cache' });
      for (const [data, reason] of [[{ role: 'assistant' }, null], [delta, null], [{}, finish]]) {
        response.write('data: ' + JSON.stringify({ ...base, object: 'chat.completion.chunk',
          choices: [{ index: 0, delta: data, finish_reason: reason }] }) + '\n\n');
      }
      return response.end('data: [DONE]\n\n');
    }
    response.setHeader('content-type', 'application/json');
    response.end(JSON.stringify({ ...base, object: 'chat.completion', choices: [{ index: 0,
      message: { role: 'assistant', ...delta }, finish_reason: finish }] }));
  } catch {
    if (!response.headersSent) response.writeHead(400);
    response.end();
  }
}).listen(Number(process.env.PORT || 8080), '0.0.0.0');

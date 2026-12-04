import { createServer } from "node:http";

const model = "agc-smoke";
const commandPattern = /PAPERCLIP_AGC_(FIRST|SECOND)_42/;

function contentText(message) {
  if (typeof message.content === "string") return message.content;
  return (message.content ?? []).map((part) => part.text ?? "").join("\n");
}

function fixture(body) {
  const messages = body.messages ?? [];
  const bash = body.tools?.find((tool) => tool.function?.name === "bash");

  const prompt = messages.filter((message) => message.role === "user").map(contentText).join("\n");
  if (!bash || /Respond with hello\./i.test(prompt)) return { delta: { content: "hello" }, finish: "stop" };
  const match = prompt.match(commandPattern);
  if (!match) return { delta: { content: "The fixture requires the exact AGC smoke command." }, finish: "stop" };
  const marker = match[0];
  const result = messages.findLast((message) => message.role === "tool");
  if (result) {
    const content = contentText(result).includes(marker) ? marker : "AGC smoke command did not return its marker.";
    return { delta: { content }, finish: "stop" };
  }

  const command = `printf 'exports.sum = (a, b) => a + b;\n' > sum.cjs && node --test sum.test.cjs && printf '%s\n' '${marker}' > result.txt && cat result.txt`;
  const args = { command, description: "Fix the fixture and verify its test", timeout: 30000 };
  return {
    delta: { tool_calls: [{ index: 0, id: "call_agc_smoke", type: "function",
      function: { name: "bash", arguments: JSON.stringify(args) } }] },
    finish: "tool_calls",
  };
}

const server = createServer(async (req, res) => {
  if (req.url === "/health") {
    res.end("ok");
    return;
  }
  if (req.url === "/v1/models" && req.method === "GET") {
    res.setHeader("content-type", "application/json");
    res.end(JSON.stringify({ object: "list", data: [{ id: model, object: "model", owned_by: "agc-fixture" }] }));
    return;
  }
  if (req.url !== "/v1/chat/completions" || req.method !== "POST") {
    res.writeHead(404).end();
    return;
  }
  try {
    let input = "";
    for await (const chunk of req) {
      input += chunk;
      if (input.length > 256 * 1024) {
        res.writeHead(413).end();
        return;
      }
    }
    const body = JSON.parse(input);
    const { delta, finish } = fixture(body);
    const meta = { id: "chatcmpl-agc-smoke", created: Math.floor(Date.now() / 1000), model };
    if (body.stream) {
      const chunk = (d, reason = null) => JSON.stringify({
        ...meta, object: "chat.completion.chunk", choices: [{ index: 0, delta: d, finish_reason: reason }],
      });
      res.writeHead(200, { "content-type": "text/event-stream", "cache-control": "no-cache" });
      res.write(`data: ${chunk({ role: "assistant" })}\n\n`);
      res.write(`data: ${chunk(delta)}\n\n`);
      res.write(`data: ${chunk({}, finish)}\n\n`);
      res.end("data: [DONE]\n\n");
    } else {
      const message = { role: "assistant", content: delta.content ?? null };
      if (delta.tool_calls) message.tool_calls = delta.tool_calls.map(({ index, ...tool }) => tool);
      res.setHeader("content-type", "application/json");
      res.end(JSON.stringify({ ...meta, object: "chat.completion",
        choices: [{ index: 0, message, finish_reason: finish }] }));
    }
  } catch {
    if (!res.headersSent) res.writeHead(400);
    res.end();
  }
});
server.listen(8080, "0.0.0.0");

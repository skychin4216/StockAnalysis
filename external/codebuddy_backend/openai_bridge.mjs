// CodeBuddy <-> OpenAI 兼容桥（极简）
// 用途：让 StockAnalysis 的 Python responder（ai_client.chat_with_tools，OpenAI 兼容协议）
//       在不改动任何客户端代码的前提下，把"大脑"切换到 CodeBuddy Agent SDK。
//
// 仅依赖 express + @tencent-ai/agent-sdk（不引入 better-sqlite3 / React）。
// 鉴权：读环境变量 CODEBUDDY_API_KEY（已在用户环境变量中设置，不落文件、不进 git）。
// 启动：node openai_bridge.mjs   （PORT 默认 8787）
//
// 路由：POST /v1/chat/completions  （与 OpenAI 同路径，ai_config 的 base_url 指向 http://127.0.0.1:8787/v1/）
import express from "express";
import { query } from "@tencent-ai/agent-sdk";

const app = express();
app.use(express.json());

const PORT = Number(process.env.PORT) || 8787;
const DEFAULT_MODEL = process.env.CODEBUDDY_MODEL || "claude-sonnet-4";

// 出于安全：agent 可在本机执行工具，但 cwd 限定在桥目录，避免误改 StockAnalysis 仓库。
const SAFE_CWD = process.env.CODEBUDDY_CWD || process.cwd();

app.post("/v1/chat/completions", async (req, res) => {
  try {
    const { messages, model, tools } = req.body || {};
    if (!Array.isArray(messages) || messages.length === 0) {
      return res.status(400).json({ error: "messages required" });
    }
    const sys = messages.find((m) => m.role === "system");
    const systemPrompt =
      sys && typeof sys.content === "string"
        ? sys.content
        : "你是 AutoQuant 量化交易助手，用中文简洁回答用户的开放式问题。";
    const lastUser = [...messages].reverse().find((m) => m.role === "user");
    const prompt = lastUser
      ? typeof lastUser.content === "string"
        ? lastUser.content
        : JSON.stringify(lastUser.content)
      : JSON.stringify(messages[messages.length - 1].content);
    const selectedModel = model || DEFAULT_MODEL;

    // 开放式问答：不把本地工具交给 CodeBuddy（tools 忽略，直接自然语言作答）。
    let full = "";
    const stream = query({
      prompt: String(prompt),
      options: {
        cwd: SAFE_CWD,
        model: selectedModel,
        maxTurns: 3,
        systemPrompt,
        permissionMode: "bypassPermissions",
      },
    });

    for await (const msg of stream) {
      if (msg.type === "assistant") {
        const content = msg.message && msg.message.content;
        if (typeof content === "string") {
          full += content;
        } else if (Array.isArray(content)) {
          for (const b of content) if (b && b.type === "text") full += b.text;
        }
      } else if (msg.type === "result") {
        const r = msg.result;
        if (typeof r === "string" && r.length > full.length) full = r;
      }
    }

    res.json({
      id: "cb-" + Date.now(),
      object: "chat.completion",
      created: Math.floor(Date.now() / 1000),
      model: selectedModel,
      choices: [
        {
          index: 0,
          message: { role: "assistant", content: full || "(CodeBuddy 无回复)" },
          finish_reason: "stop",
        },
      ],
      usage: { prompt_tokens: 0, completion_tokens: 0, total_tokens: 0 },
    });
  } catch (e) {
    console.error("[codebuddy-bridge] error:", e);
    res.status(500).json({ error: String((e && e.message) || e) });
  }
});

app.get("/health", (_req, res) => res.json({ status: "ok" }));

app.listen(PORT, () =>
  console.log(
    `[codebuddy-bridge] OpenAI 兼容端点已启动: http://127.0.0.1:${PORT}/v1/chat/completions`
  )
);

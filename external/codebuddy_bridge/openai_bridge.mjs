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
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { query } from "@tencent-ai/agent-sdk";

const app = express();
app.use(express.json());

// 2026-12-28：多账户 JSON（仓库外 ~/.codebuddy/accounts.json，不进 git）
// 支持两种用法：① 改 active 后重启桥 → 默认用该账户；② 请求体带 account → 逐请求切换，
// 因此 Tanks / skychin 可同时配置、同时使用。密钥只传给 SDKEnv，绝不写日志。
const ACCOUNTS_JSON =
  process.env.CODEBUDDY_ACCOUNTS_JSON ||
  path.join(os.homedir(), ".codebuddy", "accounts.json");
let accountsDoc = { active: "", environment: "internal", accounts: {} };
function loadAccounts() {
  try {
    accountsDoc = JSON.parse(fs.readFileSync(ACCOUNTS_JSON, "utf8")) || accountsDoc;
    accountsDoc.accounts = accountsDoc.accounts || {};
  } catch (_e) {
    // 配置文件不存在时保持空，回落进程环境变量
  }
}
loadAccounts();
// 文件变更自动重载（改 JSON 后无需重启桥）
try { fs.watchFile(ACCOUNTS_JSON, { interval: 2000 }, loadAccounts); } catch (_e) {}
function pickAccount(reqAccount) {
  const name = reqAccount || process.env.CODEBUDDY_ACCOUNT || accountsDoc.active;
  const cfg = accountsDoc.accounts && accountsDoc.accounts[name];
  const env = String((cfg && cfg.environment) || accountsDoc.environment || "internal");
  return {
    name: name || "(env)",
    environment: env,
    apiKey: (cfg && cfg.api_key) || process.env.CODEBUDDY_API_KEY || "",
    env: {
      CODEBUDDY_ENVIRONMENT: env,
      CODEBUDDY_INTERNET_ENVIRONMENT:
        (cfg && cfg.internet_environment) || env,
      ...(cfg && cfg.api_key ? { CODEBUDDY_API_KEY: cfg.api_key } : {}),
    },
  };
}

const PORT = Number(process.env.PORT) || 8787;
const DEFAULT_MODEL = process.env.CODEBUDDY_MODEL || "glm-5.3";

// 出于安全：agent 可在本机执行工具，但 cwd 限定在桥目录，避免误改 StockAnalysis 仓库。
const SAFE_CWD = process.env.CODEBUDDY_CWD || process.cwd();

app.post("/v1/chat/completions", async (req, res) => {
  try {
    const { messages, model, tools, account } = req.body || {};
    if (!Array.isArray(messages) || messages.length === 0) {
      return res.status(400).json({ error: "messages required" });
    }
    const sys = messages.find((m) => m.role === "system");
    // ★ 2026-09-26 修复 APK「中继超时(90s)」：在系统提示里强制纯问答、禁止调工具，
    //   降低 CodeBuddy 在带历史上下文的开放式问题里反复尝试调用工具→被 deny→重试的死循环。
    const baseSys =
      sys && typeof sys.content === "string"
        ? sys.content
        : "你是 AutoQuant 量化交易助手，用中文简洁回答用户的开放式问题。";
    const systemPrompt = baseSys + "\n\n[约束] 当前为纯问答模式，禁止调用任何工具/函数，直接用中文文字作答。";
    const lastUser = [...messages].reverse().find((m) => m.role === "user");
    const prompt = lastUser
      ? typeof lastUser.content === "string"
        ? lastUser.content
        : JSON.stringify(lastUser.content)
      : JSON.stringify(messages[messages.length - 1].content);
    const selectedModel = model || DEFAULT_MODEL;
    const acct = pickAccount(account);
    if (account && account !== accountsDoc.active) {
      console.log("[codebuddy-bridge] 按请求切换账户:", acct.name);
    }

    // 开放式问答：不把本地工具交给 CodeBuddy（tools 忽略，直接自然语言作答）。
    let full = "";
    const stream = query({
      prompt: String(prompt),
      options: {
        cwd: SAFE_CWD,
        model: selectedModel,
        maxTurns: 12,
        systemPrompt,
        permissionMode: "bypassPermissions",
        // 纯问答模式：拒绝所有工具调用，强制 CodeBuddy 仅用文字回答（避免调文件/命令陷入循环）。
        canUseTool: async () => ({
          behavior: "deny",
          message: "当前为纯问答模式，不允许调用工具，请直接用文字回答。",
        }),
        // 国内站(codebuddy.cn) key：environment=internal；海外站(codebuddy.ai)用 external。
        environment: acct.environment,
        // 官方 SDK env 选项：逐请求注入账户密钥，避免并发请求间 process.env 互相覆盖。
        env: acct.env,
      },
    });

    // ★ 2026-09-26 服务端总超时护栏（默认 75s，可用 CB_BRIDGE_GUARD_MS 覆盖）：
    //   CodeBuddy Agent 在复杂上下文下可能陷入多轮循环、直到 SDK 抛 Max turns 才停，
    //   耗时远超 APK 的 90s 轮询窗口 → 手机会报「中继超时」。
    //   护栏触发即返回已累积内容（降级），保证 90s 内必有回执；后台 stream 继续跑但不阻塞响应。
    const GUARD_MS = Number(process.env.CB_BRIDGE_GUARD_MS) || 75000;
    const guard = new Promise((_, rej) =>
      setTimeout(() => rej(new Error("bridge_guard_timeout")), GUARD_MS)
    );
    try {
      await Promise.race([
        (async () => {
          for await (const msg of stream) {
            if (msg.type === "assistant") {
              const content = msg.message && msg.message.content;
              if (typeof content === "string") full += content;
              else if (Array.isArray(content))
                for (const b of content) if (b && b.type === "text") full += b.text;
            } else if (msg.type === "result") {
              const r = msg.result;
              if (typeof r === "string" && r.length > full.length) full = r;
            }
          }
        })(),
        guard,
      ]);
    } catch (e) {
      const em = String((e && e.message) || e);
      if (em.includes("bridge_guard_timeout"))
        console.warn("[codebuddy-bridge] 护栏触发，降级返回已累积内容(长度=" + full.length + ")");
      else if (em.includes("Max turns"))
        console.warn("[codebuddy-bridge] Max turns 超出，降级返回已累积内容(长度=" + full.length + ")");
      else throw e; // 其它错误照常上抛到 500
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

app.get("/health", (_req, res) => res.json({
  status: "ok", active: accountsDoc.active,
  accounts: Object.keys(accountsDoc.accounts || {}),
}));

app.listen(PORT, () =>
  console.log(
    `[codebuddy-bridge] OpenAI 兼容端点已启动: http://127.0.0.1:${PORT}/v1/chat/completions｜账户JSON=${ACCOUNTS_JSON}｜默认=${accountsDoc.active || "(env)"}`
  )
);

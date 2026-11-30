# Hello AgentScope (中文) 🇨🇳

## 一个完整的中文入门级多 Agent 应用示例

This example demonstrates a complete working multi-agent application with Chinese documentation, suitable for beginners who want to learn AgentScope in their native language.

### 特性 Features

- ✅ 完整的中英文双语注释
- ✅ ReAct Agent + User Agent 对话循环
- ✅ Python 代码执行工具集成
- ✅ 异步运行时（async/await）
- ✅ 内存记忆管理
- ✅ 支持 DashScope / OpenAI / Gemini 等任意 LLM 后端

### 前置要求 Prerequisites

- Python 3.11+
- `DASHSCOPE_API_KEY` 环境变量（或其他模型提供商的 API Key）

### 安装 Install

```bash
pip install agentscope aiohttp
```

### 运行 Run

```bash
export DASHSCOPE_API_KEY="your-api-key"
python main.py
```

试试问 Friday：*帮我算一下斐波那契数列前 10 项*

---

## How to Contribute

Want to add more examples? Follow the [AgentScope Samples Contributing Guide](https://github.com/agentscope-ai/agentscope-samples/blob/main/CONTRIBUTING.md):

1. Fork this repository
2. Create a feature branch: `git checkout -b feat/hello-agentscope-zh`
3. Add your files under `examples/<your-example-name>/`
4. Commit changes: `git commit -m "feat(examples): add hello-agentscope-zh example"`
5. Push and open a Pull Request

### Example Structure

```
hello-agentscope-zh/
├── main.py          # Main application script
├── README.md        # This file
├── requirements.txt # Dependencies
└── .gitignore       # Ignore state files, env files
```

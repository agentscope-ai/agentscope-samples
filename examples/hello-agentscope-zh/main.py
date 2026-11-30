"""
AgentScope Chinese Getting Started Example (中文入门示例)

This example demonstrates a complete working multi-agent application:
- A ReAct Agent with Python code execution tool
- A User Agent for human interaction
- Full conversation loop with async/await

Run with: python main.py

Requires: pip install agentscope aiohttp
Environment variable: DASHSCOPE_API_KEY="your-key"
"""

import asyncio
import os

from agentscope.agent import ReActAgent, UserAgent
from agentscope.model import DashScopeChatModel
from agentscope.memory import InMemoryMemory
from agentscope.tool import Toolkit, execute_python_code


async def main():
    # 1. Configure LLM model
    model = DashScopeChatModel(
        api_key=os.environ.get("DASHSCOPE_API_KEY", "demo-key"),
        model_name="qwen-max",  # Can also use qwen-plus, qwen-turbo
    )

    # 2. Initialize in-memory storage for conversation history
    memory = InMemoryMemory()

    # 3. Create toolkit and register built-in code execution tool
    toolkit = Toolkit()
    toolkit.register_tool_function(execute_python_code)

    # 4. Create AI assistant agent
    assistant_agent = ReActAgent(
        name="Friday",
        model=model,
        memory=memory,
        toolkit=toolkit,
        system_prompt=(
            "你是一个乐于助人的 AI 助手。\n"
            "当用户询问计算问题时，编写并运行 Python 代码来回答。\n"
            "用中文回复，保持简洁清晰。"
        ),
    )

    # 5. Create user proxy agent (reads terminal input)
    user_agent = UserAgent(name="User")

    # 6. Conversation loop
    msg = None
    print("🤖 Friday Agent is ready! (type 'exit' to quit)\n")

    while True:
        # Process message with assistant
        msg = await assistant_agent(msg)
        print(f"\n🤖 {msg.get_text_content()}\n")

        # Get human input
        msg = await user_agent(msg)
        if msg.get_text_content().strip().lower() in ("exit", "quit", "bye"):
            print("\n👋 Session ended. Bye!\n")
            break


if __name__ == "__main__":
    asyncio.run(main())

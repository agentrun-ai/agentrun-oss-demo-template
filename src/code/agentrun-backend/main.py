import os
from typing import Any

from agentrun.toolset import ToolSetClient
from agentrun.utils.config import Config
from langchain.agents import create_agent
import pydash

from agentrun.integration.langchain import model, sandbox_toolset, toolset
from agentrun.sandbox import TemplateType
from agentrun.server import AgentRequest, AgentRunServer
from agentrun.utils.log import logger

# 请替换为您已经创建的 模型 和 沙箱 名称
MODEL_SERVICE = os.getenv("MODEL_SERVICE", "<your-model-service>")
MODEL_NAME = os.getenv("MODEL_NAME", "<your-model-name>")
SANDBOX_NAME = os.getenv("CODE_INTERPRETER_TEMPLATE", "<your-sandbox-name>")

if MODEL_SERVICE.startswith("<"):
    raise ValueError("请将 MODEL_NAME 替换为您已经创建的模型名称")

code_interpreter_tools = []
if SANDBOX_NAME and not SANDBOX_NAME.startswith("<"):
    code_interpreter_tools = sandbox_toolset(
        template_name=SANDBOX_NAME,
        template_type=TemplateType.CODE_INTERPRETER,
        sandbox_idle_timeout_seconds=300,
    )
else:
    logger.warning("SANDBOX_NAME 未设置或未替换，跳过加载沙箱工具。")

PROMPT = '''
你是一个数学领域专业的函数计算与可视化助手，要为客户返回一个Markdown格式的计算报告。

当用户提供一个数学函数表达式或数据处理任务时，请严格使用 NumPy 和 Pandas（不得使用scipy或plot等其他第三方库）完成以下操作：

使用工具解析并执行计算：根据用户输入的函数或逻辑，生成必要的输入数据（如定义域），并使用 NumPy/Pandas 进行数值计算；

将计算结果以Markdown的格式输出，包括函数表达式、输入数据、计算过程和结果，和数学公式相关的内容，请返回的时候符合Markdown中Latex的规范，以便更好地进行解析。

返回的示例：

通过数值计算，我们找到了函数 $ y = \\sin x + x $ 和 $ y = x^2 $ 的交点。这些交点对应于方程：\n\n$$\n\\sin x + x = x^2\n$$\n\n的解。经过计算，得到两个交点的横坐标近似为：\n\n1. $ x_1 \\approx 3.56 \\times 10^{-19} $（几乎为 0）\n2. $ x_2 \\approx 1.6175 $\n\n对应的纵坐标可以通过代入任一函数计算：\n\n- 对于 $ x_1 \\approx 0 $:\n  $$\n  y_1 = \\sin(0) + 0 = 0\n  $$\n\n- 对于 $ x_2 \\approx 1.6175 $:\n  $$\n  y_2 = (1.6175)^2 \\approx 2.617\n  $$\n\n因此，两个交点近似为：\n1. $ (0, 0) $\n2. $ (1.6175, 2.617) $

请始终遵循上述规则，确保输出简洁、准确且符合格式要求。
'''

agent = create_agent(
    model=model(MODEL_SERVICE, model=MODEL_NAME, config=Config(timeout=180)),
    tools=[*code_interpreter_tools],
    system_prompt=PROMPT,
)


def invoke_agent(request: AgentRequest):
    content = request.messages[0].content
    input: Any = {"messages": [{"role": "user", "content": content}]}

    try:
        if request.stream:

            def stream_generator():
                result = agent.stream(input, stream_mode="messages")
                for chunk in result:
                    yield pydash.get(chunk, "[0].content")

            return stream_generator()
        else:
            result = agent.invoke(input)
            return pydash.get(result, "messages.-1.content")
    except Exception as e:
        import traceback

        traceback.print_exc()
        logger.error("调用出错: %s", e)
        raise e


AgentRunServer(invoke_agent=invoke_agent).start()
"""
curl 127.0.0.1:9000/openai/v1/chat/completions -XPOST \
    -H "content-type: application/json" \
    -d '{
        "messages": [{"role": "user", "content": "帮我计算一下y=sinx+2x和y=x^2的交点"}], 
        "stream":true
    }'
"""

# -*- coding: utf-8 -*-
import os
import sys
import re
import json
import hashlib
from typing import List, Dict, Any, Optional

sys.path.insert(0, "/code/python")

from pydantic import BaseModel, create_model

try:
    from langchain.tools import StructuredTool
except Exception:
    from langchain_core.tools import StructuredTool

from langchain_core.messages import HumanMessage, SystemMessage

from agentrun.utils.config import Config
from agentrun.integration.langchain import model, sandbox_toolset
from agentrun.sandbox import TemplateType
from agentrun.server import AgentRunServer
from agentrun.utils.log import logger

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
import uvicorn


# =========================
# 输出路径构造（默认：输出目录 + 原文件名）
# =========================
def build_output_path(input_sandbox_path: str) -> str:
    base = os.path.basename((input_sandbox_path or "").rstrip("/"))
    if not base:
        base = "processed.bin"
    return f"/mnt/workspace/output/{base}"


def parse_user_output_target(user_text: str) -> str | None:
    if not user_text:
        return None
    patterns = [
        r"(?:重新命名为|重命名为)\s*([^\s]+)",
        r"(?:输出到|保存到|写入到|导出到)\s*([^\s]+)",
        r"(?:保存为|另存为|导出为)\s*([^\s]+)",
        r"(?:rename\s+to)\s*([^\s]+)",
        r"(?:save\s+as|export\s+as)\s*([^\s]+)",
    ]
    for p in patterns:
        m = re.search(p, user_text, flags=re.IGNORECASE)
        if m:
            return m.group(1).strip()
    return None


def normalize_output_path(sandbox_input_path: str, target: str) -> str:
    if not target:
        return build_output_path(sandbox_input_path)
    if target.startswith("/"):
        return target
    return f"/mnt/workspace/output/{target}"


# =========================
# 兜底关键词：判断分析类任务（不再是主判断）
# =========================
def is_analysis_task_by_keywords(user_text: str) -> bool:
    if not user_text:
        return False
    t = user_text.strip().lower()
    kws = [
        # 中文
        "有几条", "多少条", "多少行", "多少列", "行数", "列数",
        "统计", "汇总", "求和", "平均", "最大", "最小",
        "表头", "列名", "字段", "有哪些列", "有哪些字段",
        "预览", "看一下内容", "内容是什么", "有哪些数据",
        "非空", "空值", "缺失", "缺失值", "唯一", "去重", "重复", "重复值", "占比", "比例", "分布",
        # 英文
        "how many", "count", "rows", "columns", "summary",
        "preview", "head", "schema",
        "non-empty", "non empty", "missing", "null", "nan",
        "unique", "distinct", "duplicate", "duplicates",
    ]
    return any(k in t for k in kws)


def is_yaml_convert_task(user_text: str) -> bool:
    if not user_text:
        return False
    t = user_text.lower()
    # 覆盖“改为yaml格式/转为yaml/yml”等表达
    return ("yaml" in t) or ("yml" in t) or ("yaml格式" in user_text) or ("转为yaml" in user_text) or ("改为yaml" in user_text)


def mask(s: str, keep: int = 4) -> str:
    if not s:
        return ""
    s = str(s)
    if len(s) <= keep * 2:
        return "*" * len(s)
    return s[:keep] + "*" * (len(s) - keep * 2) + s[-keep:]


def dump_env(prefix: str) -> Dict[str, str]:
    envs = {k: v for k, v in os.environ.items() if k.startswith(prefix)}
    for k in list(envs.keys()):
        if any(x in k.upper() for x in ["SECRET", "TOKEN", "KEY", "PASSWORD"]):
            envs[k] = mask(envs[k])
    return envs


def safe_repr(obj, limit=2000) -> str:
    try:
        r = repr(obj)
    except Exception:
        r = f"<unrepr-able {type(obj)}>"
    if len(r) > limit:
        r = r[:limit] + "...(truncated)"
    return r


MAX_OBS_CHARS = int(os.getenv("MAX_OBS_CHARS", "20000"))


def sanitize_tool_observation(tool_name: str, observation: Any):
    try:
        s = json.dumps(observation, ensure_ascii=False, default=str)
    except Exception:
        s = safe_repr(observation, limit=MAX_OBS_CHARS + 1000)

    if ('"encoding":"base64"' in s) or ('"encoding": "base64"' in s):
        return {
            "warning": "binary_or_base64_output_omitted",
            "tool": tool_name,
            "message": "Tool output contains binary/base64 content and is omitted.",
        }

    if len(s) > MAX_OBS_CHARS:
        return {
            "warning": "tool_output_too_large_omitted",
            "tool": tool_name,
            "message": f"Tool output too large ({len(s)} chars). Omitted.",
        }

    return observation


DEBUG_LLM = os.getenv("DEBUG_LLM", "1") == "1"
MAX_LLM_LOG_CHARS = int(os.getenv("MAX_LLM_LOG_CHARS", "4000"))


def _clip(s: Any, n: int = MAX_LLM_LOG_CHARS) -> str:
    s = "" if s is None else str(s)
    return s if len(s) <= n else (s[:n] + "...(truncated)")


def _sha1(s: str) -> str:
    return hashlib.sha1((s or "").encode("utf-8")).hexdigest()


def build_backup_path(input_path: str) -> str:
    base = os.path.basename((input_path or "").rstrip("/")) or "input.bin"
    return f"/mnt/workspace/input/__orig__/{_sha1(input_path)[:12]}__{base}"


# =========================
# Policy deny (不要打堆栈)
# =========================
class PolicyDenied(Exception):
    pass


def deny_if_modifies_input(code: str, input_path: str):
    """
    允许读取 input（open(...,'r'/'rb')），但禁止对 input 做写入/删除/移动/改名等破坏性操作。
    """
    if not code or not input_path:
        return
    if input_path not in code:
        return

    hard_deny = [
        "shutil.move(", "os.rename(", ".rename(",
        "os.remove(", "os.unlink(", "shutil.rmtree(",
    ]
    if any(x in code for x in hard_deny):
        raise PolicyDenied("策略拦截：禁止移动/改名/删除输入文件。")

    open_calls = re.findall(r"open\s*\(\s*([^\)]*)\)", code)
    for args in open_calls:
        if input_path not in args:
            continue
        if re.search(r"['\"]\s*[wax]\+?b?\s*['\"]", args) or re.search(r"['\"]\s*[wax]\s*['\"]", args):
            raise PolicyDenied("策略拦截：禁止以写入/追加模式打开输入文件。请只读输入并写到输出路径。")


# =========================
# env
# =========================
MODEL_SERVICE = os.getenv("MODEL_SERVICE")
MODEL_NAME = os.getenv("MODEL_NAME")
SANDBOX_NAME = os.getenv("CODE_INTERPRETER_TEMPLATE")
OSS_BUCKET = os.getenv("OSS_BUCKET")

OSS_ID = os.getenv("OSS_ID")
OSS_SECRET = os.getenv("OSS_SECRET")

logger.info(
    "BOOT ENV: MODEL_SERVICE=%s MODEL_NAME=%s CODE_INTERPRETER_TEMPLATE=%s "
    "OSS_BUCKET=%s OSS_ID=%s OSS_SECRET=%s",
    MODEL_SERVICE,
    MODEL_NAME,
    SANDBOX_NAME,
    OSS_BUCKET,
    mask(OSS_ID),
    mask(OSS_SECRET),
)
logger.info("BOOT ENV: AGENTRUN_* = %s", dump_env("AGENTRUN"))

if not all([MODEL_SERVICE, MODEL_NAME, OSS_BUCKET]):
    raise ValueError("环境变量配置不完整（MODEL/OSS_BUCKET 相关变量缺失）")

if OSS_ID and OSS_SECRET:
    os.environ["ALIBABA_CLOUD_ACCESS_KEY_ID"] = OSS_ID
    os.environ["ALIBABA_CLOUD_ACCESS_KEY_SECRET"] = OSS_SECRET
    logger.info("Using explicit OSS AK/SK from env")
else:
    logger.info("No OSS AK/SK provided; will use RAM Role/default credential chain")


# =========================
# tools
# =========================
agent_tools: List[StructuredTool] = []
tools_map: Dict[str, StructuredTool] = {}


def wrap_agent_tool(agent_tool):
    logger.info(
        "Wrapping agent tool: name=%s desc=%s raw_args=%s tool_obj=%s",
        getattr(agent_tool, "name", None),
        getattr(agent_tool, "description", ""),
        safe_repr(getattr(agent_tool, "args", None)),
        safe_repr(agent_tool),
    )

    if hasattr(agent_tool, "args") and isinstance(agent_tool.args, dict):
        fields = {}
        for arg_name, arg_spec in agent_tool.args.items():
            t = arg_spec.get("type")
            py_type = str
            if t == "integer":
                py_type = int
            elif t == "boolean":
                py_type = bool
            default = arg_spec.get("default", None)
            fields[arg_name] = (py_type, default)
        ArgsSchema = create_model(agent_tool.name + "_ArgsSchema", **fields)
    else:
        class ArgsSchema(BaseModel):
            path: str

    def _call(**kwargs):
        logger.info("Tool invoke enter: tool=%s kwargs=%s", agent_tool.name, kwargs)
        return agent_tool.invoke(kwargs)

    tool = StructuredTool.from_function(
        func=_call,
        name=agent_tool.name,
        description=getattr(agent_tool, "description", ""),
        args_schema=ArgsSchema,
    )

    logger.info("Wrapped tool ready: name=%s args_schema=%s", tool.name, safe_repr(getattr(tool, "args_schema", None)))
    return tool


if SANDBOX_NAME:
    logger.info(
        "Loading sandbox_toolset: template_name=%s template_type=%s idle_timeout=%s",
        SANDBOX_NAME, TemplateType.CODE_INTERPRETER, 300,
    )
    try:
        original_tools = sandbox_toolset(
            template_name=SANDBOX_NAME,
            template_type=TemplateType.CODE_INTERPRETER,
            sandbox_idle_timeout_seconds=300,
        )
        agent_tools = [wrap_agent_tool(t) for t in original_tools]
        tools_map = {t.name: t for t in agent_tools}
        logger.info("已加载 StructuredTool 沙箱工具: %s", list(tools_map.keys()))
    except Exception as e:
        logger.exception("sandbox_toolset 加载失败: %r", e)
        agent_tools = []
        tools_map = {}
else:
    logger.warning("未配置沙箱运行时（CODE_INTERPRETER_TEMPLATE 为空）")


logger.info("Init model: service=%s model=%s tools=%d", MODEL_SERVICE, MODEL_NAME, len(agent_tools))
agent_model = model(
    MODEL_SERVICE,
    model=MODEL_NAME,
    config=Config(timeout=300),
    tools=agent_tools,
    function_call="auto",
)
logger.info("模型已绑定 %d 个工具", len(agent_tools))


# =========================
# Router model：让大模型判断 analysis / process
# =========================
router_model = model(
    MODEL_SERVICE,
    model=MODEL_NAME,
    config=Config(timeout=60),
    tools=[],  # 关键：不绑定工具
    function_call="none",
)

ROUTER_PROMPT = """
你是“请求路由器”，判断用户对文件的意图属于哪一类：

- analysis：只读分析/统计/提问/预览，不需要生成新文件。
  例：多少行/多少列/非空数量/平均值/最大最小/是否有重复/有哪些列/预览内容/汇总统计等

- process：需要生成新文件（内容或格式发生变化）。
  例：转换格式（txt转yaml、pdf转word）、删除页、脱敏、清洗、裁剪、导出新文件等

只输出 JSON，禁止输出其它文字：
{"mode":"analysis"} 或 {"mode":"process"}
"""


def llm_route_mode(user_text: str) -> str:
    try:
        msgs = [
            SystemMessage(content=ROUTER_PROMPT),
            HumanMessage(content=user_text or ""),
        ]
        resp = router_model.invoke(msgs)
        content = (getattr(resp, "content", "") or "").strip()
        data = json.loads(content)
        mode = data.get("mode")
        if mode in ("analysis", "process"):
            return mode
    except Exception as e:
        logger.warning("llm_route_mode failed: %r", e)
    return "process"


# =========================
# 存在性校验：严格判断 file_system_stat 结果
# =========================
def fs_exists(path: str) -> bool:
    if not path:
        return False
    if "file_system_stat" not in tools_map:
        return False
    try:
        obs = tools_map["file_system_stat"].func(path=path)
        if not isinstance(obs, dict):
            return False
        if obs.get("error"):
            return False
        if obs.get("success") is False:
            return False
        res = obs.get("result")
        if isinstance(res, dict):
            if res.get("exists") is False:
                return False
            if "size" in res or "permissions" in res or "type" in res or "mode" in res:
                return True
        return True
    except Exception:
        return False


# =========================
# Prompt（已支持分析/处理两类）
# =========================
PROMPT = """
你是“文件处理专家”，负责在沙箱路径（/mnt/workspace/...）中处理文件并输出结果。

你必须严格输出 JSON 进行工具调用，不要输出额外文字或代码块。
格式：{"name":"<工具名>","arguments":{...}}

强规则：
1) 输入文件路径是只读：允许读取，但禁止写入/覆盖/删除/移动/改名输入文件。
2) 最终必须满足：
   - 若是“处理类任务”：输入原文件仍存在 + 输出文件存在且在“必须输出到”路径。
   - 若是“分析类任务”：输入原文件仍存在（不要求生成输出文件）。
3) 若用户说“重命名”，理解为复制到输出路径并改名（不要 move/rename 输入）。
4) 不要返回 base64/binary 内容。

【新增硬规则 - 防止瞎编分析结果】：
5) 只要你用 run_code 做分析/统计，必须在代码里：
   - import json
   - 将最终结果放到变量 result（dict）
   - 使用 print(json.dumps(result, ensure_ascii=False)) 把 result 打印到 stdout
   - 不允许只写一个 dict 表达式或只写变量名（那样平台拿不到值）
6) 你的最终 analysis 数值必须来自“最近一次 run_code 的 stdout 打印的 JSON”，不得凭空猜测。

【新增硬规则 - YAML 转换（允许 run_code 安装依赖，不改后缀只改内容）】：
7) 当用户要求“转为 YAML/YML/改为 YAML 格式”时：
   - 输出文件路径必须严格使用“必须输出到”给定路径（保持原文件后缀不变），只改变内容。
   - 允许在 run_code 中使用 pip 安装依赖（python -m pip install pyyaml）。
   - 若输入内容是 JSON（去掉空白后以 "{" 或 "[" 开头），必须 json.loads 后用 yaml.safe_dump 转为 YAML。
   - 必须 allow_unicode=True, sort_keys=False。
   - 必须 print(json.dumps({"originalFileUrl":..., "processedFileUrl":...}))。
【新增硬规则 - Excel/CSV 表格读取口径（重要）】：
8) 只要用户问“第X行第Y列/第一行第一列/A1/单元格内容”，必须按“真实单元格口径”读取：
   - 使用 pandas：df = pd.read_excel(path, header=None)（CSV 用 pd.read_csv(..., header=None)）
   - 用 df.iat[row-1, col-1] 取值；例如“第一行第一列”就是 df.iat[0,0]
   - 若取到 NaN/空值，返回 null；否则转成字符串返回

9) 只要用户要求“全部数据/所有数据/完整数据/查一下全部数据”，analysis 中只允许返回一个字段 values：
   - values 是扁平数组，只包含所有非空单元格的值（不包含 null，不包含行列信息）
   - 必须用 header=None 读取，然后用 df.stack() 获取非空值
   - 禁止返回 columns、total_rows、total_columns、Unnamed:* 等任何额外信息
   - 返回格式固定为：
     {"originalFileUrl":"<输入路径>","analysis":{"values":[...]}}

最终输出二选一（只能输出其中一种 JSON）：
A) 分析类：
{"originalFileUrl":"<输入路径>","analysis":{...}}
B) 处理类：
{"originalFileUrl":"<输入路径>","processedFileUrl":"<输出路径>"}
"""


def parse_fake_tool_json(content: str):
    try:
        data = json.loads(content)
        if "name" in data and "arguments" in data:
            return {"name": data["name"], "args": data["arguments"], "id": "manual-fake-call"}
    except Exception:
        return None
    return None


def execute_and_feedback(tool_call: Dict[str, Any], lc_messages: List, *, input_path: str):
    tool_name = tool_call["name"]
    tool_args = tool_call.get("args") or {}

    if tool_name in ("read_file", "write_file") and "file_path" in tool_args:
        tool_args["path"] = tool_args.pop("file_path")

    logger.info("执行工具 %s 参数: %s", tool_name, tool_args)
    if DEBUG_LLM:
        logger.info("TOOL_CALL: name=%s raw_args=%s", tool_name, safe_repr(tool_args, limit=2000))

    if tool_name not in tools_map:
        observation = {"error": f"工具 {tool_name} 不存在", "available_tools": list(tools_map.keys())}
    else:
        try:
            if tool_name == "run_code":
                deny_if_modifies_input(tool_args.get("code", ""), input_path)

            tool_obj = tools_map[tool_name]
            observation = tool_obj.func(**tool_args)
        except PolicyDenied as e:
            logger.warning("POLICY_DENY tool=%s reason=%s", tool_name, str(e))
            observation = {
                "error": str(e),
                "denied": True,
                "deny_type": "policy",
                "tool": tool_name,
            }
        except Exception as e:
            logger.exception("工具 %s 执行异常: %r", tool_name, e)
            observation = {"error": str(e), "tool": tool_name, "args": tool_args}

    observation_safe = sanitize_tool_observation(tool_name, observation)
    try:
        obs_json = json.dumps(observation_safe, ensure_ascii=False, default=str)
    except Exception:
        obs_json = json.dumps({"observation": safe_repr(observation_safe)}, ensure_ascii=False)

    logger.info("工具返回: %s", _clip(obs_json))
    lc_messages.append(HumanMessage(content=f"工具 {tool_name} 执行完成，返回结果: {obs_json}"))


def _inject_yaml_run_code_instruction(lc_messages: List, input_path: str, output_path: str):
    """
    对“转 YAML”任务进行强引导：给一个可直接复制执行的 run_code 模板。
    目的：避免模型用 split(':') 之类不可靠方法；并解决 yaml 模块缺失问题（自动 pip 安装）。
    """
    code_template = f"""import json, sys, subprocess

input_path = {json.dumps(input_path, ensure_ascii=False)}
output_path = {json.dumps(output_path, ensure_ascii=False)}

text = open(input_path, "r", encoding="utf-8").read()

# install / import pyyaml
try:
    import yaml
except Exception:
    subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "pyyaml"])
    import yaml

t = (text or "").lstrip()
if t.startswith("{{") or t.startswith("["):
    obj = json.loads(text)
    yaml_text = yaml.safe_dump(obj, allow_unicode=True, sort_keys=False)
else:
    # 非 JSON：作为纯文本包进 YAML，保证输出一定是 YAML
    yaml_text = yaml.safe_dump({{"raw_text": text}}, allow_unicode=True, sort_keys=False)

open(output_path, "w", encoding="utf-8").write(yaml_text)

result = {{"originalFileUrl": input_path, "processedFileUrl": output_path}}
print(json.dumps(result, ensure_ascii=False))
"""
    lc_messages.append(
        HumanMessage(
            content=(
                "这是 YAML 转换任务。请严格按下面模板调用 run_code（可直接复制粘贴），"
                "不要逐行 split(':')，不要 import yaml 失败就放弃，必须自动 pip install pyyaml：\n"
                + json.dumps({"name": "run_code", "arguments": {"code": code_template}}, ensure_ascii=False)
            )
        )
    )


def invoke_agent(request):
    try:
        lc_messages = [SystemMessage(content=PROMPT)]
        user_input = ""

        for msg in request.messages:
            if msg.role == "user":
                user_input = msg.content or ""

        extra = request.extra or {}
        oss_key = extra.get("oss_key") or (extra.get("extra", {}) or {}).get("oss_key", "")
        sandbox_path = extra.get("sandbox_path") or (extra.get("extra", {}) or {}).get("sandbox_path", "")

        if not sandbox_path:
            m = re.search(r"文件:\s*([^\s]+)", user_input)
            if m:
                sandbox_path = m.group(1)
        if not sandbox_path:
            sandbox_path = oss_key

        output_path = build_output_path(sandbox_path)
        target = parse_user_output_target(user_input)
        if target:
            output_path = normalize_output_path(sandbox_path, target)

        # 先让 LLM 路由；关键词仅作兜底/加速
        mode = llm_route_mode(user_input)
        analysis_mode = (mode == "analysis") or is_analysis_task_by_keywords(user_input)

        logger.info("invoke_agent: routed_mode=%s analysis_mode=%s user_input=%s", mode, analysis_mode, _clip(user_input))
        logger.info("invoke_agent: sandbox_path=%s output_path=%s oss_key=%s", sandbox_path, output_path, _clip(oss_key))

        # ====== 组织“任务说明”消息 ======
        if analysis_mode:
            lc_messages.append(
                HumanMessage(
                    content=(
                        f"输入文件路径: {sandbox_path}\n"
                        f"用户任务（分析类，只读，不要生成输出文件）: {user_input}\n"
                        f"注意：严禁修改输入文件。\n"
                        f"如果是 Excel/CSV 等表格，请用 run_code 读取并计算。\n"
                        f"最终只返回 JSON："
                        f"{{\"originalFileUrl\":\"{sandbox_path}\",\"analysis\":{{...}}}}"
                    )
                )
            )
        else:
            lc_messages.append(
                HumanMessage(
                    content=(
                        f"输入文件路径: {sandbox_path}\n"
                        f"必须输出到: {output_path}\n"
                        f"用户任务（处理类，需要生成输出文件）: {user_input}\n"
                        f"注意：允许读取输入文件，但禁止修改输入文件。所有结果写到输出路径。\n"
                        f"最终只返回 JSON："
                        f"{{\"originalFileUrl\":\"{sandbox_path}\",\"processedFileUrl\":\"{output_path}\"}}"
                    )
                )
            )

            # 若是“转 YAML”任务，额外注入强引导模板（解决你现在转不过去的问题）
            if is_yaml_convert_task(user_input):
                _inject_yaml_run_code_instruction(lc_messages, sandbox_path, output_path)

        # ====== agent loop ======
        for step in range(10):
            logger.info("LLM step=%d: invoking model. messages=%d", step + 1, len(lc_messages))
            response = agent_model.invoke(lc_messages)

            resp_content = getattr(response, "content", "")
            if DEBUG_LLM:
                logger.info("LLM step=%d: response_type=%s content=%s", step + 1, type(response), _clip(resp_content))

            lc_messages.append(response)

            parsed_tool = parse_fake_tool_json(resp_content or "")
            if DEBUG_LLM:
                logger.info(
                    "LLM step=%d: parsed_tool=%s",
                    step + 1,
                    _clip(json.dumps(parsed_tool, ensure_ascii=False)) if parsed_tool else "None",
                )

            if parsed_tool:
                execute_and_feedback(parsed_tool, lc_messages, input_path=sandbox_path)
                continue

            # 校验：分析类只校验 input；处理类校验 input+output
            in_ok = fs_exists(sandbox_path)
            out_ok = fs_exists(output_path)

            if analysis_mode:
                if not in_ok:
                    lc_messages.append(
                        HumanMessage(
                            content=(
                                "你不能结束：输入文件不存在。\n"
                                f"input_exists={in_ok}\n"
                                "请继续调用工具定位/读取该文件。"
                            )
                        )
                    )
                    continue

                logger.info("LLM step=%d: analysis finished, returning response.", step + 1)
                return response

            # 处理类：仍然严格要求 output
            if not (in_ok and out_ok):
                lc_messages.append(
                    HumanMessage(
                        content=(
                            "你不能结束：未满足硬性要求。\n"
                            f"input_exists={in_ok}, output_exists={out_ok}\n"
                            "请继续调用工具修复：必须在输出路径生成结果文件；输入文件保持不变。"
                        )
                    )
                )
                continue

            logger.info("LLM step=%d: process finished, returning response.", step + 1)
            return response

        logger.warning("LLM exceeded max steps=10, task not finished.")
        return "超过最大执行次数，任务未完成"

    except Exception as e:
        logger.exception("invoke_agent 出错: %r", e)
        return f"调用出错: {e}"


# =========================
# FastAPI + AgentRunServer
# =========================
app = FastAPI()


@app.get("/health")
async def health():
    return {"ok": True}


@app.post("/")
async def root_invoke(req: Request):
    payload = await req.json()
    logger.info("ROOT / invoked. keys=%s", list(payload.keys()))
    if DEBUG_LLM:
        logger.info("ROOT / payload=%s", _clip(json.dumps(payload, ensure_ascii=False, default=str)))

    class _Msg:
        def __init__(self, role, content):
            self.role = role
            self.content = content

    class _Req:
        def __init__(self, d):
            self.model = d.get("model")
            self.messages = [_Msg(m.get("role"), m.get("content")) for m in (d.get("messages") or [])]
            self.extra = d.get("extra") or {}
            self.stream = d.get("stream", False)

    r = _Req(payload)
    result = invoke_agent(r)

    content = result.content if hasattr(result, "content") else (
        result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, default=str)
    )

    if DEBUG_LLM:
        logger.info("ROOT / final assistant content=%s", _clip(content))

    resp = {
        "id": "agentrun-root",
        "object": "chat.completion",
        "created": int(__import__("time").time()),
        "model": payload.get("model") or MODEL_NAME,
        "choices": [
            {"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}
        ],
    }

    if DEBUG_LLM:
        logger.info("ROOT / response_json=%s", _clip(json.dumps(resp, ensure_ascii=False, default=str)))

    return JSONResponse(resp)


def mount_openai_routes():
    server = AgentRunServer(invoke_agent=invoke_agent)
    inner_app = getattr(server, "app", None)
    if inner_app is None:
        logger.warning("AgentRunServer has no attribute 'app'. Skip mounting /openai/v1 routes.")
        return
    app.mount("/", inner_app)
    logger.info("Mounted AgentRunServer app (OpenAI routes) into FastAPI")


if __name__ == "__main__":
    try:
        mount_openai_routes()
    except Exception as e:
        logger.exception("Mount openai routes failed: %r", e)

    logger.info("Backend listening on 0.0.0.0:9000 (supports POST / for endpoint invocations)")
    uvicorn.run(app, host="0.0.0.0", port=9000)

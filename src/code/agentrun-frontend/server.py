#!/usr/bin/env python3
import sys, platform, typing
print("PY_VERSION:", sys.version)
print("PY_EXECUTABLE:", sys.executable)
print("PLATFORM:", platform.platform())
print("TYPING_FILE:", getattr(typing, "__file__", None))
print("SYS_PATH_TOP10:", sys.path[:10])

import os
import json
import time
import tempfile
import requests
import cgi
import http.server
import socketserver
import re
import base64
import hmac
import hashlib
import datetime
import urllib.parse
from functools import partial

PORT = int(os.getenv("PORT", "8000"))

# 重要：这里必须是平台输出的 endpoint URL（通常以 /endpoints/prod/invocations 结尾）
BACKEND_URL = (os.getenv("BACKEND_URL", "") or "").strip()
BACKEND_INVOKE_URL = BACKEND_URL.rstrip("/")

# OSS 配置
OSS_BUCKET = os.getenv("OSS_BUCKET")
OSS_ENDPOINT = os.getenv("OSS_ENDPOINT")  # oss-cn-hangzhou.aliyuncs.com 或 https://oss-cn-hangzhou.aliyuncs.com

# FC 角色临时凭证（STS）
STS_AK = os.getenv("ALIBABA_CLOUD_ACCESS_KEY_ID")
STS_SK = os.getenv("ALIBABA_CLOUD_ACCESS_KEY_SECRET")
STS_TOKEN = os.getenv("ALIBABA_CLOUD_SECURITY_TOKEN")

# 沙箱挂载配置
SANDBOX_MOUNT_POINT = os.getenv("SANDBOX_MOUNT_POINT", "/mnt/workspace")
OSS_PREFIX = (os.getenv("OSS_PREFIX", "data/files") or "").lstrip("/")

AVOID_OVERWRITE = True

print("ENV_BACKEND_URL:", BACKEND_URL)
print("ENV_BACKEND_INVOKE_URL:", BACKEND_INVOKE_URL)
print("ENV_OSS_BUCKET:", OSS_BUCKET)
print("ENV_OSS_ENDPOINT:", OSS_ENDPOINT)
print("ENV_OSS_PREFIX:", OSS_PREFIX)
print("ENV_SANDBOX_MOUNT_POINT:", SANDBOX_MOUNT_POINT)
print("ENV_STS_AK_EMPTY:", not bool(STS_AK))
print("ENV_STS_SK_EMPTY:", not bool(STS_SK))
print("ENV_STS_TOKEN_EMPTY:", not bool(STS_TOKEN))

if not BACKEND_INVOKE_URL:
    raise RuntimeError("缺少 BACKEND_URL（需要配置为平台输出的 .../endpoints/prod/invocations）")

if not all([OSS_BUCKET, OSS_ENDPOINT]):
    raise RuntimeError("缺少 OSS 环境变量：OSS_BUCKET/OSS_ENDPOINT")

if not all([STS_AK, STS_SK, STS_TOKEN]):
    raise RuntimeError(
        "未获取到 FC 角色临时凭证（ALIBABA_CLOUD_ACCESS_KEY_ID/SECRET/SECURITY_TOKEN）。"
        "请确认函数绑定的 RAM Role 已授予 OSS 权限，且 role ARN 配置正确。"
    )


def sanitize_filename(name: str) -> str:
    name = os.path.basename((name or "")).strip()
    name = re.sub(r'[\\/:*?"<>|]', "_", name)
    name = re.sub(r"\s+", " ", name).strip()
    return name or "uploaded.bin"


def ensure_extension(name: str) -> str:
    root, ext = os.path.splitext(name)
    if not ext:
        return (root if root else "uploaded") + ".bin"
    return name


def choose_filename(orig_name: str) -> str:
    orig_name = ensure_extension(sanitize_filename(orig_name))
    if not AVOID_OVERWRITE:
        return orig_name
    root, ext = os.path.splitext(orig_name)
    ts = int(time.time())
    return f"{root}_{ts}{ext}"


def _normalize_endpoint_host(endpoint: str) -> str:
    return (endpoint or "").replace("https://", "").replace("http://", "").strip("/")


def oss_post_policy(dir_prefix: str, expires_seconds: int = 300, max_size: int = 1024 * 1024 * 200):
    expire_time = (datetime.datetime.utcnow() + datetime.timedelta(seconds=expires_seconds)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    policy_dict = {
        "expiration": expire_time,
        "conditions": [
            ["starts-with", "$key", dir_prefix.rstrip("/") + "/"],
            ["content-length-range", 1, max_size],
        ],
    }
    policy = base64.b64encode(json.dumps(policy_dict).encode("utf-8")).decode("utf-8")
    signature = base64.b64encode(
        hmac.new(STS_SK.encode("utf-8"), policy.encode("utf-8"), hashlib.sha1).digest()
    ).decode("utf-8")
    return policy, signature


def oss_post_upload(file_path: str, key: str) -> None:
    ep_host = _normalize_endpoint_host(OSS_ENDPOINT)
    url = f"https://{OSS_BUCKET}.{ep_host}/"

    dir_prefix = os.path.dirname(key).replace("\\", "/").strip("/")
    if not dir_prefix:
        raise RuntimeError("非法 key：缺少目录前缀")

    policy, signature = oss_post_policy(dir_prefix, expires_seconds=300)

    with open(file_path, "rb") as f:
        files = {"file": f}
        data = {
            "key": key,
            "OSSAccessKeyId": STS_AK,
            "policy": policy,
            "Signature": signature,
            "x-oss-security-token": STS_TOKEN,
            "success_action_status": "204",
        }
        r = requests.post(url, data=data, files=files, timeout=300)

    if r.status_code not in (204, 201, 200):
        raise RuntimeError(f"OSS PostObject 上传失败: {r.status_code}, {r.text[:500]}")


def oss_upload_file(file_path: str, oss_key: str) -> None:
    oss_post_upload(file_path, oss_key)


# ======= 关键：修复 STS 预签名 GET（避免 SignatureDoesNotMatch） =======
def oss_sign_get_url(oss_key: str, expires: int = 300) -> str:
    ep_host = _normalize_endpoint_host(OSS_ENDPOINT)
    exp = int(time.time()) + int(expires)

    # 强制下载
    disp = "attachment"

    # 1) 签名用：canonicalized_resource 里必须用“未编码”的原始 query（对齐 OSS 的 StringToSign）
    resource = f"/{OSS_BUCKET}/{oss_key}"
    canonicalized_resource = f"{resource}?response-content-disposition={disp}&security-token={STS_TOKEN}"
    string_to_sign = f"GET\n\n\n{exp}\n{canonicalized_resource}"

    sig = base64.b64encode(
        hmac.new(STS_SK.encode("utf-8"), string_to_sign.encode("utf-8"), hashlib.sha1).digest()
    ).decode("utf-8")

    # 2) URL 实际请求：query 必须编码（否则 token 里的 +/= 会破坏参数）
    key_q = urllib.parse.quote(oss_key, safe="/")
    ak_q = urllib.parse.quote(STS_AK, safe="")
    sig_q = urllib.parse.quote(sig, safe="")
    disp_q = urllib.parse.quote(disp, safe="")
    token_q = urllib.parse.quote(STS_TOKEN, safe="")

    return (
        f"https://{OSS_BUCKET}.{ep_host}/{key_q}"
        f"?OSSAccessKeyId={ak_q}"
        f"&Expires={exp}"
        f"&Signature={sig_q}"
        f"&response-content-disposition={disp_q}"
        f"&security-token={token_q}"
    )



def sign_oss_url(oss_key: str, expires: int = 300) -> str:
    return oss_sign_get_url(oss_key, expires=expires)
# ======================================================================


def extract_processed_file_url(agent_result_data):
    # 兼容 OpenAI chat.completions 结构（后端应返回 choices[0].message.content 是 JSON 字符串）
    if isinstance(agent_result_data, dict):
        try:
            content = agent_result_data["choices"][0]["message"]["content"]
            if not isinstance(content, str):
                return ""
            obj = json.loads(content)
            return obj.get("processedFileUrl", "") or ""
        except Exception:
            return ""

    if isinstance(agent_result_data, str):
        s = agent_result_data.replace('\\"', '"')
        m = re.search(r'"processedFileUrl"\s*:\s*"([^"]+)"', s)
        return m.group(1) if m else ""

    return ""


def sandbox_path_to_oss_path(path: str) -> str:
    if not path.startswith(SANDBOX_MOUNT_POINT + "/"):
        return ""
    rel = path[len(SANDBOX_MOUNT_POINT) + 1 :].lstrip("/")
    return f"/{OSS_PREFIX}/{rel}"


def oss_path_to_key(path: str) -> str:
    return (path or "").lstrip("/")


class MyHTTPRequestHandler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        super().end_headers()

    def do_OPTIONS(self):
        self.send_response(200)
        self.end_headers()

    def do_POST(self):
        clean_path = self.path.rstrip("/")
        if clean_path in ["/file-agent/process", "/api/file-agent/process"]:
            self.handle_file_agent()
        elif clean_path in ["/api/oss/sign"]:
            self.handle_sign()
        else:
            self._send_json_error(404, "路由不存在")

    def _send_json_error(self, status_code: int, message: str):
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.end_headers()
        self.wfile.write(json.dumps({"error": message}, ensure_ascii=False).encode("utf-8"))

    def handle_sign(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
            data = json.loads(body or "{}")

            path = (data.get("path") or "").strip()
            expires = int(data.get("expires") or 300)

            if not path:
                self._send_json_error(400, "缺少 path")
                return

            oss_key = oss_path_to_key(path)

            if not oss_key.startswith(OSS_PREFIX + "/") and oss_key != OSS_PREFIX:
                self._send_json_error(403, f"禁止签名该路径：{oss_key}（只允许 {OSS_PREFIX}/...）")
                return

            url = sign_oss_url(oss_key, expires=expires)

            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.end_headers()
            self.wfile.write(json.dumps({"url": url}, ensure_ascii=False).encode("utf-8"))
        except Exception as e:
            import traceback
            print("HANDLE_SIGN_EXCEPTION:", repr(e))
            traceback.print_exc()
            self._send_json_error(500, f"签名失败: {str(e)}")

    def handle_file_agent(self):
        try:
            ctype, _ = cgi.parse_header(self.headers.get("Content-Type"))
            if ctype != "multipart/form-data":
                self._send_json_error(400, "Content-Type 必须是 multipart/form-data")
                return

            fs = cgi.FieldStorage(fp=self.rfile, headers=self.headers, environ={"REQUEST_METHOD": "POST"})
            if "file" not in fs or "prompt" not in fs:
                self._send_json_error(400, "缺少文件或任务描述(prompt)")
                return

            file_item = fs["file"]
            prompt = fs["prompt"].value
            if isinstance(prompt, bytes):
                prompt = prompt.decode("utf-8")

            if not getattr(file_item, "file", None):
                self._send_json_error(400, "文件字段无效")
                return

            file_data = file_item.file.read()
            if not file_data or not prompt:
                self._send_json_error(400, "缺少文件或任务描述(prompt)")
                return

            orig_name = getattr(file_item, "filename", "") or ""
            filename = choose_filename(orig_name)

            with tempfile.NamedTemporaryFile(delete=False) as tmp_file:
                tmp_file.write(file_data)
                tmp_file_path = tmp_file.name

            oss_key = f"{OSS_PREFIX}/input/{filename}".lstrip("/")
            sandbox_path = f"{SANDBOX_MOUNT_POINT}/input/{filename}"

            try:
                oss_upload_file(tmp_file_path, oss_key)
            except Exception as e:
                import traceback
                print("OSS_UPLOAD_EXCEPTION:", repr(e))
                traceback.print_exc()
                self._send_json_error(500, f"OSS 上传失败: {str(e)}")
                return
            finally:
                try:
                    os.unlink(tmp_file_path)
                except Exception:
                    pass

            agent_payload = {
                "model": os.getenv("MODEL_NAME", "qwen3-max"),
                "messages": [{"role": "user", "content": f"文件: {sandbox_path}\n任务: {prompt}"}],
                "extra": {"oss_key": oss_key, "sandbox_path": sandbox_path},
                "stream": False,
            }

            try:
                resp = requests.post(
                    BACKEND_INVOKE_URL,  # 原样调用平台 invocations
                    headers={"Content-Type": "application/json", "Accept": "application/json"},
                    json=agent_payload,
                    timeout=300,
                )
                resp.raise_for_status()
                try:
                    agent_result_data = resp.json()
                except Exception:
                    agent_result_data = resp.text
            except Exception as e:
                import traceback
                print("CALL_BACKEND_EXCEPTION:", repr(e))
                traceback.print_exc()
                self._send_json_error(500, f"调用后端失败: {str(e)}")
                return

            processed_sandbox_path = extract_processed_file_url(agent_result_data)
            processed_oss_path = sandbox_path_to_oss_path(processed_sandbox_path)

            result_json = {
                "message": "文件处理完成",
                "originalFilePath": f"/{oss_key}",
                "processedFilePath": processed_oss_path,
                "ossKey": oss_key,
                "sandboxPath": sandbox_path,
                "backendInvokeUrl": BACKEND_INVOKE_URL,
                "agentResult": agent_result_data,
            }

            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.end_headers()
            self.wfile.write(json.dumps(result_json, ensure_ascii=False).encode("utf-8"))

        except Exception as e:
            import traceback
            print("HANDLE_FILE_AGENT_EXCEPTION:", repr(e))
            traceback.print_exc()
            self._send_json_error(500, f"服务异常: {str(e)}")


def start_server():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    os.chdir(script_dir)

    handler = partial(MyHTTPRequestHandler)
    with socketserver.TCPServer(("", PORT), handler) as httpd:
        print(f"前端服务器启动: http://localhost:{PORT}")
        httpd.serve_forever()


if __name__ == "__main__":
    start_server()

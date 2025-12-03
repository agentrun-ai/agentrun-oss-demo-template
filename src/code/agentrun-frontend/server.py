#!/usr/bin/env python3
"""
前端HTTP服务器
提供函数助手前端界面
端口: 8000
"""

import http.server
import socketserver
import os
import json
import urllib.request
import urllib.error
from functools import partial

PORT = 8000
BACKEND_URL = os.getenv("BACKEND_URL", "http://127.0.0.1:9000")

class MyHTTPRequestHandler(http.server.SimpleHTTPRequestHandler):
    """自定义HTTP请求处理器，添加代理和CORS支持"""
    
    def end_headers(self):
        # 添加CORS头，允许跨域请求
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.send_header('Cache-Control', 'no-store, no-cache, must-revalidate')
        super().end_headers()
    
    def do_OPTIONS(self):
        """处理OPTIONS预检请求"""
        self.send_response(200)
        self.end_headers()
    
    def do_POST(self):
        """处理POST请求，代理到后端服务"""
        if self.path.startswith('/api/'):
            # 代理请求到后端
            self.proxy_to_backend()
        else:
            # 默认处理
            self.send_error(404, "Not Found")
    
    def proxy_to_backend(self):
        """代理请求到后端服务器"""
        try:
            # 读取请求体
            content_length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(content_length)
            
            # 构建后端URL（去掉/api前缀）
            backend_path = self.path.replace('/api', '', 1)
            url = f"{BACKEND_URL}{backend_path}"
            
            # 创建请求
            # todo 目前只支持了固定sessionid，都绑定到同一个实例上
            req = urllib.request.Request(
                url,
                data=body,
                headers={'Content-Type': 'application/json', "x-agentrun-session-id": 'agentrun-math-demo'},
                method='POST'
            )
            
            # 发送请求到后端
            with urllib.request.urlopen(req, timeout=300) as response:
                # 发送响应状态码
                self.send_response(response.status)
                
                # 转发响应头
                for header, value in response.headers.items():
                    if header.lower() not in ['connection', 'transfer-encoding']:
                        self.send_header(header, value)
                
                # 添加CORS头
                self.send_header('Access-Control-Allow-Origin', '*')
                self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
                self.send_header('Access-Control-Allow-Headers', 'Content-Type')
                self.end_headers()
                
                # 流式转发响应体
                while True:
                    chunk = response.read(1024)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    self.wfile.flush()
                    
        except urllib.error.HTTPError as e:
            self.send_error(e.code, str(e))
        except Exception as e:
            print(f"[代理错误] {e}")
            self.send_error(500, f"Proxy Error: {str(e)}")
    
    def log_message(self, format, *args):
        """自定义日志格式"""
        print(f"[前端服务器] {self.address_string()} - {format % args}")


def start_server():
    """启动HTTP服务器"""
    # 切换到脚本所在目录
    script_dir = os.path.dirname(os.path.abspath(__file__))
    os.chdir(script_dir)
    
    # 创建服务器
    handler = partial(MyHTTPRequestHandler)
    
    with socketserver.TCPServer(("", PORT), handler) as httpd:
        print("=" * 60)
        print("🚀 函数助手前端服务器已启动")
        print("=" * 60)
        print(f"📡 服务地址: http://localhost:{PORT}")
        print(f"📁 工作目录: {os.getcwd()}")
        print("=" * 60)
        print("💡 提示:")
        print("   - 请确保后端服务运行在 http://127.0.0.1:9000")
        print("   - 按 Ctrl+C 停止服务器")
        print("=" * 60)
        print()
        
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\n\n👋 服务器已停止")
            print("=" * 60)


if __name__ == "__main__":
    start_server()


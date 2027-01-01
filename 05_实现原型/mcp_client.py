# -*- coding: utf-8 -*-
"""
PAEG MCP 客户端（v0.19.25 ⭐）

借鉴 oh-my-opencode / opencode 的 MCP 集成模式：
- opencode 用 opencode.json 的 mcp 字段声明外部标准 MCP server（npx 启动 @modelcontextprotocol/server-*）
- oh-my-opencode 用 Skill-Embedded MCP 按需加载

本模块让 PAEG 内部 LLM/subagent 也能通过 MCP 调用外部标准化工具：
1. mcp_servers.json 声明要连接的标准 MCP server（stdio + npx，与 opencode 同款）
2. MCPClientManager 用 fastmcp.Client 连接，缓存工具列表
3. list_tool_defs() → 转成 Function Calling schema 喂给 LLM（get_all_tool_defs 合并）
4. call_tool(name, args) → 路由到对应 server 执行

用法：
    from mcp_client import MCPClientManager
    mgr = MCPClientManager()
    defs = mgr.list_tool_defs()      # [{"type":"function",...}, ...]
    result = mgr.call_tool("mcp__filesystem__read_file", {"path": "..."})
"""
from __future__ import annotations

import json
import os
import threading
from typing import Any, Dict, List, Optional

# 仅替换两种明确允许的路径。配置缺失或损坏时不启动外部进程。
def _load_config() -> Dict[str, dict]:
    from pathlib import Path
    path = Path(__file__).with_name("mcp_servers.json")
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(cfg, dict):
            return {}
        for name, item in cfg.items():
            if not isinstance(item, dict):
                return {}
            command = item.get("command")
            if not isinstance(command, list) or not command or not all(isinstance(c, str) and c for c in command):
                return {}
            if item.get("enabled") is not True:
                item["enabled"] = False
                continue
            for index, value in enumerate(command):
                if value not in ("${PAEG_MCP_ROOT}", "${PAEG_LEGAL_SERVER}"):
                    continue
                raw = os.getenv(value[2:-1], "")
                target = Path(raw).expanduser().resolve()
                valid = (target.is_dir() and target != Path.home().resolve() and target.parent != target
                         if value == "${PAEG_MCP_ROOT}" else target.is_file())
                if not raw.strip() or not Path(raw).expanduser().is_absolute() or not valid:
                    item["enabled"] = False
                    break
                command[index] = str(target)
        return cfg
    except (ValueError, RuntimeError, OSError):
        return {}


class MCPClientManager:
    """管理多个外部 MCP server 的连接与工具调用。"""

    def __init__(self, config: Optional[Dict[str, dict]] = None):
        self._managed = config is None
        self.config = _load_config() if self._managed else config
        self._discovery = threading.RLock()
        self._clients: Dict[str, Any] = {}       # server_name -> fastmcp Client
        self._transports: Dict[str, Any] = {}    # v0.68+ ⭐ P0-2: server_name -> StdioTransport（复用）
        self._tools: Dict[str, dict] = {}        # "mcp__server__tool" -> {"server", "name", "schema"}
        self._session_ctxs: Dict[str, Any] = {}  # server_name -> session ctx
        self._lock = threading.Lock()
        self._connected = False
        self._last_error = ""

    # ─── 连接（惰性 + 容错，异步实现） ───
    def connect_all(self) -> int:
        """连接所有启用的 MCP server。返回成功连接数（同步包装）。"""
        import asyncio
        try:
            with self._discovery:
                return asyncio.run(self._connect_all_async())
        except Exception as e:
            self._last_error = type(e).__name__
            return 0

    async def _connect_all_async(self) -> int:
        if self._connected:
            return len(self._clients)
        try:
            from fastmcp import Client
            from fastmcp.client.transports import StdioTransport
        except Exception as e:
            self._last_error = f"fastmcp 客户端不可用 {type(e).__name__}"
            return 0

        for name, cfg in self.config.items():
            if cfg.get("enabled") is not True:
                continue
            cmd = cfg.get("command")
            if not cmd or not isinstance(cmd, list):
                continue
            try:
                transport = StdioTransport(command=cmd[0], args=cmd[1:])
                # v0.68+ ⭐ P0-2：async with 建立连接获取工具清单（fastmcp 需 async with 握手），
                # 同时缓存 transport 供后续快速重连（进程复用，避免每次新建 npx）
                async with Client(transport) as client:
                    tools_result = await client.list_tools()
                    tool_list = getattr(tools_result, 'tools', None) or tools_result or []
                    with self._lock:
                        self._clients[name] = client  # 工具清单来源（连接结束后引用仍可用）
                        self._transports[name] = transport  # 缓存 transport 复用
                        for t in tool_list:
                            tname = getattr(t, 'name', '') or ''
                            if not tname:
                                continue
                            schema = getattr(t, 'inputSchema', None) or {}
                            desc = getattr(t, 'description', '') or ''
                            self._tools[f"mcp__{name}__{tname}"] = {
                                "server": name, "name": tname,
                                "schema": schema, "description": desc,
                            }
                print(f"[PAEG][mcp-client] 连接 {name}: {len(tool_list)} 个工具")
            except Exception as e:
                self._last_error = f"{name} {type(e).__name__}"
        self._connected = True
        return len(self._clients)

    # ─── 工具定义（转 Function Calling schema） ───
    def reload_all(self):
        """v0.68+ ⭐ 动态重载：清空缓存 + 重新连接所有 MCP server。

        配置来源：根目录 mcp_servers.json（config/ 副本已废弃删除，勿再引用）。
        """
        with self._discovery:
            with self._lock:
                if self._managed:
                    self.config = _load_config()
                self._clients.clear()
                self._transports.clear()
                self._session_ctxs.clear()
                self._tools.clear()
                self._connected = False
                self._last_error = ""
            return self.connect_all()

    def list_tool_defs(self) -> List[dict]:
        """把所有外部 MCP 工具转成 Function Calling 格式（供 LLM 选择）。"""
        if not self._connected:
            self.connect_all()
        defs = []
        with self._lock:
            snapshot = list(self._tools.items())
        for full_name, info in snapshot:
            schema = info.get("schema") or {}
            defs.append({
                "type": "function",
                "function": {
                    "name": full_name,
                    "description": (f"[MCP:{info['server']}] {info.get('description','')[:200]}"),
                    "parameters": schema if isinstance(schema, dict) else {"type": "object", "properties": {}},
                },
            })
        return defs

    def has_tools(self) -> bool:
        if not self._connected:
            self.connect_all()
        return bool(self._tools)

    # ─── 调用 ───
    def call_tool(self, full_name: str, arguments: Dict[str, Any]) -> str:
        """调用外部 MCP 工具。full_name 形如 mcp__server__tool（同步包装）。"""
        from tool_registry import is_tool_allowed_by_preset
        if not is_tool_allowed_by_preset(full_name):
            return "[权限拒绝] 当前模式不允许调用该外部工具"
        if not self._connected:
            self.connect_all()
        with self._lock:
            info = self._tools.get(full_name)
            if not info:
                return "未知 MCP 工具"
            transport = self._transports.get(info["server"])
        if transport is None:
            return "MCP 工具 不可用"
        import asyncio
        try:
            return asyncio.run(self._call_tool_async(transport, arguments, info))
        except Exception as exc:
            # 发送之后连接断开时，无法证明服务端未执行。不得自动重发。
            self._last_error = type(exc).__name__
            return "MCP 工具 调用结果未确认，请先核对执行记录"

    async def _call_tool_async(self, transport, arguments, info):
        from fastmcp import Client
        async with Client(transport) as client:
            result = await client.call_tool(info["name"], arguments or {})
        if getattr(result, "isError", False) or getattr(result, "is_error", False):
            return "MCP 工具 返回失败"
        return _result_to_str(result)

    def stats(self) -> dict:
        """上次发现的服务和工具，不能代替实时心跳。"""
        with self._lock:
            return {"connected_servers": list(self._clients), "tool_count": len(self._tools),
                    "last_error": self._last_error}


def _result_to_str(result) -> str:
    """解析 MCP 工具调用结果 → 字符串。"""
    structured = getattr(result, 'structuredContent', None)
    if structured:
        return json.dumps(structured, ensure_ascii=False)
    content = getattr(result, 'content', None) or []
    texts = [c.text for c in content if getattr(c, 'text', None)]
    return "\n".join(texts) if texts else str(result)[:1000]

# 全局单例（供 tool_registry 复用）
_client_mgr: Optional[MCPClientManager] = None
_client_lock = threading.Lock()


def get_mcp_client() -> MCPClientManager:
    """获取全局 MCP 客户端单例。"""
    global _client_mgr
    with _client_lock:
        if _client_mgr is None:
            _client_mgr = MCPClientManager()
        return _client_mgr


if __name__ == "__main__":
    import sys, io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    mgr = get_mcp_client()
    n = mgr.connect_all()
    print(f"连接 {n} 个 MCP server，工具 {len(mgr._tools)} 个")
    print("状态:", mgr.stats())
    if mgr._tools:
        print("工具示例:", list(mgr._tools.keys())[:5])

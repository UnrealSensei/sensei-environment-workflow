"""Minimal client for the Unreal Editor's MCP server (ModelContextProtocol plugin, streamable HTTP).

Lets an agent drive a running editor from the shell when the `unreal-mcp` server isn't loaded as native MCP tools
in the current session (new MCP servers only load at session start).

    python sensei/scripts/unreal/ue_mcp.py ping
    python sensei/scripts/unreal/ue_mcp.py toolsets
    python sensei/scripts/unreal/ue_mcp.py describe <ToolsetName>
    python sensei/scripts/unreal/ue_mcp.py call <ToolsetName> <tool_name> '<json arguments>'
    python sensei/scripts/unreal/ue_mcp.py call <ToolsetName> <tool_name> @args.json
    python sensei/scripts/unreal/ue_mcp.py raw <mcp_tool_name> '<json arguments>'     (list_toolsets, describe_toolset, ...)

URL: env UE_MCP_URL, default http://127.0.0.1:8000/mcp. Prints the tool result (text content joined) or JSON.
"""
import json
import os
import sys
import urllib.error
import urllib.request

URL = os.environ.get("UE_MCP_URL", "http://127.0.0.1:8000/mcp")
TIMEOUT = float(os.environ.get("UE_MCP_TIMEOUT", "600"))


class Client:
    def __init__(self, url=URL):
        self.url = url
        self.sid = None
        self.n = 0

    def _post(self, payload, expect_reply=True):
        data = json.dumps(payload).encode()
        req = urllib.request.Request(self.url, data=data, method="POST", headers={
            "Content-Type": "application/json", "Accept": "application/json, text/event-stream",
            **({"Mcp-Session-Id": self.sid} if self.sid else {})})
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            sid = r.headers.get("Mcp-Session-Id")
            if sid:
                self.sid = sid
            body = r.read().decode("utf-8", "replace")
            ctype = r.headers.get("Content-Type", "")
        if not expect_reply or not body.strip():
            return None
        if "text/event-stream" in ctype or body.lstrip().startswith(("event:", "data:")):
            msgs = [json.loads(l[5:].strip()) for l in body.splitlines() if l.startswith("data:") and l[5:].strip()]
            for m in msgs:
                if m.get("id") == payload.get("id"):
                    return m
            return msgs[-1] if msgs else None
        return json.loads(body)

    def request(self, method, params=None):
        self.n += 1
        m = self._post({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params or {}})
        if m and "error" in m:
            raise RuntimeError(json.dumps(m["error"]))
        return (m or {}).get("result")

    def init(self):
        r = self.request("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                        "clientInfo": {"name": "ue_mcp_cli", "version": "1.0"}})
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"}, expect_reply=False)
        return r

    def tool(self, name, args=None):
        return self.request("tools/call", {"name": name, "arguments": args or {}})

    def call(self, toolset, tool, args=None):
        return self.tool("call_tool", {"toolset_name": toolset, "tool_name": tool, "arguments": args or {}})


def text_of(result):
    if result is None:
        return ""
    parts = [c.get("text", "") for c in result.get("content", []) if c.get("type") == "text"]
    out = "\n".join(parts) if parts else json.dumps(result, indent=1)
    if result.get("isError"):
        out = "ERROR: " + out
    return out


def _args(s):
    if not s:
        return {}
    if s.startswith("@"):
        return json.load(open(s[1:], encoding="utf-8"))
    return json.loads(s)


def main(argv):
    c = Client()
    try:
        info = c.init()
    except (urllib.error.URLError, ConnectionError, OSError) as e:
        print(f"UNREACHABLE {URL}: {e}")
        return 2
    cmd = argv[1] if len(argv) > 1 else "ping"
    if cmd == "ping":
        print(json.dumps({"server": (info or {}).get("serverInfo"), "protocol": (info or {}).get("protocolVersion")}))
        print(", ".join(t["name"] for t in (c.request("tools/list") or {}).get("tools", [])))
    elif cmd == "toolsets":
        print(text_of(c.tool("list_toolsets")))
    elif cmd == "describe":
        print(text_of(c.tool("describe_toolset", {"toolset_name": argv[2]})))
    elif cmd == "call":
        print(text_of(c.call(argv[2], argv[3], _args(argv[4] if len(argv) > 4 else ""))))
    elif cmd == "raw":
        print(text_of(c.tool(argv[2], _args(argv[3] if len(argv) > 3 else ""))))
    else:
        print(__doc__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

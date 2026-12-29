"""Bound only the desktop rendering of Pi tools. Native context stays in Pi."""


import json


def display_args(event):
    # These cards display a name only. Keep nested tool arguments and code
    # out of the UI stream and the turn's output budget.
    name = event.get("toolName")
    if name == "codemode" or (isinstance(name, str) and name.startswith("mcp__")):
        return ""
    args = json.dumps(event.get("args", {}), ensure_ascii=False)
    return args if len(args) <= 65536 else ""


class Previews:
    def __init__(self):
        self.remaining = 768 * 1024
        self.clipped = False
        self.partial = {}

    def render(self, result, *, partial_id=None):
        if isinstance(result, dict):
            blocks = result.get("content")
            if isinstance(blocks, list):
                result = "\n".join(
                    b["text"] for b in blocks if isinstance(b, dict)
                    and b.get("type") == "text" and isinstance(b.get("text"), str)
                )
            else:
                result = ""
        if not isinstance(result, str) or not result:
            return ""
        # Updates can contain cumulative snapshots, including nested MCP results.
        limit = min(self.remaining, 32768)
        if partial_id is not None:
            limit = min(limit, 8192 - self.partial.get(partial_id, 0))
        data = result[:limit + 1].encode("utf-8", "replace")
        if len(data) > limit:
            self.clipped = True
            marker = b"\n[Preview truncated]"
            data = data[:max(0, limit - len(marker))].decode("utf-8", "ignore").encode() + marker
            if limit < len(marker):
                data = b"" if partial_id is not None else marker.strip()
        self.remaining = max(0, self.remaining - len(data))
        if partial_id is not None:
            self.partial[partial_id] = self.partial.get(partial_id, 0) + len(data)
        return data.decode()

"""Per-request progress for user-initiated status queries and the final connection notes."""

from dataclasses import dataclass


_PHASES = {
    "starting": "正在准备资料", "retrieving": "查阅资料中", "reasoning": "分析中",
    "calculating": "计算中", "battle": "正在运行战斗仿真", "python": "正在执行 Python 计算",
    "restoring": "正在读取已保存的结果", "publishing": "正在整理和发送结果",
}
_PROXY = {
    "proxy_switch": "已尝试备用代理。",
    "proxy_restored": "已通过备用代理继续处理。",
    "proxy_failed": "备用代理也连接失败。",
    "proxy_timeout": "使用备用代理等待接口响应时超时。",
    "proxy_responded": "已通过备用代理收到接口响应。",
}


def _duration(seconds: float) -> str:
    minutes, seconds = divmod(max(0, int(seconds)), 60)
    return f"{minutes} 分 {seconds} 秒" if minutes else f"{seconds} 秒"


@dataclass
class ProgressSummary:
    phase: str = ""
    round_number: int = 0
    round_started: float = 0
    tools: int = 0
    finished: bool = False
    routing_note: str = ""
    proxy_note: str = ""

    def update(self, stage: str, now: float) -> str:
        """Use the actual analysis loop, excluding routing, retries and restored tools."""
        if stage.startswith("round:"):
            number = int(stage.removeprefix("round:"))
            if number > self.round_number:
                self.round_number = number
                self.round_started = now
            stage = "reasoning"
        elif stage == "tool_finished":
            self.tools += 1
            return ""
        label = _PHASES.get(stage, "")
        if stage in _PROXY:
            self.proxy_note = "主线路重试 5 次仍未连通，" + _PROXY[stage]
            label = "正在尝试备用代理" if stage == "proxy_switch" else "分析中"
        elif stage.startswith("routing_fallback:"):
            provider = stage.removeprefix("routing_fallback:")
            self.routing_note = f"{provider} 分流不可用，已尝试备用方案。"
            label = "正在切换分流方式"
        if not label or label == self.phase:
            return ""
        self.phase = label
        return label

    def describe(self, now: float, received_at: float, ahead: int = 0) -> str:
        total = _duration(now - received_at)
        if not self.phase:
            return f"排队中，前面还有 {ahead} 个任务 · 已等 {total}"
        if self.phase == _PHASES["publishing"]:
            rounds = f"已完成 {self.round_number} 轮 · " if self.finished and self.round_number else ""
            return f"{self.phase}\n{rounds}工具执行 {self.tools} 次 · 总计 {total}"
        if not self.round_number:
            return f"{self.phase} · 尚未进入模型分析轮次\n总计 {total}"
        return (f"第 {self.round_number} 轮 · {self.phase}\n"
                f"已完成 {self.round_number - 1} 轮 · 工具执行 {self.tools} 次\n"
                f"本轮 {_duration(now - self.round_started)} · 总计 {total}")

    def footer(self) -> str:
        return "\n".join(filter(None, (self.routing_note, self.proxy_note)))

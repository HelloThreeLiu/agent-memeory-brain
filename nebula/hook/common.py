"""两个入口共用的常量与结果类型（P1.5c 审查 N-9）。

``Outcome`` 和宿主名在 ``prompt_submit`` / ``session_start`` 各写一遍，改一处漏一处
就会出现"两个 hook 记到不同 host"这类安静的不一致——而 host 是去重集的匹配键之一
（§10.7 配置前提 3）。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from nebula.adapter.project import ProjectRef, resolve_for_host
from nebula.hook.payload import Payload

#: 必须与 MCP 配置里的 ``--host`` 同名：去重集的"最近两分钟"窗口靠它匹配 MCP 落下的行
HOST_DEFAULT = "workbuddy"

#: ``SessionStart`` 落日志时 ``query`` 的固定前缀（§10.7）。统计脚本靠它把开场注入与
#: 用户消息轮次分开；去重靠它把开场块排除在外（D-3，见 :mod:`nebula.hook.dedup`）。
SESSION_START_PREFIX = "session-start:"

#: ``payload.cwd`` 缺失时按序尝试的环境变量（D-1，2026-12-03）。
#:
#: 真机数据：3 次 ``SessionStart`` 的 ``injection_log.project_id`` 全是 ``NULL``，
#: 而同一 session 的 ``UserPromptSubmit`` 能拿到项目——宿主在会话开场阶段没把工作目录
#: 放进 payload。开场块因此只看得见 ``global`` 分区，而库里通常一条 global 都没有，
#: 于是开场通道**从来注入过内容**（覆盖率却记了满分，见 ``scripts/coverage.py``）。
CWD_ENV_KEYS: tuple[str, ...] = ("WORKBUDDY_PROJECT_DIR", "CLAUDE_PROJECT_DIR", "PWD")


@dataclass(frozen=True)
class ProjectLookup:
    """一次"这一轮属于哪个项目"的判定结果。

    ``origin`` 说明 id 是哪来的（``payload`` / ``env:NAME`` / ``process`` / ``none``），
    ``note`` 只在拿不到或校验失败时给一句人话——排障全靠它，否则现场只有"开场 0 条"。
    """

    ref: ProjectRef | None
    origin: str
    note: str | None = None

    @property
    def project_id(self) -> str | None:
        return None if self.ref is None else self.ref.project_id


def resolve_payload_project(payload: Payload) -> ProjectLookup:
    """把 payload 折成"有效项目"：``payload.cwd`` → 环境变量 → 进程 cwd。

    兜底为什么不是无条件的（审查 N-3 的顾虑仍然成立）：进程 cwd 由宿主决定，
    它可能指向另一个仓库，那样开场块会注入**别的项目**的记忆。所以非 ``payload``
    来源一律要过一道 transcript 校验——宿主自己把会话归到哪个目录，是比 cwd 更硬的
    事实。校验不过就**不采纳**（失败方向是少注入，不是注错），并把原因写进 ``note``。

    非 git 目录仍返回 ``None``：``resolve_for_host`` 已经把 loose 挡掉了（§10.4）。
    """

    ref = resolve_for_host(payload.cwd)
    if ref is not None:
        return ProjectLookup(ref, "payload")

    for key in CWD_ENV_KEYS:
        value = os.environ.get(key)
        if not value:
            continue
        ref = resolve_for_host(value)
        if ref is None:
            continue
        if not _transcript_confirms(ref, payload.transcript_path):
            return ProjectLookup(
                None, f"env:{key}", f"{key}={value} 与 transcript 目录不符，不采纳"
            )
        return ProjectLookup(ref, f"env:{key}")

    cwd = os.getcwd()
    ref = resolve_for_host(cwd)
    if ref is not None:
        if not _transcript_confirms(ref, payload.transcript_path):
            return ProjectLookup(None, "process", f"进程 cwd={cwd} 与 transcript 目录不符，不采纳")
        return ProjectLookup(ref, "process")

    return ProjectLookup(
        None,
        "none",
        f"payload.cwd={payload.cwd or '缺失'}、进程 cwd={cwd} 都解析不出项目",
    )


def _transcript_confirms(ref: ProjectRef, transcript_path: str | None) -> bool:
    """宿主把这条会话归到的目录，和 ``ref`` 是不是同一个项目。

    transcript 目录名就是路径编码（``F:/a/b`` → ``f-a-b``），拿它当独立证据：
    严格相等算通过；路径含空格/中文导致编码有偏差时，退一步看项目名是否出现在目录名里
    （``agent-memeory-brain`` ⊂ ``f-VibeCodingProject-agent-memeory-brain``）。
    没有 ``transcript_path`` 时**不把"没证据"当"反证"**，放行。
    """
    if not transcript_path:
        return True
    folder = Path(transcript_path).parent.name.lower()
    if folder == _encode(ref.root):
        return True
    name = ref.name
    return name is not None and name.lower() in folder


def _encode(path: str | Path) -> str:
    """路径编成宿主 transcript 目录名：盘符去冒号、分隔符变 ``-``、统一小写。"""
    text = str(path).replace("\\", "/").replace(":", "").replace("/", "-")
    return text.lower()


@dataclass(frozen=True)
class Outcome:
    """一次运行的结果：要注入什么 + 给 stderr 的那一句话。"""

    context: str | None
    summary: str


def event_notice(payload_event: str, expected: str) -> str | None:
    """事件名与入口不匹配时给一句提示。

    **不因此跳过**：事件名不参与任何判定，挂错入口的后果是语义错（拿空 prompt 去召回），
    跳过会让整条通道静默失效——那比"多跑一次"糟得多。所以只让它可见（进 stderr 摘要），
    功能照跑，失败方向选"多说话"而不是"不说话"。
    """
    if not payload_event or payload_event == expected:
        return None
    return f"事件名不匹配（期望 {expected}，收到 {payload_event}）"

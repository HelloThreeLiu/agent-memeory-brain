"""两个入口共用的常量与结果类型（P1.5c 审查 N-9）。

``Outcome`` 和宿主名在 ``prompt_submit`` / ``session_start`` 各写一遍，改一处漏一处
就会出现"两个 hook 记到不同 host"这类安静的不一致——而 host 是去重集的匹配键之一
（§10.7 配置前提 3）。
"""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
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
#: 前三个是宿主写给 hook 进程的项目目录——WorkBuddy 文档明示的是 ``CODEBUDDY_PROJECT_DIR``，
#: 本机 WorkBuddy 5.11.3 实际给的是 ``CLAUDE_PROJECT_DIR``；``PWD`` 是从调起 hook 的 shell
#: 继承来的，最不可靠，所以排最后。
#:
#: 真机数据：``SessionStart`` 的 payload 没有 ``cwd``（WorkBuddy 文档的输入示例里本来就没有），
#: 修复前 6 行真实调用（3 个会话）的 ``injection_log.project_id`` 全是 ``NULL``，而同一
#: session 的 ``UserPromptSubmit`` 能拿到项目。开场块因此只看得见 ``global`` 分区，而库里
#: 通常一条 global 都没有，于是开场通道**从未注入过内容**（覆盖率却记了满分，见
#: ``scripts/coverage.py``）。
CWD_ENV_KEYS: tuple[str, ...] = (
    "CODEBUDDY_PROJECT_DIR",
    "WORKBUDDY_PROJECT_DIR",
    "CLAUDE_PROJECT_DIR",
    "PWD",
)

#: 读 transcript 头部找会话 ``cwd`` 的上限（字符数）。宿主每条记录都带 ``cwd``，头几行就能
#: 读到；设上限是为了不被一条超长记录拖住——这条链每次开场都跑。
TRANSCRIPT_HEAD_CHARS = 65536


@dataclass(frozen=True)
class ProjectLookup:
    """一次"这一轮属于哪个项目"的判定结果。

    ``origin`` 说明 id 是哪来的（``payload`` / ``env:NAME`` / ``process`` / ``none``）；
    全部落空时它是最后一个被否决的候选。``note`` 在拿不到项目、或有候选被 transcript
    否决时给一句人话——排障全靠它，否则现场只有"开场 0 条"。
    """

    ref: ProjectRef | None
    origin: str
    note: str | None = None

    @property
    def project_id(self) -> str | None:
        return None if self.ref is None else self.ref.project_id


def resolve_payload_project(payload: Payload) -> ProjectLookup:
    """把 payload 折成"有效项目"：``payload.cwd`` → 环境变量 → 进程 cwd。

    兜底为什么不是无条件的（审查 N-3 的顾虑仍然成立）：环境变量和进程 cwd 都不由本次
    会话决定，可能指向另一个仓库，那样开场块会注入**别的项目**的记忆。所以非 ``payload``
    来源一律要过一道 transcript 校验——宿主自己把会话归到哪个目录，是比 cwd 更硬的事实。

    校验不过**只否决这一个候选**，接着试下一个：被否决的候选不可信，不该连带否决后面
    有独立证据的候选。全部落空才返回 ``None``（失败方向是少注入，不是注错），并把每个
    候选为什么被否决写进 ``note``。

    非 git 目录仍返回 ``None``：``resolve_for_host`` 已经把 loose 挡掉了（§10.4）。
    """

    ref = resolve_for_host(payload.cwd)
    if ref is not None:
        return ProjectLookup(ref, "payload")

    rejected: list[str] = []
    origin = "none"
    for key in CWD_ENV_KEYS:
        value = os.environ.get(key)
        if not value:
            continue
        ref = resolve_for_host(value)
        if ref is None:
            continue
        origin = f"env:{key}"
        if _transcript_confirms(ref, payload.transcript_path):
            return ProjectLookup(ref, origin, _skipped_note(rejected))
        rejected.append(f"{key}={value}")

    cwd = os.getcwd()
    ref = resolve_for_host(cwd)
    if ref is not None:
        origin = "process"
        if _transcript_confirms(ref, payload.transcript_path):
            return ProjectLookup(ref, origin, _skipped_note(rejected))
        rejected.append(f"进程 cwd={cwd}")

    if rejected:
        return ProjectLookup(None, origin, f"{'；'.join(rejected)} 与 transcript 不符，均不采纳")
    return ProjectLookup(
        None,
        "none",
        f"payload.cwd={payload.cwd or '缺失'}、进程 cwd={cwd} 都解析不出项目",
    )


def _skipped_note(rejected: Sequence[str]) -> str | None:
    """前面有候选被 transcript 否决时留一句，否则 ``None``（stderr 里改报 ``cwd来源=``）。"""
    if not rejected:
        return None
    return f"{'；'.join(rejected)} 与 transcript 不符，未采纳"


def _transcript_confirms(ref: ProjectRef, transcript_path: str | None) -> bool:
    """宿主把这条会话归到的目录，和 ``ref`` 是不是同一个项目。

    最硬的证据是 transcript 里宿主自己记的 ``cwd``（每条记录都带）：它解析出的项目与候选
    是**同一个 ``project_id``** 才算通过。按项目比而不是按路径比，是为了让"同一个仓库换
    目录算同一个项目"（§10.4）在这里也成立——会话开在仓库子目录、worktree 里时，路径不同
    但项目相同，应当采纳；名字有包含关系的兄弟仓库（``service`` / ``service-admin``）项目
    不同，必须拒绝。

    读不到 ``cwd``（文件还没建、只有元信息行）时退回目录名的严格相等。**不做子串匹配**：
    目录名是有损编码（``-`` 既可能是分隔符也可能是名字里的字符），子串匹配会让 ``api``
    命中 ``capital-tracker``，把别的项目认成当前项目。

    没有 ``transcript_path`` 时**不把"没证据"当"反证"**，放行。
    """
    if not transcript_path:
        return True
    session_cwd = _session_cwd(transcript_path)
    if session_cwd is not None:
        session_ref = resolve_for_host(session_cwd)
        return session_ref is not None and session_ref.project_id == ref.project_id
    return Path(transcript_path).parent.name.lower() == _encode(ref.root)


def _session_cwd(transcript_path: str) -> str | None:
    """从 transcript 头部取宿主记录的会话 ``cwd``；读不到返回 ``None``。

    只读开头 :data:`TRANSCRIPT_HEAD_CHARS` 个字符，逐行解析到第一条带 ``cwd`` 的记录为止。
    任何读取/解析失败都当作"没有证据"，不向上抛：取证据这一步不该让整条链路失败。
    """
    budget = TRANSCRIPT_HEAD_CHARS
    try:
        with open(transcript_path, encoding="utf-8", errors="replace") as handle:
            while budget > 0:
                line = handle.readline(budget)
                if not line:
                    break
                budget -= len(line)
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if isinstance(record, dict):
                    cwd = record.get("cwd")
                    if isinstance(cwd, str) and cwd.strip():
                        return cwd.strip()
    except OSError:
        return None
    return None


def _encode(path: str | Path) -> str:
    """路径编成宿主 transcript 目录名：盘符去冒号、分隔符变 ``-``、统一小写。

    宿主只把盘符小写、其余保留大小写（``F:/a/B`` → ``f-a-B``），所以比较时两边都要 ``lower()``。
    """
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

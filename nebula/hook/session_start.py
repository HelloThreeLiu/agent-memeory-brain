"""``SessionStart`` hook：会话开场注入项目核心（§10.7）。

与 ``prompt_submit`` 的差别只有三处，每一处都有代价上的理由：

1. **没有 prompt。** 选取走 :func:`nebula.recall.core.core_memories` 的"非查询"路径：
   pinned + 本项目 top-N。没有查询就算相关性是没有意义的，所以它不算。
2. **``injection_log.query`` 用固定标记** ``session-start:<source>``：统计脚本要能把
   "开场注入"与"用户消息轮次"分开（评审 n-2），否则覆盖率的分母会把开场块也算一轮。
3. **不记账**，只落 ``injection_log``：开场块是无条件背景，不构成"这条被用到"的证据。
   给它记账会让重要度最高的那几条每会话 +1、`last_recalled` 永远新鲜，§9.5 的衰减对
   它们永久失效。

也**不查去重集**：resume / compact 之后上下文里的内容可能已经没了，按 per-session
去重抑制重注入会让开场块彻底消失。反过来，它落下的行**也不进去重集**（D-3，见
:mod:`nebula.hook.dedup`）：本机 ``resume`` 形态下开场块没有进过上下文，日志却照记。

顺序上有一条是审查换来的（M-4 / 剩余风险 1）：**先写 stdout、后落日志**。开场块只有
真的输出成功才允许进 `injection_log`——写都没写出去的，不能被统计成"开场块产出过"。
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from collections.abc import Callable, Sequence
from datetime import datetime

from nebula.core.timeutil import fmt, now_ts, parse_ts
from nebula.core.viewer import Viewer
from nebula.hook.common import (
    HOST_DEFAULT,
    SESSION_START_PREFIX,
    Outcome,
    event_notice,
    resolve_payload_project,
)
from nebula.hook.db import open_hook_database
from nebula.hook.payload import Payload, parse
from nebula.hook.render import Block, render_session_block
from nebula.hook.summary import emit, failure, line, note, utf8_streams
from nebula.recall.core import CORE_PINNED, CORE_PROJECT, core_memories
from nebula.store.write_service import WriteService

#: 自身耗时软上限（与 prompt_submit 同口径）
SOFT_DEADLINE_MS = 5000

#: 本入口服务的事件名（N-9）
EVENT = "SessionStart"


def run(
    payload: Payload,
    db: str | None,
    *,
    host: str = HOST_DEFAULT,
    now: datetime | None = None,
    deliver: Callable[[str], bool] | None = None,
) -> Outcome:
    """选内容、渲染、输出、落日志。**异常一律上抛**，由 :func:`main` 兜成 fail-open。"""
    started = time.perf_counter()
    stamp = fmt(now) if now is not None else now_ts()
    conn = open_hook_database(db, deadline_ms=SOFT_DEADLINE_MS)
    try:
        lookup = resolve_payload_project(payload)
        # 不传 viewer_session：与 prompt_submit 同口径（private 分区不注入，§10.7 已知限制 1）
        viewer = Viewer(session_id=None, project_id=lookup.project_id, host=host)
        items = core_memories(conn, viewer, now=stamp)
        block = render_session_block(
            [item for item in items if item.pinned],
            [item for item in items if not item.pinned],
            project_label=None if lookup.ref is None else lookup.ref.name,
        )
        elapsed_ms = (time.perf_counter() - started) * 1000
        if elapsed_ms > SOFT_DEADLINE_MS:
            return Outcome(None, line(f"跳过·超时 {elapsed_ms:.0f}ms"))

        delivered = True
        if block.text and deliver is not None:
            delivered = deliver(block.text)
        if delivered:
            _settle(
                conn,
                block=block,
                payload=payload,
                project_id=lookup.project_id,
                host=host,
                stamp=stamp,
                elapsed_ms=elapsed_ms,
            )
    finally:
        conn.close()

    notice = event_notice(payload.event, EVENT)
    if block.text:
        detail = "输出失败·未落日志" if not delivered else f"开场 {len(block.hits)} 条"
        detail = f"{detail} {elapsed_ms:.0f}ms"
    else:
        detail = f"无内容 {elapsed_ms:.0f}ms"
    # 拿不到项目是这个通道最可能的静默失效点（2026-12-03 实测：真机 startup 三次全空）：
    # 只写"无内容"看不出是"库里没有"还是"不知道这是哪个项目"，那句 note 是唯一线索
    if lookup.note is not None:
        detail = f"{detail}·{lookup.note}"
    elif lookup.origin != "payload":
        detail = f"{detail}·cwd来源={lookup.origin}"
    if notice is not None:
        detail = f"{notice}·{detail}"
    return Outcome(block.text or None, line(detail))


def _settle(
    conn: sqlite3.Connection,
    *,
    block: Block,
    payload: Payload,
    project_id: str | None,
    host: str,
    stamp: str,
    elapsed_ms: float,
) -> None:
    """只落 ``injection_log``（不记账），失败只写 stderr。"""
    moment = parse_ts(stamp)
    try:
        WriteService(conn).log_injection(
            # 标记常量与去重、覆盖率脚本共用一份：各写一遍，改一处漏一处就是静默失效
            query=f"{SESSION_START_PREFIX}{payload.source or 'unknown'}",
            memory_ids=[hit.id for hit in block.hits],
            chars=block.chars,
            top_k=CORE_PINNED + CORE_PROJECT,
            host=host,
            session_id=payload.session_id,
            project_id=project_id,
            elapsed_ms=round(elapsed_ms, 3),
            now=moment,
        )
    except Exception as exc:
        note(failure(exc))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="nebula.hook.session_start",
        description="SessionStart hook：会话开场注入项目核心（§10.7）",
    )
    parser.add_argument("--db", default=None, help="库路径（默认 ~/.nebula/memory.db）")
    parser.add_argument(
        "--host", default=HOST_DEFAULT, help="宿主名，必须与 MCP 的 --host 同名"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """**永远返回 0**（§10.7 fail-open）。"""
    utf8_streams()
    args, _ = build_parser().parse_known_args(argv)
    try:
        outcome = run(
            parse(sys.stdin.read()),
            args.db,
            host=args.host,
            deliver=lambda text: emit(EVENT, text),
        )
    except Exception as exc:
        note(failure(exc))
        return 0
    note(outcome.summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

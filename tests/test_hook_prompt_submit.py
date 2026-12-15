"""P1.5c：``UserPromptSubmit`` hook 的契约、记账、去重与 fail-open。

对应设计文档 §10.7 与方案 §10 的测试计划。四类断言要特别当回事，因为它们的失败
模式都是"看起来正常"：

- **内部消息不落任何行**：落了行，覆盖率分母就被宿主自己的通知灌满；
- **同一 prompt 两轮只记一次账**：多记会让 ``last_recalled`` 永不老化，§9.5 的
  30 天遗忘永远不触发，且没有事后修复工具；
- **失败一律退出 0**：hook 抛非零退出码会拦住用户的消息，记忆系统就成了可用性单点；
- **锁争用与账本故障都不许拖住/吃掉这一轮注入**（审查 C-1 / M-4）：账本是账，注入是读。
"""

from __future__ import annotations

import io
import json
import os
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from nebula.core.timeutil import fmt
from nebula.hook.common import CWD_ENV_KEYS, _encode
from nebula.hook.db import HOOK_BUSY_TIMEOUT_MS, open_hook_database
from nebula.hook.payload import (
    Payload,
    internal_message,
    is_user_turn,
    parse,
    strip_wrappers,
)
from nebula.hook.prompt_submit import QUERY_MAX_CHARS, main, run
from nebula.hook.render import LINE_MAX_CHARS, PROMPT_MAX_CHARS, render_prompt_block
from nebula.recall.search import Hit
from nebula.store.write_service import WriteResult, WriteService

ROOT = Path(__file__).resolve().parents[1]

#: 可注入的"当前时刻"。**种数据必须用同一个 T0**：`recall` 的候选池有时间窗谓词
#: （§9.4），记忆若按真实时间写入，在 T0 那一刻还没生效，用例会看到"无命中"。
T0 = datetime(2026, 5, 1, 10, 0, 0)

Invoke = Callable[[str], "tuple[int, str, str]"]
Write = Callable[..., WriteResult]


def _payload(prompt: str, *, session: str = "s-1", cwd: str | None = None) -> Payload:
    return Payload(
        event="UserPromptSubmit",
        session_id=session,
        cwd=cwd,
        prompt=prompt,
        transcript_path=None,
    )


def _raw(prompt: str, *, session: str = "s-1", cwd: str | None = None) -> str:
    return json.dumps(
        {
            "hook_event_name": "UserPromptSubmit",
            "session_id": session,
            "cwd": cwd,
            "prompt": prompt,
            "transcript_path": "/tmp/t.jsonl",
        },
        ensure_ascii=False,
    )


@pytest.fixture()
def invoke(monkeypatch: pytest.MonkeyPatch, db_path: Path) -> Invoke:
    """走 ``main`` 的完整路径（stdin → stdout/stderr），返回 (退出码, stdout, stderr)。"""

    def _invoke(raw: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        monkeypatch.setattr(sys, "stdin", io.StringIO(raw))
        monkeypatch.setattr(sys, "stdout", out)
        monkeypatch.setattr(sys, "stderr", err)
        code = main(["--db", str(db_path)])
        return code, out.getvalue(), err.getvalue()

    return _invoke


def _injections(conn: sqlite3.Connection) -> list[tuple[str, str | None, str]]:
    rows = conn.execute(
        "SELECT query, session, memory_ids FROM injection_log ORDER BY ts"
    ).fetchall()
    return [(str(row["query"]), row["session"], str(row["memory_ids"])) for row in rows]


# --------------------------------------------------------------------- 契约


def test_main_emits_hook_specific_output_with_the_block(
    invoke: Invoke, write: Write, conn: sqlite3.Connection
) -> None:
    write("构建命令是 npm run build", scope="global")

    code, out, err = invoke(_raw("构建命令是什么"))

    assert code == 0
    data = json.loads(out)
    context = data["hookSpecificOutput"]["additionalContext"]
    assert data["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"
    assert context.startswith("[记忆|本次检索]")
    assert "mem-1" in context
    assert "feedback" in context  # 尾注：纠错入口
    assert len(context) <= PROMPT_MAX_CHARS
    assert "[nebula-hook] 注入 1 条" in err
    logged = _injections(conn)
    assert len(logged) == 1
    assert logged[0][2] == '["mem-1"]'


def test_query_is_truncated_in_the_log(
    invoke: Invoke, write: Write, conn: sqlite3.Connection
) -> None:
    write("构建命令是 npm run build", scope="global")

    invoke(_raw("构建命令" * 100))

    assert len(_injections(conn)[0][0]) == QUERY_MAX_CHARS


# ------------------------------------------------------- 内部消息（探针新发现）


def test_internal_message_is_skipped_without_any_side_effect(
    invoke: Invoke, write: Write, conn: sqlite3.Connection
) -> None:
    write("构建命令是 npm run build", scope="global")

    code, out, err = invoke(
        _raw("<task-notification><task-id>x</task-id><status>completed</status></task-notification>")
    )

    assert code == 0
    assert out == ""
    assert "跳过·内部消息" in err
    assert _injections(conn) == []
    assert conn.execute("SELECT recall_count FROM memories WHERE id = 'mem-1'").fetchone()[0] == 0


def test_unknown_tag_is_skipped_but_reported(invoke: Invoke) -> None:
    code, out, err = invoke(_raw("<custom-tag>x</custom-tag>"))

    assert code == 0
    assert out == ""
    assert "未知内部标签 <custom-tag>" in err


# ----------------------------------------------------------------- 记账口径


def test_second_round_with_the_same_prompt_injects_and_records_nothing(
    db_path: Path, write: Write, conn: sqlite3.Connection
) -> None:
    write("构建命令是 npm run build", scope="global", now=T0)

    first = run(_payload("构建命令是什么"), str(db_path), now=T0)
    second = run(_payload("构建命令是什么"), str(db_path), now=T0 + timedelta(minutes=10))

    assert first.context is not None
    assert second.context is None
    assert "跳过·已注入" in second.summary
    row = conn.execute("SELECT recall_count, last_recalled FROM memories").fetchone()
    assert row["recall_count"] == 1
    # 第二轮不许刷 last_recalled，否则"30 天未召回"的判据永远不成立
    assert row["last_recalled"] == fmt(T0)


def test_only_the_injected_hits_are_recorded(
    db_path: Path, write: Write, conn: sqlite3.Connection
) -> None:
    """记的是"进了块的那几条"，不是"召回出来的全部"。"""
    for index in range(5):
        write(f"构建命令是 npm run build 第{index}号补充说明", scope="global", now=T0)

    outcome = run(_payload("构建命令是什么"), str(db_path), now=T0)

    assert outcome.context is not None
    logged = json.loads(_injections(conn)[0][2])
    recorded = [
        str(row["id"])
        for row in conn.execute("SELECT id FROM memories WHERE recall_count > 0").fetchall()
    ]
    assert sorted(logged) == sorted(recorded)
    assert len(recorded) == 3  # PROMPT_TOP_K


# ------------------------------------------------------------------- 去重


def test_session_dedup_has_no_window(
    db_path: Path, write: Write, conn: sqlite3.Connection
) -> None:
    write("构建命令是 npm run build", scope="global", now=T0)
    WriteService(conn).log_injection(
        query="构建命令",
        memory_ids=["mem-1"],
        chars=40,
        top_k=3,
        host="workbuddy",
        session_id="s-1",
        now=T0 - timedelta(hours=3),
    )

    outcome = run(_payload("构建命令是什么"), str(db_path), now=T0)

    assert outcome.context is None
    assert "跳过·已注入" in outcome.summary


def test_session_start_rows_do_not_suppress_the_first_prompt(
    db_path: Path, write: Write, conn: sqlite3.Connection
) -> None:
    """开场块落过日志 ≠ 模型看到过（D-3，2026-12-03 真机）。

    WorkBuddy 5.11.3 在 ``resume`` 形态下收下 ``SessionStart`` 的 ``hookSpecificOutput``
    后没有放进上下文（模型自报），但 ``_settle`` 照常记了 ``injection_log``。若它参与
    去重，这几条记忆在整个会话里再也注入不出来——链路上每步都成功，模型一条都看不到。
    """
    write("构建命令是 npm run build", scope="global", now=T0)
    WriteService(conn).log_injection(
        query="session-start:startup",
        memory_ids=["mem-1"],
        chars=40,
        top_k=5,
        host="workbuddy",
        session_id="s-1",
        now=T0,  # 与下面的 prompt 同一刻：第二支 host 窗口也会命中，两支都得排除
    )

    outcome = run(_payload("构建命令是什么"), str(db_path), now=T0)

    assert outcome.context is not None
    assert "跳过·已注入" not in outcome.summary


def test_mcp_injection_inside_the_window_suppresses_the_same_item(
    db_path: Path, write: Write, conn: sqlite3.Connection
) -> None:
    """MCP 侧 ``session`` 是 NULL，只能靠 host + 两分钟窗口兜住（评审 M-2b）。"""
    write("构建命令是 npm run build", scope="global", now=T0)
    WriteService(conn).log_injection(
        query="构建命令",
        memory_ids=["mem-1"],
        chars=40,
        top_k=3,
        host="workbuddy",
        session_id=None,
        now=T0 - timedelta(seconds=60),
    )

    outcome = run(_payload("构建命令是什么"), str(db_path), now=T0)

    assert outcome.context is None


def test_mcp_injection_outside_the_window_does_not_suppress(
    db_path: Path, write: Write, conn: sqlite3.Connection
) -> None:
    write("构建命令是 npm run build", scope="global", now=T0)
    WriteService(conn).log_injection(
        query="构建命令",
        memory_ids=["mem-1"],
        chars=40,
        top_k=3,
        host="workbuddy",
        session_id=None,
        now=T0 - timedelta(seconds=200),
    )

    outcome = run(_payload("构建命令是什么"), str(db_path), now=T0)

    assert outcome.context is not None


# ------------------------------------------------- 项目身份兜底（D-1，入口级）


def test_payload_without_cwd_resolves_the_project_from_the_host_env(
    db_path: Path,
    write: Write,
    conn: sqlite3.Connection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """payload 没有 cwd 时，与 session_start 共用同一条兜底链。

    第二轮审查 M-4：把 ``prompt_submit`` 的解析退回"只认 payload.cwd"后全量用例照样
    全绿。本项目分区看得见 = 项目身份解析对了；退回去就只剩 global 分区，无命中。
    """
    root = tmp_path / "demo"
    (root / ".nebula").mkdir(parents=True)
    (root / ".nebula" / "project.json").write_text(
        json.dumps({"project_id": "p-demo"}), encoding="utf-8"
    )
    folder = tmp_path / "projects" / _encode(root)
    folder.mkdir(parents=True)
    transcript = folder / "s-1.jsonl"
    transcript.write_text(
        json.dumps({"type": "message", "role": "user", "cwd": str(root)}) + "\n", encoding="utf-8"
    )
    write("构建命令为 npm run build", scope="project", project_id="p-demo", now=T0)
    for key in CWD_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.chdir(tmp_path)

    payload = Payload(
        event="UserPromptSubmit",
        session_id="s-1",
        cwd=None,
        prompt="构建命令是什么",
        transcript_path=str(transcript),
    )
    outcome = run(payload, str(db_path), now=T0)

    assert outcome.context is not None and "npm run build" in outcome.context
    assert conn.execute("SELECT project_id FROM injection_log").fetchone()[0] == "p-demo"


# --------------------------------------------------------------- 零命中 / 失败


def test_no_hit_injects_nothing_but_still_logs_a_row(
    db_path: Path, write: Write, conn: sqlite3.Connection
) -> None:
    write("构建命令是 npm run build", scope="global", now=T0)

    outcome = run(_payload("完全不相关的希腊字母 αβγ"), str(db_path), now=T0)

    assert outcome.context is None
    assert "无命中" in outcome.summary
    assert _injections(conn)[0][2] == "[]"


def test_broken_database_is_fail_open(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """库路径是个目录：打不开也必须退出 0、不往 stdout 写、stderr 有摘要。"""
    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr(sys, "stdin", io.StringIO(_raw("构建命令是什么")))
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)

    code = main(["--db", str(tmp_path)])

    assert code == 0
    assert out.getvalue() == ""
    assert "[nebula-hook] 失败·" in err.getvalue()


def test_bad_json_is_fail_open(invoke: Invoke) -> None:
    code, out, err = invoke("not json")

    assert code == 0
    assert out == ""
    assert "失败·" in err


# ------------------------------------------------------------------- 可见性


def test_other_project_and_private_rows_never_reach_the_block(
    db_path: Path, write: Write, conn: sqlite3.Connection
) -> None:
    write("构建命令是 npm run build", scope="project", project_id="p-other", now=T0)
    write("构建命令是 npm run build", visibility="private", session_id="s-2", now=T0)

    # loose 目录 → 只有 global 可见；不给 viewer_session → private 一律不可见
    outcome = run(
        _payload("构建命令是什么", cwd=str(db_path.parent / "loose")), str(db_path), now=T0
    )

    assert outcome.context is None
    assert _injections(conn)[0][2] == "[]"


# ------------------------------------------------------------- 渲染单元用例


def _hit(memory_id: str = "mem-1", content: str = "内容", *, pointer_count: int = 0) -> Hit:
    return Hit(
        id=memory_id,
        content=content,
        assertion_type="observation",
        role="agent",
        fact_key=None,
        layer="episodic",
        importance=0.5,
        relevance=0.6,
        score=0.5,
        seq=1,
        pinned=False,
        pointer_count=pointer_count,
    )


def test_clip_keeps_the_id_and_marks_the_cut() -> None:
    block = render_prompt_block([_hit(content="很长的说明" * 60)])

    line = block.text.splitlines()[1]
    assert line.endswith("（mem-1）")
    assert "…" in line
    assert len(line) <= LINE_MAX_CHARS + len("[observation|agent] ") + len("（mem-1）")


def test_budget_drops_items_and_says_how_many() -> None:
    hits = [_hit(f"mem-{index}", "说明" * 40) for index in range(1, 4)]

    block = render_prompt_block(hits, max_chars=200)

    assert len(block.text) <= 200
    assert block.dropped == 2
    assert len(block.hits) == 1
    assert "另有 2 条未列出" in block.text


def test_top_k_caps_the_block_but_counts_the_rest() -> None:
    hits = [_hit(f"mem-{index}") for index in range(1, 6)]

    block = render_prompt_block(hits)

    assert [hit.id for hit in block.hits] == ["mem-1", "mem-2", "mem-3"]
    assert block.dropped == 2
    assert "另有 2 条未列出" in block.text


def test_empty_input_renders_nothing() -> None:
    block = render_prompt_block([])

    assert block.text == ""
    assert block.hits == ()


def test_pointer_line_is_kept() -> None:
    block = render_prompt_block([_hit(pointer_count=2)])

    assert "另有 2 条未验证异议（expand mem-1）" in block.text


# ------------------------------------------------------- payload 解析单元用例


@pytest.mark.parametrize(
    ("prompt", "expected"),
    [
        ("<task-notification>x</task-notification>", (True, None)),
        ("构建命令是什么", (False, None)),
        ("关于 <task-notification> 的处理", (False, None)),
        ("<3 哈哈", (False, None)),
        ("<custom-tag>x</custom-tag>", (True, "custom-tag")),
    ],
)
def test_internal_message(prompt: str, expected: tuple[bool, str | None]) -> None:
    assert internal_message(prompt) == expected


def test_parse_tolerates_missing_fields() -> None:
    payload = parse('{"hook_event_name": "UserPromptSubmit"}')

    assert payload.event == "UserPromptSubmit"
    assert payload.session_id is None
    assert payload.prompt == ""


def test_parse_rejects_bad_json() -> None:
    with pytest.raises(ValueError):
        parse("not json")


# ------------------------------------------------- N-2：包装标签不是内部消息


def test_wrapped_prompt_is_unwrapped_before_recall(
    invoke: Invoke, write: Write, conn: sqlite3.Connection
) -> None:
    """宿主换成"连包装一起给你"时，召回不能整轮失效（审查 N-2）。"""
    write("构建命令是 npm run build", scope="global")
    wrapped = (
        '<system-reminder data-role="user-context">\n'
        "<user_info>\nOS Version: win32\n</user_info>\n"
        "<user_query>构建命令是什么</user_query>\n"
        "</system-reminder>"
    )

    code, out, err = invoke(_raw(wrapped))

    assert code == 0
    assert "mem-1" in json.loads(out)["hookSpecificOutput"]["additionalContext"]
    # 落库的 query 也必须是用户原话，不能带宿主样板
    assert _injections(conn)[0][0] == "构建命令是什么"
    assert "跳过" not in err


def test_strip_wrappers_keeps_plain_text_intact() -> None:
    assert strip_wrappers("  构建命令是什么  ") == "构建命令是什么"
    # 只有外壳、没有 user_query：保留里面的内容，不整段丢掉
    assert strip_wrappers("<system-reminder>x</system-reminder>") == "x"
    # 壳里只有标签块（user_info 这类宿主样板）→ 认 user_query
    tags_only = (
        '<system-reminder data-role="user-context">'
        "<user_info>ctx</user_info><user_query>真话</user_query></system-reminder>"
    )
    assert strip_wrappers(tags_only) == "真话"
    # 壳里还有正文（不是只有标签块）→ 不认 user_query，保持原样（R2-1）
    mixed = '<system-reminder a="1">前缀<user_query>真话</user_query></system-reminder>'
    assert strip_wrappers(mixed) == "前缀<user_query>真话</user_query>"
    # 前缀外壳：壳外还有正文（复审残余风险 3）
    prefix = '<system-reminder data-role="user-context">ctx</system-reminder>真正的提问'
    assert strip_wrappers(prefix) == "真正的提问"


def test_user_query_tag_inside_prose_does_not_truncate() -> None:
    """复审 R2-1：正文里**提到**这个标签时，不能把话截成标签里的内容。

    这段文本既要去召回，又要落进 ``injection_log.query``——截错了两边都错，还不报错。
    """
    inline = "帮我看下这段代码 <user_query>foo</user_query> 有什么问题"
    assert strip_wrappers(inline) == inline

    twice = "对比 <user_query>a</user_query> 和 <user_query>b</user_query> 哪个好"
    assert strip_wrappers(twice) == twice


def test_control_wrapper_is_not_a_user_turn() -> None:
    """复审 R2-2：``data-role="error-recovery"`` 是宿主自动续跑，不是用户说话。

    实测这类消息剥壳后是一句英文样板：既会被当成一轮（分母多算），hook 也会拿它去召回。
    """
    control = (
        '<system-reminder data-role="error-recovery">'
        "Network error occurred, please continue</system-reminder>"
    )

    assert internal_message(control) == (True, None)
    assert is_user_turn(control) is False
    assert is_user_turn('<system-reminder data-role="user-context">x</system-reminder>') is True
    assert is_user_turn("构建命令是什么") is True


def test_control_wrapper_is_skipped_by_the_hook(invoke: Invoke, conn: sqlite3.Connection) -> None:
    control = (
        '<system-reminder data-role="error-recovery">'
        "Network error occurred, please continue</system-reminder>"
    )

    code, out, err = invoke(_raw(control))

    assert code == 0
    assert out == ""
    assert "跳过·内部消息" in err
    assert _injections(conn) == []


# -------------------------------------- C-1 / M-4：锁争用与账本故障


def test_hook_connection_uses_a_short_busy_timeout(db_path: Path) -> None:
    """55.3s 的根因是 ``connect()`` 的 10s busy_timeout × 5 次 BEGIN 尝试。

    上界写死成 1000 而不是只跟常量比：只比常量的话，把常量改大这条用例照样绿。
    """
    conn = open_hook_database(str(db_path), deadline_ms=5000)
    try:
        timeout = conn.execute("PRAGMA busy_timeout").fetchone()[0]
    finally:
        conn.close()

    assert timeout <= 1000, f"等锁上限 {timeout}ms 太大：5 次 BEGIN 会超出 5s 软上限"
    assert timeout == HOOK_BUSY_TIMEOUT_MS


def test_write_lock_does_not_stall_the_hook_nor_drop_the_injection(
    db_path: Path, write: Write
) -> None:
    """另一个连接持写锁时：必须快速返回，且这一轮的注入不许丢（C-1 + M-4）。

    WAL 下写锁不挡读，所以召回照常、只有记账会失败——正是审查实测的那个形态：
    「块已渲染完成，stdout 为空」。
    """
    write("构建命令是 npm run build", scope="global", now=T0)
    blocker = sqlite3.connect(db_path, isolation_level=None)
    blocker.execute("PRAGMA busy_timeout = 1000")
    blocker.execute("BEGIN IMMEDIATE")
    try:
        started = time.perf_counter()
        outcome = run(_payload("构建命令是什么"), str(db_path), now=T0)
        elapsed = time.perf_counter() - started
    finally:
        blocker.execute("ROLLBACK")
        blocker.close()

    assert elapsed < 5.0, f"锁争用下耗时 {elapsed:.1f}s，超出软上限（旧实现 55s）"
    assert outcome.context is not None  # 账本失败不许吃掉注入
    assert outcome.summary.startswith("[nebula-hook] 注入 1 条")


def test_accounting_failure_keeps_the_block(
    db_path: Path, write: Write, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M-4 的直接复现：日志写失败时 stdout 仍要有注入块。"""
    write("构建命令是 npm run build", scope="global", now=T0)

    def _boom(*_: object, **__: object) -> str:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(WriteService, "log_injection", _boom)

    delivered: list[str] = []
    outcome = run(
        _payload("构建命令是什么"),
        str(db_path),
        now=T0,
        deliver=lambda text: delivered.append(text) or True,
    )

    assert delivered and "mem-1" in delivered[0]
    assert outcome.context is not None


# ------------------------------------------------ M-2：stdout 关闭时退出 0


def test_closed_stdout_still_exits_zero(write: Write, db_path: Path) -> None:
    """管道被宿主关掉时，CPython 的二次 flush 会把退出码改成 120（审查 M-2）。"""
    write("构建命令是 npm run build", scope="global")
    script = (
        "import os, sys\n"
        "os.close(1)\n"
        "from nebula.hook.prompt_submit import main\n"
        f"sys.exit(main(['--db', {str(db_path)!r}]))\n"
    )

    result = subprocess.run(
        [sys.executable, "-c", script],
        input=_raw("构建命令是什么"),
        text=True,
        encoding="utf-8",
        capture_output=True,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
    )

    assert result.returncode == 0, result.stderr
    assert "输出失败" in result.stderr


# ------------------------------------------------- N-1：一轮只有一个时钟


def test_log_row_uses_the_injected_now(
    db_path: Path, write: Write, conn: sqlite3.Connection
) -> None:
    write("构建命令是 npm run build", scope="global", now=T0)

    run(_payload("构建命令是什么"), str(db_path), now=T0)

    assert conn.execute("SELECT ts FROM injection_log").fetchone()[0] == fmt(T0)

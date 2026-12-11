"""P1.5c：``SessionStart`` 开场块——非查询选取、可见性、预算、不记账。

开场块是**唯一不看 prompt 的注入路径**，所以它有两条独有风险：

- 看不到 prompt 意味着**没人会去核内容对不对**，可见性漏一个轴就会长期静默泄漏；
- 它是无条件背景，一旦记账就会让重要度最高的那几条永远不老（§9.5 失效）。
两条都在下面钉住。
"""

from __future__ import annotations

import io
import json
import sqlite3
import sys
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import pytest

from nebula.core.viewer import Viewer
from nebula.hook.common import CWD_ENV_KEYS, _encode
from nebula.hook.payload import parse
from nebula.hook.render import SESSION_MAX_CHARS
from nebula.hook.session_start import main, run
from nebula.recall.core import core_memories
from nebula.store.write_service import WriteResult

T0 = datetime(2026, 5, 1, 10, 0, 0)

Invoke = Callable[[str], "tuple[int, str, str]"]
Write = Callable[..., WriteResult]


def _project_dir(tmp_path: Path, *, project_id: str = "p-demo", name: str = "demo") -> Path:
    """造一个带 ``.nebula/project.json`` 的项目（不依赖 git 命令）。"""
    root = tmp_path / name
    (root / ".nebula").mkdir(parents=True)
    (root / ".nebula" / "project.json").write_text(
        json.dumps({"project_id": project_id}), encoding="utf-8"
    )
    return root


def _raw(cwd: Path, *, session: str = "s-1", source: str = "startup") -> str:
    return json.dumps(
        {
            "hook_event_name": "SessionStart",
            "session_id": session,
            "cwd": str(cwd),
            "source": source,
            "transcript_path": "/tmp/t.jsonl",
        },
        ensure_ascii=False,
    )


def _raw_without_cwd(transcript: str, *, session: str = "s-1", source: str = "resume") -> str:
    """真机形态：WorkBuddy 给 ``SessionStart`` 的 payload 里没有 ``cwd``。"""
    return json.dumps(
        {
            "hook_event_name": "SessionStart",
            "session_id": session,
            "transcript_path": transcript,
            "source": source,
        },
        ensure_ascii=False,
    )


def _transcript_of(tmp_path: Path, session_dir: Path) -> str:
    """按宿主真实形态造 transcript：放在 ``projects/<路径编码>/`` 下，记录里带会话 cwd。"""
    raw = str(session_dir)
    folder = tmp_path / "projects" / _encode(session_dir)
    folder.mkdir(parents=True)
    path = folder / "s-1.jsonl"
    path.write_text(
        json.dumps({"type": "session-meta", "sessionId": "s-1"})
        + "\n"
        + json.dumps({"type": "message", "role": "user", "cwd": raw[:1].lower() + raw[1:]})
        + "\n",
        encoding="utf-8",
    )
    return str(path)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """清掉真实环境里的宿主变量 / PWD：项目身份的用例不能被开发机的环境影响。"""
    for key in CWD_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


@pytest.fixture()
def invoke(monkeypatch: pytest.MonkeyPatch, db_path: Path) -> Invoke:
    def _invoke(raw: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        monkeypatch.setattr(sys, "stdin", io.StringIO(raw))
        monkeypatch.setattr(sys, "stdout", out)
        monkeypatch.setattr(sys, "stderr", err)
        code = main(["--db", str(db_path)])
        return code, out.getvalue(), err.getvalue()

    return _invoke


def _logs(conn: sqlite3.Connection) -> list[tuple[str, str | None, str]]:
    rows = conn.execute(
        "SELECT query, session, memory_ids FROM injection_log ORDER BY ts"
    ).fetchall()
    return [(str(row["query"]), row["session"], str(row["memory_ids"])) for row in rows]


def _context(raw: str) -> str:
    """从宿主契约里取出注入正文（D-2：``SessionStart`` 走 ``hookSpecificOutput``）。

    断言落在宿主要认的 JSON 结构上，而不是"stdout 里有字"——三个字段逐个核对：
    ``hookEventName`` 少了宿主就不认这次输出（P1.5c 评审 m-4），而它是这里唯一没法从
    正文里看出来的字段。
    """
    if not raw.strip():
        return ""
    payload = json.loads(raw)
    assert payload["continue"] is True
    assert payload["hookSpecificOutput"]["hookEventName"] == "SessionStart"
    return str(payload["hookSpecificOutput"]["additionalContext"])


def _seed(write: Write) -> None:
    """核心 / 本项目 / 他项目 / 私有 / 他宿主 / 全局普通，各一条。"""
    write(
        "接口统一用 POST",
        assertion_type="decision",
        role="user",
        scope="global",
        pinned=True,
        importance=1.0,
        now=T0,
    )
    write("构建命令为 npm run build", scope="project", project_id="p-demo", importance=0.9, now=T0)
    write("构建命令为 npm run make", scope="project", project_id="p-other", importance=0.99, now=T0)
    write(
        "私密吐槽一句",
        scope="project",
        project_id="p-demo",
        visibility="private",
        session_id="s-2",
        now=T0,
    )
    write("别的宿主的约定", scope="host", host="other-host", importance=0.98, now=T0)
    write("全局普通背景", scope="global", importance=0.97, now=T0)


# --------------------------------------------------------------------- 契约


def test_block_shape_and_project_label(invoke: Invoke, write: Write, tmp_path: Path) -> None:
    _seed(write)
    root = _project_dir(tmp_path)

    code, out, err = invoke(_raw(root))
    ctx = _context(out)

    assert code == 0
    assert ctx.startswith("[记忆|会话开始] 项目 demo")
    assert "〔核心〕" in ctx
    assert "〔本项目〕" in ctx
    assert "接口统一用 POST" in ctx
    assert "构建命令为 npm run build" in ctx
    assert len(ctx) <= SESSION_MAX_CHARS
    assert "[nebula-hook] 开场 2 条" in err


def test_only_pinned_and_current_project_are_selected(
    invoke: Invoke, write: Write, tmp_path: Path, conn: sqlite3.Connection
) -> None:
    _seed(write)
    root = _project_dir(tmp_path)

    _, out, _ = invoke(_raw(root))

    ctx = _context(out)

    assert "npm run make" not in ctx  # 他项目
    assert "私密吐槽" not in ctx  # 他人 private
    assert "别的宿主的约定" not in ctx  # 他宿主
    assert "全局普通背景" not in ctx  # 全局但既非 pinned 也不属于本项目


def test_core_section_comes_first(invoke: Invoke, write: Write, tmp_path: Path) -> None:
    _seed(write)
    root = _project_dir(tmp_path)

    _, out, _ = invoke(_raw(root))

    ctx = _context(out)

    assert ctx.index("〔核心〕") < ctx.index("〔本项目〕")
    assert ctx.index("接口统一用 POST") < ctx.index("npm run build")


# ------------------------------------------------- 项目身份兜底（D-1，入口级）


def test_payload_without_cwd_resolves_the_project_from_the_host_env(
    invoke: Invoke,
    write: Write,
    tmp_path: Path,
    conn: sqlite3.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """真机形态走完整入口：payload 没有 cwd，项目身份只能靠宿主给的环境变量。

    第二轮审查 M-4：把 ``session_start`` 的解析退回"只认 payload.cwd"时，此前的用例
    全绿——它们每一条的 payload 都带着 cwd。这里不带，退回去就会变成"无内容"。
    """
    _seed(write)
    root = _project_dir(tmp_path)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.chdir(tmp_path)  # 进程 cwd 不是任何项目，排除第三级

    code, out, err = invoke(_raw_without_cwd(_transcript_of(tmp_path, root)))

    ctx = _context(out)
    assert code == 0
    assert ctx.startswith("[记忆|会话开始] 项目 demo")
    assert "构建命令为 npm run build" in ctx  # 本项目分区看得见 = 项目身份解析对了
    assert "cwd来源=env:CLAUDE_PROJECT_DIR" in err
    assert conn.execute("SELECT project_id FROM injection_log").fetchone()[0] == "p-demo"


def test_payload_without_cwd_falls_back_to_the_process_cwd(
    invoke: Invoke,
    write: Write,
    tmp_path: Path,
    conn: sqlite3.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed(write)
    root = _project_dir(tmp_path)
    monkeypatch.chdir(root)

    code, out, err = invoke(_raw_without_cwd(_transcript_of(tmp_path, root)))

    assert code == 0
    assert "构建命令为 npm run build" in _context(out)
    assert "cwd来源=process" in err
    assert conn.execute("SELECT project_id FROM injection_log").fetchone()[0] == "p-demo"


def test_payload_without_cwd_and_a_foreign_candidate_injects_nothing(
    invoke: Invoke,
    write: Write,
    tmp_path: Path,
    conn: sqlite3.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """候选指向别的仓库时不许注错：只给 global 的置顶项，且日志里的 project_id 留空。"""
    _seed(write)
    root = _project_dir(tmp_path)
    elsewhere = _project_dir(tmp_path, project_id="p-other", name="elsewhere")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(elsewhere))
    monkeypatch.chdir(tmp_path)

    code, out, err = invoke(_raw_without_cwd(_transcript_of(tmp_path, root)))

    ctx = _context(out)
    assert code == 0
    assert "npm run make" not in ctx  # 别人项目的记忆
    assert "构建命令为 npm run build" not in ctx  # 候选被否决后没有项目身份，本项目分区也不可见
    assert "接口统一用 POST" in ctx  # global 置顶项照常
    assert "不符" in err
    assert conn.execute("SELECT project_id FROM injection_log").fetchone()[0] is None


# --------------------------------------------------------- 日志与不记账（§10.7）


def test_injection_log_marks_the_session_start_query(
    invoke: Invoke, write: Write, tmp_path: Path, conn: sqlite3.Connection
) -> None:
    _seed(write)
    root = _project_dir(tmp_path)

    invoke(_raw(root, session="s-9", source="resume"))

    logged = _logs(conn)
    assert len(logged) == 1
    query, session, ids = logged[0]
    assert query == "session-start:resume"  # 统计脚本靠前缀把开场与对话轮次分开
    assert session == "s-9"
    assert len(json.loads(ids)) == 2


def test_session_start_does_not_record_recall_count(
    invoke: Invoke, write: Write, tmp_path: Path, conn: sqlite3.Connection
) -> None:
    """开场块是无条件背景，不构成"这条被用到"的证据；记了账它们就永远不老。"""
    _seed(write)
    root = _project_dir(tmp_path)

    invoke(_raw(root))
    invoke(_raw(root, session="s-2", source="resume"))

    rows = conn.execute("SELECT recall_count FROM memories").fetchall()
    assert [row[0] for row in rows] == [0] * len(rows)


# ----------------------------------------------------------------- 空与失败


def test_empty_library_injects_nothing_but_still_logs(
    invoke: Invoke, tmp_path: Path, conn: sqlite3.Connection
) -> None:
    code, out, err = invoke(_raw(_project_dir(tmp_path)))

    assert code == 0
    assert out == ""
    assert "无内容" in err
    assert _logs(conn) == [("session-start:startup", "s-1", "[]")]


def test_broken_database_is_fail_open(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr(sys, "stdin", io.StringIO(_raw(_project_dir(tmp_path))))
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)

    code = main(["--db", str(tmp_path)])

    assert code == 0
    assert out.getvalue() == ""
    assert "[nebula-hook] 失败·" in err.getvalue()


# ------------------------------------------------------------------- 预算


def test_budget_caps_the_block_and_says_how_many(
    write: Write, tmp_path: Path, db_path: Path
) -> None:
    """两段都塞满（各 5 条长正文）时，10 条 × 120 字装不进 1200 字符。"""
    for index in range(5):
        write(
            f"置顶约定第{index}条：" + "很长的说明" * 30,
            assertion_type="decision",
            role="user",
            scope="global",
            pinned=True,
            now=T0,
        )
        write(
            f"项目约定第{index}条：" + "很长的说明" * 30,
            scope="project",
            project_id="p-demo",
            importance=0.5,
            now=T0,
        )

    outcome = run(parse(_raw(_project_dir(tmp_path))), str(db_path), now=T0)

    assert outcome.context is not None
    assert len(outcome.context) <= SESSION_MAX_CHARS
    assert "条未列出" in outcome.context
    assert outcome.context.count("（mem-") < 10  # 确实有整条没进来，不是缩了字数硬塞


# --------------------------------------------------------- 非查询选取单元用例


def test_core_memories_without_project_only_takes_pinned(
    write: Write, conn: sqlite3.Connection
) -> None:
    _seed(write)

    hits = core_memories(conn, Viewer(host="workbuddy"), now="2026-05-01T10:00:00+00:00")

    assert [hit.content for hit in hits] == ["接口统一用 POST"]


def test_core_memories_orders_by_importance_within_the_project(
    write: Write, conn: sqlite3.Connection
) -> None:
    write("低重要度", scope="project", project_id="p-demo", importance=0.2, now=T0)
    write("高重要度", scope="project", project_id="p-demo", importance=0.9, now=T0)

    hits = core_memories(
        conn,
        Viewer(project_id="p-demo", host="workbuddy"),
        now="2026-05-01T10:00:00+00:00",
    )

    assert [hit.content for hit in hits] == ["高重要度", "低重要度"]
    assert all(hit.relevance == 0.0 for hit in hits)  # 没有查询，就没有相关性

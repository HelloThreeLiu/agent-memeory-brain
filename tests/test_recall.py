"""P0-4：候选池谓词、一席制、档位优先、双注入例外与固定查询集回归。"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from nebula.recall.search import Hit, recall
from nebula.store.write_service import WriteResult, WriteService
from tests.seed import QUERIES, seeded_contents

BASE = datetime(2026, 5, 1, 9, 0, tzinfo=UTC)


@pytest.fixture()
def seeded(service: WriteService) -> int:
    for _slug, content in seeded_contents():
        service.remember(content, evidence=("ep-seed",), importance=0.5)
    return len(seeded_contents())


def test_seed_set_has_two_hundred_rows(seeded: int) -> None:
    assert seeded == 200


def test_fixed_query_set_hit_rate_stays_at_baseline(
    conn: sqlite3.Connection, seeded: int
) -> None:
    """20 个查询、top-5 里出现目标主题即算命中。

    P0 与 P1（加 weight/confidence 因子后）实测都是 19/20 = 95%。门槛钉在 90%
    而不是 70%：允许 2 条因合成种子太泛而失手，但不允许打分改动悄悄掉点。
    合成数据基线不是真实场景结论。
    """
    hits = 0
    misses: list[str] = []
    for query, slug in QUERIES:
        result = recall(conn, query, 5, record=False)
        if any(f"【{slug}】" in hit.content for hit in result.hits):
            hits += 1
        else:
            misses.append(f"{query} → {slug}")
    assert hits / len(QUERIES) >= 0.90, f"命中 {hits}/{len(QUERIES)}；未命中：{misses}"


def test_recall_is_fast_enough(conn: sqlite3.Connection, seeded: int) -> None:
    """这里测纯检索（``record=False``）；含记账的端到端耗时在 500 轮压测里覆盖。"""
    timings: list[float] = []
    for query, _slug in QUERIES:
        timings.append(recall(conn, query, 5, record=False).elapsed_ms)
    timings.sort()
    p95 = timings[int(len(timings) * 0.95) - 1]
    assert p95 < 100.0, f"p95 = {p95:.1f}ms"


def test_empty_query_returns_nothing(conn: sqlite3.Connection, seeded: int) -> None:
    assert recall(conn, "  ").hits == ()


def test_expired_version_is_not_in_candidate_pool(
    conn: sqlite3.Connection, write: Callable[..., WriteResult]
) -> None:
    write(
        "接口方法定为 POST",
        assertion_type="decision",
        role="user",
        fact_key="pool.api",
        now=BASE,
    )
    write(
        "接口方法改用 GET",
        assertion_type="decision",
        role="user",
        fact_key="pool.api",
        now=BASE + timedelta(days=1),
    )
    result = recall(conn, "接口方法", 5)
    assert [hit.content for hit in result.hits] == ["接口方法改用 GET"]
    # 断言候选数，别让一席制把谓词失效掩盖掉（两条同键最后也会只剩一条）
    assert result.candidate_count == 1


def test_expired_row_without_fact_key_is_excluded(
    conn: sqlite3.Connection, write: Callable[..., WriteResult]
) -> None:
    """没有 fact_key 就没有一席制兜底，谓词坏了会直接进 top-k。"""
    row = write("孤立条目：调试端口 8080")
    conn.execute(
        "UPDATE memories SET valid_to = ? WHERE id = ?", ("2026-01-01T00:00:00+00:00", row.id)
    )
    result = recall(conn, "调试端口 8080")
    assert result.candidate_count == 0


def test_seat_is_scoped_by_project(
    conn: sqlite3.Connection, write: Callable[..., WriteResult]
) -> None:
    """两个项目各有一条 build.cmd，读路径不能把它们合并成一席。

    P1.5a 起 §10.6 生效：不传 project 的调用方**看不见** project 分区（而不是
    看见所有项目）。所以这里必须分别用两个项目视图查。
    """
    write(
        "构建命令是 npm run build",
        assertion_type="decision",
        role="user",
        scope="project",
        project_id="p1",
        fact_key="build.cmd",
    )
    write(
        "构建命令是 make build",
        assertion_type="decision",
        role="user",
        scope="project",
        project_id="p2",
        fact_key="build.cmd",
    )
    assert [hit.content for hit in recall(conn, "构建命令", 5, project_id="p1").hits] == [
        "构建命令是 npm run build"
    ]
    assert [hit.content for hit in recall(conn, "构建命令", 5, project_id="p2").hits] == [
        "构建命令是 make build"
    ]
    # 没有项目上下文 → 两个项目都不可见，也不该因为"看不见"而挤成一席
    assert recall(conn, "构建命令", 5).hits == ()


def test_host_scope_is_not_in_project_view(
    conn: sqlite3.Connection, write: Callable[..., WriteResult]
) -> None:
    write("本机装了 jq 工具", scope="host", host="pc-1", fact_key="host.jq")
    write("构建用 make 命令", scope="project", project_id="p1", fact_key="proj.build")
    # 只有项目上下文、没有宿主身份 → host 分区不可见（§10.6）
    assert recall(conn, "本机装了 jq", project_id="p1").hits == ()
    assert len(recall(conn, "构建用 make", project_id="p1").hits) == 1
    # 同一宿主 + 同一项目 → 两个分区都该看得见（审查 M-1：host 写得到也要召得回）
    hit_ids = {
        hit.content
        for hit in recall(conn, "本机装了 jq", project_id="p1", viewer_host="pc-1").hits
    }
    assert hit_ids == {"本机装了 jq 工具"}
    # 别的宿主看不见
    assert recall(conn, "本机装了 jq", project_id="p1", viewer_host="pc-2").hits == ()


def test_third_challenger_does_not_open_a_third_seat(
    conn: sqlite3.Connection, write: Callable[..., WriteResult]
) -> None:
    """双注入例外只给"仲裁对子"，同槽位的第三条不能搭便车开第三席。"""
    write("接口方法定为 POST", assertion_type="decision", role="user", fact_key="arb.seat")
    write("接口方法其实是 GET", assertion_type="observation", role="agent", fact_key="arb.seat")
    write("接口方法其实是 PATCH", assertion_type="claim", role="reviewer", fact_key="arb.seat")
    result = recall(conn, "接口方法", 5)
    assert len(result.hits) == 2
    assert {hit.assertion_type for hit in result.hits} == {"decision", "observation"}
    assert any(hit.pointer_count for hit in result.hits), "落选的异议要给指针，不能静默消失"


def test_future_valid_from_is_not_in_candidate_pool(
    conn: sqlite3.Connection, write: Callable[..., WriteResult]
) -> None:
    write(
        "未来才生效的约定：接口用 PATCH",
        fact_key="pool.future",
        valid_from="2030-01-01T00:00:00+00:00",
    )
    assert recall(conn, "接口用 PATCH").hits == ()


def test_archived_is_not_in_candidate_pool(
    conn: sqlite3.Connection, write: Callable[..., WriteResult]
) -> None:
    result = write("已经归档的旧约定：接口用 GET", fact_key="pool.archived")
    conn.execute("UPDATE memories SET status = 'archived' WHERE id = ?", (result.id,))
    assert recall(conn, "已归档的接口约定").hits == ()


def test_same_fact_key_takes_one_seat_and_reports_objection(
    conn: sqlite3.Connection, write: Callable[..., WriteResult]
) -> None:
    write(
        "构建命令是 npm run build",
        assertion_type="observation",
        role="agent",
        fact_key="seat.build",
    )
    write(
        "构建命令其实是 yarn build",
        assertion_type="claim",
        role="agent",
        fact_key="seat.build",
    )
    result = recall(conn, "构建命令是什么", 5)
    assert len(result.hits) == 1
    assert result.hits[0].assertion_type == "observation"
    assert result.hits[0].pointer_count == 1
    assert any("未验证异议" in line for line in result.lines())


def test_seat_goes_to_higher_assertion_type_even_if_score_is_lower(
    conn: sqlite3.Connection, write: Callable[..., WriteResult]
) -> None:
    write(
        "部署脚本放在 scripts/deploy",
        assertion_type="observation",
        role="agent",
        fact_key="seat.rank",
        importance=0.1,
    )
    write(
        "部署脚本好像不在 scripts/deploy",
        assertion_type="claim",
        role="agent",
        fact_key="seat.rank",
        importance=1.0,
    )
    result = recall(conn, "部署脚本放在哪里", 5)
    assert result.hits[0].assertion_type == "observation"


def test_open_arbitration_pair_is_injected_together(
    conn: sqlite3.Connection, write: Callable[..., WriteResult]
) -> None:
    write("接口方法定为 POST", assertion_type="decision", role="user", fact_key="arb.inject")
    write("接口方法其实是 GET", assertion_type="observation", role="agent", fact_key="arb.inject")
    result = recall(conn, "接口方法", 5)
    assert len(result.hits) == 2
    assert {hit.assertion_type for hit in result.hits} == {"decision", "observation"}


def test_injection_line_marks_unverified_claims() -> None:
    """claim / hypothesis 必须带"未验证"，否则注入时和 observation 长得一模一样。"""
    base = Hit(
        id="mem-1",
        content="接口方法存疑",
        assertion_type="claim",
        role="reviewer",
        fact_key=None,
        layer="semantic",
        importance=0.5,
        relevance=0.5,
        score=0.3,
        seq=1,
        pinned=False,
    )
    assert "|未验证" in base.format_line()
    assert "|未验证" in replace(base, assertion_type="hypothesis").format_line()
    assert "|未验证" not in replace(base, assertion_type="observation").format_line()


def test_private_rows_are_filtered_in_the_pool(
    conn: sqlite3.Connection, write: Callable[..., WriteResult]
) -> None:
    write(
        "私有片段：我的本地调试端口是 9222",
        visibility="private",
        session_id="s-1",
    )
    assert recall(conn, "本地调试端口").hits == ()
    visible = recall(conn, "本地调试端口", viewer_session="s-1")
    assert len(visible.hits) == 1


def test_superseded_history_does_not_crowd_out_the_current_version(
    conn: sqlite3.Connection, write: Callable[..., WriteResult]
) -> None:
    """失效版本不进 FTS，也不能占满候选名额（2026-12-14 复查）。

    旧实现只管 archived/deleted 的 FTS，``supersede_old`` 只写 ``valid_to``；
    同一个 fact_key 更新超过候选上限（100）后，FTS 的 top-100 全是被取代的旧版，
    当前条在过滤阶段被丢掉，召回直接返回 0 条。
    """
    current: WriteResult | None = None
    for index in range(120):
        current = write(
            f"存储后端选择 Postgres 方案 v{index:03d}",
            assertion_type="decision",
            role="user",
            fact_key="scale.db",
            now=BASE + timedelta(minutes=2 * index),
        )
    assert current is not None
    assert conn.execute("SELECT COUNT(*) FROM memories_fts").fetchone()[0] == 1

    result = recall(conn, "存储后端 Postgres", 5, record=False)
    assert [hit.id for hit in result.hits] == [current.id]


def test_other_projects_do_not_crowd_out_the_visible_pool(
    conn: sqlite3.Connection, write: Callable[..., WriteResult]
) -> None:
    """分区过滤同样必须先于 FTS LIMIT：别的项目 120 条同词记录不能挤掉本项目那条。"""
    for _ in range(120):
        write("接口统一使用 POST 方法", scope="project", project_id="other-project")
    mine = write("接口统一使用 POST 方法", scope="project", project_id="my-project")

    result = recall(conn, "接口统一使用 POST 方法", 5, project_id="my-project", record=False)
    assert [hit.id for hit in result.hits] == [mine.id]

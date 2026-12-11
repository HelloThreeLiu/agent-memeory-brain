"""hook 的项目解析兜底链（D-1，2026-12-03；第二轮审查 M-1 / M-4 / N-3 / N-5 补强）。

起因是一条真机数据：6 行真实 ``SessionStart`` 调用（3 个会话）的 ``injection_log.project_id``
全是 ``NULL``，而同一 session 的 ``UserPromptSubmit`` 能拿到项目。WorkBuddy 的 ``SessionStart``
payload 里没有 ``cwd``（官方输入示例就没有），于是开场块只看得见 ``global`` 分区——库里
往往一条 global 都没有，开场通道因此**从未注入过任何内容**，覆盖率却记了满分。

这里的用例钉住四件事：兜底顺序（payload → env → process）、非 ``payload`` 来源必须过
transcript 校验、校验**按项目比而不是按路径比**（同一个仓库换目录仍是同一个项目，名字有
包含关系的兄弟仓库不是）、以及校验不过时**宁可不注入**（审查 N-3 的失败方向）。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from nebula.adapter.project import resolve_for_host
from nebula.hook.common import (
    CWD_ENV_KEYS,
    TRANSCRIPT_HEAD_CHARS,
    _encode,
    _session_cwd,
    _transcript_confirms,
    resolve_payload_project,
)
from nebula.hook.payload import Payload


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """清掉真实环境里的 PWD / 宿主变量，否则本机跑测会得到"意外命中"。"""
    for key in CWD_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def _project(tmp_path: Path, *, name: str = "demo", project_id: str = "p-demo") -> Path:
    root = tmp_path / name
    (root / ".nebula").mkdir(parents=True)
    (root / ".nebula" / "project.json").write_text(
        json.dumps({"project_id": project_id}), encoding="utf-8"
    )
    return root


def _git_repo_with_remote(tmp_path: Path, *, name: str = "repo") -> Path:
    """带 remote 的 git 仓库（只造 ``.git/config``，不调 git 命令）。"""
    root = tmp_path / name
    (root / ".git").mkdir(parents=True)
    (root / ".git" / "config").write_text(
        f'[remote "origin"]\n\turl = https://example.com/acme/{name}.git\n', encoding="utf-8"
    )
    return root


def _worktree_of(repo: Path, path: Path) -> Path:
    """git worktree：``.git`` 是一个指向主检出 ``.git`` 目录的文件。"""
    path.mkdir(parents=True)
    pointer = os.path.relpath(repo / ".git", path)
    (path / ".git").write_text(f"gitdir: {pointer}\n", encoding="utf-8")
    return path


def _transcript(tmp_path: Path, root: Path, *, session: str = "s-1") -> str:
    """按宿主规则造一个**空的** transcript 路径：目录名 = 根路径编码，文件里还没有记录。"""
    folder = tmp_path / "projects" / _encode(root)
    folder.mkdir(parents=True)
    path = folder / f"{session}.jsonl"
    path.write_text("", encoding="utf-8")
    return str(path)


def _session_transcript(tmp_path: Path, session_dir: Path, *, session: str = "s-1") -> str:
    """按宿主真实形态造 transcript：首行是 ``session-meta``（不带 cwd），其后每条记录带 cwd。

    本机 60 个 transcript 里 59 个在头部就能读到 ``cwd``；盘符被宿主小写（``F:\\`` → ``f:\\``）。
    """
    folder = tmp_path / "projects" / _encode(session_dir)
    folder.mkdir(parents=True)
    raw = str(session_dir)
    host_cwd = raw[:1].lower() + raw[1:]
    path = folder / f"{session}.jsonl"
    path.write_text(
        json.dumps({"type": "session-meta", "sessionId": session})
        + "\n"
        + json.dumps({"type": "message", "role": "user", "cwd": host_cwd})
        + "\n",
        encoding="utf-8",
    )
    return str(path)


def _payload(cwd: str | None, transcript: str | None) -> Payload:
    return Payload(
        event="SessionStart",
        session_id="s-1",
        cwd=cwd,
        prompt="",
        transcript_path=transcript,
        source="startup",
    )


# --------------------------------------------------------------- 兜底顺序


def test_payload_cwd_wins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _project(tmp_path)
    other = _project(tmp_path, name="other", project_id="p-other")
    monkeypatch.chdir(other)  # 进程 cwd 指向别处也不该影响判定

    lookup = resolve_payload_project(_payload(str(root), _transcript(tmp_path, root)))

    assert lookup.origin == "payload"
    assert lookup.project_id == "p-demo"
    assert lookup.note is None


def test_missing_cwd_falls_back_to_process_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """真机形态：payload 没有 cwd，只有进程 cwd 可用。"""
    root = _project(tmp_path)
    monkeypatch.chdir(root)

    lookup = resolve_payload_project(_payload(None, _transcript(tmp_path, root)))

    assert lookup.origin == "process"
    assert lookup.project_id == "p-demo"


def test_process_cwd_from_another_project_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """进程 cwd 落到别的仓库时必须拒绝：`_settle` 会把 project_id 记进日志，
    开场块也会注入别人项目的记忆（审查 N-3 的原始担忧）。transcript 是硬证据。"""
    mine = _project(tmp_path, project_id="p-mine")
    elsewhere = _project(tmp_path, name="elsewhere", project_id="p-elsewhere")
    monkeypatch.chdir(elsewhere)

    lookup = resolve_payload_project(_payload(None, _transcript(tmp_path, mine)))

    assert lookup.ref is None
    assert lookup.origin == "process"
    assert lookup.note is not None and "不符" in lookup.note


def test_everything_missing_reports_why(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """拿不到项目时 note 必须说清楚试过什么——现场 stderr 只有这一行线索。"""
    loose = tmp_path / "no-git"
    loose.mkdir()
    monkeypatch.chdir(loose)

    lookup = resolve_payload_project(_payload(None, None))

    assert lookup.ref is None
    assert lookup.origin == "none"
    assert lookup.note is not None
    assert "payload.cwd" in lookup.note and "进程 cwd" in lookup.note


def test_env_beats_process_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    installed = _project(tmp_path, name="installed", project_id="p-installed")
    monkeypatch.setenv("WORKBUDDY_PROJECT_DIR", str(installed))
    monkeypatch.chdir(_project(tmp_path, name="elsewhere", project_id="p-elsewhere"))

    lookup = resolve_payload_project(_payload(None, _transcript(tmp_path, installed)))

    assert lookup.origin == "env:WORKBUDDY_PROJECT_DIR"
    assert lookup.project_id == "p-installed"


def test_env_without_transcript_is_trusted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """没有 transcript 就无从校验："没证据"不等于"反证"，按 env 采纳。"""
    installed = _project(tmp_path, name="installed", project_id="p-installed")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(installed))

    lookup = resolve_payload_project(_payload(None, None))

    assert lookup.origin == "env:CLAUDE_PROJECT_DIR"
    assert lookup.project_id == "p-installed"


def test_codebuddy_project_dir_is_consulted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """WorkBuddy 文档明示的项目目录变量是 ``CODEBUDDY_PROJECT_DIR``，不能只认兼容别名。"""
    installed = _project(tmp_path, name="installed", project_id="p-installed")
    monkeypatch.setenv("CODEBUDDY_PROJECT_DIR", str(installed))

    lookup = resolve_payload_project(_payload(None, _transcript(tmp_path, installed)))

    assert lookup.origin == "env:CODEBUDDY_PROJECT_DIR"
    assert lookup.project_id == "p-installed"


# ------------------------------------------------- transcript 校验（按项目比）


def test_env_candidate_from_another_project_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """真机命中的就是 env 这一级，它的校验必须真的生效：env 指向别的仓库时不采纳。"""
    mine = _project(tmp_path, project_id="p-mine")
    stale = _project(tmp_path, name="stale", project_id="p-stale")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(stale))
    monkeypatch.chdir(tmp_path)  # 进程 cwd 不是任何项目

    lookup = resolve_payload_project(_payload(None, _session_transcript(tmp_path, mine)))

    assert lookup.ref is None
    assert lookup.origin == "env:CLAUDE_PROJECT_DIR"
    assert lookup.note is not None and "CLAUDE_PROJECT_DIR" in lookup.note and "不符" in lookup.note


def test_sibling_project_name_is_not_adopted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``service`` 是 ``service-admin`` 目录名的子串，但它们是两个项目。

    第二轮审查 M-1：旧的子串兜底会把候选 ``service`` 采纳成 ``service-admin`` 会话的项目，
    注入的是别人项目的记忆，而且 ``note=None``，看上去像一次干净的成功。
    """
    service = _project(tmp_path, name="service", project_id="p-service")
    service_admin = _project(tmp_path, name="service-admin", project_id="p-service-admin")
    monkeypatch.setenv("PWD", str(service))
    monkeypatch.chdir(tmp_path)

    lookup = resolve_payload_project(_payload(None, _session_transcript(tmp_path, service_admin)))

    assert lookup.ref is None
    assert lookup.note is not None and "不符" in lookup.note


def test_short_name_inside_another_folder_is_not_adopted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``api`` 出现在 ``capital-tracker`` 里（c**api**tal）；子串匹配必然误采纳。"""
    api = _project(tmp_path, name="api", project_id="p-api")
    capital = _project(tmp_path, name="capital-tracker", project_id="p-capital")
    monkeypatch.setenv("PWD", str(api))
    monkeypatch.chdir(tmp_path)

    lookup = resolve_payload_project(_payload(None, _session_transcript(tmp_path, capital)))

    assert lookup.ref is None


def test_session_inside_a_subdirectory_of_the_repo_is_adopted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """会话开在仓库子目录：目录名与仓库根的编码不同，但项目是同一个，应当采纳。"""
    repo = _project(tmp_path, project_id="p-repo")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(repo))
    monkeypatch.chdir(tmp_path)

    lookup = resolve_payload_project(_payload(None, _session_transcript(tmp_path, repo / "sub")))

    assert lookup.project_id == "p-repo"
    assert lookup.note is None


def test_session_in_a_worktree_of_the_same_repo_is_adopted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """会话开在 worktree 里、宿主给的是主检出：路径不同，remote 相同 → 同一个项目（§10.4）。"""
    repo = _git_repo_with_remote(tmp_path)
    worktree = _worktree_of(repo, tmp_path / "wts" / "feat-x")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(repo))
    monkeypatch.chdir(tmp_path)

    lookup = resolve_payload_project(_payload(None, _session_transcript(tmp_path, worktree)))

    assert lookup.project_id == resolve_for_host(str(worktree)).project_id
    assert lookup.origin == "env:CLAUDE_PROJECT_DIR"


def test_transcript_cwd_resolving_to_no_project_does_not_confirm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """会话目录不是任何项目（loose）时，不能凭候选给它安一个项目身份（§10.4）。"""
    candidate = _project(tmp_path, project_id="p-candidate")
    loose = tmp_path / "loose"
    loose.mkdir()
    monkeypatch.setenv("PWD", str(candidate))
    monkeypatch.chdir(tmp_path)

    lookup = resolve_payload_project(_payload(None, _session_transcript(tmp_path, loose)))

    assert lookup.ref is None


# ------------------------------------------------- 读不到 cwd：退回严格相等


def test_unreadable_transcript_falls_back_to_exact_folder_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """文件里还没有带 cwd 的记录（新会话刚建）：只认目录名严格相等。"""
    mine = _project(tmp_path, project_id="p-mine")
    monkeypatch.setenv("PWD", str(mine))
    monkeypatch.chdir(tmp_path)

    lookup = resolve_payload_project(_payload(None, _transcript(tmp_path, mine)))

    assert lookup.project_id == "p-mine"


def test_unreadable_transcript_does_not_resort_to_substring(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """同上，但目录名只是包含候选的名字：没有 cwd 可读时也不许走子串。"""
    service = _project(tmp_path, name="service", project_id="p-service")
    service_admin = _project(tmp_path, name="service-admin", project_id="p-service-admin")
    monkeypatch.setenv("PWD", str(service))
    monkeypatch.chdir(tmp_path)

    lookup = resolve_payload_project(_payload(None, _transcript(tmp_path, service_admin)))

    assert lookup.ref is None


# ------------------------------------------------------- 候选链：否决不连带


def test_env_candidate_rejected_by_transcript_falls_through_to_process_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """被否决的候选只否决它自己：后面有独立证据（transcript）的进程 cwd 仍要被尝试。

    第二轮审查 N-5：旧实现遇到校验失败直接 ``return``，一个 stale 的环境变量就让
    三级兜底退化成零级。
    """
    mine = _project(tmp_path, project_id="p-mine")
    stale = _project(tmp_path, name="stale", project_id="p-stale")
    tip = _session_transcript(tmp_path, mine)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(stale))
    monkeypatch.chdir(mine)

    lookup = resolve_payload_project(_payload(None, tip))

    assert lookup.project_id == "p-mine"
    assert lookup.origin == "process"
    assert lookup.note is not None
    assert "CLAUDE_PROJECT_DIR" in lookup.note and "未采纳" in lookup.note


def test_every_rejected_candidate_is_named_in_the_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """全部落空时，note 要把试过并被否决的候选都列出来。"""
    mine = _project(tmp_path, project_id="p-mine")
    stale_env = _project(tmp_path, name="stale-a", project_id="p-a")
    stale_pwd = _project(tmp_path, name="stale-b", project_id="p-b")
    stale_cwd = _project(tmp_path, name="stale-c", project_id="p-c")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(stale_env))
    monkeypatch.setenv("PWD", str(stale_pwd))
    monkeypatch.chdir(stale_cwd)

    lookup = resolve_payload_project(_payload(None, _session_transcript(tmp_path, mine)))

    assert lookup.ref is None
    assert lookup.note is not None
    for piece in ("CLAUDE_PROJECT_DIR=", "PWD=", "进程 cwd=", "均不采纳"):
        assert piece in lookup.note


# ------------------------------------------------------------- 取证据的边界


def test_session_cwd_read_is_bounded_and_skips_broken_lines(tmp_path: Path) -> None:
    """取证据这一步不许拖住 hook，也不许被坏行带偏，更不许向上抛。"""
    folder = tmp_path / "projects" / "f-x"
    folder.mkdir(parents=True)
    path = folder / "s-1.jsonl"

    # 一行远超预算、且没有换行的垃圾：读到预算就停
    path.write_text("x" * (TRANSCRIPT_HEAD_CHARS * 2), encoding="utf-8")
    assert _session_cwd(str(path)) is None

    # 坏行跳过，取后面第一条带 cwd 的记录
    path.write_text(
        "not json\n" + json.dumps({"type": "message", "cwd": "F:/x"}) + "\n", encoding="utf-8"
    )
    assert _session_cwd(str(path)) == "F:/x"

    # 打不开（这里给的是目录）与根本不存在：都当作"没有证据"
    assert _session_cwd(str(folder)) is None
    assert _session_cwd(str(tmp_path / "nope" / "s-1.jsonl")) is None


def test_transcript_confirms_passes_without_a_transcript(tmp_path: Path) -> None:
    """没有 transcript_path：不把"没证据"当"反证"。"""
    assert _transcript_confirms(resolve_for_host(str(_project(tmp_path))), None) is True

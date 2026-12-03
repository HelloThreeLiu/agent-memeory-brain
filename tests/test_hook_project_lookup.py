"""hook 的项目解析兜底链（D-1，2026-12-03）。

起因是一条真机数据：3 次真实的 ``SessionStart`` 调用，``injection_log.project_id``
全是 ``NULL``，而同一 session 的 ``UserPromptSubmit`` 能拿到项目。宿主在会话开场阶段
没把工作目录放进 payload，于是开场块只看得见 ``global`` 分区——库里往往一条 global
都没有，开场通道因此**从未注入过任何内容**，覆盖率却记了满分。

这里的用例钉住三件事：兜底顺序（payload → env → process）、非 ``payload`` 来源必须过
transcript 校验、以及校验不过时**宁可不注入**（审查 N-3 的失败方向）。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from nebula.hook.common import CWD_ENV_KEYS, _encode, resolve_payload_project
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


def _transcript(tmp_path: Path, root: Path, *, session: str = "s-1") -> str:
    """按宿主规则造一个 transcript 路径：目录名 = 根路径编码。"""
    folder = tmp_path / "projects" / _encode(root)
    folder.mkdir(parents=True)
    path = folder / f"{session}.jsonl"
    path.write_text("", encoding="utf-8")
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

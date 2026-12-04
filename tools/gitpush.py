"""备份脚本共用：把已暂存的改动提交并推送到 main 分支。

定时报告的会话里，仓库是任务启动时克隆好的，当前分支不一定是 main（可能是 claude/ 开头的工作分支），
也不一定设了上游分支和提交身份。所以这里不依赖当前分支：提交后一律推送到 origin 的 main，
被拒绝时先把 origin/main 变基进来再推。
"""
from __future__ import annotations

import subprocess
from pathlib import Path

BRANCH = "main"


def git(root: Path, *args, check=False):
    return subprocess.run(["git", "-C", str(root), *args], check=check, capture_output=True, text=True)


def staged_changes(root: Path) -> bool:
    return git(root, "diff", "--cached", "--quiet").returncode != 0


def commit_and_push(root: Path, msg: str, tries: int = 4) -> tuple[bool, str]:
    """提交已暂存的改动并推送到 main。返回（是否成功，说明）。没有暂存改动时返回 (True, "nothing")。"""
    if not staged_changes(root):
        return True, "nothing"
    if not git(root, "config", "user.name").stdout.strip():
        git(root, "config", "user.name", "Claude")
    if not git(root, "config", "user.email").stdout.strip():
        git(root, "config", "user.email", "noreply@anthropic.com")
    r = git(root, "commit", "-q", "-m", msg)
    if r.returncode != 0:
        return False, f"提交失败：{(r.stderr or r.stdout).strip()[:300]}"
    err = ""
    for _ in range(tries):
        r = git(root, "push", "-q", "origin", f"HEAD:{BRANCH}")
        if r.returncode == 0:
            return True, "pushed"
        err = (r.stderr or r.stdout).strip()
        # 远端有新提交（管线或另一份报告刚推过）：变基后重试；变基失败就放弃这次变基再试
        if git(root, "pull", "-q", "--rebase", "origin", BRANCH).returncode != 0:
            git(root, "rebase", "--abort")
    return False, f"推送到 {BRANCH} 失败：{err[:300]}"

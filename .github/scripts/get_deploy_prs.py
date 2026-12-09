from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
from typing import Any

MAX_COMMIT_LOOKUPS = 50
MAX_DISPLAY_PRS = 10
JIRA_BASE_URL = "https://jiraent.cms.gov/browse"


def gh_api(endpoint: str) -> Any:
    result = subprocess.run(
        ["gh", "api", endpoint],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        print(f"::warning::gh api failed for {endpoint}: {result.stderr.strip()}")
        return None
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        print(f"::warning::Invalid JSON from {endpoint}: {exc}")
        return None


def write_output(name: str, value: str) -> None:
    output_path = os.environ.get("GITHUB_OUTPUT")
    if not output_path:
        return
    delimiter = f"ghadelim_{secrets.token_hex(16)}"
    with open(output_path, "a", encoding="utf-8") as fh:
        fh.write(f"{name}<<{delimiter}\n")
        if value:
            fh.write(f"{value}\n")
        fh.write(f"{delimiter}\n")


def escape_slack_mrkdwn(text: str | None) -> str:
    collapsed = re.sub(r"\s+", " ", text or "").strip()
    return (
        collapsed.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def get_last_prod_sha(repo: str, run_id: str) -> str | None:
    data = gh_api(
        f"repos/{repo}/actions/workflows/deploy.yml/runs?branch=main&status=success&per_page=10"
    )
    if not isinstance(data, dict):
        return None
    for run in data.get("workflow_runs", []):
        if str(run.get("id")) != str(run_id) and run.get("head_sha"):
            return run["head_sha"]
    return None


def get_commits_to_inspect(
    repo: str, last_prod_sha: str | None, head_sha: str
) -> tuple[list[dict[str, Any]], bool]:
    fallback = [{"sha": head_sha, "parents": [], "commit": {"message": ""}}]
    if not last_prod_sha:
        return fallback, False
    compare = gh_api(f"repos/{repo}/compare/{last_prod_sha}...{head_sha}")
    if not isinstance(compare, dict):
        return fallback, False
    status = compare.get("status")
    if status == "identical":
        return [], True
    commits = compare.get("commits") or []
    if status != "ahead" or not commits:
        return fallback, False

    commits_by_sha = {c["sha"]: c for c in commits if c.get("sha")}
    first_parent: list[dict[str, Any]] = []
    seen: set[str] = set()
    cur: str | None = head_sha
    while cur and cur != last_prod_sha and cur in commits_by_sha and cur not in seen:
        seen.add(cur)
        commit_obj = commits_by_sha[cur]
        first_parent.append(commit_obj)
        parents = commit_obj.get("parents") or []
        cur = parents[0].get("sha") if parents else None

    if first_parent:
        first_parent.reverse()
        return first_parent[-MAX_COMMIT_LOOKUPS:], False
    return commits[-MAX_COMMIT_LOOKUPS:], False


def select_merged_prs(pulls: Any, sha: str) -> list[dict[str, Any]]:
    if not isinstance(pulls, list):
        return []
    merged = [pr for pr in pulls if isinstance(pr, dict) and pr.get("merged_at")]
    if not merged:
        return []
    exact = [pr for pr in merged if pr.get("merge_commit_sha") == sha]
    if exact:
        return exact
    to_main = [pr for pr in merged if (pr.get("base") or {}).get("ref") == "main"]
    return to_main or merged


def fetch_prs_for_commit(repo: str, commit_obj: dict[str, Any]) -> list[dict[str, Any]]:
    sha = commit_obj.get("sha")
    if not sha:
        return []
    pulls = gh_api(f"repos/{repo}/commits/{sha}/pulls")
    selected = select_merged_prs(pulls, sha)
    if selected:
        return selected

    message = (commit_obj.get("commit") or {}).get("message") or ""
    match = re.match(r"^Merge pull request #(\d+)\b", message)
    if match:
        pr = gh_api(f"repos/{repo}/pulls/{match.group(1)}")
        if isinstance(pr, dict) and pr.get("number"):
            return [pr]

    parents = commit_obj.get("parents") or []
    if len(parents) >= 2 and parents[1].get("sha"):
        second_parent_sha = parents[1]["sha"]
        pulls = gh_api(f"repos/{repo}/commits/{second_parent_sha}/pulls")
        return select_merged_prs(pulls, second_parent_sha)

    return []


def format_pr_bullet(pr: dict[str, Any]) -> str:
    number = pr.get("number")
    url = pr.get("html_url") or ""
    title = escape_slack_mrkdwn(pr.get("title") or "")
    branch = (pr.get("head") or {}).get("ref") or ""
    author = (pr.get("user") or {}).get("login") or ""
    pr_link = f"<{url}|#{number} {title}>"

    if author == "dependabot[bot]" or branch.startswith("dependabot/"):
        return f"• 🤖 Dependabot — {pr_link}"

    ticket_match = re.match(r"^(?:EREGCSC-)?(\d+)-", branch, re.IGNORECASE)
    if not ticket_match:
        raw_title = pr.get("title") or ""
        raw_body = pr.get("body") or ""
        ticket_match = re.search(
            r"\bEREGCSC-(\d+)\b", f"{raw_title} {raw_body}", re.IGNORECASE
        )

    if ticket_match:
        ticket = f"EREGCSC-{ticket_match.group(1)}"
        return f"• 🎫 <{JIRA_BASE_URL}/{ticket}|{ticket}> — {pr_link}"

    return f"• {pr_link}"


def build_summary(repo: str, head_sha: str, run_id: str, server_url: str) -> str:
    last_prod_sha = get_last_prod_sha(repo, run_id)
    if last_prod_sha == head_sha:
        return "\n_Re-deployment of current main (no new PRs since last production deployment)._"

    commits, is_identical = get_commits_to_inspect(repo, last_prod_sha, head_sha)
    if is_identical:
        return "\n_Re-deployment of current main (no new PRs since last production deployment)._"

    compare_url = (
        f"{server_url}/{repo}/compare/{last_prod_sha[:7]}...{head_sha[:7]}"
        if last_prod_sha
        else ""
    )

    prs: list[dict[str, Any]] = []
    seen_numbers: set[int] = set()
    for commit_obj in commits:
        for pr in fetch_prs_for_commit(repo, commit_obj):
            number = pr.get("number")
            if number and number not in seen_numbers:
                seen_numbers.add(number)
                prs.append(pr)

    if not prs:
        if compare_url:
            return f"\n_No associated PRs found (<{compare_url}|view diff since last prod deploy>)._"
        return ""

    header = "*Included PR:*" if len(prs) == 1 else f"*Included PRs ({len(prs)}):*"
    lines = [format_pr_bullet(pr) for pr in prs[:MAX_DISPLAY_PRS]]
    if len(prs) > MAX_DISPLAY_PRS:
        remaining = len(prs) - MAX_DISPLAY_PRS
        if compare_url:
            lines.append(f"• …and {remaining} more (<{compare_url}|view full diff>)")
        else:
            lines.append(f"• …and {remaining} more")

    return "\n" + "\n".join([header, *lines])


def main() -> None:
    try:
        summary = build_summary(
            repo=os.environ["REPO"],
            head_sha=os.environ["HEAD_SHA"],
            run_id=os.environ["RUN_ID"],
            server_url=os.environ["SERVER_URL"],
        )
    except Exception as exc:
        print(f"::warning::Failed to collect PR info: {exc}")
        summary = ""
    write_output("pr_summary", summary)


if __name__ == "__main__":
    main()

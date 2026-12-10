from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from typing import Any
from unittest import mock

import get_deploy_prs

REPO = "Enterprise-CMCS/cmcs-eregulations"
SERVER_URL = "https://github.com"
RUNS_ENDPOINT = (
    f"repos/{REPO}/actions/workflows/deploy.yml/runs?branch=main&status=success&per_page=10"
)


def make_pr(
    number: int,
    title: str,
    branch: str,
    author: str = "devuser",
    body: str = "",
    merge_sha: str | None = None,
    base_ref: str = "main",
    merged_at: str | None = "2026-12-09T10:00:00Z",
) -> dict[str, Any]:
    return {
        "number": number,
        "title": title,
        "html_url": f"{SERVER_URL}/{REPO}/pull/{number}",
        "head": {"ref": branch},
        "base": {"ref": base_ref},
        "user": {"login": author},
        "body": body,
        "merged_at": merged_at,
        "merge_commit_sha": merge_sha,
    }


def parse_github_output(path: str) -> dict[str, str]:
    outputs: dict[str, str] = {}
    with open(path, encoding="utf-8") as fh:
        raw_lines = fh.read().splitlines()
    idx = 0
    while idx < len(raw_lines):
        line = raw_lines[idx]
        if "<<" in line:
            key, delim = line.split("<<", 1)
            idx += 1
            val_lines: list[str] = []
            while idx < len(raw_lines) and raw_lines[idx] != delim:
                val_lines.append(raw_lines[idx])
                idx += 1
            if idx >= len(raw_lines) or raw_lines[idx] != delim:
                raise AssertionError("Unterminated GITHUB_OUTPUT heredoc")
            outputs[key] = "\n".join(val_lines)
        idx += 1
    return outputs


class TestEscapeSlackMrkdwn(unittest.TestCase):
    def test_collapses_whitespace_and_escapes_special_chars(self) -> None:
        raw = "  Fix <input>\n  & \"search\" >\tresults  "
        self.assertEqual(
            get_deploy_prs.escape_slack_mrkdwn(raw),
            "Fix &lt;input&gt; &amp; \"search\" &gt; results",
        )

    def test_handles_none_and_empty(self) -> None:
        self.assertEqual(get_deploy_prs.escape_slack_mrkdwn(None), "")
        self.assertEqual(get_deploy_prs.escape_slack_mrkdwn(""), "")


class TestFormatPrBullet(unittest.TestCase):
    def test_dependabot_detected_by_author(self) -> None:
        pr = make_pr(
            1235,
            "Bump vite from 5.x to 6.x",
            "chore/deps-update",
            author="dependabot[bot]",
        )
        self.assertEqual(
            get_deploy_prs.format_pr_bullet(pr),
            f"• 🤖 Dependabot — <{SERVER_URL}/{REPO}/pull/1235|#1235 Bump vite from 5.x to 6.x>",
        )

    def test_dependabot_detected_by_branch_with_human_author(self) -> None:
        pr = make_pr(
            1236,
            "Bump vuetify",
            "dependabot/npm_and_yarn/vuetify-abc",
            author="human-helper",
        )
        self.assertEqual(
            get_deploy_prs.format_pr_bullet(pr),
            f"• 🤖 Dependabot — <{SERVER_URL}/{REPO}/pull/1236|#1236 Bump vuetify>",
        )

    def test_jira_ticket_from_numeric_branch_prefix(self) -> None:
        pr = make_pr(1234, "Update Vuetify", "3041-vuetify-update")
        self.assertEqual(
            get_deploy_prs.format_pr_bullet(pr),
            "• 🎫 <https://jiraent.cms.gov/browse/EREGCSC-3041|EREGCSC-3041> — "
            f"<{SERVER_URL}/{REPO}/pull/1234|#1234 Update Vuetify>",
        )

    def test_jira_ticket_from_eregcsc_prefixed_branch(self) -> None:
        pr = make_pr(1237, "Add search tweak", "eregcsc-3042-search-tweak")
        self.assertEqual(
            get_deploy_prs.format_pr_bullet(pr),
            "• 🎫 <https://jiraent.cms.gov/browse/EREGCSC-3042|EREGCSC-3042> — "
            f"<{SERVER_URL}/{REPO}/pull/1237|#1237 Add search tweak>",
        )

    def test_jira_ticket_fallback_from_body(self) -> None:
        pr = make_pr(
            1238,
            "Fix Go tests",
            "hotfix-go-tests",
            body="Resolves [EREGCSC-3050](https://jiraent.cms.gov/browse/EREGCSC-3050)",
        )
        self.assertEqual(
            get_deploy_prs.format_pr_bullet(pr),
            "• 🎫 <https://jiraent.cms.gov/browse/EREGCSC-3050|EREGCSC-3050> — "
            f"<{SERVER_URL}/{REPO}/pull/1238|#1238 Fix Go tests>",
        )

    def test_ignores_unmodified_template_placeholder(self) -> None:
        pr = make_pr(
            1239,
            "Misc cleanup",
            "misc-cleanup",
            body="Resolves [EREGCSC-XXXX](https://jiraent.cms.gov/browse/EREGCSC-XXXX)",
        )
        self.assertEqual(
            get_deploy_prs.format_pr_bullet(pr),
            f"• <{SERVER_URL}/{REPO}/pull/1239|#1239 Misc cleanup>",
        )

    def test_escapes_title_special_characters(self) -> None:
        pr = make_pr(1240, "Fix \"search\" <input> & labels", "misc-cleanup")
        self.assertEqual(
            get_deploy_prs.format_pr_bullet(pr),
            f"• <{SERVER_URL}/{REPO}/pull/1240|#1240 Fix \"search\" &lt;input&gt; &amp; labels>",
        )


class TestSelectAndFetchPrs(unittest.TestCase):
    def test_select_merged_prs_prefers_exact_merge_commit(self) -> None:
        unmerged = make_pr(10, "Open PR", "10-open", merged_at=None, merge_sha="sha_a")
        back_merged = make_pr(11, "Later PR", "11-later", merge_sha="sha_b")
        exact = make_pr(12, "Exact PR", "12-exact", merge_sha="sha_a")

        result = get_deploy_prs.select_merged_prs([unmerged, back_merged, exact], "sha_a")
        self.assertEqual([pr["number"] for pr in result], [12])

    def test_select_merged_prs_falls_back_to_main_base(self) -> None:
        to_feature = make_pr(20, "Sub PR", "20-sub", base_ref="feature", merge_sha="other")
        to_main = make_pr(21, "Main PR", "21-main", base_ref="main", merge_sha="other")

        result = get_deploy_prs.select_merged_prs([to_feature, to_main], "rebased_sha")
        self.assertEqual([pr["number"] for pr in result], [21])

    def test_fetch_prs_for_commit_merge_message_fallback(self) -> None:
        routes = {
            f"repos/{REPO}/commits/sha_m/pulls": [],
            f"repos/{REPO}/pulls/456": make_pr(456, "Merged PR", "4000-merged", merge_sha="sha_m"),
        }
        commit_obj = {
            "sha": "sha_m",
            "parents": [{"sha": "p1"}, {"sha": "p2"}],
            "commit": {"message": "Merge pull request #456 from Enterprise-CMCS/4000-merged"},
        }
        with mock.patch.object(get_deploy_prs, "gh_api", side_effect=routes.get):
            prs = get_deploy_prs.fetch_prs_for_commit(REPO, commit_obj)
        self.assertEqual([pr["number"] for pr in prs], [456])

    def test_fetch_prs_for_commit_second_parent_fallback(self) -> None:
        routes = {
            f"repos/{REPO}/commits/sha_m/pulls": [],
            f"repos/{REPO}/commits/p2/pulls": [
                make_pr(789, "Second parent PR", "4001-second", merge_sha="p2")
            ],
        }
        commit_obj = {
            "sha": "sha_m",
            "parents": [{"sha": "p1"}, {"sha": "p2"}],
            "commit": {"message": "Custom merge message"},
        }
        with mock.patch.object(get_deploy_prs, "gh_api", side_effect=routes.get):
            prs = get_deploy_prs.fetch_prs_for_commit(REPO, commit_obj)
        self.assertEqual([pr["number"] for pr in prs], [789])


class TestGetLastProdSha(unittest.TestCase):
    def test_skips_current_run_id(self) -> None:
        payload = {
            "workflow_runs": [
                {"id": 999, "head_sha": "sha_cur"},
                {"id": 990, "head_sha": "sha_prev"},
            ]
        }
        with mock.patch.object(get_deploy_prs, "gh_api", return_value=payload):
            self.assertEqual(get_deploy_prs.get_last_prod_sha(REPO, "999"), "sha_prev")

    def test_returns_none_on_empty_or_error(self) -> None:
        with mock.patch.object(get_deploy_prs, "gh_api", return_value=None):
            self.assertIsNone(get_deploy_prs.get_last_prod_sha(REPO, "999"))
        with mock.patch.object(get_deploy_prs, "gh_api", return_value={"workflow_runs": []}):
            self.assertIsNone(get_deploy_prs.get_last_prod_sha(REPO, "999"))


class TestBuildSummary(unittest.TestCase):
    def test_single_jira_pr(self) -> None:
        routes = {
            RUNS_ENDPOINT: {"workflow_runs": [{"id": 990, "head_sha": "sha_old"}]},
            f"repos/{REPO}/compare/sha_old...sha_cur": {
                "status": "ahead",
                "commits": [
                    {"sha": "sha_cur", "parents": [{"sha": "sha_old"}], "commit": {"message": ""}}
                ],
            },
            f"repos/{REPO}/commits/sha_cur/pulls": [
                make_pr(1234, "Update Vuetify", "3041-vuetify-update", merge_sha="sha_cur")
            ],
        }
        with mock.patch.object(get_deploy_prs, "gh_api", side_effect=routes.get):
            summary = get_deploy_prs.build_summary(REPO, "sha_cur", "999", SERVER_URL)
        self.assertEqual(
            summary,
            "\n*Included PR:*\n"
            "• 🎫 <https://jiraent.cms.gov/browse/EREGCSC-3041|EREGCSC-3041> — "
            f"<{SERVER_URL}/{REPO}/pull/1234|#1234 Update Vuetify>",
        )

    def test_multi_pr_first_parent_and_dedup(self) -> None:
        routes = {
            RUNS_ENDPOINT: {"workflow_runs": [{"id": 990, "head_sha": "sha0000"}]},
            f"repos/{REPO}/compare/sha0000...sha5555": {
                "status": "ahead",
                "commits": [
                    {"sha": "inner_a", "parents": [{"sha": "sha0000"}], "commit": {"message": "wip"}},
                    {
                        "sha": "sha1111",
                        "parents": [{"sha": "sha0000"}, {"sha": "inner_a"}],
                        "commit": {"message": "Merge pull request #101"},
                    },
                    {"sha": "sha2222", "parents": [{"sha": "sha1111"}], "commit": {"message": "Bump vite"}},
                    {"sha": "sha3333", "parents": [{"sha": "sha2222"}], "commit": {"message": "Rebased 1"}},
                    {"sha": "sha4444", "parents": [{"sha": "sha3333"}], "commit": {"message": "Rebased 2"}},
                    {"sha": "sha5555", "parents": [{"sha": "sha4444"}], "commit": {"message": "Cleanup"}},
                ],
            },
            f"repos/{REPO}/commits/sha1111/pulls": [
                make_pr(101, "Vuetify update", "3041-vuetify-update", merge_sha="sha1111")
            ],
            f"repos/{REPO}/commits/sha2222/pulls": [
                make_pr(
                    102,
                    "Bump vite",
                    "dependabot/npm_and_yarn/vite-1",
                    author="human-helper",
                    merge_sha="sha2222",
                )
            ],
            f"repos/{REPO}/commits/sha3333/pulls": [
                make_pr(
                    103,
                    "Fix Go tests",
                    "hotfix-go-tests",
                    body="Resolves [EREGCSC-3050](https://jiraent.cms.gov/browse/EREGCSC-3050)",
                    merge_sha="sha4444",
                )
            ],
            f"repos/{REPO}/commits/sha4444/pulls": [
                make_pr(
                    103,
                    "Fix Go tests",
                    "hotfix-go-tests",
                    body="Resolves [EREGCSC-3050](https://jiraent.cms.gov/browse/EREGCSC-3050)",
                    merge_sha="sha4444",
                )
            ],
            f"repos/{REPO}/commits/sha5555/pulls": [
                make_pr(
                    104,
                    "Fix \"search\" <input> & labels",
                    "misc-cleanup",
                    body="Resolves [EREGCSC-XXXX](https://jiraent.cms.gov/browse/EREGCSC-XXXX)",
                    merge_sha="sha5555",
                )
            ],
        }

        def strict_api(endpoint: str) -> Any:
            if endpoint not in routes:
                raise AssertionError(f"Unexpected API call (inner branch commit?): {endpoint}")
            return routes[endpoint]

        with mock.patch.object(get_deploy_prs, "gh_api", side_effect=strict_api):
            summary = get_deploy_prs.build_summary(REPO, "sha5555", "999", SERVER_URL)

        expected = "\n".join(
            [
                "",
                "*Included PRs (4):*",
                "• 🎫 <https://jiraent.cms.gov/browse/EREGCSC-3041|EREGCSC-3041> — "
                f"<{SERVER_URL}/{REPO}/pull/101|#101 Vuetify update>",
                f"• 🤖 Dependabot — <{SERVER_URL}/{REPO}/pull/102|#102 Bump vite>",
                "• 🎫 <https://jiraent.cms.gov/browse/EREGCSC-3050|EREGCSC-3050> — "
                f"<{SERVER_URL}/{REPO}/pull/103|#103 Fix Go tests>",
                f"• <{SERVER_URL}/{REPO}/pull/104|#104 Fix \"search\" &lt;input&gt; &amp; labels>",
            ]
        )
        self.assertEqual(summary, expected)

    def test_caps_at_max_display_prs(self) -> None:
        routes: dict[str, Any] = {
            RUNS_ENDPOINT: {"workflow_runs": [{"id": 990, "head_sha": "base1234567"}]}
        }
        commits: list[dict[str, Any]] = []
        prev = "base1234567"
        for idx in range(1, 13):
            sha = f"c{idx:010d}"
            commits.append({"sha": sha, "parents": [{"sha": prev}], "commit": {"message": f"PR {idx}"}})
            routes[f"repos/{REPO}/commits/{sha}/pulls"] = [
                make_pr(200 + idx, f"Change {idx}", f"{3100 + idx}-change-{idx}", merge_sha=sha)
            ]
            prev = sha
        routes[f"repos/{REPO}/compare/base1234567...{prev}"] = {
            "status": "ahead",
            "commits": commits,
        }

        with mock.patch.object(get_deploy_prs, "gh_api", side_effect=routes.get):
            summary = get_deploy_prs.build_summary(REPO, prev, "999", SERVER_URL)

        lines = summary.splitlines()
        self.assertEqual(lines[0], "")
        self.assertEqual(lines[1], "*Included PRs (12):*")
        self.assertEqual(len(lines), 13)
        self.assertEqual(
            lines[-1],
            f"• …and 2 more (<{SERVER_URL}/{REPO}/compare/base123...{prev[:7]}|view full diff>)",
        )

    def test_redeploy_same_sha(self) -> None:
        routes = {RUNS_ENDPOINT: {"workflow_runs": [{"id": 990, "head_sha": "same_sha"}]}}
        with mock.patch.object(get_deploy_prs, "gh_api", side_effect=routes.get):
            summary = get_deploy_prs.build_summary(REPO, "same_sha", "999", SERVER_URL)
        self.assertEqual(
            summary,
            "\n_Re-deployment of current main (no new PRs since last production deployment)._",
        )

    def test_no_prior_prod_run_falls_back_to_head(self) -> None:
        routes = {
            RUNS_ENDPOINT: {"workflow_runs": []},
            f"repos/{REPO}/commits/first_sha/pulls": [
                make_pr(500, "Initial PR", "1000-init", merge_sha="first_sha")
            ],
        }
        with mock.patch.object(get_deploy_prs, "gh_api", side_effect=routes.get):
            summary = get_deploy_prs.build_summary(REPO, "first_sha", "999", SERVER_URL)
        self.assertIn("EREGCSC-1000", summary)
        self.assertIn("#500 Initial PR", summary)

    def test_direct_commits_without_prs_shows_compare_link(self) -> None:
        routes = {
            RUNS_ENDPOINT: {"workflow_runs": [{"id": 990, "head_sha": "base1234567"}]},
            f"repos/{REPO}/compare/base1234567...head7654321": {
                "status": "ahead",
                "commits": [
                    {
                        "sha": "head7654321",
                        "parents": [{"sha": "base1234567"}],
                        "commit": {"message": "Direct commit"},
                    }
                ],
            },
            f"repos/{REPO}/commits/head7654321/pulls": [],
        }
        with mock.patch.object(get_deploy_prs, "gh_api", side_effect=routes.get):
            summary = get_deploy_prs.build_summary(REPO, "head7654321", "999", SERVER_URL)
        self.assertEqual(
            summary,
            f"\n_No associated PRs found (<{SERVER_URL}/{REPO}/compare/base123...head765|view diff since last prod deploy>)._",
        )


class TestGhApiAndMain(unittest.TestCase):
    def test_gh_api_success_nonzero_and_invalid_json(self) -> None:
        ok_proc = subprocess.CompletedProcess(["gh"], 0, stdout="{\"ok\": true}", stderr="")
        with mock.patch.object(subprocess, "run", return_value=ok_proc):
            self.assertEqual(get_deploy_prs.gh_api("test/ep"), {"ok": True})

        fail_proc = subprocess.CompletedProcess(["gh"], 1, stdout="", stderr="502 Bad Gateway")
        with mock.patch.object(subprocess, "run", return_value=fail_proc):
            self.assertIsNone(get_deploy_prs.gh_api("test/ep"))

        bad_json_proc = subprocess.CompletedProcess(["gh"], 0, stdout="not-json", stderr="")
        with mock.patch.object(subprocess, "run", return_value=bad_json_proc):
            self.assertIsNone(get_deploy_prs.gh_api("test/ep"))

    def test_main_writes_multiline_output(self) -> None:
        expected = "\n*Included PR:*\n• <#1 Test>"
        with tempfile.TemporaryDirectory() as tmp:
            out_file = os.path.join(tmp, "github_output")
            env = {
                "GITHUB_OUTPUT": out_file,
                "REPO": REPO,
                "HEAD_SHA": "sha1",
                "RUN_ID": "999",
                "SERVER_URL": SERVER_URL,
            }
            with (
                mock.patch.dict(os.environ, env, clear=False),
                mock.patch.object(get_deploy_prs, "build_summary", return_value=expected),
            ):
                get_deploy_prs.main()
            self.assertEqual(parse_github_output(out_file)["pr_summary"], expected)

    def test_main_survives_unexpected_exception(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_file = os.path.join(tmp, "github_output")
            env = {
                "GITHUB_OUTPUT": out_file,
                "REPO": REPO,
                "HEAD_SHA": "sha1",
                "RUN_ID": "999",
                "SERVER_URL": SERVER_URL,
            }
            with (
                mock.patch.dict(os.environ, env, clear=False),
                mock.patch.object(get_deploy_prs, "build_summary", side_effect=RuntimeError("boom")),
            ):
                get_deploy_prs.main()
            self.assertEqual(parse_github_output(out_file)["pr_summary"], "")


if __name__ == "__main__":
    unittest.main()

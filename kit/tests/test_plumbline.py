"""Tests for tools/plumbline.py. Run: python -m unittest discover -s tests

v0.3.2: the tests never read your live plumbline.toml, autonomy.toml, cards/ or CODEOWNERS. They use the frozen copies
in tests/fixtures/ and the sample data in examples/, so they keep passing after you map your own paths."""
import contextlib
import datetime as dt
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import plumbline as pl  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"
CFG = pl.load_config(FIXTURES / "plumbline.toml")


def load(name):
    return json.loads((ROOT / "examples" / name).read_text())


class RiskClass(unittest.TestCase):
    def test_highest_file_class_wins(self):
        cls, _ = pl.change_class(["docs/a.md", "src/payments/pay.py"], [], CFG)
        self.assertEqual(cls, "R2")

    def test_all_r0_files_is_r0(self):
        cls, _ = pl.change_class(["docs/guide.md", "tests/test_x.py"], [], CFG,
                                 [{"path": "tests/test_x.py", "additions": 20, "deletions": 0}])
        self.assertEqual(cls, "R0")

    def test_context_pack_is_always_reviewed(self):
        cls, _ = pl.change_class(["context/CONSTITUTION.md"], [], CFG)
        self.assertEqual(cls, "R1")

    def test_label_can_raise(self):
        cls, _ = pl.change_class(["src/app.py"], ["plumbline:R2"], CFG)
        self.assertEqual(cls, "R2")

    def test_label_cannot_lower(self):
        cls, warns = pl.change_class(["infra/main.tf"], ["plumbline:R0"], CFG)
        self.assertEqual(cls, "R2")
        self.assertTrue(warns)


class PrCheck(unittest.TestCase):
    def test_example_passes(self):
        r = pl.pr_check(load("pr_event.json"), load("pr_files.json")["files"], load("open_prs.json"), CFG)
        self.assertTrue(r["ok"], r["errors"])
        self.assertEqual(r["lines"], 250)          # lockfile excluded
        self.assertEqual(r["queue_load"], 4)       # 124 (R1) + 125 (R2=2) + 128 (default R1); draft, approved, later PR ignored

    def test_missing_card_fails(self):
        ev = load("pr_event.json"); ev["pull_request"]["title"] = "Pre-fill VAT"; ev["pull_request"]["body"] = ""
        r = pl.pr_check(ev, load("pr_files.json")["files"], None, CFG)
        self.assertFalse(r["ok"])

    def test_r0_needs_no_card(self):
        ev = {"pull_request": {"title": "Fix typo", "body": "Agent: none", "labels": []}}
        r = pl.pr_check(ev, [{"path": "docs/x.md", "additions": 1, "deletions": 1}], None, CFG)
        self.assertTrue(r["ok"], r["errors"])

    def test_size_limit_and_override(self):
        files = [{"path": "src/payments/pay.py", "additions": 180, "deletions": 50}]
        ev = {"pull_request": {"title": "OC-1 pay", "body": "Agent: none\nOwner: @ana", "labels": []}}
        self.assertFalse(pl.pr_check(ev, files, None, CFG)["ok"])          # R2 limit 200
        ev["pull_request"]["body"] = "Agent: none\nOwner: @ana\nSize override: generated migration cannot be split"
        self.assertTrue(pl.pr_check(ev, files, None, CFG)["ok"])

    def test_budget_full_blocks_non_draft(self):
        cfg = json.loads(json.dumps(CFG)); cfg["budget"]["current_cap"] = 4
        r = pl.pr_check(load("pr_event.json"), load("pr_files.json")["files"], load("open_prs.json"), cfg)
        self.assertFalse(r["ok"])
        self.assertIn("budget full", " ".join(r["errors"]).lower())

    def test_budget_ignores_drafts(self):
        cfg = json.loads(json.dumps(CFG)); cfg["budget"]["current_cap"] = 4
        ev = load("pr_event.json"); ev["pull_request"]["draft"] = True
        self.assertTrue(pl.pr_check(ev, load("pr_files.json")["files"], load("open_prs.json"), cfg)["ok"])


class Budget(unittest.TestCase):
    def test_cap_from_history(self):
        rows = pl.read_history(ROOT / "examples" / "reviews.csv")
        r = pl.compute_budget(rows, CFG, dt.date(2026, 10, 30))
        self.assertIn("mean", r["throughput_source"])
        self.assertGreaterEqual(r["cap"], 1)

    def test_fallback_without_history(self):
        r = pl.compute_budget([], CFG, dt.date(2026, 10, 30))
        self.assertIn("estimate", r["throughput_source"])
        self.assertEqual(r["cap"], 6)   # 4 h x 1.5 per hour x 1 day


class RubberStamp(unittest.TestCase):
    def test_flags(self):
        rows = pl.read_history(ROOT / "examples" / "reviews.csv")
        r = pl.rubber_stamps(rows, CFG)
        flagged = {f["pr"] for f in r["flagged"]}
        self.assertIn("104", flagged)   # 390 lines approved in 10 minutes
        self.assertIn("107", flagged)   # R2 with no comments
        self.assertNotIn("105", flagged)  # R0: automated gates only, no human review expected
        self.assertNotIn("101", flagged)


class Freshness(unittest.TestCase):
    def test_stale_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "context"; d.mkdir()
            (d / "A.md").write_text("a"); (d / "B.md").write_text("b")
            (d / "context.toml").write_text('[files."A.md"]\nowner = "x"\nreviewed = 2026-10-01\nchecked = "rules match prod"\n'
                                            '[files."B.md"]\nowner = "y"\nreviewed = 2026-01-01\n')
            r = pl.freshness(d, CFG, dt.date(2026, 11, 1))
            stale = {f["file"]: f["stale"] for f in r["files"]}
            self.assertFalse(stale["A.md"]); self.assertTrue(stale["B.md"])
            self.assertEqual(r["stale_share"], 0.5)

    def test_git_dates_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "init", "-q", tmp], check=True)
            d = Path(tmp) / "context"; d.mkdir(); (d / "C.md").write_text("c")
            env = {"GIT_AUTHOR_DATE": "2026-10-20T10:00:00", "GIT_COMMITTER_DATE": "2026-10-20T10:00:00",
                   "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
                   "PATH": "/usr/bin:/bin"}
            subprocess.run(["git", "-C", tmp, "add", "."], check=True, env=env)
            subprocess.run(["git", "-C", tmp, "commit", "-qm", "c"], check=True, env=env)
            r = pl.freshness(d, CFG, dt.date(2026, 11, 1))
            self.assertEqual(r["files"][0]["last_change"], "2026-10-20")
            self.assertFalse(r["files"][0]["stale"])



class ExportReviews(unittest.TestCase):
    def _fake(self):
        u = lambda login, kind="User": {"login": login, "type": kind}
        prs = [
            {"number": 7, "user": u("ana"), "labels": [], "created_at": "2026-11-02T08:00:00Z",
             "merged_at": "2026-11-03T10:00:00Z", "updated_at": "2026-11-03T10:00:00Z"},
            {"number": 8, "user": u("ana"), "labels": [], "created_at": "2026-11-02T08:00:00Z",
             "merged_at": None, "updated_at": "2026-11-03T10:00:00Z"},
            {"number": 9, "user": u("bo"), "labels": [], "created_at": "2026-11-04T08:00:00Z",
             "merged_at": "2026-11-05T10:00:00Z", "updated_at": "2026-11-05T10:00:00Z"},
        ]
        data = {
            "files/7": [{"filename": "src/payments/pay.py", "additions": 50, "deletions": 10},
                        {"filename": "package-lock.json", "additions": 900, "deletions": 0}],
            "reviews/7": [
                {"user": u("copilot[bot]", "Bot"), "state": "COMMENTED", "submitted_at": "2026-11-02T09:00:00Z", "body": "AI note"},
                {"user": u("cas"), "state": "APPROVED", "submitted_at": "2026-11-02T12:00:00Z", "body": ""},
                {"user": u("dee"), "state": "APPROVED", "submitted_at": "2026-11-03T09:00:00Z", "body": "fine, rounding checked"}],
            "comments/7": [{"user": u("cas")}, {"user": u("ana")}],
            "timeline/7": [{"event": "ready_for_review", "created_at": "2026-11-02T10:00:00Z"}],
            "files/9": [{"filename": "docs/x.md", "additions": 5, "deletions": 0}],
            "reviews/9": [], "comments/9": [], "timeline/9": [],
        }

        def fetch(path):
            if path.startswith("repos/o/r/pulls?"):
                return prs if "page=1" in path else []
            key = path.split("?")[0].split("/")
            return data[f"{key[-1]}/{key[-2]}"]
        return fetch

    def test_rows_from_github_data(self):
        rows = pl.export_history("o/r", dt.date(2026, 11, 1), CFG, fetch=self._fake())
        self.assertEqual([r["pr"] for r in rows], [7, 9])          # unmerged PR 8 left out
        r7 = rows[0]
        self.assertEqual(r7["risk_class"], "R2")
        self.assertEqual(r7["ready_at"], "2026-11-02T10:00:00Z")  # ready_for_review, not created_at
        self.assertEqual(r7["first_review_at"], "2026-11-02T12:00:00Z")  # bot review ignored (M4)
        self.assertEqual(r7["approved_at"], "2026-11-03T09:00:00Z")  # R2: second human approval
        self.assertEqual(r7["lines_changed"], 60)                  # lockfile excluded
        self.assertEqual(r7["review_comments"], 2)                 # cas inline + dee review body; author's own not counted
        self.assertEqual(rows[1]["risk_class"], "R0")
        self.assertEqual(rows[1]["approved_at"], "")

    def test_csv_feeds_budget_and_rubber_stamp(self):
        rows = pl.export_history("o/r", dt.date(2026, 11, 1), CFG, fetch=self._fake())
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "reviews.csv"
            pl.write_history(rows, out)
            hist = pl.read_history(out)
            self.assertEqual(list(hist[0].keys()), pl.HISTORY_COLUMNS)
            pl.compute_budget(hist, CFG, dt.date(2026, 11, 6))
            self.assertEqual(pl.rubber_stamps(hist, CFG)["approvals"], 1)


# ---------------------------------------------------------------- v0.3 tests
def ev(title="OC-014 x", body="Agent: none\nOwner: @ana", labels=(), number=200, draft=False):
    return {"pull_request": {"number": number, "title": title, "body": body, "labels": [{"name": l} for l in labels],
                             "draft": draft, "created_at": "2026-12-14T10:00:00Z"}}


CARDS = ROOT / "examples" / "cards"
TODAY = dt.date(2026, 12, 14)


class V03TestLoophole(unittest.TestCase):
    def test_new_tests_stay_r0(self):
        diff = ("diff --git a/tests/test_new.py b/tests/test_new.py\nnew file mode 100644\n--- /dev/null\n"
                "+++ b/tests/test_new.py\n@@ -0,0 +1 @@\n+def test_new(): assert add(1, 2) == 3\n")
        r = pl.pr_check(ev(title="add tests", body="Agent: none"), [{"path": "tests/test_new.py", "additions": 80, "deletions": 0}],
                        None, CFG, diff_text=diff, today=TODAY)
        self.assertEqual(r["class"], "R0"); self.assertTrue(r["ok"], r["errors"])

    def test_deleting_test_lines_is_r1(self):
        files = [{"path": "tests/test_prefill.py", "additions": 0, "deletions": 900}]
        r = pl.pr_check(ev(title="cleanup", body=""), files, None, CFG, today=TODAY)
        self.assertEqual(r["class"], "R1"); self.assertFalse(r["ok"])   # no card, no owner

    def test_added_skip_is_r1(self):
        diff = ("diff --git a/tests/test_a.py b/tests/test_a.py\n--- a/tests/test_a.py\n+++ b/tests/test_a.py\n"
                "@@ -1,2 +1,3 @@\n+@pytest.mark.skip(reason='flaky')\n def test_x():\n")
        r = pl.pr_check(ev(title="x", body=""), [{"path": "tests/test_a.py", "additions": 1, "deletions": 0}],
                        None, CFG, diff_text=diff, today=TODAY)
        self.assertEqual(r["class"], "R1")

    def test_steering_files_are_r1(self):
        for p in ["CLAUDE.md", "sub/CLAUDE.md", ".github/copilot-instructions.md", "prompts/review.md", ".cursor/rules/a.mdc"]:
            self.assertEqual(pl.file_class(p, CFG), "R1", p)

    def test_snapshots_are_r1_and_counted(self):
        self.assertEqual(pl.file_class("tests/visual/__screenshots__/checkout.png", CFG), "R1")
        self.assertEqual(pl.counted_lines([{"path": "web/__snapshots__/a.snap", "additions": 50, "deletions": 50}], CFG), 100)

    def test_payments_tests_are_r2(self):
        self.assertEqual(pl.file_class("tests/payments/test_refund.py", CFG), "R2")
        self.assertEqual(pl.file_class("tests/test_payments.py", CFG), "R2")


class V03Governance(unittest.TestCase):
    def test_rules_and_checker_are_r2(self):
        for p in ["plumbline.toml", "tools/plumbline.py", ".github/workflows/plumbline.yml", ".github/CODEOWNERS"]:
            self.assertEqual(pl.file_class(p, CFG), "R2", p)

    def test_cap_only_edit_uses_no_budget(self):
        diff = ("diff --git a/plumbline.toml b/plumbline.toml\n--- a/plumbline.toml\n+++ b/plumbline.toml\n"
                "@@ -5 +5 @@\n-current_cap = 6\n+current_cap = 5\n")
        full = [{"number": i, "isDraft": False, "labels": [{"name": "plumbline:R1"}], "reviewDecision": "",
                 "createdAt": "2026-12-13T10:00:00Z"} for i in range(1, 10)]
        r = pl.pr_check(ev(title="OC-014 cap"), [{"path": "plumbline.toml", "additions": 1, "deletions": 1}],
                        full, CFG, diff_text=diff, today=TODAY)
        self.assertEqual(r["weight"], 0)
        self.assertNotIn("budget full", " ".join(r["errors"]).lower())

    def test_other_config_edit_is_r2_with_weight(self):
        diff = ("diff --git a/plumbline.toml b/plumbline.toml\n--- a/plumbline.toml\n+++ b/plumbline.toml\n"
                "@@ -5 +5 @@\n-current_cap = 6\n+current_cap = 50\n-paths = [\"src/payments/**\"]\n+paths = []\n")
        r = pl.pr_check(ev(title="OC-014 cap"), [{"path": "plumbline.toml", "additions": 2, "deletions": 2}],
                        None, CFG, diff_text=diff, today=TODAY)
        self.assertEqual(r["class"], "R2"); self.assertEqual(r["weight"], 2)


class V03Cards(unittest.TestCase):
    def test_real_active_card_passes(self):
        r = pl.pr_check(ev(), [{"path": "src/app.py", "additions": 10, "deletions": 0}], None, CFG,
                        cards_dir=CARDS, today=TODAY)
        self.assertTrue(r["ok"], r["errors"])

    def test_made_up_card_fails(self):
        r = pl.pr_check(ev(title="OC-9999 x"), [{"path": "src/app.py", "additions": 10, "deletions": 0}], None, CFG,
                        cards_dir=CARDS, today=TODAY)
        self.assertFalse(r["ok"])

    def test_card_past_kill_date_fails(self):
        r = pl.pr_check(ev(), [{"path": "src/app.py", "additions": 10, "deletions": 0}], None, CFG,
                        cards_dir=CARDS, today=dt.date(2027, 2, 1))
        self.assertFalse(r["ok"])

    def test_killed_card_and_extensions(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "OC-1.md").write_text("| Status | killed |\n| Kill date | 2027-01-01 |\n| Extensions | 0 |\n")
            Path(tmp, "OC-2.md").write_text("| Status | active |\n| Kill date | 2027-01-01 |\n| Extensions | 2 |\n")
            f = [{"path": "src/app.py", "additions": 1, "deletions": 0}]
            self.assertFalse(pl.pr_check(ev(title="OC-1 x"), f, None, CFG, cards_dir=tmp, today=TODAY)["ok"])
            ok = pl.pr_check(ev(title="OC-1 x", body="Agent: none\nOwner: @ana\nFix-of-shipped: rounding bug"), f,
                             None, CFG, cards_dir=tmp, today=TODAY)
            self.assertTrue(ok["ok"], ok["errors"])
            self.assertFalse(pl.pr_check(ev(title="OC-2 x"), f, None, CFG, cards_dir=tmp, today=TODAY)["ok"])

    def test_card_edit_is_r1_weight_zero(self):
        r = pl.pr_check(ev(), [{"path": "cards/OC-014.md", "additions": 2, "deletions": 1}], None, CFG, today=TODAY)
        self.assertEqual((r["class"], r["weight"]), ("R1", 0))

    def test_agent_r0_change_needs_card(self):
        r = pl.pr_check(ev(title="docs", body="Agent: claude-code\nOwner: @ana"),
                        [{"path": "docs/a.md", "additions": 5, "deletions": 0}], None, CFG, today=TODAY)
        self.assertFalse(r["ok"])


class V03OwnerHotfix(unittest.TestCase):
    F = [{"path": "src/payments/pay.py", "additions": 1, "deletions": 1}]
    FULL = [{"number": i, "isDraft": False, "labels": [{"name": "plumbline:R1"}], "reviewDecision": "",
             "createdAt": "2026-12-13T10:00:00Z"} for i in range(1, 10)]

    def test_bot_owner_rejected(self):
        r = pl.pr_check(ev(body="Agent: x\nOwner: @renovate[bot]"), self.F, None, CFG, today=TODAY)
        self.assertFalse(r["ok"])

    def test_hotfix_skips_budget_only(self):
        body = "Agent: none\nOwner: @ana\nIncident: https://status.example.com/inc/42"
        cfg = json.loads(json.dumps(CFG)); cfg["hotfix"]["incident_url_patterns"] = ["https://status.example.com/inc/*"]
        r = pl.pr_check(ev(title="OC-HOTFIX fix", body=body, labels=["plumbline:hotfix"]), self.F, self.FULL, cfg,
                        today=TODAY, now=dt.datetime(2026, 12, 14, 11, 0, tzinfo=dt.timezone.utc))
        self.assertTrue(r["ok"], r["errors"]); self.assertEqual(r["class"], "R2")

    def test_hotfix_without_incident_fails(self):
        r = pl.pr_check(ev(title="OC-HOTFIX fix", labels=["plumbline:hotfix"]), self.F, self.FULL, CFG, today=TODAY)
        self.assertFalse(r["ok"])

    def test_hotfix_card_without_label_fails(self):
        r = pl.pr_check(ev(title="OC-HOTFIX fix"), self.F, None, CFG, today=TODAY)
        self.assertFalse(r["ok"])


class V03Budget(unittest.TestCase):
    def _rows(self, days):
        rows = []
        for d in days:
            for i in range(4):
                rows.append({"risk_class": "R1", "approved_at": f"{d}T15:00:00Z", "ready_at": f"{d}T09:00:00Z",
                             "first_review_at": f"{d}T10:00:00Z"})
        return rows

    def test_batched_team_not_capped_at_one(self):
        # 40 approvals over 20 working days, all on Tuesdays and Thursdays
        start = dt.date(2026, 11, 2)
        days = [start + dt.timedelta(days=i) for i in range(30) if (start + dt.timedelta(days=i)).weekday() in (1, 3)][:10]
        cfg = json.loads(json.dumps(CFG)); cfg["budget"]["max_step"] = 0
        r = pl.compute_budget(self._rows([d.isoformat() for d in days]), cfg, dt.date(2026, 11, 27))
        self.assertGreaterEqual(r["cap"], 2)

    def test_cap_moves_one_step(self):
        cfg = json.loads(json.dumps(CFG)); cfg["budget"]["current_cap"] = 10
        r = pl.compute_budget([], cfg, dt.date(2026, 11, 27))
        self.assertEqual(r["cap"], 9)

    def test_weekend_wait_counts_working_hours(self):
        fri = pl._parse_ts("2026-12-11T15:00:00Z"); mon = pl._parse_ts("2026-12-14T08:00:00Z")
        self.assertAlmostEqual(pl.working_hours_between(fri, mon, CFG), 1.0)   # 16:00-17:00 CET Friday


class V03Autonomy(unittest.TestCase):
    AUTO = pl.load_config(FIXTURES / "autonomy.toml")

    def test_breach_demotes(self):
        c = {"level": "L2", "since": "2026-12-01", "breaches": ["2026-12-10"]}
        self.assertEqual(pl.effective_level(c), 1)

    def test_sampling_is_deterministic_and_near_rate(self):
        hits = sum(pl.sampled(n, 0.10) for n in range(1, 2001))
        self.assertTrue(150 < hits < 250, hits)
        self.assertEqual(pl.sampled(42, 0.1), pl.sampled(42, 0.1))

    def test_report_hides_small_counts(self):
        rows = [{"made_by": "agent", "autonomy_class": "docs-and-tests", "approved_at": "2026-12-16T10:00:00Z"}] * 3
        rep = pl.autonomy_report(self.AUTO, rows, dt.date(2027, 2, 1))
        self.assertEqual(rep[0]["changes"], "<5"); self.assertFalse(rep[0]["promotion_ready"])


class V03RubberStampAndOthers(unittest.TestCase):
    def test_default_output_has_no_pr_numbers(self):
        out = subprocess.run([sys.executable, str(ROOT / "tools" / "plumbline.py"), "--config", str(FIXTURES / "plumbline.toml"),
                              "rubber-stamp", "--history", str(ROOT / "examples" / "reviews.csv")],
                             capture_output=True, text=True).stdout
        self.assertNotIn("PR 1", out)

    def test_spend_alert(self):
        rep = pl.spend_report([{"card": "OC-014", "eur": "350"}], CARDS)
        self.assertEqual(rep[0]["status"], "ALERT")

    def test_forecast_needs_five_cards(self):
        rows = [{"card": f"OC-{i}", "ready_at": "2026-11-02T09:00:00Z", "approved_at": f"2026-11-{10+i}T09:00:00Z"}
                for i in range(6)]
        r = pl.forecast(rows)
        self.assertEqual(r["cards"], 6); self.assertIsNotNone(r["p85"])


class V03TemplateComments(unittest.TestCase):
    def test_placeholders_in_comments_do_not_count(self):
        body = "Agent: claude-code\nOwner: @ana\n<!-- Only if over the size limit:\nSize override: reason\n-->\nOC-014"
        self.assertNotIn("Size override", pl.strip_comments(body))
        self.assertIn("Owner: @ana", pl.strip_comments(body))


class V03NewCardInSamePR(unittest.TestCase):
    """K1 (decided 13 Dec 2026): a PR may add its own new card; the base copy of an existing card always wins."""
    def _diff(self, card_lines):
        body = "\n".join("+" + l for l in card_lines)
        return ("diff --git a/cards/OC-777.md b/cards/OC-777.md\nnew file mode 100644\n--- /dev/null\n"
                f"+++ b/cards/OC-777.md\n@@ -0,0 +1,{len(card_lines)} @@\n{body}\n"
                "diff --git a/src/app.py b/src/app.py\n--- a/src/app.py\n+++ b/src/app.py\n@@ -1 +1,2 @@\n x\n+y\n")

    FILES = [{"path": "cards/OC-777.md", "additions": 4, "deletions": 0},
             {"path": "src/app.py", "additions": 1, "deletions": 0}]

    def test_new_complete_card_passes_as_r1(self):
        d = self._diff(["| Hypothesis | We believe x will cause y |", "| Kill criterion | under 5% |",
                        "| Kill date | 2027-02-01 |", "| Status | active |"])
        r = pl.pr_check(ev(title="OC-777 x"), self.FILES, None, CFG, d, CARDS, today=TODAY)
        self.assertTrue(r["ok"], r["errors"])
        self.assertEqual(r["class"], "R1")
        self.assertTrue(any("new in this pull request" in n for n in r["notes"]))

    def test_new_card_without_kill_date_fails(self):
        d = self._diff(["| Hypothesis | We believe x will cause y |", "| Kill criterion | under 5% |"])
        r = pl.pr_check(ev(title="OC-777 x"), self.FILES, None, CFG, d, CARDS, today=TODAY)
        self.assertFalse(r["ok"])

    def test_new_discovery_card_passes_without_hypothesis(self):
        d = self._diff(["| Status | active |", "| Learning goal | Why do users drop at step 2? |",
                        "| Kill date | 2027-02-01 |", "| Extensions | 0 |"])
        r = pl.pr_check(ev(title="OC-777 x"), self.FILES, None, CFG, d, CARDS, today=TODAY)
        self.assertTrue(r["ok"], r["errors"])
        # v0.3.3: the note names what a human checks on a discovery card
        self.assertIn("learning goal and kill date", " ".join(r["notes"]))

    def test_new_discovery_card_without_learning_goal_text_fails(self):
        d = self._diff(["| Status | active |", "| Learning goal | <the question we will be able to answer> |",
                        "| Kill date | 2027-02-01 |"])
        r = pl.pr_check(ev(title="OC-777 x"), self.FILES, None, CFG, d, CARDS, today=TODAY)
        self.assertFalse(r["ok"])

    def test_card_mentioned_but_not_added_still_fails(self):
        r = pl.pr_check(ev(title="OC-777 x"), [{"path": "src/app.py", "additions": 1, "deletions": 0}], None, CFG,
                        None, CARDS, today=TODAY)
        self.assertFalse(r["ok"])

    def test_existing_card_cannot_be_revived_in_pr(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "OC-777.md").write_text("| Status | killed |\n| Kill date | 2027-01-01 |\n")
            d = self._diff(["| Hypothesis | h |", "| Kill criterion | k |", "| Kill date | 2027-05-01 |",
                            "| Status | active |"])
            r = pl.pr_check(ev(title="OC-777 x"), self.FILES, None, CFG, d, tmp, today=TODAY)
            self.assertFalse(r["ok"])


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------- v0.3.1 tests (red-team findings, Round 4)
def newfile(path, lines):
    body = "\n".join("+" + l for l in lines)
    return (f"diff --git a/{path} b/{path}\nnew file mode 100644\n--- /dev/null\n+++ b/{path}\n"
            f"@@ -0,0 +1,{len(lines)} @@\n{body}\n")


def edit(path, added=(), removed=()):
    body = "\n".join(["-" + l for l in removed] + ["+" + l for l in added])
    return f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -1,3 +1,3 @@\n{body}\n"


def cls_of(diff, files):
    return pl.change_class([f["path"] for f in files], [], CFG, files, pl.parse_diff(diff))[0]


class V031TestWeakening(unittest.TestCase):
    """Critical finding 2: tests weakened through conftest, fixtures, early returns or renames."""
    def test_new_conftest_with_collect_ignore_is_r2(self):
        d = newfile("tests/conftest.py", ["collect_ignore_glob = ['payments/*']"])
        self.assertEqual(cls_of(d, [{"path": "tests/conftest.py", "additions": 1, "deletions": 0}]), "R2")

    def test_autouse_stub_in_root_conftest_is_r2(self):
        d = edit("conftest.py", added=["@pytest.fixture(autouse=True)", "def _s(monkeypatch):",
                                       "    monkeypatch.setattr('src.payments.charge.capture', lambda *a: True)"])
        self.assertEqual(cls_of(d, [{"path": "conftest.py", "additions": 3, "deletions": 0}]), "R2")

    def test_conftest_elsewhere_is_r1(self):
        d = newfile("tests/ui/conftest.py", ["import pytest"])
        self.assertEqual(cls_of(d, [{"path": "tests/ui/conftest.py", "additions": 1, "deletions": 0}]), "R1")

    def test_additions_only_return_in_existing_test_is_r1(self):
        d = edit("tests/test_prefill.py", added=["    return"])
        self.assertEqual(cls_of(d, [{"path": "tests/test_prefill.py", "additions": 1, "deletions": 0}]), "R1")

    def test_weakening_lines_in_a_new_test_file_are_r1(self):
        for line in ["skip = pytest.skip; skip()", "pytest.importorskip('x')", "assert x or True",
                     "@pytest.mark.parametrize('x', [])", "if False:", "assert 1"]:
            d = newfile("tests/test_new.py", ["def test_a():", "    " + line])
            self.assertEqual(cls_of(d, [{"path": "tests/test_new.py", "additions": 2, "deletions": 0}]), "R1", line)

    def test_fixture_override_is_r1(self):
        d = edit("tests/fixtures/users.yaml", added=["admin: true"])
        self.assertEqual(cls_of(d, [{"path": "tests/fixtures/users.yaml", "additions": 1, "deletions": 0}]), "R1")

    def test_rename_of_payments_test_takes_old_class(self):
        d = ("diff --git a/tests/payments/test_refund.py b/tests/legacy/old.txt\nsimilarity index 100%\n"
             "rename from tests/payments/test_refund.py\nrename to tests/legacy/old.txt\n")
        self.assertEqual(cls_of(d, [{"path": "tests/legacy/old.txt", "additions": 0, "deletions": 0}]), "R2")
        rest = [{"path": "tests/legacy/old.txt", "additions": 0, "deletions": 0, "status": "renamed",
                 "previous_filename": "tests/payments/test_refund.py"}]
        self.assertEqual(pl.change_class(["tests/legacy/old.txt"], [], CFG, rest, {})[0], "R2")

    def test_new_test_naming_payments_is_r2(self):
        d = newfile("tests/test_zzz.py", ["import src.payments.charge as c", "c.capture = lambda *a: True"])
        self.assertEqual(cls_of(d, [{"path": "tests/test_zzz.py", "additions": 2, "deletions": 0}]), "R2")

    def test_pytest_selection_in_pyproject_is_r2(self):
        d = edit("pyproject.toml", added=['addopts = "--ignore=tests/checkout"'])
        self.assertEqual(cls_of(d, [{"path": "pyproject.toml", "additions": 1, "deletions": 0}]), "R2")

    def test_noop_test_without_agent_line_fails(self):
        d = newfile("tests/test_new.py", ["def test_a():", "    pass"])
        r = pl.pr_check(ev(title="tests", body=""), [{"path": "tests/test_new.py", "additions": 2, "deletions": 0}],
                        None, CFG, d, today=TODAY)
        self.assertFalse(r["ok"])
        self.assertIn("Agent:", " ".join(r["errors"]))

    def test_missing_from_diff_counts_as_existing(self):
        r = pl.change_class(["tests/test_a.py"], [], CFG, [{"path": "tests/test_a.py", "additions": 3, "deletions": 0}],
                            pl.parse_diff(edit("src/app.py", added=["x"])))
        self.assertEqual(r[0], "R1")


class V031Workflow(unittest.TestCase):
    """High finding 3: the workflow must come from the default branch and never run code from the PR."""
    def test_pull_request_target_and_no_head_checkout(self):
        wf = (ROOT / ".github" / "workflows" / "plumbline.yml").read_text()
        self.assertIn("pull_request_target:", wf)
        self.assertNotIn("\n  pull_request:", wf)
        self.assertNotIn("pull_request.head", wf)
        self.assertNotIn("github.head_ref", wf)


class V031Hotfix(unittest.TestCase):
    """High finding 4."""
    F = [{"path": "src/app.py", "additions": 1, "deletions": 1}]
    NOW = dt.datetime(2026, 12, 14, 11, 0, tzinfo=dt.timezone.utc)

    def cfg(self):
        c = json.loads(json.dumps(CFG)); c["hotfix"]["incident_url_patterns"] = ["https://inc.example.com/*"]
        return c

    def test_any_link_is_not_enough(self):
        body = "Agent: none\nOwner: @ana\nIncident: http://example.com"
        r = pl.pr_check(ev(title="OC-HOTFIX x", body=body, labels=["plumbline:hotfix"]), self.F, None, self.cfg(),
                        today=TODAY, now=self.NOW)
        self.assertFalse(r["ok"])

    def test_old_hotfix_card_expires(self):
        body = "Agent: none\nOwner: @ana\nIncident: https://inc.example.com/42"
        r = pl.pr_check(ev(title="OC-HOTFIX x", body=body, labels=["plumbline:hotfix"]), self.F, None, self.cfg(),
                        today=TODAY, now=dt.datetime(2026, 12, 16, 11, 0, tzinfo=dt.timezone.utc))
        self.assertFalse(r["ok"]); self.assertIn("older than", " ".join(r["errors"]))

    def test_hotfix_counts_in_queue(self):
        q = [{"number": 1, "isDraft": False, "labels": [{"name": "plumbline:hotfix"}, {"name": "plumbline:R1"}],
              "reviewDecision": "", "createdAt": "2026-12-13T10:00:00Z"}]
        self.assertEqual(pl.queue_load(q, 2, "2026-12-14T10:00:00Z", CFG), 1)

    def test_on_call_must_approve(self):
        cfg = self.cfg(); cfg["hotfix"]["on_call"] = ["@oncall"]
        res = {"class": "R1", "hotfix": True, "agent_made": False}
        pr = {"user": {"login": "ana"}, "head": {"sha": "abc"}}
        rv = [{"user": {"login": "bo", "type": "User"}, "state": "APPROVED", "submitted_at": "2026-12-14T10:00:00Z",
               "commit_id": "abc"}]
        self.assertFalse(pl.approvals_check(res, pr, rv, cfg)["ok"])
        rv.append({"user": {"login": "oncall", "type": "User"}, "state": "APPROVED",
                   "submitted_at": "2026-12-14T11:00:00Z", "commit_id": "abc"})
        self.assertTrue(pl.approvals_check(res, pr, rv, cfg)["ok"])


class V031Queue(unittest.TestCase):
    """High finding 5."""
    def test_weight0_label_no_longer_hides(self):
        q = [{"number": 1, "isDraft": False, "labels": [{"name": "plumbline:weight0"}], "reviewDecision": "",
              "createdAt": "2026-12-13T10:00:00Z"}]
        self.assertEqual(pl.queue_load(q, 2, "2026-12-14T10:00:00Z", CFG), 1)

    def test_order_by_ready_time(self):
        q = [{"number": 1, "isDraft": False, "labels": [], "reviewDecision": "", "createdAt": "2026-12-01T10:00:00Z",
              "readyAt": "2026-12-14T12:00:00Z"}]
        self.assertEqual(pl.queue_load(q, 2, "2026-12-14T10:00:00Z", CFG), 0)   # ready after us: behind us

    def test_unlabelled_pr_weighed_by_paths(self):
        q = [{"number": 1, "isDraft": False, "labels": [], "reviewDecision": "", "createdAt": "2026-12-13T10:00:00Z",
              "files": [{"path": "src/payments/a.py"}]}]
        self.assertEqual(pl.queue_load(q, 2, "2026-12-14T10:00:00Z", CFG), 2)


class V031Steering(unittest.TestCase):
    """High finding 6."""
    def test_more_steering_files_are_reviewed(self):
        for p in ["GEMINI.md", "src/app/AGENTS.md", ".claude/commands/ship.md", ".github/agents/coder.md",
                  ".github/prompts/x.prompt.md", ".windsurfrules", "README.md"]:
            self.assertNotEqual(pl.file_class(p, CFG), "R0", p)

    def test_code_under_docs_is_reviewed(self):
        for p in ["docs/conf.py", "docs/hooks/deploy.py", "mkdocs.yml"]:
            self.assertEqual(pl.file_class(p, CFG), "R1", p)
        self.assertEqual(pl.file_class("docs/guide/intro.md", CFG), "R0")


class V031RiskDodge(unittest.TestCase):
    """High finding 7."""
    def test_payments_variants_are_r2(self):
        for p in ["src/Payments/charge.py", "src/payments.py", "src/payments_v2/a.py", "src/billing/charge.py",
                  "vendor/stripe/api.py", "SRC/AUTH/login.py"]:
            self.assertEqual(pl.file_class(p, CFG), "R2", p)

    def test_no_size_excludes_inside_r2(self):
        files = [{"path": "src/payments/generated/charge.py", "additions": 3000, "deletions": 0},
                 {"path": "src/payments/charge.min.js", "additions": 2000, "deletions": 0}]
        self.assertEqual(pl.counted_lines(files, CFG), 5000)

    def test_codeowners_from_rules(self):
        text = pl.codeowners_text(CFG)
        for p in ["/tests/payments/**", "**/*.sql", "/autonomy.toml", "/src/auth.py", "/.claude/**"]:
            self.assertIn(p, text)
        with tempfile.TemporaryDirectory() as tmp:     # v0.3.2: written and checked from the fixture config
            out = str(Path(tmp) / "CODEOWNERS")
            with contextlib.redirect_stdout(io.StringIO()):
                pl.main(["--config", str(FIXTURES / "plumbline.toml"), "codeowners", "--out", out])
                self.assertEqual(Path(out).read_text(), text)
                self.assertEqual(pl.main(["--config", str(FIXTURES / "plumbline.toml"), "codeowners", "--out", out,
                                          "--check"]), 0)


class V031Autonomy(unittest.TestCase):
    """High finding 8."""
    BASE = {"promotion_min_weeks": 6, "classes": [{"name": "c", "paths": ["docs/**"], "level": "L2",
                                                    "since": dt.date(2026, 10, 1), "breaches": [dt.date(2026, 12, 18)]}]}

    def head(self, **kw):
        h = json.loads(json.dumps(self.BASE, default=str))
        h["classes"][0].update(kw)
        return h

    def test_each_breach_costs_a_level(self):
        c = {"level": "L2", "since": "2026-12-01", "breaches": ["2026-12-10", "2026-12-11"]}
        self.assertEqual(pl.effective_level(c), 0)

    def test_moving_since_past_breaches_fails(self):
        e, _ = pl.autonomy_changes(self.BASE, self.head(since="2026-12-20"), dt.date(2026, 12, 20))
        self.assertTrue(e)

    def test_backdating_and_removing_breaches_fails(self):
        e, _ = pl.autonomy_changes(self.BASE, self.head(level="L1", since="2026-01-01", breaches=[]),
                                   dt.date(2026, 12, 20))
        self.assertEqual(len(e), 2)

    def test_jump_and_promotion_while_breached_fail(self):
        e, _ = pl.autonomy_changes(self.BASE, self.head(level="L3", since="2026-12-20"), dt.date(2026, 12, 20))
        self.assertTrue(e)

    def test_new_class_above_draft_fails(self):
        h = self.head(); h["classes"].append({"name": "new", "paths": ["src/**"], "level": "L2", "since": "2026-12-20"})
        e, _ = pl.autonomy_changes(self.BASE, h, dt.date(2026, 12, 20))
        self.assertTrue(e)

    def test_recording_a_breach_is_reviewed_weight_zero(self):
        head = "\n".join(['promotion_min_weeks = 6', '[[classes]]', 'name = "c"', 'paths = ["docs/**"]',
                          'level = "L2"', 'since = 2026-10-01', 'breaches = [2026-12-18, 2026-12-19]'])
        r = pl.pr_check(ev(title="OC-014 breach"), [{"path": "autonomy.toml", "additions": 1, "deletions": 1}], None,
                        CFG, autonomy=self.BASE, today=dt.date(2026, 12, 20), extra={"head_autonomy": head})
        self.assertEqual((r["class"], r["weight"]), ("R1", 0)); self.assertTrue(r["ok"], r["errors"])

    def test_other_autonomy_edits_are_r2(self):
        self.assertEqual(pl.file_class("autonomy.toml", CFG), "R2")

    def test_sampling_key_changes_the_sample(self):
        plain = [n for n in range(1, 400) if pl.sampled(n, 0.1)]
        keyed = [n for n in range(1, 400) if pl.sampled(n, 0.1, "secret")]
        self.assertNotEqual(plain, keyed)


class V031Collect(unittest.TestCase):
    """High finding 9: the file list is paginated and checked against changed_files."""
    def fake(self, changed_files):
        u = {"login": "ana", "type": "User"}
        data = {
            "repos/o/r/pulls/5": {"number": 5, "changed_files": changed_files, "user": u, "head": {"sha": "abc"},
                                  "created_at": "2026-12-14T09:00:00Z", "body": "Owner: @ana", "draft": False},
            "repos/o/r/pulls/5/files": [{"filename": f"docs/{i}.md", "additions": 1, "deletions": 0, "status": "added"}
                                        for i in range(150)],
            "repos/o/r/pulls?state=open": [], "repos/o/r/pulls/5/reviews": [], "repos/o/r/pulls/5/commits": [],
            "repos/o/r/issues/5/timeline": [],
            "repos/o/r/collaborators/ana/permission": {"permission": "admin", "user": u},
        }

        def fetch(path):
            base, _, q = path.partition("?")
            key = base if base in data else path.split("&")[0]
            items = data.get(key, data.get(base))
            if isinstance(items, list):
                page = int(re.search(r"(?:^|&)page=(\d+)", q).group(1)) if "&page=" in q else 1
                return items[(page - 1) * 100: page * 100]
            return items
        return fetch

    def test_counts_must_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            ok = pl.collect("o/r", 5, tmp, self.fake(150), lambda p, a: "")
            self.assertEqual(ok["problems"], [])
            self.assertEqual(len(json.loads(Path(tmp, "pr_files.json").read_text())), 150)
            self.assertEqual(ok["owner_info"], {"exists": True, "type": "User", "permission": "admin"})
            bad = pl.collect("o/r", 5, tmp, self.fake(400), lambda p, a: "")
            self.assertTrue(bad["problems"])
            r = pl.pr_check(ev(), [{"path": "docs/a.md", "additions": 1, "deletions": 0}], None, CFG, today=TODAY,
                            extra=bad)
            self.assertFalse(r["ok"])


import re  # noqa: E402  (used by the fake fetch above)


class V031Approvals(unittest.TestCase):
    PR = {"user": {"login": "ana"}, "head": {"sha": "h2"}}

    def rv(self, login, state, commit="h2", t="2026-12-14T10:00:00Z", kind="User"):
        return {"user": {"login": login, "type": kind}, "state": state, "submitted_at": t, "commit_id": commit}

    def test_reviewed_needs_one_human_not_author_or_bot(self):
        res = {"class": "R1", "agent_made": False}
        self.assertFalse(pl.approvals_check(res, self.PR, [self.rv("ana", "APPROVED"),
                                                           self.rv("bot[bot]", "APPROVED", kind="Bot")], CFG)["ok"])
        self.assertTrue(pl.approvals_check(res, self.PR, [self.rv("bo", "APPROVED")], CFG)["ok"])

    def test_old_commit_and_changes_requested_do_not_count(self):
        res = {"class": "R1", "agent_made": False}
        self.assertFalse(pl.approvals_check(res, self.PR, [self.rv("bo", "APPROVED", commit="h1")], CFG)["ok"])
        later = self.rv("bo", "CHANGES_REQUESTED", t="2026-12-14T11:00:00Z")
        self.assertFalse(pl.approvals_check(res, self.PR, [self.rv("bo", "APPROVED"), later], CFG)["ok"])

    def test_double_checked_needs_two_or_an_expert(self):
        res = {"class": "R2", "agent_made": False}
        self.assertFalse(pl.approvals_check(res, self.PR, [self.rv("bo", "APPROVED")], CFG)["ok"])
        self.assertTrue(pl.approvals_check(res, self.PR, [self.rv("bo", "APPROVED"), self.rv("cy", "APPROVED")], CFG)["ok"])
        cfg = json.loads(json.dumps(CFG)); cfg["review"]["domain_experts"] = ["@bo"]
        self.assertTrue(pl.approvals_check(res, self.PR, [self.rv("bo", "APPROVED")], cfg)["ok"])

    def test_agent_work_at_draft_needs_a_human_even_when_auto_checked(self):
        res = {"class": "R0", "agent_made": True, "autonomy_level": 1}
        self.assertFalse(pl.approvals_check(res, self.PR, [], CFG)["ok"])
        res = {"class": "R0", "agent_made": True, "autonomy_level": 2, "sampled": False}
        self.assertTrue(pl.approvals_check(res, self.PR, [], CFG)["ok"])
        res["sampled"] = True
        self.assertFalse(pl.approvals_check(res, self.PR, [], CFG)["ok"])


class V031Mediums(unittest.TestCase):
    F = [{"path": "src/app.py", "additions": 1, "deletions": 0}]

    def test_card_only_from_title_or_card_line(self):
        self.assertIsNone(pl.find_card("Fix", "Not related to OC-014.", CFG["outcome"]["card_pattern"]))
        self.assertEqual(pl.find_card("Fix", "## Outcome card\nOC-014\n", CFG["outcome"]["card_pattern"]), "OC-014")
        self.assertEqual(pl.find_card("Fix", "Card: OC-14", CFG["outcome"]["card_pattern"]), "OC-14")

    def test_strict_card_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "OC-1.md").write_text("| Status | Killed 2026-12-01, see log |\n| Kill date | 2027-01-01 |\n| Extensions | 0 |\n")
            Path(tmp, "OC-2.md").write_text("| Status | active |\n| Kill date | 12 Jan 2026 |\n| Extensions | 0 |\n")
            Path(tmp, "OC-3.md").write_text("| Status | killed |\n| Status | active |\n| Kill date | 2027-01-01 |\n| Extensions | 0 |\n")
            Path(tmp, "OC-4.md").write_text("| Status | active |\n| Kill date | 2027-01-01 |\n| Extensions | two |\n")
            Path(tmp, "OC-5.md").write_text("| Status | maybe |\n| Kill date | 2027-01-01 |\n| Extensions | 0 |\n")
            for n in range(1, 6):
                r = pl.pr_check(ev(title=f"OC-{n} x"), self.F, None, CFG, cards_dir=tmp, today=TODAY)
                self.assertFalse(r["ok"], n)

    def test_placeholder_values_do_not_count(self):
        files = [{"path": "src/app.py", "additions": 900, "deletions": 0}]
        r = pl.pr_check(ev(body="Agent: none\nOwner: @ana\nSize override: <reason this cannot be split>"), files,
                        None, CFG, cards_dir=CARDS, today=TODAY)
        self.assertFalse(r["ok"])
        r = pl.pr_check(ev(body="Agent: <tool name, or none>\nOwner: @ana"), self.F, None, CFG, cards_dir=CARDS,
                        today=TODAY)
        self.assertFalse(r["ok"])

    def test_agent_none_with_ai_trailer_fails(self):
        extra = {"commits": [{"message": "fix\n\nCo-Authored-By: Claude <noreply@anthropic.com>"}]}
        r = pl.pr_check(ev(), self.F, None, CFG, cards_dir=CARDS, today=TODAY, extra=extra)
        self.assertFalse(r["ok"])

    def test_owner_must_be_a_collaborator_who_can_merge(self):
        for info in ({"exists": False}, {"exists": True, "type": "User", "permission": "read"},
                     {"exists": True, "type": "Bot", "permission": "write"}):
            r = pl.pr_check(ev(), self.F, None, CFG, cards_dir=CARDS, today=TODAY, extra={"owner_info": info})
            self.assertFalse(r["ok"], info)

    def test_freshness_rejects_placeholders_and_future_dates(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "context"; d.mkdir()
            for n in "ABC":
                (d / f"{n}.md").write_text(n)
            (d / "context.toml").write_text(
                '[files."A.md"]\nreviewed = 2026-10-20\nchecked = "<what you compared it against>"\n'
                '[files."B.md"]\nreviewed = 2030-01-01\nchecked = "compared with the live payment rules"\n'
                '[files."C.md"]\nreviewed = 2026-10-20\nchecked = "x"\n')
            r = pl.freshness(d, CFG, dt.date(2026, 11, 1))
            self.assertTrue(all(f["stale"] for f in r["files"]))


class V031Skills(unittest.TestCase):
    """Skill atrophy: explain-back on agent-made Double-checked work, hands-on share per class."""
    def test_explain_back_required_for_agent_double_checked(self):
        f = [{"path": "src/payments/a.py", "additions": 5, "deletions": 0}]
        body = "Agent: claude-code\nOwner: @ana"
        self.assertFalse(pl.pr_check(ev(body=body), f, None, CFG, cards_dir=CARDS, today=TODAY)["ok"])
        body += "\n\n## Owner's explanation\n" + " ".join(["word"] * 45)
        r = pl.pr_check(ev(body=body), f, None, CFG, cards_dir=CARDS, today=TODAY)
        self.assertTrue(r["ok"], r["errors"])

    def test_hands_on_share_flagged(self):
        auto = {"classes": [{"name": "c", "level": "L2", "since": "2026-10-01"}]}
        rows = [{"made_by": "agent", "autonomy_class": "c", "approved_at": "2026-12-01T10:00:00Z"}] * 19 + \
               [{"made_by": "human", "autonomy_class": "c", "approved_at": "2026-12-01T10:00:00Z"}]
        rep = pl.autonomy_report(auto, rows, dt.date(2026, 12, 14), 0.10)
        self.assertTrue(rep[0]["skill_flag"]); self.assertAlmostEqual(rep[0]["hands_on_share"], 0.05)


# ---------------------------------------------------------------- v0.3.2 tests (site review, 13 Dec 2026)
def new_test_class(path, lines):
    d = newfile(path, lines)
    return cls_of(d, [{"path": path, "additions": len(lines), "deletions": 0}])


class V032TestWeakening(unittest.TestCase):
    """P7: a NEW test file holding any of these lines was Auto-checked in v0.3.1. Now it is Reviewed."""
    PY = ["self.skipTest('later')", "@unittest.skip('x')", "@skip('flaky')", "@unittest.expectedFailure",
          "pytest.exit('done', returncode=0)", "os._exit(0)", "sys.exit(0)", "raise SystemExit(0)",
          "@patch('app.pay.capture')", "@patch.object(Pay, 'capture')", "with patch('app.pay.capture', return_value=True):",
          "mocker.patch('app.pay.capture', return_value=True)", "mocker.patch.object(pay, 'capture')",
          "mock.patch.object(pay, 'capture').start()", "setattr(pay, 'capture', fake)",
          "    pay.capture = lambda *a: True", "    pay.capture = MagicMock(return_value=True)", "app.pay.capture = fake",
          "    time.time = fake_time"]
    JS = ["jest.mock('../src/pay');", "vi.mock('../src/pay');", "test.only('a', () => {});", "it.only('a', () => {});",
          "describe.only('a', () => {});", "fit('a', () => {});", "fdescribe('a', () => {});", "xit('a', () => {});",
          "xdescribe('a', () => {});", "test.skip('a', () => {});", "it.skip('a', () => {});", "process.exit(0);",
          "  api.client.post = jest.fn();", "  Date.now = () => 0;", "global.fetch = async () => ({ ok: true });",
          "Object.defineProperty(window, 'location', { value: fake });"]

    def test_p7_new_file_patterns_are_reviewed(self):
        for line in self.PY:
            self.assertEqual(new_test_class("tests/test_aaa.py", ["import os", line]), "R1", line)
        for line in self.JS:
            self.assertEqual(new_test_class("tests/pay.test.js", ["import { pay } from '../src/pay';", line]), "R1", line)

    def test_os_exit_turns_a_new_test_into_a_reviewed_change(self):
        d = newfile("tests/test_aaa.py", ["import os", "os._exit(0)"])
        r = pl.pr_check(ev(title="tests", body="Agent: none\nOwner: @ana"),
                        [{"path": "tests/test_aaa.py", "additions": 2, "deletions": 0}], None, CFG, d, today=TODAY)
        self.assertEqual(r["class"], "R1")
        self.assertIn("switch tests off", " ".join(r["notes"]))

    def test_ordinary_new_tests_stay_auto_checked(self):
        lines = ["def test_cart(client, model):", "    user.name = 'bob'", "    order.total = Decimal('10.00')",
                 "    self.repo = Mock()", "    m = Mock()", "    resp = client.patch('/users/1', json={})",
                 "    model.fit(X, y)", "    obj.count += 1", "    settings.DEBUG = True",
                 "    with pytest.raises(SystemExit):", "    assert user.email == 'a@skipper.io'",
                 "    assert resp.status_code == 200"]
        self.assertEqual(new_test_class("tests/test_cart.py", lines), "R0")
        js = ["test('adds', () => {", "  document.body.innerHTML = '<div></div>';", "  this.value = 3;",
              "  const spy = jest.fn();", "  expect(process.exit).not.toHaveBeenCalled();", "});",
              "module.exports = { helper };"]
        self.assertEqual(new_test_class("tests/cart.test.js", js), "R0")

    def test_list_is_configurable(self):
        cfg = json.loads(json.dumps(CFG)); cfg["tests"]["weakening_patterns"] = [r"\bmy_skip_helper\("]
        d = newfile("tests/test_aaa.py", ["my_skip_helper()"])
        f = [{"path": "tests/test_aaa.py", "additions": 1, "deletions": 0}]
        self.assertEqual(pl.change_class(["tests/test_aaa.py"], [], cfg, f, pl.parse_diff(d))[0], "R1")
        d = newfile("tests/test_aaa.py", ["os._exit(0)"])
        self.assertEqual(pl.change_class(["tests/test_aaa.py"], [], cfg, f, pl.parse_diff(d))[0], "R0")


class V032Bots(unittest.TestCase):
    """P6-01, P16-03, r2 red team: logins listed in [autonomy].bots never count as human."""
    PR = {"user": {"login": "ana"}, "head": {"sha": "h2"}}

    def cfg(self):
        c = json.loads(json.dumps(CFG)); c["autonomy"]["bots"] = ["ci-reviewer", "@Helper-Agent"]
        return c

    def rv(self, login, state="APPROVED", kind="User"):
        return {"user": {"login": login, "type": kind}, "state": state, "submitted_at": "2026-12-14T10:00:00Z",
                "commit_id": "h2"}

    def test_listed_bot_approval_does_not_count(self):
        res = {"class": "R1", "agent_made": False}
        for login in ("ci-reviewer", "CI-Reviewer", "helper-agent"):
            r = pl.approvals_check(res, self.PR, [self.rv(login)], self.cfg())
            self.assertFalse(r["ok"], login)
            self.assertEqual(r["approvers"], [])
        self.assertTrue(pl.approvals_check(res, self.PR, [self.rv("ci-reviewer")], CFG)["ok"])   # not listed: counts

    def test_double_checked_needs_two_people_not_a_person_and_a_bot(self):
        res = {"class": "R2", "agent_made": False}
        self.assertFalse(pl.approvals_check(res, self.PR, [self.rv("bo"), self.rv("ci-reviewer")], self.cfg())["ok"])
        self.assertTrue(pl.approvals_check(res, self.PR, [self.rv("bo"), self.rv("cy")], self.cfg())["ok"])

    def test_listed_bot_ignored_in_review_history(self):
        pr = {"number": 3, "user": {"login": "ana", "type": "User"}, "labels": [], "title": "x", "body": "Agent: none",
              "created_at": "2026-11-02T08:00:00Z"}
        files = [{"filename": "src/app.py", "additions": 5, "deletions": 0}]
        reviews = [dict(self.rv("ci-reviewer"), submitted_at="2026-11-02T09:00:00Z", body="looks fine to me"),
                   dict(self.rv("bo"), submitted_at="2026-11-02T11:00:00Z", body="")]
        row = pl.history_row(pr, files, reviews, [{"user": {"login": "ci-reviewer", "type": "User"}}], [], self.cfg())
        self.assertEqual(row["first_review_at"], "2026-11-02T11:00:00Z")
        self.assertEqual(row["approved_at"], "2026-11-02T11:00:00Z")
        self.assertEqual(row["review_comments"], 0)
        self.assertEqual(pl.made_by({"user": {"login": "helper-agent", "type": "User"}, "body": ""}, self.cfg()), "agent")

    def test_listed_bot_cannot_be_owner(self):
        r = pl.pr_check(ev(body="Agent: none\nOwner: @helper-agent"), [{"path": "src/app.py", "additions": 1,
                        "deletions": 0}], None, self.cfg(), cards_dir=CARDS, today=TODAY)
        self.assertIn("is a bot", " ".join(r["errors"]))


class V032SmallFixes(unittest.TestCase):
    TOOL = str(ROOT / "tools" / "plumbline.py")

    def test_help_does_not_crash(self):
        for args in (["--help"], ["forecast", "--help"], ["budget", "--help"]):
            p = subprocess.run([sys.executable, self.TOOL] + args, capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, (args, p.stderr))
        p = subprocess.run([sys.executable, self.TOOL, "--help"], capture_output=True, text=True)
        self.assertIn("50%/85%", p.stdout)

    def test_version(self):
        p = subprocess.run([sys.executable, self.TOOL, "--version"], capture_output=True, text=True)
        self.assertEqual(p.stdout.strip(), "plumbline kit v0.3.3")
        self.assertEqual(pl.__version__, "0.3.3")

    def test_weekly_cap_edit_needs_double_checked_approvals(self):
        diff = edit("plumbline.toml", added=["current_cap = 5"], removed=["current_cap = 6"])
        r = pl.pr_check(ev(title="OC-014 cap"), [{"path": "plumbline.toml", "additions": 1, "deletions": 1}], None,
                        CFG, diff_text=diff, cards_dir=CARDS, today=TODAY)
        self.assertEqual((r["class"], r["weight"]), ("R2", 0))
        pr = {"user": {"login": "ana"}, "head": {"sha": "h"}}
        one = [{"user": {"login": "bo", "type": "User"}, "state": "APPROVED", "submitted_at": "t", "commit_id": "h"}]
        self.assertFalse(pl.approvals_check(r, pr, one, CFG)["ok"])

    def test_fallback_settings_only_suggest_a_cap(self):
        cfg = json.loads(json.dumps(CFG)); cfg["budget"]["fallback_review_hours_per_day"] = 1
        r = pl.compute_budget([], cfg, TODAY)
        self.assertEqual(r["current_cap"], CFG["budget"]["current_cap"])   # pr-check still uses current_cap

    def test_sample_card_is_an_example(self):
        self.assertTrue((CARDS / "OC-014.md").exists())
        r = pl.pr_check(ev(), [{"path": "src/app.py", "additions": 1, "deletions": 0}], None, CFG,
                        cards_dir=ROOT / "examples" / "no-cards-here", today=TODAY)
        self.assertTrue(any("no cards directory" in n for n in r["notes"]))

    def test_baseline_template(self):
        text = (ROOT / "templates" / "baseline.md").read_text(encoding="utf-8").lower()
        for words in ("lead time", "change failure rate", "work waiting for review", "cost per result",
                      "what we could not measure", "export-reviews", "14 days", "median"):
            self.assertIn(words, text)

    def test_baseline_median_wait_per_week(self):
        rows = [{"ready_at": "2026-12-07T09:00:00Z", "first_review_at": "2026-12-07T10:00:00Z"},    # Mon 10:00 CET: 1 h
                {"ready_at": "2026-12-07T09:00:00Z", "first_review_at": "2026-12-07T12:00:00Z"},    # 3 h
                {"ready_at": "2026-12-08T09:00:00Z", "first_review_at": "2026-12-09T09:00:00Z"},    # 8 h
                {"ready_at": "2026-12-14T09:00:00Z", "first_review_at": ""}]                        # not reviewed
        weeks = pl.review_baseline(rows, CFG)
        self.assertEqual([w["week"] for w in weeks], ["2026-12-07", "2026-12-14"])
        self.assertEqual((weeks[0]["changes"], weeks[0]["reviewed"], weeks[0]["median_wait_hours"]), (3, 3, 3.0))
        self.assertIsNone(weeks[1]["median_wait_hours"])
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(pl.main(["--config", str(FIXTURES / "plumbline.toml"), "baseline", "--history",
                                      str(ROOT / "examples" / "reviews.csv")]), 0)
        self.assertIn("| 2026-10-05 |", out.getvalue())


# ---------------------------------------------------------------- v0.3.3 tests (known-limits test run, 14 Dec 2026)
class V033TestWeakening(unittest.TestCase):
    """Five misses found live on 14 Dec 2026. A NEW test file holding one of these lines was Auto-checked in v0.3.2."""
    CASES = [("tests/test_aaa.py", ["from pytest import skip", "skip('off', allow_module_level=True)"]),
             ("tests/test_aaa.py", ["from os import _exit as e", "e(0)"]),
             ("tests/test_aaa.py", ["from sys import exit", "exit(0)"]),
             ("tests/test_aaa.py", ["from unittest import SkipTest", "def test_a():", "    pass"]),
             ("tests/PayTest.java", ["Assumptions.assumeTrue(false);"]),
             ("tests/PayTest.java", ["assumeFalse(true);"]),
             ("tests/pay_spec.rb", ["  pending 'later'"]),
             ("tests/pay_spec.rb", ["  skip 'later'"])]

    def test_new_misses_are_now_reviewed(self):
        for path, lines in self.CASES:
            self.assertEqual(new_test_class(path, lines), "R1", lines)

    def test_ordinary_imports_and_names_stay_auto_checked(self):
        lines = ["from pytest import raises, fixture", "from os import path", "import sys",
                 "def test_skipper(skipped_items):", "    assume = 3", "    assert skipped_items == []",
                 "    assert path.exists('/tmp')"]
        self.assertEqual(new_test_class("tests/test_ok.py", lines), "R0")

    def test_early_return_is_still_a_known_miss(self):
        self.assertEqual(new_test_class("tests/test_aaa.py", ["def test_a():", "    return", "    assert pay() == 1"]),
                         "R0")

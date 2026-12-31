"""자동 실행이 조용히 깨지지 않도록 모든 워크플로 파일의 공통 규칙을 확인한다."""
import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[2]
FILES = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
TEXTS = {f.name: f.read_text(encoding="utf-8") for f in FILES}
WORKFLOWS = {name: yaml.safe_load(text) for name, text in TEXTS.items()}


def triggers(workflow):
    return workflow.get("on", workflow.get(True)) or {}  # YAML 1.1 은 on 을 True 로 읽는다


class WorkflowRulesTest(unittest.TestCase):
    def test_every_job_has_a_time_limit(self):
        for name, workflow in WORKFLOWS.items():
            for job, spec in workflow["jobs"].items():
                self.assertIn("timeout-minutes", spec, f"{name}:{job}")

    def test_schedules_avoid_the_top_of_the_hour_and_can_run_manually(self):
        for name, workflow in WORKFLOWS.items():
            crons = [s["cron"] for s in triggers(workflow).get("schedule", [])]
            for cron in crons:
                self.assertNotEqual(cron.split()[0], "0", f"{name}: {cron}")
            if crons:
                self.assertIn("workflow_dispatch", triggers(workflow), name)

    def test_workflow_run_refers_to_existing_names(self):
        # 'pages build and deployment' 는 저장소 파일이 아니라 GitHub 이 만드는 워크플로다.
        names = {w["name"] for w in WORKFLOWS.values()} | {"pages build and deployment"}
        for name, workflow in WORKFLOWS.items():
            sources = (triggers(workflow).get("workflow_run") or {}).get("workflows", [])
            self.assertLessEqual(set(sources), names, name)

    def test_scheduled_workflows_are_watched_for_failures(self):
        watched = set(triggers(WORKFLOWS["workflow-alert.yml"])["workflow_run"]["workflows"])
        for name, workflow in WORKFLOWS.items():
            if "schedule" in triggers(workflow):
                self.assertIn(workflow["name"], watched, name)

    def test_referenced_modules_exist(self):
        for name, text in TEXTS.items():
            for module in re.findall(r"python3? -m ((?:analyzer\.)?src\.\w+)", text):
                path = Path(*module.split(".")).with_suffix(".py")
                self.assertTrue(any((base / path).exists() for base in (ROOT, ROOT / "tracker", ROOT / "analyzer")),
                                f"{name}: {module}")


if __name__ == "__main__":
    unittest.main()

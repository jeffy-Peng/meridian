"""Automated architectural invariants and anti-regression guardrails for Meridian."""
from __future__ import annotations

import ast
import json
import re
import unittest
from pathlib import Path

from intelligence import api_adapter, llm_client, policy
from meridian import domain


ROOT = Path(__file__).resolve().parents[1]

# Strictly ordered dependency layers inside the meridian package.
# A module at layer N may import only from meridian modules at layers < N.
MERIDIAN_LAYERS: dict[str, int] = {
    "__init__": 0,
    "domain": 0,
    "text": 1,
    "network": 2,
    "classification": 2,
    "db": 3,
    "dedup": 3,
    "feeds": 3,
    "filings": 3,
    "wechat": 3,
    "llm": 4,
    "pipeline": 5,
    "presentation": 5,
    "queries": 6,
    "server": 7,
}

# Explicit intra-layer exceptions that remain strictly acyclic.
ALLOWED_SAME_LAYER_EDGES: set[tuple[str, str]] = {
    ("wechat", "feeds"),
}


def _imported_targets(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    targets: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                targets.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                if node.module:
                    targets.add(f".{node.module}")
                for alias in node.names:
                    targets.add(f".{alias.name}")
            elif node.module:
                targets.add(node.module)
                for alias in node.names:
                    targets.add(f"{node.module}.{alias.name}")
    return targets


def _find_cycle(graph: dict[str, set[str]]) -> list[str] | None:
    visiting: list[str] = []
    visited: set[str] = set()

    def dfs(node: str) -> list[str] | None:
        if node in visiting:
            return visiting[visiting.index(node):] + [node]
        if node in visited:
            return None
        visiting.append(node)
        for neighbor in sorted(graph.get(node, ())):
            cycle = dfs(neighbor)
            if cycle:
                return cycle
        visiting.pop()
        visited.add(node)
        return None

    for node in sorted(graph):
        cycle = dfs(node)
        if cycle:
            return cycle
    return None


class ArchitectureGuardTests(unittest.TestCase):
    def test_meridian_package_respects_layered_dag_without_cycles(self):
        meridian_dir = ROOT / "meridian"
        modules = {path.stem: path for path in sorted(meridian_dir.glob("*.py"))}
        self.assertEqual(
            set(modules),
            set(MERIDIAN_LAYERS),
            "Update MERIDIAN_LAYERS in tests/test_architecture.py when adding or removing meridian modules.",
        )

        graph: dict[str, set[str]] = {name: set() for name in modules}
        violations: list[str] = []
        for name, path in modules.items():
            targets = _imported_targets(path)
            for target in targets:
                if target in {"app", "main"} or target.startswith(("app.", "main.")):
                    violations.append(f"meridian.{name} must not import top-level entrypoint '{target}'")
                if target.startswith("meridian."):
                    dep = target.split(".", 2)[1]
                    if dep in modules and dep != name:
                        graph[name].add(dep)
                        if MERIDIAN_LAYERS[dep] > MERIDIAN_LAYERS[name]:
                            violations.append(
                                f"layer violation: meridian.{name} (L{MERIDIAN_LAYERS[name]}) "
                                f"-> meridian.{dep} (L{MERIDIAN_LAYERS[dep]})"
                            )
                        elif MERIDIAN_LAYERS[dep] == MERIDIAN_LAYERS[name] and (name, dep) not in ALLOWED_SAME_LAYER_EDGES:
                            violations.append(
                                f"unapproved same-layer edge: meridian.{name} -> meridian.{dep}"
                            )

        self.assertEqual(violations, [], "\n".join(violations))
        self.assertIsNone(_find_cycle(graph), f"Circular import detected in meridian: {_find_cycle(graph)}")

    def test_intelligence_package_is_acyclic_and_decoupled_from_app_and_main(self):
        intel_dir = ROOT / "intelligence"
        modules = {path.stem: path for path in sorted(intel_dir.glob("*.py"))}
        graph: dict[str, set[str]] = {name: set() for name in modules}
        violations: list[str] = []
        for name, path in modules.items():
            for target in _imported_targets(path):
                if target in {"app", "main"} or target.startswith(("app.", "main.")):
                    violations.append(f"intelligence.{name} must not import '{target}'; use meridian.network instead")
                if target.startswith("."):
                    dep = target.lstrip(".").split(".", 1)[0]
                    if dep in modules and dep != name:
                        graph[name].add(dep)
                elif target.startswith("intelligence."):
                    dep = target.split(".", 2)[1]
                    if dep in modules and dep != name:
                        graph[name].add(dep)

        self.assertEqual(violations, [], "\n".join(violations))
        self.assertIsNone(_find_cycle(graph), f"Circular import detected in intelligence: {_find_cycle(graph)}")

    def test_internal_scripts_and_evaluation_do_not_depend_on_app_facade(self):
        files = [
            ROOT / "evaluation" / "harness.py",
            ROOT / "scripts" / "build-bootstrap.py",
            ROOT / "scripts" / "source-retrieval-pilot.py",
        ]
        for path in files:
            targets = _imported_targets(path)
            self.assertNotIn("app", targets, f"{path.relative_to(ROOT)} should import from meridian.* directly")

    def test_app_facade_and_module_size_budgets(self):
        app_lines = len((ROOT / "app.py").read_text(encoding="utf-8").splitlines())
        self.assertLessEqual(
            app_lines,
            250,
            f"app.py grew to {app_lines} lines; keep business logic inside meridian/ modules",
        )
        for path in sorted((ROOT / "meridian").glob("*.py")):
            lines = len(path.read_text(encoding="utf-8").splitlines())
            self.assertLessEqual(
                lines,
                1200,
                f"{path.name} grew to {lines} lines; split cohesive sub-responsibilities",
            )

    def test_packaging_docker_and_security_gates_cover_meridian_package(self):
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("COPY --chown=meridian:meridian meridian ./meridian", dockerfile)
        self.assertIn("COPY --chown=meridian:meridian intelligence ./intelligence", dockerfile)

        packager = (ROOT / "scripts" / "cloud" / "package_release.py").read_text(encoding="utf-8")
        self.assertIn("'meridian'", packager)
        self.assertIn("'intelligence'", packager)

        security_check = (ROOT / "scripts" / "security-check.ps1").read_text(encoding="utf-8")
        self.assertIn("meridian", security_check)
        self.assertIn("intelligence", security_check)

    def test_security_headers_match_across_python_caddy_and_vercel(self):
        caddyfile = (ROOT / "deploy" / "cloud" / "Caddyfile").read_text(encoding="utf-8")
        vercel = json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))
        vercel_headers = {
            item["key"]: item["value"]
            for block in vercel.get("headers", [])
            if block.get("source") == "/(.*)"
            for item in block.get("headers", [])
        }
        for name, value in domain.SECURITY_HEADERS.items():
            with self.subTest(header=name):
                self.assertIn(f'{name} "{value}"', caddyfile)
                self.assertEqual(vercel_headers.get(name), value)

    def test_intelligence_ssot_and_prompt_files_are_consistent(self):
        self.assertIs(api_adapter.PUBLIC_STATES, policy.PUBLIC_STATES)
        for task in llm_client.PROMPT_VERSIONS:
            path, _version = llm_client.prompt_path(task)
            self.assertTrue(path.is_file(), f"Missing active prompt file for task {task}: {path}")

    def test_sources_config_integrity_and_company_metadata_parity(self):
        config = domain.load_config()
        companies = config.get("companies", [])
        seen_ids: set[str] = set()
        # Known legacy duplicate tested by test_wechat_account_registry_deduplicates_configured_accounts.
        allowed_duplicate_urls = {
            ("kuaishou", "wechat-account://newrank?provider=newrank&account=%E5%BF%AB%E6%89%8B&role=company_official&verified=1&days=7"),
        }
        for company in companies:
            company_id = company["id"]
            self.assertNotIn(company_id, seen_ids, f"Duplicate company id: {company_id}")
            seen_ids.add(company_id)
            self.assertIn(company.get("region"), {"china", "global"})
            self.assertIn(company_id, domain.COMPANY_DISPLAY_NAMES)
            self.assertIn(company_id, domain.COMPANY_PRIORITY_RANK)
            seen_urls: set[str] = set()
            for source in company.get("sources", []):
                url = str(source.get("url") or "").strip()
                self.assertTrue(url, f"Empty source url under {company_id}")
                if (company_id, url) not in allowed_duplicate_urls:
                    self.assertNotIn(url, seen_urls, f"Duplicate source url under {company_id}: {url}")
                seen_urls.add(url)
                self.assertIn(source.get("tier"), {"A", "B", "C", "D"})
                self.assertTrue(str(source.get("type") or "").strip())

    def test_frontend_refresh_copy_matches_cloud_scheduler_contract(self):
        frontend = (ROOT / "public" / "app.js").read_text(encoding="utf-8")
        self.assertNotIn("Windows 定时任务每小时执行一次抓取", frontend)
        self.assertIn("腾讯云调度器", frontend)
        self.assertNotIn("freshness.stale_after_hours || 6", frontend)


if __name__ == "__main__":
    unittest.main()

"""
Incident Triage Workflow (WF-02) — TASK 4: Complete this file.

Triggered during a live incident. Chains 4 MCP calls to diagnose
the probable cause and recommend an action.

Output: A JSON dict matching the IncidentReport schema below.
"""
from __future__ import annotations
import json
import time
from typing import TypedDict

from mcp import github_tools, db_tools
from workflows.base import BaseWorkflow


class IncidentReport(TypedDict):
    """The exact JSON schema your workflow must return."""
    service:             str
    error_rate_now:      float    # errors/second in last 5 min
    error_rate_30min_avg: float   # errors/second averaged over 30 min
    likely_cause:        str      # Claude's inference (1–2 sentences)
    recent_deploys:      list[str]  # list of "sha: message" strings
    recommended_action:  str      # specific next step
    escalate:            bool     # True if on-call should be paged


# Fallback returned when parsing fails or a critical error occurs
ESCALATE_FALLBACK: IncidentReport = {
    "service":              "unknown",
    "error_rate_now":       -1.0,
    "error_rate_30min_avg": -1.0,
    "likely_cause":         "Triage workflow failed — see stderr for details",
    "recent_deploys":       [],
    "recommended_action":   "Page on-call immediately — automated triage unavailable",
    "escalate":             True,
}


class IncidentTriageWorkflow(BaseWorkflow):
    name = "incident_triage"

    def execute(self, service_name: str = "payments") -> IncidentReport:
        """
        TASK 4: Implement this method.

        Steps:
          1. Call db_tools.get_error_rate(service_name, window_minutes=30)
          2. Call github_tools.search_recent_commits(self.mcp, self.config.GITHUB_REPO, service_name, hours=4)
          3. Call github_tools.get_priority_issues(self.mcp, self.config.GITHUB_REPO, labels=["bug", service_name])
          4. Call db_tools.get_error_rate(service_name, window_minutes=5)  ← current snapshot
          5. Load prompt with self._load_prompt("incident_triage.txt")
          6. Inject all data into the prompt
          7. Call self.mcp.ask(prompt)
          8. Parse the response as JSON into an IncidentReport dict
          9. Return the dict

        Error handling:
          - If any MCP call raises an exception: log to stderr, use empty data, continue
          - If Claude returns invalid JSON: log raw response to stderr, return ESCALATE_FALLBACK
            with service=service_name set

        Args:
            service_name: The microservice being investigated (e.g. 'payments')

        Returns:
            IncidentReport dict.
        """
        try:
            rate_30min = db_tools.get_error_rate(service_name, window_minutes=30)
        except Exception as exc:
            print(f"[incident_triage] get_error_rate(30min) failed: {exc}", file=__import__("sys").stderr)
            rate_30min = {}

        try:
            commits = github_tools.search_recent_commits(
                self.mcp, self.config.GITHUB_REPO, service_name, hours=4
            )
        except Exception as exc:
            print(f"[incident_triage] search_recent_commits failed: {exc}", file=__import__("sys").stderr)
            commits = []

        try:
            bugs = github_tools.get_priority_issues(
                self.mcp, self.config.GITHUB_REPO, labels=["bug", service_name]
            )
        except Exception as exc:
            print(f"[incident_triage] get_priority_issues failed: {exc}", file=__import__("sys").stderr)
            bugs = []

        try:
            rate_now = db_tools.get_error_rate(service_name, window_minutes=5)
        except Exception as exc:
            print(f"[incident_triage] get_error_rate(5min) failed: {exc}", file=__import__("sys").stderr)
            rate_now = {}

        prompt = self._load_prompt("incident_triage.txt")
        prompt = prompt.replace("{{SERVICE_NAME}}", service_name)
        prompt = prompt.replace("{{ERROR_RATE_30MIN}}", json.dumps(rate_30min, indent=2))
        prompt = prompt.replace("{{ERROR_RATE_NOW}}", json.dumps(rate_now, indent=2))
        prompt = prompt.replace("{{RECENT_COMMITS}}", json.dumps(commits, indent=2))
        prompt = prompt.replace("{{OPEN_BUGS}}", json.dumps(bugs, indent=2))

        raw = self.mcp.ask(prompt)

        # Strip markdown code fences if Claude wraps the JSON
        stripped = raw.strip()
        if stripped.startswith("```"):
            stripped = stripped.split("\n", 1)[-1]
            stripped = stripped.rsplit("```", 1)[0].strip()

        try:
            return json.loads(stripped)
        except json.JSONDecodeError:
            print(f"[incident_triage] invalid JSON from Claude:\n{raw}", file=__import__("sys").stderr)
            return {**ESCALATE_FALLBACK, "service": service_name}

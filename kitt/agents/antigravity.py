from __future__ import annotations

from kitt.agents.base import AgentAdapter


class AntigravityAdapter(AgentAdapter):
    name = "antigravity"

    def build_command(self, prompt: str, session_id: str = "", rolling_context: str = "") -> list[str]:
        full_prompt = self.guard_prompt(prompt, rolling_context=rolling_context)
        return [
            self._cfg.agy_path,
            "-p",
            full_prompt,
            "--model",
            self._cfg.antigravity_model,
            "--output-format",
            "json",
            "--dangerously-skip-permissions",
        ]

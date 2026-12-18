from __future__ import annotations

from kitt.agents.base import AgentAdapter


class CodexAdapter(AgentAdapter):
    name = "codex"

    def build_command(self, prompt: str, session_id: str = "", rolling_context: str = "") -> list[str]:
        full_prompt = self.guard_prompt(prompt, rolling_context=rolling_context)
        return [self._cfg.codex_path, "exec", full_prompt]

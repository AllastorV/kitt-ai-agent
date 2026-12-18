from __future__ import annotations

from kitt.agents.base import AgentAdapter


class ClaudeAdapter(AgentAdapter):
    name = "claude"

    def build_command(self, prompt: str, session_id: str = "", rolling_context: str = "") -> list[str]:
        full_prompt = self.guard_prompt(prompt)
        cmd = [
            self._cfg.claude_path,
            "-p",
            full_prompt,
            "--output-format",
            "stream-json",
            "--verbose",
        ]
        if session_id:
            cmd.extend(["--resume", session_id])
        return cmd

from .spec import AgentSpec

BUILTIN = {
    "codex": AgentSpec(
        "codex", "~/.codex",
        allow=["skills/**", "AGENTS.md", "prompts/**", "config.toml"],
        deny=["skills/.system/**"],
        transform={"config.toml": "projects-table"}),
    "opencode": AgentSpec(
        "opencode", "~/.config/opencode",
        allow=["opencode.jsonc", "tui.json", "cli.json", "package.json", "plugins/**"],
        # Orca installs and regenerates its own OpenCode plugins on every device.
        deny=["plugins/orca-*", "plugins/orca-*/**"]),
}

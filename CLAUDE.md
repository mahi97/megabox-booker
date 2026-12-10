@AGENTS.md

## Claude Code notes

- This repo is a Claude Code **plugin** named `megabooker` and a **marketplace** of the same
  name (`.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json`, `source: "./"`).
  Install: `/plugin marketplace add mahi97/megabox-booker`, then `/plugin install megabooker@megabooker`.
  While developing: `claude --plugin-dir .` or `claude plugin validate .`.
- Skills (auto-discovered from `skills/`): `megabooker:megabooker-setup` (task A, booking help),
  `megabooker:megabooker-rescue` (release day, alarms, errors, cancel),
  `megabooker:megabooker-contribute` (task B, code changes and PRs).
- The HARD SAFETY RULES above apply to every tool call: ask before any payment action, never ask
  for a PIN in chat, never `Read` files in `state/` or `config.toml` unless a step needs them.

# Changelog

## 0.4.0 — 2026-12-29

- GPT-Live can wait up to about three minutes for a slow Hermes response with a [compatible YaJarvis build](https://github.com/newfpv/YaJarvis/pull/471). Older builds retain the “Check answer” command.
- The plugin polls the original request by ID. Reset discards stale results. Short follow-ups about the same date, time or place can retrieve a pending answer without another model call.
- Extended the upstream time budget to allow longer tasks. Check the target service before repeating an action after a disconnect.
- Added coverage for concurrent speech fragments, cancellation, older peers and automatic retrieval through the native YaJarvis Lua host.

## 0.3.0 — 2026-12-29 · first public release

- Added an opt-in `agent` mode using the selected Hermes CLI profile's tools and approvals. The agent may act on files, commands and connected services, and retain memory and session logs. Existing wizard pairings keep text-only `chat` mode.
- Added `prepare-vps` and `setup --public-url` for direct connections through a dedicated HTTPS reverse proxy. The generated `jarvis-plugin-vps.zip` is bound to one origin and contains no credentials. The standard LAN plugin keeps its private-network permissions and manual fields.
- Added loopback checks for the generated VPS plugin and rejected stale bindings. Expanded guidance on shared-speaker access and uncertain action results. Windows and WSL remain unverified for this version.

## 0.2.0 — development snapshot

- Added launchers for macOS, Linux and Windows, local Hermes profile discovery, single-use LAN pairing and explicit unpairing.
- Added a text-only backend using the installed profile’s model client, optional read-only memory excerpts and up to four prior exchanges. It requires no gateway key and offers no agent tools.
- Added per-user startup, a foreground fallback and a removal command that preserves Hermes data and manual settings.
- Added plugin storage for the pairing and the manual address check. Paired settings take precedence. Unpairing restores any saved manual settings.
- Retained manual loopback API setup and optional HTTPS. Wizard traffic uses plain HTTP and requires a trusted, isolated LAN.

## 0.1.0 — development snapshot

- Added a YaJarvis Lua LLM provider for Hermes Agent with a per-speaker conversation, spoken follow-ups, a delayed answer check and a reset command.
- Documented the optional YaJarvis core patch for ChatGPT subscription delegation and included native integration checks.
- Added a standard-library Python bridge with a loopback Hermes client, separate credentials, peer filtering and checks for unexpected advertised tools.
- Added Russian and English setup guides, local integration tests, reproducible ZIP builds and a tag-based GitHub release workflow.
- Verified local test fixtures and the Hermes 1.1.1 adapter. Physical speaker and live model testing remain open.

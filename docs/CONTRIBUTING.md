# Contributing

Use synthetic examples throughout. Never attach home addresses, real messages, tokens, recordings, screenshots of credentials or populated configuration files. Keep reports reproducible with a short prompt, the platform versions, a redacted status code and the expected result. Report sensitive issues privately to the maintainer.

## Development

Work from the source tree. The speaker needs Lua 5.4 via YaJarvis. The bridge supports Python 3.9+ with the standard library. The integration suite additionally uses Lupa and OpenSSL. On macOS, the Lua 5.4 executable may be called `lua`.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --only-binary=:all: lupa==2.6
lua5.4 tests/test_lua.lua
python -m unittest discover -s tests -v
python scripts/package.py --tag v0.4.0
(cd dist && shasum -a 256 -c SHA256SUMS)
```

Check for skipped tests. Lupa runs the Lua entry point against loopback fixtures for LAN and VPS pairing, restart, chat and rollback. The VPS fixture emulates HTTPS proxy headers. The separate OpenSSL test uses a temporary certificate trusted only by the test client. Neither validates a public certificate, a deployed proxy or a physical speaker.

For an optional test of the manual Hermes 1.1.1 gateway adapter, supply a trusted checkout and its virtual environment with Hermes dependencies installed, including aiohttp.

```sh
sh scripts/check_hermes.sh /absolute/path/to/hermes-agent /absolute/path/to/hermes-venv
```

The optional check uses temporary profiles, a loopback test server and a substitute for the model turn. It tests authentication, profile-specific memory markers, empty tool access and multi-turn history. It relies on Hermes internals. Review this check when upgrading Hermes. A live gateway, API key and connection to a model provider are unnecessary.

### Wizard checks

- Run `python -IB launch.py --help` and `python -IB launch.py setup --help` from the extracted bridge ZIP. Verify that `Setup.command`, `setup.sh`, `Setup.cmd`, `launch.py`, the Python package, both plugin templates, docs and license are present. Each speaker ZIP contains exactly `plugin.json` and `main.lua`.
- Keep user services mocked in automation. `tests/test_install.py` exercises the private installed copy in a temporary directory and intercepts service calls. `tests/test_local.py` supplies synthetic Hermes modules for the isolated worker.
- On a disposable account, check profile discovery, a fresh code, expiry, failed confirmation, repeated setup, a user login, foreground fallback and `remove`. Check both the computer and the speaker after unpairing. Use a test profile with a harmless memory marker. Record each platform actually tested. A panel check alone does not exercise inference or speech.
- The chat worker invokes trusted Hermes Python with `-I -S -B`. Its audit hook limits incidental access. Agent mode invokes the profile's normal CLI and can write to disk. Check that `--mode agent` requires explicit consent and that older pairings remain in chat mode. Keep installation probes free of inference calls.
- For an optional CLI integration test use a disposable host with outbound traffic blocked and loopback allowed. The test uses temporary profiles and a simulated model. Setting the environment variable alone does not isolate a machine.

```sh
YAJARVIS_OFFLINE=1 YAJARVIS_TEST_SOURCE=/path/to/hermes-agent \
YAJARVIS_TEST_PYTHON=/path/to/venv/bin/python \
python3 -B -m unittest discover -s tests -p test_agent.py -v
```

## Optional native plugin test

Use a YaJarvis checkout with [GPT-Live plugin polling](https://github.com/newfpv/YaJarvis/pull/471). In a disposable Linux VM with a private IPv4 address, iproute2, Rust and CMake, build the panel and run the core tests to populate Cargo’s cache. From the plugin root run the following command.

```sh
python3 -I -S -B scripts/check_yajarvis.py /absolute/path/to/YaJarvis
```

The script stages a temporary copy of the Rust sources and panel. It tests the native YaJarvis plugin host, Lua, HTTP bridge and a simulated upstream API. The speaker is simulated on the same VM. Use a guest isolated from untrusted networks. The companion `check_hermes.sh` test separately covers the real Hermes API handler and the bridge. Neither test uses a subscription or a microphone. It sends two overlapping fragments of one question, checks that only the latest delegation receives the answer and verifies a single upstream request for the pair.

## Design constraints

- Keep `plugin.json` and `main.lua` at the repository root. The Lua API 1 plugin exports `chat`, pair, unpair, check and reset. Keep the ordinary `hermes-agent` manifest limited to RFC 1918 networks and plugin storage. Preserve exactly one top-level `local VPS_ORIGIN = nil` marker.
- From a fresh extracted bridge, run `sh setup.sh prepare-vps --public-url https://voice.example.org`. Check that `jarvis-plugin-vps.zip` pins the identical HTTPS origin in Lua and `network_allow`, uses the separate ID `hermes-vps` and contains no credentials or manual fields. Test stale bindings after a port or host change. Never commit the generated per-site archive.
- Keep a single fixed station, bridge and profile per configuration. Send only the newest user utterance to the bridge. The station has no authority to select profiles, models, tools, session IDs or upstream URLs.
- Never read tool results, error bodies, model reasoning or access tokens aloud. Treat output filtering as presentation hygiene. Access restrictions belong to the upstream profile.
- Reproduce changes to the bridge API in both the Lua suite and the cross-language tests. Preserve compatibility within a release pair. Update both setup guides when user-visible behavior changes.
- Include device, firmware, YaJarvis version and STT/TTS provider names with any hardware test report. Mark untested paths explicitly.

## Temporary pairing listener

Only during setup, `POST /v1/pair` accepts a JSON object with one `code` field, no Authorization header and at most 256 body bytes. On the LAN, six symbols encode a private address and port, followed by six random symbols. On a VPS all twelve are random. A code expires after 180 seconds or five incorrect guesses. LAN traffic is plaintext.

A successful claim returns `status=paired` and a fresh `station_token`. The plugin stores and checks a pending binding before confirming via `POST /v1/check` with an empty JSON object and the new bearer token from the same peer within 15 seconds. The wizard saves its configuration before acknowledging and then starts the voice service. A lost acknowledgement can leave only the server paired. Test recovery through `remove` and setup. Never log either credential.

## Regular HTTP contract

All requests are JSON POSTs with Content-Length and the station bearer token. Extra or duplicate fields, Origin headers and alternate paths are rejected. LAN requests must come from the configured speaker IP. On a VPS only the loopback reverse proxy connects to the bridge, preserving Host and setting `X-Forwarded-Proto: https`. Expose only the four paths below plus the temporary pairing path. Never proxy the Hermes API. The 36-request minute limit counts all admitted LAN attempts and authenticated VPS requests.

| Route | Body | Successful result |
| --- | --- | --- |
| `/v1/check` | `{}` | `{"status":"ok"}` on a working link. Only the manual API backend probes upstream on this route |
| `/v1/turn` | `{"text":"What is a comet?","request_id":"demo-request-0001"}` | `{"status":"done","text":"…"}` or HTTP 202 with `{"status":"pending","request_id":"demo-request-0001"}` |
| `/v1/result` | `{}` or `{"request_id":"demo-request-0001"}` | Immediate snapshot with `{}`. With an ID, wait up to 7.5 seconds for that request only. A stale or unknown ID returns `{"status":"empty"}` |
| `/v1/reset` | `{}` | `{"status":"ok"}`, discarding any late result |

If YaJarvis sends `live_poll: true`, the plugin maps a pending bridge response to `{text, pending_id}`. The ID comes from the bridge because fragments can share the original turn. Subsequent `{live_poll: true, poll_id}` calls only query `/v1/result`. They never resubmit the question. A core without polling support or a bridge without IDs gets a spoken fallback. For a compatible core the limit is 24 calls including the first one, about three minutes. The upstream timeout is separate and can reach five minutes.

The bridge reuses an uncollected result for identical text. Short matching date, time and place fragments can join a running turn or one that finished within 2.5 seconds of the last pending response, provided the reply has not been returned. Status questions retrieve the latest result.

The text limit is 4096 UTF-8 bytes. Request IDs use 16–80 ASCII letters, digits, underscores or hyphens. A duplicate ID for the current request with identical text reuses its result. The bridge remembers up to 256 recent IDs in process. Other concurrent turns and conflicting IDs get HTTP 409. There is no cross-restart exactly-once guarantee. An upstream timeout leaves the operation's final outcome unknown.

CLI exit status 3 indicates a detached turn that needs attention. The bridge responds with HTTP 428 and never confirms or retries the action. CLI agent turns use `--in` with the profile’s persistent `voice-workspace`.

Wizard modes both supply up to four previous exchanges. `chat` uses the text client with optional memory excerpts and no tool executor. `agent` invokes the selected profile's `chat --format stream-json --query-file -` with input on stdin. A fresh CLI call may persist session data and use profile tools. Keep normal approvals, never auto-approve, and accept only a successful final result. An empty bridge inventory in agent mode says nothing about CLI tool access.

The manual API backend uses `GET /v1/toolsets` before each turn and `POST /v1/responses` with a bridge-owned conversation, session key and idempotency key. Named profiles use the `/p/<profile>` prefix. A new conversation starts after 180 seconds of inactivity. Manual configurations accept `session_seconds` from 30 to 1800. Spoken replies are capped at 1200 characters. The response filter cannot guarantee privacy.

## Release checklist

1. Verify pairing, a follow-up, a delayed answer and reset on a real speaker. In manual API mode, check that a disallowed advertised tool blocks a turn. Separately test CLI approvals and an HTTPS proxy on an isolated VPS. Record untested platforms, including Windows until verified. Inspect both release archives.
2. Review the [YaJarvis plugin requirements](https://github.com/newfpv/YaJarvis/blob/main/docs/PLUGIN-AGENT.md). For catalog discovery use a standalone public repository named `yajarvis-hermes-agent` with the topics `yajarvis-plugin` and `yajarvis-assistant`. Forks and archived repositories are excluded from discovery.
3. Update `plugin.json` and the changelog. Build from a clean checkout with `python3 scripts/package.py --tag vX.Y.Z` using the actual version. The tag and manifest must match. The two archives are reproducible and the package script writes SHA-256 checksums.
4. Review CI and the release workflow before pushing a version tag. **Pushing a matching version tag triggers public release creation in a public repository.** The release job has write access, verifies the tag and checksums, then publishes the two archives and `SHA256SUMS`. Untagged pushes and pull requests run checks with read-only repository permissions. If the release is already published by the maintainer, the workflow verifies all three assets byte for byte against the build and never overwrites them.
5. Confirm GitHub shows an ordinary release, the tagged manifest at the root and the exact asset `jarvis-plugin.zip`. Include `hermes-bridge.zip` for computer setup. Verify download and discovery in the catalog. The source ZIP generated by GitHub is unsuitable for direct speaker installation.

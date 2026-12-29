# Hermes Agent for YaJarvis

[Русский](../README.md) · [Contributing](CONTRIBUTING.md) · [MIT](../LICENSE)

**Version 0.3.0.** Connect one speaker to an existing Hermes profile on a [home computer](#lan) or [VPS](#vps). YaJarvis handles speech recognition and synthesis in its custom pipeline. The plugin forwards the latest user text and a request ID. Subscription GPT-Live delegation requires the separate core patch described below. The plugin’s panel labels are in Russian.

[Speaker plugin](https://github.com/Zhankin/yajarvis-hermes-agent/releases/download/v0.3.0/jarvis-plugin.zip) · [Computer or VPS bridge](https://github.com/Zhankin/yajarvis-hermes-agent/releases/download/v0.3.0/hermes-bridge.zip) · [SHA256SUMS](https://github.com/Zhankin/yajarvis-hermes-agent/releases/download/v0.3.0/SHA256SUMS) · [All releases](https://github.com/Zhankin/yajarvis-hermes-agent/releases)

## Choose what the speaker can do

Select a mode in the wizard or pass it on the first setup command.

| Mode | Access |
| --- | --- |
| `--mode chat` | The profile’s text model gets up to four prior exchanges and enabled excerpts of `memories/MEMORY.md` and `memories/USER.md`. No agent tools or memory writes. Existing 0.2.0 pairings keep this mode. |
| `--mode agent` | Hermes CLI uses the selected profile’s tools and approval policy. It may read or change files, run commands, send messages, write memories and retain sessions and logs. Setup requires explicit confirmation. |

**Voice does not verify identity.** Anyone nearby can issue commands and hear replies. Start with `chat` for a shared room. Before enabling `agent`, review connected services, tools, approval rules and the operating system account’s access. The bridge adds no separate approval step for individual actions. Consider a [dedicated profile](https://hermesagent.com/docs/user-guide/multi-profile-gateways) with just the shared data and permissions you intend. The bridge’s `allowed_tools` setting applies only to the [manual API setup](#manual).

Agent mode starts a separate CLI query for each turn and supplies up to four prior exchanges. The bridge cannot grant interactive CLI approvals. If a tool needs one, check the action in Hermes.

In both modes the provider sees the prompt and may charge for requests. Hermes may use the installation’s shared login from `auth.json`. The speaker receives its own bridge token. YaJarvis can also handle station commands separately.

For `agent`, the CLI receives a persistent `voice-workspace` directory inside the profile for relative file operations. Files survive unpairing. Tools may access other paths with the OS account's permissions.

<a id="lan"></a>
## Home LAN with Hermes Desktop or CLI

Start with a [compatible speaker](https://docs.neewfpv.com/yajarvis/models/) running YaJarvis 0.11.8 or later and Python 3.9+ on the computer running Hermes. Check that the profile can answer in Hermes first. Run the wizard as the same user, on the same system as Hermes. Agent mode requires the full Hermes CLI with `chat --format stream-json --query-file -` and the dependencies for your tools. Neither wizard mode needs an `API_SERVER_KEY`.

**Use a trusted, isolated network.** Pairing and speech requests use plain HTTP. Anyone who sees the traffic can read the code, station token, questions and answers. Reserve both IPv4 addresses on your router, restrict inbound access to the speaker’s IP and never forward this port to the internet. For encryption, use [manual HTTPS setup](#manual).

1. Get **both archives from the same build**. Verify against `SHA256SUMS` with `sha256sum -c SHA256SUMS` or `shasum -a 256 -c SHA256SUMS`. On Windows compare `Get-FileHash *.zip -Algorithm SHA256` with the checksum file. From source, `python3 scripts/package.py` puts the archives in `dist/`.
2. In the [YaJarvis catalog](https://docs.neewfpv.com/yajarvis/plugins/), choose **Настройки → Каталог → Плагин из файла → Выбрать .zip**. Upload `jarvis-plugin.zip` intact. Review private network and plugin storage permissions and enable **Hermes Agent**. Leave the manual fields empty.
3. Extract `hermes-bridge.zip` on the computer. Start the wizard from the extracted directory.

| Hermes installation | Start the wizard |
| --- | --- |
| macOS | Open `Setup.command` or run `sh setup.sh` in Terminal |
| Linux | Run `sh setup.sh` in an interactive terminal. For SSH use `ssh -t` |
| Native Windows | Open `Setup.cmd` or run `.\Setup.cmd` in PowerShell |
| Windows with Hermes in WSL | Run `sh setup.sh --foreground` inside WSL. The speaker must reach the selected WSL address directly. Default NAT can prevent this |

4. Select the profile, access mode, **Home LAN** and the **computer’s** private IPv4 address reachable from the speaker. To specify a mode up front, use `sh setup.sh setup --mode chat` or `sh setup.sh setup --mode agent`. Review the HTTP warning and confirm. The wizard shows a 12-character code and the chosen TCP port in 8787–8818.
5. Choose **Hermes Agent → Подключить по коду** (pair by code) and enter the code privately. Spaces and hyphens are optional. It expires after three minutes or five wrong attempts. Wait for the computer to report that the bridge is running, then press **Проверить связь** (check connection). This checks the speaker-to-bridge connection. Test model access with a harmless question.
6. Connect the STT and TTS providers under [Настройки → Голос и ИИ](https://docs.neewfpv.com/yajarvis/ai/). Close settings and choose a profile under **Ассистенты**. Open **Модель → Голосовой режим → Свой пайплайн**, select STT and TTS, choose **Hermes Agent** under **2. Текстовая модель (LLM)** and save. Try “Suggest two names for a cat” followed by “Which is shorter?”

The wizard looks for a local Hermes installation and reads profiles under `HERMES_HOME`. The default is `~/.hermes` on Linux/macOS and `%LOCALAPPDATA%\hermes` on Windows, with the optional `HERMES_DATA_DIR_SUFFIX` suffix. You can also run `python3 -IB launch.py setup`. **Windows and WSL have not been validated for 0.3.0.**

<a id="vps"></a>
## Hermes on a VPS over HTTPS

Run **both commands on the VPS in the same extracted `hermes-bridge.zip` directory**. The speaker connects directly to your server. No home relay is needed.

Use a dedicated DNS name pointing to the VPS, a working Hermes profile, the full Hermes CLI for agent mode, Python 3.9+ and an interactive terminal (`ssh -t`). Run the bridge as the non-root user who owns the Hermes installation. For Linux autostart, use `systemd --user`. Have an administrator enable lingering for this account (`loginctl enable-linger USERNAME`) to keep the service available after SSH logout and across reboots.

1. Replace `voice.example.org` with your own hostname, without a path. Generate the plugin and print a Caddy configuration example.

   ```sh
   sh setup.sh prepare-vps --public-url https://voice.example.org
   ```

2. Configure an HTTPS reverse proxy on the same VPS with a trusted certificate. Use the printed example to forward only POST requests for `/v1/pair`, `/v1/check`, `/v1/turn`, `/v1/result` and `/v1/reset` to `127.0.0.1:8787`. Preserve the original `Host` and set `X-Forwarded-Proto: https`. Keep the bridge port, Hermes API and all other paths private. If 8787 is occupied, specify the same `--port` in 8787–8818 on both commands and adjust the proxy.
3. Copy **`jarvis-plugin-vps.zip`** from the VPS. Upload it intact via **Плагин из файла** and enable **Hermes VPS**. This ZIP contains the plugin and its single allowed HTTPS origin, with no credentials. The regular LAN plugin is separate.
4. In the same directory, start pairing. This example opts into agent mode. Substitute `chat` for `agent` for conversation without tools.

   ```sh
   sh setup.sh setup --mode agent --public-url https://voice.example.org
   ```

5. Review the profile and confirm access. In **Hermes VPS → Подключить по коду**, verify the displayed domain and enter the terminal code within three minutes. Wait for the bridge to start before pressing **Проверить связь**. Select **Hermes VPS** as the LLM in the voice pipeline. Try a harmless question and follow-up.

For a custom external port use the same URL, e.g. `https://voice.example.org:8443`, in both commands. Changing the public domain or port requires a new ZIP and pairing. If the old file exists, pass a fresh `--plugin-out` path to both commands.

## Startup, troubleshooting and removal

The wizard copies the runtime to `~/.config/yajarvis-hermes/runtime-…`. It tries to start the bridge and register it at user login with a macOS LaunchAgent, a Linux systemd user service or Windows Task Scheduler. Keep the computer awake and reachable. A registered service runs independently of the extracted ZIP. Keep Python and Hermes installed. If the wizard falls back to the foreground, leave the terminal open and press Ctrl+C to stop. To request foreground mode on first setup use `sh setup.sh --foreground` or `.\Setup.cmd --foreground`.

If discovery fails, give the Hermes base directory, its virtual environment’s Python and, when necessary, the checkout containing `run_agent.py`. Replace these example paths and IP with your own.

```sh
sh setup.sh setup --home "$HOME/.hermes" --profile family-voice \
  --hermes-python "$HOME/.hermes/hermes-agent/venv/bin/python" \
  --source "$HOME/.hermes/hermes-agent" --listen 192.168.20.5 --port 8787
```

- **Check the profile** with `sh setup.sh check` or `.\Setup.cmd check`. Agent mode checks the CLI protocol. Chat mode builds the provider client. Neither check sends a model request. The chat worker does not refresh OpenAI Codex credentials and rejects `codex_app_server`. Changes to Python or Hermes internals can affect compatibility.
- **Run again.** Setup reuses an existing pairing and leaves a registered service unchanged. If the code expired before pairing finished, rerun setup for a new code.
- **Remove, change modes, profiles or addresses, or upgrade.** Stop any foreground instance. Run `sh setup.sh remove` or `.\Setup.cmd remove` and confirm. This unregisters the wizard service and deletes `wizard.json`. Hermes data, manual `bridge.json`, runtime snapshots and proxy settings stay in place. Confirm **Отвязать компьютер** or **Отвязать сервер** in the plugin. Any saved manual LAN connection becomes active again. Disable the plugin and remove any unused reverse proxy route to disconnect entirely. Repeat setup for a fresh pairing.
- Keep station settings and pairing files private. On POSIX use owner-only permissions (`700` on the directory, `600` on configuration files). On Windows keep the profile directory private to your account.

<a id="manual"></a>
## Manual alternative with the local Hermes API

Use this route for HTTPS on the LAN, an existing local gateway or explicitly permitted tools. Upload the plugin and extract the bridge as above. Skip the pairing wizard. This route uses the [Hermes Responses API](https://hermesagent.com/docs/user-guide/features/api-server) and the settings below apply only to it.

For an initial test, merge the following into the target profile's `config.yaml`. It affects all API clients of that profile.

```yaml
platform_toolsets:
  api_server: [no_mcp]
```

In the tested Hermes 1.1.1 configuration this omits default tools and automatic MCP loading on the API platform. Inspect other plugins, instructions and memory separately. Tool settings do not hide data already in the profile. The bridge rejects unexpected tools reported by `/v1/toolsets` by default. This endpoint can omit automatically loaded MCP servers. Enforce access restrictions in Hermes itself. The voice prompt requests confirmation through a trusted channel, but this is no security boundary. There is no approval relay in the bridge.

### Start the API bridge

1. Keep the Hermes gateway on loopback. If setting up a new one, add the settings below and a strong, random `API_SERVER_KEY` to `~/.hermes/.env`. Use an owner-only file. A named profile needs its own key in `~/.hermes/profiles/family-voice/.env` and must be served by the gateway. Start `hermes gateway` or restart the existing service after making changes.

```dotenv
API_SERVER_ENABLED=true
API_SERVER_HOST=127.0.0.1
API_SERVER_PORT=8642
```

2. Extract `hermes-bridge.zip`. Open a terminal in the directory containing `bridge/`. Reserve the computer and speaker IPs on your router. Replace both example addresses. Choose **one** of the commands below and enter the selected profile's key at the hidden prompt. Use `--profile default` for the primary profile. If the gateway uses a different port, add e.g. `--hermes-url http://127.0.0.1:9000`.

**HTTPS** requires a certificate valid for the private IPv4 address and trusted by YaJarvis. A typical self-signed certificate will fail. The LAN plugin accepts a private IPv4 literal and port only. TLS verification cannot be disabled.

```sh
python3 -m bridge init --listen 192.168.20.5 --station 192.168.20.6 \
  --profile family-voice --tls-cert /absolute/path/fullchain.pem --tls-key /absolute/path/key.pem
```

**Plain HTTP** requires explicit opt-in. Use only on a trusted isolated network. Anyone able to observe traffic could read questions, answers and the station token. Restrict inbound traffic to the speaker IP. Never port-forward the service.

```sh
python3 -m bridge init --listen 192.168.20.5 --station 192.168.20.6 \
  --profile family-voice --allow-http
```

3. Keep `~/.config/yajarvis-hermes/bridge.json` private with mode `600`. Initialization creates a separate station token and prints it only to a terminal. It will not overwrite existing settings. Check the gateway and start the foreground process.

```sh
python3 -m bridge --config ~/.config/yajarvis-hermes/bridge.json check
python3 -m bridge --config ~/.config/yajarvis-hermes/bridge.json serve
```

Without `--config`, `check` and `serve` look for `wizard.json` before `bridge.json`. The check verifies authentication and reported tools without calling a model. Leave the server running. Ctrl+C stops it. For additional speakers use distinct ports, tokens, and a different file with `python3 -m bridge --config /absolute/path/second.json` before each subcommand.

### Connect manually

Code pairing takes precedence over manual fields, even on failure. Remove any such pairing on both sides first. In **Hermes Agent**, enter **Адрес моста вручную** (bridge URL) and **Токен колонки вручную** (station token) from `init`. Keep the Hermes key on the computer. Supply a fresh station token when changing the URL. Save, press **Проверить связь** and select the voice pipeline in step 6 above. To disconnect, stop `serve` and disable the plugin. The `remove` command only handles wizard pairings.

## Subscription GPT-Live with a patched YaJarvis core

Stock 0.11.8 lacks `live_delegate_plugin`. Installing a Lua ZIP alone does not add it. In a build with the [companion core patch](https://github.com/Zhankin/YaJarvis/commit/898c1d3f99a6813dc85eaf7518896dd0de4b65f3), connect your ChatGPT subscription using the built-in account flow. Open **Ассистенты → your profile → Модель** and choose **GPT-Live по подписке → Голосовой звонок → GPT-Live**. Select **Hermes Agent** for LAN or **Hermes VPS** for the server under **Кому GPT-Live передаёт вопросы**, save and start a new call. To revert, choose **Штатная модель ChatGPT**.

YaJarvis streams audio to ChatGPT via WebRTC. GPT-Live is instructed to delegate all substantive questions, but decides when to delegate and can rephrase speech. Each accepted delegation passes its task text to the plugin, without the speaker journal or tool schemas. The bridge asks the selected Hermes profile. The answer returns to the current call via the `speakable` channel. The subscription handles voice and the Hermes provider handles the backend separately. A missing plugin yields an unavailable response without retrying with the built-in text model. Local station commands, greetings and interruptions may bypass the plugin. Dot and the OpenAI API voice mode have separate handling.

## Runtime behavior and troubleshooting

- Questions are limited to 4096 UTF-8 bytes and spoken replies to 1200 characters. The bridge admits up to 36 requests per minute, including connection checks. The panel’s **Начать новый разговор** button resets the conversation.
- “Check answer”, “Проверь ответ” or “Готово?” retrieves the last result if the utterance reaches the plugin. The bridge waits up to ten seconds, then reports a pending turn. No automatic late announcement, queue or retry. Speaking the original question again generates a new request ID. After a timeout or disconnect, verify the outcome in the target service before repeating an action.
- “New conversation” or “Новый разговор” starts a fresh chat. The next turn after three idle minutes does the same. Reset discards the bridge's last reply, including a late reply still in progress. It cannot cancel upstream work or delete Hermes records.
- In manual API mode, an authentication failure usually indicates a wrong key, gateway URL or profile. For a scope failure, first reduce permissions in Hermes. Only allow individual read-only tools you explicitly trust in `allowed_tools` in the bridge file. Restart after changes.
- For a VPS, check that the plugin, wizard and proxy use the same public domain and port. Verify certificate trust, `Host`, `X-Forwarded-Proto` and the loopback port.
- If the panel cannot connect, check the speaker and computer addresses, firewall, Wi-Fi client isolation, certificate trust and VPN routing. If the panel check succeeds but speech fails, check the model, STT and TTS independently.
- The bridge does not write transcripts to disk. YaJarvis, Hermes, the model and speech providers can have their own retention policies. Treat the speaker and its settings as trusted devices.

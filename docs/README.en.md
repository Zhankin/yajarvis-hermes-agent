# Your Hermes Agent on a Yandex Station

[Русский](../README.md) · [Home setup](#lan) · [VPS setup](#vps) · [GPT-Live](#live) · [Download v0.4.0](https://github.com/Zhankin/yajarvis-hermes-agent/releases/tag/v0.4.0)

**[YaJarvis](https://github.com/newfpv/YaJarvis) turns your speaker into a voice interface for the Hermes Agent already running on your computer or VPS.** Choose the Hermes profile you use every day and enter a one-time code on the speaker. Your model, memory and connected services stay with that profile.

Imagine you picked a hotel with Hermes over Telegram yesterday. Today you can ask about it from the kitchen.

> **You** — “Jarvis, which hotel did we pick?”<br>
> **Hermes** — “You picked the Lighthouse Hotel.”<br>
> **You** — “What time is check-in? Can you check the booking email?”

In `agent` mode, Hermes can recall the hotel from memory or search previous conversations if the profile has access to that history and the search tool. Checking the booking also requires access to email. You decide which capabilities to make available on a shared speaker.

**GPT-Live handles voice. Hermes answers the question.** The screenshots show the desktop and mobile views of the Russian YaJarvis panel. This option is available starting with [YaJarvis 0.11.9](https://github.com/newfpv/YaJarvis/releases/tag/v0.11.9). On stock YaJarvis 0.11.8, use the [custom pipeline](#pipeline).

**New in 0.4.0.** GPT-Live can wait for Hermes to look up a booking or check your calendar during the same conversation. This requires a YaJarvis build with [plugin polling](https://github.com/newfpv/YaJarvis/pull/471). On stock 0.11.9, say “Check answer”.

<p align="center">
  <img src="https://raw.githubusercontent.com/Zhankin/yajarvis-hermes-agent/v0.4.0/docs/screenshots/live-menu.png" width="78%" alt="Desktop YaJarvis panel with Hermes Agent selected for GPT-Live questions">
  <img src="https://raw.githubusercontent.com/Zhankin/yajarvis-hermes-agent/v0.4.0/docs/screenshots/mobile-menu.png" width="19%" alt="Mobile picker showing Hermes Agent and the built-in ChatGPT model">
</p>

## How it works

Install the **plugin** on the speaker and run the **bridge** alongside Hermes Desktop or CLI. Each pairing connects one speaker to one profile. The plugin sends the question text and a request ID to the bridge. Hermes prepares a reply and the speaker reads it aloud.

**The profile shares memory across conversations. Voice has its own short history.** The bridge does not resume your last Telegram chat or copy your entire chat history to the speaker. It supplies up to four recent voice exchanges for follow-ups. Three minutes of inactivity or “New conversation” clears that context. The profile's memory stays intact.

## Choose what the speaker can do

Choose an access mode during pairing. It works independently of the voice provider you select in YaJarvis.

| Mode | Access |
| --- | --- |
| **Chat only** · `--mode chat` | The profile’s model can use enabled excerpts of `memories/MEMORY.md` and `memories/USER.md`. Chat history search, tools and memory writes are disabled. Existing 0.2.0 pairings keep this mode. |
| **Full agent** · `--mode agent` | Hermes CLI uses the selected profile’s tools and approval policy. It may read or change files, run commands, send messages, update memory and retain sessions and logs. Setup requires explicit confirmation. |

**Anyone nearby can issue commands and hear replies.** Voice does not verify identity. For a shared room, start with `chat` or choose a [dedicated profile](https://hermesagent.com/docs/user-guide/multi-profile-gateways) limited to shared information. Review connected services, OS permissions and approval rules before enabling `agent`.

<details>
<summary>How the bridge handles profiles, files and approvals</summary>

Agent mode starts a separate CLI query for each turn. The bridge adds no extra approval step and cannot grant interactive CLI approvals. If a tool needs one, check the outcome in Hermes. The bridge’s `allowed_tools` setting applies only to the [manual API setup](#manual).

For relative paths, the CLI uses a persistent `voice-workspace` directory inside the profile. Files survive unpairing. Tools may access other paths with the OS account's permissions.

In both modes the provider sees the prompt and may charge for requests. Hermes may use the installation’s shared login from `auth.json`. The speaker receives its own bridge token. YaJarvis can also handle station commands separately.

</details>

## Downloads

| Where Hermes runs | Files for [v0.4.0](https://github.com/Zhankin/yajarvis-hermes-agent/releases/tag/v0.4.0) |
| --- | --- |
| [Home network](#lan) | [Speaker plugin](https://github.com/Zhankin/yajarvis-hermes-agent/releases/download/v0.4.0/jarvis-plugin.zip) and [computer bridge](https://github.com/Zhankin/yajarvis-hermes-agent/releases/download/v0.4.0/hermes-bridge.zip) |
| [VPS over HTTPS](#vps) | [VPS bridge](https://github.com/Zhankin/yajarvis-hermes-agent/releases/download/v0.4.0/hermes-bridge.zip). Run `prepare-vps` to build a plugin for your domain. |

[SHA256SUMS](https://github.com/Zhankin/yajarvis-hermes-agent/releases/download/v0.4.0/SHA256SUMS) · [All releases](https://github.com/Zhankin/yajarvis-hermes-agent/releases) · [Contributing](CONTRIBUTING.md) · [MIT](../LICENSE)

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

![The Hermes Agent plugin page with the 12-character pairing field under the action buttons](https://raw.githubusercontent.com/Zhankin/yajarvis-hermes-agent/v0.4.0/docs/screenshots/hermes-pairing.png)

Now [choose a voice mode](#voice) and select **Hermes Agent** in your assistant profile.

<details>
<summary>Where the wizard looks for Hermes profiles</summary>

The wizard looks for a local Hermes installation and reads profiles under `HERMES_HOME`. The default is `~/.hermes` on Linux/macOS and `%LOCALAPPDATA%\hermes` on Windows, with the optional `HERMES_DATA_DIR_SUFFIX` suffix. You can also run `python3 -IB launch.py setup`. The launcher help and pairing tests passed on Windows. Full setup with a physical speaker on Windows and WSL remains unverified.

</details>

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

5. Review the profile and confirm access. In **Hermes VPS → Подключить по коду**, verify the displayed domain and enter the terminal code within three minutes. Wait for the bridge to start before pressing **Проверить связь**. [Choose a voice mode](#voice) and select **Hermes VPS** in your assistant profile.

For a custom external port use the same URL, e.g. `https://voice.example.org:8443`, in both commands. Changing the public domain or port requires a new ZIP and pairing. If the old file exists, pass a fresh `--plugin-out` path to both commands.

<a id="voice"></a>
## Choose a voice

Open **Ассистенты → your assistant → Модель**. This page controls speech recognition and playback. The bridge wizard on your computer or VPS selects the Hermes profile.

<a id="pipeline"></a>
### Custom pipeline on YaJarvis 0.11.8

1. Connect speech recognition and text-to-speech providers under [Настройки → Голос и ИИ](https://docs.neewfpv.com/yajarvis/ai/). Return to the assistant’s **Модель** tab.
2. Set **Голосовой режим** to **Свой пайплайн**. Select providers for **1. Распознавание речи (STT)** and **3. Озвучка (TTS)**.
3. Under **2. Текстовая модель (LLM)**, choose **Hermes Agent** for the home network or **Hermes VPS** for the server. Leave the optional model field empty. Your Hermes profile selects the model. Save your changes.

![YaJarvis custom pipeline with Hermes Agent between speech recognition and text-to-speech](https://raw.githubusercontent.com/Zhankin/yajarvis-hermes-agent/main/docs/screenshots/custom-pipeline.png)

The screenshot uses OpenAI as an example. You can choose other compatible speech providers. The gray text in the empty model field is a placeholder.

<a id="live"></a>
### GPT-Live with a ChatGPT subscription

[PR #448](https://github.com/newfpv/YaJarvis/pull/448) added `live_delegate_plugin` to YaJarvis 0.11.9. Installing the plugin ZIP alone on stock 0.11.8 does not add this menu. Automatic waiting also requires the core and ChatGPT module changes in [PR #471](https://github.com/newfpv/YaJarvis/pull/471) and version 0.4.0 or later of both the plugin and bridge.

1. Sign in through **Настройки → Голос и ИИ → Подписка ChatGPT**.
2. In the assistant’s **Модель** tab, select **GPT-Live по подписке**, then **Голосовой звонок → GPT-Live**.
3. Under **Кому GPT-Live передаёт вопросы**, select **Hermes Agent** or **Hermes VPS**. Save the profile and start a new call.

YaJarvis streams audio to ChatGPT over WebRTC. GPT-Live is instructed to delegate substantive questions to Hermes. It decides when to delegate and may rephrase the request. The plugin forwards the task text through the bridge to Hermes. GPT-Live speaks the reply in the same call. The subscription covers the voice service. Your Hermes profile determines the model and any separate usage charges.

A disabled plugin produces an unavailable response. To revert, choose **Штатная модель ChatGPT** and start a new call. ChatGPT Dot and OpenAI API voice mode have separate settings.

### Check profile memory

Save a fictional hotel name in a test profile’s memory. Ask “Which hotel did we pick?” and then “Can you spell the name?” The first reply checks profile memory and the second checks the context of the current conversation. You can run this check in `chat` mode with memory reading enabled.

Screenshots show a local panel with a demo profile. A live subscription call on physical hardware has not been verified with this plugin version.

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

Code pairing takes precedence over manual fields, even on failure. Remove any such pairing on both sides first. In **Hermes Agent**, enter **Адрес моста вручную** (bridge URL) and **Токен колонки вручную** (station token) from `init`. Keep the Hermes key on the computer. Supply a fresh station token when changing the URL. Save, press **Проверить связь** and [choose a voice mode](#voice). To disconnect, stop `serve` and disable the plugin. The `remove` command only handles wizard pairings.

## Runtime behavior and troubleshooting

**Upgrading from 0.3.0.** Download both archives. For wizard installations, remove the previous service and unpair both ends first. Install the updated plugin and run setup from the new bridge directory. For VPS deployments, regenerate the plugin for your domain. For manual installations, start the new bridge with the existing `bridge.json`.

- Questions are limited to 4096 UTF-8 bytes and spoken replies to 1200 characters. The bridge admits up to 36 requests per minute, including connection checks. The panel’s **Начать новый разговор** button resets the conversation.
- With `live_poll` support, GPT-Live can wait up to about three minutes in the same conversation. Each check waits up to 7.5 seconds and returns early when Hermes finishes. On older builds or the custom pipeline, say “Check answer”, “Проверь ответ” or “Готово?” if the plugin reports a pending reply. There is no automatic announcement once the conversation ends.
- If GPT-Live splits “When does the festival start?” and “Which day?” into separate requests, the bridge can retrieve the first answer without sending the question again. It recognizes short date, time and location fragments in English and Russian. Unrelated requests are not queued.
- Hermes can take up to five minutes. After a timeout or disconnect, verify the outcome in the target service before repeating an action.
- “New conversation” or “Новый разговор” starts a fresh chat. The next turn after three idle minutes does the same. Reset discards the bridge's last reply, including a late reply still in progress. It cannot cancel upstream work or delete Hermes records.
- In manual API mode, an authentication failure usually indicates a wrong key, gateway URL or profile. For a scope failure, first reduce permissions in Hermes. Only allow individual read-only tools you explicitly trust in `allowed_tools` in the bridge file. Restart after changes.
- For a VPS, check that the plugin, wizard and proxy use the same public domain and port. Verify certificate trust, `Host`, `X-Forwarded-Proto` and the loopback port.
- If the panel cannot connect, check the speaker and computer addresses, firewall, Wi-Fi client isolation, certificate trust and VPN routing. If the panel check succeeds but speech fails, check the model, STT and TTS independently.
- The bridge does not write transcripts to disk. YaJarvis, Hermes, the model and speech providers can have their own retention policies. Treat the speaker and its settings as trusted devices.

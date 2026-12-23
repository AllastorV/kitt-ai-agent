<div align="center">

<img src="media/hero.png" alt="K.I.T.T. AI Agent: the red-eyed voice orb" width="100%">

# K.I.T.T. AI Agent

**A voice-driven desktop AI partner for Windows, inspired by the 2008 *Knight Rider* series.**
It listens, talks back, manages your coding agents and shows its work in 2008-dashboard style HUD panels.

![Platform](https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-1f1f28?style=flat-square)
![Python](https://img.shields.io/badge/python-3.11-d41e28?style=flat-square)
![UI](https://img.shields.io/badge/UI-PyQt6%20%2B%20GLSL-1f1f28?style=flat-square)
![Languages](https://img.shields.io/badge/languages-English%20%7C%20T%C3%BCrk%C3%A7e-d41e28?style=flat-square)
![License](https://img.shields.io/badge/license-MIT-1f1f28?style=flat-square)

</div>

> [!IMPORTANT]
> **This is an unofficial, non-commercial fan project.** It is not affiliated with, endorsed by or sponsored by the owners of *Knight Rider* or any related brand. All names, characters and marks belong to their respective owners. If a rights holder asks, I will take down this project or any part of it. See [NOTICE](NOTICE.md).

---

## Contents

- [See it in action](#see-it-in-action)
- [Features](#features)
- [How it works](#how-it-works)
- [Requirements](#requirements)
- [Installation](#installation)
- [First run](#first-run)
- [Things you can say](#things-you-can-say)
- [Modes](#modes)
- [Drag and drop](#drag-and-drop-files)
- [HUD panels](#hud-panels)
- [Taskbar pets](#taskbar-pets)
- [Google Calendar](#google-calendar)
- [Telegram](#telegram)
- [Third-party tools & MCP](#third-party-tools--mcp)
- [Safety](#safety)
- [Own mouse and keyboard](#own-mouse-and-keyboard)
- [Configuration reference](#configuration-reference)
- [Development](#development)
- [Credits](#credits)

---

## See it in action

### Ask, and it shows you

Press the mic hotkey and speak; after five quiet seconds the mic closes by itself. K.I.T.T. answers out loud and opens the panels it needs: here a live route on a styled OpenStreetMap panel and the system monitor. The caption bar at the top shows what you said, then K.I.T.T.'s reply in the same place.

<img src="media/demo-voice.gif" alt="The user asks for a route and system status; K.I.T.T. replies and opens the map and system panels" width="100%">

### Control your PC by voice

An open-source Windows desktop control agent: K.I.T.T. reads the active window's UI Automation tree locally, numbers clickable controls without overlapping badges, highlights targets before acting, asks for confirmation on sensitive actions, and shows a multi-monitor DPI-aware control frame with instant **Esc** stop. Click, double-click, right-click, hover, drag, scroll, type, paste without losing your clipboard, point without clicking, arrange windows or run saved routines — locally by voice or text.

<img src="media/demo-pc-control.gif" alt="K.I.T.T. works in a background window with its own labelled cursor while the user types in another one; the orb docks at the top, and K.I.T.T. asks before pressing Delete" width="100%">

### Hand work to your coding agents

K.I.T.T. writes a clean, persona-free task for Claude Code, Codex or Antigravity, tracks it in the task panel, tells you when it is done and shows the diff when you ask.

<img src="media/demo-agents.gif" alt="A task goes to Claude Code while Codex waits in the queue; when it is done the user asks what changed and the diff panel opens" width="100%">

### Drag and drop

Drop files or folders on the orb to add them to the conversation, then just talk about them. Images open in the image panel, where edits never touch the original.

<img src="media/demo-drop.gif" alt="An image file is dragged onto the orb, then K.I.T.T. crops and rotates it in the image panel" width="100%">

### Switch to K.A.R.R.

Need a harsh review instead of a polite one? Switch to K.A.R.R.: the orb, the HUD panels, the captions and even your PC lights turn yellow, and the replies get blunt.

<img src="media/demo-karr.gif" alt="K.A.R.R. persona with a yellow orb giving a blunt review" width="100%">

### Cars on your taskbar

K.I.T.T. and K.A.R.R. drive along your taskbar, show off, pick fights and react when you click or drag them.

<img src="media/demo-pet.gif" alt="Two pixel-art cars drive on the taskbar, fight, and one is picked up with the mouse" width="100%">

---

## Features

| | |
|---|---|
| **Voice in, voice out** | Local speech recognition (faster-whisper) and local text-to-speech (Chatterbox) with optional voice cloning from your own reference clip. |
| **Two personas** | Calm, analytical **K.I.T.T.** and arrogant, brutally honest **K.A.R.R.** Personality only applies to what you hear; tasks sent to agents stay neutral and precise. |
| **Agent manager** | Dispatches work to Claude Code, Codex and Antigravity CLIs, runs them in parallel (Turbo Boost), watches for silent tasks and reports back. |
| **HUD panels** | Tasks, system monitor, result, map with routes, image viewer/editor, git diff, calendar and services, all in a 2008 dashboard style with open, close and glide animations. The assistant can move, resize and arrange them. |
| **GLSL orb** | An animated voice orb that reacts to listening, thinking and speaking. Drop files on it to add them to the conversation. While K.I.T.T. controls the PC it shrinks and glides to the top center, then returns to its place. |
| **Caption bar** | Your words, then the reply, typed out in one bar at the top of the screen. Toggle it from the tray or Settings. |
| **Taskbar pets** | Pixel-art K.I.T.T. and K.A.R.R. cars with 30 animations, fights, and mouse interactions. |
| **Remote control** | Talk to it from your phone over Telegram, by text or voice message. |
| **Own mouse and keyboard** | K.I.T.T. clicks, types, scrolls and takes screenshots in a background window with its own on-screen cursor and a live status tag, while your mouse, keyboard and focus stay with you. |
| **Desktop control** | UI Automation clicks, numbered control badges, point-without-clicking, double/right click, hover, drag, safe clipboard paste, browser & text shortcuts, window tiling, multi-monitor DPI overlay, risk-based approvals, Esc emergency stop and screenshots. |
| **MCP & 3rd-party tools** | Built-in MCP client (stdio & HTTP/SSE), OBS Studio, Blender, After Effects, Premiere Pro, DaVinci Resolve, `yt-dlp`, GitHub, Gmail, Spotify, Discord, Notion/Linear/Todoist, Everything (`es.exe`) fast search, PowerToys Run and Browser CDP — with mandatory user approval before outbound sends or writes. |
| **Encrypted local keys** | Tokens, passwords, webhooks, OAuth tokens/client JSONs and MCP secrets are encrypted at rest with Windows DPAPI (bound to your Windows user account). |
| **Modes** | Focus mode (holds notifications), party mode (audio-reactive lights), Turbo Boost and an idle scanner. |
| **PC lighting** | Syncs your case lights through OpenRGB. |
| **Memory** | Optional Obsidian vault for project context and conversation history. |
| **Bilingual** | English by default, Turkish available. |

## How it works

```mermaid
flowchart LR
    MIC["Mic hotkey<br/>(faster-whisper)"] --> ORCH
    TG["Telegram<br/>text / voice"] --> ORCH
    DROP["Files dropped<br/>on the orb"] --> ORCH
    ORCH["Orchestrator"] --> BRAIN["Manager brain<br/>Antigravity / Claude / Anthropic API / Codex / Ollama"]
    BRAIN -->|direct reply| TTS["Chatterbox TTS<br/>+ voice FX"]
    BRAIN -->|dispatch| AGENTS["Coding agents<br/>Claude Code · Codex · Antigravity"]
    BRAIN -->|system| SYS["Desktop actions · HUD panels<br/>MCP & 3rd-party tools · OpenRGB"]
    AGENTS -->|done / error| ORCH
    VAULT["Obsidian vault"] -.context.-> BRAIN
```

The manager brain answers with a small JSON decision: reply directly, dispatch tasks to agents, report status, cancel a task or run a system action. Every risky or outbound step goes through an approval gate.

### While it thinks

- The orb and the light turn blue as soon as you let go of the mic key, before speech-to-text.
- A short line like "I'm looking" plays right away. If the brain is still busy after 6, 15 and 30 seconds, K.I.T.T. says a short waiting line and shows it in the caption.
- Replies are spoken sentence by sentence: the first sentence plays while the next one is synthesized.
- Pressing the mic key wakes the voice models, so the reply does not wait for a cold load.
- Vault notes and calendar context are gathered at the same time.

### Faster replies

Settings > Beyin > Hız holds the speed options.

- **Claude and Antigravity brains:** K.I.T.T. keeps one `claude` or `agy` process running, so the persona, system prompt and rules are sent once at the start of the session, not on every turn. The Antigravity session is primed at startup. The session restarts after 30 turns, when you clear the conversation, or when the persona, language or rules change. A turn with attachments still runs in its own process. Pick Haiku in *Claude Modeli*, or a `-low` Antigravity model, for the fastest replies. When K.I.T.T. opens the weather or system panel it also reads the live numbers aloud.
- **Anthropic API brain** (`anthropic`): talks to the API directly, with no CLI start-up. The system prompt is cached and thinking depth is low by default. Opus and Sonnet requests turn on server-side fallbacks, so a declined request is retried on another model. Install the SDK with `pip install anthropic`, then sign in with `ant auth login` or set `ANTHROPIC_API_KEY`. API calls are billed to your Claude Console account.
- **Ollama brain:** the reply is streamed and the model stays in memory for 30 minutes (`ollama_keep_alive`).
- **History:** the brain sees the last 6 turns by default (`brain_history_turns`).
- **Speech recognition:** if `whisper-server.exe` sits next to `whisper-cli.exe`, K.I.T.T. starts it once on a local port and keeps the model loaded. Otherwise it uses `whisper-cli`, then faster-whisper (also kept loaded).
- **Voice model:** the TTS model is unloaded after 20 idle minutes. Set it to 0 to keep it loaded.

## Requirements

- Windows 10 or 11
- Python 3.11
- An NVIDIA GPU is recommended for text-to-speech (CUDA); CPU works but is slow
- At least one agent CLI on your `PATH`: [`claude`](https://docs.claude.com/en/docs/claude-code), `codex` or Antigravity's `agy`
- Optional: [OpenRGB](https://openrgb.org) with the SDK server enabled, an Obsidian vault, a Telegram bot token

## Installation

The quickest way: download **`KITT.exe`** and run it. A setup window shows where K.I.T.T. will go (default `%LOCALAPPDATA%\Programs\KITT`), copies the app, creates a Python 3.11 environment with `uv` (installing `uv` if needed) and downloads the requirements with a progress bar, no console windows. It puts a **K.I.T.T.** shortcut with the orb icon on your desktop. After that the shortcut starts K.I.T.T. directly. Running a newer `KITT.exe` again updates the install. Settings and keys stay in `%APPDATA%\kitt` and are kept across reinstalls. To rebuild the exe: `uvx --python 3.11 --with pillow --with pyinstaller python launcher/build.py`.

Manual setup:

```powershell
git clone https://github.com/AllastorV/kitt-ai-agent.git
cd kitt-ai-agent
py -3.11 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Speech recognition uses faster-whisper and downloads its model on first use: `large-v3-turbo` on an NVIDIA GPU, `small` on CPU. If you prefer a whisper.cpp build, put it in `bin\whisper`.

Start it with:

```powershell
.\run_kitt.ps1
```

or double-click `run_kitt.bat` to start without a console window.

## First run

Right-click the tray icon or the orb and open **Settings**.

<img src="media/settings.png" alt="The settings window on the Assistant page" width="860">

Clean sidebar layout grouped into short, minimal sections. Options that only apply when a feature is active (Ollama host/model, taskbar pets, case lighting, Everything path, Notion/Linear/Todoist) stay hidden until selected, and every secret entered here is encrypted locally with Windows DPAPI.

1. **General / Voice / Assistant**: language, your name, captions, hotkeys, reference voice, silent mode, wake/quips, morning brief and idle scanner.
2. **Brain / Agents**: manager brain (`antigravity`, `claude`, `anthropic`, `codex`, `ollama`), speed options, enabled coding agents, concurrency limit and Obsidian vault.
3. **Telegram / Google Calendar / Home Assistant**: bot token and allowed user ID, OAuth calendar connect, and Home Assistant URL/token.
4. **MCP & Tools**: MCP server JSON (`stdio` / HTTP+SSE), OBS WebSocket v5, Blender, After Effects, Premiere Pro, DaVinci Resolve, `yt-dlp`, Everything (`es.exe`), PowerToys Run and Browser CDP port.
5. **Developer & Services**: GitHub token/default repo, Gmail & Spotify OAuth, Discord webhook (with optional job alerts) and a single selector for Notion, Linear or Todoist.
6. **Look / Case Lighting / Rules**: orb and its size, taskbar cars, OpenRGB lighting and your editable rules.

Then press **Ctrl+Alt+K** and talk.

## Things you can say

| Say | What happens |
|---|---|
| "Show me the route from A to B." | Opens the map panel with the route, distance and time. |
| "How is the system doing?" | Opens the system panel: CPU, RAM, GPU, VRAM. |
| "Fix the failing tests in my shop project with Claude Code." | Dispatches a task and tracks it in the task panel. |
| "Turbo boost: refactor the API and update the docs." | Splits the work and runs agents in parallel. |
| "Show me the diff." | Opens the git diff of the last finished task. |
| "Open this image and rotate it 90 degrees, then crop the left half." | Opens the image panel and edits non-destructively; *save* writes a new file. |
| "Move the tasks panel to the top right and make it large." | Glides and resizes panels. |
| "Look at my screen." (Ctrl+Alt+S) | Takes a screenshot and describes it. |
| "Show numbers." / "Click 2." | Numbers up to 48 UI controls in the active window, previews #2 and clicks once you approve. |
| "Point to the Export button." / "Label Release v2." | Highlights a control without clicking, or shows a temporary on-screen callout label. |
| "Address bar." / "Switch to tab 3." / "Scroll down a bit." | Runs local browser, text-editing, mouse and scroll shortcuts with zero model latency. |
| "Type the meeting notes into Notepad." | Works in that window with its own pointer while you keep using another one. |
| "Tile all windows." | Arranges open windows in an even grid, or pairs two side by side. |
| "Start focus mode for 45 minutes." | Holds notifications until the timer ends. |
| "Party mode, red." | Audio-reactive lights through OpenRGB. |
| "Switch to K.A.R.R." | Changes persona, colors and voice character. |
| "Pet mode: follow persona." | Shows only the car of the current persona. |
| "Show me what the agent is doing." | Opens the live agent terminal. |
| "What's playing?" | Opens the media panel. |
| "Set a 20 minute timer for tea." | Starts the countdown panel. |
| "What's the weather in Lisbon?" | Opens the weather panel. |
| "Find the PDF I downloaded last week." | Searches your folders and lists the matches with previews. |
| "Show my Launch Plan note." / "Note: call the bank tomorrow." | Opens a vault note or adds a quick note. |
| "How fast is my download?" | Opens the network panel. |
| "What's on my calendar this week?" | Opens the calendar panel and reads the next event. |
| "Am I free tomorrow afternoon?" | Opens the calendar panel on tomorrow and answers. No need to say "calendar". |
| "Add a dentist appointment on Friday at 14:30 for 45 minutes." | Shows the event and adds it to Google Calendar once you say yes. |
| "Move the design review to tomorrow at 10." / "Delete the dentist appointment." | Updates the event, or shows it on the panel with a DELETE button to confirm. |
| "Start recording in OBS." / "Save replay buffer." | Controls OBS Studio over WebSocket v5 (recording, scenes, replay buffer). |
| "Render scene.blend in Blender." / "Download audio from `<url>`." | Runs background Blender/After Effects renders or `yt-dlp` downloads tracked in the job board. |
| "Show my open PRs on GitHub." / "Check unread Gmail." | Reads GitHub PRs, issues, workflow runs or Gmail inbox directly. |
| "Draft an email to Alex about the release." / "Send a message to Discord." | Prepares the message and waits for your explicit spoken or written approval before creating or sending. |
| "What's playing on Spotify?" / "Play Lo-Fi on Spotify." | Reads or controls Spotify playback and queues tracks. |
| "Add a task in Notion / Linear / Todoist." | Shows the draft task and creates it only after you explicitly confirm. |
| "Search for invoice in PowerToys Run." | Opens PowerToys Run with the search typed in; you pick the result. |
| "Find invoice.pdf with Everything." / "Show browser tabs." / "List MCP servers." | Runs instant Everything (`es.exe`) search, inspects Chromium CDP tabs or queries connected MCP servers. |

## Modes

| Mode | How to start | What it does |
|---|---|---|
| **K.A.R.R.** | "Switch to K.A.R.R." | Blunt reviewer persona. The orb, HUD, captions, pets and PC lights turn yellow. Say "K.I.T.T." to switch back. |
| **Turbo Boost** | "Turbo boost: ..." | Splits the work into independent parts and runs your agents in parallel, with a turbo whoosh, orb flash and racing pets. |
| **Focus** | "Focus mode for 45 minutes." | Holds notifications and agent reports, sets a focus light color, then gives you one summary when time is up. |
| **Party** | "Party mode", "Party mode, red" | Audio-reactive orb and PC lights that follow whatever is playing. Colors: red, blue, green, purple, orange, yellow, gold, cyan, pink, white or cycle. |
| **Scanner** | Automatic after 10 idle minutes | The orb sweeps like the classic scanner and drifts across the screen, bouncing off the edges like an old DVD screensaver; the pets fall asleep. Any input wakes it and the orb goes back to its place. |
| **Silent** | "Silent mode", right-click the orb > Sessiz Mod, the tray menu or Settings | No voice: replies, acks and waiting lines show as text in the caption bar, and Telegram gets text instead of voice notes. Say "voice back on" or untick it to undo. |
| **Morning brief** | Automatic, first start of the day | Unfinished work, active projects and the one thing to do first. |

> [!TIP]
> Ask K.I.T.T. to modify itself or change its own settings and see who answers.

## Drag and drop files

Drag any files or folders onto the orb. They are added to the conversation context, and a tray notification confirms it. Then ask about them: "What is wrong in this screenshot?", "Summarize these PDFs", "Open this image and crop the left half". Right-click the orb and choose **Clear Context Files** when you are done. On Telegram, just send the file.

## HUD panels

<img src="media/panels.png" alt="Timer, weather, media, files, notes, network, agent terminal, calendar and services panels" width="100%">

| Panel | Shows |
|---|---|
| **Tasks** | Running and queued agent tasks with live last-line output and elapsed time. |
| **System** | CPU, RAM, GPU and VRAM load. |
| **Result** | The output of the last finished task, or a note from the assistant. |
| **Map** | OpenStreetMap tiles restyled to the dashboard look, places and routes. |
| **Image** | Zoom, rotate, flip, crop, brightness and contrast. Shift-drag to crop. The original file is never changed. |
| **Diff** | `git diff` of a project, colored by line type. **Undo** stashes the changes (recoverable with `git stash pop`), **Commit** commits them; both ask for a second click. |
| **Agent terminal** | Live output of the running agent, with agent JSON turned into readable lines. |
| **Media** | Cover, title, artist and progress of whatever Windows is playing (Spotify, YouTube in the browser, ...), with previous, play/pause and next. |
| **Timer** | Large segmented countdown with a label; K.I.T.T. tells you when time is up. |
| **Weather** | Current conditions and a 24 hour temperature and rain chart from Open-Meteo, no API key needed. |
| **Files** | Search results from Downloads, Desktop, Documents, Pictures, Videos and Music with image previews. Click to open. |
| **Notes** | Shows a note from your Obsidian vault, or adds a quick note to `K.I.T.T. Notes.md`. |
| **Network** | Live download and upload speed chart and the downloads in progress. |
| **Calendar** | Google Calendar for today, tomorrow or the week: segmented date, countdown to the next event, a 07:00 to 23:00 timeline, a seven-day strip and the event list. Deleting asks for a click on **DELETE?**. |
| **Services** | Interactive toggle board for MCP servers, OBS Studio, Creative tools, GitHub, Gmail, Spotify, Discord, Tasks (Notion/Linear/Todoist), Everything, PowerToys Run and Browser CDP — click any card to toggle it on/off, or click grouped cards (**MCP**, **Creative**, **Tasks**) to open their sub-list and toggle individual servers or tools. |

Layouts: `right`, `left`, `top`, `bottom`, `center`. Positions: `top_right`, `bottom_right`, `top_left`, `bottom_left`, `center`, `top_center`, `bottom_center`. Sizes: `small`, `medium`, `large`.

## Taskbar pets

| Action | Result |
|---|---|
| Click a car | It stops, turns to you and shows off. |
| Double-click | Turbo. |
| Drag | Lift the car and drop it somewhere else. Drop it on another screen to move the pets there. |
| Drop on the other car | Starts a fight. |
| Right-click | Menu: turbo, **Animations** (play any of that car's animations), start a fight, sleep, mode, **Screen**, hide. |

Settings: on/off, mode (both, follow persona, K.I.T.T. only, K.A.R.R. only), size, speed and fight frequency. The tray menu also has a quick toggle.

## Google Calendar

K.I.T.T. reads and writes your Google Calendar with your own OAuth client. Nothing goes through a third-party server.

1. Open [Google Cloud Console](https://console.cloud.google.com/) and create a project.
2. **APIs & Services › Library**: enable **Google Calendar API**.
3. **APIs & Services › OAuth consent screen**: choose **External**, fill in the app name and your email, add the scope `https://www.googleapis.com/auth/calendar.events` and add your own Google account under **Test users**.
4. **APIs & Services › Credentials › Create credentials › OAuth client ID**: application type **Desktop app**. Download the JSON file.
5. In K.I.T.T.: **Settings › Connections › Google Calendar**, pick the JSON file, press **Connect** and approve in the browser.

The token is saved to `%APPDATA%\KITT\google_token.json`. **Disconnect** deletes it. Events are created without guests and no invitations are sent. The brain sees the next seven days as context, so simple questions are answered without opening the panel.

## Telegram

Create a bot with [@BotFather](https://t.me/BotFather), paste the token into Settings and add your numeric user ID. Only that user is answered. Send text or voice messages, files and screenshots.

| Command | |
|---|---|
| `/start` | Wake it up |
| `/status` | Summary of active tasks |
| `/agents` | Enabled agents and the manager brain |
| `/cancel <task>` | Cancel a task |
| `/screen` | Get a screenshot |
| `/voice` · `/mute` | Turn voice replies on or off |

## Third-party tools & MCP

Configure integrations in **Settings › MCP & Tools** and **Settings › Developer & Services**, or ask K.I.T.T. to open the **Services** HUD panel to see what is connected.

| Category | Integrations | Capabilities |
|---|---|---|
| **MCP Client** | Stdio & Streamable HTTP/SSE servers | List configured servers, inspect tool schemas and invoke tools (`mcp_servers`, `mcp_tools`, `mcp_call`). |
| **OBS Studio** | OBS WebSocket v5 (pure stdlib) | Check status, start/stop recording, switch scenes and save the replay buffer. |
| **Creative Tools** | Blender, After Effects, Premiere Pro, DaVinci Resolve, `yt-dlp` | Background Blender renders/exports/camera switching, After Effects renders & scripts, Premiere Pro project open/backup, DaVinci Resolve media import, timelines, LUTs, silence cuts and renders, and `yt-dlp` video/audio downloads & scene cuts. |
| **Developer & Daily** | GitHub, Gmail, Spotify, Discord, Notion, Linear, Todoist | PRs/issues/CI runs/releases, unread/search/draft/send mail, Spotify playback & playlists, Discord webhooks & job alerts, and reading/adding tasks. |
| **Windows Power Tools** | Everything (`es.exe`), PowerToys Run, Browser CDP | Instant local file search (also speeds up normal file queries), PowerToys Run searches by voice and Chromium tab listing, switching, reading and form filling via `--remote-debugging-port`. |

> [!IMPORTANT]
> **Mandatory approval before outbound actions:** K.I.T.T. never sends emails (`gmail_send`), saves drafts (`gmail_draft`), posts to Discord (`discord_send`), publishes GitHub releases (`gh_release`), adds Notion/Linear/Todoist tasks (`tasks_external_add`), fills browser forms (`cdp_fill`) or runs mutating MCP calls (`mcp_call`) on its own. It always prepares the preview and waits for your explicit spoken or written confirmation.

## Safety

- **No permanent deletes.** Delete commands are blocked; files are moved to `Desktop\_to_delete\<date>\` instead (`_silinecekler` when the language is Turkish).
- **Approval gate.** Outbound or irreversible actions (push, publish, send) need your approval on Telegram, and outbound service actions (Gmail send/draft, Discord send, GitHub releases, Notion/Linear/Todoist task creation, Browser CDP form fill and mutating MCP calls) always require explicit spoken or written confirmation that cannot be bypassed.
- **Agents get clean prompts.** Persona and humor never leak into tasks sent to agents.
- **Agents act on your machine.** Code agents run unattended in the project folder you give them, with your user's rights (Antigravity is started with `--dangerously-skip-permissions`). Point them only at projects you trust and keep them under version control.
- **Telegram is locked to one account.** Messages from any user ID other than `allowed_user_id` are ignored.
- **Fixed rules in code.** Text from notes, the calendar, files and attachments is passed to the brain as marked DATA and instructions inside it are not followed. User rules cannot loosen the fixed rules.
- **Written confirmation for calendar writes.** Adding, moving or deleting an event waits until you write *yes* (or click **DELETE?** on the panel); *cancel* drops it. Pending changes expire after 10 minutes.
- **Secrets are masked.** Tokens, API keys, passwords, Discord webhooks, Notion/Linear keys and card numbers are replaced with `[REDACTED]` in replies, logs (including third-party HTTP libraries), Obsidian conversation notes and prompts sent to agents.
- **Risky agent commands need approval.** Besides push and publish, piping downloads into a shell, registry edits, disk formatting, shutdown, encoded PowerShell and reading SSH or cloud credentials go through the Telegram approval gate.
- **Your rules, editable.** **Settings › Rules** edits `%APPDATA%\KITT\rules.md` (tone, how to report, what to ask about). **Restore Defaults** brings back the shipped rules.
- **Your keys stay local and encrypted.** Settings live in `%APPDATA%\KITT\config.json` outside the repository. All API keys, bot tokens, OBS password, Discord webhook, OAuth tokens/client JSONs (`google_token.json`, `gmail_token.json`, `spotify_token.json`) and MCP env/header secrets are encrypted on disk with Windows DPAPI (`CryptProtectData`), bound to your Windows user profile.

## Own mouse and keyboard

Turned on by default under **Settings › Assistant › Computer Control**; turn it off to go back to sharing your mouse and keyboard.

- K.I.T.T. stays on one window per task: the app it opened, the window it was told to use, or the one you were in when the task began. Switching to another window does not move it.
- Works in classic Windows, Qt and Chromium-based apps. Store-style apps such as Calculator accept named buttons only, not coordinates or typing.
- Apps running as administrator, window frames, classic menu bars and most games do not accept background input. K.I.T.T. says so instead of taking your mouse.
- System shortcuts such as Alt+Tab and Win+D still use the shared keyboard, and copy and paste shortcuts use the shared clipboard.
- The cursor's tag shows what K.I.T.T. is doing right now: Thinking, Looking, Clicking, Typing, Waiting for approval and more.
- Esc stops K.I.T.T. from any window.

## Configuration reference

All settings are stored in `%APPDATA%\KITT\config.json` and can be edited in the Settings window.

| Key | Default | |
|---|---|---|
| `language` | `en` | `en` or `tr` |
| `user_name` | empty | Name used to address you |
| `hotkey` / `screen_hotkey` | `ctrl+alt+k` / `ctrl+alt+s` | Mic and look-at-screen hotkeys |
| `voice_ref_path` | empty | Reference voice WAV for cloning |
| `manager_brain` | `antigravity` | `antigravity`, `claude`, `anthropic`, `codex` or `ollama` |
| `brain_persistent` | on | Keep the Claude or Antigravity brain process running between turns |
| `claude_model` | empty | Model for the Claude brain (`haiku`, `sonnet`, `opus`), empty for the CLI default |
| `api_model` / `api_effort` | `claude-opus-5-5` / `low` | Model and thinking depth for the Anthropic API brain |
| `ollama_url` / `ollama_model` / `ollama_keep_alive` | `http://127.0.0.1:11434` / `qwen2.5:14b` / `30m` | Ollama server URL, model name and memory keep-alive |
| `brain_history_turns` | `6` | Past turns the brain sees |
| `stt_engine` | `auto` | `auto`, `server`, `cli` or `faster-whisper` |
| `tts_keep_loaded_minutes` | `20` | Idle minutes before the voice model is unloaded, 0 keeps it loaded |
| `own_pointer` | on | Separate mouse and keyboard for K.I.T.T. in background windows |
| `silent_mode` | off | Text-only replies, no voice |
| `quips_enabled` / `scanner_idle_minutes` | on / `10` | Short personality quips and idle scanner delay |
| `enabled_agents` | Antigravity, Claude | Which agent CLIs can receive tasks |
| `max_concurrent_agents` | `2` | Parallel task limit |
| `obsidian_vault_path` | empty | Vault for context and memory |
| `orb_visible`, `orb_always_on_top`, `orb_scale` | on, on, `1.0` | Desktop orb and its size (0.5 to 2.0) |
| `pet_enabled`, `pet_mode`, `pet_scale`, `pet_speed`, `pet_fights` | on, both, 1.0, 1.0, normal | Taskbar pets |
| `openrgb_enabled`, `openrgb_host`, `openrgb_port` | on, `127.0.0.1`, `6742` | PC lighting |
| `morning_brief_enabled` | on | Short brief on the first start of the day |
| `google_client_path` | empty | OAuth client JSON for Google Calendar (encrypted locally via DPAPI) |
| `google_calendar_id` | `primary` | Calendar to read and write |
| `mcp_servers` | `{}` | Stdio / HTTP+SSE MCP server definitions (env & header secrets DPAPI-encrypted) |
| `obs_host`, `obs_port`, `obs_password` | `127.0.0.1`, `4455`, empty | OBS Studio WebSocket v5 connection |
| `blender_path`, `aerender_path`, `premiere_path`, `resolve_path` | auto-detected | Creative tool executables |
| `github_token`, `github_default_repo` | empty | GitHub PAT fallback (`gh` CLI used if available) and default `owner/repo` |
| `spotify_client_id`, `discord_webhook`, `discord_notify_jobs` | empty, empty, off | Spotify OAuth app ID, Discord webhook and job alerts |
| `notion_token`, `notion_database_id`, `linear_api_key`, `linear_team_id`, `todoist_token` | empty | External task tracker credentials (DPAPI-encrypted) |
| `everything_enabled`, `everything_path`, `powertoys_enabled`, `cdp_port` | on, auto, on, `9222` | Everything (`es.exe`) search, PowerToys Run search and Chromium remote debugging port |

Your own rules live in `%APPDATA%\KITT\rules.md`, one per line.

## Development

```powershell
.venv\Scripts\python.exe -m pytest -q
```

Live Windows checks drive real windows, the mouse and the keyboard, so leave the PC alone while they run. A report lands in `reports/`.

```powershell
test_windows.bat
test_windows.bat --etkilesimli
test_windows.bat --resolve --photoshop
test_windows.bat --hepsi
```

`--etkilesimli` asks you to press Esc, Ctrl+Enter and hold the mouse. `--resolve` needs Resolve open with external scripting set to Local; it saves your project, works in a temporary one and deletes it. `--photoshop` needs Photoshop open; set `KITT_PS_ACTION="Set | Action"` to include batch actions. `--agsiz` skips YouTube, `--sadece-canli` skips the unit suite, `-k` picks tests by name.

```
kitt/
├── agents/     Claude Code, Codex and Antigravity adapters, task manager
├── brain/      Manager brain providers, prompts, Obsidian context
├── channels/   Telegram
├── core/       Orchestrator, events, i18n, memory, focus mode, safety
├── rgb/        OpenRGB lighting
├── ui/         Orb (GLSL), HUD panels, map/image/diff tools, pets, settings
└── voice/      Speech recognition, TTS, hotkeys, VAD
```

## Credits

- Map data © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors, geocoding by Nominatim, routing by OSRM
- [Chatterbox TTS](https://github.com/resemble-ai/chatterbox) by Resemble AI
- [faster-whisper](https://github.com/SYSTRAN/faster-whisper)
- [OpenRGB](https://openrgb.org)
- [NVIDIA-Labs Open Computer Agent (NOCA)](https://github.com/NVIDIA/NOCA) by NVIDIA (Apache-2.0): UI Automation control patterns and window identity checks in the own-pointer mode are adapted from its Windows controller

## License

[MIT](LICENSE) for the original source code only. Names, characters and marks from *Knight Rider* belong to their owners and are not covered by this license; see [NOTICE](NOTICE.md). Third-party models, data and tools listed under Credits keep their own licenses.

<div align="center">
<sub>Made by a fan, for fans. Not affiliated with the <i>Knight Rider</i> rights holders.</sub>
</div>

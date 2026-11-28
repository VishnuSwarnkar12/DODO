# 🤖 DODO — AI Desktop Assistant

> A powerful, always-listening AI assistant for Windows — smarter than Alexa, faster than Siri, runs entirely on your PC.

Built with Python · OpenAI-compatible SDK · Whisper STT · Edge Neural TTS · CustomTkinter UI

![Python](https://img.shields.io/badge/Python-3.10%2B-blue)
![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-blue)
![License](https://img.shields.io/badge/License-MIT-green)
![AI](https://img.shields.io/badge/AI-Groq%20%7C%20Gemini%20%7C%20OpenAI%20%7C%20Anthropic-purple)
![Vision](https://img.shields.io/badge/Vision-GPT--4o%20%7C%20Gemini%20%7C%20Claude--3-teal)

---

## ✨ What DODO Can Do

| Category | Commands |
|----------|----------|
| 🎵 **Music** | "Play Ritviz", "Skip song", "Queue Lo-fi" — streams locally, vibe-aware auto-queue |
| 🌐 **Web** | "Open YouTube", "Search for X", "Open in incognito", bookmarks, history |
| 📎 **File Attachments** | Drop a PDF, Word doc, image, or CSV — DODO reads it, analyzes it, answers questions about it |
| 👁️ **Vision** | Attach images, use webcam, detect objects in real-time — powered by best available vision model |
| 📧 **Email** | "Send email to X with file Y attached" — SMTP, Gmail compose, or Outlook draft |
| 🔊 **Volume** | "Set volume to 50%", "Mute", "Volume up/down" |
| 📁 **Files** | "Create file X", "Open folder Y", "Find file Z" |
| ☁️ **Weather** | "What's the weather in Delhi?" |
| ⏰ **Reminders** | "Remind me at 5pm", "Every 2 hours drink water" — recurring, snooze, toast alerts |
| 📸 **Screenshot** | Multi-mode capture, clipboard sync, AI screen analysis |
| 🖥️ **System** | "Lock screen", "Battery status", "CPU stats", "Restart", "Sleep" |
| 📱 **Apps** | "Open Chrome", "Open VS Code", "Close Spotify" — dynamic app launcher |
| 🧠 **Memory** | Remembers your name, preferences, corrections — across sessions |
| 🔌 **Offline** | Falls back to local commands when internet is down |
| 🔄 **Self-Update** | DODO can patch its own code and push to GitHub (with your approval) |

---

## 🚀 Quick Install

### 1. Clone
```bash
git clone https://github.com/VishnuSwarnkar12/DODO.git
cd DODO
```

### 2. Install dependencies
```bash
pip install -r requirements.txt
pip install pypdf python-docx chardet   # for file attachments
```

### 3. Configure
```bash
copy config.example.json config.json
```
Open `config.json` and add at least one API key (see [API Keys](#-api-keys) below).

### 4. Run
```bash
python main.py
```

---

## 🔑 API Keys

DODO supports **multiple AI providers simultaneously**. Add any key(s) you have — DODO auto-discovers every model accessible to that key, scores them, and picks the best one automatically.

You can also change keys live from **Settings → AI Keys** inside the app.

| Provider | Config key | Free tier | Vision | Get key |
|----------|-----------|-----------|--------|---------|
| **Groq** | `groq_api_key` | ✅ Yes | ❌ | [console.groq.com](https://console.groq.com) |
| **Gemini** | `gemini_api_key` | ✅ Yes | ✅ | [aistudio.google.com](https://aistudio.google.com) |
| **OpenAI** | `openai_api_key` | ❌ Paid | ✅ GPT-4o | [platform.openai.com](https://platform.openai.com) |
| **Anthropic** | `anthropic_api_key` | ❌ Paid | ✅ Claude-3 | [console.anthropic.com](https://console.anthropic.com) |
| **NVIDIA** | `nvidia_api_key` | ✅ Yes | varies | [build.nvidia.com](https://build.nvidia.com) |
| **Custom** | `extra_keys` list | varies | varies | Any OpenAI-compatible endpoint |

> **Minimum to start:** A free **Groq** key is enough for full text/voice chat and all tools.  
> **For image/vision features:** Add a **Gemini** key (free) or **OpenAI** key.

### How auto-discovery works

1. DODO queries each provider's `/models` endpoint
2. Every model is scored: **Vision** (+4) · **Tools** (+2) · **Fast <2s** (+3) · **Smart 70B+** (+1)
3. The highest-scoring, lowest-latency model is selected automatically
4. If a model fails at runtime it is permanently blacklisted — DODO switches to the next best instantly, never showing an error to you

---

## 🤖 Model Switcher

Click the **model badge** in the header to open the model switcher panel:

- Lists every discovered model with capability icons: 👁️ Vision · 🔧 Tools · ⚡ Fast · 🧠 Smart · latency
- Click any model to switch instantly
- Hit **Refresh** to re-probe all providers with your current keys
- Switch persists across restarts

---

## 📎 File Attachments

Click the **📎 paperclip button** in the chat bar to attach a file.

| File type | What DODO does |
|-----------|----------------|
| 🖼️ **Image** (jpg, png, gif, webp) | Sends to best vision model; answers your question about it |
| 📄 **PDF** | Extracts full text page-by-page; answers questions about content |
| 📝 **Word (.docx)** | Extracts paragraphs, headings, tables as markdown |
| 📊 **CSV / JSON / XML** | Reads raw, parses structure |
| 💻 **Code** (.py, .js, .ts…) | Reads with syntax awareness |
| 📃 **Text / Markdown** | Reads directly |

After attaching, an attachment chip appears above the input box. Type your question (or leave blank for a general summary), then hit Send.

---

## 👁️ Vision & Camera

DODO has three vision modes:

### 1. File attachment vision
Attach any image → ask a question → vision model answers.

### 2. Screen analysis
> "What's on my screen?" / "What's the error?"

Takes a screenshot and sends it to the vision model for analysis.

### 3. Live camera
> "Look through my camera" / "What am I holding?" / "Show camera"

- **Object detection**: YOLOv8 identifies objects in real-time (requires `pip install ultralytics`)
- **Expression detection**: Reads your facial expression via webcam
- **Live preview**: Opens a floating window with real-time YOLO bounding boxes

---

## ⏰ Advanced Reminders

- **Natural language**: "In 15 minutes", "At 5pm", "Tomorrow at 9am", "Every 2 hours"
- **Hindi/Hinglish**: "5 minute baad", "kal subah 9 baje"
- **Recurring**: daily, weekdays, weekly, hourly
- **Priorities**: urgent reminders get extra visual + audio alerts
- **Multi-channel**: audio chime · voice TTS · Windows toast notification · chat bubble
- **GUI tab**: filter, snooze, complete, delete with live countdowns

---

## 📸 Screenshot Engine

- **Fullscreen** / **Active window** / **Delayed countdown**
- Auto-copies to Windows Clipboard (`Ctrl+V` anywhere)
- Sci-fi audio shutter FX
- AI Vision analysis of the captured screen
- Organized storage with timestamped filenames

---

## 📧 Email Engine

- **SMTP silent send** (Gmail App Password)
- **Gmail web compose** with clipboard file injection (`Ctrl+V` to attach)
- **Outlook draft** (`.eml` with binary attachments)
- Attach PDFs, images, screenshots, any file
- CC/BCC support · local audit log

---

## 🏗️ Project Structure

```
DODO/
├── main.py                  # Entry point — voice + UI + background services
├── config.example.json      # Config template
├── core/
│   ├── agent.py             # AI agent — tool-calling loop, vision_query, process_with_attachment
│   ├── model_manager.py     # Universal model discovery, scoring, switching, auto-failover
│   ├── brain.py             # Intent classification & NLP parsing
│   ├── router.py            # 3-tier fast router (local → fast LLM → full agent)
│   ├── voice.py             # Wake word detection & audio capture (Whisper)
│   ├── speech.py            # Sentence-streaming TTS (Edge Neural)
│   ├── object_recognition.py# YOLOv8 real-time object detection
│   ├── memory.py            # Persistent user memory & facts
│   └── executor.py          # Local action dispatcher & offline fallback
├── skills/
│   ├── file_reader.py       # PDF/DOCX/image/text reading + multimodal message builder
│   ├── music_player.py      # Local streaming via yt-dlp, vibe-aware auto-queue
│   ├── web_search.py        # Multi-source real-time search (DDG + Bing + scrape)
│   ├── browser_control.py   # Smart browser control, bookmarks, history, incognito
│   ├── reminders.py         # Reminder engine — recurring, snooze, multi-channel alerts
│   ├── screenshot_engine.py # Multi-mode screen capture + clipboard sync
│   ├── screen_monitor.py    # Screen capture & AI analysis
│   ├── webcam_vision.py     # Live camera feed + vision analysis
│   ├── face_expression.py   # Facial expression & mood detection
│   ├── email_sender.py      # SMTP / Gmail / Outlook email with attachments
│   ├── weather.py           # Live weather
│   ├── self_updater.py      # Self-patching with GitHub push approval gate
│   ├── file_ops.py          # File & folder operations
│   └── system_control.py    # Volume, battery, lock, apps, hardware stats
├── ui/
│   ├── control_panel.py     # Main window — chat, model switcher, file attachment, settings
│   └── widgets.py           # Pulsing orb, chat bubbles, toggle switches
└── memory/                  # Local JSON (auto-created, git-ignored)
    ├── reminders.json
    ├── chat_history.json
    ├── user_profile.json
    └── commands.json
```

---

## ⚙️ Configuration Reference

| Key | Default | Description |
|-----|---------|-------------|
| `user_name` | `"YourName"` | Your name (DODO greets you by it) |
| `groq_api_key` | `""` | Groq API key |
| `gemini_api_key` | `""` | Google Gemini API key (enables vision) |
| `openai_api_key` | `""` | OpenAI API key (GPT-4o vision + tools) |
| `anthropic_api_key` | `""` | Anthropic key (Claude-3 vision + smart) |
| `nvidia_api_key` | `""` | NVIDIA NIM API key |
| `extra_keys` | `[]` | Custom OpenAI-compatible endpoints: `[{name, base_url, api_key}]` |
| `ai_provider` | `"groq"` | Active provider (auto-managed by model_manager) |
| `groq_model` | `"openai/gpt-oss-20b"` | Active Groq model |
| `gemini_model` | `"gemini-flash-lite-latest"` | Active Gemini model |
| `wake_word` | `"dodo"` | Voice activation keyword |
| `tts_voice` | `"en-IN-NeerjaNeural"` | Edge Neural TTS voice |
| `whisper_model` | `"tiny"` | Whisper STT model (tiny/base/small) |
| `yolo_model` | `"yolov8s.pt"` | YOLO model for object detection |
| `gmail_address` | `""` | Gmail for SMTP send |
| `gmail_app_password` | `""` | Gmail App Password |

---

## 🛠️ Troubleshooting

**"No working AI model found"**
- Open Settings → AI Keys, add at least one API key, click "Test & Discover"

**"No vision-capable model"**
- Add a Gemini key (free) — `gemini-flash-lite-latest` supports vision
- Or add an OpenAI key for GPT-4o vision

**File attachment not reading PDF**
```bash
pip install pypdf
```

**File attachment not reading Word**
```bash
pip install python-docx
```

**Object detection not working**
```bash
pip install ultralytics
```

**Music not playing**
- Install VLC: [videolan.org/vlc](https://www.videolan.org/vlc/)

**Microphone not detected**
- Windows Settings → Sound → set mic as default input
- Try `"whisper_model": "tiny"` in config

**Voice not responding**
- Say the wake word clearly: **"DODO"**
- Check `"mic_enabled": true` in config.json

---

## 🤝 Contributing

Pull requests welcome! Areas that need work:
- Calendar & Google Meet integration
- Mobile companion app
- macOS / Linux port
- Plugin system for user-defined skills

---

## 📄 License

MIT License — free to use, modify, and distribute.

---

*Built with ❤️ by [Vishnu](https://vishnutells.blogspot.com)*

"""
DODO — core/brain.py
Intent classifier and task planner.
Handles English, Hindi, and Hinglish commands.
"""

import re

# ── Hinglish → English intent keyword map ─────────────────────────────────────
HINGLISH_MAP = {
    # Open
    "kholo": "open",      "chalu karo": "open",  "start karo": "open",
    "on karo": "open",    "launch karo": "open",

    # Close
    "band karo": "close", "close karo": "close", "bund karo": "close",
    "off karo": "close",  "band kar": "close",

    # Search
    "search karo": "search", "dhundho": "search", "dhundo": "search",
    "batao": "search",        "khojo": "search",

    # Play / Music
    "bajao": "play",      "chalao": "play",      "play karo": "play",

    # Volume
    "volume badhao": "volume up",   "aawaz badhao": "volume up",
    "volume badha": "volume up",    "loud karo": "volume up",
    "volume kam karo": "volume down", "aawaz kam karo": "volume down",
    "mute karo": "mute",             "chup karo": "mute",

    # System
    "lock karo": "lock",   "screen lock karo": "lock",
    "screenshot lo": "screenshot", "screenshot lelo": "screenshot",
    "battery batao": "battery",    "battery check karo": "battery",

    # Files
    "file kholo": "open file",    "folder banao": "create folder",
    "file dhundho": "find file",  "file dhundo": "find file",
}

# ── Site name map ──────────────────────────────────────────────────────────────
SITE_MAP = {
    "youtube": "https://youtube.com",
    "google":  "https://google.com",
    "github":  "https://github.com",
    "gmail":   "https://mail.google.com",
    "reddit":  "https://reddit.com",
    "twitter": "https://twitter.com",
    "x":       "https://x.com",
    "whatsapp":"https://web.whatsapp.com",
    "spotify": "https://open.spotify.com",
    "netflix": "https://netflix.com",
    "amazon":  "https://amazon.in",
    "flipkart":"https://flipkart.com",
    "linkedin":"https://linkedin.com",
    "instagram":"https://instagram.com",
}

# ── App name map ───────────────────────────────────────────────────────────────
APP_MAP = {
    "chrome":     "chrome",
    "google chrome": "chrome",
    "firefox":    "firefox",
    "edge":       "msedge",
    "notepad":    "notepad",
    "calculator": "calc",
    "file explorer": "explorer",
    "explorer":   "explorer",
    "task manager": "taskmgr",
    "cmd":        "cmd",
    "command prompt": "cmd",
    "powershell": "powershell",
    "vs code":    "code",
    "vscode":     "code",
    "word":       "winword",
    "excel":      "excel",
    "powerpoint": "powerpnt",
    "spotify":    "spotify",
    "discord":    "discord",
    "zoom":       "zoom",
    "teams":      "teams",
    "paint":      "mspaint",
    "vlc":        "vlc",
    "snipping tool": "snippingtool",
    "settings":   "ms-settings:",
    "control panel": "control",
}

# ── Intent patterns ───────────────────────────────────────────────────────────
# ORDER MATTERS: more specific patterns MUST come before generic ones.
# e.g. "open youtube" must match open_site, not open_app.
INTENT_PATTERNS = [
    # ── Exact system actions (no ambiguity) ──────────────────────────────────
    ("volume_up",      [r"volume up", r"increase volume", r"louder", r"turn up",
                        r"aawaz badhao", r"volume badhao"]),
    ("volume_down",    [r"volume down", r"decrease volume", r"quieter", r"turn down",
                        r"aawaz kam", r"volume kam"]),
    ("mute",           [r"\bmute\b", r"unmute"]),
    ("lock_screen",    [r"lock\s*(the)?\s*screen", r"\block\b"]),
    # ── Email & Messaging ───────────────────────────────────────────────────
    ("email",          [r"\b(?:send|draft|write)\s+(?:an?\s+)?(?:email|mail)\b",
                        r"\b(?:email|mail)\s+(?:to\b|karo\b)",
                        r"\bemail\s+history\b", r"\bsent\s+emails?\b"]),

    ("screenshot",     [r"screenshot", r"screen\s*shot", r"capture\s*(the)?\s*screen",
                        r"take\s+a?\s*ss", r"snap\s*screen", r"screenshot\s*(folder|directory)",
                        r"latest\s*screenshot", r"active\s*window\s*screenshot",
                        r"screenshot\s*window"]),
    ("battery",        [r"battery", r"charge\s*(level|status|percent)?"]),
    ("system_status",  [r"system\s+(status|health|stats|specs|info)", r"pc\s+(status|health|stats)",
                        r"computer\s+(status|health|stats)", r"how\s+is\s+my\s+(pc|system|computer)",
                        r"hardware\s+(status|stats|info)"]),
    ("restart",        [r"\brestart\b", r"reboot"]),
    ("sleep",          [r"\bsleep\s*(mode)?\b", r"hibernate"]),

    # ── Camera / Webcam vision / Object Recognition ─────────────────────────
    ("camera_preview_stop", [r"(?:close|stop|exit|end|turn\s*off)\s*(?:the|my)?\s*(?:camera|webcam)\s*(?:preview|feed|window)?",
                             r"\bstop\s*(?:live\s*)?camera\b"]),
    ("camera_preview", [r"(?:open|start|show)\s*(?:the|my)?\s*camera(?:\s*(?:preview|feed|window))?\b",
                        r"\blive\s*camera\b", r"\bcamera\s*preview\b",
                        r"(?:start|open|show)\s+(?:real.?time\s+)?object\s+(?:detection|recognition|tracker)"]),
    ("object_detection", [r"\b(?:recognize|recognise|detect|identify|scan)\s+(?:all\s+|the\s+)?objects?\b",
                          r"\bobject\s*(?:detection|recognition|scanner)\b",
                          r"\bwhat\s+objects?\s+(?:are|do\s+you\s+see|is\s+this|are\s+here)\b",
                          r"\bscan\s*(?:the|my)?\s*(?:room|table|desk|camera|surroundings)\b"]),
    ("face_expression", [r"\b(?:check|analyze|analyse|detect|read)\s*(?:my|the)?\s*(?:face|expression|emotion|mood)\b",
                         r"\b(?:how\s+do\s+i\s+look|am\s+i\s+smiling)\b"]),
    ("camera_vision",  [r"look\s+through\s*(?:my|the)?\s*(?:camera|webcam)",
                        r"what\s+(?:am\s+i\s+holding|is\s+in\s+my\s+hand|do\s+you\s+see\s+(?:in|through|around))",
                        r"\b(?:look\s+at\s+me|what\s+do\s+you\s+see)\b",
                        r"(?:what(?:'s| is)\s+(?:in|on)|check|analyze|describe|use)\s*(?:my|the)?\s*(?:camera|webcam)",
                        r"\bcamera\s*vision\b", r"\bwebcam\s*vision\b"]),

    # ── Screen analysis ──────────────────────────────────────────────────────
    ("analyze_screen", [r"what('s| is) on\s*(my|the)?\s*screen", r"analyze.*screen",
                        r"describe.*screen", r"screen.*kya hai", r"read my screen",
                        r"look at\s*(my|the)?\s*screen"]),

    # ── Memory ───────────────────────────────────────────────────────────────
    ("remember",       [r"\bremember\b.*\bthat\b", r"yaad rakh"]),

    # ── Weather ──────────────────────────────────────────────────────────────
    ("weather",        [r"\bweather\b", r"\btemperature\b", r"\bmausam\b",
                        r"how (hot|cold|warm)", r"is it raining"]),

    # ── Reminders ────────────────────────────────────────────────────────────
    ("cancel_reminder",   [r"(?:cancel|delete|remove)\s*(?:the|my)?\s*reminder",
                           r"reminder\s*(?:cancel|delete|remove)"]),
    ("snooze_reminder",   [r"\bsnooze\b", r"postpone\s*(?:the|my)?\s*reminder"]),
    ("complete_reminder", [r"(?:mark|set)\s*(?:the|my)?\s*reminder.*(?:done|complete|completed|finished)",
                           r"(?:complete|finish)\s*(?:the|my)?\s*reminder"]),
    ("clear_reminders",   [r"clear\s*(?:all|completed)?\s*reminders?", r"delete\s*all\s*reminders?"]),
    ("list_reminders",    [r"(?:list|show|my|pending|today's|all)\s*reminders?",
                           r"what are my reminders", r"kya reminders hai"]),
    ("set_reminder",      [r"remind me", r"set\s*(?:a|the)?\s*reminder", r"set\s*(?:a|the)?\s*timer",
                           r"yaad dilana", r"reminder.*set", r"in\s+\d+\s*(?:min|minute|sec|hour)",
                           r"schedule\s*(?:a|the)?\s*reminder", r"alert me"]),

    # ── Summarize (before web_search so "summarize X" doesn't become a search)
    ("summarize",      [r"\bsummarize\b", r"\bsummary\b", r"give me.*(summary|gist|overview)",
                        r"read this article", r"tldr", r"summarise"]),

    # ── Specialised search (BEFORE generic web_search) ───────────────────────
    ("search_news",    [r"\b(latest|breaking|recent|today'?s?)\s+news\b",
                        r"\bnews\s+(about|on|for)\b",
                        r"\bwhat('s| is) happening\b",
                        r"\bnews\b.*\btoday\b"]),
    ("stackoverflow",  [r"\bstackoverflow\b", r"\bhow\s+to\b.*\bin\s+(python|java|c\+\+|js|javascript|react|node)\b",
                        r"\b(error|exception|bug)\b.*\b(fix|solve|resolve)\b",
                        r"\bcode\s+(error|fix|help)\b"]),
    ("wikipedia",      [r"\b(wikipedia|wiki)\b", r"^who\s+(is|was)\s+",
                        r"^what\s+is\s+[A-Z]", r"^tell me about\s+"]),
    ("github_trending",[r"github\s+trending", r"trending\s+(repos?|projects?|on\s+github)",
                        r"popular\s+(repos?|projects?)\s+(on\s+)?github"]),
    ("pypi_info",      [r"\bpypi\b", r"pip\s+(install|info|search)\s+\w+",
                        r"python\s+package\s+\w+"]),

    # ── Browser / Internet (BEFORE open_app!) ────────────────────────────
    ("open_incognito",  [r"incognito", r"private\s*(window|mode|browser|tab)?",
                         r"open.*private", r"secretly\s+open",
                         r"without\s+(history|tracking)", r"private\s+browsing"]),
    ("translate",      [r"translate\s+.+\s+(to|in|into)\s+\w+",
                        r"\btranslate\b", r"translation\s+of"]),
    ("maps",           [r"(open|show|find)\s+(on\s+)?maps?",
                        r"directions?\s+(to|from)",
                        r"how\s+to\s+get\s+to", r"where\s+is\s+\w+"]),
    ("open_downloads", [r"open\s+downloads?(\s+folder)?",
                        r"show\s+downloads?", r"downloads?\s+folder"]),
    ("add_bookmark",   [r"bookmark\s+(this|it|the\s+site|this\s+page)",
                        r"save\s+(this\s+)?(site|page|url|link)",
                        r"remember\s+(this\s+)?(site|url|link|page)"]),
    ("open_bookmark",  [r"open\s+(my\s+)?bookmark",
                        r"go\s+to\s+(my\s+)?bookmark"]),
    ("list_bookmarks", [r"(show|list|my)\s+bookmarks?",
                        r"what\s+are\s+(my\s+)?bookmarks?"]),
    ("delete_bookmark",[r"delete\s+(my\s+)?bookmark", r"remove\s+(my\s+)?bookmark"]),
    ("browser_history",[r"browser\s+history", r"recent\s+sites?",
                        r"go\s+back\s+to\s+(last|previous)\s+site",
                        r"reopen\s+(last|previous)\s+site",
                        r"clear\s+browser\s+history"]),
    ("search_engine",  [r"search\s+(on|using|with|via)\s+\w+",
                        r"(bing|duckduckgo|ddg)\s+search",
                        r"search\s+(images?|news)\s+(for|of|about)"]),
    ("open_site",      [r"open\s+\w+\.(com|org|net|io|in|co)\b",
                        r"go\s+to\s+\w+", r"navigate\s+to",
                        r"open\s+(youtube|google|github|gmail|reddit|twitter|"
                        r"spotify|netflix|amazon|linkedin|instagram|whatsapp|"
                        r"flipkart|x|facebook|stackoverflow|chatgpt|discord|"
                        r"telegram|twitch|leetcode|replit|claude|gemini|perplexity)\b"]),
    ("youtube_play",   [r"(play|search)\s+.*\bon\s+youtube\b",
                        r"\byoutube\b.*(play|search)",
                        r"(play|search)\s+.*\byoutube\b",
                        r"play\s+.+\s+on\s+youtube"]),
    ("web_search",     [r"\bsearch\b\s*(for|about)?\s+\w+",
                        r"\bgoogle\b\s*(for|about)?\s+\w+",
                        r"\blookup\b", r"\blook\s+up\b"]),

    # ── Files (BEFORE open_app — "create a file" != "open an app") ───────────
    ("create_file",    [r"create\s+(a\s+)?file", r"make\s+(a\s+)?file",
                        r"write\s+(a\s+)?(file|code|program|script)",
                        r"new\s+file", r"note\s+banao", r"file\s+banao",
                        r"create\s+.+\.(txt|py|c|cpp|java|js|html|css|json)\b"]),
    ("create_folder",  [r"create\s+(a\s+)?folder", r"make\s+(a\s+)?folder",
                        r"new\s+folder", r"folder\s+banao"]),
    ("read_file",      [r"read\s+(the\s+)?file", r"show\s+(the\s+)?file",
                        r"what('s| is) in\s+(the\s+)?file", r"open\s+and\s+read"]),
    ("open_file",      [r"open\s+(the\s+)?file\s+\w+", r"open\s+\w+\.\w{1,5}\b"]),
    ("find_file",      [r"find\s+(the\s+)?(file|document)", r"search\s+(for\s+)?(file|document)",
                        r"where\s+is\s+(the\s+)?file", r"locate\s+"]),
    ("delete_file",    [r"delete\s+(the\s+)?(file|folder)", r"remove\s+(the\s+)?(file|folder)"]),

    # ── Device ───────────────────────────────────────────────────────────────
    ("bluetooth_on",   [r"bluetooth\s+on", r"turn\s+on\s+bluetooth", r"enable\s+bluetooth"]),
    ("bluetooth_off",  [r"bluetooth\s+off", r"turn\s+off\s+bluetooth", r"disable\s+bluetooth"]),
    ("wifi_on",        [r"wifi\s+on", r"turn\s+on\s+wifi", r"enable\s+wifi"]),
    ("wifi_off",       [r"wifi\s+off", r"turn\s+off\s+wifi", r"disable\s+wifi"]),

    # ── Time / date (instant, no LLM) ────────────────────────────────────────
    ("time",           [r"what\s*(is\s+the\s+)?time", r"kitne\s+baje", r"current\s+time"]),
    ("date",           [r"what('s| is)\s*(the\s+)?date", r"today('s|s)?\s+date", r"aaj.*date"]),

    # ── Apps (LAST — generic catch-all for "open X") ─────────────────────────
    ("close_app",      [r"close\s+\w+", r"kill\s+\w+", r"stop\s+\w+", r"exit\s+\w+",
                        r"quit\s+\w+"]),
    ("open_app",       [r"open\s+\w+", r"launch\s+\w+", r"start\s+\w+"]),

    # ── Chat (greetings, questions, everything else) → Groq ──────────────────
    ("ollama_chat",    [r"\bhello\b", r"\bhi\b", r"\bhey\b", r"\bnamaste\b",
                        r"how are you", r"kaisa hai", r"kaise ho",
                        r"\bjoke\b", r"make me laugh",
                        r"\bthanks\b", r"\bthank you\b",
                        r"\bbye\b", r"\bgoodbye\b",
                        r"tell me", r"explain", r"what is", r"what are",
                        r"who is", r"who are", r"why\b", r"how\b", r"can you",
                        r"mujhe batao", r"bolo", r"samjhao",
                        r"write\s+.*(code|program)", r"help me",
                        r"give me", r"show me", r"teach me"]),

    # ── Adaptive Learning / Self-Update ──────────────────────────────────────
    ("self_update",    [r"update\s*(your|urself|yourself)", r"improve\s*(your|urself|yourself)",
                        r"patch\s*(your|urself|yourself)", r"self.?improv",
                        r"adaptive\s*learning", r"apply\s*(this\s+)?learning",
                        r"fix.*your.*code", r"update.*your.*code",
                        r"improve.*skill", r"enhance.*skill"]),
    ("update_history", [r"update\s*(log|history|report)", r"what.*did.*you.*change",
                        r"show.*update", r"learning.*log", r"change.*log"]),
    ("push_update",    [r"push.*your.*change", r"push.*to.*github",
                        r"publish.*update", r"commit.*and.*push"]),

    # ── Music Queue ───────────────────────────────────────────────────────────
    ("play_music",     [r"^play\s+(?!on\s+youtube).+",
                        r"\bplay\s+(some\s+)?(music|song|track|lofi|jazz|rock|pop|hip\s*hop|classical|bollywood|rap|edm)\b",
                        r"\bplay\s+.+\s+song\b", r"\bbajao\s+.+", r"\bchalao\s+.+"]),
    ("stop_music",     [r"\bstop\s+(the\s+)?music\b", r"\bpause\s+(the\s+)?music\b",
                        r"\bstop\s+(the\s+)?song\b", r"\bband\s+karo\s+(music|song)\b"]),
    ("queue_song",     [r"queue\s+.+", r"add\s+.+\s+to\s+(the\s+)?queue",
                        r"play\s+.+\s+next", r"next\s+play\s+.+",
                        r"line\s+up\s+.+", r"put\s+.+\s+in\s+(the\s+)?queue"]),
    ("skip_song",      [r"\bskip\b", r"next\s+song", r"agla\s+song", r"skip\s+(this|song|track)",
                        r"change\s+(the\s+)?song", r"next\s+track"]),
    ("show_queue",     [r"show\s+(the\s+)?queue", r"what'?s?\s+(in\s+)?(the\s+)?queue",
                        r"what'?s?\s+next", r"upcoming\s+songs", r"playlist",
                        r"show\s+playlist"]),
    ("now_playing",    [r"what'?s?\s+playing", r"what\s+(song|track)\s+is\s+(this|playing)",
                        r"now\s+playing", r"current\s+song", r"abhi\s+(kya|kaunsa)\s+(baj|chal)"]),
    ("clear_queue",    [r"clear\s+(the\s+)?queue", r"empty\s+(the\s+)?queue",
                        r"remove\s+all\s+songs", r"flush\s+(the\s+)?queue"]),
]


def normalize(text: str) -> str:
    """Lowercase, strip, replace Hinglish phrases."""
    text = text.lower().strip()
    for hindi, english in HINGLISH_MAP.items():
        text = text.replace(hindi, english)
    return text


def detect_language(text: str) -> str:
    """Rough language detection."""
    hindi_words = {"karo", "kholo", "band", "badhao", "kam", "batao",
                   "mujhe", "aapka", "yaar", "bhai", "kal", "aj", "aaj",
                   "kaise", "kaisa", "chahiye", "sunao", "dekho"}
    words = set(text.lower().split())
    if words & hindi_words:
        return "hinglish"
    return "en"


def _split_compound(text: str) -> list[str]:
    """Split compound commands on 'and', 'then', 'also', 'aur' (Hinglish)."""
    parts = re.split(r"\b(?:and then|and also|and|then|also|aur|phir)\b", text)
    return [p.strip() for p in parts if p.strip()]


def classify(text: str) -> dict:
    """
    Classify a command and return a structured task plan.
    Supports multi-step compound commands (e.g., "take a screenshot and open notepad").
    Returns: {"intent": str, "plan": list, "language": str}
    """
    lang = detect_language(text)

    # Check for compound commands
    parts = _split_compound(text)
    if len(parts) > 1:
        combined_plan = []
        first_intent = "unknown"
        for part in parts:
            sub_result = _classify_single(part, text)
            if first_intent == "unknown":
                first_intent = sub_result["intent"]
            combined_plan.extend(sub_result["plan"])
        return {"intent": first_intent, "plan": combined_plan, "language": lang, "raw": text}

    return _classify_single(text, text)


def _classify_single(text: str, raw: str) -> dict:
    """Classify a single (non-compound) command."""
    lang   = detect_language(text)
    norm   = normalize(text)
    intent = "unknown"
    plan   = []

    # Match intent patterns
    for intent_name, patterns in INTENT_PATTERNS:
        for pat in patterns:
            if re.search(pat, norm):
                intent = intent_name
                break
        if intent != "unknown":
            break

    # ── Build plan based on intent ───────────────────────────────────────────
    if intent == "open_app":
        app = _extract_app(norm)
        plan = [{"type": "system_command", "action": "open_app", "value": app}]

    elif intent == "close_app":
        app = _extract_app(norm)
        plan = [{"type": "system_command", "action": "close_app", "value": app}]

    elif intent == "volume_up":
        plan = [{"type": "system_command", "action": "volume_up", "value": 10}]

    elif intent == "volume_down":
        plan = [{"type": "system_command", "action": "volume_down", "value": 10}]

    elif intent == "mute":
        plan = [{"type": "system_command", "action": "mute", "value": None}]

    elif intent == "lock_screen":
        plan = [{"type": "system_command", "action": "lock_screen", "value": None}]

    elif intent == "screenshot":
        params = _extract_screenshot_params(norm)
        plan = [{
            "type": "screenshot",
            "action": params["action"],
            "mode": params["mode"],
            "delay": params["delay"],
            "analyze": params["analyze"],
            "folder": params.get("folder")
        }]

    elif intent == "battery":
        plan = [{"type": "system_command", "action": "battery", "value": None}]

    elif intent == "system_status":
        plan = [{"type": "system_command", "action": "status", "value": None}]

    elif intent in ("restart", "sleep"):
        plan = [{"type": "system_command", "action": intent, "value": None}]

    elif intent == "email":
        params = _extract_email_params(norm, raw)
        plan = [{
            "type": "email",
            "action": params["action"],
            "to": params["to"],
            "subject": params["subject"],
            "body": params["body"],
            "attachments": params["attachments"],
        }]

    elif intent == "open_incognito":
        site = re.sub(r"(incognito|private|window|mode|secretly|open|without|history|tracking|browsing)\s*", "", norm).strip() or "google"
        plan = [{"type": "browser", "action": "open_incognito", "value": site}]

    elif intent == "open_site":
        site = _extract_site(norm)
        plan = [{"type": "internet_action", "action": "open_site", "value": site}]

    elif intent == "youtube_play":
        query = _extract_youtube_query(norm)
        plan = [{"type": "internet_action", "action": "youtube_play", "value": query}]

    elif intent == "search_engine":
        _engines = ["google","bing","duckduckgo","ddg","reddit","github","wikipedia",
                    "stackoverflow","images","news","scholar","pypi","npm","amazon","translate"]
        engine = next((e for e in _engines if e in norm), "google")
        query = re.sub(r"search\s*(on|using|with|via|" + "|".join(_engines) + r")\s*(for|about)?\s*", "", norm).strip() or raw
        plan = [{"type": "browser", "action": "search_engine", "value": query, "engine": engine}]

    elif intent == "add_bookmark":
        name_m = re.search(r"(?:as|called|named?)\s+([\w\s]+)$", norm)
        bname = name_m.group(1).strip() if name_m else "my bookmark"
        url_m  = re.search(r"https?://[\S]+", raw)
        burl   = url_m.group(0) if url_m else bname
        plan = [{"type": "browser", "action": "add_bookmark", "name": bname, "value": burl}]

    elif intent == "open_bookmark":
        bname = re.sub(r"(open|go\s+to|my)?\s*bookmark\s*", "", norm).strip() or ""
        plan = [{"type": "browser", "action": "open_bookmark", "value": bname}]

    elif intent == "list_bookmarks":
        plan = [{"type": "browser", "action": "list_bookmarks", "value": None}]

    elif intent == "delete_bookmark":
        bname = re.sub(r"(delete|remove|my)?\s*bookmark\s*", "", norm).strip() or ""
        plan = [{"type": "browser", "action": "delete_bookmark", "value": bname}]

    elif intent == "browser_history":
        if "clear" in norm:
            _bh_action = "clear"
        elif any(w in norm for w in ("reopen", "go back", "last", "previous")):
            _bh_action = "open_last"
        else:
            _bh_action = "show"
        plan = [{"type": "browser", "action": "browser_history", "value": _bh_action}]

    elif intent == "translate":
        lang_m = re.search(r"(to|in|into)\s+([\w]+)$", norm)
        lang = lang_m.group(2).strip() if lang_m else "english"
        text = re.sub(r"translate\s*|\s*(to|in|into)\s+[\w]+$", "", norm).strip() or raw
        plan = [{"type": "browser", "action": "translate", "text": text, "value": lang}]

    elif intent == "maps":
        loc = re.sub(r"(open|show|find|on|maps?|directions?|how|get|where|is)\s*", " ", norm).strip() or raw
        plan = [{"type": "browser", "action": "maps", "value": loc}]

    elif intent == "open_downloads":
        plan = [{"type": "browser", "action": "open_downloads", "value": None}]

    # ── New: Weather ─────────────────────────────────────────────────────────
    elif intent == "weather":
        city = _extract_city(norm)
        plan = [{"type": "weather", "action": "get_weather", "value": city}]

    # ── Reminders ────────────────────────────────────────────────────────────
    elif intent == "set_reminder":
        info = _extract_reminder(norm)
        plan = [{
            "type": "reminder",
            "action": "set",
            "value": info["text"],
            "minutes": info.get("minutes", 5),
            "due": info.get("due"),
            "priority": info.get("priority", "normal"),
            "repeat": info.get("repeat", "none"),
        }]

    elif intent == "list_reminders":
        filter_type = "today" if "today" in norm else ("completed" if "completed" in norm else ("all" if "all" in norm else "pending"))
        plan = [{"type": "reminder", "action": "list", "value": filter_type}]

    elif intent == "cancel_reminder":
        r_id = _extract_reminder_id(norm)
        plan = [{"type": "reminder", "action": "cancel", "id": r_id}]

    elif intent == "snooze_reminder":
        r_id = _extract_reminder_id(norm)
        mins = _extract_snooze_minutes(norm)
        plan = [{"type": "reminder", "action": "snooze", "id": r_id, "minutes": mins}]

    elif intent == "complete_reminder":
        r_id = _extract_reminder_id(norm)
        plan = [{"type": "reminder", "action": "complete", "id": r_id}]

    elif intent == "clear_reminders":
        target = "all" if "all" in norm else "completed"
        plan = [{"type": "reminder", "action": "clear", "value": target}]

    # ── Web search ────────────────────────────────────────────────────────────
    elif intent == "web_search":
        query = _extract_search_query(norm)
        plan = [{"type": "web_search", "action": "search", "value": query}]

    elif intent == "search_news":
        query = re.sub(r"(latest|breaking|recent|today'?s?|news|about|on|for|what|is|happening)\s*", " ", norm).strip() or raw
        plan = [{"type": "web_search", "action": "search_news", "value": query}]

    elif intent == "stackoverflow":
        query = re.sub(r"(stackoverflow|how|to|in|code|error|fix|solve|resolve|bug|exception|help)\s*", " ", norm).strip() or raw
        plan = [{"type": "web_search", "action": "stackoverflow", "value": query}]

    elif intent == "wikipedia":
        query = re.sub(r"(wikipedia|wiki|who|is|was|what|are|tell|me|about)\s*", " ", norm).strip() or raw
        plan = [{"type": "web_search", "action": "wikipedia", "value": query}]

    elif intent == "github_trending":
        lang_m = re.search(r"(python|javascript|js|typescript|rust|go|java|c\+\+|cpp|kotlin|swift|ruby)", norm)
        lang = lang_m.group(1) if lang_m else ""
        plan = [{"type": "web_search", "action": "github_trending", "value": lang}]

    elif intent == "pypi_info":
        pkg = re.sub(r"(pypi|pip|install|info|search|python|package)\s*", " ", norm).strip() or raw
        plan = [{"type": "web_search", "action": "pypi", "value": pkg}]

    elif intent == "summarize":
        topic = re.sub(r"(?:summarize|summarise|summary|give me|tldr|gist|overview|of|the|a)\s*", "", norm).strip()
        plan = [{"type": "web_search", "action": "summarize", "value": topic}]

    # ── New: File operations ─────────────────────────────────────────────────
    elif intent == "create_file":
        fname = _extract_file_name(norm)
        plan = [{"type": "file_operation", "action": "create_file", "value": fname}]

    elif intent == "read_file":
        fname = _extract_file_name(norm)
        plan = [{"type": "file_operation", "action": "read_file", "value": fname}]

    elif intent == "open_file":
        fname = _extract_file_name(norm)
        plan = [{"type": "file_operation", "action": "open_file", "value": fname}]

    elif intent == "find_file":
        fname = _extract_file_name(norm)
        plan = [{"type": "file_operation", "action": "find_file", "value": fname}]

    elif intent == "create_folder":
        fname = _extract_file_name(norm)
        plan = [{"type": "file_operation", "action": "create_folder", "value": fname}]

    elif intent == "delete_file":
        fname = _extract_file_name(norm)
        plan = [{"type": "file_operation", "action": "delete_file", "value": fname,
                 "requires_confirm": True}]

    # ── Camera / Screen analysis ─────────────────────────────────────────────
    elif intent == "camera_preview_stop":
        plan = [{"type": "vision", "action": "camera_preview_stop", "value": None}]

    elif intent == "camera_preview":
        plan = [{"type": "vision", "action": "camera_preview", "value": raw}]

    elif intent == "object_detection":
        plan = [{"type": "vision", "action": "object_detection", "value": raw}]

    elif intent == "face_expression":
        plan = [{"type": "vision", "action": "face_expression", "value": None}]

    elif intent == "camera_vision":
        plan = [{"type": "vision", "action": "camera_vision", "value": raw}]

    elif intent == "analyze_screen":
        plan = [{"type": "vision", "action": "analyze_screen", "value": raw}]

    # ── New: Memory ──────────────────────────────────────────────────────────
    elif intent == "remember":
        fact = _extract_fact(norm)
        plan = [{"type": "memory", "action": "remember", "value": fact}]

    elif intent in ("bluetooth_on", "bluetooth_off"):
        state = "on" if intent == "bluetooth_on" else "off"
        plan = [{"type": "device_control", "action": "bluetooth", "value": state}]

    elif intent in ("wifi_on", "wifi_off"):
        state = "on" if intent == "wifi_on" else "off"
        plan = [{"type": "device_control", "action": "wifi", "value": state}]

    elif intent in ("time", "date"):
        plan = [{"type": "small_talk", "action": intent, "value": None}]

    elif intent == "ollama_chat":
        plan = [{"type": "ollama_chat", "action": "chat", "value": raw}]

    elif intent == "queue_song":
        query = re.sub(
            r"(queue|add|to\s+(the\s+)?queue|play\s+next|next\s+play|line\s+up|put\s+in\s+(the\s+)?queue)\s*",
            "", norm
        ).strip() or raw
        plan = [{"type": "music", "action": "queue_song", "value": query}]

    elif intent == "play_music":
        query = re.sub(
            r"(^play\s+|some\s+|me\s+|please\s+|bajao\s+|chalao\s+)", "", norm
        ).strip() or raw
        plan = [{"type": "music", "action": "play_song", "value": query}]

    elif intent == "stop_music":
        plan = [{"type": "music", "action": "stop_music", "value": None}]

    elif intent == "skip_song":
        plan = [{"type": "music", "action": "skip_song", "value": None}]

    elif intent == "show_queue":
        plan = [{"type": "music", "action": "show_queue", "value": None}]

    elif intent == "now_playing":
        plan = [{"type": "music", "action": "now_playing", "value": None}]

    elif intent == "clear_queue":
        plan = [{"type": "music", "action": "clear_queue", "value": None}]

    else:
        # Unknown → send to Groq
        intent = "ollama_chat"
        plan = [{"type": "ollama_chat", "action": "chat", "value": raw}]

    return {"intent": intent, "plan": plan, "language": lang, "raw": raw}


# ── Extraction helpers ─────────────────────────────────────────────────────────

def _extract_app(text: str) -> str:
    for app_name, app_cmd in APP_MAP.items():
        if app_name in text:
            return app_cmd
    # Extract word after 'open'/'launch'/'start'/'close'
    m = re.search(r"(?:open|launch|start|close|kill|stop)\s+(.+)", text)
    if m:
        return m.group(1).strip()
    return text.strip()


def _extract_site(text: str) -> str:
    for site_name, url in SITE_MAP.items():
        if site_name in text:
            return url
    # Try to find a .com URL
    m = re.search(r"([\w]+\.(?:com|org|net|io|in|co))", text)
    if m:
        return "https://" + m.group(1)
    return text.strip()


def _extract_search_query(text: str) -> str:
    text = re.sub(r"(?:search|google|find|lookup|look up)\s+(?:for\s+)?", "", text).strip()
    text = re.sub(r"on\s+google$", "", text).strip()
    return text or "latest news"


def _extract_youtube_query(text: str) -> str:
    text = re.sub(r"(?:play|search|on|youtube|bajao|chalao)\s*", " ", text)
    return text.strip() or "lofi music"


def _extract_file_name(text: str) -> str:
    text = re.sub(r"(?:open|find|delete|remove|create|make|new|read|show|write)\s+(?:a\s+)?(?:the\s+)?(?:file|folder)?\s*", "", text)
    return text.strip()


def _extract_city(text: str) -> str:
    """Extract city name from weather queries."""
    text = re.sub(r"(?:weather|temperature|mausam|how hot|how cold|is it raining)\s*(?:in|at|of|for)?\s*", "", text).strip()
    text = re.sub(r"(?:what's the|what is the|check|get|show)\s*", "", text).strip()
    return text if text else None


class ReminderInfo(dict):
    """Dictionary that also unpacks as (text, minutes) for backward compatibility."""
    def __iter__(self):
        yield self.get("text", "Reminder")
        yield self.get("minutes", 5)


def _extract_reminder(text: str) -> ReminderInfo:
    """Extract reminder details (text, minutes, due, priority, repeat).
    Returns a ReminderInfo dict that can also be unpacked as (text, minutes).
    """
    try:
        from skills.reminders import parse_natural_reminder_input
        parsed = parse_natural_reminder_input(text)
        info = ReminderInfo(parsed)
        from datetime import datetime
        now = datetime.now()
        due_dt = datetime.fromisoformat(parsed["due"])
        mins = max(1, int((due_dt - now).total_seconds() // 60))
        info["minutes"] = mins
        return info
    except Exception:
        m = re.search(r"in\s+(\d+)\s*(min|minute|minutes|hour|hours|hr|hrs|sec|seconds)", text)
        minutes = 5
        if m:
            num = int(m.group(1))
            unit = m.group(2)
            if "hour" in unit or "hr" in unit:
                minutes = num * 60
            elif "sec" in unit:
                minutes = max(1, num // 60)
            else:
                minutes = num
            text = text[:m.start()].strip()

        text = re.sub(r"(?:remind me|set.*reminder|set.*timer|yaad dilana)\s*(?:to|that)?\s*", "", text).strip()
        return ReminderInfo({"text": text or "Reminder", "minutes": minutes, "priority": "normal", "repeat": "none", "due": None})


def _extract_reminder_id(text: str) -> int | None:
    """Extract reminder ID from user commands like 'cancel reminder 3' or 'complete #2'."""
    m = re.search(r"(?:reminder|id|#)\s*#?\s*(\d+)", text, re.IGNORECASE)
    if m:
        return int(m.group(1))
    m2 = re.search(r"\b(\d+)\b", text)
    if m2:
        return int(m2.group(1))
    return None


def _extract_snooze_minutes(text: str) -> int:
    """Extract snooze duration in minutes from commands like 'snooze for 15 minutes'."""
    m = re.search(r"(?:for|by)?\s*(\d+)\s*(?:min|minute|minutes|m)\b", text, re.IGNORECASE)
    if m:
        return int(m.group(1))
    return 10


def _extract_url(text: str) -> str:
    """Extract a URL from text."""
    m = re.search(r"(https?://\S+)", text)
    if m:
        return m.group(1)
    # Try to find a domain
    m = re.search(r"([\w]+\.(?:com|org|net|io|in|co)\S*)", text)
    if m:
        return "https://" + m.group(1)
    text = re.sub(r"(?:summarize|summary|read this article)\s*", "", text).strip()
    return text


def _extract_fact(text: str) -> str:
    """Extract a fact from 'remember that ...' commands."""
    m = re.search(r"remember\s+that\s+(.+)", text)
    if m:
        return m.group(1).strip()
    m = re.search(r"yaad\s+rakh\s+(.+)", text)
    if m:
        return m.group(1).strip()
    return text.strip()


def _extract_screenshot_params(text: str) -> dict:
    """Extract mode, delay, folder, and target action from screenshot commands."""
    action = "capture"
    folder = None

    m_folder = re.search(r"(?:save|store|keep|put|set)\s+(?:all\s+)?(?:dodo\s+)?screenshots?\s+(?:to|in)\s+[\"']?([^\"'\n]+)[\"']?", text)
    if m_folder:
        action = "set_folder"
        folder = m_folder.group(1).strip()
    elif re.search(r"\b(open|show)\b.*\b(folder|directory)\b", text):
        action = "open_folder"
    elif re.search(r"\b(open|show|view|latest)\b.*\b(screenshot|image)\b", text):
        action = "open_latest"

    mode = "window" if re.search(r"\b(window|active|this app|current app|focused)\b", text) else "fullscreen"
    delay = 0
    m_delay = re.search(r"(?:in|after)\s+(\d+)\s*(?:sec|seconds|s)\b", text)
    if m_delay:
        delay = int(m_delay.group(1))

    analyze = bool(re.search(r"\b(analyze|analyse|explain|read|tell me|what|describe)\b", text))

    return {
        "action": action,
        "mode": mode,
        "delay": delay,
        "analyze": analyze,
        "folder": folder,
    }


def _extract_email_params(norm: str, raw: str) -> dict:
    """Extract recipient, subject, body, and attachments from email commands."""
    action = "send"
    if re.search(r"\b(history|sent emails?|previous emails?|recent emails?)\b", norm):
        return {"action": "history", "to": None, "subject": None, "body": None, "attachments": []}

    # Extract email address
    m_email = re.search(r"\b([a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+)\b", raw)
    to = m_email.group(1).strip() if m_email else ""
    if not to:
        m_to = re.search(r"\b(?:to|ko)\s+([a-zA-Z0-9_.+-]+)\b", raw)
        if m_to:
            to = m_to.group(1).strip()

    # Extract attachments
    attachments = []
    if re.search(r"\b(?:with|attach(?:ing)?|attached)\s+(?:the\s+)?(?:latest\s+)?screenshot\b", norm):
        attachments.append("latest_screenshot")
    else:
        m_att = re.search(r"(?:attach|with\s+(?:file|doc|document)?)\s+[\"']?([^\"'\n,]+)[\"']?", raw, re.IGNORECASE)
        if m_att:
            val = m_att.group(1).strip()
            if val and not any(kw in val.lower() for kw in ("subject", "body", "email", "mail")):
                attachments.append(val)

    # Extract subject
    m_subj = re.search(r"(?:subject|regarding|about)\s+[\"']?([^\"'\n]+)[\"']?", raw, re.IGNORECASE)
    subject = m_subj.group(1).strip() if m_subj else "Message from DODO"

    # Default body
    body = raw

    return {
        "action": action,
        "to": to,
        "subject": subject,
        "body": body,
        "attachments": attachments
    }


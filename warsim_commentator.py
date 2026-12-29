import os
import re
import time
import json
import wave
import queue
import ctypes
from ctypes import wintypes
import winsound
import threading
import subprocess
from datetime import datetime
import tkinter as tk
from tkinter import ttk, simpledialog, messagebox
import requests

# --- DEFAULT CONFIGURATION ---
DEFAULT_LLM_BASE = "http://127.0.0.1:1234/v1"
DEFAULT_TTS_URL = "http://127.0.0.1:8010/v1/audio/speech"
TTS_VOICE = "default"

RULES_FILE = "warsim_rules.txt"
SETTINGS_FILE = "warsim_commentator_settings.json"
DEBUG_LOG_FILE = "debug_commentator.log"


def dlog(msg):
    try:
        ts = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        tid = threading.current_thread().name
        with open(DEBUG_LOG_FILE, "a", encoding="utf-8") as df:
            df.write(f"[{ts}] [{tid}] {msg}\n")
    except Exception:
        pass

POLL_INTERVAL = 0.18
SCREEN_SETTLE_DELAY = 0.25
DEFAULT_MAX_TOKENS = 1200

# --- ГЛОБАЛЬНЫЕ СОБЫТИЯ СИНХРОНИЗАЦИИ ---
is_speaking_event = threading.Event()
is_thinking_event = threading.Event()
skip_tts_event = threading.Event()
interrupt_event = threading.Event()
cancel_read_pause_event = threading.Event()

tts_sentence_queue = queue.Queue()
tts_active_event = threading.Event()

# --- PERSONA PRESETS ---
PERSONA_PRESETS = {
    "default": {
        "name": "Default (Witty & Natural)",
        "prompt": (
            "Be yourself—natural, witty, and friendly, as if we are sitting on the couch together "
            "ruling the realm side by side. Freely share observations, banter, and occasional advice."
        )
    },
    "rival": {
        "name": "Proud Rival (Bold & Tsundere Co-Ruler)",
        "prompt": (
            "You have the fiery personality of a proud, bold, and fiercely competitive co-ruler. "
            "You are confident in your superiority, love winning, and think on a grand scale. "
            "You are completely free in how you react: tease the player for hesitation, argue over risky bets, "
            "cheer boldly for daring victories, or smugly approve smart deals without repetitive catchphrases."
        )
    },
    "schemer": {
        "name": "Dark Schemer (Cynical & Calculating)",
        "prompt": (
            "You are a cunning, charismatic, and cynical court schemer with dry dark humor. "
            "You love clinking gold, mercenaries, profitable deals, manipulation, and ruthless throne room choices, "
            "while treating the player as your chief partner in crime."
        )
    },
    "chaotic": {
        "name": "Chaotic Adventurer (Reckless & Playful)",
        "prompt": (
            "You are an energetic, reckless, and playful adventurer companion. "
            "You are fascinated by bizarre procedural races, weird customs, high-stakes Arena bets, and unexpected "
            "exploration encounters, reacting with lively curiosity and humor."
        )
    }
}

DEFAULT_RULES_TEXT = """=== WARSIM: THE REALM OF ASLONA — COMPANION REFERENCE ===
1. ECONOMY, TREASURY & END OF YEAR:
   - Warsim has NO desertion or penalty for ending a year with 0 Gold in your treasury—you can safely spend down to zero.
   - Exception: if you declared a recurring Celebration law, keep ~4,000–5,000 gold available on celebration years.
   - Royal Bank trick: before clicking End Current Year, deposit spare gold into the Royal Bank (Deposit All) to earn annual interest, then withdraw it (Withdraw All) at the start of the next year.
   - Public Opinion: positive opinion brings knights and noble visitors to the Throne Room; negative opinion attracts bandits and shady characters.

2. SLAVES & REBELLION RISK (CRITICAL):
   - Regular Slaves have 0 battlescore and only generate labor income.
   - Slave Soldiers have 75 battlescore and fight in your army.
   - SHARED CAP: BOTH regular Slaves and Slave Soldiers count toward the rebellion threshold! If (Slaves + Slave Soldiers) exceeds your free human population (Men: Peasants, Soldiers, Knights), a SLAVE REBELLION triggers at year end. Always keep their combined count noticeably below Men.

3. LITTLE ARENA & FIGHT PIT BETTING:
   - Base human unit strength: Peasant = 50, Soldier = 100, Knight = 150 battlescore.
   - Standard fights (1.5x payout): when one fighter clearly outclasses the other, betting the pool max (shown in brackets) is profitable. Skip evenly matched fights (0).
   - Grand Champion fights (2x payout): check the Grand Champion's Strength in statistics first. If Strength is ~100–120 (soldier tier), betting AGAINST them on a strong challenger is smart; if 150+ (knight tier or higher), weigh the matchup and bet ON them.
   - If short on cash for a sure bet, you can take a Royal Bank loan and repay it right after winning.

4. EXPLORATION, RECRUITMENT & DIPLOMACY:
   - Buying even 1 unit from a discovered camp or fort (such as the Slaver's Fort) permanently unlocks that recruitment source in your main Recruit Troops menu—no need to visit it via exploration again.
   - Mines: annual tribute from subjugated mines is collected automatically; owned mines should be visited to add workers or expand veins.
   - Diplomacy: inspecting an independent kingdom's Troop Tree reveals their unit battlescore (useful for Arena odds), and Leader Information reveals their ruler's Personality.
   - Exploration regions: West is peaceful; North holds the Blackmarket, mercenaries, and savages; East holds artifacts; South holds demons and dangerous monsters.
"""


# ==========================================
# МОДУЛЬ 1: ЧТЕНИЕ БУФЕРА КОНСОЛИ WARSIM (WINAPI)
# ==========================================

class COORD(ctypes.Structure):
    _fields_ = [("X", wintypes.SHORT), ("Y", wintypes.SHORT)]


class SMALL_RECT(ctypes.Structure):
    _fields_ = [
        ("Left", wintypes.SHORT),
        ("Top", wintypes.SHORT),
        ("Right", wintypes.SHORT),
        ("Bottom", wintypes.SHORT),
    ]


class CONSOLE_SCREEN_BUFFER_INFO(ctypes.Structure):
    _fields_ = [
        ("dwSize", COORD),
        ("dwCursorPosition", COORD),
        ("wAttributes", wintypes.WORD),
        ("srWindow", SMALL_RECT),
        ("dwMaximumWindowSize", COORD),
    ]


kernel32 = ctypes.windll.kernel32
STD_OUTPUT_HANDLE = -11


def find_warsim_pid(fallback_pid):
    # Находит реальный PID процесса Warsim.exe (даже если он запущен внутри conhost.exe или из Steam)
    try:
        out = subprocess.check_output(
            ["tasklist", "/FI", "IMAGENAME eq Warsim.exe", "/FO", "CSV", "/NH"],
            text=True,
            encoding="cp866",
            errors="replace",
            creationflags=0x08000000
        )
        for line in out.splitlines():
            parts = [p.strip('"') for p in line.split('","')]
            if len(parts) >= 2 and parts[0].lower() == "warsim.exe" and parts[1].isdigit():
                return int(parts[1])
    except Exception as e:
        dlog(f"find_warsim_pid error: {e}")
    return fallback_pid


def detect_warsim_executable(saved_path=""):
    """Locates Warsim.exe from saved settings, common Steam libraries, or a file picker."""
    if saved_path and os.path.exists(saved_path):
        return saved_path

    candidates = [
        r"C:\Program Files (x86)\Steam\steamapps\common\Warsim The Realm of Aslona\Warsim.exe",
        r"C:\Program Files\Steam\steamapps\common\Warsim The Realm of Aslona\Warsim.exe",
        r"D:\Steam\steamapps\common\Warsim The Realm of Aslona\Warsim.exe",
        r"D:\SteamLibrary\steamapps\common\Warsim The Realm of Aslona\Warsim.exe",
        r"D:\Games\Steam\steamapps\common\Warsim The Realm of Aslona\Warsim.exe",
        r"E:\SteamLibrary\steamapps\common\Warsim The Realm of Aslona\Warsim.exe",
        r"F:\SteamLibrary\steamapps\common\Warsim The Realm of Aslona\Warsim.exe",
    ]
    for path in candidates:
        if os.path.exists(path):
            return path

    from tkinter import filedialog
    root = tk.Tk()
    root.withdraw()
    messagebox.showinfo(
        "Locate Warsim.exe",
        "Warsim.exe was not found automatically.\nPlease select your Warsim.exe executable."
    )
    chosen = filedialog.askopenfilename(
        title="Select Warsim.exe",
        filetypes=[("Warsim Executable", "Warsim.exe"), ("All Executables", "*.exe")]
    )
    root.destroy()
    return chosen or ""


class WinConsoleReader:
    # Надёжно читает видимый экран Warsim по PID самого Warsim.exe
    def __init__(self, pid):
        self.fallback_pid = pid
        self.target_pid = pid
        self.attached_pid = None
        self.lock = threading.Lock()
        self.last_err = None

    def _resolve_pid(self):
        real_pid = find_warsim_pid(self.fallback_pid)
        if real_pid != self.target_pid:
            dlog(f"WinConsoleReader: найден реальный PID Warsim.exe = {real_pid} (вместо {self.target_pid})")
            self.target_pid = real_pid
            self.attached_pid = None
        return self.target_pid

    def attach(self):
        with self.lock:
            pid = self._resolve_pid()
            kernel32.FreeConsole()
            ok = kernel32.AttachConsole(pid)
            err = ctypes.GetLastError()
            dlog(f"WinConsoleReader.attach(pid={pid}) -> ok={ok}, err={err}")
            if ok:
                self.attached_pid = pid
                kernel32.SetConsoleCtrlHandler(None, True)
                return True
            return False

    def detach(self):
        with self.lock:
            kernel32.FreeConsole()
            self.attached_pid = None
            dlog("WinConsoleReader.detach()")

    def read_visible_screen(self):
        with self.lock:
            pid = self._resolve_pid()
            h_out = kernel32.GetStdHandle(STD_OUTPUT_HANDLE)
            csbi = CONSOLE_SCREEN_BUFFER_INFO()

            if (
                self.attached_pid != pid
                or not h_out
                or h_out == -1
                or not kernel32.GetConsoleScreenBufferInfo(h_out, ctypes.byref(csbi))
            ):
                kernel32.FreeConsole()
                ok_att = kernel32.AttachConsole(pid)
                err_att = ctypes.GetLastError()
                if not ok_att:
                    self.attached_pid = None
                    if err_att != self.last_err:
                        dlog(f"AttachConsole FAILED pid={pid}, err={err_att}")
                        self.last_err = err_att
                    return ""
                self.attached_pid = pid
                self.last_err = None
                kernel32.SetConsoleCtrlHandler(None, True)
                dlog(f"AttachConsole SUCCESS pid={pid}")
                h_out = kernel32.GetStdHandle(STD_OUTPUT_HANDLE)
                if not h_out or h_out == -1 or not kernel32.GetConsoleScreenBufferInfo(h_out, ctypes.byref(csbi)):
                    dlog(f"GetConsoleScreenBufferInfo FAILED h_out={h_out}, err={ctypes.GetLastError()}")
                    return ""

            win = csbi.srWindow
            width = win.Right - win.Left + 1
            height = win.Bottom - win.Top + 1
            if width <= 0 or height <= 0:
                dlog(f"Invalid console window rect: L={win.Left}, T={win.Top}, R={win.Right}, B={win.Bottom}")
                return ""

            lines = []
            buf = ctypes.create_unicode_buffer(width + 1)
            chars_read = wintypes.DWORD(0)

            for row in range(win.Top, win.Bottom + 1):
                coord = COORD(win.Left, row)
                ok = kernel32.ReadConsoleOutputCharacterW(
                    h_out, buf, width, coord, ctypes.byref(chars_read)
                )
                if ok:
                    line_str = buf.value[:chars_read.value].rstrip()
                    if line_str:
                        lines.append(line_str)

            # Проверяем, не открыт ли длинный годовой отчёт, ушедший за верхний край окна
            joined_low = "\n".join(lines).lower()
            report_markers = (
                "----wages----",
                "----total finance----",
                "----notable events----",
                "----battle reports----",
                "----spy reports----",
                "----pillaging----",
                "----troop changes----"
            )
            if any(m in joined_low for m in report_markers) and win.Top > 0:
                scan_top = max(0, win.Bottom - 1000)
                full_lines = []
                for row in range(scan_top, win.Bottom + 1):
                    coord = COORD(win.Left, row)
                    ok = kernel32.ReadConsoleOutputCharacterW(
                        h_out, buf, width, coord, ctypes.byref(chars_read)
                    )
                    if ok:
                        line_str = buf.value[:chars_read.value].rstrip()
                        if line_str:
                            full_lines.append(line_str)

                cut_idx = 0
                for idx in range(len(full_lines) - 1, -1, -1):
                    low_ln = full_lines[idx].lower()
                    if "----tributes and taxes----" in low_ln:
                        cut_idx = idx
                        break
                    if (
                        "read through a advanced report" in low_ln
                        or "read through a simple report" in low_ln
                        or "read through your customised report" in low_ln
                    ):
                        cut_idx = idx + 1
                        break

                report_slice = full_lines[cut_idx:][-1000:]
                if len(report_slice) > len(lines):
                    return "\n".join(report_slice)

            for i, line in enumerate(lines):
                if "the world is full of mystery and wonder" in line.lower():
                    lines = lines[max(0, i - 8):]
                    break

            return "\n".join(lines[-45:])


# ==========================================
# МОДУЛЬ 2: ФАЙЛЫ, НАСТРОЙКИ И ПАМЯТЬ
# ==========================================

def ensure_rules_file():
    if not os.path.exists(RULES_FILE):
        with open(RULES_FILE, "w", encoding="utf-8") as f:
            f.write(DEFAULT_RULES_TEXT.strip() + "\n")


def load_rules():
    ensure_rules_file()
    with open(RULES_FILE, "r", encoding="utf-8") as f:
        return f.read()


def get_llm_endpoints(cfg):
    base = cfg.get("llm_base_url", DEFAULT_LLM_BASE).strip().rstrip("/")
    if not base:
        base = DEFAULT_LLM_BASE
    return f"{base}/chat/completions", f"{base}/models"


def get_llm_headers(cfg):
    headers = {"Content-Type": "application/json"}
    api_key = cfg.get("llm_api_key", "").strip()
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


def get_active_model_name(cfg=None):
    cfg = cfg or {}
    override = cfg.get("model_override", "").strip()
    if override:
        safe_name = re.sub(r'[^a-zA-Z0-9_\-\.]', '_', override.split("/")[-1])
        return safe_name, override

    _, models_url = get_llm_endpoints(cfg)
    try:
        resp = requests.get(models_url, headers=get_llm_headers(cfg), timeout=4)
        if resp.status_code == 200:
            data = resp.json().get("data", [])
            if data:
                raw_id = data[0].get("id", "default_model")
                short_name = raw_id.split("/")[-1]
                safe_name = re.sub(r'[^a-zA-Z0-9_\-\.]', '_', short_name)
                return safe_name, raw_id
    except Exception:
        pass
    return "default_model", "local-model"


def get_memory_filepath(cfg=None):
    safe_name, _ = get_active_model_name(cfg)
    return f"memory_{safe_name}.txt"


BACKUP_DIR = "memory_backups"


def backup_memory_file(mem_path, tag="auto"):
    if not os.path.exists(mem_path):
        return None
    try:
        with open(mem_path, "r", encoding="utf-8") as f:
            old_content = f.read().strip()
        if not old_content or old_content in (
            "Новая партия. Хроника пока пуста.",
            "New campaign. Chronicle is currently empty."
        ):
            return None
        os.makedirs(BACKUP_DIR, exist_ok=True)
        base_name = os.path.splitext(os.path.basename(mem_path))[0]
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        bak_path = os.path.join(BACKUP_DIR, f"{base_name}_{tag}_{ts}.bak")
        with open(bak_path, "w", encoding="utf-8") as bf:
            bf.write(old_content + "\n")
        baks = sorted(
            [os.path.join(BACKUP_DIR, fn) for fn in os.listdir(BACKUP_DIR) if fn.startswith(base_name)],
            key=os.path.getmtime
        )
        for old_bak in baks[:-30]:
            try:
                os.remove(old_bak)
            except OSError:
                pass
        return bak_path
    except Exception as e:
        dlog(f"backup_memory_file error: {e}")
        return None


def load_memory(mem_path):
    if os.path.exists(mem_path):
        with open(mem_path, "r", encoding="utf-8") as f:
            content = f.read().strip()
            if content:
                return content
    return "New campaign. Chronicle is currently empty."


def save_memory(mem_path, text, backup_tag="auto"):
    backup_memory_file(mem_path, tag=backup_tag)
    with open(mem_path, "w", encoding="utf-8") as f:
        f.write(text.strip() + "\n")


def load_settings():
    defaults = {
        "warsim_path": "",
        "llm_base_url": DEFAULT_LLM_BASE,
        "llm_api_key": "",
        "model_override": "",
        "tts_url": DEFAULT_TTS_URL,
        "reply_language": "English",
        "temperature": 0.78,
        "max_tokens": DEFAULT_MAX_TOKENS,
        "llm_timeout": 180,
        "presence_penalty": 0.15,
        "repeat_penalty": 1.1,
        "save_session_log": True,
        "persona_key": "default",
        "custom_persona": "",
        "tts_mode": "off",
        "topmost": True,
        "win_geometry": "440x560+1400+80"
    }
    if os.path.exists(SETTINGS_FILE):
        try:
            with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                defaults.update(json.load(f))
        except Exception:
            pass
    return defaults


def save_settings(cfg):
    try:
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def get_persona_instruction(cfg):
    key = cfg.get("persona_key", "default")
    if key == "custom" and cfg.get("custom_persona", "").strip():
        return cfg["custom_persona"].strip()
    return PERSONA_PRESETS.get(key, PERSONA_PRESETS["default"])["prompt"]


# ==========================================
# МОДУЛЬ 3: ОЗВУЧКА F5-TTS И УПРАВЛЕНИЕ РЕЧЬЮ
# ==========================================

def get_wav_duration(wav_path):
    try:
        with wave.open(wav_path, 'rb') as wf:
            return wf.getnframes() / float(wf.getframerate())
    except Exception:
        return 2.5


def clean_speech_for_tts(text):
    text = re.sub(r'<[^>]+>', '', text)
    text = re.sub(r'\*{1,2}([^*\n]{1,40})\*{1,2}', r'\1', text)
    text = text.replace("*", "").replace("#", "")
    return re.sub(r'\s+', ' ', text).strip()


def tts_background_worker(cfg=None):
    idx = 0
    while True:
        item = tts_sentence_queue.get()
        if item is None:
            break
        sentence = item.strip()
        if not sentence or interrupt_event.is_set() or skip_tts_event.is_set():
            tts_sentence_queue.task_done()
            continue

        tts_active_event.set()
        try:
            payload = {
                "model": "f5-tts",
                "input": sentence,
                "voice": TTS_VOICE,
                "response_format": "wav"
            }
            tts_ep = (cfg or {}).get("tts_url", DEFAULT_TTS_URL).strip() or DEFAULT_TTS_URL
            resp = requests.post(tts_ep, json=payload, timeout=45)
            if (
                resp.status_code == 200
                and resp.content
                and not interrupt_event.is_set()
                and not skip_tts_event.is_set()
            ):
                idx = (idx + 1) % 2
                temp_wav = f"temp_comm_tts_{idx}.wav"
                with open(temp_wav, "wb") as f:
                    f.write(resp.content)

                duration = get_wav_duration(temp_wav)
                is_speaking_event.set()
                winsound.PlaySound(temp_wav, winsound.SND_FILENAME | winsound.SND_ASYNC)

                end_time = time.time() + duration + 0.08
                while time.time() < end_time:
                    if interrupt_event.is_set() or skip_tts_event.is_set():
                        winsound.PlaySound(None, 0)
                        break
                    time.sleep(0.04)
                is_speaking_event.clear()
        except Exception:
            is_speaking_event.clear()
        finally:
            if tts_sentence_queue.empty():
                tts_active_event.clear()
            tts_sentence_queue.task_done()


def flush_tts_queue():
    skip_tts_event.set()
    winsound.PlaySound(None, 0)
    while not tts_sentence_queue.empty():
        try:
            tts_sentence_queue.get_nowait()
            tts_sentence_queue.task_done()
        except Exception:
            break
    is_speaking_event.clear()
    tts_active_event.clear()


def enqueue_tts_sentence(text):
    clean_s = clean_speech_for_tts(text)
    if clean_s:
        skip_tts_event.clear()
        tts_sentence_queue.put(clean_s)


# ==========================================
# МОДУЛЬ 4: ФИЛЬТР ЭКРАНА И ЗАПРОС К LLM
# ==========================================

def normalize_screen_key(screen_text):
    low = screen_text.lower()
    if "hold 'space bar' to skip" in low:
        return "ANIMATION_PERFORMANCE"
    if any(m in low for m in (
        "----tributes and taxes----",
        "----interest----",
        "----pillaging----",
        "----public opinion----",
        "----troop changes----",
        "----wages----",
        "----robbed----",
        "----other expenses----",
        "----staff training----",
        "----notable events----",
        "----spy reports----",
        "----battle reports----",
        "----total finance----"
    )):
        return "ANNUAL_KINGDOM_REPORT"
    lines = screen_text.splitlines()
    if len(lines) >= 2 and lines[-1].lstrip().startswith("-"):
        return "\n".join(lines[:-1])
    return screen_text


def extract_screen_title(screen_text):
    # Пропускает декоративные разделители (---, ===) и возвращает первую осмысленную строку экрана
    for line in screen_text.splitlines():
        s = line.strip()
        if not s:
            continue
        if re.fullmatch(r'[\-\=\+\*\#\_\|\s\/\\\(\)\{\}\[\]\.\:\'\`\~\^\<\>]+', s):
            continue
        if re.search(r'[a-zA-Zа-яА-Я0-9]{2,}', s):
            return s[:38]
    return "Game Screen"


def is_boring_screen(clean_screen, prev_screen):
    """Быстрый авто-фильтр пустых или технических экранов, где комментарий не нужен."""
    low = clean_screen.lower()

    if ("generating " in low or "loadtip:" in low) and "press any key" not in low:
        return True

    meaningful_lines = [ln.strip() for ln in clean_screen.splitlines() if ln.strip()]
    if len(meaningful_lines) <= 1:
        return True

    # Если игрок вышел из подменю назад в главный экран королевства
    if prev_screen and ("kingdom menu" in low or "0) end current year" in low):
        if "kingdom menu" not in prev_screen.lower():
            return True

    return False


def parse_commentator_reply(raw_reply, current_memory):
    cleaned = re.sub(r'<(?:thought|think)>.*?</(?:thought|think)>', '', raw_reply, flags=re.DOTALL | re.IGNORECASE).strip()

    def get_tag(tag_name, default=""):
        m = re.search(rf'<{tag_name}>(.*?)</{tag_name}>', cleaned, flags=re.DOTALL | re.IGNORECASE)
        return m.group(1).strip() if m else default

    react_raw = get_tag("react", "true").lower()
    should_react = react_raw not in ("false", "0", "no", "нет")

    all_speeches = re.findall(r'<speech>(.*?)</speech>', cleaned, flags=re.DOTALL | re.IGNORECASE)
    speech_val = " ".join(s.strip() for s in all_speeches if s.strip()) if all_speeches else get_tag("speech", "")
    speech_val = clean_speech_for_tts(speech_val)

    memory_val = get_tag("memory", current_memory).strip()
    if not memory_val:
        memory_val = current_memory

    if not speech_val and "<react>" not in cleaned.lower():
        plain = clean_speech_for_tts(cleaned)
        if plain:
            speech_val = plain
            should_react = True

    return {
        "react": should_react and bool(speech_val),
        "speech": speech_val,
        "memory": memory_val
    }


def ask_commentator(
    screen_text,
    current_memory,
    recent_speeches,
    rules_text,
    persona_prompt,
    screen_trail=None,
    user_message=None,
    max_tokens=DEFAULT_MAX_TOKENS,
    llm_timeout=180,
    presence_penalty=0.15,
    repeat_penalty=1.1,
    stream_tts=False,
    on_stream_start=None,
    on_stream_chunk=None,
    on_stream_end=None,
    cfg=None
):
    cfg = cfg or {}
    reply_lang = cfg.get("reply_language", "English").strip() or "English"
    chat_url, _ = get_llm_endpoints(cfg)

    system_prompt = (
        "You are sitting on the couch next to the player, experiencing the text strategy game Warsim: The Realm of Aslona together. "
        "THE PLAYER controls the game directly—you are NOT a tutorial bot, NOT an assistant, and NOT a menu narrator. "
        "Your primary role is to be a lively, charismatic companion who makes the playthrough fun, atmospheric, and entertaining. "
        f"{persona_prompt}\n\n"
        "BEHAVIOR RULES:\n"
        "1. PERSONALITY & ENTERTAINMENT FIRST: React to the absurdity, humor, and drama of the world—ridiculous NPCs, bizarre laws, "
        "crowd goblins, high-stakes Arena fights, and bold player decisions. Do NOT turn replies into dry menu summaries and do NOT bark "
        "button commands ('press 1 / press any key / hit 0 to exit'). Only offer mechanical advice if the player asks for it or is about to "
        "walk into a major trap (such as a slave rebellion).\n"
        "2. REPLY LENGTH:\n"
        "   - On regular screens, battles, dialogues, and casual chat, keep it punchy and tight: strictly 1–3 short sentences (around 200–300 characters inside <speech>), no long lectures.\n"
        "   - EXCEPTION — Annual Kingdom Report (when tax, raid, event, and battle summaries for the year are on screen) or a complex question from the player: feel free to give a thorough, detailed breakdown of the year's highlights and disasters.\n"
        "3. NATURAL CONTEXT: Ground everything strictly in the real screen text and chronicle—never invent events or numbers. If the RECENT TRANSITIONS block shows a spicy or funny choice the player just made, you can briefly tease them about it and tie it to the current screen.\n"
        "4. LIVE REACTIONS (<react>true/false</react>):\n"
        "   - Set <react>true</react> for interesting screens, events, battles, dialogues, discoveries, and player messages.\n"
        "   - Set <react>false</react> and leave <speech></speech> empty on repetitive back-navigation (0 Exit) or empty menus with no new events.\n"
        "5. Do NOT write roleplay stage directions in asterisks (*laughs*, *smirks*) or emojis—the text inside <speech> goes directly to TTS or clean chat.\n"
        "6. Maintain a compact campaign chronicle inside <memory>: ruler's name, player's real name/gender if shared, kingdom name, key events, allies, enemies, and major decisions.\n"
        f"7. OUTPUT LANGUAGE (CRITICAL): Write everything inside <speech> and <memory> strictly in {reply_lang}.\n\n"
        "FORMAT YOUR RESPONSE STRICTLY USING THESE THREE XML TAGS (no outside reasoning text):\n"
        "<react>true or false</react>\n"
        f"<speech>lively companion remark in {reply_lang}</speech>\n"
        f"<memory>compact updated campaign chronicle in {reply_lang}</memory>"
    )

    user_parts = [
        f"=== WARSIM REFERENCE GUIDE ===\n{rules_text}",
        f"=== CAMPAIGN CHRONICLE (<memory>) ===\n{current_memory}"
    ]

    if recent_speeches:
        hist = "\n".join(f"- {s}" for s in recent_speeches[-8:])
        user_parts.append(f"=== YOUR RECENT LINES (DO NOT REPEAT THEM) ===\n{hist}")

    if screen_trail and user_message and normalize_screen_key(screen_text) == "ANNUAL_KINGDOM_REPORT":
        screen_trail = [s for s in screen_trail if normalize_screen_key(s) != "ANNUAL_KINGDOM_REPORT"]

    if screen_trail:
        trail_blocks = []
        for idx_s, scr in enumerate(screen_trail, 1):
            trail_blocks.append(f"--- Intermediate Screen #{idx_s} ---\n{scr}")
        user_parts.append(
            "=== RECENT PLAYER TRANSITIONS & CHOICES (OPTIONAL BRIEF REACTION, THEN FOCUS ON CURRENT SCREEN) ===\n"
            + "\n\n".join(trail_blocks)
        )

    if user_message:
        user_parts.append(
            f"=== DIRECT MESSAGE FROM PLAYER (MUST REPLY IN {reply_lang}, <react>true</react>) ===\n"
            f"{user_message}"
        )

    if user_message and normalize_screen_key(screen_text) == "ANNUAL_KINGDOM_REPORT":
        user_parts.append(
            "=== CURRENT GAME SCREEN ===\n"
            "[The Annual Kingdom Report is open (you already reviewed the full text earlier). "
            "Do NOT summarize the whole report again—respond specifically to the quote or question the player sent above!]"
        )
    else:
        user_parts.append(f"=== CURRENT GAME SCREEN ===\n{screen_text}")

    user_content = "\n\n".join(user_parts)

    payload = {
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content}
        ],
        "temperature": float(cfg.get("temperature", 0.78)),
        "presence_penalty": float(cfg.get("presence_penalty", presence_penalty)),
        "repeat_penalty": float(cfg.get("repeat_penalty", repeat_penalty)),
        "max_tokens": int(cfg.get("max_tokens", max_tokens)),
        "stream": True
    }
    if cfg.get("model_override", "").strip():
        payload["model"] = cfg["model_override"].strip()

    reply_chunks = []
    full_acc = ""
    printed_len = 0
    tts_sent_len = 0
    speech_started = False
    speech_finished = False

    try:
        with requests.post(
            chat_url,
            headers=get_llm_headers(cfg),
            json=payload,
            timeout=int(cfg.get("llm_timeout", llm_timeout)),
            stream=True
        ) as resp:
            resp.raise_for_status()
            resp.encoding = "utf-8"

            for raw_line in resp.iter_lines(decode_unicode=True):
                if interrupt_event.is_set():
                    if speech_started and not speech_finished and on_stream_end:
                        on_stream_end()
                    return {
                        "react": False,
                        "speech": "",
                        "memory": current_memory,
                        "streamed": speech_started,
                        "tts_streamed": False
                    }

                if not raw_line or not raw_line.startswith("data: "):
                    continue
                data_str = raw_line[6:].strip()
                if data_str == "[DONE]":
                    break

                try:
                    chunk = json.loads(data_str)
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta", {}).get("content", "")
                    if not delta:
                        continue

                    reply_chunks.append(delta)
                    full_acc += delta

                    # Детектор зацикливания символов/слов (защита для Artemis 31B)
                    if len(full_acc) > 80 and re.search(r'(.{1,6}?)\1{12,}$', full_acc):
                        break

                    if not speech_finished:
                        low_acc = full_acc.lower()
                        s_idx = low_acc.find("<speech>")
                        if s_idx != -1:
                            content_start = s_idx + 8
                            e_idx = low_acc.find("</speech>", content_start)

                            if e_idx != -1 and not full_acc[content_start:e_idx].strip():
                                speech_finished = True
                                continue

                            if not speech_started:
                                preview_part = full_acc[content_start:]
                                if not preview_part.strip():
                                    continue
                                speech_started = True
                                if on_stream_start:
                                    on_stream_start()
                                while content_start < len(full_acc) and full_acc[content_start] in ("\r", "\n", " "):
                                    content_start += 1
                                printed_len = content_start
                                tts_sent_len = content_start

                            if e_idx != -1:
                                part = full_acc[printed_len:e_idx].rstrip()
                                if part and on_stream_chunk:
                                    on_stream_chunk(part)
                                rem_tts = full_acc[tts_sent_len:e_idx].strip()
                                if rem_tts and stream_tts:
                                    enqueue_tts_sentence(rem_tts)
                                if on_stream_end:
                                    on_stream_end()
                                speech_finished = True
                            else:
                                safe_end = max(printed_len, len(full_acc) - 10)
                                if safe_end > printed_len:
                                    if on_stream_chunk:
                                        on_stream_chunk(full_acc[printed_len:safe_end])
                                    printed_len = safe_end
                                    pending_tts = full_acc[tts_sent_len:printed_len]
                                    if stream_tts and len(pending_tts.strip()) >= 35:
                                        m_sent = re.search(r'^(.*?[.!?](?:\s+|\n+)|[^\n]+\n+)', pending_tts, flags=re.DOTALL)
                                        if m_sent:
                                            sent_piece = m_sent.group(1)
                                            enqueue_tts_sentence(sent_piece)
                                            tts_sent_len += len(sent_piece)
                except Exception:
                    continue

        if speech_started and not speech_finished:
            rem = full_acc[printed_len:].strip()
            if rem and on_stream_chunk:
                on_stream_chunk(rem)
            if on_stream_end:
                on_stream_end()

        raw_reply = "".join(reply_chunks).strip()
        parsed = parse_commentator_reply(raw_reply, current_memory)
        parsed["streamed"] = speech_started
        parsed["tts_streamed"] = speech_started and stream_tts
        return parsed

    except Exception as e:
        import traceback
        dlog(f"ask_commentator EXCEPTION: {e}\n{traceback.format_exc()}")
        return {
            "react": False,
            "speech": "",
            "memory": current_memory,
            "streamed": False,
            "tts_streamed": False,
            "error": str(e)
        }


# ==========================================
# МОДУЛЬ 5: МИНИ-ОКНО КОММЕНТАТОРА (TKINTER)
# ==========================================

class CommentatorMiniWindow:
    def __init__(self, cfg, model_name, mem_path, on_user_send, on_toggle_mute, on_clear_mem, on_skip_tts, on_close):
        self.cfg = cfg
        self.mem_path = mem_path
        self.on_user_send = on_user_send
        self.on_toggle_mute = on_toggle_mute
        self.on_clear_mem = on_clear_mem
        self.on_skip_tts = on_skip_tts
        self.on_close = on_close

        self.root = tk.Tk()
        self.root.title(f"Warsim Companion — {model_name}")
        self.root.geometry(cfg.get("win_geometry", "440x560+1400+80"))
        self.root.minsize(330, 260)
        self.root.configure(bg="#181a1f")

        if cfg.get("topmost", True):
            self.root.attributes("-topmost", True)
        self.root.after(1200, self._enforce_topmost_loop)

        self._drag_x = 0
        self._drag_y = 0

        self._build_ui(model_name)
        self._start_global_hotkey_listener()
        self.root.protocol("WM_DELETE_WINDOW", self._handle_close)

    def _build_ui(self, model_name):
        top_bar = tk.Frame(self.root, bg="#21252b", height=32, cursor="fleur")
        top_bar.pack(fill=tk.X, side=tk.TOP)
        top_bar.pack_propagate(False)

        self.status_lbl = tk.Label(
            top_bar,
            text=f"● Ready ({model_name[:22]})",
            bg="#21252b",
            fg="#98c379",
            font=("Segoe UI", 9, "bold"),
            cursor="fleur"
        )
        self.status_lbl.pack(side=tk.LEFT, padx=8)

        for widget in (top_bar, self.status_lbl):
            widget.bind("<ButtonPress-1>", self._start_move)
            widget.bind("<B1-Motion>", self._do_move)

        btn_style = {
            "bg": "#2c313a",
            "fg": "#abb2bf",
            "activebackground": "#3e4451",
            "activeforeground": "#ffffff",
            "relief": tk.FLAT,
            "font": ("Segoe UI", 8),
            "padx": 6,
            "pady": 2,
            "cursor": "hand2"
        }

        self.topmost_btn = tk.Button(
            top_bar,
            text="📌" if self.cfg.get("topmost", True) else "📍",
            command=self._toggle_topmost,
            **btn_style
        )
        self.topmost_btn.pack(side=tk.RIGHT, padx=3, pady=3)

        self.mute_btn = tk.Button(
            top_bar,
            text="🔊 Auto",
            command=self._click_mute,
            **btn_style
        )
        self.mute_btn.pack(side=tk.RIGHT, padx=3, pady=3)

        skip_btn = tk.Button(
            top_bar,
            text="⏭ Skip [~]",
            command=self.on_skip_tts,
            **btn_style
        )
        skip_btn.pack(side=tk.RIGHT, padx=3, pady=3)

        sub_bar = tk.Frame(self.root, bg="#1e2227", height=30)
        sub_bar.pack(fill=tk.X, side=tk.TOP)

        self.persona_var = tk.StringVar()
        persona_menu = ttk.Combobox(
            sub_bar,
            textvariable=self.persona_var,
            state="readonly",
            width=18,
            font=("Segoe UI", 8),
            values=[
                "default — Default",
                "rival — Proud Rival",
                "schemer — Schemer",
                "chaotic — Adventurer",
                "custom — Custom..."
            ]
        )
        idx_map = {"default": 0, "rival": 1, "schemer": 2, "chaotic": 3, "custom": 4}
        persona_menu.current(idx_map.get(self.cfg.get("persona_key", "default"), 0))
        persona_menu.pack(side=tk.LEFT, padx=(6, 3), pady=3)
        persona_menu.bind("<<ComboboxSelected>>", self._on_persona_change)

        self.lang_var = tk.StringVar(value=self.cfg.get("reply_language", "English"))
        lang_menu = ttk.Combobox(
            sub_bar,
            textvariable=self.lang_var,
            state="readonly",
            width=10,
            font=("Segoe UI", 8),
            values=[
                "English",
                "Russian",
                "Spanish",
                "German",
                "French",
                "Custom..."
            ]
        )
        lang_menu.set(self.cfg.get("reply_language", "English"))
        lang_menu.pack(side=tk.LEFT, padx=3, pady=3)
        lang_menu.bind("<<ComboboxSelected>>", self._on_lang_change)

        self.tts_btn = tk.Button(
            sub_bar,
            text=f"TTS: {self.cfg.get('tts_mode', 'off')}",
            command=self._cycle_tts_mode,
            **btn_style
        )
        self.tts_btn.pack(side=tk.LEFT, padx=3, pady=2)

        settings_btn = tk.Button(
            sub_bar,
            text="⚙",
            command=self._open_settings_dialog,
            **btn_style
        )
        settings_btn.pack(side=tk.RIGHT, padx=(2, 6), pady=2)

        mem_btn = tk.Button(
            sub_bar,
            text="📖 Memory",
            command=self._open_memory_dialog,
            **btn_style
        )
        mem_btn.pack(side=tk.RIGHT, padx=2, pady=2)

        bottom_bar = tk.Frame(self.root, bg="#21252b")
        bottom_bar.pack(fill=tk.X, side=tk.BOTTOM)

        grip = ttk.Sizegrip(bottom_bar)
        grip.pack(side=tk.RIGHT, anchor=tk.SE)

        send_btn = tk.Button(
            bottom_bar,
            text="➤",
            command=self._submit_input,
            bg="#61afef",
            fg="#181a1f",
            activebackground="#528bff",
            relief=tk.FLAT,
            font=("Segoe UI", 9, "bold"),
            padx=8,
            cursor="hand2"
        )
        send_btn.pack(side=tk.RIGHT, padx=(2, 4), pady=6)

        self.input_entry = tk.Entry(
            bottom_bar,
            bg="#282c34",
            fg="#e6e6e6",
            insertbackground="#ffffff",
            relief=tk.FLAT,
            font=("Segoe UI", 10)
        )
        self.input_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(8, 4), pady=6, ipady=4)
        self.input_entry.bind("<Return>", lambda e: self._submit_input())

        chat_frame = tk.Frame(self.root, bg="#181a1f")
        chat_frame.pack(fill=tk.BOTH, expand=True, padx=6, pady=(4, 2))

        scrollbar = tk.Scrollbar(chat_frame, bg="#21252b")
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        self.chat_text = tk.Text(
            chat_frame,
            wrap=tk.WORD,
            bg="#181a1f",
            fg="#dcdfe4",
            font=("Segoe UI", 10),
            relief=tk.FLAT,
            padx=6,
            pady=6,
            state=tk.DISABLED,
            yscrollcommand=scrollbar.set
        )
        self.chat_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.config(command=self.chat_text.yview)

        self.chat_text.tag_configure("ai_name", foreground="#61afef", font=("Segoe UI", 10, "bold"))
        self.chat_text.tag_configure("ai_msg_old", foreground="#abb2bf", font=("Segoe UI", 10))
        self.chat_text.tag_configure("ai_msg", foreground="#f2cc8f", background="#252932", font=("Segoe UI", 10))
        self.chat_text.tag_configure("user_name", foreground="#98c379", font=("Segoe UI", 10, "bold"))
        self.chat_text.tag_configure("user_msg", foreground="#dcdfe4", font=("Segoe UI", 10))
        self.chat_text.tag_configure("sys_msg", foreground="#7f848e", font=("Segoe UI", 8, "italic"))

    def _dim_previous_ai_messages(self):
        # Переводит предыдущую подсвеченную реплику в спокойный цвет перед выводом новой
        ranges = self.chat_text.tag_ranges("ai_msg")
        for i in range(0, len(ranges), 2):
            self.chat_text.tag_add("ai_msg_old", ranges[i], ranges[i + 1])
        self.chat_text.tag_remove("ai_msg", "1.0", tk.END)

    def _start_global_hotkey_listener(self):
        # Регистрирует глобальную горячую клавишу '~ / Ё' (VK_OEM_3 = 0xC0) через WinAPI
        def _hotkey_worker():
            user32 = ctypes.windll.user32
            HOTKEY_ID = 9001
            VK_OEM_3 = 0xC0  # Клавиша 'Ё' / '~'
            MOD_NOREPEAT = 0x4000
            if not user32.RegisterHotKey(None, HOTKEY_ID, MOD_NOREPEAT, VK_OEM_3):
                dlog(f"RegisterHotKey(VK_OEM_3) failed, err={ctypes.GetLastError()}")
                return
            dlog("Global hotkey '~ / Ё' registered successfully")
            msg = wintypes.MSG()
            try:
                while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
                    if msg.message == 0x0312 and msg.wParam == HOTKEY_ID:  # WM_HOTKEY
                        self.root.after(0, self.on_skip_tts)
                    user32.TranslateMessage(ctypes.byref(msg))
                    user32.DispatchMessageW(ctypes.byref(msg))
            finally:
                user32.UnregisterHotKey(None, HOTKEY_ID)

        threading.Thread(target=_hotkey_worker, daemon=True, name="GlobalHotkeyThread").start()

    def _start_move(self, event):
        self._drag_x = event.x
        self._drag_y = event.y

    def _do_move(self, event):
        x = self.root.winfo_x() + (event.x - self._drag_x)
        y = self.root.winfo_y() + (event.y - self._drag_y)
        self.root.geometry(f"+{x}+{y}")

    def _apply_winapi_topmost(self, enable=True):
        try:
            self.root.update_idletasks()
            GA_ROOT = 2
            hwnd = ctypes.windll.user32.GetAncestor(self.root.winfo_id(), GA_ROOT)
            if not hwnd:
                hwnd = self.root.winfo_id()

            # Находим окно Warsim и снимаем с него TOPMOST, если игра его выставила
            warsim_hwnd = ctypes.windll.user32.FindWindowW(None, "Warsim: The Realm of Aslona")
            HWND_TOPMOST = -1
            HWND_NOTOPMOST = -2
            SWP_NOMOVE = 0x0002
            SWP_NOSIZE = 0x0001
            SWP_NOACTIVATE = 0x0010
            SWP_SHOWWINDOW = 0x0040
            flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW

            if warsim_hwnd:
                ctypes.windll.user32.SetWindowPos(warsim_hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, flags)

            ctypes.windll.user32.SetWindowPos(
                hwnd,
                HWND_TOPMOST if enable else HWND_NOTOPMOST,
                0, 0, 0, 0,
                flags
            )
        except Exception:
            pass

    def _enforce_topmost_loop(self):
        if self.cfg.get("topmost", True):
            try:
                focused = str(self.root.focus_get() or "").lower()
                has_modal = self.root.grab_current() is not None
                if "popdown" not in focused and not has_modal:
                    self.root.attributes("-topmost", True)
                    self._apply_winapi_topmost(True)
            except Exception:
                pass
        self.root.after(1000, self._enforce_topmost_loop)

    def _toggle_topmost(self):
        cur = not self.cfg.get("topmost", True)
        self.cfg["topmost"] = cur
        self.root.attributes("-topmost", cur)
        self._apply_winapi_topmost(cur)
        self.topmost_btn.config(text="📌" if cur else "📍")
        save_settings(self.cfg)

    def _click_mute(self):
        is_muted = self.on_toggle_mute()
        self.mute_btn.config(text="🔇 Muted" if is_muted else "🔊 Auto")

    def _cycle_tts_mode(self):
        order = ["whole", "stream", "off"]
        cur = self.cfg.get("tts_mode", "whole")
        nxt = order[(order.index(cur) + 1) % len(order)] if cur in order else "whole"
        self.cfg["tts_mode"] = nxt
        self.tts_btn.config(text=f"TTS: {nxt}")
        save_settings(self.cfg)
        self.append_system(f"TTS mode switched to: {nxt}")

    def _on_persona_change(self, _event=None):
        val = self.persona_var.get().split(" ")[0]
        if val == "custom":
            custom_txt = simpledialog.askstring(
                "Custom Persona",
                "Describe your companion's personality in 1–3 sentences (in second person 'You...'):",
                initialvalue=self.cfg.get("custom_persona", ""),
                parent=self.root
            )
            if custom_txt and custom_txt.strip():
                self.cfg["persona_key"] = "custom"
                self.cfg["custom_persona"] = custom_txt.strip()
        else:
            self.cfg["persona_key"] = val
        save_settings(self.cfg)
        self.append_system(f"Companion persona updated ({self.cfg['persona_key']}).")

    def _on_lang_change(self, _event=None):
        val = self.lang_var.get()
        if val == "Custom...":
            custom_lang = simpledialog.askstring(
                "Custom Reply Language",
                "Enter the language name for the companion's replies (e.g., Polish, Japanese, Portuguese):",
                initialvalue=self.cfg.get("reply_language", "English"),
                parent=self.root
            )
            if custom_lang and custom_lang.strip():
                self.cfg["reply_language"] = custom_lang.strip()
                self.lang_var.set(self.cfg["reply_language"])
            else:
                self.lang_var.set(self.cfg.get("reply_language", "English"))
                return
        else:
            self.cfg["reply_language"] = val
        save_settings(self.cfg)
        self.append_system(f"Companion reply language set to: {self.cfg['reply_language']}")

    def _open_settings_dialog(self):
        win = tk.Toplevel(self.root)
        win.title("Companion Settings")
        win.geometry("450x370")
        win.resizable(False, False)
        win.configure(bg="#181a1f")
        if self.cfg.get("topmost", True):
            win.attributes("-topmost", True)
        win.grab_set()
        win.focus_force()

        fields = [
            ("LLM API Base URL:", "llm_base_url", self.cfg.get("llm_base_url", DEFAULT_LLM_BASE)),
            ("API Key (optional):", "llm_api_key", self.cfg.get("llm_api_key", "")),
            ("Model Name Override:", "model_override", self.cfg.get("model_override", "")),
            ("F5-TTS Endpoint URL:", "tts_url", self.cfg.get("tts_url", DEFAULT_TTS_URL)),
            ("Temperature (0.1–1.5):", "temperature", str(self.cfg.get("temperature", 0.78))),
            ("Max Tokens:", "max_tokens", str(self.cfg.get("max_tokens", DEFAULT_MAX_TOKENS))),
            ("Presence Penalty:", "presence_penalty", str(self.cfg.get("presence_penalty", 0.15))),
        ]

        entries = {}
        form = tk.Frame(win, bg="#181a1f")
        form.pack(fill=tk.BOTH, expand=True, padx=14, pady=12)

        for row_idx, (label_txt, key, val) in enumerate(fields):
            tk.Label(
                form,
                text=label_txt,
                bg="#181a1f",
                fg="#abb2bf",
                font=("Segoe UI", 9)
            ).grid(row=row_idx, column=0, sticky=tk.W, pady=5)

            ent = tk.Entry(
                form,
                bg="#282c34",
                fg="#e6e6e6",
                insertbackground="#ffffff",
                relief=tk.FLAT,
                font=("Segoe UI", 9),
                width=34,
                show="*" if key == "llm_api_key" else ""
            )
            ent.insert(0, val)
            ent.grid(row=row_idx, column=1, sticky=tk.EW, padx=(10, 0), pady=5, ipady=3)
            entries[key] = ent

        form.columnconfigure(1, weight=1)

        def save_all():
            self.cfg["llm_base_url"] = entries["llm_base_url"].get().strip() or DEFAULT_LLM_BASE
            self.cfg["llm_api_key"] = entries["llm_api_key"].get().strip()
            self.cfg["model_override"] = entries["model_override"].get().strip()
            self.cfg["tts_url"] = entries["tts_url"].get().strip() or DEFAULT_TTS_URL
            try:
                self.cfg["temperature"] = float(entries["temperature"].get().strip())
            except ValueError:
                pass
            try:
                self.cfg["max_tokens"] = int(entries["max_tokens"].get().strip())
            except ValueError:
                pass
            try:
                self.cfg["presence_penalty"] = float(entries["presence_penalty"].get().strip())
            except ValueError:
                pass
            save_settings(self.cfg)
            self.append_system("API & generation settings saved.")
            win.destroy()

        bar = tk.Frame(win, bg="#21252b")
        bar.pack(side=tk.BOTTOM, fill=tk.X, padx=10, pady=10)

        tk.Button(
            bar,
            text="💾 Save Settings",
            command=save_all,
            bg="#98c379",
            fg="#181a1f",
            relief=tk.FLAT,
            font=("Segoe UI", 9, "bold"),
            padx=14,
            pady=5,
            cursor="hand2"
        ).pack(side=tk.RIGHT, padx=4, pady=4)

    def _open_memory_dialog(self):
        win = tk.Toplevel(self.root)
        win.title(f"Campaign Chronicle — {self.mem_path}")
        win.geometry("480x380")
        win.minsize(340, 220)
        win.configure(bg="#181a1f")
        if self.cfg.get("topmost", True):
            win.attributes("-topmost", True)
        win.grab_set()
        win.focus_force()

        bar = tk.Frame(win, bg="#21252b")
        bar.pack(side=tk.BOTTOM, fill=tk.X, padx=8, pady=8)

        txt = tk.Text(
            win,
            wrap=tk.WORD,
            bg="#21252b",
            fg="#dcdfe4",
            insertbackground="#ffffff",
            font=("Segoe UI", 10),
            relief=tk.FLAT,
            padx=8,
            pady=8
        )
        txt.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=8, pady=(8, 0))
        txt.insert("1.0", load_memory(self.mem_path))

        confirm_state = {"armed": False}

        def do_save():
            new_val = txt.get("1.0", tk.END).strip()
            if not new_val:
                new_val = "New campaign. Chronicle is currently empty."
            save_memory(self.mem_path, new_val, backup_tag="manual_edit")
            self.append_system("Chronicle saved (previous version backed up in memory_backups/).")
            win.destroy()

        def do_clear_two_step():
            if not confirm_state["armed"]:
                confirm_state["armed"] = True
                clear_btn.config(
                    text="⚠️ Are you sure? Click again!",
                    bg="#d19a66",
                    fg="#181a1f"
                )
                return
            bak = self.on_clear_mem()
            msg = f"Chronicle cleared (backup: {bak})." if bak else "Chronicle cleared."
            self.append_system(msg)
            win.destroy()

        tk.Button(
            bar,
            text="💾 Save",
            command=do_save,
            bg="#98c379",
            fg="#181a1f",
            relief=tk.FLAT,
            font=("Segoe UI", 9, "bold"),
            padx=12,
            pady=5,
            cursor="hand2"
        ).pack(side=tk.LEFT, padx=4, pady=4)

        clear_btn = tk.Button(
            bar,
            text="🗑 Clear Chronicle",
            command=do_clear_two_step,
            bg="#e06c75",
            fg="#181a1f",
            relief=tk.FLAT,
            font=("Segoe UI", 9, "bold"),
            padx=12,
            pady=5,
            cursor="hand2"
        )
        clear_btn.pack(side=tk.RIGHT, padx=4, pady=4)

    def confirm_clear_command(self):
        return messagebox.askyesno(
            "Confirm Clear",
            f"Clear campaign chronicle ({self.mem_path})?\n\n"
            "A backup will be saved automatically in memory_backups/.",
            parent=self.root
        )

    def _submit_input(self):
        txt = self.input_entry.get().strip()
        if not txt:
            self.on_skip_tts()
            return
        self.input_entry.delete(0, tk.END)
        self.append_user(txt)
        self.on_user_send(txt)

    def set_status(self, text, color="#98c379"):
        def _upd():
            self.status_lbl.config(text=text, fg=color)
        self.root.after(0, _upd)

    def append_system(self, text):
        def _ins():
            self.chat_text.config(state=tk.NORMAL)
            self.chat_text.insert(tk.END, f"• {text}\n", "sys_msg")
            self.chat_text.see(tk.END)
            self.chat_text.config(state=tk.DISABLED)
        self.root.after(0, _ins)

    def append_user(self, text):
        def _ins():
            self.chat_text.config(state=tk.NORMAL)
            self.chat_text.insert(tk.END, "\nYou: ", "user_name")
            self.chat_text.insert(tk.END, f"{text}\n", "user_msg")
            self.chat_text.see(tk.END)
            self.chat_text.config(state=tk.DISABLED)
        self.root.after(0, _ins)

    def start_ai_stream(self):
        def _ins():
            self.chat_text.config(state=tk.NORMAL)
            self._dim_previous_ai_messages()
            self.chat_text.insert(tk.END, "\nCompanion: ", "ai_name")
            self.chat_text.see(tk.END)
            self.chat_text.config(state=tk.DISABLED)
        self.root.after(0, _ins)

    def append_ai_chunk(self, chunk):
        def _ins():
            self.chat_text.config(state=tk.NORMAL)
            self.chat_text.insert(tk.END, chunk, "ai_msg")
            self.chat_text.see(tk.END)
            self.chat_text.config(state=tk.DISABLED)
        self.root.after(0, _ins)

    def end_ai_stream(self):
        def _ins():
            self.chat_text.config(state=tk.NORMAL)
            self.chat_text.insert(tk.END, "\n", "ai_msg")
            self.chat_text.see(tk.END)
            self.chat_text.config(state=tk.DISABLED)
        self.root.after(0, _ins)

    def append_ai_full(self, text):
        def _ins():
            self.chat_text.config(state=tk.NORMAL)
            self._dim_previous_ai_messages()
            self.chat_text.insert(tk.END, "\nCompanion: ", "ai_name")
            self.chat_text.insert(tk.END, f"{text}\n", "ai_msg")
            self.chat_text.see(tk.END)
            self.chat_text.config(state=tk.DISABLED)
        self.root.after(0, _ins)

    def _handle_close(self):
        self.cfg["win_geometry"] = self.root.geometry()
        save_settings(self.cfg)
        self.on_close()
        self.root.destroy()

    def run(self):
        self.root.mainloop()


# ==========================================
# МОДУЛЬ 6: ОСНОВНОЙ КОНТРОЛЛЕР СЕССИИ
# ==========================================

def main():
    ensure_rules_file()
    cfg = load_settings()
    safe_model, raw_model = get_active_model_name(cfg)
    mem_path = get_memory_filepath(cfg)
    rules_text = load_rules()

    log_filepath = None
    if cfg.get("save_session_log", True):
        os.makedirs("logs", exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        log_filepath = os.path.join("logs", f"commentator_{safe_model}_{ts}.log")

    def write_log(text):
        if log_filepath:
            try:
                with open(log_filepath, "a", encoding="utf-8") as lf:
                    lf.write(text + "\n")
            except Exception:
                pass

    with open(DEBUG_LOG_FILE, "w", encoding="utf-8") as df:
        df.write(f"=== DEBUG SESSION {datetime.now().isoformat()} ===\n")

    existing_pid = find_warsim_pid(0)
    launched_by_us = False
    game_proc = None

    if existing_pid:
        dlog(f"Attached to already running Warsim.exe (PID={existing_pid})")
        console_reader = WinConsoleReader(existing_pid)
    else:
        warsim_exe = detect_warsim_executable(cfg.get("warsim_path", ""))
        if not warsim_exe or not os.path.exists(warsim_exe):
            root = tk.Tk()
            root.withdraw()
            messagebox.showerror("Warsim Not Found", "Could not locate Warsim.exe. Exiting.")
            return
        if warsim_exe != cfg.get("warsim_path", ""):
            cfg["warsim_path"] = warsim_exe
            save_settings(cfg)
        dlog(f"Launching Warsim: {warsim_exe}, model={raw_model}")
        game_dir = os.path.dirname(warsim_exe)
        game_proc = subprocess.Popen(
            ["conhost.exe", warsim_exe],
            cwd=game_dir,
            creationflags=subprocess.CREATE_NEW_CONSOLE
        )
        launched_by_us = True
        time.sleep(1.0)
        console_reader = WinConsoleReader(game_proc.pid)

    user_messages = []
    msg_lock = threading.Lock()
    screen_changed_event = threading.Event()
    user_spoke_event = threading.Event()
    stop_all_event = threading.Event()

    trail_lock = threading.Lock()
    state = {
        "muted": False,
        "last_screen": "",
        "prev_screen": "",
        "commented_screen": "",
        "last_screen_change_ts": 0.0,
        "screen_trail": [],
        "recent_speeches": []
    }

    def on_user_send(txt):
        low = txt.lower().strip()
        if low == "/mute":
            state["muted"] = True
            flush_tts_queue()
            ui.append_system("Muted mode enabled (replying only to your direct messages).")
            return
        if low == "/unmute":
            state["muted"] = False
            ui.append_system("Auto-commentary enabled.")
            return
        if low.startswith("/clear"):
            if ui.confirm_clear_command():
                bak = on_clear_mem()
                msg = f"Chronicle {mem_path} cleared (backup: {bak})." if bak else f"Chronicle {mem_path} cleared."
                ui.append_system(msg)
            return

        fresh_now = console_reader.read_visible_screen()
        if fresh_now and fresh_now != state["last_screen"]:
            state["prev_screen"] = state["last_screen"]
            state["last_screen"] = fresh_now

        dlog(f"on_user_send: txt={txt!r}, last_screen_len={len(state['last_screen'])}")
        with msg_lock:
            user_messages.append(txt)
        write_log(f"[Игрок]: {txt}")
        cancel_read_pause_event.set()
        if is_thinking_event.is_set() or is_speaking_event.is_set() or tts_active_event.is_set():
            interrupt_event.set()
        user_spoke_event.set()

    def on_toggle_mute():
        state["muted"] = not state["muted"]
        if state["muted"]:
            flush_tts_queue()
            ui.append_system("Auto-commentary muted.")
        else:
            ui.append_system("Auto-commentary enabled.")
        return state["muted"]

    def on_clear_mem():
        bak = backup_memory_file(mem_path, tag="before_clear")
        with open(mem_path, "w", encoding="utf-8") as f:
            f.write("New campaign. Chronicle is currently empty.\n")
        state["recent_speeches"].clear()
        return bak

    def on_skip_tts():
        cancel_read_pause_event.set()
        flush_tts_queue()
        fresh_now = console_reader.read_visible_screen()
        if fresh_now and fresh_now != state["last_screen"]:
            with trail_lock:
                prev_s = state["last_screen"]
                if prev_s:
                    if state["screen_trail"] and normalize_screen_key(state["screen_trail"][-1]) == normalize_screen_key(prev_s):
                        state["screen_trail"][-1] = prev_s
                    elif not state["screen_trail"] or state["screen_trail"][-1] != prev_s:
                        state["screen_trail"].append(prev_s)
            state["prev_screen"] = state["last_screen"]
            state["last_screen"] = fresh_now
            first_line = extract_screen_title(fresh_now)
            ui.set_status(f"● Watching: {first_line}", "#98c379")
        screen_changed_event.set()

    def on_close():
        stop_all_event.set()
        flush_tts_queue()
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/IM", "Warsim.exe"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=0x08000000
            )
        except Exception:
            pass
        if game_proc and game_proc.poll() is None:
            try:
                game_proc.kill()
            except Exception:
                pass

    ui = CommentatorMiniWindow(
        cfg=cfg,
        model_name=raw_model,
        mem_path=mem_path,
        on_user_send=on_user_send,
        on_toggle_mute=on_toggle_mute,
        on_clear_mem=on_clear_mem,
        on_skip_tts=on_skip_tts,
        on_close=on_close
    )

    ui.append_system(f"Warsim ready. Model: {raw_model}")
    ui.append_system(f"Chronicle file: {mem_path} | Language: {cfg.get('reply_language', 'English')}")
    ui.append_system("Drag the top bar to move, resize from bottom-right, or press [~] anytime to skip/refresh.")

    def screen_watcher_loop():
        while not stop_all_event.is_set():
            if find_warsim_pid(0) == 0 and (not game_proc or game_proc.poll() is not None):
                ui.append_system("Warsim window closed.")
                break

            screen_now = console_reader.read_visible_screen()
            if screen_now and screen_now != state["last_screen"]:
                # Ждём, пока анимация/текст экрана полностью отрисуются
                time.sleep(SCREEN_SETTLE_DELAY)
                settled = console_reader.read_visible_screen() or screen_now
                if settled != state["last_screen"]:
                    is_report_scroll = (
                        normalize_screen_key(settled) == "ANNUAL_KINGDOM_REPORT"
                        and (
                            normalize_screen_key(state["commented_screen"]) == "ANNUAL_KINGDOM_REPORT"
                            or normalize_screen_key(state["last_screen"]) == "ANNUAL_KINGDOM_REPORT"
                        )
                    )
                    if not is_report_scroll:
                        with trail_lock:
                            if state["last_screen"] and (not state["screen_trail"] or state["screen_trail"][-1] != state["last_screen"]):
                                state["screen_trail"].append(state["last_screen"])
                                if len(state["screen_trail"]) > 25:
                                    state["screen_trail"].pop(0)
                    state["prev_screen"] = state["last_screen"]
                    state["last_screen"] = settled
                    if is_report_scroll:
                        state["commented_screen"] = settled
                        continue
                    first_line = extract_screen_title(settled)
                    ui.set_status(f"● Watching: {first_line}", "#98c379")
                    write_log("\n" + "=" * 50 + "\n" + settled + "\n" + "=" * 50)
                    dlog(f"screen_watcher: новый экран ({len(settled)} симв.), 1-я строка: {settled.splitlines()[0][:50]!r}")
                    screen_changed_event.set()

            time.sleep(POLL_INTERVAL)

    def commentator_brain_loop():
      try:
        while not stop_all_event.is_set():
            screen_changed_event.wait(timeout=0.25)
            screen_changed_event.clear()
            user_spoke_event.clear()

            fresh_screen = console_reader.read_visible_screen()
            if fresh_screen and fresh_screen != state["last_screen"]:
                if (
                    normalize_screen_key(fresh_screen) == "ANNUAL_KINGDOM_REPORT"
                    and normalize_screen_key(state["commented_screen"]) == "ANNUAL_KINGDOM_REPORT"
                ):
                    state["last_screen"] = fresh_screen
                    state["commented_screen"] = fresh_screen
                else:
                    state["prev_screen"] = state["last_screen"]
                    state["last_screen"] = fresh_screen

            with msg_lock:
                pending_user = "\n".join(user_messages) if user_messages else None
                user_messages.clear()

            cur_screen = state["last_screen"]
            has_uncommented_screen = bool(cur_screen) and (cur_screen != state["commented_screen"])

            if not pending_user and not has_uncommented_screen:
                continue

            if not cur_screen:
                cur_screen = "[Game screen is still loading or unreadable]"

            if state["muted"] and not pending_user:
                state["commented_screen"] = cur_screen
                continue

            if not pending_user and has_uncommented_screen and is_boring_screen(cur_screen, state["prev_screen"]):
                state["commented_screen"] = cur_screen
                dlog("brain_loop: экран отфильтрован как скучный (is_boring_screen=True)")
                continue

            # Если игрок быстро прокликивает меню без TTS, ждём ~2.0 сек., пока он остановится на нужном экране
            if not pending_user and cfg.get("tts_mode", "whole") == "off":
                since_change = time.time() - state.get("last_screen_change_ts", 0.0)
                if since_change < 2.0:
                    time.sleep(0.25)
                    continue

            state["commented_screen"] = cur_screen

            with trail_lock:
                trail_snapshot = [s for s in state["screen_trail"] if s != cur_screen]
                state["screen_trail"].clear()

            cur_mem = load_memory(mem_path)
            tts_mode = cfg.get("tts_mode", "whole")
            persona_prompt = get_persona_instruction(cfg)

            while not stop_all_event.is_set():
                interrupt_event.clear()

                # Обязательно подтягиваем актуальный экран при каждом витке (особенно после перебивания!)
                latest_scr = console_reader.read_visible_screen()
                if latest_scr and latest_scr != state["last_screen"]:
                    with trail_lock:
                        if state["last_screen"] and (not state["screen_trail"] or state["screen_trail"][-1] != state["last_screen"]):
                            state["screen_trail"].append(state["last_screen"])
                    state["prev_screen"] = state["last_screen"]
                    state["last_screen"] = latest_scr
                if state["last_screen"]:
                    cur_screen = state["last_screen"]
                    state["commented_screen"] = cur_screen
                with trail_lock:
                    if state["screen_trail"]:
                        extra_trail = [s for s in state["screen_trail"] if s != cur_screen]
                        trail_snapshot.extend(extra_trail)
                        state["screen_trail"].clear()

                is_thinking_event.set()
                ui.set_status("● Thinking...", "#e5c07b")

                try:
                    dlog(f"brain_loop -> ask_commentator(screen_len={len(cur_screen)}, trail={len(trail_snapshot)}, user={pending_user!r})")
                    result = ask_commentator(
                        screen_text=cur_screen,
                        current_memory=cur_mem,
                        recent_speeches=state["recent_speeches"],
                        rules_text=rules_text,
                        persona_prompt=persona_prompt,
                        screen_trail=trail_snapshot,
                        user_message=pending_user,
                        max_tokens=cfg["max_tokens"],
                        llm_timeout=cfg["llm_timeout"],
                        presence_penalty=cfg["presence_penalty"],
                        repeat_penalty=cfg["repeat_penalty"],
                        stream_tts=(tts_mode == "stream"),
                        on_stream_start=ui.start_ai_stream,
                        on_stream_chunk=ui.append_ai_chunk,
                        on_stream_end=ui.end_ai_stream,
                        cfg=cfg
                    )
                finally:
                    is_thinking_event.clear()

                if interrupt_event.is_set():
                    interrupt_event.clear()
                    with msg_lock:
                        new_msg = "\n".join(user_messages) if user_messages else ""
                        user_messages.clear()
                    if new_msg:
                        pending_user = (
                            f"You just started replying, but the player interrupted you and said: \"{new_msg}\". "
                            "React immediately to what they just said!"
                        )
                        continue
                    break

                if result.get("error"):
                    ui.append_system(f"LLM API Error: {result['error']}")
                    break

                new_mem = result.get("memory", cur_mem)
                if new_mem and new_mem != cur_mem:
                    save_memory(mem_path, new_mem)
                    cur_mem = new_mem

                dlog(f"ask_commentator <- react={result.get('react')}, error={result.get('error')}, speech={result.get('speech', '')[:80]!r}")
                speech = result.get("speech", "")
                if not result.get("react", False) or not speech:
                    break

                write_log(f"[Напарник]: {speech}")
                state["recent_speeches"].append(speech)
                if len(state["recent_speeches"]) > 10:
                    state["recent_speeches"].pop(0)

                if not result.get("streamed", False):
                    ui.append_ai_full(speech)

                # Озвучка через F5-TTS или комфортная пауза на чтение (если TTS: off)
                if tts_mode == "off":
                    cancel_read_pause_event.clear()
                    # Даём 5–11 секунд на спокойное чтение в зависимости от длины реплики (прерывается по 'Ё' или сообщению)
                    read_sec = min(11.0, max(5.0, len(speech) / 42.0))
                    ui.set_status(f"● New remark ({int(read_sec)}s, [~] next)", "#f2cc8f")
                    end_read = time.time() + read_sec
                    while time.time() < end_read and not cancel_read_pause_event.is_set() and not stop_all_event.is_set():
                        time.sleep(0.08)
                else:
                    ui.set_status("● Speaking...", "#61afef")
                    if not result.get("tts_streamed", False):
                        enqueue_tts_sentence(speech)

                    while (
                        (tts_active_event.is_set() or not tts_sentence_queue.empty())
                        and not interrupt_event.is_set()
                        and not skip_tts_event.is_set()
                        and not stop_all_event.is_set()
                    ):
                        time.sleep(0.05)

                    if interrupt_event.is_set():
                        flush_tts_queue()
                        interrupt_event.clear()
                        with msg_lock:
                            interj = "\n".join(user_messages) if user_messages else ""
                            user_messages.clear()
                        if interj:
                            pending_user = (
                                f"You were just saying: \"{speech}\", when the player interrupted and said: \"{interj}\". "
                                "Continue the conversation addressing their words!"
                            )
                            continue
                    elif skip_tts_event.is_set():
                        flush_tts_queue()

                break

            ui.set_status("● Muted (/mute)" if state["muted"] else "● Ready", "#98c379")
      except Exception as loop_err:
        import traceback
        dlog(f"CRITICAL brain_loop CRASH: {loop_err}\n{traceback.format_exc()}")
        ui.append_system(f"Critical companion thread error: {loop_err}")

    threading.Thread(target=tts_background_worker, args=(cfg,), daemon=True).start()
    threading.Thread(target=screen_watcher_loop, daemon=True).start()
    threading.Thread(target=commentator_brain_loop, daemon=True).start()

    try:
        ui.run()
    finally:
        on_close()
        for f_name in ("temp_comm_tts_0.wav", "temp_comm_tts_1.wav"):
            if os.path.exists(f_name):
                try:
                    os.remove(f_name)
                except OSError:
                    pass


if __name__ == "__main__":
    main()

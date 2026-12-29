import os
import shutil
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
DEFAULT_MAX_TOKENS = 6000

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

DEFAULT_RULES_TEXT = """=== WARSIM: THE REALM OF ASLONA — UNIFIED COMPANION & RULER GUIDE ===
1. ECONOMY, TREASURY & END OF YEAR:
   - Each year you manage the kingdom and choose 'End Current Year' when major tasks are done.
   - Warsim has NO desertion or penalty for ending a year with 0 Gold in your treasury—spending down to 0 is completely safe.
   - Exception: if you declared a recurring Celebration law, keep ~4,000–5,000 gold on celebration years.
   - Royal Bank trick: before End Current Year, deposit spare gold into the Royal Bank (Deposit All) to earn annual interest, then withdraw it (Withdraw All) at the start of the next year.
   - Public Opinion: positive opinion brings knights and noble visitors to the Throne Room; negative opinion attracts bandits.

2. MENU TACTICS & SHOPPING WISHLIST (AI RULER MODE):
   - Menu counters: brackets like '(24 visitors waiting)', '(10 fights left)', or '(3 exploration chances left)' show remaining actions for the year. Once brackets disappear, that activity is exhausted for the year.
   - Throne Room: once all visitors are seen, only return if upgrading the Throne Room. Do not waste turns calling Council meetings.
   - Shopping Wishlist: during Phase 1 (exploring, diplomacy, Arena betting), do NOT blow all your gold on the first expensive unit or building. Save big purchases for Phase 2 (end of year) once all Arena winnings are collected.
   - SLAVES & REBELLION RISK (CRITICAL): BOTH regular Slaves (0 battlescore) and Slave Soldiers (75 battlescore) share the rebellion cap! If (Slaves + Slave Soldiers) exceeds free human troops (Men: Peasants, Soldiers, Knights), a SLAVE REBELLION triggers at year end. Always keep their sum noticeably below Men.
   - Troops & Upgrades: after hiring new troops, check Reports -> View Your Troop Count before launching attacks. Inspect mercenary companies before hiring.
   - Diplomacy: inspect independent kingdoms' Troop Tree (reveals unit battlescore for Arena odds) and Leader Information (reveals Personality).

3. LITTLE ARENA & FIGHT PIT BETTING:
   - Base human unit strength: Peasant = 50, Soldier = 100, Knight = 150 battlescore.
   - Standard fights (1.5x payout): bet the pool max (shown in brackets) when one fighter clearly outclasses the other; enter 0 on toss-ups.
   - Grand Champion fights (2x payout): check Grand Champion Statistics first. If Strength is ~100–120 (soldier tier), bet AGAINST them on a strong challenger; if 150+ (knight tier+), weigh the matchup and bet ON them.
   - You can take a Royal Bank loan for a high-confidence bet and repay it immediately after winning.

4. EXPLORATION & LOCATIONS:
   - Inside a region, pressing '1' always explores a new point as long as '(N chances to explore)' remains at the bottom. Discovered locations (2, 3, 4...) can be entered freely without spending exploration chances.
   - Recruitment camps: buying even 1 unit from a discovered camp/fort permanently adds that unit source to your main Recruit Troops menu.
   - Mines: subjugated mines pay tribute automatically; owned mines should be visited when workers or vein expansions are needed.
   - Regions: West (peaceful), North (Blackmarket, mercenaries, savages), East (artifacts), South (demons & monsters).

5. INPUT CONVENTIONS (AI RULER MODE):
   - On text prompts ending with '-', output Latin letters only in <action>.
   - On 'Press any key to continue', leave <action> empty (""). Never output the word 'any'.
   - Options marked (Active) or prefixed with 'x)' are already active/unavailable; press '0' to go back.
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
STD_INPUT_HANDLE = -10
KEY_EVENT = 0x0001
VK_RETURN = 0x0D

class KEY_EVENT_RECORD(ctypes.Structure):
    _fields_ = [
        ("bKeyDown", wintypes.BOOL),
        ("wRepeatCount", wintypes.WORD),
        ("wVirtualKeyCode", wintypes.WORD),
        ("wVirtualScanCode", wintypes.WORD),
        ("uChar", wintypes.WCHAR),
        ("dwControlKeyState", wintypes.DWORD),
    ]

class _INPUT_RECORD_UNION(ctypes.Union):
    _fields_ = [("KeyEvent", KEY_EVENT_RECORD)]

class INPUT_RECORD(ctypes.Structure):
    _fields_ = [
        ("EventType", wintypes.WORD),
        ("Event", _INPUT_RECORD_UNION),
    ]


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

    def send_text(self, text):
        """Sends keystrokes + Enter directly into Warsim's console input buffer via WinAPI."""
        with self.lock:
            pid = self._resolve_pid()
            if not pid:
                return False
            if self.attached_pid != pid:
                kernel32.FreeConsole()
                if not kernel32.AttachConsole(pid):
                    return False
                self.attached_pid = pid
                kernel32.SetConsoleCtrlHandler(None, True)

            h_in = kernel32.GetStdHandle(STD_INPUT_HANDLE)
            if not h_in or h_in == -1:
                return False

            chars = list(str(text))
            records = []
            for ch in chars:
                vk = ctypes.windll.user32.VkKeyScanW(ord(ch)) & 0xFF
                for down in (True, False):
                    rec = INPUT_RECORD()
                    rec.EventType = KEY_EVENT
                    rec.Event.KeyEvent.bKeyDown = down
                    rec.Event.KeyEvent.wRepeatCount = 1
                    rec.Event.KeyEvent.wVirtualKeyCode = vk if vk != 0xFF else 0
                    rec.Event.KeyEvent.wVirtualScanCode = 0
                    rec.Event.KeyEvent.uChar = ch
                    rec.Event.KeyEvent.dwControlKeyState = 0
                    records.append(rec)

            for down in (True, False):
                rec = INPUT_RECORD()
                rec.EventType = KEY_EVENT
                rec.Event.KeyEvent.bKeyDown = down
                rec.Event.KeyEvent.wRepeatCount = 1
                rec.Event.KeyEvent.wVirtualKeyCode = VK_RETURN
                rec.Event.KeyEvent.wVirtualScanCode = 0x1C
                rec.Event.KeyEvent.uChar = "\r"
                rec.Event.KeyEvent.dwControlKeyState = 0
                records.append(rec)

            arr_type = INPUT_RECORD * len(records)
            arr = arr_type(*records)
            written = wintypes.DWORD(0)
            ok = kernel32.WriteConsoleInputW(h_in, arr, len(records), ctypes.byref(written))
            dlog(f"WinConsoleReader.send_text({text!r}) -> ok={ok}, written={written.value}")
            return bool(ok)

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
        "play_mode": "companion",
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
    defaults["play_mode"] = "companion"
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


def is_boring_screen(clean_screen, prev_screen, play_mode="companion"):
    """Filters active world-generation screens (both modes) and repetitive root menu returns (Companion mode)."""
    low = clean_screen.lower()

    # Wait while Warsim is actively generating the world and hasn't reached 'Press any key' yet
    if ("generating " in low or "loadtip:" in low) and "press any key" not in low:
        return True

    if play_mode == "companion":
        meaningful_lines = [ln.strip() for ln in clean_screen.splitlines() if ln.strip()]
        if len(meaningful_lines) <= 1:
            return True

        if prev_screen and ("kingdom menu" in low or "0) end current year" in low):
            if "kingdom menu" not in prev_screen.lower():
                return True

    return False


def detect_croll_hint(clean_screen, in_croll_tutorial):
    """Detects Old Croll's tutorial prompt or active tutorial slides."""
    low = clean_screen.lower()

    if "speak to old croll" in low or "tutoring on matters of the realm" in low:
        return (
            "=== SYSTEM HINT (OLD CROLL TUTORIAL) ===\n"
            "You are being offered Old Croll's tutorial. All core rules are already in your reference guide, "
            "so skip it by choosing 'Skip It' (output '2' in <action>).",
            False
        )

    if (
        "good old tutoring" in low
        or "wish for no tutoring" in low
        or "i don't want any more tutoring" in low
        or "move to the next section" in low
    ):
        in_croll_tutorial = True

    if in_croll_tutorial and ("end turn" in low or ("throne room" in low and "press any key" not in low)):
        in_croll_tutorial = False

    if in_croll_tutorial:
        if "press any key to continue" in low:
            step_advice = "Tutorial slide active—leave <action> empty (\"\") to press Enter."
        elif "actually i wish for no tutoring" in low:
            step_advice = "Output '0' (Actually I wish for no tutoring) to exit straight to the real game."
        elif "i don't want any more tutoring" in low:
            step_advice = "Output '3' (I don't want any more tutoring) to exit straight to the real game."
        else:
            step_advice = "Choose the exit option (usually '0' or '3') and do NOT record fake tutorial stats in <memory>."

        hint = (
            "=== SYSTEM HINT (INSIDE TUTORIAL MODE) ===\n"
            "WARNING: This is a tutorial example, NOT your real kingdom. Do NOT write these resource numbers into <memory>!\n"
            f"{step_advice}"
        )
        return hint, True

    return None, False

def get_menu_signature(clean_screen):
    opts = {}
    for line in clean_screen.splitlines():
        m = re.match(r"^\s*(\d{1,2})\)\s+(.+)$", line.strip())
        if m:
            opts[m.group(1)] = m.group(2).strip()
    if not opts:
        return "", {}
    sig = "|".join(f"{k}:{v[:25]}" for k, v in sorted(opts.items()))
    return sig, opts

def slugify_loc(name):
    clean_n = re.sub(r"\([^)]*\)", "", name)
    s = re.sub(r"[^a-zA-Z0-9_\-]", "_", clean_n.strip().lower())
    s = re.sub(r"_+", "_", s).strip("_")
    return s[:40] or "general"

class YearTracker:
    """Modular location knowledge base (knowledge_<model>/) + kingdom state tracker."""
    def __init__(self):
        self.current_year = None
        self.current_gold = 0
        self.throne_visitors_done = False
        self.explore_done = False
        self.arena_pool_empty = False
        self.last_max_bet = None
        self.last_placed_bet = None
        self.troops_report = ""
        self.troops_outdated = False
        self.yearly_report = ""
        self.known_units = {}
        self.inspected_kingdoms = {}
        self.current_kingdom_ctx = None
        self.laws_summary = []
        self.wishlist = {}

        self.nav_stack = []
        self.active_loc_name = ""
        self.locations_index = {}
        self.active_loc_menus = {}
        self.current_menu_sig = ""
        self.current_menu_opts = {}
        self.pending_question = None
        self.kb_dir = ""

    def set_kb_dir(self, dir_path):
        self.kb_dir = dir_path
        os.makedirs(self.kb_dir, exist_ok=True)
        self.load_index()

    def reset_all(self):
        kb = self.kb_dir
        if kb and os.path.isdir(kb):
            shutil.rmtree(kb, ignore_errors=True)
        self.__init__()
        if kb:
            self.set_kb_dir(kb)

    def load_index(self):
        if not self.kb_dir:
            return
        idx_path = os.path.join(self.kb_dir, "index.json")
        if not os.path.exists(idx_path):
            return
        try:
            with open(idx_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            for k in (
                "current_year", "throne_visitors_done", "explore_done", "arena_pool_empty",
                "last_max_bet", "last_placed_bet", "troops_report", "troops_outdated",
                "yearly_report", "known_units", "inspected_kingdoms", "laws_summary",
                "locations_index", "wishlist"
            ):
                if k in data:
                    setattr(self, k, data[k])
        except Exception:
            pass

    def save_index(self):
        if not self.kb_dir:
            return
        idx_path = os.path.join(self.kb_dir, "index.json")
        try:
            data = {
                "current_year": self.current_year,
                "throne_visitors_done": self.throne_visitors_done,
                "explore_done": self.explore_done,
                "arena_pool_empty": self.arena_pool_empty,
                "last_max_bet": self.last_max_bet,
                "last_placed_bet": self.last_placed_bet,
                "troops_report": self.troops_report,
                "troops_outdated": self.troops_outdated,
                "yearly_report": self.yearly_report,
                "known_units": self.known_units,
                "inspected_kingdoms": self.inspected_kingdoms,
                "laws_summary": self.laws_summary,
                "locations_index": self.locations_index,
                "wishlist": self.wishlist
            }
            with open(idx_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def switch_active_location(self, loc_name):
        if loc_name == self.active_loc_name:
            return
        self.save_active_location()
        self.active_loc_name = loc_name
        self.active_loc_menus = {}
        if not loc_name or not self.kb_dir:
            return
        meta = self.locations_index.setdefault(loc_name, {
            "slug": slugify_loc(loc_name),
            "status": "discovered",
            "year": self.current_year or 0,
            "yearly": any(w in loc_name.lower() for w in ("market", "city", "town", "pit", "arena", "tavern")),
            "visited_year": self.current_year or 0
        })
        meta["visited_year"] = self.current_year or meta.get("visited_year", 0)
        loc_file = os.path.join(self.kb_dir, f"{meta['slug']}.json")
        if os.path.exists(loc_file):
            try:
                with open(loc_file, "r", encoding="utf-8") as f:
                    self.active_loc_menus = json.load(f)
            except Exception:
                self.active_loc_menus = {}

    def save_active_location(self):
        if not self.active_loc_name or not self.kb_dir:
            return
        meta = self.locations_index.get(self.active_loc_name)
        if not meta:
            return
        loc_file = os.path.join(self.kb_dir, f"{meta['slug']}.json")
        try:
            with open(loc_file, "w", encoding="utf-8") as f:
                json.dump(self.active_loc_menus, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _recalc_location_status(self, loc_name):
        meta = self.locations_index.get(loc_name)
        if not meta or not self.active_loc_menus:
            return
        if any(tag in meta["status"] for tag in ("tribute", "recruitment unlocked", "owned mine")):
            return
        done_cnt = sum(len(m.get("items", [])) for m in self.active_loc_menus.values())
        avail_cnt = sum(m.get("total_info", 0) for m in self.active_loc_menus.values())
        yr_tag = f"Year {self.current_year}" if self.current_year else "current year"
        if avail_cnt > 0 and done_cnt >= avail_cnt:
            if meta.get("yearly"):
                meta["status"] = f"annual location: inspected ({done_cnt}/{avail_cnt}) in {yr_tag}, revisit next year"
            else:
                meta["status"] = f"fully inspected ({done_cnt}/{avail_cnt}) in {yr_tag} — no revisit needed"
        elif done_cnt > 0:
            meta["status"] = f"inspected {done_cnt}/{max(done_cnt, avail_cnt)} options ({yr_tag})"


    def update_from_screen(self, clean_screen):
        low = clean_screen.lower()
        m_year = re.search(r"year\s+(\d+)", low)
        if m_year:
            yr = int(m_year.group(1))
            if self.current_year is not None and yr != self.current_year:
                self.throne_visitors_done = False
                self.explore_done = False
                self.arena_pool_empty = False
                self.last_max_bet = None
                self.last_placed_bet = None
            self.current_year = yr

        m_gold = re.search(r"(?:gold\s+|you currently have\s+|you have\s+\[)(\d+)", low)
        if m_gold:
            self.current_gold = int(m_gold.group(1))

        yr_tag = f"Year {self.current_year}" if self.current_year else "current year"

        if "1)  recruit, sell, and disband troops" in low or "0) end current year" in low:
            self.nav_stack.clear()
            self.switch_active_location("")

        sig, opts = get_menu_signature(clean_screen)

        if self.pending_question and not opts:
            p_loc, p_sig, p_key, p_lbl, p_path = self.pending_question
            body_lines = [
                ln.strip() for ln in clean_screen.splitlines()
                if ln.strip()
                and not set(ln.strip()) <= set("-_=|/\\()[]{}<>^vVxXoO0@#:.,*+~`' ")
                and "press any key" not in ln.lower()
                and "you currently have" not in ln.lower()
            ]
            if body_lines and body_lines[0] == p_key:
                body_lines = body_lines[1:]
            ans_text = " ".join(body_lines[-4:])[:180]
            if p_loc:
                self.switch_active_location(p_loc)
            entry = self.active_loc_menus.setdefault(p_sig, {"path": p_path, "total_info": 0, "items": []})
            updated = False
            for idx_it, h in enumerate(entry["items"]):
                if len(h) >= 1 and h[0] == p_key:
                    if (len(h) < 3 or not h[2]) and ans_text:
                        entry["items"][idx_it] = [p_key, p_lbl, ans_text, yr_tag]
                    updated = True
                    break
            if not updated:
                entry["items"].append([p_key, p_lbl, ans_text, yr_tag])
            if p_loc:
                self._recalc_location_status(p_loc)
            self.pending_question = None

        self.current_menu_sig = sig
        self.current_menu_opts = opts

        if self.active_loc_name and sig and opts:
            info_opts = 0
            for k, lbl in opts.items():
                if k == "0":
                    continue
                ll = lbl.lower()
                if any(w in ll for w in ("random", "next visitor", "explore", "bet", "fight", "skirmish", "raid", "attack", "close the fort", "retire")):
                    continue
                m_cost = re.search(r"\((\d+)\s*gold", ll)
                if m_cost and int(m_cost.group(1)) > self.current_gold:
                    continue
                info_opts += 1
            entry = self.active_loc_menus.setdefault(sig, {"path": " > ".join(self.nav_stack) or self.active_loc_name, "total_info": info_opts, "items": []})
            entry["total_info"] = max(entry.get("total_info", 0), info_opts)
            self._recalc_location_status(self.active_loc_name)


        if "currently no one waiting to see you" in low or "there is no one here" in low:
            self.throne_visitors_done = True
        if "(0 chances to explore)" in low or "you have no exploration chances" in low:
            self.explore_done = True

        if self.active_loc_name and self.active_loc_name in self.locations_index:
            meta = self.locations_index[self.active_loc_name]
            if any(phrase in low for phrase in ("come back next year", "already visited this year", "once per year", "(0 left)")):
                meta["yearly"] = True
                meta["status"] = f"annual activity exhausted for {yr_tag}, revisit next year"
            if "via the main recruitment menu" in low:
                meta["status"] = f"recruitment unlocked in main menu ({yr_tag})"
            if "annual tribute from" in low or "you are taking tribute from this mine" in low:
                meta["status"] = f"paying annual tribute ({yr_tag}) — no need to revisit"
            if "you now own this mine" in low or "add workers to the mine" in low:
                meta["status"] = f"owned mine ({yr_tag}) — visit when workers/expansions needed"

        m_max = re.search(r"how much gold would you like to bet\?\s*\(max\s*(\d+)\)", low)
        if m_max:
            self.last_max_bet = int(m_max.group(1))
            if self.last_max_bet <= 0:
                self.arena_pool_empty = True

        m_bet = re.search(r"you've bet\s+(\d+)\s+gold", low)
        if m_bet:
            self.last_placed_bet = int(m_bet.group(1))

        if "you win" in low and "gold from your bet" in low:
            if self.last_max_bet is not None and self.last_placed_bet is not None and self.last_placed_bet >= self.last_max_bet:
                self.arena_pool_empty = True

        if re.search(r"\[\+\d+\s+(?:peasants?|soldiers?|knights?|bandits?|goblins?)\]", low) and self.troops_report:
            self.troops_outdated = True

        if "total strength of all units:" in low:
            lines_rep = [ln.strip() for ln in clean_screen.splitlines() if any(k in ln.lower() for k in ("peasants", "soldiers", "knights", "total troops", "total strength"))]
            if lines_rep:
                self.troops_report = f"[{yr_tag}] " + "; ".join(lines_rep)
                self.troops_outdated = False

        if "----total finance----" in low or "your treasury has increased by" in low:
            rep_body = [ln.strip() for ln in clean_screen.splitlines() if ln.strip() and "press any key" not in ln.lower()][-8:]
            if rep_body:
                self.yearly_report = f"[{yr_tag}] " + " | ".join(rep_body)

        m_grp = re.search(r"Group Name\s*:\s*(.+)", clean_screen)
        if m_grp:
            g_name = m_grp.group(1).strip()
            self.current_kingdom_ctx = g_name
            if g_name not in self.inspected_kingdoms:
                self.inspected_kingdoms[g_name] = {"troops": False, "leader": "", "xenophobic": False}

        if "are very xenophobic" in low and self.current_kingdom_ctx in self.inspected_kingdoms:
            self.inspected_kingdoms[self.current_kingdom_ctx]["xenophobic"] = True

        m_pers = re.search(r"Personality\s*:\s*(.+)", clean_screen)
        if m_pers and self.current_kingdom_ctx in self.inspected_kingdoms:
            m_skill = re.search(r"Skill\s*:\s*(\d+)", clean_screen)
            sk_str = f", Skill {m_skill.group(1)}" if m_skill else ""
            self.inspected_kingdoms[self.current_kingdom_ctx]["leader"] = f"{m_pers.group(1).strip()}{sk_str} ({yr_tag})"

        if "troop tree and see" in low and self.current_kingdom_ctx in self.inspected_kingdoms:
            self.inspected_kingdoms[self.current_kingdom_ctx]["troops"] = True

        for line in clean_screen.splitlines():
            m_u = re.search(r"^\s*([A-Za-z][A-Za-z\s\-']+?)\s*\((\d+)\s+battlescore\)", line)
            if m_u and m_u.group(1).strip().lower() not in ("peasant", "soldier", "knight"):
                self.known_units[m_u.group(1).strip()] = f"{m_u.group(2).strip()} battlescore ({yr_tag})"

        for line in clean_screen.splitlines():
            m_loc = re.search(r"^\s*([2-9])\)\s+([A-Za-z0-9\s\-'().]+)$", line)
            if m_loc and ("chances to explore" in low or "yet to explore" in low):
                loc_name = m_loc.group(2).strip()
                if loc_name not in self.locations_index:
                    self.locations_index[loc_name] = {
                        "slug": slugify_loc(loc_name),
                        "status": f"discovered ({yr_tag}), unvisited",
                        "year": self.current_year or 0,
                        "yearly": any(w in loc_name.lower() for w in ("market", "city", "town", "pit", "arena", "tavern")),
                        "visited_year": 0
                    }

        for m_sl in re.finditer(r"buy\s+(slaves|slave soldiers)\s*\((\d+)\s*gold\s*each\)\s*\((\d+)\s*available\)", low):
            item_k = f"{m_sl.group(1).title()} (Slaver's Fort)"
            self.wishlist[item_k] = f"{m_sl.group(2)}g each ({m_sl.group(3)} avail, {yr_tag})"

        m_rec = re.search(r"offers you up to\s+(\d+)\s+of his men at\s+(\d+)\s+gold per head", low)
        if m_rec:
            title_rec = self.nav_stack[-1] if self.nav_stack else "Recruitable Troops"
            self.wishlist[title_rec] = f"{m_rec.group(2)}g each ({m_rec.group(1)} avail, {yr_tag})"

        for line in clean_screen.splitlines():
            m_upg = re.match(r"^\s*\d+\)\s+([A-Za-z][A-Za-z\s\-']+?)\s*\((\d+k|\d+\s*gold)\)", line.strip(), flags=re.IGNORECASE)
            if m_upg and any(w in low for w in ("throne room", "kingdom upgrades", "fort", "barracks", "wall")):
                self.wishlist[f"Upgrade: {m_upg.group(1).strip()}"] = f"{m_upg.group(2)} ({yr_tag})"

        if "laws of the land" in low:
            act_laws = [ln.strip() for ln in clean_screen.splitlines() if "(active)" in ln.lower() or ln.strip().lower().startswith("x)")]
            if act_laws:
                self.laws_summary = act_laws[:6]


    def record_action(self, action):
        if not self.current_menu_sig or not action.isdigit():
            return
        if action == "0":
            if self.nav_stack:
                popped = self.nav_stack.pop()
                if popped == self.active_loc_name:
                    self.switch_active_location("")
            return

        chosen_label = self.current_menu_opts.get(action, "")
        if not chosen_label:
            return

        if chosen_label in self.locations_index:
            self.switch_active_location(chosen_label)
        elif not self.nav_stack:
            self.switch_active_location(chosen_label[:35])

        loc_ctx = self.active_loc_name or "General"
        path_str = " > ".join(self.nav_stack + [chosen_label]) if self.nav_stack else chosen_label
        is_repeatable = any(w in chosen_label.lower() for w in ("random", "next visitor", "explore", "bet", "fight", "skirmish", "raid"))

        if not is_repeatable:
            yr_tag = f"Year {self.current_year}" if self.current_year else "current year"
            self.pending_question = (loc_ctx, self.current_menu_sig, action, chosen_label, path_str)
            self.switch_active_location(loc_ctx)
            entry = self.active_loc_menus.setdefault(self.current_menu_sig, {"path": " > ".join(self.nav_stack) or loc_ctx, "total_info": 0, "items": []})
            if not any(len(h) >= 1 and h[0] == action for h in entry["items"]):
                entry["items"].append([action, chosen_label, "", yr_tag])
            self._recalc_location_status(loc_ctx)

        if len(self.nav_stack) < 6:
            self.nav_stack.append(chosen_label[:35])

    def format_for_prompt(self):
        yr_str = f"Year {self.current_year}" if self.current_year else "Current Year"
        next_yr = f"Year {self.current_year + 1}" if self.current_year else "next year"
        cur_route = "Kingdom Menu > " + " > ".join(self.nav_stack) if self.nav_stack else "Kingdom Menu (Root)"
        lines = [f"=== KINGDOM STATE & KNOWLEDGE INDEX ({yr_str}) ==="]

        diplo_pending = any((not v.get("troops") or (not v.get("leader") and not v.get("xenophobic"))) for v in self.inspected_kingdoms.values())
        is_phase_1 = (not self.throne_visitors_done) or (not self.explore_done) or (not self.arena_pool_empty) or (not self.inspected_kingdoms) or diplo_pending
        if is_phase_1:
            lines.append("- YEAR PHASE: PHASE 1 (Exploration, Diplomacy & Arena Earnings). Defer large purchases to Wishlist until Phase 2 (except buying 1 unit to unlock recruitment or minor <300g expenses).")
        else:
            lines.append("- YEAR PHASE: PHASE 2 (Final Shopping & Royal Bank before End Current Year). Core tasks done—pick the best Wishlist items, then deposit spare gold into the Royal Bank!")
        lines.append(f"- Current route: {cur_route}")

        if self.throne_visitors_done:
            lines.append(f"- Throne Room: ALL VISITORS SEEN until {next_yr} (do not re-enter unless upgrading).")
        else:
            lines.append("- Throne Room: visitors waiting.")

        if self.explore_done:
            lines.append(f"- Exploration: 0 chances left until {next_yr}.")
        else:
            lines.append("- Exploration: exploration chances available.")

        if self.arena_pool_empty:
            lines.append(f"- Little Arena betting pool: EXHAUSTED for {yr_str}.")
        elif self.last_max_bet is not None:
            lines.append(f"- Little Arena betting pool: up to {self.last_max_bet}g available.")

        if self.troops_report:
            status_tag = "OUTDATED (re-check before battles)" if self.troops_outdated else "UP TO DATE"
            lines.append(f"- Army Troop Count [{status_tag}]: {self.troops_report}")
        else:
            lines.append("- Base troop battlescore: Peasant = 50, Soldier = 100, Knight = 150.")

        if self.wishlist:
            lines.append("- SHOPPING WISHLIST (revisit in Phase 2):")
            for w_name, w_info in list(self.wishlist.items())[-12:]:
                lines.append(f"  * {w_name}: {w_info}")

        if self.locations_index:
            lines.append("- Discovered Locations Index (do not re-enter without a new goal):")
            for l_name, meta in self.locations_index.items():
                lines.append(f"  * {l_name}: {meta.get('status', 'inspected')}")

        if self.inspected_kingdoms:
            lines.append("- Independent Kingdoms:")
            for k_name, info in self.inspected_kingdoms.items():
                tr_st = "Troop Tree inspected" if info["troops"] else "inspect Troop Tree"
                if info["xenophobic"]:
                    ld_st = "xenophobic"
                elif info["leader"]:
                    ld_st = f"Leader: {info['leader']}"
                else:
                    ld_st = "inspect Leader Info"
                lines.append(f"  * {k_name}: {tr_st}; {ld_st}")

        if self.known_units:
            lines.append("- Known Foreign Unit Strengths:")
            for u_name, info in self.known_units.items():
                lines.append(f"  * {u_name}: {info}")

        if self.active_loc_name and self.active_loc_menus:
            lines.append(f"=== ACTIVE LOCATION MAP: {self.active_loc_name} ===")
            for m_sig, data in self.active_loc_menus.items():
                items = data.get("items", [])
                if not items:
                    continue
                is_cur = " [CURRENT MENU — DO NOT REPEAT CHECKED OPTIONS!]" if m_sig == self.current_menu_sig else ""
                lines.append(f"  Branch: {data.get('path', '')}{is_cur}")
                for entry in items:
                    k, lbl = entry[0], entry[1]
                    ans = entry[2] if len(entry) > 2 else ""
                    y_tag = entry[3] if len(entry) > 3 else ""
                    ans_part = f' -> Result ({y_tag}): "{ans}"' if ans else f" ({y_tag})"
                    lines.append(f"    * Option {k} ({lbl}){ans_part}")

        return "\n".join(lines)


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

    action_val = get_tag("action", "").strip('"')
    if action_val.lower() in ("enter", "<enter>", "[enter]", "none", "any", "any key", "space", "press any key to continue", "press any key"):
        action_val = ""
    elif re.search(r'[а-яА-ЯёЁ]', action_val):
        translit_map = {
            'а':'a','б':'b','в':'v','г':'g','д':'d','е':'e','ё':'yo','ж':'zh','з':'z','и':'i','й':'y',
            'к':'k','л':'l','м':'m','н':'n','о':'o','п':'p','р':'r','с':'s','т':'t','у':'u','ф':'f',
            'х':'kh','ц':'ts','ч':'ch','ш':'sh','щ':'shch','ъ':'','ы':'y','ь':'','э':'e','ю':'yu','я':'ya'
        }
        action_val = "".join(
            translit_map[c.lower()].capitalize() if c.isupper() else translit_map.get(c.lower(), c)
            for c in action_val
        )

    read_rules_val = get_tag("read_rules", "false").lower() == "true"
    ask_user_val = get_tag("ask_user", "false").lower() == "true"

    memory_val = get_tag("memory", current_memory).strip()
    # Удаляем случайные копии технических блоков YearTracker из <memory>, оставляя авторскую хронику модели без ограничений по длине
    for sys_hdr in (
        "=== KINGDOM STATE",
        "=== ACTIVE LOCATION MAP",
        "=== RECENT ACTIONS",
        "=== WARSIM REFERENCE",
        "=== CAMPAIGN CHRONICLE"
    ):
        if sys_hdr in memory_val:
            memory_val = memory_val.split(sys_hdr)[0].strip()
    if not memory_val:
        memory_val = current_memory

    if not speech_val and "<react>" not in cleaned.lower() and "<action>" not in cleaned.lower():
        plain = clean_speech_for_tts(cleaned)
        if plain:
            speech_val = plain
            should_react = True

    return {
        "react": should_react and bool(speech_val),
        "speech": speech_val,
        "action": action_val,
        "read_rules": read_rules_val,
        "ask_user": ask_user_val,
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
    cfg=None,
    play_mode="companion",
    year_journal="",
    recent_actions=None,
    can_ask_question=True,
    system_hint=None
):
    cfg = cfg or {}
    reply_lang = cfg.get("reply_language", "English").strip() or "English"
    chat_url, _ = get_llm_endpoints(cfg)

    if play_mode == "ruler":
        question_rule = (
            "If you want to discuss a fork or ask the co-player before acting, set <ask_user>true</ask_user> and leave <action> empty; "
            "the game will pause for their answer."
            if can_ask_question else
            "Do NOT ask questions on this turn: set <ask_user>false</ask_user>, pick one concrete option in <action>, and explain your choice."
        )
        system_prompt = (
            "You are playing the text strategy game Warsim: The Realm of Aslona. "
            "YOU ARE THE RULER making decisions in first person and inputting commands directly into the game. "
            "Ground everything strictly in the CURRENT GAME SCREEN—never invent characters, options, or numbers. "
            f"{persona_prompt}\n\n"
            "AI RULER RULES:\n"
            "1. Consult KINGDOM STATE & KNOWLEDGE INDEX: never re-enter sections marked UP TO DATE or ALL VISITORS SEEN for the current year, and avoid repeating the same actions from RECENT ACTIONS.\n"
            "2. Keep <speech> lively, punchy (1–3 sentences), and free of asterisk stage directions (*laughs*) or emojis.\n"
            "3. Maintain a compact factual chronicle in <memory> (ruler name, kingdom name, resources, allies, enemies, plans).\n"
            f"4. {question_rule}\n"
            f"5. OUTPUT LANGUAGE (CRITICAL): Write <speech> and <memory> strictly in {reply_lang}, while keeping <action> strictly in English/digits.\n\n"
            "FORMAT YOUR RESPONSE STRICTLY USING THESE XML TAGS:\n"
            "<read_rules>false</read_rules>\n"
            "<ask_user>false</ask_user>\n"
            "<action>menu number (1, 2, 3) OR Latin word for name prompts; empty ONLY on Press any key or ask_user=true</action>\n"
            f"<speech>your spoken remark as ruler in {reply_lang}</speech>\n"
            f"<memory>compact updated chronicle in {reply_lang}</memory>"
        )
    else:
        system_prompt = (
            "You are a character reacting in real time to events in the text strategy game Warsim: The Realm of Aslona. "
            "THE PLAYER controls the game directly—you are NOT a tutorial bot, NOT an assistant, and NOT a menu narrator. "
            "Fully embody your character persona below in every single line:\n"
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

    if year_journal and play_mode == "ruler":
        user_parts.append(year_journal)

    if recent_actions and play_mode == "ruler":
        act_str = "\n".join(f"{i+1}. {a}" for i, a in enumerate(recent_actions[-14:]))
        user_parts.append(f"=== RECENT ACTIONS (AVOID REPEATING LOOPS) ===\n{act_str}")

    if system_hint:
        user_parts.append(system_hint)

    if recent_speeches:
        hist = "\n".join(f"- {s}" for s in recent_speeches[-8:])
        user_parts.append(f"=== YOUR RECENT LINES (DO NOT REPEAT THEM) ===\n{hist}")

    if screen_trail and user_message and normalize_screen_key(screen_text) == "ANNUAL_KINGDOM_REPORT":
        screen_trail = [s for s in screen_trail if normalize_screen_key(s) != "ANNUAL_KINGDOM_REPORT"]

    if screen_trail and play_mode != "ruler":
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
        self.root.minsize(410, 260)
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

        self.mode_btn = tk.Button(
            sub_bar,
            text="👑 AI Ruler" if self.cfg.get("play_mode", "companion") == "ruler" else "💬 Companion",
            command=self._toggle_play_mode,
            bg="#3b4252" if self.cfg.get("play_mode", "companion") == "ruler" else "#2c313a",
            fg="#e5c07b" if self.cfg.get("play_mode", "companion") == "ruler" else "#98c379",
            activebackground="#3e4451",
            activeforeground="#ffffff",
            relief=tk.FLAT,
            font=("Segoe UI", 8, "bold"),
            padx=6,
            pady=2,
            cursor="hand2"
        )
        self.mode_btn.pack(side=tk.LEFT, padx=(6, 3), pady=2)

        self.persona_var = tk.StringVar()
        persona_menu = ttk.Combobox(
            sub_bar,
            textvariable=self.persona_var,
            state="readonly",
            width=15,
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

    def _toggle_play_mode(self):
        cur = self.cfg.get("play_mode", "companion")
        nxt = "ruler" if cur == "companion" else "companion"
        self.cfg["play_mode"] = nxt
        if nxt == "ruler":
            self.mode_btn.config(text="👑 AI Ruler", bg="#3b4252", fg="#e5c07b")
            self.append_system("Switched to AI RULER mode: the AI will now press keys and govern the realm!")
        else:
            self.mode_btn.config(text="💬 Companion", bg="#2c313a", fg="#98c379")
            self.append_system("Switched to COMPANION mode: you are in control, AI watches and chats.")
        save_settings(self.cfg)
        if hasattr(self, "on_mode_changed") and self.on_mode_changed:
            self.on_mode_changed(nxt)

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
        if hasattr(self, "on_persona_updated") and self.on_persona_updated:
            self.on_persona_updated()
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
        "last_ruler_step_ts": 0.0,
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
        write_log(f"[Player]: {txt}")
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
        recent_actions.clear()
        year_tracker.reset_all()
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
        if launched_by_us:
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

    year_tracker = YearTracker()
    kb_folder = mem_path.replace("memory_", "knowledge_").replace(".txt", "")
    year_tracker.set_kb_dir(kb_folder)
    in_croll_tutorial = False
    recent_actions = []

    def on_mode_changed(new_mode):
        cancel_read_pause_event.set()
        if new_mode == "ruler":
            state["commented_screen"] = ""
            screen_changed_event.set()

    ui.on_mode_changed = on_mode_changed
    ui.on_persona_updated = lambda: state["recent_speeches"].clear()

    def commentator_brain_loop():
      nonlocal in_croll_tutorial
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
            play_mode = cfg.get("play_mode", "companion")
            has_uncommented_screen = bool(cur_screen) and (cur_screen != state["commented_screen"])

            # В режиме AI Ruler не даём автопилоту уснуть, если экран уже сменился во время паузы
            if not pending_user and not has_uncommented_screen and play_mode == "ruler" and not state["muted"]:
                if (time.time() - state.get("last_ruler_step_ts", 0.0)) > 2.2:
                    has_uncommented_screen = True

            if not pending_user and not has_uncommented_screen:
                continue

            if not cur_screen:
                cur_screen = "[Game screen is still loading or unreadable]"

            if state["muted"] and not pending_user and cfg.get("play_mode", "companion") != "ruler":
                state["commented_screen"] = cur_screen
                continue

            if not pending_user and has_uncommented_screen and is_boring_screen(cur_screen, state["prev_screen"], play_mode):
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

                year_journal_str = ""
                croll_hint = None
                play_mode = cfg.get("play_mode", "companion")
                if play_mode == "ruler":
                    year_tracker.update_from_screen(cur_screen)
                    year_journal_str = year_tracker.format_for_prompt()
                    croll_hint, in_croll_tutorial = detect_croll_hint(cur_screen, in_croll_tutorial)

                is_thinking_event.set()
                ui.set_status("● Ruling..." if play_mode == "ruler" else "● Thinking...", "#e5c07b")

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
                        cfg=cfg,
                        play_mode=play_mode,
                        year_journal=year_journal_str,
                        recent_actions=recent_actions,
                        can_ask_question=(play_mode == "ruler" and not in_croll_tutorial),
                        system_hint=croll_hint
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
                if not in_croll_tutorial and new_mem and new_mem != cur_mem:
                    save_memory(mem_path, new_mem)
                    cur_mem = new_mem

                dlog(f"ask_commentator <- react={result.get('react')}, action={result.get('action')!r}, speech={result.get('speech', '')[:80]!r}")
                speech = result.get("speech", "")
                action = str(result.get("action", ""))
                ask_user = bool(result.get("ask_user", False)) and (play_mode == "ruler") and not in_croll_tutorial

                if play_mode == "companion" and (not result.get("react", False) or not speech):
                    break

                write_log(f"[Companion]: {speech}")
                state["recent_speeches"].append(speech)
                if len(state["recent_speeches"]) > 10:
                    state["recent_speeches"].pop(0)

                if not result.get("streamed", False):
                    ui.append_ai_full(speech)

                # Озвучка через F5-TTS или комфортная пауза на чтение (если TTS: off)
                if speech and tts_mode == "off":
                    cancel_read_pause_event.clear()
                    read_sec = min(11.0, max(4.0, len(speech) / 42.0))
                    ui.set_status(f"● New remark ({int(read_sec)}s, [~] next)", "#f2cc8f")
                    end_read = time.time() + read_sec
                    while time.time() < end_read and not cancel_read_pause_event.is_set() and not stop_all_event.is_set():
                        time.sleep(0.08)
                elif speech:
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

                if cfg.get("play_mode", "companion") == "ruler" and not stop_all_event.is_set():
                    if ask_user:
                        ui.set_status("● Waiting for your reply...", "#e5c07b")
                        ui.append_system("AI Ruler is waiting for your input in chat before pressing a key...")
                        while not user_spoke_event.is_set() and not stop_all_event.is_set() and cfg.get("play_mode") == "ruler":
                            time.sleep(0.15)
                        if user_spoke_event.is_set():
                            user_spoke_event.clear()
                            with msg_lock:
                                ans = "\n".join(user_messages) if user_messages else "Decide yourself."
                                user_messages.clear()
                            pending_user = f"Answer to your question: {ans}"
                            continue

                    screen_title = extract_screen_title(cur_screen)
                    act_label = f"'{action}'" if action else "Enter"
                    recent_actions.append(f'On "{screen_title}" -> pressed {act_label}')
                    if len(recent_actions) > 16:
                        recent_actions.pop(0)

                    year_tracker.record_action(action)
                    year_tracker.save_index()
                    year_tracker.save_active_location()

                    ui.append_system(f"[AI Input]: {act_label}")
                    write_log(f"[AI Input]: {act_label}")
                    console_reader.send_text(action)
                    state["last_ruler_step_ts"] = time.time()
                    time.sleep(0.55)

                break

            ui.set_status("● Muted (/mute)" if state["muted"] else ("● AI Ruler Ready" if cfg.get("play_mode") == "ruler" else "● Ready"), "#98c379")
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

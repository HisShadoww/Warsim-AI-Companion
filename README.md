# Warsim AI Companion (`warsim_commentator.py`)

A lightweight, real-time AI co-ruler and couch companion overlay for **[Warsim: The Realm of Aslona](https://steampowered.com)**.

It reads the active Warsim console buffer directly via the Windows Console API (without interfering with your keyboard input) and runs a sleek, draggable, resizable `tkinter` overlay window where an LLM reacts to your kingdom's events, battles, Arena bets, throne room visitors, and annual reports.

## Features
- **Zero Input Interference**: Play Warsim normally in its native console window (or attach directly to an already running Steam instance so playtime and achievements still count).
- **Live Reactions & Smart Silence Filter**: Automatically comments on throne room visitors, Arena fights, exploration, diplomacy, and annual reports while staying quiet on repetitive back-navigation (`0) Exit`).
- **Full Annual Report Reader**: Automatically scans up to 1,000 lines of console scrollback when an Advanced/Simple Kingdom Report opens—and lets you paste specific lines into chat for focused discussion without re-summarizing the entire report.
- **Persistent Campaign Chronicle (`memory_<model>.txt`)**: Maintains an evolving campaign memory across sessions with an in-app viewer/editor and automatic backups in `memory_backups/`.
- **Multilingual Replies**: Keep the UI and game context in English while choosing any reply language (`English`, `Russian`, `Spanish`, `German`, `French`, `Ukrainian`, or custom).
- **Persona Presets & Custom Prompts**: Switch on the fly between *Default*, *Proud Rival*, *Dark Schemer*, *Chaotic Adventurer*, or write your own character prompt.
- **Works With Any OpenAI-Compatible API**: Tested with local **LM Studio** (Gemma, Artemis, Cydonia, etc.), Ollama, KoboldCPP, and cloud OpenAI-compatible endpoints. Optional **F5-TTS** voice synthesis (`off`, `whole`, `stream`) and global hotkey (`~`) to skip or refresh on the current screen.

## Quick Start (Windows)
1. Install Python 3.10+ and install the single dependency:
   ```bash
   pip install -r requirements.txt
   ```
2. Start your local LLM server (e.g., **LM Studio** on `http://127.0.0.1:1234`) or configure an API endpoint/key via the **⚙** button inside the app.
3. Run the companion:
   ```bash
   python warsim_commentator.py
   ```
   *(If Warsim is already running via Steam, it will attach automatically; otherwise it will locate or ask for `Warsim.exe`).*

## Chat Commands & Hotkeys
- **`~` (Tilde / Backtick)**: Global hotkey—instantly stops current speech/pause and refreshes commentary on the current game screen.
- **`/mute`** / **`/unmute`**: Toggle automatic screen reactions (in muted mode, the companion only replies when you message them directly).
- **`/clear`**: Clear the active campaign chronicle (with confirmation and automatic backup).

# Warsim AI Companion (`warsim-ai-companion`)

!\[Warsim AI Companion Screenshot](screenshot.png)

A lightweight, real-time AI couch companion and autonomous co-ruler overlay for [**Warsim: The Realm of Aslona**](https://steampowered.com).

It reads Warsim's native Windows console buffer directly via WinAPI (without interfering with your keyboard input) and runs a sleek, draggable, resizable `tkinter` overlay window. You can play yourself while your companion reacts on the couch—or flip a toggle to hand over the crown and let the AI govern the realm directly.

## Key Features

* **Two Switchable Modes on the Fly**:

  * **💬 Companion Mode (Default)**: You stay in full control while the AI reacts to throne room visitors, Arena fights, absurd procedural races, and your past choices, or answers questions in chat.
  * **👑 AI Ruler Mode**: Hand over the crown—the AI inputs keystrokes directly into the game console, tracks visited locations and Arena odds in a modular knowledge base (`knowledge\_<model>/`), manages a shopping wishlist across the year, and pauses to ask your opinion at forks.
* **Zero Input Interference \& Steam Support**: Attaches automatically to an already running Steam instance of `Warsim.exe` (keeping your Steam playtime and achievements intact) or launches the game cleanly if closed.
* **Full Annual Report Reader**: Automatically reads up to 1,000 lines of scrollback when an Advanced/Simple Kingdom Report opens—and lets you paste specific lines into chat for focused discussion without re-summarizing the entire report.
* **Persistent Campaign Chronicle (`memory\_<model>.txt`)**: Maintains an evolving campaign memory across sessions with an in-app viewer/editor and automatic backups in `memory\_backups/`.
* **Multilingual Replies**: Keep the UI and game context in English while choosing any reply language (`English`, `Russian`, `Spanish`, `German`, `French`, or custom).
* **Persona Presets \& Custom Prompts**: Switch on the fly between *Default*, *Proud Rival*, *Dark Schemer*, *Chaotic Adventurer*, or write your own character prompt.
* **Works With Any OpenAI-Compatible API**: Tested with local **LM Studio** (Gemma, Artemis, Cydonia, etc.), Ollama, KoboldCPP, and cloud OpenAI-compatible endpoints. Optional **F5-TTS** voice synthesis (`off`, `whole`, `stream`) and global hotkey (`\~`) to skip or refresh on the current screen.

## Quick Start (Windows)

### Option 1: Standalone `.exe` (No Python required)

1. Download **`WarsimAICompanion.exe`** from the [Releases](../../releases) page and place it in an empty folder (it will automatically create `warsim\_rules.txt`, settings, and campaign chronicle files next to itself).
2. Start your local LLM server (e.g., **LM Studio** on `http://127.0.0.1:1234`) or configure an API endpoint/key via the **⚙** button inside the app.
3. Run **`WarsimAICompanion.exe`**.
*(If Warsim is already running via Steam, it will attach automatically; otherwise it will locate or ask for `Warsim.exe`).*

### Option 2: Run from Python source

1. Install Python 3.10+ and install the single dependency:

```bash
   pip install -r requirements.txt
   ```

2. Run the script:

```bash
   python warsim\_commentator.py
   ```

## Chat Commands \& Hotkeys

* **`\~` (Tilde / Backtick)**: Global hotkey—instantly stops current speech/pause and refreshes commentary on the current game screen.
* **`/mute`** / **`/unmute`**: Toggle automatic screen reactions (in muted mode, the companion only replies when you message them directly).
* **`/clear`**: Clear the active campaign chronicle and reset the location knowledge base (with confirmation and automatic backup).


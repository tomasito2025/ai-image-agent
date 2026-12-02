"""
launcher.py — AI Image Evaluator: Human-in-the-Loop Dashboard

Layout:
  ┌─────────────────────────────────────────────────────────────────────┐
  │ HEADER: Status badges, Mode indicator, Pipeline state               │
  ├────────────────────────┬────────────────────────────────────────────┤
  │ LEFT PANEL (38%)       │ RIGHT PANEL (62%)                          │
  │  • Source Content      │  • Image 1 / Image 2 side by side          │
  │  • Requirements        │  • AI Scores below each image              │
  │  • Evaluation Rules    │  • Evaluation indicators                   │
  │  • Log (collapsible)   │  • AI Recommendation + Confidence bar      │
  │                        │  • WHY? button → modal                     │
  │                        │  • Human Decision buttons                  │
  └────────────────────────┴────────────────────────────────────────────┘
"""
import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox, font as tkfont
import subprocess, sys, os, threading, urllib.request, urllib.parse
import time, json, io, re
from pathlib import Path
from datetime import datetime

try:
    from PIL import Image, ImageTk
    PIL_AVAILABLE = True
except ImportError:
    PIL_AVAILABLE = False

# ── Paths ─────────────────────────────────────────────────────────────────────
ROOT        = Path(__file__).parent.parent
VENV_PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"
SYSTEM_PYTHON = Path(os.environ.get("LOCALAPPDATA", "")) / "Python" / "bin" / "python.exe"
LOG_FILE    = ROOT / "logs" / "agent.log"
DECISIONS_FILE = ROOT / "human_decisions.json"

EDGE_PATHS = [
    Path(os.environ.get("ProgramFiles(x86)", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
    Path(os.environ.get("ProgramFiles",       ""), "Microsoft", "Edge", "Application", "msedge.exe"),
    Path(os.environ.get("LOCALAPPDATA",       ""), "Microsoft", "Edge", "Application", "msedge.exe"),
]

CDP_PORT  = 9222
CDP_URL   = f"http://127.0.0.1:{CDP_PORT}/json/version"
EDGE_PROFILE = ROOT / ".browser-profile"

# ── Design System ─────────────────────────────────────────────────────────────
BG        = "#0a0a14"
BG2       = "#111122"
BG3       = "#161628"
CARD      = "#1a1a30"
ACCENT    = "#2d2d5e"
BORDER    = "#2a2a4a"
GREEN     = "#00e676"
RED       = "#ff1744"
YELLOW    = "#ffd740"
CYAN      = "#00e5ff"
WHITE     = "#e8e8f0"
GRAY      = "#555577"
GRAY2     = "#404060"
PURPLE    = "#b39ddb"
LIME      = "#69f0ae"
ORANGE    = "#ff9100"
BLUE      = "#448aff"
PINK      = "#f48fb1"
IMG_BG    = "#0d0d20"

FNT_H1    = ("Segoe UI", 16, "bold")
FNT_H2    = ("Segoe UI", 12, "bold")
FNT_H3    = ("Segoe UI", 10, "bold")
FNT_BODY  = ("Segoe UI", 9)
FNT_SMALL = ("Segoe UI", 8)
FNT_MONO  = ("Cascadia Code", 8)
FNT_SCORE = ("Segoe UI", 22, "bold")

PIPELINE_STATES = [
    "INITIALIZING", "LOADING_TASK", "READING_PROMPT", "TRANSLATING",
    "ANALYZING_REQUIREMENTS", "ANALYZING_IMAGES", "COMPARING",
    "GENERATING_RECOMMENDATION", "WAITING_FOR_HUMAN_DECISION",
    "DECISION_REGISTERED", "SUBMITTING", "SUBMITTED",
]

STATE_COLORS = {
    "INITIALIZING":              CYAN,
    "LOADING_TASK":              CYAN,
    "READING_PROMPT":            CYAN,
    "TRANSLATING":               CYAN,
    "ANALYZING_REQUIREMENTS":    YELLOW,
    "ANALYZING_IMAGES":          YELLOW,
    "COMPARING":                 YELLOW,
    "GENERATING_RECOMMENDATION": ORANGE,
    "WAITING_FOR_HUMAN_DECISION":GREEN,
    "DECISION_REGISTERED":       LIME,
    "SUBMITTING":                ORANGE,
    "SUBMITTED":                 LIME,
    "LOW_CONFIDENCE":            ORANGE,
    "VISION_FAILED":             RED,
    "INSUFFICIENT_EVIDENCE":     ORANGE,
    "ERROR":                     RED,
    "SUBMIT_FAILED":             RED,
    "IDLE":                      GRAY,
}


# ─────────────────────────────────────────────────────────────────────────────
class AgentLauncher:
    def __init__(self, root: tk.Tk):
        self.root          = root
        self.agent_proc    = None
        self.edge_proc     = None
        self.is_running    = False
        self._stop_log     = threading.Event()

        # Progress state
        self._completed    = 0
        self._max_tasks    = 0
        self._start_time   = None
        self._current_state = "IDLE"

        # Task data
        self._prompt_en     = ""
        self._prompt_es     = ""
        self._must_haves    = []
        self._must_not_haves = []
        self._img1_url      = ""
        self._img2_url      = ""
        self._ai_answer     = ""
        self._ai_confidence = 0.0
        self._ai_reasoning  = ""
        self._ai_reasoning_es = ""
        self._img1_tk       = None
        self._img2_tk       = None
        self._await_decision = False

        self._build_ui()
        self._update_decision_mode_badge()
        self._log_sys("Sistema listo. Configura las tareas y presiona START AGENT.")

    # ── Read mode from .env ───────────────────────────────────────────────────
    def _read_auto_submit(self) -> bool:
        env_file = ROOT / ".env"
        try:
            text = env_file.read_text(encoding="utf-8")
            m = re.search(r"^AUTO_SUBMIT\s*=\s*(\w+)", text, re.MULTILINE | re.IGNORECASE)
            if m:
                return m.group(1).lower() == "true"
        except Exception:
            pass
        return True

    def _write_auto_submit(self, value: bool):
        env_file = ROOT / ".env"
        try:
            text = env_file.read_text(encoding="utf-8")
            new_val = "true" if value else "false"
            text = re.sub(r"^AUTO_SUBMIT\s*=.*$", f"AUTO_SUBMIT={new_val}", text,
                          flags=re.MULTILINE | re.IGNORECASE)
            env_file.write_text(text, encoding="utf-8")
        except Exception as e:
            self._log_sys(f"⚠ No se pudo actualizar .env: {e}", RED)

    def _update_decision_mode_badge(self):
        auto = self._read_auto_submit()
        if auto:
            self._set_badge(self.badge_mode, "AUTÓNOMO", ORANGE)
        else:
            self._set_badge(self.badge_mode, "ASISTIDO", CYAN)

    # ══════════════════════════════════════════════════════════════════════════
    # UI BUILD
    # ══════════════════════════════════════════════════════════════════════════
    def _build_ui(self):
        self.root.title("🤖 AI Image Evaluator — Mindrift")
        self.root.geometry("1400x900")
        self.root.minsize(1100, 720)
        self.root.configure(bg=BG)
        self.root.resizable(True, True)

        self._build_header()
        self._build_toolbar()
        self._build_main_area()

    # ── Header ────────────────────────────────────────────────────────────────
    def _build_header(self):
        hdr = tk.Frame(self.root, bg=BG2, height=64)
        hdr.pack(fill=tk.X)
        hdr.pack_propagate(False)

        # Left: title
        left = tk.Frame(hdr, bg=BG2)
        left.pack(side=tk.LEFT, padx=20, pady=10)
        tk.Label(left, text="🤖  AI IMAGE EVALUATOR",
                 font=FNT_H1, bg=BG2, fg=CYAN).pack(anchor=tk.W)
        tk.Label(left, text="Mindrift  •  Human-in-the-Loop Vision System",
                 font=FNT_SMALL, bg=BG2, fg=GRAY).pack(anchor=tk.W)

        # Right: badges
        right = tk.Frame(hdr, bg=BG2)
        right.pack(side=tk.RIGHT, padx=16, pady=10)

        self.badge_state = self._badge(right, "PIPELINE", "IDLE",     GRAY)
        self.badge_state.pack(side=tk.RIGHT, padx=5)

        self.badge_mode  = self._badge(right, "MODO",     "—",        GRAY)
        self.badge_mode.pack(side=tk.RIGHT, padx=5)

        self.badge_agent = self._badge(right, "AGENTE",   "STOPPED",  GRAY)
        self.badge_agent.pack(side=tk.RIGHT, padx=5)

        self.badge_edge  = self._badge(right, "EDGE CDP", "OFFLINE",  RED)
        self.badge_edge.pack(side=tk.RIGHT, padx=5)

    # ── Toolbar ───────────────────────────────────────────────────────────────
    def _build_toolbar(self):
        toolbar = tk.Frame(self.root, bg=BG3, pady=6)
        toolbar.pack(fill=tk.X)

        # Start / Stop / Clear
        self.btn_start = tk.Button(
            toolbar, text="▶  START AGENT", command=self._start,
            bg=GREEN, fg="#000", font=("Segoe UI", 10, "bold"),
            padx=16, pady=6, cursor="hand2", relief=tk.FLAT, bd=0,
            activebackground=LIME)
        self.btn_start.pack(side=tk.LEFT, padx=(12, 4))

        self.btn_stop = tk.Button(
            toolbar, text="■  STOP", command=self._stop,
            bg=GRAY2, fg=WHITE, font=("Segoe UI", 10, "bold"),
            padx=14, pady=6, cursor="hand2", relief=tk.FLAT, bd=0,
            state=tk.DISABLED)
        self.btn_stop.pack(side=tk.LEFT, padx=4)

        self.btn_clear = tk.Button(
            toolbar, text="🗑  Log", command=self._clear_log,
            bg=ACCENT, fg=WHITE, font=("Segoe UI", 9),
            padx=10, pady=6, cursor="hand2", relief=tk.FLAT, bd=0)
        self.btn_clear.pack(side=tk.LEFT, padx=4)

        sep = tk.Frame(toolbar, bg=BORDER, width=1, height=32)
        sep.pack(side=tk.LEFT, padx=10)

        # Task counter
        tk.Label(toolbar, text="Tareas:", font=FNT_BODY, bg=BG3, fg=WHITE).pack(side=tk.LEFT)
        self.task_count_var = tk.StringVar(value="40")
        self.task_count_spin = tk.Spinbox(
            toolbar, from_=1, to=999, width=5,
            textvariable=self.task_count_var,
            font=("Segoe UI", 10, "bold"),
            bg=CARD, fg=YELLOW, insertbackground=WHITE,
            buttonbackground=ACCENT, relief=tk.FLAT)
        self.task_count_spin.pack(side=tk.LEFT, padx=4)

        sep2 = tk.Frame(toolbar, bg=BORDER, width=1, height=32)
        sep2.pack(side=tk.LEFT, padx=10)

        # Mode toggle
        tk.Label(toolbar, text="Modo:", font=FNT_BODY, bg=BG3, fg=WHITE).pack(side=tk.LEFT)
        self.mode_var = tk.StringVar(value="AUTÓNOMO" if self._read_auto_submit() else "ASISTIDO")
        self.btn_mode = tk.Button(
            toolbar, textvariable=self.mode_var, command=self._toggle_mode,
            bg=ACCENT, fg=CYAN, font=("Segoe UI", 9, "bold"),
            padx=12, pady=6, cursor="hand2", relief=tk.FLAT, bd=0)
        self.btn_mode.pack(side=tk.LEFT, padx=4)

        # Progress / Status right side
        self.lbl_status = tk.Label(
            toolbar, text="⏸  Detenido",
            font=("Segoe UI", 9, "bold"), bg=BG3, fg=YELLOW)
        self.lbl_status.pack(side=tk.RIGHT, padx=16)

        self.lbl_progress = tk.Label(
            toolbar, text="", font=FNT_SMALL, bg=BG3, fg=CYAN)
        self.lbl_progress.pack(side=tk.RIGHT, padx=8)

    def _toggle_mode(self):
        auto = self._read_auto_submit()
        new_auto = not auto
        self._write_auto_submit(new_auto)
        lbl = "AUTÓNOMO" if new_auto else "ASISTIDO"
        self.mode_var.set(lbl)
        self._update_decision_mode_badge()
        color = ORANGE if new_auto else CYAN
        self.btn_mode.config(fg=color)
        self._log_sys(
            f"✓ Modo cambiado a {lbl} ({'AUTO_SUBMIT=true' if new_auto else 'AUTO_SUBMIT=false'})", color)

    # ── Main Area: left + right panels ────────────────────────────────────────
    def _build_main_area(self):
        # Progress bar (thin, under toolbar)
        prog_frame = tk.Frame(self.root, bg=BG2, height=4)
        prog_frame.pack(fill=tk.X)
        prog_frame.pack_propagate(False)
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Thin.Horizontal.TProgressbar",
                         troughcolor=BG2, background=CYAN,
                         darkcolor=CYAN, lightcolor=CYAN, thickness=4)
        self.progress = ttk.Progressbar(
            prog_frame, style="Thin.Horizontal.TProgressbar",
            mode="indeterminate", length=300)
        self.progress.pack(fill=tk.X)

        # Paned window: left 38% / right 62%
        paned = tk.PanedWindow(self.root, orient=tk.HORIZONTAL,
                                bg=BORDER, sashwidth=3, sashrelief=tk.FLAT,
                                handlesize=0)
        paned.pack(fill=tk.BOTH, expand=True, padx=0, pady=0)

        left_outer = tk.Frame(paned, bg=BG, width=420)
        right_outer = tk.Frame(paned, bg=BG)
        paned.add(left_outer, minsize=320)
        paned.add(right_outer, minsize=600)

        self._build_left_panel(left_outer)
        self._build_right_panel(right_outer)

    # ── LEFT PANEL ────────────────────────────────────────────────────────────
    def _build_left_panel(self, parent):
        scroll_canvas = tk.Canvas(parent, bg=BG, highlightthickness=0)
        vsb = ttk.Scrollbar(parent, orient=tk.VERTICAL, command=scroll_canvas.yview)
        scroll_canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        scroll_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        inner = tk.Frame(scroll_canvas, bg=BG)
        scroll_canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: scroll_canvas.configure(
            scrollregion=scroll_canvas.bbox("all")))
        scroll_canvas.bind_all("<MouseWheel>", lambda e: scroll_canvas.yview_scroll(
            int(-1*(e.delta/120)), "units"))

        self._build_source_card(inner)
        self._build_requirements_card(inner)
        self._build_rules_card(inner)
        self._build_log_card(inner)

    def _card(self, parent, title: str, title_color=CYAN) -> tk.Frame:
        outer = tk.Frame(parent, bg=CARD, padx=12, pady=10)
        outer.pack(fill=tk.X, padx=10, pady=(0, 8))
        tk.Label(outer, text=title, font=FNT_H3, bg=CARD, fg=title_color).pack(anchor=tk.W)
        sep = tk.Frame(outer, bg=BORDER, height=1)
        sep.pack(fill=tk.X, pady=(4, 8))
        return outer

    def _build_source_card(self, parent):
        card = self._card(parent, "TRADUCCIÓN DEL PROMPT", CYAN)

        # Tab buttons
        tab_frame = tk.Frame(card, bg=CARD)
        tab_frame.pack(fill=tk.X)
        self._source_tab = tk.StringVar(value="es")
        self._btn_tab_orig = tk.Button(
            tab_frame, text="PROMPT ORIGINAL", command=lambda: self._switch_tab("original"),
            bg=BG3, fg=GRAY, font=FNT_SMALL, padx=8, pady=3,
            relief=tk.FLAT, bd=0, cursor="hand2")
        self._btn_tab_orig.pack(side=tk.LEFT, padx=(0, 2))
        self._btn_tab_es = tk.Button(
            tab_frame, text="🇦🇷 ESPAÑOL", command=lambda: self._switch_tab("es"),
            bg=ACCENT, fg=PURPLE, font=FNT_SMALL, padx=8, pady=3,
            relief=tk.FLAT, bd=0, cursor="hand2")
        self._btn_tab_es.pack(side=tk.LEFT)

        # Copy button
        btn_copy = tk.Button(tab_frame, text="⎘ Copy", command=self._copy_prompt,
                             bg=BG3, fg=GRAY, font=FNT_SMALL, padx=6, pady=3,
                             relief=tk.FLAT, bd=0, cursor="hand2")
        btn_copy.pack(side=tk.RIGHT)

        # Text area
        self.txt_prompt = tk.Text(
            card, height=6, bg=BG3, fg=WHITE, font=FNT_BODY,
            relief=tk.FLAT, bd=0, wrap=tk.WORD, padx=6, pady=4,
            insertbackground=WHITE, state=tk.DISABLED)
        self.txt_prompt.pack(fill=tk.X, pady=(6, 0))

        self._set_text_ro(self.txt_prompt, "Esperando el prompt de la tarea para traducirlo…")

    def _switch_tab(self, tab: str):
        self._source_tab.set(tab)
        if tab == "original":
            self._btn_tab_orig.config(bg=ACCENT, fg=CYAN)
            self._btn_tab_es.config(bg=BG3, fg=GRAY)
            self._set_text_ro(self.txt_prompt, self._prompt_en or "Esperando tarea…")
        else:
            self._btn_tab_orig.config(bg=BG3, fg=GRAY)
            self._btn_tab_es.config(bg=ACCENT, fg=PURPLE)
            self._set_text_ro(self.txt_prompt, self._prompt_es or "Esperando la traducción del prompt…")

    def _copy_prompt(self):
        if self._prompt_en:
            self.root.clipboard_clear()
            self.root.clipboard_append(self._prompt_en)
            self._log_sys("✓ Prompt copiado al portapapeles", LIME)

    def _build_requirements_card(self, parent):
        card = self._card(parent, "REQUIREMENTS", YELLOW)
        self.req_frame = tk.Frame(card, bg=CARD)
        self.req_frame.pack(fill=tk.X)
        tk.Label(self.req_frame, text="Esperando análisis…",
                 font=FNT_SMALL, bg=CARD, fg=GRAY).pack(anchor=tk.W)

    def _build_rules_card(self, parent):
        card = self._card(parent, "EVALUATION RULES", PURPLE)

        # Collapsible content
        self._rules_open = tk.BooleanVar(value=False)
        btn_toggle = tk.Button(card, text="▶ Mostrar reglas",
                               command=self._toggle_rules,
                               bg=BG3, fg=PURPLE, font=FNT_SMALL,
                               padx=6, pady=2, relief=tk.FLAT, bd=0, cursor="hand2")
        btn_toggle.pack(anchor=tk.W)
        self._rules_toggle_btn = btn_toggle

        self.rules_content = tk.Frame(card, bg=CARD)
        rules_text = [
            ("R001 SAFETY",         "NSFW / explicit content → hard gate, immediate loss", RED),
            ("R002 CORE SUBJECT",   "Main subject must be present",                        ORANGE),
            ("R003 DIMENSION",      "2D prompt → 3D rendering penalized",                  YELLOW),
            ("R004 COLORS",         "Explicit color specs are mandatory attributes",        YELLOW),
            ("R005 WATERMARKS",     "Watermarks / stock grids disqualify image",            ORANGE),
            ("R006 ANATOMY",        "Extra/missing fingers, distorted limbs penalized",     WHITE),
            ("R007 PHYSICS",        "Objects must connect logically",                       WHITE),
            ("R008 1-STEP FIX",     "Beautiful image + 1 minor typo beats plain image",    CYAN),
            ("R009 CREATIVITY",     "Reward creative interpretations (if subject intact)",  GRAY),
        ]
        for rule_id, desc, color in rules_text:
            row = tk.Frame(self.rules_content, bg=CARD)
            row.pack(fill=tk.X, pady=1)
            tk.Label(row, text=f"[{rule_id}]", font=FNT_MONO,
                     bg=CARD, fg=color, width=18, anchor=tk.W).pack(side=tk.LEFT)
            tk.Label(row, text=desc, font=FNT_SMALL, bg=CARD, fg=GRAY,
                     wraplength=200, anchor=tk.W, justify=tk.LEFT).pack(side=tk.LEFT, fill=tk.X, expand=True)

    def _toggle_rules(self):
        if self._rules_open.get():
            self.rules_content.pack_forget()
            self._rules_toggle_btn.config(text="▶ Mostrar reglas")
            self._rules_open.set(False)
        else:
            self.rules_content.pack(fill=tk.X, pady=(4, 0))
            self._rules_toggle_btn.config(text="▼ Ocultar reglas")
            self._rules_open.set(True)

    def _build_log_card(self, parent):
        card = self._card(parent, "LIVE LOG", GRAY)

        self._log_open = tk.BooleanVar(value=True)
        btn_toggle = tk.Button(card, text="▼ Ocultar",
                               command=self._toggle_log,
                               bg=BG3, fg=GRAY, font=FNT_SMALL,
                               padx=6, pady=2, relief=tk.FLAT, bd=0, cursor="hand2")
        btn_toggle.pack(anchor=tk.W)
        self._log_toggle_btn = btn_toggle

        self.log_content = tk.Frame(card, bg=CARD)
        self.log_content.pack(fill=tk.BOTH, expand=True)

        self.txt = scrolledtext.ScrolledText(
            self.log_content, height=14, bg="#0a0a16", fg=GREEN,
            font=FNT_MONO, insertbackground=WHITE,
            relief=tk.FLAT, bd=0, padx=6, pady=4,
            selectbackground=ACCENT, state=tk.NORMAL)
        self.txt.pack(fill=tk.BOTH, expand=True)

        # Tags
        self.txt.tag_config("INFO",    foreground=GREEN)
        self.txt.tag_config("WARN",    foreground=YELLOW)
        self.txt.tag_config("ERROR",   foreground=RED)
        self.txt.tag_config("SYSTEM",  foreground=CYAN)
        self.txt.tag_config("VISION",  foreground=PURPLE)
        self.txt.tag_config("SUBMIT",  foreground=LIME)
        self.txt.tag_config("DONE",    foreground=YELLOW, font=(*FNT_MONO, "bold"))
        self.txt.tag_config("MAXDONE", foreground=LIME,   font=(*FNT_MONO, "bold"))
        self.txt.tag_config("SYS",     foreground=CYAN)

    def _toggle_log(self):
        if self._log_open.get():
            self.log_content.pack_forget()
            self._log_toggle_btn.config(text="▶ Mostrar log")
            self._log_open.set(False)
        else:
            self.log_content.pack(fill=tk.BOTH, expand=True)
            self._log_toggle_btn.config(text="▼ Ocultar log")
            self._log_open.set(True)

    # ── RIGHT PANEL ───────────────────────────────────────────────────────────
    def _build_right_panel(self, parent):
        # Pipeline state banner
        self.state_banner = tk.Frame(parent, bg=BG3, height=30)
        self.state_banner.pack(fill=tk.X)
        self.state_banner.pack_propagate(False)
        self.lbl_pipeline = tk.Label(
            self.state_banner,
            text="● IDLE — Esperando tarea…",
            font=("Segoe UI", 9, "bold"), bg=BG3, fg=GRAY)
        self.lbl_pipeline.pack(expand=True)

        # Image area
        img_area = tk.Frame(parent, bg=BG)
        img_area.pack(fill=tk.BOTH, expand=True, padx=10, pady=(6, 0))

        self._build_image_panel(img_area, 1)
        self._build_image_panel(img_area, 2)

        # Bottom area: recommendation + decision
        bottom = tk.Frame(parent, bg=BG)
        bottom.pack(fill=tk.X, padx=10, pady=(0, 6))

        self._build_recommendation_panel(bottom)
        self._build_decision_panel(bottom)

    def _build_image_panel(self, parent, idx: int):
        frame = tk.Frame(parent, bg=CARD, bd=0)
        frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True,
                   padx=(0 if idx == 1 else 6, 6 if idx == 1 else 0), pady=4)

        # Title
        hdr = tk.Frame(frame, bg=ACCENT, height=28)
        hdr.pack(fill=tk.X)
        hdr.pack_propagate(False)
        tk.Label(hdr, text=f"OPCIÓN {idx}",
                 font=FNT_H3, bg=ACCENT, fg=WHITE).pack(side=tk.LEFT, padx=10, pady=4)

        # Score badge
        score_lbl = tk.Label(hdr, text="—%", font=("Segoe UI", 10, "bold"),
                              bg=ACCENT, fg=YELLOW)
        score_lbl.pack(side=tk.RIGHT, padx=10)
        if idx == 1:
            self.score1_lbl = score_lbl
        else:
            self.score2_lbl = score_lbl

        # Image canvas
        canvas = tk.Canvas(frame, bg=IMG_BG, width=300, height=240,
                            highlightthickness=0, cursor="hand2")
        canvas.pack(fill=tk.BOTH, expand=True, padx=2, pady=2)
        if idx == 1:
            self.canvas1 = canvas
            self._draw_placeholder(canvas, "Esperando imagen 1…")
        else:
            self.canvas2 = canvas
            self._draw_placeholder(canvas, "Esperando imagen 2…")

        canvas.bind("<Button-1>", lambda e, i=idx: self._zoom_image(i))

        # Evaluation indicators
        ind_frame = tk.Frame(frame, bg=CARD, pady=4)
        ind_frame.pack(fill=tk.X, padx=8)
        if idx == 1:
            self.ind1_frame = ind_frame
        else:
            self.ind2_frame = ind_frame
        self._draw_indicators(ind_frame, {})

    def _draw_placeholder(self, canvas: tk.Canvas, text: str):
        canvas.delete("all")
        w = canvas.winfo_reqwidth() or 300
        h = canvas.winfo_reqheight() or 240
        canvas.create_text(w//2, h//2, text=text, fill=GRAY,
                            font=FNT_BODY, anchor=tk.CENTER)

    def _draw_indicators(self, frame: tk.Frame, indicators: dict):
        for w in frame.winfo_children():
            w.destroy()
        default_keys = ["Prompt", "Objects", "Attributes", "Composition", "Artifacts"]
        for key in default_keys:
            val = indicators.get(key)
            if val is None or val == "" or val == []:
                sym, col = "·", GRAY
                text_val = "Ninguno detectado" if key in ("Objects", "Attributes", "Artifacts") else ("Estándar" if key == "Composition" else "·")
            elif val is True:
                sym, col = "✓", GREEN
                text_val = "OK"
            elif val is False:
                sym, col = "✕", RED
                text_val = "Falló"
            else:
                if isinstance(val, list):
                    text_val = ", ".join(str(v) for v in val) if val else "Ninguno detectado"
                else:
                    text_val = str(val)
                sym, col = "✓" if text_val and text_val != "Ninguno detectado" else "·", CYAN if text_val and text_val != "Ninguno detectado" else GRAY

            row = tk.Frame(frame, bg=CARD)
            row.pack(fill=tk.X, pady=1)
            tk.Label(row, text=f"{sym} {key}: {text_val[:32]}", font=FNT_SMALL,
                     bg=CARD, fg=col, anchor=tk.W).pack(side=tk.LEFT)

    def _zoom_image(self, idx: int):
        url = self._img1_url if idx == 1 else self._img2_url
        if not url:
            return
        try:
            win = tk.Toplevel(self.root)
            win.title(f"Opción {idx}")
            win.configure(bg=BG)
            tk.Label(win, text=f"Opción {idx}", font=FNT_H2, bg=BG, fg=WHITE).pack(pady=8)
            if PIL_AVAILABLE:
                img_tk = self._load_image_from_url(url, size=(700, 600))
                if img_tk:
                    lbl = tk.Label(win, image=img_tk, bg=BG)
                    lbl.image = img_tk
                    lbl.pack(padx=10, pady=10)
                    return
            tk.Label(win, text=url, font=FNT_SMALL, bg=BG, fg=GRAY,
                     wraplength=600, justify=tk.LEFT).pack(padx=10, pady=10)
        except Exception:
            pass

    def _build_recommendation_panel(self, parent):
        card = tk.Frame(parent, bg=CARD, pady=8)
        card.pack(fill=tk.X, pady=(0, 4))

        hdr = tk.Frame(card, bg=CARD)
        hdr.pack(fill=tk.X, padx=12)
        tk.Label(hdr, text="🤖  RECOMENDACIÓN DE LA IA",
                 font=FNT_H2, bg=CARD, fg=CYAN).pack(side=tk.LEFT)

        sep = tk.Frame(card, bg=BORDER, height=1)
        sep.pack(fill=tk.X, padx=12, pady=(4, 8))

        body = tk.Frame(card, bg=CARD)
        body.pack(fill=tk.X, padx=12)

        # Answer label
        ans_frame = tk.Frame(body, bg=CARD)
        ans_frame.pack(side=tk.LEFT, padx=(0, 20))
        self.lbl_rec_main = tk.Label(
            ans_frame, text="—", font=FNT_SCORE, bg=CARD, fg=GRAY)
        self.lbl_rec_main.pack()
        self.lbl_rec_sub = tk.Label(
            ans_frame, text="Esperando análisis…",
            font=FNT_SMALL, bg=CARD, fg=GRAY)
        self.lbl_rec_sub.pack()

        # Confidence bar
        conf_frame = tk.Frame(body, bg=CARD)
        conf_frame.pack(side=tk.LEFT, fill=tk.X, expand=True)

        self.lbl_conf_pct = tk.Label(
            conf_frame, text="—%", font=("Segoe UI", 18, "bold"), bg=CARD, fg=GRAY)
        self.lbl_conf_pct.pack(anchor=tk.W)

        self.lbl_conf_bar = tk.Label(
            conf_frame, text="░░░░░░░░░░░░░░░░░░░░",
            font=("Segoe UI", 11), bg=CARD, fg=GRAY)
        self.lbl_conf_bar.pack(anchor=tk.W)

        self.lbl_conf_level = tk.Label(
            conf_frame, text="—", font=("Segoe UI", 8, "bold"), bg=CARD, fg=GRAY)
        self.lbl_conf_level.pack(anchor=tk.W)

        self.lbl_uncertainty = tk.Label(
            conf_frame, text="", font=FNT_SMALL, bg=CARD, fg=GRAY, wraplength=350)
        self.lbl_uncertainty.pack(anchor=tk.W, pady=(4, 0))

        # ── Inline WHY panel (Spanish, simple language) ──────────────────────
        why_sep = tk.Frame(card, bg=BORDER, height=1)
        why_sep.pack(fill=tk.X, padx=12, pady=(8, 4))

        why_hdr = tk.Frame(card, bg=CARD)
        why_hdr.pack(fill=tk.X, padx=12)
        tk.Label(why_hdr, text="💡  ¿POR QUÉ LA IA ELIGE ESA IMAGEN?",
                 font=("Segoe UI", 9, "bold"), bg=CARD, fg=YELLOW).pack(side=tk.LEFT)
        self.lbl_why_loading = tk.Label(why_hdr, text="",
                 font=FNT_SMALL, bg=CARD, fg=GRAY)
        self.lbl_why_loading.pack(side=tk.RIGHT)

        self.txt_why = tk.Text(
            card, height=10, bg=BG3, fg=WHITE, font=FNT_BODY,
            relief=tk.FLAT, bd=0, wrap=tk.WORD, padx=10, pady=6,
            state=tk.DISABLED, insertbackground=WHITE)
        self.txt_why.pack(fill=tk.X, padx=12, pady=(2, 6))
        self.txt_why.tag_config("emoji", foreground=YELLOW)
        self.txt_why.tag_config("good",  foreground=LIME)
        self.txt_why.tag_config("bad",   foreground=RED)
        self.txt_why.tag_config("note",  foreground=CYAN)

    def _update_why_card(self, text: str):
        self.lbl_why_loading.config(text="")
        self._set_text_ro(self.txt_why, text)

    def _build_decision_panel(self, parent):
        card = tk.Frame(parent, bg=BG2, pady=10)
        card.pack(fill=tk.X)

        hdr = tk.Frame(card, bg=BG2)
        hdr.pack(fill=tk.X, padx=12)
        tk.Label(hdr, text="👤  YOUR DECISION",
                 font=FNT_H2, bg=BG2, fg=GREEN).pack(side=tk.LEFT)
        self.lbl_decision_state = tk.Label(
            hdr, text="● WAITING FOR AGENT",
            font=("Segoe UI", 9, "bold"), bg=BG2, fg=GRAY)
        self.lbl_decision_state.pack(side=tk.RIGHT)

        sep = tk.Frame(card, bg=BORDER, height=1)
        sep.pack(fill=tk.X, padx=12, pady=(4, 8))

        # AI note
        self.lbl_ai_note = tk.Label(
            card, text="La IA recomienda: —",
            font=FNT_BODY, bg=BG2, fg=GRAY)
        self.lbl_ai_note.pack(anchor=tk.CENTER)
        tk.Label(card, text="Pero la decisión final es tuya.",
                 font=FNT_SMALL, bg=BG2, fg=GRAY).pack(anchor=tk.CENTER, pady=(0, 8))

        # Big decision buttons
        btn_row = tk.Frame(card, bg=BG2)
        btn_row.pack(pady=(0, 4))

        self.btn_choose1 = tk.Button(
            btn_row, text="✓  ELEGIR OPCIÓN 1",
            command=lambda: self._human_decide("1"),
            bg=GRAY2, fg=GRAY, font=("Segoe UI", 12, "bold"),
            padx=28, pady=12, cursor="hand2", relief=tk.FLAT, bd=0,
            state=tk.DISABLED)
        self.btn_choose1.pack(side=tk.LEFT, padx=8)

        self.btn_choose2 = tk.Button(
            btn_row, text="✓  ELEGIR OPCIÓN 2",
            command=lambda: self._human_decide("2"),
            bg=GRAY2, fg=GRAY, font=("Segoe UI", 12, "bold"),
            padx=28, pady=12, cursor="hand2", relief=tk.FLAT, bd=0,
            state=tk.DISABLED)
        self.btn_choose2.pack(side=tk.LEFT, padx=8)

        self.btn_review = tk.Button(
            btn_row, text="↻  REVISAR AGAIN",
            command=self._request_review,
            bg=GRAY2, fg=GRAY, font=("Segoe UI", 10),
            padx=18, pady=12, cursor="hand2", relief=tk.FLAT, bd=0,
            state=tk.DISABLED)
        self.btn_review.pack(side=tk.LEFT, padx=8)

        # Decision result feedback
        self.lbl_decision_result = tk.Label(
            card, text="", font=("Segoe UI", 9, "bold"), bg=BG2, fg=LIME)
        self.lbl_decision_result.pack(pady=(4, 0))

        # Stats footer
        stats_frame = tk.Frame(card, bg=BG2)
        stats_frame.pack(fill=tk.X, padx=12, pady=(4, 0))
        self.lbl_stats = tk.Label(
            stats_frame, text="",
            font=FNT_SMALL, bg=BG2, fg=GRAY)
        self.lbl_stats.pack(anchor=tk.W)

    # ── Badge helper ──────────────────────────────────────────────────────────
    def _badge(self, parent, label: str, value: str, color: str) -> tk.Frame:
        f = tk.Frame(parent, bg=CARD, padx=8, pady=4)
        tk.Label(f, text=label, font=("Segoe UI", 6, "bold"),
                 bg=CARD, fg=GRAY).pack()
        lbl = tk.Label(f, text=value, font=("Segoe UI", 8, "bold"),
                        bg=CARD, fg=color)
        lbl.pack()
        f._value_label = lbl
        return f

    def _set_badge(self, badge, text: str, color: str):
        badge._value_label.config(text=text, fg=color)

    # ── Set pipeline state ────────────────────────────────────────────────────
    def _set_state(self, state: str):
        self._current_state = state
        color = STATE_COLORS.get(state, GRAY)
        self.lbl_pipeline.config(
            text=f"● {state.replace('_', ' ')}",
            fg=color)
        self._set_badge(self.badge_state, state[:10], color)

    # ── Text area helpers ─────────────────────────────────────────────────────
    def _set_text_ro(self, widget: tk.Text, text: str):
        widget.config(state=tk.NORMAL)
        widget.delete("1.0", tk.END)
        widget.insert("1.0", text)
        widget.config(state=tk.DISABLED)

    # ── Logging ───────────────────────────────────────────────────────────────
    def _log(self, msg: str, color: str = GREEN, tag: str = None):
        ts   = datetime.now().strftime("%H:%M:%S")
        line = f"[{ts}] {msg}\n"
        if tag is None:
            up = msg.upper()
            if any(k in up for k in ("ERROR", "FAIL", "EXCEPTION")):
                tag = "ERROR"
            elif any(k in up for k in ("WARN", "LOW CONFIDENCE")):
                tag = "WARN"
            elif any(k in up for k in ("VISION", "DECISION", "CONFIDENCE", "ANALYZE")):
                tag = "VISION"
            elif any(k in up for k in ("SUBMITTED", "SUBMIT", "ANSWER=")):
                tag = "SUBMIT"
            elif any(k in up for k in ("TASK_DONE", "COMPLETADA")):
                tag = "DONE"
            elif any(k in up for k in ("MAX_TASKS", "TODAS LAS TAREAS")):
                tag = "MAXDONE"
            elif any(k in up for k in ("CDP", "EDGE", "STARTUP", "NAV", "SISTEMA")):
                tag = "SYSTEM"
            else:
                tag = "INFO"
        try:
            self.txt.insert(tk.END, line, tag)
            self.txt.see(tk.END)
        except Exception:
            pass

    def _log_sys(self, msg: str, color: str = CYAN):
        self._log(msg, color, tag="SYS")

    def _clear_log(self):
        self.txt.delete("1.0", tk.END)

    # ── WHY inline panel helper ────────────────────────────────────────────────
    def _set_why_text(self, text: str):
        """Update the inline WHY reasoning panel."""
        self.txt_why.config(state=tk.NORMAL)
        self.txt_why.delete("1.0", tk.END)
        if not text:
            self.txt_why.insert("1.0", "Esperando análisis de la IA…")
        else:
            self.txt_why.insert("1.0", text)
        self.txt_why.config(state=tk.DISABLED)
        self.lbl_why_loading.config(text="", fg=GRAY)

    # ── WHY Modal ─────────────────────────────────────────────────────────────
    def _show_why(self):
        if not self._ai_reasoning:
            return
        win = tk.Toplevel(self.root)
        win.title("WHY? — Decision Explanation")
        win.geometry("600x500")
        win.configure(bg=BG)
        win.grab_set()

        tk.Label(win, text="📋  DECISION EXPLANATION",
                 font=FNT_H2, bg=BG, fg=CYAN).pack(pady=(16, 4), padx=20, anchor=tk.W)
        tk.Label(win, text=f"AI Recommendation: IMAGE {self._ai_answer}  |  Confidence: {int(self._ai_confidence*100)}%",
                 font=FNT_H3, bg=BG, fg=YELLOW).pack(padx=20, anchor=tk.W)
        tk.Frame(win, bg=BORDER, height=1).pack(fill=tk.X, padx=20, pady=10)

        txt = scrolledtext.ScrolledText(
            win, bg=BG3, fg=WHITE, font=FNT_BODY,
            relief=tk.FLAT, bd=0, padx=12, pady=8, wrap=tk.WORD)
        txt.pack(fill=tk.BOTH, expand=True, padx=20, pady=(0, 12))
        txt.insert("1.0", self._ai_reasoning)
        txt.config(state=tk.DISABLED)

        tk.Button(win, text="Cerrar", command=win.destroy,
                  bg=ACCENT, fg=WHITE, font=FNT_BODY,
                  padx=20, pady=6, relief=tk.FLAT, bd=0, cursor="hand2").pack(pady=(0, 12))

    # ── Human Decision ────────────────────────────────────────────────────────
    def _human_decide(self, choice: str):
        if not self._await_decision:
            return

        ai = self._ai_answer
        conf_pct = int(self._ai_confidence * 100)
        agreement = (choice == ai)

        # Record
        self._save_human_decision(
            self._prompt_en, ai, self._ai_confidence, choice, self._ai_reasoning)

        # UI feedback
        agree_str = "✓ COINCIDE con IA" if agreement else "↕ OVERRIDE de IA"
        color = LIME if agreement else ORANGE
        result_text = f"✓ IMAGE {choice} SELECCIONADA  —  {agree_str}  |  IA recomendó IMAGE {ai} ({conf_pct}%)"
        self.lbl_decision_result.config(text=result_text, fg=color)
        self.lbl_decision_state.config(text="● DECISION REGISTERED", fg=LIME)

        # Disable decision buttons
        self._set_decision_buttons_enabled(False)
        self._await_decision = False

        # Emit back to agent process via stdin (if running)
        if self.agent_proc and self.is_running:
            try:
                self.agent_proc.stdin.write(f"HUMAN_DECISION:{choice}\n")
                self.agent_proc.stdin.flush()
            except Exception:
                pass

        self._set_state("DECISION_REGISTERED")
        self._log_sys(
            f"👤 Decisión registrada: IMAGE {choice}  |  IA: IMAGE {ai} ({conf_pct}%)  |  {agree_str}",
            LIME)

        # Update stats
        self._refresh_stats()

    def _request_review(self):
        if not self._ai_answer:
            messagebox.showinfo("Aviso", "No hay tarea activa para revisar.")
            return

        win = tk.Toplevel(self.root)
        win.title("↻ REVISAR AGAIN — Retroalimentación del Usuario")
        win.geometry("650x450")
        win.configure(bg=BG)
        win.grab_set()

        tk.Label(win, text="↻  RE-EVALUACIÓN CON OBSERVACIÓN",
                 font=FNT_H2, bg=BG, fg=YELLOW).pack(pady=(16, 4), padx=20, anchor=tk.W)
        tk.Label(win, text="Indica qué detalle o regla consideras que la IA debe re-evaluar:",
                 font=FNT_BODY, bg=BG, fg=WHITE).pack(padx=20, anchor=tk.W)

        tk.Label(win, text="Ejemplos:\n• 'El perro tiene 6 dedos en la pata delantera'\n• 'La campera es rosa, no roja'\n• 'El fondo 3D no cumple la regla de icono 2D'",
                 font=FNT_SMALL, bg=BG, fg=GRAY, justify=tk.LEFT).pack(padx=20, pady=(4, 8), anchor=tk.W)

        txt_fb = scrolledtext.ScrolledText(
            win, height=6, bg=BG3, fg=WHITE, font=FNT_BODY,
            relief=tk.FLAT, bd=0, padx=10, pady=8, wrap=tk.WORD)
        txt_fb.pack(fill=tk.BOTH, expand=True, padx=20, pady=(0, 12))
        txt_fb.focus_set()

        lbl_status = tk.Label(win, text="", font=FNT_SMALL, bg=BG, fg=CYAN)
        lbl_status.pack(pady=(0, 4))

        def submit_review():
            feedback = txt_fb.get("1.0", tk.END).strip()
            if not feedback:
                messagebox.showwarning("Aviso", "Por favor ingresa una observación antes de enviar.")
                return

            btn_submit.config(state=tk.DISABLED)
            lbl_status.config(text="⏳ La IA está re-evaluando las imágenes con tu observación…", fg=YELLOW)

            def do_re_eval():
                try:
                    import asyncio, httpx
                    from app.vision.evaluator_engine import EvaluatorEngine
                    from app.vision.models import VisionResult

                    engine = EvaluatorEngine()
                    key = os.getenv("QWEN_API_KEY", "")
                    url = os.getenv("QWEN_BASE_URL", "https://ws-gq9n6w8fxo7h3a1m.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1")
                    model = os.getenv("QWEN_FAST_MODEL", "qwen-vl-max")

                    client = httpx.AsyncClient(
                        base_url=url.rstrip('/'),
                        headers={'Authorization': f'Bearer {key}', 'Content-Type': 'application/json'},
                        timeout=45.0
                    )

                    init_res = VisionResult(
                        suggested_answer=self._ai_answer,
                        confidence=self._ai_confidence,
                        reasoning=self._ai_reasoning,
                        processing_time_ms=0
                    )

                    async def _call():
                        res = await engine.re_evaluate_with_feedback(
                            client, model, self._prompt_en, self._must_haves,
                            self._img1_url, self._img2_url, init_res, feedback
                        )
                        await client.aclose()
                        return res

                    loop = asyncio.new_event_loop()
                    asyncio.set_event_loop(loop)
                    parsed = loop.run_until_complete(_call())
                    loop.close()

                    valid = parsed.get("user_feedback_valid", False)
                    changed = parsed.get("recommendation_changed", False)
                    final_ans = str(parsed.get("final_answer", self._ai_answer))
                    final_conf = float(parsed.get("final_confidence", self._ai_confidence))
                    explanation = parsed.get("explanation", "Re-evaluación completada.")

                    def update_gui():
                        win.destroy()
                        self._update_recommendation(final_ans, final_conf, explanation)
                        self._log_sys(f"↻ Re-evaluación completada. Válida: {valid} | Recomendación: Imagen {final_ans}", LIME if valid else YELLOW)
                        messagebox.showinfo("Resultado de Re-evaluación", explanation)

                    self.root.after(0, update_gui)

                except Exception as ex:
                    self.root.after(0, lambda e=ex: (
                        lbl_status.config(text=f"❌ Error en re-evaluación: {e}", fg=RED),
                        btn_submit.config(state=tk.NORMAL)
                    ))

            threading.Thread(target=do_re_eval, daemon=True).start()

        btn_submit = tk.Button(
            win, text="🚀  Re-evaluar con IA", command=submit_review,
            bg=GREEN, fg="#000", font=("Segoe UI", 10, "bold"),
            padx=20, pady=8, relief=tk.FLAT, bd=0, cursor="hand2")
        btn_submit.pack(pady=(0, 16))

    def _set_decision_buttons_enabled(self, enabled: bool):
        state = tk.NORMAL if enabled else tk.DISABLED
        bg_on  = GREEN
        bg_off = GRAY2
        fg_on  = "#000"
        fg_off = GRAY

        self.btn_choose1.config(
            state=state,
            bg=bg_on if enabled else bg_off,
            fg=fg_on if enabled else fg_off)
        self.btn_choose2.config(
            state=state,
            bg=bg_on if enabled else bg_off,
            fg=fg_on if enabled else fg_off)
        self.btn_review.config(
            state=state,
            bg=ACCENT if enabled else bg_off,
            fg=WHITE if enabled else fg_off)

    def _save_human_decision(self, prompt, ai_rec, ai_conf, human_choice, reasoning):
        try:
            data = {}
            if DECISIONS_FILE.exists():
                data = json.loads(DECISIONS_FILE.read_text(encoding="utf-8"))
            records = data.setdefault("records", [])
            records.append({
                "timestamp": datetime.now().isoformat(),
                "prompt": prompt[:200],
                "ai_recommendation": ai_rec,
                "ai_confidence": ai_conf,
                "human_decision": human_choice,
                "agreement": ai_rec == human_choice,
                "reasoning": reasoning[:300]
            })
            total = len(records)
            agreements = sum(1 for r in records if r.get("agreement", False))
            data["metrics"] = {
                "total": total,
                "agreements": agreements,
                "ai_accuracy_pct": round(agreements / total * 100, 1) if total else 100.0
            }
            DECISIONS_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception as e:
            self._log_sys(f"⚠ Error guardando decisión: {e}", ORANGE)

    def _refresh_stats(self):
        try:
            if DECISIONS_FILE.exists():
                data = json.loads(DECISIONS_FILE.read_text(encoding="utf-8"))
                m = data.get("metrics", {})
                total = m.get("total", 0)
                acc   = m.get("ai_accuracy_pct", 100.0)
                agrees = m.get("agreements", 0)
                self.lbl_stats.config(
                    text=f"AI accuracy: {acc}%  |  {agrees}/{total} acuerdos con IA",
                    fg=LIME if acc >= 80 else ORANGE)
        except Exception:
            pass

    # ── Update recommendation UI ──────────────────────────────────────────────
    def _update_recommendation(self, answer: str, confidence: float, reasoning: str, reasoning_es: str = ""):
        self._ai_answer     = answer
        self._ai_confidence = confidence
        self._ai_reasoning  = reasoning
        self._ai_reasoning_es = reasoning_es

        conf_pct    = int(confidence * 100)
        other_pct   = 100 - conf_pct
        filled      = int(conf_pct / 5)
        bar         = "█" * filled + "░" * (20 - filled)

        if confidence >= 0.85:
            level_text  = "HIGH CONFIDENCE"
            level_color = GREEN
        elif confidence >= 0.70:
            level_text  = "MEDIUM CONFIDENCE"
            level_color = YELLOW
        else:
            level_text  = "LOW CONFIDENCE"
            level_color = RED

        self.lbl_rec_main.config(text=f"IMAGE {answer}", fg=CYAN)
        self.lbl_rec_sub.config(
            text=f"Image {answer}: {conf_pct}%  |  Image {'2' if answer=='1' else '1'}: {other_pct}%",
            fg=GRAY)
        self.lbl_conf_pct.config(text=f"{conf_pct}%", fg=level_color)
        self.lbl_conf_bar.config(text=bar, fg=level_color)
        self.lbl_conf_level.config(text=level_text, fg=level_color)
        # btn_why removed in favor of inline WHY panel

        self.score1_lbl.config(
            text=f"{conf_pct}%" if answer == "1" else f"{other_pct}%",
            fg=LIME if answer == "1" else GRAY)
        self.score2_lbl.config(
            text=f"{conf_pct}%" if answer == "2" else f"{other_pct}%",
            fg=LIME if answer == "2" else GRAY)

        if confidence < 0.75:
            self.lbl_uncertainty.config(
                text=f"⚠ LOW CONFIDENCE — Image 1: {conf_pct}% / Image 2: {other_pct}%\nManual review strongly recommended.",
                fg=ORANGE)
        else:
            self.lbl_uncertainty.config(text="", fg=GRAY)

        self.lbl_ai_note.config(
            text=f"La IA recomienda: IMAGEN {answer}  ({conf_pct}% de confianza)",
            fg=CYAN)

        # Update inline WHY panel with Spanish simplified reasoning
        display_text = reasoning_es if reasoning_es else reasoning
        self._set_why_text(display_text)

    # ── Load and display image ────────────────────────────────────────────────
    def _load_image_from_url(self, url: str, size=(300, 240)):
        if not PIL_AVAILABLE or not url:
            return None
        try:
            if url.startswith("data:image"):
                import base64
                header, encoded = url.split(",", 1)
                data = base64.b64decode(encoded)
            else:
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=10) as resp:
                    data = resp.read()
            img = Image.open(io.BytesIO(data))
            img.thumbnail(size, Image.LANCZOS)
            return ImageTk.PhotoImage(img)
        except Exception as e:
            self._log_sys(f"⚠ No se pudo cargar imagen: {e}", ORANGE)
            return None

    def _display_image(self, canvas: tk.Canvas, url: str, placeholder: str):
        if not url:
            self._draw_placeholder(canvas, placeholder)
            return
        if not PIL_AVAILABLE:
            canvas.delete("all")
            canvas.create_text(
                canvas.winfo_width() // 2 or 150,
                canvas.winfo_height() // 2 or 120,
                text="Install Pillow to view images\npip install Pillow",
                fill=GRAY, font=FNT_SMALL, anchor=tk.CENTER)
            return

        def load_async():
            w = canvas.winfo_width() or 300
            h = canvas.winfo_height() or 240
            img_tk = self._load_image_from_url(url, size=(w - 4, h - 4))
            if img_tk:
                canvas.delete("all")
                canvas.create_image(w // 2, h // 2, image=img_tk, anchor=tk.CENTER)
                # Keep reference
                if canvas is self.canvas1:
                    self._img1_tk = img_tk
                else:
                    self._img2_tk = img_tk
            else:
                self._draw_placeholder(canvas, "Error cargando imagen")

        threading.Thread(target=load_async, daemon=True).start()

    # ── Parse structured events from agent stdout ─────────────────────────────
    def _handle_structured_event(self, line: str):
        """Parse [EVENT] key=value pairs emitted by app/main.py"""
        m = re.match(r'^\[([A-Z_]+)\]\s*(.*)', line)
        if not m:
            return False
        event = m.group(1)
        rest  = m.group(2)

        def _decode(val: str) -> str:
            try:
                return urllib.parse.unquote(val)
            except Exception:
                return val

        def _parse_kv(s: str) -> dict:
            """Parse key=value pairs, handling quoted values."""
            result = {}
            for chunk in re.findall(r'(\w+)=([^\s]+)', s):
                result[chunk[0]] = _decode(chunk[1])
            return result

        if event == "STATE":
            kv = _parse_kv(rest)
            state = kv.get("status", "IDLE")
            self.root.after(0, lambda s=state: self._set_state(s))
            return True

        elif event == "PROMPT":
            kv = _parse_kv(rest)
            text = kv.get("text", "")
            self._prompt_en = text
            self.root.after(0, lambda: (
                self._switch_tab(self._source_tab.get()),
                self._set_state("READING_PROMPT")
            ))
            return True

        elif event == "TRANSLATION":
            kv = _parse_kv(rest)
            text = kv.get("text", "")
            self._prompt_es = text
            self.root.after(0, lambda: self._switch_tab(self._source_tab.get()))
            return True

        elif event == "REQUIREMENTS":
            kv = _parse_kv(rest)
            try:
                must_h = json.loads(kv.get("must_have", "[]"))
                must_n = json.loads(kv.get("must_not_have", "[]"))
            except Exception:
                must_h, must_n = [], []
            self._must_haves    = must_h
            self._must_not_haves = must_n
            self.root.after(0, lambda mh=must_h, mn=must_n: self._update_requirements(mh, mn))
            return True

        elif event == "IMAGE_URLS":
            kv = _parse_kv(rest)
            img1 = kv.get("img1", "")
            img2 = kv.get("img2", "")
            self._img1_url = img1
            self._img2_url = img2
            self.root.after(0, lambda u1=img1, u2=img2: (
                self._display_image(self.canvas1, u1, "Cargando imagen 1…"),
                self._display_image(self.canvas2, u2, "Cargando imagen 2…"),
                self._set_state("ANALYZING_IMAGES")
            ))
            return True

        elif event == "AI_RECOMMENDATION":
            kv = _parse_kv(rest)
            ans     = kv.get("answer", "1")
            conf    = float(kv.get("confidence", "0.85"))
            rsn     = kv.get("reasoning", "")
            rsn_es  = kv.get("reasoning_es", "")
            raw_str = kv.get("raw_data", "{}")

            raw_json = {}
            if raw_str:
                try:
                    raw_json = json.loads(raw_str)
                except Exception:
                    pass

            img1_meta = raw_json.get("imagen_1", {}) if isinstance(raw_json.get("imagen_1"), dict) else {}
            img2_meta = raw_json.get("imagen_2", {}) if isinstance(raw_json.get("imagen_2"), dict) else {}

            ind1 = {
                "Prompt": True,
                "Objects": img1_meta.get("objects", []),
                "Attributes": img1_meta.get("attributes", []),
                "Composition": img1_meta.get("composition", "Estándar"),
                "Artifacts": img1_meta.get("artifacts", ["Ninguno"])
            }
            ind2 = {
                "Prompt": True,
                "Objects": img2_meta.get("objects", []),
                "Attributes": img2_meta.get("attributes", []),
                "Composition": img2_meta.get("composition", "Estándar"),
                "Artifacts": img2_meta.get("artifacts", ["Ninguno"])
            }

            # Show loading indicator if Spanish reasoning not ready yet
            if not rsn_es:
                self.root.after(0, lambda: self.lbl_why_loading.config(
                    text="⏳ Traduciendo…", fg=YELLOW))
            self.root.after(0, lambda a=ans, c=conf, r=rsn, re=rsn_es, i1=ind1, i2=ind2: (
                self._update_recommendation(a, c, r, re),
                self.ind1_frame and self._draw_indicators(self.ind1_frame, i1),
                self.ind2_frame and self._draw_indicators(self.ind2_frame, i2),
                self._set_state("GENERATING_RECOMMENDATION")
            ))
            return True

        elif event == "CARD_TEXT":
            kv = _parse_kv(rest)
            card_text = kv.get("text", "")
            if card_text:
                self.root.after(0, lambda t=card_text: self._update_why_card(t))
            return True

        elif event == "AWAIT_HUMAN_DECISION":
            kv   = _parse_kv(rest)
            ans  = kv.get("answer", "1")
            conf = float(kv.get("confidence", "0.85"))
            self._await_decision = True
            self.root.after(0, lambda a=ans, c=conf: self._on_await_human(a, c))
            return True

        elif event == "PROGRESS":
            self.root.after(0, lambda l=line, m=self._max_tasks:
                            self._handle_progress(l, m))
            return True

        elif event == "TASK_DONE":
            self.root.after(0, lambda l=line: self._handle_task_done(l))
            return True

        elif event == "MAX_TASKS_REACHED":
            self.root.after(0, self._handle_max_reached)
            return True

        elif event == "AGENT_ERROR":
            self.root.after(0, lambda l=line: self._log(l, RED))
            return True

        return False

    def _on_await_human(self, answer: str, confidence: float):
        self._set_state("WAITING_FOR_HUMAN_DECISION")
        self.lbl_decision_state.config(text="● WAITING FOR YOUR DECISION", fg=GREEN)
        self._set_decision_buttons_enabled(True)
        self.lbl_decision_result.config(text="")
        self._log_sys(
            f"👤 IA recomienda IMAGE {answer} ({int(confidence*100)}%)  —  Esperando tu decisión…",
            GREEN)

    def _update_requirements(self, must_haves: list, must_not_haves: list):
        for w in self.req_frame.winfo_children():
            w.destroy()

        if not must_haves and not must_not_haves:
            tk.Label(self.req_frame, text="No requirements detected",
                     font=FNT_SMALL, bg=CARD, fg=GRAY).pack(anchor=tk.W)
            return

        if must_haves:
            tk.Label(self.req_frame, text="✓ MUST HAVE",
                     font=("Segoe UI", 8, "bold"), bg=CARD, fg=GREEN).pack(anchor=tk.W, pady=(0, 2))
            for item in must_haves:
                tk.Label(self.req_frame, text=f"   · {item}", font=FNT_SMALL,
                         bg=CARD, fg=WHITE).pack(anchor=tk.W)

        if must_not_haves:
            tk.Label(self.req_frame, text="✕ MUST NOT HAVE",
                     font=("Segoe UI", 8, "bold"), bg=CARD, fg=RED).pack(anchor=tk.W, pady=(6, 2))
            for item in must_not_haves:
                tk.Label(self.req_frame, text=f"   · {item}", font=FNT_SMALL,
                         bg=CARD, fg=PINK).pack(anchor=tk.W)

    # ── Edge CDP ──────────────────────────────────────────────────────────────
    def _find_edge(self):
        for p in EDGE_PATHS:
            if p.exists():
                return p
        return None

    def _cdp_alive(self) -> bool:
        try:
            with urllib.request.urlopen(CDP_URL, timeout=1) as r:
                return r.status == 200
        except Exception:
            return False

    def _launch_edge_cdp(self) -> bool:
        if self._cdp_alive():
            self._log_sys("🌐 Edge CDP ya activo — reutilizando.", CYAN)
            self._set_badge(self.badge_edge, "REUSED", GREEN)
            return True
        edge = self._find_edge()
        if edge is None:
            self._log("❌ msedge.exe no encontrado.", RED)
            return False
        EDGE_PROFILE.mkdir(exist_ok=True)
        try:
            self.edge_proc = subprocess.Popen(
                [str(edge),
                 f"--remote-debugging-port={CDP_PORT}",
                 f"--user-data-dir={EDGE_PROFILE}",
                 "--no-first-run", "--no-default-browser-check"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception as e:
            self._log(f"❌ No se pudo iniciar Edge: {e}", RED)
            return False

        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            if self._cdp_alive():
                self._log_sys("✅ Edge CDP listo en puerto 9222", GREEN)
                self._set_badge(self.badge_edge, "READY", GREEN)
                return True
            time.sleep(0.25)

        self._log("⚠️ Edge arrancó pero CDP tardó.", YELLOW)
        self._set_badge(self.badge_edge, "TIMEOUT", YELLOW)
        return False

    # ── START ─────────────────────────────────────────────────────────────────
    def _start(self):
        if self.is_running:
            messagebox.showwarning("Aviso", "El agente ya está en ejecución.")
            return
        try:
            max_tasks = int(self.task_count_var.get())
            if max_tasks < 0:
                max_tasks = 0
        except ValueError:
            max_tasks = 0

        self._max_tasks   = max_tasks
        self._completed   = 0
        self._start_time  = time.monotonic()

        self.btn_start.config(state=tk.DISABLED)
        self.btn_stop.config(state=tk.DISABLED)
        self.task_count_spin.config(state=tk.DISABLED)
        self.lbl_status.config(text="⏳  Iniciando…", fg=YELLOW)
        self._set_badge(self.badge_agent, "STARTING", YELLOW)
        self.progress.config(mode="indeterminate")
        self.progress.start(12)
        self._set_decision_buttons_enabled(False)
        self.lbl_decision_result.config(text="")
        self._set_state("INITIALIZING")

        threading.Thread(target=self._start_worker, args=(max_tasks,), daemon=True).start()

    def _start_worker(self, max_tasks: int):
        ok = self._launch_edge_cdp()
        if not ok:
            self._log("⚠️  Continuando sin CDP confirmado…", YELLOW)

        # A venv can exist but be stale/broken after its base Python is removed.
        # Verify it is runnable before using it, otherwise fall back to the
        # installed interpreter that launched the dashboard.
        python = VENV_PYTHON if VENV_PYTHON.exists() else SYSTEM_PYTHON
        if python.exists():
            try:
                probe = subprocess.run(
                    [str(python), "-c", "import sys; print(sys.executable)"],
                    cwd=str(ROOT), capture_output=True, timeout=5,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if probe.returncode != 0:
                    python = Path(sys.executable)
            except Exception:
                python = Path(sys.executable)
        else:
            python = Path(sys.executable)
        cmd    = [str(python), "-m", "app.main"]
        if max_tasks > 0:
            cmd += ["--max-tasks", str(max_tasks)]

        self._log_sys(f"🚀 Lanzando agente ({max_tasks} tareas)…")
        try:
            self.agent_proc = subprocess.Popen(
                cmd,
                cwd=str(ROOT),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.PIPE,
                text=True, encoding="utf-8", errors="replace", bufsize=1)
        except Exception as e:
            self._log(f"❌ Error al lanzar el agente: {e}", RED)
            self.root.after(0, self._reset_ui_stopped)
            return

        self.is_running = True
        self._stop_log.clear()
        self.root.after(0, self._set_ui_running)
        self._stream_logs(max_tasks)

        self.is_running = False
        self.root.after(0, self._on_agent_finished)

    def _stream_logs(self, max_tasks: int):
        try:
            for line in self.agent_proc.stdout:
                if self._stop_log.is_set():
                    break
                stripped = line.rstrip()
                if not stripped:
                    continue
                # Try to handle as structured event first
                if not self._handle_structured_event(stripped):
                    self.root.after(0, lambda l=stripped: self._log(l))
        except Exception:
            pass

    # ── Progress events ───────────────────────────────────────────────────────
    def _handle_progress(self, line: str, max_tasks: int):
        try:
            parts = {}
            for token in line.split()[1:]:
                if "=" in token:
                    k, v = token.split("=", 1)
                    parts[k] = v
            completed = int(parts.get("completed", self._completed))
            total     = parts.get("total", "?")
            answer    = parts.get("answer", "?")
            conf      = parts.get("confidence", "?")
            self._completed = completed

            if max_tasks > 0:
                pct = min(100, int(completed / max_tasks * 100))
                self.progress.config(mode="determinate", value=pct)
                self.lbl_progress.config(text=f"{completed}/{max_tasks} ({pct}%)")
            else:
                self.lbl_progress.config(text=f"{completed} completadas")

            self._log(
                f"✅ TAREA {completed}/{total}  →  Imagen {answer}  (confianza {conf})",
                tag="DONE")
        except Exception:
            self._log(line)

    def _handle_task_done(self, line: str):
        try:
            parts = {}
            for token in line.split()[1:]:
                if "=" in token:
                    k, v = token.split("=", 1)
                    parts[k] = v
            num = int(parts.get("task_num", self._completed))
            mt  = int(parts.get("max_tasks", self._max_tasks))
            if mt > 0:
                self.lbl_status.config(text=f"🟢  [{num}/{mt}]", fg=GREEN)
            # Only reset decision state if we are NOT currently awaiting a human decision!
            if not self._await_decision:
                self._set_decision_buttons_enabled(False)
                self.lbl_decision_state.config(text="● WAITING FOR AGENT", fg=GRAY)
        except Exception:
            pass

    def _handle_max_reached(self):
        elapsed = time.monotonic() - (self._start_time or time.monotonic())
        avg     = elapsed / self._completed if self._completed else 0
        msg     = (f"🏁 {self._completed} tareas en {elapsed:.0f}s  "
                   f"(promedio {avg:.1f}s/tarea)")
        self._log(msg, tag="MAXDONE")

    # ── STOP ──────────────────────────────────────────────────────────────────
    def _stop(self):
        self._log_sys("⛔ Deteniendo agente…", YELLOW)
        self._stop_log.set()
        self.btn_stop.config(state=tk.DISABLED)
        if self.agent_proc:
            try:
                self.agent_proc.terminate()
                try:
                    self.agent_proc.wait(timeout=5)
                except Exception:
                    self.agent_proc.kill()
            except Exception:
                pass
        self.is_running = False
        self._reset_ui_stopped()

    # ── UI states ─────────────────────────────────────────────────────────────
    def _set_ui_running(self):
        self.lbl_status.config(text="🟢  Corriendo", fg=GREEN)
        self._set_badge(self.badge_agent, "RUNNING", GREEN)
        self.btn_stop.config(state=tk.NORMAL, bg=RED, fg=WHITE)
        self._log_sys("✅ Agente iniciado — monitoreando Mindrift…")

    def _reset_ui_stopped(self):
        self.progress.stop()
        self.progress.config(mode="determinate", value=0)
        self.lbl_progress.config(text="")
        self.lbl_status.config(text="⏸  Detenido", fg=YELLOW)
        self._set_badge(self.badge_agent, "STOPPED", GRAY)
        self._set_badge(self.badge_edge,  "OFFLINE",  RED)
        self._set_badge(self.badge_state, "IDLE",     GRAY)
        self._set_state("IDLE")
        self.btn_start.config(state=tk.NORMAL, bg=GREEN, fg="#000")
        self.btn_stop.config(state=tk.DISABLED, bg=GRAY2, fg=WHITE)
        self.task_count_spin.config(state=tk.NORMAL)
        self._set_decision_buttons_enabled(False)
        self.lbl_decision_state.config(text="● STOPPED", fg=GRAY)

    def _on_agent_finished(self):
        elapsed = time.monotonic() - (self._start_time or time.monotonic())
        avg     = elapsed / self._completed if self._completed else 0
        if self._completed > 0:
            msg = (f"🏁 Sesión: {self._completed} tareas en "
                   f"{elapsed:.0f}s  (prom {avg:.1f}s/tarea)")
            self._log(msg, tag="MAXDONE")
        self._reset_ui_stopped()
        self._refresh_stats()

    def _on_close(self):
        if self.is_running:
            if not messagebox.askyesno("Salir", "El agente está corriendo. ¿Detenerlo y salir?"):
                return
            self._stop()
        self.root.destroy()


# ── Entry point ───────────────────────────────────────────────────────────────
def main():
    root = tk.Tk()
    app  = AgentLauncher(root)
    root.protocol("WM_DELETE_WINDOW", app._on_close)
    root.mainloop()


if __name__ == "__main__":
    main()

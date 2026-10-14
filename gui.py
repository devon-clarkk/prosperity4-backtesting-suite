import json
import queue
import re
import shutil
import threading
import time
import textwrap
import traceback
from pathlib import Path
import os
from datetime import datetime
from typing import Iterable

import customtkinter as ctk
from tkinter import filedialog, messagebox

from batch.backends.historical import run_historical
from batch.backends.montecarlo import run_montecarlo
from batch.backends.standard_rust import run_standard_rust
from batch.results import parse_total_profit
from batch.visualizer import start_file_server, start_visualizer_server

RESULTS_DIR = Path(__file__).parent / "results"
REGISTRY_FILE = Path(__file__).parent / "vendor" / "imc-prosperity-4-backtester-batch" / "btw_registry.json"
ALGORITHMS_DIR = Path(__file__).parent / "algorithms"
SCENARIOS_FILE = Path(__file__).parent / "gui_scenarios.json"
PROSPERITY_RESOURCES_DIR = Path(__file__).parent / "vendor" / "imc-prosperity-4-backtester-batch" / "prosperity4bt" / "resources"

BOLDTECH = {
    "bg": "#0A0A0B",
    "surface": "#121216",
    "surface_2": "#18181D",
    "border": "#27272A",
    "text": "#F4F4F5",
    "text_muted": "#A1A1AA",
    "text_dim": "#71717A",
    "primary": "#7C3AED",
    "primary_hover": "#6D28D9",
    "accent": "#38BDF8",
    "success": "#22C55E",
    "warning": "#F59E0B",
    # Rose-red reads less "basic" than pure red next to violet.
    "danger": "#E11D48",
    "danger_hover": "#BE123C",
}


class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self._algo_paths: list[str] = []
        self._algo_check_vars: dict[str, ctk.BooleanVar] = {}
        self._dataset_vars: dict[str, ctk.BooleanVar] = {}
        self._registry: dict = {}
        self._cancel_event = threading.Event()
        self._work_queue: queue.Queue = queue.Queue()
        self._run_results: list[dict] = []
        # Collected during worker execution; opened only after all backtests complete.
        # Each entry: {"kind": "log"|"dashboard", "paths": [Path,...]} in desired open order.
        self._pending_visualizations: list[dict] = []
        self._algo_rows: dict[str, ctk.CTkFrame] = {}
        self._scenarios: dict[str, dict] = {}
        self._active_scenario: str = "Current"
        self._current_state: dict = {}
        self._suspend_scenario_autosave = False
        self._scenario_autosave_job = None

        self.run_historical_var = ctk.BooleanVar(value=True)
        self.run_standard_rust_var = ctk.BooleanVar(value=False)
        self.run_montecarlo_var = ctk.BooleanVar(value=False)
        self.mc_preset_var = ctk.StringVar(value="quick")
        # How to execute the Standard Rust backend on Windows:
        # - auto: prefer native rust_backtester if present, else WSL if present
        # - wsl: force WSL wrapper
        # - docker: run rust_backtester via docker compose (requires docker + built image)
        # - native: force direct rust_backtester on PATH
        self.std_rust_runner_var = ctk.StringVar(value=os.environ.get("PROSPERITY_STD_RUST_RUNNER", "auto") or "auto")
        default_rust_root = os.environ.get("PROSPERITY_STD_RUST_ROOT", "").strip()
        if not default_rust_root:
            # Common local layouts: sibling repo next to this project, or inside vendor/.
            here = Path(__file__).resolve().parent
            sibling = (here.parent / "prosperity_rust_backtester")
            vendored = (here / "vendor" / "prosperity_rust_backtester")
            if sibling.exists():
                default_rust_root = str(sibling)
            elif vendored.exists():
                default_rust_root = str(vendored)
        self.rust_root_var = ctk.StringVar(value=default_rust_root)

        self.title("Prosperity Batch Runner")
        self.minsize(1100, 750)
        self.resizable(True, True)
        self.configure(fg_color=BOLDTECH["bg"])

        # Explicit fonts (CustomTkinter does not reliably inherit fonts across widgets).
        self._font_body = ctk.CTkFont(family="Segoe UI", size=13)
        self._font_body_bold = ctk.CTkFont(family="Segoe UI", size=13, weight="bold")
        self._font_section = ctk.CTkFont(family="Segoe UI", size=14, weight="bold")
        self._font_mono = ctk.CTkFont(family="Consolas", size=11)

        ALGORITHMS_DIR.mkdir(parents=True, exist_ok=True)

        self._load_scenarios()
        self._build_ui()
        self._load_registry()
        self._load_algorithms_dir(initial=True)
        self._start_algorithms_dir_watch()
        self._restore_active_scenario()
        self._setup_scenario_autosave_traces()

    def _wrap_checkbox_text(self, text: str, *, width: int) -> str:
        # CustomTkinter's CTkCheckBox doesn't support Tk's wraplength option.
        # Wrap ourselves so long labels don't blow out the layout.
        lines: list[str] = []
        for raw in (text or "").splitlines():
            if not raw.strip():
                lines.append("")
                continue
            wrapped = textwrap.fill(
                raw,
                width=width,
                break_long_words=False,
                break_on_hyphens=False,
            )
            lines.extend(wrapped.splitlines() if wrapped else [""])
        return "\n".join(lines)

    def _parse_standard_rust_total_profit(self, output: str) -> float | None:
        """
        Standard Rust backtester prints a summary table that includes a TOTAL row like:
          TOTAL  -  <ticks>  <trades>  236463.00  -
        We parse that numeric value to show a comparable PnL in the GUI.
        """
        for line in (output or "").splitlines():
            s = line.strip()
            if not s.startswith("TOTAL"):
                continue
            m = re.search(r"^TOTAL\s+.*?(-?\d[\d,]*\.?\d*)\s+-\s*$", s)
            if not m:
                continue
            try:
                return float(m.group(1).replace(",", ""))
            except Exception:
                return None
        return None

    # ── UI construction ────────────────────────────────────────────

    def _build_ui(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)

        outer = ctk.CTkFrame(self, fg_color="transparent")
        outer.grid(row=0, column=0, sticky="nsew", padx=16, pady=16)
        outer.grid_columnconfigure(0, weight=55)
        outer.grid_columnconfigure(1, weight=45)
        outer.grid_rowconfigure(0, weight=0)  # scenarios
        outer.grid_rowconfigure(1, weight=1)  # algo + dataset columns
        outer.grid_rowconfigure(2, weight=0)  # options
        outer.grid_rowconfigure(3, weight=0)  # output
        outer.grid_rowconfigure(4, weight=0)  # actions
        outer.grid_rowconfigure(5, weight=1)  # log

        self._build_scenario_row(outer)
        self._build_algo_column(outer)
        self._build_dataset_column(outer)
        self._build_options_row(outer)
        self._build_output_row(outer)
        self._build_action_row(outer)
        self._build_log_panel(outer)

    def _build_scenario_row(self, parent):
        self._scenario_frame = ctk.CTkFrame(
            parent,
            fg_color=BOLDTECH["surface"],
            corner_radius=10,
            border_width=1,
            border_color=BOLDTECH["border"],
        )
        self._scenario_frame.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        self._scenario_frame.grid_columnconfigure(0, weight=1)
        self._rebuild_scenario_bar()

    def _rebuild_scenario_bar(self):
        frame = getattr(self, "_scenario_frame", None)
        if frame is None:
            return
        if getattr(self, "_rebuilding_scenario_bar", False):
            return
        self._rebuilding_scenario_bar = True

        try:
            for w in frame.winfo_children():
                try:
                    w.destroy()
                except Exception:
                    pass

            # "Chrome tabs" style scenario strip.
            bar = ctk.CTkFrame(frame, fg_color="transparent")
            bar.grid(row=0, column=0, sticky="ew", padx=10, pady=(10, 6))
            bar.grid_columnconfigure(0, weight=1)
            tabs = ctk.CTkFrame(bar, fg_color="transparent")
            tabs.grid(row=0, column=0, sticky="w")

            # Map scenario name -> widgets so we can update styles without rebuilding on selection.
            self._scenario_tab_widgets = {}
            self._scenario_tab_order = []
            self._scenario_tabs_container = tabs

            # Always include a non-persisted tab that reflects "whatever is currently on screen"
            self._create_scenario_tab("Current", closable=False)
            for name in sorted(self._scenarios.keys(), key=str.casefold):
                self._create_scenario_tab(name, closable=True)

            # + button on the far right
            plus = ctk.CTkButton(
                bar,
                text="+",
                width=42,
                height=38,
                font=ctk.CTkFont(family="Segoe UI", size=18, weight="bold"),
                fg_color=BOLDTECH["surface_2"],
                hover_color=BOLDTECH["border"],
                text_color=BOLDTECH["text"],
                command=self._new_scenario_clicked,
            )
            plus.grid(row=0, column=1, sticky="e", padx=(12, 0))
            self._scenario_plus_btn = plus
        finally:
            self._rebuilding_scenario_bar = False

    def _create_scenario_tab(self, name: str, *, closable: bool):
        tabs = getattr(self, "_scenario_tabs_container", None)
        if tabs is None:
            return
        if not hasattr(self, "_scenario_tab_widgets") or not isinstance(self._scenario_tab_widgets, dict):
            self._scenario_tab_widgets = {}
        if not hasattr(self, "_scenario_tab_order") or not isinstance(self._scenario_tab_order, list):
            self._scenario_tab_order = []
        if name in self._scenario_tab_widgets:
            return

        selected_now = (name == self._active_scenario) or (name == "Current" and self._active_scenario == "Current")
        # Active tab should read as "selected" while still feeling connected.
        tab_bg = BOLDTECH["surface_2"] if selected_now else BOLDTECH["surface_2"]
        tab_border = BOLDTECH["primary"] if selected_now else BOLDTECH["border"]

        tab = ctk.CTkFrame(
            tabs,
            fg_color=tab_bg,
            corner_radius=14,
            border_width=1,
            border_color=tab_border,
            height=42,
        )
        tab.pack(side="left", padx=(0, 8), pady=0)
        tab.pack_propagate(False)

        # NOTE: we intentionally do not add a bottom "lip" overlay.
        # It ended up covering the active tab border on some systems.
        lip = None

        btn = ctk.CTkButton(
            tab,
            text=name,
            font=self._font_body,
            height=38,
            fg_color="transparent",
            hover_color=BOLDTECH["surface_2"],
            text_color=BOLDTECH["text"],
            command=lambda n=name: self._select_scenario(n),
        )
        btn.pack(side="left", padx=(12, 12), pady=2, fill="y")

        close_btn = None
        if closable:
            close_btn = ctk.CTkButton(
                tab,
                text="×",
                width=26,
                height=26,
                font=ctk.CTkFont(family="Segoe UI", size=14, weight="bold"),
                fg_color="transparent",
                hover_color=BOLDTECH["danger_hover"],
                text_color=BOLDTECH["text_muted"],
                command=lambda n=name: self._delete_scenario_by_name(n),
            )
            close_btn.configure(state="normal")
            close_btn.place_forget()

        def show_close(_evt=None):
            if close_btn is not None:
                try:
                    close_btn.place(relx=1.0, x=-10, y=8, anchor="ne")
                except Exception:
                    pass

        def hide_close(_evt=None):
            if close_btn is not None:
                try:
                    close_btn.place_forget()
                except Exception:
                    pass

        def set_hover(on: bool):
            # Hover should tint the whole pill, not just the label area.
            is_selected = (name == self._active_scenario) or (name == "Current" and self._active_scenario == "Current")
            if is_selected:
                return
            try:
                tab.configure(fg_color=BOLDTECH["border"] if on else BOLDTECH["surface_2"])
            except Exception:
                pass

        def on_enter(_evt=None):
            set_hover(True)
            show_close()

        def on_leave(_evt=None):
            set_hover(False)
            hide_close()

        for widget in [tab, btn]:
            widget.bind("<Enter>", on_enter)
            widget.bind("<Leave>", on_leave)
            widget.bind("<Button-1>", lambda _e, n=name: self._select_scenario(n))
        if close_btn is not None:
            close_btn.bind("<Enter>", on_enter)
            close_btn.bind("<Leave>", on_leave)

        if name != "Current":
            for widget in [tab, btn]:
                widget.bind("<Double-Button-1>", lambda _e, n=name: self._rename_scenario_by_name(n))

        self._scenario_tab_widgets[name] = {"tab": tab, "btn": btn, "lip": lip, "close": close_btn}
        self._scenario_tab_order.append(name)

    def _update_scenario_tab_styles(self):
        tab_map = getattr(self, "_scenario_tab_widgets", None)
        if not isinstance(tab_map, dict) or not tab_map:
            return
        for name, w in tab_map.items():
            tab = w.get("tab")
            selected = (name == self._active_scenario) or (name == "Current" and self._active_scenario == "Current")
            tab_bg = BOLDTECH["surface_2"]
            tab_border = BOLDTECH["primary"] if selected else BOLDTECH["border"]
            try:
                tab.configure(fg_color=tab_bg, border_color=tab_border, border_width=2 if selected else 1)
            except Exception:
                pass

    def _select_scenario(self, name: str):
        if name == "Current":
            self._active_scenario = "Current"
            # Restore the saved Current state when switching back.
            self._apply_scenario(self._current_state or {}, scenario_name="Current")
            self._update_scenario_tab_styles()
            return
        if name in self._scenarios:
            self._active_scenario = name
            self._apply_scenario(self._scenarios.get(name, {}), scenario_name=name)
            self._save_scenarios()
            # Visual-only tab selection: update styling in place (no rebuild/jitter).
            self._update_scenario_tab_styles()

    def _rename_scenario_by_name(self, name: str):
        if not name or name == "Current":
            return
        if name not in self._scenarios:
            return
        new_name = self._prompt_scenario_name(initial=name)
        if not new_name or new_name == name:
            return
        if new_name in self._scenarios:
            messagebox.showwarning("Scenario exists", f"A scenario named '{new_name}' already exists.")
            return
        self._scenarios[new_name] = self._scenarios.pop(name)
        if self._active_scenario == name:
            self._active_scenario = new_name
        self._save_scenarios()

        # Update the existing tab widget in place (no rebuild).
        w = (getattr(self, "_scenario_tab_widgets", {}) or {}).pop(name, None)
        if w:
            try:
                wbtn = w.get("btn")
                if wbtn is not None:
                    wbtn.configure(text=new_name)
            except Exception:
                pass
            try:
                wclose = w.get("close")
                if wclose is not None:
                    wclose.configure(command=lambda n=new_name: self._delete_scenario_by_name(n))
            except Exception:
                pass
            try:
                # Update click handler to use new name
                wbtn = w.get("btn")
                if wbtn is not None:
                    wbtn.configure(command=lambda n=new_name: self._select_scenario(n))
            except Exception:
                pass
            self._scenario_tab_widgets[new_name] = w
            try:
                order = list(getattr(self, "_scenario_tab_order", []) or [])
                if name in order:
                    order[order.index(name)] = new_name
                self._scenario_tab_order = order
            except Exception:
                pass
        else:
            # If the bar hasn't been built yet for some reason, fall back.
            self._rebuild_scenario_bar()
        self._update_scenario_tab_styles()

    def _delete_scenario_by_name(self, name: str):
        if not name or name == "Current":
            return
        if name not in self._scenarios:
            return
        if not messagebox.askyesno("Delete scenario", f"Delete scenario '{name}'?"):
            return

        # Determine where to go next (tab to the left, or Current).
        next_active = None
        order = list(getattr(self, "_scenario_tab_order", []) or [])
        if name in order:
            idx = order.index(name)
            # Prefer the tab directly to the left.
            for j in range(idx - 1, -1, -1):
                cand = order[j]
                if cand == "Current" or cand in self._scenarios:
                    next_active = cand
                    break
        if next_active is None:
            next_active = "Current"

        del self._scenarios[name]
        self._save_scenarios()
        # Remove only the deleted tab widget (no full rebuild).
        w = (getattr(self, "_scenario_tab_widgets", {}) or {}).pop(name, None)
        try:
            if isinstance(order, list) and name in order:
                order.remove(name)
            self._scenario_tab_order = order
        except Exception:
            pass
        if w and w.get("tab") is not None:
            try:
                w["tab"].destroy()
            except Exception:
                pass

        if self._active_scenario == name:
            self._active_scenario = next_active
            if next_active != "Current" and next_active in self._scenarios:
                self._apply_scenario(self._scenarios.get(next_active, {}), scenario_name=next_active)
            self._save_scenarios()
        self._update_scenario_tab_styles()
        self._log(f"Deleted scenario: {name}")

    def _build_algo_column(self, parent):
        frame = ctk.CTkFrame(
            parent,
            fg_color=BOLDTECH["surface"],
            corner_radius=10,
            border_width=1,
            border_color=BOLDTECH["border"],
        )
        frame.grid(row=1, column=0, sticky="nsew", padx=(0, 8), pady=(0, 8))
        frame.grid_columnconfigure(0, weight=1)
        frame.grid_rowconfigure(1, weight=1)

        ctk.CTkLabel(frame, text="Algorithm Files", font=self._font_section, text_color=BOLDTECH["text"]).grid(
            row=0, column=0, sticky="w", padx=12, pady=(10, 4)
        )

        self._algo_scroll = ctk.CTkScrollableFrame(
            frame,
            height=280,
            fg_color=BOLDTECH["surface"],
            scrollbar_button_color=BOLDTECH["surface_2"],
            scrollbar_button_hover_color=BOLDTECH["border"],
        )
        self._algo_scroll.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 6))
        self._algo_scroll.grid_columnconfigure(0, weight=1)

        btn_row1 = ctk.CTkFrame(frame, fg_color="transparent")
        btn_row1.grid(row=2, column=0, sticky="ew", padx=8, pady=(0, 2))
        ctk.CTkButton(
            btn_row1,
            text="+ Add Files",
            width=110,
            font=self._font_body,
            fg_color=BOLDTECH["surface_2"],
            hover_color=BOLDTECH["border"],
            text_color=BOLDTECH["text"],
            command=self._add_files,
        ).pack(side="left", padx=(0, 4))
        ctk.CTkButton(
            btn_row1,
            text="+ Add Folder",
            width=110,
            font=self._font_body,
            fg_color=BOLDTECH["surface_2"],
            hover_color=BOLDTECH["border"],
            text_color=BOLDTECH["text"],
            command=self._add_folder,
        ).pack(side="left", padx=(0, 4))
        ctk.CTkButton(
            btn_row1,
            text="Clear List",
            width=90,
            font=self._font_body,
            fg_color=BOLDTECH["danger"],
            hover_color=BOLDTECH["danger_hover"],
            text_color=BOLDTECH["text"],
            command=self._clear_algo_list,
        ).pack(side="left")

        btn_row2 = ctk.CTkFrame(frame, fg_color="transparent")
        btn_row2.grid(row=3, column=0, sticky="ew", padx=8, pady=(0, 10))
        ctk.CTkButton(
            btn_row2,
            text="Select All",
            width=110,
            font=self._font_body,
            fg_color=BOLDTECH["surface_2"],
            hover_color=BOLDTECH["border"],
            text_color=BOLDTECH["text"],
            command=self._algo_select_all,
        ).pack(side="left", padx=(0, 4))
        ctk.CTkButton(
            btn_row2,
            text="Deselect All",
            width=110,
            font=self._font_body,
            fg_color=BOLDTECH["surface_2"],
            hover_color=BOLDTECH["border"],
            text_color=BOLDTECH["text"],
            command=self._algo_deselect_all,
        ).pack(side="left")

    def _build_dataset_column(self, parent):
        frame = ctk.CTkFrame(
            parent,
            fg_color=BOLDTECH["surface"],
            corner_radius=10,
            border_width=1,
            border_color=BOLDTECH["border"],
        )
        frame.grid(row=1, column=1, sticky="nsew", padx=(8, 0), pady=(0, 8))
        frame.grid_columnconfigure(0, weight=1)
        frame.grid_rowconfigure(1, weight=1)

        ctk.CTkLabel(frame, text="Datasets (Registry)", font=self._font_section, text_color=BOLDTECH["text"]).grid(
            row=0, column=0, sticky="w", padx=12, pady=(10, 4)
        )

        self._ds_scroll = ctk.CTkScrollableFrame(
            frame,
            height=280,
            fg_color=BOLDTECH["surface"],
            scrollbar_button_color=BOLDTECH["surface_2"],
            scrollbar_button_hover_color=BOLDTECH["border"],
        )
        self._ds_scroll.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 6))
        self._ds_scroll.grid_columnconfigure(0, weight=1)

        btn_row1 = ctk.CTkFrame(frame, fg_color="transparent")
        btn_row1.grid(row=2, column=0, sticky="ew", padx=8, pady=(0, 2))
        ctk.CTkButton(
            btn_row1,
            text="+ Add Dataset…",
            width=130,
            font=self._font_body,
            fg_color=BOLDTECH["surface_2"],
            hover_color=BOLDTECH["border"],
            text_color=BOLDTECH["text"],
            command=self._add_dataset_clicked,
        ).pack(side="left", padx=(0, 4))
        ctk.CTkButton(
            btn_row1,
            text="Unregister",
            width=110,
            font=self._font_body,
            fg_color=BOLDTECH["danger"],
            hover_color=BOLDTECH["danger_hover"],
            text_color=BOLDTECH["text"],
            command=self._unregister_selected_datasets_clicked,
        ).pack(side="left", padx=(0, 4))
        ctk.CTkButton(
            btn_row1,
            text="Reload Registry",
            width=130,
            font=self._font_body,
            fg_color=BOLDTECH["surface_2"],
            hover_color=BOLDTECH["border"],
            text_color=BOLDTECH["text"],
            command=self._load_registry,
        ).pack(side="left", padx=(0, 4))

        btn_row2 = ctk.CTkFrame(frame, fg_color="transparent")
        btn_row2.grid(row=3, column=0, sticky="ew", padx=8, pady=(0, 10))
        ctk.CTkButton(
            btn_row2,
            text="Select All",
            width=110,
            font=self._font_body,
            fg_color=BOLDTECH["surface_2"],
            hover_color=BOLDTECH["border"],
            text_color=BOLDTECH["text"],
            command=self._ds_select_all,
        ).pack(side="left", padx=(0, 4))
        ctk.CTkButton(
            btn_row2,
            text="Deselect All",
            width=110,
            font=self._font_body,
            fg_color=BOLDTECH["surface_2"],
            hover_color=BOLDTECH["border"],
            text_color=BOLDTECH["text"],
            command=self._ds_deselect_all,
        ).pack(side="left")

    def _build_options_row(self, parent):
        frame = ctk.CTkFrame(
            parent,
            fg_color=BOLDTECH["surface"],
            corner_radius=10,
            border_width=1,
            border_color=BOLDTECH["border"],
        )
        frame.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(0, 8))

        ctk.CTkLabel(frame, text="Backtesters:", font=self._font_body, text_color=BOLDTECH["text"]).pack(side="left", padx=(12, 6))
        self._hist_cb = ctk.CTkCheckBox(
            frame,
            text="Standard",
            variable=self.run_historical_var,
            command=self._apply_backend_mode,
            font=self._font_body,
            text_color=BOLDTECH["text"],
            fg_color=BOLDTECH["primary"],
            hover_color=BOLDTECH["primary_hover"],
            border_color=BOLDTECH["border"],
        )
        self._hist_cb.pack(side="left", padx=(0, 8))

        self._std_rust_cb = ctk.CTkCheckBox(
            frame,
            text="Standard Rust",
            variable=self.run_standard_rust_var,
            command=self._apply_backend_mode,
            font=self._font_body,
            text_color=BOLDTECH["text"],
            fg_color=BOLDTECH["primary"],
            hover_color=BOLDTECH["primary_hover"],
            border_color=BOLDTECH["border"],
        )
        self._std_rust_cb.pack(side="left", padx=(0, 8))

        ctk.CTkLabel(frame, text="Runner:", font=self._font_body, text_color=BOLDTECH["text"]).pack(side="left", padx=(0, 4))
        self._std_rust_runner_combo = ctk.CTkComboBox(
            frame,
            variable=self.std_rust_runner_var,
            values=["auto", "wsl", "docker", "native"],
            width=110,
            font=self._font_body,
            fg_color=BOLDTECH["surface_2"],
            border_color=BOLDTECH["border"],
            button_color=BOLDTECH["border"],
            button_hover_color=BOLDTECH["text_dim"],
            text_color=BOLDTECH["text"],
            dropdown_fg_color=BOLDTECH["surface_2"],
            dropdown_text_color=BOLDTECH["text"],
            dropdown_hover_color=BOLDTECH["border"],
            command=lambda _v=None: self._apply_backend_mode(),
        )
        self._std_rust_runner_combo.pack(side="left", padx=(0, 10))

        ctk.CTkButton(
            frame,
            text="Rust root…",
            width=90,
            command=self._browse_rust_root,
            font=self._font_body,
            fg_color=BOLDTECH["surface_2"],
            hover_color=BOLDTECH["border"],
            text_color=BOLDTECH["text"],
        ).pack(side="left", padx=(0, 16))
        self._mc_cb = ctk.CTkCheckBox(
            frame,
            text="Monte Carlo (Rust)",
            variable=self.run_montecarlo_var,
            command=self._apply_backend_mode,
            font=self._font_body,
            text_color=BOLDTECH["text"],
            fg_color=BOLDTECH["primary"],
            hover_color=BOLDTECH["primary_hover"],
            border_color=BOLDTECH["border"],
        )
        self._mc_cb.pack(side="left", padx=(0, 16))

        ctk.CTkLabel(frame, text="MC preset:", font=self._font_body, text_color=BOLDTECH["text"]).pack(side="left", padx=(0, 4))
        self._mc_preset_combo = ctk.CTkComboBox(
            frame,
            variable=self.mc_preset_var,
            values=["quick", "default", "heavy"],
            width=110,
            font=self._font_body,
            fg_color=BOLDTECH["surface_2"],
            border_color=BOLDTECH["border"],
            button_color=BOLDTECH["border"],
            button_hover_color=BOLDTECH["text_dim"],
            text_color=BOLDTECH["text"],
            dropdown_fg_color=BOLDTECH["surface_2"],
            dropdown_text_color=BOLDTECH["text"],
            dropdown_hover_color=BOLDTECH["border"],
        )
        self._mc_preset_combo.pack(side="left", padx=(0, 16))

        ctk.CTkLabel(frame, text="Suite Name:", font=self._font_body, text_color=BOLDTECH["text"]).pack(side="left", padx=(12, 4))
        self.suite_name_var = ctk.StringVar(value="")
        ctk.CTkEntry(
            frame,
            textvariable=self.suite_name_var,
            width=160,
            placeholder_text="e.g. Shock Test",
            font=self._font_body,
            fg_color=BOLDTECH["surface_2"],
            border_color=BOLDTECH["border"],
            text_color=BOLDTECH["text"],
            placeholder_text_color=BOLDTECH["text_dim"],
        ).pack(side="left", padx=(0, 16))

        ctk.CTkLabel(frame, text="Day:", font=self._font_body, text_color=BOLDTECH["text"]).pack(side="left", padx=(0, 4))
        self.day_var = ctk.StringVar(value="All")
        self._day_combo = ctk.CTkComboBox(
            frame,
            variable=self.day_var,
            values=["All", "0", "-1", "-2"],
            width=80,
            font=self._font_body,
            fg_color=BOLDTECH["surface_2"],
            border_color=BOLDTECH["border"],
            button_color=BOLDTECH["border"],
            button_hover_color=BOLDTECH["text_dim"],
            text_color=BOLDTECH["text"],
            dropdown_fg_color=BOLDTECH["surface_2"],
            dropdown_text_color=BOLDTECH["text"],
            dropdown_hover_color=BOLDTECH["border"],
        )
        self._day_combo.pack(side="left", padx=(0, 16))

        ctk.CTkLabel(frame, text="Match Trades:", font=self._font_body, text_color=BOLDTECH["text"]).pack(side="left", padx=(0, 4))
        self.match_trades_var = ctk.StringVar(value="all")
        self._match_combo = ctk.CTkComboBox(
            frame,
            variable=self.match_trades_var,
            values=["all", "worse", "none"],
            width=90,
            font=self._font_body,
            fg_color=BOLDTECH["surface_2"],
            border_color=BOLDTECH["border"],
            button_color=BOLDTECH["border"],
            button_hover_color=BOLDTECH["text_dim"],
            text_color=BOLDTECH["text"],
            dropdown_fg_color=BOLDTECH["surface_2"],
            dropdown_text_color=BOLDTECH["text"],
            dropdown_hover_color=BOLDTECH["border"],
        )
        self._match_combo.pack(side="left", padx=(0, 16))

        self.merge_pnl_var = ctk.BooleanVar(value=True)
        self._merge_cb = ctk.CTkCheckBox(
            frame,
            text="Merge PnL",
            variable=self.merge_pnl_var,
            font=self._font_body,
            text_color=BOLDTECH["text"],
            fg_color=BOLDTECH["primary"],
            hover_color=BOLDTECH["primary_hover"],
            border_color=BOLDTECH["border"],
        )
        self._merge_cb.pack(side="left", padx=(0, 16))

        self.vis_var = ctk.BooleanVar(value=True)
        self._vis_cb = ctk.CTkCheckBox(
            frame,
            text="Open Visualizer",
            variable=self.vis_var,
            font=self._font_body,
            text_color=BOLDTECH["text"],
            fg_color=BOLDTECH["primary"],
            hover_color=BOLDTECH["primary_hover"],
            border_color=BOLDTECH["border"],
        )
        self._vis_cb.pack(side="left", padx=(0, 12))

        self._apply_backend_mode()

    def _build_output_row(self, parent):
        frame = ctk.CTkFrame(parent, fg_color="transparent")
        frame.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        frame.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(frame, text="Output Folder:", font=self._font_body, text_color=BOLDTECH["text"]).grid(
            row=0, column=0, padx=(0, 8), sticky="w"
        )
        self.output_dir_var = ctk.StringVar(value=str(RESULTS_DIR))
        ctk.CTkEntry(
            frame,
            textvariable=self.output_dir_var,
            font=self._font_body,
            fg_color=BOLDTECH["surface_2"],
            border_color=BOLDTECH["border"],
            text_color=BOLDTECH["text"],
            placeholder_text_color=BOLDTECH["text_dim"],
        ).grid(row=0, column=1, sticky="ew", padx=(0, 8))
        ctk.CTkButton(
            frame,
            text="Browse",
            width=80,
            font=self._font_body,
            fg_color=BOLDTECH["surface_2"],
            hover_color=BOLDTECH["border"],
            text_color=BOLDTECH["text"],
            command=self._browse_output,
        ).grid(row=0, column=2)

    def _build_action_row(self, parent):
        frame = ctk.CTkFrame(parent, fg_color="transparent")
        frame.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(0, 6))

        self._run_btn = ctk.CTkButton(
            frame, text="RUN", width=120, height=40,
            font=self._font_body,
            fg_color=BOLDTECH["primary"],
            hover_color=BOLDTECH["primary_hover"],
            text_color=BOLDTECH["text"],
            command=self._start_run,
        )
        self._run_btn.pack(side="left", padx=(0, 8))

        self._progress_label = ctk.CTkLabel(frame, text="Ready", anchor="w", font=self._font_body, text_color=BOLDTECH["text_muted"])
        self._progress_label.pack(side="left", fill="x", expand=True, padx=(8, 0))

        self._progress_bar = ctk.CTkProgressBar(
            frame,
            width=260,
            fg_color=BOLDTECH["surface_2"],
            progress_color=BOLDTECH["accent"],
            border_color=BOLDTECH["border"],
        )
        self._progress_bar.set(0)
        self._progress_bar.pack(side="right", padx=(16, 0))

    def _build_log_panel(self, parent):
        frame = ctk.CTkFrame(
            parent,
            fg_color=BOLDTECH["surface"],
            corner_radius=10,
            border_width=1,
            border_color=BOLDTECH["border"],
        )
        frame.grid(row=5, column=0, columnspan=2, sticky="nsew", pady=(0, 0))
        frame.grid_columnconfigure(0, weight=1)
        frame.grid_rowconfigure(1, weight=1)

        ctk.CTkLabel(frame, text="Output Log", font=self._font_section, text_color=BOLDTECH["text"]).grid(
            row=0, column=0, sticky="w", padx=12, pady=(8, 2)
        )

        self._log_box = ctk.CTkTextbox(
            frame, height=220,
            font=self._font_mono,
            state="disabled",
            wrap="none",
            fg_color=BOLDTECH["surface_2"],
            border_width=1,
            border_color=BOLDTECH["border"],
            text_color=BOLDTECH["text"],
            scrollbar_button_color=BOLDTECH["border"],
            scrollbar_button_hover_color=BOLDTECH["text_dim"],
        )
        self._log_box.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 8))
        self._init_log_tags()

    def _init_log_tags(self):
        # Best-effort: CTkTextbox wraps a tk.Text; configure tags on the underlying widget.
        tb = getattr(self._log_box, "_textbox", None) or getattr(self._log_box, "textbox", None)
        if tb is None:
            return
        try:
            tb.tag_config("error", foreground=BOLDTECH["danger"])
            tb.tag_config("warn", foreground=BOLDTECH["warning"])
            tb.tag_config("muted", foreground=BOLDTECH["text_dim"])
        except Exception:
            pass

    # ── Registry ───────────────────────────────────────────────────

    def _load_registry(self):
        for widget in self._ds_scroll.winfo_children():
            widget.destroy()
        self._dataset_vars.clear()
        self._registry.clear()

        if not REGISTRY_FILE.exists():
            self._log(f"[WARN] Registry not found: {REGISTRY_FILE}")
            return

        try:
            data = json.loads(REGISTRY_FILE.read_text())
        except Exception as e:
            self._log(f"[ERROR] Failed to load registry: {e}")
            return

        self._registry = data
        for i, (alias, info) in enumerate(data.items()):
            round_num = info.get("round", "?")
            desc = info.get("description", "")
            label = f"{alias}  (Round {round_num})\n  {desc}"
            var = ctk.BooleanVar(value=False)
            self._dataset_vars[alias] = var
            self._attach_autosave_trace(var)
            cb = ctk.CTkCheckBox(
                self._ds_scroll,
                text=self._wrap_checkbox_text(label, width=44),
                variable=var,
                font=self._font_body,
                text_color=BOLDTECH["text"],
                fg_color=BOLDTECH["primary"],
                hover_color=BOLDTECH["primary_hover"],
                border_color=BOLDTECH["border"],
            )
            cb.grid(row=i, column=0, sticky="w", padx=8, pady=4)

        self._log(f"Registry loaded: {len(data)} datasets")
        # If a scenario is active, re-apply it now that the dataset widgets exist.
        self.after(1, self._reapply_active_scenario)

    def _save_registry(self, registry: dict) -> bool:
        try:
            REGISTRY_FILE.write_text(json.dumps(registry, indent=2), encoding="utf-8")
            return True
        except Exception as e:
            self._log(f"[ERROR] Failed to save registry: {e}")
            messagebox.showerror("Registry save failed", f"Failed to save registry:\n\n{e}")
            return False

    def _prompt_text(self, *, title: str, text: str, initial: str = "") -> str | None:
        try:
            dlg = ctk.CTkInputDialog(text=text, title=title)
            if initial:
                try:
                    dlg._entry.delete(0, "end")
                    dlg._entry.insert(0, initial)
                except Exception:
                    pass
            value = dlg.get_input()
        except Exception:
            return None
        if value is None:
            return None
        value = str(value).strip()
        return value if value else None

    def _detect_round_in_dataset_folder(self, folder: Path) -> int | None:
        """
        Try to infer the round number from filenames like:
          prices_round_4_day_-1.csv / trades_round_4_day_0.csv
        """
        if not folder.exists() or not folder.is_dir():
            return None
        rounds: set[int] = set()
        pat = re.compile(r"_(?:round|ROUND)_(\d+)_day_", re.IGNORECASE)
        for p in folder.glob("*.csv"):
            m = pat.search(p.name)
            if not m:
                continue
            try:
                rounds.add(int(m.group(1)))
            except Exception:
                continue
        if len(rounds) == 1:
            return next(iter(rounds))
        return None

    def _detect_round_day_kind_from_filename(self, name: str) -> tuple[int, int, str] | None:
        """
        Returns (round_num, day_num, kind) where kind in {"prices","trades","observations"}.
        Expected names:
          prices_round_2_day_-1.csv
          trades_round_2_day_0.csv
          observations_round_2_day_0.csv
        """
        m = re.match(r"^(prices|trades|observations)_round_(\d+)_day_(-?\d+)\.csv$", name, flags=re.IGNORECASE)
        if not m:
            return None
        kind = m.group(1).lower()
        try:
            r = int(m.group(2))
            d = int(m.group(3))
        except Exception:
            return None
        return r, d, kind

    def _read_nonempty_data_lines(self, path: Path, *, max_lines: int = 50) -> list[str]:
        try:
            raw = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except Exception:
            raw = []
        lines = [ln.strip("\ufeff").rstrip("\n\r") for ln in raw if (ln or "").strip()]
        return lines[:max_lines]

    def _validate_prices_csv(self, path: Path) -> str | None:
        lines = self._read_nonempty_data_lines(path, max_lines=10)
        if len(lines) < 2:
            return "File is empty or missing data rows."
        if ";" not in lines[0]:
            return "Header does not look semicolon-delimited."
        # Parse a couple of rows (skip header). Keep logic aligned with prosperity4bt.models.input.PriceRow.
        for ln in lines[1:4]:
            cols = ln.split(";")
            if len(cols) < 17:
                return f"Price row has too few columns ({len(cols)})."
            try:
                int(cols[0])  # day
                int(cols[1])  # timestamp
                _ = cols[2]  # product symbol
                # bid/ask ladders may have blanks; just validate core numeric fields exist
                float(cols[15])  # mid_price
                float(cols[16])  # profit_loss
            except Exception as e:
                return f"Failed to parse a price row: {e}"
        return None

    def _validate_observations_csv(self, path: Path) -> str | None:
        lines = self._read_nonempty_data_lines(path, max_lines=10)
        if len(lines) < 2:
            return "File is empty or missing data rows."
        if ";" not in lines[0]:
            return "Header does not look semicolon-delimited."
        for ln in lines[1:4]:
            try:
                cols = ln.split(";")
                if len(cols) < 8:
                    return f"Observation row has too few columns ({len(cols)})."
                int(cols[0])  # timestamp
                # remaining numeric fields
                for v in cols[1:8]:
                    float(v)
            except Exception as e:
                return f"Failed to parse an observation row: {e}"
        return None

    def _validate_trades_csv(self, path: Path) -> str | None:
        # Trades parsing is embedded in BackDataReader; we validate shape the same way.
        lines = self._read_nonempty_data_lines(path, max_lines=10)
        if len(lines) < 2:
            return "File is empty or missing data rows."
        if ";" not in lines[0]:
            return "Header does not look semicolon-delimited."
        for ln in lines[1:4]:
            cols = ln.split(";")
            if len(cols) < 7:
                return f"Trade row has too few columns ({len(cols)})."
            try:
                int(cols[0])  # timestamp
                float(cols[5])  # price (stored as float in files sometimes)
                int(cols[6])  # quantity
            except Exception as e:
                return f"Failed to parse trade row fields: {e}"
        return None

    def _validate_dataset_csv(self, path: Path, *, kind: str) -> str | None:
        if kind == "prices":
            return self._validate_prices_csv(path)
        if kind == "trades":
            return self._validate_trades_csv(path)
        if kind == "observations":
            return self._validate_observations_csv(path)
        return f"Unknown csv kind '{kind}'"

    def _copy_dataset_files_into_resources(self, src_files: Iterable[Path], *, round_num: int) -> Path:
        dest = PROSPERITY_RESOURCES_DIR / f"round{round_num}"
        dest.mkdir(parents=True, exist_ok=True)
        for p in src_files:
            if p.is_file():
                shutil.copy2(p, dest / p.name)
        return dest

    def _choose_dataset_source_folder(self, picked: Path) -> tuple[Path, int] | None:
        """
        Accept either:
        - A folder containing the .csv files directly, or
        - A folder containing exactly one child folder that contains the .csv files.
        Returns (source_folder, round_num).
        """
        direct_round = self._detect_round_in_dataset_folder(picked)
        if direct_round is not None:
            return picked, direct_round

        candidates: list[tuple[Path, int]] = []
        try:
            for child in picked.iterdir():
                if not child.is_dir():
                    continue
                r = self._detect_round_in_dataset_folder(child)
                if r is not None:
                    candidates.append((child, r))
        except Exception:
            candidates = []

        if len(candidates) == 1:
            return candidates[0]
        return None

    def _add_dataset_clicked(self):
        paths = filedialog.askopenfilenames(
            title="Select dataset CSV(s) (prices_*.csv, trades_*.csv, observations_*.csv)",
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
        )
        if not paths:
            return

        files = [Path(p) for p in paths if p]
        parsed: list[tuple[Path, int, int, str]] = []
        errors: list[str] = []
        rounds: set[int] = set()

        for p in files:
            info = self._detect_round_day_kind_from_filename(p.name)
            if info is None:
                errors.append(f"{p.name}: filename doesn't match expected pattern")
                continue
            r, d, kind = info
            rounds.add(r)
            parsed.append((p, r, d, kind))

        if errors:
            messagebox.showerror(
                "Invalid selection",
                "Some files don't look like Prosperity dataset CSVs:\n\n- " + "\n- ".join(errors[:20]),
            )
            return

        if len(rounds) != 1:
            messagebox.showerror(
                "Mixed rounds selected",
                "Please select CSVs from exactly one round.\n\n"
                f"Detected rounds: {sorted(rounds)}",
            )
            return

        round_num = next(iter(rounds))

        # Validate content (best-effort): parse a few rows
        bad: list[str] = []
        for p, _, _, kind in parsed:
            err = self._validate_dataset_csv(p, kind=kind)
            if err:
                bad.append(f"{p.name}: {err}")
        if bad:
            messagebox.showerror(
                "CSV validation failed",
                "These files don't appear to be valid backtester CSVs:\n\n- " + "\n- ".join(bad[:20]),
            )
            return

        # Make sure we have prices (required); trades/observations are optional by runner design.
        kinds = {k for _, _, _, k in parsed}
        if "prices" not in kinds:
            messagebox.showerror(
                "Missing prices CSV",
                "At least one `prices_round_<N>_day_<D>.csv` is required.",
            )
            return

        alias = self._prompt_text(title="Register dataset alias", text=f"Alias (Round {round_num}):", initial=f"round{round_num}")
        if not alias:
            return
        desc = self._prompt_text(title="Register dataset alias", text="Description (optional):", initial="") or ""

        if not PROSPERITY_RESOURCES_DIR.exists():
            # If setup hasn't been run, create it so users can still register/copy datasets.
            try:
                PROSPERITY_RESOURCES_DIR.mkdir(parents=True, exist_ok=True)
            except Exception as e:
                messagebox.showerror("Missing backtester resources", f"Failed to create resources folder:\n\n{e}")
                return

        try:
            dest = self._copy_dataset_files_into_resources([p for (p, _, _, _) in parsed], round_num=round_num)
        except Exception as e:
            self._log(f"[ERROR] Failed to copy dataset: {e}")
            messagebox.showerror("Copy failed", f"Failed to copy dataset into backtester resources:\n\n{e}")
            return

        # Update registry
        registry = dict(self._registry or {})
        registry[alias] = {
            "round": int(round_num),
            "description": desc,
            "registered": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        if not self._save_registry(registry):
            return

        self._log(f"[OK] Registered '{alias}' -> Round {round_num}  ({dest})")
        self._load_registry()

    def _unregister_selected_datasets_clicked(self):
        selected = [alias for alias, v in self._dataset_vars.items() if bool(v.get())]
        if not selected:
            messagebox.showwarning("Nothing selected", "Select at least one dataset to unregister.")
            return

        if not messagebox.askyesno(
            "Unregister datasets",
            "Unregister the following dataset alias(es)?\n\n- " + "\n- ".join(selected),
        ):
            return

        registry = dict(self._registry or {})
        removed = 0
        for alias in selected:
            if alias in registry:
                del registry[alias]
                removed += 1

        if removed == 0:
            self._log("[WARN] No selected aliases were found in the registry.")
            return

        if not self._save_registry(registry):
            return

        self._log(f"[OK] Unregistered {removed} dataset(s)")
        self._load_registry()

    # ── Algo list management ───────────────────────────────────────

    def _unique_dest_for_copy(self, src_path: Path, dest_dir: Path) -> Path:
        base = src_path.stem
        ext = src_path.suffix or ".py"
        candidate = dest_dir / f"{base}{ext}"
        if not candidate.exists():
            return candidate
        for i in range(1, 10_000):
            candidate = dest_dir / f"{base}_{i}{ext}"
            if not candidate.exists():
                return candidate
        raise RuntimeError(f"Could not find free filename for {src_path.name}")

    def _copy_algo_into_library(self, src: str) -> str | None:
        src_path = Path(src)
        if not src_path.exists() or not src_path.is_file():
            self._log(f"[WARN] Not a file: {src}")
            return None
        if src_path.suffix.lower() != ".py":
            self._log(f"[WARN] Skipping non-.py file: {src_path.name}")
            return None

        try:
            src_path = src_path.resolve()
        except Exception:
            pass

        try:
            dest_dir = ALGORITHMS_DIR.resolve()
        except Exception:
            dest_dir = ALGORITHMS_DIR

        try:
            if src_path.parent == dest_dir:
                return str(src_path)
        except Exception:
            pass

        dest_path = self._unique_dest_for_copy(src_path, dest_dir)
        shutil.copy2(src_path, dest_path)
        return str(dest_path)

    def _load_algorithms_dir(self, *, initial: bool = False) -> bool:
        """Sync _algo_paths with what's currently in algorithms/ (returns True if changed)."""
        if not ALGORITHMS_DIR.exists():
            return False

        existing = {str(p) for p in sorted(ALGORITHMS_DIR.glob("*.py"))}
        current = set(self._algo_paths)
        changed = existing != current
        if changed:
            self._algo_paths = sorted(existing)
            self._refresh_algo_list()
            if not initial:
                self._log(f"Algorithms folder updated: {len(self._algo_paths)} file(s)")
            # If a scenario is active, re-apply it now that algo widgets exist.
            self.after(1, self._reapply_active_scenario)
        return changed

    def _start_algorithms_dir_watch(self):
        self._last_algorithms_snapshot = {str(p) for p in sorted(ALGORITHMS_DIR.glob('*.py'))}
        self.after(1000, self._poll_algorithms_dir)

    def _poll_algorithms_dir(self):
        try:
            snapshot = {str(p) for p in sorted(ALGORITHMS_DIR.glob("*.py"))}
        except Exception:
            snapshot = set()

        if snapshot != getattr(self, "_last_algorithms_snapshot", set()):
            self._last_algorithms_snapshot = snapshot
            self._load_algorithms_dir()

        self.after(1000, self._poll_algorithms_dir)

    def _add_files(self):
        paths = filedialog.askopenfilenames(
            title="Select algorithm files",
            filetypes=[("Python files", "*.py"), ("All files", "*.*")],
        )
        added = 0
        for p in paths:
            try:
                copied = self._copy_algo_into_library(p)
            except Exception as e:
                self._log(f"[ERROR] Failed to add {Path(p).name}: {e}")
                continue
            if copied and copied not in self._algo_paths:
                self._algo_paths.append(copied)
                added += 1
        if added:
            self._algo_paths = sorted(set(self._algo_paths))
            self._refresh_algo_list()

    def _add_folder(self):
        folder = filedialog.askdirectory(title="Select folder containing .py files")
        if not folder:
            return
        added = 0
        for p in sorted(Path(folder).glob("*.py")):
            try:
                copied = self._copy_algo_into_library(str(p))
            except Exception as e:
                self._log(f"[ERROR] Failed to add {p.name}: {e}")
                continue
            if copied and copied not in self._algo_paths:
                self._algo_paths.append(copied)
                added += 1
        if added:
            self._algo_paths = sorted(set(self._algo_paths))
            self._refresh_algo_list()

    def _clear_algo_list(self):
        # Clears current selection list; does not delete files from algorithms/
        self._algo_paths.clear()
        self._algo_check_vars.clear()
        for widget in self._algo_scroll.winfo_children():
            widget.destroy()

    def _refresh_algo_list(self):
        for widget in self._algo_scroll.winfo_children():
            widget.destroy()
        self._algo_check_vars.clear()

        for i, p in enumerate(self._algo_paths):
            var = ctk.BooleanVar(value=True)
            self._algo_check_vars[p] = var
            self._attach_autosave_trace(var)
            name = Path(p).name
            cb = ctk.CTkCheckBox(
                self._algo_scroll,
                text=self._wrap_checkbox_text(name, width=40),
                variable=var,
                font=self._font_body,
                text_color=BOLDTECH["text"],
                fg_color=BOLDTECH["primary"],
                hover_color=BOLDTECH["primary_hover"],
                border_color=BOLDTECH["border"],
            )
            cb.grid(row=i, column=0, sticky="w", padx=8, pady=4)

    def _algo_select_all(self):
        for v in self._algo_check_vars.values():
            v.set(True)

    def _algo_deselect_all(self):
        for v in self._algo_check_vars.values():
            v.set(False)

    def _ds_select_all(self):
        for v in self._dataset_vars.values():
            v.set(True)

    def _ds_deselect_all(self):
        for v in self._dataset_vars.values():
            v.set(False)

    def _browse_output(self):
        folder = filedialog.askdirectory(title="Select output folder")
        if folder:
            self.output_dir_var.set(folder)

    def _browse_rust_root(self):
        folder = filedialog.askdirectory(title="Select Standard Rust backtester root (must contain datasets/)")
        if folder:
            self.rust_root_var.set(folder)
            self._apply_backend_mode()

    def _apply_backend_mode(self):
        run_hist = bool(self.run_historical_var.get())
        run_std_rust = bool(self.run_standard_rust_var.get())
        run_mc = bool(self.run_montecarlo_var.get())
        any_standard = run_hist or run_std_rust
        is_mc_only = (not any_standard) and run_mc

        # Monte Carlo doesn't use dataset/day matching/merge flags (historical does).
        try:
            self._mc_preset_combo.configure(state="normal" if run_mc else "disabled")
        except Exception:
            pass
        try:
            self._day_combo.configure(state="normal" if any_standard else "disabled")
            self._match_combo.configure(state="normal" if run_hist else "disabled")
            self._merge_cb.configure(state="normal" if run_hist else "disabled")
        except Exception:
            pass

        # Dataset selection only matters for historical runs.
        try:
            for w in self._ds_scroll.winfo_children():
                if hasattr(w, "configure"):
                    w.configure(state="disabled" if is_mc_only else "normal")
        except Exception:
            pass

        # StdRust runner selection only matters when Standard Rust is enabled.
        try:
            if hasattr(self, "_std_rust_runner_combo"):
                self._std_rust_runner_combo.configure(state="normal" if run_std_rust else "disabled")
        except Exception:
            pass

    # ── Scenarios (persisted presets) ───────────────────────────────

    def _load_scenarios(self):
        self._scenarios = {}
        self._active_scenario = "Current"
        self._current_state = {}
        if not SCENARIOS_FILE.exists():
            return
        try:
            data = json.loads(SCENARIOS_FILE.read_text(encoding="utf-8"))
        except Exception:
            return
        current_state = data.get("current_state", {})
        if isinstance(current_state, dict):
            self._current_state = current_state
        scenarios = data.get("scenarios", {})
        if isinstance(scenarios, dict):
            self._scenarios = {str(k): v for k, v in scenarios.items() if isinstance(k, str) and isinstance(v, dict)}
        last = data.get("last_active")
        if isinstance(last, str):
            if last == "Current":
                self._active_scenario = "Current"
            elif last in self._scenarios:
                self._active_scenario = last

    def _save_scenarios(self):
        payload = {
            "version": 1,
            "last_active": self._active_scenario,
            "current_state": self._current_state,
            "scenarios": self._scenarios,
        }
        SCENARIOS_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def _setup_scenario_autosave_traces(self):
        # These vars exist after UI build.
        for v in [
            self.run_historical_var,
            self.run_standard_rust_var,
            self.run_montecarlo_var,
            self.mc_preset_var,
            self.std_rust_runner_var,
            self.rust_root_var,
            self.suite_name_var,
            self.day_var,
            self.match_trades_var,
            self.merge_pnl_var,
            self.vis_var,
            self.output_dir_var,
        ]:
            self._attach_autosave_trace(v)

    def _attach_autosave_trace(self, var):
        try:
            var.trace_add("write", lambda *_: self._scenario_autosave_touch())
        except Exception:
            try:
                var.trace("w", lambda *_: self._scenario_autosave_touch())
            except Exception:
                pass

    def _scenario_autosave_touch(self):
        if self._suspend_scenario_autosave:
            return
        if self._active_scenario != "Current" and self._active_scenario not in self._scenarios:
            return
        if self._scenario_autosave_job is not None:
            try:
                self.after_cancel(self._scenario_autosave_job)
            except Exception:
                pass
        self._scenario_autosave_job = self.after(250, self._scenario_autosave_commit)

    def _scenario_autosave_commit(self):
        self._scenario_autosave_job = None
        if self._suspend_scenario_autosave:
            return
        if self._active_scenario == "Current":
            self._current_state = self._collect_scenario()
        else:
            if self._active_scenario not in self._scenarios:
                return
            self._scenarios[self._active_scenario] = self._collect_scenario()
        self._save_scenarios()

    def _restore_active_scenario(self):
        if self._active_scenario == "Current":
            self._apply_scenario(self._current_state or {}, scenario_name="Current")
        elif self._active_scenario in self._scenarios:
            self._apply_scenario(self._scenarios.get(self._active_scenario, {}), scenario_name=self._active_scenario)
        else:
            self._active_scenario = "Current"
            self._apply_scenario(self._current_state or {}, scenario_name="Current")
        # Only rebuild the bar once after restore; do NOT schedule continuous rebuilds.
        try:
            self._rebuild_scenario_bar()
        except Exception:
            pass

    def _reapply_active_scenario(self):
        if self._active_scenario == "Current":
            self._apply_scenario(self._current_state or {}, scenario_name="Current")
        elif self._active_scenario in self._scenarios:
            self._apply_scenario(self._scenarios.get(self._active_scenario, {}), scenario_name=self._active_scenario)

    def _collect_scenario(self) -> dict:
        # Algorithms: store selection by basename (the library is algorithms/ anyway)
        algo_selected: dict[str, bool] = {}
        for path_str, var in self._algo_check_vars.items():
            try:
                key = Path(path_str).name
            except Exception:
                key = str(path_str)
            algo_selected[key] = bool(var.get())

        ds_selected: dict[str, bool] = {alias: bool(var.get()) for alias, var in self._dataset_vars.items()}

        return {
            "run_historical": bool(self.run_historical_var.get()),
            "run_standard_rust": bool(self.run_standard_rust_var.get()),
            "run_montecarlo": bool(self.run_montecarlo_var.get()),
            "mc_preset": self.mc_preset_var.get(),
            "std_rust_runner": self.std_rust_runner_var.get(),
            "rust_root": self.rust_root_var.get(),
            "suite_name": self.suite_name_var.get(),
            "day": self.day_var.get(),
            "match_trades": self.match_trades_var.get(),
            "merge_pnl": bool(self.merge_pnl_var.get()),
            "open_visualizer": bool(self.vis_var.get()),
            "output_dir": self.output_dir_var.get(),
            "algorithms": algo_selected,
            "datasets": ds_selected,
        }

    def _apply_scenario(self, data: dict, *, scenario_name: str | None = None):
        self._suspend_scenario_autosave = True
        # Options
        try:
            suite = data.get("suite_name", "")
            if isinstance(suite, str):
                self.suite_name_var.set(suite)
        except Exception:
            pass

        def _set_if_allowed(var: ctk.StringVar, val, allowed: list[str]):
            if isinstance(val, str) and (val in allowed):
                var.set(val)

        if "run_historical" in data:
            try:
                self.run_historical_var.set(bool(data.get("run_historical")))
            except Exception:
                pass
        if "run_standard_rust" in data:
            try:
                self.run_standard_rust_var.set(bool(data.get("run_standard_rust")))
            except Exception:
                pass
        if "run_montecarlo" in data:
            try:
                self.run_montecarlo_var.set(bool(data.get("run_montecarlo")))
            except Exception:
                pass
        if "std_rust_runner" in data:
            try:
                v = data.get("std_rust_runner")
                if isinstance(v, str) and v.strip():
                    self.std_rust_runner_var.set(v.strip())
            except Exception:
                pass
        if "rust_root" in data:
            rr = data.get("rust_root")
            if isinstance(rr, str):
                self.rust_root_var.set(rr)
        _set_if_allowed(self.mc_preset_var, data.get("mc_preset"), ["quick", "default", "heavy"])
        try:
            self._apply_backend_mode()
        except Exception:
            pass

        _set_if_allowed(self.day_var, data.get("day"), ["All", "0", "-1", "-2"])
        _set_if_allowed(self.match_trades_var, data.get("match_trades"), ["all", "worse", "none"])

        if "merge_pnl" in data:
            try:
                self.merge_pnl_var.set(bool(data.get("merge_pnl")))
            except Exception:
                pass
        if "open_visualizer" in data:
            try:
                self.vis_var.set(bool(data.get("open_visualizer")))
            except Exception:
                pass

        out_dir = data.get("output_dir")
        if isinstance(out_dir, str) and out_dir.strip():
            self.output_dir_var.set(out_dir)

        # Algorithms selection
        algo_map = data.get("algorithms", {})
        if isinstance(algo_map, dict) and self._algo_check_vars:
            by_name = {Path(p).name: (p, var) for p, var in self._algo_check_vars.items()}
            missing = 0
            for name, selected in algo_map.items():
                if not isinstance(name, str):
                    continue
                hit = by_name.get(name)
                if not hit:
                    missing += 1
                    continue
                _, var = hit
                try:
                    var.set(bool(selected))
                except Exception:
                    pass
            if missing and scenario_name:
                self._log(f"[WARN] Scenario '{scenario_name}': {missing} algorithm(s) not found in algorithms/")

        # Dataset selection
        ds_map = data.get("datasets", {})
        if isinstance(ds_map, dict) and self._dataset_vars:
            missing = 0
            for alias, selected in ds_map.items():
                if not isinstance(alias, str):
                    continue
                var = self._dataset_vars.get(alias)
                if not var:
                    missing += 1
                    continue
                try:
                    var.set(bool(selected))
                except Exception:
                    pass
            if missing and scenario_name:
                self._log(f"[WARN] Scenario '{scenario_name}': {missing} dataset(s) not found in registry")
        self._suspend_scenario_autosave = False

    def _prompt_scenario_name(self, *, initial: str = "") -> str | None:
        try:
            dlg = ctk.CTkInputDialog(text="Scenario name:", title="Save Scenario")
            if initial:
                try:
                    dlg._entry.delete(0, "end")
                    dlg._entry.insert(0, initial)
                except Exception:
                    pass
            name = dlg.get_input()
        except Exception:
            return None
        if not name:
            return None
        name = str(name).strip()
        if not name:
            return None
        if name.lower() == "current":
            return None
        return name

    def _new_scenario_clicked(self):
        name = self._prompt_scenario_name()
        if not name:
            return
        if name in self._scenarios:
            messagebox.showwarning("Scenario exists", f"A scenario named '{name}' already exists.")
            return
        self._scenarios[name] = self._collect_scenario()
        self._active_scenario = name
        self._save_scenarios()
        # Add just the new tab (no full rebuild) and mark active.
        if getattr(self, "_scenario_tabs_container", None) is None:
            self._rebuild_scenario_bar()
        else:
            self._create_scenario_tab(name, closable=True)
            self._update_scenario_tab_styles()
        self._log(f"Saved scenario: {name}")

    def _save_scenario_clicked(self):
        # Kept for backwards compatibility; scenarios auto-save while active.
        if self._active_scenario == "Current":
            self._new_scenario_clicked()
            return
        if self._active_scenario not in self._scenarios:
            return
        self._scenarios[self._active_scenario] = self._collect_scenario()
        self._save_scenarios()
        self._log(f"Updated scenario: {self._active_scenario}")

    def _delete_scenario_clicked(self):
        # Kept for backwards compatibility (button removed from UI).
        self._delete_scenario_by_name(self._active_scenario)

    # ── Run logic ─────────────────────────────────────────────────

    def _start_run(self):
        selected_algos = [p for p, v in self._algo_check_vars.items() if v.get()]
        selected_ds = [alias for alias, v in self._dataset_vars.items() if v.get()]
        run_hist = bool(self.run_historical_var.get())
        run_std_rust = bool(self.run_standard_rust_var.get())
        run_mc = bool(self.run_montecarlo_var.get())
        rust_root = (self.rust_root_var.get() or "").strip()
        std_rust_runner = (self.std_rust_runner_var.get() or "auto").strip().lower()

        if not selected_algos:
            messagebox.showwarning("Nothing selected", "Select at least one algorithm file.")
            return
        if not run_hist and not run_std_rust and not run_mc:
            messagebox.showwarning("Nothing selected", "Tick at least one backtester (Standard / Standard Rust / Monte Carlo).")
            return
        if (run_hist or run_std_rust) and not selected_ds:
            messagebox.showwarning("Nothing selected", "Select at least one dataset.")
            return
        if run_std_rust and std_rust_runner != "docker" and not rust_root:
            # Don't treat this as a failed run; just skip StdRust for this run.
            messagebox.showwarning(
                "Standard Rust not configured",
                "Standard Rust is ticked but the Rust backtester root is not set.\n\n"
                "Click 'Rust root…' and select your prosperity_rust_backtester folder (must contain datasets/).",
            )
            self._log("[WARN] Standard Rust is ticked but Rust root is not set; skipping Standard Rust for this run.")
            run_std_rust = False

        self._log_box.configure(state="normal")
        self._log_box.delete("1.0", "end")
        self._log_box.configure(state="disabled")

        self._run_results.clear()
        self._pending_visualizations.clear()
        self._cancel_event.clear()
        self._run_btn.configure(state="disabled")
        self._progress_bar.set(0)
        self._progress_label.configure(text="Starting…")

        hist_combos = [(a, d) for a in selected_algos for d in selected_ds] if run_hist else []
        rust_combos = [(a, d) for a in selected_algos for d in selected_ds] if run_std_rust else []
        mc_algos = list(selected_algos) if run_mc else []
        # Always wrap the worker so exceptions don't "silently hang" the GUI.
        worker_target = self._run_worker_safe
        worker_args = (hist_combos, rust_combos, dict(self._registry), mc_algos)

        self._work_queue = queue.Queue()
        t = threading.Thread(
            target=worker_target,
            args=worker_args,
            daemon=True,
        )
        t.start()
        self.after(100, self._poll_queue)

    def _run_worker_safe(self, hist_combos: list, rust_combos: list, registry: dict, mc_algos: list[str]):
        """
        Guard wrapper for worker execution.

        If the worker raises, Tk's main thread would keep polling forever with no updates,
        which looks like a "hang". Instead we surface the traceback and re-enable RUN.
        """
        try:
            self._run_worker_mixed(hist_combos, rust_combos, registry, mc_algos)
        except Exception:
            tb = traceback.format_exc()
            try:
                self._work_queue.put(("log_error", "[ERROR] Run worker crashed:\n" + tb.strip() + "\n"))
            except Exception:
                pass
            # Ensure the UI transitions out of "running" state.
            try:
                total = len(hist_combos or []) + len(rust_combos or []) + len(mc_algos or [])
                self._work_queue.put(("done", 0, total))
            except Exception:
                pass

    def _request_cancel(self):
        self._cancel_event.set()
        self._progress_label.configure(text="Cancelling…")

    def _run_worker_mixed(self, hist_combos: list, rust_combos: list, registry: dict, mc_algos: list[str]):
        # Run Standard (Python) first, then Standard Rust, then Monte Carlo.
        total = 0
        success_count = 0
        if hist_combos and not self._cancel_event.is_set():
            total += len(hist_combos)
            before = len([r for r in self._run_results if r.get("success")])
            self._run_worker_historical(hist_combos, registry)
            after = len([r for r in self._run_results if r.get("success")])
            success_count += max(0, after - before)
        if rust_combos and not self._cancel_event.is_set():
            total += len(rust_combos)
            before = len([r for r in self._run_results if r.get("success")])
            self._run_worker_standard_rust(rust_combos, registry)
            after = len([r for r in self._run_results if r.get("success")])
            success_count += max(0, after - before)
        if mc_algos and not self._cancel_event.is_set():
            total += len(mc_algos)
            before = len([r for r in self._run_results if r.get("success")])
            self._run_worker_montecarlo(mc_algos)
            after = len([r for r in self._run_results if r.get("success")])
            success_count += max(0, after - before)

        self._work_queue.put(("done", success_count, total))

    def _run_worker_standard_rust(self, combos: list, registry: dict):
        timestamp = time.strftime("%Y%m%d_%H%M%S")
        suite = (self.suite_name_var.get().strip() or "gui_run").replace(" ", "_")
        output_dir = Path(self.output_dir_var.get()) / f"{timestamp}_{suite}_standard_rust_gui"
        output_dir.mkdir(parents=True, exist_ok=True)

        day = self.day_var.get()
        vis = self.vis_var.get()
        rust_root = (self.rust_root_var.get() or "").strip()
        std_rust_runner = (self.std_rust_runner_var.get() or "auto").strip().lower()
        if std_rust_runner != "docker" and not rust_root:
            self._work_queue.put(("log", "[ERROR] Standard Rust selected but Rust root is not set (click 'Rust root…')."))
            for i, (algo_path, ds_alias) in enumerate(combos):
                algo_name = Path(algo_path).stem
                self._work_queue.put(("result", f"{algo_name} [StdRust]", ds_alias, None, False))
            return

        total = len(combos)
        success_count = 0
        log_paths: list[Path] = []

        for i, (algo_path, ds_alias) in enumerate(combos):
            if self._cancel_event.is_set():
                break

            algo_name = Path(algo_path).stem
            label = f"{algo_name} × {ds_alias} (StdRust)"
            self._work_queue.put(("progress", i, total, label))

            log_path = output_dir / f"{algo_name}__{ds_alias}.log"
            try:
                before_dirs = {p.name for p in output_dir.glob("backtest-*") if p.is_dir()}
                # Allow users to route StdRust through WSL/Docker/native from the GUI.
                os.environ["PROSPERITY_STD_RUST_RUNNER"] = (self.std_rust_runner_var.get() or "auto").strip()
                success, output = run_standard_rust(
                    rust_root=Path(rust_root),
                    trader_path=algo_path,
                    dataset_alias=f"round{registry.get(ds_alias, {}).get('round', '')}" if ds_alias in registry else ds_alias,
                    day=None if day == "All" else day,
                    out_log_path=log_path,
                    carry=(day == "All"),
                    persist=(day == "All"),
                )
            except Exception as e:
                success, output = False, traceback.format_exc()
                before_dirs = set()

            (output_dir / f"{algo_name}__{ds_alias}.stdout.txt").write_text(output)

            total_pnl = None
            if success:
                # Prefer the Rust artifacts: metrics.json has the true final_pnl_total.
                total_pnl = self._read_std_rust_final_pnl_from_artifacts(output_dir, before_dirs=before_dirs)
                # Fallback: parse stdout TOTAL row if artifacts aren't found.
                if total_pnl is None:
                    total_pnl = self._parse_standard_rust_total_profit(output)
            else:
                self._enqueue_failure_log(algo_name=f"{algo_name} [StdRust]", ds_alias=ds_alias, output=output)
            if success:
                success_count += 1
                if log_path.exists():
                    log_paths.append(log_path)

            self._work_queue.put(("result", f"{algo_name} [StdRust]", ds_alias, total_pnl, success))

        if vis and log_paths and not self._cancel_event.is_set():
            # Defer all visualizer opens until after ALL backtests complete.
            self._work_queue.put(("vis_batch", "log", [str(p) for p in log_paths]))

        self._work_queue.put(("done_partial", success_count, total))

    def _read_std_rust_final_pnl_from_artifacts(self, output_dir: Path, *, before_dirs: set[str] | None = None) -> float | None:
        """
        Standard Rust writes a run folder like backtest-<id>/ with metrics.json:
          { "final_pnl_total": 45536.5, ... }
        We detect the newly created run dir and pull final_pnl_total.
        """
        try:
            output_dir = Path(output_dir)
        except Exception:
            return None

        # Identify newly created run dir (best-effort).
        run_dirs: list[Path] = []
        try:
            for p in output_dir.glob("backtest-*"):
                if p.is_dir():
                    if before_dirs and p.name in before_dirs:
                        continue
                    run_dirs.append(p)
        except Exception:
            run_dirs = []

        if not run_dirs:
            return None
        try:
            run_dir = max(run_dirs, key=lambda p: p.stat().st_mtime)
        except Exception:
            run_dir = run_dirs[-1]

        metrics_path = run_dir / "metrics.json"
        if not metrics_path.exists():
            return None
        try:
            data = json.loads(metrics_path.read_text(encoding="utf-8"))
        except Exception:
            return None
        v = data.get("final_pnl_total")
        try:
            return float(v)
        except Exception:
            return None

    def _run_worker_historical(self, combos: list, registry: dict):
        timestamp = time.strftime("%Y%m%d_%H%M%S")
        suite = (self.suite_name_var.get().strip() or "gui_run").replace(" ", "_")
        output_dir = Path(self.output_dir_var.get()) / f"{timestamp}_{suite}_gui"
        output_dir.mkdir(parents=True, exist_ok=True)

        merge_pnl = self.merge_pnl_var.get()
        match_trades = self.match_trades_var.get()
        day = self.day_var.get()
        vis = self.vis_var.get()

        total = len(combos)
        success_count = 0
        log_paths: list[Path] = []

        for i, (algo_path, ds_alias) in enumerate(combos):
            if self._cancel_event.is_set():
                break

            algo_name = Path(algo_path).stem
            label = f"{algo_name} × {ds_alias}"
            self._work_queue.put(("progress", i, total, label))

            info = registry.get(ds_alias, {})
            round_num = info.get("round", 0)
            round_arg = f"{round_num}-{day}" if day != "All" else str(round_num)

            log_path = output_dir / f"{algo_name}__{ds_alias}.log"
            try:
                success, output = run_historical(
                    algo_path, [round_arg], log_path,
                    merge_pnl=merge_pnl, match_trades=match_trades,
                )
            except Exception:
                success, output = False, traceback.format_exc()
            (output_dir / f"{algo_name}__{ds_alias}.stdout.txt").write_text(output)

            total_pnl = parse_total_profit(output) if success else None
            if success:
                success_count += 1
                log_paths.append(log_path)
            else:
                self._enqueue_failure_log(algo_name=algo_name, ds_alias=ds_alias, output=output)

            self._work_queue.put(("result", algo_name, ds_alias, total_pnl, success))

        if vis and log_paths and not self._cancel_event.is_set():
            # Defer all visualizer opens until after ALL backtests complete.
            self._work_queue.put(("vis_batch", "log", [str(p) for p in log_paths]))

        # Note: if mixed mode is running, the final "done" will be emitted by the mixed wrapper.
        self._work_queue.put(("done_partial", success_count, total))

    def _run_worker_montecarlo(self, algo_paths: list[str]):
        timestamp = time.strftime("%Y%m%d_%H%M%S")
        suite = (self.suite_name_var.get().strip() or "gui_mc").replace(" ", "_")
        preset = (self.mc_preset_var.get() or "quick").strip().lower()
        output_dir = Path(self.output_dir_var.get()) / f"{timestamp}_{suite}_montecarlo_gui"
        output_dir.mkdir(parents=True, exist_ok=True)

        vis = self.vis_var.get()
        total = len(algo_paths)
        success_count = 0
        dashboards: list[Path] = []

        for i, algo_path in enumerate(algo_paths):
            if self._cancel_event.is_set():
                break

            algo_name = Path(algo_path).stem
            label = f"{algo_name} (MC: {preset})"
            self._work_queue.put(("progress", i, total, label))

            dashboard_path = output_dir / f"{algo_name}.dashboard.json"
            try:
                success, output = run_montecarlo(algo_path, dashboard_path, preset=preset)
            except Exception:
                success, output = False, traceback.format_exc()

            (output_dir / f"{algo_name}.montecarlo.stdout.txt").write_text(output)

            if success:
                success_count += 1
                dashboards.append(dashboard_path)
            else:
                self._enqueue_failure_log(algo_name=algo_name, ds_alias="MC", output=output)

            # Keep UI summary consistent; ds column becomes "MC"
            self._work_queue.put(("result", algo_name, "MC", None, success))

        if vis and dashboards and not self._cancel_event.is_set():
            # Defer all visualizer opens until after ALL backtests complete.
            self._work_queue.put(("vis_batch", "dashboard", [str(p) for p in dashboards]))

        self._work_queue.put(("done_partial", success_count, total))

    def _poll_queue(self):
        try:
            while True:
                msg = self._work_queue.get_nowait()
                kind = msg[0]

                if kind == "progress":
                    _, i, total, label = msg
                    frac = i / total if total else 0
                    self._progress_bar.set(frac)
                    self._progress_label.configure(text=f"Running {i+1}/{total}: {label}")

                elif kind == "result":
                    _, algo, ds, total_pnl, success = msg
                    self._run_results.append({"algo": algo, "ds": ds, "pnl": total_pnl, "success": success})
                    if total_pnl is not None:
                        pnl_str = f"{total_pnl:>12,.0f}"
                    else:
                        pnl_str = "        PASS" if success else "        FAIL"
                    self._log(f"  {algo} × {ds} → {pnl_str}")

                elif kind == "log":
                    self._log(msg[1])

                elif kind == "log_error":
                    self._log(msg[1], tag="error")

                elif kind == "vis_batch":
                    _, vkind, path_strs = msg
                    try:
                        paths = [Path(p) for p in (path_strs or []) if p]
                    except Exception:
                        paths = []
                    if paths:
                        self._pending_visualizations.append({"kind": str(vkind), "paths": paths})

                elif kind == "done_partial":
                    # In mixed mode we emit partial completions and only finish when all work is done.
                    # The mixed worker will send a final "done" with combined totals.
                    pass
                elif kind == "done":
                    _, success_count, total = msg
                    self._on_run_done(success_count, total)
                    return

        except queue.Empty:
            pass
        except Exception:
            # Never let the poller die; if it does, the GUI looks "hung".
            tb = traceback.format_exc()
            try:
                self._log("[ERROR] UI poller crashed; recovering…", tag="error")
                self._log(tb.strip(), tag="error")
            except Exception:
                pass

        self.after(100, self._poll_queue)

    def _on_run_done(self, success_count: int, total: int):
        self._run_btn.configure(state="normal")
        self._progress_bar.set(1.0)

        if self._cancel_event.is_set():
            self._progress_label.configure(text=f"Cancelled — {success_count}/{total} ran")
        else:
            self._progress_label.configure(text=f"Done — {success_count}/{total} succeeded")

        self._print_summary()
        self._maybe_open_visualizers_after_run()

    def _maybe_open_visualizers_after_run(self):
        # Open visualizers only after all work is done (and only when requested).
        if self._cancel_event.is_set():
            return
        if not bool(self.vis_var.get()):
            return
        batches = list(self._pending_visualizations or [])
        if not batches:
            return

        def _runner():
            try:
                self._open_visualization_batches(batches)
            except Exception as e:
                # Keep failures non-fatal to the GUI run.
                self._work_queue.put(("log", f"[WARN] Failed to open visualizer(s): {e}"))

        threading.Thread(target=_runner, daemon=True).start()

    def _open_visualization_batches(self, batches: list[dict]):
        """
        Open visualizers sequentially, *after* all backtests are finished.

        Optimization: start ONE visualizer server total, and ONE file server per run directory.
        This avoids spawning a new server process/thread for every log.
        """
        import webbrowser

        url_host = (os.environ.get("PROSPERITY_URL_HOST", "localhost") or "localhost").strip()
        # Start a single visualizer server instance for this whole batch.
        vis_port = start_visualizer_server()

        file_ports_by_dir: dict[Path, int] = {}

        def file_port_for_dir(d: Path) -> int:
            d = d.resolve()
            if d in file_ports_by_dir:
                return file_ports_by_dir[d]
            port = start_file_server(d)
            file_ports_by_dir[d] = port
            # Give the server a moment to bind before opening tabs.
            time.sleep(0.15)
            return port

        # Preserve the exact batch ordering as collected from the workers.
        for batch in batches:
            if self._cancel_event.is_set():
                return
            kind = (batch.get("kind") or "").strip().lower()
            paths: list[Path] = list(batch.get("paths") or [])
            for p in paths:
                if self._cancel_event.is_set():
                    return
                try:
                    p = Path(p)
                    run_dir = p.parent
                    fp = file_port_for_dir(run_dir)
                    file_url = f"http://{url_host}:{fp}/{p.name}"
                    vis_url = f"http://{url_host}:{vis_port}/?open={file_url}"
                    self._work_queue.put(("log", f"  Opening visualizer: {p.name}"))
                    webbrowser.open(vis_url)
                    # Small delay to avoid browser/server thrash.
                    time.sleep(0.25)
                except Exception as e:
                    self._work_queue.put(("log", f"[WARN] Visualizer open failed for {p}: {e}"))

    def _print_summary(self):
        if not self._run_results:
            return
        self._log("\n=== Results Summary ===")
        for r in self._run_results:
            if r["pnl"] is not None:
                pnl_str = f"{r['pnl']:,.0f}"
            else:
                pnl_str = "PASS" if r.get("success") else "FAIL"
            self._log(f"  {r['algo']} × {r['ds']}  →  {pnl_str}")
        ok = sum(1 for r in self._run_results if r["success"])
        self._log(f"\nTotal: {len(self._run_results)} combos, {ok} succeeded")

    # ── Log helper ────────────────────────────────────────────────

    def _enqueue_failure_log(self, *, algo_name: str, ds_alias: str, output: str):
        # Keep GUI responsive: cap huge outputs but still include the reason/trace.
        out = output or ""
        cap = 12_000
        if len(out) > cap:
            out = out[:cap] + "\n... (truncated) ..."
        header = f"[FAIL] {algo_name} × {ds_alias}"
        self._work_queue.put(("log_error", header + "\n" + out.strip() + "\n"))

    def _log(self, msg: str, *, tag: str | None = None):
        self._log_box.configure(state="normal")
        tb = getattr(self._log_box, "_textbox", None) or getattr(self._log_box, "textbox", None)
        if tag and tb is not None:
            try:
                tb.insert("end", msg + "\n", tag)
            except Exception:
                self._log_box.insert("end", msg + "\n")
        else:
            self._log_box.insert("end", msg + "\n")
        self._log_box.see("end")
        self._log_box.configure(state="disabled")


def main():
    ctk.set_appearance_mode("dark")
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()

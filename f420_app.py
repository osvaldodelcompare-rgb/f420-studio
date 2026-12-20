#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""f420_app.py - Interfaz gráfica para programar la radio Icom IC-F420-11.

Aplicación de escritorio (tkinter/ttk) en español, con el estilo de las
herramientas modernas de programación de radios (tipo CHIRP):

  * Abrir / guardar .ICF, importar / exportar .CSV.
  * Tabla de 32 canales (2 bancos de 16) y panel de edición rápida.
  * Validación estricta de la banda del IC-F420-11 (bloqueo en rojo).
  * Lectura y escritura por puerto serie con barra de progreso, registro
    de actividad y confirmación obligatoria antes de transmitir.

Ejecutar:  python3 f420_app.py  (o el lanzador ./f420_studio)
"""

from __future__ import annotations

import queue
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import f420_core as core

APP_TITLE = "F420 Studio · Programador Icom IC-F420-11"

# Colores de la interfaz
COL_BG = "#eef2f5"
COL_PANEL = "#ffffff"
COL_ACCENT = "#0b6e4f"
COL_ACCENT_DARK = "#08543c"
COL_DANGER = "#b03a2e"
COL_DANGER_DARK = "#8c2d23"
COL_TEXT = "#1f2d3a"
COL_MUTED = "#5a6b7a"
COL_INVALID_BG = "#ffd9d6"
COL_INVALID_FG = "#9b1c1c"
COL_ROW_EMPTY = "#8a99a6"
COL_ROW_OUTBAND = "#b03a2e"


def _fmt_mhz(hz: int) -> str:
    if not hz:
        return ""
    text = f"{hz / 1e6:.4f}"
    return text


class F420Studio(tk.Tk):
    def __init__(self, initial_file: str | None = None) -> None:
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("1260x850")
        self.minsize(1080, 720)
        self.configure(background=COL_BG)

        self.band = core.get_band(core.DEFAULT_BAND)
        self.icf = core.new_icf()
        self.data_loaded = False
        self.current_channel = 1
        self.editor_vars: dict[str, tk.Variable] = {}
        self.busy = False
        self.queue: "queue.Queue[tuple]" = queue.Queue()
        self.log_visible = False
        self._log_lines = 0

        self._build_styles()
        self._build_ui()
        self._refresh_table()
        self._load_channel_into_editor(1)
        self._log("F420 Studio iniciado. Abre un archivo .ICF o lee desde la radio.")
        if initial_file:
            self.after(50, lambda: self._open_path(initial_file))
        self.after(80, self._poll_queue)

    # ------------------------------------------------------------------ estilo
    def _build_styles(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        base_font = ("DejaVu Sans", 10)
        style.configure(".", font=base_font, background=COL_BG,
                        foreground=COL_TEXT)
        style.configure("TFrame", background=COL_BG)
        style.configure("Panel.TFrame", background=COL_PANEL)
        style.configure("TLabel", background=COL_BG, foreground=COL_TEXT)
        style.configure("Panel.TLabel", background=COL_PANEL)
        style.configure("Title.TLabel", font=("DejaVu Sans", 13, "bold"),
                        foreground=COL_TEXT)
        style.configure("Range.TLabel", font=("DejaVu Sans", 11, "bold"),
                        foreground=COL_ACCENT)
        style.configure("Warn.TLabel", foreground=COL_DANGER,
                        font=("DejaVu Sans", 10, "bold"))
        style.configure("Hint.TLabel", foreground=COL_MUTED,
                        font=("DejaVu Sans", 9))
        style.configure("Section.TLabel", font=("DejaVu Sans", 10, "bold"),
                        foreground=COL_ACCENT_DARK)
        style.configure("TButton", padding=(9, 5))
        style.configure("Accent.TButton", background=COL_ACCENT,
                        foreground="white", font=("DejaVu Sans", 10, "bold"),
                        padding=(12, 6))
        style.map("Accent.TButton",
                  background=[("active", COL_ACCENT_DARK),
                              ("disabled", "#9fb5ab")])
        style.configure("Danger.TButton", background=COL_DANGER,
                        foreground="white", font=("DejaVu Sans", 10, "bold"),
                        padding=(12, 6))
        style.map("Danger.TButton",
                  background=[("active", COL_DANGER_DARK),
                              ("disabled", "#c9a6a1")])
        style.configure("Small.TButton", padding=(6, 3),
                        font=("DejaVu Sans", 9))
        style.configure("TLabelframe", background=COL_PANEL,
                        bordercolor="#c9d4dc", relief="solid")
        style.configure("TLabelframe.Label", background=COL_PANEL,
                        foreground=COL_ACCENT_DARK,
                        font=("DejaVu Sans", 10, "bold"))
        style.configure("TEntry", fieldbackground="white", padding=3)
        style.configure("Invalid.TEntry", fieldbackground=COL_INVALID_BG,
                        foreground=COL_INVALID_FG, padding=3)
        style.configure("Invalid.TCombobox", fieldbackground=COL_INVALID_BG,
                        foreground=COL_INVALID_FG)
        style.configure("Treeview", background=COL_PANEL,
                        fieldbackground=COL_PANEL, rowheight=25,
                        font=("DejaVu Sans", 10))
        style.configure("Treeview.Heading", font=("DejaVu Sans", 10, "bold"),
                        background="#dfe7ec", foreground=COL_TEXT, padding=4)
        style.map("Treeview", background=[("selected", "#2e7d5b")],
                  foreground=[("selected", "white")])
        style.configure("TProgressbar", troughcolor="#dbe3e8",
                        background=COL_ACCENT, thickness=18)
        style.configure("TCheckbutton", background=COL_PANEL)
        style.configure("TRadiobutton", background=COL_PANEL)
        style.configure("TSeparator", background="#c9d4dc")

    # --------------------------------------------------------------------- UI
    def _build_ui(self) -> None:
        self.grid_rowconfigure(1, weight=3)
        self.grid_rowconfigure(2, weight=0)
        self.grid_rowconfigure(4, weight=1)
        self.grid_columnconfigure(0, weight=1)

        self._build_toolbar()
        self._build_table()
        self._build_editor()
        self._build_status()
        self._build_log()

    def _build_toolbar(self) -> None:
        bar = ttk.Frame(self, padding=(12, 10, 12, 6))
        bar.grid(row=0, column=0, sticky="ew")
        bar.grid_columnconfigure(9, weight=1)

        ttk.Button(bar, text="📂 Abrir .ICF", command=self.on_open).grid(
            row=0, column=0, padx=(0, 6))
        ttk.Button(bar, text="💾 Guardar .ICF", command=self.on_save).grid(
            row=0, column=1, padx=(0, 6))
        ttk.Button(bar, text="Importar CSV", command=self.on_import_csv).grid(
            row=0, column=2, padx=(0, 6))
        ttk.Button(bar, text="Exportar CSV", command=self.on_export_csv).grid(
            row=0, column=3, padx=(0, 12))

        ttk.Separator(bar, orient="vertical").grid(row=0, column=4, sticky="ns",
                                                  padx=(0, 12))

        ttk.Label(bar, text="Banda del equipo:").grid(row=0, column=5,
                                                     padx=(0, 6))
        self.band_var = tk.StringVar(value=self.band.label)
        self.band_combo = ttk.Combobox(
            bar, textvariable=self.band_var, state="readonly", width=20,
            values=[b.label for b in core.all_bands()])
        self.band_combo.grid(row=0, column=6, padx=(0, 14))
        self.band_combo.bind("<<ComboboxSelected>>", self._on_band_change)

        ttk.Label(bar, text="Rango permitido:", style="Hint.TLabel").grid(
            row=0, column=7, padx=(0, 6))
        self.range_label = ttk.Label(bar, text="450.000 – 470.000 MHz",
                                     style="Range.TLabel")
        self.range_label.grid(row=0, column=8, sticky="w")

        self.model_label = ttk.Label(bar, text="IC-F420-11",
                                     style="Hint.TLabel")
        self.model_label.grid(row=0, column=10, sticky="e")

        # segunda fila: puerto + radio
        row2 = ttk.Frame(bar)
        row2.grid(row=1, column=0, columnspan=11, sticky="ew", pady=(8, 0))
        ttk.Label(row2, text="Puerto serie:").pack(side="left", padx=(0, 6))
        self.port_var = tk.StringVar()
        self.port_combo = ttk.Combobox(row2, textvariable=self.port_var,
                                      width=26, state="readonly")
        self.port_combo.pack(side="left", padx=(0, 4))
        ttk.Button(row2, text="↻", style="Small.TButton", width=3,
                   command=self.refresh_ports).pack(side="left", padx=(0, 14))
        self.read_btn = ttk.Button(row2, text="⬇ Leer desde Radio",
                                  style="Accent.TButton", command=self.on_read)
        self.read_btn.pack(side="left", padx=(0, 8))
        self.write_btn = ttk.Button(row2, text="⬆ Clonar / Escribir en Radio",
                                   style="Danger.TButton", command=self.on_write)
        self.write_btn.pack(side="left")
        self.dirty_label = ttk.Label(row2, text="", style="Hint.TLabel")
        self.dirty_label.pack(side="right")
        self.refresh_ports()
        self._update_write_state()

    def _build_table(self) -> None:
        frame = ttk.Frame(self, padding=(12, 0, 12, 8))
        frame.grid(row=1, column=0, sticky="nsew")
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)

        cols = ("ch", "banco", "nombre", "rx", "tx", "pot", "ancho", "ajustes")
        self.tree = ttk.Treeview(frame, columns=cols, show="headings",
                                selectmode="browse", height=13)
        heads = {
            "ch": ("Canal", 60), "banco": ("Banco", 80),
            "nombre": ("Nombre", 150), "rx": ("RX (MHz)", 120),
            "tx": ("TX (MHz)", 120), "pot": ("Potencia", 100),
            "ancho": ("Ancho de banda", 150), "ajustes": ("Ajustes (hex)", 240),
        }
        for col, (text, width) in heads.items():
            self.tree.heading(col, text=text)
            self.tree.column(col, width=width, anchor="w" if col in
                             ("nombre", "ajustes") else "center",
                             stretch=col in ("nombre", "ajustes"))
        self.tree.tag_configure("empty", foreground=COL_ROW_EMPTY)
        self.tree.tag_configure("odd", background="#f7fafc")
        self.tree.tag_configure("outband", foreground=COL_ROW_OUTBAND)
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self.tree.bind("<Double-1>", self._on_tree_double)

        vsb = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")

    def _build_editor(self) -> None:
        outer = ttk.Frame(self, padding=(12, 0, 12, 8))
        outer.grid(row=2, column=0, sticky="ew")
        self.editor_frame = ttk.LabelFrame(
            outer, text="Edición rápida del canal", padding=(12, 8))
        self.editor_frame.pack(fill="x")
        ed = self.editor_frame

        self.ed_title = ttk.Label(ed, text="Canal 1 · Banco A",
                                  style="Section.TLabel")
        self.ed_title.grid(row=0, column=0, columnspan=8, sticky="w",
                           pady=(0, 6))

        v = self.editor_vars
        v["name"] = tk.StringVar()
        v["rx"] = tk.StringVar()
        v["tx"] = tk.StringVar()
        v["offset"] = tk.StringVar(value="5.000")
        v["power"] = tk.StringVar()
        v["width"] = tk.StringVar()
        v["tone_rx"] = tk.StringVar()
        v["tone_tx"] = tk.StringVar()
        v["scan"] = tk.BooleanVar(value=False)
        v["tail"] = tk.StringVar()

        # fila 1: nombre
        ttk.Label(ed, text="Nombre:", style="Panel.TLabel").grid(
            row=1, column=0, sticky="e", padx=(0, 4))
        self.name_entry = ttk.Entry(ed, textvariable=v["name"], width=14)
        self.name_entry.grid(row=1, column=1, sticky="w", padx=(0, 2))
        ttk.Label(ed, text="máx. 7 caracteres", style="Hint.TLabel").grid(
            row=1, column=2, sticky="w", padx=(0, 18))

        # fila 2: RX / TX
        ttk.Label(ed, text="RX (MHz):", style="Panel.TLabel").grid(
            row=2, column=0, sticky="e", padx=(0, 4), pady=3)
        self.rx_entry = ttk.Entry(ed, textvariable=v["rx"], width=12)
        self.rx_entry.grid(row=2, column=1, sticky="w", padx=(0, 14))
        ttk.Label(ed, text="TX (MHz):", style="Panel.TLabel").grid(
            row=2, column=2, sticky="e", padx=(0, 4), pady=3)
        self.tx_entry = ttk.Entry(ed, textvariable=v["tx"], width=12)
        self.tx_entry.grid(row=2, column=3, sticky="w", padx=(0, 8))

        btns = ttk.Frame(ed)
        btns.grid(row=2, column=4, columnspan=4, sticky="w")
        ttk.Button(btns, text="Copiar RX → TX", style="Small.TButton",
                   command=self.on_copy_rx_tx).pack(side="left", padx=(0, 4))
        ttk.Button(btns, text="Repetidora +", style="Small.TButton",
                   command=lambda: self.on_repeater(+1)).pack(side="left", padx=(0, 4))
        ttk.Button(btns, text="Repetidora −", style="Small.TButton",
                   command=lambda: self.on_repeater(-1)).pack(side="left", padx=(0, 4))
        ttk.Label(btns, text="Δ MHz:", style="Hint.TLabel").pack(side="left",
                                                                padx=(6, 2))
        ttk.Combobox(btns, textvariable=v["offset"], width=7,
                     values=("5.000", "10.000", "0.600", "1.600")).pack(side="left")

        # fila 3: tonos / potencia / ancho / scan
        ttk.Label(ed, text="Tono RX:", style="Panel.TLabel").grid(
            row=3, column=0, sticky="e", padx=(0, 4), pady=3)
        self.tone_rx_combo = ttk.Combobox(
            ed, textvariable=v["tone_rx"], width=12, state="disabled",
            values=["(no verificado)"])
        self.tone_rx_combo.grid(row=3, column=1, sticky="w", padx=(0, 14))

        ttk.Label(ed, text="Tono TX:", style="Panel.TLabel").grid(
            row=3, column=2, sticky="e", padx=(0, 4))
        self.tone_tx_combo = ttk.Combobox(
            ed, textvariable=v["tone_tx"], width=12, state="disabled",
            values=["(no verificado)"])
        self.tone_tx_combo.grid(row=3, column=3, sticky="w", padx=(0, 8))

        ttk.Label(ed, text="Potencia:", style="Panel.TLabel").grid(
            row=4, column=0, sticky="e", padx=(0, 4), pady=3)
        self.power_combo = ttk.Combobox(
            ed, textvariable=v["power"], width=10, state="readonly",
            values=list(core.POWER_VALUES.values()))
        self.power_combo.grid(row=4, column=1, sticky="w", padx=(0, 14))

        ttk.Label(ed, text="Ancho:", style="Panel.TLabel").grid(
            row=4, column=2, sticky="e", padx=(0, 4))
        self.width_combo = ttk.Combobox(
            ed, textvariable=v["width"], width=18, state="readonly",
            values=[core.WIDTH_VALUES[core.WIDTH_WIDE],
                    core.WIDTH_VALUES[core.WIDTH_NARROW]])
        self.width_combo.grid(row=4, column=3, sticky="w", padx=(0, 8))

        self.scan_check = ttk.Checkbutton(ed, text="Scan / Skip (no verificado)",
                                         variable=v["scan"], state="disabled")
        self.scan_check.grid(row=4, column=4, columnspan=2, sticky="w")

        # fila 5: acciones
        actions = ttk.Frame(ed)
        actions.grid(row=5, column=0, columnspan=8, sticky="ew", pady=(8, 0))
        ttk.Button(actions, text="✔ Aplicar", style="Accent.TButton",
                   command=self.on_apply).pack(side="left", padx=(0, 6))
        ttk.Button(actions, text="↺ Revertir", command=self._revert_editor).pack(
            side="left", padx=(0, 14))
        self.ed_msg = ttk.Label(actions, text="", style="Warn.TLabel")
        self.ed_msg.pack(side="left")

        # fila 6: ajustes avanzados
        adv = ttk.Frame(ed)
        adv.grid(row=6, column=0, columnspan=8, sticky="ew", pady=(6, 0))
        ttk.Label(adv, text="Ajustes avanzados (12 bytes, solo lectura):",
                  style="Hint.TLabel").pack(side="left")
        ttk.Entry(adv, textvariable=v["tail"], width=42, state="readonly",
                  font=("DejaVu Sans Mono", 9)).pack(side="left", padx=(6, 0))

        v["rx"].trace_add("write", lambda *_: self._live_validate())
        v["tx"].trace_add("write", lambda *_: self._live_validate())

    def _build_status(self) -> None:
        frame = ttk.Frame(self, padding=(12, 0, 12, 4))
        frame.grid(row=3, column=0, sticky="ew")
        frame.columnconfigure(0, weight=1)
        self.progress = ttk.Progressbar(frame, mode="determinate", maximum=100)
        self.progress.grid(row=0, column=0, sticky="ew", padx=(0, 12))
        self.status_var = tk.StringVar(value="Listo")
        ttk.Label(frame, textvariable=self.status_var).grid(row=0, column=1,
                                                           sticky="e")
        self.log_toggle = ttk.Button(frame, text="▸ Registro",
                                    style="Small.TButton",
                                    command=self.toggle_log)
        self.log_toggle.grid(row=0, column=2, padx=(12, 0))

    def _build_log(self) -> None:
        self.log_frame = ttk.Frame(self, padding=(12, 0, 12, 10))
        self.log_frame.grid(row=4, column=0, sticky="nsew")
        self.log_frame.rowconfigure(0, weight=1)
        self.log_frame.columnconfigure(0, weight=1)
        self.log_text = tk.Text(self.log_frame, height=8, wrap="none",
                               font=("DejaVu Sans Mono", 9),
                               background="#101820", foreground="#d7e0e8",
                               insertbackground="white", relief="flat")
        self.log_text.grid(row=0, column=0, sticky="nsew")
        vsb = ttk.Scrollbar(self.log_frame, orient="vertical",
                           command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=vsb.set)
        vsb.grid(row=0, column=1, sticky="ns")
        self.log_frame.grid_remove()

    # ----------------------------------------------------------------- eventos
    def _on_band_change(self, _event=None) -> None:
        label = self.band_var.get()
        for band in core.all_bands():
            if band.label == label:
                self.band = band
                break
        self.range_label.configure(text=f"{self.band.low_mhz:.3f} – "
                                       f"{self.band.high_mhz:.3f} MHz")
        self._log(f"Banda seleccionada: {self.band.label}")
        self._refresh_table()
        self._live_validate()

    def _on_tree_select(self, _event=None) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        number = int(self.tree.item(sel[0], "values")[0])
        self._load_channel_into_editor(number)

    def _on_tree_double(self, _event=None) -> None:
        self.rx_entry.focus_set()
        self.rx_entry.select_range(0, "end")

    # ------------------------------------------------------------ validación
    def _parse_field(self, var: tk.StringVar, what: str) -> int:
        text = var.get().strip()
        if not text:
            return 0
        hz = core.parse_mhz(text)
        core.validate_frequency(hz, self.band, what)
        return hz

    def _live_validate(self) -> bool:
        ok = True
        for var, entry, what in ((self.editor_vars["rx"], self.rx_entry, "RX"),
                                 (self.editor_vars["tx"], self.tx_entry, "TX")):
            text = var.get().strip()
            if not text:
                entry.configure(style="TEntry")
                continue
            try:
                self._parse_field(var, what)
                entry.configure(style="TEntry")
            except core.FrequencyError as exc:
                entry.configure(style="Invalid.TEntry")
                self.ed_msg.configure(text=str(exc))
                ok = False
        if ok:
            self.ed_msg.configure(text="")
        return ok

    # ------------------------------------------------------------- utilidades
    def _band_is_ok(self, hz: int) -> bool:
        return hz == 0 or self.band.contains(hz)

    def _refresh_table(self) -> None:
        selected = self.current_channel
        self.tree.delete(*self.tree.get_children())
        for ch in self.icf.channels():
            name = ch.name or ""
            rx = _fmt_mhz(ch.rx_hz)
            tx = _fmt_mhz(ch.tx_hz)
            if ch.enabled:
                pot = core.POWER_VALUES.get(ch.power, "?")
                ancho = core.WIDTH_VALUES[core.WIDTH_NARROW if ch.narrow
                                         else core.WIDTH_WIDE]
                tags = ["odd"] if ch.number % 2 else []
                if not (self._band_is_ok(ch.rx_hz) and self._band_is_ok(ch.tx_hz)):
                    tags.append("outband")
            else:
                name, rx, tx, pot, ancho = "—", "—", "—", "—", "—"
                tags = ["empty"]
            self.tree.insert("", "end", iid=str(ch.number), tags=tags,
                             values=(ch.number, f"B{ch.bank}-{ch.channel_in_bank:02d}",
                                     name, rx, tx, pot, ancho,
                                     ch.tail.hex(" ").upper()))
        if str(selected) in self.tree.get_children():
            self.tree.selection_set(str(selected))
            self.tree.see(str(selected))

    def _load_channel_into_editor(self, number: int) -> None:
        self.current_channel = number
        ch = self.icf.get_channel(number)
        v = self.editor_vars
        v["name"].set(ch.name)
        v["rx"].set("" if not ch.rx_hz else f"{ch.rx_hz / 1e6:.4f}")
        v["tx"].set("" if not ch.tx_hz else f"{ch.tx_hz / 1e6:.4f}")
        v["power"].set(core.POWER_VALUES.get(ch.power, "Alta"))
        v["width"].set(core.WIDTH_VALUES[core.WIDTH_NARROW if ch.narrow
                                       else core.WIDTH_WIDE])
        v["tone_rx"].set("(no verificado)")
        v["tone_tx"].set("(no verificado)")
        v["scan"].set(False)
        v["tail"].set(ch.tail.hex(" ").upper())
        self.ed_title.configure(
            text=f"Canal {number} · Banco {'AB'[ch.bank - 1]} · "
                 f"posición {ch.channel_in_bank} del banco")
        self.ed_msg.configure(text="")
        self.rx_entry.configure(style="TEntry")
        self.tx_entry.configure(style="TEntry")

    def _revert_editor(self) -> None:
        self._load_channel_into_editor(self.current_channel)

    def _log(self, message: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        self.log_text.configure(state="normal")
        self.log_text.insert("end", f"[{stamp}] {message}\n")
        self._log_lines += 1
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def toggle_log(self) -> None:
        self.log_visible = not self.log_visible
        if self.log_visible:
            self.log_frame.grid()
            self.log_toggle.configure(text="▾ Registro")
        else:
            self.log_frame.grid_remove()
            self.log_toggle.configure(text="▸ Registro")

    def _update_write_state(self) -> None:
        state = "normal" if (self.data_loaded and not self.busy) else "disabled"
        self.write_btn.configure(state=state)
        self.read_btn.configure(state="disabled" if self.busy else "normal")

    # ------------------------------------------------------- acciones archivo
    def on_open(self) -> None:
        path = filedialog.askopenfilename(
            title="Abrir archivo .ICF",
            filetypes=[("Archivos ICF de Icom", "*.ICF *.icf"),
                       ("Todos los archivos", "*")])
        if not path:
            return
        self._open_path(path)

    def _open_path(self, path: str) -> None:
        try:
            icf = core.IcfFile.load(path)
        except core.IcfError as exc:
            messagebox.showerror("No se pudo abrir", str(exc), parent=self)
            return
        self.icf = icf
        self.data_loaded = True
        hint = icf.band_hint()
        if hint is not None:
            self.band = hint
            self.band_var.set(hint.label)
            self.range_label.configure(text=f"{hint.low_mhz:.3f} – "
                                           f"{hint.high_mhz:.3f} MHz")
        self._refresh_table()
        self._load_channel_into_editor(1)
        self._update_write_state()
        self.dirty_label.configure(text=Path(path).name)
        self._log(f"Abierto: {path}")
        for w in icf.warnings:
            self._log(f"AVISO: {w}")
        if hint:
            self._log(f"Banda detectada por las frecuencias: {hint.label}")
        self.status_var.set(f"Cargado {Path(path).name}")

    def on_save(self) -> None:
        path = filedialog.asksaveasfilename(
            title="Guardar archivo .ICF", defaultextension=".ICF",
            initialfile="MI_RADIO.ICF",
            filetypes=[("Archivos ICF de Icom", "*.ICF"), ("Todos", "*")])
        if not path:
            return
        try:
            self.icf.save(path)
        except core.IcfError as exc:
            messagebox.showerror("No se pudo guardar", str(exc), parent=self)
            return
        self._log(f"Guardado: {path}")
        self.status_var.set(f"Guardado {Path(path).name}")

    def on_import_csv(self) -> None:
        path = filedialog.askopenfilename(
            title="Importar CSV",
            filetypes=[("CSV", "*.csv"), ("Todos los archivos", "*")])
        if not path:
            return
        try:
            count = core.import_csv(self.icf, path, self.band)
        except (core.IcfError, core.FrequencyError) as exc:
            messagebox.showerror("Importación bloqueada", str(exc), parent=self)
            self._log(f"ERROR al importar CSV: {exc}")
            return
        self._refresh_table()
        self._load_channel_into_editor(self.current_channel)
        self._log(f"Importados {count} canales desde {path}")
        self.status_var.set(f"{count} canales importados")

    def on_export_csv(self) -> None:
        path = filedialog.asksaveasfilename(
            title="Exportar CSV", defaultextension=".csv",
            initialfile="canales.csv", filetypes=[("CSV", "*.csv")])
        if not path:
            return
        try:
            count = core.export_csv(self.icf, path)
        except OSError as exc:
            messagebox.showerror("No se pudo exportar", str(exc), parent=self)
            return
        self._log(f"Exportados {count} canales a {path}")
        self.status_var.set(f"Exportados {count} canales")

    # -------------------------------------------------------- edición de canal
    def on_copy_rx_tx(self) -> None:
        self.editor_vars["tx"].set(self.editor_vars["rx"].get())
        self._live_validate()

    def on_repeater(self, sign: int) -> None:
        try:
            rx = self._parse_field(self.editor_vars["rx"], "RX")
        except core.FrequencyError as exc:
            self.ed_msg.configure(text=str(exc))
            return
        if not rx:
            self.ed_msg.configure(text="Introduce primero la frecuencia RX.")
            return
        try:
            offset = core.parse_mhz(self.editor_vars["offset"].get() or "5.000")
        except core.FrequencyError:
            offset = 5_000_000
        tx = rx + sign * offset
        var = self.editor_vars["tx"]
        var.set(f"{tx / 1e6:.4f}")
        self._live_validate()

    def on_apply(self) -> None:
        if not self._live_validate():
            return
        try:
            rx = self._parse_field(self.editor_vars["rx"], "RX")
            tx = self._parse_field(self.editor_vars["tx"], "TX")
        except core.FrequencyError as exc:
            self.ed_msg.configure(text=str(exc))
            return
        if not rx:
            self.ed_msg.configure(text="La frecuencia RX es obligatoria.")
            return
        if tx and not rx:
            self.ed_msg.configure(text="No puede haber TX sin RX.")
            return
        ch = self.icf.get_channel(self.current_channel)
        ch.rx_hz = rx
        ch.tx_hz = tx
        ch.name = self.editor_vars["name"].get().strip()[:7]
        ch.power = core.POWER_BY_LABEL.get(
            self.editor_vars["power"].get(), ch.power)
        ch.narrow = (self.editor_vars["width"].get()
                     == core.WIDTH_VALUES[core.WIDTH_NARROW])
        try:
            self.icf.update_channel(ch, self.band)
        except core.FrequencyError as exc:
            self.ed_msg.configure(text=str(exc))
            return
        self._refresh_table()
        self._load_channel_into_editor(self.current_channel)
        self._log(f"Canal {self.current_channel} actualizado: "
                  f"RX {rx / 1e6:.4f} MHz / TX {tx / 1e6:.4f} MHz")
        self.status_var.set(f"Canal {self.current_channel} actualizado")

    # ------------------------------------------------------------ puerto serie
    def refresh_ports(self) -> None:
        ports = core.discover_ports()
        self.port_combo.configure(values=ports)
        if ports and self.port_var.get() not in ports:
            self.port_var.set(ports[0])
        if not ports:
            self.port_var.set("")
            self._log("No se detectaron puertos serie en /dev.")

    def _port(self) -> str:
        port = self.port_var.get().strip()
        if not port:
            messagebox.showwarning("Puerto", "Selecciona un puerto serie.",
                                   parent=self)
        return port

    def _start_task(self, kind: str) -> None:
        if self.busy:
            return
        self.busy = True
        self.progress.configure(value=0)
        self._update_write_state()
        threading.Thread(target=self._worker, args=(kind,), daemon=True).start()

    def _worker(self, kind: str) -> None:
        port = self.port_var.get().strip()

        def log(msg: str) -> None:
            self.queue.put(("log", msg))

        def progress(value: int, msg: str) -> None:
            self.queue.put(("progress", value, msg))

        try:
            if kind == "read":
                progress(0, "Abriendo puerto…")
                model, memory = core.read_from_radio(
                    port, progress=progress, log=log)
                self.queue.put(("read_ok", model, memory))
            else:
                model = bytes.fromhex(self.icf.model)
                memory = bytes(self.icf.memory)
                ok = core.write_to_radio(port, model, memory,
                                         progress=progress, log=log)
                self.queue.put(("write_ok", ok))
        except Exception as exc:  # noqa: BLE001 - se muestra al usuario
            self.queue.put(("error", str(exc)))

    def _poll_queue(self) -> None:
        try:
            while True:
                msg = self.queue.get_nowait()
                kind = msg[0]
                if kind == "log":
                    self._log(msg[1])
                elif kind == "progress":
                    self.progress.configure(value=msg[1])
                    self.status_var.set(msg[2])
                elif kind == "error":
                    self._finish_task()
                    self._log(f"ERROR: {msg[1]}")
                    messagebox.showerror("Operación fallida", msg[1], parent=self)
                elif kind == "read_ok":
                    self._finish_task()
                    self._on_read_ok(msg[1], msg[2])
                elif kind == "write_ok":
                    self._finish_task()
                    if msg[1]:
                        messagebox.showinfo(
                            "Escritura completada",
                            "La radio confirmó la escritura (E6).\n"
                            "Apaga y enciende la radio para usar la nueva "
                            "programación.", parent=self)
                    else:
                        messagebox.showwarning(
                            "Sin confirmación",
                            "No se recibió el acuse E6 de la radio.\n"
                            "Comprueba el registro de actividad antes de "
                            "usar la radio.", parent=self)
        except queue.Empty:
            pass
        self.after(80, self._poll_queue)

    def _finish_task(self) -> None:
        self.busy = False
        self.progress.configure(value=0)
        self._update_write_state()

    def _on_read_ok(self, model: bytes, memory: bytes) -> None:
        mem = bytearray(memory[:core.MEM_SIZE])
        if len(mem) < core.MEM_SIZE:
            mem.extend(b"\x00" * (core.MEM_SIZE - len(mem)))
        model_hex = bytes(mem[0:4]).hex().upper()
        if model_hex == "00000000":
            model_hex = model.hex().upper()
        self.icf = core.IcfFile(model=model_hex,
                                comment="#Leído desde la radio",
                                memory=mem)
        self.data_loaded = True
        self._refresh_table()
        self._load_channel_into_editor(1)
        self._update_write_state()
        self.dirty_label.configure(text="(leído de la radio)")
        self._log(f"Lectura completada: modelo {model_hex}, "
                  f"{len(memory)} bytes de memoria.")
        self.status_var.set("Lectura completada")

    def on_read(self) -> None:
        if not self._port():
            return
        self._log(f"Leyendo de la radio por {self.port_var.get()} …")
        self._start_task("read")

    def on_write(self) -> None:
        port = self._port()
        if not port:
            return
        if not self.data_loaded:
            messagebox.showwarning(
                "Sin datos", "Abre un .ICF o lee primero desde la radio.",
                parent=self)
            return
        programmed = sum(1 for ch in self.icf.channels() if ch.enabled)
        if not messagebox.askyesno(
                "Confirmar escritura en la radio",
                "Se va a ESCRIBIR en la radio:\n\n"
                f"  Puerto: {port}\n"
                f"  Equipo: IC-F420-11\n"
                f"  Canales programados: {programmed} de 32\n"
                f"  Rango permitido: {self.band.low_mhz:.3f} – "
                f"{self.band.high_mhz:.3f} MHz\n\n"
                "Esto sobrescribe la programación actual del equipo.\n"
                "¿Seguro que quieres continuar?", parent=self, icon="warning"):
            self._log("Escritura cancelada por el usuario.")
            return
        self._log(f"Iniciando escritura en {port} …")
        self._start_task("write")


def main() -> int:
    import sys
    app = F420Studio(initial_file=sys.argv[1] if len(sys.argv) > 1 else None)
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

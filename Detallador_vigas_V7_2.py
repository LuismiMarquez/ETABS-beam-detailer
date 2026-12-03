# -*- coding: utf-8 -*-
"""
Detallador y Diseñador Interactivo de Vigas de Concreto Reforzado (ETABS / ACI 318-19/25 / DES)
Versión 8.0 (basado en V7.2 con revisión normativa integral ACI 318 + Manual ETABS):
  - Motor de cálculo ACI 318 (flexión, cortante por capacidad Ve/Mpr, torsión y acero de piel) en motor_diseno_aci318.py.
  - Generación automática de despiece inicial completo que cubre la demanda y respeta zonas de traslapo 2h.
  - Edición interactiva en tiempo real tipo DC CAD con barra de verificación permanente (semáforo).
  - Nueva pestaña de Torsión y Acero de Piel (ACI 318 Cap. 22.7, Sec. 9.5.4, 9.6.4, 9.7.2.3, 9.7.5).
  - Persistencia JSON multi-viga sin pérdida de datos y recarga completa en sesión sin reiniciar.
"""

import os
import sys
import json
import math
import datetime
import tempfile
import tkinter as tk
from tkinter import ttk, messagebox, filedialog, simpledialog

try:
    import comtypes.client
except Exception:
    comtypes = None

import matplotlib.pyplot as plt
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

import motor_diseno_aci318 as aci

COLOR_CALIBRE_HEX = {
    "#3": "#00838f",
    "#4": "#2e7d32",
    "#5": "#8e24aa",
    "#6": "#1565c0",
    "#7": "#ef6c00",
    "#8": "#c62828",
    "#9": "#afb42b",
    "#10": "#6d4c41",
}


class DetalladorVigasApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Gestor CAD de Diseño y Despiece de Vigas - ACI 318 / ETABS (Profesional)")
        self.root.geometry("1560x960")

        self.SapModel = None
        # Clave interna del eje activo en self.ejes_extraidos (NUNCA se corrompe al renombrar para exportar)
        self.eje_key_activo = ""
        # Nombre asignado para visualización/exportación del eje activo
        self.viga_label = ""
        self.demanda_top = []
        self.demanda_bot = []
        self.demanda_v_req = []
        self.estaciones = []
        self.columnas_graficas = []
        self.vigas_graficas = []
        self.envolventes_tramos = []
        self.longitud_eje_real = 0.0

        self.barras = []
        self.bar_id_counter = 1
        self.rebar_db = {k: aci.REBAR_DB[k] for k in ["#3", "#4", "#5", "#6", "#7", "#8"]}
        self.diametros_db = {k: aci.DIAMETROS_DB[k] for k in ["#3", "#4", "#5", "#6", "#7", "#8"]}
        self.flejes_db = list(aci.CALIBRES_FLEJES)

        self.datos_cortante = []
        self.datos_torsion = []
        self.piel_por_tramo = {}  # viga_idx -> {'filas_prov': int, 'tipo_piel': str, 'Tu_override': float|None}
        self.cortante_usuario = {}  # nombre_zona -> {'ramas': int, 'tipo_est': str, 's_col_cm': float}
        self.cortes = []
        self.ejes_extraidos = {}
        self.ruta_json_acumulado = None
        self.ultima_verif_flexion = {}
        self.preferencias_detallado = aci.normalizar_preferencias_detallado()

        # --- Estado Drag & Drop (ax_barras interactivo) ---
        self._dragging_bar = None
        self._drag_edge = None
        self._drag_tol = 0.18
        self._snap = 0.05
        self._bar_artists = {}
        self._piel_artists = []
        self._cort_artists = []
        self._selected_bar_id = None
        self._handle_artists = []
        self._cargando_ui = False

        self.crear_interfaz()
        self.root.after(400, self.conectar_etabs)
        self.root.protocol("WM_DELETE_WINDOW", self.cerrar_aplicacion)

    def cerrar_aplicacion(self):
        self.SapModel = None
        for fig_attr in ("fig", "fig_flex", "fig_cortante", "fig_torsion", "fig_cortes"):
            if hasattr(self, fig_attr):
                try:
                    plt.close(getattr(self, fig_attr))
                except Exception:
                    pass
        self.root.quit()
        self.root.destroy()

    def conectar_etabs(self):
        if comtypes is None:
            self.lbl_estado.config(text="Sin comtypes (modo JSON/offline activo)", fg="#777777")
            return
        try:
            self.lbl_estado.config(text="Buscando ETABS...", fg="orange")
            self.root.update()
            helper = comtypes.client.CreateObject("ETABSv1.Helper")
            helper = helper.QueryInterface(comtypes.gen.ETABSv1.cHelper)
            try:
                myETABSObject = helper.GetObject("CSI.ETABS.API.ETABSObject")
                self.SapModel = myETABSObject.SapModel
            except Exception:
                try:
                    myETABSObject = comtypes.client.GetActiveObject("CSI.ETABS.API.ETABSObject")
                    self.SapModel = myETABSObject.SapModel
                except Exception:
                    self.lbl_estado.config(text="ETABS no detectado (puedes cargar JSON).", fg="#b36b00")
                    return

            self.SapModel.SetPresentUnits(9)  # N, mm, °C
            self.lbl_estado.config(text="¡Conectado a ETABS! (Unidades: N, mm)", fg="green")
            self.btn_extraer.config(state="normal")
            self.btn_todos.config(state="normal")
        except Exception:
            self.lbl_estado.config(text="Sin conexión ETABS (modo JSON/offline activo).", fg="#b36b00")

    # ================= INTERFAZ GRÁFICA =================

    def crear_interfaz(self):
        frame_izq = tk.Frame(self.root, width=460)
        frame_izq.pack(side="left", fill="y", padx=8, pady=5)
        frame_izq.pack_propagate(False)

        # 1. Extracción y Proyecto
        f_ext = tk.LabelFrame(frame_izq, text="1. Extracción ETABS / Eje Activo", padx=8, pady=4)
        f_ext.pack(fill="x", pady=3)
        self.lbl_estado = tk.Label(f_ext, text="Iniciando...", font=("Arial", 8, "bold"))
        self.lbl_estado.pack(anchor="w")

        f_ext_btns = tk.Frame(f_ext)
        f_ext_btns.pack(fill="x", pady=2)
        self.btn_extraer = tk.Button(
            f_ext_btns, text="⬇ Eje Seleccionado", state="disabled", bg="#fcf8e3",
            font=("Arial", 8, "bold"), command=self.extraer_diseno
        )
        self.btn_extraer.pack(side="left", expand=True, fill="x", padx=1)
        self.btn_todos = tk.Button(
            f_ext_btns, text="🌐 Todas las Vigas", state="disabled", bg="#d9edf7",
            font=("Arial", 8, "bold"), command=self.extraer_todo_modelo
        )
        self.btn_todos.pack(side="left", expand=True, fill="x", padx=1)

        f_sel_eje = tk.Frame(f_ext)
        f_sel_eje.pack(fill="x", pady=2)
        tk.Label(f_sel_eje, text="Eje:", font=("Arial", 8, "bold")).pack(side="left")
        self.cmb_ejes = ttk.Combobox(f_sel_eje, state="readonly", width=32)
        self.cmb_ejes.pack(side="left", expand=True, fill="x", padx=2)
        self.cmb_ejes.bind("<<ComboboxSelected>>", lambda e: self.cargar_eje_combo())

        # Por defecto activado para cumplir DES / ETABS SMF (ACI 318 Sec. 18.6.3.2)
        self.aplicar_nsr_envolvente = tk.BooleanVar(value=True)
        tk.Checkbutton(
            f_ext,
            text="Aplicar mínimos sísmicos DES/ACI 18.6.3.2 (0.5Mu / 0.25Mu)",
            variable=self.aplicar_nsr_envolvente,
            command=self.refrescar_envolvente_activa,
            font=("Arial", 8),
            fg="#cc6600",
        ).pack(anchor="w")

        # 1B. Tabla y Editor de Apoyos / Conexiones (Columnas y Vigas Transversales)
        f_ap = tk.LabelFrame(frame_izq, text="Apoyos y Conexiones del Eje (Columnas / Vigas)", padx=6, pady=3)
        f_ap.pack(fill="x", pady=2)
        cols_ap = ("Eje", "X(m)", "Tipo", "Sección", "BxH(cm)")
        self.tree_apoyos = ttk.Treeview(f_ap, columns=cols_ap, show="headings", height=3)
        for c_ap, w_ap in [("Eje", 32), ("X(m)", 48), ("Tipo", 62), ("Sección", 95), ("BxH(cm)", 75)]:
            self.tree_apoyos.heading(c_ap, text=c_ap)
            self.tree_apoyos.column(c_ap, width=w_ap, anchor="center")
        self.tree_apoyos.pack(fill="x", pady=1)
        self.tree_apoyos.bind("<<TreeviewSelect>>", self.on_tree_apoyo_select)

        f_ap_ed = tk.Frame(f_ap)
        f_ap_ed.pack(fill="x", pady=1)
        self.cmb_ap_tipo = ttk.Combobox(f_ap_ed, values=["Columna", "Viga"], width=8, state="readonly")
        self.cmb_ap_tipo.current(0)
        self.cmb_ap_tipo.pack(side="left", padx=1)
        tk.Label(f_ap_ed, text="Sec:", font=("Arial", 7)).pack(side="left")
        self.ent_ap_prop = tk.Entry(f_ap_ed, width=9, font=("Arial", 8))
        self.ent_ap_prop.pack(side="left", padx=1)
        tk.Label(f_ap_ed, text="B(cm):", font=("Arial", 7)).pack(side="left")
        self.ent_ap_b = tk.Entry(f_ap_ed, width=4, font=("Arial", 8))
        self.ent_ap_b.pack(side="left", padx=1)
        tk.Label(f_ap_ed, text="H(cm):", font=("Arial", 7)).pack(side="left")
        self.ent_ap_h = tk.Entry(f_ap_ed, width=4, font=("Arial", 8))
        self.ent_ap_h.pack(side="left", padx=1)
        tk.Button(
            f_ap_ed, text="💾 Aplicar", bg="#e0f2f1", font=("Arial", 7, "bold"),
            command=self.actualizar_apoyo_seleccionado
        ).pack(side="right", padx=2)

        # 2. Parámetros y Auto-Despiece
        f_auto = tk.LabelFrame(frame_izq, text="2. Despiece Automático y Parámetros", padx=8, pady=4)
        f_auto.pack(fill="x", pady=3)
        f_a1 = tk.Frame(f_auto)
        f_a1.pack(fill="x", pady=2)
        tk.Label(f_a1, text="L.Com(m):").pack(side="left")
        self.ent_lcom = tk.Entry(f_a1, width=5)
        self.ent_lcom.insert(0, "12.0")
        self.ent_lcom.pack(side="left", padx=2)
        tk.Label(f_a1, text="Trasl.(m):").pack(side="left")
        self.ent_ltras = tk.Entry(f_a1, width=5)
        self.ent_ltras.insert(0, "0.70")
        self.ent_ltras.pack(side="left", padx=2)
        tk.Label(f_a1, text="Gancho(m):").pack(side="left")
        self.ent_gancho_auto = tk.Entry(f_a1, width=5)
        self.ent_gancho_auto.insert(0, "0.30")
        self.ent_gancho_auto.pack(side="left", padx=2)
        tk.Label(f_a1, text="Rec(cm):").pack(side="left")
        self.ent_rec = tk.Entry(f_a1, width=4)
        self.ent_rec.insert(0, "4.0")
        self.ent_rec.pack(side="left", padx=2)
        self.ent_rec.bind("<Return>", lambda e: self.recalcular_todo_en_vivo())

        f_a_btns = tk.Frame(f_auto)
        f_a_btns.pack(fill="x", pady=(3, 1))
        tk.Button(
            f_a_btns,
            text="🤖 Generar Despiece Inicial (ACI 318)",
            bg="#2e7d32",
            fg="white",
            font=("Arial", 8, "bold"),
            command=lambda: self.generar_despiece_automatico(silencioso=False),
        ).pack(side="left", fill="x", expand=True, padx=(0, 2))
        tk.Button(
            f_a_btns,
            text="⚙️ Preferencias",
            bg="#e8eaf6",
            fg="#1a237e",
            font=("Arial", 8, "bold"),
            command=self.abrir_preferencias_detallado,
        ).pack(side="right")

        self.lbl_prefs_resumen = tk.Label(
            f_auto,
            text=self._resumen_preferencias_str(),
            font=("Arial", 7),
            fg="#37474f",
            anchor="w",
        )
        self.lbl_prefs_resumen.pack(fill="x", pady=(0, 2))

        f_a2 = tk.Frame(f_auto)
        f_a2.pack(fill="x", pady=2)
        tk.Label(f_a2, text="Prop. Sup:").pack(side="left")
        self.spn_a_csup = tk.Spinbox(f_a2, from_=2, to=10, width=3)
        self.spn_a_csup.pack(side="left")
        self.cmb_a_tsup = ttk.Combobox(f_a2, values=list(self.rebar_db.keys()), width=4, state="readonly")
        self.cmb_a_tsup.current(2)
        self.cmb_a_tsup.pack(side="left", padx=2)
        tk.Label(f_a2, text="Inf:").pack(side="left", padx=(6, 0))
        self.spn_a_cinf = tk.Spinbox(f_a2, from_=2, to=10, width=3)
        self.spn_a_cinf.pack(side="left")
        self.cmb_a_tinf = ttk.Combobox(f_a2, values=list(self.rebar_db.keys()), width=4, state="readonly")
        self.cmb_a_tinf.current(2)
        self.cmb_a_tinf.pack(side="left", padx=2)
        tk.Button(
            f_a2, text="⚡ Solo Continuo", bg="#d9edf7", font=("Arial", 8),
            command=self.generar_continuo
        ).pack(side="right", padx=2)

        # 3. Editor Interactivo tipo DC CAD
        f_edit = tk.LabelFrame(frame_izq, text="3. Editor Interactivo de Barras (Tiempo Real)", padx=8, pady=4)
        f_edit.pack(fill="x", pady=3)
        f_e1 = tk.Frame(f_edit)
        f_e1.pack(fill="x")
        self.cmb_cara = ttk.Combobox(f_e1, values=["Superior", "Inferior"], width=8, state="readonly")
        self.cmb_cara.current(0)
        self.cmb_cara.pack(side="left", padx=2)
        self.cmb_rol = ttk.Combobox(f_e1, values=["Continuo", "Bastón"], width=8, state="readonly")
        self.cmb_rol.current(1)
        self.cmb_rol.pack(side="left", padx=2)
        self.spn_cant = tk.Spinbox(f_e1, from_=1, to=12, width=3, command=self._auto_aplicar_si_activo)
        self.spn_cant.pack(side="left", padx=2)
        self.cmb_tipo = ttk.Combobox(f_e1, values=list(self.rebar_db.keys()), width=4, state="readonly")
        self.cmb_tipo.current(2)
        self.cmb_tipo.pack(side="left", padx=2)
        self.cmb_tipo.bind("<<ComboboxSelected>>", lambda e: self._auto_aplicar_si_activo())
        self.cmb_cara.bind("<<ComboboxSelected>>", lambda e: self._auto_aplicar_si_activo())
        self.cmb_rol.bind("<<ComboboxSelected>>", lambda e: self._auto_aplicar_si_activo())

        self.edicion_en_vivo = tk.BooleanVar(value=True)
        tk.Checkbutton(
            f_e1, text="En vivo", variable=self.edicion_en_vivo, font=("Arial", 7, "bold"), fg="#1565c0"
        ).pack(side="right")

        f_e2 = tk.Frame(f_edit)
        f_e2.pack(fill="x", pady=3)
        tk.Label(f_e2, text="X1:").pack(side="left")
        self.ent_x1 = tk.Entry(f_e2, width=6)
        self.ent_x1.pack(side="left", padx=1)
        tk.Label(f_e2, text="X2:").pack(side="left")
        self.ent_x2 = tk.Entry(f_e2, width=6)
        self.ent_x2.pack(side="left", padx=1)
        tk.Label(f_e2, text="G1:").pack(side="left", padx=(4, 0))
        self.ent_g1 = tk.Entry(f_e2, width=5)
        self.ent_g1.insert(0, "0.00")
        self.ent_g1.pack(side="left", padx=1)
        tk.Label(f_e2, text="G2:").pack(side="left")
        self.ent_g2 = tk.Entry(f_e2, width=5)
        self.ent_g2.insert(0, "0.00")
        self.ent_g2.pack(side="left", padx=1)
        for ent in (self.ent_x1, self.ent_x2, self.ent_g1, self.ent_g2):
            ent.bind("<Return>", lambda e: self.update_bar())

        f_ebtns = tk.Frame(f_edit)
        f_ebtns.pack(fill="x", pady=2)
        tk.Button(f_ebtns, text="➕ Añadir", bg="#dff0d8", width=11, command=self.add_bar).pack(side="left", expand=True, padx=1)
        tk.Button(f_ebtns, text="🔄 Actualizar", bg="#fcf8e3", width=11, command=self.update_bar).pack(side="left", expand=True, padx=1)
        tk.Button(f_ebtns, text="❌ Borrar", bg="#f2dede", width=11, command=self.delete_bar).pack(side="left", expand=True, padx=1)

        # 4. Tabla Maestra de Barras
        f_tbl = tk.Frame(frame_izq)
        f_tbl.pack(fill="both", expand=True, pady=2)
        cols = ("ID", "Cara", "Rol", "Barra", "X1", "X2", "G1", "G2", "L_Cort")
        scroll_t = tk.Scrollbar(f_tbl, orient="vertical")
        self.tree = ttk.Treeview(f_tbl, columns=cols, show="headings", height=5, yscrollcommand=scroll_t.set)
        scroll_t.config(command=self.tree.yview)
        for c in cols:
            self.tree.heading(c, text=c)
            self.tree.column(c, width=38, anchor="center")
        self.tree.column("ID", width=28)
        self.tree.column("Cara", width=54)
        self.tree.column("Rol", width=56)
        self.tree.column("Barra", width=46)
        self.tree.column("L_Cort", width=46)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll_t.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self.on_tree_select)

        f_vis = tk.Frame(frame_izq)
        f_vis.pack(fill="x", pady=2)
        self.mostrar_confinamiento = tk.BooleanVar(value=True)
        tk.Checkbutton(
            f_vis, text="👁 Zonas 2H", variable=self.mostrar_confinamiento,
            command=self.actualizar_grafica, font=("Arial", 8, "bold"), fg="#cc6600"
        ).pack(side="left")
        self.mostrar_piel = tk.BooleanVar(value=True)
        tk.Checkbutton(
            f_vis, text="👁 Piel/Torsión", variable=self.mostrar_piel,
            command=self.actualizar_grafica, font=("Arial", 8, "bold"), fg="#6a1b9a"
        ).pack(side="left", padx=(8, 0))

        # 5. Persistencia JSON Multi-viga y Exportación Directa (AutoCAD + Word VBA)
        f_json_box = tk.LabelFrame(frame_izq, text="4. Persistencia JSON y Exportación Directa", padx=6, pady=4)
        f_json_box.pack(fill="x", pady=3)
        f_json = tk.Frame(f_json_box)
        f_json.pack(fill="x", pady=1)
        tk.Button(
            f_json, text="💾 Guardar Viga", bg="#4cae4c", fg="white", font=("Arial", 8, "bold"),
            command=self.exportar_json
        ).pack(side="left", expand=True, fill="x", padx=1)
        tk.Button(
            f_json, text="📥 Cargar JSON", bg="#337ab7", fg="white", font=("Arial", 8, "bold"),
            command=self.cargar_desde_json
        ).pack(side="left", expand=True, fill="x", padx=1)
        tk.Button(
            f_json, text="📂 Cambiar Archivo", bg="#f0ad4e", fg="white", font=("Arial", 8),
            command=self.cambiar_archivo_json
        ).pack(side="left", padx=1)
        f_exp_dir = tk.Frame(f_json_box)
        f_exp_dir.pack(fill="x", pady=(3, 1))
        tk.Button(
            f_exp_dir, text="📐 Exportar a AutoCAD", bg="#0277bd", fg="white", font=("Arial", 8, "bold"),
            command=self.exportar_directo_autocad
        ).pack(side="left", expand=True, fill="x", padx=1)
        tk.Button(
            f_exp_dir, text="📄 Exportar memoria de cálculo", bg="#4a148c", fg="white", font=("Arial", 8, "bold"),
            command=self.exportar_memoria_calculo_word
        ).pack(side="left", expand=True, fill="x", padx=1)
        self.lbl_ruta_json = tk.Label(f_json_box, text="Sin archivo JSON activo", font=("Arial", 7), fg="#555555", anchor="w")
        self.lbl_ruta_json.pack(fill="x", pady=(2, 0))

        # ================= PANEL DERECHO: SEMÁFORO PERMANENTE + NOTEBOOK =================
        self.frame_der = tk.Frame(self.root)
        self.frame_der.pack(side="right", fill="both", expand=True, padx=8, pady=6)

        # Barra permanente de verificación en tiempo real (visible en TODAS las pestañas, estilo DC CAD)
        self.f_semaforo = tk.Frame(self.frame_der, bg="#263238", pady=4, padx=6)
        self.f_semaforo.pack(fill="x", pady=(0, 5))
        self.lbl_sem_titulo = tk.Label(
            self.f_semaforo, text="VERIFICACIÓN ACI 318:", bg="#263238", fg="#cfd8dc", font=("Arial", 8, "bold")
        )
        self.lbl_sem_titulo.pack(side="left", padx=(2, 8))

        def _crear_badge(texto_ini):
            lbl = tk.Label(
                self.f_semaforo, text=texto_ini, bg="#546e7a", fg="white",
                font=("Consolas", 8, "bold"), padx=7, pady=2, relief="flat"
            )
            lbl.pack(side="left", padx=3)
            return lbl

        self.bdg_flex = _crear_badge("Flexión: --")
        self.bdg_norma = _crear_badge("18.6.3/Cuantías: --")
        self.bdg_tras = _crear_badge("Traslapos: --")
        self.bdg_cort = _crear_badge("Cortante: --")
        self.bdg_tors = _crear_badge("Torsión/Piel: --")
        self.bdg_peso = _crear_badge("Acero: --")

        self.notebook = ttk.Notebook(self.frame_der)
        self.notebook.pack(fill="both", expand=True)

        # --- PESTAÑA 1: DESPIECE FÍSICO ---
        self.tab_despiece = tk.Frame(self.notebook)
        self.notebook.add(self.tab_despiece, text="📐 Despiece Físico")
        self.fig, (self.ax_top, self.ax_barras, self.ax_bot) = plt.subplots(3, 1, figsize=(8, 9.5), sharex=True)
        self.canvas = FigureCanvasTkAgg(self.fig, master=self.tab_despiece)
        self.canvas.get_tk_widget().pack(fill="both", expand=True)
        self.canvas.mpl_connect("button_press_event", self.on_barras_press)
        self.canvas.mpl_connect("motion_notify_event", self.on_barras_motion)
        self.canvas.mpl_connect("button_release_event", self.on_barras_release)
        try:
            self.canvas.mpl_connect("pick_event", self.on_cortante_pick)
        except Exception:
            pass

        # --- PESTAÑA 2: VERIFICACIÓN FLEXIÓN ---
        self.tab_flexion = tk.Frame(self.notebook)
        self.notebook.add(self.tab_flexion, text="📊 Verificación Flexión")
        self.fig_flex, self.ax_flex = plt.subplots(figsize=(8, 5.5))
        self.canvas_flex = FigureCanvasTkAgg(self.fig_flex, master=self.tab_flexion)
        self.canvas_flex.get_tk_widget().pack(fill="both", expand=True)
        self.txt_alertas = tk.Text(self.tab_flexion, height=6, bg="#fff8e1", fg="#4e342e", font=("Consolas", 9, "bold"))
        self.txt_alertas.pack(fill="x", padx=5, pady=4)

        f_combos = tk.LabelFrame(self.tab_flexion, text="Combos de Diseño Extraídos de ETABS", padx=5, pady=3)
        f_combos.pack(fill="x", padx=5, pady=3)
        self.lbl_combos = tk.Label(f_combos, text="Sin combos cargados", fg="#666666", font=("Arial", 8))
        self.lbl_combos.pack(anchor="w")
        f_combo_body = tk.Frame(f_combos)
        f_combo_body.pack(fill="both", expand=True)
        scroll_combos = tk.Scrollbar(f_combo_body, orient="vertical")
        self.lst_combos = tk.Listbox(
            f_combo_body, selectmode="multiple", exportselection=False, height=3,
            yscrollcommand=scroll_combos.set, font=("Consolas", 8)
        )
        scroll_combos.config(command=self.lst_combos.yview)
        self.lst_combos.pack(side="left", fill="both", expand=True)
        scroll_combos.pack(side="right", fill="y")
        f_combo_btns = tk.Frame(f_combos)
        f_combo_btns.pack(fill="x")
        tk.Button(f_combo_btns, text="☑ Todos", command=lambda: self.lst_combos.select_set(0, "end")).pack(side="left", padx=2)
        tk.Button(f_combo_btns, text="☐ Ninguno", command=lambda: self.lst_combos.select_clear(0, "end")).pack(side="left", padx=2)
        tk.Button(
            f_combo_btns, text="🔄 Recalcular Envolvente", bg="#337ab7", fg="white",
            font=("Arial", 8, "bold"), command=self.recalcular_con_combos
        ).pack(side="left", padx=8)

        # --- PESTAÑA 3: CORTANTE CAPACIDAD ---
        self.tab_cortante = tk.Frame(self.notebook)
        self.notebook.add(self.tab_cortante, text="✂️ Cortante Capacidad")
        f_param_c = tk.Frame(self.tab_cortante, bg="#e8f4f8", pady=4, padx=6)
        f_param_c.pack(fill="x")

        self.chk_sin_vc_conf = tk.BooleanVar(value=True)
        tk.Checkbutton(
            f_param_c, text="Anular Vc en 2h (ACI 18.6.5.2)", variable=self.chk_sin_vc_conf,
            bg="#e8f4f8", font=("Arial", 8), command=lambda: self.actualizar_verificacion_cortante(preservar_usuario=True)
        ).pack(side="left", padx=4)

        self.chk_phi_060 = tk.BooleanVar(value=False)
        tk.Checkbutton(
            f_param_c, text="φ sísmico = 0.60 (ETABS φs,seismic; desmarcado = 0.75 ACI 21.2.1)",
            variable=self.chk_phi_060, bg="#e8f4f8", font=("Arial", 8),
            command=lambda: self.actualizar_verificacion_cortante(preservar_usuario=True)
        ).pack(side="left", padx=6)

        tk.Label(f_param_c, text="S.mín(cm):", bg="#e8f4f8", font=("Arial", 8)).pack(side="left", padx=(8, 2))
        self.ent_smin = tk.Entry(f_param_c, width=4)
        self.ent_smin.insert(0, "7.5")
        self.ent_smin.pack(side="left")

        tk.Button(
            f_param_c, text="⚡ Auto-diseñar Estribos", command=self.autodisenar_flejes,
            bg="#2e7d32", fg="white", font=("Arial", 8, "bold")
        ).pack(side="right", padx=4)
        tk.Button(
            f_param_c, text="🔄 Re-analizar", command=lambda: self.actualizar_verificacion_cortante(preservar_usuario=True),
            bg="#5bc0de", fg="white", font=("Arial", 8, "bold")
        ).pack(side="right", padx=2)

        # Columnas 100% alineadas con los datos insertados (corrección de desalineación de V7.2)
        cols_c = (
            "Tramo", "Zona", "X1", "X2", "Ve (kN)", "Vu (kN)", "Phi",
            "Vc (kN)", "Vs_req", "At/s", "Ramas", "Calibre", "S_req", "S_col", "Estado"
        )
        self.tree_cort = ttk.Treeview(self.tab_cortante, columns=cols_c, show="headings", height=8)
        for c in cols_c:
            self.tree_cort.heading(c, text=c)
            self.tree_cort.column(c, width=52, anchor="center")
        self.tree_cort.column("Tramo", width=56)
        self.tree_cort.column("Zona", width=98)
        self.tree_cort.column("Estado", width=92)
        self.tree_cort.pack(fill="x", pady=4)
        self.tree_cort.bind("<<TreeviewSelect>>", self.on_tree_cortante_select)

        f_edit_c = tk.LabelFrame(self.tab_cortante, text="Editar Zona Seleccionada (clic en tabla o en gráfico)", padx=8, pady=4, bg="#fcf8e3")
        f_edit_c.pack(fill="x", pady=3)
        tk.Label(f_edit_c, text="Ramas:", bg="#fcf8e3").pack(side="left")
        self.spn_c_ramas = tk.Spinbox(f_edit_c, values=(2, 3, 4, 6), width=4)
        self.spn_c_ramas.pack(side="left", padx=4)
        tk.Label(f_edit_c, text="Calibre:", bg="#fcf8e3").pack(side="left")
        self.cmb_c_tipo = ttk.Combobox(f_edit_c, values=self.flejes_db, width=5, state="readonly")
        self.cmb_c_tipo.pack(side="left", padx=4)
        tk.Label(f_edit_c, text="S. Colocada (cm):", bg="#fcf8e3").pack(side="left")
        self.ent_c_s = tk.Entry(f_edit_c, width=6)
        self.ent_c_s.pack(side="left", padx=4)
        self.ent_c_s.bind("<Return>", lambda e: self.actualizar_zona_cortante())
        tk.Button(
            f_edit_c, text="💾 Aplicar a Zona", command=self.actualizar_zona_cortante,
            bg="#5cb85c", fg="white", font=("Arial", 8, "bold")
        ).pack(side="left", padx=12)
        self.lbl_info_zona_c = tk.Label(f_edit_c, text="", bg="#fcf8e3", fg="#555555", font=("Consolas", 8))
        self.lbl_info_zona_c.pack(side="left", padx=8)

        self.fig_cortante, self.ax_v2 = plt.subplots(figsize=(8, 4.2))
        self.canvas_cortante = FigureCanvasTkAgg(self.fig_cortante, master=self.tab_cortante)
        self.canvas_cortante.get_tk_widget().pack(fill="both", expand=True)
        self.canvas_cortante.mpl_connect("pick_event", self.on_cortante_pick)

        # --- PESTAÑA 4 (NUEVA): TORSIÓN Y ACERO DE PIEL (ACI 318 Cap. 22.7 y Sec. 9.7.2.3) ---
        self.tab_torsion = tk.Frame(self.notebook)
        self.notebook.add(self.tab_torsion, text="🌀 Torsión y Acero de Piel")

        f_param_t = tk.Frame(self.tab_torsion, bg="#ede7f6", pady=4, padx=6)
        f_param_t.pack(fill="x")
        tk.Label(f_param_t, text="Criterio Torsión:", bg="#ede7f6", font=("Arial", 8, "bold")).pack(side="left")
        self.cmb_modo_torsion = ttk.Combobox(
            f_param_t,
            values=["Equilibrio (Tu completo - ETABS)", "Compatibilidad (Tope φTcr - ACI 22.7.3.2)"],
            width=34,
            state="readonly",
        )
        self.cmb_modo_torsion.current(0)
        self.cmb_modo_torsion.pack(side="left", padx=4)
        self.cmb_modo_torsion.bind("<<ComboboxSelected>>", lambda e: self.recalcular_todo_en_vivo())

        tk.Label(f_param_t, text="Distribución Al:", bg="#ede7f6", font=("Arial", 8, "bold")).pack(side="left", padx=(6, 2))
        self.cmb_dist_torsion = ttk.Combobox(
            f_param_t,
            values=["Proporcional perímetro (x0/ph, y0/ph)", "Tercios (1/3 Sup, 1/3 Inf, 1/3 Lat)"],
            width=30,
            state="readonly",
        )
        self.cmb_dist_torsion.current(0)
        self.cmb_dist_torsion.pack(side="left", padx=4)
        self.cmb_dist_torsion.bind("<<ComboboxSelected>>", lambda e: self.recalcular_todo_en_vivo())

        tk.Button(
            f_param_t, text="⚡ Auto-diseñar Piel", bg="#6a1b9a", fg="white", font=("Arial", 8, "bold"),
            command=self.autodisenar_piel_todos
        ).pack(side="right", padx=4)

        cols_t = (
            "Tramo", "Sec (cm)", "Tu (kN·m)", "φTth", "φTcr", "Req.T",
            "At/s req", "At/s prov", "Al_tot", "Al_sup/inf", "Al_lat", "Piel(h>90)", "Filas/Cara", "Calibre", "Ganchos", "As_lat", "Estado"
        )
        self.tree_tors = ttk.Treeview(self.tab_torsion, columns=cols_t, show="headings", height=6)
        for c in cols_t:
            self.tree_tors.heading(c, text=c)
            self.tree_tors.column(c, width=52, anchor="center")
        self.tree_tors.column("Sec (cm)", width=60)
        self.tree_tors.column("Ganchos", width=68)
        self.tree_tors.column("Estado", width=70)
        self.tree_tors.pack(fill="x", pady=4)
        self.tree_tors.bind("<<TreeviewSelect>>", self.on_tree_torsion_select)

        f_edit_t = tk.LabelFrame(self.tab_torsion, text="Editar Refuerzo por Torsión y Acero de Piel del Tramo Seleccionado", padx=8, pady=4, bg="#f3e5f5")
        f_edit_t.pack(fill="x", pady=3)
        f_et1 = tk.Frame(f_edit_t, bg="#f3e5f5")
        f_et1.pack(fill="x", pady=2)
        tk.Label(f_et1, text="Tu manual (kN·m):", bg="#f3e5f5", font=("Arial", 8)).pack(side="left")
        self.ent_t_tu = tk.Entry(f_et1, width=6)
        self.ent_t_tu.pack(side="left", padx=3)
        tk.Label(f_et1, text="Filas/cara:", bg="#f3e5f5", font=("Arial", 8)).pack(side="left", padx=(5, 2))
        self.spn_t_filas = tk.Spinbox(f_et1, from_=0, to=6, width=3)
        self.spn_t_filas.pack(side="left", padx=2)
        tk.Label(f_et1, text="Cal.:", bg="#f3e5f5", font=("Arial", 8)).pack(side="left", padx=(5, 2))
        self.cmb_t_tipo = ttk.Combobox(f_et1, values=list(self.rebar_db.keys()), width=4, state="readonly")
        self.cmb_t_tipo.current(1)  # #4
        self.cmb_t_tipo.pack(side="left", padx=2)
        tk.Label(f_et1, text="Gancho Izq:", bg="#f3e5f5", font=("Arial", 8)).pack(side="left", padx=(6, 2))
        self.cmb_t_gizq = ttk.Combobox(f_et1, values=["Ninguno", "90°", "135°"], width=7, state="readonly")
        self.cmb_t_gizq.current(0)
        self.cmb_t_gizq.pack(side="left", padx=2)
        tk.Label(f_et1, text="Gancho Der:", bg="#f3e5f5", font=("Arial", 8)).pack(side="left", padx=(5, 2))
        self.cmb_t_gder = ttk.Combobox(f_et1, values=["Ninguno", "90°", "135°"], width=7, state="readonly")
        self.cmb_t_gder.current(0)
        self.cmb_t_gder.pack(side="left", padx=2)
        tk.Label(f_et1, text="X1(m):", bg="#f3e5f5", font=("Arial", 8)).pack(side="left", padx=(6, 1))
        self.ent_t_x1 = tk.Entry(f_et1, width=6)
        self.ent_t_x1.pack(side="left", padx=2)
        tk.Label(f_et1, text="X2(m):", bg="#f3e5f5", font=("Arial", 8)).pack(side="left", padx=(4, 1))
        self.ent_t_x2 = tk.Entry(f_et1, width=6)
        self.ent_t_x2.pack(side="left", padx=2)
        tk.Button(
            f_et1, text="💾 Actualizar Piel/Torsión", bg="#7b1fa2", fg="white", font=("Arial", 8, "bold"),
            command=self.actualizar_tramo_torsion
        ).pack(side="right", padx=4)

        f_et2 = tk.Frame(f_edit_t, bg="#f3e5f5")
        f_et2.pack(fill="x", pady=2)
        tk.Label(f_et2, text="Estribo Cerrado por Torsión en el Tramo — Calibre:", bg="#f3e5f5", font=("Arial", 8, "bold"), fg="#4a148c").pack(side="left")
        self.cmb_t_est_tipo = ttk.Combobox(f_et2, values=self.flejes_db, width=4, state="readonly")
        self.cmb_t_est_tipo.current(0)
        self.cmb_t_est_tipo.pack(side="left", padx=4)
        tk.Label(f_et2, text="Separación s (cm):", bg="#f3e5f5", font=("Arial", 8)).pack(side="left", padx=(6, 2))
        self.ent_t_est_s = tk.Entry(f_et2, width=6)
        self.ent_t_est_s.insert(0, "10.0")
        self.ent_t_est_s.pack(side="left", padx=3)
        tk.Button(
            f_et2, text="🔄 Aplicar Estribo Torsión al Tramo", bg="#4a148c", fg="white", font=("Arial", 8, "bold"),
            command=self.aplicar_estribo_torsion_tramo
        ).pack(side="left", padx=8)
        self.lbl_t_at_info = tk.Label(f_et2, text="", bg="#f3e5f5", font=("Arial", 8), fg="#333333")
        self.lbl_t_at_info.pack(side="left", padx=8)

        self.fig_torsion, self.ax_tors = plt.subplots(figsize=(8, 3.6))
        self.canvas_torsion = FigureCanvasTkAgg(self.fig_torsion, master=self.tab_torsion)
        self.canvas_torsion.get_tk_widget().pack(fill="both", expand=True)

        self.txt_hipotesis_tors = tk.Text(self.tab_torsion, height=5, bg="#f5f5f5", fg="#333333", font=("Consolas", 8))
        self.txt_hipotesis_tors.pack(fill="x", padx=5, pady=3)
        self._escribir_notas_torsion()

        # --- PESTAÑA 5: CORTES DE SECCIÓN ---
        self.tab_cortes = tk.Frame(self.notebook)
        self.notebook.add(self.tab_cortes, text="🏗️ Cortes de Sección")
        f_btn_cortes = tk.Frame(self.tab_cortes)
        f_btn_cortes.pack(fill="x", padx=5, pady=3)
        tk.Button(
            f_btn_cortes, text="✂️ Generar Cortes", command=self.generar_cortes,
            bg="#337ab7", fg="white", font=("Arial", 9, "bold")
        ).pack(side="left", padx=2)
        tk.Label(f_btn_cortes, text="Puntos X (m):", font=("Arial", 8, "bold")).pack(side="left", padx=(8, 2))
        self.ent_cortes_manuales = tk.Entry(f_btn_cortes, width=28, font=("Consolas", 8))
        self.ent_cortes_manuales.pack(side="left", padx=2)
        self.ent_cortes_manuales.bind("<Return>", lambda e: self.generar_cortes())
        tk.Button(f_btn_cortes, text="🧹 Limpiar", command=self.limpiar_cortes_manuales, bg="#f2dede", font=("Arial", 8)).pack(side="left", padx=2)
        self.modo_clic_corte = tk.BooleanVar(value=False)
        tk.Checkbutton(
            f_btn_cortes, text="📍 Añadir por clic en viga", variable=self.modo_clic_corte,
            font=("Arial", 8), fg="#2e6da4"
        ).pack(side="left", padx=5)
        self.lbl_info_cortes = tk.Label(f_btn_cortes, text="Sin cortes", font=("Arial", 8), fg="#555555")
        self.lbl_info_cortes.pack(side="left", padx=10)
        self.fig_cortes = plt.figure(figsize=(9, 6))
        self.canvas_cortes = FigureCanvasTkAgg(self.fig_cortes, master=self.tab_cortes)
        self.canvas_cortes.get_tk_widget().pack(fill="both", expand=True)

    def _escribir_notas_torsion(self, detalle_extra=""):
        if not hasattr(self, "txt_hipotesis_tors"):
            return
        self.txt_hipotesis_tors.delete("1.0", tk.END)
        texto = (
            "CRITERIO NORMATIVO ACI 318-19/25 Y MANUAL ETABS (Torsión + Acero de Piel):\n"
            "• Umbral (Sec. 22.7.4.1 / 9.5.4.1): Si Tu < φ·Tth (φ=0.75, Tth=0.083·λ·√f'c·Acp²/pcp), la torsión puede despreciarse.\n"
            "• Aplastamiento V+T (Sec. 22.7.7.1) y Armadura (22.7.6.1, θ=45°, fy/fyt≤420 MPa): At/s se suma (Av+2At)/s en estribo cerrado perimetral.\n"
            "• Criterio ETABS para Al: ETABS reporta Al por separado; aquí se distribuye al perímetro (Sup/Inf/Laterales) y se suma a flexión (Sec. 9.5.4.3).\n"
            "• Acero de Piel por Peralte (Sec. 9.7.2.3 / Tabla 24.3.2): Obligatorio si h > 900 mm (aunque Tu=0; ETABS no lo incluye en tablas). "
            "No se suma a φMn por conservación.\n"
        )
        if detalle_extra:
            texto += detalle_extra
        self.txt_hipotesis_tors.insert("1.0", texto)

    # ================= EXTRACCIÓN DESDE ETABS =================

    def _obtener_vigas_modelo(self):
        ret = self.SapModel.FrameObj.GetNameList()
        if not ret or ret[-1] != 0:
            return []
        vigas = []
        for name in ret[1]:
            name = str(name)
            orient = None
            try:
                ro = self.SapModel.FrameObj.GetDesignOrientation(name)
                if ro and ro[-1] == 0:
                    orient = int(ro[0])
            except Exception:
                pass
            if orient is None:
                try:
                    rp = self.SapModel.FrameObj.GetPoints(name)
                    c1 = self.SapModel.PointObj.GetCoordCartesian(str(rp[0]))
                    c2 = self.SapModel.PointObj.GetCoordCartesian(str(rp[1]))
                    if abs(float(c1[2]) - float(c2[2])) < 0.1 and abs(float(c2[0]) - float(c1[0])) + abs(float(c2[1]) - float(c1[1])) > 0.5:
                        orient = 1
                except Exception:
                    pass
            if orient == 1:
                vigas.append(name)
        return vigas

    def _agrupar_en_ejes(self, vigas):
        info = {}
        for v in vigas:
            try:
                rp = self.SapModel.FrameObj.GetPoints(v)
                p1, p2 = str(rp[0]), str(rp[1])
                c1 = self.SapModel.PointObj.GetCoordCartesian(p1)
                c2 = self.SapModel.PointObj.GetCoordCartesian(p2)
                info[v] = {
                    "p1": p1, "p2": p2,
                    "x1": float(c1[0]), "y1": float(c1[1]), "z": float(c1[2]),
                    "x2": float(c2[0]), "y2": float(c2[1]),
                }
            except Exception:
                pass

        nodos = {}
        for v, d in info.items():
            nodos.setdefault(d["p1"], []).append(v)
            nodos.setdefault(d["p2"], []).append(v)

        visitados = set()
        cadenas = []
        for v in info:
            if v in visitados:
                continue
            cola = [v]
            visitados.add(v)
            cadena = []
            while cola:
                actual = cola.pop()
                cadena.append(actual)
                d = info[actual]
                dx, dy = d["x2"] - d["x1"], d["y2"] - d["y1"]
                L = math.hypot(dx, dy) or 1.0
                ux, uy = dx / L, dy / L
                for nodo in (d["p1"], d["p2"]):
                    for vecino in nodos.get(nodo, []):
                        if vecino in visitados or vecino == actual:
                            continue
                        dv = info[vecino]
                        dxv, dyv = dv["x2"] - dv["x1"], dv["y2"] - dv["y1"]
                        Lv = math.hypot(dxv, dyv) or 1.0
                        uvx, uvy = dxv / Lv, dyv / Lv
                        if abs(abs(ux * uvx + uy * uvy) - 1.0) < 1e-3:
                            visitados.add(vecino)
                            cola.append(vecino)
            cadenas.append(cadena)

        ejes = []
        for cadena in cadenas:
            frame_data = []
            for f in cadena:
                d = info[f]
                L_eje = math.hypot(d["x2"] - d["x1"], d["y2"] - d["y1"]) / 1000.0
                frame_data.append({
                    "name": f, "xc": (d["x1"] + d["x2"]) / 2.0, "yc": (d["y1"] + d["y2"]) / 2.0,
                    "L": L_eje, "x1": d["x1"], "x2": d["x2"], "y1": d["y1"], "y2": d["y2"],
                    "p1": d["p1"], "p2": d["p2"],
                })
            if not frame_data:
                continue
            dx = max(f["xc"] for f in frame_data) - min(f["xc"] for f in frame_data)
            dy = max(f["yc"] for f in frame_data) - min(f["yc"] for f in frame_data)
            if dx >= dy:
                frame_data.sort(key=lambda item: item["xc"])
                for f in frame_data:
                    f["rev"] = f["x1"] > f["x2"]
            else:
                frame_data.sort(key=lambda item: item["yc"])
                for f in frame_data:
                    f["rev"] = f["y1"] > f["y2"]

            labels = []
            story = ""
            for f in frame_data:
                dl = self.SapModel.FrameObj.GetLabelFromName(f["name"])
                if dl and dl[-1] == 0:
                    labels.append(str(dl[0]))
                    if not story:
                        story = str(dl[1]) if len(dl) > 1 else ""
                else:
                    labels.append(f["name"])

            nombre = f"[{story}] " + "-".join(dict.fromkeys(labels)) if story else "-".join(labels)
            ejes.append((nombre, frame_data))

        ejes.sort(key=lambda t: (round(min(f["yc"] for f in t[1]) / 1000.0, 1), min(f["xc"] for f in t[1])))
        return ejes

    def _obtener_combos_diseno_reales(self, vigas):
        design_combos = set()
        try:
            ret_dcon = self.SapModel.DesignConcrete.GetComboDef()
            if ret_dcon and ret_dcon[-1] == 0 and ret_dcon[1]:
                for c in ret_dcon[1]:
                    if str(c).strip():
                        design_combos.add(str(c).strip())
        except Exception:
            pass

        for v in vigas:
            try:
                res = self.SapModel.DesignConcrete.GetSummaryResultsBeam(v)
                if res and res[-1] == 0:
                    for array in res:
                        if isinstance(array, (tuple, list)):
                            for item in array:
                                if isinstance(item, str):
                                    val = item.strip()
                                    if val and val != v and not val.replace(".", "").replace("-", "").isdigit():
                                        design_combos.add(val)
            except Exception:
                pass

        if not design_combos:
            try:
                ret_nc = self.SapModel.RespCombo.GetNameList()
                if ret_nc and ret_nc[-1] == 0 and ret_nc[1]:
                    for c in ret_nc[1]:
                        val = str(c).strip()
                        if val and "envelope" not in val.lower():
                            design_combos.add(val)
            except Exception:
                pass

        return sorted(list(design_combos))

    def _activar_combos_output(self, combos):
        activados = []
        try:
            self.SapModel.Results.Setup.DeselectAllCasesAndCombosForOutput()
            for combo in combos:
                try:
                    if self.SapModel.Results.Setup.SetComboSelectedForOutput(combo, True) == 0:
                        activados.append(combo)
                except Exception:
                    try:
                        if self.SapModel.Results.Setup.SetComboSelectedForOutput(combo) == 0:
                            activados.append(combo)
                    except Exception:
                        pass
            self.SapModel.Results.Setup.SetOptionMultiValuedCombo(2)
        except Exception:
            pass
        return activados

    def extraer_diseno(self):
        if not self.SapModel:
            return
        try:
            res_sel = self.SapModel.SelectObj.GetSelected()
            if len(res_sel) < 4 or res_sel[-1] != 0 or res_sel[0] == 0:
                return messagebox.showwarning("Aviso", "Selecciona los tramos en ETABS.")

            num_sel, obj_types, obj_names = res_sel[0], res_sel[1], res_sel[2]
            vigas_sel = [str(obj_names[i]) for i in range(num_sel) if obj_types[i] == 2]
            if not vigas_sel:
                return messagebox.showwarning("Aviso", "Selecciona tramos de VIGA en ETABS.")

            combos = self._obtener_combos_diseno_reales(vigas_sel)
            frame_data = []
            for f in vigas_sel:
                rp = self.SapModel.FrameObj.GetPoints(f)
                p1, p2 = str(rp[0]), str(rp[1])
                x1, y1, z1 = [float(c) for c in self.SapModel.PointObj.GetCoordCartesian(p1)[:3]]
                x2, y2, z2 = [float(c) for c in self.SapModel.PointObj.GetCoordCartesian(p2)[:3]]
                L_eje = math.sqrt((x2 - x1) ** 2 + (y2 - y1) ** 2 + (z2 - z1) ** 2) / 1000.0
                frame_data.append({
                    "name": f, "xc": (x1 + x2) / 2.0, "yc": (y1 + y2) / 2.0, "L": L_eje,
                    "x1": x1, "x2": x2, "y1": y1, "y2": y2, "p1": p1, "p2": p2,
                })

            dx = max(f["xc"] for f in frame_data) - min(f["xc"] for f in frame_data)
            dy = max(f["yc"] for f in frame_data) - min(f["yc"] for f in frame_data)
            if dx >= dy:
                frame_data.sort(key=lambda item: item["xc"])
                for f in frame_data:
                    f["rev"] = f["x1"] > f["x2"]
            else:
                frame_data.sort(key=lambda item: item["yc"])
                for f in frame_data:
                    f["rev"] = f["y1"] > f["y2"]

            labels = []
            for f in frame_data:
                dl = self.SapModel.FrameObj.GetLabelFromName(f["name"])
                labels.append(str(dl[0]) if dl and dl[-1] == 0 else f["name"])
            nombre = "Eje: " + "-".join(labels)

            self._guardar_estado_en_registro()
            datos = self._ensamblar_eje(nombre, frame_data, combos)
            if datos:
                self.ejes_extraidos[nombre] = datos
                self.cmb_ejes["values"] = list(self.ejes_extraidos.keys())
                self.cmb_ejes.set(nombre)
                self.aplicar_eje(datos, clave_registro=nombre, auto_disenar_si_vacio=True)
                messagebox.showinfo(
                    "Éxito",
                    f"Eje ensamblado y pre-despiezado automáticamente según ACI 318.\n"
                    f"Combos detectados: {len(combos)}.\n"
                    f"Puedes ajustar diámetros, longitudes y estribos en tiempo real.",
                )
        except Exception as e:
            messagebox.showerror("Error", str(e))

    def extraer_todo_modelo(self):
        if not self.SapModel:
            return
        try:
            vigas = self._obtener_vigas_modelo()
            if not vigas:
                return messagebox.showwarning("Aviso", "No se encontraron vigas en el modelo.")

            ejes = self._agrupar_en_ejes(vigas)
            combos = self._obtener_combos_diseno_reales(vigas[:20])

            self._guardar_estado_en_registro()
            self.ejes_extraidos.clear()
            errores = 0
            for nombre, frame_data in ejes:
                try:
                    datos = self._ensamblar_eje(nombre, frame_data, combos)
                    if datos:
                        self.ejes_extraidos[nombre] = datos
                except Exception:
                    errores += 1

            self.cmb_ejes["values"] = list(self.ejes_extraidos.keys())
            if self.ejes_extraidos:
                self.cmb_ejes.current(0)
                self.cargar_eje_combo()
                messagebox.showinfo(
                    "Éxito",
                    f"Se extrajeron {len(self.ejes_extraidos)} ejes constructivos.\n"
                    f"({errores} ejes con errores se omitieron)",
                )
        except Exception as e:
            messagebox.showerror("Error", str(e))

    def _ensamblar_eje(self, nombre, frame_data, combos):
        """
        Extrae esfuerzos P, V2, T, M3 desde FrameForce y geometría/demandas de ETABS.
        Correcciones ACI 318 / ETABS:
          - Extrae torsión T (índice 11 de FrameForce en N·mm -> kN·m).
          - Corrige convención de signo axial de ETABS (P < 0 = compresión, P > 0 = tracción)
            separando pu_comp (compresión máxima para 18.6.5.2) y nu_min (tracción para Vc).
        """
        combos_usados = self._activar_combos_output(combos)

        estaciones, demanda_top, demanda_bot, demanda_v = [], [], [], []
        columnas_graf, vigas_graf = [], []
        env_raw, env_nsr = [], []
        offset_longitud = 0.0
        col_x_registrados = set()
        vigas_eje_set = {str(t["name"]) for t in frame_data}

        def _dimensiones_seccion_etabs(sec_name, w_def=0.40, h_def=0.40):
            """Obtiene (B_m, H_m) reales de una sección de pórtico desde ETABS (rectangular o circular)."""
            if not sec_name:
                return w_def, h_def
            try:
                ret_r = self.SapModel.PropFrame.GetRectangle(sec_name)
                if ret_r and ret_r[-1] == 0:
                    nums = [float(v) for v in ret_r if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0]
                    if len(nums) >= 2:
                        # En ETABS: t3 (nums[0]) = H, t2 (nums[1]) = B
                        return round(nums[1] / 1000.0, 3), round(nums[0] / 1000.0, 3)
            except Exception:
                pass
            try:
                ret_c = self.SapModel.PropFrame.GetCircle(sec_name)
                if ret_c and ret_c[-1] == 0:
                    nums = [float(v) for v in ret_c if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0]
                    if nums:
                        d_m = round(nums[0] / 1000.0, 3)
                        return d_m, d_m
            except Exception:
                pass
            return aci._extraer_b_h_de_texto(sec_name, w_fallback=w_def, h_fallback=h_def)

        def obtener_apoyo_en_nodo(nodo):
            """
            Detecta el elemento estructural al que llega o se conecta la viga en `nodo`:
              - Prioridad 1: Columna vertical/inclinada (|dz| > 0.1 m) -> tipo = 'Columna'
              - Prioridad 2: Viga transversal/de apoyo (|dz| <= 0.1 m, fuera del eje actual) -> tipo = 'Viga'
            Extrae su sección ('prop'), etiqueta ('label') y dimensiones reales B x H (m).
            """
            col_cand = None
            viga_cand = None
            try:
                res_c = self.SapModel.PointObj.GetConnectivity(nodo)
                if res_c and res_c[-1] == 0:
                    for i in range(res_c[0]):
                        f_name = str(res_c[2][i])
                        if res_c[1][i] == 2 and f_name not in vigas_eje_set:
                            rp = self.SapModel.FrameObj.GetPoints(f_name)
                            rc1 = self.SapModel.PointObj.GetCoordCartesian(str(rp[0]))
                            rc2 = self.SapModel.PointObj.GetCoordCartesian(str(rp[1]))
                            dz = abs(float(rc1[2]) - float(rc2[2]))
                            rc = self.SapModel.FrameObj.GetSection(f_name)
                            sec = str(rc[0]) if (rc and rc[-1] == 0) else ""
                            dl = self.SapModel.FrameObj.GetLabelFromName(f_name)
                            lbl = str(dl[0]) if (dl and dl[-1] == 0) else f_name

                            if dz > 0.1:
                                b_s, h_s = _dimensiones_seccion_etabs(sec, 0.40, 0.40)
                                col_cand = {
                                    "tipo": "Columna", "prop": sec or "Col", "label": lbl,
                                    "B": b_s, "H": h_s, "w": b_s, "h": h_s,
                                }
                            else:
                                b_s, h_s = _dimensiones_seccion_etabs(sec, 0.30, 0.45)
                                viga_cand = {
                                    "tipo": "Viga", "prop": sec or "Viga", "label": lbl,
                                    "B": b_s, "H": h_s, "w": b_s, "h": h_s,
                                }
            except Exception:
                pass
            if col_cand and viga_cand:
                col_cand["viga_transversal"] = f"{viga_cand['prop']} ({int(viga_cand['B']*100)}x{int(viga_cand['H']*100)}cm)"
                return col_cand
            return col_cand or viga_cand or {"tipo": "Columna", "prop": "", "label": "", "B": 0.0, "H": 0.0, "w": 0.0, "h": 0.0}

        def registrar_apoyo_x(x_pos, info_apoyo, w_etabs_fallback=0.0, h_viga_actual=0.45):
            xr = round(float(x_pos), 3)
            ap = dict(info_apoyo or {})
            w_real = float(ap.get("B", ap.get("w", 0.0)) or 0.0)
            if w_real <= 0.05:
                w_real = w_etabs_fallback if w_etabs_fallback > 0.05 else (0.30 if ap.get("tipo") == "Viga" else 0.40)
            h_real = float(ap.get("H", ap.get("h", 0.0)) or 0.0)
            if h_real <= 0.05:
                h_real = h_viga_actual if ap.get("tipo") == "Viga" else w_real
            ap["x"] = xr
            ap["B"] = round(w_real, 3)
            ap["H"] = round(h_real, 3)
            ap["w"] = round(w_real, 3)
            ap["h"] = round(h_real, 3)
            ap_norm = aci.normalizar_apoyo(ap, idx_orden=len(columnas_graf) + 1, h_viga_ref=h_viga_actual)

            existente = next((c for c in columnas_graf if abs(float(c["x"]) - xr) <= 0.025), None)
            if existente is None:
                columnas_graf.append(ap_norm)
                col_x_registrados.add(xr)
                return ap_norm
            else:
                if ap.get("prop") and (not existente.get("prop") or existente.get("prop", "").startswith(("C40", "V30"))):
                    existente.update(ap_norm)
                return existente

        def interp_m(x, xp, yp):
            return aci._interp_1d(x, xp, yp)

        # Mapa de todos los nodos del modelo conectados a columnas o vigas transversales (para detectar apoyos intermedios en tramos no divididos)
        nodos_modelo_coords = {}
        try:
            ret_all_f = self.SapModel.FrameObj.GetNameList()
            if ret_all_f and ret_all_f[-1] == 0 and ret_all_f[1]:
                for fn in ret_all_f[1]:
                    fn = str(fn)
                    if fn in vigas_eje_set:
                        continue
                    rp = self.SapModel.FrameObj.GetPoints(fn)
                    for pt_id in (str(rp[0]), str(rp[1])):
                        if pt_id not in nodos_modelo_coords:
                            cc = self.SapModel.PointObj.GetCoordCartesian(pt_id)
                            if cc and cc[-1] == 0:
                                nodos_modelo_coords[pt_id] = (float(cc[0]), float(cc[1]), float(cc[2]))
        except Exception:
            pass

        for tramo in frame_data:
            vu = tramo["name"]
            L_tramo = tramo["L"]

            prop_viga = "Viga"
            H_m, B_m = 0.45, 0.30
            fc_val, fy_val = 21.0, 420.0
            try:
                ret_prof = self.SapModel.FrameObj.GetSection(vu)
                if ret_prof and ret_prof[-1] == 0:
                    prop_viga = str(ret_prof[0])
                    ret_mat = self.SapModel.PropFrame.GetMaterial(prop_viga)
                    if ret_mat and ret_mat[-1] == 0:
                        mat_conc = str(ret_mat[0])
                        ret_fc = self.SapModel.PropMaterial.GetOConcrete_1(mat_conc)
                        if ret_fc and ret_fc[-1] == 0:
                            fc_val = float(ret_fc[0])
                    ret_rebar = self.SapModel.PropFrame.GetRebarBeam(prop_viga)
                    if ret_rebar and ret_rebar[-1] == 0:
                        mat_rebar = str(ret_rebar[0])
                        ret_fy = self.SapModel.PropMaterial.GetORebar_1(mat_rebar)
                        if ret_fy and ret_fy[-1] == 0:
                            fy_val = float(ret_fy[0])
                    B_m, H_m = _dimensiones_seccion_etabs(prop_viga, B_m, H_m)
            except Exception:
                pass

            # Respetar inversión geométrica del tramo (tramo['rev']) al consultar nodos izquierdo y derecho
            nodo_izq = tramo["p2"] if tramo.get("rev") else tramo["p1"]
            nodo_der = tramo["p1"] if tramo.get("rev") else tramo["p2"]
            apoyo_izq_info = obtener_apoyo_en_nodo(nodo_izq)
            apoyo_der_info = obtener_apoyo_en_nodo(nodo_der)

            native_face_izq, native_face_der = 0.0, L_tramo
            w_etabs_izq, w_etabs_der = 0.0, 0.0
            etabs_tl_max, etabs_tt_max = 0.0, 0.0

            try:
                res = self.SapModel.DesignConcrete.GetSummaryResultsBeam(vu)
                if res and len(res) >= 8 and res[-1] == 0 and res[0] != 0:
                    shifted = isinstance(res[2][0], str)
                    o_sta = res[3] if shifted else res[2]
                    o_top = res[5] if shifted else res[4]
                    o_bot = res[7] if shifted else res[6]
                    o_v = res[9] if shifted else res[8]
                    try:
                        idx_tl = 11 if shifted else 10
                        idx_tt = 13 if shifted else 12
                        if len(res) > idx_tl and isinstance(res[idx_tl], (list, tuple)):
                            etabs_tl_max = max((float(x) for x in res[idx_tl]), default=0.0)
                        if len(res) > idx_tt and isinstance(res[idx_tt], (list, tuple)):
                            etabs_tt_max = max((float(x) for x in res[idx_tt]), default=0.0)
                    except Exception:
                        pass

                    native_s_m = sorted(list(set([float(x) / 1000.0 for x in o_sta])))
                    if native_s_m:
                        native_face_izq = native_s_m[0]
                        native_face_der = native_s_m[-1]
                        w_p1 = native_face_izq * 2.0
                        w_p2 = (L_tramo - native_face_der) * 2.0
                        w_etabs_izq = w_p2 if tramo.get("rev") else w_p1
                        w_etabs_der = w_p1 if tramo.get("rev") else w_p2

                    s_m = [float(x) / 1000.0 for x in o_sta]
                    t_a, b_a, v_a = [float(x) for x in o_top], [float(x) for x in o_bot], [float(x) for x in o_v]
                    if tramo["rev"]:
                        s_m = [L_tramo - x for x in s_m]
                    pts = sorted(list(zip(s_m, t_a, b_a, v_a)), key=lambda p: p[0])
                    s_m, t_a, b_a, v_a = [p[0] for p in pts], [p[1] for p in pts], [p[2] for p in pts], [p[3] for p in pts]

                    for i in range(len(s_m)):
                        estaciones.append(s_m[i] + offset_longitud)
                        demanda_top.append(t_a[i])
                        demanda_bot.append(b_a[i])
                        demanda_v.append(v_a[i] * 1000.0)
            except Exception:
                pass

            # Registrar SIEMPRE los puntos de apoyo/conexión izquierdo y derecho del tramo (sean Columna o Viga)
            ap_i_reg = registrar_apoyo_x(offset_longitud, apoyo_izq_info, w_etabs_fallback=w_etabs_izq, h_viga_actual=H_m)
            ap_d_reg = registrar_apoyo_x(offset_longitud + L_tramo, apoyo_der_info, w_etabs_fallback=w_etabs_der, h_viga_actual=H_m)

            # Detectar si existen apoyos/conexiones INTERMEDIOS sobre el segmento del tramo (en caso de viga no dividida en ETABS)
            try:
                c_i = self.SapModel.PointObj.GetCoordCartesian(nodo_izq)
                c_d = self.SapModel.PointObj.GetCoordCartesian(nodo_der)
                if c_i and c_d and c_i[-1] == 0 and c_d[-1] == 0:
                    x1g, y1g, z1g = float(c_i[0]), float(c_i[1]), float(c_i[2])
                    x2g, y2g, z2g = float(c_d[0]), float(c_d[1]), float(c_d[2])
                    dx_g, dy_g = x2g - x1g, y2g - y1g
                    L_mm = math.hypot(dx_g, dy_g)
                    if L_mm > 300.0:
                        for pt_id, (px, py, pz) in nodos_modelo_coords.items():
                            if pt_id in (nodo_izq, nodo_der) or abs(pz - z1g) > 50.0:
                                continue
                            # Proyección escalar sobre el segmento (x1g,y1g)->(x2g,y2g)
                            t_proj = ((px - x1g) * dx_g + (py - y1g) * dy_g) / (L_mm ** 2)
                            if 0.05 < t_proj < 0.95:
                                dist_perp = abs((px - x1g) * dy_g - (py - y1g) * dx_g) / L_mm
                                if dist_perp < 25.0:  # dentro de 25 mm del eje de la viga
                                    ap_int = obtener_apoyo_en_nodo(pt_id)
                                    if ap_int.get("prop"):
                                        s_int_m = (t_proj * L_mm) / 1000.0
                                        registrar_apoyo_x(offset_longitud + s_int_m, ap_int, w_etabs_fallback=0.30, h_viga_actual=H_m)
            except Exception:
                pass

            vigas_graf.append({
                "x_ini": offset_longitud, "L": L_tramo,
                "x1": offset_longitud, "x2": offset_longitud + L_tramo,
                "w_izq": ap_i_reg["w"], "w_der": ap_d_reg["w"],
                "prop": prop_viga, "H": H_m, "B": B_m,
                "fc": fc_val, "fy": fy_val,
                "etabs_Al_max": etabs_tl_max,
                "etabs_At_s_max": etabs_tt_max,
            })

            # FrameForce: (NumberResults[0], Obj[1], ObjSta[2], Elm[3], ElmSta[4], LoadCase[5],
            #              StepType[6], StepNum[7], P[8], V2[9], V3[10], T[11], M2[12], M3[13], ret[-1])
            frame_sta, m_max_raw, m_min_raw = [], [], []
            v_max_raw, v_min_raw = [], []
            p_max_raw, p_min_raw = [], []
            t_abs_raw = []
            try:
                ret_forces = self.SapModel.Results.FrameForce(vu, 0)
                if ret_forces and len(ret_forces) >= 14 and ret_forces[-1] == 0:
                    obj_sta = ret_forces[2]
                    p_vals, v2_vals, t_vals, m3_vals = ret_forces[8], ret_forces[9], ret_forces[11], ret_forces[13]

                    env_dict = {}
                    for s, p, v, tor, m in zip(obj_sta, p_vals, v2_vals, t_vals, m3_vals):
                        s_r = round(float(s) / 1000.0, 4)
                        p_kn = float(p) / 1000.0
                        v_kn = float(v) / 1000.0
                        t_knm = abs(float(tor)) / 1e6  # N·mm -> kN·m
                        m_knm = float(m) / 1e6         # N·mm -> kN·m
                        if s_r not in env_dict:
                            env_dict[s_r] = {
                                "m_max": m_knm, "m_min": m_knm,
                                "v_max": v_kn, "v_min": v_kn,
                                "p_max": p_kn, "p_min": p_kn,
                                "t_abs": t_knm,
                            }
                        else:
                            e = env_dict[s_r]
                            e["m_max"] = max(e["m_max"], m_knm)
                            e["m_min"] = min(e["m_min"], m_knm)
                            e["v_max"] = max(e["v_max"], v_kn)
                            e["v_min"] = min(e["v_min"], v_kn)
                            e["p_max"] = max(e["p_max"], p_kn)
                            e["p_min"] = min(e["p_min"], p_kn)
                            e["t_abs"] = max(e["t_abs"], t_knm)

                    for k in sorted(env_dict.keys()):
                        frame_sta.append(k)
                        m_max_raw.append(env_dict[k]["m_max"])
                        m_min_raw.append(env_dict[k]["m_min"])
                        v_max_raw.append(env_dict[k]["v_max"])
                        v_min_raw.append(env_dict[k]["v_min"])
                        p_max_raw.append(env_dict[k]["p_max"])
                        p_min_raw.append(env_dict[k]["p_min"])
                        t_abs_raw.append(env_dict[k]["t_abs"])
            except Exception:
                pass

            if frame_sta:
                top_i_base = interp_m(native_face_izq, frame_sta, m_min_raw)
                top_j_base = interp_m(native_face_der, frame_sta, m_min_raw)
                bot_i_base = interp_m(native_face_izq, frame_sta, m_max_raw)
                bot_j_base = interp_m(native_face_der, frame_sta, m_max_raw)
                top_m_base = interp_m((native_face_izq + native_face_der) / 2.0, frame_sta, m_min_raw)
                bot_m_base = interp_m((native_face_izq + native_face_der) / 2.0, frame_sta, m_max_raw)
                L_libre = native_face_der - native_face_izq

                # Mínimos normativos DES / ETABS SMF (ACI 318 Sec. 18.6.3.2 y Tabla 3-1 Manual ETABS)
                max_m_ends = max(abs(top_i_base), abs(top_j_base), abs(bot_i_base), abs(bot_j_base))
                req_global_cuarto = 0.25 * max_m_ends
                req_bot_i_mitad = 0.5 * abs(top_i_base)
                req_bot_j_mitad = 0.5 * abs(top_j_base)

                tramo_pts_raw = {"x": [], "m_pos": [], "m_neg": [], "v_pos": [], "v_neg": [], "v_grav": [], "t_abs": [], "pu": 0.0, "pu_comp": 0.0, "nu_min": 0.0}
                tramo_pts_nsr = {"x": [], "m_pos": [], "m_neg": [], "v_pos": [], "v_neg": [], "v_grav": [], "t_abs": [], "pu": 0.0, "pu_comp": 0.0, "nu_min": 0.0}

                for st, mx, mn, vx, vn, pmax, pmin, ta in zip(
                    frame_sta, m_max_raw, m_min_raw, v_max_raw, v_min_raw, p_max_raw, p_min_raw, t_abs_raw
                ):
                    if st < native_face_izq - 1e-4 or st > native_face_der + 1e-4:
                        continue
                    s_actual = (L_tramo - st) if tramo["rev"] else st
                    v_pos = (-vn) if tramo["rev"] else vx
                    v_neg = (-vx) if tramo["rev"] else vn
                    v_grav = (vx + vn) / 2.0
                    if tramo["rev"]:
                        v_grav = -v_grav

                    # Signo axial ETABS: P < 0 compresión, P > 0 tracción -> Nu_ACI = -P_ETABS
                    p_comp_kN = max(0.0, -pmin)
                    nu_adverso_kN = -pmax  # negativo si existe tracción

                    for td in (tramo_pts_raw, tramo_pts_nsr):
                        td["pu_comp"] = max(td["pu_comp"], p_comp_kN)
                        td["pu"] = td["pu_comp"]
                        td["nu_min"] = min(td["nu_min"], nu_adverso_kN)

                    tramo_pts_raw["x"].append(s_actual + offset_longitud)
                    tramo_pts_raw["m_pos"].append(max(0.0, mx))
                    tramo_pts_raw["m_neg"].append(min(0.0, mn))
                    tramo_pts_raw["v_pos"].append(v_pos)
                    tramo_pts_raw["v_neg"].append(v_neg)
                    tramo_pts_raw["v_grav"].append(v_grav)
                    tramo_pts_raw["t_abs"].append(ta)

                    mx_n = max(mx, req_global_cuarto)
                    mn_n = min(mn, -req_global_cuarto)
                    if L_libre > 0:
                        native_mid = (native_face_izq + native_face_der) / 2.0
                        if st <= native_mid:
                            taper_n = req_bot_i_mitad * (1.0 - ((st - native_face_izq) / (L_libre / 2.0))) if (L_libre / 2.0) > 1e-9 else 0.0
                        else:
                            taper_n = req_bot_j_mitad * (1.0 - ((native_face_der - st) / (L_libre / 2.0))) if (L_libre / 2.0) > 1e-9 else 0.0
                        if taper_n > 0:
                            mx_n = max(mx_n, taper_n)

                    tramo_pts_nsr["x"].append(s_actual + offset_longitud)
                    tramo_pts_nsr["m_pos"].append(max(0.0, mx_n))
                    tramo_pts_nsr["m_neg"].append(min(0.0, mn_n))
                    tramo_pts_nsr["v_pos"].append(v_pos)
                    tramo_pts_nsr["v_neg"].append(v_neg)
                    tramo_pts_nsr["v_grav"].append(v_grav)
                    tramo_pts_nsr["t_abs"].append(ta)

                # Ordenar ascendente en X si tramo['rev'] invirtió el recorrido
                for td in (tramo_pts_raw, tramo_pts_nsr):
                    if len(td["x"]) >= 2 and td["x"][0] > td["x"][-1]:
                        for k_arr in ("x", "m_pos", "m_neg", "v_pos", "v_neg", "v_grav", "t_abs"):
                            td[k_arr].reverse()

                if tramo["rev"]:
                    text_top_raw, text_bot_raw = [top_j_base, top_m_base, top_i_base], [bot_j_base, bot_m_base, bot_i_base]
                    text_top_nsr = [min(top_j_base, -req_global_cuarto), min(top_m_base, -req_global_cuarto), min(top_i_base, -req_global_cuarto)]
                    text_bot_nsr = [max(bot_j_base, req_global_cuarto, req_bot_j_mitad), max(bot_m_base, req_global_cuarto), max(bot_i_base, req_global_cuarto, req_bot_i_mitad)]
                else:
                    text_top_raw, text_bot_raw = [top_i_base, top_m_base, top_j_base], [bot_i_base, bot_m_base, bot_j_base]
                    text_top_nsr = [min(top_i_base, -req_global_cuarto), min(top_m_base, -req_global_cuarto), min(top_j_base, -req_global_cuarto)]
                    text_bot_nsr = [max(bot_i_base, req_global_cuarto, req_bot_i_mitad), max(bot_m_base, req_global_cuarto), max(bot_j_base, req_global_cuarto, req_bot_j_mitad)]

                for destino, pts_d, tt, tb in [
                    (env_raw, tramo_pts_raw, text_top_raw, text_bot_raw),
                    (env_nsr, tramo_pts_nsr, text_top_nsr, text_bot_nsr),
                ]:
                    destino.append({
                        "x": pts_d["x"], "m_pos": pts_d["m_pos"], "m_neg": pts_d["m_neg"],
                        "v_pos": pts_d["v_pos"], "v_neg": pts_d["v_neg"],
                        "v_grav": pts_d["v_grav"], "t_abs": pts_d["t_abs"],
                        "text_top": tt, "text_bot": tb,
                        "pu": pts_d["pu"], "pu_comp": pts_d["pu_comp"], "nu_min": pts_d["nu_min"],
                    })

            offset_longitud += L_tramo

        if not estaciones and not vigas_graf:
            return None

        columnas_graf, vigas_graf = aci.sincronizar_apoyos_y_vigas(columnas_graf, vigas_graf)

        return {
            "eje": nombre,
            "nombre_export": nombre,
            "L_total": offset_longitud,
            "estaciones": estaciones,
            "demanda_top": demanda_top,
            "demanda_bot": demanda_bot,
            "demanda_v_req": demanda_v,
            "columnas": columnas_graf,
            "vigas": vigas_graf,
            "env_raw": env_raw,
            "env_nsr": env_nsr,
            "envolventes_tramos": env_nsr if self.aplicar_nsr_envolvente.get() else env_raw,
            "combos_usados": combos_usados,
            "frame_data": frame_data,
        }

    def recalcular_con_combos(self):
        clave = self.eje_key_activo
        datos_previos = self.ejes_extraidos.get(clave)
        if not datos_previos or not datos_previos.get("frame_data"):
            return messagebox.showwarning("Aviso", "Extrae primero un eje desde ETABS.")
        if not self.SapModel:
            return messagebox.showwarning("Aviso", "No hay conexión con ETABS.")

        seleccion = [self.lst_combos.get(i) for i in self.lst_combos.curselection()]
        if not seleccion:
            return messagebox.showwarning("Aviso", "Marca al menos un combo en la lista.")

        try:
            datos = self._ensamblar_eje(clave, datos_previos["frame_data"], seleccion)
            if not datos:
                return messagebox.showerror("Error", "No se pudieron extraer resultados con esos combos.")

            for k_keep in ("barras", "cortes", "cortes_manuales_str", "piel_por_tramo", "cortante_usuario", "nombre_export"):
                if datos_previos.get(k_keep) is not None:
                    datos[k_keep] = datos_previos[k_keep]

            self.ejes_extraidos[clave] = datos
            self._actualizar_lista_combos(seleccion)
            self.aplicar_eje(datos, clave_registro=clave, auto_disenar_si_vacio=False)
            messagebox.showinfo("Éxito", f"Envolvente recalculada con {len(datos.get('combos_usados', []))} combo(s).")
        except Exception as e:
            messagebox.showerror("Error", str(e))

    def _actualizar_lista_combos(self, combos):
        self.lst_combos.delete(0, tk.END)
        for c in combos:
            self.lst_combos.insert(tk.END, c)
        self.lst_combos.select_set(0, "end")
        self.lbl_combos.config(text=f"{len(combos)} combos del modelo (marcados = incluidos en la envolvente)")

    def cargar_eje_combo(self):
        self._guardar_estado_en_registro()
        label = self.cmb_ejes.get()
        if label in self.ejes_extraidos:
            self.aplicar_eje(self.ejes_extraidos[label], clave_registro=label, auto_disenar_si_vacio=True)

    def _guardar_estado_en_registro(self):
        clave = self.eje_key_activo
        if clave and clave in self.ejes_extraidos:
            reg = self.ejes_extraidos[clave]
            reg["nombre_export"] = self.viga_label or clave
            reg["columnas"] = [dict(c) for c in self.columnas_graficas]
            reg["vigas"] = [dict(v) for v in self.vigas_graficas]
            reg["barras"] = [dict(b) for b in self.barras]
            reg["cortes"] = [dict(c) for c in getattr(self, "cortes", [])]
            reg["piel_por_tramo"] = {int(k): dict(v) for k, v in self.piel_por_tramo.items()}
            reg["cortante_usuario"] = {str(k): dict(v) for k, v in self.cortante_usuario.items()}
            reg["datos_cortante"] = [dict(z) for z in self.datos_cortante]
            reg["datos_torsion"] = [dict(t) for t in self.datos_torsion]
            reg.setdefault("parametros", {})["preferencias_detallado"] = dict(self.preferencias_detallado)
            if hasattr(self, "ent_cortes_manuales"):
                reg["cortes_manuales_str"] = self.ent_cortes_manuales.get()

    def limpiar_cortes_manuales(self):
        if hasattr(self, "ent_cortes_manuales"):
            self.ent_cortes_manuales.delete(0, tk.END)
        self.generar_cortes()

    def _reconstruir_demanda_areas_desde_envolvente(self):
        """
        Asegura que self.estaciones, self.demanda_top y self.demanda_bot existan y sean
        coherentes con las envolventes activas (útil al recargar JSON o cambiar combos).
        """
        if not self.envolventes_tramos or not self.vigas_graficas:
            return
        try:
            rec_mm = float(self.ent_rec.get()) * 10.0
        except Exception:
            rec_mm = 40.0
        es_des = bool(self.aplicar_nsr_envolvente.get())
        est, d_top, d_bot = [], [], []
        al_map = {t.get("viga_idx", 0): (t.get("Al_top", 0.0), t.get("Al_bot", 0.0), t.get("requiere_torsion", False)) for t in self.datos_torsion}

        for idx, tr in enumerate(self.envolventes_tramos):
            if idx >= len(self.vigas_graficas):
                break
            v = self.vigas_graficas[idx]
            b_mm = float(v.get("B", 0.30)) * 1000.0
            h_mm = float(v.get("H", 0.45)) * 1000.0
            fc = float(v.get("fc", 21.0))
            fy = float(v.get("fy", 420.0))
            al_t, al_b, req_t = al_map.get(idx, (0.0, 0.0, False))
            for x, mn, mp in zip(tr.get("x", []), tr.get("m_neg", []), tr.get("m_pos", [])):
                rt = aci.calcular_acero_requerido_flexion(abs(mn), b_mm, h_mm, fc, fy, rec_mm, 15.9, 9.5, es_des)
                rb = aci.calcular_acero_requerido_flexion(abs(mp), b_mm, h_mm, fc, fy, rec_mm, 15.9, 9.5, es_des)
                est.append(float(x))
                d_top.append(max(rt["As_diseno"], rt["As_req_puro"] + (al_t if req_t else 0.0)))
                d_bot.append(max(rb["As_diseno"], rb["As_req_puro"] + (al_b if req_t else 0.0)))
        if est:
            self.estaciones = est
            self.demanda_top = d_top
            self.demanda_bot = d_bot

    def aplicar_eje(self, datos, clave_registro=None, auto_disenar_si_vacio=False):
        self._cargando_ui = True
        try:
            self.eje_key_activo = clave_registro if clave_registro is not None else datos.get("eje", "")
            self.viga_label = datos.get("nombre_export") or datos.get("eje", "")
            self.longitud_eje_real = float(datos.get("L_total", 0.0))
            self.estaciones = list(datos.get("estaciones", []))
            self.demanda_top = list(datos.get("demanda_top", []))
            self.demanda_bot = list(datos.get("demanda_bot", []))
            self.demanda_v_req = list(datos.get("demanda_v_req", []))
            self.columnas_graficas, self.vigas_graficas = aci.sincronizar_apoyos_y_vigas(
                datos.get("columnas", []), datos.get("vigas", [])
            )
            self.refresh_tree_apoyos()

            env_raw = datos.get("env_raw", [])
            env_nsr = datos.get("env_nsr", env_raw)
            self.envolventes_tramos = env_nsr if (self.aplicar_nsr_envolvente.get() and env_nsr) else env_raw

            # Restaurar parámetros si vienen de JSON cargado
            param = datos.get("parametros")
            if isinstance(param, dict):
                if "rec_mm" in param:
                    self.ent_rec.delete(0, tk.END)
                    self.ent_rec.insert(0, f"{float(param['rec_mm'])/10.0:.1f}")
                if "L_com" in param:
                    self.ent_lcom.delete(0, tk.END)
                    self.ent_lcom.insert(0, f"{float(param['L_com']):.2f}")
                if "L_tras" in param:
                    self.ent_ltras.delete(0, tk.END)
                    self.ent_ltras.insert(0, f"{float(param['L_tras']):.2f}")
                if "gancho" in param:
                    self.ent_gancho_auto.delete(0, tk.END)
                    self.ent_gancho_auto.insert(0, f"{float(param['gancho']):.2f}")
                if "sin_vc_conf" in param:
                    self.chk_sin_vc_conf.set(bool(param["sin_vc_conf"]))
                if "usar_phi_sismico_060" in param:
                    self.chk_phi_060.set(bool(param["usar_phi_sismico_060"]))
                if "modo_torsion" in param:
                    self.cmb_modo_torsion.current(1 if param["modo_torsion"] == "compatibilidad" else 0)
                if "modo_dist_torsion" in param:
                    self.cmb_dist_torsion.current(1 if param["modo_dist_torsion"] == "tercios" else 0)
                if "preferencias_detallado" in param and isinstance(param["preferencias_detallado"], dict):
                    self.preferencias_detallado = aci.normalizar_preferencias_detallado(param["preferencias_detallado"])
                    self._actualizar_resumen_preferencias()

            self.piel_por_tramo = {int(k): dict(v) for k, v in (datos.get("piel_por_tramo") or {}).items()}
            self.cortante_usuario = {str(k): dict(v) for k, v in (datos.get("cortante_usuario") or {}).items()}
            self.datos_cortante = []
            self.datos_torsion = []
            self._selected_bar_id = None

            previas = datos.get("barras")
            if previas is not None and len(previas) > 0:
                self.barras = [dict(b) for b in previas]
                self.bar_id_counter = max([int(b.get("id", 0)) for b in self.barras], default=0) + 1
            else:
                self.barras = []
                self.bar_id_counter = 1

            prev_cortes = datos.get("cortes")
            self.cortes = [dict(c) for c in prev_cortes] if prev_cortes else []
            if hasattr(self, "ent_cortes_manuales"):
                self.ent_cortes_manuales.delete(0, tk.END)
                manual_str = datos.get("cortes_manuales_str", "")
                if manual_str:
                    self.ent_cortes_manuales.insert(0, manual_str)

            if datos.get("combos_usados") is not None:
                self._actualizar_lista_combos(datos["combos_usados"])
        finally:
            self._cargando_ui = False

        if auto_disenar_si_vacio and not self.barras and self.vigas_graficas:
            self.generar_despiece_automatico(silencioso=True)
        else:
            self.recalcular_todo_en_vivo(auto_piel=False, preservar_cortante=True, refrescar_cortes=bool(self.cortes))

    def refrescar_envolvente_activa(self):
        clave = self.eje_key_activo
        if clave in self.ejes_extraidos:
            datos = self.ejes_extraidos[clave]
            env_raw = datos.get("env_raw", [])
            env_nsr = datos.get("env_nsr", env_raw)
            self.envolventes_tramos = env_nsr if (self.aplicar_nsr_envolvente.get() and env_nsr) else env_raw
            self.recalcular_todo_en_vivo(auto_piel=False, preservar_cortante=True, refrescar_cortes=False)

    # ================= PIPELINE CENTRAL EN TIEMPO REAL =================

    def recalcular_todo_en_vivo(self, auto_piel=False, preservar_cortante=True, refrescar_cortes=True):
        """
        Recalcula en cascada: Torsión/Piel -> Demanda áreas -> Flexión & Gráfica -> Cortante (Mpr/Ve + 2At/s) -> Cortes -> Semáforo.
        Mantiene el 100% de la verificación sincronizada durante edición tipo DC CAD.
        """
        if not self.vigas_graficas:
            return
        self.actualizar_verificacion_torsion(auto_piel=auto_piel)
        if not self.estaciones or self.envolventes_tramos:
            self._reconstruir_demanda_areas_desde_envolvente()
        self.actualizar_verificacion_cortante(preservar_usuario=preservar_cortante)
        self._sincronizar_at_prov_torsion()
        self.refresh_tree()
        self.actualizar_grafica()
        if refrescar_cortes and self.barras:
            self.generar_cortes(silencioso=True)
        elif self.cortes:
            self.dibujar_cortes_preview()
        self.actualizar_semaforo_global()

    def actualizar_semaforo_global(self):
        """Actualiza los indicadores de cumplimiento normativo permanentes en la barra superior."""
        vf = self.ultima_verif_flexion or {}
        dcr_f = vf.get("dcr_max", 0.0)
        if not self.barras:
            self.bdg_flex.config(text="Flexión: SIN BARRAS", bg="#78909c")
            self.bdg_norma.config(text="18.6.3/Cuantías: --", bg="#78909c")
            self.bdg_tras.config(text="Traslapos: --", bg="#78909c")
        else:
            if vf.get("cumple_demanda", True):
                self.bdg_flex.config(text=f"Flexión: OK (DCR={dcr_f:.2f})", bg="#2e7d32")
            else:
                self.bdg_flex.config(text=f"Flexión: FALLA (DCR={dcr_f:.2f})", bg="#c62828")

            if vf.get("cumple_cuantias", True) and vf.get("cumple_18_6_3_2", True):
                self.bdg_norma.config(text="18.6.3/Cuantías: OK", bg="#2e7d32")
            else:
                self.bdg_norma.config(text="18.6.3/Cuantías: REVISAR", bg="#ef6c00")

            if vf.get("cumple_traslapos", True):
                self.bdg_tras.config(text="Traslapos: OK", bg="#2e7d32")
            else:
                self.bdg_tras.config(text="Traslapos: VIOLACIÓN", bg="#c62828")

        if not self.datos_cortante:
            self.bdg_cort.config(text="Cortante: --", bg="#78909c")
        else:
            dcr_c = max((z.get("dcr", 0.0) for z in self.datos_cortante), default=0.0)
            fallas_c = [z for z in self.datos_cortante if z.get("estado") != "OK"]
            if not fallas_c:
                self.bdg_cort.config(text=f"Cortante: OK (DCR={dcr_c:.2f})", bg="#2e7d32")
            else:
                self.bdg_cort.config(text=f"Cortante: FALLA ({len(fallas_c)}z)", bg="#c62828")

        if not self.datos_torsion:
            self.bdg_tors.config(text="Torsión/Piel: --", bg="#78909c")
        else:
            fallas_t = [t for t in self.datos_torsion if t.get("estado") == "FALLA"]
            activos_t = [t for t in self.datos_torsion if t.get("estado") != "NO REQ."]
            if fallas_t:
                self.bdg_tors.config(text=f"Torsión/Piel: FALLA ({len(fallas_t)})", bg="#c62828")
            elif activos_t:
                self.bdg_tors.config(text="Torsión/Piel: OK", bg="#2e7d32")
            else:
                self.bdg_tors.config(text="Torsión/Piel: NO REQ.", bg="#546e7a")

        # Cuadro de barras / peso total en vivo
        try:
            rec_mm = float(self.ent_rec.get()) * 10.0
        except Exception:
            rec_mm = 40.0
        cuadro = aci.calcular_cuadro_barras_eje({
            "vigas": self.vigas_graficas,
            "barras": self.barras,
            "zonas_cortante": self.datos_cortante,
            "acero_piel": self.datos_torsion,
            "parametros": {"rec_mm": rec_mm},
        })
        self.bdg_peso.config(
            text=f"Acero: {cuadro['peso_total_kg']:.0f} kg ({cuadro['cuantia_kg_m3']:.0f} kg/m³)",
            bg="#37474f",
        )

    # ================= PREFERENCIAS DE DETALLADO (ESTILO ETABS) =================

    def _resumen_preferencias_str(self):
        p = self.preferencias_detallado
        arm_map = {
            "menor_o_igual": "≤Cont",
            "mismo_calibre": "=Cont",
            "salto_1": "±1 cal",
            "libre": "Libre",
        }
        arm_txt = arm_map.get(p.get("armonia_calibres", "menor_o_igual"), "≤Cont")
        pref_c = f" ({p['calibre_pref_cont']})" if p.get("calibre_pref_cont", "Auto") != "Auto" else ""
        rampa_txt = "ON" if p.get("considerar_rampa_ld", True) else "OFF"
        return (
            f"Cont: {p['calibre_min_cont']}-{p['calibre_max_cont']}{pref_c} ({int(round(p['fraccion_continuo']*100))}%) | "
            f"Bast: {p['calibre_min_bast']}-{p['calibre_max_bast']} ({arm_txt}) | "
            f"Rampa ld: {rampa_txt} | Sup≥{p['frac_corte_sup_ln']:.2f}Ln"
        )

    def _actualizar_resumen_preferencias(self):
        if hasattr(self, "lbl_prefs_resumen"):
            self.lbl_prefs_resumen.config(text=self._resumen_preferencias_str())
        if hasattr(self, "ent_smin"):
            try:
                self.ent_smin.delete(0, tk.END)
                self.ent_smin.insert(0, f"{float(self.preferencias_detallado['est_s_min_cm']):.1f}")
            except Exception:
                pass
        self._snap = float(self.preferencias_detallado.get("redondeo_m", 0.05))

    def abrir_preferencias_detallado(self):
        """
        Diálogo modal de Preferencias de Detallado de Vigas (estilo ETABS Concrete Beam Detailing Preferences):
        permite configurar calibres continuos/bastones, armonía de diámetros, fracción mínima de acero continuo,
        rampa de longitud de desarrollo ld, cortes mínimos y preferencias de estribos.
        """
        win = tk.Toplevel(self.root)
        win.title("Preferencias de Detallado de Vigas (Estilo ETABS / ACI 318)")
        win.geometry("580x630")
        win.resizable(False, False)
        win.transient(self.root)
        win.grab_set()

        p = aci.normalizar_preferencias_detallado(self.preferencias_detallado)
        calibres_long = list(aci.CALIBRES_LONG_ESTANDAR)
        calibres_pref = ["Auto"] + calibres_long
        calibres_est = list(aci.CALIBRES_FLEJES)

        arm_opciones = [
            ("Bastón ≤ Continuo (máx. 1 salto) [Recomendado]", "menor_o_igual"),
            ("Mismo calibre en continuo y bastones (unificar obra)", "mismo_calibre"),
            ("Salto máximo ±1 calibre", "salto_1"),
            ("Libre (cualquier calibre en rango)", "libre"),
        ]
        arm_labels = [x[0] for x in arm_opciones]
        arm_to_key = {x[0]: x[1] for x in arm_opciones}
        key_to_arm = {x[1]: x[0] for x in arm_opciones}

        # --- Bloque 1: Selección de Barras Longitudinales ---
        f1 = tk.LabelFrame(win, text="1. Criterio de Barras Longitudinales y Armonía de Calibres", padx=10, pady=8)
        f1.pack(fill="x", padx=10, pady=(8, 4))

        def _row(parent):
            fr = tk.Frame(parent)
            fr.pack(fill="x", pady=3)
            return fr

        r1 = _row(f1)
        tk.Label(r1, text="Continuas — Mín:", width=16, anchor="w").pack(side="left")
        cmb_cmin = ttk.Combobox(r1, values=calibres_long, width=6, state="readonly")
        cmb_cmin.set(p["calibre_min_cont"])
        cmb_cmin.pack(side="left", padx=3)
        tk.Label(r1, text="Máx:").pack(side="left", padx=(8, 2))
        cmb_cmax = ttk.Combobox(r1, values=calibres_long, width=6, state="readonly")
        cmb_cmax.set(p["calibre_max_cont"])
        cmb_cmax.pack(side="left", padx=3)
        tk.Label(r1, text="Preferido:").pack(side="left", padx=(8, 2))
        cmb_cpref = ttk.Combobox(r1, values=calibres_pref, width=7, state="readonly")
        cmb_cpref.set(p["calibre_pref_cont"])
        cmb_cpref.pack(side="left", padx=3)

        r2 = _row(f1)
        tk.Label(r2, text="Bastones — Mín:", width=16, anchor="w").pack(side="left")
        cmb_bmin = ttk.Combobox(r2, values=calibres_long, width=6, state="readonly")
        cmb_bmin.set(p["calibre_min_bast"])
        cmb_bmin.pack(side="left", padx=3)
        tk.Label(r2, text="Máx:").pack(side="left", padx=(8, 2))
        cmb_bmax = ttk.Combobox(r2, values=calibres_long, width=6, state="readonly")
        cmb_bmax.set(p["calibre_max_bast"])
        cmb_bmax.pack(side="left", padx=3)

        r3 = _row(f1)
        tk.Label(r3, text="Armonía de calibres:", width=16, anchor="w").pack(side="left")
        cmb_arm = ttk.Combobox(r3, values=arm_labels, width=44, state="readonly")
        cmb_arm.set(key_to_arm.get(p["armonia_calibres"], arm_labels[0]))
        cmb_arm.pack(side="left", padx=3, fill="x", expand=True)

        r4 = _row(f1)
        tk.Label(r4, text="Fracción mín. acero continuo del pico (%):", anchor="w").pack(side="left")
        spn_frac = tk.Spinbox(r4, from_=25, to=100, increment=5, width=6)
        spn_frac.delete(0, tk.END)
        spn_frac.insert(0, str(int(round(p["fraccion_continuo"] * 100))))
        spn_frac.pack(side="left", padx=6)
        tk.Label(r4, text="(50% = balanceado; 100% = sin bastones)", font=("Arial", 7.5), fg="#555").pack(side="left")

        r5 = _row(f1)
        tk.Label(r5, text="Cant. barras continuas: Mín").pack(side="left")
        spn_nmin = tk.Spinbox(r5, from_=2, to=6, width=4)
        spn_nmin.delete(0, tk.END)
        spn_nmin.insert(0, str(p["min_barras_cont"]))
        spn_nmin.pack(side="left", padx=3)
        tk.Label(r5, text="Máx").pack(side="left", padx=(6, 2))
        spn_nmax = tk.Spinbox(r5, from_=2, to=8, width=4)
        spn_nmax.delete(0, tk.END)
        spn_nmax.insert(0, str(p["max_barras_cont"]))
        spn_nmax.pack(side="left", padx=3)
        tk.Label(r5, text="Máx. barras/bastón:").pack(side="left", padx=(12, 2))
        spn_bmax_n = tk.Spinbox(r5, from_=1, to=6, width=4)
        spn_bmax_n.delete(0, tk.END)
        spn_bmax_n.insert(0, str(p["max_barras_bast"]))
        spn_bmax_n.pack(side="left", padx=3)

        v_una_capa = tk.BooleanVar(value=bool(p["preferir_una_capa"]))
        v_simetria = tk.BooleanVar(value=bool(p["preferir_simetria"]))
        v_ldh_col = tk.BooleanVar(value=bool(p["verificar_ldh_columna"]))
        tk.Checkbutton(f1, text="Priorizar alojamiento en 1 sola capa (evitar congestión, ACI 25.2.1)", variable=v_una_capa).pack(anchor="w")
        tk.Checkbutton(f1, text="Favorecer arreglos simétricos (ej. 2c+2b, 3c+2b, 2c+1b)", variable=v_simetria).pack(anchor="w")
        tk.Checkbutton(f1, text="Priorizar calibres cuyo gancho ldh quepa en columnas extremas (ACI 18.8.5.1)", variable=v_ldh_col).pack(anchor="w")

        # --- Bloque 2: Longitudes de Desarrollo y Cortes de Bastones ---
        f2 = tk.LabelFrame(win, text="2. Longitudes de Desarrollo (ld) y Cortes de Bastones (ACI 318 Sec. 9.7.3 / 25.4.2)", padx=10, pady=8)
        f2.pack(fill="x", padx=10, pady=4)

        v_rampa_ld = tk.BooleanVar(value=bool(p["considerar_rampa_ld"]))
        tk.Checkbutton(
            f2,
            text="Evaluar rampa real de desarrollo ld (0 → fy) en extremos de bastones (recomendado)",
            variable=v_rampa_ld,
            font=("Arial", 8, "bold"),
            fg="#0d47a1",
        ).pack(anchor="w", pady=(0, 4))

        r2a = _row(f2)
        tk.Label(r2a, text="Extensión mín. bastón superior desde cara de apoyo (× Ln):", anchor="w").pack(side="left")
        ent_fsup = tk.Entry(r2a, width=6)
        ent_fsup.insert(0, f"{p['frac_corte_sup_ln']:.2f}")
        ent_fsup.pack(side="left", padx=6)
        tk.Label(r2a, text="(ej. 0.25 o 0.30; 0.00 = solo envolvente+ld)", font=("Arial", 7.5), fg="#555").pack(side="left")

        r2b = _row(f2)
        tk.Label(r2b, text="Longitud mín. bastón inferior en vano (× Ln):", anchor="w").pack(side="left")
        ent_finf = tk.Entry(r2b, width=6)
        ent_finf.insert(0, f"{p['frac_corte_inf_ln']:.2f}")
        ent_finf.pack(side="left", padx=6)
        tk.Label(r2b, text="(0.00 = regido por envolvente + ld + max(d,12db))", font=("Arial", 7.5), fg="#555").pack(side="left")

        r2c = _row(f2)
        tk.Label(r2c, text="Redondeo constructivo de longitudes y cortes (m):", anchor="w").pack(side="left")
        cmb_red = ttk.Combobox(r2c, values=["0.05", "0.10"], width=6, state="readonly")
        cmb_red.set(f"{p['redondeo_m']:.2f}")
        cmb_red.pack(side="left", padx=6)

        # --- Bloque 3: Estribos ---
        f3 = tk.LabelFrame(win, text="3. Preferencias de Refuerzo Transversal (Estribos)", padx=10, pady=8)
        f3.pack(fill="x", padx=10, pady=4)
        r3a = _row(f3)
        tk.Label(r3a, text="Calibre Mín:").pack(side="left")
        cmb_emin = ttk.Combobox(r3a, values=calibres_est, width=5, state="readonly")
        cmb_emin.set(p["est_calibre_min"])
        cmb_emin.pack(side="left", padx=4)
        tk.Label(r3a, text="Máx:").pack(side="left", padx=(8, 2))
        cmb_emax = ttk.Combobox(r3a, values=calibres_est, width=5, state="readonly")
        cmb_emax.set(p["est_calibre_max"])
        cmb_emax.pack(side="left", padx=4)
        tk.Label(r3a, text="S.mín constructivo (cm):").pack(side="left", padx=(12, 2))
        ent_esmin = tk.Entry(r3a, width=6)
        ent_esmin.insert(0, f"{p['est_s_min_cm']:.1f}")
        ent_esmin.pack(side="left", padx=4)

        def _recoger():
            return aci.normalizar_preferencias_detallado({
                "calibre_min_cont": cmb_cmin.get(),
                "calibre_max_cont": cmb_cmax.get(),
                "calibre_pref_cont": cmb_cpref.get(),
                "calibre_min_bast": cmb_bmin.get(),
                "calibre_max_bast": cmb_bmax.get(),
                "armonia_calibres": arm_to_key.get(cmb_arm.get(), "menor_o_igual"),
                "fraccion_continuo": float(spn_frac.get()) / 100.0,
                "min_barras_cont": int(spn_nmin.get()),
                "max_barras_cont": int(spn_nmax.get()),
                "max_barras_bast": int(spn_bmax_n.get()),
                "preferir_una_capa": bool(v_una_capa.get()),
                "preferir_simetria": bool(v_simetria.get()),
                "verificar_ldh_columna": bool(v_ldh_col.get()),
                "considerar_rampa_ld": bool(v_rampa_ld.get()),
                "frac_corte_sup_ln": float(ent_fsup.get()),
                "frac_corte_inf_ln": float(ent_finf.get()),
                "redondeo_m": float(cmb_red.get()),
                "est_calibre_min": cmb_emin.get(),
                "est_calibre_max": cmb_emax.get(),
                "est_s_min_cm": float(ent_esmin.get()),
            })

        def _restaurar():
            d = aci.PREFERENCIAS_DETALLADO_DEFAULT
            cmb_cmin.set(d["calibre_min_cont"])
            cmb_cmax.set(d["calibre_max_cont"])
            cmb_cpref.set(d["calibre_pref_cont"])
            cmb_bmin.set(d["calibre_min_bast"])
            cmb_bmax.set(d["calibre_max_bast"])
            cmb_arm.set(key_to_arm[d["armonia_calibres"]])
            spn_frac.delete(0, tk.END); spn_frac.insert(0, str(int(round(d["fraccion_continuo"] * 100))))
            spn_nmin.delete(0, tk.END); spn_nmin.insert(0, str(d["min_barras_cont"]))
            spn_nmax.delete(0, tk.END); spn_nmax.insert(0, str(d["max_barras_cont"]))
            spn_bmax_n.delete(0, tk.END); spn_bmax_n.insert(0, str(d["max_barras_bast"]))
            v_una_capa.set(d["preferir_una_capa"])
            v_simetria.set(d["preferir_simetria"])
            v_ldh_col.set(d["verificar_ldh_columna"])
            v_rampa_ld.set(d["considerar_rampa_ld"])
            ent_fsup.delete(0, tk.END); ent_fsup.insert(0, f"{d['frac_corte_sup_ln']:.2f}")
            ent_finf.delete(0, tk.END); ent_finf.insert(0, f"{d['frac_corte_inf_ln']:.2f}")
            cmb_red.set(f"{d['redondeo_m']:.2f}")
            cmb_emin.set(d["est_calibre_min"])
            cmb_emax.set(d["est_calibre_max"])
            ent_esmin.delete(0, tk.END); ent_esmin.insert(0, f"{d['est_s_min_cm']:.1f}")

        def _aplicar(regenerar=False):
            try:
                self.preferencias_detallado = _recoger()
            except ValueError:
                return messagebox.showerror("Error", "Revisa que todos los campos numéricos sean válidos.", parent=win)
            self._actualizar_resumen_preferencias()
            win.destroy()
            if regenerar and self.vigas_graficas:
                self.generar_despiece_automatico(silencioso=False)
            elif self.vigas_graficas:
                self.recalcular_todo_en_vivo(auto_piel=False, preservar_cortante=True, refrescar_cortes=False)

        f_btn = tk.Frame(win)
        f_btn.pack(fill="x", padx=10, pady=(10, 8))
        tk.Button(f_btn, text="Restaurar Defecto", command=_restaurar).pack(side="left")
        tk.Button(f_btn, text="Cancelar", command=win.destroy).pack(side="right", padx=(4, 0))
        tk.Button(
            f_btn, text="Aplicar", bg="#e3f2fd", fg="#0d47a1", font=("Arial", 8, "bold"),
            command=lambda: _aplicar(regenerar=False)
        ).pack(side="right", padx=4)
        tk.Button(
            f_btn, text="✅ Aplicar y Regenerar Despiece", bg="#2e7d32", fg="white", font=("Arial", 8, "bold"),
            command=lambda: _aplicar(regenerar=True)
        ).pack(side="right", padx=4)

    # ================= GENERACIÓN AUTOMÁTICA Y EDICIÓN DE BARRAS =================

    def generar_despiece_automatico(self, silencioso=False):
        """
        Genera un despiece inicial completo y válido desde el primer intento:
          1. Calcula torsión y auto-diseña acero de piel (si aplica por Tu o h > 900 mm).
          2. Genera barras continuas (traslapos fuera de nudos y 2h) y bastones con lógica de diseñador
             (preferencias estilo ETABS, armonía de calibres y rampa de desarrollo ld ACI 25.4.2).
          3. Calcula cortante por capacidad (Ve con Mpr) + torsión (2*At/s) y auto-diseña estribos.
          4. Genera cortes de sección actualizados.
        """
        if not self.vigas_graficas or self.longitud_eje_real <= 0:
            if not silencioso:
                messagebox.showwarning("Aviso", "Extrae o carga primero una viga.")
            return
        try:
            L_com = float(self.ent_lcom.get())
            L_tras = float(self.ent_ltras.get())
            L_gancho = float(self.ent_gancho_auto.get())
            rec_mm = float(self.ent_rec.get()) * 10.0
        except ValueError:
            if not silencioso:
                messagebox.showerror("Error", "Parámetros de modulación inválidos.")
            return

        # 1. Torsión y acero de piel automático
        self.actualizar_verificacion_torsion(auto_piel=True)

        # 2. Acero longitudinal completo (continuos + bastones con preferencias ETABS y rampa ld)
        es_des = bool(self.aplicar_nsr_envolvente.get())
        self.barras, self.bar_id_counter = aci.generar_despiece_inicial_completo(
            vigas_graficas=self.vigas_graficas,
            columnas_graficas=self.columnas_graficas,
            envolventes_tramos=self.envolventes_tramos,
            L_total=self.longitud_eje_real,
            L_com=L_com,
            L_tras_min=L_tras,
            gancho_min=L_gancho,
            rec_mm=rec_mm,
            diam_est_mm=9.5,
            datos_torsion=self.datos_torsion,
            es_des=es_des,
            bar_id_start=1,
            preferencias=self.preferencias_detallado,
        )

        # Sincronizar controles de propuesta continua con lo generado
        cont_s = next((b for b in self.barras if b["cara"] == "Superior" and b["rol"] == "Continuo"), None)
        cont_i = next((b for b in self.barras if b["cara"] == "Inferior" and b["rol"] == "Continuo"), None)
        if cont_s:
            self.spn_a_csup.delete(0, tk.END)
            self.spn_a_csup.insert(0, str(cont_s["cant"]))
            self.cmb_a_tsup.set(cont_s["tipo"])
        if cont_i:
            self.spn_a_cinf.delete(0, tk.END)
            self.spn_a_cinf.insert(0, str(cont_i["cant"]))
            self.cmb_a_tinf.set(cont_i["tipo"])

        # 3. Cortante por capacidad + auto-diseño de estribos
        self.cortante_usuario.clear()
        self.actualizar_verificacion_cortante(preservar_usuario=False, auto_disenar_estribos=True)

        # 4. Re-verificar torsión con el espaciamiento real de estribos y refrescar todo
        self.recalcular_todo_en_vivo(auto_piel=False, preservar_cortante=True, refrescar_cortes=True)

        if not silencioso:
            vf = self.ultima_verif_flexion
            fallas_c = sum(1 for z in self.datos_cortante if z["estado"] != "OK")
            messagebox.showinfo(
                "Auto-Despiece ACI 318 Completado",
                f"Barras longitudinales generadas: {len(self.barras)}\n"
                f"Flexión: {vf.get('estado', '--')} (DCR máx = {vf.get('dcr_max', 0.0):.2f})\n"
                f"Traslapos fuera de 2h: {'OK' if vf.get('cumple_traslapos') else 'REVISAR'}\n"
                f"Zonas de cortante OK: {len(self.datos_cortante) - fallas_c}/{len(self.datos_cortante)}",
            )

    def generar_continuo(self):
        """Propuesta manual del usuario para barras continuas, ubicando traslapos fuera de zonas 2h (ACI 18.6.3.3)."""
        if self.longitud_eje_real == 0:
            return
        try:
            L_com = float(self.ent_lcom.get())
            L_tras = float(self.ent_ltras.get())
            L_g_val = float(self.ent_gancho_auto.get())
            L_tot = self.longitud_eje_real
            rec_mm = float(self.ent_rec.get()) * 10.0

            self.barras = [b for b in self.barras if b["rol"] != "Continuo"]
            x_bar_ini, x_bar_fin = aci.calcular_limites_anclaje_extremos(self.columnas_graficas, L_tot, rec_mm)

            for cara, cant, tipo in [
                ("Superior", int(self.spn_a_csup.get()), self.cmb_a_tsup.get()),
                ("Inferior", int(self.spn_a_cinf.get()), self.cmb_a_tinf.get()),
            ]:
                fc_ref = min((float(v.get("fc", 21.0)) for v in self.vigas_graficas), default=21.0)
                fy_ref = max((float(v.get("fy", 420.0)) for v in self.vigas_graficas), default=420.0)
                lst_norm = aci.longitud_traslapo_clase_b_m(self.diametros_db.get(tipo, 15.9), fc_ref, fy_ref, cara=cara)
                L_tras_use = max(L_tras, lst_norm)
                tramos = aci._modular_barras_continuas_fuera_2h(
                    L_tot, L_com, L_tras_use, L_g_val, cara, self.vigas_graficas, self.columnas_graficas,
                    x_ini_barra=x_bar_ini, x_fin_barra=x_bar_fin,
                    redondeo_m=float(self.preferencias_detallado.get("redondeo_m", 0.05))
                )
                for tx1, tx2, gi, gf in tramos:
                    self.create_bar_dict(cara, "Continuo", cant, tipo, tx1, tx2, gi, gf)

            self.recalcular_todo_en_vivo(auto_piel=False, preservar_cortante=True, refrescar_cortes=bool(self.cortes))
        except ValueError:
            messagebox.showerror("Error", "Parámetros inválidos.")

    def create_bar_dict(self, cara, rol, cant, tipo, x1, x2, g_ini, g_fin):
        b = {
            "id": self.bar_id_counter,
            "cara": cara,
            "rol": rol,
            "cant": int(cant),
            "tipo": str(tipo),
            "area": int(cant) * self.rebar_db[tipo],
            "x1": round(float(x1), 2),
            "x2": round(float(x2), 2),
            "g_ini": round(float(g_ini), 2),
            "g_fin": round(float(g_fin), 2),
        }
        self.barras.append(b)
        self.bar_id_counter += 1
        return b

    def _auto_aplicar_si_activo(self):
        if self._cargando_ui or not self.edicion_en_vivo.get():
            return
        if self.tree.selection():
            self.update_bar()

    def add_bar(self):
        try:
            x1, x2 = float(self.ent_x1.get()), float(self.ent_x2.get())
            g1, g2 = float(self.ent_g1.get()), float(self.ent_g2.get())
            if x1 >= x2:
                return messagebox.showwarning("Error", "X1 debe ser menor a X2.")
            b = self.create_bar_dict(
                self.cmb_cara.get(), self.cmb_rol.get(), int(self.spn_cant.get()),
                self.cmb_tipo.get(), x1, x2, g1, g2
            )
            self._selected_bar_id = b["id"]
            self.recalcular_todo_en_vivo(auto_piel=False, preservar_cortante=True, refrescar_cortes=bool(self.cortes))
        except ValueError:
            messagebox.showwarning("Error", "Datos numéricos inválidos.")

    def update_bar(self):
        sel = self.tree.selection()
        if not sel:
            return
        try:
            b_id = int(self.tree.item(sel[0])["values"][0])
            x1, x2 = float(self.ent_x1.get()), float(self.ent_x2.get())
            g1, g2 = float(self.ent_g1.get()), float(self.ent_g2.get())
            if x1 >= x2:
                return messagebox.showwarning("Error", "X1 debe ser menor a X2.")
            for b in self.barras:
                if b["id"] == b_id:
                    b["cara"] = self.cmb_cara.get()
                    b["rol"] = self.cmb_rol.get()
                    b["cant"] = int(self.spn_cant.get())
                    b["tipo"] = self.cmb_tipo.get()
                    b["area"] = b["cant"] * self.rebar_db[b["tipo"]]
                    b["x1"] = round(x1, 2)
                    b["x2"] = round(x2, 2)
                    b["g_ini"] = round(g1, 2)
                    b["g_fin"] = round(g2, 2)
                    break
            self._selected_bar_id = b_id
            self.recalcular_todo_en_vivo(auto_piel=False, preservar_cortante=True, refrescar_cortes=bool(self.cortes))
            self._seleccionar_barra_en_tree(b_id)
        except ValueError:
            messagebox.showwarning("Error", "Valores inválidos.")

    def delete_bar(self):
        sel = self.tree.selection()
        if not sel:
            return
        b_id = int(self.tree.item(sel[0])["values"][0])
        self.barras = [b for b in self.barras if b["id"] != b_id]
        if self._selected_bar_id == b_id:
            self._selected_bar_id = None
        self.recalcular_todo_en_vivo(auto_piel=False, preservar_cortante=True, refrescar_cortes=bool(self.cortes))

    def _seleccionar_barra_en_tree(self, b_id):
        for iid in self.tree.get_children():
            vals = self.tree.item(iid)["values"]
            if vals and int(vals[0]) == int(b_id):
                self._cargando_ui = True
                try:
                    self.tree.selection_set(iid)
                    self.tree.focus(iid)
                    self.tree.see(iid)
                finally:
                    self._cargando_ui = False
                break

    def _cargar_barra_en_editor(self, b):
        self._cargando_ui = True
        try:
            self.cmb_cara.set(b["cara"])
            self.cmb_rol.set(b["rol"])
            self.spn_cant.delete(0, tk.END)
            self.spn_cant.insert(0, str(b["cant"]))
            self.cmb_tipo.set(b["tipo"])
            self.ent_x1.delete(0, tk.END)
            self.ent_x1.insert(0, f"{float(b['x1']):.2f}")
            self.ent_x2.delete(0, tk.END)
            self.ent_x2.insert(0, f"{float(b['x2']):.2f}")
            self.ent_g1.delete(0, tk.END)
            self.ent_g1.insert(0, f"{float(b.get('g_ini', 0)):.2f}")
            self.ent_g2.delete(0, tk.END)
            self.ent_g2.insert(0, f"{float(b.get('g_fin', 0)):.2f}")
        finally:
            self._cargando_ui = False

    def on_tree_select(self, event):
        if self._cargando_ui:
            return
        sel = self.tree.selection()
        if not sel:
            return
        vals = self.tree.item(sel[0])["values"]
        b_id = int(vals[0])
        b = next((x for x in self.barras if x["id"] == b_id), None)
        if b:
            self._cargar_barra_en_editor(b)
            if self._selected_bar_id != b_id:
                self._selected_bar_id = b_id
                self.actualizar_grafica()

    def refresh_tree_apoyos(self):
        if not hasattr(self, "tree_apoyos"):
            return
        for item in self.tree_apoyos.get_children():
            self.tree_apoyos.delete(item)
        for idx, c in enumerate(self.columnas_graficas):
            tag = "viga" if c.get("tipo") == "Viga" else "col"
            self.tree_apoyos.insert(
                "", tk.END, iid=str(idx),
                values=(
                    c.get("eje", str(idx + 1)),
                    f"{float(c.get('x', 0.0)):.2f}",
                    c.get("tipo", "Columna"),
                    c.get("prop", ""),
                    c.get("dim_str", f"{int(c.get('w',0.4)*100)}x{int(c.get('h',0.4)*100)}cm"),
                ),
                tags=(tag,),
            )
        self.tree_apoyos.tag_configure("col", background="#eceff1")
        self.tree_apoyos.tag_configure("viga", background="#e0f2f1")

    def on_tree_apoyo_select(self, event):
        sel = self.tree_apoyos.selection()
        if not sel:
            return
        idx = int(sel[0])
        if not (0 <= idx < len(self.columnas_graficas)):
            return
        c = self.columnas_graficas[idx]
        self.cmb_ap_tipo.set(c.get("tipo", "Columna"))
        self.ent_ap_prop.delete(0, tk.END)
        self.ent_ap_prop.insert(0, str(c.get("prop", "")))
        self.ent_ap_b.delete(0, tk.END)
        self.ent_ap_b.insert(0, f"{float(c.get('B', c.get('w', 0.40))) * 100.0:.0f}")
        self.ent_ap_h.delete(0, tk.END)
        self.ent_ap_h.insert(0, f"{float(c.get('H', c.get('h', 0.40))) * 100.0:.0f}")

    def actualizar_apoyo_seleccionado(self):
        sel = self.tree_apoyos.selection()
        if not sel:
            return messagebox.showinfo("Aviso", "Selecciona primero un apoyo o conexión en la tabla superior.")
        idx = int(sel[0])
        if not (0 <= idx < len(self.columnas_graficas)):
            return
        try:
            tipo = self.cmb_ap_tipo.get()
            prop = self.ent_ap_prop.get().strip()
            b_cm = float(self.ent_ap_b.get())
            h_cm = float(self.ent_ap_h.get())
            if b_cm < 10.0 or h_cm < 10.0:
                return messagebox.showwarning("Error", "Las dimensiones B y H del apoyo deben ser >= 10 cm.")
            try:
                rec_mm_ap = float(self.ent_rec.get()) * 10.0
            except Exception:
                rec_mm_ap = 40.0
            old_x_ini, old_x_fin = aci.calcular_limites_anclaje_extremos(
                self.columnas_graficas, self.longitud_eje_real, rec_mm_ap
            )
            c = self.columnas_graficas[idx]
            c["tipo"] = tipo
            c["prop"] = prop or (f"{'V' if tipo == 'Viga' else 'C'}{b_cm:.0f}x{h_cm:.0f}")
            c["B"] = round(b_cm / 100.0, 3)
            c["H"] = round(h_cm / 100.0, 3)
            c["w"] = c["B"]
            c["h"] = c["H"]
            c["dim_str"] = f"{b_cm:.0f}x{h_cm:.0f}cm"
            self.columnas_graficas, self.vigas_graficas = aci.sincronizar_apoyos_y_vigas(
                self.columnas_graficas, self.vigas_graficas
            )
            new_x_ini, new_x_fin = aci.calcular_limites_anclaje_extremos(
                self.columnas_graficas, self.longitud_eje_real, rec_mm_ap
            )
            # Re-anclar automáticamente barras que estaban ancladas al recubrimiento del apoyo extremo editado
            for b in self.barras:
                if abs(float(b["x1"]) - old_x_ini) <= 0.03:
                    b["x1"] = new_x_ini
                if abs(float(b["x2"]) - old_x_fin) <= 0.03:
                    b["x2"] = new_x_fin
            self.refresh_tree_apoyos()
            self.recalcular_todo_en_vivo(auto_piel=False, preservar_cortante=True, refrescar_cortes=bool(self.cortes))
        except ValueError:
            messagebox.showwarning("Error", "Dimensiones B / H inválidas.")

    def refresh_tree(self):
        sel_id = self._selected_bar_id
        for item in self.tree.get_children():
            self.tree.delete(item)
        for b in sorted(self.barras, key=lambda x: (x["cara"], x["rol"], x["x1"])):
            L_real = float(b["x2"]) - float(b["x1"]) + float(b.get("g_ini", 0)) + float(b.get("g_fin", 0))
            self.tree.insert(
                "", tk.END,
                values=(
                    b["id"], b["cara"], b["rol"], f"{b['cant']} {b['tipo']}",
                    f"{float(b['x1']):.2f}", f"{float(b['x2']):.2f}",
                    f"{float(b.get('g_ini', 0)):.2f}", f"{float(b.get('g_fin', 0)):.2f}", f"{L_real:.2f}",
                ),
            )
        if sel_id is not None:
            self._seleccionar_barra_en_tree(sel_id)

    # ================= GRÁFICO PRINCIPAL (DESPIECE FÍSICO) =================

    def actualizar_grafica(self):
        if not self.vigas_graficas:
            return
        self.ax_top.clear()
        self.ax_barras.clear()
        self.ax_bot.clear()

        self.ax_top.set_title(
            f"Detallado Estructural - {self.viga_label} (L = {self.longitud_eje_real:.2f} m)", fontweight="bold"
        )
        self.ax_barras.set_title(
            "Esquema Físico de Barras (Clic para editar / Arrastrar extremos rojos en X)",
            fontsize=9.5, fontweight="bold", color="#37474f",
        )

        y_max_top = max(self.demanda_top) * 1.40 if self.demanda_top else 600.0
        y_max_bot = max(self.demanda_bot) * 1.35 if self.demanda_bot else 600.0

        # Contorno físico de referencia de la viga en elevación (ax_barras)
        if self.longitud_eje_real > 0:
            self.ax_barras.add_patch(
                plt.Rectangle(
                    (0.0, -1.55), self.longitud_eje_real, 3.10,
                    facecolor="#fafafa", edgecolor="#90a4ae", linewidth=0.9, zorder=0,
                )
            )

        # Visualización de TODOS los apoyos y puntos de conexión (Columnas y Vigas Transversales) con su sección y dimensiones
        for idx_c, col in enumerate(self.columnas_graficas):
            xc = float(col.get("x", 0.0))
            w = max(float(col.get("w", 0.35)), 0.15)
            h_ap = max(float(col.get("h", col.get("H", w))), 0.20)
            xs = xc - w / 2.0
            es_viga = col.get("tipo") == "Viga"
            eje_tag = col.get("eje", str(idx_c + 1))
            prop_txt = col.get("prop", "")
            dim_txt = col.get("dim_str", f"{w*100:.0f}x{h_ap*100:.0f}cm")

            if es_viga:
                # Apoyo / conexión en VIGA TRANSVERSAL: color verde azulado (teal) y símbolo de viga en corte [X]
                c_fill, c_edge = "#26a69a", "#00695c"
                self.ax_top.axvspan(xs, xs + w, facecolor=c_fill, alpha=0.22, hatch="xx", edgecolor=c_edge)
                self.ax_bot.axvspan(xs, xs + w, facecolor=c_fill, alpha=0.22, hatch="xx", edgecolor=c_edge)

                # En ax_barras: dibujar la sección transversal de la viga de apoyo con diagonales cruzadas [X]
                h_viga_ref = max((float(v.get("H", 0.45)) for v in self.vigas_graficas), default=0.45)
                h_box = min(3.10, max(1.40, 3.10 * (h_ap / max(h_viga_ref, 0.20))))
                y_top_box = 1.55
                y_bot_box = 1.55 - h_box
                self.ax_barras.add_patch(
                    plt.Rectangle(
                        (xs, y_bot_box), w, h_box,
                        facecolor="#b2dfdb", edgecolor=c_edge, linewidth=1.6, alpha=0.65, zorder=2,
                    )
                )
                self.ax_barras.plot([xs, xs + w], [y_bot_box, y_top_box], color=c_edge, linewidth=1.1, alpha=0.8, zorder=2)
                self.ax_barras.plot([xs, xs + w], [y_top_box, y_bot_box], color=c_edge, linewidth=1.1, alpha=0.8, zorder=2)
                self.ax_barras.axvline(xc, color=c_edge, linestyle="-.", linewidth=0.8, alpha=0.6, zorder=1)
                lbl_top = f"[Eje {eje_tag}] VIGA: {prop_txt}\n({dim_txt} | x={xc:.2f}m)"
                fc_badge = "#e0f2f1"
            else:
                # Apoyo en COLUMNA: fuste continuo arriba y abajo de la viga con achurado '//'
                c_fill, c_edge = "#78909c", "#37474f"
                self.ax_top.axvspan(xs, xs + w, facecolor=c_fill, alpha=0.25, hatch="//", edgecolor=c_edge)
                self.ax_bot.axvspan(xs, xs + w, facecolor=c_fill, alpha=0.25, hatch="//", edgecolor=c_edge)
                self.ax_barras.axvspan(xs, xs + w, facecolor=c_fill, alpha=0.22, hatch="//", edgecolor=c_edge)
                self.ax_barras.vlines([xs, xs + w], -3.45, 3.45, colors=c_edge, linewidth=1.0, alpha=0.7, zorder=2)
                self.ax_barras.axvline(xc, color="#b71c1c", linestyle=":", linewidth=0.8, alpha=0.5, zorder=1)
                lbl_top = f"[Eje {eje_tag}] COL: {prop_txt}\n({dim_txt} | x={xc:.2f}m)"
                fc_badge = "#eceff1"

            # Etiqueta superior con tipo, sección y dimensiones (BxH) y etiqueta en el eje físico
            self.ax_top.text(
                xc, y_max_top * 1.02, lbl_top, fontsize=7.2, fontweight="bold",
                color=c_edge, ha="center", va="bottom",
                bbox=dict(facecolor=fc_badge, alpha=0.92, edgecolor=c_edge, linewidth=0.8, boxstyle="round,pad=0.2"),
                zorder=8, clip_on=False,
            )
            self.ax_barras.text(
                xc, -3.52, f"E{eje_tag}: {'VIGA' if es_viga else 'COL'} {dim_txt}",
                fontsize=6.8, fontweight="bold", color=c_edge, ha="center", va="bottom",
                bbox=dict(facecolor=fc_badge, alpha=0.88, edgecolor=c_edge, linewidth=0.6, pad=1.0),
                zorder=6,
            )

        for v in self.vigas_graficas:
            x_face_izq = v["x_ini"] + v["w_izq"] / 2.0
            x_face_der = v["x_ini"] + v["L"] - v["w_der"] / 2.0
            if self.mostrar_confinamiento.get():
                if v["w_izq"] > 0.01:
                    z_conf_izq = min(x_face_izq + (2.0 * v["H"]), (x_face_izq + x_face_der) / 2.0)
                    self.ax_barras.axvspan(x_face_izq, z_conf_izq, facecolor="#ff9933", alpha=0.10, hatch="//", edgecolor="none")
                    self.ax_barras.vlines([x_face_izq, z_conf_izq], -3.5, 3.5, colors="#cc6600", linestyles=":", alpha=0.5)
                    self.ax_barras.text(z_conf_izq, -3.35, f"{z_conf_izq:.2f}", color="#cc6600", fontsize=7, ha="center", va="bottom", fontweight="bold")
                if v["w_der"] > 0.01:
                    z_conf_der = max(x_face_der - (2.0 * v["H"]), (x_face_izq + x_face_der) / 2.0)
                    self.ax_barras.axvspan(z_conf_der, x_face_der, facecolor="#ff9933", alpha=0.10, hatch="//", edgecolor="none")
                    self.ax_barras.vlines([z_conf_der, x_face_der], -3.5, 3.5, colors="#cc6600", linestyles=":", alpha=0.5)
                    self.ax_barras.text(z_conf_der, -3.35, f"{z_conf_der:.2f}", color="#cc6600", fontsize=7, ha="center", va="bottom", fontweight="bold")

            x_center_vano = (x_face_izq + x_face_der) / 2.0
            self.ax_top.text(
                x_center_vano, y_max_top * 0.90,
                f"{v.get('prop', 'Viga')} ({v.get('B',0.3)*100:.0f}x{v.get('H',0.45)*100:.0f}cm, f'c={v.get('fc',21):.0f})",
                fontsize=7.5, fontweight="bold", color="#1565c0", ha="center",
                bbox=dict(facecolor="white", alpha=0.85, edgecolor="#1565c0", linewidth=0.5, pad=1.5),
            )

        if self.estaciones and self.demanda_top:
            self.ax_top.plot(self.estaciones, self.demanda_top, "r-", linewidth=1.4, label="As Demanda Sup.", zorder=5)
            self.ax_top.fill_between(self.estaciones, self.demanda_top, color="red", alpha=0.10)
        if self.estaciones and self.demanda_bot:
            self.ax_bot.plot(self.estaciones, self.demanda_bot, "r-", linewidth=1.4, label="As Demanda Inf.", zorder=5)
            self.ax_bot.fill_between(self.estaciones, self.demanda_bot, color="red", alpha=0.10)

        try:
            rec_mm_g = float(self.ent_rec.get()) * 10.0
        except Exception:
            rec_mm_g = 40.0
        x_bar_ini_g, x_bar_fin_g = aci.calcular_limites_anclaje_extremos(
            self.columnas_graficas, self.longitud_eje_real, rec_mm_g
        )
        x_span_min = min(0.0, x_bar_ini_g)
        x_span_max = max(self.longitud_eje_real, x_bar_fin_g)
        pts_x = [x_span_min + i * ((x_span_max - x_span_min) / 400.0) for i in range(401)]
        usar_rampa_g = bool(self.preferencias_detallado.get("considerar_rampa_ld", True))
        ext_h_i, ext_h_d = aci.calcular_ext_hooks_columnas(self.columnas_graficas, rec_mm_g)
        cap_t, cap_b, cap_t_br, cap_b_br = [], [], [], []
        for x in pts_x:
            v_g = aci.obtener_viga_en_x(x, self.vigas_graficas)
            fc_g = float(v_g.get("fc", 21.0)) if v_g else 21.0
            fy_g = float(v_g.get("fy", 420.0)) if v_g else 420.0
            ac = aci.obtener_acero_efectivo_en_x(
                x, self.barras, considerar_rampa_ld=usar_rampa_g, fc=fc_g, fy=fy_g,
                ext_hook_izq=ext_h_i, ext_hook_der=ext_h_d
            )
            cap_t.append(ac["As_sup"])
            cap_b.append(ac["As_inf"])
            cap_t_br.append(ac["As_sup_bruto"])
            cap_b_br.append(ac["As_inf_bruto"])

        y_max_top = max(y_max_top, max(cap_t_br, default=0.0) * 1.25)
        y_max_bot = max(y_max_bot, max(cap_b_br, default=0.0) * 1.25)

        if usar_rampa_g:
            self.ax_top.plot(pts_x, cap_t_br, color="#1565c0", linestyle=":", linewidth=0.9, alpha=0.45, zorder=2)
            self.ax_top.fill_between(pts_x, cap_t, color="#1565c0", alpha=0.15, zorder=2)
            self.ax_top.plot(pts_x, cap_t, color="#1565c0", linewidth=1.7, label="As Desarrollado Sup. (ld)", zorder=3)
            self.ax_bot.plot(pts_x, cap_b_br, color="#2e7d32", linestyle=":", linewidth=0.9, alpha=0.45, zorder=2)
            self.ax_bot.fill_between(pts_x, cap_b, color="#2e7d32", alpha=0.15, zorder=2)
            self.ax_bot.plot(pts_x, cap_b, color="#2e7d32", linewidth=1.7, label="As Desarrollado Inf. (ld)", zorder=3)
        else:
            self.ax_top.fill_between(pts_x, cap_t, step="mid", color="#1565c0", alpha=0.15, zorder=2)
            self.ax_top.step(pts_x, cap_t, where="mid", color="#1565c0", linewidth=1.6, label="As Provisto Sup.", zorder=3)
            self.ax_bot.fill_between(pts_x, cap_b, step="mid", color="#2e7d32", alpha=0.15, zorder=2)
            self.ax_bot.step(pts_x, cap_b, where="mid", color="#2e7d32", linewidth=1.6, label="As Provisto Inf.", zorder=3)

        # Flejes verticales en elevación
        for z in self.datos_cortante:
            s_m = max(float(z["s_col_cm"]) / 100.0, 0.02)
            n_lines = min(int((z["x2"] - z["x1"]) / s_m) + 1, 350)
            col_f = "#c62828" if z.get("estado") != "OK" else "#8e44ad"
            for k in range(n_lines):
                xf = z["x1"] + k * s_m
                if xf > z["x2"]:
                    break
                self.ax_barras.vlines(xf, -1.55, 1.55, colors=col_f, linewidth=0.55, alpha=0.6)

        self.ax_barras.axhline(0, color="black", linestyle="-.", alpha=0.25)

        # Dibujo de refuerzo longitudinal por torsión / acero de piel en elevación (editable en pestaña Torsión)
        self._piel_artists = []
        if hasattr(self, "mostrar_piel") and self.mostrar_piel.get():
            try:
                rec_mm_p = float(self.ent_rec.get()) * 10.0
            except Exception:
                rec_mm_p = 40.0
            x_anc_i_p, x_anc_d_p = aci.calcular_limites_anclaje_extremos(
                self.columnas_graficas, self.longitud_eje_real, rec_mm_p
            )
            for idx_p, t_p in enumerate(self.datos_torsion or []):
                filas_p = int(t_p.get("filas_prov", 0))
                if filas_p <= 0:
                    continue
                tp = str(t_p.get("tipo_piel", "#4"))
                col_p = COLOR_CALIBRE_HEX.get(tp, "#6a1b9a")
                px1 = float(t_p.get("x1", 0.0))
                px2 = float(t_p.get("x2", self.longitud_eje_real))
                if t_p.get("x1_override") is None and px1 <= 0.02:
                    px1 = x_anc_i_p
                if t_p.get("x2_override") is None and px2 >= self.longitud_eje_real - 0.02:
                    px2 = x_anc_d_p
                yp = 0.20 if (idx_p % 2 == 0) else -0.20
                lp, = self.ax_barras.plot([px1, px2], [yp, yp], color=col_p, linewidth=2.6, zorder=4)
                gi_m = str(t_p.get("gancho_izq", "Ninguno"))
                gd_m = str(t_p.get("gancho_der", "Ninguno"))
                if gi_m not in ("Ninguno", "", "-"):
                    if "135" in gi_m:
                        self.ax_barras.plot([px1, px1 + 0.16], [yp, yp + 0.26], color=col_p, linewidth=2.2, zorder=4)
                    else:
                        self.ax_barras.plot([px1, px1], [yp, yp + 0.35], color=col_p, linewidth=2.2, zorder=4)
                if gd_m not in ("Ninguno", "", "-"):
                    if "135" in gd_m:
                        self.ax_barras.plot([px2, px2 - 0.16], [yp, yp + 0.26], color=col_p, linewidth=2.2, zorder=4)
                    else:
                        self.ax_barras.plot([px2, px2], [yp, yp + 0.35], color=col_p, linewidth=2.2, zorder=4)
                L_piel = (px2 - px1) + float(t_p.get("g_izq_m", 0.0)) + float(t_p.get("g_der_m", 0.0))
                self.ax_barras.text(
                    0.5 * (px1 + px2), yp + 0.26,
                    f"Piel 2x{filas_p}{tp} (L={L_piel:.2f}m)",
                    fontsize=6.8, color=col_p, ha="center", va="center", fontweight="bold",
                    bbox=dict(boxstyle="round,pad=0.12", fc="white", ec=col_p, alpha=0.88), zorder=5
                )
                self._piel_artists.append({"viga_idx": idx_p, "x1": px1, "x2": px2, "y": yp, "line": lp})

        # Dibujo de barras con registro de artistas para drag & drop
        self._bar_artists = {}
        for b in self.barras:
            c_fact = 1 if b["cara"] == "Superior" else -1
            r_fact = 2 if b["rol"] == "Continuo" else 1
            y_base = c_fact * r_fact
            y_off = c_fact * 0.42 * (b["id"] % 2)
            y_pos = y_base + y_off

            c = "#1565c0" if b["cara"] == "Superior" else "#2e7d32"
            ls = "-" if b["rol"] == "Continuo" else "--"
            lw = 3.5 if b["id"] == self._selected_bar_id else 2.4

            line, = self.ax_barras.plot([b["x1"], b["x2"]], [y_pos, y_pos], color=c, linestyle=ls, linewidth=lw, zorder=4)
            hook_ini, hook_fin = None, None
            if b.get("g_ini", 0) > 0:
                hook_ini, = self.ax_barras.plot([b["x1"], b["x1"]], [y_pos, y_pos - c_fact * 0.45], color=c, linewidth=lw, zorder=4)
            if b.get("g_fin", 0) > 0:
                hook_fin, = self.ax_barras.plot([b["x2"], b["x2"]], [y_pos, y_pos - c_fact * 0.45], color=c, linewidth=lw, zorder=4)

            L_real = float(b["x2"]) - float(b["x1"]) + float(b.get("g_ini", 0)) + float(b.get("g_fin", 0))
            txt = self.ax_barras.text(
                (b["x1"] + b["x2"]) / 2.0, y_pos + c_fact * 0.22,
                f"{b['cant']}{b['tipo']} (L={L_real:.2f}m)",
                fontsize=7, color=c, ha="center", va="center", fontweight="bold",
            )
            self._bar_artists[b["id"]] = {
                "line": line, "hook_ini": hook_ini, "hook_fin": hook_fin,
                "text": txt, "y_pos": y_pos, "c_fact": c_fact, "c": c,
            }

        # Handles visuales en barra seleccionada
        self._handle_artists = []
        if self._selected_bar_id is not None:
            b_sel = next((x for x in self.barras if x["id"] == self._selected_bar_id), None)
            if b_sel and b_sel["id"] in self._bar_artists:
                y_sel = self._bar_artists[b_sel["id"]]["y_pos"]
                for xe in [float(b_sel["x1"]), float(b_sel["x2"])]:
                    hh, = self.ax_barras.plot(
                        [xe], [y_sel], marker="s", markersize=8, markerfacecolor="red",
                        markeredgecolor="black", markeredgewidth=1.2, linestyle="None", zorder=7,
                    )
                    self._handle_artists.append(hh)

        # Cotas visuales de traslapo continuo (en rojo si invade zona prohibida 2h!)
        zonas_proh = aci.obtener_zonas_prohibidas_traslapo(self.vigas_graficas, self.columnas_graficas)
        for tr in aci.detectar_traslapos_continuos(self.barras):
            ox1, ox2, cara = tr["x1"], tr["x2"], tr["cara"]
            mid = 0.5 * (ox1 + ox2)
            invade = any(min(ox2, zx2) - max(ox1, zx1) > 0.03 for zx1, zx2, _ in zonas_proh)
            col_t = "#c62828" if invade else "#b34700"
            fc_t = "#ffebee" if invade else "#fff2e6"
            y_cota = 2.95 if cara == "Superior" else -2.95
            va = "bottom" if cara == "Superior" else "top"
            self.ax_barras.annotate(
                "", xy=(ox1, y_cota), xytext=(ox2, y_cota),
                arrowprops=dict(arrowstyle="<->", color=col_t, lw=1.2, shrinkA=2, shrinkB=2),
            )
            lbl_t = f"Trasl={tr['L']:.2f}m{' (!2H)' if invade else ''}"
            self.ax_barras.text(
                mid, y_cota + (0.14 if cara == "Superior" else -0.14), lbl_t,
                ha="center", va=va, fontsize=6.8, color=col_t, fontweight="bold",
                bbox=dict(boxstyle="round,pad=0.18", fc=fc_t, ec=col_t, alpha=0.92),
            )

        # Líneas de corte A-A en ax_barras
        for corte in self.cortes or []:
            xm = float(corte.get("x_mid", 0.0))
            nombre = str(corte.get("nombre", ""))
            if 0 <= xm <= self.longitud_eje_real + 1e-6:
                self.ax_barras.axvline(xm, color="#e67e22", linestyle=":", linewidth=1.1, alpha=0.9, zorder=5)
                self.ax_barras.text(
                    xm, 3.32, nombre, fontsize=6.8, color="#e67e22", ha="center", va="bottom",
                    fontweight="bold", bbox=dict(boxstyle="round,pad=0.12", fc="white", ec="#e67e22", alpha=0.85),
                )

        self.ax_top.set_ylabel("Área Sup. (mm²)")
        self.ax_top.set_ylim(0, y_max_top * 1.24)
        self.ax_top.legend(loc="lower right", fontsize=7.5)
        self.ax_top.grid(True, linestyle=":", alpha=0.6)

        self.ax_barras.set_ylim(-3.6, 3.6)
        self.ax_barras.set_yticks([])
        self.ax_barras.set_ylabel("Despiece", fontweight="bold")

        self.ax_bot.set_ylabel("Área Inf. (mm²)")
        self.ax_bot.set_ylim(0, y_max_bot * 1.12)
        self.ax_bot.set_xlabel("Coordenada del Eje Constructivo (m)")
        self.ax_bot.legend(loc="lower right", fontsize=7.5)
        self.ax_bot.grid(True, linestyle=":", alpha=0.6)
        self.ax_bot.invert_yaxis()

        paso_tk = 0.5 if self.longitud_eje_real <= 15.0 else 1.0
        ticks = []
        val = 0.0
        while val <= self.longitud_eje_real + 0.01:
            ticks.append(round(val, 2))
            val += paso_tk
        self.ax_bot.set_xticks(ticks)
        self.ax_bot.set_xticklabels([f"{t:.2f}" for t in ticks], rotation=45, fontsize=7.5)

        self.fig.tight_layout()
        self.canvas.draw()
        self.actualizar_verificacion_flexion()

    # ================= DRAG & DROP INTERACTIVO EN AX_BARRAS =================

    def on_barras_press(self, event):
        if event.inaxes is not self.ax_barras or event.button != 1 or event.xdata is None:
            return
        if not self.barras:
            return
        x = float(event.xdata)

        if self.modo_clic_corte.get():
            x_click = round(x, 2)
            actual = self.ent_cortes_manuales.get().strip()
            nuevo = f"{actual}, {x_click:.2f}" if actual else f"{x_click:.2f}"
            self.ent_cortes_manuales.delete(0, tk.END)
            self.ent_cortes_manuales.insert(0, nuevo)
            self.generar_cortes()
            return

        y = float(event.ydata) if event.ydata is not None else 0.0
        tol = float(self._drag_tol)

        # 1. Prioridad a los handles de la barra actualmente seleccionada
        if self._selected_bar_id is not None and self._selected_bar_id in self._bar_artists:
            b_sel = next((b for b in self.barras if b["id"] == self._selected_bar_id), None)
            if b_sel is not None:
                y_sel = self._bar_artists[b_sel["id"]]["y_pos"]
                for edge in ("x1", "x2"):
                    if abs(x - float(b_sel[edge])) <= tol and abs(y - y_sel) <= 0.6:
                        self._iniciar_drag(b_sel, edge)
                        return

        # 2. Buscar borde cercano de cualquier barra
        best, best_edge, best_dist = None, None, tol + 1e-9
        for b in self.barras:
            art = self._bar_artists.get(b["id"])
            if art is None or abs(y - art["y_pos"]) > 0.6:
                continue
            for edge in ("x1", "x2"):
                d = abs(x - float(b[edge]))
                if d < best_dist and d <= tol:
                    best_dist, best, best_edge = d, b, edge

        # 3. Si no tocó un borde, buscar clic sobre el cuerpo de una barra
        if best is None:
            best_dy = 1e9
            for b in self.barras:
                art = self._bar_artists.get(b["id"])
                if art is None:
                    continue
                if float(b["x1"]) - tol <= x <= float(b["x2"]) + tol:
                    dy = abs(y - art["y_pos"])
                    if dy < 0.48 and dy < best_dy:
                        best_dy, best = dy, b

        if best is not None:
            prev_sel = self._selected_bar_id
            self._selected_bar_id = best["id"]
            self._cargar_barra_en_editor(best)
            self._seleccionar_barra_en_tree(best["id"])
            if best_edge is not None and prev_sel == best["id"]:
                self._iniciar_drag(best, best_edge)
                return
            self.actualizar_grafica()
        else:
            # Si tocó una barra de acero de piel/torsión, seleccionarla en la pestaña de Torsión
            for pa in getattr(self, "_piel_artists", []):
                if pa["x1"] - tol <= x <= pa["x2"] + tol and abs(y - pa["y"]) <= 0.35:
                    iid = str(pa["viga_idx"])
                    if hasattr(self, "tree_tors") and iid in self.tree_tors.get_children():
                        self.tree_tors.selection_set(iid)
                        self.tree_tors.focus(iid)
                        self.on_tree_torsion_select(None)
                        self.notebook.select(self.tab_torsion)
                    return
            if self._selected_bar_id is not None:
                self._selected_bar_id = None
                self.actualizar_grafica()

    def _iniciar_drag(self, b, edge):
        self._dragging_bar = b
        self._drag_edge = edge
        try:
            self.canvas.get_tk_widget().config(cursor="sb_h_double_arrow")
        except Exception:
            pass
        art = self._bar_artists.get(b["id"])
        if art and art.get("line") is not None:
            art["line"].set_linewidth(4.2)
            art["line"].set_alpha(0.9)
            self.canvas.draw_idle()

    def on_barras_motion(self, event):
        if self._dragging_bar is None or self._drag_edge is None:
            return
        if event.inaxes is not self.ax_barras or event.xdata is None:
            return
        b = self._dragging_bar
        snap = self._snap
        try:
            rec_mm_d = float(self.ent_rec.get()) * 10.0
        except Exception:
            rec_mm_d = 40.0
        x_lim_ini, x_lim_fin = aci.calcular_limites_anclaje_extremos(
            self.columnas_graficas, self.longitud_eje_real, rec_mm_d
        )
        new_x = round(float(event.xdata) / snap) * snap
        # Si el cursor llega cerca del recubrimiento extremo del apoyo, permitir anclar exactamente allí
        if abs(float(event.xdata) - x_lim_ini) <= max(snap, 0.05):
            new_x = x_lim_ini
        elif abs(float(event.xdata) - x_lim_fin) <= max(snap, 0.05):
            new_x = x_lim_fin
        new_x = max(x_lim_ini, min(x_lim_fin, new_x))
        if self._drag_edge == "x1":
            new_x = min(new_x, float(b["x2"]) - 0.10)
            b["x1"] = round(new_x, 2)
        else:
            new_x = max(new_x, float(b["x1"]) + 0.10)
            b["x2"] = round(new_x, 2)

        art = self._bar_artists.get(b["id"])
        if art is not None:
            art["line"].set_xdata([b["x1"], b["x2"]])
            if art.get("hook_ini") is not None:
                art["hook_ini"].set_xdata([b["x1"], b["x1"]])
            if art.get("hook_fin") is not None:
                art["hook_fin"].set_xdata([b["x2"], b["x2"]])
            if art.get("text") is not None:
                mid = 0.5 * (b["x1"] + b["x2"])
                art["text"].set_position((mid, art["text"].get_position()[1]))
                L_real = b["x2"] - b["x1"] + float(b.get("g_ini", 0)) + float(b.get("g_fin", 0))
                art["text"].set_text(f"{b['cant']}{b['tipo']} (L={L_real:.2f}m)")
            self._cargar_barra_en_editor(b)
            if len(self._handle_artists) == 2:
                y_h = art["y_pos"]
                self._handle_artists[0].set_data([b["x1"]], [y_h])
                self._handle_artists[1].set_data([b["x2"]], [y_h])
            self.canvas.draw_idle()

    def on_barras_release(self, event):
        if self._dragging_bar is None:
            return
        try:
            self.canvas.get_tk_widget().config(cursor="")
        except Exception:
            pass
        self._dragging_bar = None
        self._drag_edge = None
        self.recalcular_todo_en_vivo(auto_piel=False, preservar_cortante=True, refrescar_cortes=bool(self.cortes))

    # ================= VERIFICACIÓN A FLEXIÓN (ACI 318 + ETABS) =================

    def calcular_capacidad_flexion(self, As_traccion, As_compresion, b, h, diam_traccion, diam_compresion, fc, fy, rec, diam_estribo=9.5, es_probable=False):
        """Wrapper compatible con V7.2 que delega en el motor exacto ACI 318."""
        res = aci.calcular_capacidad_flexion_detallada(
            As_traccion, As_compresion, b, h, diam_traccion, diam_compresion,
            fc, fy, rec, diam_estribo=diam_estribo, es_probable=es_probable
        )
        return res["phi_Mn"], res["control"], res["Mn"]

    def actualizar_verificacion_flexion(self):
        if not self.vigas_graficas:
            return

        self.ax_flex.clear()
        self.txt_alertas.delete("1.0", tk.END)

        modo = "con mínimos DES/ACI 18.6.3.2" if self.aplicar_nsr_envolvente.get() else "PURA de ETABS"
        usar_rampa_ld = bool(self.preferencias_detallado.get("considerar_rampa_ld", True))
        rampa_suf = " + rampa ld ACI 25.4.2" if usar_rampa_ld else ""
        self.ax_flex.set_title(
            f"Verificación a Flexión: φMn Suministrado vs Mu ({modo}{rampa_suf})",
            fontweight="bold", fontsize=10, pad=24,
        )

        try:
            rec_mm = float(self.ent_rec.get()) * 10.0
        except Exception:
            rec_mm = 40.0

        diam_est = aci.DIAMETROS_DB.get(self.datos_cortante[0]["tipo_est"], 9.5) if self.datos_cortante else 9.5

        verif = aci.verificar_flexion_eje_completo(
            vigas_graficas=self.vigas_graficas,
            columnas_graficas=self.columnas_graficas,
            envolventes_tramos=self.envolventes_tramos,
            barras=self.barras,
            rec_mm=rec_mm,
            diam_est_mm=diam_est,
            datos_torsion=self.datos_torsion,
            es_des=bool(self.aplicar_nsr_envolvente.get()),
            considerar_rampa_ld=usar_rampa_ld,
        )
        self.ultima_verif_flexion = verif
        pts_x = verif["pts_x"]
        cap_neg = verif["cap_neg"]
        cap_pos = verif["cap_pos"]
        cap_neg_br = verif.get("cap_neg_bruta", cap_neg)
        cap_pos_br = verif.get("cap_pos_bruta", cap_pos)

        self.fig_flex.subplots_adjust(bottom=0.25, top=0.86)

        for idx_c, col in enumerate(self.columnas_graficas):
            xc = float(col.get("x", 0.0))
            w = max(float(col.get("w", 0.35)), 0.15)
            xs = xc - w / 2.0
            es_viga = col.get("tipo") == "Viga"
            c_fill = "#26a69a" if es_viga else "#78909c"
            c_edge = "#00695c" if es_viga else "#37474f"
            ht = "xx" if es_viga else "//"
            self.ax_flex.axvspan(xs, xs + w, facecolor=c_fill, alpha=0.22, hatch=ht, edgecolor=c_edge)
            dim_txt = col.get("dim_str", f"{w*100:.0f}cm")
            self.ax_flex.text(
                xc, 1.01, f"{'Viga' if es_viga else 'Col'} {col.get('prop','')}\n({dim_txt})",
                transform=self.ax_flex.get_xaxis_transform(), ha="center", va="bottom",
                fontsize=6.8, fontweight="bold", color=c_edge, clip_on=False,
            )

        if self.envolventes_tramos:
            self.ax_flex.text(-0.02, -0.06, "(-) Moment", transform=self.ax_flex.transAxes, ha="right", va="top", fontsize=8.5, color="darkred", fontweight="bold", clip_on=False)
            self.ax_flex.text(-0.02, -0.11, "(+) Moment", transform=self.ax_flex.transAxes, ha="right", va="top", fontsize=8.5, color="darkblue", fontweight="bold", clip_on=False)

            for idx, tramo in enumerate(self.envolventes_tramos):
                lbl_neg = "Mu Demandado (-)" if idx == 0 else ""
                lbl_pos = "Mu Demandado (+)" if idx == 0 else ""
                self.ax_flex.plot(tramo["x"], tramo["m_neg"], color="red", linewidth=1.1, label=lbl_neg)
                self.ax_flex.fill_between(tramo["x"], tramo["m_neg"], 0, facecolor="none", edgecolor="red", hatch="///", alpha=0.45)
                self.ax_flex.plot(tramo["x"], tramo["m_pos"], color="blue", linewidth=1.1, label=lbl_pos)
                self.ax_flex.fill_between(tramo["x"], tramo["m_pos"], 0, facecolor="none", edgecolor="blue", hatch="///", alpha=0.45)

                if tramo.get("x") and tramo.get("text_top") and tramo.get("text_bot"):
                    x_start, x_end = tramo["x"][0], tramo["x"][-1]
                    L_span = x_end - x_start
                    if L_span > 0:
                        for frac, k_t in [(0.15, 0), (0.50, 1), (0.85, 2)]:
                            xt = x_start + L_span * frac
                            self.ax_flex.text(xt, -0.06, f"{tramo['text_top'][k_t]:.1f}", transform=self.ax_flex.get_xaxis_transform(), ha="center", va="top", fontsize=7.5, color="darkred", clip_on=False)
                            self.ax_flex.text(xt, -0.11, f"{tramo['text_bot'][k_t]:.1f}", transform=self.ax_flex.get_xaxis_transform(), ha="center", va="top", fontsize=7.5, color="darkblue", clip_on=False)

            # Resaltar en rojo brillante las zonas con déficit (|Mu| > φMn)
            neg_cap = [-m for m in cap_neg]
            neg_mu = [-m for m in verif["mu_neg_eval"]]
            self.ax_flex.fill_between(
                pts_x, neg_mu, neg_cap,
                where=[mu > cp + 0.05 for mu, cp in zip(verif["mu_neg_eval"], cap_neg)],
                color="#ff1744", alpha=0.45, label="Déficit φMn < Mu"
            )
            self.ax_flex.fill_between(
                pts_x, verif["mu_pos_eval"], cap_pos,
                where=[mu > cp + 0.05 for mu, cp in zip(verif["mu_pos_eval"], cap_pos)],
                color="#ff1744", alpha=0.45
            )
        else:
            self.txt_alertas.insert(tk.END, "⚠️ No hay envolventes de momento cargadas.\n")

        if usar_rampa_ld:
            self.ax_flex.plot(pts_x, [-m for m in cap_neg_br], color="darkred", linestyle=":", linewidth=1.0, alpha=0.45)
            self.ax_flex.plot(pts_x, cap_pos_br, color="darkblue", linestyle=":", linewidth=1.0, alpha=0.45)
            self.ax_flex.plot(pts_x, [-m for m in cap_neg], color="darkred", linewidth=2.4, label="φMn Desarrollado (-) [ld]")
            self.ax_flex.plot(pts_x, cap_pos, color="darkblue", linewidth=2.4, label="φMn Desarrollado (+) [ld]")
        else:
            self.ax_flex.step(pts_x, [-m for m in cap_neg], where="mid", color="darkred", linewidth=2.4, label="φMn Provisto (-)")
            self.ax_flex.step(pts_x, cap_pos, where="mid", color="darkblue", linewidth=2.4, label="φMn Provisto (+)")
        self.ax_flex.axhline(0, color="black", linewidth=1)
        self.ax_flex.set_ylabel("Momento Flector (kN·m)")
        self.ax_flex.set_xlabel("Longitud del Eje Constructivo (m)", labelpad=32)
        self.ax_flex.invert_yaxis()
        self.ax_flex.legend(loc="upper right", fontsize=7.5)
        self.ax_flex.grid(True, linestyle=":", alpha=0.6)
        self.canvas_flex.draw()

        # Reporte de verificación
        crit = verif["alertas_criticas"]
        norm = verif["alertas_norma"]
        geom = verif["advertencias_geom"]
        if not crit and not norm and self.envolventes_tramos:
            self.txt_alertas.config(bg="#e8f5e9", fg="#1b5e20")
            self.txt_alertas.insert(
                tk.END,
                f"✅ DISEÑO FLEXIÓN OK (ACI 318): φMn ≥ Mu en todo el eje (DCR máx = {verif['dcr_max']:.2f}), "
                f"ductilidad controlada por tracción, cuantías 18.6.3.1, relaciones 18.6.3.2 y traslapos 18.6.3.3 cumplidos.\n",
            )
        else:
            self.txt_alertas.config(bg="#ffebee" if crit else "#fff8e1", fg="#b71c1c" if crit else "#e65100")
            for a in crit[:5]:
                self.txt_alertas.insert(tk.END, a + "\n")
            for a in norm[:5]:
                self.txt_alertas.insert(tk.END, a + "\n")
        for g in geom[:3]:
            self.txt_alertas.insert(tk.END, g + "\n")

    # ================= TORSIÓN Y ACERO DE PIEL (NUEVA PESTAÑA) =================

    def _modo_torsion_actual(self):
        return "compatibilidad" if self.cmb_modo_torsion.current() == 1 else "equilibrio"

    def _dist_torsion_actual(self):
        return "tercios" if self.cmb_dist_torsion.current() == 1 else "perimetro"

    def actualizar_verificacion_torsion(self, auto_piel=False):
        """Evalúa torsión (ACI 318 Cap. 22.7) y acero de piel (Sec. 9.7.2.3) en cada tramo de viga."""
        if not self.vigas_graficas:
            return
        try:
            rec_mm = float(self.ent_rec.get()) * 10.0
        except Exception:
            rec_mm = 40.0

        modo_t = self._modo_torsion_actual()
        modo_d = self._dist_torsion_actual()
        self.datos_torsion = []

        for idx, v in enumerate(self.vigas_graficas):
            b_mm = float(v.get("B", 0.30)) * 1000.0
            h_mm = float(v.get("H", 0.45)) * 1000.0
            fc = float(v.get("fc", 21.0))
            fy = float(v.get("fy", 420.0))
            x1v = float(v.get("x1", v.get("x_ini", 0.0)))
            x2v = float(v.get("x2", x1v + float(v.get("L", 0.0))))

            Tu_etabs = 0.0
            Vu_max = 0.0
            Nu_min = 0.0
            if self.envolventes_tramos and idx < len(self.envolventes_tramos):
                tr = self.envolventes_tramos[idx]
                Tu_etabs = max((abs(float(x)) for x in tr.get("t_abs", [])), default=0.0)
                Vu_max = max(
                    max((abs(float(x)) for x in tr.get("v_pos", [])), default=0.0),
                    max((abs(float(x)) for x in tr.get("v_neg", [])), default=0.0),
                )
                Nu_min = float(tr.get("nu_min", 0.0))

            pref = self.piel_por_tramo.get(idx, {})
            Tu_use = float(pref["Tu_override"]) if pref.get("Tu_override") is not None else Tu_etabs

            # Espaciamiento de estribo de referencia de este tramo (para chequeo db_min 9.7.5.2)
            zonas_tr = [z for z in self.datos_cortante if z.get("viga_idx") == idx]
            s_est_ref_mm = max((float(z.get("s_col_cm", 15.0)) * 10.0 for z in zonas_tr), default=150.0)
            dest_ref = aci.DIAMETROS_DB.get(zonas_tr[0]["tipo_est"], 9.5) if zonas_tr else 9.5

            # Paso 1: calcular requerimientos
            res0 = aci.calcular_torsion_y_piel_aci318(
                Tu_kNm=Tu_use, Vu_kN=Vu_max, b_mm=b_mm, h_mm=h_mm, fc=fc, fy=fy, rec_mm=rec_mm,
                diam_est_mm=dest_ref, diam_long_mm=15.9, Nu_kN=Nu_min,
                modo_torsion=modo_t, modo_distribucion=modo_d, s_est_mm=s_est_ref_mm,
                filas_piel_prov=int(pref.get("filas_prov", 0)),
                tipo_piel_prov=str(pref.get("tipo_piel", "#4")),
            )

            if auto_piel or idx not in self.piel_por_tramo:
                filas_auto, tipo_auto = aci.autodisenar_piel_tramo(res0, b_mm, h_mm, rec_mm, dest_ref)
                g_izq_def = "90°" if (filas_auto > 0 and idx == 0) else "Ninguno"
                g_der_def = "90°" if (filas_auto > 0 and idx == len(self.vigas_graficas) - 1) else "Ninguno"
                self.piel_por_tramo[idx] = {
                    "filas_prov": filas_auto,
                    "tipo_piel": tipo_auto,
                    "Tu_override": pref.get("Tu_override"),
                    "gancho_izq": pref.get("gancho_izq", g_izq_def),
                    "gancho_der": pref.get("gancho_der", g_der_def),
                }

            pref_f = self.piel_por_tramo[idx]
            g_izq_m = str(pref_f.get("gancho_izq", "Ninguno"))
            g_der_m = str(pref_f.get("gancho_der", "Ninguno"))
            tipo_p_sel = str(pref_f.get("tipo_piel", "#4"))
            res = aci.calcular_torsion_y_piel_aci318(
                Tu_kNm=Tu_use, Vu_kN=Vu_max, b_mm=b_mm, h_mm=h_mm, fc=fc, fy=fy, rec_mm=rec_mm,
                diam_est_mm=dest_ref, diam_long_mm=15.9, Nu_kN=Nu_min,
                modo_torsion=modo_t, modo_distribucion=modo_d, s_est_mm=s_est_ref_mm,
                filas_piel_prov=int(pref_f.get("filas_prov", 0)),
                tipo_piel_prov=tipo_p_sel,
            )
            x1_ov = pref_f.get("x1_override")
            x2_ov = pref_f.get("x2_override")
            res["viga_idx"] = idx
            res["tramo_label"] = f"Viga {idx + 1}"
            res["b_mm"] = b_mm
            res["h_mm"] = h_mm
            res["x1_override"] = x1_ov
            res["x2_override"] = x2_ov
            res["x1"] = float(x1_ov) if x1_ov is not None else x1v
            res["x2"] = float(x2_ov) if x2_ov is not None else x2v
            res["Tu_etabs"] = Tu_etabs
            res["Tu_override"] = pref_f.get("Tu_override")
            res["gancho_izq"] = g_izq_m
            res["gancho_der"] = g_der_m
            res["g_izq_m"] = aci.longitud_gancho_piel_m(tipo_p_sel, g_izq_m)
            res["g_der_m"] = aci.longitud_gancho_piel_m(tipo_p_sel, g_der_m)
            res["etabs_Al_max"] = float(v.get("etabs_Al_max", 0.0))
            res["At_s_prov"] = 0.0
            res["est_tors_desc"] = "-"
            self.datos_torsion.append(res)

        self._sincronizar_at_prov_torsion()
        self.plotear_torsion()

    def _sincronizar_at_prov_torsion(self):
        """Sincroniza At/s provisto real desde los estribos cerrados del tramo (pestaña Cortante)."""
        for t in self.datos_torsion:
            v_idx = t.get("viga_idx", 0)
            zonas_tr = [z for z in self.datos_cortante if z.get("viga_idx") == v_idx]
            if zonas_tr:
                at_vals = []
                for z in zonas_tr:
                    te = str(z.get("tipo_est", "#3"))
                    area_e = aci.REBAR_DB.get(te, 71.0)
                    s_mm = max(float(z.get("s_col_cm", 15.0)) * 10.0, 20.0)
                    at_vals.append(area_e / s_mm)
                t["At_s_prov"] = min(at_vals)
                z_ctrl = min(zonas_tr, key=lambda z: aci.REBAR_DB.get(str(z.get("tipo_est", "#3")), 71.0) / max(float(z.get("s_col_cm", 15.0)), 2.0))
                t["est_tors_desc"] = f"{z_ctrl.get('tipo_est','#3')}@{float(z_ctrl.get('s_col_cm',15.0)):.1f}cm"
            else:
                t["At_s_prov"] = 0.0
                t["est_tors_desc"] = "-"
        self.refresh_tree_torsion()

    def refresh_tree_torsion(self):
        if not hasattr(self, "tree_tors"):
            return
        for item in self.tree_tors.get_children():
            self.tree_tors.delete(item)
        motivos_all = []
        for i, t in enumerate(self.datos_torsion):
            tag = "falla" if t["estado"] == "FALLA" else ("ok" if t["estado"] == "OK" else "noreq")
            gi_s = t.get("gancho_izq", "Ninguno")
            gd_s = t.get("gancho_der", "Ninguno")
            g_disp = f"{'-' if gi_s == 'Ninguno' else gi_s} / {'-' if gd_s == 'Ninguno' else gd_s}" if t["filas_prov"] > 0 else "-"
            at_prov = float(t.get("At_s_prov", 0.0))
            at_prov_txt = f"{at_prov:.3f} ({t.get('est_tors_desc','-')})" if at_prov > 0 else "-"
            self.tree_tors.insert(
                "", tk.END, iid=str(i),
                values=(
                    t["tramo_label"],
                    f"{t['b_mm']/10:.0f}x{t['h_mm']/10:.0f}",
                    f"{t['Tu']:.2f}",
                    f"{t['phi_Tth']:.2f}",
                    f"{t['phi_Tcr']:.2f}",
                    "SÍ" if t["requiere_torsion"] else "NO",
                    f"{t['At_s_req']:.3f}",
                    at_prov_txt,
                    f"{t['Al_req']:.0f}",
                    f"{t['Al_top']:.0f}",
                    f"{t['Al_lat_total']:.0f}",
                    "SÍ" if t["requiere_piel_peralte"] else "NO",
                    f"{t['filas_prov']} (2x{t['filas_prov']})",
                    t["tipo_piel"] if t["filas_prov"] > 0 else "-",
                    g_disp,
                    f"{t['As_lat_prov']:.0f}",
                    t["estado"],
                ),
                tags=(tag,),
            )
            if t.get("motivos"):
                motivos_all.append(f"{t['tramo_label']}: " + "; ".join(t["motivos"]))
        self.tree_tors.tag_configure("falla", background="#ffcccc")
        self.tree_tors.tag_configure("ok", background="#e6ffe6")
        self.tree_tors.tag_configure("noreq", background="#f5f5f5")
        extra = ("⚠️ ALERTAS TORSIÓN/PIEL: " + " | ".join(motivos_all)) if motivos_all else "✅ Todos los tramos cumplen torsión y acero de piel (ACI 318)."
        self._escribir_notas_torsion(extra)

    def on_tree_torsion_select(self, event):
        sel = self.tree_tors.selection()
        if not sel:
            return
        idx = int(sel[0])
        if not (0 <= idx < len(self.datos_torsion)):
            return
        t = self.datos_torsion[idx]
        self.ent_t_tu.delete(0, tk.END)
        if t.get("Tu_override") is not None:
            self.ent_t_tu.insert(0, f"{float(t['Tu_override']):.2f}")
        self.spn_t_filas.delete(0, tk.END)
        self.spn_t_filas.insert(0, str(t["filas_prov"]))
        self.cmb_t_tipo.set(t["tipo_piel"])
        if hasattr(self, "cmb_t_gizq"):
            self.cmb_t_gizq.set(t.get("gancho_izq", "Ninguno"))
        if hasattr(self, "cmb_t_gder"):
            self.cmb_t_gder.set(t.get("gancho_der", "Ninguno"))
        if hasattr(self, "ent_t_x1"):
            self.ent_t_x1.delete(0, tk.END)
            self.ent_t_x1.insert(0, f"{float(t.get('x1', 0.0)):.2f}")
        if hasattr(self, "ent_t_x2"):
            self.ent_t_x2.delete(0, tk.END)
            self.ent_t_x2.insert(0, f"{float(t.get('x2', 0.0)):.2f}")

        zonas_tr = [z for z in self.datos_cortante if z.get("viga_idx") == idx]
        if zonas_tr and hasattr(self, "cmb_t_est_tipo") and hasattr(self, "ent_t_est_s"):
            z_ctrl = min(zonas_tr, key=lambda z: aci.REBAR_DB.get(str(z.get("tipo_est", "#3")), 71.0) / max(float(z.get("s_col_cm", 15.0)), 2.0))
            self.cmb_t_est_tipo.set(z_ctrl.get("tipo_est", "#3"))
            self.ent_t_est_s.delete(0, tk.END)
            self.ent_t_est_s.insert(0, f"{float(z_ctrl.get('s_col_cm', 10.0)):.1f}")
        if hasattr(self, "lbl_t_at_info"):
            self.lbl_t_at_info.config(
                text=f"At/s req={t['At_s_req']:.3f} vs prov={t.get('At_s_prov', 0.0):.3f} mm²/mm | Al_lat={t['Al_lat_total']:.0f} vs As_lat={t['As_lat_prov']:.0f} mm²"
            )

    def actualizar_tramo_torsion(self):
        sel = self.tree_tors.selection()
        if not sel:
            return messagebox.showinfo("Aviso", "Selecciona primero un tramo en la tabla de torsión.")
        idx = int(sel[0])
        try:
            tu_str = self.ent_t_tu.get().strip()
            tu_ov = float(tu_str) if tu_str != "" else None
            filas = max(0, int(self.spn_t_filas.get()))
            tipo = self.cmb_t_tipo.get()
            g_izq = self.cmb_t_gizq.get() if hasattr(self, "cmb_t_gizq") else "Ninguno"
            g_der = self.cmb_t_gder.get() if hasattr(self, "cmb_t_gder") else "Ninguno"
            x1_ov, x2_ov = None, None
            if hasattr(self, "ent_t_x1") and hasattr(self, "ent_t_x2"):
                s1, s2 = self.ent_t_x1.get().strip(), self.ent_t_x2.get().strip()
                if s1 != "" and s2 != "":
                    xv1, xv2 = round(float(s1), 2), round(float(s2), 2)
                    if xv2 > xv1 + 0.10:
                        x1_ov, x2_ov = xv1, xv2
            self.piel_por_tramo[idx] = {
                "filas_prov": filas,
                "tipo_piel": tipo,
                "Tu_override": tu_ov,
                "gancho_izq": g_izq,
                "gancho_der": g_der,
                "x1_override": x1_ov,
                "x2_override": x2_ov,
            }
            self.recalcular_todo_en_vivo(auto_piel=False, preservar_cortante=True, refrescar_cortes=bool(self.cortes))
            if str(idx) in self.tree_tors.get_children():
                self.tree_tors.selection_set(str(idx))
                self.on_tree_torsion_select(None)
        except ValueError:
            messagebox.showwarning("Error", "Valores numéricos inválidos en edición de torsión/piel.")

    def aplicar_estribo_torsion_tramo(self):
        """Permite modificar directamente calibre y separación de estribos cerrados por torsión en el tramo."""
        sel = self.tree_tors.selection()
        if not sel:
            return messagebox.showinfo("Aviso", "Selecciona primero un tramo en la tabla de torsión.")
        idx = int(sel[0])
        try:
            tipo_est = self.cmb_t_est_tipo.get()
            s_cm = float(self.ent_t_est_s.get())
            if s_cm < 4.0 or s_cm > 60.0:
                return messagebox.showwarning("Error", "La separación s debe estar entre 4 y 60 cm.")
        except ValueError:
            return messagebox.showwarning("Error", "Separación s inválida.")

        actualizadas = 0
        for z in self.datos_cortante:
            if z.get("viga_idx") == idx:
                z["tipo_est"] = tipo_est
                z["s_col_cm"] = s_cm
                self.cortante_usuario[z["nombre"]] = {
                    "ramas": int(z.get("ramas", 2)),
                    "tipo_est": tipo_est,
                    "s_col_cm": s_cm,
                }
                actualizadas += 1

        if actualizadas == 0:
            return messagebox.showinfo("Aviso", "No hay zonas de cortante activas en este tramo.")

        self.recalcular_todo_en_vivo(auto_piel=False, preservar_cortante=True, refrescar_cortes=bool(self.cortes))
        if str(idx) in self.tree_tors.get_children():
            self.tree_tors.selection_set(str(idx))
            self.on_tree_torsion_select(None)

    def autodisenar_piel_todos(self):
        if not self.vigas_graficas:
            return
        self.recalcular_todo_en_vivo(auto_piel=True, preservar_cortante=True, refrescar_cortes=bool(self.cortes))
        messagebox.showinfo("Acero de Piel", "Acero lateral/de piel actualizado automáticamente según ACI 318 Sec. 9.7.2.3 y 9.7.5.")

    def plotear_torsion(self):
        if not hasattr(self, "ax_tors"):
            return
        self.ax_tors.clear()
        self.ax_tors.set_title("Envolvente de Torsión |Tu(x)| vs Umbral φTth y Agrietamiento φTcr (ACI 318 Cap. 22.7)", fontweight="bold", fontsize=9.5, pad=18)

        for col in self.columnas_graficas:
            xc = float(col.get("x", 0.0))
            w = max(float(col.get("w", 0.30)), 0.15)
            es_viga = col.get("tipo") == "Viga"
            c_fill = "#26a69a" if es_viga else "#78909c"
            c_edge = "#00695c" if es_viga else "#37474f"
            self.ax_tors.axvspan(xc - w / 2.0, xc + w / 2.0, facecolor=c_fill, alpha=0.30, hatch="xx" if es_viga else "//", edgecolor=c_edge)
            self.ax_tors.text(
                xc, 1.01, f"{'Viga' if es_viga else 'Col'} {col.get('dim_str','')}",
                transform=self.ax_tors.get_xaxis_transform(), ha="center", va="bottom",
                fontsize=6.8, fontweight="bold", color=c_edge, clip_on=False,
            )

        max_y = 5.0
        for idx, t in enumerate(self.datos_torsion):
            x1, x2 = t["x1"], t["x2"]
            phi_tth = t["phi_Tth"]
            phi_tcr = t["phi_Tcr"]
            max_y = max(max_y, t["Tu"] * 1.25, phi_tcr * 1.15)

            # Línea de umbral φTth y agrietamiento φTcr del tramo
            self.ax_tors.hlines(phi_tth, x1, x2, colors="#ef6c00", linestyles="--", linewidth=1.6, label="φ·Tth (Umbral 22.7.4.1)" if idx == 0 else "")
            self.ax_tors.hlines(phi_tcr, x1, x2, colors="#6a1b9a", linestyles=":", linewidth=1.4, label="φ·Tcr (Agrietamiento 22.7.5.1)" if idx == 0 else "")

            # Envolvente real Tu(x) o valor manual
            if t.get("Tu_override") is not None:
                self.ax_tors.hlines(t["Tu"], x1, x2, colors="#d32f2f", linewidth=2.2, label="|Tu| Diseño (Manual)" if idx == 0 else "")
                self.ax_tors.fill_between([x1, x2], [t["Tu"], t["Tu"]], 0, color="#d32f2f", alpha=0.14)
            elif self.envolventes_tramos and idx < len(self.envolventes_tramos):
                tr = self.envolventes_tramos[idx]
                xs_t = tr.get("x", [])
                ta = tr.get("t_abs", [])
                if xs_t and ta:
                    self.ax_tors.plot(xs_t, ta, color="#1565c0", linewidth=1.8, label="|Tu(x)| ETABS" if idx == 0 else "")
                    self.ax_tors.fill_between(xs_t, ta, 0, color="#1565c0", alpha=0.15)

        self.ax_tors.set_ylim(0, max_y)
        self.ax_tors.set_ylabel("Torsor |Tu| (kN·m)")
        self.ax_tors.set_xlabel("Coordenada del Eje Constructivo (m)")
        self.ax_tors.legend(loc="upper right", fontsize=7.5)
        self.ax_tors.grid(True, linestyle=":", alpha=0.6)
        self.fig_torsion.tight_layout()
        self.canvas_torsion.draw()

    # ================= CORTANTE POR CAPACIDAD (ACI 318 Sec. 18.6.4, 18.6.5, 22.5) =================

    def obtener_as_en_x(self, x):
        ac = aci.obtener_acero_efectivo_en_x(x, self.barras)
        return ac["As_sup"], ac["As_inf"], ac["d_sup_max"], ac["d_inf_max"]

    def calcular_shear_zone(self, zona_info):
        """Delega en el motor normativo ACI 318-19/25."""
        return aci.calcular_zona_cortante_aci318(zona_info)

    def autodisenar_flejes(self):
        if not self.datos_cortante:
            return messagebox.showwarning("Aviso", "Primero extrae o carga un eje y analiza el cortante.")
        try:
            s_min_cm = float(self.ent_smin.get())
        except ValueError:
            return messagebox.showwarning("Error", "S.mín inválido.")

        est_cmin = self.preferencias_detallado.get("est_calibre_min", "#3")
        est_cmax = self.preferencias_detallado.get("est_calibre_max", "#5")
        sin_solucion = []
        for z in self.datos_cortante:
            aci.autodisenar_una_zona_cortante(z, s_min_cm=s_min_cm, cal_min=est_cmin, cal_max=est_cmax)
            self.cortante_usuario[z["nombre"]] = {
                "ramas": z["ramas"], "tipo_est": z["tipo_est"], "s_col_cm": z["s_col_cm"]
            }
            if z["estado"] != "OK":
                sin_solucion.append(f"{z['nombre']} ({z['estado']})")

        self.refresh_tree_cortante()
        self.plotear_cortante()
        self.actualizar_grafica()
        if self.cortes:
            self.generar_cortes(silencioso=True)
        self.actualizar_semaforo_global()

        if sin_solucion:
            messagebox.showwarning("Auto-diseño Estribos", "Zonas que aún requieren revisión (posible ampliación de sección):\n" + "\n".join(sin_solucion))
        else:
            messagebox.showinfo("Auto-diseño Estribos", "Todas las zonas de cortante cumplen ACI 318.")

    def actualizar_verificacion_cortante(self, preservar_usuario=True, auto_disenar_estribos=False):
        if not self.vigas_graficas:
            return
        try:
            rec_mm = float(self.ent_rec.get()) * 10.0
        except ValueError:
            rec_mm = 40.0
        try:
            s_min_cm = float(self.ent_smin.get())
        except Exception:
            s_min_cm = 7.5

        if preservar_usuario and self.datos_cortante:
            for z in self.datos_cortante:
                self.cortante_usuario[z["nombre"]] = {
                    "ramas": z["ramas"], "tipo_est": z["tipo_est"], "s_col_cm": z["s_col_cm"]
                }

        self.datos_cortante = []
        overlaps = [(tr["x1"], tr["x2"]) for tr in aci.detectar_traslapos_continuos(self.barras)]
        sin_vc_conf = bool(self.chk_sin_vc_conf.get())
        usar_phi_060 = bool(self.chk_phi_060.get())
        tors_map = {t["viga_idx"]: t for t in self.datos_torsion}

        for idx, v in enumerate(self.vigas_graficas):
            b_mm = float(v.get("B", 0.30)) * 1000.0
            h_mm = float(v.get("H", 0.45)) * 1000.0
            fc = float(v.get("fc", 21.0))
            fy = float(v.get("fy", 420.0))
            Ln = float(v["L"]) - (float(v.get("w_izq", 0.0)) / 2.0 + float(v.get("w_der", 0.0)) / 2.0)
            if Ln <= 0.05:
                continue

            x_face_izq = float(v["x_ini"]) + float(v.get("w_izq", 0.0)) / 2.0
            x_face_der = float(v["x_ini"]) + float(v["L"]) - float(v.get("w_der", 0.0)) / 2.0

            # Acero real en caras de apoyo para Mpr (ACI 318 Sec. 18.6.5.1: 1.25*fy, phi=1.0)
            ac_i = aci.obtener_acero_efectivo_en_x(x_face_izq + 0.01, self.barras)
            ac_d = aci.obtener_acero_efectivo_en_x(x_face_der - 0.01, self.barras)

            Mpr1_neg = aci.calcular_capacidad_flexion_detallada(ac_i["As_sup"], ac_i["As_inf"], b_mm, h_mm, ac_i["d_sup_max"], ac_i["d_inf_max"], fc, fy, rec_mm, es_probable=True)["Mn"]
            Mpr1_pos = aci.calcular_capacidad_flexion_detallada(ac_i["As_inf"], ac_i["As_sup"], b_mm, h_mm, ac_i["d_inf_max"], ac_i["d_sup_max"], fc, fy, rec_mm, es_probable=True)["Mn"]
            Mpr2_neg = aci.calcular_capacidad_flexion_detallada(ac_d["As_sup"], ac_d["As_inf"], b_mm, h_mm, ac_d["d_sup_max"], ac_d["d_inf_max"], fc, fy, rec_mm, es_probable=True)["Mn"]
            Mpr2_pos = aci.calcular_capacidad_flexion_detallada(ac_d["As_inf"], ac_d["As_sup"], b_mm, h_mm, ac_d["d_inf_max"], ac_d["d_sup_max"], fc, fy, rec_mm, es_probable=True)["Mn"]

            Vp1 = (Mpr1_neg + Mpr2_pos) / Ln
            Vp2 = (Mpr2_neg + Mpr1_pos) / Ln
            Vp_max = max(abs(Vp1), abs(Vp2))

            tramo_x, v_diseno_x, v_env_x = [], [], []
            Pu_comp_tramo, Nu_min_tramo = 0.0, 0.0

            if self.envolventes_tramos and idx < len(self.envolventes_tramos):
                tramo = self.envolventes_tramos[idx]
                Pu_comp_tramo = float(tramo.get("pu_comp", tramo.get("pu", 0.0)))
                Nu_min_tramo = float(tramo.get("nu_min", 0.0))
                tramo_x = tramo.get("x", [])
                for i, px in enumerate(tramo_x):
                    vg = float(tramo["v_grav"][i])
                    vu_env = max(abs(float(tramo["v_pos"][i])), abs(float(tramo["v_neg"][i])))
                    ve_1 = abs(vg + Vp1)
                    ve_2 = abs(vg - Vp2)
                    ve_max_x = max(ve_1, ve_2)
                    v_env_x.append(vu_env)
                    v_diseno_x.append(max(ve_max_x, vu_env))
                self.envolventes_tramos[idx]["v_diseno_x"] = v_diseno_x

            # Zonificación dinámica: Conf_Izq (2h), Conf_Der (2h), Conf_Traslapo (empalmes), Centro
            L_conf = min(2.0 * (h_mm / 1000.0), Ln / 2.0)
            pts = [x_face_izq, x_face_der, x_face_izq + L_conf, x_face_der - L_conf]
            for ox1, ox2 in overlaps:
                pts.extend([ox1, ox2])
            pts = sorted(list(set([round(p, 4) for p in pts if x_face_izq - 1e-3 <= p <= x_face_der + 1e-3])))

            zonas_tramo = []
            for p1, p2 in zip(pts[:-1], pts[1:]):
                if p2 - p1 < 0.02:
                    continue
                pm = 0.5 * (p1 + p2)
                if pm <= x_face_izq + L_conf + 1e-4:
                    name = "Conf_Izq"
                elif pm >= x_face_der - L_conf - 1e-4:
                    name = "Conf_Der"
                else:
                    name = "Centro"
                    for ox1, ox2 in overlaps:
                        if ox1 <= pm <= ox2:
                            name = "Conf_Traslapo"
                            break
                if zonas_tramo and zonas_tramo[-1]["name"] == name:
                    zonas_tramo[-1]["x2"] = p2
                else:
                    zonas_tramo.append({"name": name, "x1": p1, "x2": p2})

            t_info = tors_map.get(idx, {})
            At_s_tramo = float(t_info.get("At_s_req", 0.0)) if t_info.get("requiere_torsion") else 0.0
            ph_tramo = float(t_info.get("ph", 2.0 * (b_mm + h_mm - 4.0 * rec_mm)))
            falla_vt_tramo = bool(t_info.get("falla_aplastamiento", False))

            zonas_calc_tramo = []
            for z_info in zonas_tramo:
                z_name = z_info["name"]
                z_x1, z_x2 = z_info["x1"], z_info["x2"]
                nombre_full = f"V{idx + 1} - {z_name}"

                V_diseno_zona = 0.0
                Vu_env_zona = 0.0
                if tramo_x and v_diseno_x:
                    for px, vdx, vex in zip(tramo_x, v_diseno_x, v_env_x):
                        if z_x1 - 1e-3 <= px <= z_x2 + 1e-3:
                            V_diseno_zona = max(V_diseno_zona, vdx)
                            Vu_env_zona = max(Vu_env_zona, vex)

                # Diámetros mínimo y máximo reales en la zona (para 6*db en ACI 18.6.4.4(b) y d real)
                ac_z = aci.obtener_acero_efectivo_en_x(0.5 * (z_x1 + z_x2), self.barras)
                db_long_min = min(ac_z["d_sup_min"], ac_z["d_inf_min"])
                db_long_max = max(ac_z["d_sup_max"], ac_z["d_inf_max"])

                # Vp correspondiente a la zona (Vp1 en Conf_Izq, Vp2 en Conf_Der, max en general)
                vp_zona = Vp1 if z_name == "Conf_Izq" else (Vp2 if z_name == "Conf_Der" else Vp_max)

                usr = self.cortante_usuario.get(nombre_full) if preservar_usuario else None
                if usr is None and preservar_usuario and ("Conf" in z_name or "Traslapo" in z_name):
                    usr = self.cortante_usuario.get(f"V{idx + 1} - Conf+Traslapo")
                ramas_ini = usr["ramas"] if usr else 2
                tipo_ini = usr["tipo_est"] if usr else "#3"
                s_ini = usr["s_col_cm"] if usr else (8.0 if "Conf" in z_name else 15.0)

                z_dict = {
                    "viga_idx": idx,
                    "nombre": nombre_full,
                    "x1": z_x1, "x2": z_x2,
                    "b_w": b_mm, "h": h_mm, "rec_mm": rec_mm,
                    "fc": fc, "fy": fy,
                    "Vu_analisis": V_diseno_zona,
                    "Vu_env": Vu_env_zona,
                    "Vp": max(abs(vp_zona), Vp_max),
                    "Pu_comp": Pu_comp_tramo,
                    "Nu_min": Nu_min_tramo,
                    "db_long_min": db_long_min,
                    "db_long_max": db_long_max,
                    "At_s_req": At_s_tramo,
                    "ph_mm": ph_tramo,
                    "falla_aplastamiento_vt": falla_vt_tramo,
                    "ramas": ramas_ini,
                    "tipo_est": tipo_ini,
                    "s_col_cm": s_ini,
                    "sin_vc_conf": sin_vc_conf,
                    "usar_phi_sismico_060": usar_phi_060,
                }
                if auto_disenar_estribos and not usr:
                    z_dict = aci.autodisenar_una_zona_cortante(
                        z_dict,
                        s_min_cm=s_min_cm,
                        cal_min=self.preferencias_detallado.get("est_calibre_min", "#3"),
                        cal_max=self.preferencias_detallado.get("est_calibre_max", "#5"),
                    )
                else:
                    z_dict = self.calcular_shear_zone(z_dict)
                zonas_calc_tramo.append(z_dict)

            # Unificar zonas contiguas cuando un traslapo queda pegado a zona 2h con igual/casi igual separación
            zonas_unif = aci.unificar_zonas_estribos_para_despiece(zonas_calc_tramo, gap_max_m=0.35, tol_s_cm=1.0)
            for zu in zonas_unif:
                zu["Vu_analisis"] = max(float(zu.get("Vu_analisis", 0.0)), float(zu.get("V_diseno", 0.0)))
                self.datos_cortante.append(self.calcular_shear_zone(zu))

        self.refresh_tree_cortante()
        self.plotear_cortante()

    def refresh_tree_cortante(self):
        for item in self.tree_cort.get_children():
            self.tree_cort.delete(item)
        for i, z in enumerate(self.datos_cortante):
            tag = "ok" if z["estado"] == "OK" else "falla"
            self.tree_cort.insert(
                "", tk.END, iid=str(i),
                values=(
                    f"Viga {z['viga_idx'] + 1}",
                    z["nombre"].split(" - ")[1],
                    f"{z['x1']:.2f}",
                    f"{z['x2']:.2f}",
                    f"{z['V_diseno']:.1f}",
                    f"{z.get('Vu_env', z['V_diseno']):.1f}",
                    f"{z['phi']:.2f}",
                    f"{z['Vc']:.1f}",
                    f"{z['Vs_req']:.1f}",
                    f"{z.get('At_s_req', 0.0):.3f}",
                    z["ramas"],
                    z["tipo_est"],
                    f"{z['s_req_cm']:.1f}",
                    f"{z['s_col_cm']:.1f}",
                    z["estado"],
                ),
                tags=(tag,),
            )
        self.tree_cort.tag_configure("falla", background="#ffcccc")
        self.tree_cort.tag_configure("ok", background="#e6ffe6")

    def _cargar_zona_cortante_en_editor(self, idx):
        z = self.datos_cortante[idx]
        self.spn_c_ramas.delete(0, tk.END)
        self.spn_c_ramas.insert(0, str(z["ramas"]))
        self.cmb_c_tipo.set(z["tipo_est"])
        self.ent_c_s.delete(0, tk.END)
        self.ent_c_s.insert(0, f"{float(z['s_col_cm']):.1f}")
        self.lbl_info_zona_c.config(
            text=f"{z['nombre']} | s_norma={z.get('s_norma_cm', 0):.1f}cm | Vs_max={z.get('Vs_max', 0):.0f}kN | φVn={z.get('phi_Vn', 0):.1f}kN"
        )

    def on_tree_cortante_select(self, event):
        sel = self.tree_cort.selection()
        if not sel:
            return
        idx = int(sel[0])
        if 0 <= idx < len(self.datos_cortante):
            self._cargar_zona_cortante_en_editor(idx)

    def on_cortante_pick(self, event):
        artist = getattr(event, "artist", None)
        if artist is None:
            return
        idx = None
        try:
            gid = artist.get_gid()
            if gid is not None and str(gid).isdigit():
                idx = int(gid)
        except Exception:
            pass
        if idx is None or not (0 <= idx < len(self.datos_cortante)):
            return
        iid = str(idx)
        if iid in self.tree_cort.get_children():
            self.tree_cort.selection_set(iid)
            self.tree_cort.focus(iid)
            self.tree_cort.see(iid)
        self._cargar_zona_cortante_en_editor(idx)

    def actualizar_zona_cortante(self):
        sel = self.tree_cort.selection()
        if not sel:
            return
        idx = int(sel[0])
        try:
            ramas = int(self.spn_c_ramas.get())
            tipo = self.cmb_c_tipo.get()
            s_col = float(self.ent_c_s.get())
            if s_col <= 0:
                return messagebox.showwarning("Error", "La separación debe ser > 0.")

            z = self.datos_cortante[idx]
            z["ramas"] = ramas
            z["tipo_est"] = tipo
            z["s_col_cm"] = s_col
            self.cortante_usuario[z["nombre"]] = {"ramas": ramas, "tipo_est": tipo, "s_col_cm": s_col}
            self.datos_cortante[idx] = self.calcular_shear_zone(z)
            self.refresh_tree_cortante()
            self._cargar_zona_cortante_en_editor(idx)
            self.plotear_cortante()
            self.actualizar_grafica()
            if self.cortes:
                self.generar_cortes(silencioso=True)
            self.actualizar_semaforo_global()
        except ValueError:
            messagebox.showwarning("Error", "Datos de edición inválidos.")

    def plotear_cortante(self):
        self.ax_v2.clear()
        self._cort_artists = []
        self.ax_v2.set_title("Cortante de Diseño (Ve Capacidad / Vu) vs φVn Provisto (clic en zona para editar)", fontweight="bold", fontsize=9.5)

        for idx, z in enumerate(self.datos_cortante):
            if "Traslapo" in z["nombre"]:
                color = "#ffe0b2"
            elif "Conf" in z["nombre"]:
                color = "#ffd9b3"
            else:
                color = "#e8f5e9"
            if z["estado"] != "OK":
                color = "#ffcdd2"
            poly = self.ax_v2.axvspan(z["x1"], z["x2"], facecolor=color, alpha=0.45, edgecolor="#bbbbbb", linewidth=0.5, picker=True)
            poly.set_gid(str(idx))
            self._cort_artists.append(poly)

        for col in self.columnas_graficas:
            xc = float(col.get("x", 0.0))
            w = max(float(col.get("w", 0.30)), 0.15)
            es_viga = col.get("tipo") == "Viga"
            c_fill = "#26a69a" if es_viga else "#666666"
            c_edge = "#00695c" if es_viga else "#37474f"
            self.ax_v2.axvspan(xc - w / 2.0, xc + w / 2.0, facecolor=c_fill, alpha=0.40, hatch="xx" if es_viga else "//", edgecolor=c_edge)
            self.ax_v2.text(
                xc, 1.01, f"{'Viga' if es_viga else 'Col'} {col.get('dim_str','')}",
                transform=self.ax_v2.get_xaxis_transform(), ha="center", va="bottom",
                fontsize=6.8, fontweight="bold", color=c_edge, clip_on=False,
            )

        pts_x = [i * (self.longitud_eje_real / 400.0) for i in range(401)]
        cap_vn = []
        for x in pts_x:
            v_cap = 0.0
            for z in self.datos_cortante:
                if z["x1"] <= x <= z["x2"]:
                    v_cap = z["phi_Vn"]
                    break
            cap_vn.append(v_cap)

        max_v = max(cap_vn, default=50.0)
        for idx, tramo in enumerate(self.envolventes_tramos or []):
            if "v_diseno_x" in tramo and tramo.get("x"):
                v_env = tramo["v_diseno_x"]
                max_v = max(max_v, max(v_env, default=0.0))
                self.ax_v2.plot(tramo["x"], v_env, color="#6a1b9a", linewidth=1.6, label="V_diseño (Ve DES)" if idx == 0 else "")
                self.ax_v2.fill_between(tramo["x"], v_env, 0, color="#6a1b9a", alpha=0.14)

        self.ax_v2.step(pts_x, cap_vn, where="mid", color="#2e7d32", linewidth=2.3, label="φVn Provisto (+)")
        self.ax_v2.step(pts_x, [-c for c in cap_vn], where="mid", color="#2e7d32", linewidth=2.3, label="φVn Provisto (-)")
        self.ax_v2.axhline(0, color="black", linewidth=1.2)
        self.ax_v2.set_ylabel("Fuerza Cortante (kN)")
        self.ax_v2.set_xlabel("Coordenada del Eje Constructivo (m)")
        self.ax_v2.set_ylim(-max_v * 1.25, max_v * 1.25)
        self.ax_v2.legend(loc="upper right", fontsize=7.5)
        self.ax_v2.grid(True, linestyle=":", alpha=0.6)
        self.fig_cortante.tight_layout()
        self.canvas_cortante.draw()

    # ================= CORTES DE SECCIÓN (CON ACERO DE PIEL) =================

    def generar_cortes(self, silencioso=False):
        if not self.barras or not self.vigas_graficas:
            if not silencioso:
                messagebox.showwarning("Aviso", "Genera primero el despiece.")
            return
        try:
            rec_mm = float(self.ent_rec.get()) * 10.0
        except ValueError:
            rec_mm = 40.0

        def idx_a_letras(idx):
            letras = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
            if idx < 26:
                return letras[idx]
            base, n = "", idx
            while True:
                base = letras[n % 26] + base
                n = n // 26 - 1
                if n < 0:
                    break
            return base

        def agrupar(firma):
            grupos = {}
            for rol, cant, tipo in firma:
                clave = (str(rol), str(tipo))
                grupos[clave] = grupos.get(clave, 0) + int(cant)
            # Continuo primero (esquinas de la sección), luego Bastón (estrictamente interiores)
            orden = sorted(
                grupos.items(),
                key=lambda kv: (0 if kv[0][0] == "Continuo" else 1, -aci.DIAMETROS_DB.get(kv[0][1], 15.9), -kv[1]),
            )
            return [{"rol": r, "cant": c, "tipo": t} for (r, t), c in orden]

        def piel_en(x):
            for t in self.datos_torsion:
                if float(t.get("x1", 0)) - 1e-3 <= x <= float(t.get("x2", 0)) + 1e-3:
                    return {"filas": int(t.get("filas_prov", 0)), "tipo": str(t.get("tipo_piel", "#4"))}
            return {"filas": 0, "tipo": "#4"}

        def firma_en(x):
            def firma_cara(cara):
                cont = [b for b in self.barras if b["cara"] == cara and b["rol"] == "Continuo" and float(b["x1"]) <= x <= float(b["x2"])]
                bast = [b for b in self.barras if b["cara"] == cara and b["rol"] == "Bastón" and float(b["x1"]) <= x <= float(b["x2"])]
                grp = {}
                for b in cont:
                    grp[str(b["tipo"])] = max(grp.get(str(b["tipo"]), 0), int(b["cant"]))
                cont_eff = [("Continuo", c, t) for t, c in grp.items()]
                bast_tup = [(b["rol"], int(b["cant"]), str(b["tipo"])) for b in bast]
                return tuple(sorted(cont_eff + bast_tup))

            sup = firma_cara("Superior")
            inf = firma_cara("Inferior")
            fleje = None
            for z in self.datos_cortante:
                if float(z["x1"]) <= x <= float(z["x2"]):
                    fleje = (str(z["tipo_est"]), int(z["ramas"]), float(z["s_col_cm"]))
                    break
            piel = piel_en(x)
            return sup, inf, fleje, (piel["filas"], piel["tipo"])

        puntos_str = self.ent_cortes_manuales.get().strip() if hasattr(self, "ent_cortes_manuales") else ""
        puntos_manuales = []
        if puntos_str:
            for token in puntos_str.replace(";", ",").split(","):
                token = token.strip()
                if not token:
                    continue
                try:
                    xv = round(float(token), 3)
                    if -0.1 <= xv <= round(self.longitud_eje_real, 3) + 0.1:
                        puntos_manuales.append(xv)
                except ValueError:
                    pass
            puntos_manuales = sorted(list(set(puntos_manuales)))

        self.cortes = []
        if puntos_manuales:
            for idx, xm in enumerate(puntos_manuales):
                letra = idx_a_letras(idx)
                sup, inf, fleje, piel_t = firma_en(xm)
                v_ref = aci.obtener_viga_en_x(xm, self.vigas_graficas)
                estribo = {"tipo": fleje[0], "ramas": fleje[1], "s_cm": fleje[2]} if fleje else {"tipo": "#3", "ramas": 2, "s_cm": 15.0}
                self.cortes.append({
                    "x1": xm, "x2": xm, "x_mid": xm,
                    "b_mm": float(v_ref.get("B", 0.30)) * 1000.0,
                    "h_mm": float(v_ref.get("H", 0.45)) * 1000.0,
                    "rec_mm": rec_mm,
                    "sup": agrupar(sup),
                    "inf": agrupar(inf),
                    "piel": {"filas": piel_t[0], "tipo": piel_t[1]},
                    "estribo": estribo,
                    "nombre": f"{letra}-{letra}",
                    "manual": True,
                })
            info_txt = f"{len(self.cortes)} cortes manuales"
        else:
            # Cortes representativos automáticos (apoyo y centro de vanos donde cambia armado/estribos)
            bordes = set([0.0, round(self.longitud_eje_real, 4)])
            for b in self.barras:
                bordes.add(round(float(b["x1"]), 4))
                bordes.add(round(float(b["x2"]), 4))
            for z in self.datos_cortante:
                bordes.add(round(float(z["x1"]), 4))
                bordes.add(round(float(z["x2"]), 4))
            bordes = sorted(bordes)

            segmentos = []
            for x1, x2 in zip(bordes[:-1], bordes[1:]):
                if x2 - x1 < 0.15:
                    continue
                xm = 0.5 * (x1 + x2)
                # Omitir el interior de columnas
                en_col = any(c["x"] - c["w"] / 2.0 + 0.02 < xm < c["x"] + c["w"] / 2.0 - 0.02 for c in self.columnas_graficas if c.get("w", 0) > 0.05)
                if en_col:
                    continue
                f = firma_en(xm)
                if segmentos and segmentos[-1][2] == f:
                    segmentos[-1][1] = x2
                else:
                    segmentos.append([x1, x2, f])

            # Evitar cortes repetidos con firma idéntica (agrupar hasta 6 cortes más representativos)
            firmas_vistas = set()
            unicos = []
            for seg in segmentos:
                if seg[2] not in firmas_vistas:
                    firmas_vistas.add(seg[2])
                    unicos.append(seg)

            for idx, (x1, x2, (sup, inf, fleje, piel_t)) in enumerate(unicos[:8]):
                xm = round(0.5 * (x1 + x2), 3)
                letra = idx_a_letras(idx)
                v_ref = aci.obtener_viga_en_x(xm, self.vigas_graficas)
                estribo = {"tipo": fleje[0], "ramas": fleje[1], "s_cm": fleje[2]} if fleje else {"tipo": "#3", "ramas": 2, "s_cm": 15.0}
                self.cortes.append({
                    "x1": x1, "x2": x2, "x_mid": xm,
                    "b_mm": float(v_ref.get("B", 0.30)) * 1000.0,
                    "h_mm": float(v_ref.get("H", 0.45)) * 1000.0,
                    "rec_mm": rec_mm,
                    "sup": agrupar(sup),
                    "inf": agrupar(inf),
                    "piel": {"filas": piel_t[0], "tipo": piel_t[1]},
                    "estribo": estribo,
                    "nombre": f"{letra}-{letra}",
                    "manual": False,
                })
            info_txt = f"{len(self.cortes)} cortes típicos automáticos"

        self.dibujar_cortes_preview()
        self.lbl_info_cortes.config(text=info_txt)
        if not silencioso:
            self.actualizar_grafica()

    def dibujar_cortes_preview(self):
        self.fig_cortes.clear()
        if not self.cortes:
            self.fig_cortes.text(0.5, 0.5, "Sin cortes. Genera el despiece y pulsa 'Generar Cortes'.", ha="center")
            self.canvas_cortes.draw()
            return

        n = len(self.cortes)
        ncols = min(n, 4)
        nrows = math.ceil(n / ncols)
        axs = self.fig_cortes.subplots(nrows, ncols, squeeze=False, gridspec_kw={"wspace": 0.38, "hspace": 0.62})
        for i, corte in enumerate(self.cortes):
            self._dibujar_un_corte(axs[i // ncols][i % ncols], corte)
        for j in range(n, nrows * ncols):
            axs[j // ncols][j % ncols].axis("off")

        self.fig_cortes.subplots_adjust(left=0.04, right=0.96, top=0.88, bottom=0.04, wspace=0.38, hspace=0.58)
        self.canvas_cortes.draw()

    def _dibujar_un_corte(self, ax, corte):
        b = float(corte.get("b_mm", 300.0))
        h = float(corte.get("h_mm", 450.0))
        rec = float(corte.get("rec_mm", 40.0))
        est = corte.get("estribo", {}) or {}
        df = self.diametros_db.get(est.get("tipo", "#3"), 9.5)
        ramas = int(est.get("ramas", 2))
        nombre = str(corte.get("nombre", ""))

        ax.add_patch(plt.Rectangle((-b / 2.0, -h), b, h, fill=False, edgecolor="black", linewidth=1.5))
        inset = rec + df / 2.0
        ax.add_patch(plt.Rectangle((-b / 2.0 + inset, -h + inset), b - 2 * inset, h - 2 * inset, fill=False, edgecolor="#8e44ad", linewidth=1.2))

        # Ramas interiores (3, 4 o 6 ramas)
        if ramas == 3:
            ax.plot([0.0, 0.0], [-h + inset, -inset], color="#8e44ad", linewidth=1.0)
        elif ramas >= 4:
            n_int = ramas - 2
            for k in range(1, n_int + 1):
                xf = -b / 2.0 + inset + k * (b - 2 * inset) / (n_int + 1)
                ax.plot([xf, xf], [-h + inset, -inset], color="#8e44ad", linewidth=1.0)

        # Gancho 135° interior (hacia adentro del núcleo, 225°)
        hook_len = max(6.0 * df, 45.0)
        x0_h, y0_h = b / 2.0 - inset, -inset
        ang = math.radians(225)
        ax.plot([x0_h, x0_h + hook_len * math.cos(ang)], [y0_h, y0_h + hook_len * math.sin(ang)], color="#8e44ad", linewidth=1.2)

        def colocar(grupos, es_sup):
            bars_pos = aci.distribuir_barras_en_seccion(grupos, b, rec, df)
            if not bars_pos:
                return
            db_max = max(item["db_mm"] for item in bars_pos)
            col_cont = "#1565c0" if es_sup else "#2e7d32"
            col_bast_fc = "#90caf9" if es_sup else "#a5d6a7"
            col_bast_ec = "#0d47a1" if es_sup else "#1b5e20"

            for item in bars_pos:
                xb = float(item["x_mm"])
                capa_idx = int(item["capa"])
                db = float(item["db_mm"])
                es_bast = (item.get("rol") == "Bastón")
                dy_capa = capa_idx * (25.0 + db_max)
                y = -(rec + df + db_max / 2.0 + dy_capa) if es_sup else -(h - rec - df - db_max / 2.0 - dy_capa)
                if es_bast:
                    ax.add_patch(
                        plt.Circle(
                            (xb, y), db / 2.0,
                            facecolor=col_bast_fc, edgecolor=col_bast_ec, linewidth=1.2, clip_on=False, zorder=4
                        )
                    )
                else:
                    ax.add_patch(
                        plt.Circle((xb, y), db / 2.0, facecolor=col_cont, edgecolor=col_cont, linewidth=0.8, clip_on=False, zorder=5)
                    )

        colocar(corte.get("sup", []), True)
        colocar(corte.get("inf", []), False)

        # Acero lateral / de piel (si existe)
        piel = corte.get("piel", {}) or {}
        n_filas_p = int(piel.get("filas", 0))
        if n_filas_p > 0:
            tp = str(piel.get("tipo", "#4"))
            dbp = self.diametros_db.get(tp, 12.7)
            y_top_lim = -(rec + df + 12.0)
            y_bot_lim = -(h - rec - df - 12.0)
            x_izq_p = -b / 2.0 + inset + df / 2.0 + dbp / 2.0
            x_der_p = b / 2.0 - inset - df / 2.0 - dbp / 2.0
            for k in range(1, n_filas_p + 1):
                yp = y_top_lim + k * (y_bot_lim - y_top_lim) / (n_filas_p + 1)
                ax.add_patch(plt.Circle((x_izq_p, yp), dbp / 2.0, color="#6a1b9a", clip_on=False))
                ax.add_patch(plt.Circle((x_der_p, yp), dbp / 2.0, color="#6a1b9a", clip_on=False))

        sup_txt = "+".join(f"{g['cant']}{g['tipo']}" for g in corte.get("sup", [])) or "-"
        inf_txt = "+".join(f"{g['cant']}{g['tipo']}" for g in corte.get("inf", [])) or "-"
        piel_txt = f"\nPiel: 2x{n_filas_p}{piel.get('tipo','#4')}" if n_filas_p > 0 else ""
        etiqueta = (
            f"{nombre} (x={float(corte.get('x_mid', 0)):.2f}m | {b/10:.0f}x{h/10:.0f}cm)\n"
            f"Sup: {sup_txt} | Inf: {inf_txt}{piel_txt}\n"
            f"Est: {est.get('tipo','#3')}@{float(est.get('s_cm',15)):.1f}cm ({ramas}r)"
        )
        ax.set_title(etiqueta, fontsize=6.8, fontweight="bold")
        ax.set_aspect("equal")
        ax.set_xlim(-b * 0.72, b * 0.72)
        ax.set_ylim(-h * 1.15, h * 0.15)
        ax.axis("off")

    # ================= PERSISTENCIA JSON MULTI-VIGA (CORREGIDA Y COMPLETA) =================

    def _construir_entrada_json(self, nombre_asignado):
        """Construye un registro JSON completo, autocontenido y 100% compatible con recarga y AutoCAD."""
        try:
            rec_mm = float(self.ent_rec.get()) * 10.0
            L_com = float(self.ent_lcom.get())
            L_tras = float(self.ent_ltras.get())
            gancho = float(self.ent_gancho_auto.get())
        except Exception:
            rec_mm, L_com, L_tras, gancho = 40.0, 12.0, 0.70, 0.30

        # Garantizar que existan cortes antes de guardar
        if not self.cortes and self.barras:
            self.generar_cortes(silencioso=True)

        reg = self.ejes_extraidos.get(self.eje_key_activo, {})
        env_raw = reg.get("env_raw", self.envolventes_tramos)
        env_nsr = reg.get("env_nsr", self.envolventes_tramos)

        zonas_full = []
        for z in self.datos_cortante:
            zonas_full.append({
                "viga_idx": int(z.get("viga_idx", 0)),
                "nombre": str(z.get("nombre", "")),
                "x1": round(float(z.get("x1", 0.0)), 4),
                "x2": round(float(z.get("x2", 0.0)), 4),
                "b_w": float(z.get("b_w", 300.0)),
                "h": float(z.get("h", 450.0)),
                "d_mm": round(float(z.get("d_mm", 390.0)), 2),
                "fc": float(z.get("fc", 21.0)),
                "fy": float(z.get("fy", 420.0)),
                "V_diseno": round(float(z.get("V_diseno", 0.0)), 2),
                "Vu_env": round(float(z.get("Vu_env", 0.0)), 2),
                "Vp": round(float(z.get("Vp", 0.0)), 2),
                "Pu_comp": round(float(z.get("Pu_comp", 0.0)), 2),
                "phi": float(z.get("phi", 0.75)),
                "Vc": round(float(z.get("Vc", 0.0)), 2),
                "Vc_anulado": bool(z.get("Vc_anulado", False)),
                "Vs_req": round(float(z.get("Vs_req", 0.0)), 2),
                "Vs_max": round(float(z.get("Vs_max", 0.0)), 2),
                "At_s_req": round(float(z.get("At_s_req", 0.0)), 5),
                "ramas": int(z.get("ramas", 2)),
                "tipo_est": str(z.get("tipo_est", "#3")),
                "s_norma_cm": round(float(z.get("s_norma_cm", 15.0)), 2),
                "s_req_cm": round(float(z.get("s_req_cm", 10.0)), 2),
                "s_col_cm": round(float(z.get("s_col_cm", 10.0)), 2),
                "phi_Vn": round(float(z.get("phi_Vn", 0.0)), 2),
                "dcr": round(float(z.get("dcr", 0.0)), 3),
                "estado": str(z.get("estado", "OK")),
            })

        torsion_full = []
        for t in self.datos_torsion:
            torsion_full.append({
                "viga_idx": int(t.get("viga_idx", 0)),
                "x1": round(float(t.get("x1", 0.0)), 4),
                "x2": round(float(t.get("x2", 0.0)), 4),
                "x1_override": t.get("x1_override"),
                "x2_override": t.get("x2_override"),
                "Tu": round(float(t.get("Tu", 0.0)), 3),
                "Tu_diseno": round(float(t.get("Tu_diseno", 0.0)), 3),
                "Tu_override": t.get("Tu_override"),
                "phi_Tth": round(float(t.get("phi_Tth", 0.0)), 3),
                "phi_Tcr": round(float(t.get("phi_Tcr", 0.0)), 3),
                "requiere_torsion": bool(t.get("requiere_torsion", False)),
                "requiere_piel_peralte": bool(t.get("requiere_piel_peralte", False)),
                "At_s_req": round(float(t.get("At_s_req", 0.0)), 5),
                "At_s_prov": round(float(t.get("At_s_prov", 0.0)), 5),
                "Al_req": round(float(t.get("Al_req", 0.0)), 1),
                "Al_top": round(float(t.get("Al_top", 0.0)), 1),
                "Al_bot": round(float(t.get("Al_bot", 0.0)), 1),
                "Al_lat_total": round(float(t.get("Al_lat_total", 0.0)), 1),
                "filas_prov": int(t.get("filas_prov", 0)),
                "tipo_piel": str(t.get("tipo_piel", "#4")),
                "gancho_izq": str(t.get("gancho_izq", "Ninguno")),
                "gancho_der": str(t.get("gancho_der", "Ninguno")),
                "g_izq_m": round(float(t.get("g_izq_m", 0.0)), 2),
                "g_der_m": round(float(t.get("g_der_m", 0.0)), 2),
                "As_lat_prov": round(float(t.get("As_lat_prov", 0.0)), 1),
                "s_lat_real_mm": round(float(t.get("s_lat_real_mm", 0.0)), 1),
                "s_lat_lim_mm": round(float(t.get("s_lat_lim_mm", 0.0)), 1),
                "estado": str(t.get("estado", "NO REQ.")),
            })

        vf = self.ultima_verif_flexion or {}
        dcr_cort = max((z.get("dcr", 0.0) for z in self.datos_cortante), default=0.0)
        estado_cort = "OK" if all(z.get("estado") == "OK" for z in self.datos_cortante) else "FALLA"
        estado_tors = (
            "FALLA" if any(t.get("estado") == "FALLA" for t in self.datos_torsion)
            else ("OK" if any(t.get("estado") == "OK" for t in self.datos_torsion) else "NO REQ.")
        )

        entry = {
            "eje": nombre_asignado,
            "clave_etabs": self.eje_key_activo,
            "fecha_guardado": datetime.datetime.now().isoformat(timespec="seconds"),
            "L_total": round(float(self.longitud_eje_real), 4),
            "parametros": {
                "rec_mm": rec_mm,
                "L_com": L_com,
                "L_tras": L_tras,
                "gancho": gancho,
                "aplicar_nsr_envolvente": bool(self.aplicar_nsr_envolvente.get()),
                "sin_vc_conf": bool(self.chk_sin_vc_conf.get()),
                "usar_phi_sismico_060": bool(self.chk_phi_060.get()),
                "modo_torsion": self._modo_torsion_actual(),
                "modo_dist_torsion": self._dist_torsion_actual(),
                "combos_usados": list(reg.get("combos_usados", [])),
                "preferencias_detallado": dict(self.preferencias_detallado),
            },
            "columnas": [dict(c) for c in self.columnas_graficas],
            "vigas": [dict(v) for v in self.vigas_graficas],
            "demandas": {
                "estaciones": [round(float(x), 4) for x in self.estaciones],
                "demanda_top": [round(float(x), 2) for x in self.demanda_top],
                "demanda_bot": [round(float(x), 2) for x in self.demanda_bot],
                "demanda_v_req": [round(float(x), 2) for x in self.demanda_v_req],
                "env_raw": env_raw,
                "env_nsr": env_nsr,
            },
            "barras": [dict(b) for b in self.barras],
            "zonas_cortante": zonas_full,
            "acero_piel": torsion_full,
            "datos_torsion": torsion_full,
            "cortes": [dict(ct) for ct in self.cortes],
            "cortes_manuales_str": self.ent_cortes_manuales.get().strip() if hasattr(self, "ent_cortes_manuales") else "",
            "verificacion": {
                "flexion_estado": vf.get("estado", "SIN DATOS"),
                "flexion_dcr": round(float(vf.get("dcr_max", 0.0)), 3),
                "cumple_demanda": bool(vf.get("cumple_demanda", True)),
                "cumple_cuantias": bool(vf.get("cumple_cuantias", True)),
                "cumple_18_6_3_2": bool(vf.get("cumple_18_6_3_2", True)),
                "cumple_traslapos": bool(vf.get("cumple_traslapos", True)),
                "cortante_estado": estado_cort,
                "cortante_dcr": round(float(dcr_cort), 3),
                "torsion_estado": estado_tors,
                "alertas_criticas": list(vf.get("alertas_criticas", [])),
                "alertas_norma": list(vf.get("alertas_norma", [])),
            },
        }
        entry["cuadro_barras"] = aci.calcular_cuadro_barras_eje(entry)
        return entry

    def guardar_viga_en_archivo_json(self, nombre_asignado, ruta_json, sobrescribir_si_existe=True):
        """
        Escribe de forma atómica UNA viga en el JSON multi-viga SIN borrar ni sobrescribir otras vigas.
        Corrección del error de V7.2:
          - ANTES: borraba tanto `self.viga_label` como `nombre_previo`, lo cual eliminaba la viga
            anteriormente guardada al intentar guardar otra con nombre distinto en la misma sesión,
            y además corrompía `self.viga_label` respecto a las claves de `self.ejes_extraidos`.
          - AHORA: SOLO reemplaza si coincide exactamente `nombre_asignado` (previa confirmación en UI);
            cualquier otra viga previa permanece intacta y `self.eje_key_activo` nunca se corrompe.
        """
        data = {"version": "2.0", "norma": "ACI 318-19/25 + DES", "ejes": []}
        if os.path.exists(ruta_json) and os.path.getsize(ruta_json) > 0:
            with open(ruta_json, "r", encoding="utf-8") as f:
                cargado = json.load(f)
            if isinstance(cargado, dict) and isinstance(cargado.get("ejes"), list):
                data = cargado
                data.setdefault("version", "2.0")
            elif isinstance(cargado, dict):
                data["ejes"] = [cargado]

        nombres_existentes = [e.get("eje") for e in data["ejes"]]
        if nombre_asignado in nombres_existentes and not sobrescribir_si_existe:
            return False, data

        entry = self._construir_entrada_json(nombre_asignado)

        # Reemplazar en su posición si ya existía con el MISMO nombre exacto; si es nuevo, agregar sin tocar otras vigas
        reemplazado = False
        for idx_e, e in enumerate(data["ejes"]):
            if e.get("eje") == nombre_asignado:
                data["ejes"][idx_e] = entry
                reemplazado = True
                break
        if not reemplazado:
            data["ejes"].append(entry)

        # Escritura atómica para evitar archivos corruptos
        carpeta = os.path.dirname(os.path.abspath(ruta_json)) or "."
        fd, tmp_path = tempfile.mkstemp(prefix=".tmp_vigas_", suffix=".json", dir=carpeta)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f_tmp:
                json.dump(data, f_tmp, indent=2, ensure_ascii=False)
            os.replace(tmp_path, ruta_json)
        except Exception:
            try:
                os.remove(tmp_path)
            except Exception:
                pass
            raise

        return True, data

    def exportar_json(self):
        if not self.vigas_graficas or not self.barras:
            return messagebox.showwarning("Aviso", "No hay diseño ni barras para exportar en este eje.")

        sugerencia = (self.viga_label or self.eje_key_activo or "Viga 1").strip()
        if sugerencia.startswith("Eje:"):
            sugerencia = "Viga " + sugerencia.replace("Eje:", "").strip()

        nombre_asignado = simpledialog.askstring(
            "Guardar Viga en JSON Multi-Viga",
            "Nombre de esta viga en el JSON y plano CAD (puedes guardar múltiples vigas distintas en la misma sesión):",
            initialvalue=sugerencia,
        )
        if not nombre_asignado or not nombre_asignado.strip():
            return
        nombre_asignado = nombre_asignado.strip()

        if not self.ruta_json_acumulado:
            ruta = filedialog.asksaveasfilename(
                defaultextension=".json",
                initialfile="Despiece_Acumulado.json",
                filetypes=[("JSON", "*.json")],
            )
            if not ruta:
                return
            self.ruta_json_acumulado = ruta

        # Comprobar si ya existe una viga con ese nombre exacto para pedir confirmación
        sobrescribir = True
        if os.path.exists(self.ruta_json_acumulado) and os.path.getsize(self.ruta_json_acumulado) > 0:
            try:
                with open(self.ruta_json_acumulado, "r", encoding="utf-8") as f:
                    prev = json.load(f)
                lista_prev = prev.get("ejes", []) if isinstance(prev, dict) else []
                if any(e.get("eje") == nombre_asignado for e in lista_prev):
                    sobrescribir = messagebox.askyesno(
                        "Viga Existente",
                        f"Ya existe una viga llamada '{nombre_asignado}' en este archivo JSON.\n"
                        f"¿Deseas actualizarla? (Las demás vigas guardadas NO se verán afectadas).",
                    )
                    if not sobrescribir:
                        return
            except Exception:
                pass

        try:
            self.viga_label = nombre_asignado
            self._guardar_estado_en_registro()
            ok, data = self.guardar_viga_en_archivo_json(nombre_asignado, self.ruta_json_acumulado, sobrescribir_si_existe=sobrescribir)
            if not ok:
                return
            nombres = [e.get("eje", "?") for e in data["ejes"]]
            self.lbl_ruta_json.config(
                text=f"Archivo: {os.path.basename(self.ruta_json_acumulado)} ({len(nombres)} vigas: {', '.join(nombres[-4:])})"
            )
            messagebox.showinfo(
                "Guardado Exitoso",
                f"'{nombre_asignado}' guardado correctamente.\n"
                f"Total de vigas en el archivo JSON: {len(nombres)}\n"
                f"Vigas registradas: {', '.join(nombres)}",
            )
        except Exception as e:
            messagebox.showerror("Error", f"No se pudo guardar el JSON:\n{e}")

    def cargar_desde_json(self, ruta_directa=None):
        """
        Carga TODAS las vigas de un archivo JSON al registro activo, restaurando geometría,
        materiales, demandas, envolventes, barras, zonas de cortante, torsión/acero de piel y cortes
        sin pérdida de información y sin necesidad de tener ETABS abierto.
        """
        ruta = ruta_directa or filedialog.askopenfilename(
            filetypes=[("JSON", "*.json")],
            title="Seleccionar archivo JSON de Vigas para cargar",
        )
        if not ruta:
            return
        try:
            with open(ruta, "r", encoding="utf-8") as f:
                cargado = json.load(f)
            if isinstance(cargado, dict) and isinstance(cargado.get("ejes"), list):
                ejes_lista = cargado["ejes"]
            elif isinstance(cargado, dict):
                ejes_lista = [cargado]
            else:
                return messagebox.showerror("Error", "Formato de archivo JSON no reconocido.")

            if not ejes_lista:
                return messagebox.showwarning("Aviso", "El archivo JSON no contiene vigas.")

            self._guardar_estado_en_registro()
            self.ruta_json_acumulado = ruta
            nombres_cargados = []

            for e in ejes_lista:
                nombre = str(e.get("eje", "Viga")).strip() or "Viga"
                dem = e.get("demandas", {}) or {}
                piel_map = {}
                for t in (e.get("acero_piel") or e.get("datos_torsion") or []):
                    v_i = int(t.get("viga_idx", 0))
                    piel_map[v_i] = {
                        "filas_prov": int(t.get("filas_prov", 0)),
                        "tipo_piel": str(t.get("tipo_piel", "#4")),
                        "Tu_override": t.get("Tu_override"),
                        "gancho_izq": str(t.get("gancho_izq", "Ninguno")),
                        "gancho_der": str(t.get("gancho_der", "Ninguno")),
                        "x1_override": t.get("x1_override"),
                        "x2_override": t.get("x2_override"),
                    }
                cort_map = {}
                for z in (e.get("zonas_cortante") or []):
                    cort_map[str(z.get("nombre", ""))] = {
                        "ramas": int(z.get("ramas", 2)),
                        "tipo_est": str(z.get("tipo_est", "#3")),
                        "s_col_cm": float(z.get("s_col_cm", 10.0)),
                    }

                param = e.get("parametros", {}) or {}
                datos_reg = {
                    "eje": nombre,
                    "nombre_export": nombre,
                    "L_total": float(e.get("L_total", 0.0)),
                    "estaciones": list(dem.get("estaciones", e.get("estaciones", []))),
                    "demanda_top": list(dem.get("demanda_top", e.get("demanda_top", []))),
                    "demanda_bot": list(dem.get("demanda_bot", e.get("demanda_bot", []))),
                    "demanda_v_req": list(dem.get("demanda_v_req", [])),
                    "columnas": [dict(c) for c in (e.get("columnas") or [])],
                    "vigas": [dict(v) for v in (e.get("vigas") or [])],
                    "env_raw": list(dem.get("env_raw", [])),
                    "env_nsr": list(dem.get("env_nsr", dem.get("env_raw", []))),
                    "combos_usados": list(param.get("combos_usados", [])),
                    "parametros": param,
                    "barras": [dict(b) for b in (e.get("barras") or [])],
                    "cortes": [dict(ct) for ct in (e.get("cortes") or [])],
                    "cortes_manuales_str": str(e.get("cortes_manuales_str", "")),
                    "piel_por_tramo": piel_map,
                    "cortante_usuario": cort_map,
                }
                self.ejes_extraidos[nombre] = datos_reg
                nombres_cargados.append(nombre)

            self.cmb_ejes["values"] = list(self.ejes_extraidos.keys())
            primero = nombres_cargados[0]
            self.cmb_ejes.set(primero)
            self.aplicar_eje(self.ejes_extraidos[primero], clave_registro=primero, auto_disenar_si_vacio=False)
            self.lbl_ruta_json.config(text=f"Archivo: {os.path.basename(ruta)} ({len(nombres_cargados)} vigas cargadas)")
            if ruta_directa is None:
                messagebox.showinfo(
                    "JSON Cargado",
                    f"Se cargaron {len(nombres_cargados)} viga(s) sin pérdida de datos:\n" + ", ".join(nombres_cargados),
                )
        except Exception as e:
            messagebox.showerror("Error", f"No se pudo leer el JSON:\n{e}")

    def _recopilar_entradas_sesion_json(self):
        """
        Construye entradas JSON completas para todas las vigas diseñadas en sesión
        (eje activo + otros ejes previamente diseñados en self.ejes_extraidos).
        """
        self._guardar_estado_en_registro()
        entradas = []
        if self.vigas_graficas and self.barras:
            nombre_act = (self.viga_label or self.eje_key_activo or "Viga Activa").strip()
            entradas.append(self._construir_entrada_json(nombre_act))

        clave_act = self.eje_key_activo
        for k, reg in self.ejes_extraidos.items():
            if k == clave_act or not reg.get("barras") or not reg.get("vigas"):
                continue
            # Construir entrada completa temporalmente reutilizando el constructor JSON
            nombre_reg = str(reg.get("nombre_export") or reg.get("eje") or k).strip()
            vigas_r = reg.get("vigas", [])
            barras_r = reg.get("barras", [])
            zonas_r = reg.get("datos_cortante", [])
            tors_r = reg.get("datos_torsion", [])
            entry_r = {
                "eje": nombre_reg,
                "clave_etabs": k,
                "L_total": float(reg.get("L_total", 0.0)),
                "parametros": dict(reg.get("parametros", {})),
                "columnas": [dict(c) for c in reg.get("columnas", [])],
                "vigas": [dict(v) for v in vigas_r],
                "demandas": {
                    "estaciones": list(reg.get("estaciones", [])),
                    "demanda_top": list(reg.get("demanda_top", [])),
                    "demanda_bot": list(reg.get("demanda_bot", [])),
                    "demanda_v_req": list(reg.get("demanda_v_req", [])),
                    "env_raw": list(reg.get("env_raw", [])),
                    "env_nsr": list(reg.get("env_nsr", reg.get("env_raw", []))),
                },
                "barras": [dict(b) for b in barras_r],
                "zonas_cortante": [dict(z) for z in zonas_r],
                "acero_piel": [dict(t) for t in tors_r],
                "datos_torsion": [dict(t) for t in tors_r],
                "cortes": [dict(ct) for ct in reg.get("cortes", [])],
            }
            entradas.append(entry_r)
        return entradas

    def exportar_directo_autocad(self):
        """Exporta el despiece directamente desde el programa hacia AutoCAD sin guardar JSON previo."""
        if not self.vigas_graficas or not self.barras:
            return messagebox.showwarning("Aviso", "Genera primero el despiece de al menos una viga.")
        try:
            import Exportar_despiecea_ACAD_V2 as cad_exp
        except Exception as e:
            return messagebox.showerror("Error", f"No se pudo cargar el módulo exportador a AutoCAD:\n{e}")

        entradas = self._recopilar_entradas_sesion_json()
        if not entradas:
            return messagebox.showwarning("Aviso", "No hay vigas diseñadas para exportar.")

        ejes_a_exportar = [entradas[0]]
        if len(entradas) > 1:
            todos = messagebox.askyesno(
                "Exportar a AutoCAD",
                f"Tienes {len(entradas)} vigas diseñadas en esta sesión.\n\n"
                f"¿Deseas exportar TODAS las vigas ({len(entradas)}) al plano de AutoCAD?\n"
                f"(Elige 'No' para exportar únicamente la viga activa: '{entradas[0]['eje']}')."
            )
            if todos:
                ejes_a_exportar = entradas

        acad = cad_exp.conectar_autocad()
        if acad is None:
            return messagebox.showerror(
                "AutoCAD no detectado",
                "No se encontró un dibujo activo abierto en AutoCAD.\n"
                "Abre (o crea) un plano en AutoCAD y vuelve a presionar 'Exportar a AutoCAD'."
            )

        try:
            try:
                y_offset = float(acad.doc.GetVariable("USERR1"))
            except Exception:
                y_offset = 0.0

            if y_offset == 0.0:
                for var, val in [("DIMSCALE", 1.0), ("DIMBLK", "_OBLIQUE"), ("DIMTAD", 1), ("DIMTXT", 0.09), ("DIMASZ", 0.06)]:
                    try:
                        acad.doc.SetVariable(var, val)
                    except Exception:
                        pass
                for lt in ("DOT", "DASHDOT", "CENTER"):
                    try:
                        acad.doc.Linetypes.Load(lt, "acad.lin")
                    except Exception:
                        pass

            resumen, y_final = cad_exp.dibujar_proyecto_en_backend(acad, ejes_a_exportar, y_inicio=-y_offset)
            try:
                acad.doc.SetVariable("USERR1", abs(y_final))
            except Exception:
                pass

            messagebox.showinfo(
                "Exportación Directa a AutoCAD Exitosa",
                f"Se exportaron {len(resumen)} viga(s) directamente a AutoCAD:\n"
                + "\n".join(resumen[:12])
                + ("\n..." if len(resumen) > 12 else "")
            )
        except Exception as e:
            messagebox.showerror("Error en Exportación CAD", f"Ocurrió un error al dibujar en AutoCAD:\n{e}")

    def exportar_memoria_calculo_word(self):
        """
        Selecciona automáticamente la viga más cargada de la sesión e invoca el módulo VBA
        para generar en Microsoft Word la memoria de cálculo NSR-10 / ACI 318.
        """
        if not self.vigas_graficas or not self.barras:
            return messagebox.showwarning("Aviso", "Genera primero el despiece de al menos una viga.")
        try:
            import modulo_memoria_word as mem_word
        except Exception as e:
            return messagebox.showerror("Error", f"No se pudo cargar el módulo de memoria de cálculo:\n{e}")

        entradas = self._recopilar_entradas_sesion_json()
        entry_max, resumen_cargas = mem_word.seleccionar_viga_mas_cargada(entradas)
        if not entry_max:
            return messagebox.showwarning("Aviso", "No se encontraron vigas válidas para la memoria.")

        nombre_limpio = "".join(c if (c.isalnum() or c in " _-") else "_" for c in str(entry_max.get("eje", "Viga"))).strip()
        ruta_docx = filedialog.asksaveasfilename(
            title="Guardar Memoria de Cálculo en Word (.docx)",
            defaultextension=".docx",
            initialfile=f"Memoria_Calculo_{nombre_limpio}.docx",
            filetypes=[("Documento Word", "*.docx")],
        )
        if not ruta_docx:
            return

        try:
            ok, modo_usado, detalle = mem_word.exportar_memoria_word_vba(entry_max, ruta_docx)
            if ok:
                messagebox.showinfo(
                    "Memoria de Cálculo Generada",
                    f"Viga más cargada seleccionada: {entry_max.get('eje')}\n"
                    f"Demandas críticas: |Mu|máx = {resumen_cargas['mu_max']:.1f} kN·m | "
                    f"Ve,máx = {resumen_cargas['ve_max']:.1f} kN | Tu,máx = {resumen_cargas['tu_max']:.1f} kN·m\n\n"
                    f"Motor ejecutado: {modo_usado}\nArchivo: {ruta_docx}"
                )
            else:
                messagebox.showerror("Error al generar Word", f"No se pudo generar la memoria de cálculo:\n{detalle}")
        except Exception as e:
            messagebox.showerror("Error en Memoria Word", f"Ocurrió un error al conectar con Microsoft Word:\n{e}")

    def cambiar_archivo_json(self):
        ruta = filedialog.askopenfilename(
            filetypes=[("JSON", "*.json")],
            title="Selecciona el JSON acumulado existente (o Cancela para crear uno nuevo al guardar)",
        )
        if ruta:
            self.ruta_json_acumulado = ruta
            try:
                with open(ruta, "r", encoding="utf-8") as f:
                    data = json.load(f)
                n = len(data.get("ejes", [])) if isinstance(data, dict) else 1
                self.lbl_ruta_json.config(text=f"Archivo: {os.path.basename(ruta)} ({n} vigas)")
            except Exception:
                self.lbl_ruta_json.config(text=f"Archivo: {os.path.basename(ruta)}")
        else:
            self.ruta_json_acumulado = None
            self.lbl_ruta_json.config(text="Nuevo archivo se elegirá al guardar")


if __name__ == "__main__":
    root = tk.Tk()
    app = DetalladorVigasApp(root)
    root.mainloop()

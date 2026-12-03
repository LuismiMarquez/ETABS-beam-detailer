# -*- coding: utf-8 -*-
"""
Motor de Diseño Estructural de Vigas de Concreto Reforzado
Normativa: ACI 318-19 / ACI 318-25 (SI: MPa, mm, N, kN, kN·m) y Manual CSI ETABS (Concrete Frame Design)
Compatibilidad: Requisitos sísmicos DES (Pórticos Especiales Resistentes a Momento - SMF, Cap. 18 ACI 318 / Cap. C.21 NSR-10).

Todas las ecuaciones están comentadas citando la sección correspondiente de ACI 318 o del Manual de ETABS.
Unidades internas de cálculo:
    - Geometría de sección: mm (b_w, h, d, d', rec)
    - Esfuerzos de materiales: MPa (f'c, fy, fyt, Es)
    - Áreas de acero: mm²
    - Fuerzas: kN (Vu, Ve, Vc, Vs, Vp, Pu)
    - Momentos y torsores: kN·m (Mu, Mn, Mpr, Tu, Tth, Tcr, Tn)
    - Coordenadas longitudinales del eje de viga: m
"""

import math

# ================= BASE DE DATOS DE ACERO DE REFUERZO (ASTM A615 / A706 / NTC 2289) =================
# Áreas nominales en mm²
REBAR_DB = {
    "#3": 71.0,
    "#4": 129.0,
    "#5": 200.0,
    "#6": 284.0,
    "#7": 387.0,
    "#8": 510.0,
    "#9": 645.0,
    "#10": 819.0,
}

# Diámetros nominales en mm
DIAMETROS_DB = {
    "#3": 9.5,
    "#4": 12.7,
    "#5": 15.9,
    "#6": 19.1,
    "#7": 22.2,
    "#8": 25.4,
    "#9": 28.7,
    "#10": 32.3,
}

# Pesos unitarios nominales en kg/m (para cuadro de barras / cartilla de acero)
PESOS_DB = {
    "#3": 0.560,
    "#4": 0.994,
    "#5": 1.552,
    "#6": 2.235,
    "#7": 3.042,
    "#8": 3.973,
    "#9": 5.060,
    "#10": 6.404,
}

CALIBRES_LONG_ESTANDAR = ["#4", "#5", "#6", "#7", "#8"]
CALIBRES_TODOS = ["#3", "#4", "#5", "#6", "#7", "#8"]
CALIBRES_FLEJES = ["#3", "#4", "#5", "#6"]

# Preferencias por defecto de detallado automático (estilo ETABS Concrete Beam Detailing Preferences)
PREFERENCIAS_DETALLADO_DEFAULT = {
    "calibre_min_cont": "#5",      # Diámetro mínimo barras continuas (en DES se recomienda >= #5)
    "calibre_max_cont": "#8",      # Diámetro máximo barras continuas
    "calibre_pref_cont": "Auto",   # "Auto" o diámetro preferido específico ("#5", "#6", "#7", "#8")
    "calibre_min_bast": "#4",      # Diámetro mínimo para bastones
    "calibre_max_bast": "#7",      # Diámetro máximo para bastones
    # Regla de armonía de calibres entre acero continuo y bastones:
    #   "menor_o_igual": db_bast <= db_cont y salto <= 1 calibre (criterio clásico de diseñador)
    #   "mismo_calibre": db_bast == db_cont (unificación de diámetro en obra)
    #   "salto_1":       |idx_bast - idx_cont| <= 1
    #   "libre":         cualquier calibre dentro de [min_bast, max_bast]
    "armonia_calibres": "menor_o_igual",
    "fraccion_continuo": 0.50,     # Fracción mínima del acero pico que absorbe el acero continuo (0.35 - 1.00)
    "min_barras_cont": 2,          # Mínimo ACI 318 Sec. 18.6.3.1 = 2
    "max_barras_cont": 4,          # Máximo barras continuas por cara
    "max_barras_bast": 3,          # Máximo barras por bastón adicional
    "preferir_una_capa": True,     # Prioriza alojar continuo + bastón en 1 sola capa (evita congestión)
    "preferir_simetria": True,     # Favorece arreglos simétricos (ej. 2c+2b=4, 2c+1b=3, 3c+2b=5)
    "considerar_rampa_ld": True,   # Evalúa desarrollo gradual 0 -> fy en longitud ld en extremos de bastones (ACI 25.4.2)
    "frac_corte_sup_ln": 0.25,     # Extensión mínima de bastón superior desde cara de apoyo (0.0 a 0.35 * Ln, estilo ETABS)
    "frac_corte_inf_ln": 0.00,     # Extensión mínima opcional de bastón inferior (0.0 = regido por envolvente + ld + d/12db)
    "redondeo_m": 0.05,            # Redondeo constructivo de cortes (0.05 m o 0.10 m)
    "verificar_ldh_columna": True, # Prioriza calibres cuyo gancho ldh quepa en la columna extrema (ACI 18.8.5.1)
    "est_calibre_min": "#3",       # Calibre mínimo de estribos
    "est_calibre_max": "#5",       # Calibre máximo de estribos
    "est_s_min_cm": 7.5,           # Separación mínima constructiva de estribos (cm)
}


def normalizar_preferencias_detallado(prefs=None):
    """Combina preferencias del usuario con los valores por defecto validados."""
    out = dict(PREFERENCIAS_DETALLADO_DEFAULT)
    if isinstance(prefs, dict):
        for k, v in prefs.items():
            if k in out and v is not None:
                out[k] = v
    # Sanitizar rangos numéricos
    out["fraccion_continuo"] = max(0.25, min(1.00, float(out.get("fraccion_continuo", 0.50))))
    out["min_barras_cont"] = max(2, min(6, int(out.get("min_barras_cont", 2))))
    out["max_barras_cont"] = max(out["min_barras_cont"], min(8, int(out.get("max_barras_cont", 4))))
    out["max_barras_bast"] = max(1, min(6, int(out.get("max_barras_bast", 3))))
    out["frac_corte_sup_ln"] = max(0.0, min(0.40, float(out.get("frac_corte_sup_ln", 0.25))))
    out["frac_corte_inf_ln"] = max(0.0, min(0.80, float(out.get("frac_corte_inf_ln", 0.0))))
    out["redondeo_m"] = 0.10 if float(out.get("redondeo_m", 0.05)) >= 0.08 else 0.05
    out["est_s_min_cm"] = max(5.0, min(15.0, float(out.get("est_s_min_cm", 7.5))))
    return out


def _rango_calibres(cal_min, cal_max, lista_base=None):
    """Retorna sublista ordenada de calibres entre cal_min y cal_max (inclusive)."""
    base = list(lista_base or CALIBRES_LONG_ESTANDAR)
    i1 = base.index(cal_min) if cal_min in base else 0
    i2 = base.index(cal_max) if cal_max in base else len(base) - 1
    if i1 > i2:
        i1, i2 = i2, i1
    return base[i1:i2 + 1] or [base[0]]

ES_MPA = 200000.0  # Módulo de elasticidad del acero (ACI 318 Sec. 20.2.2.2)
EPS_CU = 0.003     # Deformación máxima útil del concreto a compresión (ACI 318 Sec. 22.2.2.1)


# ================= UTILIDADES NORMATIVAS ACI 318 =================

def beta1_aci318(fc):
    """
    Factor beta1 del bloque rectangular equivalente de esfuerzos de Whitney.
    Ref: ACI 318-19/25 Tabla 22.2.2.4.3 (SI, MPa):
      - fc <= 28 MPa        -> beta1 = 0.85
      - 28 < fc < 55 MPa    -> beta1 = 0.85 - 0.05*(fc - 28)/7
      - fc >= 55 MPa        -> beta1 = 0.65
    Corrección respecto a versión anterior: antes fc < 17 caía en 'else: 0.65'.
    """
    fc = max(float(fc), 10.0)
    if fc <= 28.0:
        return 0.85
    if fc >= 55.0:
        return 0.65
    return max(0.65, min(0.85, 0.85 - 0.05 * (fc - 28.0) / 7.0))


def sqrt_fc_limitado_cortante(fc):
    """
    Límite superior de sqrt(f'c) para cortante y torsión.
    Ref: ACI 318-19/25 Sec. 22.5.3.1 y 22.7.2.1 -> sqrt(f'c) <= 8.3 MPa (100 psi).
    """
    return min(math.sqrt(max(float(fc), 1.0)), 8.3)


def rho_min_flexion_aci318(fc, fy):
    """
    Cuantía mínima de refuerzo longitudinal a flexión.
    Ref: ACI 318-19/25 Sec. 9.6.1.2 (y Sec. 18.6.3.1 para SMF/DES):
        rho_min = max(0.25 * sqrt(f'c) / fy, 1.4 / fy)   [MPa]
    Nota ACI 318 Sec. 9.6.1.2: fy limitado a 550 MPa en esta expresión.
    """
    fy_eff = min(max(float(fy), 200.0), 550.0)
    fc_eff = max(float(fc), 10.0)
    return max(0.25 * math.sqrt(fc_eff) / fy_eff, 1.4 / fy_eff)


def rho_max_des_aci318(fy):
    """
    Cuantía máxima de refuerzo longitudinal en vigas de Pórticos Especiales (SMF/DES).
    Ref: ACI 318-19/25 Sec. 18.6.3.1:
      - 0.025 para refuerzo Grado 420 (fy <= 420 MPa)
      - 0.020 para refuerzo Grado 550 (fy > 420 MPa)
    """
    return 0.025 if float(fy) <= 420.0 + 1e-6 else 0.020


def longitud_desarrollo_traccion_m(db_mm, fc, fy, cara="Inferior", lam=1.0):
    """
    Longitud de desarrollo a tracción ld (en metros) - Ecuación simplificada.
    Ref: ACI 318-19/25 Tabla 25.4.2.3 (barras espaciadas >= 2*db y recubrimiento >= db):
      - Barras #6 y menores (db <= 19.1 mm): ld = (fy * psi_t * psi_e * psi_g) / (2.1 * lam * sqrt(f'c)) * db
      - Barras #7 y mayores (db > 19.1 mm):  ld = (fy * psi_t * psi_e * psi_g) / (1.7 * lam * sqrt(f'c)) * db
      - psi_t = 1.3 para barras superiores (>300 mm de concreto fresco debajo), 1.0 para inferiores (Tabla 25.4.2.5)
      - Mínimo normativo: 300 mm (Sec. 25.4.2.1).
    """
    sqrt_fc = min(math.sqrt(max(float(fc), 14.0)), 8.3)
    psi_t = 1.3 if cara == "Superior" else 1.0
    psi_g = 1.0 if fy <= 420.0 + 1e-6 else 1.15  # Tabla 25.4.2.5 Grado 420 vs 550
    denom = 2.1 if db_mm <= 19.5 else 1.7
    ld_mm = (fy * psi_t * psi_g / (denom * lam * sqrt_fc)) * db_mm
    ld_mm = max(ld_mm, 300.0)
    return ld_mm / 1000.0


def longitud_traslapo_clase_b_m(db_mm, fc, fy, cara="Inferior", lam=1.0):
    """
    Longitud de empalme por traslapo Clase B (en metros), redondeada hacia arriba a múltiplos de 5 cm.
    Ref: ACI 318-19/25 Sec. 25.5.2.1 -> lst = max(1.3 * ld, 300 mm).
    """
    ld_m = longitud_desarrollo_traccion_m(db_mm, fc, fy, cara=cara, lam=lam)
    lst_m = max(1.3 * ld_m, 0.30)
    return math.ceil(lst_m / 0.05 - 1e-9) * 0.05


def longitud_gancho_sismico_m(db_mm, fc, fy, lam=1.0):
    """
    Longitud de desarrollo de gancho estándar a 90° en vigas sísmicas DES (ldh)
    y extensión recta de doblado (12*db según ACI 318 Tabla 25.3.1).
    Ref: ACI 318-19/25 Sec. 18.8.5.1 (para concreto de peso normal):
        ldh = max((fy * db) / (5.4 * sqrt(f'c)), 8 * db, 150 mm)
    Retorna (ldh_m, gancho_vertical_m) donde gancho_vertical_m es la pata estándar 12*db (mín 0.20 m).
    """
    sqrt_fc = min(math.sqrt(max(float(fc), 14.0)), 8.3)
    ldh_mm = max((fy * db_mm) / (5.4 * lam * sqrt_fc), 8.0 * db_mm, 150.0)
    pata_mm = max(12.0 * db_mm, 200.0)
    pata_m = math.ceil((pata_mm / 1000.0) / 0.05 - 1e-9) * 0.05
    return ldh_mm / 1000.0, pata_m


def longitud_gancho_piel_m(tipo_piel, modo_gancho="Ninguno"):
    """
    Longitud de pata de gancho (m) para acero lateral / de piel según el modo elegido:
      - 'Ninguno': 0.00 m
      - '90°':     gancho estándar 90° -> max(12*db, 200 mm) redondeado a 0.05 m (ACI 318 Tabla 25.3.1)
      - '135°':    gancho sísmico 135° -> max(6*db, 75 mm) redondeado a 0.05 m (ACI 318 Tabla 25.3.2)
    """
    modo = str(modo_gancho or "Ninguno").strip()
    if modo not in ("90°", "135°", "90", "135"):
        return 0.0
    db = float(DIAMETROS_DB.get(str(tipo_piel), 12.7))
    if "135" in modo:
        ext_mm = max(6.0 * db, 75.0)
    else:
        ext_mm = max(12.0 * db, 200.0)
    return round(math.ceil((ext_mm / 1000.0) / 0.05 - 1e-9) * 0.05, 2)


def unificar_zonas_estribos_para_despiece(zonas_vano, gap_max_m=0.35, tol_s_cm=1.0):
    """
    Unifica zonas contiguas de estribos dentro de un mismo vano para lectura limpia en obra y AutoCAD:
      1. Si existe una franja corta de zona 'Centro' (<= gap_max_m, ej. <= 35 cm) atrapada entre una
         zona confinada 2h (Conf_Izq/Conf_Der) y una zona de traslapo (Conf_Traslapo), se absorbe
         conservadoramente en la zona confinada adyacente más exigente (menor separación).
      2. Si dos zonas contiguas tienen igual calibre y número de ramas y:
           - la misma separación (|s1 - s2| <= 0.1 cm), O
           - son zonas confinadas/traslapo contiguas con separaciones casi iguales (|s1 - s2| <= tol_s_cm),
         se fusionan en una sola zona continua adoptando conservadoramente min(s1, s2).
    """
    if not zonas_vano:
        return []

    zs = sorted([dict(z) for z in zonas_vano], key=lambda z: float(z.get("x1", 0.0)))

    def _es_conf_o_tras(z):
        nm = str(z.get("nombre", ""))
        return ("Conf" in nm) or ("Traslapo" in nm)

    # Paso 1: Absorber franjas diminutas de 'Centro' entre zonas confinadas/traslapo
    cambio = True
    while cambio and len(zs) >= 3:
        cambio = False
        for i in range(1, len(zs) - 1):
            z_mid = zs[i]
            if _es_conf_o_tras(z_mid):
                continue
            z_prev, z_next = zs[i - 1], zs[i + 1]
            if not (_es_conf_o_tras(z_prev) and _es_conf_o_tras(z_next)):
                continue
            L_mid = float(z_mid.get("x2", 0.0)) - float(z_mid.get("x1", 0.0))
            s_lim = max(
                float(gap_max_m),
                2.0 * min(float(z_prev.get("s_col_cm", 10.0)), float(z_next.get("s_col_cm", 10.0))) / 100.0,
            )
            if L_mid <= s_lim + 1e-4:
                # Absorber hacia el vecino confinado más exigente (conservador: menor separación)
                s_p = float(z_prev.get("s_col_cm", 10.0))
                s_n = float(z_next.get("s_col_cm", 10.0))
                if s_p <= s_n:
                    z_prev["x2"] = float(z_mid["x2"])
                    z_prev["V_diseno"] = max(float(z_prev.get("V_diseno", 0.0)), float(z_mid.get("V_diseno", 0.0)))
                    z_prev["Vu_env"] = max(float(z_prev.get("Vu_env", 0.0)), float(z_mid.get("Vu_env", 0.0)))
                else:
                    z_next["x1"] = float(z_mid["x1"])
                    z_next["V_diseno"] = max(float(z_next.get("V_diseno", 0.0)), float(z_mid.get("V_diseno", 0.0)))
                    z_next["Vu_env"] = max(float(z_next.get("Vu_env", 0.0)), float(z_mid.get("Vu_env", 0.0)))
                zs.pop(i)
                cambio = True
                break

    # Paso 2: Fusionar zonas adyacentes con mismo calibre/ramas y separación igual (o casi igual entre 2h y traslapo)
    merged = []
    for z in zs:
        if not merged:
            merged.append(z)
            continue
        prev = merged[-1]
        mismo_est = (
            str(prev.get("tipo_est", "#3")) == str(z.get("tipo_est", "#3"))
            and int(float(prev.get("ramas", 2))) == int(float(z.get("ramas", 2)))
        )
        s1 = float(prev.get("s_col_cm", 10.0))
        s2 = float(z.get("s_col_cm", 10.0))
        contiguas = abs(float(z.get("x1", 0.0)) - float(prev.get("x2", 0.0))) <= 0.05
        ambas_conf = _es_conf_o_tras(prev) and _es_conf_o_tras(z)
        puede_unir = mismo_est and contiguas and (
            abs(s1 - s2) <= 0.15 or (ambas_conf and abs(s1 - s2) <= float(tol_s_cm) + 1e-6)
        )
        if puede_unir:
            prev["x2"] = float(z["x2"])
            prev["s_col_cm"] = min(s1, s2)
            prev["s_req_cm"] = min(float(prev.get("s_req_cm", s1)), float(z.get("s_req_cm", s2)))
            prev["s_norma_cm"] = min(float(prev.get("s_norma_cm", s1)), float(z.get("s_norma_cm", s2)))
            prev["V_diseno"] = max(float(prev.get("V_diseno", 0.0)), float(z.get("V_diseno", 0.0)))
            prev["Vu_env"] = max(float(prev.get("Vu_env", 0.0)), float(z.get("Vu_env", 0.0)))
            prev["dcr"] = max(float(prev.get("dcr", 0.0)), float(z.get("dcr", 0.0)))
            if ("Conf" in str(prev.get("nombre", "")) and "Traslapo" in str(z.get("nombre", ""))) or (
                "Traslapo" in str(prev.get("nombre", "")) and "Conf" in str(z.get("nombre", ""))
            ):
                pref = str(prev.get("nombre", "")).split(" - ")[0]
                prev["nombre"] = f"{pref} - Conf+Traslapo" if pref else "Conf+Traslapo"
        else:
            merged.append(z)

    return merged


def max_barras_en_capa(b_mm, rec_mm, diam_est_mm, diam_bar_mm, d_agg_mm=19.0):
    """
    Número máximo de barras que caben en una sola capa horizontal respetando
    espaciamiento libre mínimo.
    Ref: ACI 318-19/25 Sec. 25.2.1 -> s_libre >= max(25 mm, db, 4/3 * d_agg).
    """
    s_libre_min = max(25.0, diam_bar_mm, (4.0 / 3.0) * d_agg_mm)
    ancho_util = b_mm - 2.0 * (rec_mm + diam_est_mm)
    if ancho_util < diam_bar_mm:
        return 1
    n = int(math.floor((ancho_util + s_libre_min) / (diam_bar_mm + s_libre_min)))
    return max(1, n)


def distribuir_barras_en_seccion(grupos, b_mm, rec_mm=40.0, diam_est_mm=9.5):
    """
    Distribuye físicamente las barras longitudinales de una cara (Superior o Inferior)
    dentro de una sección transversal de ancho b_mm (coordenada x_mm centrada en 0):

    Reglas constructivas de detallado profesional:
      1. Las barras CONTINUAS siempre ocupan las esquinas extremas de la Capa 1 (±x_lim,
         abrazadas por el estribo perimetral).
      2. Un BASTÓN NUNCA se ubica en un extremo lateral de la sección: siempre queda
         estrictamente ENTRE las barras continuas (posiciones interiores en Capa 1 o
         centrado/remetido dentro de ±x_lim en Capa 2).
      3. Respeta el cupo real por capa (ACI 318 Sec. 25.2.1) y favorece simetría.

    Retorna lista de dicts: [{'x_mm', 'capa', 'db_mm', 'tipo', 'rol'}, ...]
    """
    if not grupos:
        return []

    tiene_rol = any(isinstance(g, dict) and g.get("rol") in ("Continuo", "Bastón") for g in grupos)
    cont_bars = []
    bast_bars = []

    for idx_g, g in enumerate(grupos):
        if not isinstance(g, dict):
            continue
        cant = int(float(g.get("cant", 0)))
        tipo = str(g.get("tipo", "#5")).strip()
        db = float(DIAMETROS_DB.get(tipo, 15.9))
        if cant <= 0:
            continue
        rol = str(g.get("rol", "")).strip()
        if not tiene_rol:
            # Compatibilidad con JSON antiguos sin clave 'rol': el primer grupo se asume Continuo
            rol = "Continuo" if idx_g == 0 else "Bastón"
        elif rol not in ("Continuo", "Bastón"):
            rol = "Bastón"
        for _ in range(cant):
            item = {"tipo": tipo, "db_mm": db, "rol": rol}
            if rol == "Continuo":
                cont_bars.append(item)
            else:
                bast_bars.append(item)

    if not cont_bars and not bast_bars:
        return []

    # Ordenar dentro de cada rol por diámetro descendente para ubicar las mayores en esquinas
    cont_bars.sort(key=lambda it: -it["db_mm"])
    bast_bars.sort(key=lambda it: -it["db_mm"])

    db_max = max(it["db_mm"] for it in (cont_bars + bast_bars))
    inset = float(rec_mm) + float(diam_est_mm) / 2.0
    x_lim = max(0.0, float(b_mm) / 2.0 - (inset + float(diam_est_mm) / 2.0 + db_max / 2.0))
    max_1c = max(2, max_barras_en_capa(float(b_mm), float(rec_mm), float(diam_est_mm), db_max))

    # --- Asignación a Capa 0 (exterior) y Capa 1 (interior) ---
    n_tot = len(cont_bars) + len(bast_bars)
    if n_tot <= max_1c:
        l0_cont, l0_bast = list(cont_bars), list(bast_bars)
        l1_cont, l1_bast = [], []
    else:
        l0_cont = cont_bars[:max_1c]
        l1_cont = cont_bars[max_1c:]
        slots_libres = max(0, max_1c - len(l0_cont))
        n_b_l0 = min(len(bast_bars), slots_libres)
        # Si hay bastones sobrantes para Capa 2 y la Capa 1 quedaría asimétrica (ej. 3c + 1b en L1),
        # preferir dejar Capa 1 simétrica y pasar el par/trío de bastones a Capa 2 si caben.
        if (
            n_b_l0 < len(bast_bars)
            and len(l0_cont) >= 2
            and (len(l0_cont) % 2 == 1)
            and (n_b_l0 % 2 == 1)
            and (len(bast_bars) - (n_b_l0 - 1)) <= max_1c
        ):
            n_b_l0 -= 1
        l0_bast = bast_bars[:n_b_l0]
        l1_bast = bast_bars[n_b_l0:]

    def _ubicar_capa_mixta(c_list, b_list, capa_idx):
        res = []
        n_c = len(c_list)
        n_b = len(b_list)
        n_all = n_c + n_b
        if n_all == 0:
            return res

        # Caso A: Solo bastones en esta capa (típico en Capa 2) -> SIEMPRE remetidos dentro de ±x_lim
        if n_c == 0:
            if n_b == 1:
                res.append({**b_list[0], "x_mm": 0.0, "capa": capa_idx})
                return res
            s_cc_min = db_max + max(25.0, db_max)
            inset_corner = max(db_max * 1.35, 0.22 * x_lim)
            x_inner = max(0.0, x_lim - inset_corner)
            if (n_b - 1) * s_cc_min <= 2.0 * x_inner:
                x_span = min(x_inner, max(0.55 * x_lim, 0.5 * (n_b - 1) * (s_cc_min + 8.0)))
            else:
                x_span = max(0.0, x_lim - max(db_max * 0.85, 14.0))
            for k, item in enumerate(b_list):
                xk = -x_span + k * (2.0 * x_span) / (n_b - 1)
                res.append({**item, "x_mm": round(xk, 2), "capa": capa_idx})
            return res

        # Caso B: Solo continuas -> distribución uniforme de esquina a esquina
        if n_b == 0:
            if n_c == 1:
                res.append({**c_list[0], "x_mm": 0.0, "capa": capa_idx})
            else:
                for k, item in enumerate(c_list):
                    xk = -x_lim + k * (2.0 * x_lim) / (n_c - 1)
                    res.append({**item, "x_mm": round(xk, 2), "capa": capa_idx})
            return res

        # Caso C: Continuas + Bastones en la misma capa
        # Si hay >= 2 continuas: los extremos 0 y (n_all - 1) SIEMPRE son continuas; bastones strictly internos!
        slots = [-x_lim + k * (2.0 * x_lim) / (n_all - 1) for k in range(n_all)]
        if n_c >= 2:
            asignados = [None] * n_all
            asignados[0] = c_list[0]
            asignados[-1] = c_list[1]
            c_rest = c_list[2:]
            libres_int = list(range(1, n_all - 1))

            # Ubicar las continuas interiores en sus posiciones ideales simétricas
            if c_rest:
                for idx_r, item_c in enumerate(c_rest):
                    pos_ideal = (idx_r + 1) * (n_all - 1) / float(n_c - 1)
                    slot_c = min(libres_int, key=lambda s: (abs(s - pos_ideal), s))
                    asignados[slot_c] = item_c
                    libres_int.remove(slot_c)

            # Todos los bastones ocupan exclusivamente los slots interiores restantes (1 .. n_all-2)
            for slot_b, item_b in zip(libres_int, b_list):
                asignados[slot_b] = item_b

            for xk, item in zip(slots, asignados):
                if item is not None:
                    res.append({**item, "x_mm": round(xk, 2), "capa": capa_idx})
            return res

        # Caso degenerado (1 sola barra continua + bastones): centrar bastones dentro de ±x_lim
        res.append({**c_list[0], "x_mm": round(-x_lim, 2), "capa": capa_idx})
        for k, item_b in enumerate(b_list):
            xk = -x_lim * 0.5 + (k * x_lim / max(n_b, 1))
            res.append({**item_b, "x_mm": round(xk, 2), "capa": capa_idx})
        return res

    salida = _ubicar_capa_mixta(l0_cont, l0_bast, 0)
    salida.extend(_ubicar_capa_mixta(l1_cont, l1_bast, 1))
    return salida


# ================= 1. DISEÑO Y VERIFICACIÓN A FLEXIÓN (ACI 318 Cap. 9, 18, 21, 22) =================

def calcular_capacidad_flexion_detallada(
    As_traccion,
    As_compresion,
    b_mm,
    h_mm,
    diam_traccion,
    diam_compresion,
    fc,
    fy,
    rec_mm,
    diam_estribo=9.5,
    es_probable=False,
    capas_traccion=1,
):
    """
    Calcula la capacidad nominal (Mn) y de diseño (phi*Mn) a flexión pura de una
    sección rectangular doblemente reforzada mediante equilibrio exacto por
    compatibilidad de deformaciones (ACI 318-19/25 Sec. 22.2.2 y Tabla 21.2.2).

    Correcciones clave respecto al código anterior:
      1. Se corrigió el error de signo cuando c < d' (acero de compresión trabajando a tracción):
         antes se restaba su contribución al momento en lugar de sumarla.
      2. Se respeta la compatibilidad de deformaciones del acero a tracción (fs = min(fy, Es*eps_t))
         en secciones sobre-reforzadas/controladas por compresión (ACI 318 Sec. 22.2.2).
      3. Se considera el descuento del concreto desplazado por el acero en compresión (0.85*f'c)
         únicamente cuando d' < a y el acero superior está efectivamente en compresión.
      4. Se usa el diámetro real del estribo (en lugar de fijar 9.5 mm) y ajuste por doble capa si aplica.
      5. Para Momento Probable Mpr (es_probable=True, ACI 318 Sec. 18.6.5.1): usa 1.25*fy y phi = 1.0.
    """
    if As_traccion <= 1e-9 or b_mm <= 0 or h_mm <= 0:
        return {
            "phi_Mn": 0.0,
            "Mn": 0.0,
            "phi": 0.0,
            "control": "Sin acero a tracción",
            "c": 0.0,
            "a": 0.0,
            "d": max(h_mm - rec_mm - diam_estribo - 8.0, 1.0),
            "d_prime": rec_mm + diam_estribo + 8.0,
            "eps_t": 0.0,
            "eps_ty": fy / ES_MPA,
            "rho": 0.0,
        }

    fy_eff = float(fy) * 1.25 if es_probable else float(fy)
    eps_ty_nom = float(fy) / ES_MPA  # ACI 318 Tabla 21.2.2 usa epsilon_ty = fy / Es

    # Ajuste del centroide si se requieren 2 capas de refuerzo (separación vertical 25 mm, ACI 318 Sec. 25.2.2)
    extra_capa = 0.0
    if capas_traccion >= 2:
        extra_capa = 0.5 * (25.0 + diam_traccion)

    d_prime = float(rec_mm) + float(diam_estribo) + (float(diam_compresion) / 2.0)
    d = float(h_mm) - (float(rec_mm) + float(diam_estribo) + (float(diam_traccion) / 2.0) + extra_capa)
    if d <= d_prime + 10.0:
        d = max(float(h_mm) * 0.75, d_prime + 15.0)

    b1 = beta1_aci318(fc)

    def fuerza_neta(c_val):
        """Retorna F(c) = C_concreto + C_acero_comp - T_acero_tracc (monótona creciente en c)."""
        a_val = min(b1 * c_val, float(h_mm))
        Cc = 0.85 * float(fc) * float(b_mm) * a_val

        # Acero en tracción (y = d)
        eps_s = EPS_CU * (d - c_val) / c_val
        fs = max(-fy_eff, min(fy_eff, ES_MPA * eps_s))
        Ts = float(As_traccion) * fs

        # Acero en zona de compresión (y = d')
        # eps_sc > 0 -> compresión; eps_sc < 0 -> tracción (ocurre cuando c < d')
        if As_compresion > 1e-9:
            eps_sc = EPS_CU * (c_val - d_prime) / c_val
            fs_p = max(-fy_eff, min(fy_eff, ES_MPA * eps_sc))
            if d_prime < a_val and fs_p > 0.0:
                Cs = float(As_compresion) * max(0.0, fs_p - 0.85 * float(fc))
            else:
                Cs = float(As_compresion) * fs_p
        else:
            Cs = 0.0

        return Cc + Cs - Ts, a_val, Cc, Cs, Ts, eps_s

    # Bisección robusta sobre eje neutro c en (1e-6, h_mm)
    lo, hi = 1e-6, float(h_mm)
    f_lo = fuerza_neta(lo)[0]
    f_hi = fuerza_neta(hi)[0]
    if f_lo * f_hi > 0:
        # Caso extremo degenerado: extender límite superior
        hi = float(h_mm) * 2.0
    c = 0.5 * (lo + hi)
    for _ in range(70):
        mid = 0.5 * (lo + hi)
        fm = fuerza_neta(mid)[0]
        if fm < 0.0:
            lo = mid
        else:
            hi = mid
        c = mid

    _, a, Cc, Cs, Ts, eps_t = fuerza_neta(c)

    # Equilibrio de momentos respecto al centroide del bloque de compresión (y = a/2):
    #   Mn = Ts * (d - a/2) - Cs * (d' - a/2)
    #   Nota: Si c < d' => Cs < 0 (tracción), entonces -Cs*(d' - a/2) > 0 (SUMA momento).
    #   Si c > d' => Cs > 0 (compresión), equivalente a Cc*(d - a/2) + Cs*(d - d').
    Mn_Nmm = max(0.0, Ts * (d - a / 2.0) - Cs * (d_prime - a / 2.0))
    Mn_kNm = Mn_Nmm / 1e6

    # Factor de reducción de resistencia phi (ACI 318-19/25 Tabla 21.2.2)
    if es_probable:
        phi = 1.0
        control = "Probable (1.25fy)"
    else:
        eps_tc = eps_ty_nom + 0.003
        if eps_t >= eps_tc - 1e-9:
            phi = 0.90
            control = "Controlado por Tracción"
        elif eps_t > eps_ty_nom:
            phi = 0.65 + 0.25 * (eps_t - eps_ty_nom) / 0.003
            control = "En Transición"
        else:
            phi = 0.65
            control = "Controlado por Compresión"

    return {
        "phi_Mn": phi * Mn_kNm,
        "Mn": Mn_kNm,
        "phi": phi,
        "control": control,
        "c": c,
        "a": a,
        "d": d,
        "d_prime": d_prime,
        "eps_t": eps_t,
        "eps_ty": eps_ty_nom,
        "rho": float(As_traccion) / (float(b_mm) * d) if (b_mm * d) > 0 else 0.0,
    }


def calcular_acero_requerido_flexion(
    Mu_kNm,
    b_mm,
    h_mm,
    fc,
    fy,
    rec_mm,
    diam_bar=15.9,
    diam_est=9.5,
    es_des=True,
):
    """
    Calcula el acero longitudinal requerido a flexión (As_req) para un momento mayorado Mu.
    Ref: ACI 318-19/25 Sec. 9.3.3.1 (controlado por tracción, phi = 0.90),
         Sec. 9.6.1.2 (As_min), Sec. 9.6.1.3 (regla 4/3*As_req para no-SMF),
         Sec. 18.6.3.1 (As_min obligatorio en toda sección y rho_max DES),
         Manual CSI ETABS Concrete Frame Design (Beam Flexural Design, doblemente reforzada).
    """
    Mu_abs = abs(float(Mu_kNm))
    d = float(h_mm) - (float(rec_mm) + float(diam_est) + float(diam_bar) / 2.0)
    d_prime = float(rec_mm) + float(diam_est) + float(diam_bar) / 2.0
    if d <= 20.0 or b_mm <= 0:
        return {
            "As_req_puro": 0.0,
            "As_min": 0.0,
            "As_max_singly": 0.0,
            "As_max_des": 0.0,
            "As_diseno": 0.0,
            "As_comp_req": 0.0,
            "doblemente_reforzada": False,
            "excede_max": False,
            "d": max(d, 1.0),
        }

    phi = 0.90  # ACI 318 Sec. 9.3.3.1: vigas no preesforzadas deben ser controladas por tracción
    b1 = beta1_aci318(fc)
    eps_ty = float(fy) / ES_MPA
    eps_tc = eps_ty + 0.003

    # Límites de cuantía
    r_min = rho_min_flexion_aci318(fc, fy)
    As_min = r_min * b_mm * d
    r_max_des = rho_max_des_aci318(fy)
    As_max_des = r_max_des * b_mm * d

    # Límite máximo simplemente reforzado controlado por tracción (ACI 318 Sec. 9.3.3.1 / Tabla 21.2.2)
    c_max = (EPS_CU / (EPS_CU + eps_tc)) * d
    a_max = b1 * c_max
    As_max_singly = (0.85 * fc * b_mm * a_max) / fy
    phi_Mn_max_singly_kNm = phi * As_max_singly * fy * (d - a_max / 2.0) / 1e6

    As_comp_req = 0.0
    doble = False
    if Mu_abs <= 1e-6:
        As_req_puro = 0.0
    elif Mu_abs <= phi_Mn_max_singly_kNm:
        Rn = (Mu_abs * 1e6) / (phi * b_mm * (d ** 2))
        rad = max(0.0, 1.0 - (2.0 * Rn) / (0.85 * fc))
        As_req_puro = (0.85 * fc / fy) * (1.0 - math.sqrt(rad)) * b_mm * d
    else:
        # Diseño doblemente reforzado (Manual ETABS / ACI 318 Sec. 9.3.3.1):
        # Se fija c = c_max para mantener eps_t = eps_ty + 0.003 (phi = 0.90) y se añade As' + As2.
        doble = True
        Mn_tot_Nmm = (Mu_abs * 1e6) / phi
        Mn1_Nmm = (phi_Mn_max_singly_kNm * 1e6) / phi
        Mn2_Nmm = max(0.0, Mn_tot_Nmm - Mn1_Nmm)
        brazo = max(d - d_prime, 20.0)
        As2 = Mn2_Nmm / (fy * brazo)
        eps_sc = EPS_CU * (c_max - d_prime) / c_max
        fs_prime = min(fy, max(0.0, ES_MPA * eps_sc))
        denom_c = max(fs_prime - (0.85 * fc if d_prime < a_max else 0.0), 10.0)
        As_comp_req = Mn2_Nmm / (denom_c * brazo)
        As_req_puro = As_max_singly + As2

    if es_des:
        # ACI 318 Sec. 18.6.3.1: En SMF/DES, As >= As_min (9.6.1.2) en TODA sección sup. e inf.
        As_diseno = max(As_req_puro, As_min)
    else:
        # ACI 318 Sec. 9.6.1.3: En vigas no sísmicas basta min(As_min, 4/3 * As_req)
        As_diseno = max(As_req_puro, min(As_min, (4.0 / 3.0) * As_req_puro))

    return {
        "As_req_puro": As_req_puro,
        "As_min": As_min,
        "As_max_singly": As_max_singly,
        "As_max_des": As_max_des,
        "As_diseno": As_diseno,
        "As_comp_req": As_comp_req,
        "doblemente_reforzada": doble,
        "excede_max": As_diseno > As_max_des + 1e-6,
        "d": d,
    }


# ================= 2. DISEÑO A TORSIÓN Y ACERO DE PIEL (ACI 318 Sec. 9.5.4, 9.6.4, 9.7.2.3, 9.7.5, 22.7) =================

def calcular_torsion_y_piel_aci318(
    Tu_kNm,
    Vu_kN,
    b_mm,
    h_mm,
    fc,
    fy,
    rec_mm,
    diam_est_mm=9.5,
    diam_long_mm=15.9,
    Nu_kN=0.0,
    modo_torsion="equilibrio",
    modo_distribucion="perimetro",
    lam=1.0,
    Vc_kN=None,
    s_est_mm=150.0,
    filas_piel_prov=0,
    tipo_piel_prov="#4",
):
    """
    Diseño y verificación completa a Torsión y Acero de Piel según ACI 318-19/25 y Manual ETABS.

    Hipótesis explícitas y referencias normativas:
      - Sección rectangular sólida de concreto de peso normal (lambda = 1.0 por defecto).
      - Factor de reducción de resistencia a torsión: phi_T = 0.75 (ACI 318 Tabla 21.2.1).
      - Ángulo de puntales de compresión: theta = 45° -> cot(theta) = 1.0 (ACI 318 Sec. 22.7.6.1.2(a) y ETABS).
      - Límite de esfuerzo del acero en torsión: fy, fyt <= 420 MPa (ACI 318 Sec. 22.7.2.2 y Manual ETABS).
      - Límite de sqrt(f'c): <= 8.3 MPa (ACI 318 Sec. 22.7.2.1).
      - Torsión de equilibrio vs compatibilidad (ACI 318 Sec. 22.7.3.1 / 22.7.3.2):
          * 'equilibrio' (por defecto, criterio ETABS sin redistribución): Tu_dis = Tu.
          * 'compatibilidad' (elemento estáticamente indeterminado): Tu_dis = min(Tu, phi_T * Tcr).
      - Distribución del acero longitudinal por torsión Al (criterio ACI 318 Sec. 9.7.5.1 + Manual ETABS):
          * ETABS reporta Al total por separado de la flexión; el diseñador debe adicionarlo al perímetro.
          * 'perimetro' (por defecto): proporcional al flujo de cortante uniforme alrededor de ph = 2*(x0+y0):
              - Cara superior: Al_top = Al * (x0 / ph)
              - Cara inferior: Al_bot = Al * (x0 / ph)
              - Caras laterales (ambas sumadas): Al_lat = Al * (2 * y0 / ph)  -> (y0/ph)*Al por cada cara lateral.
          * 'tercios': 1/3 superior, 1/3 inferior, 1/3 caras laterales (práctica simplificada de oficina).
      - Acero de piel por peralte (ACI 318 Sec. 9.7.2.3 y Tabla 24.3.2):
          * Obligatorio cuando h > 900 mm, independientemente de si existe torsión.
          * ETABS NO calcula automáticamente el acero de piel por peralte en tablas de vigas;
            debe suministrarse en ambas caras laterales a una separación vertical <= s_piel_max:
              s_piel_max = min(380*(280/fs) - 2.5*cc, 300*(280/fs)), con fs = (2/3)*fy.
          * En vigas sísmicas (inversión de momentos), se distribuye a lo largo de toda la altura libre
            entre las capas principales superior e inferior (y_libre = d - d').
          * El acero lateral suministrado satisface simultáneamente Al_lat (por torsión) y 9.7.2.3 (por h > 900 mm).
          * Conservadoramente, no se suma el acero de piel a la resistencia a flexión (ACI 318 Sec. 9.7.2.3).
    """
    Tu_abs = abs(float(Tu_kNm))
    Vu_abs = abs(float(Vu_kN))
    b = float(b_mm)
    h = float(h_mm)
    rec = float(rec_mm)
    dest = float(diam_est_mm)
    dlong = float(diam_long_mm)
    phi_T = 0.75  # ACI 318 Tabla 21.2.1

    sqrt_fc = sqrt_fc_limitado_cortante(fc)
    fy_t = min(float(fy), 420.0)   # ACI 318 Sec. 22.7.2.2
    fyt_t = min(float(fy), 420.0)  # ACI 318 Sec. 22.7.2.2

    d = max(h - (rec + dest + dlong / 2.0), 50.0)
    d_prime = rec + dest + dlong / 2.0
    y_libre = max(d - d_prime, 50.0)

    # Propiedades geométricas de torsión (ACI 318 Sec. 22.7.4 y 22.7.6.1.1)
    Acp = b * h
    pcp = 2.0 * (b + h)
    x0 = max(b - 2.0 * rec - dest, 40.0)
    y0 = max(h - 2.0 * rec - dest, 40.0)
    Aoh = x0 * y0
    ph = 2.0 * (x0 + y0)
    A0 = 0.85 * Aoh

    # Factor por carga axial (ACI 318 Tabla 22.7.4.1(a) y 22.7.5.1):
    # Nu positivo = compresión, negativo = tracción.
    Ag = b * h
    axial_ratio = 1.0 + (float(Nu_kN) * 1000.0) / max(0.33 * Ag * lam * sqrt_fc, 1e-6)
    f_axial = math.sqrt(max(0.0, axial_ratio))

    # Torsión umbral Tth y torsión de agrietamiento Tcr (ACI 318 Sec. 22.7.4.1 y 22.7.5.1, SI MPa)
    Tth_kNm = (0.083 * lam * sqrt_fc * (Acp ** 2 / pcp) * f_axial) / 1e6
    Tcr_kNm = (0.33 * lam * sqrt_fc * (Acp ** 2 / pcp) * f_axial) / 1e6
    phi_Tth = phi_T * Tth_kNm
    phi_Tcr = phi_T * Tcr_kNm

    requiere_torsion = Tu_abs >= phi_Tth - 1e-9

    # Torsión de diseño (equilibrio vs compatibilidad, ACI 318 Sec. 22.7.3)
    if not requiere_torsion:
        Tu_diseno = 0.0
    elif modo_torsion == "compatibilidad":
        Tu_diseno = min(Tu_abs, phi_Tcr)
    else:
        Tu_diseno = Tu_abs

    # Vc de referencia para chequeo de aplastamiento diagonal V+T (ACI 318 Sec. 22.7.7.1)
    if Vc_kN is None:
        Vc_ref_N = 0.17 * lam * sqrt_fc * b * d
    else:
        Vc_ref_N = max(0.0, float(Vc_kN) * 1000.0)

    # Chequeo de aplastamiento diagonal en sección sólida (ACI 318 Sec. 22.7.7.1(a))
    tau_v = (Vu_abs * 1000.0) / (b * d)
    tau_t = (Tu_diseno * 1e6 * ph) / (1.7 * (Aoh ** 2)) if requiere_torsion else 0.0
    tau_comb = math.hypot(tau_v, tau_t)
    tau_lim = phi_T * ((Vc_ref_N / (b * d)) + 0.66 * sqrt_fc)
    falla_aplastamiento = requiere_torsion and (tau_comb > tau_lim + 1e-6)

    # Refuerzo transversal y longitudinal requerido por torsión (ACI 318 Sec. 22.7.6.1 y 9.6.4.3)
    cot_theta = 1.0  # theta = 45° (ACI 318 Sec. 22.7.6.1.2(a))
    if requiere_torsion:
        # At / s (mm²/mm) para UNA rama del estribo cerrado perimetral
        At_s_req = (Tu_diseno * 1e6) / (phi_T * 2.0 * A0 * fyt_t * cot_theta)
        # Al calculado (ACI 318 Ec. 22.7.6.1b)
        Al_calc = At_s_req * ph * (fyt_t / fy_t) * (cot_theta ** 2)
        # Al mínimo (ACI 318 Sec. 9.6.4.3: el MENOR de (a) y (b))
        Al_min_a = (0.42 * sqrt_fc * Acp / fy_t) - (At_s_req * ph * (fyt_t / fy_t))
        Al_min_b = (0.42 * sqrt_fc * Acp / fy_t) - ((0.175 * b / fyt_t) * ph * (fyt_t / fy_t))
        Al_min = max(0.0, min(Al_min_a, Al_min_b))
        Al_req = max(Al_calc, Al_min)

        # Espaciamiento máximo de estribos cerrados por torsión (ACI 318 Sec. 9.7.6.3.3)
        s_max_tors_est_mm = min(ph / 8.0, 300.0)
        # Diámetro mínimo de barra longitudinal de torsión (ACI 318 Sec. 9.7.5.2)
        db_min_tors_mm = max(0.042 * float(s_est_mm), 10.0)
    else:
        At_s_req = 0.0
        Al_calc = 0.0
        Al_min = 0.0
        Al_req = 0.0
        s_max_tors_est_mm = 9999.0
        db_min_tors_mm = 0.0

    # Distribución de Al alrededor del perímetro (ACI 318 Sec. 9.7.5.1 / Criterio ETABS)
    if modo_distribucion == "tercios":
        frac_top = 1.0 / 3.0
        frac_bot = 1.0 / 3.0
        frac_lat = 1.0 / 3.0
    else:
        # Proporcional al perímetro cerrado ph = 2*x0 + 2*y0
        frac_top = x0 / ph
        frac_bot = x0 / ph
        frac_lat = (2.0 * y0) / ph

    Al_top = Al_req * frac_top
    Al_bot = Al_req * frac_bot
    Al_lat_total = Al_req * frac_lat  # Suma de ambas caras laterales

    # ---- ACERO DE PIEL POR PERALTE (ACI 318 Sec. 9.7.2.3 y Tabla 24.3.2) ----
    requiere_piel_peralte = h > 900.0 + 1e-6
    fs_serv = (2.0 / 3.0) * float(fy)  # ACI 318 Sec. 24.3.2.1
    cc_lat = rec + dest  # Recubrimiento libre desde cara lateral hasta barra de piel
    s_piel_max_mm = min(380.0 * (280.0 / fs_serv) - 2.5 * cc_lat, 300.0 * (280.0 / fs_serv))
    s_piel_max_mm = max(s_piel_max_mm, 100.0)

    # Número de filas laterales (por cada cara; cada fila aporta 2 barras: izq + der)
    filas_req_peralte = max(1, int(math.ceil(y_libre / s_piel_max_mm)) - 1) if requiere_piel_peralte else 0
    filas_req_tors_esp = max(0, int(math.ceil(y_libre / 300.0)) - 1) if requiere_torsion else 0
    # Si hay torsión y Al_lat_total > 0, se requiere al menos 1 fila lateral para alojar Al_lat
    filas_req_tors_area = 1 if (requiere_torsion and Al_lat_total > 1e-3) else 0
    filas_req_min = max(filas_req_peralte, filas_req_tors_esp, filas_req_tors_area)

    # Verificación del acero lateral / de piel suministrado
    filas_prov = max(0, int(filas_piel_prov))
    area_barra_piel = REBAR_DB.get(tipo_piel_prov, 129.0)
    db_piel = DIAMETROS_DB.get(tipo_piel_prov, 12.7)
    As_lat_prov = 2.0 * filas_prov * area_barra_piel  # 2 caras laterales

    s_lat_real_mm = y_libre / (filas_prov + 1) if filas_prov > 0 else y_libre
    s_lat_lim_mm = min(
        s_piel_max_mm if requiere_piel_peralte else 9999.0,
        300.0 if requiere_torsion else 9999.0,
    )

    cumple_piel_esp = (not requiere_piel_peralte and not requiere_torsion) or (s_lat_real_mm <= s_lat_lim_mm + 1.0)
    cumple_piel_area = (not requiere_torsion) or (As_lat_prov >= Al_lat_total - 1e-6)
    cumple_db_tors = (not requiere_torsion) or (filas_prov == 0 and Al_lat_total <= 1e-6) or (db_piel >= db_min_tors_mm - 0.5)

    # Capacidad torsional provista aproximada por acero lateral/longitudinal (informativa)
    # Nota: La capacidad real phi*Tn depende tanto de At/s (estribo) como de Al (longitudinal), ACI 318 Ec. 22.7.6.1.
    At_s_ref = (REBAR_DB.get("#3", 71.0) / max(float(s_est_mm), 1.0))
    Tn_est_kNm = (2.0 * A0 * At_s_ref * fyt_t * cot_theta) / 1e6
    phi_Tn_est = phi_T * Tn_est_kNm

    # Estado global de torsión y piel
    motivos = []
    if falla_aplastamiento:
        motivos.append("FALLA SECCIÓN (V+T > lím. 22.7.7.1)")
    if requiere_torsion and not cumple_piel_area:
        motivos.append(f"As_lat ({As_lat_prov:.0f}) < Al_lat ({Al_lat_total:.0f} mm²)")
    if (requiere_piel_peralte or requiere_torsion) and not cumple_piel_esp:
        motivos.append(f"s_lat ({s_lat_real_mm:.0f}) > s_max ({s_lat_lim_mm:.0f} mm)")
    if requiere_torsion and not cumple_db_tors:
        motivos.append(f"db_piel ({db_piel:.1f}) < db_min ({db_min_tors_mm:.1f} mm)")

    if not requiere_torsion and not requiere_piel_peralte:
        estado = "NO REQ."
    elif not motivos:
        estado = "OK"
    else:
        estado = "FALLA"

    return {
        "Tu": Tu_abs,
        "Tu_diseno": Tu_diseno,
        "Tth": Tth_kNm,
        "phi_Tth": phi_Tth,
        "Tcr": Tcr_kNm,
        "phi_Tcr": phi_Tcr,
        "phi_T": phi_T,
        "requiere_torsion": requiere_torsion,
        "modo_torsion": modo_torsion,
        "modo_distribucion": modo_distribucion,
        "Acp": Acp,
        "pcp": pcp,
        "x0": x0,
        "y0": y0,
        "Aoh": Aoh,
        "ph": ph,
        "A0": A0,
        "tau_comb": tau_comb,
        "tau_lim": tau_lim,
        "falla_aplastamiento": falla_aplastamiento,
        "At_s_req": At_s_req,
        "s_max_tors_est_mm": s_max_tors_est_mm,
        "Al_calc": Al_calc,
        "Al_min": Al_min,
        "Al_req": Al_req,
        "Al_top": Al_top,
        "Al_bot": Al_bot,
        "Al_lat_total": Al_lat_total,
        "db_min_tors_mm": db_min_tors_mm,
        "requiere_piel_peralte": requiere_piel_peralte,
        "s_piel_max_mm": s_piel_max_mm,
        "s_lat_lim_mm": s_lat_lim_mm if s_lat_lim_mm < 9000 else 0.0,
        "s_lat_real_mm": s_lat_real_mm,
        "filas_req_min": filas_req_min,
        "filas_prov": filas_prov,
        "tipo_piel": tipo_piel_prov,
        "As_lat_prov": As_lat_prov,
        "cumple_piel_esp": cumple_piel_esp,
        "cumple_piel_area": cumple_piel_area,
        "cumple_db_tors": cumple_db_tors,
        "phi_Tn_est": phi_Tn_est,
        "estado": estado,
        "motivos": motivos,
    }


def autodisenar_piel_tramo(res_torsion, b_mm, h_mm, rec_mm, diam_est_mm=9.5, diam_long_mm=15.9):
    """
    Propone automáticamente (filas_por_cara, tipo_barra) de acero lateral/de piel que
    satisface ACI 318 Sec. 9.7.2.3 (h > 900 mm) y Sec. 9.7.5 (torsión Al_lat, s <= 300 mm, db_min).
    """
    if not res_torsion["requiere_torsion"] and not res_torsion["requiere_piel_peralte"]:
        return 0, "#4"

    filas_min = max(1, int(res_torsion["filas_req_min"]))
    Al_lat_req = float(res_torsion["Al_lat_total"])
    db_min = max(float(res_torsion["db_min_tors_mm"]), 12.0 if res_torsion["requiere_piel_peralte"] else 9.5)

    # Elegir calibre mínimo normativo (en práctica profesional #4 o #5 para piel)
    candidatos = [t for t in ["#3", "#4", "#5", "#6", "#7", "#8"] if DIAMETROS_DB[t] >= db_min - 0.5]
    if not candidatos:
        candidatos = ["#4", "#5", "#6"]
    # Preferir al menos #4 para rigidez constructiva si es viga profunda o torsión apreciable
    if (res_torsion["requiere_piel_peralte"] or Al_lat_req > 150.0) and "#3" in candidatos and len(candidatos) > 1:
        candidatos = [t for t in candidatos if t != "#3"]

    # Buscar combinación más económica (menor área que cumpla filas_min y Al_lat_req)
    mejor = None
    for filas in range(filas_min, min(filas_min + 5, 8)):
        for tipo in candidatos:
            area_tot = 2.0 * filas * REBAR_DB[tipo]
            if area_tot >= Al_lat_req - 1e-6:
                costo = area_tot + filas * 25.0  # penalizar ligeramente exceso de filas
                if mejor is None or costo < mejor[0]:
                    mejor = (costo, filas, tipo)
                break
    if mejor:
        return mejor[1], mejor[2]
    return filas_min, "#5"


# ================= 3. DISEÑO A CORTANTE (ACI 318 Cap. 9, 18.6.4, 18.6.5, 21.2.4, 22.5) =================

def calcular_zona_cortante_aci318(zona_info):
    """
    Evalúa una zona de cortante (Conf_Izq, Conf_Der, Conf_Traslapo, Centro) según
    ACI 318-19/25 y Manual de Diseño de Concreto de ETABS.

    Correcciones normativas implementadas respecto a la versión anterior:
      1. Altura efectiva real d = h - (rec + d_est + d_long/2) en lugar de h - 60 mm fijo.
      2. Factor phi: ACI 318 Tabla 21.2.1 y Sec. 21.2.4.1 -> phi = 0.75 para vigas SMF diseñadas
         por capacidad Ve (18.6.5.1), porque Vn >= Ve excede el cortante de fluencia nominal;
         se mantiene opción explícita phi_sismico = 0.60 (preferencia ETABS phi_s,seismic / DES conservador).
         Antes se ataba erróneamente phi = 0.60 a la condición Vc = 0.
      3. Anulación de Vc (ACI 318 Sec. 18.6.5.2): aplica ÚNICAMENTE en zonas de confinamiento de
         extremos (2h, Sec. 18.6.4.1), NO en zonas de traslapo centrales (Conf_Traslapo).
      4. Vc según ACI 318-19/25 Tabla 22.5.5.1 incluyendo efecto de fuerza axial (tracción reduce Vc)
         y límite superior de sqrt(f'c) <= 8.3 MPa (Sec. 22.5.3.1).
      5. Límite máximo de cortante del acero Vs <= 0.66*sqrt(f'c)*bw*d (ACI 318 Sec. 22.5.1.2)
         para detectar falla por aplastamiento del alma.
      6. Refuerzo mínimo transversal Av,min/s (ACI 318 Tabla 9.6.3.4 / Sec. 9.6.4.2):
         max(0.062*sqrt(f'c)*bw/fyt, 0.35*bw/fyt).
      7. Espaciamientos máximos normativos completos:
         - Zona 2h (ACI 318 Sec. 18.6.4.4): min(d/4, 6*db_long_min [o 5*db si Grado 550], 150 mm).
         - Zona de traslapo (ACI 318 Sec. 18.6.3.3): min(d/4, 100 mm).
         - Zona central (ACI 318 Sec. 18.6.4.6 y Tabla 9.7.6.2.2): d/2 (o min(d/4, 300 mm) si Vs > 0.33*sqrt(f'c)*bw*d).
         - Si hay torsión activa (ACI 318 Sec. 9.7.6.3.3): adicionalmente s <= min(ph/8, 300 mm).
      8. Superposición de cortante + torsión (ACI 318 Sec. 9.5.4.3): (Av + 2*At)/s y chequeo de rama perimetral.
    """
    b_w_mm = float(zona_info["b_w"])
    h_mm = float(zona_info["h"])
    rec_mm = float(zona_info.get("rec_mm", 40.0))
    fc = float(zona_info["fc"])
    fy = float(zona_info["fy"])
    lam = float(zona_info.get("lambda", 1.0))

    ramas = int(zona_info.get("ramas", 2))
    tipo_est = str(zona_info.get("tipo_est", "#3"))
    diam_fleje = DIAMETROS_DB.get(tipo_est, 9.5)
    area_barra_est = REBAR_DB.get(tipo_est, 71.0)

    db_long_max = float(zona_info.get("db_long_max", 15.9))
    db_long_min = float(zona_info.get("db_long_min", 15.9))
    d_mm = max(h_mm - (rec_mm + diam_fleje + db_long_max / 2.0), 50.0)

    Ve_diseno = float(zona_info.get("Vu_analisis", 0.0))
    Vu_env = float(zona_info.get("Vu_env", Ve_diseno))
    Vp = float(zona_info.get("Vp", 0.0))
    # Pu_comp: compresión axial mayorada positiva (kN) para chequeo 18.6.5.2(b)
    Pu_comp = float(zona_info.get("Pu_comp", zona_info.get("Pu", 0.0)))
    # Nu_min: carga axial algebraica más desfavorable (kN; <0 si hay tracción) para Vc (Tabla 22.5.5.1)
    Nu_min_kN = float(zona_info.get("Nu_min", 0.0))
    Ag = b_w_mm * h_mm

    nombre_z = str(zona_info.get("nombre", ""))
    is_conf_extremo = ("Conf_Izq" in nombre_z) or ("Conf_Der" in nombre_z)
    is_conf_traslapo = "Traslapo" in nombre_z

    # Factor phi (ACI 318 Tabla 21.2.1 y Sec. 21.2.4.1 / Preferencia ETABS)
    usar_phi_060 = bool(zona_info.get("usar_phi_sismico_060", False))
    phi = 0.60 if (usar_phi_060 and (is_conf_extremo or Vp > 1e-6)) else 0.75

    sqrt_fc = sqrt_fc_limitado_cortante(fc)

    # Vc según ACI 318-19/25 Tabla 22.5.5.1(a) (con Av >= Av,min)
    # Si hay tracción axial (Nu_min < 0), se reduce Vc; si no, conservadoramente Nu = 0 (evita sobreestimar por carga axial variable)
    nu_eff_N = min(0.0, Nu_min_kN * 1000.0)
    vc_stress = max(0.0, 0.17 * lam * sqrt_fc + nu_eff_N / (6.0 * Ag))
    vc_stress = min(vc_stress, 0.42 * lam * sqrt_fc)
    Vc_calc = (vc_stress * b_w_mm * d_mm) / 1000.0  # kN

    # Anulación de Vc en zonas de rótula plástica 2h (ACI 318 Sec. 18.6.5.2)
    limite_axial_kN = (Ag * fc / 20.0) / 1000.0
    cond_vc_cero = (
        is_conf_extremo
        and Vp >= (0.5 * Ve_diseno - 1e-6)
        and Ve_diseno > 1e-6
        and Pu_comp < limite_axial_kN
        and bool(zona_info.get("sin_vc_conf", True))
    )
    Vc = 0.0 if cond_vc_cero else Vc_calc

    phi_Vc = phi * Vc
    Vs_req = max(0.0, (Ve_diseno - phi_Vc) / phi)

    # Límite máximo de resistencia a cortante del acero (ACI 318 Sec. 22.5.1.2)
    Vs_max = (0.66 * sqrt_fc * b_w_mm * d_mm) / 1000.0
    falla_seccion_v = Vs_req > Vs_max + 1e-6

    # Datos de torsión acoplados (si existen en la zona)
    At_s_req = float(zona_info.get("At_s_req", 0.0))
    torsion_activa = At_s_req > 1e-9
    ph_mm = float(zona_info.get("ph_mm", 2.0 * (max(b_w_mm - 2 * rec_mm - diam_fleje, 40.0) + max(h_mm - 2 * rec_mm - diam_fleje, 40.0))))
    falla_aplast_vt = bool(zona_info.get("falla_aplastamiento_vt", False))

    # Límite de fyt según ACI 318 Tabla 20.2.2.4a (420 MPa en torsión 22.7.2.2; hasta 550 MPa en cortante puro)
    fyt_eff = min(fy, 420.0) if torsion_activa else min(fy, 550.0)

    # Espaciamientos máximos normativos (mm)
    if is_conf_extremo:
        # ACI 318-19/25 Sec. 18.6.4.4: menor de d/4, 6*db (Grado 420) o 5*db (Grado 550), y 150 mm
        k_db = 6.0 if fy <= 420.0 + 1e-6 else 5.0
        s_norma_mm = min(d_mm / 4.0, k_db * db_long_min, 150.0)
    elif is_conf_traslapo:
        # ACI 318-19/25 Sec. 18.6.3.3: menor de d/4 y 100 mm
        s_norma_mm = min(d_mm / 4.0, 100.0)
    else:
        # Zona central: ACI 318 Sec. 18.6.4.6 (s <= d/2) y Tabla 9.7.6.2.2
        s_norma_mm = min(d_mm / 2.0, 600.0)
        Vs_umbral = (0.33 * sqrt_fc * b_w_mm * d_mm) / 1000.0
        if Vs_req > Vs_umbral:
            s_norma_mm = min(s_norma_mm, d_mm / 4.0, 300.0)

    if torsion_activa:
        # ACI 318 Sec. 9.7.6.3.3: estribos cerrados por torsión <= min(ph/8, 300 mm)
        s_norma_mm = min(s_norma_mm, ph_mm / 8.0, 300.0)

    # Relación Av/s requerida (cortante + 2*At/s torsión + mínimo normativo Tabla 9.6.3.4 / Sec. 9.6.4.2)
    Av_s_cort = (Vs_req * 1000.0) / (fyt_eff * d_mm) if Vs_req > 0 else 0.0
    Av_s_min = max(0.062 * sqrt_fc * b_w_mm / fyt_eff, 0.35 * b_w_mm / fyt_eff)
    Av_2At_s_req = max(Av_s_cort + 2.0 * At_s_req, Av_s_min)

    Av = ramas * area_barra_est  # mm²
    s_calc_comb = (Av / Av_2At_s_req) if Av_2At_s_req > 1e-9 else s_norma_mm
    # Verificación de la rama externa cerrada para torsión (solo el estribo perimetral cerrado resiste torsión)
    s_calc_tors_hoop = (area_barra_est / At_s_req) if torsion_activa else 9999.0

    s_req_mm = min(s_calc_comb, s_calc_tors_hoop, s_norma_mm)
    s_req_cm = s_req_mm / 10.0

    # Verificación de la separación colocada
    s_col_cm = float(zona_info.get("s_col_cm", 10.0))
    s_col_mm = s_col_cm * 10.0
    if s_col_mm > 0:
        Av_s_prov = Av / s_col_mm
        Av_s_disp_cort = max(0.0, Av_s_prov - 2.0 * At_s_req)
        Vs_prov = (Av_s_disp_cort * fyt_eff * d_mm) / 1000.0
        hoop_ok = (not torsion_activa) or ((area_barra_est / s_col_mm) >= At_s_req - 1e-6)
    else:
        Av_s_prov = 0.0
        Vs_prov = 0.0
        hoop_ok = False

    phi_Vn = phi * (Vc + Vs_prov)

    # Evaluación del estado final
    if falla_seccion_v or falla_aplast_vt:
        estado = "FALLA SECCIÓN"
    elif s_col_mm <= 0 or phi_Vn < Ve_diseno - 1e-4 or Av_s_prov < Av_2At_s_req - 1e-6 or not hoop_ok:
        estado = "FALLA V+T" if torsion_activa else "FALLA"
    elif s_col_mm > s_norma_mm + 0.5:
        estado = "FALLA s>s_max"
    else:
        estado = "OK"

    dcr_v = (Ve_diseno / phi_Vn) if phi_Vn > 1e-6 else (9.99 if Ve_diseno > 1e-6 else 0.0)

    zona_info.update({
        "d_mm": d_mm,
        "V_diseno": Ve_diseno,
        "Vu_env": Vu_env,
        "phi": phi,
        "Vc": Vc,
        "Vc_anulado": cond_vc_cero,
        "Vs_req": Vs_req,
        "Vs_max": Vs_max,
        "Vs_prov": Vs_prov,
        "Av_s_req": Av_2At_s_req,
        "Av_s_min": Av_s_min,
        "At_s_req": At_s_req,
        "s_norma_cm": s_norma_mm / 10.0,
        "s_req_cm": s_req_cm,
        "phi_Vn": phi_Vn,
        "dcr": dcr_v,
        "falla_seccion": falla_seccion_v or falla_aplast_vt,
        "estado": estado,
    })
    return zona_info


def autodisenar_una_zona_cortante(zona_info, s_min_cm=7.5, cal_min="#3", cal_max="#6"):
    """
    Selecciona automáticamente calibre (respetando preferencias min/max), ramas (2 -> 3 -> 4 -> 6)
    y separación práctica (múltiplos de 0.5 cm o 1 cm) para cumplir ACI 318 con la solución más económica.
    """
    b_mm = float(zona_info.get("b_w", 300.0))
    ramas_candidatas = [2, 3, 4] if b_mm <= 400.0 else [2, 3, 4, 6]
    calibres_est = _rango_calibres(cal_min, cal_max, CALIBRES_FLEJES)
    mejor = None

    for tipo in calibres_est:
        for ramas in ramas_candidatas:
            prueba = dict(zona_info)
            prueba["tipo_est"] = tipo
            prueba["ramas"] = ramas
            # Primer paso: calcular s_req_cm
            prueba["s_col_cm"] = 10.0
            res = calcular_zona_cortante_aci318(prueba)
            s_req = res["s_req_cm"]
            if s_req >= s_min_cm - 1e-6:
                # Redondear hacia abajo a múltiplo de 0.5 cm (o 1 cm si s >= 10 cm)
                if s_req >= 10.0:
                    s_col = math.floor(s_req)
                else:
                    s_col = math.floor(s_req * 2.0) / 2.0
                s_col = max(s_min_cm, min(s_col, math.floor(res["s_norma_cm"] * 2.0) / 2.0))
                prueba["s_col_cm"] = s_col
                res_fin = calcular_zona_cortante_aci318(prueba)
                if res_fin["estado"] == "OK":
                    mejor = (tipo, ramas, s_col)
                    break
        if mejor:
            break

    if mejor:
        zona_info["tipo_est"], zona_info["ramas"], zona_info["s_col_cm"] = mejor
    else:
        # Fallback: intentar hasta s >= 5.0 cm con mayor calibre/ramas
        encontrado = False
        for tipo in CALIBRES_FLEJES:
            for ramas in [2, 3, 4, 6]:
                prueba = dict(zona_info)
                prueba["tipo_est"] = tipo
                prueba["ramas"] = ramas
                prueba["s_col_cm"] = 5.0
                res = calcular_zona_cortante_aci318(prueba)
                if res["s_req_cm"] >= 5.0 - 1e-6:
                    s_col = max(5.0, math.floor(res["s_req_cm"] * 2.0) / 2.0)
                    zona_info["tipo_est"] = tipo
                    zona_info["ramas"] = ramas
                    zona_info["s_col_cm"] = s_col
                    encontrado = True
                    break
            if encontrado:
                break
        if not encontrado:
            zona_info["tipo_est"] = "#4"
            zona_info["ramas"] = 4
            zona_info["s_col_cm"] = 5.0

    return calcular_zona_cortante_aci318(zona_info)


# ================= 4. VERIFICACIÓN INTEGRAL DEL EJE Y DESPIECE AUTOMÁTICO INTELIGENTE =================

def _interp_1d(x, xs, ys):
    """Interpolación lineal segura en arreglos ordenados."""
    if not xs or not ys:
        return 0.0
    if x <= xs[0]:
        return float(ys[0])
    if x >= xs[-1]:
        return float(ys[-1])
    for i in range(len(xs) - 1):
        if xs[i] <= x <= xs[i + 1]:
            dx = xs[i + 1] - xs[i]
            if abs(dx) < 1e-9:
                return float(ys[i])
            return float(ys[i]) + (float(ys[i + 1]) - float(ys[i])) * (x - xs[i]) / dx
    return float(ys[-1])


def obtener_viga_en_x(x, vigas_graficas):
    """Retorna el diccionario del tramo de viga correspondiente a la coordenada x."""
    if not vigas_graficas:
        return {"x_ini": 0.0, "x1": 0.0, "x2": 1.0, "L": 1.0, "w_izq": 0.0, "w_der": 0.0, "B": 0.30, "H": 0.45, "fc": 21.0, "fy": 420.0}
    for v in vigas_graficas:
        x1 = float(v.get("x1", v.get("x_ini", 0.0)))
        x2 = float(v.get("x2", x1 + float(v.get("L", 0.0))))
        if x1 - 1e-4 <= x <= x2 + 1e-4:
            return v
    if x < float(vigas_graficas[0].get("x1", vigas_graficas[0].get("x_ini", 0.0))):
        return vigas_graficas[0]
    return vigas_graficas[-1]


def calcular_limites_anclaje_extremos(columnas_graficas, L_total, rec_mm=40.0):
    """
    Calcula las coordenadas físicas reales [x_bar_ini, x_bar_fin] para barras ancladas
    desde el recubrimiento de la cara exterior del apoyo izquierdo hasta el recubrimiento
    de la cara exterior del apoyo derecho (en metros, respecto al eje del apoyo inicial x=0):
      x_bar_ini = x_apoyo_izq - w_izq / 2 + rec   (redondeado hacia adentro al cm -> rec >= rec_mm)
      x_bar_fin = x_apoyo_der + w_der / 2 - rec   (redondeado hacia adentro al cm -> rec >= rec_mm)
    """
    rec_m = max(0.0, float(rec_mm) / 1000.0)
    x_bar_ini = 0.0
    x_bar_fin = float(L_total)
    if columnas_graficas:
        cols_ord = sorted(columnas_graficas, key=lambda c: float(c.get("x", 0.0)))
        c0 = cols_ord[0]
        cn = cols_ord[-1]
        x0 = float(c0.get("x", 0.0))
        xn = float(cn.get("x", L_total))
        w0 = float(c0.get("w", c0.get("B", 0.0)))
        wn = float(cn.get("w", cn.get("B", 0.0)))
        if w0 > 2.0 * rec_m + 0.02:
            raw_i = x0 - w0 / 2.0 + rec_m
            x_bar_ini = round(math.ceil(raw_i * 100.0 - 1e-9) / 100.0, 2)
        if wn > 2.0 * rec_m + 0.02:
            raw_f = xn + wn / 2.0 - rec_m
            x_bar_fin = round(math.floor(raw_f * 100.0 + 1e-9) / 100.0, 2)
        if x_bar_fin <= x_bar_ini + 0.20:
            x_bar_ini, x_bar_fin = 0.0, float(L_total)
    return x_bar_ini, x_bar_fin


def factor_desarrollo_barra_en_x(
    b,
    x,
    fc=21.0,
    fy=420.0,
    lam=1.0,
    ext_hook_izq=0.0,
    ext_hook_der=0.0,
):
    """
    Calcula el factor de desarrollo efectivo (0.0 a 1.0) de un bastón en la coordenada x
    según ACI 318 Sec. 25.4.1 / 25.4.2 / 18.8.5.1:
      - En extremos rectos (sin gancho): rampa lineal 0 -> 1.0 en la longitud ld(db, fc, fy, cara).
      - En extremos con gancho estándar a 90° (g > 0.05 m): desarrollo en ldh(db, fc, fy) medido
        directamente desde la coordenada física real del gancho (x1 / x2 en el recubrimiento de la
        cara exterior del apoyo extremo).
      - Para barras 'Continuo' (empalmadas con traslapo Clase B y ancladas en extremos): 1.0.
    """
    x1, x2 = float(b["x1"]), float(b["x2"])
    if x < x1 - 1e-6 or x > x2 + 1e-6:
        return 0.0
    if b.get("rol") == "Continuo":
        return 1.0

    db = DIAMETROS_DB.get(b.get("tipo", "#5"), 15.9)
    cara = b.get("cara", "Inferior")
    ld_m = longitud_desarrollo_traccion_m(db, fc, fy, cara=cara, lam=lam)
    ldh_m, _ = longitud_gancho_sismico_m(db, fc, fy, lam=lam)

    g1 = float(b.get("g_ini", 0.0))
    g2 = float(b.get("g_fin", 0.0))

    d_izq = max(0.0, x - x1) + (max(0.0, float(ext_hook_izq)) if g1 > 0.05 else 0.0)
    d_der = max(0.0, x2 - x) + (max(0.0, float(ext_hook_der)) if g2 > 0.05 else 0.0)

    l_req_izq = max(ldh_m, 0.12) if g1 > 0.05 else max(ld_m, 0.30)
    l_req_der = max(ldh_m, 0.12) if g2 > 0.05 else max(ld_m, 0.30)

    f_izq = min(1.0, d_izq / l_req_izq)
    f_der = min(1.0, d_der / l_req_der)
    return min(f_izq, f_der)


def calcular_ext_hooks_columnas(columnas_graficas, rec_mm=40.0):
    """
    Mantenida por compatibilidad de API: al anclarse las barras en sus coordenadas físicas reales
    [x_apoyo_izq - w/2 + rec, x_apoyo_der + w/2 - rec], el empotramiento ya está contenido en (x - x1) y (x2 - x).
    """
    return 0.0, 0.0


def obtener_acero_efectivo_en_x(
    x,
    barras,
    considerar_rampa_ld=False,
    fc=21.0,
    fy=420.0,
    ext_hook_izq=0.0,
    ext_hook_der=0.0,
):
    """
    Retorna áreas efectivas (sin duplicar empalmes de barras continuas), diámetros extremos y
    número de barras en la coordenada x.
    Si considerar_rampa_ld=True, escala el aporte de cada bastón por su grado de desarrollo
    real en x (0 -> 100% en ld o ldh, ACI 318 Sec. 25.4.2 / 9.7.3), conservando además
    'As_sup_bruto' y 'As_inf_bruto' para chequeos físicos de cuantía máxima y congestión.
    """
    As_sup_cont, As_sup_bast, As_sup_bast_bruto = 0.0, 0.0, 0.0
    As_inf_cont, As_inf_bast, As_inf_bast_bruto = 0.0, 0.0, 0.0
    d_sup_max, d_inf_max = 0.0, 0.0
    d_sup_min, d_inf_min = 999.0, 999.0
    n_sup_cont, n_sup_bast = 0, 0
    n_inf_cont, n_inf_bast = 0, 0

    for b in barras:
        if float(b["x1"]) - 1e-6 <= x <= float(b["x2"]) + 1e-6:
            area = float(b.get("area", int(b["cant"]) * REBAR_DB.get(b["tipo"], 200.0)))
            diam = DIAMETROS_DB.get(b["tipo"], 15.9)
            cant = int(b["cant"])
            f_des = (
                factor_desarrollo_barra_en_x(
                    b, x, fc=fc, fy=fy, ext_hook_izq=ext_hook_izq, ext_hook_der=ext_hook_der
                )
                if considerar_rampa_ld
                else 1.0
            )
            if b["cara"] == "Superior":
                if b["rol"] == "Continuo":
                    if area > As_sup_cont:
                        As_sup_cont = area
                        n_sup_cont = cant
                else:
                    As_sup_bast += area * f_des
                    As_sup_bast_bruto += area
                    n_sup_bast += cant
                d_sup_max = max(d_sup_max, diam)
                d_sup_min = min(d_sup_min, diam)
            elif b["cara"] == "Inferior":
                if b["rol"] == "Continuo":
                    if area > As_inf_cont:
                        As_inf_cont = area
                        n_inf_cont = cant
                else:
                    As_inf_bast += area * f_des
                    As_inf_bast_bruto += area
                    n_inf_bast += cant
                d_inf_max = max(d_inf_max, diam)
                d_inf_min = min(d_inf_min, diam)

    return {
        "As_sup": As_sup_cont + As_sup_bast,
        "As_inf": As_inf_cont + As_inf_bast,
        "As_sup_bruto": As_sup_cont + As_sup_bast_bruto,
        "As_inf_bruto": As_inf_cont + As_inf_bast_bruto,
        "d_sup_max": d_sup_max if d_sup_max > 0 else 15.9,
        "d_inf_max": d_inf_max if d_inf_max > 0 else 15.9,
        "d_sup_min": d_sup_min if d_sup_min < 900 else 15.9,
        "d_inf_min": d_inf_min if d_inf_min < 900 else 15.9,
        "n_sup": n_sup_cont + n_sup_bast,
        "n_inf": n_inf_cont + n_inf_bast,
        "n_sup_cont": n_sup_cont,
        "n_inf_cont": n_inf_cont,
    }


def detectar_traslapos_continuos(barras):
    """Detecta todos los empalmes por traslapo entre barras 'Continuo' de la misma cara."""
    traslapos = []
    for i, b1 in enumerate(barras):
        if b1.get("rol") != "Continuo":
            continue
        for j in range(i + 1, len(barras)):
            b2 = barras[j]
            if b2.get("rol") != "Continuo" or b1.get("cara") != b2.get("cara"):
                continue
            ox1 = max(float(b1["x1"]), float(b2["x1"]))
            ox2 = min(float(b1["x2"]), float(b2["x2"]))
            if ox2 > ox1 + 0.02:
                db_max = max(DIAMETROS_DB.get(b1["tipo"], 15.9), DIAMETROS_DB.get(b2["tipo"], 15.9))
                traslapos.append({
                    "cara": b1["cara"],
                    "x1": ox1,
                    "x2": ox2,
                    "L": ox2 - ox1,
                    "db_max": db_max,
                    "ids": (b1.get("id"), b2.get("id")),
                })
    return traslapos


def obtener_zonas_prohibidas_traslapo(vigas_graficas, columnas_graficas):
    """
    Retorna lista de intervalos prohibidos para traslapos según ACI 318 Sec. 18.6.3.3:
      (a) Dentro de los nudos (columnas).
      (b) En una distancia 2h medida desde la cara del apoyo.
    """
    prohibidas = []
    for col in columnas_graficas or []:
        cx = float(col.get("x", 0.0))
        cw = float(col.get("w", 0.0))
        if cw > 0.01:
            prohibidas.append((cx - cw / 2.0, cx + cw / 2.0, "Nudo/Columna"))
    for v in vigas_graficas or []:
        x_ini = float(v.get("x_ini", v.get("x1", 0.0)))
        L = float(v.get("L", 0.0))
        H = float(v.get("H", 0.45))
        w_i = float(v.get("w_izq", 0.0))
        w_d = float(v.get("w_der", 0.0))
        face_i = x_ini + w_i / 2.0
        face_d = x_ini + L - w_d / 2.0
        if face_d > face_i:
            L_conf = min(2.0 * H, (face_d - face_i) / 2.0)
            prohibidas.append((face_i, face_i + L_conf, "Zona 2h Izq"))
            prohibidas.append((face_d - L_conf, face_d, "Zona 2h Der"))
    return prohibidas


def verificar_flexion_eje_completo(
    vigas_graficas,
    columnas_graficas,
    envolventes_tramos,
    barras,
    rec_mm=40.0,
    diam_est_mm=9.5,
    datos_torsion=None,
    es_des=True,
    n_pts=250,
    considerar_rampa_ld=True,
):
    """
    Verificación normativa integral de flexión de todo el eje de vigas (ACI 318 + ETABS).
    Incluye evaluación de desarrollo gradual de bastones (rampa ld / ldh según ACI 318 Sec. 9.7.3 y 25.4.2)
    y verificación de anclaje de ganchos ldh en columnas extremas (Sec. 18.8.5.1).
    Retorna curvas de capacidad (desarrollada y bruta), DCR máximo, alertas clasificadas y estado global.
    """
    if not vigas_graficas:
        return {
            "pts_x": [],
            "cap_pos": [],
            "cap_neg": [],
            "cap_pos_bruta": [],
            "cap_neg_bruta": [],
            "mu_pos_eval": [],
            "mu_neg_eval": [],
            "dcr_max": 0.0,
            "cumple_demanda": True,
            "cumple_cuantias": True,
            "cumple_18_6_3_2": True,
            "cumple_traslapos": True,
            "alertas_criticas": [],
            "alertas_norma": [],
            "advertencias_geom": [],
            "estado": "SIN DATOS",
        }

    L_total = max(float(v.get("x2", v.get("x_ini", 0.0) + v.get("L", 0.0))) for v in vigas_graficas)
    if L_total <= 0:
        L_total = 1.0

    pts_x = [i * (L_total / float(n_pts)) for i in range(n_pts + 1)]
    cap_pos, cap_neg = [], []
    cap_pos_bruta, cap_neg_bruta = [], []
    mu_pos_eval, mu_neg_eval = [], []

    alertas_criticas = []
    alertas_norma = []
    advertencias_geom = []
    seen_msgs = set()

    def add_msg(lista, msg):
        if msg not in seen_msgs:
            seen_msgs.add(msg)
            lista.append(msg)

    dcr_max = 0.0
    falla_demanda_top = False
    falla_demanda_bot = False
    peor_top = (0.0, 0.0, 0.0)  # (deficit, x, Mu)
    peor_bot = (0.0, 0.0, 0.0)
    falla_rho_min = False
    falla_rho_max = False
    falla_ductilidad = False

    # Mapa de Al_top / Al_bot por tramo (si torsión activa)
    al_por_tramo = {}
    for dt in (datos_torsion or []):
        al_por_tramo[dt.get("viga_idx", 0)] = (
            float(dt.get("Al_top", 0.0)),
            float(dt.get("Al_bot", 0.0)),
            bool(dt.get("requiere_torsion", False)),
        )

    ext_hook_izq, ext_hook_der = calcular_ext_hooks_columnas(columnas_graficas, rec_mm)

    # 1. Evaluar punto a punto a lo largo del eje (usando la sección REAL de cada tramo)
    for x in pts_x:
        v_idx = 0
        v_cur = vigas_graficas[0]
        for idx_v, v in enumerate(vigas_graficas):
            x1v = float(v.get("x1", v.get("x_ini", 0.0)))
            x2v = float(v.get("x2", x1v + float(v.get("L", 0.0))))
            if x1v - 1e-4 <= x <= x2v + 1e-4:
                v_idx = idx_v
                v_cur = v
                break

        b_mm = float(v_cur.get("B", 0.30)) * 1000.0
        h_mm = float(v_cur.get("H", 0.45)) * 1000.0
        fc = float(v_cur.get("fc", 21.0))
        fy = float(v_cur.get("fy", 420.0))

        x1v = float(v_cur.get("x1", v_cur.get("x_ini", 0.0)))
        x2v = float(v_cur.get("x2", x1v + float(v_cur.get("L", 0.0))))
        face_i = x1v + float(v_cur.get("w_izq", 0.0)) / 2.0
        face_d = x2v - float(v_cur.get("w_der", 0.0)) / 2.0
        en_luz_libre = (face_i - 1e-3 <= x <= face_d + 1e-3)

        ac = obtener_acero_efectivo_en_x(
            x, barras, considerar_rampa_ld=considerar_rampa_ld, fc=fc, fy=fy,
            ext_hook_izq=ext_hook_izq, ext_hook_der=ext_hook_der
        )
        As_sup, As_inf = ac["As_sup"], ac["As_inf"]
        As_sup_bruto, As_inf_bruto = ac["As_sup_bruto"], ac["As_inf_bruto"]
        d_sup, d_inf = ac["d_sup_max"], ac["d_inf_max"]

        # Detectar si necesita 2 capas por ancho de viga (ACI 318 Sec. 25.2.1)
        capas_sup = 2 if ac["n_sup"] > max_barras_en_capa(b_mm, rec_mm, diam_est_mm, d_sup) else 1
        capas_inf = 2 if ac["n_inf"] > max_barras_en_capa(b_mm, rec_mm, diam_est_mm, d_inf) else 1

        # Capacidad REAL desarrollada (con rampa ld en extremos de bastones, ACI 318 Sec. 9.7.3 / 25.4.2)
        res_neg = calcular_capacidad_flexion_detallada(
            As_sup, As_inf, b_mm, h_mm, d_sup, d_inf, fc, fy, rec_mm,
            diam_estribo=diam_est_mm, capas_traccion=capas_sup
        )
        res_pos = calcular_capacidad_flexion_detallada(
            As_inf, As_sup, b_mm, h_mm, d_inf, d_sup, fc, fy, rec_mm,
            diam_estribo=diam_est_mm, capas_traccion=capas_inf
        )

        # Capacidad bruta (sin rampa) para referencia física de cuantía máxima y ductilidad
        if considerar_rampa_ld and (abs(As_sup_bruto - As_sup) > 1.0 or abs(As_inf_bruto - As_inf) > 1.0):
            res_neg_b = calcular_capacidad_flexion_detallada(
                As_sup_bruto, As_inf_bruto, b_mm, h_mm, d_sup, d_inf, fc, fy, rec_mm,
                diam_estribo=diam_est_mm, capas_traccion=capas_sup
            )
            res_pos_b = calcular_capacidad_flexion_detallada(
                As_inf_bruto, As_sup_bruto, b_mm, h_mm, d_inf, d_sup, fc, fy, rec_mm,
                diam_estribo=diam_est_mm, capas_traccion=capas_inf
            )
        else:
            res_neg_b, res_pos_b = res_neg, res_pos

        cap_neg.append(res_neg["phi_Mn"])
        cap_pos.append(res_pos["phi_Mn"])
        cap_neg_bruta.append(res_neg_b["phi_Mn"])
        cap_pos_bruta.append(res_pos_b["phi_Mn"])

        # Momentos demandados en x (solo dentro de la luz libre entre caras de columnas)
        mu_neg_x = 0.0
        mu_pos_x = 0.0
        if en_luz_libre and envolventes_tramos and v_idx < len(envolventes_tramos):
            tr = envolventes_tramos[v_idx]
            if tr.get("x"):
                mu_neg_x = abs(min(0.0, _interp_1d(x, tr["x"], tr["m_neg"])))
                mu_pos_x = max(0.0, _interp_1d(x, tr["x"], tr["m_pos"]))
        mu_neg_eval.append(mu_neg_x)
        mu_pos_eval.append(mu_pos_x)

        if en_luz_libre:
            # Chequeo phi*Mn_desarrollado >= Mu (incluye desarrollo ld de bastones)
            if mu_neg_x > 1e-4:
                dcr_n = (mu_neg_x / res_neg["phi_Mn"]) if res_neg["phi_Mn"] > 1e-6 else 9.99
                dcr_max = max(dcr_max, dcr_n)
                if res_neg["phi_Mn"] < mu_neg_x - 0.05:
                    falla_demanda_top = True
                    deficit = mu_neg_x - res_neg["phi_Mn"]
                    if deficit > peor_top[0]:
                        peor_top = (deficit, x, mu_neg_x)

            if mu_pos_x > 1e-4:
                dcr_p = (mu_pos_x / res_pos["phi_Mn"]) if res_pos["phi_Mn"] > 1e-6 else 9.99
                dcr_max = max(dcr_max, dcr_p)
                if res_pos["phi_Mn"] < mu_pos_x - 0.05:
                    falla_demanda_bot = True
                    deficit = mu_pos_x - res_pos["phi_Mn"]
                    if deficit > peor_bot[0]:
                        peor_bot = (deficit, x, mu_pos_x)

            # Cuantías mínima y máxima (ACI 318 Sec. 9.6.1.2 y 18.6.3.1)
            r_min = rho_min_flexion_aci318(fc, fy)
            r_max = rho_max_des_aci318(fy)
            if res_neg_b["rho"] < r_min - 1e-5:
                falla_rho_min = True
            if res_pos_b["rho"] < r_min - 1e-5:
                falla_rho_min = True
            if res_neg_b["rho"] > r_max + 1e-5 or res_pos_b["rho"] > r_max + 1e-5:
                falla_rho_max = True

            # Ductilidad controlada por tracción (ACI 318 Sec. 9.3.3.1 y Tabla 21.2.2)
            if (As_sup_bruto > 0 and res_neg_b["control"] != "Controlado por Tracción") or (
                As_inf_bruto > 0 and res_pos_b["control"] != "Controlado por Tracción"
            ):
                falla_ductilidad = True

            # Chequeo combinado Flexión + Torsión longitudinal (ACI 318 Sec. 9.5.4.3)
            al_top, al_bot, req_tors = al_por_tramo.get(v_idx, (0.0, 0.0, False))
            if req_tors:
                req_sup = calcular_acero_requerido_flexion(mu_neg_x, b_mm, h_mm, fc, fy, rec_mm, d_sup, diam_est_mm, es_des)["As_req_puro"]
                req_inf = calcular_acero_requerido_flexion(mu_pos_x, b_mm, h_mm, fc, fy, rec_mm, d_inf, diam_est_mm, es_des)["As_req_puro"]
                if As_sup < req_sup + al_top - 2.0:
                    add_msg(
                        alertas_criticas,
                        f"❌ Flexión+Torsión Top (V{v_idx+1}, X={x:.2f}m): As_des={As_sup:.0f} < As_flex+Al_top={req_sup+al_top:.0f} mm² (ACI 9.5.4.3)",
                    )
                if As_inf < req_inf + al_bot - 2.0:
                    add_msg(
                        alertas_criticas,
                        f"❌ Flexión+Torsión Bot (V{v_idx+1}, X={x:.2f}m): As_des={As_inf:.0f} < As_flex+Al_bot={req_inf+al_bot:.0f} mm² (ACI 9.5.4.3)",
                    )

    if falla_demanda_top:
        add_msg(
            alertas_criticas,
            f"❌ DEFICIT FLEXIÓN (-) Top en X={peor_top[1]:.2f}m: Mu={peor_top[2]:.1f} kN·m > φMn={peor_top[2]-peor_top[0]:.1f} kN·m (ACI 9.5.1.1)",
        )
    if falla_demanda_bot:
        add_msg(
            alertas_criticas,
            f"❌ DEFICIT FLEXIÓN (+) Bot en X={peor_bot[1]:.2f}m: Mu={peor_bot[2]:.1f} kN·m > φMn={peor_bot[2]-peor_bot[0]:.1f} kN·m (ACI 9.5.1.1)",
        )
    if falla_rho_min:
        add_msg(alertas_norma, "⚠️ Cuantía inferior a ρ_min en alguna sección (ACI 318 Sec. 9.6.1.2 / 18.6.3.1).")
    if falla_rho_max:
        add_msg(alertas_norma, "⚠️ Cuantía excede ρ_max DES (0.025 Gr.420 / 0.020 Gr.550, ACI 318 Sec. 18.6.3.1).")
    if falla_ductilidad:
        add_msg(alertas_norma, "⚠️ Sección no controlada por tracción (εt < εty+0.003, ACI 318 Sec. 9.3.3.1).")

    # 2. Verificación por tramo: ACI 318 Sec. 18.6.3.1 (2 barras continuas), 18.6.3.2 (relaciones de momentos), 18.6.2.1 (geometría)
    cumple_18_6_3_2 = True
    for idx_v, v in enumerate(vigas_graficas):
        b_mm = float(v.get("B", 0.30)) * 1000.0
        h_mm = float(v.get("H", 0.45)) * 1000.0
        fc = float(v.get("fc", 21.0))
        fy = float(v.get("fy", 420.0))
        x1v = float(v.get("x1", v.get("x_ini", 0.0)))
        x2v = float(v.get("x2", x1v + float(v.get("L", 0.0))))
        face_i = x1v + float(v.get("w_izq", 0.0)) / 2.0
        face_d = x2v - float(v.get("w_der", 0.0)) / 2.0
        Ln = face_d - face_i
        if Ln <= 0.05:
            continue

        d_approx = h_mm - rec_mm - diam_est_mm - 8.0
        # Chequeo geométrico SMF (ACI 318 Sec. 18.6.2.1)
        if Ln * 1000.0 < 4.0 * d_approx:
            add_msg(advertencias_geom, f"ℹ️ V{idx_v+1}: Ln={Ln:.2f}m < 4d={4*d_approx/1000:.2f}m (ACI 18.6.2.1(a)).")
        if b_mm < max(0.3 * h_mm, 250.0) - 1e-3:
            add_msg(advertencias_geom, f"ℹ️ V{idx_v+1}: bw={b_mm:.0f}mm < max(0.3h, 250mm)={max(0.3*h_mm,250):.0f}mm (ACI 18.6.2.1(b)).")

        # Chequeo >= 2 barras continuas arriba y abajo (ACI 318 Sec. 18.6.3.1)
        xm_span = 0.5 * (face_i + face_d)
        ac_mid = obtener_acero_efectivo_en_x(xm_span, barras)
        if ac_mid["n_sup_cont"] < 2 or ac_mid["n_inf_cont"] < 2:
            add_msg(alertas_norma, f"⚠️ V{idx_v+1}: Requiere mínimo 2 barras continuas superior e inferior (ACI 18.6.3.1).")

        # Chequeo de relaciones de capacidad de momento PROVISTA (ACI 318 Sec. 18.6.3.2)
        if es_des:
            ac_i = obtener_acero_efectivo_en_x(
                face_i + 0.01, barras, considerar_rampa_ld=considerar_rampa_ld, fc=fc, fy=fy,
                ext_hook_izq=ext_hook_izq, ext_hook_der=ext_hook_der
            )
            ac_d = obtener_acero_efectivo_en_x(
                face_d - 0.01, barras, considerar_rampa_ld=considerar_rampa_ld, fc=fc, fy=fy,
                ext_hook_izq=ext_hook_izq, ext_hook_der=ext_hook_der
            )
            Mn_i_neg = calcular_capacidad_flexion_detallada(ac_i["As_sup"], ac_i["As_inf"], b_mm, h_mm, ac_i["d_sup_max"], ac_i["d_inf_max"], fc, fy, rec_mm, diam_est_mm)["Mn"]
            Mn_i_pos = calcular_capacidad_flexion_detallada(ac_i["As_inf"], ac_i["As_sup"], b_mm, h_mm, ac_i["d_inf_max"], ac_i["d_sup_max"], fc, fy, rec_mm, diam_est_mm)["Mn"]
            Mn_d_neg = calcular_capacidad_flexion_detallada(ac_d["As_sup"], ac_d["As_inf"], b_mm, h_mm, ac_d["d_sup_max"], ac_d["d_inf_max"], fc, fy, rec_mm, diam_est_mm)["Mn"]
            Mn_d_pos = calcular_capacidad_flexion_detallada(ac_d["As_inf"], ac_d["As_sup"], b_mm, h_mm, ac_d["d_inf_max"], ac_d["d_sup_max"], fc, fy, rec_mm, diam_est_mm)["Mn"]

            # En cada cara del nudo: Mn+ >= 0.5 * Mn- (tolerancia 2% por redondeo de barras)
            if Mn_i_neg > 1.0 and Mn_i_pos < 0.5 * Mn_i_neg * 0.98:
                cumple_18_6_3_2 = False
                add_msg(alertas_norma, f"⚠️ V{idx_v+1} Cara Izq: Mn+ ({Mn_i_pos:.1f}) < 0.5·Mn- ({0.5*Mn_i_neg:.1f} kN·m) (ACI 18.6.3.2).")
            if Mn_d_neg > 1.0 and Mn_d_pos < 0.5 * Mn_d_neg * 0.98:
                cumple_18_6_3_2 = False
                add_msg(alertas_norma, f"⚠️ V{idx_v+1} Cara Der: Mn+ ({Mn_d_pos:.1f}) < 0.5·Mn- ({0.5*Mn_d_neg:.1f} kN·m) (ACI 18.6.3.2).")

            # En cualquier sección del tramo: Mn+, Mn- >= 0.25 * max(Mn_caras)
            M_max_cara = max(Mn_i_neg, Mn_i_pos, Mn_d_neg, Mn_d_pos)
            if M_max_cara > 1.0:
                for k_s in range(1, 10):
                    xs_chk = face_i + (Ln * k_s / 10.0)
                    ac_s = obtener_acero_efectivo_en_x(
                        xs_chk, barras, considerar_rampa_ld=considerar_rampa_ld, fc=fc, fy=fy,
                        ext_hook_izq=ext_hook_izq, ext_hook_der=ext_hook_der
                    )
                    Mn_s_neg = calcular_capacidad_flexion_detallada(ac_s["As_sup"], ac_s["As_inf"], b_mm, h_mm, ac_s["d_sup_max"], ac_s["d_inf_max"], fc, fy, rec_mm, diam_est_mm)["Mn"]
                    Mn_s_pos = calcular_capacidad_flexion_detallada(ac_s["As_inf"], ac_s["As_sup"], b_mm, h_mm, ac_s["d_inf_max"], ac_s["d_sup_max"], fc, fy, rec_mm, diam_est_mm)["Mn"]
                    if Mn_s_neg < 0.25 * M_max_cara * 0.98 or Mn_s_pos < 0.25 * M_max_cara * 0.98:
                        cumple_18_6_3_2 = False
                        add_msg(alertas_norma, f"⚠️ V{idx_v+1}: Capacidad en luz < 0.25·Mn_max_cara ({0.25*M_max_cara:.1f} kN·m) (ACI 18.6.3.2).")
                        break

    # 3. Verificación de ubicación y longitud de traslapos (ACI 318 Sec. 18.6.3.3 y 25.5.2.1)
    traslapos = detectar_traslapos_continuos(barras)
    zonas_proh = obtener_zonas_prohibidas_traslapo(vigas_graficas, columnas_graficas)
    cumple_traslapos = True
    for tr in traslapos:
        tx1, tx2 = tr["x1"], tr["x2"]
        v_tr = obtener_viga_en_x(0.5 * (tx1 + tx2), vigas_graficas)
        lst_req = longitud_traslapo_clase_b_m(tr["db_max"], v_tr.get("fc", 21.0), v_tr.get("fy", 420.0), tr["cara"])
        if tr["L"] < lst_req - 0.02:
            cumple_traslapos = False
            add_msg(alertas_norma, f"⚠️ Traslapo {tr['cara']} ({tx1:.2f}-{tx2:.2f}m): L={tr['L']:.2f}m < lst_ClaseB={lst_req:.2f}m (ACI 25.5.2.1).")
        if es_des:
            for zx1, zx2, zdesc in zonas_proh:
                if min(tx2, zx2) - max(tx1, zx1) > 0.03:
                    cumple_traslapos = False
                    add_msg(alertas_criticas, f"❌ Traslapo {tr['cara']} ({tx1:.2f}-{tx2:.2f}m) invade {zdesc} ({zx1:.2f}-{zx2:.2f}m) - PROHIBIDO (ACI 18.6.3.3).")
                    break

    # 4. Chequeo de desarrollo de gancho ldh en columnas extremas (ACI 318 Sec. 18.8.5.1)
    if columnas_graficas and barras:
        c_ini = min(columnas_graficas, key=lambda c: float(c.get("x", 0.0)))
        c_fin = max(columnas_graficas, key=lambda c: float(c.get("x", 0.0)))
        for c_ext, es_izq in [(c_ini, True), (c_fin, False)]:
            w_col = float(c_ext.get("w", 0.0))
            if w_col <= 0.05:
                continue
            esp_disp = w_col - (rec_mm / 1000.0) - 0.02
            v_ext = vigas_graficas[0] if es_izq else vigas_graficas[-1]
            fc_e, fy_e = float(v_ext.get("fc", 21.0)), float(v_ext.get("fy", 420.0))
            for b in barras:
                tiene_g = (float(b.get("g_ini", 0.0)) > 0.05 and abs(float(b["x1"]) - float(c_ext["x"])) <= w_col) if es_izq else (
                    float(b.get("g_fin", 0.0)) > 0.05 and abs(float(b["x2"]) - float(c_ext["x"])) <= w_col
                )
                if tiene_g:
                    db_b = DIAMETROS_DB.get(b["tipo"], 15.9)
                    ldh_req, _ = longitud_gancho_sismico_m(db_b, fc_e, fy_e)
                    if ldh_req > esp_disp + 0.02:
                        add_msg(
                            advertencias_geom,
                            f"ℹ️ Apoyo {'Izq' if es_izq else 'Der'} (w={w_col*100:.0f}cm): gancho {b['tipo']} requiere ldh={ldh_req*100:.0f}cm > disponible {esp_disp*100:.0f}cm (ACI 18.8.5.1).",
                        )

    cumple_demanda = not falla_demanda_top and not falla_demanda_bot and not any("Flexión+Torsión" in a for a in alertas_criticas)
    cumple_cuantias = (not falla_rho_min) and (not falla_rho_max) and (not falla_ductilidad)

    if not alertas_criticas and not alertas_norma:
        estado = "OK"
    elif not alertas_criticas:
        estado = "ADVERTENCIA"
    else:
        estado = "FALLA"

    return {
        "pts_x": pts_x,
        "cap_pos": cap_pos,
        "cap_neg": cap_neg,
        "cap_pos_bruta": cap_pos_bruta,
        "cap_neg_bruta": cap_neg_bruta,
        "mu_pos_eval": mu_pos_eval,
        "mu_neg_eval": mu_neg_eval,
        "dcr_max": dcr_max,
        "cumple_demanda": cumple_demanda,
        "cumple_cuantias": cumple_cuantias,
        "cumple_18_6_3_2": cumple_18_6_3_2,
        "cumple_traslapos": cumple_traslapos,
        "alertas_criticas": alertas_criticas,
        "alertas_norma": alertas_norma,
        "advertencias_geom": advertencias_geom,
        "estado": estado,
    }


# ================= 5. GENERADOR AUTOMÁTICO DE DESPIECE INICIAL CON LÓGICA DE DISEÑADOR =================

def _calibres_baston_armonicos(tipo_cont, calibres_bast_base, armonia="menor_o_igual"):
    """
    Filtra los calibres permitidos para bastones según la regla de armonía con las barras continuas
    (criterio de diseñador estructural / ETABS Detailing Preferences):
      - "mismo_calibre": usa exactamente el mismo calibre que el acero continuo.
      - "menor_o_igual": db_bast <= db_cont y máximo 1 calibre inferior (evita saltos bruscos y
                         evita bastones más gruesos que la corrida continua).
      - "salto_1":       |idx_bast - idx_cont| <= 1 respecto al calibre continuo.
      - "libre":         cualquier calibre dentro de [calibre_min_bast, calibre_max_bast].
    """
    orden = CALIBRES_LONG_ESTANDAR
    base = list(calibres_bast_base or orden)
    if tipo_cont not in orden:
        return base
    idx_c = orden.index(tipo_cont)

    if armonia == "mismo_calibre":
        return [tipo_cont]
    if armonia == "menor_o_igual":
        res = [c for c in base if c in orden and (idx_c - 1) <= orden.index(c) <= idx_c]
        if not res:
            res = [c for c in base if c in orden and orden.index(c) <= idx_c]
        return res or [tipo_cont]
    if armonia == "salto_1":
        res = [c for c in base if c in orden and abs(orden.index(c) - idx_c) <= 1]
        return res or [tipo_cont]
    return base


def _es_arreglo_simetrico(cant_cont, cant_bast):
    """Retorna True si la combinación (cant_cont + cant_bast) es fácilmente simétrica en la sección."""
    if cant_bast <= 0:
        return True
    # Arreglos clásicos simétricos: (2c+1b=3), (2c+2b=4), (2c+3b=5), (3c+2b=5), (4c+1b=5), (4c+2b=6), (3c+3b=6)
    if cant_cont % 2 == 0:
        return True
    return (cant_bast % 2 == 0) or (cant_bast == cant_cont)


def _seleccionar_combinacion_barras(
    As_objetivo,
    b_mm,
    rec_mm=40.0,
    diam_est_mm=9.5,
    min_barras=2,
    max_barras_total=8,
    calibres_permitidos=None,
    calibre_preferido=None,
    barras_existentes=0,
    db_existente_mm=0.0,
    preferir_una_capa=True,
    preferir_simetria=True,
    tipo_continuo=None,
):
    """
    Elige la combinación (cant, tipo) más balanceada que cumple As >= As_objetivo,
    respetando espaciamiento libre en 1 capa preferiblemente (considerando barras continuas
    ya existentes en la misma cara), simetría de armado y armonía de calibres.
    """
    if calibres_permitidos is None:
        calibres_permitidos = list(CALIBRES_LONG_ESTANDAR)

    idx_cont = CALIBRES_LONG_ESTANDAR.index(tipo_continuo) if tipo_continuo in CALIBRES_LONG_ESTANDAR else None

    mejor = None
    for tipo in calibres_permitidos:
        area_u = REBAR_DB[tipo]
        db = DIAMETROS_DB[tipo]
        db_ctrl = max(db, float(db_existente_mm or 0.0))
        max_1capa = max_barras_en_capa(b_mm, rec_mm, diam_est_mm, db_ctrl)
        for cant in range(min_barras, max_barras_total + 1):
            area_tot = cant * area_u
            if area_tot >= As_objetivo - 1e-6:
                n_tot = cant + int(barras_existentes)
                capas = 1 if n_tot <= max_1capa else 2
                if n_tot > max_1capa * 2:
                    continue
                penal_capas = (0.0 if capas == 1 else 210.0) if preferir_una_capa else (0.0 if capas == 1 else 60.0)
                penal_pref = -35.0 if (calibre_preferido and tipo == calibre_preferido) else 0.0
                penal_sim = 0.0
                if preferir_simetria and barras_existentes > 0 and not _es_arreglo_simetrico(barras_existentes, cant):
                    penal_sim = 35.0
                penal_salto = 0.0
                if idx_cont is not None and tipo in CALIBRES_LONG_ESTANDAR:
                    diff = CALIBRES_LONG_ESTANDAR.index(tipo) - idx_cont
                    if diff > 0:
                        penal_salto = 140.0 * diff  # Penalizar bastón más grueso que continuo
                    elif diff < 0:
                        penal_salto = 22.0 * abs(diff)  # Ligera preferencia por unificar diámetro
                penal_cant = cant * 10.0
                score = area_tot + penal_capas + penal_pref + penal_sim + penal_salto + penal_cant
                if mejor is None or score < mejor[0]:
                    mejor = (score, cant, tipo, area_tot, capas)
                break
    if mejor:
        return mejor[1], mejor[2]
    # Fallback ampliando cantidad/calibre si el rango restringido no alcanzó el área pico
    cal_fb = calibres_permitidos[-1] if calibres_permitidos else "#6"
    cant_fb = max(min_barras, min(max_barras_total, int(math.ceil(As_objetivo / REBAR_DB[cal_fb]))))
    return cant_fb, cal_fb


def _elegir_continuo_y_baston_optimo(
    As_cont_min_req,
    As_pico,
    b_mm,
    rec_mm,
    diam_est_mm,
    fc,
    fy,
    w_col_ext_m,
    prefs,
):
    """
    Optimización conjunta de acero CONTINUO + BASTÓN PICO con criterio de diseñador estructural:
      1. Evita el defecto típico de colocar barras continuas mínimas (#4/#5) y luego compensar
         con bastones enormes (#7/#8).
      2. Dimensiona el acero continuo para absorber al menos 'fraccion_continuo' del pico de demanda
         (por defecto 50%, estilo ETABS Detailing Preferences), garantizando además As_min y ACI 18.6.3.2.
      3. Verifica simultáneamente que exista un bastón armónico ('armonia_calibres') que cubra
         el remanente (As_pico - As_cont) con buena constructibilidad (1 capa si es posible, simetría,
         y verificación de anclaje ldh en columnas extremas según ACI 318 Sec. 18.8.5.1).
    """
    calibres_cont = _rango_calibres(prefs["calibre_min_cont"], prefs["calibre_max_cont"])
    calibres_bast_base = _rango_calibres(prefs["calibre_min_bast"], prefs["calibre_max_bast"])
    armonia = prefs["armonia_calibres"]
    frac_c = float(prefs["fraccion_continuo"])
    min_c = int(prefs["min_barras_cont"])
    max_c = int(prefs["max_barras_cont"])
    max_b = int(prefs["max_barras_bast"])
    pref_1capa = bool(prefs["preferir_una_capa"])
    pref_sim = bool(prefs["preferir_simetria"])
    chk_ldh = bool(prefs["verificar_ldh_columna"])
    pref_cal = str(prefs.get("calibre_pref_cont", "Auto"))

    As_cont_target = max(As_cont_min_req, frac_c * As_pico)
    # Si el usuario pidió 100% continuo (>=0.99), cubrir todo el pico con barras continuas
    forzar_todo_cont = (frac_c >= 0.99)
    As_hard_min = max(As_cont_min_req, As_pico) if forzar_todo_cont else As_cont_min_req

    mejor = None
    for tipo_c in calibres_cont:
        area_u_c = REBAR_DB[tipo_c]
        db_c = DIAMETROS_DB[tipo_c]
        idx_c = CALIBRES_LONG_ESTANDAR.index(tipo_c) if tipo_c in CALIBRES_LONG_ESTANDAR else 1
        max_1c_solo = max_barras_en_capa(b_mm, rec_mm, diam_est_mm, db_c)

        # Chequeo de anclaje por gancho a 90° en columna extrema (ACI 318 Sec. 18.8.5.1)
        penal_ldh = 0.0
        if chk_ldh and w_col_ext_m > 0.15:
            ldh_c, _ = longitud_gancho_sismico_m(db_c, fc, fy)
            disp_col = w_col_ext_m - rec_mm / 1000.0 - 0.02
            if ldh_c > disp_col + 0.005:
                penal_ldh = 480.0 + 1800.0 * (ldh_c - disp_col)

        calibres_b_ok = _calibres_baston_armonicos(tipo_c, calibres_bast_base, armonia)

        for cant_c in range(min_c, max_c + 1):
            if cant_c > max_1c_solo * 2:
                continue
            As_c = cant_c * area_u_c
            if As_c < As_hard_min - 1e-6:
                continue

            As_rem = max(0.0, As_pico - As_c)

            # Evaluar mejor bastón armónico para el remanente pico (si se necesita)
            mejor_bast = None
            if As_rem <= 15.0:
                mejor_bast = (0.0, 0, tipo_c, 0.0)
            else:
                for tipo_b in calibres_b_ok:
                    area_u_b = REBAR_DB[tipo_b]
                    db_b = DIAMETROS_DB[tipo_b]
                    idx_b = CALIBRES_LONG_ESTANDAR.index(tipo_b) if tipo_b in CALIBRES_LONG_ESTANDAR else idx_c
                    max_1c_tot = max_barras_en_capa(b_mm, rec_mm, diam_est_mm, max(db_c, db_b))
                    for cant_b in range(1, max_b + 1):
                        As_b = cant_b * area_u_b
                        if As_b >= As_rem - 1e-6:
                            n_tot = cant_c + cant_b
                            if n_tot > max_1c_tot * 2:
                                continue
                            penal_2c = (0.0 if n_tot <= max_1c_tot else 220.0) if pref_1capa else (0.0 if n_tot <= max_1c_tot else 60.0)
                            penal_sim_b = 0.0 if (not pref_sim or _es_arreglo_simetrico(cant_c, cant_b)) else 32.0
                            penal_arm_b = 0.0 if tipo_b == tipo_c else (160.0 * (idx_b - idx_c) if idx_b > idx_c else 25.0)
                            sc_b = 0.38 * As_b + penal_2c + penal_sim_b + penal_arm_b + 10.0 * cant_b
                            if mejor_bast is None or sc_b < mejor_bast[0]:
                                mejor_bast = (sc_b, cant_b, tipo_b, As_b)
                            break

            if mejor_bast is None:
                # Ningún bastón armónico alcanza a cubrir As_rem -> esta corrida continua es insuficiente
                continue

            sc_b, cant_b, tipo_b, As_b = mejor_bast

            # Penalización por quedar por debajo de la fracción objetivo de acero continuo
            penal_frac = 0.0
            if As_c < As_cont_target:
                penal_frac = 2.4 * (As_cont_target - As_c)
            elif As_pico > As_cont_min_req * 1.25 and As_c > 1.35 * As_cont_target:
                penal_frac = 0.30 * (As_c - 1.35 * As_cont_target)

            penal_cont_2c = (0.0 if cant_c <= max_1c_solo else 380.0) if pref_1capa else 0.0
            penal_pref = -180.0 if (pref_cal != "Auto" and tipo_c == pref_cal) else 0.0
            penal_cant_c = 12.0 * cant_c

            score_tot = As_c + sc_b + penal_frac + penal_cont_2c + penal_ldh + penal_pref + penal_cant_c
            if mejor is None or score_tot < mejor[0]:
                mejor = (score_tot, cant_c, tipo_c, cant_b, tipo_b)

    if mejor is not None:
        return mejor[1], mejor[2]

    # Fallback relajado si restricciones de usuario (ej. max_barras_cont muy bajo para momento extremo) no dejaron candidatos
    return _seleccionar_combinacion_barras(
        As_cont_target,
        b_mm,
        rec_mm,
        diam_est_mm,
        min_barras=min_c,
        max_barras_total=max(max_c, 6),
        calibres_permitidos=calibres_cont,
        calibre_preferido=pref_cal if pref_cal != "Auto" else None,
        preferir_una_capa=pref_1capa,
        preferir_simetria=pref_sim,
    )


def _modular_barras_continuas_fuera_2h(
    L_tot,
    L_com,
    L_tras,
    g_val,
    cara,
    vigas_graficas,
    columnas_graficas,
    x_ini_barra=0.0,
    x_fin_barra=None,
    redondeo_m=0.05,
):
    """
    Parte una corrida longitudinal continua de longitud L_tot en tramos comerciales <= L_com,
    ubicando CADA traslapo estrictamente dentro de las zonas permitidas (fuera de nudos y 2h,
    ACI 318 Sec. 18.6.3.3).

    Lógica de diseñador:
      - Cara Superior: prefiere traslapar cerca del CENTRO del vano (donde el momento negativo es mínimo).
      - Cara Inferior: prefiere traslapar cerca del borde de la zona no confinada (justo fuera de 2h,
        donde el momento positivo es menor que en el centro del vano).
    """
    if x_fin_barra is None:
        x_fin_barra = L_tot
    step_r = max(0.05, float(redondeo_m or 0.05))

    # 1. Construir ventanas seguras para traslapos (fuera de nudos y zonas 2h)
    ventanas_seguras = []
    for v in vigas_graficas or []:
        x1v = float(v.get("x1", v.get("x_ini", 0.0)))
        L = float(v.get("L", 0.0))
        H = float(v.get("H", 0.45))
        w_i = float(v.get("w_izq", 0.0))
        w_d = float(v.get("w_der", 0.0))
        face_i = x1v + w_i / 2.0
        face_d = x1v + L - w_d / 2.0
        z_izq = face_i + 2.0 * H
        z_der = face_d - 2.0 * H
        # Margen constructivo de 5 cm dentro de la zona libre de 2h si hay holgura
        if z_der - z_izq >= L_tras + 0.15:
            z_izq += 0.05
            z_der -= 0.05
        if z_der - z_izq >= L_tras + 0.02:
            ventanas_seguras.append((z_izq, z_der))

    ventanas_seguras.sort()

    tramos = []
    pos_x = round(x_ini_barra, 2)
    is_first = True
    guard = 0

    while pos_x < x_fin_barra - 1e-4 and guard < 40:
        guard += 1
        g_i = g_val if is_first else 0.0
        alcance_max = pos_x + L_com - g_i

        # ¿Llega hasta el extremo final de la viga con gancho final?
        if alcance_max - g_val >= x_fin_barra - 1e-4:
            tramos.append((round(pos_x, 2), round(x_fin_barra, 2), round(g_i, 2), round(g_val, 2)))
            break

        # Buscar la ventana segura más lejana que quepa dentro de [pos_x + L_tras, alcance_max]
        mejor_corte = None
        for w1, w2 in reversed(ventanas_seguras):
            fin_lim = min(w2, alcance_max)
            ini_lim = max(w1, pos_x + 0.30)
            if fin_lim - ini_lim >= L_tras - 1e-4:
                if cara == "Superior":
                    centro = 0.5 * (ini_lim + fin_lim)
                    s_ini = max(ini_lim, min(fin_lim - L_tras, centro - 0.5 * L_tras))
                else:
                    s_ini = fin_lim - L_tras
                    if fin_lim < w2 - 0.05 and ini_lim + L_tras <= fin_lim:
                        s_ini = ini_lim
                s_ini = round(s_ini / step_r) * step_r
                if s_ini + L_tras > fin_lim + 1e-4:
                    s_ini = math.floor((fin_lim - L_tras) / step_r + 1e-9) * step_r
                if s_ini < ini_lim - 1e-4:
                    s_ini = math.ceil(ini_lim / step_r - 1e-9) * step_r
                s_fin = round(s_ini + L_tras, 2)
                if s_fin <= w2 + 0.03 and s_ini >= w1 - 0.03 and s_fin <= alcance_max + 0.01:
                    mejor_corte = (round(s_ini, 2), s_fin)
                    break

        if mejor_corte is not None:
            s_ini, s_fin = mejor_corte
            tramos.append((round(pos_x, 2), round(s_fin, 2), round(g_i, 2), 0.0))
            pos_x = s_ini
        else:
            end_x = math.floor(alcance_max / step_r) * step_r
            end_x = max(end_x, pos_x + L_tras + 0.20)
            end_x = min(end_x, x_fin_barra)
            tramos.append((round(pos_x, 2), round(end_x, 2), round(g_i, 2), 0.0))
            pos_x = round(end_x - L_tras, 2)

        is_first = False

    return tramos


def generar_despiece_inicial_completo(
    vigas_graficas,
    columnas_graficas,
    envolventes_tramos,
    L_total,
    L_com=12.0,
    L_tras_min=0.70,
    gancho_min=0.30,
    rec_mm=40.0,
    diam_est_mm=9.5,
    datos_torsion=None,
    es_des=True,
    bar_id_start=1,
    preferencias=None,
):
    """
    Genera automáticamente un DESPIECE LONGITUDINAL COMPLETO (barras continuas + bastones
    superiores e inferiores) con criterio de diseñador estructural y preferencias estilo ETABS:
      - Selección conjunta de acero continuo y bastones con armonía de calibres (evita corridas
        continuas mínimas combinadas con bastones sobredimensionados).
      - Cubre toda la envolvente de momentos positivos y negativos (phi*Mn >= Mu) considerando
        la rampa real de desarrollo ld / ldh en los extremos de cada bastón (ACI 318 Sec. 25.4.2 y 9.7.3).
      - Cuantías mínima y máxima (ACI 318 Sec. 9.6.1.2 y 18.6.3.1), ductilidad (Sec. 9.3.3.1),
        relaciones de capacidad en apoyos y luz (Sec. 18.6.3.2), y torsión longitudinal Al (Sec. 9.5.4.3).
      - Traslapos de barras continuas ubicados FUERA de nudos y zonas 2h (ACI 318 Sec. 18.6.3.3).
      - Longitudes de corte de bastones extendidas max(d, 12*db) tras el punto teórico (Sec. 9.7.3.3),
        >= ld desde puntos de momento máximo / caras de apoyo (Sec. 9.7.3.5), fracción mínima de corte
        estilo ETABS y extensión iterativa para garantizar envolvimiento completo con rampa ld.
    """
    if not vigas_graficas or L_total <= 0:
        return [], bar_id_start

    prefs = normalizar_preferencias_detallado(preferencias)
    step_r = float(prefs["redondeo_m"])
    usar_rampa_ld = bool(prefs["considerar_rampa_ld"])
    calibres_bast_base = _rango_calibres(prefs["calibre_min_bast"], prefs["calibre_max_bast"])
    ext_hook_izq, ext_hook_der = calcular_ext_hooks_columnas(columnas_graficas, rec_mm)

    # Límites físicos reales de anclaje: desde el recubrimiento de la cara exterior del apoyo izquierdo
    # hasta el recubrimiento de la cara exterior del apoyo derecho (x_apoyo +/- w_apoyo/2 -/+ rec).
    x_bar_ini, x_bar_fin = calcular_limites_anclaje_extremos(columnas_graficas, L_total, rec_mm)
    w_col_ext_m = 0.0
    if columnas_graficas:
        c0 = min(columnas_graficas, key=lambda c: float(c.get("x", 0.0)))
        cn = max(columnas_graficas, key=lambda c: float(c.get("x", 0.0)))
        w0 = float(c0.get("w", c0.get("B", 0.0)))
        wn = float(cn.get("w", cn.get("B", 0.0)))
        ws_pos = [w for w in (w0, wn) if w > 0.10]
        if ws_pos:
            w_col_ext_m = min(ws_pos)

    # Mapa de Al_top / Al_bot por tramo
    al_tramo = {}
    for dt in (datos_torsion or []):
        al_tramo[dt.get("viga_idx", 0)] = (
            float(dt.get("Al_top", 0.0)),
            float(dt.get("Al_bot", 0.0)),
            bool(dt.get("requiere_torsion", False)),
        )

    # 1. Muestrear demanda requerida a lo largo de la viga cada 0.05 m
    paso = 0.05
    n_pts = max(40, int(round(L_total / paso)))
    xs_grid = [round(i * L_total / n_pts, 4) for i in range(n_pts + 1)]

    req_top_grid = []
    req_bot_grid = []
    mu_neg_grid = []
    mu_pos_grid = []
    viga_idx_grid = []
    en_libre_grid = []

    As_min_global = 0.0
    As_face_max_global = 0.0
    As_pico_top = 0.0
    As_pico_bot = 0.0
    b_min_eje = min(float(v.get("B", 0.30)) * 1000.0 for v in vigas_graficas)
    fc_ref = min(float(v.get("fc", 21.0)) for v in vigas_graficas)
    fy_ref = max(float(v.get("fy", 420.0)) for v in vigas_graficas)

    for x in xs_grid:
        v_idx = 0
        v_cur = vigas_graficas[0]
        for iv, v in enumerate(vigas_graficas):
            x1v = float(v.get("x1", v.get("x_ini", 0.0)))
            x2v = float(v.get("x2", x1v + float(v.get("L", 0.0))))
            if x1v - 1e-4 <= x <= x2v + 1e-4:
                v_idx = iv
                v_cur = v
                break
        viga_idx_grid.append(v_idx)

        b_mm = float(v_cur.get("B", 0.30)) * 1000.0
        h_mm = float(v_cur.get("H", 0.45)) * 1000.0
        fc = float(v_cur.get("fc", 21.0))
        fy = float(v_cur.get("fy", 420.0))
        x1v = float(v_cur.get("x1", v_cur.get("x_ini", 0.0)))
        x2v = float(v_cur.get("x2", x1v + float(v_cur.get("L", 0.0))))
        face_i = x1v + float(v_cur.get("w_izq", 0.0)) / 2.0
        face_d = x2v - float(v_cur.get("w_der", 0.0)) / 2.0
        en_libre = (face_i - 1e-3 <= x <= face_d + 1e-3)
        en_libre_grid.append(en_libre)

        mu_n, mu_p = 0.0, 0.0
        if en_libre and envolventes_tramos and v_idx < len(envolventes_tramos):
            tr = envolventes_tramos[v_idx]
            if tr.get("x"):
                mu_n = abs(min(0.0, _interp_1d(x, tr["x"], tr["m_neg"])))
                mu_p = max(0.0, _interp_1d(x, tr["x"], tr["m_pos"]))
        mu_neg_grid.append(mu_n)
        mu_pos_grid.append(mu_p)

        r_top = calcular_acero_requerido_flexion(mu_n, b_mm, h_mm, fc, fy, rec_mm, 19.1, diam_est_mm, es_des)
        r_bot = calcular_acero_requerido_flexion(mu_p, b_mm, h_mm, fc, fy, rec_mm, 19.1, diam_est_mm, es_des)

        al_t, al_b, req_tors = al_tramo.get(v_idx, (0.0, 0.0, False))
        as_t = max(r_top["As_diseno"], r_top["As_req_puro"] + (al_t if req_tors else 0.0))
        as_b = max(r_bot["As_diseno"], r_bot["As_req_puro"] + (al_b if req_tors else 0.0))
        req_top_grid.append(as_t)
        req_bot_grid.append(as_b)

        As_min_global = max(As_min_global, r_top["As_min"])
        if en_libre:
            As_pico_top = max(As_pico_top, as_t)
            As_pico_bot = max(As_pico_bot, as_b)
            if abs(x - face_i) <= 0.15 or abs(x - face_d) <= 0.15:
                As_face_max_global = max(As_face_max_global, as_t, as_b)

    # 2. Definir acero CONTINUO base (Superior e Inferior) con optimización conjunta de diseñador
    al_top_max = max((v[0] for v in al_tramo.values() if v[2]), default=0.0)
    al_bot_max = max((v[1] for v in al_tramo.values() if v[2]), default=0.0)

    top_libres = sorted([req_top_grid[i] for i in range(len(xs_grid)) if en_libre_grid[i]]) or [As_min_global]
    bot_libres = sorted([req_bot_grid[i] for i in range(len(xs_grid)) if en_libre_grid[i]]) or [As_min_global]
    base_top_p = top_libres[min(len(top_libres) - 1, int(0.45 * len(top_libres)))]
    base_bot_p = bot_libres[min(len(bot_libres) - 1, int(0.45 * len(bot_libres)))]

    As_cont_sup_min = max(As_min_global, 0.27 * As_face_max_global, base_top_p, As_min_global + al_top_max * 0.5)
    As_cont_inf_min = max(As_min_global, 0.27 * As_face_max_global, base_bot_p, As_min_global + al_bot_max * 0.5)

    # Considerar también que en caras de apoyo DES: Mn+ >= 0.50*Mn- -> As_bot_pico >= ~0.50*As_top_face
    As_pico_bot_eff = max(As_pico_bot, 0.52 * As_face_max_global if es_des else 0.0)

    cant_sup_c, tipo_sup_c = _elegir_continuo_y_baston_optimo(
        As_cont_sup_min, max(As_pico_top, As_cont_sup_min), b_min_eje, rec_mm, diam_est_mm,
        fc_ref, fy_ref, w_col_ext_m, prefs
    )
    cant_inf_c, tipo_inf_c = _elegir_continuo_y_baston_optimo(
        As_cont_inf_min, max(As_pico_bot_eff, As_cont_inf_min), b_min_eje, rec_mm, diam_est_mm,
        fc_ref, fy_ref, w_col_ext_m, prefs
    )

    barras = []
    next_id = bar_id_start

    def add_b(cara, rol, cant, tipo, x1, x2, gi, gf):
        nonlocal next_id
        barras.append({
            "id": next_id,
            "cara": cara,
            "rol": rol,
            "cant": int(cant),
            "tipo": str(tipo),
            "area": int(cant) * REBAR_DB[tipo],
            "x1": round(float(x1), 2),
            "x2": round(float(x2), 2),
            "g_ini": round(float(gi), 2),
            "g_fin": round(float(gf), 2),
        })
        next_id += 1

    # 3. Modular barras continuas respetando zonas 2h y longitud de traslapo Clase B
    for cara, cant, tipo in [("Superior", cant_sup_c, tipo_sup_c), ("Inferior", cant_inf_c, tipo_inf_c)]:
        db = DIAMETROS_DB[tipo]
        lst_norm = longitud_traslapo_clase_b_m(db, fc_ref, fy_ref, cara=cara)
        L_tras_use = max(float(L_tras_min), lst_norm)
        _, g_norm = longitud_gancho_sismico_m(db, fc_ref, fy_ref)
        g_use = max(float(gancho_min), g_norm)

        tramos_c = _modular_barras_continuas_fuera_2h(
            L_total, L_com, L_tras_use, g_use, cara, vigas_graficas, columnas_graficas,
            x_ini_barra=x_bar_ini, x_fin_barra=x_bar_fin, redondeo_m=step_r
        )
        for tx1, tx2, gi, gf in tramos_c:
            add_b(cara, "Continuo", cant, tipo, tx1, tx2, gi, gf)

    # Precalcular caras de apoyo de todos los tramos para reglas de corte y desarrollo ld
    caras_tramos = []
    for iv, v_cur in enumerate(vigas_graficas):
        x1v = float(v_cur.get("x1", v_cur.get("x_ini", 0.0)))
        x2v = float(v_cur.get("x2", x1v + float(v_cur.get("L", 0.0))))
        fi = x1v + float(v_cur.get("w_izq", 0.0)) / 2.0
        fd = x2v - float(v_cur.get("w_der", 0.0)) / 2.0
        caras_tramos.append((iv, fi, fd, max(0.0, fd - fi)))

    # 4. Generar BASTONES iterativamente hasta cubrir el 100% de demanda Mu (con rampa ld) + torsión Al + ACI 18.6.3.2
    for iter_idx in range(5):
        deficits = {"Superior": [0.0] * len(xs_grid), "Inferior": [0.0] * len(xs_grid)}

        # 4a. Déficit por resistencia a momento (phi*Mn desarrollado < Mu) y torsión longitudinal
        for i, x in enumerate(xs_grid):
            if not en_libre_grid[i]:
                continue
            v_idx = viga_idx_grid[i]
            v_cur = vigas_graficas[v_idx]
            b_mm = float(v_cur.get("B", 0.30)) * 1000.0
            h_mm = float(v_cur.get("H", 0.45)) * 1000.0
            fc = float(v_cur.get("fc", 21.0))
            fy = float(v_cur.get("fy", 420.0))

            ac = obtener_acero_efectivo_en_x(
                x, barras, considerar_rampa_ld=usar_rampa_ld, fc=fc, fy=fy,
                ext_hook_izq=ext_hook_izq, ext_hook_der=ext_hook_der
            )
            capas_s = 2 if ac["n_sup"] > max_barras_en_capa(b_mm, rec_mm, diam_est_mm, ac["d_sup_max"]) else 1
            capas_i = 2 if ac["n_inf"] > max_barras_en_capa(b_mm, rec_mm, diam_est_mm, ac["d_inf_max"]) else 1

            res_n = calcular_capacidad_flexion_detallada(ac["As_sup"], ac["As_inf"], b_mm, h_mm, ac["d_sup_max"], ac["d_inf_max"], fc, fy, rec_mm, diam_est_mm, capas_traccion=capas_s)
            res_p = calcular_capacidad_flexion_detallada(ac["As_inf"], ac["As_sup"], b_mm, h_mm, ac["d_inf_max"], ac["d_sup_max"], fc, fy, rec_mm, diam_est_mm, capas_traccion=capas_i)

            mu_n_target = mu_neg_grid[i] * 1.02
            mu_p_target = mu_pos_grid[i] * 1.02
            al_t, al_b, req_tors = al_tramo.get(v_idx, (0.0, 0.0, False))

            if res_n["phi_Mn"] < mu_n_target - 0.05:
                req_n = calcular_acero_requerido_flexion(mu_n_target, b_mm, h_mm, fc, fy, rec_mm, ac["d_sup_max"], diam_est_mm, es_des)["As_diseno"]
                if capas_s >= 2:
                    req_n *= 1.08
                deficits["Superior"][i] = max(deficits["Superior"][i], max(req_n - ac["As_sup"], 60.0))
            if req_tors:
                req_n_puro = calcular_acero_requerido_flexion(mu_neg_grid[i], b_mm, h_mm, fc, fy, rec_mm, ac["d_sup_max"], diam_est_mm, es_des)["As_req_puro"]
                if ac["As_sup"] < req_n_puro + al_t - 1.0:
                    deficits["Superior"][i] = max(deficits["Superior"][i], (req_n_puro + al_t) - ac["As_sup"])

            if res_p["phi_Mn"] < mu_p_target - 0.05:
                req_p = calcular_acero_requerido_flexion(mu_p_target, b_mm, h_mm, fc, fy, rec_mm, ac["d_inf_max"], diam_est_mm, es_des)["As_diseno"]
                if capas_i >= 2:
                    req_p *= 1.08
                deficits["Inferior"][i] = max(deficits["Inferior"][i], max(req_p - ac["As_inf"], 60.0))
            if req_tors:
                req_p_puro = calcular_acero_requerido_flexion(mu_pos_grid[i], b_mm, h_mm, fc, fy, rec_mm, ac["d_inf_max"], diam_est_mm, es_des)["As_req_puro"]
                if ac["As_inf"] < req_p_puro + al_b - 1.0:
                    deficits["Inferior"][i] = max(deficits["Inferior"][i], (req_p_puro + al_b) - ac["As_inf"])

        # 4b. Déficit por requisitos sísmicos ACI 318 Sec. 18.6.3.2 sobre capacidades PROVISTAS
        if es_des:
            for iv, face_i, face_d, Ln in caras_tramos:
                if Ln <= 0.1:
                    continue
                v_cur = vigas_graficas[iv]
                b_mm = float(v_cur.get("B", 0.30)) * 1000.0
                h_mm = float(v_cur.get("H", 0.45)) * 1000.0
                fc = float(v_cur.get("fc", 21.0))
                fy = float(v_cur.get("fy", 420.0))

                ac_i = obtener_acero_efectivo_en_x(
                    face_i + 0.01, barras, considerar_rampa_ld=usar_rampa_ld, fc=fc, fy=fy,
                    ext_hook_izq=ext_hook_izq, ext_hook_der=ext_hook_der
                )
                ac_d = obtener_acero_efectivo_en_x(
                    face_d - 0.01, barras, considerar_rampa_ld=usar_rampa_ld, fc=fc, fy=fy,
                    ext_hook_izq=ext_hook_izq, ext_hook_der=ext_hook_der
                )
                Mn_in = calcular_capacidad_flexion_detallada(ac_i["As_sup"], ac_i["As_inf"], b_mm, h_mm, ac_i["d_sup_max"], ac_i["d_inf_max"], fc, fy, rec_mm, diam_est_mm)["Mn"]
                Mn_ip = calcular_capacidad_flexion_detallada(ac_i["As_inf"], ac_i["As_sup"], b_mm, h_mm, ac_i["d_inf_max"], ac_i["d_sup_max"], fc, fy, rec_mm, diam_est_mm)["Mn"]
                Mn_dn = calcular_capacidad_flexion_detallada(ac_d["As_sup"], ac_d["As_inf"], b_mm, h_mm, ac_d["d_sup_max"], ac_d["d_inf_max"], fc, fy, rec_mm, diam_est_mm)["Mn"]
                Mn_dp = calcular_capacidad_flexion_detallada(ac_d["As_inf"], ac_d["As_sup"], b_mm, h_mm, ac_d["d_inf_max"], ac_d["d_sup_max"], fc, fy, rec_mm, diam_est_mm)["Mn"]
                M_max_c = max(Mn_in, Mn_ip, Mn_dn, Mn_dp)

                if Mn_in > 1.0 and Mn_ip < 0.5 * Mn_in:
                    req_as = calcular_acero_requerido_flexion(0.90 * 0.52 * Mn_in, b_mm, h_mm, fc, fy, rec_mm, ac_i["d_inf_max"], diam_est_mm, es_des)["As_diseno"]
                    def_as = max(req_as - ac_i["As_inf"], 60.0)
                    for idx_g, xg in enumerate(xs_grid):
                        if face_i - 0.02 <= xg <= min(face_i + 0.35, face_d):
                            deficits["Inferior"][idx_g] = max(deficits["Inferior"][idx_g], def_as)

                if Mn_dn > 1.0 and Mn_dp < 0.5 * Mn_dn:
                    req_as = calcular_acero_requerido_flexion(0.90 * 0.52 * Mn_dn, b_mm, h_mm, fc, fy, rec_mm, ac_d["d_inf_max"], diam_est_mm, es_des)["As_diseno"]
                    def_as = max(req_as - ac_d["As_inf"], 60.0)
                    for idx_g, xg in enumerate(xs_grid):
                        if max(face_d - 0.35, face_i) <= xg <= face_d + 0.02:
                            deficits["Inferior"][idx_g] = max(deficits["Inferior"][idx_g], def_as)

                if M_max_c > 1.0:
                    req_cuarto = calcular_acero_requerido_flexion(0.90 * 0.26 * M_max_c, b_mm, h_mm, fc, fy, rec_mm, 19.1, diam_est_mm, es_des)["As_diseno"]
                    for idx_g, xg in enumerate(xs_grid):
                        if face_i - 0.01 <= xg <= face_d + 0.01:
                            ac_g = obtener_acero_efectivo_en_x(
                                xg, barras, considerar_rampa_ld=usar_rampa_ld, fc=fc, fy=fy,
                                ext_hook_izq=ext_hook_izq, ext_hook_der=ext_hook_der
                            )
                            if ac_g["As_sup"] < req_cuarto - 5.0:
                                deficits["Superior"][idx_g] = max(deficits["Superior"][idx_g], req_cuarto - ac_g["As_sup"])
                            if ac_g["As_inf"] < req_cuarto - 5.0:
                                deficits["Inferior"][idx_g] = max(deficits["Inferior"][idx_g], req_cuarto - ac_g["As_inf"])

        se_agregaron = False
        for cara in ("Superior", "Inferior"):
            arr = deficits[cara]
            segmentos = []
            in_seg = False
            s_i = 0
            for i, val in enumerate(arr):
                if val > 1.0 and not in_seg:
                    in_seg = True
                    s_i = i
                elif val <= 1.0 and in_seg:
                    segmentos.append([s_i, i - 1])
                    in_seg = False
            if in_seg:
                segmentos.append([s_i, len(arr) - 1])

            if not segmentos:
                continue

            # Unir segmentos cercanos (< 0.90 m o separados solo por un apoyo interior -> bastón corrido sobre apoyo)
            merged = []
            for seg in segmentos:
                if merged and (xs_grid[seg[0]] - xs_grid[merged[-1][1]] <= 0.90):
                    merged[-1][1] = seg[1]
                else:
                    merged.append(seg)

            tipo_cont_cara = tipo_sup_c if cara == "Superior" else tipo_inf_c
            cant_cont_cara = cant_sup_c if cara == "Superior" else cant_inf_c
            calibres_b_ok = _calibres_baston_armonicos(tipo_cont_cara, calibres_bast_base, prefs["armonia_calibres"])

            for s_i, s_f in merged:
                pico_def = max(arr[s_i:s_f + 1])
                if pico_def <= 1.0:
                    continue
                x_teor_1 = xs_grid[s_i]
                x_teor_2 = xs_grid[s_f]
                idx_peak = max(range(s_i, s_f + 1), key=lambda k: arr[k])
                x_peak = xs_grid[idx_peak]

                v_ref = obtener_viga_en_x(x_peak, vigas_graficas)
                b_mm = float(v_ref.get("B", 0.30)) * 1000.0
                h_mm = float(v_ref.get("H", 0.45)) * 1000.0
                fc = float(v_ref.get("fc", 21.0))
                fy = float(v_ref.get("fy", 420.0))

                # Verificar si ya existe un bastón de esta misma cara que cubre el punto pico pero
                # le falta longitud en su rampa ld: en ese caso EXTENDER ese bastón en vez de apilar otro!
                extendido_previo = False
                if iter_idx > 0 and usar_rampa_ld:
                    for b_ex in barras:
                        if b_ex["cara"] == cara and b_ex["rol"] == "Bastón":
                            if b_ex["x1"] - 0.60 <= x_peak <= b_ex["x2"] + 0.60:
                                db_ex = DIAMETROS_DB.get(b_ex["tipo"], 15.9)
                                _, g_ex_std = longitud_gancho_sismico_m(db_ex, fc, fy)
                                g_ex_use = max(float(gancho_min), g_ex_std)
                                ac_br = obtener_acero_efectivo_en_x(x_peak, barras, considerar_rampa_ld=False)
                                As_br = ac_br["As_sup_bruto"] if cara == "Superior" else ac_br["As_inf_bruto"]
                                As_des_p = obtener_acero_efectivo_en_x(
                                    x_peak, barras, considerar_rampa_ld=True, fc=fc, fy=fy,
                                    ext_hook_izq=ext_hook_izq, ext_hook_der=ext_hook_der
                                )["As_sup" if cara == "Superior" else "As_inf"]
                                # Si el déficit es únicamente por rampa de desarrollo (el acero bruto sí cubre)
                                if As_br >= As_des_p + pico_def * 0.85:
                                    ld_ex = longitud_desarrollo_traccion_m(db_ex, fc, fy, cara=cara)
                                    nuevo_x1 = min(b_ex["x1"], math.floor((x_teor_1 - ld_ex) / step_r) * step_r)
                                    nuevo_x2 = max(b_ex["x2"], math.ceil((x_teor_2 + ld_ex) / step_r) * step_r)
                                    if nuevo_x1 <= x_bar_ini + 0.30:
                                        nuevo_x1 = x_bar_ini
                                        b_ex["g_ini"] = round(g_ex_use, 2)
                                    if nuevo_x2 >= x_bar_fin - 0.30:
                                        nuevo_x2 = x_bar_fin
                                        b_ex["g_fin"] = round(g_ex_use, 2)
                                    if nuevo_x2 - nuevo_x1 <= L_com - b_ex["g_ini"] - b_ex["g_fin"] + 1e-3:
                                        if nuevo_x1 < b_ex["x1"] - 1e-3 or nuevo_x2 > b_ex["x2"] + 1e-3:
                                            b_ex["x1"] = round(nuevo_x1, 2)
                                            b_ex["x2"] = round(nuevo_x2, 2)
                                            extendido_previo = True
                                            se_agregaron = True
                                            break
                if extendido_previo:
                    continue

                # Elegir combinación de bastón armónica con el acero continuo de esa cara
                ac_peak = obtener_acero_efectivo_en_x(x_peak, barras, considerar_rampa_ld=False)
                n_exist = ac_peak["n_sup"] if cara == "Superior" else ac_peak["n_inf"]
                db_exist = ac_peak["d_sup_max"] if cara == "Superior" else ac_peak["d_inf_max"]

                cant_b, tipo_b = _seleccionar_combinacion_barras(
                    pico_def,
                    b_mm,
                    rec_mm,
                    diam_est_mm,
                    min_barras=1,
                    max_barras_total=int(prefs["max_barras_bast"]),
                    calibres_permitidos=calibres_b_ok,
                    calibre_preferido=tipo_cont_cara,
                    barras_existentes=max(n_exist, cant_cont_cara),
                    db_existente_mm=max(db_exist, DIAMETROS_DB[tipo_cont_cara]),
                    preferir_una_capa=bool(prefs["preferir_una_capa"]),
                    preferir_simetria=bool(prefs["preferir_simetria"]),
                    tipo_continuo=tipo_cont_cara,
                )
                db_b = DIAMETROS_DB[tipo_b]

                # 1) Extensión normativa de corte más allá del punto teórico: max(d, 12*db) (ACI 318 Sec. 9.7.3.3)
                d_m = (h_mm - rec_mm - diam_est_mm - db_b / 2.0) / 1000.0
                ext_corte = max(d_m, 12.0 * db_b / 1000.0, 0.30)
                # 2) Longitud de desarrollo en tracción ld (ACI 318 Sec. 9.7.3.5 y 25.4.2)
                ld_b = longitud_desarrollo_traccion_m(db_b, fc, fy, cara=cara)

                bx1 = min(x_teor_1 - ext_corte, x_peak - ld_b)
                bx2 = max(x_teor_2 + ext_corte, x_peak + ld_b)

                # 3) Desarrollo ld desde TODAS las caras de apoyo involucradas y reglas clásicas ETABS (frac_corte * Ln)
                frac_sup = float(prefs["frac_corte_sup_ln"])
                frac_inf = float(prefs["frac_corte_inf_ln"])
                for iv, fi, fd, Ln in caras_tramos:
                    if Ln <= 0.1:
                        continue
                    # Si el segmento cubre la cara izquierda del tramo
                    if x_teor_1 - 0.35 <= fi <= x_teor_2 + 0.35:
                        bx1 = min(bx1, fi - ld_b)
                        bx2 = max(bx2, fi + ld_b)
                        if cara == "Superior" and frac_sup > 0.0:
                            bx2 = max(bx2, fi + frac_sup * Ln)
                    # Si el segmento cubre la cara derecha del tramo
                    if x_teor_1 - 0.35 <= fd <= x_teor_2 + 0.35:
                        bx1 = min(bx1, fd - ld_b)
                        bx2 = max(bx2, fd + ld_b)
                        if cara == "Superior" and frac_sup > 0.0:
                            bx1 = min(bx1, fd - frac_sup * Ln)
                    # Regla opcional para bastones inferiores en vano
                    if cara == "Inferior" and frac_inf > 0.0 and (fi <= x_peak <= fd):
                        L_min_inf = frac_inf * Ln
                        if (bx2 - bx1) < L_min_inf:
                            c_seg = 0.5 * (bx1 + bx2)
                            bx1 = max(fi, min(bx1, c_seg - 0.5 * L_min_inf))
                            bx2 = min(fd, max(bx2, c_seg + 0.5 * L_min_inf))

                # Redondeo constructivo inicial
                bx1 = math.floor(bx1 / step_r) * step_r
                bx2 = math.ceil(bx2 / step_r) * step_r

                # Anclaje con gancho estándar 90° si el bastón llega a un extremo de la viga (ACI 318 Sec. 18.8.5)
                _, g_std = longitud_gancho_sismico_m(db_b, fc, fy)
                g_use = max(float(gancho_min), g_std)
                gi = 0.0
                gf = 0.0
                if bx1 <= x_bar_ini + 0.30:
                    bx1 = x_bar_ini
                    gi = g_use
                if bx2 >= x_bar_fin - 0.30:
                    bx2 = x_bar_fin
                    gf = g_use

                # 4) Refinamiento iterativo de extremos contra la rampa real de desarrollo ld (ACI 318 Sec. 25.4.2)
                #    Extiende bx1 / bx2 en incrementos de 'step_r' mientras la capacidad desarrollada con rampa ld
                #    sea menor que 1.015 * Mu en los tramos donde el bastón está en transición de desarrollo.
                if usar_rampa_ld:
                    max_pasos_ext = int(math.ceil(ld_b / step_r)) + 6
                    for _ in range(max_pasos_ext):
                        max_len_hor = L_com - gi - gf
                        if bx2 - bx1 >= max_len_hor - 1e-3:
                            break
                        cand = {
                            "id": -1,
                            "cara": cara,
                            "rol": "Bastón",
                            "cant": int(cant_b),
                            "tipo": str(tipo_b),
                            "area": int(cant_b) * REBAR_DB[tipo_b],
                            "x1": round(bx1, 2),
                            "x2": round(bx2, 2),
                            "g_ini": round(gi, 2),
                            "g_fin": round(gf, 2),
                        }
                        barras_tmp = barras + [cand]
                        ext_izq_nec = False
                        ext_der_nec = False

                        for k in range(len(xs_grid)):
                            xk = xs_grid[k]
                            if not en_libre_grid[k]:
                                continue
                            if xk < bx1 - 0.15 or xk > bx2 + 0.15:
                                continue
                            mu_req_k = (mu_neg_grid[k] if cara == "Superior" else mu_pos_grid[k]) * 1.015
                            if mu_req_k <= 0.1:
                                continue
                            vk = vigas_graficas[viga_idx_grid[k]]
                            bk = float(vk.get("B", 0.30)) * 1000.0
                            hk = float(vk.get("H", 0.45)) * 1000.0
                            fck = float(vk.get("fc", 21.0))
                            fyk = float(vk.get("fy", 420.0))

                            ac_k = obtener_acero_efectivo_en_x(
                                xk, barras_tmp, considerar_rampa_ld=True, fc=fck, fy=fyk,
                                ext_hook_izq=ext_hook_izq, ext_hook_der=ext_hook_der
                            )
                            if cara == "Superior":
                                cap_k = calcular_capacidad_flexion_detallada(
                                    ac_k["As_sup"], ac_k["As_inf"], bk, hk, ac_k["d_sup_max"], ac_k["d_inf_max"],
                                    fck, fyk, rec_mm, diam_est_mm,
                                    capas_traccion=(2 if ac_k["n_sup"] > max_barras_en_capa(bk, rec_mm, diam_est_mm, ac_k["d_sup_max"]) else 1),
                                )["phi_Mn"]
                                # Verificar si a desarrollo pleno SÍ cubriría (confirmando que la falta es por rampa ld)
                                as_full = ac_k["As_sup_bruto"]
                                cap_full = calcular_capacidad_flexion_detallada(
                                    as_full, ac_k["As_inf_bruto"], bk, hk, ac_k["d_sup_max"], ac_k["d_inf_max"],
                                    fck, fyk, rec_mm, diam_est_mm,
                                    capas_traccion=(2 if ac_k["n_sup"] > max_barras_en_capa(bk, rec_mm, diam_est_mm, ac_k["d_sup_max"]) else 1),
                                )["phi_Mn"]
                            else:
                                cap_k = calcular_capacidad_flexion_detallada(
                                    ac_k["As_inf"], ac_k["As_sup"], bk, hk, ac_k["d_inf_max"], ac_k["d_sup_max"],
                                    fck, fyk, rec_mm, diam_est_mm,
                                    capas_traccion=(2 if ac_k["n_inf"] > max_barras_en_capa(bk, rec_mm, diam_est_mm, ac_k["d_inf_max"]) else 1),
                                )["phi_Mn"]
                                as_full = ac_k["As_inf_bruto"]
                                cap_full = calcular_capacidad_flexion_detallada(
                                    as_full, ac_k["As_sup_bruto"], bk, hk, ac_k["d_inf_max"], ac_k["d_sup_max"],
                                    fck, fyk, rec_mm, diam_est_mm,
                                    capas_traccion=(2 if ac_k["n_inf"] > max_barras_en_capa(bk, rec_mm, diam_est_mm, ac_k["d_inf_max"]) else 1),
                                )["phi_Mn"]

                            if cap_k < mu_req_k - 0.05 and cap_full >= mu_req_k * 0.95:
                                if xk <= x_peak + 1e-4 and bx1 > x_bar_ini + 1e-4:
                                    ext_izq_nec = True
                                if xk >= x_peak - 1e-4 and bx2 < x_bar_fin - 1e-4:
                                    ext_der_nec = True

                        if not ext_izq_nec and not ext_der_nec:
                            break
                        if ext_izq_nec:
                            bx1 = max(x_bar_ini, round((bx1 - step_r) / step_r) * step_r)
                            if bx1 <= x_bar_ini + 0.20:
                                bx1 = x_bar_ini
                                gi = g_use
                        if ext_der_nec:
                            bx2 = min(x_bar_fin, round((bx2 + step_r) / step_r) * step_r)
                            if bx2 >= x_bar_fin - 0.20:
                                bx2 = x_bar_fin
                                gf = g_use

                # Limitar longitud de bastón a L_com - gi - gf
                max_len_hor = L_com - gi - gf
                if bx2 - bx1 > max_len_hor:
                    mitad = 0.5 * max_len_hor
                    bx1 = max(x_bar_ini, round((x_peak - mitad) / step_r) * step_r)
                    bx2 = min(x_bar_fin, round((bx1 + max_len_hor) / step_r) * step_r)
                    gi = g_use if bx1 <= x_bar_ini + 0.02 else 0.0
                    gf = g_use if bx2 >= x_bar_fin - 0.02 else 0.0

                if bx2 > bx1 + 0.15:
                    add_b(cara, "Bastón", cant_b, tipo_b, bx1, bx2, gi, gf)
                    se_agregaron = True

        if not se_agregaron:
            break

    return barras, next_id


# ================= 6. CARTILLA / CUADRO DE BARRAS UNIFICADO (JSON <-> UI <-> AUTOCAD) =================

def calcular_cuadro_barras_eje(eje):
    """
    Calcula la cartilla de acero completa (cuadro de barras) a partir de un diccionario de eje
    del JSON unificado, incluyendo:
      - Barras longitudinales superiores e inferiores (Continuo y Bastón)
      - Acero de piel / lateral por torsión o peralte (si existe)
      - Estribos perimetrales cerrados y ramas suplementarias (grapas) por zona de cortante
    Retorna dict con 'filas', 'peso_total_kg', 'vol_concreto_m3', 'cuantia_kg_m3', 'resumen_calibres'.
    """
    barras = eje.get("barras", []) or []
    vigas = eje.get("vigas", []) or []
    zonas = eje.get("zonas_cortante", []) or []
    piel_lista = eje.get("acero_piel", []) or []
    param = eje.get("parametros", {}) or {}
    rec_mm = float(param.get("rec_mm", 40.0))

    filas = []
    marca_num = 1
    resumen_cal = {}

    def _add_cal(tipo, peso):
        resumen_cal[tipo] = resumen_cal.get(tipo, 0.0) + peso

    # 1. Barras longitudinales principales (agrupadas por cara, rol, calibre, longitud, ganchos)
    grupos_long = {}
    for b in barras:
        cara = str(b.get("cara", "Superior"))
        rol = str(b.get("rol", "Bastón"))
        tipo = str(b.get("tipo", "#5"))
        cant = int(float(b.get("cant", 0)))
        x1 = float(b.get("x1", 0.0))
        x2 = float(b.get("x2", 0.0))
        g1 = float(b.get("g_ini", 0.0))
        g2 = float(b.get("g_fin", 0.0))
        if cant <= 0 or x2 <= x1:
            continue
        L_corte = round((x2 - x1) + g1 + g2, 2)
        g_tot = round(g1 + g2, 2)
        clave = (cara, rol, tipo, L_corte, round(g1, 2), round(g2, 2))
        grupos_long[clave] = grupos_long.get(clave, 0) + cant

    for (cara, rol, tipo, L_corte, g1, g2), cant_tot in sorted(grupos_long.items(), key=lambda kv: (kv[0][0], kv[0][1], -kv[0][3])):
        w_u = PESOS_DB.get(tipo, 1.552)
        peso = cant_tot * L_corte * w_u
        _add_cal(tipo, peso)
        ubic = f"{'Sup.' if cara == 'Superior' else 'Inf.'} {rol}"
        gancho_txt = f"{g1:.2f}/{g2:.2f}" if (g1 > 0 or g2 > 0) else "-"
        filas.append({
            "marca": f"M{marca_num:02d}",
            "ubicacion": ubic,
            "tipo": tipo,
            "cant": cant_tot,
            "L_corte_m": L_corte,
            "gancho_m": gancho_txt,
            "peso_unit": w_u,
            "peso_kg": round(peso, 2),
        })
        marca_num += 1

    # 2. Acero lateral / de piel (si existe en algún tramo)
    grupos_piel = {}
    for idx_p, p in enumerate(piel_lista):
        filas_p = int(float(p.get("filas_prov", 0)))
        tipo_p = str(p.get("tipo_piel", "#4"))
        if filas_p <= 0:
            continue
        x1 = float(p.get("x1", 0.0))
        x2 = float(p.get("x2", 0.0))
        if x2 <= x1 and idx_p < len(vigas):
            x1 = float(vigas[idx_p].get("x1", vigas[idx_p].get("x_ini", 0.0)))
            x2 = float(vigas[idx_p].get("x2", x1 + float(vigas[idx_p].get("L", 0.0))))
        g_izq_modo = str(p.get("gancho_izq", "Ninguno"))
        g_der_modo = str(p.get("gancho_der", "Ninguno"))
        g_i_m = float(p.get("g_izq_m", longitud_gancho_piel_m(tipo_p, g_izq_modo)))
        g_d_m = float(p.get("g_der_m", longitud_gancho_piel_m(tipo_p, g_der_modo)))
        L_p = round(max(0.0, x2 - x1) + g_i_m + g_d_m, 2)
        cant_p = 2 * filas_p  # ambas caras laterales
        g_tag = f"{g_izq_modo if g_i_m > 0 else '-'}/{g_der_modo if g_d_m > 0 else '-'}"
        clave = (tipo_p, L_p, g_tag)
        grupos_piel[clave] = grupos_piel.get(clave, 0) + cant_p

    for (tipo_p, L_p, g_tag), cant_p in sorted(grupos_piel.items()):
        w_u = PESOS_DB.get(tipo_p, 0.994)
        peso = cant_p * L_p * w_u
        _add_cal(tipo_p, peso)
        filas.append({
            "marca": f"P{marca_num:02d}",
            "ubicacion": "Piel / Torsión",
            "tipo": tipo_p,
            "cant": cant_p,
            "L_corte_m": L_p,
            "gancho_m": g_tag,
            "peso_unit": w_u,
            "peso_kg": round(peso, 2),
        })
        marca_num += 1

    # 3. Estribos cerrados y grapas suplementarias por zona de cortante
    grupos_est = {}
    grupos_grapa = {}
    for z in zonas:
        x1 = float(z.get("x1", 0.0))
        x2 = float(z.get("x2", 0.0))
        Lz = max(0.0, x2 - x1)
        s_cm = float(z.get("s_col_cm", 10.0))
        if Lz <= 0.02 or s_cm <= 0.5:
            continue
        tipo_e = str(z.get("tipo_est", "#3"))
        ramas = int(float(z.get("ramas", 2)))
        n_est = max(1, int(math.floor(Lz / (s_cm / 100.0))) + 1)

        # Geometría de la viga en esta zona
        v_ref = obtener_viga_en_x(0.5 * (x1 + x2), vigas)
        b_mm = float(v_ref.get("B", 0.30)) * 1000.0
        h_mm = float(v_ref.get("H", 0.45)) * 1000.0
        df = DIAMETROS_DB.get(tipo_e, 9.5)
        gancho_135_mm = max(6.0 * df, 75.0)  # ACI 318 Sec. 25.3.2 (mín 75 mm)
        b_est = max(b_mm - 2.0 * rec_mm, 80.0)
        h_est = max(h_mm - 2.0 * rec_mm, 80.0)
        L_est_m = round((2.0 * (b_est + h_est) + 2.0 * gancho_135_mm) / 1000.0, 2)

        cl_e = (tipo_e, L_est_m, int(round(b_est / 10.0)), int(round(h_est / 10.0)))
        grupos_est[cl_e] = grupos_est.get(cl_e, 0) + n_est

        if ramas > 2:
            n_grapas_por_est = ramas - 2
            L_grapa_m = round((h_est + 2.0 * gancho_135_mm) / 1000.0, 2)
            cl_g = (tipo_e, L_grapa_m, int(round(h_est / 10.0)))
            grupos_grapa[cl_g] = grupos_grapa.get(cl_g, 0) + n_est * n_grapas_por_est

    for (tipo_e, L_est_m, bc, hc), n_tot in sorted(grupos_est.items()):
        w_u = PESOS_DB.get(tipo_e, 0.560)
        peso = n_tot * L_est_m * w_u
        _add_cal(tipo_e, peso)
        filas.append({
            "marca": f"E{marca_num:02d}",
            "ubicacion": f"Estribo {bc}x{hc}cm",
            "tipo": tipo_e,
            "cant": n_tot,
            "L_corte_m": L_est_m,
            "gancho_m": "2x135°",
            "peso_unit": w_u,
            "peso_kg": round(peso, 2),
        })
        marca_num += 1

    for (tipo_e, L_g_m, hc), n_tot in sorted(grupos_grapa.items()):
        w_u = PESOS_DB.get(tipo_e, 0.560)
        peso = n_tot * L_g_m * w_u
        _add_cal(tipo_e, peso)
        filas.append({
            "marca": f"G{marca_num:02d}",
            "ubicacion": f"Grapa h={hc}cm",
            "tipo": tipo_e,
            "cant": n_tot,
            "L_corte_m": L_g_m,
            "gancho_m": "2x135°",
            "peso_unit": w_u,
            "peso_kg": round(peso, 2),
        })
        marca_num += 1

    peso_total = round(sum(f["peso_kg"] for f in filas), 2)
    vol_conc = sum(float(v.get("B", 0.30)) * float(v.get("H", 0.45)) * float(v.get("L", 0.0)) for v in vigas)
    cuantia = round(peso_total / vol_conc, 1) if vol_conc > 1e-6 else 0.0

    return {
        "filas": filas,
        "peso_total_kg": peso_total,
        "vol_concreto_m3": round(vol_conc, 3),
        "cuantia_kg_m3": cuantia,
        "resumen_calibres": {k: round(v, 2) for k, v in sorted(resumen_cal.items())},
    }


# ================= 7. NORMALIZACIÓN Y SINCRONIZACIÓN DE APOYOS (COLUMNAS Y VIGAS TRANSVERSALES) =================

import re as _re


def _extraer_b_h_de_texto(nombre_sec, w_fallback=0.40, h_fallback=0.40):
    """
    Intenta inferir dimensiones (B, H en metros) a partir del nombre de una sección de ETABS
    cuando no se dispone del API COM (ej. 'C40x40' -> 0.40, 0.40; 'V30x50' -> 0.30, 0.50;
    '0.35x0.60' -> 0.35, 0.60).
    """
    txt = str(nombre_sec or "").strip().replace(",", ".")
    m = _re.search(r"(\d+(?:\.\d+)?)\s*[xX\*\/]\s*(\d+(?:\.\d+)?)", txt)
    if m:
        v1, v2 = float(m.group(1)), float(m.group(2))
        # Si están en cm (ej. 30x50) o en mm (ej. 300x500) o en m (ej. 0.30x0.50)
        if v1 >= 100.0 or v2 >= 100.0:
            return round(v1 / 1000.0, 3), round(v2 / 1000.0, 3)
        if v1 >= 10.0 or v2 >= 10.0:
            return round(v1 / 100.0, 3), round(v2 / 100.0, 3)
        if v1 > 0.05 and v2 > 0.05:
            return round(v1, 3), round(v2, 3)
    w_f = float(w_fallback) if float(w_fallback or 0) > 0.05 else 0.35
    h_f = float(h_fallback) if float(h_fallback or 0) > 0.05 else w_f
    return round(w_f, 3), round(h_f, 3)


def _inferir_tipo_apoyo(col_dict):
    """Determina si el punto de conexión es 'Columna' o 'Viga' (apoyo en viga transversal)."""
    tipo_raw = str(col_dict.get("tipo", "")).strip().lower()
    if "vig" in tipo_raw or "beam" in tipo_raw:
        return "Viga"
    if "col" in tipo_raw:
        return "Columna"
    prop_u = str(col_dict.get("prop", "")).strip().upper()
    if prop_u.startswith(("V", "B", "VIG", "BEAM")) and not prop_u.startswith(("C", "COL")):
        return "Viga"
    return "Columna"


def normalizar_apoyo(col_dict, idx_orden=1, h_viga_ref=0.45):
    """
    Garantiza que un diccionario de apoyo/conexión contenga siempre:
      - x (m): posición a lo largo del eje de la viga
      - tipo: 'Columna' | 'Viga'
      - prop: nombre de la sección (ej. 'C40x40', 'V30x50')
      - label: etiqueta del elemento en ETABS (si existe)
      - B (m), H (m): base (ancho paralelo al eje) y altura/peralte de la sección del apoyo
      - w (m), h (m): alias geométricos consistentes con B y H
      - dim_str: texto de dimensiones en cm (ej. '40x40cm' o '30x50cm')
      - eje: identificador del punto/eje ('1', '2', ...)
    """
    c = dict(col_dict or {})
    x = round(float(c.get("x", 0.0)), 3)
    tipo = _inferir_tipo_apoyo(c)

    w_in = float(c.get("B", c.get("w", 0.0)) or 0.0)
    h_in = float(c.get("H", c.get("h", 0.0)) or 0.0)
    prop = str(c.get("prop", "")).strip()

    b_parsed, h_parsed = _extraer_b_h_de_texto(
        prop,
        w_fallback=w_in if w_in > 0.05 else (0.30 if tipo == "Viga" else 0.40),
        h_fallback=h_in if h_in > 0.05 else (h_viga_ref if tipo == "Viga" else (w_in if w_in > 0.05 else 0.40)),
    )

    B_m = w_in if w_in > 0.05 else b_parsed
    H_m = h_in if h_in > 0.05 else h_parsed
    B_cm = int(round(B_m * 100.0))
    H_cm = int(round(H_m * 100.0))
    dim_str = f"{B_cm}x{H_cm}cm"

    if not prop:
        pref = "V" if tipo == "Viga" else "C"
        prop = f"{pref}{B_cm}x{H_cm}"

    eje_tag = str(c.get("eje", "")).strip() or str(idx_orden)
    label_etabs = str(c.get("label", "")).strip()

    c.update({
        "x": x,
        "tipo": tipo,
        "prop": prop,
        "label": label_etabs,
        "B": round(B_m, 3),
        "H": round(H_m, 3),
        "w": round(B_m, 3),
        "h": round(H_m, 3),
        "dim_str": dim_str,
        "eje": eje_tag,
    })
    return c


def sincronizar_apoyos_y_vigas(columnas_graficas, vigas_graficas):
    """
    Asegura que TODOS los puntos a los que llega o se conecta la viga (extremos e intermedios,
    sean columnas o vigas transversales) existan en `columnas_graficas` con sus dimensiones
    completas y sincroniza `w_izq` / `w_der` en `vigas_graficas`.
    """
    vigas = [dict(v) for v in (vigas_graficas or [])]
    h_ref = max((float(v.get("H", 0.45)) for v in vigas), default=0.45)

    # Indexar apoyos existentes por coordenada x redondeada (tolerancia 2 cm)
    apoyos_ordenados = sorted([dict(c) for c in (columnas_graficas or [])], key=lambda item: float(item.get("x", 0.0)))
    apoyos_unicos = []
    for c in apoyos_ordenados:
        xc = float(c.get("x", 0.0))
        existente = next((a for a in apoyos_unicos if abs(float(a["x"]) - xc) <= 0.025), None)
        if existente is None:
            apoyos_unicos.append(c)
        else:
            # Conservar el que tenga mayor información (sección/dimensiones)
            if not existente.get("prop") and c.get("prop"):
                existente.update(c)
            elif float(existente.get("w", 0.0)) <= 0.05 and float(c.get("w", 0.0)) > 0.05:
                existente["w"] = c["w"]

    # Garantizar que cada inicio y fin de tramo de viga tenga su punto de apoyo/conexión registrado
    for v in vigas:
        x1 = round(float(v.get("x1", v.get("x_ini", 0.0))), 3)
        x2 = round(float(v.get("x2", x1 + float(v.get("L", 0.0)))), 3)
        w_i = float(v.get("w_izq", 0.0))
        w_d = float(v.get("w_der", 0.0))
        for xp, wp in [(x1, w_i), (x2, w_d)]:
            if not any(abs(float(a.get("x", 0.0)) - xp) <= 0.025 for a in apoyos_unicos):
                apoyos_unicos.append({"x": xp, "w": wp if wp > 0.05 else 0.35, "tipo": "Columna"})

    apoyos_unicos.sort(key=lambda item: float(item.get("x", 0.0)))
    apoyos_norm = [normalizar_apoyo(c, idx_orden=i + 1, h_viga_ref=h_ref) for i, c in enumerate(apoyos_unicos)]

    # Sincronizar w_izq, w_der y metadatos de apoyo en cada tramo de viga
    for v in vigas:
        x1 = float(v.get("x1", v.get("x_ini", 0.0)))
        x2 = float(v.get("x2", x1 + float(v.get("L", 0.0))))
        v["x_ini"] = x1
        v["x1"] = x1
        v["x2"] = x2
        v["L"] = round(x2 - x1, 4)

        ap_i = next((a for a in apoyos_norm if abs(a["x"] - x1) <= 0.03), None)
        ap_d = next((a for a in apoyos_norm if abs(a["x"] - x2) <= 0.03), None)
        if ap_i:
            v["w_izq"] = ap_i["w"]
            v["apoyo_izq"] = f"{ap_i['tipo']} {ap_i['prop']} ({ap_i['dim_str']})"
        if ap_d:
            v["w_der"] = ap_d["w"]
            v["apoyo_der"] = f"{ap_d['tipo']} {ap_d['prop']} ({ap_d['dim_str']})"

    return apoyos_norm, vigas

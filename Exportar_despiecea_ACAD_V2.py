# -*- coding: utf-8 -*-
"""
Exportador Profesional de Despiece de Vigas a AutoCAD (V3.0 - Sin traslapos, con Cuadro de Barras y Notas)
Lee el mismo formato JSON unificado generado por Detallador_vigas_V7_2.py (v1 y v2).

Mejoras principales respecto a V2:
  1. Sistema de capas dedicadas (VIGA_CONCRETO, COLUMNAS, EJES, ACERO_SUP, ACERO_INF, ACERO_PIEL,
     ESTRIBOS, COTAS, TEXTOS, CORTES, CUADRO_BARRAS) para impresión clara y limpia.
  2. Prevención matemática de traslapos (LaneAllocator) para textos, cotas de bastones,
     cotas de traslapos, franja de flejes y símbolos de corte.
  3. Despiece longitudinal explotado en rieles ordenados arriba (Superior) y abajo (Inferior + Piel),
     eliminando choques entre barras, ganchos, textos y contornos de concreto/columna.
  4. Cajetín izquierdo desplazado fuera de la cara externa de la primera columna (elimina cruce con columna).
  5. Cortes transversales sin textos superpuestos por barra (rótulos resumidos ordenados + acero de piel),
     con espaciamiento dinámico según el peralte real de la viga y detalle de estribo/grapa sin choques de cotas.
  6. Cuadro de Barras (Cartilla de Acero con pesos kg y cuantía kg/m³) y Cuadro de Notas Estructurales
     (materiales, norma ACI 318/DES, verificación) organizados limpiamente debajo de cada viga.
"""

import os
import json
import math
import tkinter as tk
from tkinter import filedialog, messagebox

try:
    from pyautocad import Autocad, APoint
except Exception:
    Autocad = None
    APoint = None

import motor_diseno_aci318 as aci

# ================= CONSTANTES DE DISEÑO DE PLANO (unidades de dibujo = metros) =================
GAP_EJES = 2.20         # Separación vertical compacta entre vigas apiladas
GAP_CORTES_X = 2.10     # Separación horizontal entre la cara derecha de la viga y los cortes
W_CAJETIN = 1.75        # Ancho del cajetín lateral izquierdo de identificación
GAP_CAJETIN = 0.35      # Holgura entre el cajetín y la cara externa del apoyo izquierdo
DY_BAST = 0.44          # Separación vertical compacta entre carriles de bastones
LAP_OFFSET_Y = 0.045    # Micro-desfase vertical en empalmes continuos (estilo plano estructural profesional)
HOOK_VIS = 0.16         # Altura visual compacta del gancho a 90° en elevación

MAPA_DIAM_CAD = {
    "#3": '%%c3/8"',
    "#4": '%%c1/2"',
    "#5": '%%c5/8"',
    "#6": '%%c3/4"',
    "#7": '%%c7/8"',
    "#8": '%%c1"',
    "#9": '%%c1-1/8"',
    "#10": '%%c1-1/4"',
}

# Color ACI consistente por calibre de barra (mismo calibre = mismo color en todo el plano)
COLOR_POR_CALIBRE = {
    "#3": 4,    # Cyan
    "#4": 3,    # Verde
    "#5": 6,    # Magenta
    "#6": 5,    # Azul
    "#7": 30,   # Naranja
    "#8": 1,    # Rojo
    "#9": 2,    # Amarillo
    "#10": 40,  # Ámbar
}

# Definición de capas AutoCAD: (nombre, color_ACI)
CAPAS_PROYECTO = {
    "VIGA_CONCRETO": 3,
    "COLUMNAS": 3,
    "EJES": 9,
    "ACERO_CONTINUO": 6,
    "ACERO_BASTON": 1,
    "ACERO_SUP": 5,
    "ACERO_INF": 3,
    "ACERO_PIEL": 5,
    "ESTRIBOS": 4,
    "COTAS": 1,
    "TEXTOS": 7,
    "CORTES": 7,
    "CUADRO_VIGA": 8,
}


# ================= HELPERS SEGUROS Y ASIGNADOR DE CARRILES (ANTI-TRASLAPO) =================

def _f(v, default=0.0):
    try:
        return float(v)
    except Exception:
        return float(default)


def _i(v, default=0):
    try:
        return int(float(v))
    except Exception:
        return int(default)


def _s(v, default=""):
    try:
        return str(v).strip() if v is not None else default
    except Exception:
        return default


def P(x, y, z=0.0):
    """Crea punto 3D compatible con pyautocad y con backend de pruebas/previsualización."""
    if APoint is not None:
        return APoint(_f(x), _f(y), _f(z))
    return (_f(x), _f(y), _f(z))


def _ancho_texto_est(texto, altura):
    """Estimación conservadora del ancho de una cadena de texto CAD (factor 0.78 por carácter)."""
    txt = str(texto).replace("%%c", "Ø").replace("%%d", "°")
    return max(len(txt), 1) * float(altura) * 0.78


class LaneAllocator:
    """
    Gestor de carriles horizontales 1D para impedir que dos textos, cotas o barras
    se traslapen horizontalmente en el mismo nivel Y.
    """

    def __init__(self):
        self.lanes = []  # lista de listas de tuplas (x_min, x_max)

    def reserve(self, x1, x2, pad=0.14):
        lo = min(float(x1), float(x2)) - pad
        hi = max(float(x1), float(x2)) + pad
        for idx, intervalos in enumerate(self.lanes):
            choca = any(not (hi <= a or lo >= b) for a, b in intervalos)
            if not choca:
                intervalos.append((lo, hi))
                return idx
        self.lanes.append([(lo, hi)])
        return len(self.lanes) - 1

    @property
    def num_lanes(self):
        return len(self.lanes)


# ================= PRIMITIVAS CAD CON SOPORTE DE CAPAS =================

def conectar_autocad():
    """Conecta al dibujo activo de AutoCAD (nunca abre un dibujo nuevo)."""
    if Autocad is None:
        return None
    try:
        import comtypes.client
        comtypes.client.GetActiveObject("AutoCAD.Application")
        acad = Autocad(create_if_not_exists=False)
        acad.prompt("Iniciando exportación de despiece de vigas (V3.0 sin traslapos)...\n")
        return acad
    except Exception:
        return None


def asegurar_capas(acad):
    """Crea las capas estándar del proyecto si no existen en el documento activo."""
    try:
        layers = acad.doc.Layers
        for nombre, color in CAPAS_PROYECTO.items():
            try:
                lyr = layers.Add(nombre)
                lyr.Color = color
            except Exception:
                pass
    except Exception:
        pass


def _aplicar_prop(obj, color_cad=None, layer=None, linetype=None, ltscale=None):
    if obj is None:
        return obj
    if layer:
        try:
            obj.Layer = layer
        except Exception:
            pass
    if color_cad is not None:
        try:
            obj.Color = color_cad
        except Exception:
            pass
    if linetype:
        try:
            obj.Linetype = linetype
            if ltscale is not None:
                obj.LinetypeScale = ltscale
        except Exception:
            pass
    return obj


def dibujar_linea(acad, p1, p2, color_cad=256, layer="VIGA_CONCRETO", linetype=None, ltscale=None):
    linea = acad.model.AddLine(p1, p2)
    return _aplicar_prop(linea, color_cad=color_cad, layer=layer, linetype=linetype, ltscale=ltscale)


def dibujar_rectangulo(acad, x1, y1, x2, y2, color_cad=8, layer="VIGA_CONCRETO"):
    """Dibuja 4 segmentos sin líneas duplicadas."""
    dibujar_linea(acad, P(x1, y1), P(x2, y1), color_cad, layer)
    dibujar_linea(acad, P(x2, y1), P(x2, y2), color_cad, layer)
    dibujar_linea(acad, P(x2, y2), P(x1, y2), color_cad, layer)
    dibujar_linea(acad, P(x1, y2), P(x1, y1), color_cad, layer)


def dibujar_circulo(acad, centro, radio, color_cad=7, layer="TEXTOS"):
    c = acad.model.AddCircle(centro, float(radio))
    return _aplicar_prop(c, color_cad=color_cad, layer=layer)


def agregar_texto(acad, texto, punto, altura=0.11, color_cad=7, layer="TEXTOS", alineacion="izq"):
    """
    Agrega texto CAD con alineación controlada:
      - 'izq': izquierda inferior (por defecto)
      - 'centro': centrado horizontalmente (acAlignmentMiddleCenter = 10 o Center = 1)
      - 'der': alineado a la derecha (acAlignmentRight = 2)
    """
    texto_str = str(texto).strip()
    if not texto_str:
        return None
    t = acad.model.AddText(texto_str, punto, float(altura))
    _aplicar_prop(t, color_cad=color_cad, layer=layer)
    if alineacion == "centro":
        try:
            t.Alignment = 10  # acAlignmentMiddleCenter
            t.TextAlignmentPoint = punto
        except Exception:
            try:
                t.Alignment = 1
                t.TextAlignmentPoint = punto
            except Exception:
                pass
    elif alineacion == "der":
        try:
            t.Alignment = 2  # acAlignmentRight
            t.TextAlignmentPoint = punto
        except Exception:
            pass
    return t


def agregar_texto_centrado(acad, texto, punto, altura=0.11, color_cad=7, layer="TEXTOS"):
    return agregar_texto(acad, texto, punto, altura=altura, color_cad=color_cad, layer=layer, alineacion="centro")


def crear_cota(acad, p1, p2, p_texto, override=None, color_cad=1, escala_txt=0.10, layer="COTAS"):
    """Crea una cota alineada limpia estilo arquitectónico (ticks oblicuos, texto sobre línea)."""
    try:
        cota = acad.model.AddDimAligned(p1, p2, p_texto)
    except Exception:
        return None
    _aplicar_prop(cota, color_cad=color_cad, layer=layer)

    def safe_set(prop, val):
        try:
            setattr(cota, prop, val)
        except Exception:
            pass

    safe_set("TextHeight", float(escala_txt))
    safe_set("ArrowheadSize", float(escala_txt) * 0.65)
    safe_set("ExtensionLineOffset", 0.025)
    safe_set("ExtensionLineExtend", 0.025)
    safe_set("TextGap", 0.025)
    safe_set("TextColor", color_cad)
    safe_set("DimensionLineColor", color_cad)
    safe_set("ExtensionLineColor", color_cad)
    safe_set("Arrowhead1Type", 5)
    safe_set("Arrowhead2Type", 5)
    safe_set("Arrowhead1Block", "_OBLIQUE")
    safe_set("Arrowhead2Block", "_OBLIQUE")
    safe_set("VerticalTextPosition", 1)
    safe_set("DimLine1Suppress", False)
    safe_set("DimLine2Suppress", False)
    if override is not None:
        safe_set("TextOverride", str(override))
    return cota


def dibujar_flecha_horizontal(acad, x_base, y_base, longitud=0.26, apuntar_derecha=True, color_cad=30, layer="CORTES"):
    dx = longitud if apuntar_derecha else -longitud
    aleta_x = 0.09 if apuntar_derecha else -0.09
    aleta_y = 0.055
    dibujar_linea(acad, P(x_base, y_base), P(x_base + dx, y_base), color_cad, layer)
    dibujar_linea(acad, P(x_base + dx, y_base), P(x_base + dx - aleta_x, y_base + aleta_y), color_cad, layer)
    dibujar_linea(acad, P(x_base + dx, y_base), P(x_base + dx - aleta_x, y_base - aleta_y), color_cad, layer)


# ================= 1. HELPERS DE FORMATO Y GANCHOS (ESTILO PLANO ESTRUCTURAL COMPACTO) =================

def _fmt_diam_bar(tipo):
    """Convierte '#5' -> '%%c5/8\"' para rotulado compacto estilo plano estructural."""
    return MAPA_DIAM_CAD.get(str(tipo).strip(), str(tipo).strip())


def _dibujar_gancho_piel(acad, x, y, modo, es_izquierdo, color_cad=3, layer="ACERO_PIEL"):
    """
    Dibuja el gancho de extremo del acero de piel en elevación:
      - 'Ninguno': sin gancho
      - '90°':     pata vertical hacia arriba (HOOK_VIS)
      - '135°':    doblez a 135° hacia el interior de la viga (pata diagonal a 45° interior)
    """
    m = str(modo or "Ninguno").strip()
    if m in ("Ninguno", "", "-"):
        return
    if "135" in m:
        L_g = 0.14
        dx = L_g * math.cos(math.radians(45)) * (1.0 if es_izquierdo else -1.0)
        dy = L_g * math.sin(math.radians(45))
        dibujar_linea(acad, P(x, y), P(x + dx, y + dy), color_cad=color_cad, layer=layer)
    else:
        dibujar_linea(acad, P(x, y), P(x, y + HOOK_VIS), color_cad=color_cad, layer=layer)


def dibujar_cajetin_izquierdo(acad, eje, x_der_cajetin, y_viga_top, y_viga_bot, y_franja_linea):
    """
    Dibuja el cajetín izquierdo compacto de identificación de la viga estrictamente a la izquierda
    del primer apoyo (sin título flotante en la parte superior del dibujo).
    """
    x_izq = x_der_cajetin - W_CAJETIN
    x_der = x_der_cajetin
    h_celda_sup = max(y_viga_top - y_viga_bot, 0.72)
    y_top = y_viga_top
    y_mid = y_top - h_celda_sup
    y_bot = min(y_mid - 0.52, y_franja_linea)

    dibujar_rectangulo(acad, x_izq, y_bot, x_der, y_top, color_cad=8, layer="CUADRO_VIGA")
    dibujar_linea(acad, P(x_izq, y_mid), P(x_der, y_mid), color_cad=8, layer="CUADRO_VIGA")

    nombre_raw = _s(eje.get("eje", "Viga 1"))
    nombre_viga = nombre_raw.replace("Viga ", "").replace("VIGA ", "").strip() or nombre_raw

    vigas = eje.get("vigas", []) or []
    b_val = _f(vigas[0].get("B", 0.30)) if vigas else 0.30
    h_val = _f(vigas[0].get("H", 0.45)) if vigas else 0.45
    fc_val = _f(vigas[0].get("fc", 21.0)) if vigas else 21.0
    fy_val = _f(vigas[0].get("fy", 420.0)) if vigas else 420.0
    dim_str = f"Sec: {b_val*100:.0f}x{h_val*100:.0f} cm"
    mat_str = f"f'c={fc_val:.0f} fy={fy_val:.0f}"

    zonas = eje.get("zonas_cortante", []) or []
    tipo_est = _s(zonas[0].get("tipo_est", "#3")) if zonas else "#3"
    diam_nom = MAPA_DIAM_CAD.get(tipo_est, f"%%c{tipo_est}")

    xc = 0.5 * (x_izq + x_der)
    h_nom = max(0.085, min(0.145, (W_CAJETIN - 0.20) / max(len(nombre_viga) * 0.78, 1.0)))

    agregar_texto_centrado(acad, "VIGA", P(xc, y_mid + h_celda_sup * 0.82), 0.10, 7, "TEXTOS")
    agregar_texto_centrado(acad, nombre_viga, P(xc, y_mid + h_celda_sup * 0.57), h_nom, 7, "TEXTOS")
    agregar_texto_centrado(acad, dim_str, P(xc, y_mid + h_celda_sup * 0.33), 0.09, 7, "TEXTOS")
    agregar_texto_centrado(acad, mat_str, P(xc, y_mid + h_celda_sup * 0.13), 0.082, 8, "TEXTOS")

    y_cel_inf = 0.5 * (y_mid + y_bot)
    agregar_texto_centrado(acad, f"Estribos {diam_nom}", P(xc, y_cel_inf + 0.08), 0.09, 4, "ESTRIBOS")
    agregar_texto_centrado(acad, "Ganchos 135%%d", P(xc, y_cel_inf - 0.09), 0.08, 8, "TEXTOS")
    return x_izq


def _dibujar_simbolo_corte_compacto(acad, xm, y_viga_top, y_viga_bot, letra, color_cad=7, layer="CORTES"):
    """
    Símbolo de corte de sección compacto estilo plano de referencia:
    pequeño bastón en 'L' con flecha a la derecha justo arriba y abajo del concreto de la viga.
    """
    y_t1 = y_viga_top + 0.06
    y_t2 = y_viga_top + 0.22
    dibujar_linea(acad, P(xm, y_t1), P(xm, y_t2), color_cad=color_cad, layer=layer)
    dibujar_flecha_horizontal(acad, xm, y_t2, longitud=0.14, apuntar_derecha=True, color_cad=color_cad, layer=layer)
    agregar_texto_centrado(acad, letra, P(xm + 0.04, y_t2 + 0.095), 0.105, color_cad, layer)

    y_b1 = y_viga_bot - 0.06
    y_b2 = y_viga_bot - 0.22
    dibujar_linea(acad, P(xm, y_b1), P(xm, y_b2), color_cad=color_cad, layer=layer)
    dibujar_flecha_horizontal(acad, xm, y_b2, longitud=0.14, apuntar_derecha=True, color_cad=color_cad, layer=layer)
    agregar_texto_centrado(acad, letra, P(xm + 0.04, y_b2 - 0.105), 0.105, color_cad, layer)


# ================= 2. FRANJA COMPACTA DE FLEJES / ESTRIBOS (COTAS REALES + UNIFICACIÓN) =================

def dibujar_franja_flejes_limpia(acad, eje, y_linea, x_ini_linea, x_fin_linea):
    """
    Franja inferior compacta de flejes con COTAS REALES DE AUTOCAD (AddDimAligned):
      - Línea guía horizontal con ticks en cada cambio de zona y caras de apoyos.
      - Zonas contiguas con traslapo pegado a 2h e igual separación se unifican automáticamente
        mediante aci.unificar_zonas_estribos_para_despiece() para lectura clara en obra.
      - Etiqueta de estribos arriba de la línea y cotas reales en cm debajo usando LaneAllocator.
    Retorna (y_top_usado, y_bot_usado).
    """
    columnas = sorted(eje.get("columnas", []) or [], key=lambda c: _f(c.get("x", 0.0)))
    zonas_raw = eje.get("zonas_cortante", []) or []

    dibujar_linea(acad, P(x_ini_linea, y_linea), P(x_fin_linea, y_linea), color_cad=7, layer="ESTRIBOS")

    if len(columnas) < 2:
        return y_linea + 0.22, y_linea - 0.28

    lanes_txt = LaneAllocator()
    lanes_dim = LaneAllocator()
    ticks_x = set()

    def _tick(xp, alto=0.065):
        xr = round(float(xp), 3)
        if xr not in ticks_x:
            ticks_x.add(xr)
            dibujar_linea(acad, P(xp, y_linea - alto * 0.45), P(xp, y_linea + alto), color_cad=7, layer="ESTRIBOS")

    # Acotar ancho de apoyos (columnas y vigas transversales) con cotas reales de AutoCAD
    for col in columnas:
        xc = _f(col.get("x", 0.0))
        wc = max(_f(col.get("w", 0.40)), 0.10)
        x_cl, x_cr = xc - wc / 2.0, xc + wc / 2.0
        _tick(x_cl, alto=0.08)
        _tick(x_cr, alto=0.08)
        w_cm = int(round(wc * 100.0))
        dim_w = max(wc, _ancho_texto_est(str(w_cm), 0.075) + 0.14)
        lane_d = lanes_dim.reserve(xc - dim_w / 2.0, xc + dim_w / 2.0, pad=0.05)
        y_dim = y_linea - 0.18 - lane_d * 0.24
        crear_cota(acad, P(x_cl, y_linea), P(x_cr, y_linea), P(xc, y_dim), override=str(w_cm), color_cad=8, escala_txt=0.075)

    for i in range(len(columnas) - 1):
        col_i, col_d = columnas[i], columnas[i + 1]
        xi, wi = _f(col_i.get("x", 0.0)), max(_f(col_i.get("w", 0.40)), 0.10)
        xd, wd = _f(col_d.get("x", 0.0)), max(_f(col_d.get("w", 0.40)), 0.10)
        cara_i = xi + wi / 2.0
        cara_d = xd - wd / 2.0
        Ln = cara_d - cara_i
        if Ln <= 0.25:
            continue

        x_f_ini = cara_i + 0.05
        x_f_fin = cara_d - 0.05

        zonas_vano_raw = sorted(
            [z for z in zonas_raw if _f(z.get("x2", 0.0)) > cara_i + 0.02 and _f(z.get("x1", 0.0)) < cara_d - 0.02],
            key=lambda z: _f(z.get("x1", 0.0)),
        )
        # Unificar zonas contiguas (ej. traslapo pegado a zona 2h con misma o casi igual separación)
        zonas_vano = aci.unificar_zonas_estribos_para_despiece(zonas_vano_raw, gap_max_m=0.35, tol_s_cm=1.0)
        if not zonas_vano:
            Lc = min(0.90, (x_f_fin - x_f_ini) / 3.0)
            zonas_vano = [
                {"x1": x_f_ini, "x2": x_f_ini + Lc, "ramas": 2, "tipo_est": "#3", "s_col_cm": 8.0},
                {"x1": x_f_ini + Lc, "x2": x_f_fin - Lc, "ramas": 2, "tipo_est": "#3", "s_col_cm": 15.0},
                {"x1": x_f_fin - Lc, "x2": x_f_fin, "ramas": 2, "tipo_est": "#3", "s_col_cm": 8.0},
            ]

        puntos_zona = [x_f_ini]
        for z_idx, z in enumerate(zonas_vano):
            if z_idx == len(zonas_vano) - 1:
                puntos_zona.append(x_f_fin)
            else:
                zx2 = max(x_f_ini + 0.12, min(x_f_fin - 0.12, _f(z.get("x2", 0.0))))
                if zx2 > puntos_zona[-1] + 0.05:
                    puntos_zona.append(zx2)
        if puntos_zona[-1] < x_f_fin - 0.02:
            puntos_zona.append(x_f_fin)

        for idx in range(len(puntos_zona) - 1):
            x1_z = puntos_zona[idx]
            x2_z = puntos_zona[idx + 1]
            Lz = x2_z - x1_z
            if Lz <= 0.05:
                continue
            _tick(x1_z)
            _tick(x2_z)

            z_info = zonas_vano[min(idx, len(zonas_vano) - 1)]
            s_cm = _f(z_info.get("s_col_cm", 10.0))
            s_txt = f"{s_cm:.0f}" if abs(s_cm - round(s_cm)) < 0.05 else f"{s_cm:.1f}"
            ramas = _i(z_info.get("ramas", 2))
            tipo_est = _s(z_info.get("tipo_est", "#3"))
            diam_txt = MAPA_DIAM_CAD.get(tipo_est, '%%c3/8"')

            s_m = max(s_cm / 100.0, 0.03)
            n_flejes = max(1, int(math.floor(Lz / s_m)) + 1)

            if ramas <= 2:
                texto_nom = f"{n_flejes}e{diam_txt} c/{s_txt}"
            else:
                r_extra = ramas - 2
                texto_nom = f"{n_flejes}(1e+{r_extra}r){diam_txt} c/{s_txt}"

            xm_z = 0.5 * (x1_z + x2_z)
            h_txt = 0.082
            w_txt = _ancho_texto_est(texto_nom, h_txt)
            lane_t = lanes_txt.reserve(xm_z - w_txt / 2.0, xm_z + w_txt / 2.0, pad=0.08)
            y_txt = y_linea + 0.10 + lane_t * 0.16
            agregar_texto_centrado(acad, texto_nom, P(xm_z, y_txt), h_txt, 7, "TEXTOS")

            Lz_cm = int(round(Lz * 100.0))
            dim_w = max(Lz, _ancho_texto_est(str(Lz_cm), 0.08) + 0.14)
            lane_d = lanes_dim.reserve(xm_z - dim_w / 2.0, xm_z + dim_w / 2.0, pad=0.05)
            y_dim = y_linea - 0.18 - lane_d * 0.24
            crear_cota(acad, P(x1_z, y_linea), P(x2_z, y_linea), P(xm_z, y_dim), override=str(Lz_cm), color_cad=4, escala_txt=0.08)

    y_top_usado = y_linea + 0.10 + max(lanes_txt.num_lanes, 1) * 0.16 + 0.04
    y_bot_usado = y_linea - 0.18 - max(lanes_dim.num_lanes, 1) * 0.24 - 0.06
    return y_top_usado, y_bot_usado


# ================= 3. ELEVACIÓN COMPACTA (CAJETÍN IZQ + COTAS REALES + COLOR POR CALIBRE) =================

def _asignar_carriles_bastones(lista_bastones):
    """Asigna carriles horizontales compactos solo para bastones evitando traslapo de barras o etiquetas."""
    bast = sorted([dict(b) for b in lista_bastones], key=lambda x: _f(x.get("x1")))
    alloc = LaneAllocator()
    for b in bast:
        x1, x2 = _f(b.get("x1")), _f(b.get("x2"))
        L_c = (x2 - x1) + _f(b.get("g_ini")) + _f(b.get("g_fin"))
        g1, g2 = _f(b.get("g_ini", 0.0)), _f(b.get("g_fin", 0.0))
        g_note = f" (g={max(g1, g2):.2f})" if (g1 > 0 or g2 > 0) else ""
        txt = f"{_i(b.get('cant'))}{_fmt_diam_bar(b.get('tipo'))} L={L_c:.2f}{g_note}"
        xm = 0.5 * (x1 + x2)
        wt = _ancho_texto_est(txt, 0.085)
        b["track"] = alloc.reserve(min(x1, xm - wt / 2.0), max(x2, xm + wt / 2.0), pad=0.14)
    return bast, alloc.num_lanes


def dibujar_elevacion(acad, eje, y_top_bloque):
    """
    Dibuja un bloque de elevación estructural ULTRA-COMPACTO:
      1. Cajetín izquierdo identificador de la viga ('VIGA', nombre, Sec, f'c/fy, Estribos).
      2. Burbujas de ejes con sección de apoyos + Cotas reales entre ejes (AddDimAligned).
      3. Bastones superiores con cota real de AutoCAD debajo + Continuo superior en UNA línea
         coloreada por calibre (`COLOR_POR_CALIBRE`) y cota real de traslapo.
      4. Cuerpo de concreto a escala real (H_visual = H_viga) con flejes internos, apoyos y
         símbolos de corte compactos (A, B, C...). Líneas punteadas (DASHDOT) solo en ejes.
      5. Continuo inferior + Bastones inferiores + Acero de Piel con ganchos ajustables 90°/135°
         y mismo color por calibre.
      6. Franja inferior compacta de flejes con cotas reales y zonas unificadas.
    """
    L_total = _f(eje.get("L_total", 0.0))
    columnas_raw = eje.get("columnas", []) or []
    vigas_raw = eje.get("vigas", []) or []
    columnas, vigas = aci.sincronizar_apoyos_y_vigas(columnas_raw, vigas_raw)
    eje["columnas"] = columnas
    eje["vigas"] = vigas
    barras = eje.get("barras", []) or []
    cortes = eje.get("cortes", []) or []
    piel_lista = eje.get("acero_piel", []) or eje.get("datos_torsion", []) or []
    zonas_cort = eje.get("zonas_cortante", []) or []

    x_min_col = 0.0
    x_max_col = L_total
    if columnas:
        c0, cn = columnas[0], columnas[-1]
        w0 = max(_f(c0.get("w", 0.40)), 0.10)
        wn = max(_f(cn.get("w", 0.40)), 0.10)
        x_min_col = min(0.0, _f(c0.get("x", 0.0)) - w0 / 2.0)
        x_max_col = max(L_total, _f(cn.get("x", L_total)) + wn / 2.0)

    rec_mm_eje = _f((eje.get("parametros") or {}).get("rec_mm", 40.0), 40.0)
    x_anc_ini, x_anc_fin = aci.calcular_limites_anclaje_extremos(columnas, L_total, rec_mm_eje)

    Hs = [_f(v.get("H", 0.45)) for v in vigas]
    H_viga_real = max(Hs) if Hs else 0.45
    H_visual = max(0.42, min(1.05, H_viga_real))

    cont_sup = sorted([dict(b) for b in barras if _s(b.get("cara")) == "Superior" and _s(b.get("rol")) == "Continuo"], key=lambda x: _f(x.get("x1")))
    bast_sup, n_bast_sup = _asignar_carriles_bastones([b for b in barras if _s(b.get("cara")) == "Superior" and _s(b.get("rol")) != "Continuo"])
    cont_inf = sorted([dict(b) for b in barras if _s(b.get("cara")) == "Inferior" and _s(b.get("rol")) == "Continuo"], key=lambda x: _f(x.get("x1")))
    bast_inf, n_bast_inf = _asignar_carriles_bastones([b for b in barras if _s(b.get("cara")) == "Inferior" and _s(b.get("rol")) != "Continuo"])
    tiene_piel = any(_i(p.get("filas_prov", 0)) > 0 for p in piel_lista)

    tipo_cont_sup = _s(cont_sup[0].get("tipo", "#5"), "#5") if cont_sup else "#5"
    tipo_cont_inf = _s(cont_inf[0].get("tipo", "#5"), "#5") if cont_inf else "#5"
    col_cont_sup = COLOR_POR_CALIBRE.get(tipo_cont_sup, 5)
    col_cont_inf = COLOR_POR_CALIBRE.get(tipo_cont_inf, 5)

    # ---- PRESUPUESTO VERTICAL ULTRA-COMPACTO ----
    y_lbl_apoyo = y_top_bloque - 0.14
    y_burbuja = y_top_bloque - 0.44
    y_dim_ejes = y_burbuja - 0.34

    if n_bast_sup > 0:
        y_bast_sup_top = y_dim_ejes - 0.36
        y_bast_sup_0 = y_bast_sup_top - (n_bast_sup - 1) * DY_BAST
        y_cont_sup = y_bast_sup_0 - 0.50
    else:
        y_bast_sup_0 = y_dim_ejes - 0.36
        y_cont_sup = y_dim_ejes - 0.40

    y_viga_top = y_cont_sup - 0.68
    y_viga_bot = y_viga_top - H_visual
    y_col_top = y_viga_top + 0.18
    y_col_bot = y_viga_bot - 0.18

    y_cont_inf = y_viga_bot - 0.64
    y_bast_inf_0 = y_cont_inf - 0.52
    if n_bast_inf > 0:
        y_after_bot_bars = y_bast_inf_0 - (n_bast_inf - 1) * DY_BAST - 0.28
    else:
        y_after_bot_bars = y_cont_inf - 0.28

    y_piel = y_after_bot_bars - 0.24 if tiene_piel else y_after_bot_bars
    y_franja_linea = (y_piel - 0.44) if tiene_piel else (y_after_bot_bars - 0.40)

    v0 = vigas[0] if vigas else {}

    # ---- EJES, BURBUJAS, APOYOS Y COTA REAL ENTRE EJES ----
    alloc_ap_top = LaneAllocator()
    for i, col in enumerate(columnas):
        x = _f(col.get("x", 0.0))
        w = max(_f(col.get("w", 0.40)), 0.10)
        h_ap = max(_f(col.get("h", col.get("H", w))), 0.20)
        x_izq, x_der = x - w / 2.0, x + w / 2.0
        es_viga_ap = _s(col.get("tipo", "Columna")) == "Viga"
        prop_c = _s(col.get("prop", ""))
        dim_c = _s(col.get("dim_str", f"{w*100:.0f}x{h_ap*100:.0f}cm"))

        pref_ap = "VIGA" if es_viga_ap else "COL"
        dim_clean = dim_c.replace("cm", "").strip()
        ap_txt = f"{pref_ap} {prop_c} ({dim_clean})" if prop_c else f"{pref_ap} ({dim_clean})"
        w_ap_t = _ancho_texto_est(ap_txt, 0.075)
        lane_ap = alloc_ap_top.reserve(x - w_ap_t / 2.0, x + w_ap_t / 2.0, pad=0.06)
        agregar_texto_centrado(
            acad, ap_txt, P(x, y_lbl_apoyo + lane_ap * 0.14), 0.075,
            4 if es_viga_ap else 7, "TEXTOS"
        )

        dibujar_circulo(acad, P(x, y_burbuja), 0.16, color_cad=7, layer="EJES")
        tag_eje = _s(col.get("eje", str(i + 1))) or str(i + 1)
        agregar_texto_centrado(acad, tag_eje, P(x, y_burbuja), 0.125, 7, "TEXTOS")

        # Línea de eje punteada (DASHDOT) SOLO en zona superior de ejes y dentro del nudo (no tacha textos de barras)
        dibujar_linea(acad, P(x, y_burbuja - 0.16), P(x, y_dim_ejes - 0.06), color_cad=9, layer="EJES", linetype="DASHDOT", ltscale=0.35)
        dibujar_linea(acad, P(x, y_col_top + 0.04), P(x, y_col_bot - 0.04), color_cad=9, layer="EJES", linetype="DASHDOT", ltscale=0.35)

        if es_viga_ap:
            h_vis_ap = min(H_visual * 1.05, max(H_visual * 0.55, H_visual * (h_ap / max(H_viga_real, 0.20))))
            y_vt_top = y_viga_top
            y_vt_bot = y_viga_top - h_vis_ap
            dibujar_rectangulo(acad, x_izq, y_vt_bot, x_der, y_vt_top, color_cad=3, layer="COLUMNAS")
            dibujar_linea(acad, P(x_izq, y_vt_bot), P(x_der, y_vt_top), color_cad=3, layer="COLUMNAS")
            dibujar_linea(acad, P(x_izq, y_vt_top), P(x_der, y_vt_bot), color_cad=3, layer="COLUMNAS")
            if y_vt_bot > y_viga_bot + 0.02:
                dibujar_linea(acad, P(x_izq, y_viga_bot), P(x_der, y_viga_bot), color_cad=3, layer="VIGA_CONCRETO")
        else:
            dibujar_linea(acad, P(x_izq, y_col_top), P(x_izq, y_col_bot), color_cad=3, layer="COLUMNAS")
            dibujar_linea(acad, P(x_der, y_col_top), P(x_der, y_col_bot), color_cad=3, layer="COLUMNAS")
            dibujar_linea(acad, P(x_izq - 0.04, y_col_top), P(x_der + 0.04, y_col_top), color_cad=3, layer="COLUMNAS")
            dibujar_linea(acad, P(x_izq - 0.04, y_col_bot), P(x_der + 0.04, y_col_bot), color_cad=3, layer="COLUMNAS")

        if i > 0:
            x_prev = _f(columnas[i - 1].get("x", 0.0))
            dist_ejes = x - x_prev
            crear_cota(
                acad, P(x_prev, y_burbuja - 0.16), P(x, y_burbuja - 0.16),
                P(0.5 * (x_prev + x), y_dim_ejes), override=f"{dist_ejes:.2f}", color_cad=1, escala_txt=0.095
            )

    # ---- CUERPO DE CONCRETO DE LA VIGA + FLEJES INTERNOS + ARMADO ESQUEMÁTICO ----
    alloc_top_beam = LaneAllocator()
    for corte in cortes:
        xm = _f(corte.get("x_mid", -999.0), -999.0)
        if x_min_col - 0.2 <= xm <= x_max_col + 0.2:
            alloc_top_beam.reserve(xm - 0.14, xm + 0.26, pad=0.08)

    if len(columnas) >= 2:
        for i in range(len(columnas) - 1):
            xi, wi = _f(columnas[i].get("x")), max(_f(columnas[i].get("w", 0.40)), 0.10)
            xd, wd = _f(columnas[i + 1].get("x")), max(_f(columnas[i + 1].get("w", 0.40)), 0.10)
            ci, cd = xi + wi / 2.0, xd - wd / 2.0
            if cd > ci:
                dibujar_linea(acad, P(ci, y_viga_top), P(cd, y_viga_top), color_cad=3, layer="VIGA_CONCRETO")
                dibujar_linea(acad, P(ci, y_viga_bot), P(cd, y_viga_bot), color_cad=3, layer="VIGA_CONCRETO")
                zonas_v = aci.unificar_zonas_estribos_para_despiece(
                    [z for z in zonas_cort if _f(z.get("x2", 0.0)) > ci + 0.02 and _f(z.get("x1", 0.0)) < cd - 0.02]
                )
                for zv in zonas_v:
                    zx1 = max(ci + 0.05, _f(zv.get("x1", ci)))
                    zx2 = min(cd - 0.05, _f(zv.get("x2", cd)))
                    s_m = max(_f(zv.get("s_col_cm", 12.0)) / 100.0, 0.06)
                    paso_vis = max(s_m, 0.10)
                    xf = zx1
                    while xf <= zx2 + 1e-4:
                        dibujar_linea(acad, P(xf, y_viga_bot + 0.04), P(xf, y_viga_top - 0.04), color_cad=3, layer="ESTRIBOS")
                        xf += paso_vis

                v_tr = vigas[i] if i < len(vigas) else v0
                sec_lbl = f"{_f(v_tr.get('B', 0.30))*100:.0f}x{_f(v_tr.get('H', 0.45))*100:.0f}"
                x_mid_v = 0.5 * (ci + cd)
                w_sl = _ancho_texto_est(sec_lbl, 0.075) + 0.10
                x_pill = x_mid_v
                for dx_try in (0.0, 0.45, -0.45, 0.85, -0.85):
                    cand_x = x_mid_v + dx_try
                    if ci + 0.30 < cand_x < cd - 0.30:
                        if not any(not (cand_x + w_sl / 2.0 + 0.05 <= a or cand_x - w_sl / 2.0 - 0.05 >= b) for lane_l in alloc_top_beam.lanes for a, b in lane_l):
                            x_pill = cand_x
                            break
                y_pill = y_viga_top + 0.25
                dibujar_rectangulo(acad, x_pill - w_sl / 2.0, y_pill - 0.065, x_pill + w_sl / 2.0, y_pill + 0.065, color_cad=7, layer="TEXTOS")
                agregar_texto_centrado(acad, sec_lbl, P(x_pill, y_pill), 0.075, 7, "TEXTOS")
                alloc_top_beam.reserve(x_pill - w_sl / 2.0, x_pill + w_sl / 2.0, pad=0.05)

        # Armado continuo esquemático dentro de la viga con el COLOR DE SU CALIBRE
        y_sch_top = y_viga_top - 0.06
        y_sch_bot = y_viga_bot + 0.06
        dibujar_linea(acad, P(x_anc_ini, y_sch_top), P(x_anc_fin, y_sch_top), color_cad=col_cont_sup, layer="ACERO_CONTINUO")
        dibujar_linea(acad, P(x_anc_ini, y_sch_top), P(x_anc_ini, y_sch_top - min(0.16, H_visual * 0.35)), color_cad=col_cont_sup, layer="ACERO_CONTINUO")
        dibujar_linea(acad, P(x_anc_fin, y_sch_top), P(x_anc_fin, y_sch_top - min(0.16, H_visual * 0.35)), color_cad=col_cont_sup, layer="ACERO_CONTINUO")
        dibujar_linea(acad, P(x_anc_ini, y_sch_bot), P(x_anc_fin, y_sch_bot), color_cad=col_cont_inf, layer="ACERO_CONTINUO")
        dibujar_linea(acad, P(x_anc_ini, y_sch_bot), P(x_anc_ini, y_sch_bot + min(0.16, H_visual * 0.35)), color_cad=col_cont_inf, layer="ACERO_CONTINUO")
        dibujar_linea(acad, P(x_anc_fin, y_sch_bot), P(x_anc_fin, y_sch_bot + min(0.16, H_visual * 0.35)), color_cad=col_cont_inf, layer="ACERO_CONTINUO")

        # Bastones esquemáticos dentro de la viga con el COLOR DE SU CALIBRE
        for b in bast_sup:
            bx1, bx2 = _f(b["x1"]), _f(b["x2"])
            col_b = COLOR_POR_CALIBRE.get(_s(b.get("tipo", "#5")), 1)
            dibujar_linea(acad, P(bx1, y_sch_top - 0.03), P(bx2, y_sch_top - 0.03), color_cad=col_b, layer="ACERO_BASTON")
        for b in bast_inf:
            bx1, bx2 = _f(b["x1"]), _f(b["x2"])
            col_b = COLOR_POR_CALIBRE.get(_s(b.get("tipo", "#5")), 1)
            dibujar_linea(acad, P(bx1, y_sch_bot + 0.03), P(bx2, y_sch_bot + 0.03), color_cad=col_b, layer="ACERO_BASTON")
    else:
        dibujar_rectangulo(acad, 0.0, y_viga_bot, L_total, y_viga_top, color_cad=3, layer="VIGA_CONCRETO")

    # ---- SÍMBOLOS COMPACTOS DE CORTE DE SECCIÓN ----
    for corte in cortes:
        xm = _f(corte.get("x_mid", -999.0), -999.0)
        if not (x_min_col - 0.2 <= xm <= x_max_col + 0.2):
            continue
        nombre = _s(corte.get("nombre", "A-A"))
        letra = nombre.split("-")[0] if "-" in nombre else (nombre[:1] or "A")
        _dibujar_simbolo_corte_compacto(acad, xm, y_viga_top, y_viga_bot, letra, color_cad=7, layer="CORTES")

    # ---- HELPER PARA DIBUJAR CORRIDA CONTINUA CON COLOR POR CALIBRE Y COTA REAL DE TRASLAPO ----
    def _dibujar_corrida_continua(lista_cont, y_base, es_sup):
        signo_g = -1.0 if es_sup else 1.0
        signo_lap = 1.0 if es_sup else -1.0
        for idx_c, b in enumerate(lista_cont):
            x1, x2 = _f(b["x1"]), _f(b["x2"])
            g1, g2 = _f(b.get("g_ini", 0.0)), _f(b.get("g_fin", 0.0))
            cant, tipo = _i(b.get("cant", 0)), _s(b.get("tipo", "#5"))
            col_cal = COLOR_POR_CALIBRE.get(tipo, 6)
            y_act = y_base + (signo_lap * LAP_OFFSET_Y if (idx_c % 2 == 1) else 0.0)

            dibujar_linea(acad, P(x1, y_act), P(x2, y_act), color_cad=col_cal, layer="ACERO_CONTINUO")
            if g1 > 0:
                dibujar_linea(acad, P(x1, y_act), P(x1, y_act + signo_g * HOOK_VIS), color_cad=col_cal, layer="ACERO_CONTINUO")
            if g2 > 0:
                dibujar_linea(acad, P(x2, y_act), P(x2, y_act + signo_g * HOOK_VIS), color_cad=col_cal, layer="ACERO_CONTINUO")

            L_c = (x2 - x1) + g1 + g2
            g_note = f" (g={max(g1, g2):.2f})" if (g1 > 0 or g2 > 0) else ""
            lbl = f"{cant}{_fmt_diam_bar(tipo)} L={L_c:.2f}{g_note}"
            agregar_texto_centrado(acad, lbl, P(0.5 * (x1 + x2), y_base + (0.12 if es_sup else 0.095)), 0.085, 7, "TEXTOS")

        for i in range(len(lista_cont)):
            for j in range(i + 1, len(lista_cont)):
                ox1 = max(_f(lista_cont[i]["x1"]), _f(lista_cont[j]["x1"]))
                ox2 = min(_f(lista_cont[i]["x2"]), _f(lista_cont[j]["x2"]))
                if ox2 > ox1 + 0.05:
                    lbl_t = f"T={int(round((ox2 - ox1) * 100))}"
                    crear_cota(
                        acad, P(ox1, y_base), P(ox2, y_base),
                        P(0.5 * (ox1 + ox2), y_base - 0.16), override=lbl_t, color_cad=1, escala_txt=0.075
                    )

    # ---- DIBUJO DE ACERO SUPERIOR: CONTINUO + BASTONES (COLOR POR CALIBRE) ----
    _dibujar_corrida_continua(cont_sup, y_cont_sup, es_sup=True)

    for b in bast_sup:
        x1, x2 = _f(b["x1"]), _f(b["x2"])
        g1, g2 = _f(b.get("g_ini", 0.0)), _f(b.get("g_fin", 0.0))
        cant, tipo = _i(b.get("cant", 0)), _s(b.get("tipo", "#5"))
        col_cal = COLOR_POR_CALIBRE.get(tipo, 1)
        track = _i(b.get("track", 0))
        y_act = y_bast_sup_0 + track * DY_BAST

        dibujar_linea(acad, P(x1, y_act), P(x2, y_act), color_cad=col_cal, layer="ACERO_BASTON")
        if g1 > 0:
            dibujar_linea(acad, P(x1, y_act), P(x1, y_act - HOOK_VIS), color_cad=col_cal, layer="ACERO_BASTON")
        if g2 > 0:
            dibujar_linea(acad, P(x2, y_act), P(x2, y_act - HOOK_VIS), color_cad=col_cal, layer="ACERO_BASTON")

        L_c = (x2 - x1) + g1 + g2
        g_note = f" (g={max(g1, g2):.2f})" if (g1 > 0 or g2 > 0) else ""
        agregar_texto_centrado(
            acad, f"{cant}{_fmt_diam_bar(tipo)} L={L_c:.2f}{g_note}",
            P(0.5 * (x1 + x2), y_act + 0.095), 0.085, 7, "TEXTOS"
        )

        col_c = next((c for c in columnas if x1 - 0.25 <= _f(c.get("x")) <= x2 + 0.25), None)
        if col_c:
            cx, cw = _f(col_c.get("x")), max(_f(col_c.get("w", 0.40)), 0.10)
            ci, cd = cx - cw / 2.0, cx + cw / 2.0
            if ci - x1 > 0.15:
                crear_cota(acad, P(x1, y_act), P(ci, y_act), P(0.5 * (x1 + ci), y_act - 0.16), override=f"{int(round((ci - x1) * 100))}", color_cad=1, escala_txt=0.075)
            if x2 - cd > 0.15:
                crear_cota(acad, P(cd, y_act), P(x2, y_act), P(0.5 * (cd + x2), y_act - 0.16), override=f"{int(round((x2 - cd) * 100))}", color_cad=1, escala_txt=0.075)

    # ---- DIBUJO DE ACERO INFERIOR: CONTINUO + BASTONES (COLOR POR CALIBRE) ----
    _dibujar_corrida_continua(cont_inf, y_cont_inf, es_sup=False)

    for b in bast_inf:
        x1, x2 = _f(b["x1"]), _f(b["x2"])
        g1, g2 = _f(b.get("g_ini", 0.0)), _f(b.get("g_fin", 0.0))
        cant, tipo = _i(b.get("cant", 0)), _s(b.get("tipo", "#5"))
        col_cal = COLOR_POR_CALIBRE.get(tipo, 1)
        track = _i(b.get("track", 0))
        y_act = y_bast_inf_0 - track * DY_BAST

        dibujar_linea(acad, P(x1, y_act), P(x2, y_act), color_cad=col_cal, layer="ACERO_BASTON")
        if g1 > 0:
            dibujar_linea(acad, P(x1, y_act), P(x1, y_act + HOOK_VIS), color_cad=col_cal, layer="ACERO_BASTON")
        if g2 > 0:
            dibujar_linea(acad, P(x2, y_act), P(x2, y_act + HOOK_VIS), color_cad=col_cal, layer="ACERO_BASTON")

        L_c = (x2 - x1) + g1 + g2
        g_note = f" (g={max(g1, g2):.2f})" if (g1 > 0 or g2 > 0) else ""
        agregar_texto_centrado(
            acad, f"{cant}{_fmt_diam_bar(tipo)} L={L_c:.2f}{g_note}",
            P(0.5 * (x1 + x2), y_act + 0.095), 0.085, 7, "TEXTOS"
        )

        col_izq = None
        for col in columnas:
            cx, cw = _f(col.get("x")), max(_f(col.get("w", 0.40)), 0.10)
            if cx + cw / 2.0 <= x1 + 0.05:
                col_izq = col
        if col_izq:
            cara_col = _f(col_izq.get("x")) + max(_f(col_izq.get("w", 0.40)), 0.10) / 2.0
            dist = x1 - cara_col
            if dist > 0.15:
                crear_cota(acad, P(cara_col, y_act), P(x1, y_act), P(0.5 * (cara_col + x1), y_act - 0.16), override=f"{int(round(dist * 100))}", color_cad=1, escala_txt=0.075)

    # ---- RIEL DE ACERO DE PIEL / TORSIÓN CON GANCHOS AJUSTABLES (90° / 135°) Y COLOR POR CALIBRE ----
    if tiene_piel:
        for idx_p, p in enumerate(piel_lista):
            filas_p = _i(p.get("filas_prov", 0))
            if filas_p <= 0:
                continue
            tp = _s(p.get("tipo_piel", "#4"))
            col_piel = COLOR_POR_CALIBRE.get(tp, 3)
            px1 = _f(p.get("x1", 0.0))
            px2 = _f(p.get("x2", L_total))
            if px2 <= px1 and idx_p < len(vigas):
                px1 = _f(vigas[idx_p].get("x1", vigas[idx_p].get("x_ini", 0.0)))
                px2 = _f(vigas[idx_p].get("x2", px1 + _f(vigas[idx_p].get("L", 0.0))))
            if p.get("x1_override") is None and px1 <= 0.02:
                px1 = x_anc_ini
            if p.get("x2_override") is None and px2 >= L_total - 0.02:
                px2 = x_anc_fin

            g_izq_modo = _s(p.get("gancho_izq", "Ninguno"), "Ninguno")
            g_der_modo = _s(p.get("gancho_der", "Ninguno"), "Ninguno")
            g_i_m = _f(p.get("g_izq_m", aci.longitud_gancho_piel_m(tp, g_izq_modo)))
            g_d_m = _f(p.get("g_der_m", aci.longitud_gancho_piel_m(tp, g_der_modo)))

            dibujar_linea(acad, P(px1, y_piel), P(px2, y_piel), color_cad=col_piel, layer="ACERO_PIEL")
            _dibujar_gancho_piel(acad, px1, y_piel, g_izq_modo, es_izquierdo=True, color_cad=col_piel, layer="ACERO_PIEL")
            _dibujar_gancho_piel(acad, px2, y_piel, g_der_modo, es_izquierdo=False, color_cad=col_piel, layer="ACERO_PIEL")

            L_p = (px2 - px1) + g_i_m + g_d_m
            g_tags = []
            if g_i_m > 0:
                g_tags.append(f"I:{g_izq_modo.replace('°', '%%d')}")
            if g_d_m > 0:
                g_tags.append(f"D:{g_der_modo.replace('°', '%%d')}")
            g_txt = f" ({' '.join(g_tags)})" if g_tags else ""
            agregar_texto_centrado(
                acad, f"PIEL 2x{filas_p}{_fmt_diam_bar(tp)} L={L_p:.2f}{g_txt}",
                P(0.5 * (px1 + px2), y_piel + 0.095), 0.082, col_piel, "ACERO_PIEL"
            )

    # ---- CAJETÍN IZQUIERDO DE IDENTIFICACIÓN Y FRANJA INFERIOR DE FLEJES ----
    x_cajetin_izq = dibujar_cajetin_izquierdo(
        acad, eje, x_der_cajetin=x_min_col - GAP_CAJETIN,
        y_viga_top=y_viga_top, y_viga_bot=y_viga_bot, y_franja_linea=y_franja_linea
    )
    _, y_franja_bot = dibujar_franja_flejes_limpia(acad, eje, y_franja_linea, x_min_col, x_max_col)

    return {
        "H_visual": H_visual,
        "x_min": x_cajetin_izq,
        "x_max_elev": x_max_col,
        "y_top": y_top_bloque,
        "y_viga_top": y_viga_top,
        "y_bot_elev": y_franja_bot - 0.12,
    }


# ================= 4. CORTES TRANSVERSALES Y DETALLE DE ESTRIBO SIN TRASLAPOS =================

def _calcular_escala_corte(h_mm):
    """Mantiene una altura visual legible (~0.90 a 1.35 m) tanto para vigas de 40 cm como de 100 cm."""
    h_m = max(float(h_mm) / 1000.0, 0.25)
    if h_m <= 0.60:
        return 1.8
    return max(1.1, min(1.8, 1.15 / h_m))


def dibujar_detalle_estribo_limpio(acad, corte, cx, cy_top_est, escala_s):
    """
    Dibuja el detalle de estribo cerrado y (si ramas >= 3) su grapa suplementaria:
      - Cota de altura del estribo a la IZQUIERDA (nunca choca con la grapa).
      - Cota de ancho del estribo ABAJO.
      - Grapa (si ramas >= 3) ampliamente separada a la DERECHA con su cota a su DERECHA.
      - Rótulos claros debajo de cada elemento sin superposición.
    Retorna y_bottom del detalle.
    """
    b_mm = _f(corte.get("b_mm", 300.0))
    h_mm = _f(corte.get("h_mm", 450.0))
    rec_mm = _f(corte.get("rec_mm", 40.0))

    est = corte.get("estribo", {}) if isinstance(corte.get("estribo"), dict) else {}
    tipo_e = _s(est.get("tipo", "#3"), "#3")
    ramas = _i(est.get("ramas", 2), 2)
    df_mm = aci.DIAMETROS_DB.get(tipo_e, 9.5)
    diam_txt = MAPA_DIAM_CAD.get(tipo_e, '%%c3/8"')

    b_est_cm = max(8, int(round((b_mm - 2.0 * rec_mm) / 10.0)))
    h_est_cm = max(10, int(round((h_mm - 2.0 * rec_mm) / 10.0)))
    gancho_cm = int(math.ceil(max(6.0 * df_mm, 75.0) / 10.0))  # ACI 318 Sec. 25.3.2
    L_corte_est_cm = 2 * (b_est_cm + h_est_cm) + 2 * gancho_cm

    w_vis = (b_est_cm / 100.0) * escala_s
    h_vis = (h_est_cm / 100.0) * escala_s
    g_vis = min(0.18, (gancho_cm / 100.0) * escala_s)

    x_shift = -0.32 if ramas >= 3 else 0.0
    xc_est = cx + x_shift
    x_l, x_r = xc_est - w_vis / 2.0, xc_est + w_vis / 2.0
    y_t, y_b = cy_top_est, cy_top_est - h_vis

    # Estribo perimetral cerrado
    dibujar_rectangulo(acad, x_l, y_b, x_r, y_t, color_cad=4, layer="ESTRIBOS")

    # Doble gancho sísmico a 135° en esquina superior derecha
    ang = math.radians(225)
    dibujar_linea(acad, P(x_r, y_t), P(x_r + g_vis * math.cos(ang), y_t + g_vis * math.sin(ang)), 4, "ESTRIBOS")
    dibujar_linea(acad, P(x_r, y_t - 0.04), P(x_r + g_vis * 0.85 * math.cos(ang), y_t - 0.04 + g_vis * 0.85 * math.sin(ang)), 4, "ESTRIBOS")

    # Cotas del estribo: ancho ABAJO, altura a la IZQUIERDA (cero colisión con grapa derecha!)
    crear_cota(acad, P(x_l, y_b), P(x_r, y_b), P(xc_est, y_b - 0.20), override=f"{b_est_cm}", color_cad=4, escala_txt=0.09)
    crear_cota(acad, P(x_l, y_b), P(x_l, y_t), P(x_l - 0.22, 0.5 * (y_b + y_t)), override=f"{h_est_cm}", color_cad=4, escala_txt=0.09)
    agregar_texto(acad, f"g={gancho_cm}", P(x_r + 0.05, y_t - 0.05), 0.075, 4, "ESTRIBOS", alineacion="izq")

    y_lbl = y_b - 0.42
    agregar_texto_centrado(acad, f"Est. {diam_txt}", P(xc_est, y_lbl), 0.09, 7, "TEXTOS")
    agregar_texto_centrado(acad, f"L={L_corte_est_cm}cm", P(xc_est, y_lbl - 0.15), 0.09, 4, "ESTRIBOS")

    # Rama suplementaria / grapa si ramas >= 3
    if ramas >= 3:
        x_grapa = x_r + 0.80
        dibujar_linea(acad, P(x_grapa, y_t), P(x_grapa, y_b), color_cad=4, layer="ESTRIBOS")
        dibujar_linea(acad, P(x_grapa, y_t), P(x_grapa + g_vis * 0.8 * math.cos(math.radians(315)), y_t + g_vis * 0.8 * math.sin(math.radians(315))), 4, "ESTRIBOS")
        dibujar_linea(acad, P(x_grapa, y_b), P(x_grapa + g_vis * 0.8 * math.cos(math.radians(45)), y_b + g_vis * 0.8 * math.sin(math.radians(45))), 4, "ESTRIBOS")

        L_grapa_cm = h_est_cm + 2 * gancho_cm
        # Cota de la grapa a su DERECHA (totalmente separada del estribo)
        crear_cota(acad, P(x_grapa, y_b), P(x_grapa, y_t), P(x_grapa + 0.24, 0.5 * (y_b + y_t)), override=f"{h_est_cm}", color_cad=4, escala_txt=0.09)
        agregar_texto_centrado(acad, f"{ramas-2} Grapa", P(x_grapa, y_lbl), 0.09, 7, "TEXTOS")
        agregar_texto_centrado(acad, f"L={L_grapa_cm}cm", P(x_grapa, y_lbl - 0.15), 0.09, 4, "ESTRIBOS")

    return y_lbl - 0.28


def dibujar_corte_limpio(acad, corte, cx, cy_top):
    """
    Dibuja un corte transversal profesional SIN textos amontonados por barra:
      - Título y coordenada arriba con amplio aire.
      - Rótulos consolidados (Sup: ..., Inf: ..., Piel: ...) fuera del concreto.
      - Acero longitudinal en 1 o 2 capas según ancho real y acero de piel en caras laterales.
      - Ramas interiores alineadas (2, 3, 4 o 6 ramas) + gancho a 135°.
      - Detalle del estribo limpio debajo.
    """
    b_mm = _f(corte.get("b_mm", 300.0))
    h_mm = _f(corte.get("h_mm", 450.0))
    rec_mm = _f(corte.get("rec_mm", 40.0))
    S = _calcular_escala_corte(h_mm)

    b = (b_mm / 1000.0) * S
    h = (h_mm / 1000.0) * S
    rec = (rec_mm / 1000.0) * S

    est = corte.get("estribo", {}) if isinstance(corte.get("estribo"), dict) else {}
    tipo_e = _s(est.get("tipo", "#3"), "#3")
    ramas_e = _i(est.get("ramas", 2), 2)
    s_est_cm = _f(est.get("s_cm", 15.0))
    df_mm = aci.DIAMETROS_DB.get(tipo_e, 9.5)
    df = (df_mm / 1000.0) * S
    inset = rec + df / 2.0

    # 1. Títulos limpios sobre la sección
    nombre = _s(corte.get("nombre", "A-A"), "A-A")
    xm_real = _f(corte.get("x_mid", 0.0))
    agregar_texto_centrado(acad, f"SECCIÓN {nombre}", P(cx, cy_top + 0.54), 0.125, 7, "TEXTOS")
    agregar_texto_centrado(acad, f"(x = {xm_real:.2f} m)", P(cx, cy_top + 0.34), 0.085, 8, "TEXTOS")

    # Resumen superior consolidado (justo arriba de la viga, sin pisar concreto ni título)
    sup_grupos = corte.get("sup", []) if isinstance(corte.get("sup"), list) else []
    inf_grupos = corte.get("inf", []) if isinstance(corte.get("inf"), list) else []
    sup_txt = "Sup: " + ("+".join(f"{_i(g['cant'])}{_s(g['tipo'])}" for g in sup_grupos) or "-")
    inf_txt = "Inf: " + ("+".join(f"{_i(g['cant'])}{_s(g['tipo'])}" for g in inf_grupos) or "-")
    agregar_texto_centrado(acad, sup_txt, P(cx, cy_top + 0.15), 0.09, 5, "ACERO_SUP")

    # 2. Contorno de concreto
    x_l, x_r = cx - b / 2.0, cx + b / 2.0
    y_t, y_b = cy_top, cy_top - h
    dibujar_rectangulo(acad, x_l, y_b, x_r, y_t, color_cad=8, layer="VIGA_CONCRETO")

    # 3. Estribo perimetral + ramas interiores + gancho 135°
    dibujar_rectangulo(acad, x_l + inset, y_b + inset, x_r - inset, y_t - inset, color_cad=4, layer="ESTRIBOS")
    if ramas_e == 3:
        dibujar_linea(acad, P(cx, y_t - inset), P(cx, y_b + inset), 4, "ESTRIBOS")
    elif ramas_e >= 4:
        n_int = ramas_e - 2
        for k in range(1, n_int + 1):
            xf = x_l + inset + k * (b - 2.0 * inset) / (n_int + 1)
            dibujar_linea(acad, P(xf, y_t - inset), P(xf, y_b + inset), 4, "ESTRIBOS")

    hook_len = max(0.07 * S, 6.0 * df)
    x0_h, y0_h = x_r - inset, y_t - inset
    ang = math.radians(225)
    dibujar_linea(acad, P(x0_h, y0_h), P(x0_h + hook_len * math.cos(ang), y0_h + hook_len * math.sin(ang)), 4, "ESTRIBOS")

    # 4. Barras longitudinales (Continuas siempre en esquinas; Bastones estrictamente entre continuas)
    def colocar_capa_barras(grupos, es_sup):
        bars_pos = aci.distribuir_barras_en_seccion(grupos, b_mm, rec_mm, df_mm)
        if not bars_pos:
            return
        db_max_mm = max(item["db_mm"] for item in bars_pos)
        db_max = (db_max_mm / 1000.0) * S
        col_c = 5 if es_sup else 3
        lyr = "ACERO_SUP" if es_sup else "ACERO_INF"
        r_min = max(db_max / 2.0, 0.016)

        for item in bars_pos:
            xb = (float(item["x_mm"]) / 1000.0) * S
            c_idx = int(item["capa"])
            t_b = str(item.get("tipo", "#5"))
            col_b_cal = COLOR_POR_CALIBRE.get(t_b, col_c)
            db_vis = (float(item["db_mm"]) / 1000.0) * S
            dy_c = c_idx * ((25.0 + db_max_mm) / 1000.0 * S)
            y_bar = (y_t - (rec + df + db_max / 2.0 + dy_c)) if es_sup else (y_b + (rec + df + db_max / 2.0 + dy_c))
            r_bar = max(r_min, db_vis / 2.0)
            dibujar_circulo(acad, P(cx + xb, y_bar), r_bar, color_cad=col_b_cal, layer=lyr)
            if item.get("rol") == "Bastón":
                # Doble aro discreto en CAD para identificar visualmente los bastones (siempre interiores)
                dibujar_circulo(acad, P(cx + xb, y_bar), r_bar * 0.45, color_cad=col_b_cal, layer=lyr)

    colocar_capa_barras(sup_grupos, True)
    colocar_capa_barras(inf_grupos, False)

    # 5. Acero de piel / lateral (si existe en este corte)
    piel = corte.get("piel", {}) if isinstance(corte.get("piel"), dict) else {}
    n_filas_p = _i(piel.get("filas", 0))
    tipo_p = _s(piel.get("tipo", "#4"))
    if n_filas_p > 0:
        col_p_cal = COLOR_POR_CALIBRE.get(tipo_p, 3)
        dbp_mm = aci.DIAMETROS_DB.get(tipo_p, 12.7)
        dbp = (dbp_mm / 1000.0) * S
        r_p = max(dbp / 2.0, 0.014)
        y_top_p = y_t - (rec + df + 0.03 * S)
        y_bot_p = y_b + (rec + df + 0.03 * S)
        xl_p = x_l + inset + df / 2.0 + r_p
        xr_p = x_r - inset - df / 2.0 - r_p
        for k in range(1, n_filas_p + 1):
            yp = y_top_p + k * (y_bot_p - y_top_p) / (n_filas_p + 1)
            dibujar_circulo(acad, P(xl_p, yp), r_p, color_cad=col_p_cal, layer="ACERO_PIEL")
            dibujar_circulo(acad, P(xr_p, yp), r_p, color_cad=col_p_cal, layer="ACERO_PIEL")
        # Etiqueta limpia a la izquierda del concreto
        agregar_texto(acad, f"Piel 2x{n_filas_p}{tipo_p}", P(x_l - 0.14, 0.5 * (y_t + y_b)), 0.085, col_p_cal, "ACERO_PIEL", alineacion="der")

    # 6. Cotas físicas de concreto en cm (base abajo, altura derecha)
    b_cm = int(round(b_mm / 10.0))
    h_cm = int(round(h_mm / 10.0))
    crear_cota(acad, P(x_l, y_b), P(x_r, y_b), P(cx, y_b - 0.22), override=str(b_cm), color_cad=1, escala_txt=0.105)
    crear_cota(acad, P(x_r, y_b), P(x_r, y_t), P(x_r + 0.24, 0.5 * (y_t + y_b)), override=str(h_cm), color_cad=1, escala_txt=0.105)

    # Rótulo inferior de acero y estribo claramente debajo de la cota de base
    agregar_texto_centrado(acad, inf_txt, P(cx, y_b - 0.44), 0.09, 3, "ACERO_INF")
    est_txt = f"Est: {tipo_e} c/{s_est_cm:.0f}cm ({ramas_e}r)"
    agregar_texto_centrado(acad, est_txt, P(cx, y_b - 0.60), 0.085, 4, "ESTRIBOS")

    # 7. Detalle del estribo debajo de los rótulos (amplia separación)
    y_top_det = y_b - 0.85
    y_bot_det = dibujar_detalle_estribo_limpio(acad, corte, cx, y_top_det, escala_s=S)
    return y_bot_det


def dibujar_cortes_derecha(acad, eje, x_base, y_top_cortes):
    """Organiza los cortes transversales a la derecha en cuadrícula con espaciamiento DINÁMICO."""
    cortes = eje.get("cortes", []) or []
    if not cortes:
        return 0.0, y_top_cortes

    # Calcular dimensiones máximas reales para evitar cualquier colisión entre celdas
    max_b_vis = 0.0
    max_h_vis = 0.0
    tiene_grapa = False
    tiene_piel = False
    for ct in cortes:
        b_mm, h_mm = _f(ct.get("b_mm", 300.0)), _f(ct.get("h_mm", 450.0))
        S = _calcular_escala_corte(h_mm)
        max_b_vis = max(max_b_vis, (b_mm / 1000.0) * S)
        max_h_vis = max(max_h_vis, (h_mm / 1000.0) * S)
        est = ct.get("estribo", {}) or {}
        if _i(est.get("ramas", 2)) >= 3:
            tiene_grapa = True
        piel = ct.get("piel", {}) or {}
        if _i(piel.get("filas", 0)) > 0:
            tiene_piel = True

    delta_x = max(2.85, max_b_vis + (2.10 if tiene_grapa else 1.40) + (0.75 if tiene_piel else 0.0))
    delta_y = max(4.15, 2.0 * max_h_vis + 2.85)

    N = len(cortes)
    if N <= 3:
        nrows, ncols = 1, N
    else:
        ncols = min(4, math.ceil(N / 2.0))
        nrows = math.ceil(N / float(ncols))

    y_min_usado = y_top_cortes
    margen_izq_celda = 0.95 + (0.55 if tiene_piel else 0.0)
    for idx, corte in enumerate(cortes):
        row = idx // ncols
        col = idx % ncols
        cx = x_base + margen_izq_celda + col * delta_x
        cy_top = y_top_cortes - 0.55 - row * delta_y
        y_b = dibujar_corte_limpio(acad, corte, cx, cy_top)
        y_min_usado = min(y_min_usado, y_b)

    ancho_usado = margen_izq_celda + ncols * delta_x
    return ancho_usado, y_min_usado


# ================= 5. CUADRO DE BARRAS (CARTILLA DE ACERO) Y NOTAS ESTRUCTURALES =================

def dibujar_cuadro_barras_y_notas(acad, eje, x_ini, y_top):
    """
    Dibuja de forma ordenada y legible al imprimir:
      - Izquierda: Cuadro de Barras / Cartilla de Acero (Marca, Ubicación, Calibre, Cant., L.Corte, Gancho, Peso kg)
        + Fila de TOTAL ACERO (kg) y cuantía (kg/m³).
      - Derecha: Cuadro de Notas Estructurales y Resumen de Verificación Normativa ACI 318.
    Retorna (x_max_usado, y_bottom_usado).
    """
    cuadro = eje.get("cuadro_barras")
    if not isinstance(cuadro, dict) or not cuadro.get("filas"):
        cuadro = aci.calcular_cuadro_barras_eje(eje)

    filas = cuadro.get("filas", [])
    peso_tot = _f(cuadro.get("peso_total_kg", 0.0))
    vol_conc = _f(cuadro.get("vol_concreto_m3", 0.0))
    cuantia = _f(cuadro.get("cuantia_kg_m3", 0.0))

    # Definición de columnas del cuadro de barras (anchos generosos para 0 desborde de texto)
    cols_def = [
        ("Marca", 0.72),
        ("Ubicación / Tipo", 2.15),
        ("Cal.", 0.65),
        ("Cant.", 0.68),
        ("L.Corte(m)", 1.05),
        ("Ganchos", 1.05),
        ("Peso(kg)", 0.98),
    ]
    w_tabla = sum(w for _, w in cols_def)
    h_tit = 0.34
    h_hdr = 0.28
    h_row = 0.25

    y_cur = y_top
    # Título tabla
    dibujar_rectangulo(acad, x_ini, y_cur - h_tit, x_ini + w_tabla, y_cur, color_cad=8, layer="CUADRO_BARRAS")
    agregar_texto_centrado(
        acad, f"CUADRO DE BARRAS - {_s(eje.get('eje', 'VIGA'))}",
        P(x_ini + w_tabla / 2.0, y_cur - h_tit / 2.0), 0.115, 7, "TEXTOS"
    )
    y_cur -= h_tit

    # Encabezados
    dibujar_rectangulo(acad, x_ini, y_cur - h_hdr, x_ini + w_tabla, y_cur, color_cad=8, layer="CUADRO_BARRAS")
    x_c = x_ini
    for titulo, w_c in cols_def:
        agregar_texto_centrado(acad, titulo, P(x_c + w_c / 2.0, y_cur - h_hdr / 2.0), 0.088, 7, "TEXTOS")
        if x_c > x_ini:
            dibujar_linea(acad, P(x_c, y_cur), P(x_c, y_cur - h_hdr), 8, "CUADRO_BARRAS")
        x_c += w_c
    y_cur -= h_hdr

    # Filas de datos
    for fila in filas:
        y_next = y_cur - h_row
        dibujar_rectangulo(acad, x_ini, y_next, x_ini + w_tabla, y_cur, color_cad=8, layer="CUADRO_BARRAS")
        vals = [
            _s(fila.get("marca", "")),
            _s(fila.get("ubicacion", "")),
            _s(fila.get("tipo", "")),
            str(_i(fila.get("cant", 0))),
            f"{_f(fila.get('L_corte_m', 0)):.2f}",
            _s(fila.get("gancho_m", "-")),
            f"{_f(fila.get('peso_kg', 0)):.1f}",
        ]
        x_c = x_ini
        for idx_col, ((_, w_c), val) in enumerate(zip(cols_def, vals)):
            if idx_col > 0:
                dibujar_linea(acad, P(x_c, y_cur), P(x_c, y_next), 8, "CUADRO_BARRAS")
            if idx_col == 1:
                agregar_texto(acad, val, P(x_c + 0.08, y_cur - h_row / 2.0 - 0.04), 0.082, 7, "TEXTOS", alineacion="izq")
            else:
                agregar_texto_centrado(acad, val, P(x_c + w_c / 2.0, y_cur - h_row / 2.0), 0.082, 7, "TEXTOS")
            x_c += w_c
        y_cur = y_next

    # Fila de TOTALES
    y_next = y_cur - h_hdr
    dibujar_rectangulo(acad, x_ini, y_next, x_ini + w_tabla, y_cur, color_cad=7, layer="CUADRO_BARRAS")
    agregar_texto(
        acad,
        f"TOTAL ACERO: {peso_tot:.1f} kg   |   Vol. Concreto: {vol_conc:.2f} m3   |   Cuantía: {cuantia:.1f} kg/m3",
        P(x_ini + 0.12, y_cur - h_hdr / 2.0 - 0.04), 0.088, 7, "TEXTOS", alineacion="izq",
    )
    y_bot_tabla = y_next

    # ---- CUADRO DE NOTAS ESTRUCTURALES (A LA DERECHA DEL CUADRO DE BARRAS) ----
    x_notas = x_ini + w_tabla + 0.65
    w_notas = 7.40
    vigas = eje.get("vigas", []) or []
    fc_v = _f(vigas[0].get("fc", 21.0)) if vigas else 21.0
    fy_v = _f(vigas[0].get("fy", 420.0)) if vigas else 420.0
    param = eje.get("parametros", {}) or {}
    rec_cm = _f(param.get("rec_mm", 40.0)) / 10.0
    ver = eje.get("verificacion", {}) or {}
    piel_act = any(_i(p.get("filas_prov", 0)) > 0 for p in (eje.get("acero_piel") or []))

    notas = [
        f"1. NORMA DE DISEÑO: ACI 318-19/25 (Pórtico Especial DES - Cap. 18) / NSR-10.",
        f"2. MATERIALES: Concreto f'c = {fc_v:.0f} MPa, Acero corrugado ASTM A706 fy = {fy_v:.0f} MPa.",
        f"3. RECUBRIMIENTO LIBRE A ESTRIBOS: r = {rec_cm:.1f} cm en todas las caras.",
        "4. ESTRIBOS CERRADOS: Primer estribo a 5 cm de cara de columna; ganchos a 135%%d (ext. >= max(6db, 7.5 cm)).",
        "5. TRASLAPOS: Prohibidos dentro de nudos y zonas de confinamiento 2h (ACI 318 Sec. 18.6.3.3).",
        "6. CONFINAMIENTO EN TRASLAPOS: Estribos cerrados con separación <= min(d/4, 10 cm).",
    ]
    if piel_act:
        notas.append("7. ACERO DE PIEL / TORSIÓN: Distribuido uniformemente en ambas caras laterales (ACI 9.7.2.3 / 9.7.5).")
    if ver:
        notas.append(
            f"8. VERIFICACIÓN: Flexión={_s(ver.get('flexion_estado','OK'))} (DCR={_f(ver.get('flexion_dcr',0)):.2f}) | "
            f"Cortante={_s(ver.get('cortante_estado','OK'))} (DCR={_f(ver.get('cortante_dcr',0)):.2f}) | "
            f"Torsión={_s(ver.get('torsion_estado','NO REQ.'))}."
        )

    h_nota_row = 0.24
    h_box_notas = h_tit + len(notas) * h_nota_row + 0.16
    y_bot_notas = y_top - h_box_notas

    dibujar_rectangulo(acad, x_notas, y_bot_notas, x_notas + w_notas, y_top, color_cad=8, layer="CUADRO_BARRAS")
    dibujar_linea(acad, P(x_notas, y_top - h_tit), P(x_notas + w_notas, y_top - h_tit), 8, "CUADRO_BARRAS")
    agregar_texto_centrado(
        acad, "NOTAS ESTRUCTURALES Y ESPECIFICACIONES DE CONSTRUCCIÓN",
        P(x_notas + w_notas / 2.0, y_top - h_tit / 2.0), 0.11, 7, "TEXTOS"
    )
    y_n = y_top - h_tit - 0.18
    for linea_n in notas:
        agregar_texto(acad, linea_n, P(x_notas + 0.14, y_n), 0.082, 7, "TEXTOS", alineacion="izq")
        y_n -= h_nota_row

    return x_notas + w_notas, min(y_bot_tabla, y_bot_notas)


# ================= 5. ORQUESTADOR DE BLOQUES COMPACTO (SIN CUADRO DE BARRAS NI NOTAS) =================

def dibujar_proyecto_en_backend(acad, ejes, y_inicio=0.0):
    """
    Dibuja una lista de vigas (ejes) desde el JSON unificado sobre el backend CAD dado.
    Diseño compacto sin cuadro de barras ni notas estructurales:
      [Elevación Compacta + Continuo Magenta / Bastón Rojo + Flejes]  |  [Cortes de Sección + Estribos]
    Retorna (resumen_nombres, y_cursor_final).
    """
    asegurar_capas(acad)
    y_cursor = float(y_inicio)
    resumen = []

    for eje in ejes:
        nombre = _s(eje.get("eje", "Viga"))
        # 1. Elevación compacta y despiece explotado
        geom_elev = dibujar_elevacion(acad, eje, y_top_bloque=y_cursor)

        # 2. Cortes transversales y detalles de estribo a la derecha (sin modificar su geometría)
        x_cortes = geom_elev["x_max_elev"] + GAP_CORTES_X
        _, y_bot_cortes = dibujar_cortes_derecha(acad, eje, x_base=x_cortes, y_top_cortes=y_cursor - 0.10)

        y_bloque_bot = min(geom_elev["y_bot_elev"], y_bot_cortes)
        y_cursor = y_bloque_bot - GAP_EJES
        resumen.append(f"• {nombre}")

    return resumen, y_cursor


def main():
    root = tk.Tk()
    root.withdraw()

    ruta_json = filedialog.askopenfilename(
        title="Selecciona el JSON acumulado de Despieces",
        filetypes=[("Archivos JSON", "*.json")],
    )
    if not ruta_json:
        return

    with open(ruta_json, "r", encoding="utf-8") as f:
        data = json.load(f)

    if isinstance(data, dict) and "ejes" in data:
        ejes = data["ejes"]
    elif isinstance(data, dict):
        ejes = [data]
    else:
        return messagebox.showerror("Error", "Formato de JSON no reconocido.")

    if not ejes:
        return messagebox.showwarning("Aviso", "El JSON no contiene ejes.")

    acad = conectar_autocad()
    if acad is None:
        return messagebox.showerror(
            "Error de Conexión",
            "No hay ningún dibujo de AutoCAD abierto.\n"
            "Abre (o crea) tu plano en AutoCAD y vuelve a ejecutar.\n"
            "Los despieces se acumularán todos en ese MISMO archivo.",
        )

    try:
        y_offset = float(acad.doc.GetVariable("USERR1"))
    except Exception:
        y_offset = 0.0

    if y_offset == 0.0:
        for var, val in [("DIMSCALE", 1.0), ("DIMBLK", "_OBLIQUE"), ("DIMTAD", 1), ("DIMTXT", 0.10), ("DIMASZ", 0.08)]:
            try:
                acad.doc.SetVariable(var, val)
            except Exception:
                pass
        for lt in ("DOT", "DASHDOT", "CENTER"):
            try:
                acad.doc.Linetypes.Load(lt, "acad.lin")
            except Exception:
                pass

    resumen, y_final = dibujar_proyecto_en_backend(acad, ejes, y_inicio=-y_offset)

    try:
        acad.doc.SetVariable("USERR1", abs(y_final))
    except Exception:
        pass

    messagebox.showinfo(
        "¡Exportación Exitosa!",
        f"Se exportaron {len(resumen)} viga(s) al dibujo activo de AutoCAD:\n"
        + "\n".join(resumen[:15])
        + ("\n..." if len(resumen) > 15 else "")
        + "\n\nIncluye: diseño compacto, acero continuo (magenta) vs bastones (rojo), acero de piel con ganchos 90°/135°, estribos unificados y cortes de sección.",
    )


if __name__ == "__main__":
    main()

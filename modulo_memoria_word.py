# -*- coding: utf-8 -*-
"""
Puente Python <-> Módulo VBA para generación de Memoria de Cálculo en Microsoft Word (.docx)
Siguiendo NSR-10 (Título C - DES) y ACI 318-19/25.
"""

import os
import sys
import math
import datetime
import tempfile
import subprocess

import motor_diseno_aci318 as aci


def obtener_ruta_recurso(rel_path):
    """Resuelve rutas tanto en entorno Python normal como dentro del binario empaquetado (.exe)."""
    candidatos = []
    if getattr(sys, "frozen", False):
        if hasattr(sys, "_MEIPASS"):
            candidatos.append(os.path.join(sys._MEIPASS, rel_path))
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        candidatos.append(os.path.join(exe_dir, rel_path))
        candidatos.append(os.path.join(exe_dir, "_internal", rel_path))
    here = os.path.dirname(os.path.abspath(__file__))
    candidatos.append(os.path.join(here, rel_path))
    candidatos.append(os.path.join(os.path.dirname(here), rel_path))
    for p in candidatos:
        if os.path.exists(p):
            return os.path.abspath(p)
    return os.path.abspath(candidatos[-1])


def _metricas_demanda_viga(entry):
    """Extrae |Mu|máx (kN·m), Ve,máx (kN) y Tu,máx (kN·m) de un registro de viga."""
    dem = entry.get("demandas", {}) or {}
    envs = dem.get("env_nsr") or dem.get("env_raw") or entry.get("env_nsr") or entry.get("env_raw") or []
    mu_max = 0.0
    vu_env_max = 0.0
    tu_max = 0.0
    for tr in envs:
        mu_max = max(
            mu_max,
            max((abs(float(x)) for x in tr.get("m_neg", [])), default=0.0),
            max((abs(float(x)) for x in tr.get("m_pos", [])), default=0.0),
        )
        vu_env_max = max(
            vu_env_max,
            max((abs(float(x)) for x in tr.get("v_pos", [])), default=0.0),
            max((abs(float(x)) for x in tr.get("v_neg", [])), default=0.0),
        )
        tu_max = max(tu_max, max((abs(float(x)) for x in tr.get("t_abs", [])), default=0.0))

    zonas = entry.get("zonas_cortante", []) or []
    ve_max = max((float(z.get("V_diseno", 0.0)) for z in zonas), default=vu_env_max)
    for t in (entry.get("datos_torsion") or entry.get("acero_piel") or []):
        tu_max = max(tu_max, float(t.get("Tu", 0.0)))

    return {"mu_max": mu_max, "ve_max": max(ve_max, vu_env_max), "tu_max": tu_max}


def seleccionar_viga_mas_cargada(entradas):
    """
    Selecciona automáticamente la viga más cargada entre todas las vigas diseñadas de la sesión.
    Criterio: mayor |Mu|máx (desempate por Ve,máx y luego Tu,máx).
    """
    validas = [e for e in (entradas or []) if isinstance(e, dict) and e.get("vigas")]
    if not validas:
        return None, {"mu_max": 0.0, "ve_max": 0.0, "tu_max": 0.0}

    mejor_e = None
    mejor_m = None
    mejor_clave = (-1.0, -1.0, -1.0)
    for e in validas:
        m = _metricas_demanda_viga(e)
        clave = (m["mu_max"], m["ve_max"], m["tu_max"])
        if clave > mejor_clave:
            mejor_clave = clave
            mejor_e = e
            mejor_m = m
    return mejor_e, mejor_m


def _limpiar_pipe(txt):
    return str(txt or "").replace("|", "/").replace("\r", " ").replace("\n", " ").strip()


def construir_datos_memoria_calculo(entry):
    """
    Recalcula y organiza todas las cifras de diseño NSR-10 / ACI 318 de la viga
    para entregarlas al módulo VBA de Microsoft Word.
    """
    nombre = str(entry.get("eje", "Viga 1")).strip() or "Viga 1"
    columnas, vigas = aci.sincronizar_apoyos_y_vigas(
        entry.get("columnas", []) or [], entry.get("vigas", []) or []
    )
    barras = entry.get("barras", []) or []
    zonas = entry.get("zonas_cortante", []) or []
    torsion = entry.get("datos_torsion") or entry.get("acero_piel") or []
    param = entry.get("parametros", {}) or {}
    dem = entry.get("demandas", {}) or {}
    prefs = aci.normalizar_preferencias_detallado(param.get("preferencias_detallado"))

    rec_mm = float(param.get("rec_mm", 40.0))
    es_des = bool(param.get("aplicar_nsr_envolvente", True))
    usar_rampa_ld = bool(prefs.get("considerar_rampa_ld", True))
    env_use = dem.get("env_nsr") if (es_des and dem.get("env_nsr")) else (dem.get("env_raw") or dem.get("env_nsr") or [])
    combos = param.get("combos_usados") or ["Envolvente sísmica NSR-10 / ACI 318"]

    diam_est = aci.DIAMETROS_DB.get(zonas[0]["tipo_est"], 9.5) if zonas else 9.5
    verif_flex = aci.verificar_flexion_eje_completo(
        vigas_graficas=vigas,
        columnas_graficas=columnas,
        envolventes_tramos=env_use,
        barras=barras,
        rec_mm=rec_mm,
        diam_est_mm=diam_est,
        datos_torsion=torsion,
        es_des=es_des,
        considerar_rampa_ld=usar_rampa_ld,
    )
    cuadro = aci.calcular_cuadro_barras_eje({
        "vigas": vigas,
        "barras": barras,
        "zonas_cortante": zonas,
        "acero_piel": torsion,
        "parametros": {"rec_mm": rec_mm},
    })
    metricas = _metricas_demanda_viga(entry)

    v0 = vigas[0] if vigas else {}
    fc_ref = float(v0.get("fc", 21.0))
    fy_ref = float(v0.get("fy", 420.0))
    phi_cort = 0.60 if bool(param.get("usar_phi_sismico_060", False)) else 0.75

    # 1. Tabla de secciones y chequeo 18.6.2.1
    secciones_rows = []
    for iv, v in enumerate(vigas):
        B_cm = float(v.get("B", 0.30)) * 100.0
        H_cm = float(v.get("H", 0.45)) * 100.0
        L_eje = float(v.get("L", 0.0))
        Ln = max(0.0, L_eje - 0.5 * (float(v.get("w_izq", 0.0)) + float(v.get("w_der", 0.0))))
        d_m = max((H_cm * 10.0 - rec_mm - diam_est - 9.5) / 1000.0, 0.1)
        ok_ln = (Ln >= 4.0 * d_m - 1e-3)
        ok_bw = (B_cm * 10.0 >= max(0.3 * H_cm * 10.0, 250.0) - 1e-3)
        chk_txt = "OK" if (ok_ln and ok_bw) else ("REVISAR " + ("Ln<4d " if not ok_ln else "") + ("bw" if not ok_bw else ""))
        secciones_rows.append("|".join([
            f"V{iv+1}", _limpiar_pipe(v.get("prop", f"V{B_cm:.0f}x{H_cm:.0f}")),
            f"{B_cm:.0f}", f"{H_cm:.0f}", f"{L_eje:.2f}", f"{Ln:.2f}",
            f"{float(v.get('fc', fc_ref)):.0f}", f"{float(v.get('fy', fy_ref)):.0f}", chk_txt.strip()
        ]))

    # 2. Tabla de apoyos
    apoyos_rows = []
    for ic, c in enumerate(columnas):
        apoyos_rows.append("|".join([
            _limpiar_pipe(c.get("eje", str(ic + 1))),
            f"{float(c.get('x', 0.0)):.2f}",
            _limpiar_pipe(c.get("tipo", "Columna")),
            _limpiar_pipe(c.get("prop", "")),
            f"{float(c.get('B', c.get('w', 0.40)))*100:.0f}",
            f"{float(c.get('H', c.get('h', 0.40)))*100:.0f}",
        ]))

    # 3. Solicitaciones por tramo + 4. Verificación a flexión por puntos críticos (Izq, Centro, Der de cada tramo)
    solic_rows = []
    flex_rows = []
    ext_hi, ext_hd = aci.calcular_ext_hooks_columnas(columnas, rec_mm)

    def _desc_acero_en_x(x_pt, cara_busq):
        partes = []
        cont_grupos = {}
        bast_grupos = {}
        for b in barras:
            if b.get("cara") != cara_busq:
                continue
            if float(b["x1"]) - 1e-4 <= x_pt <= float(b["x2"]) + 1e-4:
                k_t = str(b.get("tipo", "#5"))
                if b.get("rol") == "Continuo":
                    cont_grupos[k_t] = max(cont_grupos.get(k_t, 0), int(b.get("cant", 0)))
                else:
                    bast_grupos[k_t] = bast_grupos.get(k_t, 0) + int(b.get("cant", 0))
        for k_t, cnt in cont_grupos.items():
            partes.append(f"{cnt}{k_t}(C)")
        for k_t, cnt in bast_grupos.items():
            partes.append(f"{cnt}{k_t}(B)")
        return "+".join(partes) if partes else "-"

    for iv, v in enumerate(vigas):
        x1v = float(v.get("x1", v.get("x_ini", 0.0)))
        x2v = float(v.get("x2", x1v + float(v.get("L", 0.0))))
        fi = x1v + float(v.get("w_izq", 0.0)) / 2.0
        fd = x2v - float(v.get("w_der", 0.0)) / 2.0
        b_mm = float(v.get("B", 0.30)) * 1000.0
        h_mm = float(v.get("H", 0.45)) * 1000.0
        fc_v = float(v.get("fc", fc_ref))
        fy_v = float(v.get("fy", fy_ref))

        mu_ni, mu_nd, mu_p_max, vu_e_max, tu_v_max, pu_c = 0.0, 0.0, 0.0, 0.0, 0.0, 0.0
        if env_use and iv < len(env_use):
            tr = env_use[iv]
            xs_t = tr.get("x", [])
            mn_t = tr.get("m_neg", [])
            mp_t = tr.get("m_pos", [])
            if xs_t and mn_t:
                mu_ni = abs(min(0.0, float(mn_t[0])))
                mu_nd = abs(min(0.0, float(mn_t[-1])))
            if mp_t:
                mu_p_max = max((max(0.0, float(m)) for m in mp_t), default=0.0)
            vu_e_max = max(
                max((abs(float(x)) for x in tr.get("v_pos", [])), default=0.0),
                max((abs(float(x)) for x in tr.get("v_neg", [])), default=0.0),
            )
            tu_v_max = max((abs(float(x)) for x in tr.get("t_abs", [])), default=0.0)
            pu_c = float(tr.get("pu_comp", tr.get("pu", 0.0)))

        zonas_tr = [z for z in zonas if z.get("viga_idx") == iv]
        ve_v_max = max((float(z.get("V_diseno", 0.0)) for z in zonas_tr), default=vu_e_max)
        solic_rows.append("|".join([
            f"V{iv+1}", f"{mu_ni:.1f}", f"{mu_nd:.1f}", f"{mu_p_max:.1f}",
            f"{vu_e_max:.1f}", f"{ve_v_max:.1f}", f"{tu_v_max:.2f}", f"{pu_c:.1f}"
        ]))

        # Puntos de verificación representativos: Cara Izq (-), Centro (+), Cara Der (-)
        puntos_eval = [
            (f"V{iv+1} Cara Izq", fi + 0.02, "Negativo (-) Sup", mu_ni, "Superior"),
            (f"V{iv+1} Centro Luz", 0.5 * (fi + fd), "Positivo (+) Inf", mu_p_max, "Inferior"),
            (f"V{iv+1} Cara Der", fd - 0.02, "Negativo (-) Sup", mu_nd, "Superior"),
        ]
        for lbl_pt, x_pt, sent, mu_pt, cara_pt in puntos_eval:
            ac = aci.obtener_acero_efectivo_en_x(
                x_pt, barras, considerar_rampa_ld=usar_rampa_ld, fc=fc_v, fy=fy_v,
                ext_hook_izq=ext_hi, ext_hook_der=ext_hd
            )
            if cara_pt == "Superior":
                as_ef, as_comp, d_tr, d_cp, n_tr = ac["As_sup"], ac["As_inf"], ac["d_sup_max"], ac["d_inf_max"], ac["n_sup"]
            else:
                as_ef, as_comp, d_tr, d_cp, n_tr = ac["As_inf"], ac["As_sup"], ac["d_inf_max"], ac["d_sup_max"], ac["n_inf"]

            capas = 2 if n_tr > aci.max_barras_en_capa(b_mm, rec_mm, diam_est, d_tr) else 1
            res_req = aci.calcular_acero_requerido_flexion(mu_pt, b_mm, h_mm, fc_v, fy_v, rec_mm, d_tr, diam_est, es_des)
            res_cap = aci.calcular_capacidad_flexion_detallada(
                as_ef, as_comp, b_mm, h_mm, d_tr, d_cp, fc_v, fy_v, rec_mm, diam_est, capas_traccion=capas
            )
            phi_mn = float(res_cap["phi_Mn"])
            dcr = (mu_pt / phi_mn) if phi_mn > 1e-5 else 9.99
            est_pt = "OK" if phi_mn >= mu_pt - 0.05 else "FALLA"
            flex_rows.append("|".join([
                lbl_pt, f"{x_pt:.2f}", sent, f"{mu_pt:.1f}", f"{res_req['As_diseno']:.0f}",
                _desc_acero_en_x(x_pt, cara_pt), f"{as_ef:.0f}", f"{phi_mn:.1f}", f"{dcr:.2f}", est_pt
            ]))

    # 5. Cortante por capacidad
    cortante_rows = []
    for z in zonas:
        est_txt = f"{int(z.get('ramas',2))}r {z.get('tipo_est','#3')} c/{float(z.get('s_col_cm',10)):.1f}cm"
        vc_txt = f"{float(z.get('Vc',0.0)):.1f}" + (" (Vc=0)" if z.get("Vc_anulado") else "")
        cortante_rows.append("|".join([
            _limpiar_pipe(z.get("nombre", "")),
            f"{float(z.get('x1',0)):.2f}-{float(z.get('x2',0)):.2f}",
            f"{float(z.get('V_diseno',0)):.1f}",
            f"{float(z.get('Vp',0)):.1f}",
            vc_txt,
            f"{float(z.get('Vs_req',0)):.1f}",
            f"{float(z.get('phi_Vn',0)):.1f}",
            est_txt,
            f"{float(z.get('s_norma_cm',0)):.1f} / {float(z.get('s_col_cm',0)):.1f}",
            f"{float(z.get('dcr',0)):.2f}",
            _limpiar_pipe(z.get("estado", "OK")),
        ]))

    # 6. Torsión y acero de piel
    torsion_rows = []
    for t in torsion:
        v_i = int(t.get("viga_idx", 0))
        zonas_tr = [z for z in zonas if z.get("viga_idx") == v_i]
        at_prov = float(t.get("At_s_prov", 0.0))
        if at_prov <= 0.0 and zonas_tr:
            at_prov = min(aci.REBAR_DB.get(str(z.get("tipo_est", "#3")), 71.0) / max(float(z.get("s_col_cm", 15.0)) * 10.0, 20.0) for z in zonas_tr)
        filas_p = int(t.get("filas_prov", 0))
        piel_txt = f"2x{filas_p} {t.get('tipo_piel','#4')}" if filas_p > 0 else "No req."
        g_txt = f"I:{t.get('gancho_izq','-')} / D:{t.get('gancho_der','-')}" if filas_p > 0 else "-"
        torsion_rows.append("|".join([
            f"V{v_i+1}",
            f"{float(t.get('Tu',0)):.2f}",
            f"{float(t.get('phi_Tth',0)):.2f}",
            f"{float(t.get('phi_Tcr',0)):.2f}",
            f"{float(t.get('At_s_req',0)):.3f}",
            f"{at_prov:.3f}",
            f"{float(t.get('Al_req',0)):.0f}",
            piel_txt,
            _limpiar_pipe(g_txt),
            f"{float(t.get('As_lat_prov',0)):.0f}",
            _limpiar_pipe(t.get("estado", "NO REQ.")),
        ]))

    # 7. Cartilla de barras
    barras_rows = []
    for fl in cuadro.get("filas", []):
        barras_rows.append("|".join([
            _limpiar_pipe(fl.get("marca", "")),
            _limpiar_pipe(fl.get("ubicacion", "")),
            _limpiar_pipe(fl.get("tipo", "")),
            str(fl.get("cant", 0)),
            f"{float(fl.get('L_corte_m', 0)):.2f}",
            _limpiar_pipe(fl.get("gancho_m", "-")),
            f"{float(fl.get('peso_unit', 0)):.3f}",
            f"{float(fl.get('peso_kg', 0)):.1f}",
        ]))
    barras_rows.append("|".join([
        "TOTAL", "Acero Total del Eje", "-", "-", "-", "-",
        f"{cuadro.get('cuantia_kg_m3', 0):.1f} kg/m³",
        f"{cuadro.get('peso_total_kg', 0):.1f}",
    ]))

    # Alertas globales
    alertas = []
    alertas.extend(verif_flex.get("alertas_criticas", []))
    alertas.extend(verif_flex.get("alertas_norma", []))
    for z in zonas:
        if z.get("estado") != "OK":
            alertas.append(f"Cortante {z.get('nombre')}: {z.get('estado')} (DCR={float(z.get('dcr',0)):.2f})")
    for t in torsion:
        if t.get("estado") == "FALLA":
            alertas.append(f"Torsión V{int(t.get('viga_idx',0))+1}: FALLA — revisar Al o estribos.")

    estado_cort = "OK" if (zonas and all(z.get("estado") == "OK" for z in zonas)) else ("REVISAR" if zonas else "--")
    estado_tors = (
        "FALLA" if any(t.get("estado") == "FALLA" for t in torsion)
        else ("OK" if any(t.get("estado") == "OK" for t in torsion) else "NO REQ.")
    )

    meta = {
        "EJE": nombre,
        "FECHA": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "L_TOTAL_M": f"{float(entry.get('L_total', 0.0)):.2f}",
        "NUM_TRAMOS": str(len(vigas)),
        "NORMA": "NSR-10 Título C (DES) / ACI 318-19/25 (SMF)",
        "REC_CM": f"{rec_mm / 10.0:.1f}",
        "FC_MPA": f"{fc_ref:.0f}",
        "FY_MPA": f"{fy_ref:.0f}",
        "PHI_CORT": f"{phi_cort:.2f}",
        "MU_MAX_KNM": f"{metricas['mu_max']:.1f}",
        "VE_MAX_KN": f"{metricas['ve_max']:.1f}",
        "TU_MAX_KNM": f"{metricas['tu_max']:.2f}",
        "PESO_ACERO_KG": f"{float(cuadro.get('peso_total_kg', 0.0)):.1f}",
        "CUANTIA_KG_M3": f"{float(cuadro.get('cuantia_kg_m3', 0.0)):.1f}",
        "FLEX_ESTADO": verif_flex.get("estado", "OK"),
        "FLEX_DCR": f"{float(verif_flex.get('dcr_max', 0.0)):.2f}",
        "CORT_ESTADO": estado_cort,
        "TORS_ESTADO": estado_tors,
        "TRAS_ESTADO": "OK" if verif_flex.get("cumple_traslapos", True) else "REVISAR 2H",
        "CUANTIAS_OK": "OK" if verif_flex.get("cumple_cuantias", True) else "REVISAR",
        "REL_18632_OK": "OK" if verif_flex.get("cumple_18_6_3_2", True) else "REVISAR",
        "RAMPA_LD": "SÍ (ACI 318 Sec. 25.4.2)" if usar_rampa_ld else "NO",
        "COMBOS": _limpiar_pipe(", ".join(str(c) for c in combos[:10])),
    }

    return {
        "meta": meta,
        "secciones": secciones_rows,
        "apoyos": apoyos_rows,
        "solicitaciones": solic_rows,
        "flexion": flex_rows,
        "cortante": cortante_rows,
        "torsion": torsion_rows,
        "barras": barras_rows,
        "alertas": [_limpiar_pipe(a) for a in alertas],
    }


def escribir_archivo_datos_vba(datos, ruta_txt):
    """Escribe el archivo estructurado en UTF-16 LE con BOM para lectura nativa en VBA/VBScript."""
    lines = ["[META]"]
    for k, v in datos.get("meta", {}).items():
        lines.append(f"{k}={_limpiar_pipe(v)}")
    for sec in ("secciones", "apoyos", "solicitaciones", "flexion", "cortante", "torsion", "barras", "alertas"):
        lines.append("")
        lines.append(f"[{sec.upper()}]")
        for row in datos.get(sec, []):
            lines.append(_limpiar_pipe(row))
    with open(ruta_txt, "w", encoding="utf-16") as f:
        f.write("\r\n".join(lines) + "\r\n")


def _ejecutar_vba_nativo_word(ruta_bas, ruta_txt, ruta_docx):
    """
    Intenta importar el módulo VBA (.bas) directamente en Word y ejecutar
    ModMemoriaCalculoVigas.GenerarMemoriaCalculoViga(ruta_txt, ruta_docx).
    """
    import win32com.client
    word = None
    doc_host = None
    era_mio = False
    try:
        try:
            word = win32com.client.GetActiveObject("Word.Application")
        except Exception:
            word = win32com.client.DispatchEx("Word.Application")
            era_mio = True
        word.Visible = False
        word.DisplayAlerts = 0
        doc_host = word.Documents.Add()
        # Si el Centro de Confianza bloquea acceso a VBProject, lanzará COM error aquí
        vb_proj = doc_host.VBProject
        comp = vb_proj.VBComponents.Import(os.path.abspath(ruta_bas))
        word.Run("ModMemoriaCalculoVigas.GenerarMemoriaCalculoViga", os.path.abspath(ruta_txt), os.path.abspath(ruta_docx))
        try:
            vb_proj.VBComponents.Remove(comp)
        except Exception:
            pass
        return True, "Módulo VBA importado en Microsoft Word"
    finally:
        if doc_host is not None:
            try:
                doc_host.Close(False)
            except Exception:
                pass
        if era_mio and word is not None:
            try:
                word.Quit()
            except Exception:
                pass


def _ejecutar_vbs_word(ruta_vbs, ruta_txt, ruta_docx):
    """Respaldo equivalente mediante cscript + VBScript contra Word.Application."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run(
        ["cscript", "//NoLogo", os.path.abspath(ruta_vbs), os.path.abspath(ruta_txt), os.path.abspath(ruta_docx)],
        capture_output=True,
        encoding="mbcs",
        errors="replace",
        creationflags=flags,
        timeout=90,
    )
    if proc.returncode != 0 or not os.path.exists(ruta_docx):
        msg = (proc.stderr or proc.stdout or f"Código salida {proc.returncode}").strip()
        return False, msg
    return True, "Automatización Word (VBScript / módulo VBA)"


def exportar_memoria_word_vba(entry, ruta_docx):
    """
    Genera el archivo de datos de la viga más cargada e invoca el módulo VBA en Microsoft Word
    para construir y guardar la memoria de cálculo en `ruta_docx`.
    """
    datos = construir_datos_memoria_calculo(entry)
    ruta_bas = obtener_ruta_recurso(os.path.join("vba", "Modulo_Memoria_Calculo.bas"))
    ruta_vbs = obtener_ruta_recurso(os.path.join("vba", "GenerarMemoriaWord.vbs"))

    tmp_dir = tempfile.mkdtemp(prefix="mem_viga_")
    ruta_txt = os.path.join(tmp_dir, "datos_memoria_vba.txt")
    escribir_archivo_datos_vba(datos, ruta_txt)

    carpeta_out = os.path.dirname(os.path.abspath(ruta_docx))
    if carpeta_out:
        os.makedirs(carpeta_out, exist_ok=True)
    if os.path.exists(ruta_docx):
        try:
            os.remove(ruta_docx)
        except Exception:
            pass

    errores = []
    # Ruta 1: Importación e invocación directa del módulo VBA (.bas) en Microsoft Word
    if os.path.exists(ruta_bas):
        try:
            ok, modo = _ejecutar_vba_nativo_word(ruta_bas, ruta_txt, ruta_docx)
            if ok and os.path.exists(ruta_docx) and os.path.getsize(ruta_docx) > 1000:
                return True, modo, ruta_docx
        except Exception as e:
            errores.append(f"VBA directo: {e}")

    # Ruta 2: Fallback transparente con el script VBScript compañero contra Word.Application
    if os.path.exists(ruta_vbs):
        try:
            ok2, info2 = _ejecutar_vbs_word(ruta_vbs, ruta_txt, ruta_docx)
            if ok2 and os.path.exists(ruta_docx) and os.path.getsize(ruta_docx) > 1000:
                return True, info2, ruta_docx
            errores.append(f"VBScript Word: {info2}")
        except Exception as e:
            errores.append(f"VBScript Word: {e}")

    return False, "Error", "\n".join(errores) or "No se pudo generar el archivo Word."

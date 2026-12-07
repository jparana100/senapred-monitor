"""
Monitor de Alertas Rojas de Senapred -> Telegram (CallMeBot)

Modos:
  python monitor.py check    # revisa novedades y avisa (cada 5 min)
  python monitor.py resumen  # resumen diario de Alertas Rojas vigentes
  python monitor.py test     # envía un mensaje de prueba a Telegram
"""
import json
import os
import re
import sys
import time
import unicodedata
from datetime import datetime
from zoneinfo import ZoneInfo

import requests

URL_ALERTAS = "https://senapred.cl/alertas"
BASE = "https://senapred.cl"
SEC_URL = "https://apps.sec.cl/INTONLINEv1/ClientesAfectados/GetPorFecha"
STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "state", "seen.json")
TZ = ZoneInfo("America/Santiago")

# Lee cada tarjeta de la lista: título, fecha y enlace al evento
EXTRACT_JS = r"""() => [...document.querySelectorAll('a[href^="/alerta/"]')].map(a => {
  const lines = a.innerText.split('\n').map(s => s.trim()).filter(Boolean);
  const fecha = lines.find(l => /^\d{2}-\d{2}-\d{4} \d{2}:\d{2}$/.test(l)) || '';
  const titulo = lines.filter(l => l !== fecha).join(' ');
  return { href: a.getAttribute('href'), titulo, fecha };
})"""

NEXT_PAGE_JS = """f => { const a = document.querySelector('a[href^="/alerta/"]');
  return a && a.getAttribute('href') !== f; }"""


# ---------------------------------------------------------------- utilidades

def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", s.lower()).strip()


def es_roja(titulo: str) -> bool:
    return "alerta roja" in norm(titulo)


def cancela_roja(titulo: str) -> bool:
    return bool(re.search(r"cancela\w*\s+(?:la\s+|el\s+evento\s+de\s+)?alerta roja", norm(titulo)))


def clasificar(titulo: str) -> str:
    n = norm(titulo)
    if cancela_roja(titulo):
        return "🟢 CANCELACIÓN DE ALERTA ROJA"
    if re.search(r"declara\w*\s+(?:la\s+)?alerta roja", n):
        return "🔴 NUEVA ALERTA ROJA"
    if any(w in n for w in ("ampl", "extiende", "modifica")):
        return "🟠 AMPLIACIÓN / MODIFICACIÓN DE ALERTA ROJA"
    if "monitoreo" in n or "mantiene" in n:
        return "🔁 SE MANTIENE ALERTA ROJA"
    return "🔴 ACTUALIZACIÓN DE ALERTA ROJA"


def clave(row: dict) -> str:
    return f'{row["href"]}|{row["fecha"]}|{row["titulo"]}'


def fmt(n) -> str:
    return f"{int(n):,}".replace(",", ".")


def ahora() -> datetime:
    return datetime.now(TZ)


# ------------------------------------------------------------------ Senapred

def scrape(max_pages: int) -> list[dict]:
    from playwright.sync_api import sync_playwright

    rows: list[dict] = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(locale="es-CL", timezone_id="America/Santiago")
        page.goto(URL_ALERTAS, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_selector('a[href^="/alerta/"]', timeout=60000)
        for i in range(max_pages):
            batch = page.evaluate(EXTRACT_JS)
            rows.extend(batch)
            nxt = page.get_by_role("button", name=">>", exact=True)
            if i == max_pages - 1 or nxt.is_disabled():
                break
            first = batch[0]["href"] if batch else ""
            nxt.click()
            try:
                page.wait_for_function(NEXT_PAGE_JS, arg=first, timeout=20000)
            except Exception:
                page.wait_for_timeout(2000)
        browser.close()
    # sin duplicados, conservando el orden
    seen, out = set(), []
    for r in rows:
        if r.get("href") and clave(r) not in seen:
            seen.add(clave(r))
            out.append(r)
    if not out:
        raise RuntimeError("La página de Senapred no devolvió alertas (¿cambió el diseño?)")
    return out


# ----------------------------------------------------------------------- SEC

def sec_cortes() -> list[dict] | None:
    try:
        n = ahora()
        r = requests.post(SEC_URL, json={"anho": n.year, "mes": n.month, "dia": n.day}, timeout=20)
        r.raise_for_status()
        return r.json()
    except Exception as e:  # la SEC no debe botar el aviso
        print("SEC no disponible:", e)
        return None


def cruce_sec(titulo: str, sec: list[dict] | None) -> str:
    if sec is None:
        return "⚡ SEC: sin datos en este momento"
    t = norm(titulo)
    hits = [x for x in sec
            if re.search(r"\b" + re.escape(norm(x.get("NOMBRE_COMUNA", ""))) + r"\b", t)]
    alcance = "comunas"
    if not hits and "region" in t:
        hits = [x for x in sec if norm(x.get("NOMBRE_REGION", "")) and norm(x["NOMBRE_REGION"]) in t]
        alcance = "región"
    if not hits:
        if "provincia" in t and "region" not in t and "comuna" not in t:
            return "⚡ SEC: alerta provincial, revisar cortes manualmente"
        return f"⚡ SEC: sin clientes sin luz reportados en las {alcance} de la alerta"
    hits.sort(key=lambda x: -int(x.get("CLIENTES_AFECTADOS", 0)))
    total = sum(int(x.get("CLIENTES_AFECTADOS", 0)) for x in hits)
    detalle = ", ".join(f'{x["NOMBRE_COMUNA"]} {fmt(x["CLIENTES_AFECTADOS"])}' for x in hits[:6])
    return f"⚡ SEC ({ahora():%H:%M}): {fmt(total)} clientes sin luz → {detalle}"


# ------------------------------------------------------------------ Telegram

def enviar(texto: str) -> None:
    """Envía por Telegram vía CallMeBot. CALLMEBOT_TG_USER = @tuusuario"""
    user = os.environ["CALLMEBOT_TG_USER"].strip()
    if not user.startswith("@") and not user.startswith("+"):
        user = "@" + user
    for intento in range(3):
        try:
            r = requests.get("https://api.callmebot.com/text.php",
                             params={"user": user, "text": texto[:3500], "html": "no", "links": "no"},
                             timeout=40)
            cuerpo = r.text.lower()[:400]
            if r.ok and "error" not in cuerpo and "not authorized" not in cuerpo:
                print("Telegram enviado")
                return
            print("Respuesta CallMeBot:", r.status_code, r.text[:400])
        except Exception as e:
            print("Error CallMeBot:", e)
        time.sleep(10 * (intento + 1))
    raise RuntimeError("No se pudo enviar el mensaje de Telegram")


# --------------------------------------------------------------------- estado

def load_state() -> dict:
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(st: dict) -> None:
    st["seen"] = st.get("seen", [])[-800:]
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)


# ---------------------------------------------------------------------- modos

def mensaje_alerta(row: dict, etiqueta: str, sec) -> str:
    return (f"{etiqueta} | Senapred\n"
            f"{row['titulo']}\n"
            f"🕒 {row['fecha']}\n"
            f"{cruce_sec(row['titulo'], sec)}\n"
            f"🔗 {BASE}{row['href']}")


def vigentes(rows: list[dict]) -> list[dict]:
    # la lista muestra una tarjeta por evento con su última actualización
    return [r for r in rows if es_roja(r["titulo"]) and not cancela_roja(r["titulo"])]


def modo_check() -> None:
    st = load_state()
    rows = scrape(max_pages=2)
    seen = set(st.get("seen", []))
    rojas_previas = set(st.get("rojas_activas", []))

    if not st.get("initialized"):
        st["seen"] = [clave(r) for r in rows]
        st["rojas_activas"] = [r["href"] for r in vigentes(rows)]
        st["initialized"] = ahora().isoformat()
        save_state(st)
        enviar(f"✅ Monitor de Alertas Rojas Senapred activado.\n"
               f"Alertas Rojas vigentes en la portada: {len(vigentes(rows))}.\n"
               f"Te avisaré de cada alerta nueva, ampliación, mantención o cancelación.")
        return

    avisos = []
    for r in rows:
        if clave(r) in seen:
            continue
        if es_roja(r["titulo"]):
            avisos.append((r, clasificar(r["titulo"])))
        elif r["href"] in rojas_previas:
            avisos.append((r, "⬇️ BAJA DE NIVEL: deja de figurar como Alerta Roja"))

    if avisos:
        sec = sec_cortes()
        avisos.sort(key=lambda a: datetime.strptime(a[0]["fecha"], "%d-%m-%Y %H:%M")
                    if a[0]["fecha"] else datetime.min)
        for r, etiqueta in avisos[:6]:
            enviar(mensaje_alerta(r, etiqueta, sec))
            time.sleep(5)
        if len(avisos) > 6:
            resto = "\n".join(f"• {r['titulo']} ({r['fecha']})" for r, _ in avisos[6:])
            enviar(f"➕ {len(avisos) - 6} movimientos más de Alerta Roja:\n{resto}\n🔗 {URL_ALERTAS}")
    else:
        print("Sin novedades de Alerta Roja")

    seen_list = list(st.get("seen", []))
    for r in rows:
        if clave(r) not in seen:
            seen.add(clave(r))
            seen_list.append(clave(r))
        if r["href"] in rojas_previas and not es_roja(r["titulo"]):
            rojas_previas.discard(r["href"])
        elif cancela_roja(r["titulo"]):
            rojas_previas.discard(r["href"])
        elif es_roja(r["titulo"]):
            rojas_previas.add(r["href"])
    st["seen"] = seen_list
    st["rojas_activas"] = sorted(rojas_previas)
    st["last_check"] = ahora().isoformat()
    save_state(st)


def modo_resumen() -> None:
    rows = scrape(max_pages=12)
    vig = vigentes(rows)
    sec = sec_cortes()
    encabezado = f"📋 Alertas Rojas vigentes | {ahora():%d-%m-%Y %H:%M}"
    if not vig:
        enviar(f"{encabezado}\nNo hay Alertas Rojas vigentes en Senapred.\n🔗 {URL_ALERTAS}")
    else:
        lineas = []
        for i, r in enumerate(vig, 1):
            lineas.append(f"{i}. {r['titulo']} (últ. act. {r['fecha']})\n   {cruce_sec(r['titulo'], sec)}")
        enviar(f"{encabezado}\nTotal: {len(vig)}\n\n" + "\n".join(lineas) + f"\n\n🔗 {URL_ALERTAS}")
    st = load_state()
    st["rojas_activas"] = [r["href"] for r in vig]
    st["last_resumen"] = ahora().isoformat()
    save_state(st)


if __name__ == "__main__":
    modo = sys.argv[1] if len(sys.argv) > 1 else "check"
    if modo == "check":
        modo_check()
    elif modo == "resumen":
        modo_resumen()
    elif modo == "test":
        enviar(f"🧪 Prueba del monitor Senapred → Telegram ({ahora():%d-%m-%Y %H:%M}). Si lees esto, funciona.")
    else:
        sys.exit(f"Modo desconocido: {modo}")

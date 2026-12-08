import os
import re
import json
import time
import sqlite3
import threading
import logging
import tempfile
import unicodedata
from datetime import datetime
from logging.handlers import RotatingFileHandler

import requests
from flask import Flask, render_template, request, jsonify

app = Flask(__name__)

# ---------------------------------------------------------------
# CONFIGURACIÓN
# ---------------------------------------------------------------
# Los secretos viven en el archivo .env (que está en .gitignore)
from dotenv import load_dotenv
load_dotenv()

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
API_TELEGRAM = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}"

# Voz en Telegram: Whisper local entiende tus notas de voz y edge-tts contesta con voz
WHISPER_MODELO = os.environ.get("WHISPER_MODELO", "base")          # tiny / base / small
VOZ_TELEGRAM = os.environ.get("VOZ_TELEGRAM", "es-MX-DaliaNeural")  # o es-MX-JorgeNeural
RESPONDER_CON_VOZ = os.environ.get("RESPONDER_CON_VOZ", "1") == "1"
PISTA_VOZ = "Comandos de casa inteligente: enciende, apaga, luces, cuarto uno, dos, tres, cuatro, abre la puerta, temperatura."
# chat_id de Telegram autorizados, separados por coma. Ej: 123456789,987654321
CHATS_PERMITIDOS = {
    int(x) for x in os.environ.get("TELEGRAM_CHATS_PERMITIDOS", "").replace(" ", "").split(",")
    if x.lstrip("-").isdigit()
}

ESP32_IP = "192.168.1.28"
DB_NAME = "casa.db"
OLLAMA_URL = "http://localhost:11434/api/generate"
MODELO = os.environ.get("OLLAMA_MODELO", "phi3.5:latest")

# IMPORTANTE: estos dos valores deben ser EXACTAMENTE los que manda tu
# botón del panel (revisa en index.html el fetch a /api/puerta, campo "accion")
PUERTA_ABRIR = "abrir"
PUERTA_CERRAR = "cerrar"

# False = la IA razona TODAS las órdenes (recomendado).
# True  = "abre/cierra la puerta" y "apaga todo" se resuelven al instante sin IA.
ATAJOS_SIN_IA = False

DIAS_ES = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


# ---------------------------------------------------------------
# LOGS (terminal + archivo smarthome.log con rotación)
# ---------------------------------------------------------------
logger = logging.getLogger("smarthome")
logger.setLevel(logging.INFO)
if not logger.handlers:
    _fh = RotatingFileHandler("smarthome.log", maxBytes=500_000, backupCount=3, encoding="utf-8")
    _fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    logger.addHandler(_fh)


def log(msg, nivel="info"):
    """Imprime en la terminal y guarda en smarthome.log."""
    print(msg)
    getattr(logger, nivel)(msg)


# ---------------------------------------------------------------
# PRIVACIDAD: nada de lo que entre por internet (ngrok) puede usar el panel ni la API
# ---------------------------------------------------------------
@app.before_request
def bloquear_acceso_externo():
    """El panel y la API son solo locales. Con polling ya no se necesita ngrok."""
    por_ngrok = bool(request.headers.get("X-Forwarded-For")) or "ngrok" in request.host
    if por_ngrok:
        log(f"🚫 Acceso externo bloqueado: {request.method} {request.path}", "warning")
        return jsonify({"error": "Acceso denegado"}), 403


# ---------------------------------------------------------------
# UTILIDADES
# ---------------------------------------------------------------
def normalizar(texto):
    """Minúsculas y sin acentos: 'Cuántas' -> 'cuantas'."""
    texto = unicodedata.normalize("NFD", texto.lower())
    return "".join(c for c in texto if unicodedata.category(c) != "Mn")


def esp32_get(ruta, params=None, timeout=5):
    """GET al ESP32; lanza excepción si falla o responde con error."""
    try:
        r = requests.get(f"http://{ESP32_IP}{ruta}", params=params, timeout=timeout)
        r.raise_for_status()
    except Exception as e:
        log(f"❌ ESP32 {ruta} {params} falló: {e}", "error")
        raise
    log(f"➡️  ESP32 {ruta} {params} -> {r.status_code}")
    return r


def fmt_fecha(fecha_str, con_hora=True):
    dt = datetime.strptime(fecha_str, "%Y-%m-%d %H:%M:%S")
    return dt.strftime("%d/%m/%Y a las %H:%M:%S" if con_hora else "%d/%m/%Y")


# ---------------------------------------------------------------
# BASE DE DATOS
# ---------------------------------------------------------------
def init_db():
    conn = sqlite3.connect(DB_NAME)
    conn.execute('''
        CREATE TABLE IF NOT EXISTS eventos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fecha TEXT,
            evento TEXT
        )
    ''')
    conn.execute('''
        CREATE TABLE IF NOT EXISTS metricas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fecha TEXT,
            canal TEXT,
            pregunta TEXT,
            tipo TEXT,
            ms INTEGER
        )
    ''')
    conn.commit()
    conn.close()


def registrar_evento(evento):
    conn = sqlite3.connect(DB_NAME)
    fecha = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn.execute('INSERT INTO eventos (fecha, evento) VALUES (?, ?)', (fecha, evento))
    conn.commit()
    conn.close()
    print(f"📝 Registro guardado: {evento}")


def registrar_metrica(canal, pregunta, tipo, ms):
    """Guarda cuánto tardó cada respuesta (canal: web/telegram; tipo: atajo/bd/ia)."""
    try:
        conn = sqlite3.connect(DB_NAME)
        conn.execute("INSERT INTO metricas (fecha, canal, pregunta, tipo, ms) VALUES (?, ?, ?, ?, ?)",
                     (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), canal, pregunta[:200], tipo, ms))
        conn.commit()
        conn.close()
    except Exception as e:
        log(f"❌ No se pudo guardar la métrica: {e}", "error")


def consulta(sql, params=()):
    conn = sqlite3.connect(DB_NAME)
    filas = conn.execute(sql, params).fetchall()
    conn.close()
    return filas


def estadisticas():
    """Resumen del historial para responder preguntas 'inteligentes'."""
    total = consulta('SELECT COUNT(*) FROM eventos')[0][0]
    if total == 0:
        return None

    horas = consulta('''SELECT strftime('%H', fecha) AS h, COUNT(*) AS n
                        FROM eventos GROUP BY h ORDER BY n DESC, h LIMIT 5''')
    dias = consulta('''SELECT substr(fecha, 1, 10) AS d, COUNT(*) AS n
                       FROM eventos GROUP BY d ORDER BY n DESC, d DESC LIMIT 5''')
    primera = consulta('SELECT fecha FROM eventos ORDER BY id ASC LIMIT 1')[0][0]
    ultima = consulta('SELECT fecha FROM eventos ORDER BY id DESC LIMIT 1')[0][0]

    por_semana = {}
    for (f,) in consulta('SELECT fecha FROM eventos'):
        dia = DIAS_ES[datetime.strptime(f, "%Y-%m-%d %H:%M:%S").weekday()]
        por_semana[dia] = por_semana.get(dia, 0) + 1

    return {"total": total, "horas": horas, "dias": dias,
            "primera": primera, "ultima": ultima, "por_semana": por_semana}


def texto_estadisticas():
    est = estadisticas()
    if not est:
        return "Todavía no hay entradas registradas."
    horas = ", ".join(f"{h}:00-{h}:59 ({n})" for h, n in est["horas"])
    dias = ", ".join(f"{d} ({n})" for d, n in est["dias"])
    semana = ", ".join(f"{d}: {n}" for d, n in est["por_semana"].items())
    return (f"Total de entradas: {est['total']}\n"
            f"Primera entrada: {est['primera']}\n"
            f"Última entrada: {est['ultima']}\n"
            f"Franjas horarias con más entradas: {horas}\n"
            f"Días con más entradas: {dias}\n"
            f"Entradas por día de la semana: {semana}")


# ---------------------------------------------------------------
# HILO PARA VIGILAR LA PUERTA
# ---------------------------------------------------------------
def vigilar_puerta():
    presencia_anterior = False
    while True:
        try:
            res = requests.get(f"http://{ESP32_IP}/estado", timeout=2).json()
            presencia_actual = res.get("presencia", False)
            if presencia_actual and not presencia_anterior:
                registrar_evento("🚪 Persona detectada en la puerta")
            presencia_anterior = presencia_actual
        except Exception:
            pass
        time.sleep(2)


# ---------------------------------------------------------------
# ACCIONES SOBRE LA CASA (compartidas por el chat y Telegram)
# ---------------------------------------------------------------
def estado_luz(valor):
    return "on" if normalizar(str(valor)) in ("on", "encender", "enciende", "prender", "prende", "1", "true") else "off"


def accion_puerta(valor):
    v = normalizar(str(valor))
    return PUERTA_ABRIR if v in ("abrir", "abre", "open", "on", "abierta", "1", "true") else PUERTA_CERRAR


def ejecutar_accion(c):
    a = c.get("accion")
    if a == "luz":
        esp32_get("/luces", {"cuarto": str(c.get("cuarto")), "estado": estado_luz(c.get("estado"))})
    elif a == "puerta":
        # Acepta "estado" o "accion" por si el modelo usa cualquiera de los dos
        valor = c.get("estado", c.get("valor", c.get("orden", "")))
        esp32_get("/puerta", {"accion": accion_puerta(valor)})
    elif a == "apagar_todo":
        for cuarto in range(1, 5):
            esp32_get("/luces", {"cuarto": cuarto, "estado": "off"})
    elif a == "encender_todo":
        for cuarto in range(1, 5):
            esp32_get("/luces", {"cuarto": cuarto, "estado": "on"})
    elif a == "emergencia":
        esp32_get("/emergencia")
    else:
        raise ValueError(f"Acción desconocida: {a}")


def ejecutar_acciones(lista):
    """Ejecuta todas; devuelve (ok, errores)."""
    ok, errores = 0, []
    for c in lista:
        try:
            ejecutar_accion(c)
            ok += 1
        except Exception as e:
            log(f"❌ Error en acción {c}: {e}", "error")
            errores.append(str(c.get("accion")))
    return ok, errores


NUMEROS = {"uno": "1", "dos": "2", "tres": "3", "cuatro": "4"}
VERBOS_ON = r'\b(enciende|encender|enciendan|prende|prender|prendan|activa|activar)\b'
VERBOS_OFF = r'\b(apaga|apagar|apaguen|desactiva|desactivar)\b'


def comando_directo(pregunta):
    """Órdenes claras se resuelven con reglas: rápido y 100% confiable.
    Si la orden es ambigua o mezclada, devuelve None y decide la IA."""
    if not ATAJOS_SIN_IA:
        return None  # la IA razona todas las órdenes
    t = normalizar(pregunta)
    for palabra, num in NUMEROS.items():
        t = re.sub(rf'\b{palabra}\b', num, t)

    acciones, partes = [], []

    # --- Puerta ---
    abre = re.search(r'\b(abre|abrir|abra|abrele)\b.*\bpuerta\b', t)
    cierra = re.search(r'\b(cierra|cerrar|cierre)\b.*\bpuerta\b', t)
    if abre and not cierra:
        acciones.append({"accion": "puerta", "estado": PUERTA_ABRIR})
        partes.append("🚪 Puerta abierta")
    elif cierra and not abre:
        acciones.append({"accion": "puerta", "estado": PUERTA_CERRAR})
        partes.append("🚪 Puerta cerrada")

    # --- Luces (solo si hay UN tipo de verbo: o enciende o apaga) ---
    on = re.search(VERBOS_ON, t)
    off = re.search(VERBOS_OFF, t)
    if bool(on) != bool(off):
        estado = "on" if on else "off"
        verbo = "encendidas" if on else "apagadas"
        cuartos = sorted({int(n) for n in re.findall(r'\b([1-4])\b', t)})
        quiere_todas = (
            re.search(r'\b(todo|todos|todas)\b', t)
            or re.search(r'\b4\s+luces\b', t)
            or (re.search(r'\b(luz|luces)\b', t) and not cuartos)
        )
        if quiere_todas:
            acciones.append({"accion": "encender_todo" if on else "apagar_todo"})
            partes.append(f"💡 Todas las luces {verbo}")
        elif cuartos:
            for c in cuartos:
                acciones.append({"accion": "luz", "cuarto": str(c), "estado": estado})
            nombres = " y ".join(str(c) for c in cuartos)
            partes.append(f"💡 Cuarto {nombres} {verbo if len(cuartos) == 1 else verbo.replace('as', 'as')}")

    if not acciones:
        return None

    ok, errores = ejecutar_acciones(acciones)
    if errores:
        return "😅 No pude comunicarme con el ESP32. Revisa que esté encendido y la IP sea correcta."
    return "¡Listo! " + " y ".join(partes) + ". ✨"


# ---------------------------------------------------------------
# RESPUESTAS EXACTAS DESDE LA BASE DE DATOS
# ---------------------------------------------------------------
def respuesta_pico(t):
    """Preguntas tipo 'cuándo hubo más personas' -> estimado con datos reales."""
    if not re.search(r'(mas (personas|gente|visitas|movimiento|entradas|actividad)|hora pico|hora con mas|dia con mas|cuando hubo mas|cuando entraron mas)', t):
        return None
    est = estadisticas()
    if not est:
        return "Todavía no hay registros para calcular eso. 📭"

    h, nh = est["horas"][0]
    d, nd = est["dias"][0]
    dia_sem = DIAS_ES[datetime.strptime(d, "%Y-%m-%d").weekday()]
    fecha = datetime.strptime(d, "%Y-%m-%d").strftime("%d/%m/%Y")

    if "hora" in t and "dia" not in t:
        resp = f"⏰ La hora más concurrida es entre las {h}:00 y las {h}:59, con {nh} entradas."
    elif "dia" in t and "hora" not in t:
        resp = f"📅 El día con más actividad fue el {dia_sem} {fecha}, con {nd} entradas."
    else:
        resp = (f"📈 El día con más actividad fue el {dia_sem} {fecha} ({nd} entradas) y "
                f"la franja más concurrida es de {h}:00 a {h}:59 ({nh} entradas).")
    resp += f" Es un estimado basado en {est['total']} registros."
    if est["total"] < 10:
        resp += " Aún son pocos datos, así que puede cambiar. 🙂"
    return resp


def respuesta_exacta_bd(pregunta):
    t = normalizar(pregunta)

    # 1. Conteo total
    if "cuantas personas" in t or "cuantos han entrado" in t or "total de entradas" in t:
        total = consulta('SELECT COUNT(*) FROM eventos')[0][0]
        return f"📊 ¡En total han ingresado {total} personas a la casa! ¡Estamos muy populares! 🎉"

    # 2. Hora/día pico (estimado)
    pico = respuesta_pico(t)
    if pico:
        return pico

    # 3. Entrada específica (ej. "entrada 8")
    m = re.search(r'(?:entrada|persona)\s*#?(\d+)', t)
    if m:
        num = int(m.group(1))
        res = consulta('SELECT fecha FROM eventos ORDER BY id ASC LIMIT 1 OFFSET ?', (max(num - 1, 0),))
        if res and num >= 1:
            return f"¡Claro! La Entrada #{num} fue el {fmt_fecha(res[0][0])}. 📅"
        total = consulta('SELECT COUNT(*) FROM eventos')[0][0]
        return f"Lo siento, no encontré la entrada #{num}. Solo hay {total} registros."

    # 4. Últimas N entradas
    m = re.search(r'ultimas\s*(\d+)', t)
    if m:
        num = int(m.group(1))
        res = consulta('SELECT fecha FROM eventos ORDER BY id DESC LIMIT ?', (num,))
        if res:
            texto = f"¡Aquí tienes las últimas {len(res)} entradas! 👇\n"
            for (f,) in res:
                texto += f"- {datetime.strptime(f, '%Y-%m-%d %H:%M:%S').strftime('%d/%m/%Y %H:%M:%S')}\n"
            return texto
        return "No hay registros suficientes."

    # 5. Primera / última entrada (solo si hablan de entradas, para no chocar con otras frases)
    habla_de_entrada = any(p in t for p in ("entrada", "persona", "visita", "llego", "entro"))
    if habla_de_entrada and ("primera" in t or "primero" in t):
        res = consulta('SELECT fecha FROM eventos ORDER BY id ASC LIMIT 1')
        if res:
            return f"¡La primera entrada fue el {fmt_fecha(res[0][0])}! 🥇"
    if habla_de_entrada and "ultima" in t:
        res = consulta('SELECT fecha FROM eventos ORDER BY id DESC LIMIT 1')
        if res:
            return f"¡La última entrada fue el {fmt_fecha(res[0][0])}! 🕒"

    return None


# ---------------------------------------------------------------
# IA (OLLAMA)
# ---------------------------------------------------------------
PROMPT_TEMPLATE = """Eres el asistente de una casa inteligente. Eres amigable, carismático y te gusta platicar. Usa emojis. Responde SIEMPRE en español.

ESTADO ACTUAL DE LA CASA:
@@ESTADO@@

ESTADÍSTICAS DEL HISTORIAL DE ENTRADAS (datos reales de la base de datos):
@@STATS@@

La casa tiene 4 cuartos con luz (1, 2, 3 y 4) y una puerta.

Responde SIEMPRE con un JSON válido con estos 3 campos, EN ESTE ORDEN:
{"razonamiento": "...", "acciones": [ ... ], "respuesta": "..."}

1. "razonamiento": piensa en 1 o 2 frases ANTES de decidir: ¿qué verbo usó el usuario (encender, apagar, abrir, cerrar)? ¿sobre qué (cuáles cuartos, la puerta, todo)? ¿cuántas acciones son?
2. "acciones": lista de acciones. Vacía si el usuario solo conversa o pregunta.
3. "respuesta": texto amigable y breve para el usuario.

Acciones posibles:
- {"accion": "luz", "cuarto": "N", "estado": "on"}  (estado "on" u "off")
- {"accion": "encender_todo"}
- {"accion": "apagar_todo"}
- {"accion": "puerta", "estado": "abrir"}  (estado "abrir" o "cerrar")
- {"accion": "emergencia"}

REGLAS:
- ENCENDER / PRENDER / ACTIVAR = "on". APAGAR = "off". Nunca los confundas.
- "todo", "todas las luces" o "las 4 luces": con enciende/prende usa "encender_todo"; con apaga usa "apagar_todo".
- Si menciona varios cuartos, pon una acción "luz" por cada cuarto.
- La puerta solo se abre o se cierra; no es una luz.
- Si pide varias cosas en un mismo mensaje, pon todas las acciones.
- Si pide encender algo que según el ESTADO ACTUAL ya está encendido, igual ejecútalo, pero coméntalo en la respuesta.
- Preguntas sobre el historial (horas pico, días con más gente, tendencias, promedios): usa SOLO las ESTADÍSTICAS de arriba. Si piden un estimado, razona con esos datos, da una respuesta concreta y aclara que es una estimación. Nunca inventes datos.
- Preguntas sobre temperatura o estado de la casa: responde con el ESTADO ACTUAL, sin acciones.
- Saludos y plática normal: responde con carisma, sin acciones.

EJEMPLOS:
Usuario: "enciende todo"
{"razonamiento": "Verbo enciende, objeto todo: hay que encender todas las luces.", "acciones": [{"accion": "encender_todo"}], "respuesta": "¡Luces encendidas en toda la casa! 💡✨"}

Usuario: "apaga todo"
{"razonamiento": "Verbo apaga, objeto todo: hay que apagar todas las luces.", "acciones": [{"accion": "apagar_todo"}], "respuesta": "¡Todo apagado! 🌙"}

Usuario: "prende el cuarto 1 y el 3"
{"razonamiento": "Verbo prende, cuartos 1 y 3: son dos acciones de luz en on.", "acciones": [{"accion": "luz", "cuarto": "1", "estado": "on"}, {"accion": "luz", "cuarto": "3", "estado": "on"}], "respuesta": "¡Listo, cuartos 1 y 3 encendidos! 💡"}

Usuario: "apaga el 2 y abre la puerta"
{"razonamiento": "Dos órdenes: apagar luz del cuarto 2 y abrir la puerta.", "acciones": [{"accion": "luz", "cuarto": "2", "estado": "off"}, {"accion": "puerta", "estado": "abrir"}], "respuesta": "Apagué el cuarto 2 y abrí la puerta 🚪✨"}

Usuario: "hola, ¿cómo estás?"
{"razonamiento": "Es un saludo, no pide acciones.", "acciones": [], "respuesta": "¡Hola! 😄 Muy bien, cuidando la casa. ¿Qué necesitas?"}

Usuario: "@@PREGUNTA@@"
"""


def corregir_acciones(texto, acciones):
    """Red de seguridad: si el verbo del usuario contradice lo que eligió el modelo, se corrige."""
    t = normalizar(texto)
    on = bool(re.search(r'\b(enc[ie]\w*|prend\w*|activ\w*)\b', t))
    off = bool(re.search(r'\b(apag\w*|desactiv\w*)\b', t))
    abre = bool(re.search(r'\babr\w*\b', t))
    cierra = bool(re.search(r'\b(cierr\w*|cerr\w*)\b', t))

    corregidas = []
    for a in acciones:
        a = dict(a)
        tipo = a.get("accion")
        if on != off:  # solo si el mensaje tiene un verbo claro (no mezclado)
            if tipo in ("apagar_todo", "encender_todo"):
                a["accion"] = "encender_todo" if on else "apagar_todo"
            elif tipo == "luz":
                a["estado"] = "on" if on else "off"
        if tipo == "puerta" and abre != cierra:
            a["estado"] = PUERTA_ABRIR if abre else PUERTA_CERRAR
        corregidas.append(a)

    # "enciende/apaga todo" o "las 4 luces": garantiza UNA acción que recorre los 4 cuartos,
    # aunque el modelo haya puesto algo equivocado, incompleto o nada.
    quiere_todo = bool(re.search(r'\b(todo|todos|todas)\b', t)) or bool(re.search(r'\b(4|cuatro)\s+luces\b', t))
    con_excepcion = bool(re.search(r'\b(menos|excepto|salvo|sin)\b', t))
    es_pregunta = "?" in texto and not corregidas
    if on != off and quiere_todo and not con_excepcion and not es_pregunta:
        objetivo = "encender_todo" if on else "apagar_todo"
        corregidas = [a for a in corregidas if a.get("accion") not in ("luz", "encender_todo", "apagar_todo")]
        corregidas.insert(0, {"accion": objetivo})
    return corregidas


def consultar_ollama(pregunta):
    try:
        e = requests.get(f"http://{ESP32_IP}/estado", timeout=2).json()
        estado = f"Temperatura actual: {e.get('temperatura', 0)}C. Luces: {e.get('luces', {})}"
    except Exception:
        estado = "No se pudo obtener el estado de los sensores."

    prompt = (PROMPT_TEMPLATE
              .replace("@@ESTADO@@", estado)
              .replace("@@STATS@@", texto_estadisticas())
              .replace("@@PREGUNTA@@", pregunta.replace('"', "'")))

    try:
        r = requests.post(OLLAMA_URL, json={
            "model": MODELO,
            "prompt": prompt,
            "stream": False,
            "format": "json",        # obliga al modelo a devolver JSON válido
            "keep_alive": "30m",     # deja el modelo cargado en RAM (respuestas más rápidas)
            "options": {"temperature": 0.2, "num_ctx": 4096, "num_predict": 300}
        }, timeout=120)
        crudo = r.json()["response"]
    except Exception as e:
        log(f"❌ Error con Ollama: {e}", "error")
        return "Lo siento, mi cerebro local (Ollama) no está conectado o tardó mucho en responder."

    try:
        data = json.loads(crudo)
    except Exception:
        log(f"⚠️ El modelo no devolvió JSON válido: {crudo[:120]}", "warning")
        m = re.search(r'"respuesta"\s*:\s*"(.*?)"', crudo, re.S)
        return m.group(1) if m else "Uy, no logré entender bien esa orden. ¿Me la repites? 🙏"

    texto = data.get("respuesta") or "¡Listo! ✨"
    acciones = data.get("acciones") or []
    if isinstance(acciones, dict):
        acciones = [acciones]
    acciones = [a for a in acciones if isinstance(a, dict)]

    log(f"🧠 Razonamiento: {data.get('razonamiento')}")
    log(f"🎯 Acciones del modelo: {acciones}")
    acciones = corregir_acciones(pregunta, acciones)
    log(f"✅ Acciones finales: {acciones}")

    if acciones:
        ok, errores = ejecutar_acciones(acciones)
        if errores:
            texto += "\n⚠️ Pero no pude ejecutar: " + ", ".join(errores)
    return texto


def procesar_mensaje(texto, canal="web"):
    """Un solo cerebro para el chat web y Telegram. Mide cuánto tarda y de qué tipo fue."""
    inicio = time.perf_counter()
    respuesta, tipo = comando_directo(texto), "atajo"
    if not respuesta:
        respuesta, tipo = respuesta_exacta_bd(texto), "bd"
    if not respuesta:
        respuesta, tipo = consultar_ollama(texto), "ia"
    ms = int((time.perf_counter() - inicio) * 1000)
    log(f"⏱️  [{canal}] {tipo} en {ms} ms: {texto[:60]}")
    registrar_metrica(canal, texto, tipo, ms)
    return respuesta


# ---------------------------------------------------------------
# RUTAS WEB
# ---------------------------------------------------------------
@app.route('/')
def index():
    return render_template('index.html')


@app.route('/api/estado', methods=['GET'])
def obtener_estado():
    try:
        response = requests.get(f"http://{ESP32_IP}/estado", timeout=3)
        return jsonify(response.json())
    except Exception:
        return jsonify({"error": "No se pudo conectar al ESP32"}), 500


@app.route('/api/luces', methods=['POST'])
def controlar_luces():
    data = request.get_json()
    try:
        esp32_get("/luces", {"cuarto": data.get('cuarto'), "estado": data.get('estado')})
        return jsonify({"status": "ok"})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/apagar_todo', methods=['POST'])
def apagar_todo():
    try:
        for cuarto in range(1, 5):
            esp32_get("/luces", {"cuarto": cuarto, "estado": "off"})
        return jsonify({"status": "ok"})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/puerta', methods=['POST'])
def controlar_puerta():
    data = request.get_json()
    try:
        esp32_get("/puerta", {"accion": data.get('accion')})
        return jsonify({"status": "ok"})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/historial', methods=['GET'])
def obtener_historial():
    filas = consulta('SELECT fecha, evento FROM eventos ORDER BY id DESC')
    return jsonify([{"fecha": f[0], "evento": f[1]} for f in filas])


@app.route('/api/metricas', methods=['GET'])
def api_metricas():
    resumen = consulta("SELECT tipo, COUNT(*), ROUND(AVG(ms)), MIN(ms), MAX(ms) FROM metricas GROUP BY tipo")
    total = consulta("SELECT COUNT(*), ROUND(AVG(ms)) FROM metricas")[0]
    ultimas = consulta("SELECT fecha, canal, pregunta, tipo, ms FROM metricas ORDER BY id DESC LIMIT 50")
    return jsonify({
        "total_consultas": total[0],
        "promedio_ms": total[1],
        "por_tipo": [{"tipo": r[0], "consultas": r[1], "promedio_ms": r[2], "min_ms": r[3], "max_ms": r[4]} for r in resumen],
        "ultimas": [{"fecha": r[0], "canal": r[1], "pregunta": r[2], "tipo": r[3], "ms": r[4]} for r in ultimas],
    })


@app.route('/preguntar', methods=['POST'])
def preguntar():
    pregunta = (request.get_json() or {}).get('mensaje', '')
    return jsonify({"respuesta": procesar_mensaje(pregunta, "web")})


# ---------------------------------------------------------------
# PRECALENTAMIENTO (que la primera respuesta de la demo no sea lenta)
# ---------------------------------------------------------------
def precalentar_modelo():
    try:
        requests.post(OLLAMA_URL, json={"model": MODELO, "prompt": "hola", "stream": False,
                                        "keep_alive": "30m", "options": {"num_predict": 1}}, timeout=180)
        log(f"🔥 Modelo {MODELO} precalentado")
    except Exception as e:
        log(f"⚠️ No se pudo precalentar {MODELO}: {e}", "warning")


# ---------------------------------------------------------------
# VOZ: entender audios (Whisper local) y responder con voz (edge-tts)
# ---------------------------------------------------------------
_whisper = None
_whisper_lock = threading.Lock()


def cargar_whisper():
    global _whisper
    with _whisper_lock:
        if _whisper is None:
            from faster_whisper import WhisperModel  # ImportError si no está instalado
            log(f"🎙️ Cargando Whisper ({WHISPER_MODELO})...")
            _whisper = WhisperModel(WHISPER_MODELO, device="cpu", compute_type="int8")
            log("🎙️ Whisper listo")
    return _whisper


def precargar_whisper():
    try:
        cargar_whisper()
    except ImportError:
        log("ℹ️ faster-whisper no está instalado: Telegram solo entenderá texto", "warning")
    except Exception as e:
        log(f"⚠️ No se pudo cargar Whisper: {e}", "warning")


def transcribir_audio(datos, sufijo=".ogg"):
    modelo = cargar_whisper()
    with tempfile.NamedTemporaryFile(suffix=sufijo, delete=False) as f:
        f.write(datos)
        ruta = f.name
    try:
        segmentos, _ = modelo.transcribe(ruta, language="es", beam_size=1,
                                         vad_filter=True, initial_prompt=PISTA_VOZ)
        return " ".join(s.text.strip() for s in segmentos).strip()
    finally:
        try:
            os.remove(ruta)
        except OSError:
            pass


def descargar_archivo_telegram(file_id):
    r = requests.get(f"{API_TELEGRAM}/getFile", params={"file_id": file_id}, timeout=15).json()
    ruta = r["result"]["file_path"]
    d = requests.get(f"https://api.telegram.org/file/bot{TELEGRAM_TOKEN}/{ruta}", timeout=60)
    d.raise_for_status()
    return d.content, (os.path.splitext(ruta)[1] or ".ogg")


def limpiar_para_voz(texto):
    """Quita emojis y marcas de formato para que la voz no los lea."""
    texto = re.sub(r"[\U00010000-\U0010ffff\u2600-\u27bf\u2b00-\u2bff\ufe0f\u200d]", "", texto)
    texto = re.sub(r"[*_`#>]", "", texto)
    return re.sub(r"\s+", " ", texto).strip()


def sintetizar_voz(texto, ruta):
    import asyncio
    import edge_tts  # ImportError si no está instalado
    asyncio.run(edge_tts.Communicate(texto, VOZ_TELEGRAM).save(ruta))


def enviar_voz_telegram(chat_id, texto):
    limpio = limpiar_para_voz(texto)
    if not limpio:
        return
    ruta = None
    try:
        telegram_escribiendo(chat_id, "record_voice")
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as f:
            ruta = f.name
        inicio = time.perf_counter()
        sintetizar_voz(limpio, ruta)
        ms = int((time.perf_counter() - inicio) * 1000)
        with open(ruta, "rb") as audio:
            r = requests.post(f"{API_TELEGRAM}/sendVoice", data={"chat_id": chat_id},
                              files={"voice": ("respuesta.mp3", audio, "audio/mpeg")}, timeout=60)
        if r.status_code != 200:
            log(f"❌ Telegram sendVoice -> {r.status_code}: {r.text[:150]}", "error")
        else:
            log(f"🔊 Voz generada en {ms} ms ({VOZ_TELEGRAM})")
            registrar_metrica("telegram-voz", limpio, "tts", ms)
    except ImportError:
        log("ℹ️ edge-tts no está instalado: no se puede responder con voz", "warning")
    except Exception as e:
        log(f"❌ No se pudo enviar la nota de voz: {e}", "error")
    finally:
        if ruta:
            try:
                os.remove(ruta)
            except OSError:
                pass


def texto_desde_voz(msg):
    adjunto = msg.get("voice") or msg.get("audio")
    inicio = time.perf_counter()
    datos, sufijo = descargar_archivo_telegram(adjunto["file_id"])
    texto = transcribir_audio(datos, sufijo)
    ms = int((time.perf_counter() - inicio) * 1000)
    log(f"🎙️ Transcripción en {ms} ms: {texto[:80]}")
    registrar_metrica("telegram-voz", texto, "stt", ms)
    return texto


# ---------------------------------------------------------------
# TELEGRAM (polling: la PC le pregunta a Telegram, no hace falta ngrok)
# ---------------------------------------------------------------
def enviar_telegram(chat_id, texto):
    try:
        r = requests.post(f"{API_TELEGRAM}/sendMessage",
                          json={"chat_id": chat_id, "text": texto}, timeout=10)
        if r.status_code != 200:
            log(f"❌ Telegram sendMessage -> {r.status_code}: {r.text[:150]}", "error")
    except Exception as e:
        log(f"❌ Error enviando a Telegram: {e}", "error")


def telegram_escribiendo(chat_id, accion="typing"):
    try:
        requests.post(f"{API_TELEGRAM}/sendChatAction",
                      json={"chat_id": chat_id, "action": accion}, timeout=5)
    except Exception:
        pass


def atender_update(upd):
    try:
        msg = upd.get("message")
        if not msg:
            return
        chat_id = msg["chat"]["id"]

        # Solo los chats autorizados pueden dar órdenes
        if chat_id not in CHATS_PERMITIDOS:
            log(f"⛔ Chat no autorizado: {chat_id}", "warning")
            enviar_telegram(chat_id, f"⛔ No estás autorizado para controlar esta casa.\nTu chat id es: {chat_id}")
            return

        telegram_escribiendo(chat_id)
        es_voz = bool(msg.get("voice") or msg.get("audio"))

        if es_voz:
            try:
                texto = texto_desde_voz(msg)
            except ImportError:
                enviar_telegram(chat_id, "🎙️ Para entender audios falta instalar faster-whisper en la PC.")
                return
            if not texto:
                enviar_telegram(chat_id, "🎙️ No alcancé a escucharte bien. ¿Me lo repites?")
                return
            enviar_telegram(chat_id, f"🎤 Entendí: “{texto}”")
        elif msg.get("text"):
            texto = msg["text"]
        else:
            return

        respuesta = procesar_mensaje(texto, "telegram-voz" if es_voz else "telegram")
        enviar_telegram(chat_id, respuesta)
        if es_voz and RESPONDER_CON_VOZ:
            enviar_voz_telegram(chat_id, respuesta)
    except Exception as e:
        log(f"❌ Error atendiendo mensaje de Telegram: {e}", "error")


def polling_telegram():
    """Long polling: Telegram mantiene la conexión abierta hasta que haya mensajes nuevos."""
    try:
        # Si había un webhook registrado, Telegram rechaza getUpdates (error 409).
        # drop_pending_updates evita ejecutar órdenes viejas que quedaron en cola.
        requests.post(f"{API_TELEGRAM}/deleteWebhook", json={"drop_pending_updates": True}, timeout=10)
    except Exception as e:
        log(f"⚠️ No se pudo borrar el webhook: {e}", "warning")
    log("📡 Telegram en modo polling (sin ngrok)")

    offset = None
    while True:
        try:
            r = requests.get(f"{API_TELEGRAM}/getUpdates",
                             params={"timeout": 30, "offset": offset,
                                     "allowed_updates": json.dumps(["message"])},
                             timeout=45)
            data = r.json()
            if not data.get("ok"):
                log(f"❌ getUpdates falló: {str(data)[:150]}", "error")
                time.sleep(5)
                continue
            for upd in data["result"]:
                offset = upd["update_id"] + 1
                atender_update(upd)  # en orden, uno por uno
        except Exception as e:
            log(f"❌ Polling de Telegram: {e}", "error")
            time.sleep(5)


if __name__ == '__main__':
    init_db()
    threading.Thread(target=vigilar_puerta, daemon=True).start()
    threading.Thread(target=precalentar_modelo, daemon=True).start()
    print("\n🚀 Servidor SmartHome iniciado. Ve a http://127.0.0.1:5000")
    print(f"🧩 Versión v5: polling + voz + modelo {MODELO}\n")
    if not TELEGRAM_TOKEN:
        log("⚠️ Falta TELEGRAM_TOKEN en el archivo .env: Telegram desactivado", "warning")
    else:
        if not CHATS_PERMITIDOS:
            log("⚠️ TELEGRAM_CHATS_PERMITIDOS vacío: el bot no obedecerá a nadie (escríbele y te dirá tu chat id)", "warning")
        threading.Thread(target=polling_telegram, daemon=True).start()
        threading.Thread(target=precargar_whisper, daemon=True).start()
    app.run(debug=True, use_reloader=False)

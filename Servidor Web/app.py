from flask import Flask, render_template, request, jsonify
import requests
import sqlite3
import threading
import time
import json
from datetime import datetime

app = Flask(__name__)

# La IP de tu ESP32
ESP32_IP = "192.168.1.28" 
DB_NAME = "casa.db"

# --- BASE DE DATOS ---
def init_db():
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS eventos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fecha TEXT,
            evento TEXT
        )
    ''')
    conn.commit()
    conn.close()

def registrar_evento(evento):
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    fecha = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cursor.execute('INSERT INTO eventos (fecha, evento) VALUES (?, ?)', (fecha, evento))
    conn.commit()
    conn.close()
    print(f"📝 Registro guardado: {evento}")

# --- HILO PARA VIGILAR LA PUERTA ---
def vigilar_puerta():
    presencia_anterior = False
    while True:
        try:
            res = requests.get(f"http://{ESP32_IP}/estado", timeout=2).json()
            presencia_actual = res.get("presencia", False)
            
            # Si antes no había nadie y ahora sí, es una nueva entrada
            if presencia_actual and not presencia_anterior:
                registrar_evento("🚪 Persona detectada en la puerta")
            
            presencia_anterior = presencia_actual
        except Exception:
            pass
        time.sleep(2)

# --- RUTAS WEB ---
@app.route('/')
def index():
    return render_template('index.html')

@app.route('/api/estado', methods=['GET'])
def obtener_estado():
    try:
        response = requests.get(f"http://{ESP32_IP}/estado", timeout=3)
        return jsonify(response.json())
    except Exception as e:
        return jsonify({"error": "No se pudo conectar al ESP32"}), 500

@app.route('/api/luces', methods=['POST'])
def controlar_luces():
    data = request.get_json()
    cuarto = data.get('cuarto')
    estado = data.get('estado')
    try:
        requests.get(f"http://{ESP32_IP}/luces?cuarto={cuarto}&estado={estado}", timeout=3)
        return jsonify({"status": "ok"})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/api/puerta', methods=['POST'])
def controlar_puerta():
    data = request.get_json()
    accion = data.get('accion')
    try:
        requests.get(f"http://{ESP32_IP}/puerta?accion={accion}", timeout=5)
        return jsonify({"status": "ok"})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/api/historial', methods=['GET'])
def obtener_historial():
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute('SELECT fecha, evento FROM eventos ORDER BY id DESC')
    filas = cursor.fetchall()
    conn.close()
    return jsonify([{"fecha": f[0], "evento": f[1]} for f in filas])

# --- CHAT CON OLLAMA ---
@app.route('/preguntar', methods=['POST'])
def preguntar():
    data = request.get_json()
    pregunta = data.get('mensaje', '')
    
    # 1. Obtener estado actual de los sensores
    try:
        estado_res = requests.get(f"http://{ESP32_IP}/estado", timeout=2).json()
        temp = estado_res.get("temperatura", 0)
        luces = estado_res.get("luces", {})
        estado_texto = f"Temperatura actual: {temp}C. Luces encendidas: {luces}"
    except:
        estado_texto = "No se pudo obtener el estado de los sensores."

    # 2. Obtener el conteo y los últimos registros de la Base de Datos
    try:
        conn = sqlite3.connect(DB_NAME)
        cursor = conn.cursor()
        
        # Contar total de entradas
        cursor.execute('SELECT COUNT(*) FROM eventos')
        total_entradas = cursor.fetchone()[0]
        
        # Obtener las últimas 3 entradas para saber las horas
        cursor.execute('SELECT fecha, evento FROM eventos ORDER BY id DESC LIMIT 3')
        ultimos_eventos = cursor.fetchall()
        
        conn.close()
        
        # Formatear el texto del historial para la IA
        historial_texto = f"Total de entradas registradas: {total_entradas}. "
        if total_entradas > 0:
            historial_texto += "Los últimos registros son: "
            for ev in ultimos_eventos:
                historial_texto += f"[{ev[0]} - {ev[1]}], "
        else:
            historial_texto += "No hay entradas registradas aún."
            
    except Exception as e:
        historial_texto = "No se pudo consultar el historial de la base de datos."

    # 3. Armar el Prompt (Ahora con los datos de la BD)
    prompt = f"""
    Eres el asistente de una casa inteligente. Tienes acceso a los datos en tiempo real y al historial.
    
    ESTADO ACTUAL:
    {estado_texto}
    
    HISTORIAL DE BASE DE DATOS:
    {historial_texto}
    
    Si el usuario te pide encender o apagar una luz (cuarto 1, 2, 3 o 4) o abrir/cerrar la puerta, 
    debes responder EXACTAMENTE con un comando en formato JSON, por ejemplo: 
    {{"accion": "luz", "cuarto": "2", "estado": "on"}}
    o 
    
    {{"accion": "puerta", "estado": "abrir"}}
    
    IMPORTANTE: Si el usuario hace una pregunta (como "¿cuál es la temperatura?", "¿cuántas personas han entrado?" o "¿a qué hora entraron?"), 
    NUNCA uses el formato JSON. Responde de forma normal y amigable usando la información del ESTADO ACTUAL y el HISTORIAL.
    
    Usuario: "{pregunta}"
    Respuesta:
    """

    try:
        url = "http://localhost:11434/api/generate"
        payload = {
            "model": "gemma3:4b", # O el modelo que estés usando
            "prompt": prompt,
            "stream": False
        }
        response = requests.post(url, json=payload, timeout=60)
        respuesta_final = response.json()["response"]
        
        # --- LÓGICA PARA EJECUTAR ACCIONES ---
        if '{"accion"' in respuesta_final:
            inicio = respuesta_final.find('{')
            fin = respuesta_final.rfind('}') + 1
            comando_str = respuesta_final[inicio:fin]
            comando = json.loads(comando_str)
            
            if comando["accion"] == "luz":
                requests.get(f"http://{ESP32_IP}/luces?cuarto={comando['cuarto']}&estado={comando['estado']}")
                respuesta_final = f"¡Listo! He {('encendido' if comando['estado']=='on' else 'apagado')} la luz del cuarto {comando['cuarto']}."
            
            elif comando["accion"] == "puerta":
                requests.get(f"http://{ESP32_IP}/puerta?accion={comando['estado']}")
                respuesta_final = f"¡Puerta {comando['estado']}!"

    except Exception as e:
        print(f"Error con Ollama: {e}")
        respuesta_final = "Lo siento, mi cerebro local (Ollama) no está conectado o tardó mucho en responder."

    return jsonify({"respuesta": respuesta_final})

if __name__ == '__main__':
    init_db()
    hilo = threading.Thread(target=vigilar_puerta)
    hilo.daemon = True
    hilo.start()
    print("\n🚀 Servidor SmartHome iniciado. Ve a http://127.0.0.1:5000\n")
    app.run(debug=True, use_reloader=False)
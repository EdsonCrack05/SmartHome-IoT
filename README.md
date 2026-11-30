# 🏠 SmartHome - Asistente Doméstico IoT Local

Casa inteligente construida con un microcontrolador **ESP32** y un asistente de **Inteligencia Artificial local** (Ollama). Permite monitorear sensores en tiempo real, controlar luces y una puerta, y registrar eventos de presencia en una base de datos, todo desde una interfaz web privada y con comandos en lenguaje natural.

> 🔒 **100% local:** no usa la nube ni servicios externos. Los datos y la IA se quedan en tu red.

## ✨ Características

- 🌡️ Lectura de temperatura en tiempo real (DHT11).
- 🚪 Control de una puerta con servomotor (SG90).
- 💡 Control de 4 luces (LEDs), una por cuarto.
- 👁️ Detección de presencia con sensor ultrasónico (HC-SR04), vigilada por un hilo (thread) en segundo plano.
- 🗃️ Registro de presencia (fecha y hora) en SQLite (`casa.db`).
- 🤖 Chat con IA local (`gemma3:4b` en Ollama) que interpreta lenguaje natural y decide qué acción ejecutar.
- 🖥️ Panel web responsivo en modo oscuro con datos en vivo.

## 🛠️ Tecnologías Utilizadas

| Capa | Tecnología |
|---|---|
| Hardware | ESP32, DHT11, HC-SR04, Servomotor SG90, 4 LEDs |
| Firmware (Edge) | C++ con PlatformIO (framework Arduino) |
| Backend | Python + Flask |
| Persistencia | SQLite |
| IA Local | Ollama (modelo `gemma3:4b`) |
| Frontend | HTML, CSS y JavaScript |

## 🧩 Arquitectura

```mermaid
flowchart LR
    subgraph HW["Hardware (Edge)"]
        S["DHT11 / HC-SR04"] --> ESP["ESP32<br/>Servidor web local"]
        ESP --> A["Servo SG90 / 4 LEDs"]
    end
    subgraph PC["PC - Backend"]
        FLASK["Flask (Python)"]
        T["Hilo de vigilancia"]
        DB[("SQLite casa.db")]
        OLL["Ollama<br/>gemma3:4b :11434"]
        T --> FLASK
        FLASK --> DB
        FLASK <--> OLL
    end
    subgraph FE["Frontend"]
        WEB["App web<br/>Panel + Chat"]
    end
    ESP <-->|"Wi-Fi local · HTTP GET"| FLASK
    FLASK <-->|"HTTP / JSON"| WEB
```

## 🔌 Conexiones de Hardware

| Componente | Pin del componente | Conexión al ESP32 |
|---|---|---|
| DHT11 | VCC | 3.3V |
| | GND | GND |
| | DATA | GPIO 4 |
| HC-SR04 | VCC | 5V |
| | GND | GND |
| | TRIG | GPIO 5 |
| | ECHO | GPIO 18 (mediante divisor de voltaje) |
| Servo SG90 | VCC | 5V (fuente externa) |
| | GND | GND común |
| | Señal | GPIO 19 |
| LED 1 – 4 | Ánodo (+) | GPIO 13, 14, 25 y 27 |
| | Cátodo (−) | Resistencia de 220Ω → GND |

> ⚠️ **Importante:**
> - El pin **ECHO** del HC-SR04 entrega 5V y los GPIO del ESP32 soportan máximo 3.3V. Usa un divisor de voltaje (por ejemplo, R1 = 1kΩ y R2 = 2kΩ).
> - La fuente externa del servo debe compartir **GND** con el ESP32.

## 📋 Prerrequisitos

- [Python 3.8+](https://www.python.org/)
- [PlatformIO](https://platformio.org/) (como extensión de VS Code)
- [Ollama](https://ollama.com/)
- El ESP32 y la computadora deben estar conectados a la **misma red Wi-Fi**.

## 🚀 Instalación y Ejecución

### 1. Clonar el repositorio

```bash
git clone https://github.com/EdsonCrack05/SmartHome-IoT.git
cd SmartHome-IoT
```

### 2. Configurar el Hardware (ESP32)

1. Abre la carpeta `Smarthome` en VS Code con PlatformIO.
2. En `src/main.cpp`, cambia las credenciales de tu red Wi-Fi:

   ```cpp
   const char* ssid = "TU_WIFI";
   const char* password = "TU_PASSWORD";
   ```

3. Conecta el ESP32 a tu PC y sube el código.
4. Abre el Monitor Serie (115200 baudios) y anota la IP que se imprime (ej. `192.168.1.28`).

### 3. Configurar el Backend (Python)

1. Entra a la carpeta `Servidor Web`:

   ```bash
   cd "Servidor Web"
   ```

2. Crea un entorno virtual e instala las dependencias:

   ```bash
   python -m venv venv

   # En Windows:
   venv\Scripts\activate
   # En Mac/Linux:
   source venv/bin/activate

   pip install flask requests
   ```

3. Abre `app.py` y actualiza la IP del ESP32:

   ```python
   ESP32_IP = "192.168.1.28"  # Pon aquí la IP que anotaste
   ```

4. Ejecuta el servidor:

   ```bash
   python app.py
   ```

### 4. Iniciar la Inteligencia Artificial (Ollama)

Descarga el modelo (solo la primera vez) y asegúrate de que Ollama esté corriendo:

```bash
ollama pull gemma3:4b
ollama run gemma3:4b
```

Ollama expone su API en `http://localhost:11434`, que es la que usa Flask. Puedes cerrar el chat de la terminal con `/bye`; mientras Ollama siga activo en segundo plano, Flask podrá consultarlo.

### 5. Acceder a la Interfaz Web

Abre tu navegador y entra a: **http://127.0.0.1:5000**

## 📂 Estructura del Proyecto

```text
.
├── Smarthome/          # Código C++ del ESP32 (PlatformIO)
│   └── src/main.cpp
└── Servidor Web/       # Backend Flask y frontend
    ├── app.py
    ├── casa.db         # Base de datos SQLite (se genera al ejecutar)
    └── templates/
        └── index.html
```

## 🧪 Solución de Problemas

| Problema | Posible solución |
|---|---|
| El panel no muestra datos del ESP32 | Verifica que la IP en `app.py` coincida con la del Monitor Serie y que ambos equipos estén en la misma red. |
| El ESP32 no se conecta al Wi-Fi | Revisa el SSID y la contraseña; el ESP32 solo soporta redes de 2.4 GHz. |
| El chat no responde | Comprueba que Ollama esté activo y que el modelo `gemma3:4b` esté descargado (`ollama list`). |
| Lecturas erráticas del ultrasónico | Revisa el divisor de voltaje del ECHO y que todas las tierras (GND) estén unidas. |
| El servo tiembla o el ESP32 se reinicia | Alimenta el servo con una fuente externa de 5V y comparte GND con el ESP32. |

## 👥 Autores

- **Edson Armando Magaña González** - Matrícula 23480259
- **Juan Gabriel Sánchez Miranda** - Matricula 22480869

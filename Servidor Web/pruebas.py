"""
Pruebas de latencia del asistente SmartHome.

Uso (con el servidor corriendo en otra terminal):
    python pruebas.py            -> guarda pruebas_latencia_run.csv
    python pruebas.py ia         -> guarda pruebas_latencia_ia.csv
    python pruebas.py atajos     -> guarda pruebas_latencia_atajos.csv

Tip: corre una vez con ATAJOS_SIN_IA = False (etiqueta "ia") y otra con True
(etiqueta "atajos") y compara los promedios en tu reporte.

OJO: algunas consultas ENCIENDEN y APAGAN luces de verdad. La puerta no se toca.
"""
import csv
import sys
import time

import requests

URL = "http://127.0.0.1:5000/preguntar"

CONSULTAS = [
    "Hola, ¿cómo estás?",
    "¿Qué temperatura hace?",
    "¿Cuántas personas han entrado?",
    "¿Cuándo fue la última entrada?",
    "¿A qué hora hubo más gente?",
    "Muéstrame las últimas 3 entradas",
    "Enciende el cuarto 1",
    "Apaga el cuarto 1",
    "Enciende los cuartos 2 y 3",
    "Enciende todo",
    "Apaga todo",
    "¿Cuál fue la entrada 5?",
]


def main():
    etiqueta = sys.argv[1] if len(sys.argv) > 1 else "run"
    filas = []

    print(f"\n{'#':>2}  {'Consulta':<36} {'ms':>7}  Respuesta")
    print("-" * 100)
    for i, consulta in enumerate(CONSULTAS, 1):
        inicio = time.perf_counter()
        try:
            r = requests.post(URL, json={"mensaje": consulta}, timeout=150)
            respuesta = r.json().get("respuesta", "").replace("\n", " ")
        except Exception as e:
            respuesta = f"ERROR: {e}"
        ms = int((time.perf_counter() - inicio) * 1000)
        filas.append((i, consulta, ms, respuesta))
        print(f"{i:>2}  {consulta:<36} {ms:>7}  {respuesta[:55]}")
        time.sleep(1)  # respiro para el ESP32

    tiempos = [f[2] for f in filas if not f[3].startswith("ERROR")]
    promedio = sum(tiempos) / len(tiempos) if tiempos else 0
    print("-" * 100)
    print(f"Promedio: {promedio:.0f} ms   (mín {min(tiempos, default=0)} ms, máx {max(tiempos, default=0)} ms)\n")

    nombre = f"pruebas_latencia_{etiqueta}.csv"
    with open(nombre, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["#", "Consulta", "Tiempo (ms)", "Respuesta"])
        w.writerows(filas)
        w.writerow([])
        w.writerow(["", "Promedio", f"{promedio:.0f}", ""])
    print(f"Guardado en {nombre} (ábrelo con Excel)")


if __name__ == "__main__":
    main()

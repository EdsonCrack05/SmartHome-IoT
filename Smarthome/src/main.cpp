#include <Arduino.h>
#include <WiFi.h>
#include <WebServer.h>
#include <DHT.h>
#include <ESP32Servo.h>

// --- SI USAS EL ARCHIVO SECRETS.H, DESCOMENTA LA SIGUIENTE LÍNEA ---
#include "secrets.h" 

// --- SI NO USAS SECRETS.H, BORRA ESTAS LÍNEAS Y PON TU RED AQUÍ ---
const char* ssid = "Tu SSID"; 
const char* password = "Tu Contraseña"; 

// --- CONFIGURACIÓN DE PINES ---
#define DHTPIN 4          
#define DHTTYPE DHT11     
#define TRIG_PIN 5        
#define ECHO_PIN 18       
#define SERVO_PIN 19

// 4 Habitaciones (1 LED por cuarto)
#define LED_HAB1 13
#define LED_HAB2 14
#define LED_HAB3 25
#define LED_HAB4 27

DHT dht(DHTPIN, DHTTYPE);
WebServer server(80); 
Servo puertaServo;

// Variables de estado
float temperatura = 0.0;
float distanciaPuerta = 0.0;
bool presencia = false;
bool puertaAbierta = false;

// Función para leer el ultrasónico
float leerDistancia() {
  digitalWrite(TRIG_PIN, LOW);
  delayMicroseconds(2);
  digitalWrite(TRIG_PIN, HIGH);
  delayMicroseconds(10);
  digitalWrite(TRIG_PIN, LOW);
  long duracion = pulseIn(ECHO_PIN, HIGH);
  return duracion * 0.034 / 2;
}

// --- RUTAS DEL SERVIDOR WEB ---

// 1. Ruta para consultar los sensores y el estado de las luces
void handleEstado() {
  temperatura = dht.readTemperature();
  distanciaPuerta = leerDistancia();
  presencia = (distanciaPuerta > 0 && distanciaPuerta < 50);
  
  String json = "{";
  json += "\"temperatura\":" + String(temperatura) + ",";
  json += "\"distancia\":" + String(distanciaPuerta) + ",";
  json += "\"presencia\":" + String(presencia ? "true" : "false") + ",";
  json += "\"puerta_abierta\":" + String(puertaAbierta ? "true" : "false") + ",";
  json += "\"luces\": {";
  json += "\"cuarto1\":" + String(digitalRead(LED_HAB1) ? "true" : "false") + ",";
  json += "\"cuarto2\":" + String(digitalRead(LED_HAB2) ? "true" : "false") + ",";
  json += "\"cuarto3\":" + String(digitalRead(LED_HAB3) ? "true" : "false") + ",";
  json += "\"cuarto4\":" + String(digitalRead(LED_HAB4) ? "true" : "false");
  json += "}}";
  
  server.send(200, "application/json", json);
}

// 2. Ruta para controlar las luces
void handleLuces() {
  String cuarto = server.arg("cuarto"); 
  String estado = server.arg("estado"); 
  bool encender = (estado == "on");
  
  if (cuarto == "1") digitalWrite(LED_HAB1, encender);
  else if (cuarto == "2") digitalWrite(LED_HAB2, encender);
  else if (cuarto == "3") digitalWrite(LED_HAB3, encender);
  else if (cuarto == "4") digitalWrite(LED_HAB4, encender);
  else {
    server.send(400, "text/plain", "Cuarto invalido");
    return;
  }
  server.send(200, "text/plain", "OK");
}

// 3. Ruta para controlar la puerta
void handlePuerta() {
  String accion = server.arg("accion"); 
  
  if (accion == "abrir" && !puertaAbierta) {
    puertaServo.write(90); 
    puertaAbierta = true;
    delay(1000); 
  } 
  else if (accion == "cerrar" && puertaAbierta) {
    puertaServo.write(0); 
    puertaAbierta = false;
    delay(1000); 
  }
  
  server.send(200, "text/plain", "OK");
}

// 4. Ruta para el Modo Emergencia (Parpadeo)
void handleEmergencia() {
  for (int i = 0; i < 5; i++) {
    digitalWrite(LED_HAB1, HIGH);
    digitalWrite(LED_HAB2, HIGH);
    digitalWrite(LED_HAB3, HIGH);
    digitalWrite(LED_HAB4, HIGH);
    delay(400);
    
    digitalWrite(LED_HAB1, LOW);
    digitalWrite(LED_HAB2, LOW);
    digitalWrite(LED_HAB3, LOW);
    digitalWrite(LED_HAB4, LOW);
    delay(400);
  }
  server.send(200, "text/plain", "Emergencia finalizada");
}

void setup() {
  Serial.begin(115200);
  
  // Iniciar pines
  dht.begin();
  pinMode(TRIG_PIN, OUTPUT);
  pinMode(ECHO_PIN, INPUT);
  pinMode(LED_HAB1, OUTPUT);
  pinMode(LED_HAB2, OUTPUT);
  pinMode(LED_HAB3, OUTPUT);
  pinMode(LED_HAB4, OUTPUT);
  
  // Iniciar Servo
  puertaServo.attach(SERVO_PIN);
  puertaServo.write(0);

  // --- CONFIGURACIÓN DE IP ESTÁTICA ---
  IPAddress local_IP(192, 168, 1, 28); 
  IPAddress gateway(192, 168, 1, 1);   
  IPAddress subnet(255, 255, 255, 0);

  if (!WiFi.config(local_IP, gateway, subnet)) {
    Serial.println("Error al configurar IP estática");
  }

  // Conectar a Wi-Fi
  Serial.print("Conectando a Wi-Fi");
  WiFi.begin(ssid, password);
  while (WiFi.status() != WL_CONNECTED) {
    delay(500);
    Serial.print(".");
  }
  Serial.println("\n✅ Conectado a Internet!");
  Serial.print("IP del ESP32: ");
  Serial.println(WiFi.localIP()); 

  // Configurar rutas del servidor
  server.on("/estado", handleEstado);
  server.on("/luces", handleLuces);
  server.on("/puerta", handlePuerta);
  server.on("/emergencia", handleEmergencia); // Ruta nueva
  
  server.begin();
  Serial.println("Servidor Web iniciado");
}

void loop() {
  server.handleClient(); 
}
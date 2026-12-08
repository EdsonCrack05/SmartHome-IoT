/* Voz para el chat de SmartHome: micrófono (voz -> texto) y respuesta hablada (texto -> voz).
   No toca tu HTML: solo agrega un botón de micrófono junto a "Enviar" y un panel de voz flotante.
   Se activa agregando  <script src="/static/voz.js"></script>  antes de </body> en index.html. */
(function () {
  "use strict";

  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  const synth = window.speechSynthesis;
  const KEY = "smarthome_voz";
  const cfg = Object.assign({ modo: "voz", voz: "", rate: 1, pitch: 1 },
    (function () { try { return JSON.parse(localStorage.getItem(KEY)) || {}; } catch (e) { return {}; } })());
  const guardar = () => { try { localStorage.setItem(KEY, JSON.stringify(cfg)); } catch (e) { /* sin storage */ } };

  let ultimoPorVoz = false;   // el último mensaje se dictó con el micrófono
  let reconocimiento = null;
  let escuchando = false;

  /* ---------- utilidades ---------- */
  function limpiarParaVoz(t) {
    return String(t)
      .replace(/[\u{1F000}-\u{1FFFF}\u{2600}-\u{27BF}\u{2B00}-\u{2BFF}\u{FE0F}\u{200D}]/gu, "")
      .replace(/[*_`#>]/g, "")
      .replace(/\s+/g, " ")
      .trim();
  }

  function vocesEspanol() {
    return (synth ? synth.getVoices() : []).filter(v => /^es/i.test(v.lang));
  }

  function vozElegida() {
    const vs = vocesEspanol();
    return vs.find(v => v.name === cfg.voz)
      || vs.find(v => /es-MX/i.test(v.lang) && /natural|online/i.test(v.name))
      || vs.find(v => /es-MX/i.test(v.lang))
      || vs[0];
  }

  function hablar(texto) {
    if (!synth) return;
    const limpio = limpiarParaVoz(texto);
    if (!limpio) return;
    synth.cancel();
    const u = new SpeechSynthesisUtterance(limpio);
    const v = vozElegida();
    u.lang = "es-MX";
    if (v) { try { u.voice = v; u.lang = v.lang; } catch (e) { /* usa la voz por defecto */ } }
    u.rate = Number(cfg.rate) || 1;
    u.pitch = Number(cfg.pitch) || 1;
    synth.speak(u);
  }

  /* ---------- avisos pequeños ---------- */
  const aviso = document.createElement("div");
  aviso.style.cssText = "position:fixed;left:50%;top:14px;transform:translateX(-50%);background:#2a2a3a;color:#fff;" +
    "padding:8px 14px;border-radius:10px;font:13px system-ui,sans-serif;z-index:10000;display:none;max-width:80vw;" +
    "border:1px solid #b983ff;pointer-events:none;";  // arriba y sin bloquear clics
  document.body.appendChild(aviso);
  let temporizadorAviso;
  function avisar(texto, ms) {
    aviso.textContent = texto;
    aviso.style.display = "block";
    clearTimeout(temporizadorAviso);
    temporizadorAviso = setTimeout(() => { aviso.style.display = "none"; }, ms || 3000);
  }

  /* ---------- respuesta hablada: escucha las respuestas de /preguntar ---------- */
  const fetchOriginal = window.fetch.bind(window);
  window.fetch = async function (...args) {
    let esPregunta = false;
    let porVoz = false;
    try {
      const url = typeof args[0] === "string" ? args[0] : (args[0] && args[0].url) || "";
      esPregunta = url.indexOf("/preguntar") !== -1;
      if (esPregunta) { porVoz = ultimoPorVoz; ultimoPorVoz = false; }
    } catch (e) { /* ignorar */ }

    const res = await fetchOriginal(...args);

    if (esPregunta && (cfg.modo === "siempre" || (cfg.modo === "voz" && porVoz))) {
      res.clone().json()
        .then(d => { if (d && d.respuesta) hablar(d.respuesta); })
        .catch((e) => { console.warn("[voz] No se pudo leer la respuesta en voz alta:", e); });
    }
    return res;
  };

  /* ---------- micrófono ---------- */
  function buscarInput() {
    return document.querySelector('input[placeholder*="Preg"], textarea[placeholder*="Preg"]')
      || document.querySelector('input[type="text"], textarea');
  }
  function buscarEnviar() {
    return Array.from(document.querySelectorAll("button")).find(b => /enviar/i.test(b.textContent));
  }

  function enviarMensaje(input, boton) {
    if (boton) { boton.click(); return; }
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true }));
  }

  function alternarMicrofono(btnMic) {
    const input = buscarInput();
    const enviar = buscarEnviar();
    if (!input) { avisar("No encontré el cuadro de texto del chat"); return; }

    if (escuchando && reconocimiento) { reconocimiento.stop(); return; }

    if (synth) synth.cancel();
    reconocimiento = new SR();
    reconocimiento.lang = "es-MX";
    reconocimiento.interimResults = true;
    reconocimiento.continuous = false;
    let final = "";

    reconocimiento.onstart = () => {
      escuchando = true;
      btnMic.style.background = "#d1667a";
      btnMic.style.color = "#111";
      btnMic.title = "Escuchando… toca para detener";
      avisar("🎤 Te escucho…", 2000);
    };
    reconocimiento.onresult = (e) => {
      let texto = "";
      for (let i = 0; i < e.results.length; i++) texto += e.results[i][0].transcript;
      input.value = texto;
      input.dispatchEvent(new Event("input", { bubbles: true }));
      final = e.results[e.results.length - 1].isFinal ? texto : final;
    };
    reconocimiento.onerror = (e) => {
      const msg = {
        "not-allowed": "El navegador no tiene permiso para usar el micrófono",
        "service-not-allowed": "El micrófono está bloqueado en este navegador",
        "no-speech": "No te escuché, intenta de nuevo",
        "network": "Sin internet: el reconocimiento de voz del navegador lo necesita",
        "audio-capture": "No encuentro un micrófono conectado"
      }[e.error] || ("Error de voz: " + e.error);
      avisar("⚠️ " + msg, 4000);
    };
    reconocimiento.onend = () => {
      escuchando = false;
      btnMic.style.background = "transparent";
      btnMic.style.color = "#b983ff";
      btnMic.title = "Hablar";
      if (final.trim()) {
        ultimoPorVoz = true;
        enviarMensaje(input, enviar);
      }
    };
    try { reconocimiento.start(); } catch (err) { avisar("⚠️ No se pudo iniciar el micrófono"); }
  }

  function crearBotonMicrofono() {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.textContent = "🎤";
    btn.title = SR ? "Hablar" : "Tu navegador no soporta reconocimiento de voz (usa Chrome o Edge)";
    btn.setAttribute("aria-label", "Hablar");
    btn.style.cssText = "border:1px solid #b983ff;background:transparent;color:#b983ff;border-radius:10px;" +
      "padding:0 14px;margin-right:8px;font-size:18px;cursor:pointer;";
    if (!SR) { btn.disabled = true; btn.style.opacity = "0.4"; btn.style.cursor = "not-allowed"; }
    btn.addEventListener("click", () => alternarMicrofono(btn));

    const enviar = buscarEnviar();
    if (enviar && enviar.parentNode) {
      enviar.parentNode.insertBefore(btn, enviar);
    } else {
      btn.style.cssText += "position:fixed;right:20px;bottom:20px;z-index:9999;padding:10px 14px;background:#1e1e2a;";
      document.body.appendChild(btn);
    }
  }

  /* ---------- panel de voz (voz, velocidad, tono, cuándo hablar) ---------- */
  function crearPanel() {
    const abrir = document.createElement("button");
    abrir.type = "button";
    abrir.textContent = "🔊 Voz";
    abrir.style.cssText = "position:fixed;right:16px;bottom:16px;z-index:9999;background:#1e1e2a;color:#00d9c0;" +
      "border:1px solid #00d9c0;border-radius:20px;padding:8px 14px;font:13px system-ui,sans-serif;cursor:pointer;";

    const panel = document.createElement("div");
    panel.style.cssText = "position:fixed;right:16px;bottom:60px;z-index:9999;background:#1e1e2a;color:#eee;" +
      "border:1px solid #444;border-radius:12px;padding:14px;width:260px;font:13px system-ui,sans-serif;display:none;";
    panel.innerHTML =
      '<div style="font-weight:600;margin-bottom:8px;color:#00d9c0">Voz del asistente</div>' +
      '<label>Responder hablando</label>' +
      '<select id="sh-modo" style="width:100%;margin:4px 0 10px;padding:4px;background:#111;color:#eee;border:1px solid #444;border-radius:6px">' +
      '<option value="voz">Solo cuando yo hablo</option><option value="siempre">Siempre</option><option value="nunca">Nunca</option></select>' +
      '<label>Voz</label>' +
      '<select id="sh-voz" style="width:100%;margin:4px 0 10px;padding:4px;background:#111;color:#eee;border:1px solid #444;border-radius:6px"></select>' +
      '<label>Velocidad: <span id="sh-rate-v"></span></label>' +
      '<input id="sh-rate" type="range" min="0.6" max="1.6" step="0.1" style="width:100%;margin:4px 0 10px">' +
      '<label>Tono: <span id="sh-pitch-v"></span></label>' +
      '<input id="sh-pitch" type="range" min="0.5" max="1.8" step="0.1" style="width:100%;margin:4px 0 10px">' +
      '<button id="sh-probar" type="button" style="width:100%;padding:6px;background:#b983ff;color:#111;border:0;border-radius:6px;font-weight:600;cursor:pointer">Probar voz</button>';

    document.body.appendChild(panel);
    document.body.appendChild(abrir);

    const $ = (id) => panel.querySelector("#" + id);

    function llenarVoces() {
      const sel = $("sh-voz");
      const vs = vocesEspanol();
      sel.innerHTML = "";
      vs.forEach(v => {
        const o = document.createElement("option");
        o.value = v.name;
        o.textContent = v.name.replace(/^Microsoft /, "") + " (" + v.lang + ")";
        sel.appendChild(o);
      });
      const actual = vozElegida();
      if (actual) sel.value = actual.name;
    }

    abrir.addEventListener("click", () => { panel.style.display = panel.style.display === "none" ? "block" : "none"; });
    $("sh-modo").value = cfg.modo;
    $("sh-modo").addEventListener("change", (e) => { cfg.modo = e.target.value; guardar(); });
    $("sh-voz").addEventListener("change", (e) => { cfg.voz = e.target.value; guardar(); });
    $("sh-rate").value = cfg.rate; $("sh-rate-v").textContent = cfg.rate;
    $("sh-rate").addEventListener("input", (e) => { cfg.rate = e.target.value; $("sh-rate-v").textContent = cfg.rate; guardar(); });
    $("sh-pitch").value = cfg.pitch; $("sh-pitch-v").textContent = cfg.pitch;
    $("sh-pitch").addEventListener("input", (e) => { cfg.pitch = e.target.value; $("sh-pitch-v").textContent = cfg.pitch; guardar(); });
    $("sh-probar").addEventListener("click", () => hablar("¡Hola! Soy tu asistente de casa inteligente. Así sueno con esta voz."));

    if (!synth) {
      avisar("Tu navegador no soporta voz sintetizada", 4000);
    } else {
      llenarVoces();
      synth.addEventListener("voiceschanged", llenarVoces);  // las voces cargan de forma asíncrona
    }
  }

  function iniciar() { crearBotonMicrofono(); crearPanel(); }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", iniciar);
  else iniciar();
})();

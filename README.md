<p align="center">
  <img src="ui/assets/lsdmix_brand.jpg" alt="LSDMix" width="230" />
</p>

<h1 align="center">LSDMix</h1>

<p align="center">
  <strong>Mezclador de audio multi-bus, ecualizador simultáneo y cancelación de ruido por IA para Windows.</strong><br/>
  Pensado como alternativa liviana y 100% open-source a SteelSeries Sonar / GG: <strong>sin cuentas, sin telemetría, sin bloatware y compatible con cualquier auricular, parlante o micrófono.</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Windows-10%20%2F%2011-0078D6?style=flat-square&logo=windows&logoColor=white" alt="Windows 10/11" />
  <img src="https://img.shields.io/badge/Motor%20DSP-Rust%20WASAPI%2048kHz-F74C00?style=flat-square&logo=rust&logoColor=white" alt="Rust WASAPI 48kHz" />
  <img src="https://img.shields.io/badge/Anti--Cheat-Vanguard%20%2F%20EAC%20%2F%20Faceit%20Safe-22C55E?style=flat-square" alt="Anti-Cheat Safe" />
  <img src="https://img.shields.io/badge/Telemetr%C3%ADa-0%25%20Offline-38BDF8?style=flat-square" alt="Zero Telemetry" />
  <img src="https://img.shields.io/badge/Licencia-MIT-A855F7?style=flat-square" alt="MIT License" />
</p>

---

## ¿Qué es LSDMix?

**LSDMix** separa el audio de tu PC en canales independientes (**Maestro, Juego, Chat, Medios, Aux/Música y Micrófono**) con un motor de audio nativo en **Rust** de latencia ultra baja. Podés aplicar **ecualizadores paramétricos de 10 bandas distintos al mismo tiempo** (por ejemplo, perfil competitivo en *Juego* y *Music: Punchy* en *Aux/Música*), limpiar tu micrófono en tiempo real con **4 motores de IA + Silero VAD** y controlar todo sin salir de tus partidas.

Al cerrar la ventana principal, la interfaz se descarga por completo de la RAM (**0 procesos WebView2**) y solo queda el motor en segundo plano junto al reloj consumiendo **`~0.1–0.2%` de CPU** (con telemetría pausada `0/s` en reposo).

<!-- Capturas de LSDMix v1.2.0 (agregar imágenes aquí) -->

---

## Características principales

- **Mezclador Multi-Bus con EQ paramétrico de 10 bandas simultáneo:** cada canal tiene su propio volumen, mute, medidor VU en vivo, asignación de apps (arrastrar y soltar o botón `+`) y ecualizador de nivel estudio con curva individual sombreada, tooltip live, **Auto-Preamp**, comparador **A/B**, **Bypass real**, **Undo/Redo (`Ctrl+Z`/`Ctrl+Y`)**, favoritos `★`, tags rápidos (*Gaming, Películas, Música, Voz*) y protección de presets de fábrica.
- **Calibración de auriculares desde AutoEq.app en 1 clic (multi-canal):** pegá o cargá un archivo EqualizerAPO (`.txt`) desde [AutoEq.app](https://autoeq.app/) y aplicá la curva exacta de tus auriculares a **Juego, Medios y Aux** de una sola vez (también podés exportar tus perfiles a formato EqualizerAPO).
- **4 Motores de Cancelación de Ruido por IA + Silero VAD + Modo Crudo + Perfiles de Micrófono:** elegí entre `RNNoise`, `DeepFilterNet 3`, `DPDFNet 48k`, `NVIDIA RTX`, `Sin IA` o **`Crudo`** (audio puro sin filtros). Guardá perfiles completos de micrófono (ej. *NVIDIA RTX Stream* vs *DeepFilterNet Gaming*) y cambialos desde la app, la bandeja o un atajo global. Los motores inactivos consumen **0 MB**.
- **Prueba rápida de micrófono (10 s) y tooltips `(i)` explicativos:** grabá tu voz procesada en RAM para escucharte tal como salís en Discord y consultá la explicación de cada slider sin adivinar.
- **Menú rápido en el tray (estilo EarTrumpet):** icono de volumen junto al reloj que abre en `<5 ms` para subir/bajar cualquier canal (Maestro sincronizado bidireccionalmente con Windows) y mover el **ChatMix** sin abrir la app completa.
- **ChatMix:** balanceá con un solo deslizador el volumen entre **Juego** y **Chat (Discord)** al instante.
- **Cambio automático de auriculares y micrófono (Auto-Fallback):** si enchufás tus auriculares inalámbricos por cable USB para cargarlos (o desconectás un dispositivo), LSDMix cambia tanto la salida como el micrófono automáticamente en ~3 segundos según tu lista de prioridad.
- **Atajos globales de teclado nativos (`RegisterHotKey`):** controlá volumen, mute, ChatMix, **Mic Crudo / IA**, **Perfiles de Micrófono** y **EQ favoritos de Juego** sin salir de tus partidas (**0% CPU en reposo**, sin hooks de teclado).
- **5 Temas sincronizados** (*Obsidian, AMOLED, Nord, Espresso y Modo Claro*) aplicados en vivo tanto en la app como en el menú rápido del tray.
- **Modo Simple o Modo Completo (con EQ):** elegí en el asistente o en Configuración si querés una vista ultra limpia (solo Mezcla, Micrófono y Dispositivos, con un único cable `VB-CABLE`) o el modo completo con ecualizadores simultáneos por canal.
- **Instalador sin administrador + Actualizador 1-clic (SHA-256) + Backup `.json`:** elegí entre instalador por usuario (`Setup.exe` con datos en `%APPDATA%\LSDMix\` y actualización opt-in en 1 clic verificada por SHA-256) o versión `Portable.zip`. Exportá/restaurá toda tu config en 1 archivo `.json` o copiá un diagnóstico técnico sanitizado en 1 clic.
- **Asistente guiado de 4 pasos:** al abrirlo por primera vez te guía en menos de 5 minutos para elegir modo, importar una config portable previa, cables, auriculares, qué canales llevan EQ, motor IA, Discord y juegos.

---

## Compatibilidad de hardware

LSDMix es compatible con **prácticamente cualquier auricular, parlante o micrófono que funcione en Windows**, sin depender de ninguna marca:

- **Auriculares y parlantes:** Jack 3.5 mm (Realtek / placa madre), USB (HyperX, Logitech, Razer, Redragon, DAC/AMP, etc.), inalámbricos con dongle 2.4 GHz, parlantes de escritorio, monitores HDMI/DisplayPort y Bluetooth estéreo.
- **Micrófonos:** Jack 3.5 mm, USB (Fifine, HyperX QuadCast, Blue Yeti, etc.), micrófonos de headsets inalámbricos, webcam/notebook e interfaces XLR (Focusrite Scarlett, Behringer, etc. vía Windows WASAPI).

El motor trabaja sobre **WASAPI en modo compartido** y adapta automáticamente cualquier frecuencia (`44.1 / 48 / 96 kHz`) y cantidad de canales a `48 kHz` internos.

> **Nota sobre auriculares Bluetooth (limitación propia de Windows):** en auriculares Bluetooth *sin dongle*, si usás el micrófono integrado del mismo auricular al mismo tiempo que escuchás audio, Windows activa el perfil *Hands-Free* (calidad baja de llamada). Si usás auriculares Bluetooth solo para escuchar + un micrófono aparte (o headsets con cable / dongle 2.4 GHz), funciona en calidad máxima sin problema.

---

## Motores de Cancelación de Ruido por IA

| Motor | Ideal para | CPU / VRAM aprox. | Descarga extra |
| :--- | :--- | :--- | :--- |
| **RNNoise** | Notebooks / PC modestas | `<0.5%` CPU · `0 MB` VRAM | Ninguna (incluido) |
| **DeepFilterNet 3** | Equilibrio ideal (voz muy natural) | `~1–1.5%` CPU · `0 MB` VRAM | Ninguna (incluido) |
| **DPDFNet 48k** | Máxima limpieza en CPU (**AMD / Intel / GTX**) | `~1.5–3%` CPU · `0 MB` VRAM | Ninguna (incluido) |
| **NVIDIA Maxine RTX** | Placas **GeForce RTX** (serie 20 / 30 / 40 / 50) | `~0%` CPU · `~150–300 MB` VRAM | [NVIDIA Audio Effects SDK](https://www.nvidia.com/en-us/geforce/broadcasting/broadcast-sdk/resources/) *(solo para este motor)* |

- **¿Tenés placa AMD (RX 6000 / 7000, etc.), Intel o NVIDIA GTX?** Usá **`DPDFNet 48k`** (máxima limpieza contra teclado/ventiladores) o **`DeepFilterNet 3`** (más natural) junto con **Silero VAD**. Ya vienen incluidos, usan **0 MB de VRAM** y no necesitás descargar nada extra.
- **¿Tenés una GeForce RTX (2060, 3060, 4060, 5060, etc.)?** En la página de NVIDIA elegí el instalador correspondiente a **tu serie de placa** (`RTX 20 / 30 / 40 / 50 Series`). El SDK es **solamente necesario si querés usar el motor NVIDIA RTX** (incluye modos *Supresión de Ruido*, *Anti-Eco* y *Studio Voice*).

---

## Descarga e instalación rápida (Windows 10 / 11)

No necesitás instalar Python ni Rust. Elegí la versión que prefieras desde **[Releases](../../releases)**:

### Opción A — Instalador recomendado (`LSDMix_v1.2.0_Setup.exe`, ~43 MB)
- Instala por usuario en `%LOCALAPPDATA%\Programs\LSDMix\` (**sin permisos de administrador**).
- Guarda tus perfiles y configuración en `%APPDATA%\LSDMix\` para que futuras actualizaciones nunca pisen tus datos.
- Crea accesos directos en el Menú Inicio, entrada en *Aplicaciones de Windows* (con desinstalador limpio que restaura el audio y borra el inicio automático) y habilita el **actualizador en 1 clic verificado por SHA-256**.
- *(Si Windows SmartScreen muestra un aviso la primera vez por no tener firma comercial, hacé clic en **Más información → Ejecutar de todas formas**.)*

### Opción B — Portable (`LSDMix_v1.2.0_Portable.zip`, ~48 MB)
1. Descomprimí la carpeta en una ubicación fija (por ejemplo `C:\Apps\LSDMix`).
2. Ejecutá **`LSDMix.exe`** *(incluye `portable.flag`, `LSDMix.exe.config` y desbloqueo automático de `Zone.Identifier`)*. Todos tus datos viven en `.\data\lsdmix_state.json`.

### Asistente inicial (4 pasos)
Al abrir LSDMix por primera vez, el asistente te guía en menos de 5 minutos:
- **Paso 1 — Modo, Migración y Cables virtuales (gratis y firmados por Microsoft):**
  - Si venís de una versión portable anterior, podés importar tu `lsdmix_state.json` (o un backup `.json`) en 1 clic.
  - Elegí entre **Modo Simple** (volumen por app, ChatMix e IA de mic con un solo cable) o **Modo Completo** (ecualizadores simultáneos por canal).
  - **[VB-CABLE](https://vb-audio.com/Cable/)** *(recomendado)*: esencial para enviar tu micrófono limpio con IA a Discord y juegos.
  - **[VB-Audio Hi-Fi Cable](https://vb-audio.com/Cable/index.htm)** *(opcional)*: sirve **solo para poder ecualizar** un canal de salida (por ejemplo *Juego* o *Aux*). Sin cables extra, el volumen independiente, mute, atajos y ChatMix funcionan igual en modo Directo.
  - Si ya tenés otros cables virtuales firmados (`VB-CABLE A/B`, `VoiceMeeter`) LSDMix los detecta automáticamente. Si tenés `Steam Streaming` instalado, el asistente te pregunta si querés aprovecharlo para sumar más buses con EQ simultáneo (avisando la compatibilidad con *Steam Remote Play*).
- **Paso 2 — Auriculares, Micrófono y canales con EQ:** elegís tus dispositivos físicos, qué canales llevan ecualizador independiente y LSDMix conecta los cables virtuales automáticamente.
- **Paso 3 — Motor IA:** elegís el motor según tu PC.
- **Paso 4 — Discord y Juegos:** seleccioná **`CABLE Output (VB-Audio Virtual Cable)`** como dispositivo de entrada (micrófono) en Discord y en tus juegos con chat de voz (o ponelo como micrófono predeterminado en Windows para que todos los juegos lo tomen solos).

### Cómo actualizar sin perder tu configuración

- **Si usás el Instalador (`Setup.exe`):** cuando salga una nueva versión el botón superior se ilumina; hacé clic en **Actualizar ahora (1 clic)** y LSDMix descarga, verifica el hash **SHA-256**, actualiza y se relanza conservando toda tu config en `%APPDATA%\LSDMix\`.
- **Si venís de Portable y querés pasarte al Instalador:** cerrá el portable viejo, guardá `data\lsdmix_state.json`, instalá `LSDMix_v1.2.0_Setup.exe` y en el **Paso 1 del Asistente** (o *Configuración → Restaurar backup*) elegí **Importar JSON** con ese archivo.
- **Si preferís seguir en Portable:** cerrá LSDMix desde la bandeja (clic derecho → **Salir**), conservá tu carpeta **`data\`**, reemplazá el resto de los archivos por los del nuevo `LSDMix_vX.X.X_Portable.zip` y abrí `LSDMix.exe`.

---

## Preguntas frecuentes (FAQ)

<details>
<summary><strong>¿Es seguro con anti-cheats (Riot Vanguard, Faceit, Easy Anti-Cheat)?</strong></summary>

**Sí, 100%.** LSDMix no instala ningún driver de kernel sin firmar ni hooks de teclado. Usa únicamente APIs estándar de usuario de Windows (`WASAPI` y `RegisterHotKey`) y cables virtuales firmados oficialmente con WHQL por Microsoft/VB-Audio.
</details>

<details>
<summary><strong>¿Cuánto consume en segundo plano mientras juego?</strong></summary>

Con la ventana cerrada (en la bandeja del sistema):
- **CPU en reposo (`v1.1.1`):** `~0%` en `LSDMix.exe` (tray/API) y `~0.1–0.2%` en `lsdmix-engine.exe` (telemetría pausada `0/s`, `0.6` ops/s de pipe).
- **WebView2 / Navegador:** `0` procesos (`0 MB` — la ventana corre en un subproceso efímero que se cierra por completo al cerrar la UI).
- **Flyout rápido:** abre por eventos en `~5 ms` con `0` wake-ups ocultos.
- **GPU / VRAM:** `0%` y `0 MB` con motores CPU (`RNNoise`, `DeepFilterNet 3`, `DPDFNet 48k`), o `~145–300 MB` VRAM si activás `NVIDIA RTX`.
</details>

<details>
<summary><strong>¿Qué pasa si cierro LSDMix, apago la PC o se corta la luz?</strong></summary>

- **Al salir normalmente** (clic derecho en bandeja → **Salir**) o **al apagar/reiniciar Windows**, LSDMix restaura automáticamente todas las apps y juegos (activos o ya cerrados) a tus auriculares predeterminados (incluyendo el rol *Comunicaciones*).
- **Ante un corte de luz o cierre forzado** (Administrador de tareas): si alguna app quedó apuntando a un cable virtual, simplemente volvé a abrir LSDMix o ejecutá **`Restaurar_Audio_Emergencia.bat`** (o `LSDMix.exe --restore-audio`) incluido en la carpeta para devolver todo el audio a tus auriculares en 1 clic.
</details>

<details>
<summary><strong>¿Necesito tener Steam instalado para usar LSDMix?</strong></summary>

**No.** LSDMix funciona perfecto sin Steam usando `VB-CABLE` + `VB-Audio Hi-Fi Cable`. Los dispositivos virtuales de Steam solo se ofrecen como opción voluntaria si ya los tenés instalados (o si querés activarlos vía *Steam Remote Play* para sumar más canales con EQ simultáneo).
</details>

<details>
<summary><strong>¿Qué pasa si enchufo mis auriculares inalámbricos por cable USB para cargarlos?</strong></summary>

En **Dispositivos → Cambio Automático (Auto-Fallback)** ponés el dispositivo **USB como `#1`** y el **Wireless como `#2`** (tanto en Salida como en Micrófono). Al enchufar el cable, LSDMix cambia automáticamente al modo USB en ~3 segundos, y al desenchufarlo vuelve solo al dongle Wireless.
</details>

<details>
<summary><strong>¿Envía datos o telemetría a internet?</strong></summary>

**Nunca.** Todo corre 100% local en `127.0.0.1` y toda tu configuración se guarda únicamente en `data/lsdmix_state.json` en tu propia PC. No hay cuentas, login ni telemetría. El buscador de actualizaciones es **manual por defecto** (0 conexiones en segundo plano); solo consulta el último release público en GitHub si vos tocás el botón o activás la opción de búsqueda automática.
</details>

---

## Compilar desde código fuente

Requisitos: **Windows 10/11**, **Python 3.11+** y **Rust** (`x86_64-pc-windows-gnu` o `msvc`).

```powershell
# 1. Compilar el motor nativo en Rust
cd engine
cargo build --release
cd ..

# 2. Crear entorno virtual e instalar dependencias Python
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt

# 3. Ejecutar tests unitarios
.\.venv\Scripts\python.exe -m unittest discover -s tests -v

# 4. Ejecutar en modo desarrollo
.\LSDMix.bat
```

### Generar artefactos de release (Portable + Instalador Inno Setup + SHA-256)
```powershell
.\build_release.ps1 -Version "1.2.0"
```
Genera en `dist\` los 3 archivos listos para subir juntos a **GitHub Releases**:
- `LSDMix_v1.2.0_Setup.exe` (instalador Inno Setup 6 por usuario, ~43 MB)
- `LSDMix_v1.2.0_Portable.zip` (paquete portable con `portable.flag`, ~48 MB)
- `SHA256SUMS.txt` (hashes SHA-256 usados por el actualizador en 1 clic)

*(Usá `-SkipInstaller` si compilás en una máquina sin Inno Setup 6.)*

---

## Créditos y licencias de terceros

- **DeepFilterNet 3** (`tract` / `df-tract`) — MIT / Apache-2.0
- **RNNoise** (`nnnoiseless`) — BSD-3-Clause
- **DPDFNet** — MIT
- **Silero VAD** — MIT
- **NVIDIA Maxine Audio Effects SDK** *(carga dinámica opcional si el usuario lo instala)*
- **VB-Audio Virtual Cable / Hi-Fi Cable** *(instalados por el usuario desde vb-audio.com)*

Distribuido bajo licencia **[MIT](LICENSE)**.

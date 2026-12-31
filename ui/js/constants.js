/* LSDMix UI Constants, Channel Metadata, Engine Catalog & SVG Icons */

export const CHANNEL_META = [
  { id: "master", label: "Maestro", accent: "#60a5fa", isMaster: true },
  { id: "game",   label: "Juego", accent: "#22c55e", chipBg: "#14532d", chipBorder: "#22c55e88" },
  { id: "chat",   label: "Chat",     accent: "#38bdf8", chipBg: "#0c4a6e", chipBorder: "#38bdf888" },
  { id: "media",  label: "Medios",   accent: "#f43f5e", chipBg: "#881337", chipBorder: "#f43f5e88" },
  { id: "aux",    label: "Aux",      accent: "#a855f7", chipBg: "#4c1d95", chipBorder: "#a855f788" },
  { id: "mic",    label: "Micrófono", accent: "#f59e0b", isMic: true },
];

export const CHANNEL_ICONS = {
  master: `<svg class="svg-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 18v-6a9 9 0 0 1 18 0v6"/><path d="M21 19a2 2 0 0 1-2 2h-1a2 2 0 0 1-2-2v-3a2 2 0 0 1 2-2h3zM3 19a2 2 0 0 0 2 2h1a2 2 0 0 0 2-2v-3a2 2 0 0 0-2-2H3z"/></svg>`,
  game: `<svg class="svg-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="6" y1="12" x2="10" y2="12"/><line x1="8" y1="10" x2="8" y2="14"/><line x1="15" y1="13" x2="15.01" y2="13"/><line x1="18" y1="11" x2="18.01" y2="11"/><rect x="2" y="6" width="20" height="12" rx="4"/></svg>`,
  chat: `<svg class="svg-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z"/></svg>`,
  media: `<svg class="svg-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><polygon points="10 8 16 12 10 16 10 8" fill="currentColor"/></svg>`,
  aux: `<svg class="svg-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/></svg>`,
  mic: `<svg class="svg-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 1a3 3 0 0 0-3 3v8a3 3 0 0 0 6 0V4a3 3 0 0 0-3-3z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><line x1="12" y1="19" x2="12" y2="23"/></svg>`,
};

export const ENGINE_ICONS = {
  rnnoise: `<svg class="svg-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M11 20A7 7 0 0 1 9.8 6.1C15.5 5 17 4.48 19 2c1 2 2 4.18 2 8 0 5.5-4.78 10-10 10z"/><path d="M2 21c0-3 1.85-5.36 5.08-6C9.5 14.52 12 13 13 12"/></svg>`,
  deepfilternet3: `<svg class="svg-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2L14.5 9.5L22 12L14.5 14.5L12 22L9.5 14.5L2 12L9.5 9.5L12 2Z"/></svg>`,
  dpdfnet: `<svg class="svg-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="4" width="16" height="16" rx="2"/><rect x="9" y="9" width="6" height="6"/><line x1="9" y1="1" x2="9" y2="4"/><line x1="15" y1="1" x2="15" y2="4"/><line x1="9" y1="20" x2="9" y2="23"/><line x1="15" y1="20" x2="15" y2="23"/><line x1="20" y1="9" x2="23" y2="9"/><line x1="20" y1="14" x2="23" y2="14"/><line x1="1" y1="9" x2="4" y2="9"/><line x1="1" y1="14" x2="4" y2="14"/></svg>`,
  nvidia_maxine: `<svg class="svg-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>`,
  none: `<svg class="svg-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><line x1="4.93" y1="4.93" x2="19.07" y2="19.07"/></svg>`,
  raw: `<svg class="svg-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="1" y1="1" x2="23" y2="23"/><path d="M9 9v3a3 3 0 0 0 5.12 2.12M15 9.34V4a3 3 0 0 0-5.94-.6"/><path d="M17 16.95A7 7 0 0 1 5 12v-2m14 0v2a7 7 0 0 1-.11 1.23"/><line x1="12" y1="19" x2="12" y2="23"/><line x1="8" y1="23" x2="16" y2="23"/></svg>`,
};

export const SVG_SPEC_CPU = `<svg class="svg-icon" style="width:12px;height:12px" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="4" y="4" width="16" height="16" rx="2"/><rect x="9" y="9" width="6" height="6"/></svg>`;
export const SVG_SPEC_GPU = `<svg class="svg-icon" style="width:12px;height:12px" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>`;
export const SVG_SPEC_LAT = `<svg class="svg-icon" style="width:12px;height:12px" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>`;

export const SVG_VOL_ON = `<svg class="svg-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/></svg>`;
export const SVG_VOL_MUTE = `<svg class="svg-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><line x1="23" y1="9" x2="17" y2="15"/><line x1="17" y1="9" x2="23" y2="15"/></svg>`;
export const SVG_SLIDERS = `<svg class="svg-icon" style="width:12px;height:12px" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="4" y1="21" x2="4" y2="14"/><line x1="4" y1="10" x2="4" y2="3"/><line x1="12" y1="21" x2="12" y2="12"/><line x1="12" y1="8" x2="12" y2="3"/><line x1="20" y1="21" x2="20" y2="16"/><line x1="20" y1="12" x2="20" y2="3"/><line x1="1" y1="14" x2="7" y2="14"/><line x1="9" y1="8" x2="15" y2="8"/><line x1="17" y1="16" x2="23" y2="16"/></svg>`;
export const SVG_HEADPHONES = `<svg class="svg-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 18v-6a9 9 0 0 1 18 0v6"/><path d="M21 19a2 2 0 0 1-2 2h-1a2 2 0 0 1-2-2v-3a2 2 0 0 1 2-2h3zM3 19a2 2 0 0 0 2 2h1a2 2 0 0 0 2-2v-3a2 2 0 0 0-2-2H3z"/></svg>`;
export const SVG_BYPASS = `<svg class="svg-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/></svg>`;

export const ENGINE_CATALOG = [
  {
    id: "rnnoise",
    name: "RNNoise",
    tier: "PC Modesta",
    shortSub: "Gasto casi nulo · Quita soplido",
    title: "RNNoise — Ultra-Liviano",
    cpu: "CPU < 0.5%",
    vram: "VRAM 0 MB",
    latency: "~10 ms",
    desc: "Ideal para notebooks o CPUs viejos. Elimina soplido y ventiladores sin afectar FPS.",
  },
  {
    id: "deepfilternet3",
    name: "DeepFilterNet 3",
    tier: "Recomendado",
    shortSub: "Equilibrio natural · Sin usar GPU",
    title: "DeepFilterNet 3 — Equilibrado",
    cpu: "CPU ~1.5%",
    vram: "VRAM 0 MB",
    latency: "~25 ms",
    desc: "Limpia teclado, clics y fondo conservando el tono natural de tu voz sin tocar la placa de video.",
  },
  {
    id: "dpdfnet",
    name: "DPDFNet 48k",
    tier: "Alta Limpieza CPU",
    shortSub: "Agresivo contra teclado y fondo",
    title: "DPDFNet 48 kHz HD — Máxima Limpieza CPU",
    cpu: "CPU ~6%",
    vram: "VRAM 0 MB",
    latency: "~45 ms",
    desc: "Red neuronal de doble pasada para ambientes ruidosos (teclado fuerte, TV, voces lejanas) dejando la GPU libre.",
  },
  {
    id: "nvidia_maxine",
    name: "NVIDIA RTX",
    tier: "Tensor Cores RTX",
    shortSub: "Corre en GPU + Anti-Eco / Studio",
    title: "NVIDIA Maxine RTX — Modo Estudio",
    cpu: "CPU ~1%",
    vram: "VRAM ~150 MB",
    latency: "~15 ms",
    desc: "Motor nativo de NVIDIA Broadcast sin app pesada. Incluye Anti-Eco y Studio Voice; al cambiar de motor libera la VRAM al instante.",
  },
  {
    id: "none",
    name: "Sin IA",
    tier: "Solo EQ + Gate",
    shortSub: "Sin IA · Mantiene EQ y Noise Gate",
    title: "Cancelación por IA Desactivada",
    cpu: "CPU 0%",
    vram: "VRAM 0 MB",
    latency: "0 ms",
    desc: "Desactiva solo el modelo de IA pero mantiene activos el Ecualizador de 10 bandas, Noise Gate, Silero VAD y Boost. Ideal para cuartos silenciosos.",
  },
  {
    id: "raw",
    name: "Crudo",
    tier: "Sin filtros",
    shortSub: "Micrófono puro sin IA, EQ ni Gate",
    title: "Micrófono Crudo — Sin Procesamiento",
    cpu: "CPU 0%",
    vram: "VRAM 0 MB",
    latency: "0 ms",
    desc: "Desactiva por completo la cadena DSP (IA, Noise Gate, Silero VAD, Boost, Nivelador y Ecualizador de Voz). Tu micrófono se escucha tal cual entra a Windows y libera toda la RAM/VRAM.",
  },
];

export const ENGINE_SHORT_LABEL = {
  none: "IA OFF",
  raw: "Crudo",
  rnnoise: "RNNoise",
  deepfilternet3: "DeepFilterNet 3",
  dpdfnet: "DPDFNet 48k",
  nvidia_maxine: "NVIDIA RTX",
  bypass: "Bypass Crudo",
};

export const FRIENDLY_APP_NAMES = {
  "league of legends.exe": "League of Legends",
  "leagueclientuxrender.exe": "LoL Client",
  "leagueclientux.exe": "LoL Client",
  "riotclientservices.exe": "Riot Client",
  "riotclientuxrender.exe": "Riot Client",
  "valorant-win64-shipping.exe": "Valorant",
  "cs2.exe": "Counter-Strike 2",
  "discord.exe": "Discord",
  "spotifast.exe": "Spotifast",
  "spotify.exe": "Spotify",
  "soloist.exe": "Soloist",
  "zen.exe": "Zen Browser",
  "chrome.exe": "Google Chrome",
  "msedge.exe": "Microsoft Edge",
  "firefox.exe": "Firefox",
  "brave.exe": "Brave",
  "opera.exe": "Opera",
  "obs64.exe": "OBS Studio",
  "steam.exe": "Steam",
  "steamwebhelper.exe": "Steam",
  "vlc.exe": "VLC",
  "wallpaper64.exe": "Wallpaper Engine",
};

export const VIRTUAL_KEYWORDS = [
  "steam streaming",
  "vb-audio",
  "cable input",
  "cable output",
  "hi-fi cable",
  "voicemeeter",
  "sonar",
];

export const THEME_CATALOG = [
  {
    id: "obsidian",
    name: "Obsidian",
    sub: "Oscuro moderno",
    swatches: ["#090b10", "#121620", "#38bdf8"],
  },
  {
    id: "amoled",
    name: "AMOLED",
    sub: "Negro puro",
    swatches: ["#000000", "#0b0d12", "#22c55e"],
  },
  {
    id: "nord",
    name: "Nord",
    sub: "Ártico clásico",
    swatches: ["#242933", "#2e3440", "#88c0d0"],
  },
  {
    id: "espresso",
    name: "Espresso",
    sub: "Cálido Spotifast",
    swatches: ["#2f2118", "#452b1c", "#c4621d"],
  },
  {
    id: "light",
    name: "Claro",
    sub: "Modo día limpio",
    swatches: ["#f3f5f9", "#ffffff", "#2563eb"],
  },
];

export const HOTKEY_GROUPS = [
  {
    title: "Maestro",
    dotClass: "c-master",
    items: [
      { id: "master_vol_up", label: "Subir volumen" },
      { id: "master_vol_down", label: "Bajar volumen" },
      { id: "master_mute", label: "Silenciar" },
    ],
  },
  {
    title: "Juego",
    dotClass: "c-game",
    items: [
      { id: "game_vol_up", label: "Subir volumen" },
      { id: "game_vol_down", label: "Bajar volumen" },
      { id: "game_mute", label: "Silenciar" },
    ],
  },
  {
    title: "Chat",
    dotClass: "c-chat",
    items: [
      { id: "chat_vol_up", label: "Subir volumen" },
      { id: "chat_vol_down", label: "Bajar volumen" },
      { id: "chat_mute", label: "Silenciar" },
    ],
  },
  {
    title: "Medios",
    dotClass: "c-media",
    items: [
      { id: "media_vol_up", label: "Subir volumen" },
      { id: "media_vol_down", label: "Bajar volumen" },
      { id: "media_mute", label: "Silenciar" },
    ],
  },
  {
    title: "Aux (Música)",
    dotClass: "c-aux",
    items: [
      { id: "aux_vol_up", label: "Subir volumen" },
      { id: "aux_vol_down", label: "Bajar volumen" },
      { id: "aux_mute", label: "Silenciar" },
    ],
  },
  {
    title: "Micrófono",
    dotClass: "c-mic",
    items: [
      { id: "mic_vol_up", label: "Subir volumen" },
      { id: "mic_vol_down", label: "Bajar volumen" },
      { id: "mic_mute", label: "Silenciar mic" },
      { id: "mic_toggle_raw", label: "Alternar Mic Crudo / IA" },
    ],
  },
  {
    title: "ChatMix y Perfiles",
    dotClass: "c-chat",
    items: [
      { id: "chatmix_game", label: "ChatMix → Juego" },
      { id: "chatmix_chat", label: "ChatMix → Chat" },
      { id: "chatmix_center", label: "Centrar ChatMix (50/50)" },
      { id: "preset_game_cycle", label: "Siguiente EQ favorito (Juego)" },
      { id: "preset_mic_profile_cycle", label: "Siguiente perfil de Micrófono" },
    ],
  },
];

// Constantes visuales, colores y utilidades armónicas de BeatWave Pro

export const NV2_COLORS = [
    { id: 1, name: "Kick / Intro", color: "#ef4444", text: "text-red-400", border: "border-red-500/50", bg: "bg-red-500/10", time: "00:00.215" },
    { id: 2, name: "Hi-Hats In", color: "#f97316", text: "text-orange-400", border: "border-orange-500/50", bg: "bg-orange-500/10", time: "00:15.110" },
    { id: 3, name: "Bassline", color: "#eab308", text: "text-yellow-400", border: "border-yellow-500/50", bg: "bg-yellow-500/10", time: "00:30.005" },
    { id: 4, name: "Main Break", color: "#22c55e", text: "text-green-400", border: "border-green-500/50", bg: "bg-green-500/10", time: "01:00.120" },
    { id: 5, name: "Drop 1 (Climax)", color: "#06b6d4", text: "text-cyan-400", border: "border-cyan-500/50", bg: "bg-cyan-500/10", time: "01:30.240" },
    { id: 6, name: "Mid Break", color: "#22d3ee", text: "text-cyan-400", border: "border-blue-500/50", bg: "bg-blue-500/10", time: "02:30.400" },
    { id: 7, name: "Drop 2 (Re-Kick)", color: "#a855f7", text: "text-purple-400", border: "border-purple-500/50", bg: "bg-purple-500/10", time: "03:00.510" },
    { id: 8, name: "Outro Mix Point", color: "#ec4899", text: "text-pink-400", border: "border-pink-500/50", bg: "bg-pink-500/10", time: "04:15.000" }
];


export const DEFAULT_VINYL_SVG = "data:image/svg+xml;utf8," + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="160" height="160" viewBox="0 0 160 160"><rect width="160" height="160" rx="12" fill="#0d0d14"/><circle cx="80" cy="80" r="58" fill="#14141f" stroke="#27273a" stroke-width="2"/><circle cx="80" cy="80" r="44" fill="none" stroke="#06b6d4" stroke-width="1.5" stroke-dasharray="6 4" opacity="0.7"/><circle cx="80" cy="80" r="30" fill="none" stroke="#22d3ee" stroke-width="1.5" opacity="0.5"/><circle cx="80" cy="80" r="14" fill="#06b6d4"/><circle cx="80" cy="80" r="5" fill="#09090b"/></svg>');


export function getValidCover(c) {
    if (!c || typeof c !== 'string') return DEFAULT_VINYL_SVG;
    if (c.startsWith("data:") || c.startsWith("http://") || c.startsWith("https://") || c.startsWith("/")) return c;
    return "https://i.scdn.co/image/" + c;
}

export const CAMELOT_TO_MUSICAL = {
    "1A": "G#m", "1B": "B",
    "2A": "D#m", "2B": "F#",
    "3A": "A#m", "3B": "C#",
    "4A": "Fm",  "4B": "G#",
    "5A": "Cm",  "5B": "D#",
    "6A": "Gm",  "6B": "A#",
    "7A": "Dm",  "7B": "F",
    "8A": "Am",  "8B": "C",
    "9A": "Em",  "9B": "G",
    "10A": "Bm", "10B": "D",
    "11A": "F#m","11B": "A",
    "12A": "C#m","12B": "E"
};

export const MAP_CAMELOT_COLORS = {
    "1A": "#00e5ff", "1B": "#00b4d8",
    "2A": "#00a6fb", "2B": "#0077b6",
    "3A": "#22d3ee", "3B": "#1d4ed8",
    "4A": "#8b5cf6", "4B": "#7c3aed",
    "5A": "#d946ef", "5B": "#c026d3",
    "6A": "#ef4444", "6B": "#dc2626",
    "7A": "#f97316", "7B": "#ea580c",
    "8A": "#f59e0b", "8B": "#d97706",
    "9A": "#eab308", "9B": "#ca8a04",
    "10A": "#84cc16", "10B": "#65a30d",
    "11A": "#10b981", "11B": "#059669",
    "12A": "#14b8a6", "12B": "#0d9488"
};

export function getHarmonicKeyDisplay(k) {
    if (!k || k === '--') return '--';
    const clean = String(k).trim().toUpperCase();
    const mus = CAMELOT_TO_MUSICAL[clean];
    return mus ? `${clean} (${mus})` : clean;
}

// Configuración y Categorías de Columnas Visibles para Record Pool
export const DEFAULT_POOL_COLUMNS = {
    select: true,
    play: true,
    title: true,
    match_score: true,
    artist: true,
    genre: true,
    subgenre: true,
    origin: true,
    pre_quality_tier: true,
    format: true,
    sample_rate_khz: true,
    bitrate_kbps: true,
    calidad: true,
    cutoff_khz: true,
    duration: true,
    bpm: true,
    key: true,
    energy: true,
    danceability: true,
    intensity: true,
    valence: true,
    status: true
};

export const POOL_COLUMN_CATEGORIES = [
    {
        id: 'identity',
        name: 'Identificación & Catálogo',
        icon: '🎵',
        color: 'text-djcyan-400',
        columns: [
            { key: 'select', label: 'Selector (#)', desc: 'Casilla para selección de descargas por lote' },
            { key: 'play', label: 'Play / Previa', desc: 'Botón de reproducción instantánea' },
            { key: 'title', label: 'Título / Álbum', desc: 'Nombre del track, portada y álbum' },
            { key: 'artist', label: 'Artista', desc: 'Intérprete o productor principal' },
            { key: 'origin', label: 'Origen', desc: 'Fuente de procedencia (Búsqueda, Reemplazo HD, etc.)' }
        ]
    },
    {
        id: 'fidelity',
        name: 'Fidelidad & Pre-Auditoría',
        icon: '💎',
        color: 'text-amber-400',
        columns: [
            { key: 'match_score', label: 'Match Acústico (%)', desc: 'Fidelidad de coincidencia respecto a la búsqueda' },
            { key: 'pre_quality_tier', label: 'Nivel Fidelidad', desc: 'Tier FLAC / MP3 / Transcode detectado' },
            { key: 'format', label: 'Formato Contenedor', desc: 'Extensión y códec de audio' },
            { key: 'sample_rate_khz', label: 'Muestreo (kHz)', desc: 'Frecuencia de muestreo (44.1, 48, 96 kHz)' },
            { key: 'bitrate_kbps', label: 'Bitrate (kbps)', desc: 'Tasa de bits por segundo' },
            { key: 'calidad', label: 'Calidad Serato (%)', desc: 'Puntuación global de calidad' },
            { key: 'cutoff_khz', label: 'Corte Nyquist (kHz)', desc: 'Frecuencia de corte espectral observada' }
        ]
    },
    {
        id: 'dj_metrics',
        name: 'Métricas DJ & Armonía',
        icon: '⚡',
        color: 'text-emerald-400',
        columns: [
            { key: 'duration', label: 'Duración', desc: 'Tiempo total de reproducción' },
            { key: 'bpm', label: 'BPM', desc: 'Tempo cuantizado' },
            { key: 'key', label: 'Tonalidad Camelot', desc: 'Clave armónica para mezcla' },
            { key: 'energy', label: 'Energía (%)', desc: 'Intensidad sonora percibida' },
            { key: 'danceability', label: 'Bailabilidad (%)', desc: 'Fuerza del pulso rítmico' },
            { key: 'intensity', label: 'Intensidad', desc: 'Nivel dinámico en vivo' },
            { key: 'valence', label: 'Positividad (Valence)', desc: 'Carácter emocional del track' },
            { key: 'genre', label: 'Género Raíz', desc: 'Categoría musical principal' },
            { key: 'subgenre', label: 'Subgénero Estilo', desc: 'Estilo específico de pista' },
            { key: 'status', label: 'Estado / Descarga', desc: 'Progreso y botón de acción individual' }
        ]
    }
];

/**
 * Resuelve la colección objetivo a partir de `targetId`, `activeId` o la primera disponible.
 */
export function resolveLibrary(libraries = [], activeId = null, targetId = null) {
    if (!Array.isArray(libraries) || libraries.length === 0) return null;
    if (targetId !== null && targetId !== undefined && targetId !== '') {
        const byTarget = libraries.find((l) => l && String(l.id) === String(targetId));
        if (byTarget) return byTarget;
    }
    if (activeId !== null && activeId !== undefined && activeId !== '') {
        const byActive = libraries.find((l) => l && String(l.id) === String(activeId));
        if (byActive) return byActive;
    }
    return libraries[0] || null;
}

/**
 * Extrae y deduplica todas las pistas de una colección (`lib`),
 * recorriendo tanto `lib.tracks` (raíz) como el árbol recursivo de `lib.folders`.
 */
export function extractLibraryTracks(lib) {
    if (!lib || typeof lib !== 'object') return [];
    const colTracks = [];
    const seenKeys = new Set();

    const pushTrack = (tr) => {
        if (!tr || typeof tr !== 'object') return;
        // Ignorar referencias compactadas sin hidratar ({ __ref }) si carecen de datos reales
        if (tr.__ref && !tr.path && !tr.file_path && !tr.filepath && !tr.f) return;
        const rawKey = tr.path || tr.file_path || tr.filepath || tr.f || tr.id;
        if (rawKey === undefined || rawKey === null || rawKey === '') return;
        const key = String(rawKey);
        if (seenKeys.has(key)) return;
        seenKeys.add(key);
        colTracks.push(tr);
    };

    if (Array.isArray(lib.tracks)) {
        lib.tracks.forEach(pushTrack);
    }

    const walkFolders = (folders) => {
        if (!Array.isArray(folders)) return;
        for (const f of folders) {
            if (!f || typeof f !== 'object') continue;
            if (Array.isArray(f.tracks)) f.tracks.forEach(pushTrack);
            if (Array.isArray(f.subfolders)) walkFolders(f.subfolders);
            if (Array.isArray(f.children)) walkFolders(f.children);
        }
    };
    walkFolders(lib.folders);

    return colTracks;
}

/**
 * Devuelve el número total de pistas únicas contenidas en una colección (`lib`).
 */
export function countLibraryTracks(lib) {
    return extractLibraryTracks(lib).length;
}

export const GENRE_BASELINE_BPM = {
    "reggaeton": 95.0,
    "urbano": 96.0,
    "hip hop": 92.0,
    "r&b": 90.0,
    "downtempo": 100.0,
    "flamenco": 100.0,
    "disco": 120.0,
    "afro house": 122.0,
    "deep house": 122.0,
    "house": 124.0,
    "tech house": 126.0,
    "melodic techno": 126.0,
    "hard techno": 145.0,
    "schranz": 146.0,
    "hard dance": 150.0,
    "techno": 132.0,
    "trance": 138.0,
    "drum & bass": 174.0,
    "dnb": 174.0,
    "pop": 118.0,
    "rock": 120.0
};

function _baselineBpmForGenre(genre = '', subgenre = '') {
    for (const raw of [subgenre, genre]) {
        const g = String(raw || '').trim().toLowerCase();
        if (!g) continue;
        for (const [k, v] of Object.entries(GENRE_BASELINE_BPM)) {
            if (g.includes(k)) return v;
        }
    }
    return 126.0;
}

/**
 * Clasifica una pista en uno de los 4 estados de sesión DJ combinando energía,
 * bailabilidad, modo Camelot (A menor vs B mayor) y desviación de BPM respecto al género.
 */
export function classifyDjSetPhase(t) {
    const rawEnergyVal = t?.e ?? t?.energy;
    const rawDanceVal = t?.dance ?? t?.danceability;
    const rawBpmVal = parseFloat(t?.bpm || t?.b);
    const hasNumericProfile = rawEnergyVal !== undefined && rawEnergyVal !== null && rawEnergyVal !== '' && !Number.isNaN(parseFloat(rawEnergyVal));

    if (!hasNumericProfile) {
        const combined = `${String(t?.fase_badge || '').toUpperCase()} ${String(t?.fase_dj || '').toUpperCase()}`;
        if (combined.includes('CIERRE') || combined.includes('FINAL') || combined.includes('ANTHEM')) return '04 · Cierre (Final)';
        if (combined.includes('CAÑA') || combined.includes('CANA') || combined.includes('PEAK') || combined.includes('CLÍMAX') || combined.includes('CLIMAX')) return '03 · Peak Time (Clímax)';
        if (combined.includes('BUILD') || combined.includes('MEDIO') || combined.includes('SUBIDA') || combined.includes('TRANSIC')) return '02 · Build-Up (Subida)';
        if (combined.includes('WARM') || combined.includes('INICIO') || combined.includes('APERTURA') || combined.includes('CALMA') || combined.includes('SUNSET') || combined.includes('AFTER')) return '01 · Warm-Up (Inicio)';
    }

    const rE = parseFloat(rawEnergyVal ?? 75);
    const energy = Number.isFinite(rE) ? (rE > 0 && rE <= 1 ? rE * 100 : rE) : 75;
    const rD = parseFloat(rawDanceVal ?? 75);
    const dance = Number.isFinite(rD) ? (rD > 0 && rD <= 1 ? rD * 100 : rD) : 75;
    const bpm = (Number.isFinite(rawBpmVal) && rawBpmVal > 0) ? rawBpmVal : 126.0;
    const key = String(t?.key || t?.k || '8A').toUpperCase().trim();
    const isMajor = key.endsWith('B');

    const baseBpm = _baselineBpmForGenre(t?.genre || '', t?.subgenre || '');
    const tempoMod = Math.max(-4.0, Math.min(5.0, (bpm - baseBpm) * 0.45));
    const danceMod = dance >= 82 ? 2.0 : (dance < 50 ? -2.0 : 0.0);
    const effectiveEnergy = energy + tempoMod + danceMod;
    const contextHint = `${t?.genre || ''} ${t?.subgenre || ''} ${t?.path || ''}`.toLowerCase();

    if (energy <= 45 && dance <= 60) {
        return '01 · Warm-Up (Inicio)';
    }
    if (isMajor && (energy >= 72 || (effectiveEnergy >= 70 && dance >= 68))) {
        return '04 · Cierre (Final)';
    }
    if (
        isMajor && energy >= 56 && energy < 72 && dance <= 72
        && /(melodic|progressive|euphoric|trance|anthem|sunset|vocal|closing)/.test(contextHint)
    ) {
        return '04 · Cierre (Final)';
    }
    if (energy >= 82 || (effectiveEnergy >= 84 && energy >= 78)) {
        return '03 · Peak Time (Clímax)';
    }
    if (energy >= 62 || (effectiveEnergy >= 64 && dance >= 68)) {
        return '02 · Build-Up (Subida)';
    }
    return '01 · Warm-Up (Inicio)';
}




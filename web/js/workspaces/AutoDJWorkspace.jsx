import { ShellIcons as Icons } from '../shell/icons.jsx';
import { NV2_COLORS, DEFAULT_VINYL_SVG, getValidCover, getHarmonicKeyDisplay, countLibraryTracks } from '../data/constants.js';
import { CamelotKeyBadge } from '../shell/workspace-ui.jsx';
import { AutoDjAudioEngine } from '../services/autoDjAudioEngine.js';
import { InlineCopyButton, TrackCopyButtons } from '../shared/TrackCopyButtons.jsx';

const { useState, useEffect, useMemo, useRef, useCallback } = React;

function formatTimeSec(sec) {
    if (sec === null || sec === undefined || !Number.isFinite(sec) || sec < 0) return '0:00';
    const whole = Math.floor(sec);
    const h = Math.floor(whole / 3600);
    const m = Math.floor((whole % 3600) / 60);
    const s = whole % 60;
    if (h > 0) return `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
    return `${m}:${String(s).padStart(2, '0')}`;
}

function getRecordPath(rec) {
    if (!rec || typeof rec !== 'object') return '';
    for (const k of ['path', 'file_path', 'f', 'filename']) {
        const v = rec[k];
        if (typeof v === 'string' && v.trim() && v.trim() !== '--') return v.trim();
    }
    return '';
}

function parseRecordDurationSec(rec) {
    if (!rec || typeof rec !== 'object') return 0;
    const raw = rec.duration_sec !== undefined && rec.duration_sec !== null ? rec.duration_sec : rec.duration;
    if (raw === null || raw === undefined || raw === '' || raw === '--') return 0;
    if (typeof raw === 'number') return Number.isFinite(raw) && raw > 0 && raw <= 36000 ? raw : 0;
    const m = String(raw).trim().match(/^(?:(\d+):)?(\d{1,2}):(\d{2})$/);
    if (!m) return 0;
    const h = m[1] !== undefined ? parseInt(m[1], 10) : 0;
    const min = parseInt(m[2], 10);
    const sec = parseInt(m[3], 10);
    if (sec >= 60 || (m[1] !== undefined && min >= 60)) return 0;
    const total = h * 3600 + min * 60 + sec;
    return total > 0 && total <= 36000 ? total : 0;
}

function getRecordTitle(rec) {
    if (!rec) return 'Sin título';
    for (const k of ['title', 't', 'name']) {
        const v = rec[k];
        if (typeof v === 'string' && v.trim() && v.trim() !== '--') return v.trim();
    }
    const p = getRecordPath(rec);
    if (!p) return 'Sin título';
    const base = p.split(/[\\/]/).pop() || p;
    return base.replace(/\.[^.]+$/, '').trim() || 'Sin título';
}

function getRecordArtist(rec) {
    if (!rec) return '';
    for (const k of ['artist', 'a']) {
        const v = rec[k];
        if (typeof v === 'string' && v.trim() && v.trim() !== '--') return v.trim();
    }
    return '';
}

function getRecordBpm(rec) {
    if (!rec) return null;
    for (const k of ['bpm', 'b']) {
        const v = rec[k];
        if (v === null || v === undefined || v === '' || v === '--') continue;
        const n = parseFloat(String(v).replace(',', '.'));
        if (Number.isFinite(n) && n > 40 && n <= 240) return Math.round(n * 100) / 100;
    }
    return null;
}

function getRecordKey(rec) {
    if (!rec) return null;
    for (const k of ['initialkey', 'camelot', 'key', 'k']) {
        const v = rec[k];
        if (typeof v === 'string') {
            const clean = v.trim().toUpperCase();
            if (/^(?:[1-9]|1[0-2])[AB]$/.test(clean)) return clean;
        }
    }
    return null;
}

function getRecordPct(rec, keys) {
    if (!rec || typeof rec !== 'object') return null;
    for (const k of keys) {
        const raw = rec[k];
        if (raw === null || raw === undefined || raw === '' || raw === '--') continue;
        let n = parseFloat(String(raw).replace(',', '.'));
        if (!Number.isFinite(n) || n < 0) continue;
        if (n > 0 && n <= 1) n *= 100;
        if (n <= 100) return Math.round(n);
    }
    return null;
}

function resolveCoverUrl(item) {
    if (!item) return DEFAULT_VINYL_SVG;
    if (item.has_cover === false && !item.cover) return DEFAULT_VINYL_SVG;
    const direct = item.cover || (item.path ? `/cover?path=${encodeURIComponent(item.path)}` : (item.f ? `/cover?path=${encodeURIComponent(item.f)}` : null));
    return getValidCover(direct);
}

const CAMELOT_PALETTE = {
    '1A': '#4ade80', '2A': '#2dd4bf', '3A': '#22d3ee', '4A': '#38bdf8',
    '5A': '#60a5fa', '6A': '#818cf8', '7A': '#a78bfa', '8A': '#c084fc',
    '9A': '#e879f9', '10A': '#f472b6', '11A': '#fb7185', '12A': '#34d399',
    '1B': '#86efac', '2B': '#67e8f9', '3B': '#7dd3fc', '4B': '#93c5fd',
    '5B': '#a5b4fc', '6B': '#c4b5fd', '7B': '#ddd6fe', '8B': '#f0abfc',
    '9B': '#f43f5e', '10B': '#fb923c', '11B': '#facc15', '12B': '#a3e635',
};

const IGNORED_GENRE_TOKENS = new Set(['', '--', 'desconocido', 'unknown', 'sin genero', 'sin género', 'n/a', 'n/d']);

function normalizeGenreText(val) {
    if (!val || typeof val !== 'string') return '';
    const norm = val.normalize('NFKD').replace(/[\u0300-\u036f]/g, '').trim().toLowerCase().replace(/\s+/g, ' ');
    return IGNORED_GENRE_TOKENS.has(norm) ? '' : norm;
}

function getRecordGenreTag(rec, keys) {
    if (!rec || typeof rec !== 'object') return '';
    for (const k of keys) {
        const v = rec[k];
        if (typeof v === 'string' && normalizeGenreText(v)) {
            return v.trim();
        }
    }
    return '';
}

function computeClientHarmonicScore(keyA, keyB) {
    if (!keyA || !keyB) return null;
    const mA = String(keyA).trim().toUpperCase().match(/^(\d{1,2})([AB])$/);
    const mB = String(keyB).trim().toUpperCase().match(/^(\d{1,2})([AB])$/);
    if (!mA || !mB) return null;
    const numA = parseInt(mA[1], 10);
    const letA = mA[2];
    const numB = parseInt(mB[1], 10);
    const letB = mB[2];
    if (numA < 1 || numA > 12 || numB < 1 || numB > 12) return null;
    if (numA === numB && letA === letB) return 1.0;
    const diff = Math.min(Math.abs(numA - numB), 12 - Math.abs(numA - numB));
    if (diff === 1 && letA === letB) return 0.92;
    if (diff === 0 && letA !== letB) return 0.88;
    if (diff === 2 && letA === letB) return 0.72;
    return Math.round(Math.max(0.2, 0.55 - diff * 0.08) * 100) / 100;
}

const MIX_MODE_OPTIONS = [
    { value: 'club', label: 'Club Pro', detail: '2–3m · Cues estructurales' },
    { value: 'quick', label: 'Quick Mix', detail: '1–1.5m · Drop & Corte rápido' },
    { value: 'extended', label: 'Extended', detail: 'Completa · Intro/Outro clásico' },
];

const clampVal = (v, min, max) => Math.max(min, Math.min(max, v));

function encodeFilterSlider(filterType, filterFreq) {
    if (!filterType || filterType === 'none') return 0;
    const freq = Number(filterFreq);
    if (!Number.isFinite(freq)) return 0;
    if (filterType === 'highpass') {
        if (freq <= 25) return 0;
        const pct = (Math.log(Math.max(22, freq) / 22) / Math.log(2400 / 22)) * 100;
        return Math.round(clampVal(pct, 1, 100));
    }
    if (filterType === 'lowpass') {
        if (freq >= 17500) return 0;
        const pct = (Math.log(18000 / clampVal(freq, 200, 18000)) / Math.log(18000 / 220)) * 100;
        return -Math.round(clampVal(pct, 1, 100));
    }
    return 0;
}

function decodeFilterSlider(sliderVal) {
    const n = Number(sliderVal) || 0;
    if (Math.abs(n) <= 4) return { type: 'none', freq: 20000 };
    if (n > 0) {
        return {
            type: 'highpass',
            freq: Math.round(22 * Math.pow(2400 / 22, clampVal(n, 1, 100) / 100)),
        };
    }
    return {
        type: 'lowpass',
        freq: Math.round(18000 / Math.pow(18000 / 220, clampVal(Math.abs(n), 1, 100) / 100)),
    };
}

function formatFilterBadge(filterType, filterFreq) {
    if (!filterType || filterType === 'none') return 'BYPASS';
    const f = Math.round(Number(filterFreq) || 0);
    const label = f >= 1000 ? `${(f / 1000).toFixed(1)}kHz` : `${f}Hz`;
    return filterType === 'highpass' ? `HPF ${label}` : `LPF ${label}`;
}

function recomputeOrderedTracks(list, lockedUntilIndex) {
    const round3 = (n) => Math.round(n * 1000) / 1000;
    return list.map((track, idx) => {
        const nextTrack = idx < list.length - 1 ? list[idx + 1] : null;
        const harmonic = nextTrack ? computeClientHarmonicScore(track.camelot, nextTrack.camelot) : null;

        if (idx <= lockedUntilIndex) {
            return {
                ...track,
                position: idx + 1,
                harmonic_to_next: harmonic,
            };
        }

        const cueIn = idx === 0
            ? (track.cue_in_sec > 0 && track.cue_in_sec < (track.duration_sec || 0) * 0.4 ? track.cue_in_sec : 0.0)
            : round3(
                track.cue_in_sec > 0
                    ? track.cue_in_sec
                    : Math.min(track.phrase_duration_sec || 16, (track.duration_sec || 0) * 0.15)
            );
        const barSec = (track.beat_duration_sec || 0.5) * (track.beats_per_bar || 4);
        const cueOut = Math.max(cueIn + barSec, track.cue_out_sec || track.duration_sec || 0);
        const transStart = Math.max(cueIn + barSec, Math.min(cueOut, track.transition_start_sec || cueOut));
        const srcBeat = track.source_beat_sec || track.beat_duration_sec || 0.63;
        const nextEqSwap = track.eq_low_swap_sec !== null && track.eq_low_swap_sec !== undefined
            ? (track.reggaeton_edition ? round3(Math.max(transStart, cueOut - 4 * srcBeat)) : track.eq_low_swap_sec)
            : null;

        return {
            ...track,
            position: idx + 1,
            cue_in_sec: round3(cueIn),
            cue_out_sec: round3(cueOut),
            transition_start_sec: round3(transStart),
            eq_low_swap_sec: nextEqSwap,
            harmonic_to_next: harmonic,
        };
    });
}

function flattenFolderTree(folders, prefix = '') {
    const out = [];
    if (!Array.isArray(folders)) return out;
    for (const f of folders) {
        if (!f || typeof f !== 'object') continue;
        const label = prefix ? `${prefix} / ${f.name || 'Carpeta'}` : (f.name || 'Carpeta');
        out.push({ id: f.id, label, tracks: Array.isArray(f.tracks) ? f.tracks : [] });
        if (Array.isArray(f.subfolders) && f.subfolders.length > 0) {
            out.push(...flattenFolderTree(f.subfolders, label));
        }
        if (Array.isArray(f.children) && f.children.length > 0) {
            out.push(...flattenFolderTree(f.children, label));
        }
    }
    return out;
}

function collectLibraryRecords(lib, folderId) {
    if (!lib) return [];
    if (folderId && folderId !== '__ALL__') {
        const flat = flattenFolderTree(lib.folders || []);
        const found = flat.find((f) => f.id === folderId);
        return found ? found.tracks : [];
    }
    const combined = [...(lib.tracks || [])];
    for (const f of flattenFolderTree(lib.folders || [])) {
        combined.push(...f.tracks);
    }
    return combined;
}

function dedupeRecordsByPath(records) {
    const seen = new Set();
    const unique = [];
    let invalidCount = 0;
    for (const rec of records || []) {
        const path = getRecordPath(rec);
        if (!path) {
            invalidCount += 1;
            continue;
        }
        if (seen.has(path)) continue;
        seen.add(path);
        const dur = parseRecordDurationSec(rec);
        const valid = dur > 0;
        if (!valid) invalidCount += 1;
        const energy = getRecordPct(rec, ['e', 'energy', 'energy_pct']);
        const danceability = getRecordPct(rec, ['dance', 'danceability', 'dance_pct']);
        const camelot = getRecordKey(rec);
        let intensity = getRecordPct(rec, ['arousal', 'intensity', 'groove']);
        if (intensity === null && energy !== null) {
            const dRef = danceability !== null ? danceability : energy;
            intensity = Math.min(100, Math.round(energy * 0.7 + dRef * 0.3));
        }
        let valence = getRecordPct(rec, ['valence', 'positivity']);
        if (valence === null && energy !== null) {
            valence = camelot && camelot.endsWith('B') ? 65 : 45;
        }
        unique.push({
            raw: rec,
            path,
            title: getRecordTitle(rec),
            artist: getRecordArtist(rec),
            bpm: getRecordBpm(rec),
            camelot,
            genre: getRecordGenreTag(rec, ['genre', 'g']),
            subgenre: getRecordGenreTag(rec, ['subgenre', 'sg']),
            energy,
            danceability,
            intensity,
            valence,
            cover: resolveCoverUrl(rec),
            durationSec: dur,
            valid,
        });
    }
    return { items: unique, invalidCount };
}

function harmonicBadgeStyle(score) {
    if (score === null || score === undefined) {
        return { text: 'N/D', cls: 'bg-zinc-900 text-zinc-400 border-zinc-700' };
    }
    if (score >= 0.95) {
        return { text: `${Math.round(score * 100)}% Exacta`, cls: 'bg-emerald-950/90 text-emerald-300 border-emerald-600/70' };
    }
    if (score >= 0.85) {
        return { text: `${Math.round(score * 100)}% Armónica`, cls: 'bg-cyan-950/90 text-cyan-300 border-cyan-600/70' };
    }
    if (score >= 0.65) {
        return { text: `${Math.round(score * 100)}% Neutro`, cls: 'bg-amber-950/90 text-amber-300 border-amber-600/70' };
    }
    return { text: `${Math.round(score * 100)}% Choque`, cls: 'bg-rose-950/90 text-rose-300 border-rose-600/70' };
}

const EnergyBar = ({ value, compact = false }) => {
    const hasVal = value !== null && value !== undefined;
    const pct = hasVal ? Math.min(100, Math.max(8, value)) : 0;
    const textCls = !hasVal
        ? 'text-zinc-500'
        : value >= 82
            ? 'text-red-400'
            : value >= 68
                ? 'text-amber-400'
                : 'text-djcyan-400';
    const barCls = !hasVal
        ? 'bg-zinc-700'
        : value >= 82
            ? 'bg-gradient-to-r from-amber-500 to-red-500'
            : value >= 68
                ? 'bg-gradient-to-r from-yellow-400 to-amber-500'
                : 'bg-gradient-to-r from-cyan-400 to-blue-500';

    return (
        <div className={`flex flex-col gap-0.5 ${compact ? 'w-16 mx-auto' : 'w-full'}`}>
            <div className="flex items-center justify-between w-full text-[9.5px] font-mono">
                <span className="inline-flex items-center gap-1 text-gray-400">
                    <Icons.Zap size={11} className="inline-block" />
                    {!compact && <span>Energía</span>}
                </span>
                <span className={`font-bold ${textCls}`}>{hasVal ? `${value}%` : '--'}</span>
            </div>
            <div className="w-full bg-djzinc-850 h-1.5 rounded-full overflow-hidden border border-djzinc-750">
                <div className={`h-full rounded-full ${barCls}`} style={{ width: `${pct}%` }} />
            </div>
        </div>
    );
};

const DanceBar = ({ value, compact = false }) => {
    const hasVal = value !== null && value !== undefined;
    const pct = hasVal ? Math.min(100, Math.max(8, value)) : 0;
    return (
        <div className={`flex flex-col gap-0.5 ${compact ? 'w-16 mx-auto' : 'w-full'}`}>
            <div className="flex items-center justify-between w-full text-[9.5px] font-mono">
                <span className="inline-flex items-center gap-1 text-gray-400">
                    <Icons.Activity size={11} className="inline-block" />
                    {!compact && <span>Bailabilidad</span>}
                </span>
                <span className={`font-bold ${hasVal ? 'text-purple-300' : 'text-zinc-500'}`}>{hasVal ? `${value}%` : '--'}</span>
            </div>
            <div className="w-full bg-djzinc-850 h-1.5 rounded-full overflow-hidden border border-djzinc-750">
                <div
                    className={`h-full rounded-full ${hasVal ? 'bg-gradient-to-r from-purple-500 to-pink-500' : 'bg-zinc-700'}`}
                    style={{ width: `${pct}%` }}
                />
            </div>
        </div>
    );
};

const IntensityBar = ({ value }) => {
    const hasVal = value !== null && value !== undefined;
    const pct = hasVal ? Math.min(100, Math.max(8, value)) : 0;
    return (
        <div className="flex flex-col gap-0.5 w-16 mx-auto">
            <div className="flex items-center justify-between w-full text-[9.5px] font-mono">
                <span className="inline-flex items-center gap-1 text-gray-400">
                    <Icons.Flame size={11} className="inline-block" />
                </span>
                <span className={`font-bold ${hasVal ? 'text-emerald-400' : 'text-zinc-500'}`}>{hasVal ? `${value}%` : '--'}</span>
            </div>
            <div className="w-full bg-djzinc-850 h-1.5 rounded-full overflow-hidden border border-djzinc-750">
                <div
                    className={`h-full rounded-full ${hasVal ? 'bg-gradient-to-r from-emerald-500 to-teal-400 shadow-[0_0_6px_rgba(16,185,129,0.4)]' : 'bg-zinc-700'}`}
                    style={{ width: `${pct}%` }}
                />
            </div>
        </div>
    );
};

const PositivityBar = ({ value }) => {
    const hasVal = value !== null && value !== undefined;
    const pct = hasVal ? Math.min(100, Math.max(8, value)) : 0;
    return (
        <div className="flex flex-col gap-0.5 w-16 mx-auto">
            <div className="flex items-center justify-between w-full text-[9.5px] font-mono">
                <span className="inline-flex items-center gap-1 text-gray-400">
                    <Icons.Sparkles size={11} className="inline-block" />
                </span>
                <span className={`font-bold ${hasVal ? 'text-cyan-300' : 'text-zinc-500'}`}>{hasVal ? `${value}%` : '--'}</span>
            </div>
            <div className="w-full bg-djzinc-850 h-1.5 rounded-full overflow-hidden border border-djzinc-750">
                <div
                    className={`h-full rounded-full ${hasVal ? 'bg-gradient-to-r from-cyan-500 to-blue-400 shadow-[0_0_6px_rgba(6,182,212,0.4)]' : 'bg-zinc-700'}`}
                    style={{ width: `${pct}%` }}
                />
            </div>
        </div>
    );
};

function resolveDeckCueMarkers(track, duration, barWidthPx = 360) {
    if (!track) return { hotCues: [], pinMarkers: [], maxRow: 0, entryCueId: null, exitCueId: null };
    const safeDur = Math.max(1, Number(duration) || track.duration_sec || 1);
    const safeWidth = Math.max(220, Number(barWidthPx) || 360);
    const rawList = Array.isArray(track.hot_cues) ? track.hot_cues : [];
    const cueInSec = Math.max(0, Math.min(safeDur, Number(track.cue_in_sec) || 0));
    const transStartSec = Math.max(0, Math.min(safeDur, Number(track.transition_start_sec) || 0));
    const cueOutSec = Math.max(0, Math.min(safeDur, Number(track.cue_out_sec) || safeDur));
    const tol = Math.max(1.5, safeDur * 0.008);

    const mappedHot = rawList.map((c, idx) => {
        const cid = Number(c?.id) || (idx + 1);
        const fallback = NV2_COLORS[(cid - 1) % NV2_COLORS.length] || { name: `Cue ${cid}`, color: '#06b6d4' };
        const posSec = Math.max(0, Math.min(safeDur, Number(c?.pos_sec) || 0));
        const pct = clampVal((posSec / safeDur) * 100, 0, 100);
        const color = typeof c?.color === 'string' && /^#[0-9a-f]{6}$/i.test(c.color)
            ? c.color
            : fallback.color;
        let role = null;
        if (Math.abs(posSec - cueInSec) <= tol) role = 'cue_in';
        else if (Math.abs(posSec - cueOutSec) <= tol) role = 'cue_out';
        else if (Math.abs(posSec - transStartSec) <= tol) role = 'mix_start';
        else role = c?.role || null;
        return {
            key: `hc-${cid}-${posSec}`,
            id: cid,
            badgeText: String(cid),
            name: c?.name || fallback.name,
            pos_sec: posSec,
            pct,
            color,
            bar: c?.bar || null,
            role,
            isSurgical: false,
        };
    });

    const hasNearbyHotCue = (targetSec) => mappedHot.some((m) => Math.abs(m.pos_sec - targetSec) <= tol);
    const combined = [...mappedHot];
    if (!hasNearbyHotCue(cueInSec)) {
        combined.push({
            key: 'surg-in',
            id: 0,
            badgeText: 'IN',
            name: track.cue_in_label || 'Entrada Mix',
            pos_sec: cueInSec,
            pct: clampVal((cueInSec / safeDur) * 100, 0, 100),
            color: '#10b981',
            bar: null,
            role: 'cue_in',
            isSurgical: true,
        });
    }
    if (transStartSec > 0 && !hasNearbyHotCue(transStartSec)) {
        combined.push({
            key: 'surg-mix',
            id: 0,
            badgeText: 'MIX',
            name: 'Inicio Mezcla',
            pos_sec: transStartSec,
            pct: clampVal((transStartSec / safeDur) * 100, 0, 100),
            color: '#f59e0b',
            bar: null,
            role: 'mix_start',
            isSurgical: true,
        });
    }
    if (cueOutSec < safeDur && !hasNearbyHotCue(cueOutSec)) {
        combined.push({
            key: 'surg-out',
            id: 0,
            badgeText: 'OUT',
            name: track.cue_out_label || 'Salida Mix',
            pos_sec: cueOutSec,
            pct: clampVal((cueOutSec / safeDur) * 100, 0, 100),
            color: '#fb7185',
            bar: null,
            role: 'cue_out',
            isSurgical: true,
        });
    }

    combined.sort((a, b) => a.pct - b.pct || a.id - b.id);

    // Evitar solape horizontal real en píxeles (desktop + móvil estrecho)
    const rowLastRightPx = [-99, -99, -99, -99];
    let maxRow = 0;
    const placedAll = combined.map((marker) => {
        const badgeW = marker.isSurgical ? 27 : (marker.role === 'cue_in' ? 24 : 20);
        const halfW = badgeW / 2;
        const clampEdge = Math.max(12, Math.ceil(halfW));
        const centerPx = clampVal((marker.pct / 100) * safeWidth, clampEdge, safeWidth - clampEdge);
        const leftPx = centerPx - halfW;
        const rightPx = centerPx + halfW;

        let chosenRow = rowLastRightPx.findIndex((prevRight) => leftPx >= prevRight + 2.5);
        if (chosenRow === -1) {
            chosenRow = rowLastRightPx.reduce(
                (bestIdx, val, idx, arr) => (val < arr[bestIdx] ? idx : bestIdx),
                0
            );
        }
        rowLastRightPx[chosenRow] = rightPx;
        if (chosenRow > maxRow) maxRow = chosenRow;
        return { ...marker, row: chosenRow, centerPx };
    });

    const placedHot = placedAll.filter((m) => !m.isSurgical);
    const entryMarker = placedHot.find((m) => m.role === 'cue_in');
    const exitMarker = placedHot.find((m) => m.role === 'cue_out');
    return {
        hotCues: placedHot,
        pinMarkers: placedAll,
        maxRow,
        entryCueId: entryMarker ? entryMarker.id : null,
        exitCueId: exitMarker ? exitMarker.id : null,
    };
}

const DeckCard = ({ deckId, deckState, onSeekCue }) => {
    const track = deckState?.track;
    const isActive = Boolean(deckState?.isActive);
    const isSpinning = Boolean(deckState?.isSpinning);
    const currentTime = deckState?.currentTime || 0;
    const duration = Math.max(1, deckState?.duration || track?.duration_sec || 1);
    const pct = Math.max(0, Math.min(100, (currentTime / duration) * 100));
    const cueInPct = track ? clampVal(((track.cue_in_sec || 0) / duration) * 100, 0, 100) : 0;
    const transStartPct = track ? clampVal(((track.transition_start_sec || 0) / duration) * 100, 0, 100) : 0;
    const cueOutPct = track ? clampVal(((track.cue_out_sec || duration) / duration) * 100, 0, 100) : 100;
    const eqSwapPct = track && track.eq_low_swap_sec !== null && track.eq_low_swap_sec !== undefined
        ? clampVal((track.eq_low_swap_sec / duration) * 100, 0, 100)
        : null;
    const barBoxRef = useRef(null);
    const [barWidthPx, setBarWidthPx] = useState(520);
    useEffect(() => {
        const el = barBoxRef.current;
        if (!el) return;
        const syncWidth = () => {
            const w = el.getBoundingClientRect().width;
            if (w > 40) setBarWidthPx(Math.round(w));
        };
        syncWidth();
        if (typeof ResizeObserver === 'undefined') return;
        const ro = new ResizeObserver(() => syncWidth());
        ro.observe(el);
        return () => ro.disconnect();
    }, [Boolean(track)]);
    const { hotCues, pinMarkers, maxRow, entryCueId, exitCueId } = useMemo(
        () => resolveDeckCueMarkers(track, duration, barWidthPx),
        [track, duration, barWidthPx]
    );
    const cueLaneHeightPx = 20 + maxRow * 17;
    const coverUrl = resolveCoverUrl(track);

    const isEmpty = !track;
    const camelotVal = isEmpty ? '--' : (track.camelot || '--');
    const camelotBg = isEmpty || camelotVal === '--' ? '#27272a' : (CAMELOT_PALETTE[camelotVal] || '#10b981');
    const camelotTextCls = isEmpty || camelotVal === '--' ? 'text-zinc-400' : 'text-black';
    const bpmText = isEmpty ? '--.--' : Number(track.synced_bpm || track.genre_bpm || 0).toFixed(2);
    const trackFormat = (() => {
        if (isEmpty) return '--';
        if (track.format && String(track.format).trim()) return String(track.format).trim().toUpperCase();
        const ext = String(track.path || '').match(/\.([a-z0-9]{2,5})$/i);
        return ext ? ext[1].toUpperCase() : 'AUDIO';
    })();
    const energyVal = isEmpty ? 0 : (track.energy ?? 0);
    const intensityVal = isEmpty ? 0 : (track.intensity ?? (track.energy != null ? Math.round(track.energy * 0.85) : 0));
    const danceVal = isEmpty ? 0 : (track.danceability ?? 0);
    const valenceVal = isEmpty ? 0 : (track.valence ?? 0);
    const vibeText = isEmpty ? 'STANDBY' : (track.subgenre || track.genre || 'AutoDJ Mix');

    return (
        <div
            className={`rounded-3xl border transition-all relative overflow-hidden flex flex-col justify-between p-4 sm:p-5 select-none ${
                isActive
                    ? 'bg-gradient-to-b from-[#0c0d1c] to-[#06060c] border-djcyan-500/70 shadow-[0_0_25px_rgba(6,182,212,0.2)]'
                    : 'bg-[#07070f] border-zinc-800 hover:border-zinc-700'
            }`}
        >
            {track ? (
                <div className="flex flex-col gap-3.5">
                    {/* FILA PRINCIPAL COPIADA DE COPILOT: IZQUIERDA (DISCO GRANDE + INFO) + SEPARADOR + TONO/TEMPO + DERECHA (DECK N + 4 BARRAS) */}
                    <div className="flex flex-col md:flex-row items-stretch justify-between gap-4 pb-3 border-b border-zinc-800/70">
                        {/* IZQUIERDA: DISCO GIRATORIO GRANDE CON CARÁTULA + TÍTULO / AUTOR / GÉNERO */}
                        <div className="flex items-center gap-4 min-w-0 flex-1">
                            <div
                                className="relative shrink-0 flex items-center justify-center"
                                style={{ width: '148px', height: '148px', minWidth: '148px', minHeight: '148px' }}
                            >
                                <div
                                    className={`w-full h-full rounded-full bg-[#09090d] border-2 p-3 flex items-center justify-center shadow-2xl ${
                                        isSpinning
                                            ? 'border-cyan-400/85 shadow-[0_0_28px_rgba(34,211,238,0.35)]'
                                            : (isActive ? 'border-cyan-500/45' : 'border-zinc-700/80')
                                    }`}
                                    style={{
                                        backgroundImage:
                                            'repeating-radial-gradient(circle at center, rgba(255,255,255,0.07) 0px, rgba(255,255,255,0.07) 1px, transparent 1px, transparent 5px)',
                                        animation: 'spin 2.4s linear infinite',
                                        animationPlayState: isSpinning ? 'running' : 'paused',
                                    }}
                                >
                                    <img
                                        loading="lazy"
                                        decoding="async"
                                        src={coverUrl}
                                        alt={track.name || 'Cover'}
                                        className="w-[78px] h-[78px] rounded-full object-cover border-2 border-white/30 shadow-inner"
                                        onError={(e) => { e.target.onerror = null; e.target.src = DEFAULT_VINYL_SVG; }}
                                    />
                                    <span className="absolute w-3.5 h-3.5 rounded-full bg-[#09090b] border border-cyan-400/85 shadow pointer-events-none" />
                                </div>
                            </div>

                            <div className="min-w-0 flex-1 flex flex-col justify-center">
                                <span
                                    className="font-syne font-bold text-[15px] text-white leading-snug line-clamp-2 break-words"
                                    style={{ display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden' }}
                                    title={track.name}
                                >
                                    {track.name}
                                </span>
                                <span className="font-mono text-[12px] text-zinc-400 leading-tight truncate mt-1" title={track.artist || 'Artista'}>
                                    {track.artist || 'Artista desconocido'}
                                </span>
                                <div className="mt-2 flex items-center gap-1.5 flex-wrap">
                                    <span className="inline-block px-2 py-0.5 rounded bg-cyan-950/30 border border-cyan-500/35 text-[10px] font-mono text-cyan-200 truncate max-w-[180px]">
                                        {track.genre || '-- GÉNERO --'}
                                    </span>
                                    {!isEmpty && <TrackCopyButtons track={{ title: track.name, artist: track.artist }} compact />}
                                </div>
                            </div>
                        </div>

                        {/* CENTRO + DERECHA CON SEPARADOR VERTICAL (EXACTO A COPILOT) */}
                        <div className="flex flex-wrap sm:flex-nowrap items-stretch gap-4 md:border-l border-zinc-800/80 md:pl-4 shrink-0">
                            {/* BLOQUE TONO / TEMPO / VIBE */}
                            <div className="flex flex-col justify-between gap-2 py-0.5 min-w-[146px] self-stretch">
                                <div className="flex-1 flex items-center gap-2" title={getHarmonicKeyDisplay(camelotVal)}>
                                    <span
                                        className={`px-2 py-0.5 rounded-md font-orbitron font-black text-[11px] shadow-sm ${camelotTextCls}`}
                                        style={{ backgroundColor: camelotBg }}
                                    >
                                        {camelotVal}
                                    </span>
                                    <span className="text-[9px] font-mono uppercase text-zinc-400 font-bold">TONO</span>
                                    <span className="font-orbitron font-black text-[15px] text-white ml-auto tracking-tight">{camelotVal}</span>
                                </div>

                                <div className="flex-1 flex items-center gap-2">
                                    <span className="text-[9px] font-mono uppercase text-zinc-400 font-bold">TEMPO</span>
                                    <span className="font-orbitron font-black text-[16px] text-white tracking-tight">{bpmText}</span>
                                    <span className="text-[9px] font-mono text-zinc-500 ml-auto font-bold">BPM</span>
                                </div>

                                <div className="px-2.5 py-0.5 rounded-full bg-purple-950/50 border border-purple-500/50 text-[9.5px] font-mono text-purple-200 text-center truncate max-w-[160px]">
                                    ✨ {vibeText}
                                </div>
                            </div>

                            {/* DERECHA: FORMATO + DECK A/B ARRIBA + LAS 4 BARRAS DE COPILOT */}
                            <div className="w-[182px] flex flex-col justify-between gap-1.5">
                                <div className="flex items-center justify-end gap-1.5 mb-0.5">
                                    <span className="px-1.5 py-0.2 rounded bg-zinc-900 border border-zinc-700/80 font-mono text-[8.5px] font-bold text-zinc-300 uppercase">
                                        {trackFormat}
                                    </span>
                                    <span className="font-orbitron font-black text-[12.5px] text-white tracking-wider">
                                        DECK {deckId}
                                    </span>
                                    <span className={`px-1.5 py-0.2 rounded-full font-mono text-[8px] font-bold uppercase border ${
                                        isSpinning
                                            ? 'bg-emerald-950/80 border-emerald-500/50 text-emerald-300'
                                            : (isActive ? 'bg-cyan-950/80 border-cyan-500/40 text-cyan-300' : 'bg-zinc-900 border-zinc-800 text-zinc-400')
                                    }`}>
                                        {isSpinning ? 'ON AIR' : (isActive ? 'LISTO' : 'CUE')}
                                    </span>
                                </div>

                                <div>
                                    <div className="flex items-center justify-between text-[8.5px] font-mono font-bold mb-0.5">
                                        <span className="text-amber-400 flex items-center gap-1"><Icons.Zap size={9} /> ENERGÍA</span>
                                        <span className="text-amber-400">{track.energy != null ? `${energyVal}%` : '--'}</span>
                                    </div>
                                    <div className="w-full bg-zinc-900 rounded-full h-1.5 overflow-hidden">
                                        <div className="h-full rounded-full bg-gradient-to-r from-amber-400 to-orange-500 transition-all duration-300" style={{ width: `${energyVal}%` }} />
                                    </div>
                                </div>

                                <div>
                                    <div className="flex items-center justify-between text-[8.5px] font-mono font-bold mb-0.5">
                                        <span className="text-emerald-400 flex items-center gap-1"><Icons.Activity size={9} /> INTENSIDAD</span>
                                        <span className="text-emerald-400">{track.intensity != null || track.energy != null ? `${intensityVal}%` : '--'}</span>
                                    </div>
                                    <div className="w-full bg-zinc-900 rounded-full h-1.5 overflow-hidden">
                                        <div className="h-full rounded-full bg-gradient-to-r from-emerald-400 to-teal-400 transition-all duration-300" style={{ width: `${intensityVal}%` }} />
                                    </div>
                                </div>

                                <div>
                                    <div className="flex items-center justify-between text-[8.5px] font-mono font-bold mb-0.5">
                                        <span className="text-purple-400 flex items-center gap-1"><Icons.Sliders size={9} /> DANZABILIDAD</span>
                                        <span className="text-purple-400">{track.danceability != null ? `${danceVal}%` : '--'}</span>
                                    </div>
                                    <div className="w-full bg-zinc-900 rounded-full h-1.5 overflow-hidden">
                                        <div className="h-full rounded-full bg-gradient-to-r from-purple-500 to-fuchsia-400 transition-all duration-300" style={{ width: `${danceVal}%` }} />
                                    </div>
                                </div>

                                <div>
                                    <div className="flex items-center justify-between text-[8.5px] font-mono font-bold mb-0.5">
                                        <span className="text-cyan-400 flex items-center gap-1"><Icons.Sparkles size={9} /> POSITIVIDAD</span>
                                        <span className="text-cyan-400">{track.valence != null || track.energy != null ? `${valenceVal}%` : '--'}</span>
                                    </div>
                                    <div className="w-full bg-zinc-900 rounded-full h-1.5 overflow-hidden">
                                        <div className="h-full rounded-full bg-gradient-to-r from-cyan-400 to-sky-400 transition-all duration-300" style={{ width: `${valenceVal}%` }} />
                                    </div>
                                </div>
                            </div>
                        </div>
                    </div>

                    {/* BARRA DE PROGRESO Y TODOS LOS CUES NUMERADOS CON COLOR */}
                    <div ref={barBoxRef} className="flex flex-col gap-1.5">
                        {pinMarkers.length > 0 && (
                            <div
                                className="relative w-full select-none"
                                style={{ height: `${cueLaneHeightPx}px` }}
                                data-testid={`deck-${deckId.toLowerCase()}-cue-pins`}
                            >
                                {pinMarkers.map((cue) => {
                                    const isCueIn = cue.role === 'cue_in';
                                    const isCueOut = cue.role === 'cue_out';
                                    const isMixStart = cue.role === 'mix_start';
                                    const isNearHead = Math.abs(currentTime - cue.pos_sec) <= 1.25;
                                    const roleLabel = isCueIn
                                        ? 'ENTRADA'
                                        : isCueOut
                                            ? 'SALIDA'
                                            : (isMixStart ? 'MEZCLA' : null);
                                    const bottomPx = 2 + cue.row * 17;
                                    const titleText = cue.isSurgical
                                        ? `${cue.badgeText} · ${cue.name} (${formatTimeSec(cue.pos_sec)}) — Clic para saltar`
                                        : `Cue ${cue.id} · ${cue.name} (${formatTimeSec(cue.pos_sec)})${roleLabel ? ` · ${roleLabel}` : ''} — Clic para saltar`;
                                    return (
                                        <React.Fragment key={cue.key}>
                                            <span
                                                className="absolute bottom-[-6px] -translate-x-1/2 w-[1.5px] opacity-85 pointer-events-none"
                                                style={{
                                                    left: `${cue.pct}%`,
                                                    height: `${bottomPx + 7}px`,
                                                    backgroundColor: cue.color,
                                                }}
                                            />
                                            <button
                                                type="button"
                                                onClick={(e) => {
                                                    e.stopPropagation();
                                                    onSeekCue && onSeekCue(
                                                        cue.pos_sec,
                                                        cue.isSurgical ? `${cue.badgeText} · ${cue.name}` : `Cue ${cue.id} · ${cue.name}`
                                                    );
                                                }}
                                                data-cue-id={cue.isSurgical ? cue.badgeText.toLowerCase() : cue.id}
                                                data-cue-role={cue.role || 'marker'}
                                                style={{
                                                    bottom: `${bottomPx}px`,
                                                    left: `${cue.centerPx}px`,
                                                    backgroundColor: cue.color,
                                                    boxShadow: !cue.isSurgical && isCueIn
                                                        ? '0 0 0 2px #10b981, 0 0 8px rgba(16,185,129,0.85)'
                                                        : !cue.isSurgical && isCueOut
                                                            ? '0 0 0 2px #f43f5e, 0 0 8px rgba(244,63,94,0.8)'
                                                            : (isNearHead ? `0 0 10px ${cue.color}` : '0 1px 4px rgba(0,0,0,0.75)'),
                                                }}
                                                className={`absolute -translate-x-1/2 ${
                                                    cue.isSurgical
                                                        ? 'min-w-[22px] px-1 text-[8px] border border-black/40'
                                                        : 'min-w-[17px] px-1 text-[9.5px]'
                                                } h-[16px] rounded-[4px] flex items-center justify-center gap-0.5 font-mono font-black leading-none text-[#050509] cursor-pointer transition-transform hover:scale-110 hover:z-30 active:scale-95 ${
                                                    isNearHead ? 'scale-110 z-20 ring-1 ring-white' : (cue.isSurgical ? 'z-0 opacity-90' : 'z-10')
                                                }`}
                                                title={titleText}
                                            >
                                                <span>{cue.badgeText}</span>
                                                {!cue.isSurgical && isCueIn && (
                                                    <span className="w-1.5 h-1.5 rounded-full bg-[#050509] ring-1 ring-emerald-300" aria-hidden="true" />
                                                )}
                                            </button>
                                        </React.Fragment>
                                    );
                                })}
                            </div>
                        )}

                        <div
                            className="relative h-3.5 w-full rounded-md bg-zinc-900/95 border border-zinc-800 overflow-hidden cursor-pointer group"
                            data-testid={`deck-${deckId.toLowerCase()}-progress-bar`}
                            onClick={(e) => {
                                if (!onSeekCue) return;
                                const rect = e.currentTarget.getBoundingClientRect();
                                if (rect.width <= 0) return;
                                const frac = clampVal((e.clientX - rect.left) / rect.width, 0, 1);
                                onSeekCue(frac * duration);
                            }}
                            title="Clic para saltar a cualquier punto de la pista"
                        >
                            {/* Zona de entrada → frase activa */}
                            <div
                                className="absolute inset-y-0 bg-emerald-500/15 pointer-events-none"
                                style={{ left: `${cueInPct}%`, width: `${Math.max(0, transStartPct - cueInPct)}%` }}
                            />
                            {/* Zona de mezcla */}
                            <div
                                className="absolute inset-y-0 bg-amber-500/25 pointer-events-none"
                                style={{ left: `${transStartPct}%`, width: `${Math.max(0, cueOutPct - transStartPct)}%` }}
                                title={`Zona de mezcla (${formatTimeSec(track.transition_start_sec)} → ${formatTimeSec(track.cue_out_sec)})`}
                            />
                            {/* Progreso reproducido */}
                            <div
                                className={`h-full transition-all duration-75 pointer-events-none ${isActive ? 'bg-cyan-400/70' : 'bg-zinc-500/60'}`}
                                style={{ width: `${pct}%` }}
                            />
                            {/* Marcas verticales de todos los Hot Cues con su color real */}
                            {hotCues.map((cue) => (
                                <div
                                    key={`bar-${cue.id}-${cue.pos_sec}`}
                                    className="absolute inset-y-0 w-[2px] z-10 pointer-events-none"
                                    style={{ left: `${cue.pct}%`, backgroundColor: cue.color, boxShadow: `0 0 6px ${cue.color}` }}
                                />
                            ))}
                            {/* Marcadores quirúrgicos IN / MIX / EQ SWAP / OUT */}
                            <div
                                className="absolute inset-y-0 w-[2.5px] bg-emerald-400 z-20 pointer-events-none"
                                style={{ left: `${cueInPct}%` }}
                                title={`Cue In: ${formatTimeSec(track.cue_in_sec)}`}
                            />
                            <div
                                className="absolute inset-y-0 w-[2.5px] bg-amber-400 z-20 pointer-events-none"
                                style={{ left: `${transStartPct}%` }}
                                title={`Mix Start: ${formatTimeSec(track.transition_start_sec)}`}
                            />
                            {eqSwapPct !== null && (
                                <div
                                    className="absolute inset-y-0 w-[1.5px] bg-violet-400/90 z-20 pointer-events-none"
                                    style={{ left: `${eqSwapPct}%` }}
                                    title={`Swap Graves: ${formatTimeSec(track.eq_low_swap_sec)}`}
                                />
                            )}
                            <div
                                className="absolute inset-y-0 w-[2px] bg-rose-400/90 z-20 pointer-events-none"
                                style={{ left: `${cueOutPct}%` }}
                                title={`Cue Out: ${formatTimeSec(track.cue_out_sec)}`}
                            />
                            {/* Cabezal de reproducción */}
                            <div
                                className="absolute inset-y-0 w-0.5 bg-white shadow-[0_0_8px_#fff] z-30 pointer-events-none transition-all duration-75"
                                style={{ left: `${pct}%` }}
                            />
                        </div>

                        <div className="flex flex-wrap items-center justify-between gap-2 text-[10px] font-mono text-zinc-400">
                            <span className="truncate flex items-center gap-1.5 min-w-0">
                                <span className="text-emerald-300 font-semibold shrink-0">
                                    {entryCueId ? `C${entryCueId} ` : ''}IN {formatTimeSec(track.cue_in_sec)}
                                </span>
                                {track.cue_in_label ? <span className="text-zinc-500 truncate">({track.cue_in_label})</span> : null}
                                <span className="text-zinc-600">·</span>
                                <span className="text-amber-300 font-semibold shrink-0">Mix {formatTimeSec(track.transition_start_sec)}</span>
                                <span className="text-zinc-600">·</span>
                                <span className="text-rose-300 font-semibold shrink-0">
                                    {exitCueId ? `C${exitCueId} ` : ''}Out {formatTimeSec(track.cue_out_sec || duration)}
                                </span>
                                {track.tempo_adjust_pct !== null && track.tempo_adjust_pct !== undefined ? (
                                    <span className="text-zinc-500 shrink-0">
                                        {`· Pitch ${track.tempo_adjust_pct >= 0 ? '+' : ''}${track.tempo_adjust_pct}%`}
                                    </span>
                                ) : null}
                            </span>
                            <span className="text-zinc-200 shrink-0">
                                {`C.${deckState?.barNumber || 1}.${deckState?.beatInBar || 1} · `}
                                {formatTimeSec(currentTime)} / {formatTimeSec(duration)}
                            </span>
                        </div>
                    </div>
                </div>
            ) : (
                <div className="py-12 text-center text-xs text-zinc-500 font-mono">
                    Esperando pista...
                </div>
            )}
        </div>
    );
};

const EQ_BANDS = [
    { key: 'high', label: 'TREBLE', accent: 'text-cyan-300', bar: 'from-cyan-500 to-sky-300' },
    { key: 'mid', label: 'MEDIOS', accent: 'text-amber-300', bar: 'from-amber-500 to-yellow-300' },
    { key: 'low', label: 'GRAVES', accent: 'text-rose-300', bar: 'from-rose-500 to-orange-400' },
];

const MixerChannelStrip = ({ deckId, deckState, engineRef }) => {
    const isActive = Boolean(deckState?.isActive);
    const manualOverride = Boolean(deckState?.manualEqOverride);
    const filterSlider = encodeFilterSlider(deckState?.filterType, deckState?.filterFreq);
    const filterBadge = formatFilterBadge(deckState?.filterType, deckState?.filterFreq);
    const trimDb = Number(deckState?.trimDb || 0);

    return (
        <div className={`rounded-xl border p-3 flex flex-col gap-2.5 transition-colors ${
            isActive ? 'bg-[#090d14] border-cyan-500/40' : 'bg-[#08080c] border-white/10'
        }`}>
            <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2 min-w-0">
                    <span className={`px-2 py-0.5 rounded font-mono text-[10px] font-bold tracking-wider ${
                        isActive ? 'bg-cyan-500/20 text-cyan-300 border border-cyan-500/50' : 'bg-zinc-900 text-zinc-400 border border-zinc-800'
                    }`}>
                        MIXER {deckId}
                    </span>
                    <span className="text-[10px] font-mono text-zinc-400 truncate">
                        C.{deckState?.barNumber || 1}.{deckState?.beatInBar || 1} · Trim {trimDb >= 0 ? `+${trimDb.toFixed(1)}` : trimDb.toFixed(1)}dB
                    </span>
                </div>
                {manualOverride ? (
                    <button
                        type="button"
                        onClick={() => engineRef.current?.resetDeckManualOverride(deckId)}
                        className="px-2 py-0.5 rounded bg-amber-500/20 hover:bg-amber-500 hover:text-black border border-amber-400/50 text-[10px] font-mono font-bold text-amber-300 transition-colors"
                        title="Devolver el control de EQ y Filtro a AutoDJ"
                    >
                        MANUAL · Volver a Auto
                    </button>
                ) : (
                    <span className="text-[10px] font-mono text-emerald-400/90">AUTO DSP</span>
                )}
            </div>

            <div className="grid grid-cols-3 gap-2">
                {EQ_BANDS.map(({ key, label, accent, bar }) => {
                    const dbVal = Number(deckState?.[`${key}Db`] ?? 0);
                    const pct = clampVal(((dbVal + 26) / 32) * 100, 2, 100);
                    return (
                        <div key={key} className="rounded-lg bg-[#0d0d12] border border-white/5 px-2.5 py-2 flex flex-col gap-1.5">
                            <div className="flex items-center justify-between text-[10px] font-mono">
                                <span className="text-zinc-400 font-semibold">{label}</span>
                                <span className={`font-bold ${dbVal <= -10 ? 'text-zinc-500' : accent}`}>
                                    {dbVal > 0 ? `+${dbVal.toFixed(1)}` : dbVal.toFixed(1)}dB
                                </span>
                            </div>
                            <div className="h-1.5 w-full rounded-full bg-zinc-900 overflow-hidden border border-zinc-800">
                                <div
                                    className={`h-full rounded-full bg-gradient-to-r ${bar} transition-all duration-75`}
                                    style={{ width: `${pct}%` }}
                                />
                            </div>
                            <input
                                type="range"
                                aria-label={`${deckId} ${label} EQ`}
                                min={-26}
                                max={6}
                                step={0.5}
                                value={dbVal}
                                onChange={(e) => engineRef.current?.setDeckEq(deckId, key, parseFloat(e.target.value))}
                                className="w-full h-1 accent-cyan-400 cursor-pointer"
                            />
                        </div>
                    );
                })}
            </div>

            <div className="flex items-center gap-2.5 px-2.5 py-1.5 rounded-lg bg-[#0d0d12] border border-white/5 font-mono text-[10px]">
                <span className="text-zinc-400 shrink-0">FILTRO</span>
                <span className="text-zinc-600">LPF</span>
                <input
                    type="range"
                    aria-label={`${deckId} Color Filter`}
                    min={-100}
                    max={100}
                    step={1}
                    value={filterSlider}
                    onChange={(e) => {
                        const { type, freq } = decodeFilterSlider(e.target.value);
                        engineRef.current?.setDeckFilterManual(deckId, type, freq);
                    }}
                    className="flex-1 h-1 accent-violet-400 cursor-pointer"
                />
                <span className="text-zinc-600">HPF</span>
                <span className={`min-w-[68px] text-right font-bold ${
                    deckState?.filterType && deckState.filterType !== 'none' ? 'text-violet-300' : 'text-zinc-500'
                }`}>
                    {filterBadge}
                </span>
            </div>
        </div>
    );
};

export const AutoDJWorkspace = ({
    customLibraries = [],
    activeCustomLibId = '',
    auditTracks = [],
    currentFolder = '',
    lang = 'es',
    onLivePlaybackChange = null,
    liveTimingRef = null,
}) => {
    const [remoteLibraries, setRemoteLibraries] = useState(null);
    const libraries = useMemo(() => {
        if (Array.isArray(remoteLibraries) && remoteLibraries.length > 0) return remoteLibraries;
        return Array.isArray(customLibraries) ? customLibraries : [];
    }, [remoteLibraries, customLibraries]);

    const [sourceType, setSourceType] = useState('collection'); // 'collection' | 'folder' | 'audit'
    const [selectedLibId, setSelectedLibId] = useState(() => activeCustomLibId || '__ALL_LIBS__');
    const [selectedFolderId, setSelectedFolderId] = useState('__ALL__');
    const [selectionMode, setSelectionMode] = useState('all'); // 'all' | 'manual'
    const [selectedPaths, setSelectedPaths] = useState(() => new Set());
    const [trackSearch, setTrackSearch] = useState('');
    const [genreFilterMode, setGenreFilterMode] = useState('all'); // 'all' | 'match_session' | 'tag'
    const [selectedGenreTag, setSelectedGenreTag] = useState('');
    const [setupExpanded, setSetupExpanded] = useState(true);

    // Drag & Drop en vivo sobre escaleta (hasta 100 pistas)
    const [dragIndex, setDragIndex] = useState(null);
    const [dragOverIndex, setDragOverIndex] = useState(null);

    // Carpeta local
    const [folderPathInput, setFolderPathInput] = useState(currentFolder || '');
    const [folderRecords, setFolderRecords] = useState([]);
    const [folderLoading, setFolderLoading] = useState(false);
    const [folderStatusMsg, setFolderStatusMsg] = useState('');
    const [fsBrowserOpen, setFsBrowserOpen] = useState(false);
    const [fsCurrentPath, setFsCurrentPath] = useState('');
    const [fsParentPath, setFsParentPath] = useState('');
    const [fsFolders, setFsFolders] = useState([]);
    const [fsLoading, setFsLoading] = useState(false);

    // Géneros y parámetros de mezcla
    const [genres, setGenres] = useState([]);
    const [selectedGenre, setSelectedGenre] = useState('techno');
    const [mixMode, setMixMode] = useState('club');
    const [targetCount, setTargetCount] = useState(25);
    const [masterBpmOverride, setMasterBpmOverride] = useState('');
    const [reorderHarmonic, setReorderHarmonic] = useState(true);

    // Plan de sesión y estado HTTP
    const [planning, setPlanning] = useState(false);
    const [planError, setPlanError] = useState('');
    const [sessionPlan, setSessionPlan] = useState(null);

    // Motor de mezcla Dual-Deck WebAudio
    const engineRef = useRef(null);
    const [deckSnapshot, setDeckSnapshot] = useState(null);

    useEffect(() => {
        const engine = new AutoDjAudioEngine((snap) => setDeckSnapshot(snap));
        engineRef.current = engine;
        setDeckSnapshot(engine.getSnapshot());
        return () => {
            engine.destroy();
            engineRef.current = null;
        };
    }, []);

    useEffect(() => {
        if (!liveTimingRef) return;
        liveTimingRef.current = () => {
            const snap = engineRef.current?.getSnapshot();
            if (!snap || !snap.isPlaying || !snap.currentTrack) return null;
            const deck = snap.decks?.[snap.activeDeckId];
            const dur = Number(deck?.duration || snap.currentTrack.duration_sec || 0);
            const elapsed = Number(deck?.currentTime || 0);
            const rem = dur > 0 ? Math.max(0, dur - elapsed) : 0;
            return { elapsedSec: elapsed, durationSec: dur, remainingSec: rem };
        };
        return () => {
            if (liveTimingRef) liveTimingRef.current = null;
        };
    }, [liveTimingRef]);

    const liveTrackSig = deckSnapshot?.isPlaying && deckSnapshot?.currentTrack
        ? `${deckSnapshot.activeDeckId}|${deckSnapshot.currentTrack.path || ''}|${deckSnapshot.currentTrack.title || deckSnapshot.currentTrack.name || ''}|${deckSnapshot.phase || ''}`
        : 'IDLE';

    useEffect(() => {
        if (typeof onLivePlaybackChange !== 'function') return;
        const activeSnap = engineRef.current?.getSnapshot();
        const isLive = Boolean(activeSnap?.isPlaying && activeSnap?.currentTrack);
        const cur = isLive ? activeSnap.currentTrack : null;
        const activeDeck = isLive ? activeSnap.decks?.[activeSnap.activeDeckId] : null;
        onLivePlaybackChange({
            isPlaying: isLive,
            phase: activeSnap?.phase || 'IDLE',
            currentTrack: cur ? {
                ...cur,
                title: cur.title || cur.name || '',
                duration_sec: Number(activeDeck?.duration || cur.duration_sec || 0),
                elapsed_sec: Number(activeDeck?.currentTime || 0),
                remaining_sec: Math.max(0, Number(activeDeck?.duration || cur.duration_sec || 0) - Number(activeDeck?.currentTime || 0)),
            } : null,
        });
    }, [liveTrackSig]);

    useEffect(() => {
        if (activeCustomLibId && selectedLibId === '__ALL_LIBS__') {
            setSelectedLibId(activeCustomLibId);
        }
    }, [activeCustomLibId]);

    useEffect(() => {
        let active = true;
        fetch('/api/autodj/genres')
            .then((r) => (r.ok ? r.json() : null))
            .then((data) => {
                if (!active || !data) return;
                const list = Array.isArray(data.all_genres) && data.all_genres.length > 0
                    ? data.all_genres
                    : (Array.isArray(data.genres) ? data.genres : []);
                if (list.length > 0) {
                    setGenres(list);
                    if (!list.some((g) => g.value === selectedGenre)) {
                        setSelectedGenre(list[0].value);
                    }
                }
            })
            .catch(() => {});
        return () => { active = false; };
    }, []);

    const refreshCollectionsFromBackend = async () => {
        try {
            const r = await fetch('/api/biblioteca/cargar');
            if (!r.ok) return;
            const res = await r.json();
            if (res?.status === 'success' && res?.data && Array.isArray(res.data.libraries)) {
                setRemoteLibraries(res.data.libraries);
            }
        } catch (err) {
            setPlanError(`No se pudo refrescar la colección: ${err?.message || err}`);
        }
    };

    const currentLibrary = useMemo(() => {
        if (selectedLibId === '__ALL_LIBS__') return null;
        return libraries.find((l) => l.id === selectedLibId) || libraries[0] || null;
    }, [libraries, selectedLibId]);

    const folderOptions = useMemo(() => {
        if (!currentLibrary) return [];
        return flattenFolderTree(currentLibrary.folders || []);
    }, [currentLibrary]);

    useEffect(() => {
        setSelectedFolderId('__ALL__');
    }, [selectedLibId]);

    const rawSourceRecords = useMemo(() => {
        if (sourceType === 'folder') {
            return folderRecords;
        }
        if (sourceType === 'audit') {
            return Array.isArray(auditTracks) ? auditTracks : [];
        }
        if (selectedLibId === '__ALL_LIBS__') {
            const all = [];
            for (const lib of libraries) {
                all.push(...collectLibraryRecords(lib, '__ALL__'));
            }
            return all;
        }
        return collectLibraryRecords(currentLibrary, selectedFolderId);
    }, [sourceType, folderRecords, auditTracks, selectedLibId, libraries, currentLibrary, selectedFolderId]);

    const { items: dedupedTracks, invalidCount } = useMemo(
        () => dedupeRecordsByPath(rawSourceRecords),
        [rawSourceRecords]
    );

    const validTracks = useMemo(() => dedupedTracks.filter((t) => t.valid), [dedupedTracks]);

    const activeGenreMeta = useMemo(
        () => genres.find((g) => g.value === selectedGenre) || genres[0] || null,
        [genres, selectedGenre]
    );

    const availableGenreTags = useMemo(() => {
        const counts = new Map();
        const display = new Map();
        for (const t of validTracks) {
            const seenForTrack = new Set();
            for (const rawTag of [t.genre, t.subgenre]) {
                const norm = normalizeGenreText(rawTag);
                if (!norm || seenForTrack.has(norm)) continue;
                seenForTrack.add(norm);
                counts.set(norm, (counts.get(norm) || 0) + 1);
                if (!display.has(norm)) display.set(norm, rawTag);
            }
        }
        return Array.from(counts.entries())
            .sort((a, b) => b[1] - a[1])
            .map(([norm, count]) => ({ norm, label: display.get(norm) || norm, count }));
    }, [validTracks]);

    const matchesActiveGenreFilter = useCallback((track) => {
        if (genreFilterMode === 'all') return true;
        const gNorm = normalizeGenreText(track.genre);
        const sgNorm = normalizeGenreText(track.subgenre);
        if (!gNorm && !sgNorm) return false;
        if (genreFilterMode === 'tag') {
            const target = normalizeGenreText(selectedGenreTag);
            if (!target) return true;
            return gNorm === target || sgNorm === target;
        }
        if (genreFilterMode === 'match_session') {
            const aliases = Array.isArray(activeGenreMeta?.tag_aliases)
                ? activeGenreMeta.tag_aliases.map(normalizeGenreText).filter(Boolean)
                : [];
            if (aliases.length === 0) return true;
            return aliases.includes(gNorm) || aliases.includes(sgNorm);
        }
        return true;
    }, [genreFilterMode, selectedGenreTag, activeGenreMeta]);

    const validGenreFilteredTracks = useMemo(
        () => validTracks.filter(matchesActiveGenreFilter),
        [validTracks, matchesActiveGenreFilter]
    );

    useEffect(() => {
        setSelectedPaths(new Set(validTracks.map((t) => t.path)));
    }, [sourceType, selectedLibId, selectedFolderId, folderRecords]);

    const filteredTracks = useMemo(() => {
        const q = trackSearch.trim().toLowerCase();
        return dedupedTracks.filter((t) => {
            if (genreFilterMode !== 'all' && !matchesActiveGenreFilter(t)) return false;
            if (!q) return true;
            return (
                t.title.toLowerCase().includes(q) ||
                t.artist.toLowerCase().includes(q) ||
                t.path.toLowerCase().includes(q) ||
                (t.genre && t.genre.toLowerCase().includes(q)) ||
                (t.subgenre && t.subgenre.toLowerCase().includes(q)) ||
                (t.camelot && t.camelot.toLowerCase().includes(q)) ||
                (t.bpm && String(t.bpm).includes(q))
            );
        });
    }, [dedupedTracks, trackSearch, genreFilterMode, matchesActiveGenreFilter]);

    const toggleTrackSelection = (path) => {
        setSelectionMode('manual');
        setSelectedPaths((prev) => {
            const next = new Set(prev);
            if (next.has(path)) next.delete(path);
            else next.add(path);
            return next;
        });
    };

    const loadDirectoryFromBackend = async (pathStr) => {
        const clean = String(pathStr || '').trim();
        setFolderLoading(true);
        setFolderStatusMsg('');
        setPlanError('');
        try {
            const body = clean ? { path: clean } : {};
            const r = await fetch('/api/load_directory', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(body),
            });
            if (!r.ok) {
                throw new Error(`HTTP ${r.status}`);
            }
            const data = await r.json();
            const tracks = Array.isArray(data?.tracks) ? data.tracks : (Array.isArray(data) ? data : []);
            if (data?.status === 'error' && tracks.length === 0) {
                setFolderStatusMsg(data.msg || 'No se pudo cargar esa carpeta en el backend local.');
            } else {
                setFolderRecords(tracks);
                setFolderStatusMsg(`✓ ${tracks.length} pistas leídas desde carpeta local.`);
            }
        } catch (err) {
            setFolderStatusMsg(`No se pudo leer la carpeta (${err?.message || err}). En web remota usa Colecciones.`);
        } finally {
            setFolderLoading(false);
        }
    };

    const openFsBrowser = async (startPath = '') => {
        setFsBrowserOpen(true);
        setFsLoading(true);
        try {
            const target = startPath || folderPathInput || '';
            const r = await fetch('/api/listar_subcarpetas?ruta=' + encodeURIComponent(target));
            if (r.ok) {
                const data = await r.json();
                setFsCurrentPath(data.current || target);
                setFsParentPath(data.parent || '');
                setFsFolders(Array.isArray(data.folders) ? data.folders : []);
            }
        } catch (_) {
            setFolderStatusMsg('Explorador de carpetas locales no disponible en servidor remoto.');
        } finally {
            setFsLoading(false);
        }
    };

    const navigateFsBrowser = async (targetPath) => {
        setFsLoading(true);
        try {
            const r = await fetch('/api/listar_subcarpetas?ruta=' + encodeURIComponent(targetPath || ''));
            if (r.ok) {
                const data = await r.json();
                setFsCurrentPath(data.current || targetPath);
                setFsParentPath(data.parent || '');
                setFsFolders(Array.isArray(data.folders) ? data.folders : []);
            }
        } finally {
            setFsLoading(false);
        }
    };

    const recordsToSubmit = useMemo(() => {
        const base = selectionMode === 'manual'
            ? validGenreFilteredTracks.filter((t) => selectedPaths.has(t.path))
            : validGenreFilteredTracks;
        return base.slice(0, 5000).map((t) => t.raw);
    }, [selectionMode, validGenreFilteredTracks, selectedPaths]);

    const handleGenerateSession = async () => {
        setPlanError('');
        if (recordsToSubmit.length < 2) {
            setPlanError('Selecciona al menos 2 pistas válidas (con ruta, duración y género compatible) para planificar una sesión.');
            return;
        }
        const count = Math.max(2, Math.min(100, parseInt(targetCount, 10) || 25));
        let bpmOverride = null;
        if (String(masterBpmOverride).trim() !== '') {
            const parsed = parseFloat(String(masterBpmOverride).replace(',', '.'));
            if (!Number.isFinite(parsed) || parsed <= 50 || parsed > 240) {
                setPlanError('El Master BPM manual debe estar entre 51 y 240.');
                return;
            }
            bpmOverride = parsed;
        }

        setPlanning(true);
        try {
            const r = await fetch('/api/autodj/session', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    genre: selectedGenre,
                    mix_mode: mixMode,
                    records: recordsToSubmit,
                    target_track_count: count,
                    master_bpm_override: bpmOverride,
                    reorder_harmonic: reorderHarmonic,
                    filter_by_genre: genreFilterMode === 'match_session',
                    genre_filter: genreFilterMode === 'tag' && selectedGenreTag ? [selectedGenreTag] : null,
                }),
            });
            const body = await r.json().catch(() => ({}));
            if (!r.ok || body?.status !== 'success' || !body?.data) {
                throw new Error(body?.detail || body?.message || `Error HTTP ${r.status}`);
            }
            setSessionPlan(body.data);
            if (engineRef.current) {
                engineRef.current.loadSession(body.data.tracks || [], body.data.genre || selectedGenre);
            }
        } catch (err) {
            setPlanError(err?.message || 'Error al generar el plan AutoDJ.');
        } finally {
            setPlanning(false);
        }
    };

    const lockedUntilIndex = deckSnapshot?.lockedUntilIndex ?? -1;

    const handleReorderSessionTrack = useCallback((fromIdx, toIdx) => {
        if (fromIdx === toIdx || fromIdx === null || toIdx === null) return;
        if (!sessionPlan || !Array.isArray(sessionPlan.tracks)) return;
        if (fromIdx <= lockedUntilIndex || toIdx <= lockedUntilIndex) return;
        if (fromIdx < 0 || toIdx < 0 || fromIdx >= sessionPlan.tracks.length || toIdx >= sessionPlan.tracks.length) return;

        const copy = [...sessionPlan.tracks];
        const [moved] = copy.splice(fromIdx, 1);
        copy.splice(toIdx, 0, moved);
        const updated = recomputeOrderedTracks(copy, lockedUntilIndex);

        setSessionPlan((prev) => (prev ? { ...prev, tracks: updated } : prev));
        if (engineRef.current) {
            engineRef.current.updateQueue(updated);
        }
    }, [sessionPlan, lockedUntilIndex]);

    const handlePlayOrToggle = () => {
        const eng = engineRef.current;
        if (!eng || !sessionPlan?.tracks?.length) return;
        if (deckSnapshot?.isPlaying) {
            eng.pause();
        } else if (deckSnapshot?.isPaused) {
            eng.resume();
        } else {
            setSetupExpanded(false);
            eng.play(0);
        }
    };

    const handleStop = () => {
        engineRef.current?.stop();
    };

    const handleNextTransition = () => {
        engineRef.current?.triggerNextTransition();
    };

    const handleJumpTrack = (index) => {
        if (!engineRef.current || !sessionPlan?.tracks?.length) return;
        setSetupExpanded(false);
        engineRef.current.play(index);
    };

    const phaseBadgeClass = (phase) => {
        if (phase === 'MEZCLA ACTIVA' || phase === 'EQ SWAP') return 'bg-amber-500/20 text-amber-300 border-amber-500/50';
        if (phase === 'GROOVE' || phase === 'ENTRADA') return 'bg-emerald-500/20 text-emerald-300 border-emerald-500/50';
        if (phase === 'PAUSA') return 'bg-zinc-800 text-zinc-300 border-zinc-600';
        return 'bg-zinc-900 text-zinc-400 border-white/10';
    };

    const renderDecksSection = () => {
        if (!sessionPlan) return null;
        return (
            <div className="flex flex-col gap-4">
                {(sessionPlan.shortfall_reason || (sessionPlan.warnings && sessionPlan.warnings.length > 0)) && (
                    <div className="rounded-xl bg-amber-950/35 border border-amber-500/40 px-4 py-2.5 flex flex-col gap-1 text-xs text-amber-200">
                        {sessionPlan.shortfall_reason && <div>• {sessionPlan.shortfall_reason}</div>}
                        {(sessionPlan.warnings || []).map((w, idx) => (
                            <div key={idx}>• {w}</div>
                        ))}
                    </div>
                )}

                <section className="rounded-2xl bg-[#101014] border border-djzinc-800 p-4 flex flex-col gap-4 shadow-xl">
                    <div className="flex flex-wrap items-center justify-between gap-3">
                        <div className="flex flex-wrap items-center gap-2">
                            <button
                                type="button"
                                onClick={handlePlayOrToggle}
                                className="bw-btn h-10 px-4 bg-cyan-500 text-black font-bold text-xs hover:bg-cyan-400"
                            >
                                {deckSnapshot?.isPlaying ? <Icons.Pause size={15} /> : <Icons.Play size={15} />}
                                <span>
                                    {deckSnapshot?.isPlaying
                                        ? 'Pausar Sesión'
                                        : (deckSnapshot?.isPaused ? 'Reanudar Sesión' : 'Pinchar Sesión en Vivo')}
                                </span>
                            </button>

                            <button
                                type="button"
                                disabled={!deckSnapshot?.isPlaying || deckSnapshot?.isTransitioning || !deckSnapshot?.nextTrack}
                                onClick={handleNextTransition}
                                className="bw-btn bw-btn-ghost h-10 px-3.5 text-xs border border-white/15 disabled:opacity-40"
                            >
                                <Icons.Shuffle size={14} />
                                <span>Mezclar Siguiente Ahora</span>
                            </button>

                            <button
                                type="button"
                                disabled={!deckSnapshot?.isPlaying && !deckSnapshot?.isPaused}
                                onClick={handleStop}
                                className="bw-btn bw-btn-ghost h-10 px-3 text-xs border border-white/15 disabled:opacity-40"
                            >
                                <Icons.Stop size={14} />
                                <span>Detener</span>
                            </button>
                        </div>

                        <div className="flex flex-wrap items-center gap-4">
                            {deckSnapshot?.countdownSec !== null && deckSnapshot?.countdownSec !== undefined && (
                                <div className="px-3 py-1.5 rounded-lg bg-[#09090b] border border-white/10 font-mono text-xs">
                                    {deckSnapshot.isTransitioning ? (
                                        <span className="text-amber-300 font-bold">
                                            TRANSICIÓN EN CURSO ({deckSnapshot.eqSwapped ? 'EQ SWAP OK' : 'BLEND'})
                                        </span>
                                    ) : (
                                        <span className="text-zinc-300">
                                            Próxima mezcla en <strong className="text-cyan-300">{formatTimeSec(deckSnapshot.countdownSec)}</strong>
                                        </span>
                                    )}
                                </div>
                            )}

                            <label className="flex items-center gap-2 text-xs font-mono text-zinc-400">
                                <Icons.Volume size={14} />
                                <input
                                    type="range"
                                    min="0"
                                    max="1"
                                    step="0.02"
                                    value={deckSnapshot?.masterVolume ?? 0.9}
                                    onChange={(e) => engineRef.current?.setMasterVolume(parseFloat(e.target.value))}
                                    className="w-24"
                                />
                            </label>
                        </div>
                    </div>

                    {deckSnapshot?.lastError && (
                        <div className="rounded-lg bg-rose-950/60 border border-rose-500/40 px-3 py-2 text-xs text-rose-200">
                            {deckSnapshot.lastError}
                        </div>
                    )}

                    <div className="grid grid-cols-1 lg:grid-cols-2 gap-3.5">
                        <DeckCard
                            deckId="A"
                            deckState={deckSnapshot?.decks?.A}
                            isPlaying={deckSnapshot?.isPlaying}
                            onSeekCue={(sec, lbl) => engineRef.current?.seekDeckSec('A', sec, lbl)}
                        />
                        <DeckCard
                            deckId="B"
                            deckState={deckSnapshot?.decks?.B}
                            isPlaying={deckSnapshot?.isPlaying}
                            onSeekCue={(sec, lbl) => engineRef.current?.seekDeckSec('B', sec, lbl)}
                        />
                    </div>

                    {/* CONSOLA CENTRAL DE MEZCLA QUIRÚRGICA (EQ 3 BANDAS + FILTRO + FASE BEAT 1) */}
                    <div className="rounded-2xl bg-[#07070b] border border-white/10 p-3.5 flex flex-col gap-3">
                        <div className="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-white/10">
                            <div className="flex flex-wrap items-center gap-2 font-mono text-[11px]">
                                <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md border font-bold ${
                                    deckSnapshot?.isPhaseLocked
                                        ? 'bg-emerald-500/15 border-emerald-500/40 text-emerald-300'
                                        : 'bg-zinc-900 border-zinc-700 text-zinc-400'
                                }`}>
                                    <Icons.Crosshair size={12} />
                                    <span>
                                        {deckSnapshot?.isPhaseLocked
                                            ? `SYNC LOCKED (${Math.round(deckSnapshot?.phaseErrorMs || 0)}ms)`
                                            : `FASE BEAT 1 (${Math.round(deckSnapshot?.phaseErrorMs || 0)}ms)`}
                                    </span>
                                </span>
                                <span className="px-2.5 py-1 rounded-md bg-cyan-500/10 border border-cyan-500/30 text-cyan-200 font-semibold">
                                    {deckSnapshot?.activeActionLabel || 'LISTO EN CABINA'}
                                </span>
                            </div>

                            <button
                                type="button"
                                onClick={() => engineRef.current?.setAutoEqEnabled(!(deckSnapshot?.autoEqEnabled ?? true))}
                                aria-pressed={deckSnapshot?.autoEqEnabled ?? true}
                                className={`px-3 py-1 rounded-lg border font-mono text-[11px] font-semibold flex items-center gap-1.5 transition-colors ${
                                    (deckSnapshot?.autoEqEnabled ?? true)
                                        ? 'bg-violet-500/20 border-violet-400/60 text-violet-200'
                                        : 'bg-zinc-900 border-white/15 text-zinc-400'
                                }`}
                            >
                                <Icons.Sliders size={12} />
                                <span>{(deckSnapshot?.autoEqEnabled ?? true) ? 'Auto-EQ DJ: ON' : 'Auto-EQ DJ: OFF'}</span>
                            </button>
                        </div>

                        <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
                            <MixerChannelStrip deckId="A" deckState={deckSnapshot?.decks?.A} engineRef={engineRef} />
                            <MixerChannelStrip deckId="B" deckState={deckSnapshot?.decks?.B} engineRef={engineRef} />
                        </div>

                        <div className="flex items-center gap-3 px-3 py-2 rounded-xl bg-[#09090b] border border-white/10 font-mono text-[11px]">
                            <span className="text-cyan-400 font-bold">DECK A</span>
                            <div className="relative flex-1 h-2 rounded-full bg-zinc-800">
                                <div
                                    className="absolute top-1/2 -translate-y-1/2 -translate-x-1/2 h-4 w-4 rounded-full bg-cyan-400 border-2 border-black shadow-[0_0_12px_rgba(34,211,238,0.8)] transition-all duration-75"
                                    style={{ left: `${Math.round((deckSnapshot?.crossfader ?? 0) * 100)}%` }}
                                />
                            </div>
                            <span className="text-cyan-400 font-bold">DECK B</span>
                        </div>
                    </div>
                </section>
            </div>
        );
    };

    const renderSetupSection = () => (
        <section className="flex flex-col gap-3">
            {sessionPlan && (
                <div className="flex items-center justify-between px-4 py-2.5 rounded-xl bg-[#101014] border border-djzinc-800">
                    <div className="flex items-center gap-2 text-xs font-mono text-zinc-300">
                        <Icons.Sliders size={14} className="text-cyan-400" />
                        <span>Origen y género ({recordsToSubmit.length} pistas · {activeGenreMeta?.label || selectedGenre})</span>
                    </div>
                    <button
                        type="button"
                        onClick={() => setSetupExpanded((v) => !v)}
                        className="px-2.5 py-1 rounded-md bg-djzinc-900 hover:bg-djzinc-800 border border-djzinc-750 text-[11px] font-mono text-cyan-300"
                    >
                        {setupExpanded ? 'Ocultar configuración' : 'Editar origen y género'}
                    </button>
                </div>
            )}

            {(!sessionPlan || setupExpanded) && (
                <div className="grid grid-cols-1 xl:grid-cols-12 gap-5">
                    {/* PANEL IZQUIERDO: ORIGEN Y LISTADO ESTILO AUDITORÍA */}
                    <section className="xl:col-span-6 rounded-2xl bg-[#101014] border border-djzinc-800 p-4 flex flex-col gap-3.5">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                            <div>
                                <h3 className="text-sm font-semibold text-white">1. Origen y selección de pistas</h3>
                                <p className="text-xs text-zinc-400">
                                    Deduplicación automática por ruta. Elige colección, crate o pistas filtradas por género.
                                </p>
                            </div>
                            <button
                                type="button"
                                onClick={refreshCollectionsFromBackend}
                                className="bw-btn bw-btn-ghost h-8 px-2.5 text-xs border border-white/10"
                                title="Recargar colecciones desde backend"
                            >
                                <Icons.Refresh size={13} />
                                <span>Sincronizar</span>
                            </button>
                        </div>

                        <div className="grid grid-cols-3 gap-1.5 p-1 rounded-xl bg-[#09090b] border border-white/10">
                            {[
                                { id: 'collection', label: 'Colecciones' },
                                { id: 'folder', label: 'Carpeta local' },
                                { id: 'audit', label: `Auditoría (${auditTracks?.length || 0})` },
                            ].map((tab) => (
                                <button
                                    key={tab.id}
                                    type="button"
                                    onClick={() => setSourceType(tab.id)}
                                    className={`py-1.5 px-2 rounded-lg text-xs font-medium transition-colors ${sourceType === tab.id ? 'bg-cyan-500 text-black font-semibold' : 'text-zinc-400 hover:text-white'}`}
                                >
                                    {tab.label}
                                </button>
                            ))}
                        </div>

                        {sourceType === 'collection' && (
                            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                                <label className="flex flex-col gap-1">
                                    <span className="text-[11px] font-mono uppercase tracking-wider text-zinc-400">Colección</span>
                                    <select
                                        value={selectedLibId}
                                        onChange={(e) => setSelectedLibId(e.target.value)}
                                        className="h-9 rounded-lg px-2.5 text-xs border border-white/15 bg-[#09090b] text-white"
                                    >
                                        <option value="__ALL_LIBS__">Todas las colecciones ({libraries.length})</option>
                                        {libraries.map((lib) => (
                                            <option key={lib.id} value={lib.id}>
                                                {lib.name} ({countLibraryTracks(lib)} pistas)
                                            </option>
                                        ))}
                                    </select>
                                </label>

                                <label className="flex flex-col gap-1">
                                    <span className="text-[11px] font-mono uppercase tracking-wider text-zinc-400">Carpeta / Crate</span>
                                    <select
                                        value={selectedFolderId}
                                        disabled={!currentLibrary || folderOptions.length === 0}
                                        onChange={(e) => setSelectedFolderId(e.target.value)}
                                        className="h-9 rounded-lg px-2.5 text-xs border border-white/15 bg-[#09090b] text-white disabled:opacity-50"
                                    >
                                        <option value="__ALL__">Toda la colección</option>
                                        {folderOptions.map((f) => (
                                            <option key={f.id} value={f.id}>
                                                {f.label} ({f.tracks.length})
                                            </option>
                                        ))}
                                    </select>
                                </label>
                            </div>
                        )}

                        {sourceType === 'folder' && (
                            <div className="flex flex-col gap-2">
                                <div className="flex flex-wrap gap-2">
                                    <input
                                        type="text"
                                        value={folderPathInput}
                                        onChange={(e) => setFolderPathInput(e.target.value)}
                                        placeholder="/Ruta/A/Tu/Musica (solo backend local)"
                                        className="flex-1 min-w-[200px] h-9 rounded-lg px-3 text-xs border border-white/15 bg-[#09090b] text-white"
                                    />
                                    <button
                                        type="button"
                                        onClick={() => openFsBrowser()}
                                        className="bw-btn bw-btn-ghost h-9 px-3 text-xs border border-white/15"
                                    >
                                        <Icons.Folder size={14} />
                                        <span>Explorar</span>
                                    </button>
                                    <button
                                        type="button"
                                        disabled={folderLoading}
                                        onClick={() => loadDirectoryFromBackend(folderPathInput)}
                                        className="bw-btn h-9 px-3 text-xs bg-cyan-500 text-black font-semibold hover:bg-cyan-400"
                                    >
                                        {folderLoading ? 'Leyendo...' : 'Cargar carpeta'}
                                    </button>
                                </div>
                                <p className="text-[11px] text-zinc-500">
                                    Nota multiplataforma: las carpetas locales funcionan cuando el motor corre en tu equipo. En web remota usa Colecciones.
                                </p>
                                {folderStatusMsg && (
                                    <div className="text-xs font-mono text-cyan-300 bg-cyan-950/30 border border-cyan-500/30 rounded-lg px-2.5 py-1.5">
                                        {folderStatusMsg}
                                    </div>
                                )}
                            </div>
                        )}

                        <div className="flex flex-wrap items-center justify-between gap-2 pt-1 border-t border-white/5">
                            <div className="flex flex-wrap items-center gap-2 text-xs font-mono">
                                <span className="px-2 py-0.5 rounded bg-emerald-950/60 border border-emerald-500/30 text-emerald-300">
                                    {validTracks.length} válidas
                                </span>
                                {invalidCount > 0 && (
                                    <span className="px-2 py-0.5 rounded bg-zinc-900 border border-white/10 text-zinc-400" title="Registros sin duración o ruta válida">
                                        {invalidCount} omitidas
                                    </span>
                                )}
                                <span className="text-zinc-400">
                                    Selección: <strong className="text-white">{recordsToSubmit.length}</strong>
                                </span>
                            </div>

                            <div className="flex items-center gap-1.5">
                                <button
                                    type="button"
                                    onClick={() => {
                                        setSelectionMode('all');
                                        setSelectedPaths(new Set(validTracks.map((t) => t.path)));
                                    }}
                                    className={`px-2 py-1 rounded text-[11px] border ${selectionMode === 'all' ? 'bg-cyan-500/20 border-cyan-500/50 text-cyan-300' : 'bg-zinc-900 border-white/10 text-zinc-400'}`}
                                >
                                    Toda la selección
                                </button>
                                <button
                                    type="button"
                                    onClick={() => setSelectionMode('manual')}
                                    className={`px-2 py-1 rounded text-[11px] border ${selectionMode === 'manual' ? 'bg-cyan-500/20 border-cyan-500/50 text-cyan-300' : 'bg-zinc-900 border-white/10 text-zinc-400'}`}
                                >
                                    Elegir tracks
                                </button>
                            </div>
                        </div>

                        <div className="flex flex-col gap-2">
                            <div className="flex flex-wrap items-center gap-2">
                                <label className="flex items-center gap-2 flex-1 min-w-[210px]">
                                    <span className="text-[11px] font-mono uppercase tracking-wider text-zinc-400 shrink-0">Género:</span>
                                    <select
                                        value={genreFilterMode === 'tag' ? `tag:${selectedGenreTag}` : genreFilterMode}
                                        onChange={(e) => {
                                            const val = e.target.value;
                                            if (val.startsWith('tag:')) {
                                                setGenreFilterMode('tag');
                                                setSelectedGenreTag(val.slice(4));
                                            } else {
                                                setGenreFilterMode(val);
                                                setSelectedGenreTag('');
                                            }
                                        }}
                                        className="flex-1 h-8 rounded-lg px-2 text-xs border border-white/15 bg-[#09090b] text-white"
                                    >
                                        <option value="all">Todos los géneros ({validTracks.length})</option>
                                        <option value="match_session">
                                            Coincidir con {activeGenreMeta?.label || selectedGenre}
                                        </option>
                                        {availableGenreTags.map((g) => (
                                            <option key={g.norm} value={`tag:${g.label}`}>
                                                Tag: {g.label} ({g.count})
                                            </option>
                                        ))}
                                    </select>
                                </label>
                                {genreFilterMode !== 'all' && (
                                    <button
                                        type="button"
                                        onClick={() => {
                                            setGenreFilterMode('all');
                                            setSelectedGenreTag('');
                                        }}
                                        className="px-2 py-1 rounded text-[11px] bg-zinc-900 border border-white/10 text-zinc-300 hover:text-white"
                                    >
                                        Limpiar filtro
                                    </button>
                                )}
                            </div>

                            <div className="flex items-center gap-2">
                                <div className="relative flex-1">
                                    <Icons.Search size={13} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-zinc-500" />
                                    <input
                                        type="search"
                                        value={trackSearch}
                                        onChange={(e) => setTrackSearch(e.target.value)}
                                        placeholder="Buscar por título, artista, género, BPM o Camelot..."
                                        className="w-full h-8 rounded-lg pl-8 pr-2.5 text-xs border border-white/10 bg-[#09090b] text-white"
                                    />
                                </div>
                                {selectionMode === 'manual' && (
                                    <>
                                        <button
                                            type="button"
                                            onClick={() => setSelectedPaths(new Set(validGenreFilteredTracks.map((t) => t.path)))}
                                            className="px-2 py-1 rounded text-[11px] bg-zinc-900 border border-white/10 text-zinc-300 hover:text-white"
                                        >
                                            Todas
                                        </button>
                                        <button
                                            type="button"
                                            onClick={() => setSelectedPaths(new Set())}
                                            className="px-2 py-1 rounded text-[11px] bg-zinc-900 border border-white/10 text-zinc-400 hover:text-white"
                                        >
                                            Ninguna
                                        </button>
                                    </>
                                )}
                            </div>
                        </div>

                        {/* TABLA ESTILO AUDITORÍA CON CARÁTULAS */}
                        <div className="h-64 overflow-auto rounded-xl border border-djzinc-800 bg-[#0b0b0f] bw-scroll-thin">
                            <table className="w-full text-left border-collapse text-xs">
                                <thead className="sticky top-0 z-10 bg-djzinc-900/95 border-b border-djzinc-800 text-[10.5px] font-mono uppercase text-djzinc-400">
                                    <tr>
                                        <th className="py-2 px-2 w-8 text-center">#</th>
                                        <th className="py-2 px-2.5">Pista</th>
                                        <th className="py-2 px-2 text-center">Género</th>
                                        <th className="py-2 px-2 text-center">BPM</th>
                                        <th className="py-2 px-2 text-center">Key</th>
                                        <th className="py-2 px-2 text-center hidden sm:table-cell">Energía</th>
                                        <th className="py-2 px-2 text-center hidden md:table-cell">Dance</th>
                                        <th className="py-2 px-2 text-center">Dur.</th>
                                    </tr>
                                </thead>
                                <tbody className="divide-y divide-white/5">
                                    {filteredTracks.length === 0 ? (
                                        <tr>
                                            <td colSpan={8} className="py-12 text-center text-xs text-zinc-500">
                                                No hay pistas cargadas en esta fuente.
                                            </td>
                                        </tr>
                                    ) : (
                                        filteredTracks.slice(0, 300).map((t) => {
                                            const checked = selectionMode === 'all' ? t.valid : selectedPaths.has(t.path);
                                            return (
                                                <tr
                                                    key={t.path}
                                                    onClick={() => t.valid && toggleTrackSelection(t.path)}
                                                    className={`select-none transition-colors ${t.valid ? 'cursor-pointer hover:bg-djzinc-850/40' : 'opacity-45 cursor-not-allowed'}`}
                                                >
                                                    <td className="py-1.5 px-2 text-center">
                                                        <input
                                                            type="checkbox"
                                                            checked={checked}
                                                            disabled={!t.valid}
                                                            onChange={() => {}}
                                                            className="accent-djcyan-500 w-3.5 h-3.5 rounded"
                                                        />
                                                    </td>
                                                    <td className="py-1.5 px-2.5 max-w-[210px]">
                                                        <div className="flex items-center gap-2.5">
                                                            <img
                                                                loading="lazy"
                                                                decoding="async"
                                                                src={t.cover}
                                                                alt="cover"
                                                                className="w-9 h-9 rounded bg-djzinc-800 object-cover shrink-0 border border-djzinc-700 shadow-sm"
                                                                onError={(e) => { e.target.onerror = null; e.target.src = DEFAULT_VINYL_SVG; }}
                                                            />
                                                            <div className="flex flex-col min-w-0">
                                                                <span className="font-semibold text-djcyan-400 text-xs truncate">{t.title}</span>
                                                                <span className="text-[10px] text-gray-500 font-mono truncate">{t.artist || t.path}</span>
                                                            </div>
                                                        </div>
                                                    </td>
                                                    <td className="py-1.5 px-2 text-center">
                                                        <span className="px-1.5 py-0.5 rounded text-[10px] font-mono font-bold bg-purple-950/70 text-purple-300 border border-purple-800/60 truncate max-w-[90px] inline-block">
                                                            {t.genre || '--'}
                                                        </span>
                                                    </td>
                                                    <td className="py-1.5 px-2 text-center">
                                                        <span className="ws-bpm text-[12px]">{t.bpm ? t.bpm.toFixed(1) : '--'}</span>
                                                    </td>
                                                    <td className="py-1.5 px-2 text-center" title={getHarmonicKeyDisplay(t.camelot)}>
                                                        <CamelotKeyBadge value={t.camelot} />
                                                    </td>
                                                    <td className="py-1.5 px-2 text-center hidden sm:table-cell">
                                                        <EnergyBar value={t.energy} compact />
                                                    </td>
                                                    <td className="py-1.5 px-2 text-center hidden md:table-cell">
                                                        <DanceBar value={t.danceability} compact />
                                                    </td>
                                                    <td className="py-1.5 px-2 text-center font-mono text-gray-400">
                                                        {t.valid ? formatTimeSec(t.durationSec) : '0:00'}
                                                    </td>
                                                </tr>
                                            );
                                        })
                                    )}
                                </tbody>
                            </table>
                            {filteredTracks.length > 300 && (
                                <div className="px-3 py-2 text-[11px] font-mono text-zinc-500 text-center border-t border-white/5">
                                    Mostrando 300 de {filteredTracks.length} pistas (todas se incluyen en la sesión).
                                </div>
                            )}
                        </div>
                    </section>

                    {/* PANEL DERECHO: GÉNERO Y PARÁMETROS QUIRÚRGICOS */}
                    <section className="xl:col-span-6 rounded-2xl bg-[#101014] border border-djzinc-800 p-4 flex flex-col gap-3.5">
                        <div>
                            <h3 className="text-sm font-semibold text-white">2. Género y estructura de mezcla profesional</h3>
                            <p className="text-xs text-zinc-400">
                                Cada género define compases de fraseo, ventana de mezcla, ecualización y curva de crossfade.
                            </p>
                        </div>

                        <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
                            {genres.map((g) => {
                                const active = g.value === selectedGenre;
                                return (
                                    <button
                                        key={g.value}
                                        type="button"
                                        onClick={() => setSelectedGenre(g.value)}
                                        className={`text-left rounded-xl p-2.5 border transition-all ${active ? 'bg-cyan-500/15 border-cyan-400 shadow-[0_0_16px_rgba(34,211,238,0.18)]' : 'bg-[#09090b] border-white/10 hover:border-white/25'}`}
                                    >
                                        <div className={`text-xs font-semibold truncate ${active ? 'text-cyan-300' : 'text-white'}`}>
                                            {g.label}
                                        </div>
                                        <div className="text-[11px] font-mono text-zinc-400 mt-0.5">
                                            {g.bpm_min}–{g.bpm_max} BPM · {g.phrase_bars}c
                                        </div>
                                    </button>
                                );
                            })}
                        </div>

                        {activeGenreMeta && (
                            <div className="rounded-xl bg-[#09090b] border border-white/10 p-3 flex flex-col gap-2 text-xs">
                                <div className="flex flex-wrap items-center gap-2 font-mono text-[11px]">
                                    <span className="px-2 py-0.5 rounded bg-cyan-950/60 border border-cyan-500/30 text-cyan-300">
                                        Default {activeGenreMeta.default_bpm} BPM
                                    </span>
                                    <span className="px-2 py-0.5 rounded bg-zinc-900 border border-white/10 text-zinc-300">
                                        Frase {activeGenreMeta.phrase_bars}c · Mezcla {activeGenreMeta.transition_bars}c
                                    </span>
                                    <span className="px-2 py-0.5 rounded bg-zinc-900 border border-white/10 text-zinc-300">
                                        Filtro {activeGenreMeta.filter_type} · {activeGenreMeta.crossfade_curve}
                                    </span>
                                    <span className={`px-2 py-0.5 rounded border ${activeGenreMeta.low_cut_swap ? 'bg-emerald-950/60 border-emerald-500/30 text-emerald-300' : 'bg-zinc-900 border-white/10 text-zinc-400'}`}>
                                        {activeGenreMeta.low_cut_swap ? 'Low-Cut Swap' : 'Cruce Orgánico'}
                                    </span>
                                </div>
                                <div className="text-zinc-300 leading-relaxed">
                                    <strong className="text-white">EQ:</strong> {activeGenreMeta.eq_strategy}
                                </div>
                                <div className="text-zinc-400 leading-relaxed">
                                    <strong className="text-zinc-200">Transición:</strong> {activeGenreMeta.transition_style}
                                </div>
                            </div>
                        )}

                        <div className="flex flex-col gap-1.5 pt-1">
                            <span className="text-[11px] font-mono uppercase tracking-wider text-zinc-400">Modo de Sesión (Fraseo y Cues)</span>
                            <div className="grid grid-cols-3 gap-2">
                                {MIX_MODE_OPTIONS.map((opt) => {
                                    const active = mixMode === opt.value;
                                    return (
                                        <button
                                            key={opt.value}
                                            type="button"
                                            onClick={() => setMixMode(opt.value)}
                                            className={`px-2.5 py-2 rounded-xl border text-left transition-all ${
                                                active
                                                    ? 'bg-cyan-500/15 border-cyan-400/70 text-cyan-200'
                                                    : 'bg-[#09090b] border-white/10 text-zinc-400 hover:border-white/25 hover:text-zinc-200'
                                            }`}
                                        >
                                            <div className="text-xs font-bold leading-tight">{opt.label}</div>
                                            <div className="text-[10px] font-mono text-zinc-400 leading-tight mt-0.5">{opt.detail}</div>
                                        </button>
                                    );
                                })}
                            </div>
                        </div>

                        <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5 pt-1">
                            <label className="flex flex-col gap-1">
                                <span className="text-[11px] font-mono uppercase tracking-wider text-zinc-400">Máx. pistas (2–100)</span>
                                <input
                                    type="number"
                                    min={2}
                                    max={100}
                                    value={targetCount}
                                    onChange={(e) => setTargetCount(e.target.value)}
                                    className="w-full h-9 rounded-lg px-2.5 text-xs font-mono border border-white/15 bg-[#09090b] text-white"
                                />
                            </label>

                            <label className="flex flex-col gap-1">
                                <span className="text-[11px] font-mono uppercase tracking-wider text-zinc-400">Master BPM (opcional)</span>
                                <input
                                    type="number"
                                    min={51}
                                    max={240}
                                    step="0.1"
                                    value={masterBpmOverride}
                                    onChange={(e) => setMasterBpmOverride(e.target.value)}
                                    placeholder={activeGenreMeta ? `Auto (${activeGenreMeta.default_bpm})` : 'Auto'}
                                    className="w-full h-9 rounded-lg px-2.5 text-xs font-mono border border-white/15 bg-[#09090b] text-white"
                                />
                            </label>

                            <div className="flex flex-col justify-end">
                                <button
                                    type="button"
                                    onClick={() => setReorderHarmonic((v) => !v)}
                                    aria-pressed={reorderHarmonic}
                                    className={`h-9 px-3 rounded-lg border text-xs font-medium flex items-center justify-center gap-2 ${reorderHarmonic ? 'bg-cyan-500/15 border-cyan-400/60 text-cyan-300' : 'bg-[#09090b] border-white/15 text-zinc-400'}`}
                                >
                                    <Icons.Sparkles size={14} />
                                    <span>{reorderHarmonic ? 'Orden Camelot: ON' : 'Orden Camelot: OFF'}</span>
                                </button>
                            </div>
                        </div>

                        {planError && (
                            <div className="rounded-xl bg-rose-950/60 border border-rose-500/50 px-3 py-2 text-xs text-rose-200">
                                {planError}
                            </div>
                        )}

                        <div className="mt-auto pt-1 flex flex-wrap items-center justify-between gap-3">
                            <div className="flex items-center gap-1.5">
                                {[10, 25, 50, 100].map((n) => (
                                    <button
                                        key={n}
                                        type="button"
                                        onClick={() => setTargetCount(n)}
                                        className={`px-2.5 py-1 rounded-md font-mono text-[11px] border ${Number(targetCount) === n ? 'bg-white text-black border-white font-bold' : 'bg-[#09090b] text-zinc-400 border-white/10 hover:text-white'}`}
                                    >
                                        {n}
                                    </button>
                                ))}
                            </div>
                            <button
                                type="button"
                                disabled={planning || recordsToSubmit.length < 2}
                                onClick={handleGenerateSession}
                                className="bw-btn h-10 px-5 text-xs font-bold uppercase tracking-wider bg-cyan-500 text-black hover:bg-cyan-400 disabled:opacity-40"
                            >
                                <Icons.Zap size={15} />
                                <span>{planning ? 'Calculando mezcla...' : 'Generar Sesión AutoDJ'}</span>
                            </button>
                        </div>
                    </section>
                </div>
            )}
        </section>
    );

    const renderEscaletaSection = () => {
        if (!sessionPlan) return null;
        return (
            <section className="rounded-2xl bg-[#0b0b0f] border border-djzinc-800 overflow-hidden shadow-xl">
                <div className="px-4 py-3 bg-[#101014] border-b border-djzinc-800 flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                        <h3 className="text-sm font-semibold text-white">
                            Escaleta de Sesión — {sessionPlan.genre_label} ({sessionPlan.returned_count} pistas)
                        </h3>
                        <span className="px-2 py-0.5 rounded-full bg-cyan-950/60 border border-cyan-500/30 text-[10px] font-mono text-cyan-300">
                            Arrastra o usa ↑↓ para reordenar en vivo
                        </span>
                    </div>
                    <span className="text-xs font-mono text-zinc-400">
                        {sessionPlan.master_bpm_is_default ? 'Master BPM por defecto del género' : 'Master BPM sincronizado'}
                    </span>
                </div>

                <div className="overflow-x-auto bw-scroll-thin">
                    <table className="w-full text-left border-collapse text-xs">
                        <thead className="sticky top-0 z-10 bg-djzinc-900/95 border-b border-djzinc-800 text-[11px] font-mono uppercase text-djzinc-400">
                            <tr>
                                <th className="py-2.5 px-2.5 w-24">Orden</th>
                                <th className="py-2.5 px-3">Pista</th>
                                <th className="py-2.5 px-2.5">Autor</th>
                                <th className="py-2.5 px-2 text-center">Género</th>
                                <th className="py-2.5 px-2 text-center">BPM / Stretch</th>
                                <th className="py-2.5 px-2 text-center">Key / Armonía</th>
                                <th className="py-2.5 px-2 text-center">Energía</th>
                                <th className="py-2.5 px-2 text-center">Dance</th>
                                <th className="py-2.5 px-2 text-center">Intensidad</th>
                                <th className="py-2.5 px-2 text-center">Positividad</th>
                                <th className="py-2.5 px-2.5 text-center">Cue In → Mix → Out</th>
                                <th className="py-2.5 px-3 text-right">Cabina</th>
                            </tr>
                        </thead>
                        <tbody className="divide-y divide-white/5">
                            {sessionPlan.tracks.map((t, idx) => {
                                const isLive = Boolean(deckSnapshot?.isSessionLive);
                                const isCurrent = isLive && deckSnapshot?.currentIndex === idx;
                                const isTransitionIncoming = isLive && deckSnapshot?.isTransitioning && deckSnapshot?.currentIndex + 1 === idx;
                                const isNext = isLive && !deckSnapshot?.isTransitioning && deckSnapshot?.currentIndex + 1 === idx;
                                const isPlayed = isLive && idx < (deckSnapshot?.currentIndex ?? 0);
                                const canMove = idx > lockedUntilIndex;
                                const isDragging = dragIndex === idx;
                                const isDragOver = dragOverIndex === idx && dragIndex !== null && dragIndex !== idx && canMove;
                                const harm = harmonicBadgeStyle(t.harmonic_to_next);
                                const coverUrl = resolveCoverUrl(t);

                                return (
                                    <tr
                                        key={t.path}
                                        draggable={canMove}
                                        onDragStart={(e) => {
                                            if (!canMove) {
                                                e.preventDefault();
                                                return;
                                            }
                                            setDragIndex(idx);
                                            e.dataTransfer.effectAllowed = 'move';
                                            try { e.dataTransfer.setData('text/plain', String(idx)); } catch (_) {}
                                        }}
                                        onDragOver={(e) => {
                                            if (!canMove || dragIndex === null) return;
                                            e.preventDefault();
                                            e.dataTransfer.dropEffect = 'move';
                                            if (dragOverIndex !== idx) setDragOverIndex(idx);
                                        }}
                                        onDrop={(e) => {
                                            e.preventDefault();
                                            if (canMove && dragIndex !== null && dragIndex !== idx) {
                                                handleReorderSessionTrack(dragIndex, idx);
                                            }
                                            setDragIndex(null);
                                            setDragOverIndex(null);
                                        }}
                                        onDragEnd={() => {
                                            setDragIndex(null);
                                            setDragOverIndex(null);
                                        }}
                                        className={`select-none transition-colors ${isCurrent ? 'bg-djcyan-950/40 border-l-2 border-djcyan-400' : (isTransitionIncoming || isNext ? 'bg-amber-500/5 border-l-2 border-amber-400' : 'hover:bg-djzinc-850/40')} ${isPlayed ? 'opacity-50' : ''} ${isDragging ? 'opacity-40 bg-cyan-950/40' : ''} ${isDragOver ? 'border-t-2 border-cyan-400 bg-cyan-500/15' : ''}`}
                                    >
                                        <td className="py-2 px-2.5 font-mono font-bold text-zinc-300 whitespace-nowrap">
                                            <div className="flex items-center gap-1.5">
                                                {canMove ? (
                                                    <span
                                                        className="cursor-grab active:cursor-grabbing text-zinc-500 hover:text-cyan-300 select-none px-0.5"
                                                        title="Arrastra para reordenar"
                                                    >
                                                        ⋮⋮
                                                    </span>
                                                ) : (
                                                    <Icons.Lock size={12} className="text-zinc-500 shrink-0" />
                                                )}
                                                <span className="text-djzinc-500 text-[11px] w-5 text-right">{t.position}</span>
                                                {canMove && (
                                                    <div className="flex items-center gap-0.5">
                                                        <button
                                                            type="button"
                                                            disabled={idx - 1 <= lockedUntilIndex}
                                                            onClick={() => handleReorderSessionTrack(idx, idx - 1)}
                                                            className="px-1 py-0.5 rounded bg-djzinc-900 border border-djzinc-750 text-[10px] text-zinc-300 hover:text-white disabled:opacity-25"
                                                            title="Subir un puesto"
                                                            aria-label={`Subir pista ${t.position}`}
                                                        >
                                                            ↑
                                                        </button>
                                                        <button
                                                            type="button"
                                                            disabled={idx + 1 >= sessionPlan.tracks.length}
                                                            onClick={() => handleReorderSessionTrack(idx, idx + 1)}
                                                            className="px-1 py-0.5 rounded bg-djzinc-900 border border-djzinc-750 text-[10px] text-zinc-300 hover:text-white disabled:opacity-25"
                                                            title="Bajar un puesto"
                                                            aria-label={`Bajar pista ${t.position}`}
                                                        >
                                                            ↓
                                                        </button>
                                                    </div>
                                                )}
                                            </div>
                                        </td>

                                        <td className="py-2 px-3 max-w-[260px]">
                                            <div className="flex items-center gap-3">
                                                <img
                                                    loading="lazy"
                                                    decoding="async"
                                                    src={coverUrl}
                                                    alt="cover"
                                                    className="w-9 h-9 rounded bg-djzinc-800 object-cover shrink-0 border border-djzinc-700 shadow-sm"
                                                    onError={(e) => { e.target.onerror = null; e.target.src = DEFAULT_VINYL_SVG; }}
                                                />
                                                <div className="flex flex-col min-w-0 text-left">
                                                    <div className="flex items-center gap-1.5 min-w-0">
                                                        {isCurrent && (
                                                            <span className="px-1.5 py-0.2 rounded bg-cyan-500 text-black font-mono text-[9px] font-bold shrink-0">
                                                                AL AIRE
                                                            </span>
                                                        )}
                                                        {isTransitionIncoming && (
                                                            <span className="px-1.5 py-0.2 rounded bg-amber-400 text-black font-mono text-[9px] font-bold shrink-0">
                                                                ENTRANDO
                                                            </span>
                                                        )}
                                                        {isNext && (
                                                            <span className="px-1.5 py-0.2 rounded bg-amber-500/20 border border-amber-400/50 text-amber-300 font-mono text-[9px] font-bold shrink-0">
                                                                SIGUIENTE
                                                            </span>
                                                        )}
                                                        {isPlayed && (
                                                            <span className="px-1.5 py-0.2 rounded bg-zinc-800 text-zinc-400 font-mono text-[9px] shrink-0">
                                                                YA SONÓ
                                                            </span>
                                                        )}
                                                        <span className="font-semibold text-djcyan-400 text-xs truncate" title={t.name}>
                                                            {t.name}
                                                        </span>
                                                        <InlineCopyButton value={t.name} kind="título" />
                                                    </div>
                                                    <span className="text-[10px] text-gray-500 font-mono truncate" title={t.path}>
                                                        {t.path.split(/[\\/]/).pop()}
                                                    </span>
                                                </div>
                                            </div>
                                        </td>

                                        <td className="py-2 px-2.5 text-gray-300 max-w-[160px]" title={t.artist || ''}>
                                            <div className="flex items-center gap-1 min-w-0">
                                                <span className="truncate">{t.artist || '--'}</span>
                                                <InlineCopyButton value={t.artist} kind="autor" />
                                            </div>
                                        </td>

                                        <td className="py-2 px-2 text-center">
                                            <span className="px-1.5 py-0.5 rounded text-[10px] font-mono font-bold bg-purple-950/70 text-purple-300 border border-purple-800/60 truncate max-w-[100px] inline-block shadow-sm">
                                                {t.genre || t.subgenre || '--'}
                                            </span>
                                        </td>

                                        <td className="py-2 px-2 text-center font-mono whitespace-nowrap">
                                            <div className="flex flex-col items-center">
                                                <span className="ws-bpm text-[13px]">{t.synced_bpm}</span>
                                                <span className="text-[9.5px] text-zinc-400">
                                                    {t.genre_bpm ?? '--'}
                                                    {t.tempo_adjust_pct !== null && t.tempo_adjust_pct !== undefined
                                                        ? ` (${t.tempo_adjust_pct >= 0 ? '+' : ''}${t.tempo_adjust_pct}%)`
                                                        : ''}
                                                </span>
                                            </div>
                                        </td>

                                        <td className="py-2 px-2 text-center font-mono whitespace-nowrap" title={getHarmonicKeyDisplay(t.camelot)}>
                                            <div className="flex flex-col items-center gap-1">
                                                <CamelotKeyBadge value={t.camelot} />
                                                {t.harmonic_to_next !== null && (
                                                    <span className={`px-1.5 py-0.2 rounded border text-[9.5px] ${harm.cls}`}>
                                                        {harm.text}
                                                    </span>
                                                )}
                                            </div>
                                        </td>

                                        <td className="py-2 px-2 text-center">
                                            <EnergyBar value={t.energy} compact />
                                        </td>

                                        <td className="py-2 px-2 text-center">
                                            <DanceBar value={t.danceability} compact />
                                        </td>

                                        <td className="py-2 px-2 text-center">
                                            <IntensityBar value={t.intensity} />
                                        </td>

                                        <td className="py-2 px-2 text-center">
                                            <PositivityBar value={t.valence} />
                                        </td>

                                        <td className="py-2 px-2.5 text-center font-mono whitespace-nowrap">
                                            <div className="flex flex-col items-center text-[10.5px] gap-0.5">
                                                <div>
                                                    <span className="text-emerald-300">{formatTimeSec(t.cue_in_sec)}</span>
                                                    <span className="text-zinc-600"> → </span>
                                                    <span className="text-amber-300">{formatTimeSec(t.transition_start_sec)}</span>
                                                    <span className="text-zinc-600"> → </span>
                                                    <span className="text-zinc-300">{formatTimeSec(t.cue_out_sec)}</span>
                                                </div>
                                                {(t.cue_in_label || t.cue_out_label) && (
                                                    <span className="text-[9.5px] text-cyan-300/90 max-w-[180px] truncate">
                                                        {t.cue_in_label || 'Inicio'} → {t.cue_out_label || 'Salida'}
                                                    </span>
                                                )}
                                                {Array.isArray(t.hot_cues) && t.hot_cues.length > 0 && (
                                                    <div className="flex items-center justify-center gap-0.5 pt-0.5">
                                                        {t.hot_cues.slice(0, 8).map((hc) => {
                                                            const fb = NV2_COLORS[(Number(hc.id) - 1) % NV2_COLORS.length] || { color: '#06b6d4' };
                                                            const bg = hc.color || fb.color;
                                                            return (
                                                                <span
                                                                    key={`${t.path}-hc-${hc.id}`}
                                                                    style={{ backgroundColor: bg }}
                                                                    className={`inline-flex items-center justify-center w-3.5 h-3.5 rounded-[3px] text-[8.5px] font-black text-[#050509] leading-none ${
                                                                        hc.role === 'cue_in'
                                                                            ? 'ring-1 ring-emerald-400'
                                                                            : (hc.role === 'cue_out' ? 'ring-1 ring-rose-400' : '')
                                                                    }`}
                                                                    title={`Cue ${hc.id} · ${hc.name} (${formatTimeSec(hc.pos_sec)})`}
                                                                >
                                                                    {hc.id}
                                                                </span>
                                                            );
                                                        })}
                                                    </div>
                                                )}
                                                <span className="text-[9.5px] text-zinc-500">
                                                    {t.eq_low_swap_sec !== null ? `Swap ${formatTimeSec(t.eq_low_swap_sec)} · ` : ''}
                                                    {t.filter_type} · {t.crossfade_curve}
                                                    {t.key_lock && t.reggaeton_edition ? ' · Key Lock' : ''}
                                                </span>
                                                {t.transition_technique && (
                                                    <span
                                                        className="text-[9px] text-amber-300 truncate"
                                                        style={{ maxWidth: '220px' }}
                                                        title={t.vocal_safe_hint || t.transition_technique}
                                                    >
                                                        {t.reggaeton_edition ? `${t.reggaeton_edition === 'extended' ? 'EXTENDED' : 'ORIGINAL'} · ` : ''}
                                                        {t.transition_technique}
                                                    </span>
                                                )}
                                            </div>
                                        </td>

                                        <td className="py-2 px-3 text-right whitespace-nowrap">
                                            <div className="inline-flex items-center gap-1.5">
                                                {isLive && canMove && idx > lockedUntilIndex + 1 && (
                                                    <button
                                                        type="button"
                                                        onClick={() => handleReorderSessionTrack(idx, lockedUntilIndex + 1)}
                                                        className="px-2 py-1 rounded-md bg-amber-500/15 hover:bg-amber-500 hover:text-black border border-amber-500/40 text-[11px] font-mono font-semibold text-amber-300 transition-colors"
                                                        title="Colocar justo después de la pista actual"
                                                    >
                                                        Siguiente
                                                    </button>
                                                )}
                                                <button
                                                    type="button"
                                                    onClick={() => handleJumpTrack(idx)}
                                                    className="px-2.5 py-1 rounded-md bg-djzinc-900 hover:bg-cyan-500 hover:text-black border border-djzinc-750 text-[11px] font-mono font-semibold text-white transition-colors"
                                                >
                                                    Pinchar
                                                </button>
                                            </div>
                                        </td>
                                    </tr>
                                );
                            })}
                        </tbody>
                    </table>
                </div>
            </section>
        );
    };

    return (
        <div className="flex flex-col w-full h-full min-h-0 bg-[#09090b] text-zinc-200 overflow-y-auto bw-scroll-thin">
            {/* CABECERA DE CABINA AUTODJ */}
            <div className="shrink-0 px-4 sm:px-6 py-3.5 border-b border-white/10 bg-[#0c0c10] flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-3 min-w-0">
                    <div className="h-9 w-9 rounded-xl bg-cyan-500/15 border border-cyan-400/40 flex items-center justify-center text-cyan-400 shrink-0">
                        <Icons.Disc size={19} />
                    </div>
                    <div className="min-w-0">
                        <div className="flex items-center gap-2">
                            <h2 className="text-base sm:text-lg font-bold text-white tracking-tight truncate">
                                AutoDJ Quirúrgico
                            </h2>
                            <span className={`px-2 py-0.5 rounded-full text-[10px] font-mono font-bold border ${phaseBadgeClass(deckSnapshot?.phase)}`}>
                                {deckSnapshot?.phase || 'IDLE'}
                            </span>
                        </div>
                        <p className="text-xs text-zinc-400 truncate">
                            Sincronía BPM, fraseo estructurado por género, relevo de graves y ordenación Camelot.
                        </p>
                    </div>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                    {sessionPlan && (
                        <>
                            <div className="px-2.5 py-1 rounded-lg bg-[#141418] border border-white/10 font-mono text-xs text-cyan-300">
                                MASTER {sessionPlan.master_bpm} BPM
                            </div>
                            <div className="px-2.5 py-1 rounded-lg bg-[#141418] border border-white/10 font-mono text-xs text-zinc-300">
                                {sessionPlan.returned_count} pistas · {formatTimeSec(sessionPlan.total_est_sec)}
                            </div>
                        </>
                    )}
                </div>
            </div>

            <div className="flex-1 p-4 sm:p-6 flex flex-col gap-5 max-w-[1600px] w-full mx-auto">
                {/* UNA VEZ COMIENZA/EXISTE SESIÓN: DECKS ENCIMA DE ORIGEN Y GÉNERO */}
                {renderDecksSection()}
                {renderSetupSection()}
                {renderEscaletaSection()}
            </div>

            {/* MODAL EXPLORADOR DE CARPETA LOCAL */}
            {fsBrowserOpen && (
                <div className="fixed inset-0 z-[1300] flex items-center justify-center p-4 bg-black/75 backdrop-blur-sm">
                    <div className="w-full max-w-lg rounded-2xl bg-[#121216] border border-white/15 shadow-2xl overflow-hidden flex flex-col max-h-[80vh]">
                        <div className="px-4 py-3 border-b border-white/10 flex items-center justify-between">
                            <span className="text-sm font-semibold text-white">Seleccionar carpeta de audio local</span>
                            <button type="button" onClick={() => setFsBrowserOpen(false)} className="bw-icon-btn" aria-label="Cerrar">
                                <Icons.Close size={16} />
                            </button>
                        </div>
                        <div className="px-4 py-2 bg-[#09090b] border-b border-white/10 flex items-center gap-2 font-mono text-xs text-cyan-300">
                            {fsParentPath && (
                                <button
                                    type="button"
                                    onClick={() => navigateFsBrowser(fsParentPath)}
                                    className="px-2 py-1 rounded bg-zinc-900 border border-white/15 text-zinc-200 hover:text-white"
                                >
                                    Subir
                                </button>
                            )}
                            <span className="truncate">{fsCurrentPath || '/'}</span>
                        </div>
                        <div className="flex-1 overflow-y-auto p-2 divide-y divide-white/5">
                            {fsLoading ? (
                                <div className="py-8 text-center text-xs text-zinc-400">Cargando carpetas...</div>
                            ) : fsFolders.length === 0 ? (
                                <div className="py-8 text-center text-xs text-zinc-500">Sin subcarpetas en esta ruta.</div>
                            ) : (
                                fsFolders.map((f) => {
                                    const p = f.path || f;
                                    const name = f.name || String(p).split(/[\\/]/).pop();
                                    return (
                                        <button
                                            key={p}
                                            type="button"
                                            onClick={() => navigateFsBrowser(p)}
                                            className="w-full flex items-center gap-2.5 px-3 py-2 text-left text-xs text-zinc-200 hover:bg-white/5 rounded-lg"
                                        >
                                            <Icons.Folder size={15} className="text-cyan-400 shrink-0" />
                                            <span className="truncate">{name}</span>
                                        </button>
                                    );
                                })
                            )}
                        </div>
                        <div className="px-4 py-3 border-t border-white/10 flex justify-end gap-2">
                            <button type="button" onClick={() => setFsBrowserOpen(false)} className="bw-btn bw-btn-ghost h-9 px-3 text-xs">
                                Cancelar
                            </button>
                            <button
                                type="button"
                                onClick={() => {
                                    setFolderPathInput(fsCurrentPath);
                                    setFsBrowserOpen(false);
                                    loadDirectoryFromBackend(fsCurrentPath);
                                }}
                                className="bw-btn h-9 px-4 text-xs bg-cyan-500 text-black font-bold"
                            >
                                Usar esta carpeta
                            </button>
                        </div>
                    </div>
                </div>
            )}
        </div>
    );
};

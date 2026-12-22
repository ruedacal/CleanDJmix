const { useState, useEffect, useMemo, useCallback, useRef } = React;
import { Icons } from '../shell/icons.jsx';
import { DEFAULT_VINYL_SVG, getValidCover } from '../data/constants.js';

const PREFS_STORAGE_KEY = 'bw_recommender_window_prefs';
const SESSION_CHRONO_KEY = 'bw_recommender_session_chrono';

const DEFAULT_PREFS = {
    x: null,
    y: null,
    width: 560,
    height: 680,
    isCollapsed: false,
    isExpanded: false,
};

const loadSessionChrono = () => {
    try {
        const raw = localStorage.getItem(SESSION_CHRONO_KEY);
        if (!raw) return { durationMin: 120, startedAtMs: null, manualReset: false };
        const parsed = JSON.parse(raw);
        if (!parsed || typeof parsed !== 'object') return { durationMin: 120, startedAtMs: null, manualReset: false };
        const dur = Math.max(15, Math.min(600, Math.round(Number(parsed.durationMin) || 120)));
        const started = typeof parsed.startedAtMs === 'number' && Number.isFinite(parsed.startedAtMs) ? parsed.startedAtMs : null;
        return { durationMin: dur, startedAtMs: started, manualReset: Boolean(parsed.manualReset) };
    } catch (_) {
        return { durationMin: 120, startedAtMs: null, manualReset: false };
    }
};

const saveSessionChrono = (chrono) => {
    try {
        localStorage.setItem(SESSION_CHRONO_KEY, JSON.stringify(chrono));
    } catch (_) {}
};

const computeLocalSessionPhase = (elapsedSec, durationMin) => {
    const safeDur = Math.max(15, Math.min(600, Number(durationMin) || 120));
    const safeElapsed = Math.max(0, Number(elapsedSec) || 0);
    const ratio = Math.min(1, safeElapsed / (safeDur * 60));
    const pct = Math.round(ratio * 100);
    if (ratio < 0.22) {
        return { phase: 'inicio', label: 'Inicio', subtitle: 'Warm-Up / Apertura', pct, color: '#34d399', bg: 'rgba(16,185,129,0.16)', border: 'rgba(52,211,153,0.45)' };
    }
    if (ratio < 0.55) {
        return { phase: 'mitad', label: 'Mitad', subtitle: 'Desarrollo / Subida', pct, color: '#38bdf8', bg: 'rgba(56,189,248,0.16)', border: 'rgba(56,189,248,0.45)' };
    }
    if (ratio < 0.84) {
        return { phase: 'explosion', label: 'Explosión', subtitle: 'Hora Punta / Peak Time', pct, color: '#fb7185', bg: 'rgba(244,63,94,0.18)', border: 'rgba(251,113,133,0.55)' };
    }
    return { phase: 'cierre', label: 'Cierre', subtitle: 'Desenlace / Closing', pct, color: '#c084fc', bg: 'rgba(168,85,247,0.18)', border: 'rgba(192,132,252,0.5)' };
};

export const loadRecommenderPrefs = () => {
    try {
        const raw = localStorage.getItem(PREFS_STORAGE_KEY);
        if (!raw) return { ...DEFAULT_PREFS };
        const parsed = JSON.parse(raw);
        if (!parsed || typeof parsed !== 'object') return { ...DEFAULT_PREFS };
        return {
            x: typeof parsed.x === 'number' && Number.isFinite(parsed.x) ? parsed.x : null,
            y: typeof parsed.y === 'number' && Number.isFinite(parsed.y) ? parsed.y : null,
            width: Math.max(320, Math.min(1200, Number(parsed.width) || DEFAULT_PREFS.width)),
            height: Math.max(160, Math.min(1000, Number(parsed.height) || DEFAULT_PREFS.height)),
            isCollapsed: Boolean(parsed.isCollapsed),
            isExpanded: Boolean(parsed.isExpanded),
        };
    } catch (_) {
        return { ...DEFAULT_PREFS };
    }
};

const saveRecommenderPrefs = (prefs) => {
    try {
        localStorage.setItem(PREFS_STORAGE_KEY, JSON.stringify(prefs));
    } catch (_) {}
};

const formatTimeSec = (sec) => {
    const val = Number(sec);
    if (!Number.isFinite(val) || val < 0) return '0:00';
    const whole = Math.floor(val);
    const hrs = Math.floor(whole / 3600);
    const mins = Math.floor((whole % 3600) / 60);
    const rem = whole % 60;
    if (hrs > 0) return `${hrs}:${String(mins).padStart(2, '0')}:${String(rem).padStart(2, '0')}`;
    return `${mins}:${String(rem).padStart(2, '0')}`;
};

const getTrackTitleForCopy = (track) => {
    if (!track || typeof track !== 'object') return '';
    const raw = String(track.title || track.t || '').trim();
    if (raw && raw.toLowerCase() !== 'sin título') return raw;
    const fn = String(track.filename || '').trim();
    if (fn) return fn.replace(/\.[^.]+$/, '').trim();
    const p = String(track.path || '').trim();
    if (p) return (p.split(/[\\/]/).pop() || '').replace(/\.[^.]+$/, '').trim();
    return '';
};

const copyTextReliable = async (text, targetDoc = document) => {
    const value = String(text || '').trim();
    if (!value) return false;
    const win = targetDoc?.defaultView || (typeof window !== 'undefined' ? window : null);

    // Intentar primero Clipboard API en la ventana del clic (in-app o Document PiP) y después host
    for (const nav of [win?.navigator, typeof navigator !== 'undefined' ? navigator : null]) {
        if (nav?.clipboard?.writeText) {
            try {
                await nav.clipboard.writeText(value);
                return true;
            } catch (_) {}
        }
    }

    // Fallback síncrono execCommand sobre el documento activo (HTTP o foco en Serato)
    try {
        const doc = targetDoc || document;
        const ta = doc.createElement('textarea');
        ta.value = value;
        ta.setAttribute('readonly', '');
        ta.style.cssText = 'position:fixed;top:-9999px;left:-9999px;opacity:0;';
        (doc.body || doc.documentElement).appendChild(ta);
        ta.focus({ preventScroll: true });
        ta.select();
        ta.setSelectionRange(0, value.length);
        const ok = doc.execCommand('copy');
        ta.remove();
        if (ok) return true;
    } catch (_) {}
    return false;
};

const CopyTitleButton = ({ track, copiedKey, rowKey, onCopy }) => {
    const titleForCopy = getTrackTitleForCopy(track);
    if (!titleForCopy) return null;
    const isCopied = copiedKey === rowKey;
    return (
        <button
            type="button"
            onClick={(e) => onCopy(track, rowKey, e)}
            className={`shrink-0 inline-flex items-center gap-1 px-2 py-1 rounded-lg border font-mono text-[10px] font-bold cursor-pointer transition-colors ${
                isCopied
                    ? 'bg-emerald-500/20 border-emerald-400/60 text-emerald-300'
                    : 'bg-zinc-900 hover:bg-zinc-800 border-white/15 text-zinc-200 hover:text-white'
            }`}
            title={`Copiar título "${titleForCopy}" para buscar en Serato`}
            aria-label={`Copiar título ${titleForCopy}`}
        >
            {isCopied ? <Icons.Check size={11} /> : <Icons.Copy size={11} />}
            <span>{isCopied ? 'Copiado' : 'Copiar'}</span>
        </button>
    );
};

const SOURCE_BADGES = {
    AUTODJ: { label: 'AUTODJ EN VIVO', cls: 'bg-cyan-500/15 text-cyan-300 border-cyan-500/40' },
    SERATO_LIVE: { label: 'SERATO LIVE', cls: 'bg-purple-500/15 text-purple-300 border-purple-500/40' },
    PRODJLINK: { label: 'PRO DJ LINK', cls: 'bg-blue-500/15 text-blue-300 border-blue-500/40' },
    OS2L: { label: 'VIRTUALDJ / OS2L', cls: 'bg-amber-500/15 text-amber-300 border-amber-500/40' },
    COPILOT: { label: 'COPILOT CABINA', cls: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40' },
    APP_DECK: { label: 'CABINA APP', cls: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40' },
};

export const copyDocumentStylesToWindow = (targetDoc, force = false) => {
    try {
        if (!targetDoc || !targetDoc.head || !targetDoc.body) return;
        if (!force && targetDoc.head.querySelector('[data-bw-pip-ready="1"]')) return;
        const origin = (typeof window !== 'undefined' && window.location?.origin) ? window.location.origin : '';
        targetDoc.documentElement.style.cssText = 'background-color:#06060b;color:#e4e4e7;color-scheme:dark;height:100%;margin:0;padding:0;';
        targetDoc.body.style.cssText = 'margin:0;padding:0;background:#06060b;color:#e4e4e7;height:100vh;width:100vw;overflow:hidden;font-family:Inter,system-ui,-apple-system,sans-serif;';

        if (!targetDoc.head.querySelector('meta[charset]')) {
            const metaCharset = targetDoc.createElement('meta');
            metaCharset.setAttribute('charset', 'utf-8');
            targetDoc.head.appendChild(metaCharset);
        }
        if (origin && !targetDoc.head.querySelector('base')) {
            const baseEl = targetDoc.createElement('base');
            baseEl.href = `${origin}/`;
            targetDoc.head.appendChild(baseEl);
        }

        targetDoc.head.querySelectorAll('[data-bw-pip-css="1"]').forEach((el) => {
            try { el.remove(); } catch (_) {}
        });

        const baseResetStyle = targetDoc.createElement('style');
        baseResetStyle.id = 'bw-pip-base-reset';
        baseResetStyle.setAttribute('data-bw-pip-css', '1');
        baseResetStyle.textContent = `
*,::before,::after{box-sizing:border-box;border-style:solid;border-width:0;border-color:rgba(255,255,255,0.1)}
html,body{margin:0;padding:0;background:#06060b;color:#e4e4e7;font-family:Inter,system-ui,-apple-system,sans-serif;line-height:1.4}
h1,h2,h3,h4,p{margin:0}
button,input{font:inherit;color:inherit;margin:0;padding:0;background:transparent}
button{cursor:pointer}
img,svg{display:block;max-width:100%}
`;
        targetDoc.head.appendChild(baseResetStyle);

        const resolveCssUrls = (rawCss, sheetHref) => {
            if (!rawCss || !origin) return rawCss;
            let baseDir = `${origin}/`;
            try {
                if (sheetHref) baseDir = new URL('.', sheetHref).href;
            } catch (_) {}
            return rawCss.replace(/url\(\s*(['"]?)([^)'"\s]+)\1\s*\)/gi, (full, q, urlVal) => {
                if (!urlVal || /^(?:data:|blob:|https?:|#|\/)/i.test(urlVal)) {
                    if (urlVal && urlVal.startsWith('/') && !urlVal.startsWith('//')) {
                        return `url(${q}${origin}${urlVal}${q})`;
                    }
                    return full;
                }
                try {
                    const absUrl = new URL(urlVal, baseDir).href;
                    return `url(${q}${absUrl}${q})`;
                } catch (_) {
                    return full;
                }
            });
        };

        const inlinedHrefs = new Set();
        Array.from(document.styleSheets || []).forEach((sheet) => {
            try {
                const rules = sheet.cssRules ? Array.from(sheet.cssRules) : null;
                if (rules && rules.length > 0) {
                    const style = targetDoc.createElement('style');
                    style.setAttribute('data-bw-pip-css', '1');
                    style.textContent = resolveCssUrls(rules.map((r) => r.cssText).join('\n'), sheet.href || '');
                    targetDoc.head.appendChild(style);
                    if (sheet.href) inlinedHrefs.add(sheet.href);
                    return;
                }
            } catch (_) {
                // Cross-origin CSSOM read blocked; fallback to fetch/link below
            }

            if (sheet.href) {
                const link = targetDoc.createElement('link');
                link.setAttribute('data-bw-pip-css', '1');
                link.rel = 'stylesheet';
                link.href = sheet.href;
                targetDoc.head.appendChild(link);
                fetch(sheet.href).then((r) => (r.ok ? r.text() : '')).then((txt) => {
                    if (!txt || targetDoc.defaultView?.closed) return;
                    const st = targetDoc.createElement('style');
                    st.setAttribute('data-bw-pip-css', '1');
                    st.textContent = resolveCssUrls(txt, sheet.href);
                    targetDoc.head.appendChild(st);
                }).catch(() => {});
                inlinedHrefs.add(sheet.href);
            } else if (sheet.ownerNode) {
                try {
                    const cloned = sheet.ownerNode.cloneNode(true);
                    cloned.setAttribute('data-bw-pip-css', '1');
                    targetDoc.head.appendChild(cloned);
                } catch (__) {}
            }
        });

        Array.from(document.head?.querySelectorAll('link[rel="stylesheet"]') || []).forEach((linkEl) => {
            if (!linkEl.href || inlinedHrefs.has(linkEl.href)) return;
            const link = targetDoc.createElement('link');
            link.setAttribute('data-bw-pip-css', '1');
            link.rel = 'stylesheet';
            link.href = linkEl.href;
            targetDoc.head.appendChild(link);
        });

        const safetyStyle = targetDoc.createElement('style');
        safetyStyle.id = 'bw-pip-safety-css';
        safetyStyle.setAttribute('data-bw-pip-css', '1');
        safetyStyle.setAttribute('data-bw-pip-ready', '1');
        safetyStyle.textContent = `
.hover\\:bg-emerald-500\\/20:hover{background-color:rgba(16,185,129,0.2)}
.hover\\:bg-zinc-800:hover{background-color:#27272a}
.hover\\:text-white:hover{color:#ffffff}
.hover\\:text-amber-200:hover{color:#fde68a}
::-webkit-scrollbar{width:6px;height:6px}
::-webkit-scrollbar-track{background:rgba(9,9,11,0.5)}
::-webkit-scrollbar-thumb{background:rgba(63,63,70,0.7);border-radius:9999px}
`;
        targetDoc.head.appendChild(safetyStyle);
    } catch (_) {}
};

const RecommenderSurface = ({
    isPipWindow = false,
    isPipSupported = false,
    isCollapsed = false,
    isExpanded = false,
    activeSource = 'APP_DECK',
    currentInfo = null,
    timing = { durationSec: 0, elapsedSec: 0, remainingSec: 0, progressPct: 0 },
    sessionElapsedSec = 0,
    sessionDurationMin = 120,
    sessionPhase = null,
    onChangeSessionDuration,
    onResetSessionChrono,
    recommendations = [],
    totalCandidates = 0,
    loading = false,
    error = '',
    onRefresh,
    onToggleCollapse,
    onToggleExpand,
    onPromoteToPip,
    onDockInApp,
    onMinimize,
    onClose,
    onPlayTrack,
    onHeaderPointerDown,
}) => {
    const sourceMeta = SOURCE_BADGES[activeSource] || SOURCE_BADGES.APP_DECK;
    const urgentRemaining = timing.durationSec > 0 && timing.remainingSec <= 45;
    const currentCover = getValidCover(
        currentInfo?.cover || (currentInfo?.path ? `/cover?path=${encodeURIComponent(currentInfo.path)}&thumb=96` : '')
    );
    const firstRec = recommendations[0] || null;
    const [copiedKey, setCopiedKey] = useState(null);
    const copyTimerRef = useRef(null);

    useEffect(() => () => {
        if (copyTimerRef.current) clearTimeout(copyTimerRef.current);
    }, []);

    const handleCopyTrackTitle = useCallback(async (track, rowKey, event) => {
        if (event) event.stopPropagation();
        const titleToCopy = getTrackTitleForCopy(track);
        if (!titleToCopy) return;
        const targetDoc = event?.currentTarget?.ownerDocument || document;
        const ok = await copyTextReliable(titleToCopy, targetDoc);
        if (ok) {
            setCopiedKey(rowKey);
            if (copyTimerRef.current) clearTimeout(copyTimerRef.current);
            copyTimerRef.current = setTimeout(() => {
                setCopiedKey((prev) => (prev === rowKey ? null : prev));
            }, 1800);
        }
    }, []);

    return (
        <div
            className="w-full h-full flex flex-col overflow-hidden select-none"
            style={{ backgroundColor: '#0a0a11', color: '#e4e4e7' }}
        >
            {/* Cabecera / Barra de arrastre y controles de ventana Always-On-Top */}
            <div
                onPointerDown={!isPipWindow ? onHeaderPointerDown : undefined}
                className="px-3 py-2 border-b border-white/10 flex items-center justify-between gap-2 shrink-0"
                style={{
                    backgroundColor: '#10101a',
                    cursor: isPipWindow ? 'default' : 'grab',
                    touchAction: isPipWindow ? 'auto' : 'none',
                }}
                title={!isPipWindow ? 'Arrastra para mover · Bordes o esquina inferior derecha para redimensionar' : 'Siempre encima de todas las aplicaciones'}
            >
                <div className="flex items-center gap-2 min-w-0 flex-1">
                    <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-emerald-500/15 border border-emerald-500/40 text-emerald-300">
                        <Icons.Compass size={15} />
                    </span>
                    <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-1.5 flex-wrap">
                            <h2 className="font-syne font-bold text-white text-xs sm:text-sm tracking-wide truncate">
                                Recomendador
                            </h2>
                            <span className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded-full border font-mono text-[9px] font-bold ${sourceMeta.cls}`}>
                                <span className="h-1.5 w-1.5 rounded-full animate-pulse" style={{ backgroundColor: 'currentColor' }} />
                                {sourceMeta.label}
                            </span>
                            {isPipWindow ? (
                                <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-full bg-emerald-500/15 border border-emerald-500/40 font-mono text-[9px] font-bold text-emerald-300">
                                    SIEMPRE ENCIMA
                                </span>
                            ) : (
                                <span className="hidden sm:inline-flex items-center gap-1 px-1.5 py-0.5 rounded-full bg-cyan-500/10 border border-cyan-500/30 font-mono text-[9px] font-bold text-cyan-300">
                                    FLOTANTE
                                </span>
                            )}
                        </div>
                    </div>
                </div>

                {/* Controles de ventana: Promover a PiP OS, Refrescar, Contraer/Desplegar, Expandir, Minimizar al Dock, Cerrar */}
                <div data-no-drag="true" className="flex items-center gap-1 shrink-0" onPointerDown={(e) => e.stopPropagation()}>
                    {!isPipWindow && isPipSupported && onPromoteToPip && (
                        <button
                            type="button"
                            onClick={onPromoteToPip}
                            className="inline-flex items-center gap-1 px-2 py-1 rounded-md bg-emerald-500/15 hover:bg-emerald-500/20 border border-emerald-500/40 text-emerald-300 font-mono text-[10px] font-bold cursor-pointer"
                            title="Fijar ventana siempre por encima de todas las aplicaciones (Serato, Chrome, etc.)"
                        >
                            <Icons.Pin size={12} />
                            <span className="hidden sm:inline">Sobre Apps</span>
                        </button>
                    )}

                    {isPipWindow && onDockInApp && (
                        <button
                            type="button"
                            onClick={onDockInApp}
                            className="inline-flex items-center gap-1 px-2 py-1 rounded-md bg-zinc-900 hover:bg-zinc-800 border border-white/10 text-zinc-300 font-mono text-[10px] cursor-pointer"
                            title="Volver a acoplar dentro de la pestaña de BeatWave PRO"
                        >
                            <Icons.External size={12} />
                            <span className="hidden sm:inline">En App</span>
                        </button>
                    )}

                    <button
                        type="button"
                        onClick={onRefresh}
                        disabled={loading}
                        className="p-1.5 rounded-md bg-zinc-900 hover:bg-zinc-800 border border-white/10 text-cyan-300 cursor-pointer disabled:opacity-50"
                        title="Recalcular Top 10 recomendaciones"
                        aria-label="Refrescar recomendaciones"
                    >
                        <Icons.Refresh size={13} className={loading ? 'animate-spin' : ''} />
                    </button>

                    <button
                        type="button"
                        onClick={onToggleCollapse}
                        className="inline-flex items-center gap-1 px-1.5 py-1 rounded-md bg-zinc-900 hover:bg-zinc-800 border border-white/10 text-zinc-200 font-mono text-[10px] font-bold cursor-pointer"
                        title={isCollapsed ? 'Desplegar lista de 10 temas' : 'Contraer a vista compacta'}
                        aria-label={isCollapsed ? 'Desplegar recomendador' : 'Contraer recomendador'}
                    >
                        {isCollapsed ? <Icons.ChevronDown size={14} /> : <Icons.ChevronUp size={14} />}
                        <span className="hidden sm:inline">{isCollapsed ? 'Desplegar' : 'Contraer'}</span>
                    </button>

                    <button
                        type="button"
                        onClick={onToggleExpand}
                        className={`inline-flex items-center gap-1 px-1.5 py-1 rounded-md border font-mono text-[10px] font-bold cursor-pointer ${
                            isExpanded
                                ? 'bg-cyan-500/20 border-cyan-500/50 text-cyan-200'
                                : 'bg-zinc-900 hover:bg-zinc-800 border-white/10 text-zinc-200'
                        }`}
                        title={isExpanded ? 'Restaurar tamaño normal' : 'Expandir ventana (más ancha y alta)'}
                        aria-label={isExpanded ? 'Restaurar tamaño' : 'Expandir ventana'}
                    >
                        {isExpanded ? <Icons.ZoomOut size={13} /> : <Icons.ZoomIn size={13} />}
                        <span className="hidden md:inline">{isExpanded ? 'Normal' : 'Expandir'}</span>
                    </button>

                    <button
                        type="button"
                        onClick={onMinimize}
                        className="p-1.5 rounded-md bg-zinc-900 hover:bg-zinc-800 border border-white/10 text-amber-300 hover:text-amber-200 cursor-pointer"
                        title="Minimizar al dock de la aplicación (puedes volver a levantarlo cuando quieras)"
                        aria-label="Minimizar recomendador"
                    >
                        <Icons.Minus size={14} />
                    </button>

                    <button
                        type="button"
                        onClick={onClose}
                        className="p-1.5 rounded-md bg-zinc-900 hover:bg-red-950/60 border border-white/10 text-zinc-400 hover:text-white cursor-pointer"
                        title="Cerrar recomendador (ESC)"
                        aria-label="Cerrar recomendador"
                    >
                        <Icons.Close size={14} />
                    </button>
                </div>
            </div>

            {/* Barra de Cronómetro de Sesión, Duración Aproximada y Fase (Inicio / Mitad / Explosión / Cierre) */}
            <div
                className="px-3 py-1.5 border-b border-white/10 flex flex-wrap items-center justify-between gap-2 shrink-0 font-mono"
                style={{ backgroundColor: '#090910' }}
            >
                <div className="flex items-center gap-2">
                    <span className="text-[10px] uppercase text-zinc-400">Sesión:</span>
                    <span
                        aria-label="Cronómetro de sesión"
                        className="text-xs font-black text-white tabular-nums px-1.5 py-0.5 rounded bg-black/60 border border-white/10"
                    >
                        {formatTimeSec(sessionElapsedSec)}
                    </span>
                    <button
                        type="button"
                        onClick={onResetSessionChrono}
                        title="Reiniciar cronómetro de sesión a 0:00"
                        aria-label="Reiniciar crono de sesión"
                        className="p-1 rounded bg-zinc-900 hover:bg-zinc-800 border border-white/10 text-zinc-400 hover:text-cyan-300 cursor-pointer"
                    >
                        <Icons.Refresh size={11} />
                    </button>
                </div>

                <div className="flex items-center gap-2">
                    <label className="flex items-center gap-1 text-[10px] text-zinc-400">
                        <span>Duración:</span>
                        <input
                            type="number"
                            min={15}
                            max={600}
                            step={5}
                            aria-label="Duración aproximada de sesión en minutos"
                            value={sessionDurationMin}
                            onChange={(e) => onChangeSessionDuration && onChangeSessionDuration(e.target.value)}
                            className="w-14 px-1.5 py-0.5 rounded bg-black/70 border border-white/15 text-white text-[11px] font-bold text-center tabular-nums outline-none"
                        />
                        <span className="text-zinc-500">min</span>
                    </label>

                    {sessionPhase && (
                        <span
                            className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-black uppercase"
                            style={{
                                color: sessionPhase.color,
                                backgroundColor: sessionPhase.bg,
                                border: `1px solid ${sessionPhase.border}`,
                            }}
                            title={`${sessionPhase.subtitle} (${sessionPhase.pct}% de la sesión)`}
                        >
                            <span>{sessionPhase.label}</span>
                            <span style={{ opacity: 0.85 }}>{sessionPhase.pct}%</span>
                        </span>
                    )}
                </div>
            </div>

            {/* Bloque Pista Sonando Ahora + Tiempo Restante */}
            {currentInfo ? (
                <div className="px-3 py-2.5 border-b border-white/10 shrink-0" style={{ backgroundColor: '#0d0d16' }}>
                    <div className="flex items-center justify-between gap-2.5 flex-wrap">
                        <div className="flex items-center gap-2.5 min-w-0 flex-1">
                            <div
                                className="relative h-11 w-11 rounded-lg overflow-hidden border border-cyan-500/40 bg-black shrink-0 shadow"
                                style={{ width: '44px', height: '44px', flexShrink: 0, overflow: 'hidden', borderRadius: '8px' }}
                            >
                                <img
                                    src={currentCover}
                                    alt={currentInfo.title || 'Carátula actual'}
                                    className="h-full w-full object-cover"
                                    style={{ width: '44px', height: '44px', objectFit: 'cover', display: 'block' }}
                                    onError={(e) => {
                                        e.target.onerror = null;
                                        e.target.src = DEFAULT_VINYL_SVG;
                                    }}
                                />
                                <span className="absolute bottom-0.5 right-0.5 h-2 w-2 rounded-full bg-emerald-400 border border-black animate-pulse" />
                            </div>

                            <div className="min-w-0 flex-1">
                                <div className="flex items-center gap-1.5">
                                    <span className="text-[9px] font-mono uppercase tracking-wider text-emerald-400 font-bold">
                                        Sonando ahora
                                    </span>
                                    {currentInfo.genre && currentInfo.genre.toLowerCase() !== 'desconocido' && !isCollapsed && (
                                        <span className="px-1.5 py-0.5 rounded bg-zinc-800 text-zinc-300 font-mono text-[9px] truncate max-w-[140px]">
                                            {currentInfo.subgenre && currentInfo.subgenre !== currentInfo.genre
                                                ? `${currentInfo.genre} · ${currentInfo.subgenre}`
                                                : currentInfo.genre}
                                        </span>
                                    )}
                                </div>
                                <div className="font-bold text-white text-xs sm:text-sm truncate">
                                    {currentInfo.title || 'Pista en reproducción'}
                                </div>
                                <div className="flex flex-wrap items-center gap-1.5 text-[11px] font-mono text-zinc-400">
                                    <span className="truncate max-w-[140px] text-zinc-300">{currentInfo.artist || 'Desconocido'}</span>
                                    <span className="text-white font-bold">
                                        {currentInfo.effective_bpm || currentInfo.bpm ? `${Number(currentInfo.effective_bpm || currentInfo.bpm).toFixed(1)}` : '--'} BPM
                                    </span>
                                    <span
                                        className="px-1.5 py-0.5 rounded font-bold text-[10px] bg-black/60 border"
                                        style={{
                                            color: currentInfo.camelot_color || '#22d3ee',
                                            borderColor: `${currentInfo.camelot_color || '#22d3ee'}55`,
                                        }}
                                    >
                                        {currentInfo.camelot || '--'}
                                    </span>
                                    {!isCollapsed && currentInfo.mood && (
                                        <span className="px-1.5 py-0.5 rounded bg-purple-500/15 text-purple-300 border border-purple-500/40 text-[9px]">
                                            {currentInfo.mood}
                                        </span>
                                    )}
                                    {!isCollapsed && (
                                        <>
                                            <span className="text-[10px] text-amber-300">E {currentInfo.energy ?? currentInfo.e ?? '--'}%</span>
                                            <span className="text-[10px] text-cyan-300">D {currentInfo.danceability ?? currentInfo.dance ?? '--'}%</span>
                                        </>
                                    )}
                                </div>
                            </div>
                        </div>

                        {/* Tiempo restante */}
                        <div
                            className="flex flex-col items-end justify-center shrink-0 px-2.5 py-1.5 rounded-lg bg-black/50 border border-white/10"
                            style={{ minWidth: '108px' }}
                        >
                            <div className="flex items-center gap-1 font-mono text-[9px] uppercase text-zinc-400">
                                <Icons.Clock size={11} className={urgentRemaining ? 'text-amber-400' : 'text-cyan-400'} />
                                <span>Restante</span>
                            </div>
                            <div className={`font-mono font-black text-lg tabular-nums leading-tight ${urgentRemaining ? 'text-amber-400' : 'text-emerald-300'}`}>
                                -{formatTimeSec(timing.remainingSec)}
                            </div>
                            <div className="text-[9px] font-mono text-zinc-500 tabular-nums">
                                {formatTimeSec(timing.elapsedSec)} / {timing.durationSec > 0 ? formatTimeSec(timing.durationSec) : '--:--'}
                            </div>
                        </div>
                    </div>

                    <div
                        style={{
                            marginTop: '8px',
                            height: '7px',
                            width: '100%',
                            borderRadius: '9999px',
                            backgroundColor: '#1e293b',
                            border: '1px solid rgba(255,255,255,0.08)',
                            overflow: 'hidden',
                        }}
                    >
                        <div
                            style={{
                                height: '100%',
                                width: `${Math.min(100, Math.max(0, timing.progressPct))}%`,
                                minWidth: timing.elapsedSec > 0 ? '4px' : '0px',
                                background: urgentRemaining
                                    ? 'linear-gradient(90deg, #f59e0b, #ef4444)'
                                    : 'linear-gradient(90deg, #22d3ee, #34d399)',
                                transition: 'width 400ms linear',
                            }}
                        />
                    </div>
                </div>
            ) : (
                <div className="px-3 py-3 border-b border-white/10 text-xs font-mono text-zinc-400 shrink-0" style={{ backgroundColor: '#0d0d16' }}>
                    Esperando detección de pista activa en reproducción...
                </div>
            )}

            {/* Modo CONTRAÍDO: Vista ultracompacta con #1 siguiente tema + botón desplegar */}
            {isCollapsed ? (
                <div className="p-2.5 bg-[#05050a] flex items-center justify-between gap-2 min-w-0">
                    {firstRec ? (
                        <div className="flex items-center gap-2 min-w-0 flex-1">
                            <span className="px-1.5 py-0.5 rounded bg-cyan-500/15 border border-cyan-500/30 font-mono text-[10px] font-black text-cyan-300 shrink-0">
                                #1
                            </span>
                            <img
                                src={getValidCover(firstRec.cover || (firstRec.path ? `/cover?path=${encodeURIComponent(firstRec.path)}&thumb=96` : ''))}
                                alt={firstRec.title}
                                className="h-8 w-8 rounded object-cover border border-white/15 shrink-0"
                                style={{ width: '32px', height: '32px', objectFit: 'cover', flexShrink: 0, borderRadius: '4px' }}
                                onError={(e) => {
                                    e.target.onerror = null;
                                    e.target.src = DEFAULT_VINYL_SVG;
                                }}
                            />
                            <div className="min-w-0 flex-1 font-mono">
                                <div className="text-xs font-bold text-white truncate">
                                    {firstRec.title} · <span className="text-zinc-400 font-normal">{firstRec.artist}</span>
                                </div>
                                <div className="text-[10px] text-emerald-300 truncate">
                                    {firstRec.camelot || '--'} · {firstRec.bpm ? `${Number(firstRec.bpm).toFixed(1)} BPM` : '--'} · {firstRec.dj_placement}
                                </div>
                            </div>
                        </div>
                    ) : (
                        <span className="text-xs font-mono text-zinc-500">Sin sugerencias todavía</span>
                    )}
                    <div className="flex items-center gap-1.5 shrink-0">
                        {firstRec && (
                            <CopyTitleButton
                                track={firstRec}
                                copiedKey={copiedKey}
                                rowKey={firstRec.id || firstRec.path || `${firstRec.title}-collapsed`}
                                onCopy={handleCopyTrackTitle}
                            />
                        )}
                        <button
                            type="button"
                            onClick={onToggleCollapse}
                            className="shrink-0 px-2.5 py-1 rounded-md bg-cyan-500/15 hover:bg-cyan-500/20 border border-cyan-500/40 text-cyan-200 font-mono text-[10px] font-bold cursor-pointer"
                        >
                            Ver 10 temas
                        </button>
                    </div>
                </div>
            ) : (
                /* Modo NORMAL / EXPANDIDO: Listado completo de los 10 temas */
                <>
                    <div className="flex-1 overflow-y-auto p-2.5 sm:p-3 space-y-2 bg-[#05050a]">
                        <div className="flex items-center justify-between gap-2 px-1">
                            <span className="font-mono text-[10px] uppercase tracking-wider text-zinc-400 font-bold">
                                Listado en vivo ({recommendations.length} / 10 temas)
                            </span>
                            <span className="text-[10px] font-mono text-zinc-500 hidden sm:inline">
                                Ajusta bordes/esquina o pulsa Expandir
                            </span>
                        </div>

                        {error && (
                            <div className="p-2.5 rounded-xl bg-red-950/40 border border-red-500/40 text-xs font-mono text-red-300">
                                {error}
                            </div>
                        )}

                        {loading && recommendations.length === 0 ? (
                            <div className="py-10 text-center font-mono text-xs text-cyan-300">
                                Analizando sesión en vivo y calculando Top 10 recomendaciones...
                            </div>
                        ) : recommendations.length === 0 ? (
                            <div className="py-10 text-center font-mono text-xs text-zinc-500">
                                No hay suficientes pistas locales en tu colección o carpeta cargada para recomendar.
                            </div>
                        ) : (
                            recommendations.map((rec, idx) => {
                                const recCover = getValidCover(rec.cover || (rec.path ? `/cover?path=${encodeURIComponent(rec.path)}&thumb=96` : ''));
                                const camColor = rec.camelot_color || '#22d3ee';
                                const pitchSign = Number(rec.pitch_pct) > 0 ? `+${rec.pitch_pct}%` : `${rec.pitch_pct ?? 0}%`;
                                const rowKey = rec.id || rec.path || `${rec.title}-${idx}`;

                                return (
                                    <div
                                        key={rowKey}
                                        className="rounded-xl bg-[#0e0e18] hover:bg-[#151524] border border-white/10 hover:border-cyan-500/50 transition-all p-2.5 flex flex-col gap-1.5"
                                    >
                                        <div className="flex items-center justify-between gap-2">
                                            <div className="flex items-center gap-2.5 min-w-0 flex-1">
                                                <span className="w-5 text-center font-mono text-xs font-black text-cyan-300 shrink-0">
                                                    #{idx + 1}
                                                </span>
                                                <img
                                                    src={recCover}
                                                    alt={rec.title || 'Carátula'}
                                                    loading="lazy"
                                                    decoding="async"
                                                    className="h-10 w-10 rounded-lg object-cover border border-white/15 bg-black shrink-0"
                                                    style={{ width: '40px', height: '40px', objectFit: 'cover', flexShrink: 0, borderRadius: '8px' }}
                                                    onError={(e) => {
                                                        e.target.onerror = null;
                                                        e.target.src = DEFAULT_VINYL_SVG;
                                                    }}
                                                />
                                                <div className="min-w-0 flex-1">
                                                    <div className="flex items-center gap-1.5 min-w-0">
                                                        <span className="font-bold text-white text-xs sm:text-sm truncate">
                                                            {rec.title}
                                                        </span>
                                                        <span className="shrink-0 px-1.5 py-0.5 rounded bg-emerald-500/15 border border-emerald-500/40 font-mono text-[10px] font-bold text-emerald-300">
                                                            {rec.match_score}%
                                                        </span>
                                                    </div>
                                                    <div className="text-[11px] font-mono text-zinc-400 truncate">
                                                        {rec.artist}
                                                    </div>
                                                </div>
                                            </div>

                                            <div className="flex items-center gap-1.5 shrink-0">
                                                <CopyTitleButton
                                                    track={rec}
                                                    copiedKey={copiedKey}
                                                    rowKey={rowKey}
                                                    onCopy={handleCopyTrackTitle}
                                                />
                                                {onPlayTrack && rec.path && (
                                                    <button
                                                        type="button"
                                                        onClick={() => onPlayTrack(rec, 0, true)}
                                                        className="shrink-0 inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-cyan-500/15 hover:bg-cyan-500/20 border border-cyan-500/40 text-cyan-200 font-mono text-[10px] font-bold cursor-pointer"
                                                        title="Preescuchar pista en deck de cabina"
                                                    >
                                                        <Icons.Play size={11} />
                                                        <span className="hidden sm:inline">Escuchar</span>
                                                    </button>
                                                )}
                                            </div>
                                        </div>

                                        <div className="flex flex-wrap items-center gap-1.5 font-mono text-[10px]">
                                            <span
                                                className="px-1.5 py-0.5 rounded bg-black/70 border font-bold"
                                                style={{ color: camColor, borderColor: `${camColor}66` }}
                                                title={rec.harmonic_badge || 'Compatibilidad armónica'}
                                            >
                                                {rec.camelot || '--'}
                                                {rec.harmonic_badge ? ` · ${rec.harmonic_badge}` : ''}
                                            </span>

                                            <span className="px-1.5 py-0.5 rounded bg-zinc-900 border border-white/10 text-white font-bold tabular-nums">
                                                {rec.bpm ? `${Number(rec.bpm).toFixed(1)} BPM` : '-- BPM'}
                                                {rec.bpm && Math.abs(Number(rec.pitch_pct) || 0) >= 0.05 ? (
                                                    <span className="ml-1 text-[9px] text-zinc-400">({pitchSign})</span>
                                                ) : null}
                                            </span>

                                            <span className="px-1.5 py-0.5 rounded bg-amber-500/10 border border-amber-500/30 text-amber-300 font-semibold tabular-nums">
                                                Energy {rec.energy ?? '--'}%
                                            </span>

                                            <span className="px-1.5 py-0.5 rounded bg-cyan-500/10 border border-cyan-500/30 text-cyan-300 font-semibold tabular-nums">
                                                Danzability {rec.danceability ?? '--'}%
                                            </span>

                                            <span className="px-1.5 py-0.5 rounded bg-purple-500/15 border border-purple-500/40 text-purple-200 font-semibold">
                                                Mood: {rec.mood || 'Groove'}
                                            </span>
                                            {rec.phase_fit && (
                                                <span
                                                    className="px-1.5 py-0.5 rounded font-bold"
                                                    style={{
                                                        color: sessionPhase?.color || '#34d399',
                                                        backgroundColor: sessionPhase?.bg || 'rgba(16,185,129,0.14)',
                                                        border: `1px solid ${sessionPhase?.border || 'rgba(52,211,153,0.4)'}`,
                                                    }}
                                                >
                                                    {rec.phase_fit}
                                                </span>
                                            )}
                                        </div>

                                        <div className="px-2 py-1.5 rounded-lg bg-black/50 border border-white/10 text-[10px] font-mono text-zinc-200 flex items-start gap-1.5">
                                            <span className="shrink-0 text-emerald-400 font-bold uppercase text-[9px] mt-0.5">
                                                Dónde ponerla:
                                            </span>
                                            <span className="text-zinc-200 leading-snug">
                                                {rec.dj_placement}
                                            </span>
                                        </div>
                                    </div>
                                );
                            })
                        )}
                    </div>

                    <div className="px-3 py-2 border-t border-white/10 flex items-center justify-between gap-2 text-[10px] font-mono text-zinc-400 shrink-0" style={{ backgroundColor: '#10101a' }}>
                        <span className="truncate">
                            {totalCandidates ? `${totalCandidates} pistas evaluadas` : 'Cabina en vivo'}
                        </span>
                        <span className="text-zinc-500 hidden sm:inline">
                            Arrastra bordes o esquina ◢ para ajustar tamaño
                        </span>
                    </div>
                </>
            )}
        </div>
    );
};

export const RecommenderModal = ({
    isOpen,
    onClose,
    onMinimize,
    activePipWindow = null,
    onClearPipWindow = null,
    onRequestPipWindow = null,
    liveSession = null,
    getLiveTiming = null,
    candidateTracks = [],
    onPlayTrack = null,
}) => {
    const [loading, setLoading] = useState(false);
    const [error, setError] = useState('');
    const [payload, setPayload] = useState(null);
    const [tickNow, setTickNow] = useState(() => Date.now());
    const [prefs, setPrefs] = useState(() => loadRecommenderPrefs());
    const [chrono, setChrono] = useState(() => loadSessionChrono());
    const [durationInput, setDurationInput] = useState(() => String(loadSessionChrono().durationMin));
    const [viewport, setViewport] = useState(() => ({
        w: typeof window !== 'undefined' ? window.innerWidth : 1280,
        h: typeof window !== 'undefined' ? window.innerHeight : 800,
    }));

    const lastFetchedKeyRef = useRef('');
    const fetchingRef = useRef(false);
    const preExpandRef = useRef({ width: prefs.width, height: prefs.height });
    const pipRootRef = useRef(null);
    const pipMountRef = useRef(null);
    const pipActionRef = useRef('');

    const isPipSupported = useMemo(
        () => typeof window !== 'undefined' && Boolean(window.documentPictureInPicture?.requestWindow),
        []
    );
    const isPipActive = Boolean(activePipWindow && !activePipWindow.closed);

    const activeSource = ((payload?.is_djing && payload?.source) || liveSession?.source || 'APP_DECK').toUpperCase();
    const isExternalLiveSource = !['AUTODJ', 'APP_DECK'].includes(activeSource);
    const activeTrack = (() => {
        if (isExternalLiveSource && payload?.is_djing && payload?.current_track) {
            return payload.current_track;
        }
        const clientCur = liveSession?.currentTrack;
        const srvCur = payload?.is_djing ? payload?.current_track : null;
        if (clientCur && srvCur) {
            const clientId = String(clientCur.path || clientCur.filepath || clientCur.f || clientCur.title || clientCur.t || '').toLowerCase();
            const srvId = String(srvCur.path || srvCur.filepath || srvCur.title || '').toLowerCase();
            if (clientId && clientId === srvId) return srvCur;
        }
        return clientCur || srvCur || null;
    })();

    const effectiveSessionStartMs = useMemo(() => {
        const seratoStartSec = payload?.session_context?.serato_session_started_at;
        if (!chrono.manualReset && seratoStartSec && Number.isFinite(Number(seratoStartSec))) {
            const candidateMs = Number(seratoStartSec) * 1000;
            if (candidateMs > 0 && candidateMs <= Date.now() + 5000) {
                return candidateMs;
            }
        }
        return chrono.startedAtMs || Date.now();
    }, [payload, chrono]);

    const sessionElapsedSec = useMemo(
        () => Math.max(0, Math.floor((tickNow - effectiveSessionStartMs) / 1000)),
        [tickNow, effectiveSessionStartMs]
    );

    const sessionPhaseInfo = useMemo(
        () => computeLocalSessionPhase(sessionElapsedSec, chrono.durationMin),
        [sessionElapsedSec, chrono.durationMin]
    );

    useEffect(() => {
        if (isOpen && !chrono.startedAtMs) {
            setChrono((prev) => {
                if (prev.startedAtMs) return prev;
                const next = { ...prev, startedAtMs: Date.now() };
                saveSessionChrono(next);
                return next;
            });
        }
    }, [isOpen, chrono.startedAtMs]);

    useEffect(() => {
        saveSessionChrono(chrono);
    }, [chrono]);

    const handleResetSessionChrono = useCallback(() => {
        const now = Date.now();
        setChrono((prev) => ({ ...prev, startedAtMs: now, manualReset: true }));
    }, []);

    const handleChangeSessionDuration = useCallback((rawVal) => {
        setDurationInput(String(rawVal ?? ''));
        const parsed = parseInt(String(rawVal || ''), 10);
        if (!Number.isFinite(parsed) || parsed < 10 || parsed > 600) return;
        setChrono((prev) => ({ ...prev, durationMin: parsed }));
    }, []);

    const activeSignature = useMemo(() => {
        if (!activeTrack) return '';
        const p = activeTrack.path || activeTrack.filepath || activeTrack.f || '';
        const t = activeTrack.title || activeTrack.t || '';
        const a = activeTrack.artist || activeTrack.a || '';
        return `${activeSource}|${p}|${t}|${a}|${sessionPhaseInfo.phase}|${chrono.durationMin}`;
    }, [activeSource, activeTrack, sessionPhaseInfo.phase, chrono.durationMin]);

    const fetchRecommendations = useCallback(async (force = false, silent = false) => {
        if (!isOpen) return;
        if (!force && fetchingRef.current) return;
        if (silent && fetchingRef.current) return;
        fetchingRef.current = true;
        if (!silent) setLoading(true);
        setError('');
        try {
            const clientTiming = typeof getLiveTiming === 'function' ? (getLiveTiming() || {}) : {};
            const liveClientSource = (liveSession?.source || '').toUpperCase();
            const sendClientTrack = Boolean(
                liveSession?.isDjing
                && liveSession?.currentTrack
                && (liveClientSource === 'AUTODJ' || liveClientSource === 'APP_DECK')
            );
            const reqTrack = sendClientTrack
                ? {
                    ...liveSession.currentTrack,
                    is_playing: true,
                    source: liveClientSource,
                    elapsed_sec: clientTiming.elapsedSec ?? liveSession.currentTrack.elapsed_sec ?? 0,
                    duration_sec: clientTiming.durationSec ?? liveSession.currentTrack.duration_sec ?? 0,
                    remaining_sec: clientTiming.remainingSec ?? liveSession.currentTrack.remaining_sec ?? 0,
                }
                : null;

            const compactCandidates = Array.isArray(candidateTracks)
                ? candidateTracks.slice(0, 1200).map((t) => ({
                    id: t.id,
                    path: t.path || t.filepath || t.f || '',
                    title: t.title || t.t || '',
                    artist: t.artist || t.a || '',
                    bpm: t.bpm || t.b || '',
                    key: t.camelot || t.key || t.k || '',
                    genre: t.genre || t.g || '',
                    subgenre: t.subgenre || '',
                    energy: t.energy ?? t.e ?? null,
                    danceability: t.danceability ?? t.dance ?? null,
                    mood: t.mood || t.vibe || '',
                    duration: t.duration || '',
                    duration_sec: t.duration_sec || null,
                    comment: t.comment || t.tactical_comment || '',
                    recomendacion_dj: t.recomendacion_dj || '',
                    cover: t.cover || t.cover_url || '',
                    cues: Array.isArray(t.cues) ? t.cues.slice(0, 3) : [],
                }))
                : [];

            const res = await fetch('/api/recommender/live', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    current_track: reqTrack,
                    candidate_tracks: compactCandidates,
                    limit: 10,
                    session_elapsed_sec: sessionElapsedSec,
                    session_duration_min: chrono.durationMin,
                }),
            });
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            const data = await res.json();
            setPayload({ ...data, fetchedAt: Date.now() });
            lastFetchedKeyRef.current = activeSignature;
        } catch (err) {
            if (!silent) setError('No se pudo calcular el listado en vivo. Reintenta.');
        } finally {
            fetchingRef.current = false;
            if (!silent) setLoading(false);
        }
    }, [isOpen, liveSession, getLiveTiming, candidateTracks, activeSignature, sessionElapsedSec, chrono.durationMin]);

    useEffect(() => {
        if (!isOpen) {
            lastFetchedKeyRef.current = '';
            return;
        }
        if (lastFetchedKeyRef.current !== activeSignature || !payload) {
            fetchRecommendations(true, Boolean(payload));
        }
    }, [isOpen, activeSignature]);

    // Reloj de 1s y sincronización en vivo usando la ventana visible (PiP o principal) para evitar throttling de Chrome tras Serato
    useEffect(() => {
        if (!isOpen) return undefined;
        const timerHost = (activePipWindow && !activePipWindow.closed) ? activePipWindow : window;
        setTickNow(Date.now());
        const tickId = timerHost.setInterval(() => setTickNow(Date.now()), 1000);
        const pollId = timerHost.setInterval(() => {
            fetchRecommendations(true, true);
        }, 1800);
        return () => {
            try { timerHost.clearInterval(tickId); } catch (_) {}
            try { timerHost.clearInterval(pollId); } catch (_) {}
        };
    }, [isOpen, activePipWindow, fetchRecommendations]);

    useEffect(() => {
        const onResize = () => setViewport({ w: window.innerWidth, h: window.innerHeight });
        window.addEventListener('resize', onResize);
        return () => window.removeEventListener('resize', onResize);
    }, []);

    // Persistir geometría del popup
    useEffect(() => {
        saveRecommenderPrefs(prefs);
    }, [prefs]);

    const handleCloseFromUi = useCallback(() => {
        if (activePipWindow && !activePipWindow.closed) {
            pipActionRef.current = 'close';
            try { activePipWindow.close(); } catch (_) {}
        }
        onClose();
    }, [activePipWindow, onClose]);

    const handleMinimizeFromUi = useCallback(() => {
        if (activePipWindow && !activePipWindow.closed) {
            pipActionRef.current = 'minimize';
            try { activePipWindow.close(); } catch (_) {}
        }
        if (onMinimize) onMinimize();
    }, [activePipWindow, onMinimize]);

    const handleDockInApp = useCallback(() => {
        if (activePipWindow && !activePipWindow.closed) {
            pipActionRef.current = 'dock_in_app';
            try { activePipWindow.close(); } catch (_) {}
        }
        if (onClearPipWindow) onClearPipWindow();
    }, [activePipWindow, onClearPipWindow]);

    const handleToggleCollapse = useCallback(() => {
        setPrefs((prev) => {
            const nextCollapsed = !prev.isCollapsed;
            if (isPipActive && activePipWindow) {
                try {
                    const targetH = nextCollapsed ? 200 : Math.max(420, prev.height || 660);
                    activePipWindow.resizeTo(Math.max(360, prev.width || 560), targetH);
                } catch (_) {}
            }
            return { ...prev, isCollapsed: nextCollapsed };
        });
    }, [isPipActive, activePipWindow]);

    const handleToggleExpand = useCallback(() => {
        setPrefs((prev) => {
            const nextExpanded = !prev.isExpanded;
            let nextW = prev.width;
            let nextH = prev.height;
            if (nextExpanded) {
                preExpandRef.current = { width: prev.width, height: prev.height };
                const maxW = isPipActive ? (window.screen?.availWidth || 1280) - 80 : viewport.w - 24;
                const maxH = isPipActive ? (window.screen?.availHeight || 860) - 80 : viewport.h - 24;
                nextW = Math.min(920, maxW);
                nextH = Math.min(820, maxH);
            } else {
                nextW = Math.max(340, preExpandRef.current?.width || DEFAULT_PREFS.width);
                nextH = Math.max(260, preExpandRef.current?.height || DEFAULT_PREFS.height);
            }
            if (isPipActive && activePipWindow) {
                try {
                    activePipWindow.resizeTo(nextW, nextH);
                } catch (_) {}
            }
            return {
                ...prev,
                width: nextW,
                height: nextH,
                isExpanded: nextExpanded,
                isCollapsed: false,
            };
        });
    }, [isPipActive, activePipWindow, viewport]);

    // Escuchar teclado ESC en ventana principal cuando el flotante está abierto
    useEffect(() => {
        if (!isOpen) return undefined;
        const onKey = (e) => {
            if (e.key === 'Escape') handleCloseFromUi();
        };
        window.addEventListener('keydown', onKey);
        return () => window.removeEventListener('keydown', onKey);
    }, [isOpen, handleCloseFromUi]);

    // Montar raíz React independiente dentro de Document Picture-in-Picture (siempre encima de todas las apps)
    useEffect(() => {
        if (!activePipWindow || activePipWindow.closed) {
            if (pipRootRef.current) {
                try { pipRootRef.current.unmount(); } catch (_) {}
                pipRootRef.current = null;
                pipMountRef.current = null;
            }
            return undefined;
        }

        const pipDoc = activePipWindow.document;
        pipDoc.title = 'Recomendador en Vivo — BeatWave PRO';
        copyDocumentStylesToWindow(pipDoc);

        let mountEl = pipDoc.getElementById('bw-recommender-pip-root');
        if (!mountEl) {
            mountEl = pipDoc.createElement('div');
            mountEl.id = 'bw-recommender-pip-root';
            mountEl.style.cssText = 'width:100%;height:100%;display:flex;flex-direction:column;overflow:hidden;';
            pipDoc.body.appendChild(mountEl);
        }
        pipMountRef.current = mountEl;
        if (!pipRootRef.current && ReactDOM?.createRoot) {
            pipRootRef.current = ReactDOM.createRoot(mountEl);
        }

        const handlePipResize = () => {
            if (!activePipWindow || activePipWindow.closed) return;
            const rawW = activePipWindow.innerWidth || 0;
            const rawH = activePipWindow.innerHeight || 0;
            if (rawW < 240 || rawH < 180) return;
            setPrefs((prev) => {
                if (prev.isCollapsed) return prev;
                const w = Math.max(320, rawW);
                const h = Math.max(220, rawH);
                if (w === prev.width && h === prev.height) return prev;
                return { ...prev, width: w, height: h };
            });
        };

        const handlePipPageHide = () => {
            const reason = pipActionRef.current;
            pipActionRef.current = '';
            if (pipRootRef.current) {
                try { pipRootRef.current.unmount(); } catch (_) {}
                pipRootRef.current = null;
                pipMountRef.current = null;
            }
            if (onClearPipWindow) onClearPipWindow();
            if (reason === 'minimize') {
                if (onMinimize) onMinimize();
            } else if (reason !== 'dock_in_app') {
                onClose();
            }
        };

        const handlePipKey = (e) => {
            if (e.key === 'Escape') handleCloseFromUi();
        };

        activePipWindow.addEventListener('resize', handlePipResize);
        activePipWindow.addEventListener('pagehide', handlePipPageHide);
        pipDoc.addEventListener('keydown', handlePipKey);

        return () => {
            activePipWindow.removeEventListener('resize', handlePipResize);
            activePipWindow.removeEventListener('pagehide', handlePipPageHide);
            pipDoc.removeEventListener('keydown', handlePipKey);
            if (pipRootRef.current) {
                try { pipRootRef.current.unmount(); } catch (_) {}
                pipRootRef.current = null;
                pipMountRef.current = null;
            }
        };
    }, [activePipWindow, onClearPipWindow, onClose, onMinimize, handleCloseFromUi]);

    const timing = useMemo(() => {
        const direct = (isOpen && typeof getLiveTiming === 'function') ? getLiveTiming() : null;
        if (direct && (direct.durationSec > 0 || direct.elapsedSec > 0)) {
            const dur = Math.max(0, Number(direct.durationSec) || 0);
            const elapsed = Math.min(dur || Infinity, Math.max(0, Number(direct.elapsedSec) || 0));
            const rem = dur > 0 ? Math.max(0, dur - elapsed) : Math.max(0, Number(direct.remainingSec) || 0);
            const pct = dur > 0 ? Math.min(100, Math.max(0, (elapsed / dur) * 100)) : 0;
            return { durationSec: dur, elapsedSec: elapsed, remainingSec: rem, progressPct: pct };
        }
        const cur = payload?.current_track || liveSession?.currentTrack || {};
        const dur = Math.max(0, Number(cur.duration_sec) || 0);
        const baseElapsed = Math.max(0, Number(cur.elapsed_sec) || 0);
        const driftSec = (cur.is_live_clock !== false && payload?.fetchedAt)
            ? Math.max(0, (tickNow - payload.fetchedAt) / 1000)
            : 0;
        const elapsed = dur > 0 ? Math.min(dur, baseElapsed + driftSec) : baseElapsed + driftSec;
        const rem = dur > 0 ? Math.max(0, dur - elapsed) : Math.max(0, (Number(cur.remaining_sec) || 0) - driftSec);
        const pct = dur > 0 ? Math.min(100, Math.max(0, (elapsed / dur) * 100)) : 0;
        return { durationSec: dur, elapsedSec: elapsed, remainingSec: rem, progressPct: pct };
    }, [isOpen, getLiveTiming, payload, liveSession, tickNow]);

    const currentInfo = activeTrack || null;
    const recommendations = Array.isArray(payload?.recommendations) ? payload.recommendations.slice(0, 10) : [];

    // Actualizar render dentro de Document Picture-in-Picture cuando cambie estado/reloj
    useEffect(() => {
        if (!isOpen || !isPipActive || !pipRootRef.current) return;
        pipRootRef.current.render(
            <RecommenderSurface
                isPipWindow={true}
                isPipSupported={isPipSupported}
                isCollapsed={prefs.isCollapsed}
                isExpanded={prefs.isExpanded}
                activeSource={activeSource}
                currentInfo={currentInfo}
                timing={timing}
                sessionElapsedSec={sessionElapsedSec}
                sessionDurationMin={durationInput}
                sessionPhase={sessionPhaseInfo}
                onChangeSessionDuration={handleChangeSessionDuration}
                onResetSessionChrono={handleResetSessionChrono}
                recommendations={recommendations}
                totalCandidates={payload?.total_candidates || 0}
                loading={loading}
                error={error}
                onRefresh={() => fetchRecommendations(true)}
                onToggleCollapse={handleToggleCollapse}
                onToggleExpand={handleToggleExpand}
                onDockInApp={handleDockInApp}
                onMinimize={handleMinimizeFromUi}
                onClose={handleCloseFromUi}
                onPlayTrack={onPlayTrack}
            />
        );
    }, [
        isOpen,
        isPipActive,
        isPipSupported,
        prefs.isCollapsed,
        prefs.isExpanded,
        activeSource,
        currentInfo,
        timing,
        sessionElapsedSec,
        durationInput,
        sessionPhaseInfo,
        handleChangeSessionDuration,
        handleResetSessionChrono,
        recommendations,
        payload,
        loading,
        error,
        fetchRecommendations,
        handleToggleCollapse,
        handleToggleExpand,
        handleDockInApp,
        handleMinimizeFromUi,
        handleCloseFromUi,
        onPlayTrack,
    ]);

    // Cálculo geométrico de ventana flotante in-app (siempre dentro de viewport en desktop y móvil)
    const boxGeometry = useMemo(() => {
        const margin = 8;
        const maxW = Math.max(260, viewport.w - margin * 2);
        const maxH = Math.max(180, viewport.h - margin * 2);
        const w = Math.min(maxW, Math.max(300, prefs.width || DEFAULT_PREFS.width));
        const h = prefs.isCollapsed
            ? Math.min(maxH, 196)
            : Math.min(maxH, Math.max(240, prefs.height || DEFAULT_PREFS.height));
        const maxX = Math.max(margin, viewport.w - w - margin);
        const maxY = Math.max(margin, viewport.h - h - margin);
        const defaultX = Math.max(margin, Math.min(maxX, viewport.w - w - 20));
        const defaultY = Math.max(margin, Math.min(maxY, 72));
        const x = prefs.x === null ? defaultX : Math.max(margin, Math.min(maxX, prefs.x));
        const y = prefs.y === null ? defaultY : Math.max(margin, Math.min(maxY, prefs.y));
        return { x, y, width: w, height: h };
    }, [viewport, prefs]);

    const startDragMove = useCallback((e) => {
        if (e.button !== undefined && e.button !== 0) return;
        if (e.target?.closest && e.target.closest('[data-no-drag="true"], button')) return;
        e.preventDefault();
        const startX = e.clientX;
        const startY = e.clientY;
        const initX = boxGeometry.x;
        const initY = boxGeometry.y;
        const boxW = boxGeometry.width;
        const boxH = boxGeometry.height;

        const onMove = (ev) => {
            const maxDragX = Math.max(8, window.innerWidth - boxW - 8);
            const maxDragY = Math.max(8, window.innerHeight - Math.min(boxH, 120) - 8);
            const nx = Math.max(8, Math.min(maxDragX, initX + (ev.clientX - startX)));
            const ny = Math.max(8, Math.min(maxDragY, initY + (ev.clientY - startY)));
            setPrefs((prev) => ({ ...prev, x: Math.round(nx), y: Math.round(ny) }));
        };
        const onUp = () => {
            window.removeEventListener('pointermove', onMove);
            window.removeEventListener('pointerup', onUp);
            window.removeEventListener('pointercancel', onUp);
        };
        window.addEventListener('pointermove', onMove);
        window.addEventListener('pointerup', onUp);
        window.addEventListener('pointercancel', onUp);
    }, [boxGeometry]);

    const startDragResize = useCallback((axis) => (e) => {
        e.preventDefault();
        e.stopPropagation();
        const startX = e.clientX;
        const startY = e.clientY;
        const initW = boxGeometry.width;
        const initH = boxGeometry.height;
        const originX = boxGeometry.x;
        const originY = boxGeometry.y;

        const onMove = (ev) => {
            setPrefs((prev) => {
                const maxAvailW = Math.max(320, window.innerWidth - originX - 8);
                const maxAvailH = Math.max(170, window.innerHeight - originY - 8);
                const nextW = (axis === 'e' || axis === 'se')
                    ? Math.round(Math.max(320, Math.min(maxAvailW, initW + (ev.clientX - startX))))
                    : prev.width;
                const nextH = (axis === 's' || axis === 'se')
                    ? Math.round(Math.max(180, Math.min(maxAvailH, initH + (ev.clientY - startY))))
                    : prev.height;
                return {
                    ...prev,
                    width: nextW,
                    height: nextH,
                    isExpanded: false,
                    isCollapsed: (axis === 's' || axis === 'se') ? false : prev.isCollapsed,
                };
            });
        };
        const onUp = () => {
            window.removeEventListener('pointermove', onMove);
            window.removeEventListener('pointerup', onUp);
            window.removeEventListener('pointercancel', onUp);
        };
        window.addEventListener('pointermove', onMove);
        window.addEventListener('pointerup', onUp);
        window.addEventListener('pointercancel', onUp);
    }, [boxGeometry]);

    if (!isOpen) return null;

    // Cuando está activo en Document Picture-in-Picture (OS Always-On-Top), el portal DOM del PiP lo renderiza;
    // opcionalmente no bloqueamos nada dentro de la pestaña principal.
    if (isPipActive) return null;

    return (
        <div
            role="dialog"
            aria-modal="false"
            aria-label="Recomendador en vivo flotante"
            style={{
                position: 'fixed',
                left: `${boxGeometry.x}px`,
                top: `${boxGeometry.y}px`,
                width: `${boxGeometry.width}px`,
                height: prefs.isCollapsed ? 'auto' : `${boxGeometry.height}px`,
                maxHeight: `${Math.max(190, viewport.h - 16)}px`,
                zIndex: 99999,
                boxShadow: '0 24px 70px rgba(0, 0, 0, 0.85), 0 0 0 1px rgba(34, 211, 238, 0.45)',
                borderRadius: '16px',
                overflow: 'hidden',
                backgroundColor: '#0a0a11',
            }}
        >
            <RecommenderSurface
                isPipWindow={false}
                isPipSupported={isPipSupported}
                isCollapsed={prefs.isCollapsed}
                isExpanded={prefs.isExpanded}
                activeSource={activeSource}
                currentInfo={currentInfo}
                timing={timing}
                sessionElapsedSec={sessionElapsedSec}
                sessionDurationMin={durationInput}
                sessionPhase={sessionPhaseInfo}
                onChangeSessionDuration={handleChangeSessionDuration}
                onResetSessionChrono={handleResetSessionChrono}
                recommendations={recommendations}
                totalCandidates={payload?.total_candidates || 0}
                loading={loading}
                error={error}
                onRefresh={() => fetchRecommendations(true)}
                onToggleCollapse={handleToggleCollapse}
                onToggleExpand={handleToggleExpand}
                onPromoteToPip={onRequestPipWindow}
                onMinimize={handleMinimizeFromUi}
                onClose={handleCloseFromUi}
                onPlayTrack={onPlayTrack}
                onHeaderPointerDown={startDragMove}
            />

            {/* Asidero borde derecho (ajustar ancho libremente) */}
            <div
                onPointerDown={startDragResize('e')}
                title="Arrastra para hacer más ancho o más estrecho"
                style={{
                    position: 'absolute',
                    top: '40px',
                    right: 0,
                    bottom: '16px',
                    width: '8px',
                    cursor: 'ew-resize',
                    touchAction: 'none',
                    zIndex: 20,
                }}
            />

            {/* Asidero borde inferior (ajustar alto libremente) */}
            {!prefs.isCollapsed && (
                <div
                    onPointerDown={startDragResize('s')}
                    title="Arrastra para hacer más alto o más bajo"
                    style={{
                        position: 'absolute',
                        left: '16px',
                        right: '16px',
                        bottom: 0,
                        height: '8px',
                        cursor: 'ns-resize',
                        touchAction: 'none',
                        zIndex: 20,
                    }}
                />
            )}

            {/* Asidero esquina inferior derecha (ajustar ancho y alto simultáneamente) */}
            <div
                onPointerDown={startDragResize('se')}
                title="Arrastra esquina para ajustar ancho y alto libremente"
                aria-label="Redimensionar recomendador"
                style={{
                    position: 'absolute',
                    right: 0,
                    bottom: 0,
                    width: '18px',
                    height: '18px',
                    cursor: 'nwse-resize',
                    touchAction: 'none',
                    zIndex: 30,
                    display: 'flex',
                    alignItems: 'flex-end',
                    justifyContent: 'flex-end',
                    padding: '3px',
                }}
            >
                <svg width="10" height="10" viewBox="0 0 10 10" fill="none">
                    <path d="M9 1L1 9M9 5L5 9" stroke="#22d3ee" strokeWidth="1.5" strokeLinecap="round" opacity="0.85" />
                </svg>
            </div>
        </div>
    );
};

export const RecommenderDock = ({
    visible = false,
    liveSession = null,
    getLiveTiming = null,
    onRestore,
    onClose,
}) => {
    const [tickNow, setTickNow] = useState(() => Date.now());
    const [isNarrow, setIsNarrow] = useState(() => (typeof window !== 'undefined' ? window.innerWidth < 768 : false));

    useEffect(() => {
        if (!visible) return undefined;
        const timer = setInterval(() => setTickNow(Date.now()), 1000);
        const onResize = () => setIsNarrow(window.innerWidth < 768);
        window.addEventListener('resize', onResize);
        return () => {
            clearInterval(timer);
            window.removeEventListener('resize', onResize);
        };
    }, [visible]);

    const remainingSec = useMemo(() => {
        const direct = typeof getLiveTiming === 'function' ? getLiveTiming() : null;
        if (direct && Number.isFinite(direct.remainingSec)) return Math.max(0, direct.remainingSec);
        return Math.max(0, Number(liveSession?.currentTrack?.remaining_sec) || 0);
    }, [getLiveTiming, liveSession, tickNow]);

    if (!visible) return null;

    const title = liveSession?.currentTrack?.title || liveSession?.currentTrack?.t || 'Sesión en espera';

    return (
        <div
            data-testid="recommender-dock"
            style={{
                position: 'fixed',
                right: isNarrow ? '10px' : '16px',
                bottom: isNarrow ? '124px' : '82px',
                zIndex: 99998,
                backgroundColor: '#0e0e18',
                border: '1px solid rgba(16, 185, 129, 0.55)',
                boxShadow: '0 12px 32px rgba(0,0,0,0.8), 0 0 18px rgba(16,185,129,0.22)',
                borderRadius: '14px',
                maxWidth: isNarrow ? 'calc(100vw - 20px)' : '360px',
            }}
            className="px-3 py-2 flex items-center gap-2.5"
        >
            <span className="h-2.5 w-2.5 rounded-full bg-emerald-400 animate-pulse shrink-0" />
            <div className="min-w-0 flex-1">
                <div className="flex items-center gap-1.5 text-[10px] font-mono font-bold text-emerald-300 uppercase">
                    <span>Recomendador</span>
                    <span className="text-zinc-400">·</span>
                    <span className="tabular-nums text-white">-{formatTimeSec(remainingSec)}</span>
                </div>
                <div className="text-xs font-bold text-white truncate" style={{ maxWidth: '175px' }}>
                    {title}
                </div>
            </div>

            <button
                type="button"
                onClick={onRestore}
                className="px-2.5 py-1.5 rounded-lg bg-emerald-500/20 hover:bg-emerald-500/20 border border-emerald-500/50 text-emerald-200 font-mono text-[11px] font-bold cursor-pointer shrink-0 flex items-center gap-1"
                style={{ transition: 'filter 150ms ease' }}
                title="Levantar Recomendador en ventana siempre encima"
            >
                <Icons.ChevronUp size={13} />
                <span>Levantar</span>
            </button>

            <button
                type="button"
                onClick={onClose}
                className="p-1.5 rounded-lg bg-zinc-900 hover:bg-zinc-800 border border-white/10 text-zinc-400 hover:text-white cursor-pointer shrink-0"
                title="Cerrar Recomendador"
                aria-label="Cerrar recomendador minimizado"
            >
                <Icons.Close size={13} />
            </button>
        </div>
    );
};

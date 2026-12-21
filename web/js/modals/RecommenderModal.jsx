const { useState, useEffect, useMemo, useCallback, useRef } = React;
import { Icons } from '../shell/icons.jsx';
import { DEFAULT_VINYL_SVG, getValidCover } from '../data/constants.js';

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

const SOURCE_BADGES = {
    AUTODJ: { label: 'AUTODJ EN VIVO', cls: 'bg-cyan-500/15 text-cyan-300 border-cyan-500/40' },
    SERATO_LIVE: { label: 'SERATO LIVE', cls: 'bg-purple-500/15 text-purple-300 border-purple-500/40' },
    PRODJLINK: { label: 'PRO DJ LINK', cls: 'bg-blue-500/15 text-blue-300 border-blue-500/40' },
    OS2L: { label: 'VIRTUALDJ / OS2L', cls: 'bg-amber-500/15 text-amber-300 border-amber-500/40' },
    COPILOT: { label: 'COPILOT CABINA', cls: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40' },
    APP_DECK: { label: 'CABINA APP', cls: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40' },
};

export const RecommenderModal = ({
    isOpen,
    onClose,
    liveSession = null,
    getLiveTiming = null,
    candidateTracks = [],
    onPlayTrack = null,
}) => {
    const [loading, setLoading] = useState(false);
    const [error, setError] = useState('');
    const [payload, setPayload] = useState(null);
    const [tickNow, setTickNow] = useState(() => Date.now());
    const lastFetchedKeyRef = useRef('');

    const activeTrack = liveSession?.currentTrack || payload?.current_track || null;
    const activeSource = (liveSession?.source || payload?.source || 'APP_DECK').toUpperCase();

    const activeSignature = useMemo(() => {
        if (!activeTrack) return '';
        const p = activeTrack.path || activeTrack.filepath || activeTrack.f || '';
        const t = activeTrack.title || activeTrack.t || '';
        const a = activeTrack.artist || activeTrack.a || '';
        return `${activeSource}|${p}|${t}|${a}`;
    }, [activeSource, activeTrack]);

    const fetchRecommendations = useCallback(async (force = false) => {
        if (!isOpen) return;
        if (!force && loading) return;
        setLoading(true);
        setError('');
        try {
            const clientTiming = typeof getLiveTiming === 'function' ? (getLiveTiming() || {}) : {};
            const reqTrack = liveSession?.isDjing && liveSession?.currentTrack
                ? {
                    ...liveSession.currentTrack,
                    is_playing: true,
                    source: liveSession.source || 'APP_DECK',
                    elapsed_sec: clientTiming.elapsedSec ?? liveSession.currentTrack.elapsed_sec ?? 0,
                    duration_sec: clientTiming.durationSec ?? liveSession.currentTrack.duration_sec ?? 0,
                    remaining_sec: clientTiming.remainingSec ?? liveSession.currentTrack.remaining_sec ?? 0,
                }
                : null;

            // Enviar como máximo un lote compacto de pistas locales abiertas en UI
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
                }),
            });
            if (!res.ok) {
                throw new Error(`HTTP ${res.status}`);
            }
            const data = await res.json();
            setPayload({ ...data, fetchedAt: Date.now() });
            lastFetchedKeyRef.current = activeSignature;
        } catch (err) {
            setError('No se pudo calcular el listado en vivo. Reintenta.');
        } finally {
            setLoading(false);
        }
    }, [isOpen, loading, liveSession, getLiveTiming, candidateTracks, activeSignature]);

    useEffect(() => {
        if (!isOpen) {
            lastFetchedKeyRef.current = '';
            return;
        }
        if (lastFetchedKeyRef.current !== activeSignature || !payload) {
            fetchRecommendations(true);
        }
    }, [isOpen, activeSignature]);

    // Reloj local cada 1s para actualizar tiempo transcurrido y restante suavemente
    useEffect(() => {
        if (!isOpen) return undefined;
        setTickNow(Date.now());
        const timer = setInterval(() => {
            setTickNow(Date.now());
        }, 1000);
        return () => clearInterval(timer);
    }, [isOpen]);

    // Cerrar con ESC
    useEffect(() => {
        if (!isOpen) return undefined;
        const onKey = (e) => {
            if (e.key === 'Escape') onClose();
        };
        window.addEventListener('keydown', onKey);
        return () => window.removeEventListener('keydown', onKey);
    }, [isOpen, onClose]);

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
        const driftSec = payload?.fetchedAt ? Math.max(0, (tickNow - payload.fetchedAt) / 1000) : 0;
        const elapsed = dur > 0 ? Math.min(dur, baseElapsed + driftSec) : baseElapsed + driftSec;
        const rem = dur > 0 ? Math.max(0, dur - elapsed) : Math.max(0, (Number(cur.remaining_sec) || 0) - driftSec);
        const pct = dur > 0 ? Math.min(100, Math.max(0, (elapsed / dur) * 100)) : 0;
        return { durationSec: dur, elapsedSec: elapsed, remainingSec: rem, progressPct: pct };
    }, [isOpen, getLiveTiming, payload, liveSession, tickNow]);

    if (!isOpen) return null;

    const currentInfo = payload?.current_track || liveSession?.currentTrack || null;
    const recommendations = Array.isArray(payload?.recommendations) ? payload.recommendations.slice(0, 10) : [];
    const sourceMeta = SOURCE_BADGES[activeSource] || SOURCE_BADGES.APP_DECK;
    const urgentRemaining = timing.durationSec > 0 && timing.remainingSec <= 45;
    const currentCover = getValidCover(currentInfo?.cover || (currentInfo?.path ? `/cover?path=${encodeURIComponent(currentInfo.path)}&thumb=96` : ''));

    return (
        <div
            className="fixed inset-0 z-50 bg-black/80 backdrop-blur-md flex items-center justify-center p-2 sm:p-4"
            style={{ zIndex: 9999 }}
            role="dialog"
            aria-modal="true"
            aria-label="Recomendador en vivo"
            onClick={(e) => {
                if (e.target === e.currentTarget) onClose();
            }}
        >
            <div
                className="border border-cyan-500/40 rounded-2xl w-full max-w-4xl overflow-hidden shadow-2xl flex flex-col"
                style={{ backgroundColor: '#0a0a11', maxHeight: '92vh' }}
            >
                {/* Cabecera del Modal */}
                <div className="px-4 py-3 border-b border-white/10 flex items-center justify-between gap-3 shrink-0" style={{ backgroundColor: '#10101a' }}>
                    <div className="flex items-center gap-2.5 min-w-0">
                        <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-emerald-500/15 border border-emerald-500/40 text-emerald-300">
                            <Icons.Compass size={17} />
                        </span>
                        <div className="min-w-0">
                            <div className="flex items-center gap-2 flex-wrap">
                                <h2 className="font-syne font-bold text-white text-sm sm:text-base tracking-wide truncate">
                                    Recomendador en Vivo
                                </h2>
                                <span className={`inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full border font-mono text-[10px] font-bold ${sourceMeta.cls}`}>
                                    <span className="h-1.5 w-1.5 rounded-full animate-pulse" style={{ backgroundColor: 'currentColor' }} />
                                    {sourceMeta.label}
                                </span>
                            </div>
                            <p className="text-[11px] text-zinc-400 truncate">
                                Top 10 temas compatibles con la mezcla actual y punto exacto donde ubicarlos
                            </p>
                        </div>
                    </div>

                    <div className="flex items-center gap-2 shrink-0">
                        <button
                            type="button"
                            onClick={() => fetchRecommendations(true)}
                            disabled={loading}
                            className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-zinc-900 hover:bg-zinc-800 border border-white/10 text-xs font-mono text-cyan-300 cursor-pointer disabled:opacity-50"
                            title="Recalcular top 10 recomendaciones"
                        >
                            <Icons.Refresh size={13} className={loading ? 'animate-spin' : ''} />
                            <span className="hidden sm:inline">Refrescar</span>
                        </button>
                        <button
                            type="button"
                            onClick={onClose}
                            className="p-1.5 rounded-lg bg-zinc-900 hover:bg-zinc-800 border border-white/10 text-zinc-400 hover:text-white cursor-pointer"
                            aria-label="Cerrar recomendador"
                        >
                            <Icons.Close size={16} />
                        </button>
                    </div>
                </div>

                {/* Panel de Pista Activa + Cuenta Atrás de Tiempo Restante */}
                {currentInfo ? (
                    <div className="px-4 py-3 border-b border-white/10 shrink-0" style={{ backgroundColor: '#0d0d16' }}>
                        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                            <div className="flex items-center gap-3 min-w-0 flex-1">
                                <div className="relative h-14 w-14 rounded-xl overflow-hidden border border-cyan-500/40 bg-black shrink-0 shadow-lg">
                                    <img
                                        src={currentCover}
                                        alt={currentInfo.title || 'Carátula actual'}
                                        className="h-full w-full object-cover"
                                        onError={(e) => {
                                            e.target.onerror = null;
                                            e.target.src = DEFAULT_VINYL_SVG;
                                        }}
                                    />
                                    <span className="absolute bottom-1 right-1 h-2.5 w-2.5 rounded-full bg-emerald-400 border border-black animate-pulse" />
                                </div>

                                <div className="min-w-0 flex-1">
                                    <div className="flex items-center gap-2 flex-wrap">
                                        <span className="text-[10px] font-mono uppercase tracking-wider text-emerald-400 font-bold">
                                            Sonando ahora
                                        </span>
                                        {currentInfo.genre && (
                                            <span className="px-1.5 py-0.5 rounded bg-zinc-800 text-zinc-300 font-mono text-[10px] border border-white/5">
                                                {currentInfo.subgenre && currentInfo.subgenre !== currentInfo.genre
                                                    ? `${currentInfo.genre} · ${currentInfo.subgenre}`
                                                    : currentInfo.genre}
                                            </span>
                                        )}
                                    </div>
                                    <div className="font-bold text-white text-sm sm:text-base truncate">
                                        {currentInfo.title || 'Pista en reproducción'}
                                    </div>
                                    <div className="flex flex-wrap items-center gap-2 text-xs font-mono text-zinc-400 mt-0.5">
                                        <span className="truncate max-w-[200px] text-zinc-300">{currentInfo.artist || 'Desconocido'}</span>
                                        <span className="text-zinc-600">•</span>
                                        <span className="text-white font-bold">
                                            {currentInfo.effective_bpm || currentInfo.bpm ? `${Number(currentInfo.effective_bpm || currentInfo.bpm).toFixed(1)} BPM` : '-- BPM'}
                                        </span>
                                        <span
                                            className="px-1.5 py-0.5 rounded font-bold text-[11px] bg-black/60 border"
                                            style={{
                                                color: currentInfo.camelot_color || '#22d3ee',
                                                borderColor: `${currentInfo.camelot_color || '#22d3ee'}55`,
                                            }}
                                        >
                                            {currentInfo.camelot || '--'}
                                        </span>
                                        {currentInfo.mood && (
                                            <span className="px-1.5 py-0.5 rounded bg-purple-500/15 text-purple-300 border border-purple-500/40 text-[10px]">
                                                {currentInfo.mood}
                                            </span>
                                        )}
                                        <span className="text-[11px] text-amber-300">E {currentInfo.energy ?? '--'}%</span>
                                        <span className="text-[11px] text-cyan-300">D {currentInfo.danceability ?? '--'}%</span>
                                    </div>
                                </div>
                            </div>

                            {/* Contador de tiempo restante */}
                            <div
                                className="flex sm:flex-col items-center sm:items-end justify-between gap-2 shrink-0 px-3 py-2 rounded-xl bg-black/50 border border-white/10"
                                style={{ minWidth: '165px' }}
                            >
                                <div className="flex items-center gap-1.5 font-mono text-[10px] uppercase tracking-wider text-zinc-400">
                                    <Icons.Clock size={12} className={urgentRemaining ? 'text-amber-400' : 'text-cyan-400'} />
                                    <span>Tiempo restante</span>
                                </div>
                                <div className={`font-mono font-black text-xl tabular-nums leading-none ${urgentRemaining ? 'text-amber-400' : 'text-emerald-300'}`}>
                                    -{formatTimeSec(timing.remainingSec)}
                                </div>
                                <div className="hidden sm:block text-[10px] font-mono text-zinc-500 tabular-nums">
                                    {formatTimeSec(timing.elapsedSec)} / {timing.durationSec > 0 ? formatTimeSec(timing.durationSec) : '--:--'}
                                </div>
                            </div>
                        </div>

                        {/* Barra de progreso visual de la pista sonando */}
                        <div className="mt-2.5 h-1.5 w-full rounded-full bg-zinc-900 overflow-hidden">
                            <div
                                className={`h-full transition-all duration-500 ${urgentRemaining ? 'bg-amber-400' : 'bg-gradient-to-r from-cyan-400 to-emerald-400'}`}
                                style={{ width: `${Math.min(100, Math.max(0, timing.progressPct))}%` }}
                            />
                        </div>
                    </div>
                ) : (
                    <div className="px-4 py-4 border-b border-white/10 text-xs font-mono text-zinc-400 shrink-0" style={{ backgroundColor: '#0d0d16' }}>
                        Esperando detección de pista activa en reproducción...
                    </div>
                )}

                {/* Listado Resumido de 10 Pistas Recomendadas */}
                <div className="flex-1 overflow-y-auto p-3 sm:p-4 space-y-2 bg-[#05050a]">
                    <div className="flex items-center justify-between gap-2 px-1 pb-1">
                        <span className="font-mono text-[11px] uppercase tracking-wider text-zinc-400 font-bold">
                            Listado en vivo ({recommendations.length} / 10 temas)
                        </span>
                        <span className="text-[11px] font-mono text-zinc-500 hidden sm:inline">
                            Ordenados por compatibilidad armónica, BPM, energía y comentario DJ
                        </span>
                    </div>

                    {error && (
                        <div className="p-3 rounded-xl bg-red-950/40 border border-red-500/40 text-xs font-mono text-red-300">
                            {error}
                        </div>
                    )}

                    {loading && recommendations.length === 0 ? (
                        <div className="py-12 text-center font-mono text-xs text-cyan-300">
                            Analizando sesión en vivo y calculando Top 10 recomendaciones...
                        </div>
                    ) : recommendations.length === 0 ? (
                        <div className="py-12 text-center font-mono text-xs text-zinc-500">
                            No hay suficientes pistas locales en tu colección o carpeta cargada para recomendar. Carga una colección o carpeta para ver sugerencias.
                        </div>
                    ) : (
                        recommendations.map((rec, idx) => {
                            const recCover = getValidCover(rec.cover || (rec.path ? `/cover?path=${encodeURIComponent(rec.path)}&thumb=96` : ''));
                            const camColor = rec.camelot_color || '#22d3ee';
                            const pitchSign = Number(rec.pitch_pct) > 0 ? `+${rec.pitch_pct}%` : `${rec.pitch_pct ?? 0}%`;

                            return (
                                <div
                                    key={rec.id || rec.path || `${rec.title}-${idx}`}
                                    className="rounded-xl bg-[#0e0e18] hover:bg-[#151524] border border-white/10 hover:border-cyan-500/50 transition-all p-2.5 flex flex-col gap-2"
                                >
                                    <div className="flex items-center justify-between gap-2.5">
                                        {/* Bloque izquierdo: Ranking + Carátula + Canción/Artista */}
                                        <div className="flex items-center gap-2.5 min-w-0 flex-1">
                                            <span className="w-6 text-center font-mono text-xs font-black text-cyan-300 shrink-0">
                                                #{idx + 1}
                                            </span>
                                            <img
                                                src={recCover}
                                                alt={rec.title || 'Carátula'}
                                                loading="lazy"
                                                decoding="async"
                                                className="h-11 w-11 rounded-lg object-cover border border-white/15 bg-black shrink-0"
                                                onError={(e) => {
                                                    e.target.onerror = null;
                                                    e.target.src = DEFAULT_VINYL_SVG;
                                                }}
                                            />
                                            <div className="min-w-0 flex-1">
                                                <div className="flex items-center gap-2 min-w-0">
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

                                        {/* Bloque derecho: Botón de preescucha rápida */}
                                        {onPlayTrack && rec.path && (
                                            <button
                                                type="button"
                                                onClick={() => onPlayTrack(rec, 0, true)}
                                                className="shrink-0 inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-cyan-500/15 hover:bg-cyan-500/20 border border-cyan-500/40 text-cyan-200 font-mono text-[11px] font-bold cursor-pointer"
                                                title="Preescuchar pista en deck de cabina"
                                            >
                                                <Icons.Play size={12} />
                                                <span className="hidden sm:inline">Escuchar</span>
                                            </button>
                                        )}
                                    </div>

                                    {/* Fila compacta de métricas solicitadas: Camelot, BPM, Energy, Danceability, Mood */}
                                    <div className="flex flex-wrap items-center gap-1.5 font-mono text-[11px]">
                                        <span
                                            className="px-2 py-0.5 rounded-md bg-black/70 border font-bold"
                                            style={{ color: camColor, borderColor: `${camColor}66` }}
                                            title={rec.harmonic_badge || 'Compatibilidad armónica'}
                                        >
                                            {rec.camelot || '--'}
                                            {rec.harmonic_badge ? ` · ${rec.harmonic_badge}` : ''}
                                        </span>

                                        <span className="px-2 py-0.5 rounded-md bg-zinc-900 border border-white/10 text-white font-bold tabular-nums">
                                            {rec.bpm ? `${Number(rec.bpm).toFixed(1)} BPM` : '-- BPM'}
                                            {rec.bpm && Math.abs(Number(rec.pitch_pct) || 0) >= 0.05 ? (
                                                <span className="ml-1 text-[10px] text-zinc-400">({pitchSign})</span>
                                            ) : null}
                                        </span>

                                        <span className="px-2 py-0.5 rounded-md bg-amber-500/10 border border-amber-500/30 text-amber-300 font-semibold tabular-nums">
                                            Energy {rec.energy ?? '--'}%
                                        </span>

                                        <span className="px-2 py-0.5 rounded-md bg-cyan-500/10 border border-cyan-500/30 text-cyan-300 font-semibold tabular-nums">
                                            Danzability {rec.danceability ?? '--'}%
                                        </span>

                                        <span className="px-2 py-0.5 rounded-md bg-purple-500/15 border border-purple-500/40 text-purple-200 font-semibold">
                                            Mood: {rec.mood || 'Groove'}
                                        </span>
                                    </div>

                                    {/* Parte del comentario DJ indicando dónde ubicarla en la sesión */}
                                    <div className="px-2.5 py-1.5 rounded-lg bg-black/50 border border-white/10 text-[11px] font-mono text-zinc-200 flex items-start gap-2">
                                        <span className="shrink-0 text-emerald-400 font-bold uppercase text-[10px] mt-0.5">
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

                {/* Pie de modal */}
                <div className="px-4 py-2.5 border-t border-white/10 flex items-center justify-between gap-2 text-[11px] font-mono text-zinc-400 shrink-0" style={{ backgroundColor: '#10101a' }}>
                    <span className="truncate">
                        {payload?.total_candidates ? `${payload.total_candidates} pistas locales evaluadas` : 'Listo para mezcla en cabina'}
                    </span>
                    <button
                        type="button"
                        onClick={onClose}
                        className="px-3.5 py-1.5 rounded-lg bg-zinc-800 hover:bg-zinc-700 text-white font-bold cursor-pointer shrink-0"
                    >
                        Cerrar (ESC)
                    </button>
                </div>
            </div>
        </div>
    );
};

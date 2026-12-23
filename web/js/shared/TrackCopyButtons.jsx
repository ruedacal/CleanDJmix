const { useEffect, useRef, useState } = React;

const UNKNOWN_VALUES = new Set([
    '',
    '--',
    'desconocido',
    'unknown',
    'artista desconocido',
    'conecta serato o mesa',
    'artista',
    'sin título',
    'sin titulo',
]);

export function getTrackTitleForCopy(track) {
    if (!track || typeof track !== 'object') return '';
    const direct = String(
        track.title || track.t || track.displayTitle || track.name || ''
    ).trim();
    if (direct && !UNKNOWN_VALUES.has(direct.toLowerCase())) return direct;
    const fn = String(track.filename || track.f || '').trim();
    if (fn) return fn.replace(/\.[^.]+$/, '').trim();
    const p = String(track.path || track.file_path || '').trim();
    if (p) return (p.split(/[\\/]/).pop() || '').replace(/\.[^.]+$/, '').trim();
    return '';
}

export function getTrackArtistForCopy(track) {
    if (!track || typeof track !== 'object') return '';
    const raw = String(
        track.artist || track.a || track.displayArtist || ''
    ).trim();
    if (!raw || UNKNOWN_VALUES.has(raw.toLowerCase())) return '';
    return raw;
}

export async function copyTextReliable(text, targetDoc = typeof document !== 'undefined' ? document : null) {
    const value = String(text || '').trim();
    if (!value) return false;
    const win = targetDoc?.defaultView || (typeof window !== 'undefined' ? window : null);

    for (const nav of [win?.navigator, typeof navigator !== 'undefined' ? navigator : null]) {
        if (nav?.clipboard?.writeText) {
            try {
                await nav.clipboard.writeText(value);
                return true;
            } catch (_) {}
        }
    }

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
}

const CopyMicroIcon = ({ size = 11 }) => (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <rect x="9" y="9" width="13" height="13" rx="2" ry="2" />
        <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
    </svg>
);

const CheckMicroIcon = ({ size = 11 }) => (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <polyline points="20 6 9 17 4 12" />
    </svg>
);

function useTransientCopy(targetDoc) {
    const [copiedField, setCopiedField] = useState(null);
    const timerRef = useRef(null);

    useEffect(() => () => {
        if (timerRef.current) clearTimeout(timerRef.current);
    }, []);

    const triggerCopy = async (value, fieldKey, e) => {
        if (e) {
            if (e.preventDefault) e.preventDefault();
            if (e.stopPropagation) e.stopPropagation();
        }
        const doc = e?.currentTarget?.ownerDocument || targetDoc || document;
        const ok = await copyTextReliable(value, doc);
        if (!ok) return;
        setCopiedField(fieldKey);
        if (timerRef.current) clearTimeout(timerRef.current);
        timerRef.current = setTimeout(() => setCopiedField(null), 1600);
    };

    return [copiedField, triggerCopy];
}

export function InlineCopyButton({ value, kind = 'título', targetDoc, className = '' }) {
    const [copiedField, triggerCopy] = useTransientCopy(targetDoc);
    const clean = String(value || '').trim();
    if (!clean || UNKNOWN_VALUES.has(clean.toLowerCase())) return null;
    const isCopied = copiedField === kind;

    return (
        <button
            type="button"
            onClick={(e) => triggerCopy(clean, kind, e)}
            onPointerDown={(e) => e.stopPropagation()}
            onMouseDown={(e) => e.stopPropagation()}
            title={isCopied ? `✓ ${kind} copiado` : `Copiar ${kind}: "${clean}"`}
            aria-label={`Copiar ${kind} ${clean}`}
            className={`shrink-0 inline-flex items-center justify-center rounded border p-0.5 transition-colors cursor-pointer ${
                isCopied
                    ? 'bg-emerald-500/20 border-emerald-400/60 text-emerald-300'
                    : 'bg-zinc-900/70 hover:bg-zinc-800 border-white/10 text-zinc-400 hover:text-cyan-300'
            } ${className}`}
        >
            {isCopied ? <CheckMicroIcon size={10} /> : <CopyMicroIcon size={10} />}
        </button>
    );
}

export function TrackCopyButtons({ track, targetDoc, compact = false, className = '' }) {
    const [copiedField, triggerCopy] = useTransientCopy(targetDoc);
    const titleVal = getTrackTitleForCopy(track);
    const artistVal = getTrackArtistForCopy(track);

    if (!titleVal && !artistVal) return null;

    const btnBase = compact
        ? 'inline-flex items-center gap-1 px-1.5 py-0.5 rounded-md border font-mono text-[9.5px] font-bold cursor-pointer transition-colors shrink-0'
        : 'inline-flex items-center gap-1 px-2 py-1 rounded-lg border font-mono text-[10px] font-bold cursor-pointer transition-colors shrink-0';

    const idleCls = 'bg-zinc-900/90 hover:bg-zinc-800 border-white/15 text-zinc-300 hover:text-white';
    const copiedCls = 'bg-emerald-500/20 border-emerald-400/60 text-emerald-300';

    return (
        <div
            className={`inline-flex items-center gap-1 shrink-0 ${className}`}
            onClick={(e) => e.stopPropagation()}
            onPointerDown={(e) => e.stopPropagation()}
            onMouseDown={(e) => e.stopPropagation()}
        >
            {titleVal && (
                <button
                    type="button"
                    onClick={(e) => triggerCopy(titleVal, 'title', e)}
                    className={`${btnBase} ${copiedField === 'title' ? copiedCls : idleCls}`}
                    title={`Copiar título: "${titleVal}"`}
                    aria-label={`Copiar título ${titleVal}`}
                >
                    {copiedField === 'title' ? <CheckMicroIcon size={10} /> : <CopyMicroIcon size={10} />}
                    <span>{copiedField === 'title' ? 'Título ✓' : 'Título'}</span>
                </button>
            )}
            {artistVal && (
                <button
                    type="button"
                    onClick={(e) => triggerCopy(artistVal, 'artist', e)}
                    className={`${btnBase} ${copiedField === 'artist' ? copiedCls : idleCls}`}
                    title={`Copiar autor: "${artistVal}"`}
                    aria-label={`Copiar autor ${artistVal}`}
                >
                    {copiedField === 'artist' ? <CheckMicroIcon size={10} /> : <CopyMicroIcon size={10} />}
                    <span>{copiedField === 'artist' ? 'Autor ✓' : 'Autor'}</span>
                </button>
            )}
        </div>
    );
}

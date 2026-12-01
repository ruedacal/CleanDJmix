const { useEffect, useRef, useState } = React;
import { apiClient } from '../services/apiClient.js';

const DEBOUNCE_MS = 150;

export function GenreTaxonomyInput({ filepath, value, onSaved, onCancel }) {
    const [query, setQuery] = useState(value || '');
    const [suggestions, setSuggestions] = useState([]);
    const [activeIndex, setActiveIndex] = useState(0);
    const [error, setError] = useState('');
    const requestIdRef = useRef(0);

    useEffect(() => {
        const q = query.trim();
        if (!q) {
            setSuggestions([]);
            return undefined;
        }
        const id = ++requestIdRef.current;
        const timer = setTimeout(async () => {
            try {
                const res = await apiClient.get(`/api/genre/taxonomy?q=${encodeURIComponent(q)}&limite=8`);
                if (id !== requestIdRef.current) return;
                setSuggestions(res.suggestions || []);
                setActiveIndex(0);
            } catch {
                if (id === requestIdRef.current) setSuggestions([]);
            }
        }, DEBOUNCE_MS);
        return () => clearTimeout(timer);
    }, [query]);

    const guardar = async (sugerencia) => {
        try {
            const res = await apiClient.post('/api/genre/label', {
                filepath,
                genre: sugerencia.genre,
                subgenre: sugerencia.subgenre,
            });
            onSaved?.(res);
        } catch (err) {
            setError(err.message || 'No se pudo guardar');
        }
    };

    const onKeyDown = (e) => {
        if (e.key === 'Escape') {
            onCancel?.();
        } else if (e.key === 'ArrowDown' && suggestions.length) {
            e.preventDefault();
            setActiveIndex((i) => (i + 1) % suggestions.length);
        } else if (e.key === 'ArrowUp' && suggestions.length) {
            e.preventDefault();
            setActiveIndex((i) => (i - 1 + suggestions.length) % suggestions.length);
        } else if (e.key === 'Enter' && suggestions[activeIndex]) {
            e.preventDefault();
            guardar(suggestions[activeIndex]);
        }
    };

    return (
        <div className="relative inline-block" onClick={(e) => e.stopPropagation()}>
            <input
                autoFocus
                value={query}
                onChange={(e) => { setQuery(e.target.value); setError(''); }}
                onKeyDown={onKeyDown}
                onBlur={() => onCancel?.()}
                placeholder="Género / Subgénero..."
                className="w-44 bg-zinc-900 border border-cyan-700 rounded px-2 py-0.5 text-[11px] font-mono text-white outline-none"
            />
            {suggestions.length > 0 && (
                <ul className="absolute z-50 mt-1 w-72 max-h-60 overflow-auto bg-zinc-950 border border-zinc-700 rounded shadow-lg text-[11px] font-mono">
                    {suggestions.map((s, i) => (
                        <li
                            key={`${s.genre}|${s.subgenre}`}
                            onMouseDown={(e) => { e.preventDefault(); guardar(s); }}
                            onMouseEnter={() => setActiveIndex(i)}
                            className={`px-2 py-1 cursor-pointer ${i === activeIndex ? 'bg-cyan-900/60 text-white' : 'text-zinc-300'}`}
                        >
                            <span className="text-purple-300">{s.genre}</span> / {s.subgenre}
                        </li>
                    ))}
                </ul>
            )}
            {error && <div className="absolute mt-1 text-[10px] text-red-400 whitespace-nowrap">{error}</div>}
        </div>
    );
}

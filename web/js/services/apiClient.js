const DEFAULT_TIMEOUT_MS = 30000;
const LONG_RPC_METHODS = new Set([
    'cargar_metadatos_directorio',
    'iniciar_auditoria',
    'ejecutar_auditoria_lote',
    'inyectar_lote_metadatos',
    'inyectar_caratulas_lote',
    'exportar_auditoria_xls',
    'exportar_biblioteca_a_disco',
    'buscar_reemplazos_spotify_batch',
]);

async function request(url, { method = 'GET', body = undefined, timeoutMs = DEFAULT_TIMEOUT_MS, signal = undefined } = {}) {
    const controller = new AbortController();
    const timer = timeoutMs > 0 ? setTimeout(() => controller.abort(), timeoutMs) : null;
    const onAbort = () => controller.abort();
    if (signal) signal.addEventListener('abort', onAbort, { once: true });

    try {
        const isFormData = typeof FormData !== 'undefined' && body instanceof FormData;
        const headers = { Accept: 'application/json' };
        if (body !== undefined && !isFormData) {
            headers['Content-Type'] = 'application/json';
        }
        const res = await fetch(url, {
            method,
            headers,
            body: body === undefined ? undefined : (isFormData ? body : JSON.stringify(body)),
            signal: controller.signal,
        });
        const contentType = res.headers.get('content-type') || '';
        const payload = contentType.includes('application/json') ? await res.json() : await res.text();
        if (!res.ok) {
            const msg = (payload && (payload.detail || payload.error || payload.message)) || `HTTP ${res.status}`;
            throw new Error(typeof msg === 'string' ? msg : JSON.stringify(msg));
        }
        return payload;
    } finally {
        if (timer) clearTimeout(timer);
        if (signal) signal.removeEventListener('abort', onAbort);
    }
}

export const apiClient = {
    registerCallback: (name, fn) => {
        if (!name || typeof fn !== 'function') return;
        if (typeof window !== 'undefined') {
            window[name] = fn;
            if (window.__beatwave_transport_bridge && window.__beatwave_transport_bridge.callbacks) {
                window.__beatwave_transport_bridge.callbacks[name] = fn;
            }
        }
    },
    get: (url, opts = {}) => request(url, { ...opts, method: 'GET' }),
    post: (url, body, opts = {}) => request(url, { ...opts, method: 'POST', body }),
    rpc: async (methodName, ...args) => {
        const timeoutMs = LONG_RPC_METHODS.has(methodName) ? 600000 : DEFAULT_TIMEOUT_MS;
        const data = await request(`/api/rpc/${encodeURIComponent(methodName)}`, {
            method: 'POST',
            body: { args },
            timeoutMs,
        });
        return data && Object.prototype.hasOwnProperty.call(data, 'result') ? data.result : data;
    },
};

export default apiClient;

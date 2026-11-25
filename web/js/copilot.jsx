import { CopilotWorkspace } from './workspaces/CopilotWorkspace.jsx';

/**
 * BeatWave Live Copilot — Ventana Independiente (POP-OUT)
 * Single Source of Truth: monta directamente CopilotWorkspace para garantizar
 * paridad 1:1 al píxel con la vista embebida y cero duplicación de código.
 */
function LiveCopilotApp() {
    return (
        <div className="min-h-screen w-full bg-[#05070e] text-white p-3 sm:p-4 overflow-x-hidden">
            <CopilotWorkspace onOpenPopOut={null} onOpenQr={null} />
        </div>
    );
}

const rootEl = document.getElementById('copilot-root');
if (rootEl) {
    ReactDOM.render(<LiveCopilotApp />, rootEl);
}

window.LiveCopilotApp = LiveCopilotApp;

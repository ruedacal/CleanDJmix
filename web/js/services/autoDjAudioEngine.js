// Motor DJ Dual-Deck Web Audio API con Mixer 3-Bandas (LOW/MID/HIGH), Filtro y Beat-Phase Lock.

function buildStreamUrl(path) {
    return `/api/stream_audio?path=${encodeURIComponent(path)}`;
}

function setPreservesPitch(audio, enabled) {
    try {
        if ('preservesPitch' in audio) audio.preservesPitch = enabled;
        if ('mozPreservesPitch' in audio) audio.mozPreservesPitch = enabled;
        if ('webkitPreservesPitch' in audio) audio.webkitPreservesPitch = enabled;
    } catch (_) {}
}

function clamp(val, min, max) {
    return Math.max(min, Math.min(max, val));
}

function lerp(a, b, t) {
    return a + (b - a) * clamp(t, 0, 1);
}

function computeCrossfadeGains(curve, progress) {
    const p = clamp(progress, 0, 1);
    if (curve === 'linear') {
        return { outGain: 1 - p, inGain: p };
    }
    if (curve === 'sharp_cut') {
        const outGain = p < 0.42 ? 1 : p > 0.62 ? 0 : 1 - (p - 0.42) / 0.2;
        const inGain = p < 0.35 ? 0 : p > 0.55 ? 1 : (p - 0.35) / 0.2;
        return { outGain, inGain };
    }
    return {
        outGain: Math.cos(p * Math.PI * 0.5),
        inGain: Math.sin(p * Math.PI * 0.5),
    };
}

function getBeatMetrics(track, audioTime) {
    if (!track) {
        return { barNumber: 1, beatInBar: 1, beatFrac: 0, totalBeats: 0, beatsPerBar: 4, srcBeatSec: 0.5 };
    }
    const downbeat = Number(track.first_downbeat_sec) || 0;
    const effBpm = Number(track.genre_bpm || track.synced_bpm || 128) || 128;
    const srcBeatSec = Number(track.source_beat_sec) > 0 ? Number(track.source_beat_sec) : (60 / effBpm);
    const beatsPerBar = Math.max(1, Number(track.beats_per_bar) || 4);
    const totalBeats = (audioTime - downbeat) / srcBeatSec;
    const beatFrac = ((totalBeats % 1) + 1) % 1;
    const barNumber = Math.max(1, Math.floor(totalBeats / beatsPerBar) + 1);
    const beatInBar = ((Math.floor(totalBeats) % beatsPerBar) + beatsPerBar) % beatsPerBar + 1;
    return { barNumber, beatInBar, beatFrac, totalBeats, beatsPerBar, srcBeatSec };
}

function wrapPhaseDelta(diffBeats) {
    let d = ((diffBeats % 1) + 1) % 1;
    if (d > 0.5) d -= 1;
    return d;
}

export function computeTransitionMixState(genre, filterType, curve, hasLowSwap, progress, options = {}) {
    const p = clamp(progress, 0, 1);

    if (genre === 'reggaeton') {
        // Reggaetón Pro DJ — Regla de Oro: NUNCA encimar dos voces cantando a la vez.
        // Fase 1 (< handoffAt): Saliente mantiene voz limpia; Entrante solo mete percusión/dembow con vocal cancelada (-28dB graves, Mid/Vocal cortados).
        // Fase 2 (>= handoffAt): Relevo vocal instantáneo en beat boundary + Eco/Reverb de salida en Saliente + Swap de graves en los últimos 4 tiempos.
        const swapAt = clamp(Number(options.swapRatio) || 0.75, 0.35, 0.90);
        const handoffAt = clamp(Number(options.handoffRatio) || (swapAt <= 0.60 ? 0.50 : 0.50), 0.30, swapAt);
        const hasEcho = Boolean(options.echoEnabled);
        let outGain = 1;
        let inGain = 1;
        let outLow = 0;
        let outMid = 0;
        let outHigh = 0;
        let outVocalDb = 0;
        let outVocalCut = 0;
        let inLow = -28;
        let inMid = -18;
        let inHigh = 0;
        let inVocalDb = -20;
        let inVocalCut = 1;
        let outFilterType = 'none';
        let outFilterFreq = 20;
        let echoSend = 0;
        let actionLabel = 'REGGAETÓN · ENCAJE SIN CHOQUE VOCAL';

        if (p < handoffAt) {
            const t = p / Math.max(0.05, handoffAt);
            outGain = lerp(1.0, 0.94, t);
            inGain = lerp(0.58, 0.80, clamp(t / 0.75, 0, 1));
            outLow = 0;
            outMid = lerp(0, -1.0, t);
            outVocalDb = 0;
            outVocalCut = 0;
            outHigh = 0;
            inLow = -28;
            inMid = lerp(-18.0, -13.0, t);
            inVocalDb = lerp(-20.0, -16.0, t);
            inVocalCut = 1.0;
            inHigh = lerp(-2.5, 0.5, t);
            outFilterType = 'none';
            outFilterFreq = 20;
            echoSend = hasEcho && t > 0.75 ? lerp(0, 0.18, (t - 0.75) / 0.25) : 0;
            actionLabel = 'REGGAETÓN · SOLO VOZ SALIENTE · BASE DEMBOW ENTRANTE (VOZ SILENCIADA)';
        } else {
            const t = (p - handoffAt) / Math.max(0.05, 1 - handoffAt);
            const bassSwapped = p >= swapAt;
            inGain = 1.0;
            inVocalCut = 0.0;
            inMid = lerp(-2.0, 0.0, clamp(t / 0.3, 0, 1));
            inVocalDb = 0;
            inHigh = 0;
            inLow = bassSwapped ? lerp(0.5, 0, clamp((p - swapAt) / Math.max(0.05, 1 - swapAt), 0, 1)) : -16;

            outVocalCut = 1.0;
            outGain = lerp(0.72, 0.0, Math.pow(t, 1.15));
            outLow = bassSwapped ? -28 : -12;
            outMid = lerp(-20.0, -26.0, t);
            outVocalDb = lerp(-20.0, -26.0, t);
            outHigh = lerp(-6.0, -15.0, t);
            outFilterType = filterType === 'none' ? 'highpass' : filterType;
            outFilterFreq = outFilterType === 'lowpass' ? 880 * Math.pow(0.25, t) : lerp(340, 1850, t);
            echoSend = hasEcho
                ? (t < 0.60 ? lerp(0.42, 0.26, t / 0.60) : lerp(0.26, 0.05, (t - 0.60) / 0.40))
                : 0;
            actionLabel = bassSwapped
                ? (hasEcho ? 'RELEVO VOCAL + SWAP GRAVES 4T · ECO SALIDA (SOLO 1 VOZ)' : 'SWAP GRAVES 4T · SOLO VOZ ENTRANTE')
                : 'RELEVO VOCAL LIMPIO · VOZ SALIENTE EN ECO';
        }

        return {
            outGain,
            inGain,
            outLow,
            outMid,
            outHigh,
            outVocalDb,
            outVocalCut,
            inLow,
            inMid,
            inHigh,
            inVocalDb,
            inVocalCut,
            outFilterType,
            outFilterFreq,
            echoSend,
            swapped: p >= swapAt,
            actionLabel,
        };
    }

    const { outGain, inGain } = computeCrossfadeGains(curve, p);

    const isUrbanParty = genre === 'house_reggaeton' || genre === 'fiesta';
    const isMelodic = genre === 'pop_rock' || genre === 'musica_espanola' || genre === 'flamenco';

    let outLow = 0;
    let outMid = 0;
    let outHigh = 0;
    let inLow = 0;
    let inMid = 0;
    let inHigh = 0;
    let outFilterType = 'none';
    let outFilterFreq = 20;
    let actionLabel = 'MEZCLA EN PROGRESO';

    if (isMelodic) {
        // Cuidado de voces e instrumentos acústicos: cruce suave de medios y calidez con LPF
        if (p < 0.35) {
            const t = p / 0.35;
            inLow = lerp(-12, -6, t);
            inMid = lerp(-8, -3, t);
            inHigh = lerp(-2, 0, t);
            outMid = lerp(0, -3, t);
            actionLabel = 'ENTRADA ARMÓNICA · MEDIOS SUAVES';
        } else if (p < 0.7) {
            const t = (p - 0.35) / 0.35;
            inLow = lerp(-6, 0, t);
            inMid = lerp(-3, 0, t);
            outLow = lerp(0, -10, t);
            outMid = lerp(-3, -8, t);
            outHigh = lerp(0, -5, t);
            outFilterType = filterType === 'none' ? 'lowpass' : filterType;
            outFilterFreq = outFilterType === 'lowpass' ? 16000 * Math.pow(0.08, t) : 20 * Math.pow(18, t);
            actionLabel = 'CRUCE MELÓDICO · LIMPIEZA DE MEDIOS';
        } else {
            const t = (p - 0.7) / 0.3;
            outLow = lerp(-10, -20, t);
            outMid = lerp(-8, -14, t);
            outHigh = lerp(-5, -10, t);
            outFilterType = filterType === 'none' ? 'lowpass' : filterType;
            outFilterFreq = outFilterType === 'lowpass' ? 1280 * Math.pow(0.28, t) : 360 * Math.pow(3.5, t);
            actionLabel = 'CIERRE ORGÁNICO DE FRASE';
        }
        return {
            outGain: lerp(1, 0, 1 - outGain),
            inGain,
            outLow,
            outMid,
            outHigh,
            inLow,
            inMid,
            inHigh,
            outFilterType,
            outFilterFreq,
            swapped: p >= 0.55,
            actionLabel,
        };
    }

    if (isUrbanParty) {
        // Reggaetón / Fiesta / House Reggaetón: percusión + treble arriba, corte rápido de medios/voces y punch de graves
        if (p < 0.3) {
            const t = p / 0.3;
            inLow = -24;
            inMid = lerp(-10, -6, t);
            inHigh = lerp(2.5, 1.5, t);
            outHigh = lerp(0, -2.5, t);
            actionLabel = 'TEASE PERCUSIÓN · TREBLE +2dB · LOW CUT';
        } else if (p < 0.48) {
            const t = (p - 0.3) / 0.18;
            inLow = hasLowSwap ? -22 : lerp(-22, -8, t);
            inMid = lerp(-6, -1, t);
            inHigh = 1.0;
            outMid = lerp(0, -6, t);
            outHigh = lerp(-2.5, -6, t);
            outFilterType = filterType === 'none' ? 'highpass' : filterType;
            outFilterFreq = outFilterType === 'lowpass' ? 16000 * Math.pow(0.06, t) : 28 * Math.pow(14, t);
            actionLabel = 'PREPARANDO CORTE DE DEMBOW · HPF SWEEP';
        } else {
            const t = (p - 0.48) / 0.52;
            inLow = lerp(2.0, 0, t);
            inMid = 0;
            inHigh = lerp(1.0, 0, t);
            outLow = -26;
            outMid = lerp(-8, -18, t);
            outHigh = lerp(-6, -14, t);
            outFilterType = filterType === 'none' ? 'highpass' : filterType;
            outFilterFreq = outFilterType === 'lowpass' ? 960 * Math.pow(0.25, t) : 390 * Math.pow(5.5, t);
            actionLabel = 'SLAM & BASS SWAP (+2dB GRAVES)';
        }
        return {
            outGain,
            inGain,
            outLow,
            outMid,
            outHigh,
            inLow,
            inMid,
            inHigh,
            outFilterType,
            outFilterFreq,
            swapped: p >= 0.48,
            actionLabel,
        };
    }

    // Electrónica Club (Techno, Hard Techno, Tekkno, Tech House, House)
    if (p < 0.25) {
        const t = p / 0.25;
        inLow = hasLowSwap ? -24 : -14;
        inMid = lerp(-7, -4, t);
        inHigh = lerp(2.5, 1.5, t);
        outHigh = lerp(0, -2.0, t);
        actionLabel = 'ENTRADA HI-HATS · TREBLE +2dB · LOW CUT';
    } else if (p < 0.5) {
        const t = (p - 0.25) / 0.25;
        inLow = hasLowSwap ? lerp(-24, -15, t) : lerp(-14, -4, t);
        inMid = lerp(-4, 0, t);
        inHigh = lerp(1.5, 0.5, t);
        outMid = lerp(0, -3, t);
        outHigh = lerp(-2.0, -5.0, t);
        outFilterType = filterType === 'none' ? 'highpass' : filterType;
        outFilterFreq = outFilterType === 'lowpass' ? 18000 * Math.pow(0.08, t) : 22 * Math.pow(6, t);
        actionLabel = 'FUSIÓN DE MEDIOS · FILTRO PROGRESIVO';
    } else {
        const t = (p - 0.5) / 0.5;
        inLow = lerp(1.5, 0, t);
        inMid = 0;
        inHigh = lerp(0.5, 0, t);
        outLow = hasLowSwap ? -24 : lerp(-4, -22, t);
        outMid = lerp(-3, -12, t);
        outHigh = lerp(-5.0, -14.0, t);
        outFilterType = filterType === 'none' ? 'highpass' : filterType;
        outFilterFreq = outFilterType === 'lowpass' ? 1440 * Math.pow(0.2, t) : 132 * Math.pow(12, t);
        actionLabel = t < 0.25 ? 'RELEVO DE GRAVES EN BEAT 1 (+1.5dB)' : 'SALIDA CON BARRIDO DE FILTRO Y MEDIOS';
    }

    return {
        outGain,
        inGain,
        outLow,
        outMid,
        outHigh,
        inLow,
        inMid,
        inHigh,
        outFilterType,
        outFilterFreq,
        swapped: p >= 0.5,
        actionLabel,
    };
}

export class AutoDjAudioEngine {
    constructor(onStateChange) {
        this.onStateChange = typeof onStateChange === 'function' ? onStateChange : () => {};
        this.ctx = null;
        this.masterGain = null;
        this.masterVolume = 0.9;
        this.tracks = [];
        this.genre = 'techno';
        this.autoEqEnabled = true;
        this.currentIndex = 0;
        this.activeDeckId = 'A';
        this.isPlaying = false;
        this.isPaused = false;
        this.transitionState = null;
        this.tickerId = null;
        this.lastError = null;
        this.graphReady = false;
        this.activeActionLabel = 'LISTO EN CABINA';
        this.phaseErrorMs = 0;
        this.isPhaseLocked = false;

        this.decks = {
            A: this._createDeckState('A'),
            B: this._createDeckState('B'),
        };
    }

    _createDeckState(id) {
        const audio = new Audio();
        audio.preload = 'auto';
        setPreservesPitch(audio, true);
        return {
            id,
            audio,
            source: null,
            trimGain: null,
            lowEQ: null,
            midEQ: null,
            vocalEQ: null,
            highEQ: null,
            dryStemGain: null,
            instStemGain: null,
            sweepFilter: null,
            gainNode: null,
            echoSend: null,
            echoSendLevel: 0,
            loadedPath: null,
            loadedIndex: -1,
            readyPromise: null,
            gainValue: 0,
            trimDb: 0,
            lowGainDb: 0,
            midGainDb: 0,
            vocalGainDb: 0,
            highGainDb: 0,
            vocalCutMix: 0,
            filterType: 'none',
            filterFreq: 20,
            manualEqOverride: false,
            baseRate: 1.0,
        };
    }

    _ensureGraph() {
        if (this.graphReady) return;
        const AudioCtx = window.AudioContext || window.webkitAudioContext;
        if (!AudioCtx) return;

        try {
            this.ctx = new AudioCtx();
            this.masterGain = this.ctx.createGain();
            this.masterGain.gain.value = this.masterVolume;
            this.masterGain.connect(this.ctx.destination);

            // Bus compartido de Echo Out sincronizado a BPM para cierres limpios en Reggaetón
            this.echoDelay = this.ctx.createDelay(2.0);
            this.echoDelay.delayTime.value = 0.316;
            this.echoFilter = this.ctx.createBiquadFilter();
            this.echoFilter.type = 'lowpass';
            this.echoFilter.frequency.value = 2300;
            this.echoFilter.Q.value = 0.7;
            this.echoFeedback = this.ctx.createGain();
            this.echoFeedback.gain.value = 0.38;
            this.echoReturn = this.ctx.createGain();
            this.echoReturn.gain.value = 0.52;

            this.echoDelay.connect(this.echoFilter);
            this.echoFilter.connect(this.echoFeedback);
            this.echoFeedback.connect(this.echoDelay);
            this.echoFilter.connect(this.echoReturn);
            this.echoReturn.connect(this.masterGain);

            for (const id of ['A', 'B']) {
                const deck = this.decks[id];
                // Garantizar volumen completo en el elemento antes de MediaElementAudioSourceNode
                deck.audio.volume = 1;
                deck.audio.muted = false;
                deck.source = this.ctx.createMediaElementSource(deck.audio);

                deck.trimGain = this.ctx.createGain();
                deck.trimGain.gain.value = 1;

                // Bus paralelo Stem Vocal-Cut (conserva sub-graves, percusión L-R y brillo sin voz central)
                deck.dryStemGain = this.ctx.createGain();
                deck.dryStemGain.gain.value = 1;

                deck.instStemGain = this.ctx.createGain();
                deck.instStemGain.gain.value = 0;

                const instSubLP = this.ctx.createBiquadFilter();
                instSubLP.type = 'lowpass';
                instSubLP.frequency.value = 210;
                instSubLP.Q.value = 0.7;
                deck.trimGain.connect(instSubLP);
                instSubLP.connect(deck.instStemGain);

                const instHighHP = this.ctx.createBiquadFilter();
                instHighHP.type = 'highpass';
                instHighHP.frequency.value = 4800;
                instHighHP.Q.value = 0.7;
                const instHighMix = this.ctx.createGain();
                instHighMix.gain.value = 0.45;
                deck.trimGain.connect(instHighHP);
                instHighHP.connect(instHighMix);
                instHighMix.connect(deck.instStemGain);

                try {
                    const instSideHP = this.ctx.createBiquadFilter();
                    instSideHP.type = 'highpass';
                    instSideHP.frequency.value = 210;
                    instSideHP.Q.value = 0.7;
                    const splitter = this.ctx.createChannelSplitter(2);
                    const gainL = this.ctx.createGain();
                    gainL.gain.value = 1.0;
                    const gainR = this.ctx.createGain();
                    gainR.gain.value = -1.0;
                    const sideSum = this.ctx.createGain();
                    sideSum.gain.value = 1.15;
                    deck.trimGain.connect(instSideHP);
                    instSideHP.connect(splitter);
                    splitter.connect(gainL, 0);
                    splitter.connect(gainR, 1);
                    gainL.connect(sideSum);
                    gainR.connect(sideSum);
                    sideSum.connect(deck.instStemGain);
                } catch (_) {}

                deck.lowEQ = this.ctx.createBiquadFilter();
                deck.lowEQ.type = 'lowshelf';
                deck.lowEQ.frequency.value = 220;
                deck.lowEQ.gain.value = 0;

                deck.midEQ = this.ctx.createBiquadFilter();
                deck.midEQ.type = 'peaking';
                deck.midEQ.frequency.value = 950;
                deck.midEQ.Q.value = 0.85;
                deck.midEQ.gain.value = 0;

                deck.vocalEQ = this.ctx.createBiquadFilter();
                deck.vocalEQ.type = 'peaking';
                deck.vocalEQ.frequency.value = 2200;
                deck.vocalEQ.Q.value = 1.05;
                deck.vocalEQ.gain.value = 0;

                deck.highEQ = this.ctx.createBiquadFilter();
                deck.highEQ.type = 'highshelf';
                deck.highEQ.frequency.value = 4000;
                deck.highEQ.gain.value = 0;

                deck.sweepFilter = this.ctx.createBiquadFilter();
                deck.sweepFilter.type = 'allpass';
                deck.sweepFilter.frequency.value = 20;
                deck.sweepFilter.Q.value = 0.7;

                deck.gainNode = this.ctx.createGain();
                deck.gainNode.gain.value = id === this.activeDeckId ? 1 : 0;

                deck.echoSend = this.ctx.createGain();
                deck.echoSend.gain.value = 0;

                deck.source.connect(deck.trimGain);
                deck.trimGain.connect(deck.dryStemGain);
                deck.dryStemGain.connect(deck.lowEQ);
                deck.instStemGain.connect(deck.lowEQ);
                deck.lowEQ.connect(deck.midEQ);
                deck.midEQ.connect(deck.vocalEQ);
                deck.vocalEQ.connect(deck.highEQ);
                deck.highEQ.connect(deck.sweepFilter);
                deck.sweepFilter.connect(deck.gainNode);
                deck.sweepFilter.connect(deck.echoSend);
                deck.echoSend.connect(this.echoDelay);
                deck.gainNode.connect(this.masterGain);
            }
            this.graphReady = true;
        } catch (err) {
            this.graphReady = false;
            this.lastError = `Modo audio directo (sin DSP WebAudio): ${err?.message || err}`;
        }
    }

    async _resumeContext() {
        this._ensureGraph();
        if (this.ctx && this.ctx.state === 'suspended') {
            try {
                await this.ctx.resume();
            } catch (_) {}
        }
    }

    setGenre(genre) {
        if (genre) this.genre = genre;
    }

    setAutoEqEnabled(enabled) {
        this.autoEqEnabled = Boolean(enabled);
        if (this.autoEqEnabled) {
            this.decks.A.manualEqOverride = false;
            this.decks.B.manualEqOverride = false;
        }
        this._emit();
    }

    setMasterVolume(vol) {
        this.masterVolume = clamp(Number(vol) || 0, 0, 1);
        if (this.masterGain && this.ctx) {
            const now = this.ctx.currentTime;
            this.masterGain.gain.cancelScheduledValues(now);
            this.masterGain.gain.setTargetAtTime(this.masterVolume, now, 0.015);
        } else {
            for (const id of ['A', 'B']) {
                const d = this.decks[id];
                d.audio.volume = d.gainValue * this.masterVolume;
            }
        }
        this._emit();
    }

    setDeckEq(deckId, band, db) {
        const deck = this.decks[deckId];
        if (!deck) return;
        deck.manualEqOverride = true;
        const val = clamp(Number(db) || 0, -26, 6);
        if (band === 'low') this._setDeckBandDb(deck, 'lowEQ', 'lowGainDb', val);
        else if (band === 'mid') this._setDeckBandDb(deck, 'midEQ', 'midGainDb', val);
        else if (band === 'high') this._setDeckBandDb(deck, 'highEQ', 'highGainDb', val);
        this.activeActionLabel = `CONTROL MANUAL DECK ${deckId} (${band.toUpperCase()} ${val >= 0 ? '+' : ''}${val.toFixed(1)}dB)`;
        this._emit();
    }

    setDeckFilterManual(deckId, type, freq) {
        const deck = this.decks[deckId];
        if (!deck) return;
        deck.manualEqOverride = true;
        this._setDeckFilter(deck, type, freq, 0.85);
        this.activeActionLabel = type === 'none'
            ? `FILTRO DECK ${deckId} DESACTIVADO`
            : `FILTRO MANUAL DECK ${deckId} (${type.toUpperCase()} ${Math.round(freq)}Hz)`;
        this._emit();
    }

    resetDeckManualOverride(deckId) {
        const deck = this.decks[deckId];
        if (!deck) return;
        deck.manualEqOverride = false;
        this._setDeckLowDb(deck, 0);
        this._setDeckMidDb(deck, 0);
        this._setDeckVocalDb(deck, 0);
        this._setDeckHighDb(deck, 0);
        this._setDeckVocalCut(deck, 0);
        this._setDeckFilter(deck, 'none', 20, 0.7);
        this._emit();
    }

    async seekDeckSec(deckId, sec, cueLabel = null) {
        const deck = this.decks[deckId];
        if (!deck) return;
        const isSessionLive = this.isPlaying || this.isPaused;
        const targetIdx = deck.loadedIndex >= 0
            ? deck.loadedIndex
            : (!isSessionLive ? (deckId === 'A' ? 0 : 1) : -1);
        const track = targetIdx >= 0 ? this.tracks[targetIdx] : null;
        if (!track || !track.path) return;
        const dur = Number.isFinite(deck.audio.duration) && deck.audio.duration > 0
            ? deck.audio.duration
            : (track.duration_sec || 60);
        const clamped = clamp(Number(sec) || 0, 0, Math.max(0, dur - 0.25));
        await this._prepareDeck(deck, track, targetIdx, clamped);
        try {
            deck.audio.currentTime = clamped;
        } catch (_) {}
        if (this.isPlaying && this.activeDeckId === deckId && deck.audio.paused) {
            await deck.audio.play().catch(() => {});
        }
        if (cueLabel) {
            this.activeActionLabel = `DECK ${deckId} · ${cueLabel}`;
        }
        this._emit();
    }

    _setDeckGain(deck, value) {
        const clamped = clamp(value, 0, 1);
        deck.gainValue = clamped;
        if (deck.gainNode && this.ctx) {
            if (deck.audio.volume !== 1) deck.audio.volume = 1;
            if (deck.audio.muted) deck.audio.muted = false;
            const now = this.ctx.currentTime;
            deck.gainNode.gain.cancelScheduledValues(now);
            deck.gainNode.gain.setTargetAtTime(clamped, now, 0.015);
        } else {
            deck.audio.volume = clamped * this.masterVolume;
        }
    }

    _setDeckTrimDb(deck, db) {
        const clamped = clamp(Number(db) || 0, -6, 6);
        deck.trimDb = clamped;
        if (deck.trimGain && this.ctx) {
            const linear = Math.pow(10, clamped / 20);
            deck.trimGain.gain.setTargetAtTime(linear, this.ctx.currentTime, 0.02);
        }
    }

    _setDeckBandDb(deck, nodeKey, propKey, db) {
        deck[propKey] = db;
        const node = deck[nodeKey];
        if (node && this.ctx) {
            const now = this.ctx.currentTime;
            node.gain.cancelScheduledValues(now);
            node.gain.setTargetAtTime(db, now, 0.03);
        }
    }

    _setDeckEchoSend(deck, level, delaySec = null) {
        const clamped = clamp(Number(level) || 0, 0, 0.85);
        deck.echoSendLevel = clamped;
        if (delaySec && this.echoDelay && this.ctx) {
            const targetDelay = clamp(delaySec, 0.12, 1.2);
            this.echoDelay.delayTime.setTargetAtTime(targetDelay, this.ctx.currentTime, 0.03);
        }
        if (deck.echoSend && this.ctx) {
            const now = this.ctx.currentTime;
            deck.echoSend.gain.cancelScheduledValues(now);
            deck.echoSend.gain.setTargetAtTime(clamped, now, 0.02);
        }
    }

    _setDeckLowDb(deck, db) { this._setDeckBandDb(deck, 'lowEQ', 'lowGainDb', db); }
    _setDeckMidDb(deck, db) { this._setDeckBandDb(deck, 'midEQ', 'midGainDb', db); }
    _setDeckVocalDb(deck, db) { this._setDeckBandDb(deck, 'vocalEQ', 'vocalGainDb', db); }
    _setDeckHighDb(deck, db) { this._setDeckBandDb(deck, 'highEQ', 'highGainDb', db); }

    _setDeckVocalCut(deck, mix01) {
        const clamped = clamp(Number(mix01) || 0, 0, 1);
        deck.vocalCutMix = clamped;
        if (deck.dryStemGain && deck.instStemGain && this.ctx) {
            const now = this.ctx.currentTime;
            const dryG = Math.cos(clamped * Math.PI * 0.5);
            const instG = Math.sin(clamped * Math.PI * 0.5);
            deck.dryStemGain.gain.cancelScheduledValues(now);
            deck.instStemGain.gain.cancelScheduledValues(now);
            deck.dryStemGain.gain.setTargetAtTime(dryG, now, 0.018);
            deck.instStemGain.gain.setTargetAtTime(instG, now, 0.018);
        }
    }

    _setDeckFilter(deck, type, freq, q = 0.75) {
        deck.filterType = type;
        deck.filterFreq = freq;
        if (!deck.sweepFilter || !this.ctx) return;
        const targetType = type === 'none' ? 'allpass' : (type === 'bandpass' ? 'highpass' : type);
        if (deck.sweepFilter.type !== targetType) {
            deck.sweepFilter.type = targetType;
        }
        const now = this.ctx.currentTime;
        deck.sweepFilter.Q.setTargetAtTime(q, now, 0.02);
        deck.sweepFilter.frequency.setTargetAtTime(clamp(freq, 20, 20000), now, 0.02);
    }

    _resetDeckDsp(deck, gainValue = 0) {
        deck.manualEqOverride = false;
        this._setDeckGain(deck, gainValue);
        this._setDeckTrimDb(deck, 0);
        this._setDeckLowDb(deck, 0);
        this._setDeckMidDb(deck, 0);
        this._setDeckVocalDb(deck, 0);
        this._setDeckHighDb(deck, 0);
        this._setDeckVocalCut(deck, 0);
        this._setDeckFilter(deck, 'none', 20, 0.7);
        this._setDeckEchoSend(deck, 0);
    }

    _prepareDeck(deck, track, index, seekSec = 0) {
        if (!track || !track.path) return Promise.resolve(false);
        const rate = track.tempo_ratio && track.tempo_ratio > 0 ? track.tempo_ratio : 1.0;
        deck.baseRate = rate;

        if (deck.loadedPath === track.path && deck.audio.readyState >= 1) {
            deck.loadedIndex = index;
            deck.audio.playbackRate = rate;
            setPreservesPitch(deck.audio, true);
            this._setDeckTrimDb(deck, track.gain_trim_db || 0);
            try {
                const dur = Number.isFinite(deck.audio.duration) ? deck.audio.duration : track.duration_sec;
                deck.audio.currentTime = clamp(seekSec, 0, Math.max(0, dur - 0.5));
            } catch (_) {}
            return Promise.resolve(true);
        }

        deck.loadedPath = track.path;
        deck.loadedIndex = index;
        deck.audio.pause();
        deck.audio.src = buildStreamUrl(track.path);
        deck.audio.playbackRate = rate;
        setPreservesPitch(deck.audio, true);
        this._setDeckTrimDb(deck, track.gain_trim_db || 0);

        deck.readyPromise = new Promise((resolve) => {
            let done = false;
            const finish = (ok) => {
                if (done) return;
                done = true;
                deck.audio.removeEventListener('loadedmetadata', onMeta);
                deck.audio.removeEventListener('error', onErr);
                clearTimeout(timer);
                resolve(ok);
            };
            const onMeta = () => {
                try {
                    deck.audio.playbackRate = rate;
                    setPreservesPitch(deck.audio, true);
                    const dur = Number.isFinite(deck.audio.duration) ? deck.audio.duration : track.duration_sec;
                    deck.audio.currentTime = clamp(seekSec, 0, Math.max(0, dur - 0.5));
                } catch (_) {}
                finish(true);
            };
            const onErr = () => finish(false);
            const timer = setTimeout(() => finish(deck.audio.readyState >= 1), 8000);
            deck.audio.addEventListener('loadedmetadata', onMeta);
            deck.audio.addEventListener('error', onErr);
            deck.audio.load();
        });
        return deck.readyPromise;
    }

    loadSession(tracks, genre = null) {
        this.stop();
        this.tracks = Array.isArray(tracks) ? tracks : [];
        if (genre) this.genre = genre;
        this.currentIndex = 0;
        this.activeDeckId = 'A';
        this.lastError = null;
        this.activeActionLabel = this.tracks.length ? 'SESIÓN LISTA PARA PINCHAR' : 'SIN SESIÓN';
        this._emit();
    }

    async play(startIndex = 0) {
        if (!this.tracks.length) return;
        await this._resumeContext();
        const idx = clamp(startIndex, 0, this.tracks.length - 1);

        this._stopDecksOnly();
        this.currentIndex = idx;
        this.activeDeckId = 'A';
        this.transitionState = null;
        this.lastError = null;

        const track = this.tracks[idx];
        const deckA = this.decks.A;
        this._resetDeckDsp(deckA, 1);
        this._resetDeckDsp(this.decks.B, 0);

        const ok = await this._prepareDeck(deckA, track, idx, track.cue_in_sec || 0);
        if (!ok) {
            this.lastError = `No se pudo decodificar la pista "${track.name}"`;
            this._emit();
            return;
        }

        try {
            await deckA.audio.play();
            this.isPlaying = true;
            this.isPaused = false;
            this.activeActionLabel = `EN CABINA · ${track.cue_in_label || 'ENTRADA BEAT 1'}`;
            this._preloadNext(idx + 1, 'B');
            this._startTicker(50);
        } catch (err) {
            this.lastError = `Error reproduciendo audio: ${err?.message || err}`;
            this.isPlaying = false;
        }
        this._emit();
    }

    async pause() {
        if (!this.isPlaying) return;
        this.decks.A.audio.pause();
        this.decks.B.audio.pause();
        this.isPlaying = false;
        this.isPaused = true;
        this.activeActionLabel = 'SESIÓN EN PAUSA';
        this._stopTicker();
        this._emit();
    }

    async resume() {
        if (!this.isPaused || !this.tracks.length) return;
        await this._resumeContext();
        const active = this.decks[this.activeDeckId];
        try {
            await active.audio.play();
            if (this.transitionState) {
                const inDeck = this.decks[this.transitionState.inDeckId];
                await inDeck.audio.play().catch(() => {});
                if (this.transitionState.manualStartWallMs != null) {
                    const elapsed = this.transitionState.pausedElapsedSec || 0;
                    this.transitionState.manualStartWallMs = performance.now() - elapsed * 1000;
                }
            }
            this.isPlaying = true;
            this.isPaused = false;
            this.activeActionLabel = 'SESIÓN EN VIVO';
            this._startTicker(this.transitionState ? 20 : 50);
        } catch (err) {
            this.lastError = `Error reanudando sesión: ${err?.message || err}`;
        }
        this._emit();
    }

    _stopDecksOnly() {
        this._stopTicker();
        for (const id of ['A', 'B']) {
            const d = this.decks[id];
            try {
                d.audio.pause();
                d.audio.currentTime = 0;
                d.audio.playbackRate = d.baseRate || 1.0;
            } catch (_) {}
            this._resetDeckDsp(d, 0);
        }
        this.transitionState = null;
        this.phaseErrorMs = 0;
        this.isPhaseLocked = false;
    }

    stop() {
        this._stopDecksOnly();
        this.decks.A.loadedIndex = -1;
        this.decks.B.loadedIndex = -1;
        this.isPlaying = false;
        this.isPaused = false;
        this.activeActionLabel = 'SESIÓN DETENIDA';
        this._emit();
    }

    destroy() {
        this.stop();
        if (this.ctx) {
            try { this.ctx.close(); } catch (_) {}
            this.ctx = null;
        }
    }

    _preloadNext(nextIdx, deckId) {
        if (nextIdx >= this.tracks.length) return;
        const nextTrack = this.tracks[nextIdx];
        const deck = this.decks[deckId];
        this._prepareDeck(deck, nextTrack, nextIdx, nextTrack.cue_in_sec || 0);
    }

    async triggerNextTransition() {
        if (!this.isPlaying || this.transitionState) return;
        if (this.currentIndex >= this.tracks.length - 1) return;
        const outTrack = this.tracks[this.currentIndex];
        const outDeck = this.decks[this.activeDeckId];
        const nowTime = outDeck.audio.currentTime || 0;
        const outBeatSec = (outTrack.source_beat_sec || outTrack.beat_duration_sec || 0.63);
        const outBarSec = outBeatSec * (outTrack.beats_per_bar || 4);
        const rawDur = outTrack.transition_duration_sec || (this.genre === 'reggaeton' ? outBarSec * 2 : 12.0);
        const dur = this.genre === 'reggaeton'
            ? Math.max(outBarSec, rawDur)
            : Math.max(4.0, rawDur);
        await this._beginTransition(nowTime, nowTime + dur, true, dur);
    }

    _computeAlignedEntrySec(outTrack, outAudioTime, inTrack) {
        const outBeats = getBeatMetrics(outTrack, outAudioTime);
        const inDownbeat = Number(inTrack.first_downbeat_sec) || 0;
        const inEffBpm = Number(inTrack.genre_bpm || inTrack.synced_bpm || 128) || 128;
        const inBeatSec = Number(inTrack.source_beat_sec) > 0 ? Number(inTrack.source_beat_sec) : (60 / inEffBpm);
        const inBeatsPerBar = Math.max(1, Number(inTrack.beats_per_bar) || 4);
        const inBarSec = inBeatSec * inBeatsPerBar;

        const baseCue = Number(inTrack.cue_in_sec) || 0;
        // Encontrar el compás entero más cercano al cue_in y sumar la fase exacta actual del deck saliente
        const barsFromDownbeat = Math.max(0, Math.round((baseCue - inDownbeat) / inBarSec));
        const outPhaseInBar = ((outBeats.totalBeats % outBeats.beatsPerBar) + outBeats.beatsPerBar) % outBeats.beatsPerBar;
        const aligned = inDownbeat + barsFromDownbeat * inBarSec + (outPhaseInBar / outBeats.beatsPerBar) * inBarSec;
        return clamp(aligned, 0, Math.max(0, (inTrack.duration_sec || 60) - inBarSec));
    }

    async _beginTransition(startAudioTime, endAudioTime, isManual = false, manualDurationSec = 12.0) {
        if (this.transitionState) return;
        const nextIdx = this.currentIndex + 1;
        if (nextIdx >= this.tracks.length) return;

        const outDeckId = this.activeDeckId;
        const inDeckId = outDeckId === 'A' ? 'B' : 'A';
        const outTrack = this.tracks[this.currentIndex];
        const inTrack = this.tracks[nextIdx];
        const outDeck = this.decks[outDeckId];
        const inDeck = this.decks[inDeckId];

        this.transitionState = {
            outDeckId,
            inDeckId,
            startAudioTime,
            endAudioTime: Math.max(startAudioTime + 0.5, endAudioTime),
            manualStartWallMs: isManual ? performance.now() : null,
            durationWallSec: manualDurationSec,
            swapped: false,
            starting: true,
            phaseHardSynced: false,
            startedAtMs: performance.now(),
        };

        const alignedCueIn = this._computeAlignedEntrySec(outTrack, outDeck.audio.currentTime || startAudioTime, inTrack);
        await this._prepareDeck(inDeck, inTrack, nextIdx, alignedCueIn);
        if (!this.transitionState || !this.isPlaying) return;

        inDeck.manualEqOverride = false;
        outDeck.manualEqOverride = false;

        // Volver a alinear exactamente justo antes de arrancar play() por si el preload tardó unos ms
        const freshEntry = this._computeAlignedEntrySec(outTrack, outDeck.audio.currentTime || startAudioTime, inTrack);
        try {
            inDeck.audio.currentTime = freshEntry;
        } catch (_) {}

        this._setDeckLowDb(inDeck, this.genre === 'reggaeton' ? -28 : -24);
        this._setDeckMidDb(inDeck, this.genre === 'reggaeton' ? -18 : -6);
        this._setDeckVocalDb(inDeck, this.genre === 'reggaeton' ? -20 : 0);
        this._setDeckVocalCut(inDeck, this.genre === 'reggaeton' ? 1.0 : 0);
        this._setDeckHighDb(inDeck, this.genre === 'reggaeton' ? -2.5 : 2);
        this._setDeckFilter(inDeck, 'none', 20, 0.75);
        this._setDeckEchoSend(inDeck, 0);
        this._setDeckGain(inDeck, this.genre === 'reggaeton' ? 0.58 : 0.05);
        if (this.transitionState) {
            this.transitionState.inEntrySec = freshEntry;
            this.transitionState.inLoopedBars = 0;
        }
        this.activeActionLabel = this.genre === 'reggaeton'
            ? 'REGGAETÓN · ENTRADA BASE DEMBOW (VOZ ENTRANTE SILENCIADA)'
            : 'SINCRONIZANDO FASE Y ENTRANDO EN BEAT';

        try {
            await inDeck.audio.play();
            if (this.transitionState) {
                this.transitionState.starting = false;
                this.transitionState.startedAtMs = performance.now();
                this._startTicker(20);
            }
        } catch (err) {
            this.lastError = `Error lanzando mezcla entrante: ${err?.message || err}`;
            this._completeTransition();
        }
    }

    _runBeatPhaseLock(outDeck, inDeck, outTrack, inTrack, ts) {
        if (!outDeck || !inDeck || !outTrack || !inTrack || inDeck.audio.paused) return;
        const outTime = outDeck.audio.currentTime || 0;
        const inTime = inDeck.audio.currentTime || 0;
        const outM = getBeatMetrics(outTrack, outTime);
        const inM = getBeatMetrics(inTrack, inTime);
        const diffBeats = wrapPhaseDelta(outM.beatFrac - inM.beatFrac);

        const outLiveRate = outDeck.audio.playbackRate || outDeck.baseRate || 1.0;
        const outSrcBpm = Number(outTrack.genre_bpm || outTrack.synced_bpm || 128) || 128;
        const outLiveBpm = outSrcBpm * outLiveRate;
        const inSrcBpm = Number(inTrack.genre_bpm || 0);
        const targetBaseRate = inSrcBpm > 20
            ? clamp(outLiveBpm / inSrcBpm, 0.85, 1.15)
            : (inDeck.baseRate || 1.0);

        const errorMs = diffBeats * (60000 / Math.max(50, outLiveBpm));
        this.phaseErrorMs = Math.round(errorMs);
        this.isPhaseLocked = Math.abs(errorMs) <= 10;

        // Corrección instantánea de latencia de arranque antes de abrir los subgraves (sin corte audible)
        const elapsedSinceStart = performance.now() - (ts.startedAtMs || 0);
        const lastHardSyncAt = ts.lastHardSyncAtMs || 0;
        if (
            !ts.swapped &&
            elapsedSinceStart >= 60 &&
            elapsedSinceStart <= 650 &&
            elapsedSinceStart - lastHardSyncAt >= 180 &&
            Math.abs(errorMs) > 16
        ) {
            ts.lastHardSyncAtMs = elapsedSinceStart;
            ts.phaseHardSynced = true;
            try {
                const dur = Number.isFinite(inDeck.audio.duration) ? inDeck.audio.duration : (inTrack.duration_sec || 60);
                inDeck.audio.currentTime = clamp(inTime + diffBeats * inM.srcBeatSec, 0, Math.max(0, dur - 0.5));
            } catch (_) {}
            return;
        }

        // Key Lock / Master Tempo activo durante cualquier ajuste de pitch para proteger voces
        setPreservesPitch(inDeck.audio, true);
        // Jogwheel pitch-bend continuo con matching dinámico del tempo efectivo del deck saliente
        if (Math.abs(errorMs) > 5) {
            const nudge = clamp(diffBeats * 0.42, -0.035, 0.035);
            inDeck.audio.playbackRate = targetBaseRate * (1 + nudge);
        } else if (Math.abs(inDeck.audio.playbackRate - targetBaseRate) > 0.0002) {
            inDeck.audio.playbackRate = targetBaseRate;
        }
    }

    _completeTransition() {
        const ts = this.transitionState;
        if (!ts) return;
        const outDeck = this.decks[ts.outDeckId];
        const inDeck = this.decks[ts.inDeckId];

        try { outDeck.audio.pause(); } catch (_) {}
        this._resetDeckDsp(outDeck, 0);

        if (!inDeck.manualEqOverride) {
            this._setDeckLowDb(inDeck, 0);
            this._setDeckMidDb(inDeck, 0);
            this._setDeckVocalDb(inDeck, 0);
            this._setDeckHighDb(inDeck, 0);
            this._setDeckVocalCut(inDeck, 0);
            this._setDeckFilter(inDeck, 'none', 20, 0.7);
            this._setDeckEchoSend(inDeck, 0);
        }
        setPreservesPitch(inDeck.audio, true);
        inDeck.audio.playbackRate = inDeck.baseRate || 1.0;
        this._setDeckGain(inDeck, 1);

        this.activeDeckId = ts.inDeckId;
        const landedIdx = this.tracks.findIndex((t) => t.path === inDeck.loadedPath);
        this.currentIndex = landedIdx >= 0
            ? landedIdx
            : Math.min(this.tracks.length - 1, this.currentIndex + 1);
        inDeck.loadedIndex = this.currentIndex;
        this.transitionState = null;
        this.phaseErrorMs = 0;
        this.isPhaseLocked = false;
        this.activeActionLabel = 'MEZCLA COMPLETADA · EN GROOVE';
        this._startTicker(50);

        this._preloadNext(this.currentIndex + 1, ts.outDeckId);
        this._emit();
    }

    updateQueue(newTracks) {
        const list = Array.isArray(newTracks) ? [...newTracks] : [];
        if (!this.isPlaying && !this.isPaused) {
            this.tracks = list;
            this.currentIndex = 0;
            this._emit();
            return;
        }

        const activeDeck = this.decks[this.activeDeckId];
        const standbyId = this.activeDeckId === 'A' ? 'B' : 'A';
        const standbyDeck = this.decks[standbyId];
        const activePath = activeDeck?.loadedPath || this.tracks[this.currentIndex]?.path || null;

        this.tracks = list;
        if (activePath) {
            const newActiveIdx = this.tracks.findIndex((t) => t.path === activePath);
            if (newActiveIdx >= 0) {
                this.currentIndex = newActiveIdx;
                activeDeck.loadedIndex = newActiveIdx;
            }
        }

        if (this.transitionState) {
            const outDeck = this.decks[this.transitionState.outDeckId];
            const inDeck = this.decks[this.transitionState.inDeckId];
            if (outDeck?.loadedPath) {
                const outIdx = this.tracks.findIndex((t) => t.path === outDeck.loadedPath);
                if (outIdx >= 0) {
                    outDeck.loadedIndex = outIdx;
                    this.currentIndex = outIdx;
                }
            }
            if (inDeck?.loadedPath) {
                const inIdx = this.tracks.findIndex((t) => t.path === inDeck.loadedPath);
                if (inIdx >= 0) inDeck.loadedIndex = inIdx;
            }
        } else {
            const nextIdx = this.currentIndex + 1;
            const newNextTrack = this.tracks[nextIdx] || null;
            if (!newNextTrack) {
                standbyDeck.loadedPath = null;
                standbyDeck.loadedIndex = -1;
                try {
                    standbyDeck.audio.pause();
                    standbyDeck.audio.removeAttribute('src');
                    standbyDeck.audio.load();
                } catch (_) {}
            } else if (standbyDeck.loadedPath !== newNextTrack.path) {
                this._preloadNext(nextIdx, standbyId);
            } else {
                standbyDeck.loadedIndex = nextIdx;
            }
        }
        this._emit();
    }

    _startTicker(intervalMs = 50) {
        this._stopTicker();
        this.tickerId = setInterval(() => this._tick(), intervalMs);
    }

    _stopTicker() {
        if (this.tickerId !== null) {
            clearInterval(this.tickerId);
            this.tickerId = null;
        }
    }

    _applyGrooveSculpting(activeDeck, track, curTime, hasNext) {
        if (!this.autoEqEnabled || activeDeck.manualEqOverride) return;
        const isAcoustic = this.genre === 'pop_rock' || this.genre === 'musica_espanola' || this.genre === 'flamenco';
        const transStart = track.transition_start_sec || track.cue_out_sec;
        const distToMix = transStart - curTime;
        const barSec = (track.beat_duration_sec || 0.5) * (track.beats_per_bar || 4);
        const teaseWindow = barSec * 4;

        if (hasNext && distToMix > 0 && distToMix <= teaseWindow) {
            // Pre-mezcla en los últimos 4 compases: ligera tensión en filtro y aire en treble
            const t = clamp(1 - distToMix / teaseWindow, 0, 1);
            this._setDeckLowDb(activeDeck, isAcoustic ? 0 : lerp(1.0, 0, t));
            this._setDeckMidDb(activeDeck, lerp(0, 0.8, t));
            this._setDeckHighDb(activeDeck, lerp(0.5, 1.5, t));
            this._setDeckFilter(activeDeck, isAcoustic ? 'none' : 'highpass', isAcoustic ? 20 : lerp(24, 95, t), 0.75);
            this.activeActionLabel = 'BUILD-UP PRE-MEZCLA (4 COMPASES · AIRE EN TREBLE)';
            return;
        }

        // Esculpido dinámico por fraseo durante el groove principal
        const m = getBeatMetrics(track, curTime);
        const phrasePhase = Math.floor((m.barNumber - 1) / 8) % 2;
        if (!isAcoustic) {
            const subBoost = phrasePhase === 0 ? 1.2 : 0.6;
            const airBoost = phrasePhase === 1 ? 1.0 : 0.4;
            this._setDeckLowDb(activeDeck, subBoost);
            this._setDeckMidDb(activeDeck, 0);
            this._setDeckHighDb(activeDeck, airBoost);
            this._setDeckFilter(activeDeck, 'none', 20, 0.7);
            this.activeActionLabel = phrasePhase === 0
                ? `GROOVE · SUB-GRAVES +${subBoost.toFixed(1)}dB (COMPÁS ${m.barNumber})`
                : `GROOVE · BRILLO TREBLE +${airBoost.toFixed(1)}dB (COMPÁS ${m.barNumber})`;
        } else {
            this._setDeckLowDb(activeDeck, 0);
            this._setDeckMidDb(activeDeck, 0.4);
            this._setDeckHighDb(activeDeck, 0.5);
            this._setDeckFilter(activeDeck, 'none', 20, 0.7);
            this.activeActionLabel = `GROOVE ORGÁNICO · COMPÁS ${m.barNumber}`;
        }
    }

    _tick() {
        if (!this.isPlaying || !this.tracks.length) return;
        const track = this.tracks[this.currentIndex];
        const activeDeck = this.decks[this.activeDeckId];
        if (!track || !activeDeck) return;

        const curTime = activeDeck.audio.currentTime || 0;
        const hasNext = this.currentIndex < this.tracks.length - 1;

        if (!this.transitionState) {
            if (hasNext && (curTime >= track.transition_start_sec || activeDeck.audio.ended)) {
                this._beginTransition(track.transition_start_sec, track.cue_out_sec, false);
            } else if (!hasNext && (curTime >= track.cue_out_sec || activeDeck.audio.ended)) {
                this.stop();
                return;
            } else {
                this._applyGrooveSculpting(activeDeck, track, curTime, hasNext);
            }
        } else {
            const ts = this.transitionState;
            const outDeck = this.decks[ts.outDeckId];
            const inDeck = this.decks[ts.inDeckId];
            const inTrack = this.tracks[inDeck.loadedIndex] || this.tracks[this.currentIndex + 1];
            const outTime = outDeck.audio.currentTime || 0;

            let progress = 0;
            if (ts.manualStartWallMs != null) {
                const elapsedWall = (performance.now() - ts.manualStartWallMs) / 1000;
                ts.pausedElapsedSec = elapsedWall;
                progress = elapsedWall / Math.max(0.5, ts.durationWallSec);
            } else {
                const span = Math.max(0.5, ts.endAudioTime - ts.startAudioTime);
                progress = (outTime - ts.startAudioTime) / span;
            }

            if (outDeck.audio.ended || progress >= 1.0) {
                this._completeTransition();
                return;
            }

            if (!ts.starting) {
                this._runBeatPhaseLock(outDeck, inDeck, track, inTrack, ts);
                // Micro-loop de 1 compás en base rítmica para reggaetón original cuando el outro se agota antes de tiempo
                if (
                    this.genre === 'reggaeton'
                    && track.loop_base_bars >= 1
                    && !ts.loopedOnce
                    && progress < 0.85
                    && track.cue_out_sec > 0
                    && outTime >= track.cue_out_sec - 0.14
                ) {
                    const loopBarSec = (track.source_beat_sec || track.beat_duration_sec || 0.63) * (track.beats_per_bar || 4);
                    if (outTime > loopBarSec + 0.2) {
                        ts.loopedOnce = true;
                        try {
                            outDeck.audio.currentTime = Math.max(0, outTime - loopBarSec);
                        } catch (_) {}
                    }
                }
            }

            const p = clamp(progress, 0, 1);
            const hasLowSwap = track.eq_low_swap_sec != null;
            const totalSpan = Math.max(0.5, (track.cue_out_sec || 0) - (track.transition_start_sec || 0));
            const computedSwapRatio = hasLowSwap && totalSpan > 0.5
                ? clamp((track.eq_low_swap_sec - (track.transition_start_sec || 0)) / totalSpan, 0.35, 0.90)
                : 0.75;
            const computedHandoffRatio = this.genre === 'reggaeton'
                ? clamp(Math.min(computedSwapRatio, 0.50), 0.35, computedSwapRatio)
                : 0.50;

            if (!ts.starting && this.genre === 'reggaeton' && inTrack) {
                // Bucle rítmico corto de 1 compás sobre la base entrante antes del relevo vocal (evita entrada temprana de voz en originales)
                const inBarSec = (inTrack.source_beat_sec || inTrack.beat_duration_sec || 0.63) * (inTrack.beats_per_bar || 4);
                const inEntry = Number.isFinite(ts.inEntrySec) ? ts.inEntrySec : (inTrack.cue_in_sec || 0);
                const inElapsed = (inDeck.audio.currentTime || 0) - inEntry;
                const totalSpanEst = Math.max(0.5, ts.manualStartWallMs != null ? (ts.durationWallSec || 5) : ((track.cue_out_sec || 0) - (track.transition_start_sec || 0)));
                const remBeforeHandoffSec = (computedHandoffRatio - p) * totalSpanEst;
                if (
                    inTrack.reggaeton_edition === 'original'
                    && inTrack.loop_base_bars >= 1
                    && remBeforeHandoffSec >= inBarSec * 0.45
                    && inElapsed >= inBarSec - 0.02
                    && (ts.inLoopedBars || 0) < 3
                ) {
                    ts.inLoopedBars = (ts.inLoopedBars || 0) + 1;
                    try {
                        inDeck.audio.currentTime = Math.max(inEntry, (inDeck.audio.currentTime || inEntry) - inBarSec);
                    } catch (_) {}
                }
            }

            const halfBeatDelaySec = (track.beat_duration_sec || 0.63) * 0.5;
            const mix = computeTransitionMixState(this.genre, track.filter_type, track.crossfade_curve, hasLowSwap, p, {
                swapRatio: computedSwapRatio,
                handoffRatio: computedHandoffRatio,
                echoEnabled: track.echo_out_sec != null || this.genre === 'reggaeton',
            });

            this._setDeckGain(outDeck, mix.outGain);
            this._setDeckGain(inDeck, mix.inGain);
            this._setDeckEchoSend(outDeck, mix.echoSend || 0, halfBeatDelaySec);
            ts.swapped = mix.swapped;

            if (this.autoEqEnabled) {
                if (!outDeck.manualEqOverride) {
                    this._setDeckLowDb(outDeck, mix.outLow);
                    this._setDeckMidDb(outDeck, mix.outMid);
                    this._setDeckVocalDb(outDeck, mix.outVocalDb ?? 0);
                    this._setDeckVocalCut(outDeck, mix.outVocalCut ?? 0);
                    this._setDeckHighDb(outDeck, mix.outHigh);
                    this._setDeckFilter(outDeck, mix.outFilterType, mix.outFilterFreq, 0.85);
                }
                if (!inDeck.manualEqOverride) {
                    this._setDeckLowDb(inDeck, mix.inLow);
                    this._setDeckMidDb(inDeck, mix.inMid);
                    this._setDeckVocalDb(inDeck, mix.inVocalDb ?? 0);
                    this._setDeckVocalCut(inDeck, mix.inVocalCut ?? 0);
                    this._setDeckHighDb(inDeck, mix.inHigh);
                    this._setDeckFilter(inDeck, 'none', 20, 0.75);
                }
                this.activeActionLabel = mix.actionLabel;
            }
        }

        this._emit();
    }

    getSnapshot() {
        const currentTrack = this.tracks[this.currentIndex] || null;
        const nextTrack = this.tracks[this.currentIndex + 1] || null;
        const activeDeck = this.decks[this.activeDeckId];
        const standbyId = this.activeDeckId === 'A' ? 'B' : 'A';

        const activeTime = activeDeck?.audio?.currentTime || 0;
        let phase = 'IDLE';
        let countdownSec = null;
        let crossfader = this.activeDeckId === 'A' ? 0 : 1;

        if (this.isPlaying && currentTrack) {
            if (this.transitionState) {
                phase = this.transitionState.swapped ? 'EQ SWAP' : 'MEZCLA ACTIVA';
                const outIsA = this.transitionState.outDeckId === 'A';
                const inGain = this.decks[this.transitionState.inDeckId].gainValue;
                crossfader = outIsA ? inGain : (1 - inGain);
            } else if (activeTime < (currentTrack.cue_in_sec || 0) + (currentTrack.phrase_duration_sec || 8)) {
                phase = 'ENTRADA';
            } else {
                phase = 'GROOVE';
            }
            if (nextTrack) {
                countdownSec = Math.max(0, (currentTrack.transition_start_sec || 0) - activeTime);
            }
        } else if (this.isPaused) {
            phase = 'PAUSA';
        }

        const isSessionLive = this.isPlaying || this.isPaused;
        const lockedUntilIndex = !isSessionLive
            ? -1
            : (this.transitionState ? this.currentIndex + 1 : this.currentIndex);

        const deckATrack = this.tracks[this.decks.A.loadedIndex] || (!isSessionLive ? (this.tracks[0] || null) : null);
        const deckBTrack = this.tracks[this.decks.B.loadedIndex] || (!isSessionLive ? (this.tracks[1] || null) : null);
        const deckASpinning = Boolean(
            this.isPlaying &&
            (this.activeDeckId === 'A' || (this.transitionState && (this.transitionState.outDeckId === 'A' || this.transitionState.inDeckId === 'A')))
        );
        const deckBSpinning = Boolean(
            this.isPlaying &&
            (this.activeDeckId === 'B' || (this.transitionState && (this.transitionState.outDeckId === 'B' || this.transitionState.inDeckId === 'B')))
        );

        const serializeDeck = (id, track, isSpinning) => {
            const d = this.decks[id];
            const cur = d.audio.currentTime || 0;
            const m = getBeatMetrics(track, cur);
            return {
                track,
                currentTime: cur,
                duration: Number.isFinite(d.audio.duration) ? d.audio.duration : (track?.duration_sec || 0),
                gain: d.gainValue,
                trimDb: d.trimDb,
                lowDb: d.lowGainDb,
                midDb: d.midGainDb,
                highDb: d.highGainDb,
                filterType: d.filterType,
                filterFreq: d.filterFreq,
                manualEqOverride: d.manualEqOverride,
                barNumber: m.barNumber,
                beatInBar: m.beatInBar,
                isActive: this.activeDeckId === id,
                isSpinning,
            };
        };

        return {
            isPlaying: this.isPlaying,
            isPaused: this.isPaused,
            isSessionLive,
            lockedUntilIndex,
            currentIndex: this.currentIndex,
            activeDeckId: this.activeDeckId,
            standbyDeckId: standbyId,
            currentTrack,
            nextTrack,
            phase,
            countdownSec,
            crossfader,
            masterVolume: this.masterVolume,
            autoEqEnabled: this.autoEqEnabled,
            isTransitioning: Boolean(this.transitionState),
            eqSwapped: Boolean(this.transitionState?.swapped),
            phaseErrorMs: this.phaseErrorMs,
            isPhaseLocked: this.isPhaseLocked,
            activeActionLabel: this.activeActionLabel,
            lastError: this.lastError,
            decks: {
                A: serializeDeck('A', deckATrack, deckASpinning),
                B: serializeDeck('B', deckBTrack, deckBSpinning),
            },
        };
    }

    _emit() {
        this.onStateChange(this.getSnapshot());
    }
}

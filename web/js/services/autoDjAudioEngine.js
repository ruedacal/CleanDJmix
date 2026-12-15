// Motor de mezcla Dual-Deck Web Audio API para AutoDJ (multiplataforma: Desktop, Web, iOS, Android).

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

function computeCrossfadeGains(curve, progress) {
    const p = Math.max(0, Math.min(1, progress));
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

export class AutoDjAudioEngine {
    constructor(onStateChange) {
        this.onStateChange = typeof onStateChange === 'function' ? onStateChange : () => {};
        this.ctx = null;
        this.masterGain = null;
        this.masterVolume = 0.9;
        this.tracks = [];
        this.currentIndex = 0;
        this.activeDeckId = 'A';
        this.isPlaying = false;
        this.isPaused = false;
        this.transitionState = null; // { outDeckId, inDeckId, startAudioTime, endAudioTime, manualStartWallMs, durationWallSec, swapped }
        this.tickerId = null;
        this.lastError = null;
        this.graphReady = false;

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
            lowShelf: null,
            sweepFilter: null,
            gainNode: null,
            loadedPath: null,
            loadedIndex: -1,
            readyPromise: null,
            gainValue: 0,
            lowGainDb: 0,
            filterFreq: 20,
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

            for (const id of ['A', 'B']) {
                const deck = this.decks[id];
                deck.audio.volume = 1;
                deck.audio.muted = false;
                deck.source = this.ctx.createMediaElementSource(deck.audio);
                deck.lowShelf = this.ctx.createBiquadFilter();
                deck.lowShelf.type = 'lowshelf';
                deck.lowShelf.frequency.value = 180;
                deck.lowShelf.gain.value = 0;

                deck.sweepFilter = this.ctx.createBiquadFilter();
                deck.sweepFilter.type = 'allpass';
                deck.sweepFilter.frequency.value = 20;
                deck.sweepFilter.Q.value = 0.7;

                deck.gainNode = this.ctx.createGain();
                deck.gainNode.gain.value = id === this.activeDeckId ? 1 : 0;

                deck.source.connect(deck.lowShelf);
                deck.lowShelf.connect(deck.sweepFilter);
                deck.sweepFilter.connect(deck.gainNode);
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

    setMasterVolume(vol) {
        this.masterVolume = Math.max(0, Math.min(1, Number(vol) || 0));
        if (this.masterGain && this.ctx) {
            this.masterGain.gain.setTargetAtTime(this.masterVolume, this.ctx.currentTime, 0.02);
        } else {
            for (const id of ['A', 'B']) {
                const d = this.decks[id];
                d.audio.volume = d.gainValue * this.masterVolume;
            }
        }
        this._emit();
    }

    _setDeckGain(deck, value) {
        const clamped = Math.max(0, Math.min(1, value));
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

    _setDeckLowDb(deck, db) {
        deck.lowGainDb = db;
        if (deck.lowShelf && this.ctx) {
            deck.lowShelf.gain.setTargetAtTime(db, this.ctx.currentTime, 0.04);
        }
    }

    _setDeckFilter(deck, type, freq, q = 0.7) {
        deck.filterFreq = freq;
        if (!deck.sweepFilter || !this.ctx) return;
        const targetType = type === 'none' ? 'allpass' : (type === 'bandpass' ? 'highpass' : type);
        if (deck.sweepFilter.type !== targetType) {
            deck.sweepFilter.type = targetType;
        }
        deck.sweepFilter.Q.setTargetAtTime(q, this.ctx.currentTime, 0.02);
        deck.sweepFilter.frequency.setTargetAtTime(freq, this.ctx.currentTime, 0.02);
    }

    _resetDeckDsp(deck, gainValue = 0) {
        this._setDeckGain(deck, gainValue);
        this._setDeckLowDb(deck, 0);
        this._setDeckFilter(deck, 'none', 20, 0.7);
    }

    _prepareDeck(deck, track, index, seekSec = 0) {
        if (!track || !track.path) return Promise.resolve(false);
        const rate = track.tempo_ratio && track.tempo_ratio > 0 ? track.tempo_ratio : 1.0;

        if (deck.loadedPath === track.path && deck.audio.readyState >= 1) {
            deck.loadedIndex = index;
            deck.audio.playbackRate = rate;
            setPreservesPitch(deck.audio, true);
            try {
                const dur = Number.isFinite(deck.audio.duration) ? deck.audio.duration : track.duration_sec;
                deck.audio.currentTime = Math.max(0, Math.min(seekSec, Math.max(0, dur - 0.5)));
            } catch (_) {}
            return Promise.resolve(true);
        }

        deck.loadedPath = track.path;
        deck.loadedIndex = index;
        deck.audio.pause();
        deck.audio.src = buildStreamUrl(track.path);
        deck.audio.playbackRate = rate;
        setPreservesPitch(deck.audio, true);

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
                    deck.audio.currentTime = Math.max(0, Math.min(seekSec, Math.max(0, dur - 0.5)));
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

    loadSession(tracks) {
        this.stop();
        this.tracks = Array.isArray(tracks) ? tracks : [];
        this.currentIndex = 0;
        this.activeDeckId = 'A';
        this.lastError = null;
        this._emit();
    }

    async play(startIndex = 0) {
        if (!this.tracks.length) return;
        await this._resumeContext();
        const idx = Math.max(0, Math.min(this.tracks.length - 1, startIndex));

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
            this._preloadNext(idx + 1, 'B');
            this._startTicker();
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
            this._startTicker();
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
            } catch (_) {}
            this._resetDeckDsp(d, 0);
        }
        this.transitionState = null;
    }

    stop() {
        this._stopDecksOnly();
        this.decks.A.loadedIndex = -1;
        this.decks.B.loadedIndex = -1;
        this.isPlaying = false;
        this.isPaused = false;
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
        const dur = Math.max(1.0, outTrack.transition_duration_sec || 4.0);
        await this._beginTransition(nowTime, nowTime + dur, true, dur);
    }

    async _beginTransition(startAudioTime, endAudioTime, isManual = false, manualDurationSec = 4.0) {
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
        };

        await this._prepareDeck(inDeck, inTrack, nextIdx, inTrack.cue_in_sec || 0);
        if (!this.transitionState || !this.isPlaying) return;

        const hasSwap = outTrack.eq_low_swap_sec != null;
        this._setDeckLowDb(inDeck, hasSwap ? -20 : 0);
        this._setDeckFilter(inDeck, 'none', 20, 0.7);
        this._setDeckGain(inDeck, 0.01);

        if (outTrack.filter_type === 'highpass') {
            this._setDeckFilter(outDeck, 'highpass', 24, 0.75);
        } else if (outTrack.filter_type === 'lowpass') {
            this._setDeckFilter(outDeck, 'lowpass', 18000, 0.75);
        } else if (outTrack.filter_type === 'bandpass') {
            this._setDeckFilter(outDeck, 'bandpass', 30, 1.1);
        }

        try {
            await inDeck.audio.play();
            if (this.transitionState) {
                this.transitionState.starting = false;
            }
        } catch (err) {
            this.lastError = `Error lanzando mezcla entrante: ${err?.message || err}`;
            this._completeTransition();
        }
    }

    _completeTransition() {
        const ts = this.transitionState;
        if (!ts) return;
        const outDeck = this.decks[ts.outDeckId];
        const inDeck = this.decks[ts.inDeckId];

        try { outDeck.audio.pause(); } catch (_) {}
        this._resetDeckDsp(outDeck, 0);
        this._setDeckLowDb(inDeck, 0);
        this._setDeckFilter(inDeck, 'none', 20, 0.7);
        this._setDeckGain(inDeck, 1);

        this.activeDeckId = ts.inDeckId;
        const landedIdx = this.tracks.findIndex((t) => t.path === inDeck.loadedPath);
        this.currentIndex = landedIdx >= 0
            ? landedIdx
            : Math.min(this.tracks.length - 1, this.currentIndex + 1);
        inDeck.loadedIndex = this.currentIndex;
        this.transitionState = null;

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

    _startTicker() {
        this._stopTicker();
        this.tickerId = setInterval(() => this._tick(), 50);
    }

    _stopTicker() {
        if (this.tickerId !== null) {
            clearInterval(this.tickerId);
            this.tickerId = null;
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
            }
        } else {
            const ts = this.transitionState;
            const outDeck = this.decks[ts.outDeckId];
            const inDeck = this.decks[ts.inDeckId];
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

            const p = Math.max(0, Math.min(1, progress));
            const { outGain, inGain } = computeCrossfadeGains(track.crossfade_curve, p);
            this._setDeckGain(outDeck, outGain);
            this._setDeckGain(inDeck, inGain);

            // Barrido quirúrgico de filtro según género
            if (track.filter_type === 'highpass') {
                this._setDeckFilter(outDeck, 'highpass', 20 * Math.pow(70, p), 0.75);
            } else if (track.filter_type === 'lowpass') {
                this._setDeckFilter(outDeck, 'lowpass', 20000 * Math.pow(0.018, p), 0.75);
            } else if (track.filter_type === 'bandpass') {
                this._setDeckFilter(outDeck, 'bandpass', 20 * Math.pow(90, p), 1.1);
            }

            // Relevo quirúrgico de sub-graves (Low-End Swap) en el punto medio/cue exacto
            const swapDue = track.eq_low_swap_sec != null && (
                ts.manualStartWallMs != null ? p >= 0.5 : outTime >= track.eq_low_swap_sec
            );
            if (!ts.swapped && swapDue) {
                ts.swapped = true;
                this._setDeckLowDb(outDeck, -22);
                this._setDeckLowDb(inDeck, 0);
            }
        }

        this._emit();
    }

    getSnapshot() {
        const currentTrack = this.tracks[this.currentIndex] || null;
        const nextTrack = this.tracks[this.currentIndex + 1] || null;
        const activeDeck = this.decks[this.activeDeckId];
        const standbyId = this.activeDeckId === 'A' ? 'B' : 'A';
        const standbyDeck = this.decks[standbyId];

        const activeTime = activeDeck?.audio?.currentTime || 0;
        let phase = 'IDLE';
        let countdownSec = null;
        let crossfader = this.activeDeckId === 'A' ? 0 : 1; // 0 = A, 1 = B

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
            isTransitioning: Boolean(this.transitionState),
            eqSwapped: Boolean(this.transitionState?.swapped),
            lastError: this.lastError,
            decks: {
                A: {
                    track: deckATrack,
                    currentTime: this.decks.A.audio.currentTime || 0,
                    duration: Number.isFinite(this.decks.A.audio.duration) ? this.decks.A.audio.duration : (deckATrack?.duration_sec || 0),
                    gain: this.decks.A.gainValue,
                    lowDb: this.decks.A.lowGainDb,
                    isActive: this.activeDeckId === 'A',
                    isSpinning: deckASpinning,
                },
                B: {
                    track: deckBTrack,
                    currentTime: this.decks.B.audio.currentTime || 0,
                    duration: Number.isFinite(this.decks.B.audio.duration) ? this.decks.B.audio.duration : (deckBTrack?.duration_sec || 0),
                    gain: this.decks.B.gainValue,
                    lowDb: this.decks.B.lowGainDb,
                    isActive: this.activeDeckId === 'B',
                    isSpinning: deckBSpinning,
                },
            },
        };
    }

    _emit() {
        this.onStateChange(this.getSnapshot());
    }
}

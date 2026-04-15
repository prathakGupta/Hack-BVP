from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from app.core.config import settings
from app.services.audio_engine import analyze_audio_chunk, arousal_from_stress
from app.services.node_bridge import post_vocal_stress_event
from app.services.groq_voice import transcribe_audio, analyze_and_respond

# ── Tuned constants ──────────────────────────────────────────────────────────
# At 16kHz with 4096-sample chunks, each chunk = 0.256s.
# 15 chunks ≈ 3.84s of silence — allows natural speech pauses (2-3s)
SILENCE_CHUNKS_TO_CLOSE_UTTERANCE = 15

# Minimum speech duration to bother transcribing (skip coughs, clicks, etc.)
MIN_UTTERANCE_SECONDS = 0.8

# How often to send real-time emotion updates (not too fast to flood WS)
EMOTION_UPDATE_INTERVAL_SECONDS = 1.0

# Maximum audio buffer to keep (prevents memory buildup on long speeches)
MAX_BUFFER_SECONDS = 30

# Fallback responses when Groq is unavailable
FALLBACK_RESPONSES = {
    "calm": "I hear you. Keep speaking at your pace, one thought at a time.",
    "mild_anxiety": "You are carrying a lot. Inhale for four counts, then exhale slowly.",
    "high_anxiety": "You're safe right now. Feel your feet on the ground and name three things you can see.",
}


@dataclass
class VoiceSession:
    user_id: str | None = None
    task_context: str | None = None
    sample_rate: int = settings.VOICE_SAMPLE_RATE
    vad_threshold: float = settings.VOICE_VAD_THRESHOLD
    speech_chunks: list[np.ndarray] = field(default_factory=list)
    is_speaking: bool = False
    silence_chunks: int = 0
    last_emotion: str = "calm"
    last_emotion_emit: float = 0.0
    pending_vocal_stress_event: dict[str, Any] | None = None
    # Track the vocal emotion detected during speech for passing to Groq
    _speaking_emotion: str = "calm"
    _speaking_aura_arousal: float = 5.0

    def process_chunk(self, payload: bytes) -> list[dict[str, Any]]:
        if not payload:
            return []

        try:
            samples = np.frombuffer(payload, dtype=np.float32)
        except ValueError:
            return []

        if samples.size == 0:
            return []

        # Quick RMS check (much faster than full analyze_audio_chunk)
        rms = float(np.sqrt(np.mean(np.square(samples))))
        messages: list[dict[str, Any]] = []
        now = time.monotonic()

        # Only run full analysis every EMOTION_UPDATE_INTERVAL for real-time updates
        should_emit_emotion = (now - self.last_emotion_emit) >= EMOTION_UPDATE_INTERVAL_SECONDS
        
        if should_emit_emotion and self.is_speaking:
            features = analyze_audio_chunk(samples)
            self._speaking_emotion = features.emotion
            self._speaking_aura_arousal = getattr(features, 'arousal_score', 5.0)
            messages.append({
                "type": "emotion_update",
                "emotion": features.emotion,
                "pitch_score": features.pitch_score,
                "cadence_score": features.cadence_score,
                "arousal_score": getattr(features, 'arousal_score', 5.0),
                "confidence": getattr(features, 'confidence', 0.0),
                "jitter": getattr(features, 'jitter', 0.0),
                "shimmer": getattr(features, 'shimmer', 0.0),
                "hnr": getattr(features, 'hnr', 0.0),
                "f0_mean": getattr(features, 'f0_mean', 0.0),
            })
            self.last_emotion = features.emotion
            self.last_emotion_emit = now

        # Voice activity detection
        if rms >= self.vad_threshold:
            self.is_speaking = True
            self.silence_chunks = 0
            self.speech_chunks.append(np.array(samples, copy=True))
            self._trim_buffer()
            return messages

        if not self.is_speaking:
            return messages

        # Still in speaking mode but silence detected
        self.silence_chunks += 1
        
        if self.silence_chunks >= SILENCE_CHUNKS_TO_CLOSE_UTTERANCE:
            # End of utterance — collect audio and signal async processing
            merged = np.concatenate(self.speech_chunks) if self.speech_chunks else None
            utterance_seconds = float(merged.size / self.sample_rate) if merged is not None else 0
            
            self.is_speaking = False
            self.silence_chunks = 0
            self.speech_chunks.clear()
            
            if merged is not None and utterance_seconds >= MIN_UTTERANCE_SECONDS:
                messages.append({
                    "type": "_async_utterance",
                    "_merged_audio": merged,
                    "_vocal_emotion": self._speaking_emotion,
                    "_aura_arousal": self._speaking_aura_arousal,
                })

        return messages

    async def finish_utterance_async(self, merged: np.ndarray, vocal_emotion: str = "calm", aura_arousal: float = 5.0) -> list[dict[str, Any]]:
        """
        Process a completed utterance FAST:
        1. Transcribe with Groq Whisper (Hindi + English)
        2. Single Groq call for emotion + response (instead of 2 separate calls)
        """
        utterance_seconds = round(float(merged.size / self.sample_rate), 2)

        # ── Step 1: Transcribe via Groq Whisper ──────────────────────────
        transcript = await transcribe_audio(merged, self.sample_rate)

        if not transcript:
            return []  # No words = silence/noise, skip

        # ── Step 2: Single call for emotion analysis + response ──────────
        result = await analyze_and_respond(transcript, vocal_emotion)
        final_emotion = result["emotion"]
        response = result["response"]
        groq_arousal = float(result.get("groq_arousal", 5.0))

        # ── Step 3: Post telemetry (fire-and-forget) ─────────────────────
        self.pending_vocal_stress_event = {
            "user_id": self.user_id,
            "emotion": final_emotion,
            "aura_arousal": aura_arousal,
            "groq_arousal": groq_arousal,
            "task_context": self.task_context,
        }
        self.flush_pending_event()

        display_transcript = f"{transcript} ({utterance_seconds}s)"

        return [
            {"type": "transcript", "text": display_transcript},
            {
                "type": "response",
                "text": response,
                "emotion": final_emotion,
                "arousal_score": arousal_score,
                "confidence": 0.85,
            },
            {
                "type": "emotion_update",
                "emotion": final_emotion,
                "pitch_score": 0.0,
                "cadence_score": 0.0,
                "arousal_score": arousal_score,
                "confidence": 0.85,
            },
        ]

    def flush_pending_event(self) -> None:
        if not self.pending_vocal_stress_event:
            return
        payload = self.pending_vocal_stress_event
        self.pending_vocal_stress_event = None
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        loop.create_task(post_vocal_stress_event(**payload))

    def _trim_buffer(self) -> None:
        max_samples = self.sample_rate * MAX_BUFFER_SECONDS
        total_samples = int(sum(chunk.size for chunk in self.speech_chunks))
        if total_samples <= max_samples:
            return
        merged = np.concatenate(self.speech_chunks)
        keep_tail = merged[-max_samples:]
        self.speech_chunks = [keep_tail]

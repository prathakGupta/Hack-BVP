"""
Groq-powered voice intelligence service.

1. Whisper transcription — converts speech audio to text (Hindi + English)
2. Combined emotion analysis + empathetic response in ONE API call
"""
from __future__ import annotations

import io
import struct
import asyncio
import json
from functools import lru_cache

import numpy as np
from groq import Groq

from app.core.config import settings

# ── Groq client (singleton) ────────────────────────────────────────────────────
@lru_cache(maxsize=1)
def _get_groq_client() -> Groq | None:
    if not settings.GROQ_API_KEY:
        return None
    return Groq(api_key=settings.GROQ_API_KEY)


def _pcm_to_wav_bytes(samples: np.ndarray, sample_rate: int = 16000) -> bytes:
    """Convert float32 PCM samples → WAV byte buffer for Whisper."""
    int16_data = np.clip(samples * 32767, -32768, 32767).astype(np.int16)
    raw_bytes = int16_data.tobytes()

    buf = io.BytesIO()
    num_channels = 1
    sample_width = 2
    byte_rate = sample_rate * num_channels * sample_width
    block_align = num_channels * sample_width
    data_size = len(raw_bytes)

    buf.write(b"RIFF")
    buf.write(struct.pack("<I", 36 + data_size))
    buf.write(b"WAVE")
    buf.write(b"fmt ")
    buf.write(struct.pack("<I", 16))
    buf.write(struct.pack("<H", 1))
    buf.write(struct.pack("<H", num_channels))
    buf.write(struct.pack("<I", sample_rate))
    buf.write(struct.pack("<I", byte_rate))
    buf.write(struct.pack("<H", block_align))
    buf.write(struct.pack("<H", 16))
    buf.write(b"data")
    buf.write(struct.pack("<I", data_size))
    buf.write(raw_bytes)

    return buf.getvalue()


async def transcribe_audio(samples: np.ndarray, sample_rate: int = 16000) -> str:
    """
    Transcribe speech using Groq Whisper.
    Supports Hindi and English automatically.
    Returns the transcribed text, or empty string on failure.
    """
    client = _get_groq_client()
    if client is None:
        return ""

    wav_bytes = _pcm_to_wav_bytes(samples, sample_rate)

    try:
        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(None, lambda: client.audio.transcriptions.create(
            model="whisper-large-v3",
            file=("audio.wav", wav_bytes),
            language=None,  # auto-detect Hindi/English/mixed
        ))
        text = result.text.strip() if result and result.text else ""
        if _is_hallucination(text):
            return ""
        return text
    except Exception as e:
        print(f"[GroqVoice] Transcription error: {e}")
        return ""


def _is_hallucination(text: str) -> bool:
    """Whisper often hallucinates on silence — detect common false positives."""
    noise_phrases = {
        "thank you", "thanks for watching", "subscribe", "bye",
        "you", "the", ".", "", "...", "thank you for watching",
        "please subscribe", "like and subscribe",
        "सब्सक्राइब", "धन्यवाद",
    }
    cleaned = text.lower().strip().rstrip(".!?,")
    return cleaned in noise_phrases or len(cleaned) < 3


async def analyze_and_respond(text: str, vocal_emotion: str = "calm") -> dict:
    """
    SINGLE Groq call that does BOTH emotion analysis AND empathetic response.
    This is 2x faster than making two separate calls.
    
    Args:
        text: Transcribed user speech
        vocal_emotion: Emotion detected from audio features (used as a hint)
    
    Returns:
        {"emotion": str, "response": str, "summary": str}
    """
    client = _get_groq_client()
    if client is None or not text:
        fallbacks = {
            "calm": "I hear you. Keep speaking at your pace.",
            "mild_anxiety": "I understand. Take a moment to breathe.",
            "high_anxiety": "You're safe right now. I'm here with you.",
        }
        return {
            "emotion": vocal_emotion,
            "response": fallbacks.get(vocal_emotion, fallbacks["calm"]),
            "summary": "",
        }

    prompt = f"""You are Aura, an empathetic AI companion in AuraOS (mental health app).
The user just spoke. Their voice analysis detected: {vocal_emotion}.

User said: "{text}"

Do THREE things:
1. Classify their emotional state: calm, mild_anxiety, or high_anxiety
   (Consider BOTH what they said AND the vocal analysis hint)
2. Assign an arousal score from 1-10 (1=very calm, 10=extreme panic/stress)
3. Write a brief warm reply (1-2 sentences, matching their language - Hindi reply for Hindi, English for English, no emojis)

Return ONLY this JSON, nothing else:
{{"emotion":"calm","arousal":3,"response":"your reply","summary":"1-line summary"}}"""

    try:
        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(None, lambda: client.chat.completions.create(
            model="llama-3.1-8b-instant",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.4,
            max_tokens=150,
        ))
        raw = result.choices[0].message.content.strip()
        # Extract JSON from response
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
            raw = raw.strip()
        parsed = json.loads(raw)
        emotion = parsed.get("emotion", vocal_emotion)
        if emotion not in ("calm", "mild_anxiety", "high_anxiety"):
            emotion = vocal_emotion
        return {
            "emotion": emotion,
            "groq_arousal": parsed.get("arousal", 5),
            "response": parsed.get("response", "I hear you."),
            "summary": parsed.get("summary", ""),
        }
    except Exception as e:
        print(f"[GroqVoice] Analyze+respond error: {e}")
        fallbacks = {
            "calm": "I hear you. Keep speaking at your pace.",
            "mild_anxiety": "I understand. Take a moment to breathe.",
            "high_anxiety": "You're safe right now. I'm here with you.",
        }
        return {
            "emotion": vocal_emotion,
            "groq_arousal": 5,
            "response": fallbacks.get(vocal_emotion, fallbacks["calm"]),
            "summary": "",
        }

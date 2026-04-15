# backend-python/training/build_dataset_v2.py
# ---------------------------------------------------------------
# v2: Extensive Data Augmentation & Expanded Dataset (SAVEE)
# Goal: 4,000 -> ~17,000 training samples
# ---------------------------------------------------------------
import os
import sys
import glob
import time
import numpy as np
import librosa
import soundfile as sf
import warnings

# Suppress librosa warnings
warnings.filterwarnings('ignore', category=UserWarning)

sys.path.insert(0, os.path.dirname(__file__))
from extract_features import (
    extract_features,
    label_ravdess,
    label_cremad,
    label_tess,
)

DATASETS_DIR = os.path.join(os.path.dirname(__file__), "datasets")
OUTPUT_FILE = os.path.join(os.path.dirname(__file__), "aura_features.npz")
TEMP_DIR = os.path.join(os.path.dirname(__file__), "temp_aug")

if not os.path.exists(TEMP_DIR):
    os.makedirs(TEMP_DIR)

# ── SAVEE Dataset mapping ────────────────────────────────────────────────
# a = anger, d = disgust, f = fear, h = happiness, n = neutral, sa = sadness, su = surprise
SAVEE_MAP = {
    'n': 'calm',
    'h': 'calm',
    'su': 'calm',
    'sa': 'mild_anxiety',
    'd': 'mild_anxiety',
    'a': 'high_anxiety',
    'f': 'high_anxiety',
}

def label_savee(filename: str) -> str | None:
    # e.g. "DC_a01.wav" -> parts = ["DC", "a01"]
    base = filename.replace('.wav', '')
    # The emotion code is letters before digits
    emo_code = ''.join([c for c in base.split('_')[-1] if not c.isdigit()])
    return SAVEE_MAP.get(emo_code)

def _collect_savee():
    items = []
    root = os.path.join(DATASETS_DIR, "savee")
    for wav in glob.glob(os.path.join(root, "*.wav")):
        label = label_savee(os.path.basename(wav))
        if label:
            items.append((wav, label, "savee"))
    return items

# ── Augmentation Functions ────────────────────────────────────────────────
def augment_audio(y: np.ndarray, sr: int, method: str) -> np.ndarray:
    try:
        if method == "noise":
            # Add Gaussian noise (SNR ~ 20dB)
            noise_amp = 0.005 * np.random.uniform() * np.amax(y)
            y_noise = y + noise_amp * np.random.normal(size=y.shape[0])
            return y_noise
        elif method == "stretch_fast":
            return librosa.effects.time_stretch(y, rate=1.15)
        elif method == "stretch_slow":
            return librosa.effects.time_stretch(y, rate=0.85)
        elif method == "pitch_up":
            return librosa.effects.pitch_shift(y, sr=sr, n_steps=2.0)
        elif method == "pitch_down":
            return librosa.effects.pitch_shift(y, sr=sr, n_steps=-2.0)
    except Exception:
        pass
    return y

# ── Collectors ──────────────────────────────────────────────────────────── (reuse existing)
def _collect_ravdess():
    items = []
    root = os.path.join(DATASETS_DIR, "ravdess")
    for actor_dir in sorted(glob.glob(os.path.join(root, "Actor_*"))):
        if "audio_speech_actors" in actor_dir.lower(): continue
        for wav in glob.glob(os.path.join(actor_dir, "*.wav")):
            label = label_ravdess(os.path.basename(wav))
            if label: items.append((wav, label, "ravdess"))
    return items

def _collect_cremad():
    items = []
    root = os.path.join(DATASETS_DIR, "crema-d")
    for wav in glob.glob(os.path.join(root, "*.wav")):
        label = label_cremad(os.path.basename(wav))
        if label: items.append((wav, label, "cremad"))
    return items

def _collect_tess():
    items = []
    root = os.path.join(DATASETS_DIR, "tess")
    for emo_dir in sorted(glob.glob(os.path.join(root, "*"))):
        if not os.path.isdir(emo_dir): continue
        label = label_tess(os.path.basename(emo_dir))
        if not label: continue
        for wav in glob.glob(os.path.join(emo_dir, "*.wav")):
            items.append((wav, label, "tess"))
    return items

def main():
    print("=" * 60)
    print(" AuraOS -- Feature Extraction Pipeline (v2 Augmentation)")
    print("=" * 60)

    # 1. Collect Base Files
    all_items = []
    all_items.extend(_collect_ravdess())
    all_items.extend(_collect_cremad())
    all_items.extend(_collect_tess())
    all_items.extend(_collect_savee())
    
    # Just grab a subset of the dataset if it's too big, or process all. 
    # With augmentation, we can multiply our samples.
    # We will balance classes dynamically by augmenting under-represented classes more.

    total_base = len(all_items)
    print(f"\n>> Total base clips: {total_base}")

    if total_base == 0:
        print("ERROR: No audio files found. Check datasets/ folder.")
        return

    labels = [i[1] for i in all_items]
    class_counts = {c: labels.count(c) for c in ['calm', 'mild_anxiety', 'high_anxiety']}
    max_count = max(class_counts.values())
    
    print("\nBase Distribution:")
    for c, count in class_counts.items():
        print(f"  {c}: {count}")

    # Determine augmentation multipliers
    # Target: ~5,000 per class (15k total)
    TARGET_PER_CLASS = 5000
    
    aug_schedule = []
    for wav_path, label, dataset in all_items:
        # Everyone gets base
        aug_schedule.append((wav_path, label, "base"))
        
        # Calculate how many augments we need on average for this class
        needed = TARGET_PER_CLASS - class_counts[label]
        ratio = needed / max(1, class_counts[label])
        
        # Probabilistic augmentation to reach target
        if np.random.rand() < ratio: aug_schedule.append((wav_path, label, "noise"))
        if np.random.rand() < ratio: aug_schedule.append((wav_path, label, "stretch_fast"))
        if np.random.rand() < ratio: aug_schedule.append((wav_path, label, "stretch_slow"))
        if np.random.rand() < ratio: aug_schedule.append((wav_path, label, "pitch_up"))
        if np.random.rand() < ratio: aug_schedule.append((wav_path, label, "pitch_down"))

    total_scheduled = len(aug_schedule)
    print(f"\n>> Total clips to process (w/ aug): {total_scheduled}")

    # 2. Extract Features
    X_list, y_list = [], []
    t0 = time.time()
    skipped = 0

    for idx, (wav_path, label, aug_method) in enumerate(aug_schedule):
        if (idx + 1) % 500 == 0 or idx == 0:
            elapsed = time.time() - t0
            rate = (idx + 1) / max(elapsed, 0.01)
            print(f"  [{idx+1}/{total_scheduled}]  {rate:.1f} clips/s  -- {aug_method}")

        if aug_method == "base":
            feat = extract_features(wav_path)
        else:
            try:
                y, sr = librosa.load(wav_path, sr=16000)
                y_aug = augment_audio(y, sr, aug_method)
                tmp_path = os.path.join(TEMP_DIR, f"tmp_{idx}.wav")
                sf.write(tmp_path, y_aug, sr)
                feat = extract_features(tmp_path)
                os.remove(tmp_path)
            except Exception as e:
                feat = None

        if feat is None:
            skipped += 1
            continue
            
        X_list.append(feat)
        y_list.append(label)

    elapsed = time.time() - t0
    print(f"\nDONE: Extracted {len(X_list)} feature vectors in {elapsed:.1f}s  ({skipped} skipped)")

    X = np.array(X_list, dtype=np.float32)
    y = np.array(y_list)

    print("\nFinal Distribution:")
    for c in ['calm', 'mild_anxiety', 'high_anxiety']:
        print(f"   {c}: {np.sum(y == c)}")

    np.savez_compressed(OUTPUT_FILE, X=X, y=y)
    print(f"\nSaved to {OUTPUT_FILE}")

if __name__ == "__main__":
    main()

"""
╔══════════════════════════════════════════════════════════════════════════════╗
║  RadioSim — Radio Wave File Transmission Simulator                         ║
║  College Engineering Capstone Project                                      ║
║                                                                            ║
║  Simulates sending a file (image, text, or audio) over a radio link and    ║
║  shows how distance, frequency, and transmit power affect data integrity.  ║
║                                                                            ║
║  Tech: customtkinter · numpy · Pillow · pydub · math                       ║
╚══════════════════════════════════════════════════════════════════════════════╝

Run:
    pip install customtkinter numpy Pillow pydub imageio-ffmpeg
    python radiosim.py
"""

# ─── Standard library ────────────────────────────────────────────────────────
import math
import os
import copy
import textwrap
import threading
import tempfile
import io

# ─── Third-party ──────────────────────────────────────────────────────────────
import customtkinter as ctk
from tkinter import filedialog, messagebox
import numpy as np
from PIL import Image, ImageTk, ImageDraw, ImageFont

# ─── Audio support ────────────────────────────────────────────────────────────
# pydub handles MP3/WAV decoding; imageio_ffmpeg bundles the ffmpeg binary
# so users don't need to install ffmpeg system-wide.
# IMPORTANT: imageio_ffmpeg only ships ffmpeg, NOT ffprobe.  pydub's from_file()
# calls mediainfo_json() which needs ffprobe.  We monkey-patch that function
# to extract the info using "ffmpeg -i" instead.
import warnings
warnings.filterwarnings("ignore", category=RuntimeWarning,
                        module="pydub")
from pydub import AudioSegment
import pydub.utils
import imageio_ffmpeg
import subprocess
import json
import re

_ffmpeg_path = imageio_ffmpeg.get_ffmpeg_exe()
AudioSegment.converter = _ffmpeg_path
os.environ["PATH"] += os.pathsep + os.path.dirname(_ffmpeg_path)


def _mediainfo_json_via_ffmpeg(filepath, read_ahead_limit=-1):
    """
    Replacement for pydub.utils.mediainfo_json that uses 'ffmpeg -i'
    instead of 'ffprobe', since ffprobe isn't bundled by imageio_ffmpeg.
    """
    try:
        proc = subprocess.run(
            [_ffmpeg_path, "-i", filepath, "-hide_banner"],
            capture_output=True, text=True, timeout=10,
        )
        # ffmpeg -i prints info to stderr and exits with code 1
        output = proc.stderr
    except Exception:
        return {"streams": [], "format": {}}

    # Parse duration
    duration = 0.0
    dur_match = re.search(r"Duration:\s*(\d+):(\d+):(\d+)\.(\d+)", output)
    if dur_match:
        h, m, s, cs = dur_match.groups()
        duration = int(h) * 3600 + int(m) * 60 + int(s) + int(cs) / 100.0

    # Parse audio stream info
    channels = 2
    sample_rate = 44100
    codec = "unknown"
    bit_rate = "0"

    audio_match = re.search(
        r"Audio:\s*(\w+).*?(\d+)\s*Hz.*?(?:(\w+),)?\s*.*?(?:(\d+)\s*kb/s)?",
        output
    )
    if audio_match:
        codec = audio_match.group(1) or "unknown"
        sample_rate = int(audio_match.group(2)) if audio_match.group(2) else 44100
        channel_str = audio_match.group(3) or ""
        if "stereo" in channel_str:
            channels = 2
        elif "mono" in channel_str:
            channels = 1
        if audio_match.group(4):
            bit_rate = str(int(audio_match.group(4)) * 1000)

    # Also try to find channel count more robustly
    ch_match = re.search(r"(\d+)\s*channels", output)
    if ch_match:
        channels = int(ch_match.group(1))
    elif "stereo" in output:
        channels = 2
    elif "mono" in output:
        channels = 1

    return {
        "streams": [{
            "codec_type": "audio",
            "codec_name": codec,
            "codec_long_name": codec,
            "channels": channels,
            "sample_rate": str(sample_rate),
            "duration": str(duration),
            "bit_rate": bit_rate,
            "bits_per_sample": 16,       # 16-bit PCM output for decoding
            "sample_fmt": "s16",
            "nb_frames": "0",
            "start_time": "0",
        }],
        "format": {
            "duration": str(duration),
            "size": str(os.path.getsize(filepath)) if os.path.exists(filepath) else "0",
            "bit_rate": bit_rate,
            "format_name": codec,
            "nb_streams": 1,
            "tags": {},
        },
    }

# Apply the monkey-patch to BOTH modules (audio_segment imports it directly)
pydub.utils.mediainfo_json = _mediainfo_json_via_ffmpeg
import pydub.audio_segment
pydub.audio_segment.mediainfo_json = _mediainfo_json_via_ffmpeg

# winsound is built-in on Windows — used for audio playback
try:
    import winsound
    HAS_WINSOUND = True
except ImportError:
    HAS_WINSOUND = False

# ─── Appearance ───────────────────────────────────────────────────────────────
ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

# ═══════════════════════════════════════════════════════════════════════════════
#  RF MATH MODULE — all the physics lives here
# ═══════════════════════════════════════════════════════════════════════════════

# Fixed noise floor used for SNR calculation.
# In real systems this depends on receiver bandwidth and noise figure;
# –100 dBm is a reasonable estimate for a narrowband receiver.
NOISE_FLOOR_DBM = -100.0

# SNR thresholds that map to "percentage of data received".
# Below SNR_MIN → 0 %   |   Above SNR_MAX → 100 %
SNR_MIN_DB = 0.0
SNR_MAX_DB = 20.0


def calc_fspl(freq_mhz: float, dist_km: float) -> float:
    """
    Free-Space Path Loss (FSPL) in decibels.

    FSPL tells us how much signal strength is lost as a radio wave
    travels through free space (no obstacles).

    Formula (ITU-R P.525):
        FSPL(dB) = 32.44 + 20·log₁₀(f_MHz) + 20·log₁₀(d_km)

    Derivation sketch:
        FSPL = (4πdf/c)²   (linear)
        → 10·log₁₀(FSPL) = 20·log₁₀(4π/c) + 20·log₁₀(d) + 20·log₁₀(f)
        Substituting d in km and f in MHz gives the 32.44 constant.

    Parameters
    ----------
    freq_mhz : float   Carrier frequency in MHz  (e.g. 900)
    dist_km  : float   Distance in kilometres     (e.g. 40)

    Returns
    -------
    float   Path loss in dB (always positive; a bigger number = more loss)
    """
    if dist_km <= 0 or freq_mhz <= 0:
        return 0.0
    return 32.44 + 20.0 * math.log10(freq_mhz) + 20.0 * math.log10(dist_km)


def calc_received_power(tx_power_dbm: float, fspl_db: float) -> float:
    """
    Received power at the far-end antenna.

    Pr = Pt − FSPL

    We ignore antenna gains for simplicity (assume 0 dBi isotropic).
    In a real link budget you'd add Gt + Gr and subtract cable losses.

    Parameters
    ----------
    tx_power_dbm : float   Transmit power in dBm   (e.g. 15)
    fspl_db      : float   Free-space path loss in dB

    Returns
    -------
    float   Received power in dBm (will be negative for most cases)
    """
    return tx_power_dbm - fspl_db


def calc_snr(received_power_dbm: float) -> float:
    """
    Signal-to-Noise Ratio at the receiver.

    SNR(dB) = Pr(dBm) − Noise Floor(dBm)

    A higher SNR means the signal stands out more above the noise,
    leading to fewer bit errors and better data integrity.

    Parameters
    ----------
    received_power_dbm : float   Received power in dBm

    Returns
    -------
    float   SNR in dB (can be negative if signal is below the noise)
    """
    return received_power_dbm - NOISE_FLOOR_DBM


def snr_to_data_percent(snr_db: float) -> float:
    """
    Map SNR to the percentage of data that arrives intact.

    We use a simple linear mapping between two thresholds:
        • SNR ≥ 20 dB  →  100 % (strong signal, no errors)
        • SNR ≤  0 dB  →    0 % (signal buried in noise)
        • In between   →  linear interpolation

    In reality, different modulation schemes have different BER-vs-SNR
    curves, but this linear model is intuitive for demonstration.

    Parameters
    ----------
    snr_db : float   Signal-to-noise ratio in dB

    Returns
    -------
    float   Data received percentage [0.0 … 100.0]
    """
    if snr_db >= SNR_MAX_DB:
        return 100.0
    if snr_db <= SNR_MIN_DB:
        return 0.0
    return (snr_db - SNR_MIN_DB) / (SNR_MAX_DB - SNR_MIN_DB) * 100.0


def evaluate_link(
    tx_power_dbm: float,
    freq_mhz: float,
    total_dist_km: float,
    relay_distances_km: list[float],
) -> dict:
    """
    Evaluate the entire multi-hop radio link.

    Relay Logic
    -----------
    Each relay antenna *regenerates* the signal at the original transmit
    power. So the link quality is governed by the WEAKEST individual hop.

    Steps:
      1. Sort relay positions, add 0 (transmitter) and total_dist (receiver).
      2. Compute hop lengths.
      3. For each hop: FSPL → Pr → SNR → data %.
      4. The overall data % = the MINIMUM across all hops.
         (One bad hop bottlenecks the whole chain.)

    Returns
    -------
    dict with keys:
        hop_details : list[dict]   Per-hop breakdown
        worst_snr   : float        SNR of the weakest hop (dB)
        data_pct    : float        Overall data received (%)
    """
    # --- Build ordered list of node positions along the path ---
    nodes = sorted(set([0.0] + [d for d in relay_distances_km
                                 if 0 < d < total_dist_km] + [total_dist_km]))

    hop_details = []
    worst_snr = float("inf")

    for i in range(len(nodes) - 1):
        hop_dist = nodes[i + 1] - nodes[i]
        fspl = calc_fspl(freq_mhz, hop_dist)
        pr = calc_received_power(tx_power_dbm, fspl)
        snr = calc_snr(pr)
        pct = snr_to_data_percent(snr)

        hop_details.append({
            "from_km": nodes[i],
            "to_km": nodes[i + 1],
            "dist_km": round(hop_dist, 2),
            "fspl_db": round(fspl, 2),
            "pr_dbm": round(pr, 2),
            "snr_db": round(snr, 2),
            "data_pct": round(pct, 2),
        })

        if snr < worst_snr:
            worst_snr = snr

    overall_pct = snr_to_data_percent(worst_snr)

    return {
        "hop_details": hop_details,
        "worst_snr": round(worst_snr, 2),
        "data_pct": round(overall_pct, 2),
    }


# ═══════════════════════════════════════════════════════════════════════════════
#  FILE CORRUPTION MODULE — visual demonstration of data loss
# ═══════════════════════════════════════════════════════════════════════════════

def corrupt_image(original: Image.Image, data_pct: float) -> Image.Image:
    """
    Visually corrupt an image to simulate data loss during transmission.

    Strategy:
      • Convert image to a NumPy array.
      • Determine the fraction of pixels to corrupt:  loss = 1 − (data_pct / 100)
      • For each corrupted pixel, randomly either:
          – Set it to black (0, 0, 0)       → simulates lost data
          – Set it to random RGB static     → simulates noise
      • We use a mix: 60 % black, 40 % random static for visual impact.

    Parameters
    ----------
    original  : PIL.Image   The original uploaded image
    data_pct  : float       Percentage of data that survived (0–100)

    Returns
    -------
    PIL.Image   The corrupted image
    """
    img = original.copy().convert("RGB")
    arr = np.array(img)
    h, w, _ = arr.shape
    total_pixels = h * w

    # Fraction of pixels to corrupt
    loss_fraction = 1.0 - (data_pct / 100.0)
    num_corrupt = int(total_pixels * loss_fraction)

    if num_corrupt <= 0:
        return img  # 100 % received — no corruption

    if data_pct <= 0:
        # Total loss — return pure noise
        noise = np.random.randint(0, 60, arr.shape, dtype=np.uint8)
        return Image.fromarray(noise)

    # Choose random pixel positions to corrupt
    rng = np.random.default_rng()
    indices = rng.choice(total_pixels, size=num_corrupt, replace=False)
    rows = indices // w
    cols = indices % w

    # Split into "black-out" and "static noise" groups
    split = int(num_corrupt * 0.6)
    # Black out the first 60 %
    arr[rows[:split], cols[:split]] = [0, 0, 0]
    # Random static for the remaining 40 %
    arr[rows[split:], cols[split:]] = rng.integers(0, 256, size=(num_corrupt - split, 3), dtype=np.uint8)

    # Add scanline artifacts for extra visual effect when loss > 30 %
    if loss_fraction > 0.30:
        num_scanlines = int(h * loss_fraction * 0.15)
        for _ in range(num_scanlines):
            y = rng.integers(0, h)
            x_start = rng.integers(0, max(1, w // 2))
            x_end = min(w, x_start + rng.integers(w // 4, w))
            arr[y, x_start:x_end] = rng.integers(0, 180, size=(x_end - x_start, 3), dtype=np.uint8)

    return Image.fromarray(arr)


def corrupt_text(original: str, data_pct: float) -> str:
    """
    Corrupt text to simulate transmission errors.

    Strategy:
      • Determine fraction of characters to corrupt.
      • Replace random characters with "glitch" symbols.
      • Whitespace and newlines are preserved for readability.

    Parameters
    ----------
    original : str     The original text content
    data_pct : float   Percentage of data received (0–100)

    Returns
    -------
    str   The corrupted text
    """
    if data_pct >= 100.0:
        return original
    if data_pct <= 0.0:
        glyphs = "░▒▓█#?*@!&%$~^"
        return "".join(np.random.choice(list(glyphs)) if ch not in ("\n", "\r")
                       else ch for ch in original)

    chars = list(original)
    loss_fraction = 1.0 - (data_pct / 100.0)
    glitch_chars = list("#?*@!&░▒▓█~^<>{}|")

    # Find indices of non-whitespace characters we can corrupt
    candidates = [i for i, ch in enumerate(chars) if ch not in (" ", "\n", "\r", "\t")]
    num_corrupt = int(len(candidates) * loss_fraction)

    if num_corrupt > 0 and candidates:
        chosen = np.random.choice(candidates, size=min(num_corrupt, len(candidates)), replace=False)
        for idx in chosen:
            chars[idx] = np.random.choice(glitch_chars)

    return "".join(chars)


def corrupt_audio(samples: np.ndarray, data_pct: float) -> np.ndarray:
    """
    Corrupt audio samples to simulate data loss during transmission.

    Strategy:
      • Determine the fraction of samples to corrupt: loss = 1 − (data_pct / 100)
      • Corrupt in random BLOCKS (not individual samples) for a more realistic
        "dropout" effect — real radio glitches lose chunks of data, not single bits.
      • 60 % of corrupted blocks → zeroed out (silence / dropout)
      • 40 % of corrupted blocks → replaced with random noise (static)

    Parameters
    ----------
    samples  : np.ndarray  1-D array of audio samples (int16)
    data_pct : float       Percentage of data that survived (0–100)

    Returns
    -------
    np.ndarray   The corrupted samples (same shape, int16)
    """
    out = samples.copy()
    total = len(out)

    if data_pct >= 100.0:
        return out
    if data_pct <= 0.0:
        # Total loss — return pure static noise
        return np.random.randint(-8000, 8000, size=total, dtype=np.int16)

    loss_fraction = 1.0 - (data_pct / 100.0)
    rng = np.random.default_rng()

    # Corrupt in blocks of ~200–1000 samples (≈5–25 ms at 44.1 kHz)
    block_size = max(200, total // 500)
    num_blocks = total // block_size
    num_corrupt_blocks = int(num_blocks * loss_fraction)

    if num_corrupt_blocks <= 0:
        return out

    chosen = rng.choice(num_blocks, size=num_corrupt_blocks, replace=False)
    split = int(num_corrupt_blocks * 0.6)

    for i, blk_idx in enumerate(chosen):
        start = blk_idx * block_size
        end = min(start + block_size, total)
        if i < split:
            # Silence / dropout
            out[start:end] = 0
        else:
            # Random noise burst
            out[start:end] = rng.integers(-12000, 12000,
                                          size=end - start, dtype=np.int16)

    return out


def draw_waveform(samples: np.ndarray, width: int = 520, height: int = 180,
                  color: str = "#00ccff", bg: str = "#1a1a2e",
                  label: str = "") -> Image.Image:
    """
    Draw a waveform image from audio samples using PIL.

    The waveform is drawn by computing the min/max envelope for each
    horizontal pixel column, giving a compact visual representation.

    Parameters
    ----------
    samples : np.ndarray   1-D audio samples (int16)
    width   : int          Image width in pixels
    height  : int          Image height in pixels
    color   : str          Waveform color (hex)
    bg      : str          Background color (hex)
    label   : str          Optional label text drawn in the corner

    Returns
    -------
    PIL.Image   The waveform image
    """
    img = Image.new("RGB", (width, height), bg)
    draw = ImageDraw.Draw(img)

    # Draw center line
    mid_y = height // 2
    draw.line([(0, mid_y), (width, mid_y)], fill="#333355", width=1)

    if len(samples) == 0:
        return img

    # Compute envelope: for each pixel column, get min and max sample
    samples_f = samples.astype(np.float32)
    max_val = max(np.abs(samples_f).max(), 1.0)  # avoid division by zero

    chunk_size = max(1, len(samples_f) // width)
    for x in range(width):
        start = x * chunk_size
        end = min(start + chunk_size, len(samples_f))
        if start >= len(samples_f):
            break
        chunk = samples_f[start:end]
        lo = chunk.min() / max_val
        hi = chunk.max() / max_val

        y_top = int(mid_y - hi * (mid_y - 4))
        y_bot = int(mid_y - lo * (mid_y - 4))
        draw.line([(x, y_top), (x, y_bot)], fill=color, width=1)

    # Draw label
    if label:
        draw.text((8, 6), label, fill="white")

    return img


# ═══════════════════════════════════════════════════════════════════════════════
#  GUI APPLICATION
# ═══════════════════════════════════════════════════════════════════════════════

# Display constants
PREVIEW_MAX_W = 520
PREVIEW_MAX_H = 420
TEXT_PREVIEW_FONT_SIZE = 12


class RadioSimApp(ctk.CTk):
    """Main application window."""

    def __init__(self):
        super().__init__()

        # ── Window setup ──────────────────────────────────────────────────
        self.title("RadioSim — Radio Wave File Transmission Simulator")
        self.geometry("1100x720")
        self.minsize(960, 640)

        # ── State ─────────────────────────────────────────────────────────
        self.uploaded_image: Image.Image | None = None   # PIL image
        self.uploaded_text: str | None = None             # raw text
        self.uploaded_audio_samples: np.ndarray | None = None  # int16 samples
        self.uploaded_audio_sr: int = 44100               # sample rate
        self.uploaded_audio_channels: int = 1             # mono/stereo
        self.uploaded_audio_seg: AudioSegment | None = None  # original pydub segment
        self.file_type: str = ""                          # "image", "text", or "audio"
        self.relay_positions: list[float] = []            # km values
        self._audio_temp_path: str | None = None          # temp WAV for playback
        # NOTE: Defaults chosen so the initial state shows ~42% data
        # received — a nice mid-range to demonstrate corruption.

        # ── Build UI ──────────────────────────────────────────────────────
        self._build_layout()
        # Trigger an initial calculation so the display isn't blank
        self._on_parameter_change()

    # ──────────────────────────────────────────────────────────────────────
    #  LAYOUT
    # ──────────────────────────────────────────────────────────────────────

    def _build_layout(self):
        # Two-column grid: left = controls, right = output
        self.grid_columnconfigure(0, weight=0, minsize=340)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        # ═══════════ LEFT PANEL (Controls) ═══════════════════════════════
        left = ctk.CTkScrollableFrame(self, width=320, corner_radius=0)
        left.grid(row=0, column=0, sticky="nswe", padx=(0, 2))

        # --- Title ---
        ctk.CTkLabel(left, text="📡  RadioSim Controls",
                     font=ctk.CTkFont(size=18, weight="bold")).pack(
            pady=(14, 6), padx=12, anchor="w")

        # --- File Upload ---
        upload_frame = ctk.CTkFrame(left)
        upload_frame.pack(fill="x", padx=12, pady=(4, 8))

        ctk.CTkLabel(upload_frame, text="File Upload",
                     font=ctk.CTkFont(size=13, weight="bold")).pack(
            anchor="w", padx=10, pady=(8, 2))
        ctk.CTkButton(upload_frame, text="📂  Choose File (.jpg .png .txt .mp3 .wav)",
                      command=self._upload_file).pack(
            fill="x", padx=10, pady=(2, 4))
        self.file_label = ctk.CTkLabel(upload_frame, text="No file loaded",
                                       text_color="gray")
        self.file_label.pack(anchor="w", padx=10, pady=(0, 8))

        # --- Sliders ---
        slider_frame = ctk.CTkFrame(left)
        slider_frame.pack(fill="x", padx=12, pady=4)

        ctk.CTkLabel(slider_frame, text="Link Parameters",
                     font=ctk.CTkFont(size=13, weight="bold")).pack(
            anchor="w", padx=10, pady=(8, 2))

        # Transmit Power
        self.tx_var = ctk.DoubleVar(value=20.0)
        self.tx_label = self._make_slider(
            slider_frame, "Transmit Power", "dBm",
            from_=0, to=30, default=20, variable=self.tx_var)

        # Frequency
        self.freq_var = ctk.DoubleVar(value=900.0)
        self.freq_label = self._make_slider(
            slider_frame, "Frequency", "MHz",
            from_=100, to=2400, default=900, variable=self.freq_var)

        # Distance
        self.dist_var = ctk.DoubleVar(value=10.0)
        self.dist_label = self._make_slider(
            slider_frame, "Total Distance", "km",
            from_=1, to=100, default=10, variable=self.dist_var)

        # --- Relay Antennas ---
        relay_frame = ctk.CTkFrame(left)
        relay_frame.pack(fill="x", padx=12, pady=(8, 4))

        ctk.CTkLabel(relay_frame, text="Relay Antennas",
                     font=ctk.CTkFont(size=13, weight="bold")).pack(
            anchor="w", padx=10, pady=(8, 2))

        add_row = ctk.CTkFrame(relay_frame, fg_color="transparent")
        add_row.pack(fill="x", padx=10, pady=2)

        ctk.CTkLabel(add_row, text="Position (km):").pack(side="left")
        self.relay_entry = ctk.CTkEntry(add_row, width=70, placeholder_text="e.g. 20")
        self.relay_entry.pack(side="left", padx=6)
        ctk.CTkButton(add_row, text="Add", width=60,
                      command=self._add_relay).pack(side="left")

        self.relay_listbox = ctk.CTkTextbox(relay_frame, height=80,
                                            state="disabled",
                                            font=ctk.CTkFont(size=12))
        self.relay_listbox.pack(fill="x", padx=10, pady=(4, 2))

        ctk.CTkButton(relay_frame, text="🗑  Clear All Relays",
                      fg_color="#8B0000", hover_color="#A52A2A",
                      command=self._clear_relays).pack(
            fill="x", padx=10, pady=(2, 10))

        # --- Hop-by-hop Details ---
        details_frame = ctk.CTkFrame(left)
        details_frame.pack(fill="x", padx=12, pady=(8, 12))

        ctk.CTkLabel(details_frame, text="Link Budget Details",
                     font=ctk.CTkFont(size=13, weight="bold")).pack(
            anchor="w", padx=10, pady=(8, 2))
        self.details_box = ctk.CTkTextbox(details_frame, height=150,
                                          state="disabled",
                                          font=ctk.CTkFont(family="Consolas",
                                                           size=11))
        self.details_box.pack(fill="x", padx=10, pady=(2, 10))

        # ═══════════ RIGHT PANEL (Output) ════════════════════════════════
        right = ctk.CTkFrame(self, corner_radius=0)
        right.grid(row=0, column=1, sticky="nswe")
        right.grid_rowconfigure(2, weight=1)
        right.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(right, text="📻  Simulation Output",
                     font=ctk.CTkFont(size=18, weight="bold")).grid(
            row=0, column=0, sticky="w", padx=18, pady=(14, 2))

        # Data Received headline
        self.result_label = ctk.CTkLabel(
            right, text="Data Received: — %",
            font=ctk.CTkFont(size=32, weight="bold"),
            text_color="#00ccff")
        self.result_label.grid(row=1, column=0, sticky="w", padx=18, pady=(4, 2))

        # SNR sub-label
        self.snr_label = ctk.CTkLabel(
            right, text="SNR: — dB  |  FSPL: — dB",
            font=ctk.CTkFont(size=13), text_color="gray")
        self.snr_label.grid(row=2, column=0, sticky="nw", padx=18, pady=(0, 6))

        # Preview area (image or text)
        self.preview_frame = ctk.CTkFrame(right)
        self.preview_frame.grid(row=3, column=0, sticky="nswe",
                                padx=18, pady=(2, 14))
        self.preview_frame.grid_rowconfigure(0, weight=1)
        self.preview_frame.grid_columnconfigure(0, weight=1)

        # Image label (hidden until an image is loaded)
        self.image_label = ctk.CTkLabel(self.preview_frame, text="")
        self.image_label.grid(row=0, column=0, sticky="nswe")
        self._preview_photo = None  # prevent GC

        # Text preview (hidden until a .txt is loaded)
        self.text_preview = ctk.CTkTextbox(
            self.preview_frame, wrap="word",
            font=ctk.CTkFont(family="Consolas", size=TEXT_PREVIEW_FONT_SIZE))

        # Audio preview frame (hidden until an audio file is loaded)
        self.audio_frame = ctk.CTkFrame(self.preview_frame, fg_color="transparent")
        # Waveform images
        self.waveform_orig_label = ctk.CTkLabel(self.audio_frame, text="")
        self.waveform_orig_label.pack(fill="x", padx=4, pady=(8, 2))
        self._wf_orig_photo = None

        self.waveform_corr_label = ctk.CTkLabel(self.audio_frame, text="")
        self.waveform_corr_label.pack(fill="x", padx=4, pady=(2, 4))
        self._wf_corr_photo = None

        # Audio info label
        self.audio_info_label = ctk.CTkLabel(
            self.audio_frame, text="", font=ctk.CTkFont(size=12),
            text_color="gray")
        self.audio_info_label.pack(pady=(0, 4))

        # Play buttons
        btn_row = ctk.CTkFrame(self.audio_frame, fg_color="transparent")
        btn_row.pack(pady=(0, 8))
        self.play_orig_btn = ctk.CTkButton(
            btn_row, text="▶  Play Original", width=140,
            command=self._play_original_audio)
        self.play_orig_btn.pack(side="left", padx=6)
        self.play_corr_btn = ctk.CTkButton(
            btn_row, text="▶  Play Corrupted", width=140,
            fg_color="#8B4513", hover_color="#A0522D",
            command=self._play_corrupted_audio)
        self.play_corr_btn.pack(side="left", padx=6)
        self.stop_audio_btn = ctk.CTkButton(
            btn_row, text="⏹  Stop", width=80,
            fg_color="#8B0000", hover_color="#A52A2A",
            command=self._stop_audio)
        self.stop_audio_btn.pack(side="left", padx=6)

        # Initially show a placeholder
        self._show_placeholder()

    # ──────────────────────────────────────────────────────────────────────
    #  HELPER: create a labeled slider
    # ──────────────────────────────────────────────────────────────────────

    def _make_slider(self, parent, name, unit, *, from_, to, default, variable):
        frame = ctk.CTkFrame(parent, fg_color="transparent")
        frame.pack(fill="x", padx=10, pady=(4, 0))

        header = ctk.CTkFrame(frame, fg_color="transparent")
        header.pack(fill="x")

        ctk.CTkLabel(header, text=f"{name}:").pack(side="left")
        val_label = ctk.CTkLabel(header, text=f"{default} {unit}",
                                 font=ctk.CTkFont(weight="bold"))
        val_label.pack(side="right")

        slider = ctk.CTkSlider(
            frame, from_=from_, to=to, variable=variable,
            number_of_steps=int(to - from_),
            command=lambda _v, _u=unit, _l=val_label: self._slider_moved(
                _v, _u, _l))
        slider.set(default)
        slider.pack(fill="x", pady=(0, 4))

        return val_label

    def _slider_moved(self, value, unit, label):
        """Called every time any slider is dragged — updates label + sim."""
        label.configure(text=f"{int(float(value))} {unit}")
        self._on_parameter_change()

    # ──────────────────────────────────────────────────────────────────────
    #  FILE UPLOAD
    # ──────────────────────────────────────────────────────────────────────

    def _upload_file(self):
        path = filedialog.askopenfilename(
            title="Choose a file to transmit",
            filetypes=[
                ("Supported files", "*.jpg *.jpeg *.png *.txt *.mp3 *.wav"),
                ("Images", "*.jpg *.jpeg *.png"),
                ("Text", "*.txt"),
                ("Audio", "*.mp3 *.wav"),
            ],
        )
        if not path:
            return

        ext = os.path.splitext(path)[1].lower()
        basename = os.path.basename(path)

        if ext in (".jpg", ".jpeg", ".png"):
            try:
                self.uploaded_image = Image.open(path).copy()
                self.uploaded_text = None
                self.uploaded_audio_samples = None
                self.uploaded_audio_seg = None
                self.file_type = "image"
                self.file_label.configure(text=f"📷 {basename}", text_color="#00ff88")
            except Exception as e:
                messagebox.showerror("Error", f"Failed to open image:\n{e}")
                return
        elif ext == ".txt":
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    self.uploaded_text = f.read()
                self.uploaded_image = None
                self.uploaded_audio_samples = None
                self.uploaded_audio_seg = None
                self.file_type = "text"
                self.file_label.configure(text=f"📄 {basename}", text_color="#00ff88")
            except Exception as e:
                messagebox.showerror("Error", f"Failed to open text:\n{e}")
                return
        elif ext in (".mp3", ".wav"):
            try:
                # Load audio with pydub (handles MP3 and WAV)
                audio = AudioSegment.from_file(path)
                self.uploaded_audio_seg = audio
                self.uploaded_audio_sr = audio.frame_rate
                self.uploaded_audio_channels = audio.channels

                # Convert to mono int16 numpy array for corruption + waveform
                mono = audio.set_channels(1)
                raw = np.array(mono.get_array_of_samples(), dtype=np.int16)
                self.uploaded_audio_samples = raw

                self.uploaded_image = None
                self.uploaded_text = None
                self.file_type = "audio"

                duration = len(audio) / 1000.0
                self.file_label.configure(
                    text=f"🎵 {basename} ({duration:.1f}s, {audio.frame_rate}Hz)",
                    text_color="#00ff88")
            except Exception as e:
                messagebox.showerror("Error", f"Failed to open audio:\n{e}")
                return
        else:
            messagebox.showwarning("Unsupported",
                                   "Please choose a .jpg, .png, .txt, .mp3, or .wav file.")
            return

        self._on_parameter_change()

    # ──────────────────────────────────────────────────────────────────────
    #  RELAY ANTENNAS
    # ──────────────────────────────────────────────────────────────────────

    def _add_relay(self):
        raw = self.relay_entry.get().strip()
        if not raw:
            return
        try:
            pos = float(raw)
        except ValueError:
            messagebox.showwarning("Invalid", "Enter a number for the relay position.")
            return

        total = self.dist_var.get()
        if pos <= 0 or pos >= total:
            messagebox.showwarning(
                "Out of range",
                f"Relay must be between 0 and {int(total)} km (exclusive).")
            return

        if pos in self.relay_positions:
            messagebox.showinfo("Duplicate", "A relay already exists at that position.")
            return

        self.relay_positions.append(pos)
        self.relay_positions.sort()
        self.relay_entry.delete(0, "end")
        self._refresh_relay_list()
        self._on_parameter_change()

    def _clear_relays(self):
        self.relay_positions.clear()
        self._refresh_relay_list()
        self._on_parameter_change()

    def _refresh_relay_list(self):
        self.relay_listbox.configure(state="normal")
        self.relay_listbox.delete("1.0", "end")
        if self.relay_positions:
            for i, pos in enumerate(self.relay_positions, 1):
                self.relay_listbox.insert("end", f"  📡 Relay {i}:  {pos} km\n")
        else:
            self.relay_listbox.insert("end", "  (no relays)")
        self.relay_listbox.configure(state="disabled")

    # ──────────────────────────────────────────────────────────────────────
    #  CORE UPDATE — recalculates everything on any change
    # ──────────────────────────────────────────────────────────────────────

    def _on_parameter_change(self, *_args):
        """Called whenever a slider is moved, a relay is added/removed, or a file is loaded."""

        # --- Don't show results until a file is uploaded ---
        if self.file_type == "":
            self.result_label.configure(text="Upload a file to begin",
                                        text_color="gray")
            self.snr_label.configure(text="")
            self.details_box.configure(state="normal")
            self.details_box.delete("1.0", "end")
            self.details_box.insert("end", "  Waiting for file upload...")
            self.details_box.configure(state="disabled")
            self._show_placeholder()
            return

        tx = self.tx_var.get()
        freq = self.freq_var.get()
        dist = self.dist_var.get()

        # --- Run the link budget evaluation ---
        result = evaluate_link(tx, freq, dist, self.relay_positions)
        pct = result["data_pct"]
        snr = result["worst_snr"]

        # --- Update headline labels ---
        # Color-code: green ≥ 80 %, yellow 40–79 %, red < 40 %
        if pct >= 80:
            color = "#00ff88"
        elif pct >= 40:
            color = "#ffcc00"
        else:
            color = "#ff4444"
        self.result_label.configure(text=f"Data Received: {pct:.1f} %",
                                    text_color=color)

        # Sub-label with details for the direct / worst hop
        hops = result["hop_details"]
        if len(hops) == 1:
            h = hops[0]
            self.snr_label.configure(
                text=f"SNR: {h['snr_db']:.1f} dB  |  "
                     f"FSPL: {h['fspl_db']:.1f} dB  |  "
                     f"Pr: {h['pr_dbm']:.1f} dBm")
        else:
            worst = min(hops, key=lambda x: x["snr_db"])
            self.snr_label.configure(
                text=f"Worst hop SNR: {worst['snr_db']:.1f} dB  |  "
                     f"{len(hops)} hops  |  "
                     f"Bottleneck: {worst['from_km']}→{worst['to_km']} km")

        # --- Hop detail box ---
        self.details_box.configure(state="normal")
        self.details_box.delete("1.0", "end")
        self.details_box.insert("end", f"{'Hop':>4}  {'Dist':>7}  {'FSPL':>8}  "
                                       f"{'Pr':>9}  {'SNR':>7}  {'Data':>6}\n")
        self.details_box.insert("end", "─" * 52 + "\n")
        for i, h in enumerate(hops, 1):
            self.details_box.insert(
                "end",
                f" {i:>2}   {h['dist_km']:>5.1f}km  "
                f"{h['fspl_db']:>7.1f}dB  "
                f"{h['pr_dbm']:>7.1f}dBm  "
                f"{h['snr_db']:>5.1f}dB  "
                f"{h['data_pct']:>5.1f}%\n")
        self.details_box.insert("end", "─" * 52 + "\n")
        self.details_box.insert("end", f" Overall Data Received: {pct:.1f} %\n")
        self.details_box.configure(state="disabled")

        # --- Update the preview (corrupted file) ---
        self._update_preview(pct)

    # ──────────────────────────────────────────────────────────────────────
    #  PREVIEW
    # ──────────────────────────────────────────────────────────────────────

    def _hide_all_previews(self):
        """Hide all preview widgets so we can show just the right one."""
        self.image_label.grid_forget()
        self.text_preview.grid_forget()
        self.audio_frame.grid_forget()

    def _show_placeholder(self):
        """Show a 'no file loaded' placeholder in the preview area."""
        self._hide_all_previews()
        self.image_label.grid(row=0, column=0, sticky="nswe")
        self.image_label.configure(
            text="Upload a .jpg, .png, .txt, .mp3, or .wav file\n"
                 "to see the transmission result.",
            font=ctk.CTkFont(size=14), text_color="gray")
        self._preview_photo = None

    def _update_preview(self, data_pct: float):
        if self.file_type == "image" and self.uploaded_image is not None:
            self._show_image(data_pct)
        elif self.file_type == "text" and self.uploaded_text is not None:
            self._show_text(data_pct)
        elif self.file_type == "audio" and self.uploaded_audio_samples is not None:
            self._show_audio(data_pct)
        else:
            self._show_placeholder()

    def _show_image(self, data_pct: float):
        """Corrupt and display the uploaded image."""
        self._hide_all_previews()
        self.image_label.configure(text="")
        self.image_label.grid(row=0, column=0, sticky="nswe")

        corrupted = corrupt_image(self.uploaded_image, data_pct)

        # Resize to fit the preview area while keeping aspect ratio
        corrupted.thumbnail((PREVIEW_MAX_W, PREVIEW_MAX_H), Image.LANCZOS)

        # Convert to CTkImage for high-DPI support
        photo = ctk.CTkImage(light_image=corrupted, dark_image=corrupted,
                             size=corrupted.size)
        self.image_label.configure(image=photo)
        self._preview_photo = photo  # prevent garbage collection

    def _show_text(self, data_pct: float):
        """Corrupt and display the uploaded text."""
        self._hide_all_previews()
        self.text_preview.grid(row=0, column=0, sticky="nswe")

        corrupted = corrupt_text(self.uploaded_text, data_pct)
        self.text_preview.configure(state="normal")
        self.text_preview.delete("1.0", "end")
        self.text_preview.insert("1.0", corrupted)
        self.text_preview.configure(state="disabled")

    def _show_audio(self, data_pct: float):
        """Corrupt audio and display before/after waveforms."""
        self._hide_all_previews()
        self.audio_frame.grid(row=0, column=0, sticky="nswe")

        samples = self.uploaded_audio_samples

        # Draw original waveform
        wf_orig = draw_waveform(samples, width=PREVIEW_MAX_W, height=160,
                                color="#00ccff", label="Original Audio")
        photo_orig = ctk.CTkImage(light_image=wf_orig, dark_image=wf_orig,
                                  size=wf_orig.size)
        self.waveform_orig_label.configure(image=photo_orig)
        self._wf_orig_photo = photo_orig

        # Corrupt and draw corrupted waveform
        corrupted_samples = corrupt_audio(samples, data_pct)
        self._last_corrupted_samples = corrupted_samples  # save for playback

        corr_color = "#00ff88" if data_pct >= 80 else "#ffcc00" if data_pct >= 40 else "#ff4444"
        wf_corr = draw_waveform(corrupted_samples, width=PREVIEW_MAX_W, height=160,
                                color=corr_color,
                                label=f"Corrupted Audio ({data_pct:.1f}% received)")
        photo_corr = ctk.CTkImage(light_image=wf_corr, dark_image=wf_corr,
                                  size=wf_corr.size)
        self.waveform_corr_label.configure(image=photo_corr)
        self._wf_corr_photo = photo_corr

        # Update info label
        duration = len(samples) / self.uploaded_audio_sr
        self.audio_info_label.configure(
            text=f"Duration: {duration:.1f}s  |  "
                 f"Sample Rate: {self.uploaded_audio_sr} Hz  |  "
                 f"Channels: {self.uploaded_audio_channels}")

    # ──────────────────────────────────────────────────────────────────────
    #  AUDIO PLAYBACK
    # ──────────────────────────────────────────────────────────────────────

    def _samples_to_temp_wav(self, samples: np.ndarray) -> str:
        """Export int16 samples to a temporary WAV file and return the path."""
        import wave as wave_mod
        # Clean up previous temp file
        if self._audio_temp_path and os.path.exists(self._audio_temp_path):
            try:
                os.unlink(self._audio_temp_path)
            except OSError:
                pass

        fd, path = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        with wave_mod.open(path, "wb") as wf:
            wf.setnchannels(1)          # mono (we converted on load)
            wf.setsampwidth(2)          # 16-bit = 2 bytes
            wf.setframerate(self.uploaded_audio_sr)
            wf.writeframes(samples.tobytes())
        self._audio_temp_path = path
        return path

    def _play_original_audio(self):
        """Play the original (uncorrupted) audio in a background thread."""
        if self.uploaded_audio_samples is None:
            return
        path = self._samples_to_temp_wav(self.uploaded_audio_samples)
        self._play_wav_async(path)

    def _play_corrupted_audio(self):
        """Play the corrupted audio in a background thread."""
        if not hasattr(self, "_last_corrupted_samples") or self._last_corrupted_samples is None:
            return
        path = self._samples_to_temp_wav(self._last_corrupted_samples)
        self._play_wav_async(path)

    def _play_wav_async(self, path: str):
        """Play a WAV file without blocking the GUI."""
        self._stop_audio()  # stop any currently playing audio
        if HAS_WINSOUND:
            def _play():
                try:
                    winsound.PlaySound(path, winsound.SND_FILENAME)
                except Exception:
                    pass
            t = threading.Thread(target=_play, daemon=True)
            t.start()
        else:
            # Fallback: try to use the system default player
            import subprocess
            try:
                subprocess.Popen(["start", "", path], shell=True)
            except Exception:
                messagebox.showinfo("Playback",
                                    f"Audio saved to:\n{path}\n\n"
                                    "Open it with your media player.")

    def _stop_audio(self):
        """Stop any currently playing audio."""
        if HAS_WINSOUND:
            try:
                winsound.PlaySound(None, winsound.SND_PURGE)
            except Exception:
                pass


# ═══════════════════════════════════════════════════════════════════════════════
#  ENTRY POINT
# ═══════════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    app = RadioSimApp()
    app.mainloop()


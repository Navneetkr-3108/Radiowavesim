# 📡 RadioSim — Radio Wave File Transmission Simulator

A standalone desktop GUI application that simulates sending files (images, text, and audio) over a radio link. It calculates real-world RF path loss and visually demonstrates how distance, frequency, and transmit power affect data integrity — corrupting the file in real-time as the signal degrades.

> **Built as a College Engineering Capstone Project**

---

## 📑 Table of Contents

- [Features](#features)
- [Dependencies](#dependencies)
- [Installation & Running](#installation--running)
- [How It Works — The Physics](#how-it-works--the-physics)
  - [Step 1: Free-Space Path Loss (FSPL)](#step-1-free-space-path-loss-fspl)
  - [Step 2: Received Power](#step-2-received-power)
  - [Step 3: Signal-to-Noise Ratio (SNR)](#step-3-signal-to-noise-ratio-snr)
  - [Step 4: Data Integrity Mapping](#step-4-data-integrity-mapping)
- [Relay Antenna Logic](#relay-antenna-logic)
- [How Parameters Affect the Output](#how-parameters-affect-the-output)
- [File Corruption — Visual Demonstration](#file-corruption--visual-demonstration)
- [Application Layout](#application-layout)
- [Project Structure](#project-structure)
- [Viva Quick Reference](#viva-quick-reference)

---

## Features

| Feature | Description |
|---|---|
| **Real-time simulation** | Drag any slider and the output updates instantly |
| **RF link budget** | Full FSPL → Received Power → SNR → Data % pipeline |
| **Relay antennas** | Add intermediate antennas to split long links into shorter hops |
| **Image corruption** | Lost data shown as black pixels, random static, and scanline glitches |
| **Text corruption** | Lost characters replaced with glitch symbols (`#?*@!&░▒▓█`) |
| **Audio corruption** | MP3/WAV support with block-level dropouts, noise bursts, and before/after waveform display |
| **Audio playback** | Play Original, Play Corrupted, and Stop buttons with non-blocking playback |
| **Hop-by-hop details** | Table showing FSPL, Pr, SNR, and Data % for every hop |
| **Dark mode UI** | Modern CustomTkinter interface with color-coded results |

---

## Dependencies

RadioSim requires **Python 3.10+** and the following packages:

| Package | Purpose |
|---|---|
| `customtkinter` | Modern dark-mode GUI framework (built on Tkinter) |
| `numpy` | Fast array operations for pixel-level and sample-level corruption |
| `Pillow` | Image loading, manipulation, waveform rendering |
| `pydub` | MP3/WAV audio decoding and export |
| `imageio-ffmpeg` | Bundles the ffmpeg binary so users don't need a system-wide install |

**Built-in standard library modules used** (no install needed):
`math`, `os`, `threading`, `tempfile`, `io`, `re`, `subprocess`, `warnings`, `wave`, `winsound` (Windows only), `tkinter`

---

## Installation & Running

### 1. Install dependencies

```bash
pip install customtkinter numpy Pillow pydub imageio-ffmpeg
```

> **Anaconda users**: Make sure you install into the correct environment:
> ```bash
> conda activate base
> pip install customtkinter numpy Pillow pydub imageio-ffmpeg
> ```

### 2. Run the application

```bash
python radiosim.py
```

The GUI window will open. Upload a file and start adjusting the sliders.

---

## How It Works — The Physics

The application implements a **radio link budget** — the standard engineering calculation used to predict whether a wireless signal will be strong enough to be received:

```
Transmit Power  →  Free-Space Path Loss  →  Received Power  →  SNR  →  Data %
    (user)            (calculated)            (calculated)     (calc)   (output)
```

### Step 1: Free-Space Path Loss (FSPL)

The amount of signal strength lost as a radio wave travels through open space, purely due to the wave spreading out over a larger area.

**Formula (ITU-R P.525):**

```
FSPL (dB) = 32.44 + 20 × log₁₀(f) + 20 × log₁₀(d)
```

| Variable | Unit | Description |
|---|---|---|
| `f` | MHz | Carrier frequency |
| `d` | km | Distance |
| `32.44` | — | Constant derived from the speed of light |

**Derivation:**

```
FSPL(linear) = (4πdf/c)²
FSPL(dB)     = 20 × log₁₀(4π/c) + 20 × log₁₀(d) + 20 × log₁₀(f)
             = 32.44 + 20 × log₁₀(f_MHz) + 20 × log₁₀(d_km)
```

**Example** — 900 MHz over 10 km:
```
FSPL = 32.44 + 20 × log₁₀(900) + 20 × log₁₀(10)
     = 32.44 + 59.08 + 20.00 = 111.52 dB
```

---

### Step 2: Received Power

How strong the signal is when it arrives at the receiver.

```
Pr (dBm) = Pt − FSPL
```

We assume isotropic antennas (0 dBi gain). In a real system: `Pr = Pt + Gt + Gr − FSPL − L_cable`.

**Example:** Tx Power = 20 dBm, FSPL = 111.52 dB → `Pr = 20 − 111.52 = −91.52 dBm`

---

### Step 3: Signal-to-Noise Ratio (SNR)

How much the received signal stands out above the background noise.

```
SNR (dB) = Pr − Noise Floor
```

The noise floor is fixed at **−100 dBm** (realistic estimate for a narrowband receiver at room temperature).

**Example:** `SNR = −91.52 − (−100) = 8.48 dB`

---

### Step 4: Data Integrity Mapping

Converts SNR into a human-readable percentage:

```
SNR ≥ 20 dB  →  100%  (strong signal, no errors)
SNR ≤  0 dB  →    0%  (signal buried in noise)
Otherwise    →  (SNR / 20) × 100%
```

| SNR (dB) | Data Received |
|---|---|
| ≥ 20 | 100% |
| 15 | 75% |
| 10 | 50% |
| 5 | 25% |
| ≤ 0 | 0% |

> Real systems use BER curves that depend on modulation scheme (BPSK, QPSK, QAM). This linear mapping is a simplified approximation for demonstration.

---

## Relay Antenna Logic

A relay antenna receives the signal, regenerates it at full transmit power, and retransmits on the next hop.

1. Relay positions are sorted along the path
2. Each hop gets its own independent link budget
3. Each relay retransmits at the **original Tx power**
4. **Overall data % = minimum across all hops** (weakest link principle)

### Example

| Scenario | FSPL | SNR | Data |
|---|---|---|---|
| Direct 10 km | 111.52 dB | 8.48 dB | 42.4% |
| Relay at 5 km (two 5 km hops) | 105.51 dB | 14.49 dB | 72.5% |
| Relays at 3, 7 km (three hops) | — | — | 84.2% |

Asymmetric placement makes the **longer hop** the bottleneck.

---

## How Parameters Affect the Output

### Distance (1–100 km)

**↑ Distance → ↓ Data %** — FSPL increases with distance (20 × log₁₀(d) term). Doubling distance adds ~6 dB of loss.

```
10 km → 42.4%  |  20 km → 12.3%  |  40 km → 0%
```

### Frequency (100–2400 MHz)

**↑ Frequency → ↓ Data %** — Higher frequencies have shorter wavelengths, so the effective antenna aperture shrinks.

```
100 MHz → 100%  |  900 MHz → 42.4%  |  2400 MHz → 20.9%
```

> This is why FM radio (88–108 MHz) travels farther than Wi-Fi (2400 MHz) at the same power.

### Transmit Power (0–30 dBm)

**↑ Tx Power → ↑ Data %** — More transmit power means stronger received signal. Every +1 dBm adds +1 dB to SNR.

```
5 dBm → 4.9%  |  15 dBm → 17.4%  |  25 dBm → 67.4%  |  30 dBm → 92.4%
```

> 30 dBm = 1 Watt, typical for handheld radios.

### Relay Antennas

**More relays → ↑ Data %** — Shorter hops mean less FSPL per hop. Each relay regenerates at full power.

```
0 relays → 42.4%  |  1 relay → 72.5%  |  2 relays → 84.2%
```

---

## File Corruption — Visual Demonstration

### Image Corruption (`.jpg`, `.png`)

| Loss Level | Effect |
|---|---|
| 60% of corrupted pixels | Set to **black** (lost data) |
| 40% of corrupted pixels | Set to **random RGB** (noise) |
| Loss > 30% | **Scanline artifacts** (horizontal noise bands) |
| 0% data received | Entire image replaced with static |

### Text Corruption (`.txt`)

Non-whitespace characters are randomly replaced with glitch symbols: `#?*@!&░▒▓█~^<>{}|`. Whitespace and newlines are preserved.

### Audio Corruption (`.mp3`, `.wav`)

Audio is corrupted in **blocks** of ~200–1000 samples (~5–25 ms at 44.1 kHz):

| Loss Level | Effect |
|---|---|
| 60% of corrupted blocks | **Silence** (dropout) |
| 40% of corrupted blocks | **Random noise burst** (static) |
| 0% data received | Entire audio replaced with noise |

The app displays two waveforms (original and corrupted) and provides **Play Original**, **Play Corrupted**, and **Stop** buttons.

---

## Application Layout

```
┌───────────────────────────────────────────────────────────────────┐
│               RadioSim — Radio Wave Transmission Simulator        │
├──────────────────────┬────────────────────────────────────────────┤
│  📡 Controls         │  📻 Simulation Output                     │
│                      │                                            │
│  [📂 Choose File]    │  Data Received: 42.4 %   (color-coded)    │
│  🎵 song.mp3 (3.2s)  │  SNR: 8.5 dB | FSPL: 111.5 dB            │
│                      │                                            │
│  Transmit Power      │  ┌──────────────────────────────────────┐ │
│  ████████░░ 20 dBm   │  │  ～～ Original Waveform ～～          │ │
│                      │  ├──────────────────────────────────────┤ │
│  Frequency           │  │  ～～ Corrupted Waveform ～～         │ │
│  ██████░░░░ 900 MHz  │  └──────────────────────────────────────┘ │
│                      │  Duration: 3.2s | 44100 Hz | 2ch          │
│  Total Distance      │  [▶ Play Original] [▶ Play Corrupted] [⏹]│
│  ██░░░░░░░░ 10 km    │                                            │
│                      │  (For images: corrupted image preview)     │
│  Relay Antennas      │  (For text: corrupted text preview)        │
│  Position: [___] [+] │                                            │
│  📡 Relay 1: 5 km    │                                            │
│  [🗑 Clear All]      │                                            │
│                      │                                            │
│  Link Budget Details │                                            │
│  Hop  Dist   FSPL    │                                            │
│   1   5.0km  105.5dB │                                            │
│   2   5.0km  105.5dB │                                            │
└──────────────────────┴────────────────────────────────────────────┘
```

---

## Project Structure

```
radiosim_capstone/
├── radiosim.py      ← Complete application (single file)
└── README.md        ← This file
```

### Module breakdown inside `radiosim.py`

| Section | Purpose |
|---|---|
| Audio Setup | Monkey-patches pydub to use bundled ffmpeg (no system ffprobe needed) |
| RF Math Module | `calc_fspl()`, `calc_received_power()`, `calc_snr()`, `snr_to_data_percent()` |
| Link Evaluator | `evaluate_link()` — multi-hop relay logic with weakest-link bottleneck |
| Corruption Module | `corrupt_image()`, `corrupt_text()`, `corrupt_audio()`, `draw_waveform()` |
| GUI Application | `RadioSimApp` class — CustomTkinter interface with sliders, preview, and playback |

---

## Viva Quick Reference

| Question | Answer |
|---|---|
| What formula do you use for path loss? | FSPL(dB) = 32.44 + 20·log₁₀(f_MHz) + 20·log₁₀(d_km) |
| Where does 32.44 come from? | From converting (4π/c)² to dB with f in MHz and d in km |
| What is the noise floor? | −100 dBm — the minimum detectable signal level of the receiver |
| How do relays help? | They split a long link into shorter hops, reducing FSPL per hop. Each relay regenerates at full Tx power. |
| Why does higher frequency = more loss? | Shorter wavelengths → smaller effective antenna aperture → less energy captured |
| What determines overall quality with relays? | The weakest (longest) hop — it's the bottleneck |
| How is audio corrupted? | Block-level corruption: random chunks become silence (dropout) or noise bursts (static) |
| What is dBm? | Decibels relative to 1 milliwatt. 0 dBm = 1 mW, 30 dBm = 1 W |

---

## License

This project is for educational purposes (college capstone). Feel free to use and modify.

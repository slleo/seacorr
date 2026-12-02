# SeaCorr
Real-Time Shipborne Corrosion Monitoring Software - Developer & Extension Guide

**Version 1.0.0** — Comprehensive architecture, configuration schema, plugin development, and verification procedures.

---

## Table of Contents

1. [Repository Structure](#1-repository-structure)
2. [Architecture Overview](#2-architecture-overview)
3. [Configuration Schema](#3-configuration-schema)
4. [Custom Sensor Driver Development](#4-custom-sensor-driver-development)
5. [Testing & Verification](#5-testing--verification)
6. [FAQ & Troubleshooting](#6-faq--troubleshooting)

---

## 1. Repository Structure

```
seacorr/
├── main.py                            # Application entry point
├── config.json                        # Runtime configuration
├── requirements.txt                   # Python dependencies (Python >= 3.8)
│
├── data/                              # Output & sample data storage
│   ├── logs/                         # CSV acquisition logs (runtime)
│   ├── trajectories/                 # GNSS trajectory records
│   └── samples/                      # Reference/example data
│
├── resources/                         # Static assets
│   ├── icons/                        # UI controls
│   ├── maps/                         # Natural Earth Shapefiles
│   └── build/                        # PyInstaller config
│
├── drivers/                           # Modbus RTU Hardware Abstraction Layer
│   ├── base_driver.py                # Abstract SensorDriver interface
│   ├── cst4816.py                    # Reference 10-ch ER + meteorological
│   └── cst1808.py                    # Reference 4-ch EIS
│
├── tests/                             # Automated pytest suite (36 tests)
│   ├── test_core_functions.py        # 28 unit tests
│   ├── test_fault_tolerance.py       # 8 fault-injection tests
│   └── __init__.py
│
├── docs/
│   └── DEVELOPER_GUIDE.md             # This document
│
├── softwarex/
│   └── manuscript.md                  # Journal manuscript
│
└── i18n/                              # Internationalization files
```

---

## 2. Architecture Overview

### Four-Layer Architecture

```
┌─────────────────────────────────────────────────┐
│ 1. Presentation Layer (PyQt5 GUI)               │
│    (Real-time plots, config editor, status)     │
├─────────────────────────────────────────────────┤
│ 2. Acquisition & Fusion Layer                   │
│    (1 Hz polling, circular buffer, Faraday)     │
├─────────────────────────────────────────────────┤
│ 3. Hardware Abstraction Layer (HAL)             │
│    (Modbus RTU framing, CRC-16, NMEA parsing)   │
├─────────────────────────────────────────────────┤
│ 4. Persistence & Configuration Layer            │
│    (Atomic CSV rotation, config.json manager)   │
└─────────────────────────────────────────────────┘
```

### 2.2 Core Concepts

| Concept | Definition |
|---------|-----------|
| **Modbus RTU** | Master-slave protocol over RS-485/RS-232. SeaCorr = RTU master |
| **Polling Cycle** | 1 Hz fixed-rate loop with retry logic and fault handling |
| **Slave Address** | Modbus device ID (0–255), configured in `config.json` |
| **Register** | 16-bit addressable memory location on slave |
| **CRC-16 (Modbus)** | Standard Modbus RTU checksum validation on every frame |
| **Faraday's Law** | $v = \frac{I \cdot M}{n \cdot F \cdot \rho}$ (corrosion rate from current) |

---

## 3. Configuration Schema

### 3.1 `config.json` Example

```json
{
  "language": "en_US",
  "ui_font_px": 12,
  "cst4816_devices": [
    {
      "addr": "6",
      "channel_names": [
        "Fe_Rate", "Fe_Loss", "Al_Rate", "Al_Loss",
        "CS_Rate", "CS_Loss", "SS304_Rate", "SS304_Loss",
        "ER9", "ER10"
      ]
    }
  ],
  "cst1808_devices": [
    {
      "addr": "20",
      "channel_names": ["SaltDeposition", "DepositionRate", "CH3", "CH4"]
    }
  ],
  "sensors": [
    {
      "address": "02",
      "channel_names": ["Fe_Ch1", "Al_Ch2"],
      "channel_params": [
        {"M": 55.845, "n": 2, "rho": 7.874},
        {"M": 26.982, "n": 3, "rho": 2.700}
      ]
    }
  ]
}
```

### 3.2 Field Reference

**Global:**
- `language`: UI language (`"en_US"` or `"zh_CN"`)
- `ui_font_px`: Base font size (10–18 px)

**Device Blocks (cst4816_devices, cst1808_devices, sensors):**
- `addr` / `address`: Modbus RTU slave address (decimal string)
- `channel_names`: Ordered CSV headers and plot labels
- `channel_params`: Faraday law constants per channel
  - `M`: Molar mass (g/mol)
  - `n`: Electron valence
  - `rho`: Alloy density (g/cm³)

---

## 4. Custom Sensor Driver Development

### 4.1 Abstract Interface

```python
from abc import ABC, abstractmethod
from typing import Dict, List, Optional
import serial

class SensorDriver(ABC):
    """Abstract base class for Modbus RTU sensor plugins."""

    def __init__(self, slave_address: int, channel_names: List[str]):
        self.slave_address = slave_address
        self.channel_names = channel_names

    @abstractmethod
    def read_holding_register(self, ser: serial.Serial, start_addr: int, 
                             count: int) -> Optional[bytes]:
        """Build and transmit Modbus RTU function code 0x03 request."""
        pass

    @abstractmethod
    def parse_measurement(self, raw_frame: bytes) -> Optional[Dict[str, float]]:
        """Decode raw response bytes into measurement dictionary."""
        pass

    @abstractmethod
    def get_channel_names(self) -> List[str]:
        """Return ordered list of channel identifiers."""
        pass

    @abstractmethod
    def validate_data(self, parsed: Dict[str, float]) -> bool:
        """Check physical plausibility of measurements."""
        pass
```

### 4.2 Development Steps

1. **Copy template**: `cp drivers/cst1808.py drivers/my_sensor.py`
2. **Update register config**: Modify start address and register count from hardware manual
3. **Implement parsing**: Use `struct.unpack('>f', ...)` for IEEE 754 or `'>h'` for 16-bit signed
4. **Validate bounds**: Reject out-of-range values (e.g., temp < -40°C or > 80°C)
5. **Register in config.json**: Add device block with addresses and channel names
6. **Wire into polling**: Import and instantiate in `main.py`
7. **Test**: `pytest tests/ -v`

### 4.3 Example Implementation

```python
class MyCustomSensor(SensorDriver):
    REGISTER_START = 0x0100
    REGISTER_COUNT = 12  # 6 × float32
    
    def parse_measurement(self, raw_frame: bytes) -> Optional[Dict[str, float]]:
        if len(raw_frame) < self.REGISTER_COUNT * 2:
            return None
        
        result = {}
        for i, ch_name in enumerate(self.channel_names):
            offset = i * 4
            value = struct.unpack('>f', raw_frame[offset:offset+4])[0]
            result[ch_name] = value
        return result
    
    def validate_data(self, parsed: Dict[str, float]) -> bool:
        for value in parsed.values():
            if value < 0 or value > 1000:
                return False
        return True
```

---

## 5. Testing & Verification

### 5.1 Automated Test Suite

```bash
# Run all 36 tests
pytest tests/ -v

# With coverage report
pytest tests/ --cov=main --cov-report=html
```

| Module | Tests | Coverage |
|--------|-------|----------|
| `test_core_functions.py` | 28 | Faraday law, WGS84 transform, Modbus, config |
| `test_fault_tolerance.py` | 8 | CRC error, disconnect recovery, CSV atomicity |

### 5.2 Hardware-Free Simulation

```bash
python main.py --demo
```

Streams 13 channels at 1 Hz with a 504-point synthetic WGS84 trajectory (decimated to ~400 points for display). The synthetic benchmark dataset is calibrated with:
- **Ambient temperature**: $9.7$–$21.9\,^\circ\text{C}$ with diurnal variation
- **Relative humidity**: $58$–$98.5\%$ RH with diurnal variation
- **EIS salt deposition rate**: $0$–$0.015\,\text{mg/m}^2\cdot\text{d}$
- **Mild steel corrosion rate**: temperature correlation $r \\approx 0.73$ (design target)
- **Trajectory**: 504 hourly positions covering $26.5$–$30.1^\\circ\text{N}$, $121.8$–$123.4^\\circ\text{E}$ (East China Sea)

### 5.3 Reproduce Statistical Benchmark

```bash
cd data/samples
python generate_synthetic_data.py  # Generate or regenerate synthetic_trial_504h.csv
python analysis_script.py           # Analyze the 504 hourly records
```

Generates publication-ready figures from `synthetic_trial_504h.csv`, confirming $r \\approx 0.73$ and $p < 0.001$ for the synthetic-dataset temperature–corrosion coupling.

---

## 6. FAQ & Troubleshooting

**Q: How do I add a new Modbus device?**
A: Edit `config.json` with new device address and channel names, or implement custom `SensorDriver` for novel register layouts.

**Q: Why does CSV have NaN values?**
A: CRC error, out-of-range measurement, or serial timeout. Check terminal log.

**Q: Can I increase polling rate from 1 Hz?**
A: Edit `main.py` `POLL_INTERVAL_HZ`, but verify serial baud rate capacity (115200 baud ≈ 20 reg/Hz max).

**Q: How do I test without hardware?**
A: Use `python main.py --demo` or write mocked unit tests.

---

## Appendix: Modbus RTU Frame Format

```
Request:  [Slave ID][Function 03][Start Addr Hi][Lo][Count Hi][Lo][CRC Lo][CRC Hi]
Response: [Slave ID][Function 03][Byte Count][Data...][CRC Lo][CRC Hi]
```

---

**Version**: 1.0.0  
**License**: MIT

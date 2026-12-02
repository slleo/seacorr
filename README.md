# SeaCorr
**Real-Time Shipborne Corrosion Monitoring Software**

**Open-source software for real-time shipborne corrosion monitoring.**


[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Python 3.8+](https://img.shields.io/badge/python-3.8+-blue)](https://python.org)
[![Tests](https://img.shields.io/badge/tests-36%2F36%20passing-brightgreen)](#running-automated-tests)
[![Platform](https://img.shields.io/badge/platform-Windows_10_11-blue)]()

**SeaCorr** (*Real-Time Shipborne Corrosion Monitoring Software*) is a non-blocking, multi-threaded desktop application built in Python 3.8+ and PyQt5. Over Modbus RTU and NMEA 0183 protocols, it synchronizes electrical resistance (ER), electrochemical impedance spectroscopy (EIS), and galvanic current measurements with dual-constellation GNSS positioning (WGS84) and meteorological context in real-time.

## 🌊 Key Features

* **Multi-Method Real-Time Fusion** — Synchronizes 13+ physical channels (8 ER, 2 EIS salt deposition, 3 meteorological sensors) at 1 Hz with atomic buffering and hourly CSV persistence.

* **Built-In Electrochemical Calculations** — Computes instantaneous corrosion rates via Faraday's law with 20+ built-in alloys (Fe, Cu, Al, Zn, Ni, Ti, Mg, carbon steel, SS-304, etc.) and custom elemental composition support.

* **Unified WGS84 Geospatial Tracking** — Archives raw WGS84 coordinates (read via Modbus RTU register interface from a dual-constellation GPS/BeiDou module) verbatim in CSV and renders vessel trajectories natively using Cartopy (`PlateCarree` projection). Optional display-layer GCJ-02 alignment for regional Chinese basemaps.

* **Fault-Tolerant Hardware Communication** — Features a finite-state Modbus RTU polling scheduler with:
  - CRC-16 validation on every frame
  - Deadline-based timeout detection with transparent `NaN` channel flagging
  - CSV column-count consistency checks
  - Daily-rotated UTF-8 BOM CSV persistence
  - On-demand plot decimation for multi-week deployments

* **Hardware-Free Sandbox (`--demo`)** — Includes a virtual serial bus simulator and calibrated 504-hour synthetic benchmark dataset for reproducible testing without physical sensors.

* **36 Automated Tests** — Comprehensive unit and fault-tolerance test suite covering Modbus RTU protocol parsing, CRC-16 validation, Faraday's law conversion, WGS84 projection, serial disconnect recovery, and CSV write atomicity.

---

## 🚀 Quick Start

### Installation

Clone the repository and install dependencies in a clean Python 3.8+ environment (Windows 10/11):

```bash
git clone https://github.com/slleo/seacorr.git
cd seacorr
pip install -r requirements.txt
```

**Note on Cartopy (optional):** Building Cartopy from source can be slow on Windows. For faster installation, use conda:
```bash
conda install -c conda-forge cartopy pyqt5 pyserial matplotlib numpy
```

### Hardware-Free Simulation (`--demo` mode)

Launch the GUI without physical sensors:

```bash
python main.py --demo
```

The virtual serial bus streams 13 calibrated multi-method channels (ER, EIS, meteorological) and a 504-point synthetic WGS84 trajectory covering $26.5$–$30.1^\circ$N in the East China Sea (displayed with decimation for performance) at 1 Hz. The synthetic benchmark dataset is calibrated with:
  * Ambient temperature: $9.7$–$21.9\,^\circ$C with diurnal cycles
  * Relative humidity: $58$–$98.5\%$ RH with diurnal cycles  
  * EIS salt deposition rate: $0$–$0.015\,\text{mg/m}^2\cdot\text{d}$
  * Mild steel corrosion rate: temperature correlation $r \\approx 0.73$
  
The trajectory is entirely synthetic and is not derived from any recorded voyage.

### Running All Automated Tests

Execute the complete test suite (36 tests, ~10 seconds):

```bash
# Run all tests
pytest tests/ -v

# Generate coverage report
pytest tests/ -v --cov=main --cov-report=html
```

**Test coverage includes:**
- Faraday's law corrosion rate calculations (4 tests)
- Alloy parameter computation (4 tests)
- WGS84 ↔ GCJ-02 coordinate transforms (2 tests)
- Modbus RTU address parsing (6 tests)
- Configuration serialization (3 tests)
- CRC-16 error detection & retry (1 test)
- Serial disconnect/reconnection recovery (1 test)
- CSV write atomicity (1 test)
- Mixed failure scenarios (1 test)
- System performance characteristics (2 tests)

### Reproducing the 504-Hour Statistical Benchmark

To regenerate the multi-panel time-series and thermal-corrosion regression analysis ($r \approx 0.73$ is a design target of the generator) from the synthetic benchmark dataset:

```bash
cd data/samples
python analysis_script.py
```

Output: `Figure_4_benchmark_analysis.png` and `.pdf` with publication-ready quality.

---

## ⚙️ Configuration

SeaCorr uses **declarative JSON parameterization** for hardware configuration without source code modification:

### `config.json` Example

```json
{
  "language": "en_US",
  "cst4816_devices": [
    {
      "addr": "6",
      "channel_names": ["Fe_Rate", "Fe_Loss", "Al_Rate", "Al_Loss", 
                        "CS_Rate", "CS_Loss", "SS304_Rate", "SS304_Loss",
                        "ER9", "ER10"]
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
      "channel_materials": ["Fe (Iron)", "Al (Aluminum)"],
      "channel_params": [
        {"M": 55.845, "n": 2, "rho": 7.874},
        {"M": 26.982, "n": 3, "rho": 2.700}
      ],
      "alloy_components": [[], []]
    }
  ]
}
```

**Configuration fields:**
- `addr` / `address`: Modbus RTU slave address (decimal string)
- `channel_names`: Ordered CSV column headers and plot labels
- `channel_params`: Faraday's law constants (M=molar mass, n=valence, ρ=density)
- `alloy_components`: Custom multi-element composition `[symbol, fraction]` pairs

For detailed API documentation and custom driver development, see the **[Developer & Extension Guide](docs/DEVELOPER_GUIDE.md)**.

---

## 📁 Project Structure

```
seacorr/
├── main.py                    # Application entry point (supports --demo mode)
├── config.json               # Runtime configuration (editable without recompilation)
├── requirements.txt          # Python 3.8+ dependencies
│
├── data/                     # All data storage (output location)
│   ├── logs/                # CSV acquisition logs (hourly/daily rotation)
│   ├── trajectories/        # GNSS trajectory records
│   └── samples/             # Reference & reproducibility data
│       ├── analysis_script.py           # Reproduces Figure 4 statistical analysis (thermal-corrosion coupling)
│       ├── generate_synthetic_data.py   # Generates the calibrated 504-hour synthetic benchmark dataset
│       └── synthetic_trial_504h.csv     # Calibrated 504-hour synthetic benchmark dataset
│
├── resources/               # Static assets
│   ├── icons/              # UI icons (_app_icon.ico, etc.)
│   ├── maps/               # Offline Natural Earth Shapefiles
│   └── build/              # PyInstaller configuration
│
├── drivers/                 # Hardware Abstraction Layer (HAL)
│   ├── base_driver.py      # Abstract SensorDriver base class
│   ├── cst4816.py          # Reference 10-ch ER + meteorological probe driver
│   └── cst1808.py          # Reference 4-ch EIS salt deposition driver
│
├── tests/                   # Automated test suite (36 tests)
│   ├── test_core_functions.py
│   ├── test_fault_tolerance.py
│   └── __init__.py
│
├── docs/                    # Documentation
│   └── DEVELOPER_GUIDE.md   # API & plugin development guide
│
├── softwarex/              # Peer-reviewed journal submission artifacts
│   └── manuscript.md        # Journal manuscript
│
└── i18n/                   # Internationalization (en_US, zh_CN)
```

---

## 🧪 Verification & Reproducibility

### Validating Installation

```bash
# Test imports
python -c "from main import get_data_dir, get_map_dir; print('OK')"

# Launch demo mode
python main.py --demo &

# Run pytest suite
pytest tests/ -q
```

### Hardware Integration

For shipboard deployments with actual Modbus RTU sensors:

1. Connect RS-485/RS-232 serial adapter to the host PC
2. Identify device addresses (factory-configured or via Modbus scanner)
3. Update `config.json` with addresses, channel labels, and Faraday parameters
4. Verify connectivity: `python main.py --no-demo` (requires sensors online)

---

## 📚 Documentation

| Document | Purpose |
|----------|---------|
| [Developer Guide](docs/DEVELOPER_GUIDE.md) | API contracts, plugin development, testing procedures |
| Inline docstrings | Function-level API documentation (Python 3.8+ PEP 257 compliant) |

---

## 📊 Citation

If SeaCorr is used in research, please cite:

```bibtex
@article{SeaCorr2026,
  title   = {SeaCorr: Open-source software for real-time shipborne corrosion monitoring},
  journal = {SoftwareX},
  year    = {2026},
  volume  = {X},
  pages   = {XXXXX},
  doi     = {10.1016/j.softx.2026.XXXXX},
  note    = {Version 1.0.0, \url{https://github.com/slleo/seacorr}}
}
```

---

## 📋 System Requirements

| Component | Requirement |
|-----------|-------------|
| **OS** | Windows 10/11 |
| **Python** | 3.8, 3.9, 3.10, 3.11, 3.12 |
| **RAM** | ≥ 512 MB (GUI with 504-hour dataset: ≤ 180 MB) |
| **Disk** | ≥ 100 MB (source + dependencies) |
| **Serial** | USB-to-RS-485/RS-232 adapter (optional, demo mode available) |

---

## 🔧 Troubleshooting

| Issue | Solution |
|-------|----------|
| **Import error: `ModuleNotFoundError: No module named 'PyQt5'`** | Run `pip install PyQt5` or use conda |
| **`Cartopy` build fails on Windows** | Install via conda: `conda install -c conda-forge cartopy` |
| **Demo mode displays blank plots** | Ensure matplotlib backend is not set to `Agg` in environment |
| **Serial port not detected** | Check USB adapter drivers; verify baud rate (default 115200) |
| **CSV files not created** | Ensure `data/logs/` directory exists; check file permissions |

---

## 📄 License

SeaCorr is distributed under the **MIT License**. See [LICENSE](LICENSE) for full terms.

---

## 🤝 Contributing

Bug reports, feature requests, and pull requests are welcome. Before submitting:

1. Fork the repository
2. Create a feature branch (`git checkout -b feature/my-feature`)
3. Run all tests: `pytest tests/ -v` (must pass 100%)
4. Commit changes: `git commit -am 'Add my feature'`
5. Push to branch: `git push origin feature/my-feature`
6. Submit a pull request with a clear description

---

## 📦 Version History

| Version | Release Date | Key Additions |
|---------|--------------|---------------|
| 1.0.0 | 2026-Q4 | Initial release with ER/EIS/galvanic fusion, WGS84 mapping, fault-tolerant CSV persistence |

---

## 🙏 Acknowledgments

SeaCorr builds upon open-source libraries: PyQt5, Cartopy, matplotlib, numpy, pyserial, and community contributions to the scientific Python ecosystem.

---

**For the latest updates, documentation, and issue tracking, visit the [GitHub repository](https://github.com/slleo/seacorr).**

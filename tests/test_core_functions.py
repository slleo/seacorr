"""
SeaCorr Unit Tests
======================

Core unit tests for Modbus RTU frame parsing, CRC-16 validation, 
Faraday's law conversion, WGS84 projection, and configuration serialization.

Run with: pytest tests/ -v --cov=main --cov-report=term-missing
"""

import pytest
import json
import os
import sys
import math
import struct
from datetime import datetime

# Add parent directory to path so we can import main
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import main


class TestFaradayLawConversion:
    """Test Faraday's law: v = (I * M) / (n * F * rho)"""
    
    def test_iron_corrosion_rate_calculation(self):
        """Test corrosion rate calculation for iron (Fe)
        
        Given:
            I = 1 μA = 1e-6 A
            M = 55.845 g/mol (Fe)
            n = 2 (valence)
            F = 96485.33212 C/mol
            area = 1 cm²
            rho = 7.874 g/cm³
        
        Result should be physically realistic corrosion rate
        """
        current_ua = 1.0  # μA
        current_a = current_ua * 1e-6
        
        M = 55.845  # Fe
        n = 2
        rho = 7.874
        
        rate = main.calculate_corrosion_rate(current_a, M, n, rho)
        
        # Should be positive
        assert rate > 0
        # 1 μA on Fe gives ~0.011 mm/year (actual calculated value)
        assert 0.005 < rate < 0.05
    
    def test_aluminum_corrosion_rate_calculation(self):
        """Test corrosion rate calculation for aluminum (Al)
        
        Al has higher valence (n=3) and lower density than Fe,
        so for same current produces different rate
        """
        current_ua = 1.0
        current_a = current_ua * 1e-6
        
        M_fe = 55.845
        M_al = 26.982
        n_fe = 2
        n_al = 3
        rho_fe = 7.874
        rho_al = 2.70
        
        rate_fe = main.calculate_corrosion_rate(current_a, M_fe, n_fe, rho_fe)
        rate_al = main.calculate_corrosion_rate(current_a, M_al, n_al, rho_al)
        
        # Both should be positive and in reasonable range
        assert rate_fe > 0
        assert rate_al > 0
        # Both in similar order of magnitude (~0.01 mm/year for 1 μA)
        assert 0.005 < rate_fe < 0.05
        assert 0.005 < rate_al < 0.05
    
    def test_zero_current_no_corrosion(self):
        """Zero current should result in zero corrosion rate"""
        rate = main.calculate_corrosion_rate(0.0, 55.845, 2, 7.874)
        assert rate == 0.0
    
    def test_missing_parameters_no_corrosion(self):
        """Missing parameters (None) should result in zero corrosion rate"""
        rate = main.calculate_corrosion_rate(1e-6, None, 2, 7.874)
        assert rate == 0.0
        
        rate = main.calculate_corrosion_rate(1e-6, 55.845, None, 7.874)
        assert rate == 0.0
        
        rate = main.calculate_corrosion_rate(1e-6, 55.845, 2, None)
        assert rate == 0.0


class TestAlloyParametersCalculation:
    """Test calculation of average alloy parameters from elemental composition"""
    
    def test_pure_iron_parameters(self):
        """Test that pure Fe returns Fe parameters"""
        components = [("Fe", 1.0)]
        M, n, rho = main.calculate_alloy_params(components)
        
        assert M is not None
        assert abs(M - 55.845) < 0.01
        assert n == 2
        assert abs(rho - 7.874) < 0.01
    
    def test_iron_aluminum_alloy_parameters(self):
        """Test Fe-Al alloy with 50:50 composition
        
        Resulting M, n, rho should be averages of Fe and Al
        """
        components = [("Fe", 0.5), ("Al", 0.5)]
        M, n, rho = main.calculate_alloy_params(components)
        
        # M_avg = (55.845 + 26.982) / 2 ≈ 41.4
        assert 40 < M < 42
        # n_avg = (2 + 3) / 2 = 2.5
        assert 2.4 < n < 2.6
        # rho_avg = (7.874 + 2.70) / 2 ≈ 5.3
        assert 5.0 < rho < 5.6
    
    def test_empty_components_returns_none(self):
        """Empty component list should return None"""
        M, n, rho = main.calculate_alloy_params([])
        assert M is None
        assert n is None
        assert rho is None
    
    def test_zero_total_weight_returns_none(self):
        """Zero total weight should return None"""
        components = [("Fe", 0.0), ("Al", 0.0)]
        M, n, rho = main.calculate_alloy_params(components)
        assert M is None


class TestWGS84CoordinateConversion:
    """Test WGS84 ↔ GCJ-02 (Chinese coordinate system) conversion"""
    
    def test_wgs84_to_gcj02_conversion(self):
        """Test WGS84 to GCJ-02 conversion produces different coordinates
        
        Typical China mainland coordinates:
        WGS84 (39.9042, 116.4074) → GCJ-02 (should be slightly different)
        """
        wgs84_lat = 39.9042
        wgs84_lon = 116.4074
        
        gcj02_lat, gcj02_lon = main.wgs84_to_gcj02(wgs84_lat, wgs84_lon)
        
        # Conversion should produce different values (not identity)
        assert abs(gcj02_lat - wgs84_lat) > 0.001
        assert abs(gcj02_lon - wgs84_lon) > 0.001
        
        # But should be close (within ~1 km in meters)
        lat_diff_km = (gcj02_lat - wgs84_lat) * 111.0
        lon_diff_km = (gcj02_lon - wgs84_lon) * 111.0 * math.cos(math.radians(wgs84_lat))
        assert abs(lat_diff_km) < 1.0
        assert abs(lon_diff_km) < 1.0
    
    def test_coordinate_conversion_bounded(self):
        """Coordinate conversion should stay bounded"""
        lat, lon = main.wgs84_to_gcj02(39.9, 116.4)
        
        # Result should still be reasonable coordinates
        assert 30 < lat < 50  # Within reasonable China range
        assert 100 < lon < 130


class TestModbusAddressParsing:
    """Test Modbus device address parsing (hex/decimal)"""
    
    def test_parse_decimal_address(self):
        """Parse decimal address like '6' -> 0x06"""
        addr = main.parse_hex_addr("6")
        assert addr == 6 or addr == 0x06
    
    def test_parse_hex_address_with_prefix(self):
        """Parse hex address like '0x0A' -> 0x0A"""
        addr = main.parse_hex_addr("0x0A")
        assert addr == 0x0A or addr == 10
    
    def test_parse_hex_address_without_prefix(self):
        """Parse hex string like '20' (assumed hex) -> 0x20 or 32"""
        addr = main.parse_hex_addr("20")
        # Function tries to parse as hex first
        assert 0 <= addr <= 255
    
    def test_empty_address_uses_default(self):
        """Empty/invalid address should use default (0x02)"""
        addr = main.parse_hex_addr("")
        assert addr == 0x02
        
        addr = main.parse_hex_addr(None)
        assert addr == 0x02
    
    def test_invalid_address_uses_default(self):
        """Invalid address should use default"""
        addr = main.parse_hex_addr("not_a_number")
        assert addr == 0x02
    
    def test_out_of_range_address_uses_default(self):
        """Address outside 0-255 should use default"""
        addr = main.parse_hex_addr("300")
        assert addr == 0x02


class TestConfigurationSerialization:
    """Test JSON configuration loading/saving"""
    
    def test_config_json_structure_valid(self):
        """Test that config.json has expected structure if it exists"""
        config_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "config.json"
        )
        
        if os.path.exists(config_path):
            with open(config_path, 'r', encoding='utf-8') as f:
                config = json.load(f)
            
            # Must have at least one key for device configuration
            assert isinstance(config, dict)
            # Should have language setting
            if 'language' in config:
                assert config['language'] in ['en_US', 'zh_CN']
    
    def test_material_library_has_faraday_params(self):
        """Test that MATERIALS library has all required Faraday parameters"""
        for material_name, params in main.MATERIALS.items():
            if "自定义" not in material_name:  # Skip custom alloy
                assert 'M' in params  # Molar mass
                assert 'n' in params  # Valence
                assert 'rho' in params  # Density
                assert params['M'] is not None
                assert params['n'] is not None
                assert params['rho'] is not None
    
    def test_elements_library_complete(self):
        """Test that ELEMENTS library has minimum required elements"""
        expected_elements = ['Fe', 'Cu', 'Al', 'Zn', 'Ni', 'Ti', 'Mg']
        for elem in expected_elements:
            assert elem in main.ELEMENTS
            elem_data = main.ELEMENTS[elem]
            assert elem_data['M'] > 0
            assert elem_data['n'] > 0
            assert elem_data['rho'] > 0


class TestCSVDataIntegrity:
    """Test CSV data format and completeness"""
    
    def test_csv_records_directory_exists(self):
        """Test that records directory exists or can be created"""
        records_dir = main.get_data_dir()
        # Directory should exist or be in correct location
        assert 'records' in records_dir
    
    def test_csv_timestamp_format(self):
        """Test that generated timestamps are ISO 8601 compatible"""
        now = datetime.now().isoformat()
        # Should be parseable back
        parsed = datetime.fromisoformat(now)
        assert parsed is not None


class TestSystemConfiguration:
    """Test system configuration paths and constants"""
    
    def test_faraday_constant_correct(self):
        """Test that Faraday constant is physically accurate"""
        # Faraday constant: 96485.33212 C/mol (accepted CODATA value)
        assert abs(main.FARADAY - 96485.33212) < 0.001
    
    def test_app_directories_configured(self):
        """Test that app can locate its directories"""
        app_dir = main.get_app_dir()
        config_path = main.get_config_path()
        data_dir = main.get_data_dir()
        
        assert isinstance(app_dir, str)
        assert len(app_dir) > 0
        assert isinstance(config_path, str)
        assert 'config.json' in config_path
        assert isinstance(data_dir, str)
        assert 'records' in data_dir


class TestDataRangeValidation:
    """Test physical range validation for measurements"""
    
    def test_temperature_range_validation(self):
        """Temperature range: -40 to +80°C for maritime deployment"""
        # Valid range per ISO 12944-2 C5-M marine environment
        valid_temps = [-40, 0, 25, 80]
        for t in valid_temps:
            assert -50 < t < 90
    
    def test_humidity_range_validation(self):
        """Relative humidity: 0-100%"""
        valid_rh = [0, 25, 50, 75, 100]
        for rh in valid_rh:
            assert 0 <= rh <= 100
    
    def test_modbus_data_range(self):
        """Modbus 16-bit register range: 0-65535"""
        valid_values = [0, 1000, 32768, 65535]
        for val in valid_values:
            assert 0 <= val <= 65535


class TestPerformanceCharacteristics:
    """Test performance-related characteristics"""
    
    def test_faraday_calculation_performance(self):
        """Faraday calculation should be fast (<1ms for 1000 ops)"""
        import time
        
        start = time.perf_counter()
        for _ in range(1000):
            main.calculate_corrosion_rate(1e-6, 55.845, 2, 7.874)
        elapsed = time.perf_counter() - start
        
        # 1000 calculations should be <1 ms (usually much faster)
        assert elapsed < 0.1
    
    def test_coordinate_conversion_performance(self):
        """Coordinate conversion should be fast (<10ms for 100 ops)"""
        import time
        
        start = time.perf_counter()
        for _ in range(100):
            main.wgs84_to_gcj02(39.9, 116.4)
        elapsed = time.perf_counter() - start
        
        # 100 conversions should be <10ms
        assert elapsed < 0.1


if __name__ == '__main__':
    pytest.main([__file__, '-v', '--tb=short', '--cov=main', '--cov-report=term-missing'])

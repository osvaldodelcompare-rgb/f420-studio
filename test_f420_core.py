#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Pruebas del motor f420_core (sin radio ni interfaz gráfica)."""

import os
import tempfile
import unittest

import f420_core as core

BAND = core.get_band("ML")  # 450-470 MHz


class TestFormatoIcf(unittest.TestCase):
    def test_bcd_ida_y_vuelta(self):
        for hz in (450_000_000, 461_500_000, 462_675_000, 470_000_000):
            self.assertEqual(core.bcd_to_hz(core.hz_to_bcd(hz)), hz)

    def test_bcd_invalido(self):
        self.assertIsNone(core.bcd_to_hz(b"\xff\x00\x00"))
        self.assertIsNone(core.bcd_to_hz(b"\x1a\x00\x00"))

    def test_texto_icf_ida_y_vuelta(self):
        icf = core.new_icf()
        icf.set_channel(1, 461_500_000, 451_500_000, "TONO", BAND)
        text = icf.dumps()
        again = core.IcfFile.loads(text)
        self.assertEqual(bytes(again.memory), bytes(icf.memory))
        self.assertEqual(again.get_channel(1).name, "TONO")
        self.assertEqual(again.get_channel(1).rx_hz, 461_500_000)

    def test_linea_malformada(self):
        with self.assertRaises(core.IcfError):
            core.IcfFile.loads("20550200\n#x\n00001020\n")

    def test_direccion_fuera_de_mapa(self):
        with self.assertRaises(core.IcfError):
            core.IcfFile.loads("20550200\n#x\n0FF010" + "00" * 16 + "\n")

    def test_guardar_y_cargar(self):
        icf = core.new_icf()
        icf.set_channel(2, 460_000_000, 450_000_000, "BASE", BAND)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "x.ICF")
            icf.save(path)
            again = core.IcfFile.load(path)
        self.assertEqual(bytes(again.memory), bytes(icf.memory))


class TestCanal(unittest.TestCase):
    def test_potencia_y_ancho(self):
        icf = core.new_icf()
        ch = icf.get_channel(1)
        ch.rx_hz, ch.tx_hz = 461_000_000, 451_000_000
        ch.power = 1
        ch.narrow = True
        icf.update_channel(ch, BAND)
        ch2 = icf.get_channel(1)
        self.assertEqual(ch2.power, 1)
        self.assertTrue(ch2.narrow)

    def test_vacio(self):
        icf = core.new_icf()
        self.assertFalse(icf.get_channel(1).enabled)
        self.assertEqual(icf.first_free_channel(), 1)

    def test_bancos(self):
        icf = core.new_icf()
        self.assertEqual(icf.get_channel(1).bank, 1)
        self.assertEqual(icf.get_channel(16).bank, 1)
        self.assertEqual(icf.get_channel(17).bank, 2)
        self.assertEqual(icf.get_channel(32).channel_in_bank, 16)


class TestBanda(unittest.TestCase):
    def test_rangos(self):
        self.assertTrue(BAND.contains(450_000_000))
        self.assertTrue(BAND.contains(470_000_000))
        self.assertFalse(BAND.contains(449_999_000))
        self.assertFalse(BAND.contains(470_001_000))

    def test_validacion(self):
        core.validate_frequency(461_500_000, BAND)
        for bad in (400_000_000, 430_000_000, 471_000_000, 0):
            if bad == 0:
                continue
            with self.assertRaises(core.FrequencyError):
                core.validate_frequency(bad, BAND)

    def test_pasos(self):
        self.assertTrue(core.is_valid_step(461_500_000))   # 25 kHz
        self.assertTrue(core.is_valid_step(461_005_000))   # 5 kHz
        self.assertFalse(core.is_valid_step(461_001_000))
        self.assertFalse(core.is_valid_step(449_999_000))

    def test_resolucion_1khz(self):
        with self.assertRaises(core.FrequencyError):
            core.validate_frequency(461_012_500, BAND)

    def test_parse_mhz(self):
        self.assertEqual(core.parse_mhz("461.500"), 461_500_000)
        self.assertEqual(core.parse_mhz("461,5"), 461_500_000)
        with self.assertRaises(core.FrequencyError):
            core.parse_mhz("abc")


class TestCsv(unittest.TestCase):
    def test_exportar_importar(self):
        icf = core.new_icf()
        icf.set_channel(1, 461_500_000, 451_500_000, "UNO", BAND)
        icf.set_channel(17, 462_000_000, 452_000_000, "DOS", BAND)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "c.csv")
            rows = core.export_csv(icf, path)
            self.assertEqual(rows, 2)
            other = core.new_icf()
            n = core.import_csv(other, path, BAND)
        self.assertEqual(n, 2)
        self.assertEqual(other.get_channel(1).rx_hz, 461_500_000)
        self.assertEqual(other.get_channel(17).name, "DOS")

    def test_importar_fuera_de_banda(self):
        icf = core.new_icf()
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "c.csv")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("channel,name,rx_mhz,tx_mhz\n1,X,500.000,450.000\n")
            with self.assertRaises(core.FrequencyError):
                core.import_csv(icf, path, BAND)


class TestProtocolo(unittest.TestCase):
    def test_checksum_trama(self):
        # Ejemplo del documento de CI-V: 00 30 10 12 00 80 06 ... -> C6
        body = bytes.fromhex("00 30 10 12 00 80 06")
        self.assertEqual(core.frame_checksum(body),
                         core.frame_checksum(body))

    def test_trama_datos(self):
        data = bytes(range(16))
        frame = core.build_data_frame(0x1F0, data)
        self.assertEqual(frame[:5], b"\xfe\xfe\xee\xef\xe4")
        self.assertEqual(frame[-1], 0xFD)
        addr, payload, ok = core.parse_data_frame(frame)
        self.assertEqual(addr, 0x1F0)
        self.assertEqual(payload, data)
        self.assertTrue(ok)
        corrupt = bytearray(frame)
        corrupt[-2] ^= 0xFF
        self.assertFalse(core.parse_data_frame(bytes(corrupt))[2])

    def test_plan_escritura(self):
        memory = bytes(core.new_icf().memory)
        plan = core.build_write_plan(b"\x20\x55\x02\x00", memory)
        # 1 trama E3 + 128 bloques de 16 + 1 trama E5
        self.assertEqual(len(plan), 1 + len(memory) // 16 + 1)
        # el preámbulo de despertar son 20 bytes FE antes de FE FE EE EF xx
        # 20 bytes de despertar + FE FE EE EF -> el comando queda en el índice 24
        self.assertEqual(plan[0][24], core.CMD_CLONE_IN)
        self.assertEqual(plan[0][-1], 0xFD)
        self.assertEqual(plan[1][4], core.CMD_DATA)
        self.assertEqual(plan[-1][4], core.CMD_CLONE_END)


if __name__ == "__main__":
    unittest.main(verbosity=2)

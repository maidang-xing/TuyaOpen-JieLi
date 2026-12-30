"""Minimal embedded WL83 UG with the section lengths emitted by isd_download."""
import struct


def normal_ug(size=13000):
    raw = embedded_ug(size)
    return raw[:64] + bytes(size - 64)


def embedded_ug(size=13000):
    raw = bytearray(size)
    for header, name, offset, length in (
        (0, b"update_data", 32, size),
        (32, b"app_core", 64, size - 64),
        (64, b"app_core", 64, size - 96),
    ):
        struct.pack_into("<II4x16s", raw, header + 4, offset, length, name)
    return bytes(raw)

"""WASAPI decoder only. No routing, recording or network sender."""
import ctypes as ct
from ctypes import HRESULT, POINTER
from ctypes.wintypes import DWORD
import datetime
import json
import math
import os
from pathlib import Path
import socket
import struct
import sys
import time

import comtypes
from comtypes import COMMETHOD, GUID, IUnknown
import numpy as np
from pycaw.api.audioclient import IAudioClient
from pycaw.api.mmdeviceapi import IMMDeviceEnumerator
from pycaw.constants import CLSID_MMDeviceEnumerator

SAMPLE_RATES = (16000, 32000, 44100, 48000, 88200, 96000)
UINT32 = ct.c_uint32
UINT64 = ct.c_uint64
BYTE = ct.c_ubyte


class IAudioCaptureClient(IUnknown):
    _iid_ = GUID("{C8ADBD64-E71E-48A0-A4DE-185C395CD317}")
    _methods_ = [
        COMMETHOD([], HRESULT, "GetBuffer",
                  (["out"], POINTER(POINTER(BYTE)), "ppData"),
                  (["out"], POINTER(UINT32), "pNumFramesToRead"),
                  (["out"], POINTER(DWORD), "pdwFlags"),
                  (["out"], POINTER(UINT64), "pu64DevicePosition"),
                  (["out"], POINTER(UINT64), "pu64QPCPosition")),
        COMMETHOD([], HRESULT, "ReleaseBuffer",
                  (["in"], UINT32, "NumFramesRead")),
        COMMETHOD([], HRESULT, "GetNextPacketSize",
                  (["out"], POINTER(UINT32), "pNumFramesInNextPacket")),
    ]


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def describe_format(pointer):
    # WAVEFORMATEX is 18 packed bytes; ctypes may add trailing struct padding.
    basic = ct.string_at(pointer, 18)
    tag, channels, rate, avg, align, bits, extra = struct.unpack("<HHIIHHH", basic)
    subtype = None
    valid_bits = bits
    channel_mask = None
    if tag == 0xFFFE:
        if extra < 22:
            raise ValueError("Truncated WAVEFORMATEXTENSIBLE")
        ext = ct.string_at(pointer, 40)[18:40]
        valid_bits, channel_mask = struct.unpack_from("<HI", ext)
        subtype = str(GUID.from_buffer_copy(ext[6:22])).lower()
        if subtype == "{00000003-0000-0010-8000-00aa00389b71}":
            tag = 3
        elif subtype == "{00000001-0000-0010-8000-00aa00389b71}":
            tag = 1
        else:
            raise ValueError("Unsupported extensible audio subtype: " + subtype)
    if channels < 1 or channels > 32 or rate not in SAMPLE_RATES:
        raise ValueError("Unsupported channel count or sample rate")
    if not ((tag == 3 and bits == 32) or (tag == 1 and bits in (16, 24, 32))):
        raise ValueError("Unsupported audio encoding: tag=%s bits=%s" % (tag, bits))
    if align != channels * (bits // 8):
        raise ValueError("Unexpected packed frame size")
    return {"tag": tag, "channels": channels, "sample_rate": rate,
            "bits": bits, "valid_bits": valid_bits, "block_align": align,
            "average_bytes_per_second": avg, "subtype": subtype,
            "channel_mask": channel_mask, "selected_channels": [0, 1] if channels > 1 else [0, 0]}


def decode_stereo(raw, frames, fmt, silent):
    if silent:
        return np.zeros((frames, 2), dtype=np.float32)
    channels, bits = fmt["channels"], fmt["bits"]
    if fmt["tag"] == 3:
        values = np.frombuffer(raw, dtype="<f4").reshape(frames, channels)
    elif bits == 16:
        values = np.frombuffer(raw, dtype="<i2").reshape(frames, channels).astype(np.float32) / 32768.0
    elif bits == 32:
        values = np.frombuffer(raw, dtype="<i4").reshape(frames, channels).astype(np.float32) / 2147483648.0
    else:
        packed = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        values = packed[:, 0] | (packed[:, 1] << 8) | (packed[:, 2] << 16)
        values = ((values ^ 0x800000) - 0x800000).reshape(frames, channels).astype(np.float32) / 8388608.0
    stereo = values[:, :2] if channels > 1 else np.repeat(values, 2, axis=1)
    return np.nan_to_num(stereo, copy=True, nan=0.0, posinf=1.0, neginf=-1.0)




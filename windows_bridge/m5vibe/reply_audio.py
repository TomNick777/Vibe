"""Encode native 16kHz PCM replies using the watch's IMA-ADPCM codec."""
import struct

import numpy as np

from .protocol import INDEX, STEP

MAX_SAMPLES = 20 * 16000
BLOCK_SAMPLES = 320
BLOCK_BYTES = 164
MAX_ADPCM_BYTES = 1000 * BLOCK_BYTES


def encode_adpcm(pcm: bytes) -> bytes:
    """Same block reset and index carry as main/hal/ima_adpcm.cpp; pad last block."""
    if len(pcm) % 2:
        raise ValueError("PCM must contain int16 samples")
    samples = np.frombuffer(pcm, dtype="<i2")[:MAX_SAMPLES]
    encoded = bytearray()
    index = 0
    for start in range(0, len(samples), BLOCK_SAMPLES):
        block = samples[start:start + BLOCK_SAMPLES].tolist()
        block += [block[-1]] * (BLOCK_SAMPLES - len(block))
        predictor = int(block[0])
        encoded.extend(struct.pack("<hBB", predictor, index, 0))
        packed = bytearray(160)
        for offset, sample in enumerate(block[1:]):
            step = STEP[index]
            difference = sample - predictor
            code = 8 if difference < 0 else 0
            difference = abs(difference)
            reconstructed = step >> 3
            for flag, delta in ((4, step), (2, step >> 1), (1, step >> 2)):
                if difference >= delta:
                    code |= flag
                    difference -= delta
                    reconstructed += delta
            predictor = max(-32768, min(32767, predictor + (-reconstructed if code & 8 else reconstructed)))
            index = max(0, min(88, index + INDEX[code & 7]))
            packed[offset // 2] |= code << (4 * (offset % 2))
        encoded.extend(packed)
    return bytes(encoded)


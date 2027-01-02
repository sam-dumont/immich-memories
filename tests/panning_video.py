"""A textured view seen from a moving camera, encoded as a phone video."""

import cv2
import numpy as np

from tests.walking_figures import RATE, save_video


def pan_video(path, move, *, size=(320, 180), hlg=False, colour=(120, 120, 120), seconds=6, trim=0):
    """Keep the view still for `trim` seconds at both ends of the recording."""
    high = 284 if size[1] > size[0] else 90
    wide = 160
    noise = np.random.default_rng(sum(colour)).integers(-55, 55, (high // 3, 240), np.int16)
    pattern = cv2.resize(noise, (720, high + 240), interpolation=cv2.INTER_CUBIC)
    view = (pattern[:, :, None] + colour).clip(0, 255).astype(np.uint8)
    frames = []
    for frame in range(seconds * RATE):
        n = min(max(frame - trim * RATE, 0), (seconds - 2 * trim) * RATE)
        x, y = 260, 80
        if move == "left":
            x -= n
        elif move == "right":
            x += n
        elif move == "slow":
            x -= n // 2
        elif move == "shake":
            x -= 3 * ((n // 3) % 2)
        elif move == "diagonal":
            x -= n
            y += n
        picture = view[y : y + high, x : x + wide].copy()
        if move == "square":
            picture[25:60, 25 + n : 60 + n] = 240
        frames.append(picture)
    return save_video(path, np.stack(frames), size, hlg=hlg)

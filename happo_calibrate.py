"""Rebuild private dashboard templates from local speed strips, offline."""
import argparse
from pathlib import Path

import cv2
import numpy as np

from happo_nav import speed_mask


def samples(folder):
    for path in sorted(folder.glob('[0-9]*.png')):
        image = cv2.imread(str(path))
        if image is None or image.shape[1] != 133 or image.shape[0] % 62:
            continue
        for roi in image.reshape(-1, 62, 133, 3):
            mask = speed_mask(roi)
            for contour in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
                x, y, w, h = cv2.boundingRect(contour)
                if 28 <= h <= 44 and 10 <= w <= 34:
                    yield cv2.resize(mask[y:y+h, x:x+w], (16, 22), interpolation=cv2.INTER_AREA)


def collect(folder):
    digits = list(samples(folder))
    if len(digits) < 150:
        raise ValueError('Collect more examples before calibrating')
    data = np.array(digits, dtype=np.float32).reshape(-1, 352)
    cv2.setRNGSeed(34)
    _, _, shapes = cv2.kmeans(data, 15, None, (3, 35, .1), 3, cv2.KMEANS_PP_CENTERS)
    preview = np.hstack([np.pad(item.reshape(22, 16), 1) for item in shapes])
    if not cv2.imwrite(str(folder/'preview.local.png'),
                       cv2.resize(preview.astype('uint8'), None, fx=4, fy=4)):
        raise OSError('preview')
    np.save(folder/'pending.local.npy', shapes)


def label(folder, values):
    shapes = np.load(folder/'pending.local.npy', allow_pickle=False)
    if shapes.shape != (15,352) or len(values) != 15 or set(values) != set('0123456789'):
        raise ValueError('Label all 15 shapes left to right, covering digits 0 to 9')
    np.savez(folder/'candidate.local.npz', shapes=shapes, labels=np.array(list(values), dtype=int))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--label')
    args = parser.parse_args()
    directory = Path(__file__).parent/'evidence'/'happogahara'
    if args.label is None:
        collect(directory)
    else:
        label(directory, args.label)

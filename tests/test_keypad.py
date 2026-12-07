import random

import numpy as np
import pytest

from megabooker import keypad as K


@pytest.mark.parametrize("seed", range(12))
def test_reads_synthetic_shuffles(seed):
    rng = random.Random(seed)
    layout = list(range(10)) + [None, None]
    rng.shuffle(layout)
    img = K.render_synthetic(layout, noise=rng.choice([0, 15, 25]), seed=seed, cell_h=rng.choice([66, 70, 76]))
    pos, ok, details = K.read_layout(img, K.load_templates(extra=False))
    rows, cols = K.find_grid(img)
    for i, d in enumerate(layout):
        if d is None:
            continue
        r, c = divmod(i, 4)
        x, y = pos[str(d)]
        assert cols[c] < x < cols[c + 1] and rows[r] < y < rows[r + 1]
    assert ok[1] > rows[3]                                   # 확인 is in the bottom row


def test_refuses_when_a_digit_is_missing():
    layout = [1, 2, 3, 4, 5, 6, 7, 8, 9, None, None, None]     # no 0
    img = K.render_synthetic(layout)
    with pytest.raises(RuntimeError):
        K.read_layout(img, K.load_templates(extra=False))


def test_refuses_duplicates():
    layout = [1, 1, 2, 3, 4, 5, 6, 7, 8, 9, 0, None]
    with pytest.raises(RuntimeError):
        K.read_layout(K.render_synthetic(layout), K.load_templates(extra=False))


def test_shipped_templates_are_only_digit_glyphs():
    z = np.load(K.TEMPLATES)
    assert sorted(z.files) == list("0123456789")
    for k in z.files:
        assert z[k].shape == (28, 20)


def test_no_grid_raises():
    with pytest.raises(RuntimeError):
        K.read_layout(np.full((900, 440), 255, np.uint8))

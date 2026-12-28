"""Read the three-row pre-match panel locally. No OCR, network or learned model."""
from functools import lru_cache
from io import BytesIO
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

MAX_BYTES = 12 * 1024 * 1024
_FEATURES = Path(__file__).with_name("data") / "ban-signatures.json"
TOO_LARGE = "图片超过 12 MB。请裁掉右侧地图，保留左侧三排盟约图标。"
_RETRY = "没能认全三排盟约图标，暂时无法确认本局禁用名单。\n请发原图，或单独截取左侧三排盟约图标。"


class BanImageError(ValueError):
    """A safe, actionable reason to request another screenshot."""


def _runs(bits):
    delta = np.diff(np.r_[0, bits, 0])
    return zip(np.flatnonzero(delta > 0), np.flatnonzero(delta < 0))


def _grid(rgb):
    # The central row always has ten green slots. Its spacing is the scale,
    # independent of screen dimensions, side panels, margins and cropping.
    red, green, blue = rgb.transpose(2, 0, 1)
    cyan = (green > 122) & (red < 100) & (blue > 105) & (green > red.astype(np.int16) + 61)
    height, width = cyan.shape
    grids = []
    for top, bottom in _runs(cyan.sum(1) > width * .115):
        if bottom-top < 16:
            continue
        spans = [(l+r)/2 for l,r in _runs(cyan[top:bottom].mean(0) > .23)
                 if .42 < (r-l)/(bottom-top) < 1.4]
        for start in range(len(spans)-9):
            xs = np.array(spans[start:start+10])
            step = (xs[-1]-xs[0])/9
            left = np.median(xs-np.arange(10)*step)
            mid = (top+bottom)/2
            if (step < 36 or not .48 < (bottom-top)/step < .83 or
                    np.max(abs(xs-left-np.arange(10)*step)) > .19*step):
                continue
            if left < .31*step or left+9.31*step > width or mid < 2.75*step or mid+2.0*step > height:
                continue
            grids.append((left, mid, step))
    if len(grids) != 1:
        raise BanImageError(_RETRY)
    x, y, step = grids[0]
    rows = ((y-2.44*step, 10, 5), (y, 10, 10), (y+1.69*step, 6, 1))
    for row, (yc, count, active) in enumerate(rows):
        for col in range(count):
            xc = x + step*col
            r = .28*step
            coverage = cyan[round(yc-r):round(yc+r), round(xc-r):round(xc+r)].mean()
            if (col < active and coverage < .23) or (col >= active and coverage > .10):
                raise BanImageError(_RETRY)
            yield row, col, xc, yc, step, col < active


def _signature(green, xc, yc, step, lit):
    # Average 3x3 samples per bin. White-on-grey and black-on-green have
    # opposite polarity. Produce the same contrast descriptor for both.
    offsets = (np.arange(54)-26.5)*(.54/54)*step
    x = (xc+offsets).astype(int)
    y = (yc+offsets).astype(int)
    values = green[np.ix_(y,x)].reshape(18,3,18,3).mean((1,3))
    if lit:
        values = -values
    lo,hi = np.percentile(values, [5,95])
    if hi-lo < 65:
        raise BanImageError(_RETRY)
    return ((values-lo)/(hi-lo)).clip(0,1)


@lru_cache(maxsize=1)
def _patterns():
    raw = json.loads(_FEATURES.read_text(encoding="utf8"))
    return tuple(raw), np.array(list(raw.values()), dtype=float).reshape(-1,18,18)/15


def _rank(green, xc, yc, step, lit):
    names, patterns = _patterns()
    best = np.ones(len(names))
    for dx in (-.015, 0, .015):
        for dy in (-.015, 0, .015):
            query = _signature(green, xc+dx*step, yc+dy*step, step, lit)
            best = np.minimum(best, ((patterns-query)**2).mean((1,2)))
    return sorted(zip(best,names))


def _read(data):
    if len(data) > MAX_BYTES:
        raise BanImageError(TOO_LARGE)
    try:
        with Image.open(BytesIO(data),formats=("PNG","JPEG","WEBP")) as image:
            if image.width*image.height > 18_000_000:
                raise BanImageError("图片分辨率过高。请单独截取左侧三排盟约图标。")
            if getattr(image, "is_animated", False):
                raise BanImageError("收到的是动图。请发一张静态截图。")
            return np.asarray(ImageOps.exif_transpose(image).convert("RGB"))
    except BanImageError:
        raise
    except (OSError, ValueError, Image.DecompressionBombError, SyntaxError) as exc:
        raise BanImageError("无法打开图片。请发一张 PNG、JPEG 或 WebP 静态截图。") from exc


def recognize(data: bytes):
    from .ban_codes import CORE, ADDON, encode

    rgb = _read(data)
    core, addon = [], []
    for row, col, x, y, step, lit in _grid(rgb):
        if lit:
            continue
        # The small white badge marks an incomplete roster. Its absence
        # alone is not proof of a ban. Require a dim disc and matching glyph.
        first, second = _rank(rgb[:,:,1], x, y, step, lit)[:2]
        error, name = first
        if error > .057 or second[0]-error < .019 or name not in (CORE if row == 0 else ADDON):
            raise BanImageError(_RETRY)
        (core if row == 0 else addon).append(name)
    if len(set(core)) != 5 or len(set(addon)) != 5:
        raise BanImageError(_RETRY)
    return encode(core, addon)

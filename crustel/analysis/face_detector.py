# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Locate anime/avatar faces with the DeepGHS face detector (MIT).

The published model is an ONNX file, but onnxruntime has no Python 3.15
wheels, so Crustel cannot depend on it. The network is a YOLOv8 detector
with fused batch normalization; this module rebuilds that architecture in
PyTorch (already a Crustel dependency for CPU and GPU) and reads the
weights straight out of the official ONNX file, which is downloaded from
Hugging Face like the WD tagger. No new runtime dependency is added.
"""

import os

import numpy as np
from PIL import Image

from crustel.core.config_manager import DEFAULT_DETECTOR, FACE_DETECTORS

REPO_ID = "deepghs/anime_face_detection"
FILENAME = DEFAULT_DETECTOR
# Long side of the letterboxed input. 1024 keeps a ~200px face in a 4K
# screenshot at ~53px, well inside the stride-8 detection scale, while a
# rectangular canvas avoids the wasted padding of a square input.
INPUT_LONG_SIDE = 1024
# The model card reports the best F1 for v1.4_s near 0.307.
CONFIDENCE = 0.30
MAX_FACES = 8
_PAD = 114


def prepare(image, long_side=INPUT_LONG_SIDE):
    """Letterbox an RGB image to a multiple-of-32 canvas, top-left aligned.

    Returns (pixels, scale): float32 CHW pixels in 0..1 and the factor
    that maps original coordinates to canvas coordinates.
    """
    width, height = image.size
    scale = min(1.0, long_side / max(width, height))
    resized = (max(1, round(width * scale)), max(1, round(height * scale)))
    canvas = Image.new("RGB", ((resized[0] + 31) // 32 * 32,
                                (resized[1] + 31) // 32 * 32), (_PAD,) * 3)
    canvas.paste(image.resize(resized, Image.Resampling.BILINEAR))
    pixels = np.asarray(canvas, dtype=np.float32).transpose(2, 0, 1) / 255
    return pixels, scale


def _iou(box, boxes):
    x0 = np.maximum(box[0], boxes[:, 0])
    y0 = np.maximum(box[1], boxes[:, 1])
    x1 = np.minimum(box[2], boxes[:, 2])
    y1 = np.minimum(box[3], boxes[:, 3])
    inter = np.maximum(0, x1 - x0) * np.maximum(0, y1 - y0)
    area = (boxes[:, 2] - boxes[:, 0]) * (boxes[:, 3] - boxes[:, 1])
    return inter / np.maximum((box[2] - box[0]) * (box[3] - box[1]) + area - inter, 1e-9)


def decode(output, scale, width, height, threshold=CONFIDENCE, limit=MAX_FACES):
    """Turn raw (5, anchors) cx/cy/w/h/score output into image-space boxes.

    Returns [(box, score)] sorted by score, after non-maximum suppression.
    """
    output = np.asarray(output, dtype=np.float64)
    if output.size == 0:
        return []
    cx, cy, w, h, scores = output / np.array([scale, scale, scale, scale, 1.0])[:, None]
    boxes = np.stack((cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2), axis=1)
    keep = ((scores >= threshold) & (cx >= 0) & (cx < width) & (cy >= 0) & (cy < height)
            & (w >= 8) & (h >= 8))
    boxes, scores = boxes[keep], scores[keep]
    selected = []
    for i in np.argsort(-scores):
        if selected and (_iou(boxes[i], boxes[selected]) > 0.5).any():
            continue
        selected.append(i)
        if len(selected) == limit:
            break
    result = []
    for i in selected:
        x0, y0, x1, y1 = boxes[i]
        box = (max(0, round(x0)), max(0, round(y0)),
               min(width, round(x1)), min(height, round(y1)))
        if box[2] > box[0] and box[3] > box[1]:
            result.append((box, float(scores[i])))
    return result


def expand(box, width, height, factor, lift=0.0):
    """Square box around a face, scaled by factor and lifted toward the hair."""
    x0, y0, x1, y1 = box
    side = max(1, min(width, height, round(max(x1 - x0, y1 - y0) * factor)))
    cx = (x0 + x1) / 2
    cy = (y0 + y1) / 2 - lift * side
    left = max(0, min(width - side, round(cx - side / 2)))
    top = max(0, min(height - side, round(cy - side / 2)))
    return left, top, left + side, top + side


# --- Minimal ONNX (protobuf) reader for float32 initializers -------------

def _varint(data, pos):
    value = shift = 0
    while True:
        byte = data[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if byte < 0x80:
            return value, pos
        shift += 7
        if shift > 63:
            raise ValueError("Invalid protobuf varint")


def _fields(data):
    """Yield (field_number, wire_type, value) for one protobuf message."""
    pos = 0
    while pos < len(data):
        tag, pos = _varint(data, pos)
        number, wire = tag >> 3, tag & 7
        if wire == 0:
            value, pos = _varint(data, pos)
        elif wire == 2:
            length, pos = _varint(data, pos)
            value = data[pos:pos + length]
            if len(value) != length:
                raise ValueError("Truncated protobuf field")
            pos += length
        elif wire == 5:
            value, pos = data[pos:pos + 4], pos + 4
        elif wire == 1:
            value, pos = data[pos:pos + 8], pos + 8
        else:
            raise ValueError(f"Unsupported protobuf wire type {wire}")
        yield number, wire, value


def _tensor(data):
    dims, name, raw, floats, data_type = [], "", None, None, None
    for number, wire, value in _fields(data):
        if number == 1:  # dims, packed or repeated varint
            if wire == 2:
                pos = 0
                while pos < len(value):
                    dim, pos = _varint(value, pos)
                    dims.append(dim)
            else:
                dims.append(value)
        elif number == 2:
            data_type = value
        elif number == 4:  # float_data, packed fixed32
            floats = value
        elif number == 8:
            name = value.decode("utf-8")
        elif number == 9:
            raw = value
        elif number in (13, 14):
            raise ValueError("External ONNX tensor data is not supported")
    if not name.startswith("model."):
        return None
    if data_type != 1:
        raise ValueError(f"Expected float32 weights, got data_type {data_type} for {name}")
    count = int(np.prod(dims, dtype=np.int64)) if dims else 1
    payload = raw if raw is not None else floats
    if payload is None or len(payload) != count * 4:
        raise ValueError(f"Weight {name} has {0 if payload is None else len(payload)} bytes, "
                         f"expected {count * 4}")
    return name, np.frombuffer(payload, dtype="<f4").reshape(dims).copy()


def initializers(data):
    """Extract {name: float32 array} for the model.* weights in an ONNX file."""
    weights = {}
    for number, wire, graph in _fields(data):
        if number != 7 or wire != 2:  # ModelProto.graph
            continue
        for field, kind, tensor in _fields(graph):
            if field == 5 and kind == 2:  # GraphProto.initializer
                parsed = _tensor(tensor)
                if parsed is not None:
                    weights[parsed[0]] = parsed[1]
    if not weights:
        raise ValueError("No model weights found in ONNX file")
    return weights


# --- YOLOv8 detector rebuilt in PyTorch ----------------------------------
# Architecture facts (layer order, channel widths, repeats) follow the
# published weights; the implementation here is Crustel's own.

def _net(base):
    import torch
    from torch import nn
    import torch.nn.functional as F

    class Conv(nn.Module):
        def __init__(self, c1, c2, k=1, stride=1):
            super().__init__()
            self.conv = nn.Conv2d(c1, c2, k, stride, k // 2)

        def forward(self, x):
            return F.silu(self.conv(x))

    class Bottleneck(nn.Module):
        def __init__(self, channels, shortcut):
            super().__init__()
            self.cv1 = Conv(channels, channels, 3)
            self.cv2 = Conv(channels, channels, 3)
            self.shortcut = shortcut

        def forward(self, x):
            y = self.cv2(self.cv1(x))
            return x + y if self.shortcut else y

    class C2f(nn.Module):
        def __init__(self, c1, c2, repeats=1, shortcut=False):
            super().__init__()
            self.c = c2 // 2
            self.cv1 = Conv(c1, 2 * self.c)
            self.cv2 = Conv((2 + repeats) * self.c, c2)
            self.m = nn.ModuleList(Bottleneck(self.c, shortcut) for _ in range(repeats))

        def forward(self, x):
            parts = list(self.cv1(x).split((self.c, self.c), 1))
            for block in self.m:
                parts.append(block(parts[-1]))
            return self.cv2(torch.cat(parts, 1))

    class SPPF(nn.Module):
        def __init__(self, c1, c2):
            super().__init__()
            hidden = c1 // 2
            self.cv1 = Conv(c1, hidden)
            self.cv2 = Conv(hidden * 4, c2)
            self.pool = nn.MaxPool2d(5, 1, 2)

        def forward(self, x):
            parts = [self.cv1(x)]
            for _ in range(3):
                parts.append(self.pool(parts[-1]))
            return self.cv2(torch.cat(parts, 1))

    class DFL(nn.Module):
        def __init__(self):
            super().__init__()
            self.conv = nn.Conv2d(16, 1, 1, bias=False)

        def forward(self, x):
            batch, _, anchors = x.shape
            return self.conv(x.view(batch, 4, 16, anchors).softmax(2).transpose(1, 2)
                             ).view(batch, 4, anchors)

    class Head(nn.Module):
        def __init__(self, channels):
            super().__init__()
            self.cv2 = nn.ModuleList(nn.Sequential(
                Conv(c, 64, 3), Conv(64, 64, 3), nn.Conv2d(64, 64, 1)) for c in channels)
            self.cv3 = nn.ModuleList(nn.Sequential(
                Conv(c, channels[0], 3), Conv(channels[0], channels[0], 3),
                nn.Conv2d(channels[0], 1, 1)) for c in channels)
            self.dfl = DFL()

        def forward(self, features):
            boxes, scores, anchors, strides = [], [], [], []
            for i, (x, stride) in enumerate(zip(features, (8, 16, 32))):
                batch, _, h, w = x.shape
                boxes.append(self.cv2[i](x).view(batch, 64, -1))
                scores.append(self.cv3[i](x).view(batch, 1, -1))
                gy, gx = torch.meshgrid(torch.arange(h, device=x.device),
                                        torch.arange(w, device=x.device), indexing="ij")
                anchors.append(torch.stack((gx, gy)).view(2, -1).float() + 0.5)
                strides.append(torch.full((h * w,), stride, device=x.device,
                                          dtype=torch.float32))
            box = self.dfl(torch.cat(boxes, 2))
            anchor, stride = torch.cat(anchors, 1), torch.cat(strides)
            left_top, right_bottom = box.chunk(2, 1)
            center = (2 * anchor - left_top + right_bottom) / 2 * stride
            size = (left_top + right_bottom) * stride
            return torch.cat((center, size, torch.cat(scores, 2).sigmoid()), 1)

    c = [base, base * 2, base * 4, base * 8, base * 16]

    class Net(nn.Module):
        def __init__(self):
            super().__init__()
            self.model = nn.ModuleList([
                Conv(3, c[0], 3, 2), Conv(c[0], c[1], 3, 2), C2f(c[1], c[1], 1, True),
                Conv(c[1], c[2], 3, 2), C2f(c[2], c[2], 2, True),
                Conv(c[2], c[3], 3, 2), C2f(c[3], c[3], 2, True),
                Conv(c[3], c[4], 3, 2), C2f(c[4], c[4], 1, True), SPPF(c[4], c[4]),
                nn.Upsample(scale_factor=2, mode="nearest"), nn.Identity(),
                C2f(c[4] + c[3], c[3]), nn.Upsample(scale_factor=2, mode="nearest"),
                nn.Identity(), C2f(c[3] + c[2], c[2]), Conv(c[2], c[2], 3, 2),
                nn.Identity(), C2f(c[2] + c[3], c[3]), Conv(c[3], c[3], 3, 2),
                nn.Identity(), C2f(c[3] + c[4], c[4]), Head((c[2], c[3], c[4])),
            ])

        def forward(self, x):
            m = self.model
            x = m[2](m[1](m[0](x)))
            p3 = m[4](m[3](x))
            p4 = m[6](m[5](p3))
            sppf = m[9](m[8](m[7](p4)))
            x = m[12](torch.cat((m[10](sppf), p4), 1))
            p3 = m[15](torch.cat((m[13](x), p3), 1))
            p4 = m[18](torch.cat((m[16](p3), x), 1))
            p5 = m[21](torch.cat((m[19](p4), sppf), 1))
            return m[22]([p3, p4, p5])

    return Net()


def selected_detector():
    name = os.environ.get("CRUSTEL_FACE_DETECTOR")
    return name if name in FACE_DETECTORS else FILENAME


def load_detector(cache, device):
    """Download (once) and build the detector on the given torch device."""
    import torch
    from huggingface_hub import hf_hub_download
    from pathlib import Path

    path = hf_hub_download(repo_id=REPO_ID, filename=selected_detector(), cache_dir=cache,
                           revision="784dc4c0bb692351ddcdbe6131a050b17d3025d5")
    weights = initializers(Path(path).read_bytes())
    net = _net(weights["model.0.conv.weight"].shape[0])
    net.load_state_dict({name: torch.from_numpy(array)
                         for name, array in weights.items()}, strict=True)
    return net.eval().to(device)

# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Open a VRChat world identified in embedded image metadata."""

import re
import webbrowser

from . import ImageAction


WORLD_ID = re.compile(
    r"\bwrld_[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\b", re.ASCII | re.IGNORECASE
)


def open_world(_path, world_id):
    if WORLD_ID.fullmatch(world_id):
        webbrowser.open(f"https://vrchat.com/home/world/{world_id.lower()}")


ACTIONS = (ImageAction("common.open_world", open_world, WORLD_ID, str.lower),)

"""兼容转发层：历史路径 `modules.m06_plan.style_assets` 统一映射到 `shared.style_assets`。"""
from __future__ import annotations

import sys

from shared import style_assets as _shared_style_assets

sys.modules[__name__] = _shared_style_assets

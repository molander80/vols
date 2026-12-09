"""Статусы GPON для отчётов и карты."""
from __future__ import annotations

import re
import types
from typing import Any

REPORT_STATUS_LABELS = {
    'active': 'Активна',
    'off': 'Отключена',
    'block': 'Заблокирована',
    'other': 'Другое',
}

def _gpon_status_key(status: Any) -> str:
    text = str(status or '').strip().lower()
    if not text:
        return 'other'
    if re.search(r'активн', text):
        return 'active'
    if re.search(r'отключ|неактивн|отсутств|нет сигнала', text):
        return 'off'
    if re.search(r'заблокир|блок|недостат|приостанов|заморож|не ?оплач|долг', text):
        return 'block'
    if re.search(r'active|online|up\b|вкл', text):
        return 'active'
    if re.search(r'off|disabled|down\b|откл', text):
        return 'off'
    if re.search(r'block|suspend|freeze|неоплач', text):
        return 'block'
    return 'other'

__all__ = [name for name, value in globals().items()
           if not name.startswith('__') and not isinstance(value, types.ModuleType)]

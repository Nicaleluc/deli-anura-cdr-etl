"""Vocabulario del negocio: `config/rubro.local.json` (no se versiona).

Ver `rubro.example.json`. `DELI_RUBRO` permite apuntar a otra ruta.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

_RUTA = Path(os.getenv("DELI_RUBRO") or Path(__file__).resolve().parent / "rubro.local.json")
_DATOS = json.loads(_RUTA.read_text(encoding="utf-8-sig")) if _RUTA.exists() else {}

# Siglas que se conservan en mayúsculas al formatear nombres.
SIGLAS = tuple(_DATOS.get("siglas") or ())
# Palabras que son un rol o un lugar, no una persona (sin acentos, en minúsculas).
ROLES = tuple(_DATOS.get("roles") or ())

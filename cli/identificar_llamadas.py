"""Identifica al tecnico de llamadas grabadas por voz (ONNX ECAPA, sin whisper).

Uso:
    python -m cli.identificar_llamadas --desde 2026-12-30 --hasta 2026-12-31 --limite 25
    python -m cli.identificar_llamadas --cdr-id 1234567890 --aplicar
    python -m cli.identificar_llamadas --aplicar --limite 25   # default: ultimos 2 dias

Sin `--aplicar` es dry-run: muestra el tecnico pero no escribe en anura.LlamadaVoz.
Idempotente: las llamadas ya presentes en `anura.LlamadaVoz` se saltean.
"""
from __future__ import annotations

import argparse
from datetime import date

from etl.dominios.voz.identificar import main, reprocesar_pendientes


def _fecha(s: str | None) -> date | None:
    return date.fromisoformat(s) if s else None


def cli() -> None:
    ap = argparse.ArgumentParser(description="Voice-ID ONNX -> anura.LlamadaVoz")
    ap.add_argument("--desde", default=None, help="YYYY-MM-DD (default: hasta-2)")
    ap.add_argument("--hasta", default=None, help="YYYY-MM-DD (default: hoy)")
    ap.add_argument("--limite", type=int, default=25,
                    help="max llamadas por corrida (0 = sin limite; default 25)")
    ap.add_argument("--aplicar", action="store_true",
                    help="escribe en anura.LlamadaVoz (sin esto es dry-run)")
    ap.add_argument("--cdr-id", type=int, nargs="+", default=None,
                    help="procesa CDRs puntuales por Id de Anura")
    ap.add_argument("--modelo", default=None,
                    help="ruta del ONNX (default: VOZ_ONNX_MODEL o ecapa_emb.onnx)")
    ap.add_argument("--reprocesar", action="store_true",
                    help="re-evalua filas existentes con VozId NULL (p. ej. tras "
                         "mejorar plantillas); respeta --desde/--hasta/--limite y --aplicar")
    args = ap.parse_args()
    limite = args.limite if args.limite and args.limite > 0 else None
    if args.reprocesar:
        reprocesar_pendientes(desde=_fecha(args.desde), hasta=_fecha(args.hasta),
                              limite=limite or 0, aplicar=args.aplicar,
                              modelo=args.modelo)
        return
    main(desde=_fecha(args.desde), hasta=_fecha(args.hasta), limite=limite,
         aplicar=args.aplicar, cdr_ids=args.cdr_id, modelo=args.modelo)


if __name__ == "__main__":
    cli()

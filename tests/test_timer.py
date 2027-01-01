"""Guarda: el timer corre cada hora y con lock."""
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]


def test_el_timer_corre_cada_hora_y_con_lock():
    fuente = (RAIZ / "function_app.py").read_text(encoding="utf-8")
    assert 'schedule="0 0 * * * *"' in fuente
    assert '_con_lock("anura.importar", main)' in fuente


def test_el_timer_de_voz_corre_cada_30_min_y_con_lock():
    fuente = (Path(__file__).resolve().parents[1] / "function_app.py").read_text(encoding="utf-8")
    assert 'schedule="0 */30 * * * *"' in fuente
    assert '_con_lock("anura.voz"' in fuente
    assert "main(aplicar=True, limite=25)" in fuente

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import atualizar  # noqa: E402


def test_ultimos_anos_sao_relidos_aos_domingos(monkeypatch):
    monkeypatch.setattr(atualizar, "anos_feitos", lambda: list(range(2000, 2040)))
    monkeypatch.setattr(atualizar, "versao_do_ano", lambda a: 10**9)
    assert atualizar.fila(date(2026, 12, 27)) == [2026, 2025, 2024, 2023]   # domingo
    assert atualizar.fila(date(2026, 12, 25)) == [2026]
    assert atualizar.fila(date(2026, 2, 3)) == [2026, 2025]

"""Prueba sin red ni IA: RSS locales y una IA simulada."""
import json, sys, time, tempfile
from datetime import datetime, timedelta
from email.utils import formatdate
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import actualizar as A


def rss(dir_, nombre, items):
    cuerpo = "".join(
        f"<item><title>{t}</title><link>https://ejemplo.test/{nombre}/{i}</link>"
        f"<description>&lt;p&gt;{t} resumen&lt;/p&gt;</description><pubDate>{formatdate(time.time()-600)}</pubDate></item>"
        for i, t in enumerate(items))
    p = Path(dir_) / f"{nombre}.xml"
    p.write_text(f"<?xml version='1.0'?><rss version='2.0'><channel><title>{nombre}</title>{cuerpo}</channel></rss>")
    return str(p)


def test_todo():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        medios = [
            {"id": "izq", "n": "Diario Izq", "pos": 2.5, "rss": [rss(d, "izq", ["Debate de presupuestos", "Bulo viral"])]},
            {"id": "der", "n": "Diario Der", "pos": 7.5, "rss": [rss(d, "der", ["Presupuestos en el aire", "Liga"])]},
            {"id": "age", "n": "Agencia", "pos": None, "rss": [rss(d, "age", ["Congreso presupuestos"]), str(d / "no-existe.xml")]},
        ]
        (d / "config").mkdir(); (d / "data").mkdir()
        (d / "config" / "medios.json").write_text(json.dumps({"medios": medios}))
        A.CONFIG, A.SALIDA, A.ESTADO = d / "config/medios.json", d / "data/noticias.json", d / "data/estado.json"

        llamadas = []
        def ia_falsa(noticias, medios_):
            llamadas.append(len(noticias))
            ids = [n["id"] for n in noticias if "resupuesto" in n["titulo"]]
            return {"historias": [
                {"titulo": "El Congreso debate los Presupuestos", "categoria": "Política", "entradilla": "x.",
                 "esencial": ["a", "b", "c"], "enfoque_izquierda": "i", "enfoque_derecha": "d",
                 "coincidencias": "c", "minutos": 2, "noticias": ids + ["inventado"]},
                {"titulo": "Solo un medio", "categoria": "Deportes", "entradilla": "y", "esencial": [],
                 "enfoque_izquierda": "", "enfoque_derecha": "", "coincidencias": "", "minutos": 1,
                 "noticias": [noticias[0]["id"]]},
            ], "_uso": {"entrada": 1, "salida": 1}}
        A.pedir_a_la_ia = ia_falsa
        import os; os.environ.setdefault("ANTHROPIC_API_KEY", "prueba")

        # de noche no se llama; se fija la hora para que la prueba no dependa de cuándo se ejecute
        dia = datetime.now(A.ZONA).replace(minute=0, second=5, microsecond=0)
        ahora = [0.0]
        A.time = type("Reloj", (), {"time": staticmethod(lambda: ahora[0])})
        ahora[0] = dia.replace(hour=3).timestamp()
        assert A.main() == 0 and not llamadas and not A.ESTADO.exists()
        ahora[0] = dia.replace(hour=12).timestamp()
        A.VENTANA_HORAS = 48
        assert A.main() == 0
        out = json.loads(A.SALIDA.read_text())
        assert len(out["historias"]) == 1, out
        h = out["historias"][0]
        assert h["o"] == ["izq", "der", "age"], h["o"]
        assert all(u.startswith("https://ejemplo.test/") for u in h["links"].values())
        est = json.loads(A.ESTADO.read_text())
        assert len(est["feeds_fallidos"]) == 1
        # misma hora: no se repite, aunque haya novedades de sobra
        A.MIN_NUEVAS = 0
        ahora[0] += 1800
        assert A.main() == 0 and len(llamadas) == 1
        # hora siguiente sin novedades: no llama a la IA
        A.MIN_NUEVAS = 10
        ahora[0] += 1800
        assert A.main() == 0 and len(llamadas) == 1
        # dos horas después refresca; si la IA falla, el intento queda apuntado y no se repite esa hora
        def ia_rota(*_):
            llamadas.append(0)
            raise RuntimeError("sin saldo")
        A.pedir_a_la_ia = ia_rota
        ahora[0] += 3600
        assert A.main() == 1 and len(llamadas) == 2
        ahora[0] += 60
        assert A.main() == 0 and len(llamadas) == 2
        ahora[0] += 3600
        assert A.main() == 1 and len(llamadas) == 3
        print("OK", h["t"], h["o"])


def test_horario():
    """17 llamadas al día, de 7:00 a 23:00 en Madrid, también en los cambios de hora."""
    for dia in [(2026, 12, 28), (2027, 3, 28), (2027, 10, 31), (2027, 7, 1)]:
        t = datetime(*dia, tzinfo=A.ZONA)
        fin = datetime(*dia, tzinfo=A.ZONA) + timedelta(days=1)
        seg, ultimo, horas = int(t.timestamp()), 0, []
        while seg < fin.timestamp():
            if A.motivo_para_no_llamar(seg, ultimo) is None:
                ultimo = seg
                horas.append(datetime.fromtimestamp(seg, A.ZONA).strftime("%H:%M"))
            seg += 300
        assert horas == [f"{h:02d}:00" for h in range(7, 24)], (dia, horas)
    a_las = lambda h, m: int(datetime(2026, 12, 28, h, m, tzinfo=A.ZONA).timestamp())
    assert A.motivo_para_no_llamar(a_las(23, 14), 0) is None
    assert A.motivo_para_no_llamar(a_las(23, 15), 0)
    assert A.motivo_para_no_llamar(a_las(6, 59), 0)
    print("OK horario")


if __name__ == "__main__":
    test_horario()
    test_todo()

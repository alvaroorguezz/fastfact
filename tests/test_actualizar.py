"""Prueba sin red ni IA: RSS locales y una IA simulada."""
import json, sys, time, tempfile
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

        assert A.main() == 0
        out = json.loads(A.SALIDA.read_text())
        assert len(out["historias"]) == 1, out
        h = out["historias"][0]
        assert h["o"] == ["izq", "der", "age"], h["o"]
        assert all(u.startswith("https://ejemplo.test/") for u in h["links"].values())
        est = json.loads(A.ESTADO.read_text())
        assert len(est["feeds_fallidos"]) == 1
        # segunda ejecución sin novedades: no llama a la IA
        assert A.main() == 0 and len(llamadas) == 1
        print("OK", h["t"], h["o"])


if __name__ == "__main__":
    test_todo()

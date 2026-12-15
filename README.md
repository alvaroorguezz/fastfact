# FastFact

Las noticias más relevantes del día, de 14 periódicos españoles y 2 agencias, agrupadas por categorías y explicando la línea editorial de cada medio. Se actualiza sola cada 15 minutos.

## Cómo funciona

1. **GitHub Actions** ejecuta `scripts/actualizar.py` cada 15 minutos (`.github/workflows/actualizar.yml`).
2. El programa lee los **RSS públicos** de los medios de `config/medios.json` (titular, entradilla y enlace de las últimas 18 horas).
3. Si hay al menos 5 noticias nuevas (o han pasado 2 horas), **Claude** agrupa los titulares que hablan del mismo hecho, elige los 12 más relevantes y escribe un resumen neutral: lo esencial, el enfoque de cada lado y en qué coinciden.
4. El resultado se guarda en `data/noticias.json` y la app (`app/index.html`) lo lee. Cada noticia enlaza a los artículos originales.

`data/estado.json` guarda la última ejecución, cuántas noticias se leyeron y qué RSS fallaron.

## Puesta en marcha

1. **Clave de la IA.** Crea una clave en <https://console.anthropic.com> (*API Keys*). En el repositorio: *Settings → Secrets and variables → Actions → New repository secret*, nombre `ANTHROPIC_API_KEY`. No la pegues en ningún otro sitio.
2. **Publicar la app.** *Settings → Pages → Deploy from a branch → main / (root)*. La app queda en `https://<usuario>.github.io/<repositorio>/app/`.
3. **Primera actualización.** *Actions → Actualizar noticias → Run workflow* (marca "forzar"). A partir de ahí se ejecuta sola.

## Ajustes opcionales

En *Settings → Secrets and variables → Actions → Variables*:

| Variable | Para qué | Por defecto |
|---|---|---|
| `FASTFACT_MODELO` | Modelo de Claude que resume (`claude-sonnet-5-5` o `claude-opus-5-5` para más calidad) | `claude-haiku-5-5` |
| `FASTFACT_ESFUERZO` | `low`, `medium` o `high` | `medium` |
| `FASTFACT_MIN_NUEVAS` | Noticias nuevas necesarias para volver a llamar a la IA | `5` |

## Coste aproximado de la IA

Cada llamada envía unos 15.000 tokens de titulares y recibe unos 6.000 de resúmenes. Con noticias nuevas casi cada 15 minutos son unas 70 llamadas al día. Estimación orientativa con los precios de diciembre de 2026 (compruébalos en la web de Anthropic):

| Modelo | Por llamada | Al mes, aprox. |
|---|---|---|
| `claude-opus-5-5` | ~0,20 $ | ~400 $ |
| `claude-sonnet-5-5` | ~0,10 $ | ~200 $ |
| `claude-haiku-5-5` (por defecto) | ~0,005 $ | ~10 $ |

Para gastar menos: sube `FASTFACT_MIN_NUEVAS`, o cambia el modelo.

## Medios

Están en `config/medios.json`: nombre, posición aproximada (0 izquierda, 10 derecha, según la percepción de la audiencia en el Reuters Institute Digital News Report), ficha y direcciones RSS. Para añadir uno, añade una entrada con su `rss`. Si un RSS deja de funcionar aparece en `data/estado.json` → `feeds_fallidos`.

## Aviso legal

La app muestra solo un titular y un resumen propios, y enlaza al original. Antes de abrirla al público, consultad con un abogado de propiedad intelectual: en España los editores de prensa tienen derechos sobre el uso en línea de sus publicaciones (Real Decreto-ley 24/2021).

## Pruebas

```
pip install -r requirements.txt
python tests/test_actualizar.py
```

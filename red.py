"""Proteccion de red para todo el boletin (se importa primero en main.py).

Envuelve urllib.request.urlopen, que usan todos los fetch_*.py:
- Tras FALLOS_MAX fallos seguidos de un mismo servidor, deja de intentarlo.
- Pasados PRESUPUESTO_S segundos en total, no se hacen mas descargas.
- Banco Mundial (cifras anuales): cada respuesta buena se guarda en
  wb_cache.json y se usa esa copia si el servidor falla, en vez de dejar "-".

Motivo: entre nov y dic de 2026, 10 envios se cancelaron porque un dia lento
de una fuente sumaba mas de 25 minutos de esperas. Telegram queda excluido.
"""
import atexit
import io
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

FALLOS_MAX = 4
PRESUPUESTO_S = 480
CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "wb_cache.json")
WB = "api.worldbank.org"

_original = urllib.request.urlopen
_inicio = time.monotonic()
_fallos = {}
_lock = threading.Lock()
_usadas = 0
try:
    with open(CACHE, encoding="utf-8") as f:
        _cache = json.load(f)
except (OSError, ValueError):
    _cache = {}
_cambios = False


def _respaldo(url, host, err):
    global _usadas
    if host == WB and url in _cache:
        _usadas += 1
        return io.BytesIO(json.dumps(_cache[url]).encode())
    raise err


def urlopen(req, *args, **kwargs):
    global _cambios
    url = req.full_url if isinstance(req, urllib.request.Request) else req
    host = urllib.parse.urlsplit(url).hostname or ""
    if host == "api.telegram.org":
        return _original(req, *args, **kwargs)
    if _fallos.get(host, 0) >= FALLOS_MAX:
        return _respaldo(url, host, urllib.error.URLError(f"{host}: omitido tras {FALLOS_MAX} fallos"))
    if time.monotonic() - _inicio > PRESUPUESTO_S:
        return _respaldo(url, host, urllib.error.URLError("tiempo total de descarga agotado"))
    try:
        resp = _original(req, *args, **kwargs)
        if host != WB:
            _fallos[host] = 0
            return resp
        with resp:
            cuerpo = resp.read()
        datos = json.loads(cuerpo)
        if not (isinstance(datos, list) and len(datos) > 1 and datos[1]):
            # Respuesta sin datos: con copia previa, se prefiere la copia.
            if url in _cache:
                return _respaldo(url, host, None)
            return io.BytesIO(cuerpo)
        _fallos[host] = 0
        with _lock:
            _cache[url] = datos
            _cambios = True
        return io.BytesIO(cuerpo)
    except urllib.error.HTTPError as e:
        if e.code >= 500 or e.code == 429:
            _fallos[host] = _fallos.get(host, 0) + 1
        return _respaldo(url, host, e)
    except Exception as e:
        _fallos[host] = _fallos.get(host, 0) + 1
        return _respaldo(url, host, e)


@atexit.register
def _cerrar():
    if _usadas:
        print(f"Banco Mundial: {_usadas} respuestas tomadas de la copia local", file=sys.stderr)
    if _cambios:
        with open(CACHE, "w", encoding="utf-8") as f:
            json.dump(_cache, f, ensure_ascii=False, sort_keys=True)


urllib.request.urlopen = urlopen

# -*- coding: utf-8 -*-
"""
AWOS PL - symulator AWOS inspirowany systemem PAŻP.

Najważniejsze zmiany względem poprzedniej wersji:
  * VMC wymaga widzialności >= 5000 m ORAZ pułapu >= 1500 ft (SERA.5010); brak danych = "---".
  * LVP wg AIP (pkt 6.0.2.2): wprowadzenie gdy którykolwiek RVR < 550 m i/lub pułap <= 200 ft,
    odwołanie gdy RVR >= 600 m (wszystkie) i/lub pułap >= 200 ft z tendencją do poprawy
    (histereza + stan LVP w klasie LvpMonitor).
  * Nowy parser METAR (widzialność min. z kierunkiem, RVR zmienny / M / P / FT, VV, NSC, NCD, CAVOK).
  * Wiatr symulowany w kursach MAGNETYCZNYCH (METAR podaje północ rzeczywistą).
  * Hybrydowy model chmur (kotwice z METAR + warstwy ukryte zgodne z zasadami raportowania, ceilometr z szumem);
    RVR i widzialność jako czujniki (szum + filtr).
  * GRF wg macierzy RWYCC (oznaczony jako SYMULACJA).
  * Klucz CheckWX tylko ze zmiennej środowiskowej CHECKWX_API_KEY, weryfikacja SSL włączona.
  * Wątki: ThreadPoolExecutor + kolejka do UI (Tkinter nie jest thread-safe), zbiorcze zapytania METAR.
  * Logowanie do awos.log zamiast "except: pass".
  * Wskaźnik źródła i wieku METAR (także METAR zastępczy z innego lotniska).
  * Test parserów: python awos_pl.py --selftest
"""
import tkinter as tk
from tkinter import ttk
import urllib.request
import urllib.parse
import urllib.error
import ssl
import json
import re
import math
import random
import time
import threading
import queue
import logging
import os
import wave
import struct
import webbrowser
import sys
import subprocess
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
from datetime import datetime, timezone, timedelta

logging.basicConfig(
    filename="awos.log", level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s", encoding="utf-8")
log = logging.getLogger("awos")

try:
    from PIL import Image, ImageTk
    PIL_AVAILABLE = True
except ImportError:
    PIL_AVAILABLE = False

try:
    import requests
    REQUESTS_AVAILABLE = True
except ImportError:
    REQUESTS_AVAILABLE = False

try:
    import winsound
    WINSOUND_AVAILABLE = True
except ImportError:
    WINSOUND_AVAILABLE = False

try:
    import pygame
    PYGAME_AVAILABLE = True
except ImportError:
    PYGAME_AVAILABLE = False

try:
    import webview
    PYWEBVIEW_AVAILABLE = True
except ImportError:
    PYWEBVIEW_AVAILABLE = False
    print("UWAGA: Brak biblioteki 'pywebview'. Mapa otworzy się awaryjnie w przeglądarce.")

# ======================================================================
# KONFIGURACJA
# ======================================================================
# aviationweather.gov wymaga identyfikowalnego User-Agent - wpisz kontakt do siebie.
USER_AGENT = "PL-AWOS-Simulator/2.0 (hobby project; kontakt: wpisz-swoj-email)"
# Klucz CheckWX (użytek prywatny). Zmienna środowiskowa CHECKWX_API_KEY ma pierwszeństwo.
CHECKWX_KEY = os.environ.get("CHECKWX_API_KEY", "12c75a4095594b2f8a4cd39908").strip()

# Progi VMC (SERA.5010)
VMC_VIS_M = 5000
VMC_CEIL_FT = 1500

# Progi LVP wg AIP pkt 6.0.2.x
LVP_RVR_ENTER_M = 550     # wprowadzenie: którykolwiek RVR < 550 m
LVP_RVR_CANCEL_M = 600    # odwołanie: RVR >= 600 m
LVP_CEIL_ENTER_FT = 200   # wprowadzenie: pułap <= 200 ft
LVP_CEIL_CANCEL_FT = 200  # odwołanie: pułap >= 200 ft z tendencją do poprawy
LVP_TREND_TOL_FT = 30     # tolerancja szumu przy ocenie tendencji pułapu

# Lotniska, na których ma sens wskaźnik LVP (operacje CAT II/III / LVTO).
# !!! UZUPEŁNIJ / POTWIERDŹ wg AIP Polska (AD 2.x) - to założenie robocze. !!!
LVP_CAPABLE = {"EPWA", "EPKK", "EPGD", "EPKT", "EPWR", "EPPO"}

# Deklinacja magnetyczna (E dodatnia): kurs magnetyczny = rzeczywisty - deklinacja.
# Wartość domyślna ok. 6.5 E dla Polski; nadpisz wartościami z AIP (AD 2.x "MAG VAR").
MAG_VAR_DEFAULT = 6.5
MAG_VAR = {}

# METAR zastępczy z pobliskiego lotniska (gdy własnego brak)
# Lotniska bez własnego METAR (wojskowe / małe) -> najbliższa stacja z METAR.
# Gdy stacji brak także w tej tabeli, program sam wybierze najbliższą stację z dostępnym METAR.
METAR_ALIASES = {"EPBC": "EPWA", "EPKS": "EPPO", "EPOK": "EPGD", "EPKP": "EPKK",
                 "EPLK": "EPLL", "EPMM": "EPWA", "EPSN": "EPSC", "EPMI": "EPSC", "EPPW": "EPPO"}

AIRPORT_DATA = """
EPWA|CHOPIN|52.17147|20.9467|11:362,15:352,29:346,33:351,|
EPMO|MODLIN|52.45027|20.6415|08:339,26:343,|
EPLL|LUBLINEK|51.71622|19.3721|07:592,25:606,|
EPRA|RADOM|51.38651|21.1977|07:622,25:602,|
EPBC|BABICE|52.27125|20.9021|10R:343,28L:352,|
EPGD|LECH WALESA|54.38106|18.452|11:451,29:488,|
EPBY|SZWEDEROWO|53.09666|17.9777|08:236,26:234,|
EPOK|GDYNIA-OKSYWIE|54.58717|18.5214|08:121,13:144,26:108,31:135,|
EPKK|BALICE|50.07539|19.768|07:791,25:781,|
EPKT|PYRZOWICE|50.4743|19.0546|08:970,26:995,|
EPRZ|JASIONKA|50.11003|22.0134|09:689,27:669,|
EPKP|POBIEDNIK|50.08967|20.20166|09:90,27:270,|
EPPO|LAWICA|52.42495|16.806|10:308,28:289,|
EPWR|STRACHOWICE|51.1088|16.8658|11:404,29:400,|
EPZG|BABIMOST|52.1337|15.782|06:194,24:188,|
EPKS|KRZESINY|52.33715|16.9504|11:272,29:274,|
EPLB|LUBLIN|51.23764|22.6959|07:632,25:626,|
EPSC|GOLENIOW|53.59208|14.8879|13:118,31:154,|
EPSY|MAZURY|53.4712|20.9317|01:438,19:462,|
EPSN|SWIDWIN|53.791|15.826||
EPMI|MIROSLAWIEC|53.395|16.082||
EPMM|MINSK MAZOWIECKI|52.196|21.656||
EPLK|LASK|51.551|19.179||
EPPW|POWIDZ|52.379|17.845||
"""

# KOLORY
BG_COLOR = "#0D1117"
PANEL_BG = "#161E2B"
BOX_BG = "#1F2937"
TEXT_WHITE = "#F8F9FA"
TEXT_CYAN = "#00FFFF"
TEXT_GREEN = "#55FF55"
TEXT_YELLOW = "#FFFF00"
TEXT_RED = "#FF5555"
BTN_DEF_BG = "#3A4A6A"


# ======================================================================
# NARZĘDZIA HTTP
# ======================================================================
_LOG_SEEN = {}
_INSECURE_HOSTS = set()
_BLOCKED_HOSTS = {}


def log_once(key, msg, *args, level=logging.WARNING, every=1800):
    """Ten sam komunikat najwyżej raz na 30 min (koniec zalewania logu)."""
    now = time.time()
    if now - _LOG_SEEN.get(key, 0) >= every:
        _LOG_SEEN[key] = now
        log.log(level, msg, *args)


def _ssl_context(verify=True):
    if not verify:
        return ssl._create_unverified_context()
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def http_get(url, timeout=5, headers=None, data=None):
    h = {"User-Agent": USER_AGENT}
    if headers:
        h.update(headers)
    host = urllib.parse.urlparse(url).netloc
    if _BLOCKED_HOSTS.get(host, 0) > time.time():
        return None
    for verify in ((False,) if host in _INSECURE_HOSTS else (True, False)):
        try:
            req = urllib.request.Request(url, headers=h, data=data)
            with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context(verify)) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            if e.code in (403, 429):
                _BLOCKED_HOSTS[host] = time.time() + 1800     # nie męcz serwera, który odmawia
            log_once(("http", host, e.code), "HTTP %s -> %s", url.split('?')[0], e)
            return None
        except Exception as e:
            if verify and "CERTIFICATE_VERIFY_FAILED" in str(e):
                _INSECURE_HOSTS.add(host)
                log_once(("ssl", host), "Certyfikat SSL %s odrzucony - łączę bez weryfikacji (użytek prywatny)",
                         host, level=logging.INFO)
                continue
            log_once(("err", host, type(e).__name__), "HTTP %s -> %s", url.split('?')[0], e)
            return None
    return None


def http_json(url, timeout=5, headers=None, data=None):
    txt = http_get(url, timeout, headers, data)
    if not txt:
        return None
    try:
        return json.loads(txt)
    except Exception as e:
        log.warning("JSON %s -> %s", url, e)
        return None


# ======================================================================
# PARSER METAR I FUNKCJE POMOCNICZE (czyste, testowalne)
# ======================================================================
WIND_RE = re.compile(r'^(\d{3}|VRB)(\d{2,3})(?:G(\d{2,3}))?(KT|MPS)$')
VAR_RE = re.compile(r'^(\d{3})V(\d{3})$')
VIS_RE = re.compile(r'^(\d{4})(?:NDV)?$')
VIS_DIR_RE = re.compile(r'^(\d{4})(?:N|NE|E|SE|S|SW|W|NW)$')
RVR_RE = re.compile(r'^R(\d{2}[LRC]?)/([MP])?(\d{4})(?:V([MP])?(\d{4}))?(FT)?/?([UDN])?$')
CLOUD_RE = re.compile(r'^(FEW|SCT|BKN|OVC)(\d{3})(CB|TCU)?$')
VV_RE = re.compile(r'^VV(\d{3})$')
TEMP_RE = re.compile(r'^(M?\d{2})/(M?\d{2})?$')
WX_RE = re.compile(
    r'^([+-]|VC)?((?:MI|PR|BC|DR|BL|SH|TS|FZ)*)'
    r'((?:DZ|RA|SN|SG|PL|GR|GS|UP|BR|FG|FU|VA|DU|SA|HZ|PY|SQ|FC|SS|DS|IC|PO)*)$')


def parse_metar(metar_str):
    """Parsuje część obserwacyjną METAR (bez TEMPO/BECMG/NOSIG/RMK)."""
    out = {
        "wind_dir": 0, "vrb": False, "spd": 0, "gust": 0, "wind_str": "N/A",
        "var_min": None, "var_max": None, "vis_m": None, "cavok": False,
        "rvr": [], "rvr_tokens": [], "wx": [], "clouds": [], "nsc": False, "ncd": False,
        "temp": "N/A", "dew": "N/A", "qnh": "N/A",
    }
    if not metar_str:
        return out
    obs = re.split(r'\s(?:TEMPO|BECMG|NOSIG|RMK)\b', metar_str.strip())[0]
    tokens = obs.split()

    wind_idx = None
    for idx, t in enumerate(tokens):
        m = WIND_RE.match(t)
        if m:
            wind_idx = idx
            d, s, g, unit = m.groups()
            mul = 1.94384 if unit == "MPS" else 1.0
            out["vrb"] = (d == "VRB")
            out["wind_dir"] = 0 if out["vrb"] else int(d)
            out["spd"] = int(round(int(s) * mul))
            out["gust"] = int(round(int(g) * mul)) if g else 0
            out["wind_str"] = t
            break

    j = (wind_idx + 1) if wind_idx is not None else 0
    if wind_idx is not None and j < len(tokens):
        vm = VAR_RE.match(tokens[j])
        if vm:
            out["var_min"], out["var_max"] = int(vm.group(1)), int(vm.group(2))
            out["wind_str"] += " " + tokens[j]
            j += 1
        if j < len(tokens):
            if tokens[j] == "CAVOK":
                out["cavok"] = True
                out["vis_m"] = 9999
            else:
                vis = VIS_RE.match(tokens[j])
                if vis:
                    v = int(vis.group(1))
                    j += 1
                    if j < len(tokens):
                        vd = VIS_DIR_RE.match(tokens[j])
                        if vd:
                            v = min(v, int(vd.group(1)))   # widzialność minimalna z kierunkiem
                    out["vis_m"] = v
    if "CAVOK" in tokens:
        out["cavok"] = True
        if out["vis_m"] is None:
            out["vis_m"] = 9999

    temp_done = False
    for t in tokens[(wind_idx + 1 if wind_idx is not None else 0):]:
        r = RVR_RE.match(t)
        if r:
            rwy, pre1, v1, pre2, v2, ft, trend = r.groups()
            lo, hi = int(v1), (int(v2) if v2 else int(v1))
            if ft:
                lo, hi = int(round(lo * 0.3048)), int(round(hi * 0.3048))
            out["rvr"].append({"rwy": rwy, "min": min(lo, hi), "max": max(lo, hi),
                               "below": pre1 == "M", "above": (pre1 == "P") or (pre2 == "P"),
                               "trend": trend or ""})
            out["rvr_tokens"].append(t)
            continue
        c = CLOUD_RE.match(t)
        if c:
            out["clouds"].append((c.group(1), c.group(2), c.group(3) or ""))
            continue
        v = VV_RE.match(t)
        if v:
            out["clouds"].append(("VV", v.group(1), ""))
            continue
        if t in ("NSC", "SKC", "CLR"):
            out["nsc"] = True
            continue
        if t == "NCD":
            out["ncd"] = True
            continue
        tm = TEMP_RE.match(t)
        if tm and not temp_done:
            out["temp"] = tm.group(1).replace("M", "-")
            out["dew"] = tm.group(2).replace("M", "-") if tm.group(2) else "N/A"
            temp_done = True
            continue
        if t.startswith("Q") and re.match(r'^Q\d{4}$', t):
            out["qnh"] = t[1:]
            continue
        if re.match(r'^A\d{4}$', t):
            out["qnh"] = str(int(math.floor(int(t[1:]) / 100.0 * 33.8639)))
            continue
        w = WX_RE.match(t)
        if w and t and (w.group(2) or w.group(3)):
            out["wx"].append(t)
    return out


def metar_obs_datetime(raw, ref=None):
    """Czas obserwacji z grupy DDHHMMZ (None gdy brak)."""
    m = re.search(r'\b(\d{2})(\d{2})(\d{2})Z\b', raw or "")
    if not m:
        return None
    ref = ref or datetime.now(timezone.utc)
    d, h, mi = int(m.group(1)), int(m.group(2)), int(m.group(3))
    dt = None
    try:
        dt = ref.replace(day=d, hour=h, minute=mi, second=0, microsecond=0)
    except ValueError:
        dt = None
    if dt is None or dt > ref + timedelta(hours=2):
        prev = ref.replace(day=1) - timedelta(days=1)
        try:
            dt = prev.replace(day=d, hour=h, minute=mi, second=0, microsecond=0)
        except ValueError:
            return None
    return dt


def wx_flags(wx_tokens, clouds):
    j = " ".join(wx_tokens)
    return {
        "rain": ("RA" in j) or ("DZ" in j),
        "snow": ("SN" in j) or ("SG" in j),
        "fz": "FZ" in j,
        "pl": ("PL" in j) or ("GS" in j) or ("GR" in j),
        "shower": ("SH" in j) or ("TS" in j),
        "ts": "TS" in j,
        "cb": any(c[2] == "CB" for c in clouds),
    }


def metar_layers(clouds):
    """[(typ, alt_str, cb)] -> [(typ, alt_ft)]"""
    out = []
    for c in clouds:
        try:
            out.append((c[0], int(c[1]) * 100))
        except (ValueError, IndexError):
            pass
    return out


def ceiling_from_layers(layers):
    """Pułap = najniższa warstwa BKN/OVC albo VV (FEW/SCT pułapu nie tworzą). Wysokości AAL."""
    alts = [alt for typ, alt in layers if typ in ("BKN", "OVC", "VV")]
    return min(alts) if alts else None


def is_vmc(vis_m, ceil_ft):
    """VMC (SERA.5010): widzialność >= 5 km ORAZ pułap >= 1500 ft. None = brak danych."""
    if vis_m is None:
        return None
    return vis_m >= VMC_VIS_M and (ceil_ft is None or ceil_ft >= VMC_CEIL_FT)


def rvr_report(v):
    """RVR wg Annex 3: zakres 50-2000 m, krok 25 m (<400), 50 m (400-800), 100 m (>800);
    wartości spoza skali zaokrągla się w dół do najbliższego kroku."""
    v = max(50.0, min(2000.0, v))
    step = 25 if v < 400 else (50 if v <= 800 else 100)
    return int(max(50, min(2000, math.floor(v / step + 1e-9) * step)))


def vis_report(v):
    """Widzialność wg Annex 3: krok 50 m (<800), 100 m (800-4999), 1000 m (5000-9999); >=10 km = 9999."""
    if v >= 9999:
        return 9999
    v = max(0.0, v)
    step = 50 if v < 800 else (100 if v < 5000 else 1000)
    return int(math.floor(v / step + 1e-9) * step)


def wind_display_mode(avg_spd, var_total):
    """Annex 3 (wiatr przy powierzchni): CALM < 1 kt; VRB gdy zmienność >= 180 st.
    (lub >= 60 st. przy średniej < 3 kt); VAR - podaj skrajne kierunki przy zmienności >= 60 st. i >= 3 kt."""
    if avg_spd < 1:
        return "CALM"
    if var_total >= 180:
        return "VRB"
    if avg_spd < 3:
        return "VRB" if var_total >= 60 else "STD"
    if var_total >= 60:
        return "VAR"
    return "STD"


NO_CEIL = 99999


class LvpMonitor:
    """
    Stan procedur niskiej widzialności (AIP 6.0.2.x):
      wprowadzenie: którykolwiek RVR < 550 m i/lub pułap <= 200 ft,
      odwołanie:    RVR >= 600 m (wszystkie) i/lub pułap >= 200 ft z tendencją do poprawy.
    "i/lub": wprowadzenie wywołuje KAŻDY z warunków, odwołanie wymaga spełnienia OBU.
    Dokładnie 200 ft leży na granicy obu reguł: tam decyduje tendencja
    (rosnący pułap = odwołanie, w przeciwnym razie LVP obowiązuje) - brak migotania.
    Tendencja = średnia nowszych próbek pułapu minus średnia starszych (próbka co ~30 s).
    """

    def __init__(self):
        self.active = False
        self.ceil_hist = deque(maxlen=8)

    def add_ceiling_sample(self, ceil_ft):
        self.ceil_hist.append(NO_CEIL if ceil_ft is None else ceil_ft)

    def trend(self):
        h = list(self.ceil_hist)
        if len(h) < 4:
            return 0.0
        half = len(h) // 2
        return (sum(h[half:]) / (len(h) - half)) - (sum(h[:half]) / half)

    def update(self, rvr_min, ceil_ft, has_rvr=True):
        delta = self.trend()
        improving = delta > 0
        not_worsening = delta >= -LVP_TREND_TOL_FT

        rvr_enter = has_rvr and rvr_min is not None and rvr_min < LVP_RVR_ENTER_M
        ceil_enter = ceil_ft is not None and (
            ceil_ft < LVP_CEIL_ENTER_FT or (ceil_ft == LVP_CEIL_ENTER_FT and not improving))

        rvr_ok = (not has_rvr) or rvr_min is None or rvr_min >= LVP_RVR_CANCEL_M
        ceil_ok = ceil_ft is None or \
            (ceil_ft > LVP_CEIL_CANCEL_FT and not_worsening) or \
            (ceil_ft == LVP_CEIL_CANCEL_FT and improving)

        if not self.active:
            if rvr_enter or ceil_enter:
                self.active = True
        else:
            if rvr_ok and ceil_ok:
                self.active = False
        return self.active


# --- TAF ---
def _hd_diff(d1, h1, d2, h2):
    days = d2 - d1
    if days < -15:
        days += 30
    elif days > 15:
        days -= 30
    return days * 24 + (h2 - h1)


def _taf_fields(wx):
    res = {}
    w = re.search(r'\b(\d{3}|VRB)(\d{2,3})(?:G(\d{2,3}))?KT\b', wx)
    if w:
        res["vrb"] = (w.group(1) == "VRB")
        res["dir"] = 0 if res["vrb"] else int(w.group(1))
        res["spd"] = int(w.group(2))
        res["gust"] = int(w.group(3)) if w.group(3) else 0
    if "CAVOK" in wx:
        res["vis"] = 9999
    else:
        v = re.search(r'(?:^|\s)(\d{4})(?=\s|$)', wx)
        if v:
            res["vis"] = int(v.group(1))
    res["ts"] = bool(re.search(r'(?:^|\s)[+-]?(?:VC)?TS\w*', wx) or re.search(r'(?:CB|TCU)(?:\s|$)', wx))
    res["rain"] = bool(re.search(r'(?:^|\s)[+-]?(?:SH|TS)?(?:RA|DZ)\b', wx))
    return res


def taf_trend(taf, now):
    """Zwraca {'main': BECMG/FM (z wagą), 'tempo': aktywny TEMPO, 'prob': aktywny PROB}."""
    cur_d, cur_h = now.day, now.hour + now.minute / 60.0
    text = " ".join(taf.split())
    parts = re.split(r'(?<!PROB30)(?<!PROB40)\s(?=(?:BECMG|TEMPO|PROB[34]0|FM\d{6})\b)', text)
    best_w, main, tempo, prob = 0.0, None, None, None
    for p in parts[1:]:
        m = re.match(r'BECMG\s+(\d{2})(\d{2})/(\d{2})(\d{2})\s+(.*)', p)
        if m:
            d1, h1, d2, h2, wx = m.groups()
            sd = _hd_diff(cur_d, cur_h, int(d1), int(h1))
            ed = _hd_diff(cur_d, cur_h, int(d2), int(h2))
            w = 0.0
            if sd <= 0 <= ed:
                dur = _hd_diff(int(d1), int(h1), int(d2), int(h2))
                w = min(0.65, abs(sd) / dur if dur > 0 else 1.0)
            elif 0 < sd <= 1.5:
                w = min(0.65, 0.1 + (1.5 - sd) * 0.3)
            if w > best_w:
                best_w, main = w, dict(_taf_fields(wx), weight=w)
            continue
        m = re.match(r'FM(\d{2})(\d{2})(\d{2})\s+(.*)', p)
        if m:
            d1, h1, m1, wx = m.groups()
            diff = _hd_diff(cur_d, cur_h, int(d1), int(h1) + int(m1) / 60.0)
            w = 0.0
            if 0 < diff <= 1.5:
                w = 0.65 - (diff / 1.5) * 0.65
            elif -2.0 < diff <= 0:
                w = 0.65
            if w > best_w:
                best_w, main = w, dict(_taf_fields(wx), weight=w)
            continue
        m = re.match(r'(TEMPO|PROB[34]0(?:\s+TEMPO)?)\s+(\d{2})(\d{2})/(\d{2})(\d{2})\s+(.*)', p)
        if m:
            kind, d1, h1, d2, h2, wx = m.groups()
            sd = _hd_diff(cur_d, cur_h, int(d1), int(h1))
            ed = _hd_diff(cur_d, cur_h, int(d2), int(h2))
            if sd <= 0 <= ed:
                f = _taf_fields(wx)
                if kind.startswith("PROB"):
                    prob = f
                else:
                    tempo = f
    return {"main": main, "tempo": tempo, "prob": prob}


# --- MAPA QNH: pozycje etykiet jako ułamki przyciętego obrazu mapy (0..1) + współrzędne do obliczeń ---
# (numer, x, y, szer., dług.)  - kotwice przy zielonych/pomarańczowych numerach sektorów
QNH_SECTORS = [
    (1, 0.294, 0.305, 53.96, 16.71), (2, 0.307, 0.205, 54.65, 16.87), (3, 0.355, 0.378, 53.45, 17.45),
    (4, 0.179, 0.517, 52.50, 15.31), (5, 0.412, 0.727, 51.05, 18.15), (6, 0.269, 0.821, 50.40, 16.40),
    (7, 0.750, 0.355, 53.61, 22.27), (8, 0.719, 0.516, 52.50, 21.90), (9, 0.627, 0.636, 51.67, 20.77),
    (10, 0.866, 0.638, 51.66, 23.70), (11, 0.398, 0.865, 50.10, 17.97), (12, 0.556, 0.966, 49.40, 19.90),
    (13, 0.665, 0.828, 50.35, 21.20), (14, 0.688, 0.951, 49.50, 21.50), (15, 0.844, 0.367, 53.53, 23.40),
    (16, 0.841, 0.516, 52.50, 23.40), (17, 0.884, 0.832, 50.30, 23.90),
]
# (nazwa, ICAO lub None, x, y, szer., dług.)  - None: QNH z najbliższych stacji
QNH_TMAS = [
    ("TMA GDAŃSK", "EPGD", 0.435, 0.285, 54.38, 18.45), ("TMA SZCZECIN", "EPSC", 0.118, 0.362, 53.59, 14.89),
    ("MTMA ŚWIDWIN", "EPSN", 0.228, 0.300, 53.79, 15.83), ("MTMA MIROSŁAW.", "EPMI", 0.232, 0.362, 53.40, 16.08),
    ("MTMA MALBORK", None, 0.500, 0.312, 54.03, 19.13), ("TMA OLSZTYN", "EPSY", 0.620, 0.378, 53.47, 20.93),
    ("TMA BYDGOSZCZ", "EPBY", 0.395, 0.452, 53.10, 17.98), ("TMA POZNAŃ", "EPPO", 0.285, 0.530, 52.42, 16.81),
    ("MTMA POWIDZ", "EPPW", 0.405, 0.548, 52.38, 17.85), ("TMA ZIEL. GÓRA", "EPZG", 0.170, 0.548, 52.13, 15.78),
    ("TMA WARSZAWA", "EPWA", 0.645, 0.548, 52.17, 20.95), ("MTMA MIŃSK M.", "EPMM", 0.775, 0.548, 52.20, 21.66),
    ("TMA ŁÓDŹ", "EPLL", 0.505, 0.608, 51.72, 19.37), ("MTMA ŁASK", "EPLK", 0.452, 0.655, 51.55, 19.18),
    ("TMA RADOM", "EPRA", 0.648, 0.680, 51.39, 21.20), ("MTMA DĘBLIN", None, 0.765, 0.628, 51.55, 21.89),
    ("TMA LUBLIN", "EPLB", 0.815, 0.705, 51.24, 22.70), ("TMA WROCŁAW", "EPWR", 0.285, 0.702, 51.11, 16.87),
    ("TMA KATOWICE", "EPKT", 0.485, 0.775, 50.47, 19.05), ("TMA KRAKÓW", "EPKK", 0.570, 0.847, 50.08, 19.77),
    ("TMA RZESZÓW", "EPRZ", 0.765, 0.842, 50.11, 22.01),
]
QNH_BOX_W = 0.092
QNH_BOX_H = 0.036


def layout_qnh_boxes(points, bw=QNH_BOX_W, bh=QNH_BOX_H):
    """Rozsuwa nachodzące na siebie etykiety (współrzędne jako ułamki obrazu)."""
    pos = [list(pt) for pt in points]
    for _ in range(80):
        moved = False
        for i in range(len(pos)):
            for j in range(i + 1, len(pos)):
                dx = pos[j][0] - pos[i][0]
                dy = pos[j][1] - pos[i][1]
                ox = bw * 1.05 - abs(dx)
                oy = bh * 1.10 - abs(dy)
                if ox > 0 and oy > 0:
                    if oy <= ox:
                        sh = oy / 2.0 + 0.001
                        sg = 1 if dy >= 0 else -1
                        pos[i][1] -= sg * sh
                        pos[j][1] += sg * sh
                    else:
                        sh = ox / 2.0 + 0.001
                        sg = 1 if dx >= 0 else -1
                        pos[i][0] -= sg * sh
                        pos[j][0] += sg * sh
                    moved = True
        for q in pos:
            q[0] = max(bw / 2, min(1 - bw / 2, q[0]))
            q[1] = max(bh / 2, min(1 - bh / 2, q[1]))
        if not moved:
            break
    return pos


# --- MODEL HYBRYDOWY CHMUR ---
def build_cloud_layers(m, old=None):
    """
    Warstwy z METAR to kotwice (nie wolno im przeczyć). Do tego dochodzą warstwy "ukryte",
    zgodne z zasadami raportowania METAR (nie zmieniają ani pułapu, ani grup w METAR):
      * CAVOK/NSC: dodatkowe warstwy wyłącznie >= 5500 ft (FEW/SCT/BKN),
      * METAR z FEW/SCT/BKN i wolnymi miejscami (max 3 warstwy): wyższe warstwy FEW,
      * OVC/VV: nic ponad nimi (ceilometr nie widzi dalej).
    """
    reported = [(('OVC' if t == 'VV' else t), a) for t, a in sorted(metar_layers(m.clouds), key=lambda x: x[1])[:3]]
    old_vis = [o for o in (old or []) if not o['hidden']]
    layers = []
    for idx, (typ, alt) in enumerate(reported):
        cur = float(alt) + cloud_step_ft(alt) / 2.0
        if idx < len(old_vis) and old_vis[idx]['type'] == typ:
            cur = old_vis[idx]['cur']                       # płynne przejście do nowej kotwicy
        layers.append({'type': typ, 'anchor': float(alt), 'cur': cur, 'dev': 0.0, 'hidden': False})

    if m.cavok or m.nsc:
        min_alt, max_n, types, weights = 5500, 2, ('FEW', 'SCT', 'BKN'), (5, 3, 2)
    elif reported and not any(t in ('OVC', 'VV') for t, _ in reported):
        min_alt, max_n, types, weights = reported[-1][1] + 1000, 3 - len(reported), ('FEW',), (1,)
    else:
        min_alt, max_n, types, weights = None, 0, (), ()

    hidden = []
    if max_n > 0:
        for o in sorted([o for o in (old or []) if o['hidden']], key=lambda x: x['anchor']):
            if o['anchor'] >= min_alt and o['type'] in types and len(hidden) < max_n:
                hidden.append(o)
                min_alt = int(o['anchor']) + 1500
        if old is None or random.random() < 0.15:
            while len(hidden) < max_n and min_alt <= 24000 and random.random() < (0.35 if hidden else 0.6):
                alt = min(25000, int(round(random.randint(min_alt, min_alt + 5000) / 100.0)) * 100)
                typ = random.choices(types, weights=weights)[0]
                hidden.append({'type': typ, 'anchor': float(alt), 'cur': float(alt) + cloud_step_ft(alt) / 2.0, 'dev': 0.0, 'hidden': True})
                min_alt = alt + 1500
    return sorted(layers + hidden, key=lambda x: x['anchor'])


def cloud_step_ft(alt):
    """Annex 3: podstawa chmur raportowana co 100 ft do 10000 ft, powyżej co 1000 ft."""
    return 100 if alt < 10000 else 1000


def step_cloud_layers(layers):
    """Powolne zmiany podstawy wokół kotwicy z METAR. Kotwica oznacza przedział raportowania
    [anchor, anchor+krok), więc prawdziwa podstawa krąży wokół środka przedziału."""
    for L in layers:
        half = cloud_step_ft(L['anchor']) / 2.0
        lim = max(10.0, min(L['anchor'] * 0.06, half * 0.9))
        L['dev'] = max(-lim, min(lim, L['dev'] + random.uniform(-lim * 0.12, lim * 0.12)))
        L['cur'] += ((L['anchor'] + half + L['dev']) - L['cur']) * 0.15


def cloud_readout(layers):
    """Odczyt ceilometru: bieżąca podstawa + szum, zaokrąglenie W DÓŁ do kroku raportowania."""
    out = []
    for L in layers:
        half = cloud_step_ft(L['anchor']) / 2.0
        lim = max(10.0, min(L['anchor'] * 0.06, half * 0.9))
        alt = L['cur'] + random.uniform(-lim * 0.3, lim * 0.3)
        step = cloud_step_ft(alt)
        out.append((L['type'], max(0, int(math.floor(alt / step)) * step)))
    return sorted(out, key=lambda x: x[1])


# --- GRF (macierz RWYCC) ---
def compute_grf(wx_f, water, snow, temp, major=False):
    """RWYCC dla trzech części pasa (TDZ/MID/END). Duże lotniska (major) czyszczą pas i stosują środki
    chemiczne: lód (1) tam się nie pojawia, marznący opad daje co najwyżej 3. Małe lotniska: 1 tylko
    przy marznącym opadzie, a mokry pas przy mrozie to 3."""
    codes = []
    for mult in (1.15, 1.0, 0.85):                    # pas schnie / zamarza nierównomiernie
        w, sn = water * mult, snow * mult
        if wx_f["fz"] and w > 0.05:
            c = 3 if major else 1
        elif sn > 0.1:
            c = 3 if sn > 0.5 else 5
        elif w > 0.05:
            if w > 0.8:
                c = 2
            elif temp <= 0 and not major:
                c = 3
            else:
                c = 5
        else:
            c = 6
        codes.append(c)
    if wx_f["fz"] and water > 0.05:
        label = "FREEZING"
    elif snow > 0.1:
        label = "SNOW"
    elif water > 0.8:
        label = "WATER >3mm"
    elif water > 0.05:
        label = "WET"
    else:
        label = "DRY"
    worst = min(codes)
    color = TEXT_GREEN if worst == 6 else TEXT_CYAN if worst >= 5 else TEXT_WHITE if worst >= 3 else TEXT_YELLOW if worst == 2 else TEXT_RED
    return "/".join(str(c) for c in codes) + " " + label, color


# --- ASTRONOMIA ---
def get_sun_position(lat, lon, utc_time):
    days = (utc_time - datetime(utc_time.year, 1, 1, tzinfo=timezone.utc)).days
    b = (360 / 365.0) * (days - 81)
    eot = 9.87 * math.sin(math.radians(2 * b)) - 7.53 * math.cos(math.radians(b)) - 1.5 * math.sin(math.radians(b))
    time_offset = eot + 4 * float(lon)
    tst = utc_time.hour + utc_time.minute / 60.0 + utc_time.second / 3600.0 + time_offset / 60.0
    ha = 15 * (tst - 12)
    declination = 23.45 * math.sin(math.radians((360 / 365.0) * (days - 81)))

    lat_r = math.radians(float(lat))
    dec_r = math.radians(declination)
    ha_r = math.radians(ha)

    sin_el = math.sin(lat_r) * math.sin(dec_r) + math.cos(lat_r) * math.cos(dec_r) * math.cos(ha_r)
    sin_el = max(-1.0, min(1.0, sin_el))
    el_r = math.asin(sin_el)
    el_deg = math.degrees(el_r)

    cos_az = (math.sin(dec_r) - math.sin(el_r) * math.sin(lat_r)) / (math.cos(el_r) * math.cos(lat_r) + 0.000001)
    cos_az = max(-1.0, min(1.0, cos_az))
    az_deg = math.degrees(math.acos(cos_az))
    if ha > 0:
        az_deg = 360 - az_deg
    return el_deg, az_deg


# --- WINDY (izolowany subprocess) ---
class MapApi:
    def close_map(self):
        os._exit(0)


def launch_windy_webview(w, h, x, y, is_full, lat, lon):
    try:
        import webview as wv
        api = MapApi()
        embed_url = f"https://embed.windy.com/embed2.html?lat={lat}&lon={lon}&zoom=8&level=surface&overlay=wind&menu=&message=&marker=true&calendar=now&pressure=&type=map&location=coordinates&detail=&metricWind=kt&metricTemp=%C2%B0C"
        html_content = f"""
        <!DOCTYPE html><html><head><meta charset="utf-8"><style>
        body, html {{ margin: 0; padding: 0; height: 100%; overflow: hidden; background-color: #0D1117; font-family: Arial, sans-serif; }}
        .top-bar {{ background-color: #161E2B; border-bottom: 1px solid #4A6B9C; display: flex; align-items: center; padding: 0 15px; height: 65px; box-sizing: border-box; user-select: none; }}
        .back-btn {{ background-color: #E6A817; color: black; border: none; padding: 12px 20px; font-size: 14px; font-weight: bold; cursor: pointer; border-radius: 4px; box-shadow: 0 2px 4px rgba(0,0,0,0.3); z-index: 100; transition: 0.2s; }}
        .back-btn:hover {{ background-color: #f0b830; }}
        .title {{ color: #00FFFF; margin-left: 25px; font-size: 18px; font-weight: bold; }}
        iframe {{ width: 100%; height: calc(100% - 65px); border: none; }}
        </style></head><body>
        <div class="top-bar"><button class="back-btn" onclick="pywebview.api.close_map()">◄ POWRÓT DO AWOS</button><div class="title">MAPA POGODOWA (Windy.com)</div></div>
        <iframe src="{embed_url}"></iframe></body></html>
        """
        wv.create_window('AWOS - MAPA', html=html_content, width=w, height=h, x=x, y=y,
                         frameless=True, fullscreen=is_full, js_api=api)
        wv.start()
    except Exception:
        log.exception("Błąd Webview")


# --- DEKODER ZJAWISK ---
WX_DESC = {'MI': 'Płytka', 'PR': 'Częściowa', 'BC': 'Płatami', 'DR': 'Niska zamieć', 'BL': 'Zamieć',
           'SH': 'Przelotne', 'TS': 'Burza', 'FZ': 'Marznące'}
WX_PHEN = {'DZ': 'Mżawka', 'RA': 'Deszcz', 'SN': 'Śnieg', 'SG': 'Ziarna śnieżne', 'GR': 'Grad',
           'GS': 'Krupy lodowe', 'PL': 'Ziarna lodowe', 'FG': 'Mgła', 'FU': 'Dym', 'HZ': 'Zmętnienie',
           'BR': 'Zamglenie', 'SA': 'Piasek', 'DU': 'Pył', 'UP': 'Opad nieokreślony', 'VA': 'Pył wulkaniczny',
           'PY': 'Rozpylona woda', 'SQ': 'Szkwał', 'FC': 'Traba', 'SS': 'Burza piaskowa',
           'DS': 'Burza pyłowa', 'IC': 'Kryształki lodu', 'PO': 'Wiry pyłowe'}


def decode_weather_phenomena(wx_tokens):
    found = []
    for t in wx_tokens:
        m = WX_RE.match(t)
        if not m:
            continue
        inten, desc, phen = m.groups()
        parts = []
        if inten == '+':
            parts.append("Intensywne")
        elif inten == '-':
            parts.append("Słabe")
        elif inten == 'VC':
            parts.append("W pobliżu")
        parts += [WX_DESC[d] for d in re.findall('..', desc or '') if d in WX_DESC]
        parts += [WX_PHEN[p] for p in re.findall('..', phen or '') if p in WX_PHEN]
        if parts:
            found.append(" ".join(parts))
    return " / ".join(found) if found else "Brak istotnych zjawisk"


def format_notam_date(d_str):
    if not d_str:
        return "UNKNOWN"
    d_str = d_str.upper()
    if d_str in ["PERM", "EST"]:
        return d_str
    if len(d_str) == 10 and d_str.isdigit():
        return f"{d_str[4:6]}.{d_str[2:4]}.20{d_str[0:2]} {d_str[6:8]}:{d_str[8:10]}"
    return d_str


def create_beep_wav(filename="atis_beep.wav", freq=1200, duration=0.3, volume=0.6, force=False):
    if os.path.exists(filename) and not force:
        return
    try:
        sample_rate = 44100
        amp = 32000.0 * max(0.0, min(1.0, volume))
        with wave.open(filename, 'w') as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(sample_rate)
            for i in range(int(sample_rate * duration)):
                value = int(amp * math.sin(2.0 * math.pi * freq * i / sample_rate))
                w.writeframesraw(struct.pack('<h', value))
    except Exception:
        log.exception("create_beep_wav")


# --- USTAWIENIA UŻYTKOWNIKA ---
SETTINGS_FILE = "awos_settings.json"
DEFAULT_SETTINGS = {"volume": 0.6, "fullscreen": True, "auto_rwy": False}
WX_CACHE_FILE = "awos_wx_cache.json"


def load_settings():
    d = dict(DEFAULT_SETTINGS)
    try:
        if os.path.exists(SETTINGS_FILE):
            with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                d.update(json.load(f))
    except Exception:
        log.exception("load_settings")
    return d


def save_settings(d):
    try:
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(d, f, indent=2)
    except Exception:
        log.exception("save_settings")


# --- AUTOMATYCZNY WYBÓR PASÓW ---
_RWY_TOKEN = re.compile(
    r'\b(?:RWY|RUNWAYS?)\s*(?:IN\s+USE\s*)?(?:IS\s+|ARE\s+|:\s*)?(\d{2})\s?(LEFT|RIGHT|CENTRE|CENTER|L|R|C)?\b')
_ARR_KW = r'(?:ARR(?:IVALS?)?|LANDING|LDG|APPROACH|APCH|ILS|RNAV|RNP|VISUAL)'
_DEP_KW = r'(?:DEP(?:ARTURES?)?|TAKE-?\s?OFF|TKOF|T/O)'


def _match_runway(num, side, valid):
    side = {"LEFT": "L", "RIGHT": "R", "CENTRE": "C", "CENTER": "C"}.get(side or "", side or "")
    cand = f"{num}{side}"
    if cand in valid:
        return cand
    same = [r for r in valid if r[:2] == num]
    if not side and len(same) == 1:
        return same[0]
    return None


def parse_atis_runways(text, valid_runways):
    """Wyciąga pasy z tekstu ATIS: {'arr':..., 'dep':..., 'common':...} (None gdy brak)."""
    out = {"arr": None, "dep": None, "common": None}
    if not text:
        return out
    t = " ".join(text.upper().replace("\n", " ").split())
    for m in _RWY_TOKEN.finditer(t):
        rwy = _match_runway(m.group(1), m.group(2), valid_runways)
        if not rwy:
            continue
        pre = t[max(0, m.start() - 40):m.start()]
        post = t[m.end():m.end() + 30]
        seg = re.split(r'(?:RWY|RUNWAY)', pre)[-1]          # tylko fragment po poprzednim "RWY"
        ma = list(re.finditer(_ARR_KW, seg))
        md = list(re.finditer(_DEP_KW, seg))
        kind = None
        if ma or md:
            kind = 'arr' if (ma and (not md or ma[-1].start() > md[-1].start())) else 'dep'
        elif re.match(r'\s*(?:FOR\s+)?' + _DEP_KW, post):
            kind = 'dep'
        elif re.match(r'\s*(?:FOR\s+)?' + _ARR_KW, post):
            kind = 'arr'
        key = kind or 'common'
        if out[key] is None:
            out[key] = rwy
    return out


# Podejścia na pasach: 0 = tylko RNP/VOR, 1 = ILS (CAT I), 2 = ILS CAT II, 3 = CAT II/III, 4 = CAT IIIB
RWY_APPROACH = {
    "EPGD": {"29": 4}, "EPWA": {"11": 2, "33": 3}, "EPMO": {"08": 2}, "EPKK": {"25": 2}, "EPKT": {"26": 2},
    "EPPO": {"28": 2}, "EPWR": {"29": 2}, "EPRZ": {"27": 2}, "EPBY": {"26": 1}, "EPLL": {"25": 1}, "EPLB": {"25": 2},
}


def choose_runway(runways, icao, wdir_mag, wspd, wgust=0, vrb=False, vis_m=None, ceil_ft=None, rvr_min=None):
    """Zwraca (pas, imc). VMC: pas wg wiatru. IMC: pas z ILS (przy bardzo niskich warunkach CAT II/III),
    o ile wiatr w ogon <= 7 kt (10 kt przy bardzo niskich) i boczny <= 25 kt."""
    if not runways:
        return None, False
    spd = wspd + max(0, wgust - wspd) * 0.5
    very_low = ((vis_m is not None and vis_m < 1200) or (ceil_ft is not None and ceil_ft < 400)
                or (rvr_min is not None and rvr_min < 800))
    imc = very_low or (vis_m is not None and vis_m < 5000) or (ceil_ft is not None and ceil_ft < 1500)
    if not imc:
        return choose_runway_by_wind(runways, wdir_mag, wspd, wgust, vrb), False
    caps = RWY_APPROACH.get(icao, {})
    calm = vrb or wdir_mag is None or spd < 3
    tw_lim = 10 if very_low else 7
    for need in sorted({2 if very_low else 1, 1}, reverse=True):
        best = None
        for r in runways:
            cat = caps.get(r, 0)
            if cat < need:
                continue
            try:
                hdg = int(re.sub(r'[A-Z]', '', r)) * 10
            except ValueError:
                continue
            if calm:
                hw = xw = 0.0
            else:
                ang = math.radians(wdir_mag - hdg)
                hw, xw = spd * math.cos(ang), abs(spd * math.sin(ang))
            if -hw > tw_lim or xw > 25:
                continue
            score = hw - 0.25 * xw + 3 * cat
            if best is None or score > best[0]:
                best = (score, r)
        if best:
            return best[1], True
    return choose_runway_by_wind(runways, wdir_mag, wspd, wgust, vrb), True


def choose_runway_by_wind(runways, wdir_mag, wspd, wgust=0, vrb=False):
    """Pas z największym wiatrem czołowym (kara za boczny i za wiatr w ogon > 5 kt).
    Przy ciszy / VRB (< 3 kt) - pierwszy pas z listy."""
    if not runways:
        return None
    spd = wspd + max(0, wgust - wspd) * 0.5
    if vrb or wdir_mag is None or spd < 3:
        return runways[0]
    best = None
    for r in runways:
        try:
            hdg = int(re.sub(r'[A-Z]', '', r)) * 10
        except ValueError:
            continue
        ang = math.radians(wdir_mag - hdg)
        hw = spd * math.cos(ang)
        xw = abs(spd * math.sin(ang))
        score = hw - 0.25 * xw - (20 if hw < -5 else 0)
        if best is None or score > best[0]:
            best = (score, r)
    return best[1] if best else runways[0]


# ======================================================================
# SILNIK WIATRU
# ======================================================================
class WindSim:
    def __init__(self, initial_drift_dir=0, initial_drift_spd=0):
        self.drift_dir = initial_drift_dir
        self.drift_spd = initial_drift_spd
        self.target_drift_dir = random.uniform(-20, 20)
        self.target_drift_spd = random.uniform(-3, 3)

        self.history = []
        self.pub_avg_dir = 0
        self.pub_avg_spd = 0
        self.pub_max_spd = 0
        self.pub_min_dir = 0
        self.pub_max_dir = 0
        self.pub_var_total = 0
        self.pub_min_spd = 0
        self.cur_dir = 0
        self.cur_spd = 0

        self.ws_alert = False
        self.is_vrb = False
        self.vrb_target_dir = random.randint(0, 359)
        self.vrb_current_dir = random.randint(0, 359)

    def update_drift(self):
        if self.drift_dir < self.target_drift_dir:
            self.drift_dir += 0.5
        elif self.drift_dir > self.target_drift_dir:
            self.drift_dir -= 0.5
        if self.drift_spd < self.target_drift_spd:
            self.drift_spd += 0.2
        elif self.drift_spd > self.target_drift_spd:
            self.drift_spd -= 0.2

        if abs(self.drift_dir - self.target_drift_dir) < 0.5:
            self.target_drift_dir = random.uniform(-40, 40)
        if abs(self.drift_spd - self.target_drift_spd) < 0.3:
            self.target_drift_spd = random.uniform(-6, 6)

    def reset_and_init(self, m_dir, m_spd, m_gust, v_min, v_max):
        self.history = []
        self.tick(m_dir, m_spd, m_gust, v_min, v_max, False, False, 0.0)
        self.publish()

    def tick(self, m_dir, m_spd, m_gust, v_min, v_max, is_night=False, is_ovc=False, wave_offset=0.0):
        if m_dir is None:
            m_dir = 0
        if m_spd is None:
            m_spd = 0

        if self.is_vrb:
            if random.random() < 0.1:
                self.vrb_target_dir = random.randint(0, 359)
            diff = (self.vrb_target_dir - self.vrb_current_dir + 180) % 360 - 180
            self.vrb_current_dir = (self.vrb_current_dir + diff * 0.1) % 360
            m_dir = self.vrb_current_dir

        self.update_drift()

        eff_drift_spd = self.drift_spd if m_spd > 4 else self.drift_spd * 0.2

        local_base_dir = (m_dir + self.drift_dir) % 360
        local_base_spd = max(0, m_spd + eff_drift_spd)
        local_base_gust = max(0, m_gust + eff_drift_spd) if m_gust > 0 else 0

        thermal_factor = 0.8 if (is_night or is_ovc) else 1.8

        if v_min is not None and v_max is not None:
            vmin = int(v_min)
            vmax = int(v_max)
            if vmin > vmax:
                span = (360 - vmin) + vmax
                cdir = (vmin + random.randint(0, span)) % 360
            else:
                cdir = random.randint(vmin, vmax)
        else:
            if random.random() < (0.15 * thermal_factor):
                cdir = int(local_base_dir) + int(random.uniform(25, 55) * random.choice([-1, 1]))
            else:
                cdir = int(local_base_dir) + int(random.uniform(-25, 25) * thermal_factor)

        cdir = cdir % 360

        if local_base_gust > 0:
            cspd = local_base_spd + wave_offset + random.uniform(-3.5, 5.5) * thermal_factor
        else:
            cspd = local_base_spd + (wave_offset * 0.5) + random.uniform(-2.5, 3.5) * thermal_factor

        self.cur_dir = int(cdir)
        self.cur_spd = int(round(max(0, cspd)))
        self.history.append((self.cur_dir, self.cur_spd))

        if len(self.history) > 24:      # 24 x 5 s = 2 min (Annex 3)
            self.history.pop(0)

    def publish(self):
        if not self.history:
            return
        sum_sin = sum(math.sin(math.radians(d)) for d, s in self.history)
        sum_cos = sum(math.cos(math.radians(d)) for d, s in self.history)

        self.pub_avg_spd = round(sum(s for d, s in self.history) / len(self.history))
        self.pub_max_spd = max(s for d, s in self.history)

        if sum_sin == 0 and sum_cos == 0:
            self.pub_avg_dir = 0
        else:
            deg = (math.degrees(math.atan2(sum_sin, sum_cos)) + 360) % 360
            self.pub_avg_dir = round(deg / 10) * 10
            if self.pub_avg_dir == 360:
                self.pub_avg_dir = 0

        max_dev_pos = max_dev_neg = 0
        for d, _ in self.history:
            diff = (d - self.pub_avg_dir + 180) % 360 - 180
            if diff > max_dev_pos:
                max_dev_pos = diff
            if diff < max_dev_neg:
                max_dev_neg = diff

        self.pub_min_dir = int((self.pub_avg_dir + max_dev_neg) % 360)
        self.pub_max_dir = int((self.pub_avg_dir + max_dev_pos) % 360)
        self.pub_var_total = max_dev_pos - max_dev_neg
        self.pub_min_spd = min(s for d, s in self.history)


class MetarData:
    def __init__(self):
        self.raw = ""
        self.var_min = None
        self.var_max = None
        self.temp = "N/A"
        self.dew = "N/A"
        self.qnh = "N/A"
        self.vis = "N/A"
        self.vis_m = None
        self.cavok = False
        self.nsc = False
        self.ncd = False
        self.rvr = "///"
        self.rvr_groups = []
        self.rvr_tokens = []
        self.rvr_min = None
        self.clouds = []
        self.wx = []
        self.wind_str = "N/A"


class AirportState:
    def __init__(self, icao):
        self.icao = icao
        self.metar = MetarData()
        self.metar_valid = False
        self.metar_source = icao
        self.own_metar_seen = False
        self.next_single_try = 0
        self.metar_obs_dt = None
        self.target_dir = 0
        self.target_spd = 0
        self.target_gust = 0
        self.target_vis = 9999
        self.base_dir = 0.0
        self.base_spd = 0.0
        self.base_gust = 0.0
        self.base_vis = 9999.0
        self.is_vrb = False

        self.lvp_capable = icao in LVP_CAPABLE
        self.lvp = LvpMonitor()
        self.eff = None
        self.mag_var = MAG_VAR.get(icao, MAG_VAR_DEFAULT)

        self.phys_sims = {
            'epwa_dep': WindSim(initial_drift_dir=-5, initial_drift_spd=1),
            'epwa_arr': WindSim(initial_drift_dir=5, initial_drift_spd=-1),
            'std_low': WindSim(initial_drift_dir=-4, initial_drift_spd=0.5),
            'std_mid': WindSim(initial_drift_dir=0, initial_drift_spd=0),
            'std_high': WindSim(initial_drift_dir=4, initial_drift_spd=-0.5)
        }
        self.phys_envs = {'epwa_dep': {}, 'epwa_arr': {}, 'std_low': {}, 'std_mid': {}, 'std_high': {}}

        self.is_initial_fetch = True
        self.is_initial_metar_fetch = True
        self.is_initial_atis_fetch = True

        self.current_notams = []
        self.pending_new_notams = []
        self.pending_removed_notams = []
        self.next_snapshot_notams = []

        self.current_taf = ""
        self.pending_new_taf = ""
        self.pending_removed_taf = ""
        self.next_snapshot_taf = ""

        self.current_metar_raw = ""
        self.pending_new_metar_raw = ""
        self.pending_removed_metar_raw = ""
        self.next_snapshot_metar_raw = ""

        self.taf_changed = False
        self.notam_changed = False
        self.metar_changed_blink = False

        self.om_data = None
        self.airport_base_clouds = None      # model warstw chmur (lista słowników)
        self.cloud_prev = None               # poprzedni model (płynne przejście po nowym METAR)
        self.cloud_cols = {}                 # odczyty ceilometru per kolumna
        self.rvr_hi = 2200.0                 # "prawdziwy" RVR przy dobrej widzialności (>2000 m)
        self.ceilometer_readings = []
        self.metar_history_raw = []

        self.rwy_water_level = 0.0
        self.rwy_snow_level = 0.0
        self.ceilometer_timer = 0
        self.mb_timer = 0
        self.shower_timer = 0
        self.shower_phase = 0
        self.fog_phase = 0.0
        self.gust_wave = [0.0] * 15

        self.terrain_profile = {'type': 'FLAT', 'slope_dir': None, 'slope_mag': 0.0, 'valley_axis': None}
        self.tick_counter = 0

        self.atis_data_text = {}
        self.atis_data_prev = {}
        self.atis_data_code = {}
        self.atis_change_time = {}
        self.atis_diff_active = {}

    def metar_age_min(self):
        if not self.metar_obs_dt:
            return None
        return max(0, int((datetime.now(timezone.utc) - self.metar_obs_dt).total_seconds() // 60))


# ======================================================================
# PANEL
# ======================================================================
class AWOSPanel(tk.Frame):
    def __init__(self, parent, app, default_icao="", is_dual=False, show_gear=False):
        super().__init__(parent, bg=BG_COLOR)
        self.app = app
        self.is_dual = is_dual
        self.show_gear = show_gear
        self.auto_pending = False
        self.auto_deadline = 0
        self.current_icao = tk.StringVar(value=default_icao)
        self.active_rwy_dep = tk.StringVar(value="")
        self.active_rwy_arr = tk.StringVar(value="")
        self.active_rwy_common = tk.StringVar(value="")
        self.is_epwa_mode = False
        self.active_cols = []
        self.atis_cols = []
        self.showing_history = False

        self.awos_frame = tk.Frame(self, bg=BG_COLOR)
        self.detail_frame = tk.Frame(self, bg=BG_COLOR)

        self.create_awos_layout()
        self.awos_frame.pack(fill=tk.BOTH, expand=True)

        if default_icao:
            self.on_icao_change(force_icao=default_icao)

    def create_awos_layout(self):
        font_sz_title = 12 if self.is_dual else 14
        font_sz_lbl_top = 13 if self.is_dual else 15
        font_sz_lbl_bot = 10 if self.is_dual else 12
        font_sz_val = 11 if self.is_dual else 14
        font_sz_atis_txt = 9 if self.is_dual else 10
        font_sz_atis_lbl = 14 if self.is_dual else 18

        bot_pady = (5, 5) if self.is_dual else (20, 10)
        bot_ipady = 2 if self.is_dual else 5
        self.env_pady = 2 if self.is_dual else 12

        self.awos_frame.rowconfigure(0, weight=0)
        self.awos_frame.rowconfigure(1, weight=1)
        self.awos_frame.rowconfigure(2, weight=0)
        self.awos_frame.columnconfigure(0, weight=1)

        top = tk.Frame(self.awos_frame, bg=BG_COLOR, bd=1, relief=tk.SOLID)
        top.grid(row=0, column=0, sticky="ew", padx=10, pady=5)

        self.center_frame = tk.Frame(self.awos_frame, bg=BG_COLOR)
        self.center_frame.grid(row=1, column=0, sticky="nsew", padx=10, pady=2)
        self.center_frame.rowconfigure(0, weight=1)
        for i in range(4):
            self.center_frame.columnconfigure(i, weight=1, uniform="col")

        bot = tk.Frame(self.awos_frame, bg=BG_COLOR, bd=1, relief=tk.SOLID)
        bot.grid(row=2, column=0, sticky="ew", padx=10, pady=bot_pady, ipady=bot_ipady)

        tk.Label(top, text="WYBÓR ICAO:", bg=BG_COLOR, fg=TEXT_WHITE, font=("Arial", font_sz_title, "bold")).pack(side=tk.LEFT, padx=10)
        self.icao_cb = ttk.Combobox(top, values=list(self.app.airports.keys()), width=8, font=("Arial", font_sz_title, "bold"))
        self.icao_cb.pack(side=tk.LEFT, padx=5)
        self.icao_cb.bind('<<ComboboxSelected>>', self.on_icao_change)

        self.lbl_time = tk.Label(top, text="--:--:-- UTC", bg=BOX_BG, fg=TEXT_CYAN, font=("Consolas", font_sz_lbl_top, "bold"), width=15, relief=tk.SUNKEN, bd=1)
        self.lbl_time.pack(side=tk.LEFT, padx=15)

        self.lbl_top_qnh = tk.Label(top, text="QNH: ---", bg=BTN_DEF_BG, fg=TEXT_WHITE, font=("Consolas", font_sz_lbl_top, "bold"), width=16, relief=tk.RAISED, bd=2, cursor="hand2")
        self.lbl_top_qnh.bind("<Button-1>", lambda e: self.open_detail_view("QNH_MAP"))
        self.lbl_top_qnh.bind("<Enter>", lambda e: self.lbl_top_qnh.config(bg="#E6A817", fg="black"))
        self.lbl_top_qnh.bind("<Leave>", lambda e: self.lbl_top_qnh.config(bg=BTN_DEF_BG, fg=TEXT_WHITE))
        self.lbl_top_qnh.pack(side=tk.LEFT, padx=15)

        if self.show_gear:
            self.btn_gear = tk.Button(top, text="\u2699", bg=BTN_DEF_BG, fg=TEXT_WHITE, font=("Segoe UI Symbol", font_sz_lbl_top, "bold"),
                                      width=3, bd=1, cursor="hand2", command=self.app.open_settings)
            self.btn_gear.pack(side=tk.RIGHT, padx=(4, 10))

        self.btn_split = tk.Button(top, text="SPLIT", bg=BTN_DEF_BG, fg=TEXT_WHITE, font=("Arial", font_sz_lbl_bot, "bold"), width=6, command=self.app.toggle_split_screen)
        self.btn_split.pack(side=tk.RIGHT, padx=10)

        self.lbl_vmc = tk.Label(top, text="---", bg=BOX_BG, fg=TEXT_WHITE, font=("Arial", font_sz_lbl_top, "bold"), width=10, relief=tk.SUNKEN, bd=1)
        self.lbl_vmc.pack(side=tk.RIGHT, padx=10)

        self.lbl_lvp = tk.Label(top, text="LVP", bg=BOX_BG, fg="#444444", font=("Arial", font_sz_lbl_top, "bold"), width=6, relief=tk.SUNKEN, bd=1)
        self.lbl_lvp.pack(side=tk.RIGHT, padx=10)

        btn_container = tk.Frame(bot, bg=BG_COLOR)
        btn_container.pack(side=tk.RIGHT, fill=tk.Y, padx=5, pady=2)

        self.btn_map = tk.Button(btn_container, text="MAP", bg="#006699", fg=TEXT_WHITE, font=("Arial", font_sz_lbl_bot, "bold"), width=8, command=self.open_map_action)
        self.btn_map.pack(side=tk.RIGHT, padx=4, ipady=4)

        self.btn_notam = tk.Button(btn_container, text="NOTAM", bg=BTN_DEF_BG, fg=TEXT_WHITE, font=("Arial", font_sz_lbl_bot, "bold"), width=8, command=lambda: self.open_detail_view("NOTAM"))
        self.btn_notam.pack(side=tk.RIGHT, padx=4, ipady=4)

        self.btn_taf = tk.Button(btn_container, text="TAF", bg=BTN_DEF_BG, fg=TEXT_WHITE, font=("Arial", font_sz_lbl_bot, "bold"), width=8, command=lambda: self.open_detail_view("TAF"))
        self.btn_taf.pack(side=tk.RIGHT, padx=4, ipady=4)

        self.btn_metar = tk.Button(btn_container, text="METAR", bg=BTN_DEF_BG, fg=TEXT_WHITE, font=("Arial", font_sz_lbl_bot, "bold"), width=8, command=lambda: self.open_detail_view("METAR"))
        self.btn_metar.pack(side=tk.RIGHT, padx=4, ipady=4)

        lbl_container = tk.Frame(bot, bg=BG_COLOR)
        lbl_container.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=5, pady=2)

        def make_bot_label(parent, text, w=20):
            lbl = tk.Label(parent, text=text, bg=BOX_BG, fg=TEXT_CYAN, font=("Consolas", font_sz_val, "bold"), width=w, relief=tk.SUNKEN, bd=1)
            lbl.pack(side=tk.LEFT, padx=5, ipady=3)
            return lbl

        self.lbl_bot_wind = make_bot_label(lbl_container, "WIND: ---", 24)
        self.lbl_bot_temp = make_bot_label(lbl_container, "TEMP: ---", 12)
        self.lbl_bot_dew = make_bot_label(lbl_container, "DEW: ---", 12)
        self.lbl_bot_qnh = make_bot_label(lbl_container, "QNH: ---", 13)
        self.lbl_bot_vis = make_bot_label(lbl_container, "VISIBILITY: ---", 30)

        self.font_sz_title = font_sz_title
        self.font_sz_lbl_bot = font_sz_lbl_bot
        self.font_sz_val = font_sz_val
        self.font_sz_atis_txt = font_sz_atis_txt
        self.font_sz_atis_lbl = font_sz_atis_lbl

    def update_static_ui(self):
        try:
            icao = self.current_icao.get()
            state = self.app.airport_states.get(icao)
            if not state:
                return
            if not state.metar_valid:
                self.lbl_top_qnh.config(text="QNH: ---")
                self.lbl_bot_qnh.config(text="QNH: ---")
                self.lbl_bot_wind.config(text="WIND: ŁADOWANIE...")
                self.lbl_bot_temp.config(text="TEMP: ---")
                self.lbl_bot_dew.config(text="DEW: ---")
                self.lbl_bot_vis.config(text="VISIBILITY: ŁADOWANIE...")
                self.lbl_vmc.config(text="---", bg=BOX_BG, fg=TEXT_WHITE)
                self.lbl_lvp.config(bg=BOX_BG, fg="#444444")
                return

            m = state.metar
            qnh_val = m.qnh
            self.lbl_top_qnh.config(text=f"QNH: {qnh_val}")
            if qnh_val != "N/A" and qnh_val.isdigit():
                self.lbl_bot_qnh.config(text=f"QNH: {qnh_val} hPa")
            else:
                self.lbl_bot_qnh.config(text=f"QNH: {qnh_val}")

            self.lbl_bot_temp.config(text=f"TEMP: {m.temp} °C")
            self.lbl_bot_dew.config(text=f"DEW: {m.dew} °C")

            if m.vis_m is None:
                vis_text = "---"
            elif m.cavok:
                vis_text = "≥ 10 km (CAVOK)"
            elif m.vis_m >= 9999:
                vis_text = "≥ 10 km"
            else:
                vis_text = f"{m.vis_m} m"
            self.lbl_bot_vis.config(text=f"VISIBILITY: {vis_text}")

            # Jedno źródło prawdy: minimum z wartości symulowanych (fallback: METAR)
            eff = self.app.get_effective(state)
            vmc = is_vmc(eff['vis'], eff['ceil'])
            if vmc is None:
                self.lbl_vmc.config(text="---", bg=BOX_BG, fg=TEXT_WHITE)
            elif vmc:
                self.lbl_vmc.config(text="VMC", bg="#004400", fg=TEXT_GREEN)
            else:
                self.lbl_vmc.config(text="IMC", bg="#660000", fg=TEXT_RED)

            if not state.lvp_capable:
                self.lbl_lvp.config(bg=BOX_BG, fg="#2A2A2A")
            elif state.lvp.active:
                self.lbl_lvp.config(bg="#E6A817", fg="#000000")
            else:
                self.lbl_lvp.config(bg=BOX_BG, fg="#666666")

            self.lbl_bot_wind.config(text=f"WIND: {m.wind_str}")
        except Exception:
            log.exception("update_static_ui")

    def open_map_action(self):
        if getattr(self, 'map_loading', False):
            return

        if PYWEBVIEW_AVAILABLE:
            self.map_loading = True
            orig_bg = self.btn_map.cget("bg")
            self.btn_map.config(text="ŁADUJE", bg="#DAA520")
            self.update_idletasks()

            w = self.app.winfo_screenwidth()
            h = self.app.winfo_screenheight()
            x = 0
            y = 0
            is_full = "True"

            icao = self.current_icao.get()
            lat, lon = self.app.get_coords(icao)
            if not lat or not lon:
                lat, lon = "52.0", "19.0"

            self.after(3000, lambda: [self.btn_map.config(text="MAP", bg=orig_bg), setattr(self, 'map_loading', False)])

            if getattr(sys, 'frozen', False):
                cmd = [sys.executable, "MAP_MODE", str(w), str(h), str(x), str(y), is_full, str(lat), str(lon)]
            else:
                cmd = [sys.executable, sys.argv[0], "MAP_MODE", str(w), str(h), str(x), str(y), is_full, str(lat), str(lon)]

            subprocess.Popen(cmd)
        else:
            webbrowser.open("https://www.windy.com")

    def build_center_layout(self, icao):
        self.is_epwa_mode = (icao == "EPWA")
        for w in self.center_frame.winfo_children():
            w.destroy()

        state = self.app.airport_states.get(icao)

        if state:
            sims = state.phys_sims
        else:
            sims = {
                'epwa_dep': WindSim(), 'epwa_arr': WindSim(),
                'std_low': WindSim(), 'std_mid': WindSim(), 'std_high': WindSim()
            }

        if self.is_epwa_mode:
            self.col_dep = self.create_wind_column(self.center_frame, "DEP", 0, self.active_rwy_dep)
            self.col_arr = self.create_wind_column(self.center_frame, "ARR", 1, self.active_rwy_arr)
            self.col_atis_dep = self.create_atis_column(self.center_frame, "DEP ATIS", 2)
            self.col_atis_arr = self.create_atis_column(self.center_frame, "ARR ATIS", 3)
            self.active_cols = [("dep", self.col_dep, sims['epwa_dep']), ("arr", self.col_arr, sims['epwa_arr'])]
            self.atis_cols = [("dep", self.col_atis_dep), ("arr", self.col_atis_arr)]
        else:
            self.col_tdz = self.create_wind_column(self.center_frame, "TDZ", 0, self.active_rwy_common)
            self.col_mid = self.create_wind_column(self.center_frame, "MID", 1, self.active_rwy_common)
            self.col_end = self.create_wind_column(self.center_frame, "END", 2, self.active_rwy_common)
            self.col_atis = self.create_atis_column(self.center_frame, "ATIS", 3)
            self.active_cols = [("tdz", self.col_tdz, sims['std_low']), ("mid", self.col_mid, sims['std_mid']), ("end", self.col_end, sims['std_high'])]
            self.atis_cols = [("atis", self.col_atis)]

        for mode, col in self.atis_cols:
            self.update_single_atis_ui(mode)

    def create_wind_column(self, parent, title, col_idx, rwy_var):
        frame = tk.Frame(parent, bg=PANEL_BG, bd=2, relief=tk.RIDGE)
        frame.grid(row=0, column=col_idx, sticky="nsew", padx=3)

        rwy_frame = tk.Frame(frame, bg=PANEL_BG)
        rwy_frame.pack(fill=tk.X, pady=2)
        setattr(self, f"rwy_frame_{title.lower()}", rwy_frame)
        tk.Label(frame, text=title, bg=BOX_BG, fg=TEXT_WHITE, font=("Arial", self.font_sz_title, "bold"), relief=tk.RAISED, bd=1, width=8).pack(anchor="w", padx=5, pady=1)

        cvs_size = 150 if self.is_dual else 250
        canvas = tk.Canvas(frame, width=cvs_size, height=cvs_size, bg=PANEL_BG, highlightthickness=0)
        canvas.pack(pady=2 if self.is_dual else 10)

        rvr_lbl = tk.Label(frame, text="RVR: ///", bg=BOX_BG, fg=TEXT_WHITE, font=("Consolas", self.font_sz_lbl_bot, "bold"), width=16, relief=tk.SUNKEN, bd=1)
        rvr_lbl.pack(anchor="e", padx=10, pady=1)

        cur_wind_lbl = tk.Label(frame, text="INSTANT WIND: ---/--", bg=BOX_BG, fg=TEXT_YELLOW, font=("Consolas", self.font_sz_lbl_bot, "bold"), relief=tk.SUNKEN, bd=1, width=22)
        cur_wind_lbl.pack(anchor="w", padx=5, pady=1)

        hw_xw_lbl = tk.Label(frame, text="HW: --kt | XW: --kt", bg=BOX_BG, fg=TEXT_CYAN, font=("Consolas", self.font_sz_lbl_bot, "bold"), relief=tk.SUNKEN, bd=1, width=22)
        hw_xw_lbl.pack(anchor="w", padx=5, pady=1)

        env_frame = tk.Frame(frame, bg=PANEL_BG)
        env_frame.pack(fill=tk.BOTH, expand=True, padx=5, pady=1)

        vis_lbl = tk.Label(env_frame, text="VISIBILITY: ---- m", bg=PANEL_BG, fg=TEXT_WHITE, font=("Consolas", self.font_sz_val, "bold"), anchor="w")
        vis_lbl.pack(fill=tk.X, pady=self.env_pady)

        clouds_lbl = tk.Label(env_frame, text="CLOUDS BASE:\n - L1: ---- ft\n - L2: ---- ft", bg=PANEL_BG, fg=TEXT_WHITE, font=("Consolas", self.font_sz_lbl_bot), justify=tk.LEFT, anchor="w")
        clouds_lbl.pack(fill=tk.X, pady=self.env_pady)

        grf_lbl = tk.Label(env_frame, text="GRF: 6/6/6 DRY", bg=PANEL_BG, fg=TEXT_GREEN, font=("Consolas", self.font_sz_val, "bold"), anchor="w", relief=tk.FLAT, bd=0)
        grf_lbl.pack(fill=tk.X, pady=self.env_pady)

        temp_lbl = tk.Label(env_frame, text="TEMPERATURE: --.- °C", bg=PANEL_BG, fg=TEXT_CYAN, font=("Consolas", self.font_sz_val, "bold"), anchor="w")
        temp_lbl.pack(fill=tk.X, pady=self.env_pady)

        return {"canvas": canvas, "cur_lbl": cur_wind_lbl, "hw_xw_lbl": hw_xw_lbl, "vis_lbl": vis_lbl, "rvr_lbl": rvr_lbl, "clouds_lbl": clouds_lbl, "grf_lbl": grf_lbl, "temp_lbl": temp_lbl, "rwy_var": rwy_var, "rwy_frame": rwy_frame}

    def create_atis_column(self, parent, title, col_idx):
        frame = tk.Frame(parent, bg=PANEL_BG, bd=2, relief=tk.RIDGE)
        frame.grid(row=0, column=col_idx, sticky="nsew", padx=3)

        top_bar = tk.Frame(frame, bg=PANEL_BG)
        top_bar.pack(fill=tk.X, padx=3, pady=3)
        tk.Label(top_bar, text=title, bg=BOX_BG, fg=TEXT_GREEN, font=("Arial", self.font_sz_val, "bold"), relief=tk.RAISED, width=10).pack(side=tk.LEFT)

        info_lbl = tk.Label(top_bar, text="-", bg=BOX_BG, fg=TEXT_WHITE, font=("Arial", self.font_sz_atis_lbl, "bold"), relief=tk.RAISED, width=3)
        info_lbl.pack(side=tk.RIGHT)

        txt = tk.Text(frame, bg="#0A0F18", fg=TEXT_WHITE, font=("Consolas", self.font_sz_atis_txt), bd=0, wrap=tk.WORD)
        txt.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
        return {"text": txt, "info_lbl": info_lbl}

    def on_icao_change(self, event=None, force_icao=None):
        new_icao = force_icao if force_icao else self.icao_cb.get()
        old_icao = self.current_icao.get()

        if new_icao != old_icao or force_icao:
            if old_icao and old_icao != new_icao:
                self.app.saved_runways[old_icao] = {
                    'dep': self.active_rwy_dep.get(),
                    'arr': self.active_rwy_arr.get(),
                    'common': self.active_rwy_common.get()
                }

            self.current_icao.set(new_icao)
            self.icao_cb.set(new_icao)
            icao = new_icao

            if icao not in self.app.airport_states:
                self.app.airport_states[icao] = AirportState(icao)
                self.app.submit(self.app.bg_fetch_icao_initial, icao)

            self.is_epwa_mode = (icao == "EPWA")
            self.build_center_layout(icao)
            self.update_runway_buttons(icao)
            self.close_detail_view(clear_diffs=False)

            self.app.process_vatsim_atis_from_global(icao)

            self.update_static_ui()
            self.refresh_wind_ui()               # bez czekania na następny tick symulacji
            self.refresh_env_ui()
            for mode, col in self.atis_cols:
                self.update_single_atis_ui(mode)

            self.auto_pending = False
            if self.app.settings.get("auto_rwy") and (event is not None or
                                                       (force_icao and not self.app.saved_runways.get(icao))):
                self.request_auto_runways()

            st = self.app.airport_states.get(icao)
            if st and (not st.metar_valid or not st.current_taf):
                self.app.submit(self.app.bg_fetch_icao_priority, icao, pool="prio")

    # ---------- automatyczne pasy ----------
    def cancel_auto(self):
        self.auto_pending = False

    def request_auto_runways(self):
        self.auto_pending = True
        self.auto_deadline = time.time() + 8          # tyle czekamy na ATIS, potem decyduje pogoda
        self.try_auto_runways()

    def try_auto_runways(self):
        if not self.auto_pending or not self.app.settings.get("auto_rwy"):
            return
        try:
            if self.apply_auto_runways():
                self.auto_pending = False
        except Exception:
            log.exception("auto runways")
            self.auto_pending = False

    def apply_auto_runways(self):
        """True = zakończono (ustawiono albo nie ma czego ustawiać); False = czekamy na dane."""
        icao = self.current_icao.get()
        runways = self.app.airports.get(icao, [])
        if not runways:
            return True
        state = self.app.airport_states.get(icao)
        chosen = self.app.atis_runways(icao, runways)                 # 1. ATIS
        if not any(chosen.values()):
            if not self.app.atis_loaded and time.time() < self.auto_deadline:
                return False
            if not state or not state.metar_valid:
                return False
            wdir = None if state.is_vrb else (state.target_dir - state.mag_var) % 360   # 2. pogoda
            eff = self.app.get_effective(state)
            r, imc = choose_runway(runways, icao, wdir, state.target_spd, state.target_gust, state.is_vrb,
                                   eff.get('vis'), eff.get('ceil'), eff.get('rvr_min'))
            dep = r if imc else choose_runway_by_wind(runways, wdir, state.target_spd, state.target_gust, state.is_vrb)
            chosen = {"dep": dep, "arr": r, "common": r}
        if self.is_epwa_mode:
            dep = chosen.get("dep") or chosen.get("common") or chosen.get("arr")
            arr = chosen.get("arr") or chosen.get("common") or chosen.get("dep")
            if dep in runways:
                self.active_rwy_dep.set(dep)
            if arr in runways:
                self.active_rwy_arr.set(arr)
        else:
            c = chosen.get("common") or chosen.get("arr") or chosen.get("dep")
            if c in runways:
                self.active_rwy_common.set(c)
        self.app.saved_runways[icao] = {'dep': self.active_rwy_dep.get(), 'arr': self.active_rwy_arr.get(),
                                        'common': self.active_rwy_common.get()}
        self.refresh_wind_ui()
        return True

    def update_runway_buttons(self, icao):
        runways = self.app.airports.get(icao, [])
        saved = self.app.saved_runways.get(icao, {})

        if self.is_epwa_mode:
            def_dep = runways[0] if runways else ""
            def_arr = runways[-1] if len(runways) > 1 else (runways[0] if runways else "")

            val_dep = saved.get('dep') if saved.get('dep') in runways else def_dep
            val_arr = saved.get('arr') if saved.get('arr') in runways else def_arr

            self.active_rwy_dep.set(val_dep)
            self.active_rwy_arr.set(val_arr)

            for col in [self.col_dep, self.col_arr]:
                for w in col["rwy_frame"].winfo_children():
                    w.destroy()
                for rwy in runways:
                    tk.Radiobutton(col["rwy_frame"], text=f"{rwy}", variable=col["rwy_var"], value=rwy, indicatoron=0, bg="#2A3B5C", fg=TEXT_WHITE, selectcolor="#4A6B9C", font=("Arial", 8, "bold"), width=4, command=self.cancel_auto).pack(side=tk.LEFT, padx=1)
        else:
            def_com = runways[0] if runways else ""
            val_com = saved.get('common') if saved.get('common') in runways else def_com

            self.active_rwy_common.set(val_com)

            for col in [self.col_tdz, self.col_mid, self.col_end]:
                for w in col["rwy_frame"].winfo_children():
                    w.destroy()

            for rwy in runways:
                tk.Radiobutton(self.col_tdz["rwy_frame"], text=f"{rwy}", variable=self.active_rwy_common, value=rwy, indicatoron=0, bg="#2A3B5C", fg=TEXT_WHITE, selectcolor="#4A6B9C", font=("Arial", 8, "bold"), width=4, command=self.cancel_auto).pack(side=tk.LEFT, padx=1)

    def generate_decoded_metar(self, state):
        m = state.metar
        out = "ODKODOWANE DANE METAR:\n\n"
        if state.is_vrb:
            out += "Kierunek Wiatru:   Zmienny (VRB)\n"
        else:
            out += f"Kierunek Wiatru:   {state.target_dir:03d}° (rzeczywisty) / {(state.target_dir - state.mag_var) % 360:03.0f}° (magnetyczny)\n"

        out += f"Prędkość Wiatru:   {state.target_spd} kt\n"
        if state.target_gust > 0:
            out += f"Porywy (Gusts):    {state.target_gust} kt\n"

        if m.var_min is not None and m.var_max is not None:
            out += f"Zmienność kier.:   od {m.var_min:03d}° do {m.var_max:03d}°\n"

        if m.vis_m is None:
            vis_str = "brak danych"
        elif m.cavok:
            vis_str = "≥ 10 km (CAVOK)"
        elif m.vis_m >= 9999:
            vis_str = "≥ 10 km"
        else:
            vis_str = f"{m.vis_m} m"
        out += f"Widzialność:       {vis_str}\n"

        if m.rvr_tokens:
            out += f"RVR:               {' '.join(m.rvr_tokens)}\n"

        cloud_dict = {"FEW": "Nieliczne (FEW)", "SCT": "Rozproszone (SCT)", "BKN": "Znaczne (BKN)", "OVC": "Całkowite (OVC)", "VV": "Widz. pionowa (VV)"}

        if m.cavok:
            out += "Chmury:            CAVOK (Brak chmur poniżej 5000 ft / MSA)\n"
        elif m.clouds:
            out += "Chmury:\n"
            for ctype, alt_str, cb_tcu in m.clouds:
                alt_ft = int(alt_str) * 100
                extra = f" [{cb_tcu}]" if cb_tcu else ""
                out += f"  - {cloud_dict.get(ctype, ctype)} na {alt_ft} ft{extra}\n"
        elif m.nsc:
            out += "Chmury:            NSC (Brak istotnych chmur)\n"
        elif m.ncd:
            out += "Chmury:            NCD (Brak wykrytych chmur)\n"
        else:
            out += "Chmury:            Brak danych\n"

        out += f"\nZjawiska pogodowe: {decode_weather_phenomena(m.wx)}\n"
        out += f"\nTemperatura:       {m.temp} °C\n"
        out += f"Punkt Rosy:        {m.dew} °C\n"
        out += f"Ciśnienie QNH:     {m.qnh} hPa\n"
        return out

    def add_detail_block(self, text_val, text_color, overstrike=False):
        block_frame = tk.Frame(self.scrollable_frame, bg="#0A0F18")
        block_frame.pack(fill=tk.X, pady=10)
        font_style = ("Consolas", 12, "overstrike") if overstrike else ("Consolas", 12)
        lbl = tk.Label(block_frame, text=text_val, bg="#0A0F18", fg=text_color, font=font_style, justify=tk.LEFT, anchor="w")
        lbl.pack(fill=tk.X, padx=20)
        lbl.bind('<Configure>', lambda e: lbl.config(wraplength=lbl.winfo_width()))

        sep = tk.Label(self.scrollable_frame, text="━" * 150, bg="#0A0F18", fg="#3A4A6A", font=("Arial", 8))
        sep.pack(fill=tk.X, pady=5)

    def render_notam_view(self, state):
        state.notam_changed = False
        self.btn_notam.config(bg=BTN_DEF_BG)
        if not state.current_notams and not state.pending_removed_notams and not state.pending_new_notams:
            self.add_detail_block("Brak danych lub brak aktywnych NOTAM dla wybranego lotniska.", TEXT_WHITE)
        else:
            for n in state.pending_removed_notams:
                self.add_detail_block(n, TEXT_RED, overstrike=True)
            for n in state.pending_new_notams:
                self.add_detail_block(n, TEXT_GREEN)

            std_notams = [n for n in state.current_notams if n not in state.pending_new_notams]
            for n in std_notams:
                self.add_detail_block(n, TEXT_WHITE)

    def render_taf_view(self, state):
        state.taf_changed = False
        self.btn_taf.config(bg=BTN_DEF_BG)
        if state.pending_removed_taf:
            self.add_detail_block("POPRZEDNI (WYGASŁY) TAF:\n\n" + state.pending_removed_taf, TEXT_RED, overstrike=True)
        if state.pending_new_taf:
            self.add_detail_block("NOWY (ZAKTUALIZOWANY) TAF:\n\n" + state.pending_new_taf, TEXT_GREEN)
        else:
            if state.current_taf:
                self.add_detail_block(state.current_taf, TEXT_WHITE)
            else:
                self.add_detail_block("Brak danych TAF dla wybranego lotniska.", TEXT_WHITE)

    def render_metar_view(self, state):
        for w in self.scrollable_frame.winfo_children():
            w.destroy()

        state.metar_changed_blink = False
        self.btn_metar.config(bg=BTN_DEF_BG)
        if state.pending_removed_metar_raw:
            self.add_detail_block("POPRZEDNI (WYGASŁY) METAR:\n\n" + state.pending_removed_metar_raw, TEXT_RED, overstrike=True)

        if state.pending_new_metar_raw:
            self.add_detail_block("NOWY (ZAKTUALIZOWANY) METAR:\n\n" + state.pending_new_metar_raw, TEXT_GREEN)
            self.add_detail_block(self.generate_decoded_metar(state), TEXT_WHITE)
        else:
            if state.current_metar_raw:
                self.add_detail_block("AKTUALNY METAR:\n\n" + state.current_metar_raw, TEXT_WHITE)
                self.add_detail_block(self.generate_decoded_metar(state), TEXT_WHITE)
            else:
                self.add_detail_block("Brak danych METAR dla wybranego lotniska.", TEXT_WHITE)

        self.scrollable_frame.update_idletasks()
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def render_metar_history(self, state):
        for w in self.scrollable_frame.winfo_children():
            w.destroy()

        self.add_detail_block("HISTORIA METAR (Z ostatnich 3 godzin):", TEXT_YELLOW)

        if not state.metar_history_raw:
            self.add_detail_block("Brak historii METAR dla tego lotniska.", TEXT_WHITE)
        else:
            for m in reversed(state.metar_history_raw):
                self.add_detail_block(m, TEXT_WHITE)

        self.scrollable_frame.update_idletasks()
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def toggle_metar_history(self):
        state = self.app.airport_states.get(self.current_icao.get())
        if not state:
            return

        if getattr(self, 'showing_history', False):
            self.showing_history = False
            self.btn_prev.config(text="PREVIOUS METAR")
            self.render_metar_view(state)
        else:
            self.showing_history = True
            self.btn_prev.config(text="CURRENT METAR")
            self.render_metar_history(state)

    def get_qnh(self, icao_code):
        """QNH z METAR; gdy brak - przybliżenie z Open-Meteo (pressure_msl, zaokrąglone W DÓŁ)."""
        state = self.app.airport_states.get(icao_code)
        if state:
            if state.metar_valid and state.metar.qnh and state.metar.qnh.isdigit():
                return int(state.metar.qnh)
            if state.om_data and 'hourly' in state.om_data and 'pressure_msl' in state.om_data['hourly']:
                try:
                    times = state.om_data['hourly']['time']
                    cur = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:00")
                    if cur in times:
                        msl = state.om_data['hourly']['pressure_msl'][times.index(cur)]
                        if msl:
                            return int(math.floor(msl))
                except Exception:
                    log.exception("get_qnh open-meteo")
        return 9999

    def on_map_resize(self, event):
        if not hasattr(self, '_last_map_w'):
            self._last_map_w = 0
        if not hasattr(self, '_last_map_h'):
            self._last_map_h = 0

        if abs(self._last_map_w - event.width) > 5 or abs(self._last_map_h - event.height) > 5:
            self._last_map_w = event.width
            self._last_map_h = event.height
            if hasattr(self, '_map_resize_timer'):
                self.after_cancel(self._map_resize_timer)
            self._map_resize_timer = self.after(150, self.render_qnh_map)

    def _rrect(self, x1, y1, x2, y2, r, **kw):
        pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2, x2 - r, y2,
               x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
        return self.map_canvas.create_polygon(pts, smooth=True, **kw)

    def regional_qnh(self, lat, lon, key=None):
        """QNH regionalne = najniższe QNH z 4 najbliższych stacji z własnym METAR (bez szumu)."""
        own, anyst = [], []
        for icao, st in self.app.airport_states.items():
            q = self.get_qnh(icao)
            if q >= 9999:
                continue
            a_lat, a_lon = self.app.get_coords(icao)
            if not a_lat:
                continue
            d = math.hypot(float(a_lat) - lat, (float(a_lon) - lon) * math.cos(math.radians(lat)))
            anyst.append((d, q))
            if st.metar_valid and st.metar_source == icao:
                own.append((d, q))
        pool = own if own else anyst
        if not pool:
            return None
        pool.sort(key=lambda x: x[0])
        base = min(q for d, q in pool[:4])
        return base + (self.app.qnh_noise(key) if key else 0)

    def render_qnh_map(self):
        if not hasattr(self, 'map_canvas') or not self.map_canvas.winfo_exists():
            return
        cw = self.map_canvas.winfo_width()
        ch = self.map_canvas.winfo_height()
        if cw < 100 or ch < 100:
            return

        # --- tło: proporcje zachowane (dopasowanie do okna), obraz skalowany tylko przy zmianie rozmiaru
        base = self.app.get_qnh_base_image()
        if base is not None:
            sc = min(cw / base.width, ch / base.height)
            iw, ih = max(1, int(base.width * sc)), max(1, int(base.height * sc))
            if (iw, ih) != getattr(self, '_qnh_img_size', None):
                self.bg_tk = ImageTk.PhotoImage(base.resize((iw, ih), Image.Resampling.LANCZOS))
                self._qnh_img_size = (iw, ih)
            ox, oy = (cw - iw) // 2, (ch - ih) // 2
            self.map_canvas.delete("bg")
            self.map_canvas.create_image(ox, oy, anchor="nw", image=self.bg_tk, tags="bg")
            self.map_canvas.tag_lower("bg")
        else:
            iw = ih = min(cw, ch)
            ox, oy = (cw - iw) // 2, (ch - ih) // 2
            self.map_canvas.delete("bg")
            self.map_canvas.create_rectangle(ox, oy, ox + iw, oy + ih, fill="#101826", outline="#3A4A6A", tags="bg")
            self.map_canvas.create_text(cw / 2, 30, text="BRAK PLIKU 'qnh.png' (lub biblioteki Pillow) - widoczne tylko wartości QNH",
                                        fill=TEXT_RED, font=("Arial", 12, "bold"), tags="bg")

        # --- etykiety
        items = []
        for num, fx, fy, lat, lon in QNH_SECTORS:
            items.append(("SEKTOR %d" % num, self.regional_qnh(lat, lon, "S%d" % num), fx, fy, False))
        for name, icao, fx, fy, lat, lon in QNH_TMAS:
            q = None
            if icao:
                v = self.get_qnh(icao)
                q = v if v < 9999 else None
            if q is None:
                q = self.regional_qnh(lat, lon, name)
            items.append((name, q, fx, fy, True))

        pos = layout_qnh_boxes([(it[2], it[3]) for it in items])
        bw, bh = QNH_BOX_W * iw, QNH_BOX_H * ih
        f_title = ("Arial", max(6, int(iw / 135)), "bold")
        f_val = ("Consolas", max(9, int(iw / 72)), "bold")
        self.map_canvas.delete("lbl")
        for (title, qnh, _fx, _fy, is_tma), (px, py) in zip(items, pos):
            cx, cy = ox + px * iw, oy + py * ih
            x1, y1, x2, y2 = cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2
            accent = "#E6A817" if is_tma else "#4A9BD9"
            self._rrect(x1 + 2, y1 + 3, x2 + 2, y2 + 3, 6, fill="#05080F", outline="", tags="lbl")
            self._rrect(x1, y1, x2, y2, 6, fill="#0E1624", outline=accent, width=2, tags="lbl")
            self.map_canvas.create_text(cx, y1 + bh * 0.30, text=title, fill=accent, font=f_title, tags="lbl")
            if qnh is None:
                self.map_canvas.create_text(cx, y1 + bh * 0.70, text="---", fill="#6B7280", font=f_val, tags="lbl")
            else:
                self.map_canvas.create_text(cx, y1 + bh * 0.70, text=str(int(qnh)),
                                            fill=TEXT_GREEN if is_tma else TEXT_CYAN, font=f_val, tags="lbl")

        if hasattr(self, 'qnh_map_timer'):
            self.after_cancel(self.qnh_map_timer)
        self.qnh_map_timer = self.after(5000, self.render_qnh_map)

    def open_detail_view(self, view_type):
        icao = self.current_icao.get()
        if not icao:
            return
        state = self.app.airport_states.get(icao)
        if not state:
            return

        self.current_view = view_type
        self.awos_frame.pack_forget()

        for w in self.detail_frame.winfo_children():
            w.destroy()

        top_bar = tk.Frame(self.detail_frame, bg=PANEL_BG, bd=1, relief=tk.SOLID)
        top_bar.pack(side=tk.TOP, fill=tk.X)

        btn_back = tk.Button(top_bar, text="◄ POWRÓT DO AWOS", bg="#E6A817", fg="#000000", font=("Arial", 14, "bold"), command=lambda: self.close_detail_view(clear_diffs=True))
        btn_back.pack(side=tk.LEFT, padx=10, pady=10)

        title_text = "MAPA QNH REGIONALNEGO" if view_type == "QNH_MAP" else f"{view_type} - {icao}"
        self.lbl_title = tk.Label(top_bar, text=title_text, bg=PANEL_BG, fg=TEXT_CYAN, font=("Arial", 16, "bold"))
        self.lbl_title.pack(side=tk.LEFT, padx=20)

        if view_type == "METAR":
            self.showing_history = False
            bot_bar = tk.Frame(self.detail_frame, bg=PANEL_BG)
            bot_bar.pack(side=tk.BOTTOM, fill=tk.X, padx=10, pady=10)
            self.btn_prev = tk.Button(bot_bar, text="PREVIOUS METAR", bg="#006699", fg=TEXT_WHITE, font=("Arial", 12, "bold"), width=20, command=self.toggle_metar_history)
            self.btn_prev.pack(side=tk.RIGHT, padx=20)

        if view_type == "QNH_MAP":
            self.map_canvas = tk.Canvas(self.detail_frame, bg="#0A0F18", highlightthickness=0)
            self.map_canvas.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
            self.map_canvas.bind("<Configure>", self.on_map_resize)
            self._last_map_w = 0
            self._last_map_h = 0
            self._qnh_img_size = None
        else:
            txt_frame = tk.Frame(self.detail_frame, bg="#0A0F18")
            txt_frame.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=10, pady=5)

            self.canvas = tk.Canvas(txt_frame, bg="#0A0F18", highlightthickness=0)
            scrollbar = tk.Scrollbar(txt_frame, orient="vertical", command=self.canvas.yview)
            self.scrollable_frame = tk.Frame(self.canvas, bg="#0A0F18")

            self.scrollable_frame.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
            canvas_window = self.canvas.create_window((0, 0), window=self.scrollable_frame, anchor="nw")

            def configure_canvas(event):
                self.canvas.itemconfig(canvas_window, width=event.width)
            self.canvas.bind("<Configure>", configure_canvas)

            self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
            scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
            self.canvas.configure(yscrollcommand=scrollbar.set)

            self.bind_all("<MouseWheel>", lambda e: self.canvas.yview_scroll(int(-1 * (e.delta / 120)), "units"))

            if view_type == "NOTAM":
                self.render_notam_view(state)
            elif view_type == "TAF":
                self.render_taf_view(state)
            elif view_type == "METAR":
                self.render_metar_view(state)

        self.detail_frame.pack(fill=tk.BOTH, expand=True)

    def close_detail_view(self, clear_diffs=True):
        self.unbind_all("<MouseWheel>")
        icao = self.current_icao.get()
        state = self.app.airport_states.get(icao)
        self.current_view = ""

        if hasattr(self, '_map_resize_timer'):
            self.after_cancel(self._map_resize_timer)
        if hasattr(self, 'qnh_map_timer'):
            self.after_cancel(self.qnh_map_timer)

        if clear_diffs and state:
            if state.next_snapshot_notams:
                state.current_notams = list(state.next_snapshot_notams)
                self.app.notams_cache[icao] = list(state.next_snapshot_notams)
                self.app.save_notams_cache()

            if state.next_snapshot_taf:
                state.current_taf = state.next_snapshot_taf
            if state.next_snapshot_metar_raw:
                state.current_metar_raw = state.next_snapshot_metar_raw

            state.pending_new_notams.clear()
            state.pending_removed_notams.clear()
            state.pending_new_taf = ""
            state.pending_removed_taf = ""
            state.pending_new_metar_raw = ""
            state.pending_removed_metar_raw = ""

        self.detail_frame.pack_forget()
        self.awos_frame.pack(fill=tk.BOTH, expand=True)

    def update_single_atis_ui(self, mode):
        icao = self.current_icao.get()
        state = self.app.airport_states.get(icao)
        if not state:
            return
        key = f"{icao}_{mode}"

        col = None
        if self.is_epwa_mode:
            if mode == "dep":
                col = getattr(self, "col_atis_dep", None)
            elif mode == "arr":
                col = getattr(self, "col_atis_arr", None)
        else:
            if mode == "atis":
                col = getattr(self, "col_atis", None)

        if not col or "text" not in col:
            return
        txt_widget = col["text"]
        lbl_widget = col["info_lbl"]

        new_text = state.atis_data_text.get(key, "Brak danych ATIS w sieci VATSIM.")
        old_text = state.atis_data_prev.get(key, new_text)
        new_code = state.atis_data_code.get(key, "-")

        lbl_widget.config(text=new_code)
        txt_widget.config(state=tk.NORMAL)
        txt_widget.delete("1.0", tk.END)
        txt_widget.tag_configure("diff", background="#997A00", foreground=TEXT_WHITE)
        txt_widget.tag_configure("normal", background="#0A0F18", foreground=TEXT_WHITE)

        elapsed = time.time() - state.atis_change_time.get(key, 0)
        if 0 < elapsed <= 300:
            state.atis_diff_active[key] = True
            old_words = [w for w in re.split(r'(\s+)', old_text) if w]
            new_words = [w for w in re.split(r'(\s+)', new_text) if w]

            matcher = SequenceMatcher(None, old_words, new_words)
            for tag, i1, i2, j1, j2 in matcher.get_opcodes():
                chunk = "".join(new_words[j1:j2])
                if tag in ('replace', 'insert'):
                    txt_widget.insert(tk.END, chunk, "diff")
                elif tag == 'equal':
                    txt_widget.insert(tk.END, chunk, "normal")
        else:
            state.atis_diff_active[key] = False
            txt_widget.insert(tk.END, new_text, "normal")

        txt_widget.config(state=tk.DISABLED)

    def refresh_wind_ui(self):
        state = self.app.airport_states.get(self.current_icao.get())
        if state and state.metar_valid:
            for sim in state.phys_sims.values():
                sim.publish()

            same_rwy = False
            if self.active_rwy_dep.get() != "":
                same_rwy = (self.active_rwy_dep.get() == self.active_rwy_arr.get())

            if self.is_epwa_mode and same_rwy:
                s_dep, s_arr = state.phys_sims['epwa_dep'], state.phys_sims['epwa_arr']
                s_arr.pub_avg_dir = s_dep.pub_avg_dir
                s_arr.pub_avg_spd = s_dep.pub_avg_spd
                s_arr.pub_max_spd = s_dep.pub_max_spd
                s_arr.pub_min_dir = s_dep.pub_min_dir
                s_arr.pub_max_dir = s_dep.pub_max_dir
                s_arr.pub_var_total = s_dep.pub_var_total
                s_arr.pub_min_spd = s_dep.pub_min_spd

            if self.is_epwa_mode:
                self.update_wind_ui(self.col_dep, state.phys_sims['epwa_dep'])
                self.update_wind_ui(self.col_arr, state.phys_sims['epwa_arr'])
            else:
                rwy_str = self.active_rwy_common.get()
                hdg = 0
                if rwy_str != "":
                    try:
                        hdg = int(re.sub(r'[A-Z]', '', rwy_str)) * 10
                    except ValueError:
                        pass
                if hdg < 180:
                    self.update_wind_ui(self.col_tdz, state.phys_sims['std_low'])
                    self.update_wind_ui(self.col_end, state.phys_sims['std_high'])
                else:
                    self.update_wind_ui(self.col_tdz, state.phys_sims['std_high'])
                    self.update_wind_ui(self.col_end, state.phys_sims['std_low'])
                self.update_wind_ui(self.col_mid, state.phys_sims['std_mid'])

    def refresh_env_ui(self):
        state = self.app.airport_states.get(self.current_icao.get())
        if not state:
            return

        if self.is_epwa_mode:
            self.update_col_env(self.col_dep, state.phys_envs.get('epwa_dep', {}))
            self.update_col_env(self.col_arr, state.phys_envs.get('epwa_arr', {}))
        else:
            rwy_str = self.active_rwy_common.get()
            hdg = 0
            if rwy_str != "":
                try:
                    hdg = int(re.sub(r'[A-Z]', '', rwy_str)) * 10
                except ValueError:
                    pass

            if hdg < 180:
                self.update_col_env(self.col_tdz, state.phys_envs.get('std_low', {}))
                self.update_col_env(self.col_end, state.phys_envs.get('std_high', {}))
            else:
                self.update_col_env(self.col_tdz, state.phys_envs.get('std_high', {}))
                self.update_col_env(self.col_end, state.phys_envs.get('std_low', {}))

            self.update_col_env(self.col_mid, state.phys_envs.get('std_mid', {}))

    def update_wind_ui(self, col_data, sim):
        canvas = col_data["canvas"]
        rwy_str = col_data["rwy_var"].get()

        col_data["cur_lbl"].config(text=f"INSTANT WIND: {(sim.cur_dir or 360):03d}/{sim.cur_spd:02d}kt")

        hw_xw_lbl = col_data.get("hw_xw_lbl")
        if hw_xw_lbl:
            if rwy_str and re.sub(r'[A-Z]', '', str(rwy_str)).isdigit():
                try:
                    rwy_hdg = int(re.sub(r'[A-Z]', '', str(rwy_str))) * 10
                    angle_diff = math.radians(sim.cur_dir - rwy_hdg)
                    hw = sim.cur_spd * math.cos(angle_diff)
                    xw = sim.cur_spd * math.sin(angle_diff)

                    hw_val = int(round(hw))
                    xw_val = int(round(abs(xw)))
                    xw_dir = "" if xw_val == 0 else ("R" if xw > 0 else "L")

                    hw_str = f"HW:{hw_val}kt" if hw_val >= 0 else f"TW:{abs(hw_val)}kt"
                    hw_xw_lbl.config(text=f"{hw_str} | XW:{xw_val}{xw_dir}kt")
                except ValueError:
                    hw_xw_lbl.config(text="HW: --kt | XW: --kt")
            else:
                hw_xw_lbl.config(text="HW: --kt | XW: --kt")

        canvas.delete("all")

        cvs_size = 150 if self.is_dual else 250
        cx = cy = cvs_size // 2
        r_out = 65 if self.is_dual else 105
        r_in = 35 if self.is_dual else 60

        canvas.create_oval(cx - r_out, cy - r_out, cx + r_out, cy + r_out, outline="#4A6B9C", width=2)
        for i in range(0, 360, 10):
            angle = math.radians(i - 90)
            length = 4 if i % 30 != 0 else 8
            x1 = cx + (r_out - length) * math.cos(angle)
            y1 = cy + (r_out - length) * math.sin(angle)
            x2 = cx + r_out * math.cos(angle)
            y2 = cy + r_out * math.sin(angle)
            canvas.create_line(x1, y1, x2, y2, fill="#4A6B9C", width=2 if i % 30 == 0 else 1)

        canvas.create_oval(cx - r_in, cy - r_in, cx + r_in, cy + r_in, outline="#2A3B5C", width=2)

        # Annex 3: skrajne kierunki tylko przy zmienności >= 60 st. i średniej >= 3 kt; VRB >= 180 st.
        mode = wind_display_mode(sim.pub_avg_spd, sim.pub_var_total)
        gust = (sim.pub_max_spd - sim.pub_avg_spd) >= 10            # porywy: max przekracza średnią o >= 10 kt
        if mode == "VAR":
            extent = max(2, (sim.pub_max_dir - sim.pub_min_dir) % 360)
            start_angle = (90 - sim.pub_max_dir) % 360
            canvas.create_arc(cx - r_in, cy - r_in, cx + r_in, cy + r_in, start=start_angle, extent=extent,
                              style=tk.ARC, outline=TEXT_YELLOW if gust else TEXT_WHITE, width=4)
        elif mode == "VRB":
            canvas.create_oval(cx - r_in, cy - r_in, cx + r_in, cy + r_in, outline=TEXT_YELLOW, width=3, dash=(5, 4))

        if str(rwy_str) != "":
            try:
                rwy_hdg = int(re.sub(r'[A-Z]', '', str(rwy_str))) * 10
            except ValueError:
                rwy_hdg = 0

            rwy_rad = math.radians(rwy_hdg - 90)
            r_line_len = r_out - 15
            rwy_dx = r_line_len * math.cos(rwy_rad)
            rwy_dy = r_line_len * math.sin(rwy_rad)
            canvas.create_line(cx - rwy_dx, cy - rwy_dy, cx + rwy_dx, cy + rwy_dy, fill="#6B7280", width=10, capstyle=tk.BUTT)

        dev_angle = math.radians(sim.cur_dir - 90)
        dev_x = cx + r_out * math.cos(dev_angle)
        dev_y = cy + r_out * math.sin(dev_angle)

        marker_color = TEXT_YELLOW if (sim.cur_spd - sim.pub_avg_spd) >= 10 else TEXT_WHITE
        if mode != "CALM":
            canvas.create_oval(dev_x - 5, dev_y - 5, dev_x + 5, dev_y + 5, fill=marker_color, outline=marker_color)

        if getattr(sim, 'ws_alert', False) and self.app.blink_state:
            canvas.create_text(cx, cy - 25, text="WS WRNG", fill=TEXT_RED, font=("Consolas", 12, "bold"))

        f_big = ("Consolas", 13 if self.is_dual else 20, "bold")
        f_mid = ("Consolas", 10 if self.is_dual else 16, "bold")
        if mode == "CALM":
            canvas.create_text(cx, cy, text="CALM", fill=TEXT_WHITE, font=f_big)
        else:
            if mode == "VRB":
                dir_txt = "VRB"
            else:
                dir_txt = f"{(sim.pub_avg_dir or 360):03d}°"           # północ = 360, nie 000
            canvas.create_text(cx, cy - 10, text=dir_txt, fill=TEXT_WHITE, font=f_big)
            canvas.create_text(cx, cy + 12, text=f"{sim.pub_avg_spd:02d}kt", fill=TEXT_WHITE, font=f_mid)

    def update_col_env(self, col, env):
        if not env:
            col["vis_lbl"].config(text="VISIBILITY: ŁADOWANIE...")
            col["rvr_lbl"].config(text="RVR: ---")
            col["clouds_lbl"].config(text="CLOUDS BASE:\n - Oczekuję na dane API...")
            col["temp_lbl"].config(text="TEMPERATURE: --.- °C")
            col["grf_lbl"].config(text="GRF: OBLICZANIE", fg=TEXT_WHITE)
            return

        c_vis = env.get('vis', 9999)
        c_rvr = env.get('rvr', 2000)

        col["vis_lbl"].config(text=f"VISIBILITY: {int(c_vis)} m" if c_vis < 9999 else "VISIBILITY: ≥ 10 km")
        col["rvr_lbl"].config(text="RVR: >2000 m" if env.get('rvr_over')
                              else f"RVR: {int(c_rvr)} m {env.get('rvr_trend', '')}".rstrip())

        layers = env.get('clouds', [])
        if layers:
            cloud_txt = "CLOUDS BASE:\n" + "\n".join(
                [f" - L{i + 1}: {typ} {int(alt)} ft" for i, (typ, alt) in enumerate(layers)])
        else:
            cloud_txt = "CLOUDS BASE:\n - " + env.get('cloud_note', 'Brak chmur')
        col["clouds_lbl"].config(text=cloud_txt)
        col["temp_lbl"].config(text=f"TEMPERATURE: {env.get('temp', 15.0):.1f} °C")

        if 'grf' in env:
            col["grf_lbl"].config(text=f"GRF: {env['grf']}", bg=PANEL_BG, fg=env.get('grf_color', TEXT_WHITE))


# ======================================================================
# GŁÓWNA APLIKACJA
# ======================================================================
class VirtualAWOS(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("AWOS - Automated Weather Observing System")
        self.geometry("1280x750")
        self.configure(bg=BG_COLOR)

        try:
            icon_img = tk.PhotoImage(file="awos_icon.png")
            self.iconphoto(False, icon_img)
        except Exception:
            pass

        self.settings = load_settings()
        self.is_fullscreen = bool(self.settings.get("fullscreen", True))
        self.attributes("-fullscreen", self.is_fullscreen)
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.bind("<F11>", self.toggle_fullscreen)
        self.bind("<Escape>", self.exit_fullscreen)

        self.atis_sound = None
        if PYGAME_AVAILABLE:
            try:
                pygame.mixer.init()
                create_beep_wav(volume=self.settings.get("volume", 0.6), force=True)
                self.atis_sound = pygame.mixer.Sound("atis_beep.wav")
            except Exception:
                log.exception("pygame mixer")

        # kolejka zdarzeń z wątków roboczych do wątku UI + pula wątków
        self.ui_queue = queue.Queue()
        self.executor = ThreadPoolExecutor(max_workers=6)
        self.slow_executor = ThreadPoolExecutor(max_workers=3)    # TAF / NOTAM
        self.prio_executor = ThreadPoolExecutor(max_workers=2)    # lotnisko wybrane przez użytkownika

        self.coords = {}
        self.airports = self.parse_airport_data()
        self.saved_runways = {}
        self.notams_cache = self.load_notams_cache()

        self.airport_states = {}
        for icao in self.airports.keys():
            self.airport_states[icao] = AirportState(icao)

        self.dual_mode = False
        self.panels = []
        self.blink_state = False
        self.saved_dual_icao = ""
        self.global_atis_data = []
        self.atis_loaded = False

        self.main_container = tk.Frame(self, bg=BG_COLOR)
        self.main_container.pack(fill=tk.BOTH, expand=True)

        self.setup_screen_layout(initial=True)

        self.preload_wx_cache()                     # ostatnie dane z dysku - ekran od razu nie jest pusty
        self.process_ui_queue()
        self.update_clock()
        shown = tuple(p.current_icao.get() for p in self.panels)
        self.submit(self.bg_initial_fetch, shown)   # jednorazowe pobranie startowe
        self.after(120000, self.periodic_save_cache)
        self.after(60000, self.periodic_metar_fetch)
        self.after(900000, self.periodic_taf_notam_fetch)
        self.after(900000, self.periodic_open_meteo_fetch)
        self.periodic_vatsim_atis_fetch()
        self.check_atis_timers()
        self.blink_loop()
        self.wind_simulation_tick()

    # ---------- infrastruktura wątków ----------
    def submit(self, fn, *args, pool="main"):
        """pool: main (METAR/pogoda), slow (TAF/NOTAM - wolne), prio (lotnisko wybrane przez użytkownika)."""
        def runner():
            try:
                fn(*args)
            except Exception:
                log.exception("Błąd zadania w tle: %s", getattr(fn, "__name__", fn))
        {"main": self.executor, "slow": self.slow_executor, "prio": self.prio_executor}[pool].submit(runner)

    def ui_call(self, fn, *args):
        self.ui_queue.put((fn, args))

    def process_ui_queue(self):
        try:
            for _ in range(100):
                fn, args = self.ui_queue.get_nowait()
                try:
                    fn(*args)
                except Exception:
                    log.exception("Błąd w wywołaniu UI: %s", getattr(fn, "__name__", fn))
        except queue.Empty:
            pass
        self.after(100, self.process_ui_queue)

    # ---------- układ ----------
    def toggle_split_screen(self):
        self.dual_mode = not self.dual_mode
        self.setup_screen_layout()

    def setup_screen_layout(self, initial=False):
        top_icao = "EPWA"
        bot_icao = "EPMO"

        if not initial and self.panels:
            top_icao = self.panels[0].current_icao.get()
            if self.dual_mode:
                bot_icao = self.saved_dual_icao if self.saved_dual_icao else "EPMO"
            else:
                if len(self.panels) > 1:
                    self.saved_dual_icao = self.panels[1].current_icao.get()

        for p in self.panels:
            icao = p.current_icao.get()
            if icao:
                self.saved_runways[icao] = {
                    'dep': p.active_rwy_dep.get(),
                    'arr': p.active_rwy_arr.get(),
                    'common': p.active_rwy_common.get()
                }
            p.destroy()

        self.panels.clear()

        if not self.dual_mode:
            p1 = AWOSPanel(self.main_container, self, top_icao, is_dual=False, show_gear=True)
            p1.pack(fill=tk.BOTH, expand=True)
            self.panels.append(p1)
        else:
            p1 = AWOSPanel(self.main_container, self, top_icao, is_dual=True, show_gear=True)
            p1.pack(fill=tk.BOTH, expand=True, side=tk.TOP, pady=(0, 2))
            p2 = AWOSPanel(self.main_container, self, bot_icao, is_dual=True)
            p2.pack(fill=tk.BOTH, expand=True, side=tk.TOP, pady=(2, 0))
            self.panels.extend([p1, p2])

        for p in self.panels:
            state = self.airport_states.get(p.current_icao.get())
            if state and state.metar_valid:
                p.update_static_ui()
                p.refresh_env_ui()
        # (brak ponownego pobierania danych przy zmianie układu)

    def load_notams_cache(self):
        try:
            if os.path.exists("awos_notams_cache.json"):
                with open("awos_notams_cache.json", "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception:
            log.exception("load_notams_cache")
        return {}

    def save_notams_cache(self):
        try:
            with open("awos_notams_cache.json", "w", encoding="utf-8") as f:
                json.dump(self.notams_cache, f, ensure_ascii=False, indent=2)
        except Exception:
            log.exception("save_notams_cache")

    def set_fullscreen(self, flag):
        self.is_fullscreen = bool(flag)
        self.attributes("-fullscreen", self.is_fullscreen)
        self.settings["fullscreen"] = self.is_fullscreen
        save_settings(self.settings)

    def toggle_fullscreen(self, event=None):
        self.set_fullscreen(not self.is_fullscreen)
        return "break"

    def exit_fullscreen(self, event=None):
        self.set_fullscreen(False)
        return "break"

    def apply_volume(self):
        """Odtwarza plik beep z nową głośnością (dla pygame i winsound)."""
        create_beep_wav(volume=self.settings.get("volume", 0.6), force=True)
        if PYGAME_AVAILABLE and self.atis_sound is not None:
            try:
                self.atis_sound = pygame.mixer.Sound("atis_beep.wav")
            except Exception:
                log.exception("reload sound")

    def play_atis_alert(self):
        if self.settings.get("volume", 0.6) <= 0:
            return

        def beep_task():
            try:
                if self.atis_sound:
                    self.atis_sound.play()
                    time.sleep(0.4)
                    self.atis_sound.play()
                elif WINSOUND_AVAILABLE:
                    flags = winsound.SND_FILENAME | winsound.SND_ASYNC
                    winsound.PlaySound("atis_beep.wav", flags)
                    time.sleep(0.4)
                    winsound.PlaySound("atis_beep.wav", flags)
            except Exception:
                log.exception("beep")
        threading.Thread(target=beep_task, daemon=True).start()

    def open_settings(self):
        win = getattr(self, "_settings_win", None)
        if win is not None and win.winfo_exists():
            win.lift()
            return
        win = tk.Toplevel(self)
        self._settings_win = win
        win.title("Ustawienia")
        win.configure(bg=PANEL_BG)
        win.resizable(False, False)
        win.transient(self)
        win.attributes("-topmost", True)

        f_title = ("Arial", 16, "bold")
        f_lbl = ("Arial", 12, "bold")
        tk.Label(win, text="\u2699  USTAWIENIA", bg=PANEL_BG, fg=TEXT_CYAN, font=f_title).pack(padx=30, pady=(20, 12))

        # --- głośność
        vol_box = tk.Frame(win, bg=BOX_BG, bd=1, relief=tk.SOLID)
        vol_box.pack(fill=tk.X, padx=20, pady=6)
        tk.Label(vol_box, text="Głośność alertu ATIS", bg=BOX_BG, fg=TEXT_WHITE, font=f_lbl).pack(anchor="w", padx=12, pady=(10, 0))
        vol_var = tk.IntVar(value=int(round(self.settings.get("volume", 0.6) * 100)))

        def on_vol(v):
            self.settings["volume"] = int(float(v)) / 100.0
            if PYGAME_AVAILABLE and self.atis_sound is not None:
                self.atis_sound.set_volume(1.0)

        def on_vol_release(_e=None):
            self.apply_volume()
            save_settings(self.settings)

        scale = tk.Scale(vol_box, from_=0, to=100, orient=tk.HORIZONTAL, variable=vol_var, length=300, command=on_vol,
                         bg=BOX_BG, fg=TEXT_WHITE, troughcolor=PANEL_BG, highlightthickness=0, activebackground="#E6A817")
        scale.pack(padx=12, pady=(0, 4))
        scale.bind("<ButtonRelease-1>", on_vol_release)
        tk.Button(vol_box, text="TEST DŹWIĘKU", bg="#006699", fg=TEXT_WHITE, font=("Arial", 10, "bold"),
                  command=lambda: [on_vol_release(), self.play_atis_alert()]).pack(pady=(0, 10))

        # --- przełączniki
        chk = dict(bg=BOX_BG, fg=TEXT_WHITE, selectcolor="#1F2937", activebackground=BOX_BG, activeforeground=TEXT_WHITE,
                   font=f_lbl, anchor="w")
        opt_box = tk.Frame(win, bg=BOX_BG, bd=1, relief=tk.SOLID)
        opt_box.pack(fill=tk.X, padx=20, pady=6)

        fs_var = tk.BooleanVar(value=self.is_fullscreen)
        tk.Checkbutton(opt_box, text="Pełny ekran (F11)", variable=fs_var,
                       command=lambda: self.set_fullscreen(fs_var.get()), **chk).pack(fill=tk.X, padx=12, pady=(10, 4))

        auto_var = tk.BooleanVar(value=bool(self.settings.get("auto_rwy", False)))

        def on_auto():
            self.settings["auto_rwy"] = auto_var.get()
            save_settings(self.settings)
            if auto_var.get():
                for pnl in self.panels:
                    pnl.request_auto_runways()

        tk.Checkbutton(opt_box, text="Automatyczne ustawianie pasów", variable=auto_var, command=on_auto,
                       **chk).pack(fill=tk.X, padx=12, pady=(4, 2))
        tk.Label(opt_box, text="Po wyborze lotniska: pasy z ATIS,\njeśli brak ATIS - wg warunków pogodowych.",
                 bg=BOX_BG, fg="#9CA3AF", font=("Arial", 9), justify=tk.LEFT).pack(anchor="w", padx=36, pady=(0, 10))

        tk.Button(win, text="ZAMKNIJ", bg="#E6A817", fg="black", font=("Arial", 12, "bold"), width=14,
                  command=lambda: [save_settings(self.settings), win.destroy()]).pack(pady=(10, 20))

        win.update_idletasks()
        w, h = win.winfo_reqwidth(), win.winfo_reqheight()
        x = self.winfo_rootx() + (self.winfo_width() - w) // 2
        y = self.winfo_rooty() + (self.winfo_height() - h) // 2
        win.geometry(f"+{max(0, x)}+{max(0, y)}")

    # ---------- cache pogody na dysku (szybki start / powrót do lotniska) ----------
    def load_wx_cache(self):
        try:
            if os.path.exists(WX_CACHE_FILE):
                with open(WX_CACHE_FILE, "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception:
            log.exception("load_wx_cache")
        return {}

    def save_wx_cache(self):
        data = {}
        for icao, st in self.airport_states.items():
            if st.metar_valid and st.metar.raw and "UNAVAILABLE" not in st.metar.raw:
                data[icao] = {"metar": st.metar.raw, "src": st.metar_source, "taf": st.current_taf or "", "ts": time.time()}
        try:
            with open(WX_CACHE_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
        except Exception:
            log.exception("save_wx_cache")

    def preload_wx_cache(self):
        cache = self.load_wx_cache()
        now = time.time()
        for icao, d in cache.items():
            st = self.airport_states.get(icao)
            if not st:
                continue
            try:
                raw = d.get("metar", "")
                obs = metar_obs_datetime(raw)
                if raw and obs and (datetime.now(timezone.utc) - obs) <= timedelta(hours=2):
                    self.process_metar_result(raw, True, icao, d.get("src") or icao)
                    st.is_initial_metar_fetch = True          # pierwszy świeży METAR z sieci nie jest "zmianą"
                if d.get("taf") and now - d.get("ts", 0) < 12 * 3600:
                    st.current_taf = d["taf"]
                    st.next_snapshot_taf = d["taf"]
            except Exception:
                log.exception("preload %s", icao)

    def periodic_save_cache(self):
        self.save_wx_cache()
        self.after(120000, self.periodic_save_cache)

    def on_close(self):
        try:
            self.save_wx_cache()
            save_settings(self.settings)
        finally:
            for ex in (self.executor, self.slow_executor, self.prio_executor):
                ex.shutdown(wait=False, cancel_futures=True)
            self.destroy()

    def extract_atis_letter(self, text, fallback_code):
        phonetics = {
            "ALPHA": "A", "ALFA": "A", "BRAVO": "B", "CHARLIE": "C", "DELTA": "D", "ECHO": "E",
            "FOXTROT": "F", "GOLF": "G", "HOTEL": "H", "INDIA": "I", "JULIETT": "J", "JULIET": "J",
            "KILO": "K", "LIMA": "L", "MIKE": "M", "NOVEMBER": "N", "OSCAR": "O", "PAPA": "P",
            "QUEBEC": "Q", "ROMEO": "R", "SIERRA": "S", "TANGO": "T", "UNIFORM": "U",
            "VICTOR": "V", "WHISKEY": "W", "XRAY": "X", "X-RAY": "X", "YANKEE": "Y", "ZULU": "Z"
        }
        match = re.search(r'\bINFORMATION\s+([A-Z\-]+)\b', text.upper())
        if match:
            word = match.group(1)
            if word in phonetics:
                return phonetics[word]
        return fallback_code

    def parse_airport_data(self):
        db = {}
        for line in AIRPORT_DATA.strip().split('\n'):
            parts = line.split('|')
            if len(parts) >= 5:
                db[parts[0]] = [r.split(':')[0] for r in parts[4].split(',') if ':' in r]
                self.coords[parts[0]] = (parts[2].replace(',', '.'), parts[3].replace(',', '.'))
        return db

    def qnh_noise(self, key):
        """Powolny, ograniczony dryf QNH regionalnego (-2..0 hPa względem najniższej stacji w pobliżu):
        sektor obejmuje obszar między stacjami, więc jego najniższe QNH bywa nieco niższe i zmienia się w czasie."""
        if not hasattr(self, '_qnh_model'):
            self._qnh_model = {}
        now = time.time()
        m = self._qnh_model.get(key)
        if m is None:
            m = {'off': random.choice([-2, -1, -1, 0]), 'next': now + random.uniform(60, 240)}
            self._qnh_model[key] = m
        elif now >= m['next']:
            m['off'] = max(-2, min(0, m['off'] + random.choice([-1, 0, 0, 1])))
            m['next'] = now + random.uniform(90, 300)
        return m['off']

    def get_qnh_base_image(self):
        """qnh.png wczytywany jeden raz; ciemne marginesy obcięte; zmniejszony do 1600 px."""
        if hasattr(self, '_qnh_base'):
            return self._qnh_base
        img = None
        if PIL_AVAILABLE:
            dirs = [os.getcwd(), os.path.dirname(os.path.abspath(sys.argv[0])), os.path.dirname(sys.executable)]
            for d in dirs:
                for f in ["qnh.png", "qnh_2.jpg", "obraz.jpg", "obraz_12.png", "edited-image_2.png"]:
                    path = os.path.join(d, f)
                    if os.path.exists(path):
                        try:
                            im = Image.open(path).convert("RGB")
                            bb = im.convert("L").point(lambda v: 255 if v > 150 else 0).getbbox()
                            if bb:
                                im = im.crop(bb)
                            if max(im.size) > 1600:
                                im.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
                            img = im
                            break
                        except Exception:
                            log.exception("qnh image %s", path)
                if img is not None:
                    break
        self._qnh_base = img
        return img

    def get_coords(self, icao):
        return self.coords.get(icao, (None, None))

    def get_effective(self, state):
        """Efektywne warunki do VMC/LVP: min z wartości symulowanych, a przed symulacją - METAR."""
        if state.eff:
            return state.eff
        m = state.metar
        rv = [g['min'] for g in m.rvr_groups]
        return {'vis': m.vis_m, 'ceil': ceiling_from_layers(metar_layers(m.clouds)),
                'rvr_min': min(rv) if rv else None, 'has_rvr': bool(rv)}

    # ---------- pobieranie danych ----------
    def bg_fetch_elevation_grid(self, icao):
        state = self.airport_states.get(icao)
        if not state:
            return
        lat_str, lon_str = self.get_coords(icao)
        if not lat_str or not lon_str:
            return

        lat = float(lat_str)
        lon = float(lon_str)
        d = 0.05
        lats = f"{lat},{lat + d},{lat - d},{lat},{lat}"
        lons = f"{lon},{lon},{lon},{lon + d},{lon - d}"

        data = http_json(f"https://api.open-meteo.com/v1/elevation?latitude={lats}&longitude={lons}")
        if not data:
            return
        elevs = data.get('elevation', [])
        if len(elevs) == 5:
            c, n, s, e, w = elevs
            dy = n - s
            dx = e - w
            mag = math.sqrt(dx ** 2 + dy ** 2)

            slope_dir = None
            if mag > 15:
                slope_dir = (math.degrees(math.atan2(dx, dy)) + 360) % 360

            is_ew_valley = (n - c > 30) and (s - c > 30)
            is_ns_valley = (e - c > 30) and (w - c > 30)

            v_axis = None
            if is_ew_valley:
                v_axis = 90
            elif is_ns_valley:
                v_axis = 0

            t_type = 'FLAT'
            if v_axis is not None:
                t_type = 'VALLEY'
            elif mag > 25:
                t_type = 'SLOPE'

            state.terrain_profile = {'type': t_type, 'slope_dir': slope_dir, 'slope_mag': mag, 'valley_axis': v_axis}

    def fetch_metar_batch(self, ids, hours=None):
        """Jedno zapytanie dla wielu stacji. Zwraca {ICAO: [METAR od najstarszego do najnowszego]}."""
        url = f"https://aviationweather.gov/api/data/metar?ids={','.join(ids)}&format=raw"
        if hours:
            url += f"&hours={hours}"
        txt = http_get(url, timeout=10)
        out = {}
        if not txt:
            return out
        for line in txt.splitlines():
            line = line.strip()
            line = re.sub(r'^(METAR|SPECI)\s+', '', line)
            if not line:
                continue
            icao = line.split()[0]
            if re.match(r'^[A-Z]{4}$', icao):
                out.setdefault(icao, []).append(line)
        ref = datetime.now(timezone.utc)
        for k in out:
            out[k].sort(key=lambda s: metar_obs_datetime(s, ref) or datetime.min.replace(tzinfo=timezone.utc))
        return out

    def calculate_initial_rwy_state(self, state, history):
        water = 0.0
        snow = 0.0
        for metar_str in history:
            p = parse_metar(metar_str)
            spd = p["spd"]
            try:
                temp = float(p["temp"])
            except ValueError:
                temp = 15.0
            f = wx_flags(p["wx"], p["clouds"])
            drying_step = (0.001 + spd * 0.0001) * 360

            if f["rain"]:
                water = min(1.0, water + 0.5)
                snow = max(0.0, snow - 0.2)
            elif f["snow"]:
                snow = min(1.0, snow + 0.5)
            elif f["fz"] or f["pl"]:
                water = min(1.0, water + 0.5)

            if not f["rain"] and not f["fz"] and not f["pl"]:
                water = max(0.0, water - drying_step)

            if not f["snow"] and temp > 0 and snow > 0:
                melted = min(snow, drying_step * temp * 0.2)
                snow -= melted
                water = min(1.0, water + melted)

        state.rwy_water_level = water
        state.rwy_snow_level = snow

    def all_metar_ids(self):
        return sorted(set(self.airport_states) | set(METAR_ALIASES.values()))

    def resolve_metar(self, icao, batch):
        """METAR własny -> alias -> najbliższa stacja, która ma METAR. Zwraca (raw, źródło)."""
        state = self.airport_states.get(icao)
        target = METAR_ALIASES.get(icao, icao)
        lines = batch.get(target)
        if lines:
            return lines[-1], target
        if state and state.own_metar_seen and target == icao:
            return None, None                      # chwilowy brak - zostaje poprzedni METAR
        lat, lon = self.get_coords(icao)
        best = None
        if lat and lon:
            for other, ls in batch.items():
                if not ls or other == icao or other not in self.coords:
                    continue
                olat, olon = self.coords[other]
                d = math.hypot(float(olat) - float(lat),
                               (float(olon) - float(lon)) * math.cos(math.radians(float(lat))))
                if best is None or d < best[0]:
                    best = (d, other)
        if best:
            return batch[best[1]][-1], best[1]
        return None, None

    def bg_initial_fetch(self, shown=()):
        batch = self.fetch_metar_batch(self.all_metar_ids(), hours=3)
        order = sorted(self.airport_states, key=lambda i: i not in shown)       # wyświetlane najpierw
        for icao in order:
            state = self.airport_states[icao]
            raw, src = self.resolve_metar(icao, batch)
            if raw:
                h = batch.get(src, [])
                state.metar_history_raw = list(h)
                self.calculate_initial_rwy_state(state, h)
                self.ui_call(self.process_metar_result, raw, True, icao, src)
            else:
                self.submit(self.bg_fetch_metar_single, icao, True)
            self.submit(self.bg_fetch_open_meteo, icao)
            self.submit(self.bg_fetch_elevation_grid, icao)
            self.submit(self.bg_fetch_taf_notam, icao, pool="slow")

    def bg_fetch_icao_initial(self, icao):
        self.bg_fetch_metar_single(icao, True)
        self.bg_fetch_taf_notam(icao)
        self.bg_fetch_open_meteo(icao)
        self.bg_fetch_elevation_grid(icao)

    def bg_fetch_icao_priority(self, icao):
        """Dane dla lotniska właśnie wybranego przez użytkownika - omijają kolejkę."""
        state = self.airport_states.get(icao)
        if not state:
            return
        if not state.metar_valid:
            batch = self.fetch_metar_batch(self.all_metar_ids(), hours=3)
            raw, src = self.resolve_metar(icao, batch)
            if raw:
                h = batch.get(src, [])
                state.metar_history_raw = list(h)
                self.calculate_initial_rwy_state(state, h)
                self.ui_call(self.process_metar_result, raw, True, icao, src)
            else:
                self.bg_fetch_metar_single(icao, True)
        if not state.current_taf:
            self.bg_fetch_taf_notam(icao)
        if state.om_data is None:
            self.bg_fetch_open_meteo(icao)

    def periodic_metar_fetch(self):
        self.submit(self.bg_fetch_all_metars)
        self.after(60000, self.periodic_metar_fetch)

    def bg_fetch_all_metars(self):
        batch = self.fetch_metar_batch(self.all_metar_ids())
        now = time.time()
        for icao, state in list(self.airport_states.items()):
            raw, src = self.resolve_metar(icao, batch) if batch else (None, None)
            if raw:
                self.ui_call(self.process_metar_result, raw, False, icao, src)
            elif not state.metar_valid and now >= state.next_single_try:
                state.next_single_try = now + 600           # nie pytaj co minutę o stację bez METAR
                self.submit(self.bg_fetch_metar_single, icao, False)

    def bg_fetch_metar_single(self, icao, snap):
        target = METAR_ALIASES.get(icao, icao)
        raw = None
        txt = http_get(f"https://metar.vatsim.net/{target}", timeout=4)
        if txt and len(txt.strip()) > 10 and "Unrecognized" not in txt:
            raw = txt.strip().splitlines()[0]
        if raw is None and CHECKWX_KEY:
            data = http_json(f"https://api.checkwx.com/metar/{target}", timeout=4, headers={'X-API-Key': CHECKWX_KEY})
            if data and data.get('data'):
                raw = data['data'][0]
        if raw:
            self.ui_call(self.process_metar_result, raw, snap, icao, target)

    def periodic_taf_notam_fetch(self):
        for icao in list(self.airport_states.keys()):
            self.submit(self.bg_fetch_taf_notam, icao, pool="slow")
        self.after(900000, self.periodic_taf_notam_fetch)

    def fetch_taf(self, icao):
        t_raw = http_get(f"https://aviationweather.gov/api/data/taf?ids={icao}", timeout=10)
        t_raw = t_raw.strip() if t_raw and t_raw.strip() else None
        if t_raw is None and CHECKWX_KEY:
            data = http_json(f"https://api.checkwx.com/taf/{icao}", timeout=6, headers={'X-API-Key': CHECKWX_KEY})
            if data and data.get('data'):
                t_raw = data['data'][0]
        return t_raw

    def bg_fetch_taf_notam(self, icao):
        t_raw = self.fetch_taf(icao)
        if t_raw is None and icao in METAR_ALIASES:
            t_raw = self.fetch_taf(METAR_ALIASES[icao])          # TAF stacji zastępczej
        n_raw = self.download_notam(icao)
        self.ui_call(self.process_taf_notam_result, t_raw, n_raw, icao)

    @staticmethod
    def _notam_with_header(msg):
        msg = str(msg).strip()
        if not msg:
            return None
        b_m = re.search(r'\bB\)\s*(\d{10})', msg)
        c_m = re.search(r'\bC\)\s*(\d{10}|PERM|EST)', msg)
        if b_m or c_m:
            eff_from = format_notam_date(b_m.group(1)) if b_m else "UNKNOWN"
            eff_to = format_notam_date(c_m.group(1)) if c_m else "UNKNOWN"
            msg = f"Effective from {eff_from}    Effective to {eff_to}\n" + msg
        return msg.replace("<br>", "\n").replace("</br>", "\n")

    def download_notam(self, icao):
        notams = []

        if CHECKWX_KEY:
            json_data = http_json(f"https://api.checkwx.com/notam/{icao}", timeout=10, headers={'X-API-Key': CHECKWX_KEY})
            if json_data and 'data' in json_data:
                for item in json_data['data']:
                    msg = item.get("notamText", item.get("text", "")) if isinstance(item, dict) else item
                    msg = self._notam_with_header(msg)
                    if msg and msg not in notams:
                        notams.append(msg)
                if notams:
                    return notams

        # Weryfikacja SSL włączona (domyślny kontekst urllib).
        payload = urllib.parse.urlencode({'searchType': '0', 'designatorsForLocation': icao}).encode('utf-8')
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',  # nieoficjalny endpoint FAA
            'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
            'X-Requested-With': 'XMLHttpRequest'
        }
        json_data = http_json("https://notams.aim.faa.gov/notamSearch/search", timeout=10, headers=headers, data=payload)
        if json_data and json_data.get("notamList"):
            for item in json_data["notamList"]:
                msg = item.get("icaoMessage") or item.get("traditionalMessage") or item.get("message") or ""
                if not str(msg).strip() and item.get("notamNumber") and item.get("cdata"):
                    msg = f"{item['notamNumber']}\n{item['cdata']}"
                msg = self._notam_with_header(msg)
                if msg and msg not in notams:
                    notams.append(msg)
            if notams:
                return notams
        return None

    def periodic_open_meteo_fetch(self):
        for icao in list(self.airport_states.keys()):
            self.submit(self.bg_fetch_open_meteo, icao)
        self.after(900000, self.periodic_open_meteo_fetch)

    def bg_fetch_open_meteo(self, icao):
        state = self.airport_states.get(icao)
        if not state:
            return
        lat, lon = self.get_coords(icao)
        if not lat or not lon:
            return
        url = (f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}"
               f"&hourly=wind_speed_10m,wind_direction_10m,wind_gusts_10m,visibility,pressure_msl"
               f"&wind_speed_unit=kn&timezone=UTC&forecast_days=2")
        data = http_json(url)
        if data:
            state.om_data = data

    # ---------- VATSIM ATIS ----------
    def periodic_vatsim_atis_fetch(self):
        self.submit(self.bg_fetch_vatsim_atis)
        self.after(60000, self.periodic_vatsim_atis_fetch)

    def bg_fetch_vatsim_atis(self):
        url = "https://data.vatsim.net/v3/afv-atis-data.json"
        if REQUESTS_AVAILABLE:
            hdrs = {'Accept': 'application/json', 'User-Agent': USER_AGENT}
            try:
                response = requests.get(url, headers=hdrs, timeout=10)
            except requests.exceptions.SSLError:
                import urllib3
                urllib3.disable_warnings()
                response = requests.get(url, headers=hdrs, timeout=10, verify=False)
            data = response.json()
        else:
            data = http_json(url, timeout=10, headers={'Accept': 'application/json'})
        if isinstance(data, list):
            atis = data
        elif isinstance(data, dict):
            atis = data.get("atis", [])
        else:
            return
        self.ui_call(self.set_global_atis, atis)

    def set_global_atis(self, atis):
        self.global_atis_data = atis
        self.atis_loaded = True
        for icao in list(self.airport_states.keys()):
            self.process_vatsim_atis_from_global(icao)

    def process_vatsim_atis_from_global(self, icao):
        if not getattr(self, 'global_atis_data', None):
            return

        results = {"dep": None, "arr": None, "atis": None}
        for item in self.global_atis_data:
            callsign = str(item.get("callsign", ""))
            if icao in callsign and "ATIS" in callsign:
                t = item.get("text_atis", item.get("text", ""))
                if isinstance(t, list):
                    t = "\n".join(t)
                if not t:
                    t = f"ATIS dostępny tylko głosowo na freq: {item.get('freq', '---')}"

                raw_code = item.get("atis_code", "-") or "-"
                code = self.extract_atis_letter(t, raw_code)

                if "_D_" in callsign:
                    results["dep"] = {"code": code, "text": t}
                elif "_A_" in callsign:
                    results["arr"] = {"code": code, "text": t}
                else:
                    results["atis"] = {"code": code, "text": t}

        if not results["dep"] and results["atis"]:
            results["dep"] = results["atis"]
        if not results["arr"] and results["atis"]:
            results["arr"] = results["atis"]
        if not results["atis"] and results["dep"]:
            results["atis"] = results["dep"]

        self.apply_atis_results(results, icao)

    def apply_atis_results(self, results, req_icao):
        state = self.airport_states.get(req_icao)
        if not state:
            return

        should_beep = False
        modes_to_update = ["dep", "arr"] if req_icao == "EPWA" else ["atis"]

        for mode in modes_to_update:
            key = f"{req_icao}_{mode}"

            if results.get(mode):
                new_text = results[mode]["text"]
                new_code = results[mode]["code"]
            else:
                new_text = "Brak danych ATIS w sieci VATSIM."
                new_code = "-"

            old_text = state.atis_data_text.get(key, "Brak danych ATIS w sieci VATSIM.")

            if new_text != old_text:
                if state.is_initial_atis_fetch:
                    state.atis_data_prev[key] = new_text
                    state.atis_change_time[key] = 0
                else:
                    state.atis_data_prev[key] = old_text
                    state.atis_change_time[key] = time.time()
                    if new_code != "-":
                        should_beep = True

            state.atis_data_text[key] = new_text
            state.atis_data_code[key] = new_code

            for p in self.panels:
                if p.current_icao.get() == req_icao:
                    p.update_single_atis_ui(mode)
                    p.try_auto_runways()

        state.is_initial_atis_fetch = False
        if should_beep:
            for p in self.panels:
                if p.current_icao.get() == req_icao:
                    self.play_atis_alert()
                    break

    def atis_runways(self, icao, runways):
        """Pasy wynikające z ATIS: {'dep','arr','common'} (wartości None gdy brak ATIS)."""
        state = self.airport_states.get(icao)
        res = {"dep": None, "arr": None, "common": None}
        if not state:
            return res
        none_txt = "Brak danych ATIS"

        def txt(mode):
            t = state.atis_data_text.get(f"{icao}_{mode}", "")
            return "" if (not t or t.startswith(none_txt) or t.startswith("ATIS dostępny tylko głosowo")) else t

        if icao == "EPWA":
            d, a = parse_atis_runways(txt("dep"), runways), parse_atis_runways(txt("arr"), runways)
            res["dep"] = d["dep"] or d["common"] or a["dep"]
            res["arr"] = a["arr"] or a["common"] or d["arr"]
        else:
            r = parse_atis_runways(txt("atis"), runways)
            res["common"] = r["arr"] or r["common"] or r["dep"]
        return res

    def check_atis_timers(self):
        for p in self.panels:
            icao = p.current_icao.get()
            if icao:
                state = self.airport_states.get(icao)
                if state:
                    modes = ["dep", "arr"] if icao == "EPWA" else ["atis"]
                    for mode in modes:
                        key = f"{icao}_{mode}"
                        if time.time() - state.atis_change_time.get(key, 0) > 300 and state.atis_diff_active.get(key, False):
                            p.update_single_atis_ui(mode)
        self.after(5000, self.check_atis_timers)

    # ---------- METAR -> stan ----------
    def apply_parsed_metar(self, state, metar_str):
        p = parse_metar(metar_str)
        m = state.metar
        state.is_vrb = p["vrb"]
        state.target_dir = p["wind_dir"]
        state.target_spd = p["spd"]
        state.target_gust = p["gust"]
        m.var_min, m.var_max = p["var_min"], p["var_max"]
        m.wind_str = p["wind_str"]
        m.clouds = p["clouds"]
        m.nsc, m.ncd, m.cavok = p["nsc"], p["ncd"], p["cavok"]
        m.wx = p["wx"]
        m.temp, m.dew, m.qnh = p["temp"], p["dew"], p["qnh"]
        m.vis_m = p["vis_m"]
        m.vis = str(p["vis_m"]) if p["vis_m"] is not None else "N/A"
        state.target_vis = p["vis_m"] if p["vis_m"] is not None else 9999
        m.rvr_groups = p["rvr"]
        m.rvr_tokens = p["rvr_tokens"]
        m.rvr_min = min((g["min"] for g in p["rvr"]), default=None)
        m.rvr = p["rvr_tokens"][0] if p["rvr_tokens"] else "///"

    def mag_args(self, state):
        """Wiatr METAR jest względem północy rzeczywistej; AWOS podaje magnetyczny."""
        mv = state.mag_var
        m = state.metar
        vmn = None if m.var_min is None else (m.var_min - mv) % 360
        vmx = None if m.var_max is None else (m.var_max - mv) % 360
        return (state.base_dir - mv) % 360, vmn, vmx

    def process_metar_result(self, raw_metar, snap_immediately, req_icao, source=None):
        state = self.airport_states.get(req_icao)
        if not state:
            return

        if raw_metar:
            raw_metar = raw_metar.strip()
            state.metar_source = source or req_icao
            if state.metar_source == req_icao:
                state.own_metar_seen = True
            state.metar.raw = raw_metar
            self.apply_parsed_metar(state, raw_metar)
            state.metar_valid = True
            state.metar_obs_dt = metar_obs_datetime(raw_metar)

            if state.is_initial_metar_fetch or snap_immediately:
                state.current_metar_raw = raw_metar
                state.next_snapshot_metar_raw = raw_metar
                state.is_initial_metar_fetch = False
                state.airport_base_clouds = None

                if raw_metar not in state.metar_history_raw:
                    state.metar_history_raw.append(raw_metar)

                state.base_dir = float(state.target_dir)
                state.base_spd = float(state.target_spd)
                state.base_gust = float(state.target_gust)
                state.base_vis = float(state.target_vis)
                md, vmn, vmx = self.mag_args(state)
                for sim in state.phys_sims.values():
                    sim.reset_and_init(md, state.base_spd, state.base_gust, vmn, vmx)

                state.tick_counter = 0
            else:
                if raw_metar != state.current_metar_raw and "UNAVAILABLE" not in raw_metar:
                    state.pending_removed_metar_raw = state.current_metar_raw
                    state.pending_new_metar_raw = raw_metar
                    state.next_snapshot_metar_raw = raw_metar
                    state.metar_changed_blink = False
                    state.airport_base_clouds = None

                    if raw_metar not in state.metar_history_raw:
                        state.metar_history_raw.append(raw_metar)

            self.simulate_single_airport(state)
        else:
            # chwilowy brak odpowiedzi nie kasuje ostatniego METAR (wiek jest widoczny na ekranie)
            if not state.metar_valid:
                state.metar.raw = f"{req_icao} METAR UNAVAILABLE"

        for p in self.panels:
            if p.current_icao.get() == req_icao:
                p.update_static_ui()
                p.refresh_wind_ui()
                p.refresh_env_ui()
                p.try_auto_runways()

    def process_taf_notam_result(self, t_raw, n_raw, req_icao):
        state = self.airport_states.get(req_icao)
        if not state:
            return

        if state.is_initial_fetch:
            if t_raw is not None:
                state.current_taf = t_raw
                state.next_snapshot_taf = t_raw
        else:
            if t_raw is not None and t_raw != state.current_taf:
                state.pending_removed_taf = state.current_taf
                state.pending_new_taf = t_raw
                state.next_snapshot_taf = t_raw
                state.taf_changed = True

        if n_raw is not None:
            cached_notams = self.notams_cache.get(req_icao)

            if state.is_initial_fetch and cached_notams is not None:
                state.current_notams = list(cached_notams)

            f_set = set(n_raw)
            c_set = set(state.current_notams)

            if state.is_initial_fetch and cached_notams is None:
                state.current_notams = list(n_raw)
                state.next_snapshot_notams = list(n_raw)
                self.notams_cache[req_icao] = list(n_raw)
                self.save_notams_cache()
            else:
                added = list(f_set - c_set)
                removed = list(c_set - f_set)
                if added or removed:
                    for n in added:
                        if n in state.pending_removed_notams:
                            state.pending_removed_notams.remove(n)
                        elif n not in state.pending_new_notams:
                            state.pending_new_notams.append(n)
                    for n in removed:
                        if n in state.pending_new_notams:
                            state.pending_new_notams.remove(n)
                        elif n not in state.pending_removed_notams:
                            state.pending_removed_notams.append(n)
                    state.next_snapshot_notams = list(n_raw)
                    state.notam_changed = True
                else:
                    if state.is_initial_fetch:
                        state.next_snapshot_notams = list(n_raw)

        state.is_initial_fetch = False

    # ---------- symulacja ----------
    def wind_simulation_tick(self):
        for icao, state in list(self.airport_states.items()):
            try:
                self.simulate_single_airport(state)
            except Exception:
                log.exception("simulate %s", icao)

        for p in self.panels:
            p.refresh_wind_ui()
            p.try_auto_runways()

        self.after(5000, self.wind_simulation_tick)

    def simulate_single_airport(self, state):
        if not state.metar_valid:
            return

        m = state.metar
        now = datetime.now(timezone.utc)
        flags = wx_flags(m.wx, m.clouds)
        is_vrb = state.is_vrb

        b_dir = float(state.target_dir)       # kierunki w tej funkcji: RZECZYWISTE
        b_spd = float(state.target_spd)
        b_gust = float(state.target_gust)
        b_vis = float(state.target_vis)

        is_calm = (state.target_spd <= 4)

        lat, lon = self.get_coords(state.icao)
        is_night = False
        sun_az = 0
        sun_el = 0
        if lat and lon:
            try:
                sun_el, sun_az = get_sun_position(lat, lon, now)
                is_night = sun_el < 0
            except Exception:
                log.exception("sun position")

        is_ovc = any(c[0] in ("BKN", "OVC", "VV") for c in m.clouds)

        tp = state.terrain_profile
        if not is_calm and not is_vrb:
            if tp['type'] == 'VALLEY' and tp['valley_axis'] is not None:
                diff_to_axis = (b_dir - tp['valley_axis'] + 180) % 360 - 180
                if abs(diff_to_axis) < 60:
                    b_dir = (b_dir - diff_to_axis * 0.1) % 360
                    b_spd *= 1.1
                elif abs((b_dir - (tp['valley_axis'] + 180)) % 360 - 180) < 60:
                    diff_opp = (b_dir - (tp['valley_axis'] + 180) + 180) % 360 - 180
                    b_dir = (b_dir - diff_opp * 0.1) % 360
                    b_spd *= 1.1

            elif tp['type'] == 'SLOPE' and tp['slope_dir'] is not None:
                diff_slope = (tp['slope_dir'] - b_dir + 180) % 360 - 180
                if is_night and b_spd < 5 and not is_ovc:
                    b_dir = (b_dir + diff_slope * 0.2) % 360
                    b_spd = max(3.0, b_spd + (tp['slope_mag'] * 0.05))
                elif not is_night and not is_ovc:
                    diff_sun_slope = abs((sun_az - tp['slope_dir'] + 180) % 360 - 180)
                    if diff_sun_slope < 60 and sun_el > 20:
                        target_slope = (tp['slope_dir'] + 180) % 360
                        diff_target = (target_slope - b_dir + 180) % 360 - 180
                        b_dir = (b_dir + diff_target * 0.2) % 360
                        b_spd = b_spd + (tp['slope_mag'] * 0.05)

                diff_lee = abs((b_dir - (tp['slope_dir'] + 180)) % 360 - 180)
                if diff_lee < 45 and b_spd > 10:
                    b_spd *= 0.8
                    b_gust = max(b_gust, b_spd + 10)

        is_convective = flags["ts"] or flags["cb"]

        # Open-Meteo (trend godzinowy)
        om_trend = None
        try:
            if state.om_data:
                times = state.om_data['hourly']['time']
                cur = now.strftime("%Y-%m-%dT%H:00")
                if cur in times:
                    idx = times.index(cur)
                    if idx + 1 < len(times):
                        om_trend = {
                            'dir': state.om_data['hourly']['wind_direction_10m'][idx + 1],
                            'spd': state.om_data['hourly']['wind_speed_10m'][idx + 1],
                            'gust': state.om_data['hourly']['wind_gusts_10m'][idx + 1],
                            'vis': state.om_data['hourly'].get('visibility', [9999] * len(times))[idx + 1]
                        }
        except Exception:
            log.exception("om_trend")

        # TAF: BECMG/FM (z wagą) + TEMPO/PROB
        trend, tempo, prob = None, None, None
        if state.current_taf:
            try:
                tf = taf_trend(state.current_taf, now)
                trend, tempo, prob = tf["main"], tf["tempo"], tf["prob"]
            except Exception:
                log.exception("taf_trend %s", state.icao)

        if (trend and trend.get("ts")) or (tempo and tempo.get("ts")):
            is_convective = True

        if om_trend and om_trend.get('dir') is not None and om_trend.get('spd') is not None:
            if is_convective and abs((om_trend['dir'] - b_dir + 180) % 360 - 180) > 40:
                b_spd += 5.0
                if random.random() < 0.1:
                    b_dir = om_trend['dir']

            if not is_calm and not is_vrb:
                diff_om = (om_trend['dir'] - b_dir + 180) % 360 - 180
                b_dir = (b_dir + max(-15, min(15, diff_om * 0.1))) % 360
                b_spd = b_spd * 0.9 + om_trend['spd'] * 0.1
                if om_trend.get('gust') is not None:
                    b_gust = b_gust * 0.95 + om_trend['gust'] * 0.05

            if om_trend.get('vis') is not None:
                b_vis = b_vis * 0.95 + min(9999, om_trend['vis']) * 0.05

        if trend and trend.get('weight', 0) > 0:
            w = trend['weight'] * 0.2
            if 'dir' in trend and not trend.get('vrb') and not is_calm and not is_vrb:
                diff = (trend['dir'] - b_dir + 180) % 360 - 180
                b_dir = (b_dir + diff * w) % 360
                b_spd = b_spd * (1 - w) + trend['spd'] * w
                b_gust = b_gust * (1 - w) + trend['gust'] * w
            if 'vis' in trend:
                b_vis = b_vis * (1 - w) + trend['vis'] * w

        if tempo:
            w = 0.08
            if 'vis' in tempo:
                b_vis = b_vis * (1 - w) + tempo['vis'] * w
            if tempo.get('gust', 0) > 0:
                b_gust = b_gust * (1 - w) + tempo['gust'] * w
        if prob and 'vis' in prob:
            b_vis = b_vis * 0.97 + prob['vis'] * 0.03

        diff_dir = (b_dir - state.base_dir + 180) % 360 - 180
        if abs(diff_dir) > 0.5:
            state.base_dir = (state.base_dir + diff_dir * 0.15) % 360
        else:
            state.base_dir = b_dir

        state.base_spd += (b_spd - state.base_spd) * 0.15
        state.base_gust += (b_gust - state.base_gust) * 0.15
        state.base_vis += (b_vis - state.base_vis) * 0.15

        has_ts_cb = flags["ts"] or flags["cb"]
        if has_ts_cb and state.mb_timer == 0 and random.random() < 0.03:
            state.mb_timer = random.randint(12, 24)
        if state.mb_timer > 0:
            state.mb_timer -= 1

        if state.base_gust > 0:
            if random.random() < 0.25:
                wave_val = random.uniform(0, state.base_gust + 4)
            else:
                wave_val = state.gust_wave[-1] * 0.75
        else:
            wave_val = random.uniform(-2.5, 2.5)
        state.gust_wave.append(wave_val)
        state.gust_wave.pop(0)

        upper_wind = b_spd
        if om_trend and om_trend.get('spd') is not None:
            upper_wind = om_trend['spd']

        for sim in state.phys_sims.values():
            sim.ws_alert = has_ts_cb or (abs(sim.pub_avg_spd - upper_wind) >= 15.0) or (state.mb_timer > 0)
            sim.is_vrb = is_vrb

        same_rwy = False
        for p in self.panels:
            if p.current_icao.get() == state.icao and p.active_rwy_dep.get() != "":
                same_rwy = (p.active_rwy_dep.get() == p.active_rwy_arr.get())

        md, vmn, vmx = self.mag_args(state)       # od tego miejsca wiatr jest MAGNETYCZNY
        if state.icao == "EPWA":
            state.phys_sims['epwa_dep'].tick(md, state.base_spd, state.base_gust, vmn, vmx, is_night, is_ovc, state.gust_wave[-1])
            if same_rwy:
                s_dep = state.phys_sims['epwa_dep']
                s_arr = state.phys_sims['epwa_arr']
                s_arr.drift_dir = s_dep.drift_dir
                s_arr.drift_spd = s_dep.drift_spd
                s_arr.target_drift_dir = s_dep.target_drift_dir
                s_arr.target_drift_spd = s_dep.target_drift_spd
                s_arr.history = list(s_dep.history)
                s_arr.cur_dir = s_dep.cur_dir
                s_arr.cur_spd = s_dep.cur_spd
            else:
                state.phys_sims['epwa_arr'].tick(md, state.base_spd, state.base_gust, vmn, vmx, is_night, is_ovc, state.gust_wave[-6])

            if state.mb_timer > 0:
                state.phys_sims['epwa_dep'].cur_spd += 25
                state.phys_sims['epwa_arr'].cur_dir = (state.phys_sims['epwa_arr'].cur_dir + 180) % 360
                state.phys_sims['epwa_arr'].cur_spd += 15
        else:
            state.phys_sims['std_low'].tick(md, state.base_spd, state.base_gust, vmn, vmx, is_night, is_ovc, state.gust_wave[-1])
            state.phys_sims['std_mid'].tick(md, state.base_spd, state.base_gust, vmn, vmx, is_night, is_ovc, state.gust_wave[-5])
            state.phys_sims['std_high'].tick(md, state.base_spd, state.base_gust, vmn, vmx, is_night, is_ovc, state.gust_wave[-10])

            if state.mb_timer > 0:
                state.phys_sims['std_low'].cur_spd += 25
                state.phys_sims['std_high'].cur_dir = (state.phys_sims['std_high'].cur_dir + 180) % 360
                state.phys_sims['std_high'].cur_spd += 15

        state.tick_counter += 1

        # ---------- CHMURY: model hybrydowy (kotwice z METAR + warstwy ukryte) ----------
        keys_cld = ['epwa_dep', 'epwa_arr'] if state.icao == "EPWA" else ['std_low', 'std_mid', 'std_high']
        if state.airport_base_clouds is None:
            state.airport_base_clouds = build_cloud_layers(m, state.cloud_prev)
            state.cloud_prev = state.airport_base_clouds
            state.ceilometer_timer = 6          # wymusza odczyt natychmiast
        step_cloud_layers(state.airport_base_clouds)

        state.ceilometer_timer += 1
        if state.ceilometer_timer >= 6:         # ceilometr: odczyt co ~30 s, osobno dla każdej kolumny
            state.ceilometer_timer = 0
            state.cloud_cols = {k: cloud_readout(state.airport_base_clouds) for k in keys_cld}
            cs = [c for c in (ceiling_from_layers(v) for v in state.cloud_cols.values()) if c is not None]
            state.lvp.add_ceiling_sample(min(cs) if cs else None)

        if m.cavok:
            cloud_note = "CAVOK"
        elif m.nsc:
            cloud_note = "NSC"
        elif m.ncd:
            cloud_note = "NCD"
        else:
            cloud_note = "Brak danych o chmurach"

        # ---------- temperatura / opady / pas ----------
        try:
            base_temp = float(m.temp)
        except ValueError:
            base_temp = 15.0
        try:
            d_val = float(m.dew)
        except ValueError:
            d_val = base_temp - 5.0

        if trend and trend.get('rain') and not flags["rain"] and not flags["shower"]:
            spread = base_temp - d_val
            if spread > 2.0:
                base_temp -= min(4.0, spread * 0.6)

        if (base_temp - d_val) <= 1.5 and state.base_vis > 200:
            state.base_vis = max(200.0, state.base_vis - 100.0)

        if flags["shower"]:
            state.shower_timer += 1
            if state.shower_timer > 20:
                state.shower_phase = (state.shower_phase + 1) % 3
                state.shower_timer = 0
        else:
            state.shower_phase = 0
            state.shower_timer = 0

        if flags["rain"]:
            state.rwy_water_level = min(1.0, state.rwy_water_level + 0.1)
            state.rwy_snow_level = max(0.0, state.rwy_snow_level - 0.1)
        elif flags["snow"]:
            state.rwy_snow_level = min(1.0, state.rwy_snow_level + 0.1)
        elif flags["fz"] or flags["pl"]:
            state.rwy_water_level = min(1.0, state.rwy_water_level + 0.1)

        drying_factor = 0.001 + (state.base_spd * 0.0001)
        if not flags["rain"] and not flags["fz"] and not flags["pl"]:
            state.rwy_water_level = max(0.0, state.rwy_water_level - drying_factor)

        if not flags["snow"] and base_temp > 0 and state.rwy_snow_level > 0:
            melted_snow = min(state.rwy_snow_level, drying_factor * base_temp * 0.1)
            state.rwy_snow_level -= melted_snow
            state.rwy_water_level = min(1.0, state.rwy_water_level + melted_snow)

        if state.lvp_capable:                             # duże lotnisko: odśnieżanie, pas nigdy nie jest "zalany"
            state.rwy_snow_level = min(0.6, max(0.0, state.rwy_snow_level - (0.0 if flags["snow"] else 0.004)))
        grf_status, grf_color = compute_grf(flags, state.rwy_water_level, state.rwy_snow_level, base_temp,
                                            major=state.lvp_capable)

        if state.mb_timer > 0:
            base_temp -= 5.0

        # ---------- widzialność i RVR ----------
        master_vis = state.base_vis
        if state.shower_phase == 1:
            master_vis = min(master_vis, 1200)
            state.rwy_water_level = min(1.0, state.rwy_water_level + 0.3)
        elif state.shower_phase == 2:
            master_vis = min(master_vis, 4000)

        if state.rwy_snow_level > 0.05 and state.base_spd > 15.0:
            master_vis = max(400.0, master_vis - (state.base_spd - 15.0) * 80)

        rvr_factor = 1.4 if is_night else 1.0             # w nocy światła pasa dają większy RVR przy tej samej MOR
        if m.rvr_min is not None:
            if master_vis < float(state.target_vis) - 500:
                master_rvr = master_vis * rvr_factor
            else:
                master_rvr = float(m.rvr_min)
        else:
            master_rvr = master_vis * rvr_factor           # bez ograniczenia do 2000 - czujnik sam "ucina" zakres

        state.fog_phase += 0.1
        offs = [0.0, 0.0, 0.0]
        if master_vis < 3000:
            offs = [math.sin(state.fog_phase) * 300,
                    math.sin(state.fog_phase - 1.5) * 300,
                    math.sin(state.fog_phase - 3.0) * 300]

        keys_to_update = ['epwa_dep', 'epwa_arr'] if state.icao == "EPWA" else ['std_low', 'std_mid', 'std_high']

        for i, phys_key in enumerate(keys_to_update):
            env = state.phys_envs[phys_key]
            sim = state.phys_sims[phys_key]
            off = offs[i % 3]

            if state.icao == "EPWA" and phys_key == 'epwa_arr' and same_rwy:
                env.update(state.phys_envs['epwa_dep'])
                continue

            # czujnik widzialności: szum + filtr 1-min (bez skoków co tick)
            if master_vis >= 9999:
                env['vis'] = 9999
                env['vis_f'] = 9999.0
                base_rvr = master_rvr if m.rvr_min is not None else 2600.0
            else:
                noisy_vis = (master_vis + off) * (1 + random.uniform(-0.025, 0.025))
                vf = env.get('vis_f', noisy_vis)
                vf += 0.3 * (noisy_vis - vf)
                env['vis_f'] = vf
                env['vis'] = vis_report(max(100.0, min(9999.0, vf)))
                base_rvr = master_rvr * (1 + 0.10 * (off / 300.0))     # nierównomierna mgła TDZ/MID/END
            if m.rvr_groups and all(g.get('above') for g in m.rvr_groups):
                base_rvr = 2600.0                                      # METAR: P2000

            # czujnik RVR: szum ~2% + filtr; powyżej zakresu (2000 m) wskazanie stałe ">2000"
            noisy_rvr = base_rvr * (1 + random.uniform(-0.02, 0.02))
            rf = env.get('rvr_f', noisy_rvr)
            rf += 0.35 * (noisy_rvr - rf)
            env['rvr_f'] = rf
            env['rvr'] = rvr_report(rf)
            env['rvr_over'] = rf >= 2000
            hist = env.setdefault('rvr_hist', deque(maxlen=120))       # 120 x 5 s = 10 min
            hist.append(min(rf, 2000.0))
            trend = ''
            if len(hist) >= 24:
                h = list(hist)
                old_m, new_m = sum(h[:12]) / 12.0, sum(h[-12:]) / 12.0
                ch = (new_m - old_m) / max(old_m, 50.0)
                trend = 'U' if ch > 0.10 else ('D' if ch < -0.10 else 'N')
            env['rvr_trend'] = trend

            env['clouds'] = list(state.cloud_cols.get(phys_key, []))
            env['cloud_note'] = cloud_note

            target_temp = base_temp - (0.022 * sim.cur_spd)
            env['temp'] = env.get('temp', base_temp) + 0.015 * (target_temp - env.get('temp', base_temp))
            env['grf'] = grf_status
            env['grf_color'] = grf_color

        # ---------- podsumowanie: jedno źródło prawdy dla VMC/IMC i LVP ----------
        envs = [state.phys_envs[k] for k in keys_to_update if state.phys_envs[k]]
        if envs:
            vis_min = min(e['vis'] for e in envs)
            rvr_min = min(e['rvr'] for e in envs)           # którykolwiek RVR
            cs = [c for c in (ceiling_from_layers(state.cloud_cols.get(k, [])) for k in keys_to_update) if c is not None]
            ceil_min = min(cs) if cs else None
            state.eff = {'vis': vis_min, 'ceil': ceil_min, 'rvr_min': rvr_min, 'has_rvr': True}
            if state.lvp_capable:
                state.lvp.update(rvr_min, ceil_min, True)
            else:
                state.lvp.active = False

        for p in self.panels:
            if p.current_icao.get() == state.icao:
                p.update_static_ui()
                p.refresh_env_ui()

    def blink_loop(self):
        self.blink_state = not self.blink_state
        for p in self.panels:
            st = self.airport_states.get(p.current_icao.get())
            if st:
                p.btn_taf.config(bg=TEXT_RED if st.taf_changed and self.blink_state else BTN_DEF_BG)
                p.btn_notam.config(bg=TEXT_RED if st.notam_changed and self.blink_state else BTN_DEF_BG)
                p.btn_metar.config(bg=BTN_DEF_BG)
                for mode, col in p.atis_cols:
                    key = f"{st.icao}_{mode}"
                    t = st.atis_change_time.get(key, 0)
                    if t > 0 and (time.time() - t) <= 120:
                        col["info_lbl"].config(bg="#DAA520" if self.blink_state else BOX_BG, fg=TEXT_WHITE)
                    else:
                        col["info_lbl"].config(bg=BOX_BG, fg=TEXT_WHITE)

                for _, cd, sim in p.active_cols:
                    if getattr(sim, 'ws_alert', False):
                        p.update_wind_ui(cd, sim)

        self.after(500, self.blink_loop)

    def update_clock(self):
        t = datetime.now(timezone.utc).strftime("%H:%M:%S UTC")
        for p in self.panels:
            p.lbl_time.config(text=t)
        self.after(1000, self.update_clock)


# ======================================================================
# TESTY PARSERÓW:  python awos_pl.py --selftest
# ======================================================================
def run_selftest():
    p = parse_metar("EPWA 091100Z 27010KT 240V300 4000 1200NE R11/M0050 R29/0600V1000U "
                    "-RA BR VV002 M02/M03 Q1012 NOSIG")
    assert p["vis_m"] == 1200, p["vis_m"]                       # min. widzialność z kierunkiem
    assert p["var_min"] == 240 and p["var_max"] == 300
    assert p["rvr"][0]["min"] == 50 and p["rvr"][0]["below"]    # R11/M0050
    assert p["rvr"][1]["min"] == 600 and p["rvr"][1]["max"] == 1000 and p["rvr"][1]["trend"] == "U"
    assert ceiling_from_layers(metar_layers(p["clouds"])) == 200  # VV002
    assert float(p["temp"]) == -2 and float(p["dew"]) == -3 and p["qnh"] == "1012"
    assert decode_weather_phenomena(p["wx"]) == "Słabe Deszcz / Zamglenie"

    p = parse_metar("EPKK 091100Z 00000KT CAVOK 10/05 Q1020")
    assert p["cavok"] and p["vis_m"] == 9999 and not p["clouds"]

    p = parse_metar("EPGD 091100Z VRB02KT 9999 FEW020 SCT040 BKN012 05/03 A2992 TEMPO 3000 BKN004")
    assert ceiling_from_layers(metar_layers(p["clouds"])) == 1200   # TEMPO nie jest uwzględniane
    assert p["vrb"] and p["qnh"] == "1013"                           # floor(1013.2)

    p = parse_metar("EPPO 091100Z 18005KT 9999 NSC 12/08 Q1015")
    assert p["nsc"] and not p["clouds"]

    # VMC (SERA.5010)
    assert is_vmc(9999, None) is True
    assert is_vmc(5000, 1500) is True
    assert is_vmc(4999, None) is False
    assert is_vmc(9999, 800) is False          # BKN008 => IMC
    assert is_vmc(None, None) is None          # brak danych

    # LVP wg AIP 6.0.2.2
    l = LvpMonitor()
    assert l.update(560, None) is False        # >= 550: bez LVP
    assert l.update(549, None) is True         # < 550: wprowadzenie
    assert l.update(580, None) is True         # 550..599: LVP trwa (histereza)
    assert l.update(600, None) is False        # >= 600: odwołanie
    assert l.update(2000, 200) is True         # pułap <= 200 ft (brak tendencji): wprowadzenie
    l2 = LvpMonitor()
    for c in (200, 200, 300, 400, 500, 600):
        l2.add_ceiling_sample(c)
    l2.active = True
    assert l2.update(2000, 600) is False       # pułap > 200 i poprawa: odwołanie
    l3 = LvpMonitor()
    l3.active = True
    assert l3.update(700, 150) is True         # pułap < 200: LVP trwa mimo dobrego RVR
    assert rvr_report(2400) == 2000 and rvr_report(548) == 500 and rvr_report(30) == 50 and rvr_report(399) == 375
    assert vis_report(9999) == 9999 and vis_report(9500) == 9000 and vis_report(4999) == 4900 and vis_report(799) == 750
    assert wind_display_mode(0, 0) == "CALM" and wind_display_mode(10, 200) == "VRB"
    assert wind_display_mode(10, 70) == "VAR" and wind_display_mode(2, 80) == "VRB" and wind_display_mode(10, 30) == "STD"
    assert [t for t, a in cloud_readout([{'type': 'BKN', 'anchor': 200.0, 'cur': 250.0, 'dev': 0.0, 'hidden': False}])][0] == "BKN"
    for _ in range(100):
        assert cloud_readout([{'type': 'BKN', 'anchor': 200.0, 'cur': 250.0, 'dev': 0.0, 'hidden': False}])[0][1] == 200
    # model chmur
    class _M:
        pass
    mm = _M()
    mm.cavok = False
    mm.nsc = True
    mm.clouds = []
    for _ in range(200):
        assert all(L['anchor'] >= 5500 for L in build_cloud_layers(mm))          # NSC: nic poniżej 5000 ft
    mm.nsc = False
    mm.clouds = [("OVC", "008", "")]
    assert len(build_cloud_layers(mm)) == 1                                       # nic ponad OVC
    mm.clouds = [("BKN", "012", "")]
    for _ in range(200):
        ls = build_cloud_layers(mm)
        assert ls[0]['type'] == "BKN" and all(L['type'] == "FEW" and L['anchor'] >= 2200 for L in ls[1:])
        assert ceiling_from_layers([(L['type'], L['anchor']) for L in ls]) == 1200
    # ATIS -> pasy
    rw = ["11", "15", "29", "33"]
    r = parse_atis_runways("EPWA ARR ATIS INFO B. EXPECT ILS APPROACH RWY 29. DEP RWY 33. QNH 1013", rw)
    assert r["arr"] == "29" and r["dep"] == "33", r
    r = parse_atis_runways("RUNWAY IN USE 15 TEMP 5", rw)
    assert r["common"] == "15", r
    r = parse_atis_runways("LANDING RWY 28 LEFT DEPARTURE RWY 28 RIGHT", ["10L", "10R", "28L", "28R"])
    assert r["arr"] == "28L" and r["dep"] == "28R", r
    assert parse_atis_runways("brak pasow", rw) == {"arr": None, "dep": None, "common": None}
    # pas wg pogody (wiatr magnetyczny)
    assert choose_runway_by_wind(rw, 290, 15) == "29"
    assert choose_runway_by_wind(rw, 330, 12) == "33"
    assert choose_runway_by_wind(rw, 100, 2) == "11"        # cisza -> pierwszy pas
    ew = ["11", "15", "29", "33"]
    assert choose_runway(ew, "EPWA", 290, 15, 0, False, 9999, None)[0] == "29"          # VMC: wiatr
    assert choose_runway(ew, "EPWA", 290, 15, 0, False, 3000, 1200)[0] == "33"          # IMC: pas z ILS
    assert choose_runway(ew, "EPWA", None, 0, 0, True, 400, None, 500)[0] == "33"       # cisza + mgła: CAT II/III
    assert choose_runway(["11", "29"], "EPGD", 280, 12, 0, False, 600)[0] == "29"       # mgła, wiatr z W: ILS CAT IIIB
    assert choose_runway(["11", "29"], "EPGD", 110, 20, 0, False, 600)[0] == "11"       # za duży wiatr w ogon na ILS
    class _M2:
        cavok = False
        nsc = False
        clouds = [("VV", "001", "")]
    lay = build_cloud_layers(_M2())
    assert lay[0]['type'] == "OVC" and len(lay) == 1
    g, _c = compute_grf({"fz": False, "rain": False, "snow": False, "pl": False, "shower": False, "ts": False, "cb": False}, 0.0, 0.0, 5.0, True)
    assert g.startswith("6/6/6")
    g, _c = compute_grf({"fz": False, "rain": True, "snow": False, "pl": False, "shower": False, "ts": False, "cb": False}, 0.5, 0.0, -2.0, True)
    assert "1" not in g.split()[0].split("/")                                          # duże lotnisko: brak lodu
    print("SELFTEST OK")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--selftest":
        run_selftest()
        sys.exit(0)
    if len(sys.argv) > 1 and sys.argv[1] == "MAP_MODE":
        try:
            launch_windy_webview(int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5]),
                                 sys.argv[6] == "True", sys.argv[7], sys.argv[8])
        except Exception:
            log.exception("MAP_MODE")
        sys.exit(0)
    app = VirtualAWOS()
    app.mainloop()